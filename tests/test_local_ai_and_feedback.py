"""Isolated unit and loopback integration tests for FrameTrace 1.1.7 (issues 01-05)."""
from __future__ import annotations

import hashlib
import http.client
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

from frametrace import local_ai
from frametrace.local_ai import (
    LARGE_V3_TURBO_FILES,
    LocalAIConfigStore,
    LocalAIError,
    LocalAIManager,
    _DownloadCancelled,
    download_whisper_model,
    resolve_cached_vocal_model,
    resolve_cached_whisper_model,
    verify_whisper_model_integrity,
)
from frametrace.tools import ToolError
from frametrace.preprocess import (
    _run_owned_subprocess,
    analysis_capabilities,
    find_ffprobe,
    preprocess_missing_message,
)
from frametrace.transcribe import transcribe_missing_message
from frametrace.transcribe_worker import PROGRESS_PREFIX, _emit_progress
from server import WORKSPACE, create_server
from tests.helpers import workspace_temp


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._buf = io.BytesIO(body)
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class DiagnosticsAndFFprobeTests(unittest.TestCase):
    def test_find_ffprobe_prefers_sibling_then_tools_and_path(self):
        with workspace_temp("ffprobe-fallback-") as tmp:
            root = Path(tmp)
            tools_dir = root / "tools"
            tools_dir.mkdir(parents=True)
            sep_bin = root / "separate_bin"
            sep_bin.mkdir(parents=True)
            exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
            probe_name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"

            ffmpeg_file = sep_bin / exe_name
            ffmpeg_file.write_bytes(b"fake-ffmpeg")
            self.assertIsNone(find_ffprobe(ffmpeg_file, workspace=root, path=""))

            # Fallback to tools/ffprobe
            tools_probe = tools_dir / probe_name
            tools_probe.write_bytes(b"fake-ffprobe-tools")
            found = find_ffprobe(ffmpeg_file, workspace=root, path="")
            self.assertEqual(found, tools_probe.resolve())

            # Sibling always takes precedence over tools/
            sibling_probe = sep_bin / probe_name
            sibling_probe.write_bytes(b"fake-ffprobe-sibling")
            found_sib = find_ffprobe(ffmpeg_file, workspace=root, path="")
            self.assertEqual(found_sib, sibling_probe.resolve())

            # PATH fallback when tools/ is absent
            tools_probe.unlink()
            sibling_probe.unlink()
            path_dir = root / "on_path"
            path_dir.mkdir()
            path_probe = path_dir / probe_name
            path_probe.write_bytes(b"fake-ffprobe-path")
            found_path = find_ffprobe(ffmpeg_file, workspace=root, path=str(path_dir))
            self.assertEqual(found_path, path_probe.resolve())

    def test_missing_messages_distinguish_ffmpeg_ffprobe_venv_and_engines(self):
        with workspace_temp("diag-msgs-") as tmp:
            ws = Path(tmp)
            msg = preprocess_missing_message(
                {"ffmpeg": False, "ffmpeg_bin": False, "ffprobe": False, "scene_detect": False},
                workspace=ws,
            )
            self.assertIn("FFmpeg 与 FFprobe", msg)

            msg_probe = preprocess_missing_message(
                {"ffmpeg": False, "ffmpeg_bin": True, "ffprobe": False, "scene_detect": False},
                workspace=ws,
            )
            self.assertIn("已检测到 FFmpeg", msg_probe)
            self.assertIn("FFprobe", msg_probe)

            msg_venv = preprocess_missing_message(
                {"ffmpeg": True, "ffmpeg_bin": True, "ffprobe": True, "scene_detect": False},
                workspace=ws,
            )
            self.assertIn("FFmpeg 已就绪", msg_venv)
            self.assertIn("tools/analysis/.venv", msg_venv)

            venv = ws / "tools/analysis/.venv"
            venv.mkdir(parents=True)
            msg_tn = preprocess_missing_message(
                {
                    "ffmpeg": True, "ffmpeg_bin": True, "ffprobe": True,
                    "scene_detect": True, "pyscenedetect": True, "transnetv2": False,
                },
                workspace=ws,
                detector="transnetv2",
            )
            self.assertIn("TransNetV2", msg_tn)

            msg_tr_probe = transcribe_missing_message(
                {"ffmpeg": False, "ffmpeg_bin": True, "ffprobe": False, "faster_whisper": True},
                workspace=ws,
            )
            self.assertIn("FFprobe", msg_tr_probe)

            msg_tr_fw = transcribe_missing_message(
                {"ffmpeg": True, "ffmpeg_bin": True, "ffprobe": True, "faster_whisper": False},
                workspace=ws,
            )
            self.assertIn("faster-whisper", msg_tr_fw)

            msg_tr_sep = transcribe_missing_message(
                {"ffmpeg": True, "ffmpeg_bin": True, "ffprobe": True, "faster_whisper": True, "vocal_separation": False},
                workspace=ws,
                mode="vocal_sep",
            )
            self.assertIn("人声分离", msg_tr_sep)

    def test_analysis_capabilities_exposes_split_media_flags(self):
        with workspace_temp("split-caps-") as tmp:
            ws = Path(tmp)
            exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
            tools_dir = ws / "tools"
            tools_dir.mkdir(parents=True)
            ff = tools_dir / exe_name
            ff.write_bytes(b"fake")
            with patch("frametrace.preprocess.find_ffprobe", return_value=None):
                caps = analysis_capabilities(ws, ffmpeg=ff)
            self.assertTrue(caps["ffmpeg_bin"])
            self.assertFalse(caps["ffprobe"])
            self.assertFalse(caps["ffmpeg"])


class WhisperCacheAndDownloadTests(unittest.TestCase):
    def _write_sparse_turbo_files(self, directory: Path, *, omit: tuple[str, ...] = ()) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for name, expected_size, _ in LARGE_V3_TURBO_FILES:
            if name in omit:
                continue
            target = directory / name
            with target.open("wb") as fh:
                fh.seek(expected_size - 1)
                fh.write(b"\0")

    def test_cache_detection_recognizes_flat_and_hf_snapshot_and_rejects_truncated(self):
        with workspace_temp("whisper-cache-") as tmp:
            cache = Path(tmp) / "whisper"
            flat = cache / "faster-whisper-large-v3-turbo"
            # Missing tokenizer.json must NOT count as cached.
            self._write_sparse_turbo_files(flat, omit=("tokenizer.json",))
            self.assertIsNone(resolve_cached_whisper_model(cache, "large-v3-turbo"))

            # Missing preprocessor_config.json must NOT count as cached.
            cache_no_pre = Path(tmp) / "whisper_no_pre"
            self._write_sparse_turbo_files(
                cache_no_pre / "faster-whisper-large-v3-turbo",
                omit=("preprocessor_config.json",),
            )
            self.assertIsNone(resolve_cached_whisper_model(cache_no_pre, "large-v3-turbo"))

            # Truncated model.bin must NOT count as cached.
            (flat / "model.bin").write_bytes(b"partial")
            self._write_sparse_turbo_files(flat, omit=("model.bin",))
            self.assertIsNone(resolve_cached_whisper_model(cache, "large-v3-turbo"))

            # Complete 5-file flat layout validates exact byte length contract.
            self._write_sparse_turbo_files(flat)
            self.assertEqual(resolve_cached_whisper_model(cache, "large-v3-turbo"), flat.resolve())

            # HF Hub snapshot layout requires all 5 files too.
            cache_hf = Path(tmp) / "whisper_hf"
            snap = cache_hf / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" / "snapshots" / "abc123"
            self._write_sparse_turbo_files(snap, omit=("tokenizer.json",))
            self.assertIsNone(resolve_cached_whisper_model(cache_hf, "large-v3-turbo"))
            self._write_sparse_turbo_files(snap)
            self.assertEqual(resolve_cached_whisper_model(cache_hf, "large-v3-turbo"), snap.resolve())

            # Other model sizes also require non-empty tokenizer.json.
            cache_small = Path(tmp) / "whisper_small"
            small_dir = cache_small / "faster-whisper-small"
            small_dir.mkdir(parents=True)
            (small_dir / "config.json").write_text("{}", encoding="utf-8")
            (small_dir / "vocabulary.json").write_text("{}", encoding="utf-8")
            with (small_dir / "model.bin").open("wb") as fh:
                fh.seek(1_200_000)
                fh.write(b"\0")
            self.assertIsNone(resolve_cached_whisper_model(cache_small, "small"))
            (small_dir / "tokenizer.json").write_text("{}", encoding="utf-8")
            self.assertEqual(resolve_cached_whisper_model(cache_small, "small"), small_dir.resolve())

            # Vocal model check
            sep_dir = Path(tmp) / "audio_separator"
            sep_dir.mkdir(parents=True)
            ckpt = sep_dir / "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
            ckpt.write_bytes(b"tiny")
            self.assertIsNone(resolve_cached_vocal_model(sep_dir))
            with ckpt.open("wb") as fh:
                fh.seek(1_100_000)
                fh.write(b"\0")
            self.assertEqual(resolve_cached_vocal_model(sep_dir), ckpt.resolve())

    def test_concurrent_model_downloads_serialize_and_reuse(self):
        with workspace_temp("whisper-concurrent-") as tmp:
            cache = Path(tmp) / "whisper"
            payload = b"shared-model-bytes-" * 16
            digest = hashlib.sha256(payload).hexdigest()
            spec = (("config.json", len(payload), digest),)
            first_started = threading.Event()
            release_first = threading.Event()
            fetch_count = 0
            fetch_lock = threading.Lock()
            results: list[tuple[Path, str]] = []
            errors: list[BaseException] = []
            waiting_events: list[dict] = []

            class _SlowResponse:
                def __init__(self, body: bytes):
                    self._body = body
                    self._sent = False
                    self.status = 200

                def read(self, n: int = -1) -> bytes:
                    if self._sent:
                        return b""
                    first_started.set()
                    release_first.wait(timeout=5)
                    self._sent = True
                    return self._body

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def fake_opener(_req, _timeout):
                nonlocal fetch_count
                with fetch_lock:
                    fetch_count += 1
                return _SlowResponse(payload)

            def worker(on_prog=None):
                try:
                    results.append(download_whisper_model(
                        cache,
                        source="modelscope",
                        on_progress=on_prog,
                        opener_factory=fake_opener,
                        files=spec,
                    ))
                except BaseException as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=worker)
            t1.start()
            self.assertTrue(first_started.wait(timeout=3))
            t2 = threading.Thread(target=worker, kwargs={"on_prog": waiting_events.append})
            t2.start()
            time.sleep(0.35)
            release_first.set()
            t1.join(timeout=5)
            t2.join(timeout=5)

            self.assertEqual(errors, [])
            self.assertEqual(fetch_count, 1)
            self.assertEqual(len(results), 2)
            self.assertEqual(sorted(src for _, src in results), ["cached", "modelscope"])
            self.assertTrue(any(ev.get("source") == "waiting" for ev in waiting_events))
            target_dir = cache / "faster-whisper-large-v3-turbo"
            self.assertEqual((target_dir / "config.json").read_bytes(), payload)
            self.assertEqual(list(target_dir.glob("*.part")), [])

    def test_download_cleans_stale_parts_and_cancel_beats_network_error(self):
        with workspace_temp("whisper-stale-cancel-") as tmp:
            cache = Path(tmp) / "whisper"
            target_dir = cache / "faster-whisper-large-v3-turbo"
            target_dir.mkdir(parents=True)
            stale_a = target_dir / ".model.bin.1234.abcd1234.part"
            stale_b = target_dir / "config.json.part"
            stale_a.write_bytes(b"leftover-a")
            stale_b.write_bytes(b"leftover-b")

            payload = b"clean-bytes"
            spec = (("config.json", len(payload), hashlib.sha256(payload).hexdigest()),)
            download_whisper_model(
                cache,
                source="modelscope",
                opener_factory=lambda _req, _t: _FakeHTTPResponse(payload),
                files=spec,
            )
            self.assertFalse(stale_a.exists())
            self.assertFalse(stale_b.exists())
            self.assertEqual((target_dir / "config.json").read_bytes(), payload)

            # Cancelling right when a network timeout fires must raise _DownloadCancelled, not LocalAIError.
            cancelled = False

            def cancel_check():
                if cancelled:
                    raise _DownloadCancelled()

            def timeout_after_cancel(_req, _t):
                nonlocal cancelled
                cancelled = True
                raise URLError("timed out during cancel")

            spec2 = (("tokenizer.json", len(payload), hashlib.sha256(payload).hexdigest()),)
            with self.assertRaises(_DownloadCancelled):
                download_whisper_model(
                    cache,
                    source="auto",
                    cancel_check=cancel_check,
                    opener_factory=timeout_after_cancel,
                    files=spec2,
                )

    def test_verify_whisper_model_integrity_detects_same_size_corruption(self):
        with workspace_temp("whisper-corrupt-") as tmp:
            cache = Path(tmp) / "whisper"
            flat = cache / "faster-whisper-large-v3-turbo"
            self._write_sparse_turbo_files(flat)
            # Same-size zeroed files pass fast size check, fail full SHA-256 integrity check.
            self.assertIsNotNone(resolve_cached_whisper_model(cache, "large-v3-turbo"))
            ok, bad = verify_whisper_model_integrity(cache, "large-v3-turbo")
            self.assertFalse(ok)
            self.assertEqual(len(bad), len(LARGE_V3_TURBO_FILES))
            # Once marked corrupted, resolve_cached_whisper_model must return None so Settings shows download button.
            self.assertIsNone(resolve_cached_whisper_model(cache, "large-v3-turbo"))

            # Full recovery flow: valid file is reused (never re-fetched), only corrupted file is re-downloaded.
            good_bytes = b"good-config"
            bad_bytes = b"good-tok!!"
            corrupt_bytes = b"bad-tok!!!"
            assert len(bad_bytes) == len(corrupt_bytes)
            spec = (
                ("config.json", len(good_bytes), hashlib.sha256(good_bytes).hexdigest()),
                ("tokenizer.json", len(bad_bytes), hashlib.sha256(bad_bytes).hexdigest()),
            )
            cache2 = Path(tmp) / "whisper_recover"
            flat2 = cache2 / "faster-whisper-large-v3-turbo"
            flat2.mkdir(parents=True)
            (flat2 / "config.json").write_bytes(good_bytes)
            (flat2 / "tokenizer.json").write_bytes(corrupt_bytes)
            requested: list[str] = []

            def recover_opener(req, _t):
                requested.append(req.full_url)
                if "config.json" in req.full_url:
                    return _FakeHTTPResponse(good_bytes)
                return _FakeHTTPResponse(bad_bytes)

            download_whisper_model(
                cache2,
                source="modelscope",
                opener_factory=recover_opener,
                files=spec,
            )
            self.assertEqual(len(requested), 1)
            self.assertIn("tokenizer.json", requested[0])
            self.assertEqual((flat2 / "tokenizer.json").read_bytes(), bad_bytes)
            self.assertEqual((flat2 / "config.json").read_bytes(), good_bytes)

            # End-to-end marker clear on valid full check
            local_ai.mark_whisper_model_corrupted(cache, flat, ["tokenizer.json"])
            self.assertIsNone(resolve_cached_whisper_model(cache, "large-v3-turbo"))
            local_ai.clear_whisper_model_corrupted(cache)
            self.assertEqual(resolve_cached_whisper_model(cache, "large-v3-turbo"), flat.resolve())

    def test_pipeline_model_download_gating_and_degradation(self):
        with workspace_temp("pipe-dl-gating-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            dl_dir = data_dir / "downloads"
            dl_dir.mkdir()
            media = dl_dir / "demo.mp4"
            media.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 128)
            from frametrace.storage import compute_media_sha256
            media_sha = compute_media_sha256(media)

            srv = create_server(port=0, data_dir=data_dir, tool_path=None)
            try:
                bm, _ = srv.store.save({
                    "url": "https://www.youtube.com/watch?v=gating00001",
                    "title": "Gating Test",
                    "author": "Tester",
                    "duration": 10,
                    "verified": True,
                })
                srv.store.record_download(bm["url"], "a" * 32, ["demo.mp4"], base_dir=str(dl_dir))
                prov = srv.ai_providers.create({
                    "name": "Local",
                    "base_url": "http://127.0.0.1:11434/v1",
                    "model": "test-model",
                    "supports_vision": True,
                    "is_default": True,
                })

                def wait_task(tid: str) -> dict:
                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline:
                        t = srv.pipeline.get(tid)
                        if t and t["status"] in ("completed", "failed", "cancelled"):
                            return t
                        time.sleep(0.02)
                    raise AssertionError("pipeline task timed out")

                def make_prep(has_audio: bool) -> dict:
                    return {
                        "media_sha256": media_sha,
                        "duration_seconds": 10.0,
                        "width": 1280,
                        "height": 720,
                        "fps": 30.0,
                        "video_codec": "h264",
                        "audio_codec": "aac" if has_audio else "",
                        "has_audio": has_audio,
                        "detector": "pyscenedetect_content",
                        "detector_config": {"max_keyframe_interval": 10.0, "max_frame_width": 1280},
                        "shots": [{"index": 1, "start_seconds": 0.0, "end_seconds": 10.0, "keyframes": []}],
                        "shot_count": 1,
                        "frame_count": 0,
                        "files_intact": True,
                        "download_task_id": "a" * 32,
                    }

                fake_report = {"id": 99, "title": "视觉报告", "model": prov["model"], "facts": {"warnings": []}}

                # 1. Silent video (has_audio=False) with empty model cache: MUST NOT call ensure_whisper_model.
                with patch.object(srv.store, "get_preprocess", return_value=make_prep(False)), \
                     patch.object(srv.local_ai, "ensure_whisper_model", side_effect=AssertionError("should not download model")) as mock_dl, \
                     patch("frametrace.pipeline.run_bookmark_analysis", return_value=fake_report):
                    task = srv.pipeline.start(bm["id"], transcribe_mode="speech")
                    done = wait_task(task["id"])
                self.assertEqual(done["status"], "completed")
                self.assertEqual(done["steps"]["transcribe"], "skipped_no_audio")
                self.assertEqual(mock_dl.call_count, 0)

                # 2. Video with audio + model download failure: MUST skip voice step and still finish visual report.
                with patch.object(srv.store, "get_preprocess", return_value=make_prep(True)), \
                     patch.object(srv.transcribe, "capabilities", return_value={"transcribe": True, "vocal_separation": True}), \
                     patch.object(srv.local_ai, "ensure_whisper_model", side_effect=LocalAIError("模拟下载源全部失败", "download_failed")), \
                     patch("frametrace.pipeline.run_bookmark_analysis", return_value=fake_report) as mock_an:
                    task = srv.pipeline.start(bm["id"], transcribe_mode="speech", force_transcribe=True)
                    done = wait_task(task["id"])
                self.assertEqual(done["status"], "completed")
                self.assertEqual(done["steps"]["transcribe"], "skipped")
                self.assertTrue(any("语音模型下载失败" in w for w in done["warnings"]))
                self.assertEqual(mock_an.call_count, 1)

                # 3. Video with audio + user cancels during model download: MUST cancel task, NOT generate report.
                with patch.object(srv.store, "get_preprocess", return_value=make_prep(True)), \
                     patch.object(srv.transcribe, "capabilities", return_value={"transcribe": True, "vocal_separation": True}), \
                     patch.object(srv.local_ai, "ensure_whisper_model", side_effect=LocalAIError("已取消语音模型下载。", "cancelled")), \
                     patch("frametrace.pipeline.run_bookmark_analysis", side_effect=AssertionError("should not analyze after cancel")):
                    task = srv.pipeline.start(bm["id"], transcribe_mode="speech", force_transcribe=True)
                    done = wait_task(task["id"])
                self.assertEqual(done["status"], "cancelled")
            finally:
                srv.server_close()

    def test_auto_download_falls_back_to_modelscope_and_verifies_sha256(self):
        with workspace_temp("whisper-dl-") as tmp:
            cache = Path(tmp) / "whisper"
            payload = b"hello-modelscope-verified"
            digest = hashlib.sha256(payload).hexdigest()
            spec = (("config.json", len(payload), digest),)
            seen_urls: list[str] = []
            events: list[dict] = []

            def fake_opener(req, _timeout):
                seen_urls.append(req.full_url)
                if "huggingface.co" in req.full_url:
                    raise URLError("simulated HF timeout")
                return _FakeHTTPResponse(payload)

            target, used = download_whisper_model(
                cache,
                source="auto",
                on_progress=events.append,
                opener_factory=fake_opener,
                files=spec,
            )
            self.assertEqual(used, "modelscope")
            self.assertEqual((target / "config.json").read_bytes(), payload)
            self.assertFalse((target / "config.json.part").exists())
            self.assertTrue(any("huggingface.co" in u for u in seen_urls))
            self.assertTrue(any("modelscope.cn" in u for u in seen_urls))
            self.assertTrue(any(e.get("switched_from") == "huggingface" for e in events))

    def test_download_rejects_corrupted_sha256_and_leaves_no_final_file(self):
        with workspace_temp("whisper-badsha-") as tmp:
            cache = Path(tmp) / "whisper"
            payload = b"corrupted-content"
            spec = (("config.json", len(payload), "0" * 64),)

            def fake_opener(_req, _timeout):
                return _FakeHTTPResponse(payload)

            with self.assertRaises(LocalAIError):
                download_whisper_model(
                    cache,
                    source="modelscope",
                    opener_factory=fake_opener,
                    files=spec,
                )
            self.assertFalse((cache / "faster-whisper-large-v3-turbo" / "config.json").exists())
            self.assertFalse((cache / "faster-whisper-large-v3-turbo" / "config.json.part").exists())


class StreamingProgressAndLocalAIApiTests(unittest.TestCase):
    def test_run_owned_subprocess_streams_stderr_progress_lines(self):
        lines: list[str] = []
        code_script = (
            "import json, sys; "
            f"sys.stderr.write({PROGRESS_PREFIX!r} + json.dumps({{'phase':'transcribing','processed_seconds':12.5,'total_seconds':30.0,'segment_count':3}}) + '\\n'); "
            "sys.stderr.flush(); "
            "print('OK')"
        )
        rc, stdout, _ = _run_owned_subprocess(
            [sys.executable, "-B", "-c", code_script],
            timeout=10,
            on_stderr_line=lines.append,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.decode().strip(), "OK")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(PROGRESS_PREFIX))
        parsed = json.loads(lines[0][len(PROGRESS_PREFIX):])
        self.assertEqual(parsed["segment_count"], 3)

        buf = io.StringIO()
        _emit_progress(buf, "loading_model", device="cpu")
        self.assertIn(PROGRESS_PREFIX, buf.getvalue())

    def test_run_owned_subprocess_streams_progress_before_exit(self):
        arrivals: list[tuple[float, str]] = []
        started = time.monotonic()
        code_script = (
            "import json, sys, time; "
            f"sys.stderr.write({PROGRESS_PREFIX!r} + json.dumps({{'phase':'loading_model'}}) + '\\n'); "
            "sys.stderr.flush(); "
            "time.sleep(0.6); "
            f"sys.stderr.write({PROGRESS_PREFIX!r} + json.dumps({{'phase':'transcribing','processed_seconds':5.0,'total_seconds':10.0,'segment_count':2}}) + '\\n'); "
            "sys.stderr.flush(); "
            "print('OK')"
        )
        rc, stdout, _ = _run_owned_subprocess(
            [sys.executable, "-u", "-B", "-c", code_script],
            timeout=10,
            on_stderr_line=lambda line: arrivals.append((time.monotonic() - started, line)),
        )
        total_elapsed = time.monotonic() - started
        self.assertEqual(rc, 0)
        self.assertEqual(stdout.decode().strip(), "OK")
        self.assertEqual(len(arrivals), 2)
        first_at, first_line = arrivals[0]
        second_at, second_line = arrivals[1]
        self.assertIn("loading_model", first_line)
        self.assertIn("transcribing", second_line)
        # First line must arrive live while the child is still sleeping, not flushed at EOF.
        self.assertLess(first_at, total_elapsed - 0.3)
        self.assertGreater(second_at - first_at, 0.3)

    def test_cancel_during_setup_launch_stops_child_process(self):
        with workspace_temp("local-ai-cancel-race-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            scripts_dir = root / "scripts"
            scripts_dir.mkdir()
            marker = root / "should_not_exist.txt"
            fake_setup = scripts_dir / "setup_local_ai.py"
            fake_setup.write_text(
                "import pathlib, time\n"
                "print('[1/2] 开始初始化', flush=True)\n"
                "time.sleep(0.5)\n"
                f"pathlib.Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
                "print('[2/2] 完成', flush=True)\n",
                encoding="utf-8",
            )
            mgr = LocalAIManager(data_dir, root, app_root=root)
            real_popen = local_ai.subprocess.Popen
            spawned = []

            def racing_popen(*args, **kwargs):
                cmd_arg = args[0] if args else kwargs.get("args", ())
                is_setup = any("setup_local_ai.py" in str(part) for part in (cmd_arg if isinstance(cmd_arg, (list, tuple)) else (cmd_arg,)))
                proc = real_popen(*args, **kwargs)
                if is_setup:
                    spawned.append(proc)
                    # Simulate user clicking Cancel in the exact window after Popen returns
                    # and before _run_setup registers self._process under the lock.
                    mgr.cancel()
                return proc

            try:
                with patch.object(local_ai.subprocess, "Popen", side_effect=racing_popen):
                    mgr.start_setup("install")
                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline:
                        st = mgr.status()["task"]
                        if st["status"] in ("cancelled", "completed", "failed"):
                            break
                        time.sleep(0.05)
                final = mgr.status()["task"]
                self.assertEqual(final["status"], "cancelled")
                self.assertEqual(len(spawned), 1)
                self.assertIsNotNone(spawned[0].poll())
                self.assertFalse(marker.exists())
            finally:
                mgr.close()

    def test_pipeline_rejects_start_while_local_ai_setup_busy(self):
        with workspace_temp("local-ai-busy-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            srv = create_server(port=0, data_dir=data_dir, tool_path=None)
            try:
                with patch.object(srv.local_ai, "is_setup_busy", return_value=True):
                    from frametrace.pipeline import PipelineError
                    with self.assertRaises(PipelineError) as ctx:
                        # Reach busy check via a minimal stubbed bookmark/media/provider path.
                        fake_bm = {"id": 1, "title": "t", "url": "https://example.com", "created_at": "2026-01-01T00:00:00+00:00"}
                        fake_media = root / "v.mp4"
                        fake_media.write_bytes(b"mp4")
                        with patch.object(srv.store, "get", return_value=fake_bm), \
                             patch.object(srv.store, "bookmark_download_media", return_value=(fake_bm, {"id": "a" * 32, "files": ["v.mp4"]}, fake_media)), \
                             patch.object(srv.ai_providers, "get_default_secret", return_value={"id": "b" * 16, "name": "p", "model": "m", "supports_vision": True}):
                            srv.pipeline.start(1)
                    self.assertEqual(ctx.exception.code, "busy")

                # Both install (missing deps) and repair must reject while analysis is queued, running, OR cancelling.
                scripts_dir = root / "scripts"
                scripts_dir.mkdir(exist_ok=True)
                (scripts_dir / "setup_local_ai.py").write_text("print('ok')\n", encoding="utf-8")
                srv.local_ai.app_root = root
                for state_name in ("queued", "running", "cancelling"):
                    with patch.object(srv.pipeline, "list", return_value=[{"id": "t1", "status": state_name}]):
                        self.assertTrue(srv._has_active_analysis())
                        for mode in ("install", "repair"):
                            with self.assertRaises(LocalAIError) as ctx_ai:
                                srv.local_ai.start_setup(mode)
                            self.assertEqual(ctx_ai.exception.code, "busy")

                # Simultaneous race: setup and pipeline share coord_lock, so at most one can succeed.
                barrier = threading.Barrier(2)
                outcomes: dict[str, str] = {}
                fake_bm = {"id": 1, "title": "t", "url": "https://example.com", "created_at": "2026-01-01T00:00:00+00:00"}
                fake_media = root / "v.mp4"
                fake_media.write_bytes(b"mp4")
                (scripts_dir / "setup_local_ai.py").write_text("import time\ntime.sleep(0.25)\n", encoding="utf-8")

                def run_setup_race():
                    barrier.wait(timeout=3)
                    try:
                        srv.local_ai.start_setup("install")
                        outcomes["setup"] = "started"
                    except LocalAIError as exc:
                        outcomes["setup"] = exc.code

                def run_pipe_race():
                    barrier.wait(timeout=3)
                    try:
                        with patch.object(srv.store, "get", return_value=fake_bm), \
                             patch.object(srv.store, "bookmark_download_media", return_value=(fake_bm, {"id": "a" * 32, "files": ["v.mp4"]}, fake_media)), \
                             patch.object(srv.ai_providers, "get_default_secret", return_value={"id": "b" * 16, "name": "p", "model": "m", "supports_vision": True}), \
                             patch.object(srv.pipeline, "_run", lambda *_a, **_kw: time.sleep(0.25)):
                            srv.pipeline.start(1)
                        outcomes["pipeline"] = "started"
                    except ToolError as exc:
                        outcomes["pipeline"] = exc.code

                th1 = threading.Thread(target=run_setup_race)
                th2 = threading.Thread(target=run_pipe_race)
                th1.start()
                th2.start()
                th1.join(timeout=5)
                th2.join(timeout=5)
                started_count = sum(1 for v in outcomes.values() if v == "started")
                self.assertEqual(started_count, 1, outcomes)
                self.assertIn("busy", outcomes.values(), outcomes)
            finally:
                srv.server_close()

    def test_local_ai_config_store_does_not_create_file_on_read(self):
        with workspace_temp("local-ai-cfg-") as tmp:
            data_dir = Path(tmp)
            store = LocalAIConfigStore(data_dir, WORKSPACE)
            self.assertEqual(store.get()["whisper_download_source"], "auto")
            self.assertFalse((data_dir / "local_ai.json").exists())
            store.update({"whisper_download_source": "modelscope"})
            self.assertEqual(LocalAIConfigStore(data_dir, WORKSPACE).get()["whisper_download_source"], "modelscope")
            with self.assertRaises(ValueError):
                store.update({"whisper_download_source": "invalid"})

    def test_local_ai_setup_parses_steps_and_api_endpoints(self):
        with workspace_temp("local-ai-api-") as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            data_dir.mkdir()
            scripts_dir = root / "scripts"
            scripts_dir.mkdir()
            fake_setup = scripts_dir / "setup_local_ai.py"
            fake_setup.write_text(
                "import time\n"
                "print('[1/2] 创建虚拟环境', flush=True)\n"
                "time.sleep(0.05)\n"
                "print('[2/2] 安装完成', flush=True)\n",
                encoding="utf-8",
            )
            mgr = LocalAIManager(data_dir, root, app_root=root)
            try:
                started = mgr.start_setup("install")
                self.assertEqual(started["status"], "running")
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    st = mgr.status()
                    if st["task"]["status"] == "completed":
                        break
                    time.sleep(0.05)
                final = mgr.status()["task"]
                self.assertEqual(final["status"], "completed")
                self.assertEqual(final["percent"], 100)
                self.assertEqual(final["step_index"], 2)
                self.assertEqual(final["step_total"], 2)
                self.assertTrue((data_dir / "setup-ai.log").is_file())
            finally:
                mgr.close()

            # HTTP API roundtrip against isolated server
            srv = create_server(port=0, data_dir=data_dir, tool_path=None)
            thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                def req(method: str, path: str, body=None):
                    headers = {}
                    raw = None
                    if body is not None:
                        raw = json.dumps(body).encode("utf-8")
                        headers["Content-Type"] = "application/json"
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    try:
                        conn.request(method, path, raw, headers)
                        resp = conn.getresponse()
                        return resp.status, json.loads(resp.read())
                    finally:
                        conn.close()

                code, status = req("GET", "/api/local-ai")
                self.assertEqual(code, 200)
                self.assertIn("components", status)
                self.assertIn("hardware", status)
                self.assertIn("whisper_manual_dir", status["paths"])
                self.assertEqual(status["config"]["whisper_download_source"], "auto")

                code, updated = req("PATCH", "/api/local-ai", {"whisper_download_source": "modelscope"})
                self.assertEqual(code, 200)
                self.assertEqual(updated["config"]["whisper_download_source"], "modelscope")

                code, bad = req("PATCH", "/api/local-ai", {"whisper_download_source": "bogus"})
                self.assertEqual(code, 400)
                self.assertIn("error", bad)

                code, cancelled = req("POST", "/api/local-ai/cancel", {})
                self.assertEqual(code, 200)
                self.assertIn("status", cancelled)

                code, bad_setup = req("POST", "/api/local-ai/setup", {"mode": "unknown"})
                self.assertEqual(code, 400)
                self.assertIn("error", bad_setup)
            finally:
                srv.shutdown()
                srv.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
