import http.client
import json
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from frametrace.downloads import find_ffmpeg
from frametrace.preprocess import find_ffprobe
from frametrace.storage import LibraryStore
from frametrace.transcribe import TranscribeError, normalize_segments
from server import create_server
from tests.helpers import video, workspace_temp


def _make_clip(ffmpeg: Path, output: Path, *, with_audio: bool = True, duration: float = 3.0) -> None:
    cmd = [str(ffmpeg), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=navy:s=320x180:r=24:d={duration}"]
    if with_audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}", "-map", "0:v", "-map", "1:a", "-c:a", "aac"])
    else:
        cmd.extend(["-map", "0:v", "-an"])
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(output)])
    subprocess.run(cmd, check=True, capture_output=True, timeout=30)


class TranscribeUnitTests(unittest.TestCase):
    def test_vocal_dependencies_are_separate_and_health_never_loads_models(self):
        from frametrace import transcribe as tr
        from scripts import setup_local_ai as setup

        self.assertTrue(any(pkg.startswith("audioread") for pkg in setup.M2_M3_COMMON_PACKAGES))
        with workspace_temp("分离 依赖-") as tmp:
            root = Path(tmp)
            py = root / "python"
            py.touch()
            (root / "faster_whisper").mkdir()
            manager = tr.TranscribeManager(root, None, root, ffmpeg=py,
                                           analysis_python=py, analysis_site_packages=[root])
            with patch.object(tr, "find_analysis_runtime", return_value=(py, [root])), \
                    patch.object(tr, "find_ffprobe", return_value=py), \
                    patch.object(subprocess, "Popen", side_effect=AssertionError("health launched a worker")):
                for entry in tr._VOCAL_FILES:
                    if not entry.startswith("audioread/"):
                        (root / entry).parent.mkdir(parents=True, exist_ok=True)
                        (root / entry).touch()
                for expected in (False, True):
                    if expected:
                        (root / "audioread").mkdir()
                        (root / "audioread/__init__.py").touch()
                    for caps in (manager.capabilities(), tr.transcribe_capabilities(root, ffmpeg=py)):
                        self.assertTrue(caps["transcribe"])
                        self.assertEqual(caps["vocal_separation"], expected)

    def test_setup_check_chinese_under_legacy_pipe_encoding(self):
        import os
        import sys
        from scripts import setup_local_ai as setup
        with workspace_temp("缺少组件-") as tmp, \
                patch.dict(os.environ, PYTHONIOENCODING="gbk"), \
                patch.object(setup, "_venv_python_path", return_value=Path(sys.executable)):
            # A module in the isolated cwd simulates the missing dependency on every host.
            (Path(tmp) / "audioread.py").write_text("raise ImportError()", encoding="utf-8")
            ok, missing = setup._check_analysis_components(Path(tmp), Path(tmp))
            self.assertFalse(ok)
            self.assertIn("audioread 音频读取", missing)

    def test_normalize_segments_clamps_sorts_and_drops_empty(self):
        raw = [
            {"start_seconds": 4.0, "end_seconds": 12.0, "text": "  第二句  "},
            {"start_seconds": -1.0, "end_seconds": 3.5, "text": "第一句"},
            {"start_seconds": 1.0, "end_seconds": 2.0, "text": "   "},
        ]
        cleaned = normalize_segments(raw, 8.0)
        self.assertEqual(len(cleaned), 2)
        self.assertEqual((cleaned[0]["start_seconds"], cleaned[0]["end_seconds"], cleaned[0]["text"]), (0.0, 3.5, "第一句"))
        self.assertEqual((cleaned[1]["start_seconds"], cleaned[1]["end_seconds"], cleaned[1]["text"]), (4.0, 8.0, "第二句"))

    def test_auto_cuda_fallback_only_checks_cache_after_final_failure(self):
        import hashlib
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock
        from frametrace import local_ai, transcribe_worker

        spec = (("tokenizer.json", 4, hashlib.sha256(b"good").hexdigest()),)
        for cpu_ok in (True, False):
            with self.subTest(cpu_ok=cpu_ok), workspace_temp("tr-fallback-") as tmp:
                cache = Path(tmp) / "whisper"
                model = cache / local_ai.LARGE_V3_TURBO_FLAT_DIR
                model.mkdir(parents=True)
                (model / "tokenizer.json").write_bytes(b"good" if cpu_ok else b"bad!")
                clip = Path(tmp) / "clip.mp4"
                clip.touch()
                cpu = Mock()
                cpu.transcribe.return_value = (
                    iter([SimpleNamespace(start=0, end=1, text="hello")]),
                    SimpleNamespace(language="en", language_probability=1.0),
                )
                load = Mock(side_effect=[RuntimeError("CUDA"), cpu if cpu_ok else ValueError("CPU")])
                with patch.dict(sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=load)}), \
                     patch.object(transcribe_worker, "_register_cuda_dlls"), \
                     patch.object(transcribe_worker, "_select_whisper_device", return_value=("cuda", "float16", None)), \
                     patch.object(transcribe_worker, "_decode_audio_16k_f32", return_value=[]), \
                     patch.object(local_ai, "LARGE_V3_TURBO_FILES", spec), \
                     patch.object(local_ai, "verify_whisper_model_integrity", wraps=local_ai.verify_whisper_model_integrity) as verify:
                    result = transcribe_worker._run_transcribe({
                        "video_path": str(clip), "device": "auto", "whisper_cache_dir": str(cache),
                    })
                    self.assertEqual([c.kwargs["device"] for c in load.call_args_list], ["cuda", "cpu"])
                    self.assertEqual(result["ok"], cpu_ok, result)
                    if cpu_ok:
                        verify.assert_not_called()
                        self.assertEqual(result["segments"][0]["text"], "hello")
                        self.assertEqual(result["fallback_reason"], "cuda_init_failed:RuntimeError")
                        self.assertEqual(local_ai.resolve_cached_whisper_model(cache), model.resolve())
                    else:
                        verify.assert_called_once_with(cache, "large-v3-turbo")
                        self.assertIn("tokenizer.json", result["message"])
                        self.assertIsNone(local_ai.resolve_cached_whisper_model(cache))

    def test_vad_starvation_auto_retries_without_vad(self):
        import sys
        from types import ModuleType, SimpleNamespace
        from frametrace import transcribe_worker

        class _FakeWave:
            def __len__(self):
                return 16000 * 60  # 60s audio

            def __pow__(self, _exp):
                return SimpleNamespace(mean=lambda: 0.01)  # RMS = 0.10

        calls = []

        class _FakeWhisperModel:
            def __init__(self, *_a, **_kw):
                pass

            def transcribe(self, _wave, **kwargs):
                calls.append(kwargs)
                if kwargs.get("vad_filter"):
                    segs = [SimpleNamespace(start=2.0, end=3.5, text="想干什么", no_speech_prob=0.1, avg_logprob=-0.3)]
                    info = SimpleNamespace(language="zh", language_probability=0.81)
                    return iter(segs), info
                segs = [
                    SimpleNamespace(start=0.0, end=5.0, text="第一句完整台词", no_speech_prob=0.1, avg_logprob=-0.2),
                    SimpleNamespace(start=5.5, end=12.0, text="第二句完整台词", no_speech_prob=0.1, avg_logprob=-0.2),
                    SimpleNamespace(start=12.5, end=20.0, text="第三句完整台词", no_speech_prob=0.1, avg_logprob=-0.2),
                ]
                info = SimpleNamespace(language="zh", language_probability=0.96)
                return iter(segs), info

        fake_fw = ModuleType("faster_whisper")
        fake_fw.WhisperModel = _FakeWhisperModel

        with workspace_temp("tr-vad-") as tmp:
            fake_vid = Path(tmp) / "clip.mp4"
            fake_vid.write_bytes(b"fake")
            with patch.dict(sys.modules, {"faster_whisper": fake_fw}), \
                 patch.object(transcribe_worker, "_register_cuda_dlls"), \
                 patch.object(transcribe_worker, "_select_whisper_device", return_value=("cuda", "float16", None)), \
                 patch.object(transcribe_worker, "_decode_audio_16k_f32", return_value=_FakeWave()), \
                 patch("frametrace.local_ai.resolve_cached_whisper_model", return_value=Path(tmp)):
                res = transcribe_worker._run_transcribe({"video_path": str(fake_vid), "mode": "speech"})

        self.assertTrue(res["ok"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0]["vad_filter"])
        self.assertFalse(calls[1]["vad_filter"])
        self.assertFalse(calls[1]["condition_on_previous_text"])
        self.assertEqual(len(res["segments"]), 3)
        self.assertFalse(res["vad_filter"])
        self.assertEqual(res["fallback_reason"], "vad_starved_no_vad_retry")
        self.assertAlmostEqual(res["language_probability"], 0.96)


class TranscribeStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("transcribe-store-")
        self.root = Path(self.temp.name)
        self.store = LibraryStore(self.root / "frametrace.db", self.root / "downloads", self.root / "analysis")
        self.item, _ = self.store.save(video())

    def tearDown(self):
        self.temp.cleanup()

    def _payload(self, *, status: str = "completed", mode: str = "speech", segments=None) -> dict:
        if segments is None:
            segments = [{"start_seconds": 0.5, "end_seconds": 2.5, "text": "测试旁白一"},
                        {"start_seconds": 3.0, "end_seconds": 5.0, "text": "Test line two"}] if status == "completed" else []
        return {
            "download_task_id": "a" * 32,
            "media_relpath": "clip.mp4",
            "media_sha256": "b" * 64,
            "duration_seconds": 6.0,
            "has_audio": status != "skipped_no_audio",
            "status": status,
            "language": "zh" if status == "completed" else "",
            "language_probability": 0.96 if status == "completed" else None,
            "engine": "faster-whisper",
            "model": "large-v3-turbo",
            "mode": mode,
            "device": "cuda" if status == "completed" else "none",
            "compute_type": "float16" if status == "completed" else "",
            "config": {"vad_filter": mode != "music"},
            "segments": segments,
        }

    def test_save_reopen_replace_skip_states_and_cascade(self):
        saved = self.store.save_transcript(self.item["id"], self._payload())
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["segment_count"], 2)
        self.assertEqual(saved["language"], "zh")
        self.assertIn("测试旁白一", saved["full_text"])
        self.assertEqual(len(saved["segments"]), 2)

        reopened = LibraryStore(self.root / "frametrace.db", self.root / "downloads", self.root / "analysis")
        bm = reopened.get(self.item["id"])
        self.assertTrue(bm["transcribed"])
        self.assertEqual(bm["transcript"]["segment_count"], 2)
        self.assertNotIn("full_text", bm["transcript"])

        # Re-transcribe in vocal_sep mode preserves created_at and replaces segments
        updated = reopened.save_transcript(self.item["id"], self._payload(
            mode="vocal_sep",
            segments=[{"start_seconds": 1.0, "end_seconds": 4.0, "text": "分离后的歌词"}],
        ))
        self.assertEqual(updated["created_at"], saved["created_at"])
        self.assertEqual(updated["mode"], "vocal_sep")
        self.assertEqual(updated["segment_count"], 1)
        self.assertEqual(updated["segments"][0]["text"], "分离后的歌词")

        # Skipped states allowed with empty segments
        skipped = reopened.save_transcript(self.item["id"], self._payload(status="skipped_no_speech", segments=[]))
        self.assertEqual(skipped["status"], "skipped_no_speech")
        self.assertEqual(skipped["segments"], [])

        # Cascade delete removes both media_transcripts and segments
        self.assertTrue(reopened.delete(self.item["id"]))
        with reopened._connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM media_transcripts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM segments").fetchone()[0], 0)

    def test_save_rejects_inconsistent_status_and_segments(self):
        with self.assertRaises(ValueError):
            self.store.save_transcript(self.item["id"], self._payload(status="completed", segments=[]))
        with self.assertRaises(ValueError):
            self.store.save_transcript(
                self.item["id"],
                self._payload(status="skipped_no_audio", segments=[{"start_seconds": 0.0, "end_seconds": 1.0, "text": "x"}]),
            )
        with self.assertRaises(ValueError):
            self.store.save_transcript(self.item["id"], self._payload(mode="invalid_mode"))


class TranscribeApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("transcribe-api-")
        self.root = Path(self.temp.name)
        self.server = create_server(port=0, data_dir=self.root, tool_path=None, ui="auto")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        req_headers = dict(headers or {})
        if body is not None:
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            ctype = resp.getheader("Content-Type", "")
            payload = json.loads(raw) if "application/json" in ctype and raw else raw
            return resp.status, dict(resp.getheaders()), payload
        finally:
            conn.close()

    def _wait_task(self, task_id: str, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st, _, data = self.request("GET", f"/api/transcribe/{task_id}")
            self.assertEqual(st, 200)
            task = data["task"]
            if task["status"] in ("completed", "failed", "cancelled"):
                return task
            time.sleep(0.05)
        self.fail(f"Transcribe task {task_id} timed out")

    def test_guards_silent_fast_skip_modes_rerun_failure_and_cancel(self):
        ffmpeg = find_ffmpeg()
        ffprobe = find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("FFmpeg/FFprobe not installed")

        # Health & /api/analyze remain honest
        self.assertEqual(self.request("POST", "/api/analyze", {"url": video()["url"]})[0], 501)
        health = self.request("GET", "/api/health")[2]
        self.assertFalse(health["capabilities"]["analysis"])
        self.assertFalse(health["capabilities"]["reports"])
        self.assertIn("transcribe", health["capabilities"])
        self.assertIn("vocal_separation", health["capabilities"])

        # Cross-site / foreign origin blocked
        self.assertEqual(self.request("GET", "/api/transcribe", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("POST", "/api/library/1/transcript", {}, headers={"Origin": "https://evil.example"})[0], 403)

        b_silent = self.request("POST", "/api/library", video("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))[2]["item"]
        b_voiced = self.request("POST", "/api/library", video("https://vimeo.com/12345678", source="vimeo"))[2]["item"]

        # Undownloaded -> 409; missing -> 404; invalid args -> 400
        self.assertEqual(self.request("POST", f"/api/library/{b_voiced['id']}/transcript", {})[0], 409)
        self.assertEqual(self.request("POST", "/api/library/999999/transcript", {})[0], 404)
        self.assertEqual(self.request("POST", f"/api/library/{b_silent['id']}/transcript", {"mode": "bad"})[0], 400)
        self.assertEqual(self.request("POST", f"/api/library/{b_silent['id']}/transcript", {"language": "english"})[0], 400)
        self.assertEqual(self.request("POST", f"/api/library/{b_silent['id']}/transcript", {"extra": 1})[0], 400)

        dl_dir = self.root / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        silent_mp4 = dl_dir / "silent.mp4"
        voiced_mp4 = dl_dir / "voiced.mp4"
        _make_clip(ffmpeg, silent_mp4, with_audio=False, duration=2.0)
        _make_clip(ffmpeg, voiced_mp4, with_audio=True, duration=3.0)
        self.server.store.record_download(b_silent["url"], "1" * 32, ["silent.mp4"])
        self.server.store.record_download(b_voiced["url"], "2" * 32, ["voiced.mp4"])

        fake_caps = {"ffmpeg": True, "faster_whisper": True, "vocal_separation": True, "transcribe": True}

        # 1) Silent video skips cleanly BEFORE invoking worker
        with patch.object(self.server.transcribe, "capabilities", return_value=fake_caps), \
             patch("frametrace.transcribe.run_transcribe_worker", side_effect=AssertionError("worker must not run for silent video")):
            st, _, started = self.request("POST", f"/api/library/{b_silent['id']}/transcript", {})
            self.assertEqual(st, 202)
            done = self._wait_task(started["task"]["id"])
            self.assertEqual(done["status"], "completed")
            self.assertEqual(done["transcript_status"], "skipped_no_audio")
            self.assertEqual(done["segment_count"], 0)
        got_silent = self.request("GET", f"/api/library/{b_silent['id']}/transcript")[2]
        self.assertTrue(got_silent["transcribed"])
        self.assertEqual(got_silent["transcript"]["status"], "skipped_no_audio")
        self.assertEqual(got_silent["transcript"]["segments"], [])

        # 2) Voiced clip: speech -> reuse -> vocal_sep force rerun -> failed rerun preserves prior result
        speech_out = {
            "ok": True, "engine": "faster-whisper", "model": "large-v3-turbo",
            "device": "cuda", "compute_type": "float16", "language": "zh", "language_probability": 0.98,
            "vad_filter": True, "vocal_separated": False,
            "segments": [{"start_seconds": 0.2, "end_seconds": 2.4, "text": "这是一段旁白"}],
        }
        vocal_out = {
            "ok": True, "engine": "faster-whisper", "model": "large-v3-turbo",
            "device": "cuda", "compute_type": "float16", "language": "zh", "language_probability": 0.95,
            "vad_filter": True, "vocal_separated": True, "vocal_model": "model_bs_roformer",
            "segments": [{"start_seconds": 0.1, "end_seconds": 2.8, "text": "这是人声分离后的 MV 歌词"}],
        }
        with patch.object(self.server.transcribe, "capabilities", return_value=fake_caps), \
             patch("frametrace.transcribe.run_transcribe_worker", return_value=speech_out):
            st, _, t1 = self.request("POST", f"/api/library/{b_voiced['id']}/transcript", {})
            self.assertEqual(st, 202)
            done1 = self._wait_task(t1["task"]["id"])
            self.assertEqual(done1["status"], "completed")
            self.assertEqual(done1["segment_count"], 1)

            # Reuse without force
            st_reuse, _, reused = self.request("POST", f"/api/library/{b_voiced['id']}/transcript", {})
            self.assertEqual(st_reuse, 200)
            self.assertTrue(reused["task"]["reused"])

        with patch.object(self.server.transcribe, "capabilities", return_value=fake_caps), \
             patch("frametrace.transcribe.run_transcribe_worker", return_value=vocal_out):
            st, _, t2 = self.request("POST", f"/api/library/{b_voiced['id']}/transcript", {"mode": "vocal_sep", "force": True})
            self.assertEqual(st, 202)
            done2 = self._wait_task(t2["task"]["id"])
            self.assertEqual(done2["status"], "completed")
        tr = self.request("GET", f"/api/library/{b_voiced['id']}/transcript")[2]["transcript"]
        self.assertEqual(tr["mode"], "vocal_sep")
        self.assertTrue(tr["config"]["vocal_separated"])
        self.assertEqual(tr["segments"][0]["text"], "这是人声分离后的 MV 歌词")

        # Failed rerun must keep previous valid transcript intact
        with patch.object(self.server.transcribe, "capabilities", return_value=fake_caps), \
             patch("frametrace.transcribe.run_transcribe_worker", side_effect=TranscribeError("模拟模型故障", "transcribe_failed")):
            st, _, t_fail = self.request("POST", f"/api/library/{b_voiced['id']}/transcript", {"mode": "music", "force": True})
            self.assertEqual(st, 202)
            failed = self._wait_task(t_fail["task"]["id"])
            self.assertEqual(failed["status"], "failed")
        tr_after_fail = self.request("GET", f"/api/library/{b_voiced['id']}/transcript")[2]["transcript"]
        self.assertEqual(tr_after_fail["segments"][0]["text"], "这是人声分离后的 MV 歌词")

        # Cancel cleans staging directory
        entered = threading.Event()
        def slow_worker(*args, cancel_check=None, **kwargs):
            entered.set()
            for _ in range(100):
                if cancel_check:
                    cancel_check()
                time.sleep(0.02)
            return speech_out

        with patch.object(self.server.transcribe, "capabilities", return_value=fake_caps), \
             patch("frametrace.transcribe.run_transcribe_worker", side_effect=slow_worker):
            st, _, tc = self.request("POST", f"/api/library/{b_voiced['id']}/transcript", {"mode": "music", "force": True})
            self.assertEqual(st, 202)
            self.assertTrue(entered.wait(timeout=5))
            st_ack, _, ack = self.request("POST", f"/api/transcribe/{tc['task']['id']}/cancel", {})
            self.assertEqual(st_ack, 200)
            self.assertIn(ack["task"]["status"], ("cancelling", "cancelled"))
            final = self._wait_task(tc["task"]["id"])
            self.assertEqual(final["status"], "cancelled")
        staging = self.root / ".frametrace-transcribe-staging"
        if staging.exists():
            self.assertEqual(list(staging.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
