import http.client
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from frametrace.downloads import find_ffmpeg
from frametrace.transcribe import TranscribeError
from server import create_server
from tests.helpers import video, workspace_temp
from tests.test_analyze import _FakeOpenAIServer
from tests.test_preprocess import _make_synthetic_mp4


class PipelineApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("pipeline-api-")
        self.root = Path(self.temp.name)
        self.fake_llm = _FakeOpenAIServer()
        self.server = create_server(port=0, data_dir=self.root, tool_path=None, ui="auto")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.ffmpeg = find_ffmpeg()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.fake_llm.close()
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        req_headers = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request(method, path, body=payload, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            ct = resp.getheader("Content-Type", "")
            return resp.status, json.loads(raw) if "application/json" in ct and raw else raw
        finally:
            conn.close()

    def _wait_pipeline(self, task_id: str, timeout: float = 45.0) -> dict:
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            status, body = self.request("GET", f"/api/pipeline/{task_id}")
            self.assertEqual(status, 200)
            last = body["task"]
            if last["status"] in ("completed", "failed", "cancelled"):
                return last
            time.sleep(0.08)
        self.fail(f"Pipeline task did not finish within {timeout}s: {last}")

    def _seed_downloaded_bookmark(self, suffix: str = "pipe1", *, with_audio: bool = False) -> int:
        if self.ffmpeg is None:
            self.skipTest("FFmpeg not available")
        status, saved = self.request("POST", "/api/library", video(
            url=f"https://www.youtube.com/watch?v={suffix:0<11}"[:43],
            title=f"Pipeline Test {suffix}",
        ))
        self.assertEqual(status, 201)
        bid = saved["item"]["id"]
        rel = f"test-{suffix}.mp4"
        mp4 = self.root / "downloads" / rel
        mp4.parent.mkdir(parents=True, exist_ok=True)
        _make_synthetic_mp4(self.ffmpeg, mp4, duration_each=2.0, with_audio=with_audio)
        self.server.store.record_download(saved["item"]["url"], f"{bid:032x}", [rel])
        return bid

    def _create_provider(self, *, name: str, model: str, supports_vision: bool = True, thinking_enabled: bool = False, is_default: bool = True) -> dict:
        status, body = self.request("POST", "/api/ai-providers", {
            "name": name,
            "base_url": self.fake_llm.base_url,
            "model": model,
            "api_key": "sk-test-pipeline-1234",
            "supports_vision": supports_vision,
            "thinking_enabled": thinking_enabled,
            "is_default": is_default,
        })
        self.assertEqual(status, 201, body)
        return body["provider"]

    def test_pipeline_guardrails_and_csrf(self):
        self.assertEqual(self.request("POST", "/api/library/9999/analyze", {"report_language": "auto"})[0], 400)
        # Unsaved / non-existent bookmark -> 404
        status, body = self.request("POST", "/api/library/9999/analyze", {})
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")

        # Saved but not downloaded -> 409
        st, saved = self.request("POST", "/api/library", video(url="https://www.youtube.com/watch?v=nodl0000001"))
        self.assertEqual(st, 201)
        bid = saved["item"]["id"]
        status, body = self.request("POST", f"/api/library/{bid}/analyze", {})
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "media_not_downloaded")

        # Downloaded but no AI provider -> 422
        bid2 = self._seed_downloaded_bookmark("noprovider1")
        status, body = self.request("POST", f"/api/library/{bid2}/analyze", {})
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "provider_missing")

        # Unknown parameter -> 400
        status, _ = self.request("POST", f"/api/library/{bid2}/analyze", {"unknown_flag": True})
        self.assertEqual(status, 400)

        # Cross-site Origin blocked -> 403
        status, _ = self.request(
            "POST", f"/api/library/{bid2}/analyze", {},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)

        # Legacy POST /api/analyze remains 501 for backwards compatibility
        status, body = self.request("POST", "/api/analyze", {"url": saved["item"]["url"]})
        self.assertEqual(status, 501)
        self.assertEqual(body["error"]["code"], "analysis_not_implemented")

    def test_end_to_end_pipeline_and_multi_model_stage_reuse(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        bid = self._seed_downloaded_bookmark("e2epipe0001", with_audio=False)
        p_flash = self._create_provider(name="DeepSeek Flash", model="deepseek-flash", supports_vision=True, is_default=True)
        p_pro = self._create_provider(name="DeepSeek V4 Pro", model="deepseek-v4-pro", supports_vision=False, is_default=False)

        # Before first report: analysis is True (M2 + provider ready), reports is False
        st, health = self.request("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(health["capabilities"]["analysis"])
        self.assertFalse(health["capabilities"]["reports"])

        # Run 1: full M2 -> M3 (skipped_no_audio) -> M4 (deepseek-flash single_vlm)
        st, accepted = self.request("POST", f"/api/library/{bid}/analyze", {
            "provider_id": p_flash["id"],
            "detector": "pyscenedetect",
            "transcribe_mode": "speech",
        })
        self.assertEqual(st, 202, accepted)
        task1 = self._wait_pipeline(accepted["task"]["id"])
        self.assertEqual(task1["status"], "completed", task1)
        self.assertEqual(task1["steps"]["preprocess"], "completed")
        self.assertEqual(task1["steps"]["transcribe"], "skipped_no_audio")
        self.assertEqual(task1["steps"]["analyze"], "completed")
        self.assertIsNotNone(task1["report_id"])

        # Verify report detail & real served keyframe JPEG
        st, rep1_body = self.request("GET", f"/api/reports/{task1['report_id']}")
        self.assertEqual(st, 200)
        rep1 = rep1_body["report"]
        self.assertEqual(rep1["model"], "deepseek-flash")
        self.assertEqual(rep1["pipeline_mode"], "single_vlm")
        self.assertTrue(rep1["cover_keyframe_url"])
        kf_st, kf_bytes = self.request("GET", rep1["cover_keyframe_url"])
        self.assertEqual(kf_st, 200)
        self.assertTrue(kf_bytes.startswith(b"\xff\xd8\xff"))

        # Health now reflects real reports available
        st, health2 = self.request("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(health2["capabilities"]["reports"])

        # Run 2: switch to deepseek-v4-pro (two_stage with p_flash as vision eye) -> must REUSE M2 & M3!
        st, accepted2 = self.request("POST", f"/api/library/{bid}/analyze", {
            "provider_id": p_pro["id"],
            "vision_provider_id": p_flash["id"],
            "detector": "auto",
            "transcribe_mode": "speech",
            "prompt_focus": "重点拆解色彩对比与镜头节奏",
        })
        self.assertEqual(st, 202, accepted2)
        task2 = self._wait_pipeline(accepted2["task"]["id"])
        self.assertEqual(task2["status"], "completed", task2)
        self.assertEqual(task2["steps"]["preprocess"], "reused")
        self.assertEqual(task2["steps"]["transcribe"], "reused")
        self.assertEqual(task2["steps"]["analyze"], "completed")
        self.assertNotEqual(task2["report_id"], task1["report_id"])

        # Bookmark now exposes 2 reports
        st, bm = self.request("GET", f"/api/library/{bid}")
        self.assertEqual(st, 200)
        self.assertEqual(bm["item"]["report_count"], 2)
        self.assertTrue(bm["item"]["report_available"])

        st, listed = self.request("GET", "/api/pipeline")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(listed["tasks"]), 2)

    def test_m3_failure_is_non_fatal_and_m4_failure_preserves_preprocess(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        bid = self._seed_downloaded_bookmark("degrade0001", with_audio=True)
        p_flash = self._create_provider(name="DeepSeek Flash", model="deepseek-flash", supports_vision=True, is_default=True)

        # Case A: M3 transcribe fails -> M2 succeeds, warning recorded, M4 still succeeds!
        with patch("frametrace.pipeline.transcribe_video", side_effect=TranscribeError("模拟转录超时", "timed_out")):
            st, accepted = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "detector": "pyscenedetect",
                "transcribe_mode": "speech",
            })
            self.assertEqual(st, 202)
            task = self._wait_pipeline(accepted["task"]["id"])
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(task["steps"]["preprocess"], "completed")
        self.assertEqual(task["steps"]["transcribe"], "failed")
        self.assertEqual(task["steps"]["analyze"], "completed")
        self.assertTrue(any("模拟转录超时" in w for w in task["warnings"]))

        # Case B: M4 fails (402 insufficient balance) -> M2 preprocess remains persisted intact!
        bid2 = self._seed_downloaded_bookmark("m4fail00001", with_audio=False)
        self.fake_llm.force_status = 402
        try:
            st, accepted2 = self.request("POST", f"/api/library/{bid2}/analyze", {
                "provider_id": p_flash["id"],
                "detector": "pyscenedetect",
            })
            self.assertEqual(st, 202)
            task2 = self._wait_pipeline(accepted2["task"]["id"])
        finally:
            self.fake_llm.force_status = None
        self.assertEqual(task2["status"], "failed", task2)
        self.assertEqual(task2["error_code"], "insufficient_balance")
        st, prep = self.request("GET", f"/api/library/{bid2}/preprocess")
        self.assertEqual(st, 200)
        self.assertTrue(prep["preprocessed"])
        self.assertTrue(prep["analysis"]["files_intact"])

    def test_relink_alias_reuse_then_replacement_timeout_and_explicit_skip(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")
        from frametrace.storage import compute_media_sha256
        bid = self._seed_downloaded_bookmark("swap113", with_audio=True)
        self._create_provider(name="Local", model="deepseek-flash")
        store = self.server.store
        _, dl, old = store.bookmark_download_media(bid)
        store.save_transcript(bid, {
            "download_task_id": dl["id"], "media_relpath": dl["files"][0],
            "media_sha256": compute_media_sha256(old), "duration_seconds": 6, "has_audio": True,
            "status": "completed", "language": "zh", "mode": "speech", "engine": "faster-whisper",
            "model": "large-v3-turbo", "config": {"requested_language": "auto"},
            "segments": [{"start_seconds": 0, "end_seconds": 1, "text": "uniqueoldsegment"}],
        })

        def run(mode):
            status, res = self.request("POST", f"/api/library/{bid}/analyze", {
                "detector": "pyscenedetect", "transcribe_mode": mode})
            self.assertEqual(status, 202, res)
            task = self._wait_pipeline(res["task"]["id"])
            self.assertEqual(task["status"], "completed", task)
            return task["steps"], store.get_report(task["report_id"])

        _, original = run("auto")
        moved = old.rename(self.root / "same.mp4")
        store.relink_download(bid, moved)
        steps, reused = run("auto")
        self.assertEqual(steps["preprocess"], "reused")
        new = self.root / "other.mp4"
        _make_synthetic_mp4(self.ffmpeg, new, duration_each=1, with_audio=True)
        item = store.relink_download(bid, new)
        self.assertNotEqual(item["download"]["id"], dl["id"])
        self.assertFalse(item["transcribed"] or item["preprocessed"])
        # The replacement must not expose a stale live transcript. Both saved versions stay searchable.
        hits = store.search("uniqueoldsegment", scope="transcripts")["results"]
        self.assertCountEqual([hit["report_id"] for hit in hits], [original["id"], reused["id"]])
        self.fake_llm.requests.clear()
        with patch("frametrace.pipeline.transcribe_video", side_effect=TranscribeError("timeout", "timed_out")):
            steps, failed = run("auto")
        self.assertEqual(steps["transcribe"], "failed")
        self.assertEqual(failed["facts"]["transcript_status"], "failed")
        self.assertAlmostEqual(failed["facts"]["duration_seconds"], 3, delta=0.1)
        _, skipped = run("none")
        self.assertEqual(skipped["facts"]["transcript_status"], "skipped_by_user")
        self.assertNotIn("uniqueoldsegment", json.dumps(self.fake_llm.requests))
        self.assertIn("uniqueoldsegment", json.dumps(store.get_report(original["id"])["facts"]["transcript_snapshot"]))

    def test_pipeline_cancel_cleans_staging(self):
        bid = self._seed_downloaded_bookmark("cancel00001", with_audio=False)
        p_flash = self._create_provider(name="DeepSeek Flash", model="deepseek-flash", supports_vision=True, is_default=True)
        entered = threading.Event()
        release = threading.Event()

        def slow_preprocess(*args, **kwargs):
            cancel_check = kwargs.get("cancel_check")
            entered.set()
            for _ in range(100):
                if cancel_check:
                    cancel_check()
                if release.wait(0.05):
                    break
            raise AssertionError("Expected cancellation")

        with patch("frametrace.pipeline.preprocess_video", side_effect=slow_preprocess):
            st, accepted = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "detector": "pyscenedetect",
            })
            self.assertEqual(st, 202)
            self.assertTrue(entered.wait(5.0))
            cst, _ = self.request("POST", f"/api/pipeline/{accepted['task']['id']}/cancel", {})
            self.assertEqual(cst, 200)
            release.set()
            task = self._wait_pipeline(accepted["task"]["id"])

        self.assertEqual(task["status"], "cancelled")
        staging = self.root / ".frametrace-analysis-staging"
        if staging.exists():
            self.assertEqual(list(staging.iterdir()), [])

    def test_concurrent_cloud_m4_pipelines_and_latest_report_id(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        bid1 = self._seed_downloaded_bookmark("conc0000001", with_audio=False)
        bid2 = self._seed_downloaded_bookmark("conc0000002", with_audio=False)
        p_flash = self._create_provider(name="DeepSeek Flash", model="deepseek-flash", supports_vision=True, is_default=True)

        # Warm M2 preprocess on both bookmarks so GPU lock is not needed for M4
        for bid in (bid1, bid2):
            st, acc = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "detector": "pyscenedetect",
            })
            self.assertEqual(st, 202, acc)
            self.assertEqual(self._wait_pipeline(acc["task"]["id"])["status"], "completed")

        # Launch two cloud M4 analyses simultaneously -> both MUST accept (202) and overlap!
        self.fake_llm.chat_timestamps.clear()
        self.fake_llm.delay_chat_seconds = 0.35
        try:
            st1, acc1 = self.request("POST", f"/api/library/{bid1}/analyze", {"provider_id": p_flash["id"], "report_language": "en"})
            st2, acc2 = self.request("POST", f"/api/library/{bid2}/analyze", {"provider_id": p_flash["id"], "report_language": "zh"})
            self.assertEqual(st1, 202, acc1)
            self.assertEqual(st2, 202, acc2)
            t1 = self._wait_pipeline(acc1["task"]["id"])
            t2 = self._wait_pipeline(acc2["task"]["id"])
        finally:
            self.fake_llm.delay_chat_seconds = 0.0

        self.assertEqual(t1["status"], "completed", t1)
        self.assertEqual(t2["status"], "completed", t2)
        self.assertEqual(len(self.fake_llm.chat_timestamps), 2)
        (s1, e1), (s2, e2) = sorted(self.fake_llm.chat_timestamps, key=lambda pair: pair[0])
        # Second cloud request started strictly before first finished -> true concurrency!
        self.assertLess(s2, e1)

        for task, lang in ((t1, "en"), (t2, "zh")):
            report = self.request("GET", f"/api/reports/{task['report_id']}")[1]["report"]
            self.assertEqual(task["report_language"], lang)
            self.assertEqual(report["facts"]["report_language"], lang)
            self.assertIn("How a cut" if lang == "en" else "光影拆解", report["title"])

        # Bookmark exposes latest_report_id pointing to the newest report
        st_b, bm1 = self.request("GET", f"/api/library/{bid1}")
        self.assertEqual(st_b, 200)
        self.assertEqual(bm1["item"]["report_count"], 2)
        self.assertEqual(bm1["item"]["latest_report_id"], t1["report_id"])

    def test_m531_skip_transcribe_mode_and_fine_keyframe_interval_reuse(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        bid = self._seed_downloaded_bookmark("silent00001", with_audio=True)
        p_flash = self._create_provider(name="DeepSeek Flash", model="deepseek-flash", supports_vision=True, is_default=True)

        # 1. transcribe_mode="none" must skip M3 completely without invoking transcribe_video
        with patch("frametrace.pipeline.transcribe_video", side_effect=AssertionError("should not transcribe")):
            st, acc = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "detector": "pyscenedetect",
                "transcribe_mode": "none",
                "max_keyframe_interval": 10.0,
            })
            self.assertEqual(st, 202, acc)
            t1 = self._wait_pipeline(acc["task"]["id"])
        self.assertEqual(t1["status"], "completed", t1)
        self.assertEqual(t1["steps"]["preprocess"], "completed")
        self.assertEqual(t1["steps"]["transcribe"], "skipped")
        rep1 = self.request("GET", f"/api/reports/{t1['report_id']}")[1]["report"]
        self.assertEqual(rep1["facts"]["transcript_status"], "skipped_by_user")

        # 2. Requesting finer max_keyframe_interval=5.0 re-runs preprocess (does not reuse 10s cache)
        st2, acc2 = self.request("POST", f"/api/library/{bid}/analyze", {
            "provider_id": p_flash["id"],
            "detector": "pyscenedetect",
            "transcribe_mode": "none",
            "max_keyframe_interval": 5.0,
        })
        self.assertEqual(st2, 202, acc2)
        t2 = self._wait_pipeline(acc2["task"]["id"])
        self.assertEqual(t2["status"], "completed", t2)
        self.assertEqual(t2["steps"]["preprocess"], "completed")
        self.assertEqual(t2["steps"]["transcribe"], "skipped")

        # 3. Requesting coarser 10.0s after 5.0s reuses existing 5.0s preprocess cleanly
        st3, acc3 = self.request("POST", f"/api/library/{bid}/analyze", {
            "provider_id": p_flash["id"],
            "detector": "auto",
            "transcribe_mode": "none",
            "max_keyframe_interval": 10.0,
        })
        self.assertEqual(st3, 202, acc3)
        t3 = self._wait_pipeline(acc3["task"]["id"])
        self.assertEqual(t3["status"], "completed", t3)
        self.assertEqual(t3["steps"]["preprocess"], "reused")
        self.assertEqual(t3["steps"]["transcribe"], "skipped")

    def test_m532_hd_frame_width_reuse_and_failure_diagnostic_log(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        bid = self._seed_downloaded_bookmark("hd532000001", with_audio=False)
        p_mm = self._create_provider(
            name="MiniMax M4",
            model="MiniMax-M4",
            supports_vision=True,
            thinking_enabled=True,
            is_default=True,
        )

        # 1. Initial standard run (1280px)
        st1, acc1 = self.request("POST", f"/api/library/{bid}/analyze", {
            "provider_id": p_mm["id"],
            "detector": "pyscenedetect",
            "transcribe_mode": "none",
            "max_frame_width": 1280,
            "reasoning_effort": "high",
        })
        self.assertEqual(st1, 202, acc1)
        t1 = self._wait_pipeline(acc1["task"]["id"])
        self.assertEqual(t1["status"], "completed", t1)
        self.assertEqual(t1["steps"]["preprocess"], "completed")

        # 2. Requesting higher max_frame_width=1920 forces preprocess rerun (does not reuse 1280px cache)
        seen_widths: list[int] = []
        from frametrace import preprocess as prep_mod
        real_preprocess_video = prep_mod.preprocess_video

        def spy_preprocess(*args, **kwargs):
            seen_widths.append(int(kwargs.get("max_width", 1280)))
            return real_preprocess_video(*args, **kwargs)

        with patch("frametrace.pipeline.preprocess_video", side_effect=spy_preprocess):
            st2, acc2 = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_mm["id"],
                "detector": "auto",
                "transcribe_mode": "none",
                "max_frame_width": 1920,
                "reasoning_effort": "xhigh",
            })
            self.assertEqual(st2, 202, acc2)
            t2 = self._wait_pipeline(acc2["task"]["id"])
        self.assertEqual(t2["status"], "completed", t2)
        self.assertEqual(t2["steps"]["preprocess"], "completed")
        self.assertEqual(seen_widths, [1920])
        rep2 = self.request("GET", f"/api/reports/{t2['report_id']}")[1]["report"]
        self.assertEqual(rep2["facts"]["model_options"]["reasoning_effort"], "xhigh")

        # 3. Subsequent standard 1280px request cleanly reuses the 1920px preprocess
        st3, acc3 = self.request("POST", f"/api/library/{bid}/analyze", {
            "provider_id": p_mm["id"],
            "detector": "auto",
            "transcribe_mode": "none",
            "max_frame_width": 1280,
        })
        self.assertEqual(st3, 202, acc3)
        t3 = self._wait_pipeline(acc3["task"]["id"])
        self.assertEqual(t3["status"], "completed", t3)
        self.assertEqual(t3["steps"]["preprocess"], "reused")

        # 4. Failure writes secret-free diagnostic JSONL entry to data/analysis_errors.log
        self.fake_llm.force_status = 502
        try:
            st4, acc4 = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_mm["id"],
                "detector": "auto",
                "transcribe_mode": "none",
                "reasoning_effort": "xhigh",
            })
            self.assertEqual(st4, 202, acc4)
            t4 = self._wait_pipeline(acc4["task"]["id"])
        finally:
            self.fake_llm.force_status = None

        self.assertEqual(t4["status"], "failed", t4)
        err_log = self.root / "analysis_errors.log"
        self.assertTrue(err_log.exists(), "Expected data/analysis_errors.log to be written on failure")
        raw_log = err_log.read_text(encoding="utf-8")
        self.assertNotIn("sk-", raw_log)
        entries = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
        self.assertGreaterEqual(len(entries), 1)
        last = entries[-1]
        self.assertEqual(last["bookmark_id"], bid)
        self.assertEqual(last["model"], "MiniMax-M4")
        self.assertEqual(last["reasoning_effort"], "xhigh")
        self.assertEqual(last["error_code"], "http_error")
        self.assertIn("502", last["message"])

    def test_m55_pipeline_video_proxy_transcode_and_web_search_e2e(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        from frametrace.preprocess import build_analysis_video_proxy

        bid = self._seed_downloaded_bookmark("m55vid00001", with_audio=True)
        # Verify FFmpeg proxy builder also handles forced re-encode cleanly when max_width < source width
        _, _, src_mp4 = self.server.store.bookmark_download_media(bid)
        proxy_out = self.root / "proxy-check" / "small-proxy.mp4"
        built = build_analysis_video_proxy(
            src_mp4,
            proxy_out,
            workspace=self.server.workspace,
            width=1920,
            video_codec="hevc",
            has_audio=True,
            max_width=640,
            max_fps=24,
        )
        self.assertEqual(built, proxy_out.resolve())
        self.assertTrue(built.is_file() and built.stat().st_size > 512)

        # End-to-end pipeline with MiniMax-M4 compatible video_url + DeepSeek /v1/tools/search enabled
        p_ds = self._create_provider(name="DeepSeek Search", model="deepseek-flash", supports_vision=True, is_default=False)
        p_mm = self._create_provider(name="MiniMax Video", model="MiniMax-M4", supports_vision=True, thinking_enabled=True, is_default=True)
        self.assertTrue(p_ds["id"])

        self.fake_llm.search_results = [{
            "rerank_score": 2.2,
            "title": "Motion Graphics Easing & Audio Sync Study",
            "url": "https://example.org/motion-sync",
            "summary": "Analysis of exponential ease-out curves synchronized to sub-bass transients.",
        }]
        try:
            st, acc = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_mm["id"],
                "detector": "pyscenedetect",
                "transcribe_mode": "none",
                "vision_mode": "native_video",
                "web_search": True,
                "reasoning_effort": "medium",
            })
            self.assertEqual(st, 202, acc)
            done = self._wait_pipeline(acc["task"]["id"])
        finally:
            self.fake_llm.search_results = None

        self.assertEqual(done["status"], "completed", done)
        rep = self.request("GET", f"/api/reports/{done['report_id']}")[1]["report"]
        self.assertTrue(rep["facts"].get("native_video_used"))
        self.assertEqual(rep["facts"]["model_options"]["vision_mode"], "native_video")
        self.assertEqual(rep["facts"]["model_options"]["web_search"], True)
        self.assertEqual(rep["facts"]["web_sources"][0]["url"], "https://example.org/motion-sync")

    def test_auto_transcribe_mode_preserves_silent_skip_and_non_speech_mode_on_reanalyze(self):
        if not self.server.preprocess.capabilities()["preprocess"]:
            self.skipTest("M2 preprocess environment not ready")

        bid = self._seed_downloaded_bookmark("autotr00001", with_audio=True)
        p_flash = self._create_provider(name="DeepSeek Flash", model="deepseek-flash", supports_vision=True, is_default=True)

        # 1. First analysis runs in silent mode (transcribe_mode="none")
        with patch("frametrace.pipeline.transcribe_video", side_effect=AssertionError("should not transcribe on none")):
            st1, acc1 = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "detector": "pyscenedetect",
                "transcribe_mode": "none",
            })
            self.assertEqual(st1, 202, acc1)
            t1 = self._wait_pipeline(acc1["task"]["id"])
        self.assertEqual(t1["status"], "completed", t1)
        self.assertEqual(t1["steps"]["transcribe"], "skipped")

        # 2. Re-analysis with transcribe_mode="auto" preserves prior silent skip without running Whisper
        with patch("frametrace.pipeline.transcribe_video", side_effect=AssertionError("should preserve silent skip on auto")):
            st2, acc2 = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "transcribe_mode": "auto",
            })
            self.assertEqual(st2, 202, acc2)
            t2 = self._wait_pipeline(acc2["task"]["id"])
        self.assertEqual(t2["status"], "completed", t2)
        self.assertEqual(t2["steps"]["preprocess"], "reused")
        self.assertEqual(t2["steps"]["transcribe"], "skipped")
        rep2 = self.request("GET", f"/api/reports/{t2['report_id']}")[1]["report"]
        self.assertEqual(rep2["facts"]["transcript_status"], "skipped_by_user")

        # 3. Seed a non-speech ("vocal_sep", "ja") transcript and verify transcribe_mode="auto" reuses it verbatim
        dl = self.server.store.get_download(self.server.store.get(bid)["url"])
        self.server.store.save_transcript(bid, {
            "download_task_id": dl["id"],
            "media_relpath": dl["files"][0],
            "media_sha256": rep2["media_sha256"],
            "duration_seconds": 4.0,
            "has_audio": True,
            "status": "completed",
            "language": "ja",
            "language_probability": 0.98,
            "engine": "faster-whisper",
            "model": "large-v3-turbo",
            "mode": "vocal_sep",
            "device": "cuda",
            "compute_type": "float16",
            "config": {"requested_language": "ja"},
            "segments": [{"start_seconds": 0.2, "end_seconds": 2.5, "text": "夜の光"}],
        })
        with patch("frametrace.pipeline.transcribe_video", side_effect=AssertionError("should reuse vocal_sep transcript on auto")):
            st3, acc3 = self.request("POST", f"/api/library/{bid}/analyze", {
                "provider_id": p_flash["id"],
                "transcribe_mode": "auto",
            })
            self.assertEqual(st3, 202, acc3)
            t3 = self._wait_pipeline(acc3["task"]["id"])
        self.assertEqual(t3["status"], "completed", t3)
        self.assertEqual(t3["steps"]["transcribe"], "reused")
        rep3 = self.request("GET", f"/api/reports/{t3['report_id']}")[1]["report"]
        self.assertEqual(rep3["facts"]["transcript_mode"], "vocal_sep")
        self.assertEqual(rep3["facts"]["transcript_language"], "ja")


if __name__ == "__main__":
    unittest.main()
