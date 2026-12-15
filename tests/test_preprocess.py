import http.client
import json
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from frametrace.downloads import find_ffmpeg
from frametrace.preprocess import (
    PreprocessError,
    extract_keyframe,
    find_ffprobe,
    jpeg_dimensions,
    normalize_shots,
    plan_keyframes,
    probe_media,
)
from frametrace.storage import LibraryStore
from frametrace.thumbnails import _image_type
from server import create_server
from tests.helpers import video, workspace_temp


def _make_synthetic_mp4(ffmpeg: Path, output: Path, *, duration_each: float = 2.0,
                        with_audio: bool = True, rotate: int = 0) -> None:
    """Create a tiny valid multi-color H.264 MP4 inside tests/.tmp/ for isolated testing."""
    vf = (
        f"color=c=red:s=320x180:r=24:d={duration_each}[v0];"
        f"color=c=blue:s=320x180:r=24:d={duration_each}[v1];"
        f"color=c=green:s=320x180:r=24:d={duration_each}[v2];"
        f"[v0][v1][v2]concat=n=3:v=1:a=0[v]"
    )
    cmd = [str(ffmpeg), "-v", "error", "-y"]
    if with_audio:
        total = duration_each * 3
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={total}"])
    cmd.extend(["-filter_complex", vf, "-map", "[v]"])
    if with_audio:
        cmd.extend(["-map", "0:a", "-c:a", "aac", "-b:a", "64k"])
    else:
        cmd.append("-an")
    cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-movflags", "+faststart"])
    if rotate:
        raw = output.with_name(output.stem + "_unrotated.mp4")
        cmd.append(str(raw))
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)
        try:
            subprocess.run(
                [str(ffmpeg), "-v", "error", "-y", "-display_rotation", str(rotate),
                 "-i", str(raw), "-c", "copy", str(output)],
                check=True, capture_output=True, timeout=30,
            )
        finally:
            raw.unlink(missing_ok=True)
    else:
        cmd.append(str(output))
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)


class PreprocessUnitTests(unittest.TestCase):
    def test_normalize_shots_single_shot_fallback_and_clamping(self):
        shots, fallback = normalize_shots([], 12.5)
        self.assertTrue(fallback)
        self.assertEqual(len(shots), 1)
        self.assertEqual((shots[0]["shot_index"], shots[0]["start_seconds"], shots[0]["end_seconds"]), (1, 0.0, 12.5))

        raw = [
            {"start_seconds": 5.0, "end_seconds": 15.0, "start_frame": 120, "end_frame": 360},
            {"start_seconds": -2.0, "end_seconds": 5.2, "start_frame": 0, "end_frame": 125},
        ]
        clamped, fallback = normalize_shots(raw, 10.0)
        self.assertFalse(fallback)
        self.assertEqual(len(clamped), 2)
        self.assertEqual((clamped[0]["shot_index"], clamped[0]["start_seconds"], clamped[0]["end_seconds"]), (1, 0.0, 5.2))
        self.assertEqual((clamped[1]["shot_index"], clamped[1]["start_seconds"], clamped[1]["end_seconds"]), (2, 5.2, 10.0))

    def test_plan_keyframes_10s_interval_and_budget_cap(self):
        shots = [
            {"shot_index": 1, "start_seconds": 0.0, "end_seconds": 4.0},
            {"shot_index": 2, "start_seconds": 4.0, "end_seconds": 29.0},
            {"shot_index": 3, "start_seconds": 29.0, "end_seconds": 35.0},
        ]
        schedule = plan_keyframes(shots, 35.0, max_interval=10.0, max_frames=500)
        self.assertEqual(len(schedule[0]), 1)
        self.assertAlmostEqual(schedule[0][0], 2.0, places=3)
        self.assertEqual(len(schedule[1]), 3)  # 25s / 10s -> ceil = 3 frames
        for ts in schedule[1]:
            self.assertGreaterEqual(ts, 4.0)
            self.assertLessEqual(ts, 29.0)
        self.assertEqual(len(schedule[2]), 1)
        self.assertAlmostEqual(schedule[2][0], 32.0, places=3)

        # Budget cap still gives every shot >= 1 frame
        capped = plan_keyframes(shots, 35.0, max_interval=1.0, max_frames=5)
        self.assertEqual(sum(len(s) for s in capped), 5)
        self.assertTrue(all(len(s) >= 1 for s in capped))

    def test_jpeg_dimensions_rejects_invalid_bytes(self):
        self.assertIsNone(jpeg_dimensions(b"not a jpeg"))
        self.assertIsNone(jpeg_dimensions(b"\x89PNG\r\n\x1a\n"))


class PreprocessStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("preprocess-store-")
        self.root = Path(self.temp.name)
        self.store = LibraryStore(self.root / "frametrace.db", self.root / "downloads", self.root / "analysis")
        self.item, _ = self.store.save(video())

    def tearDown(self):
        self.temp.cleanup()

    def _write_fake_jpg(self, bookmark_id: int, run_id: str, name: str = "shot_0001_f01.jpg") -> tuple[str, int]:
        # Minimal valid JPEG SOF0 header for storage verification tests
        body = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\xb4\x01\x40\x01\x01\x11\x00\xff\xd9"
        target = self.root / "analysis" / f"bookmark-{bookmark_id}" / run_id / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        return f"bookmark-{bookmark_id}/{run_id}/{name}", len(body)

    def _run_payload(self, run_id: str, relpath: str, size: int, *, detector: str = "transnetv2") -> dict:
        return {
            "run_id": run_id,
            "download_task_id": "a" * 32,
            "media_relpath": "sample.mp4",
            "media_sha256": "b" * 64,
            "duration_seconds": 12.0,
            "width": 1920,
            "height": 1080,
            "fps": 24.0,
            "video_codec": "h264",
            "audio_codec": "aac",
            "has_audio": True,
            "detector": detector,
            "detector_config": {"requested": "auto", "engine": detector, "device": "cuda"},
            "shots": [
                {
                    "shot_index": 1,
                    "start_seconds": 0.0,
                    "end_seconds": 12.0,
                    "start_frame": 0,
                    "end_frame": 288,
                    "keyframes": [
                        {
                            "frame_index": 1,
                            "timestamp_seconds": 6.0,
                            "relpath": relpath,
                            "width": 320,
                            "height": 180,
                            "bytes": size,
                        }
                    ],
                }
            ],
        }

    def test_save_reopen_replace_integrity_and_cascade_delete(self):
        run1 = "1" * 32
        rel1, size1 = self._write_fake_jpg(self.item["id"], run1)
        saved, stale = self.store.save_preprocess(self.item["id"], self._run_payload(run1, rel1, size1))
        self.assertIsNone(stale)
        self.assertTrue(saved["files_intact"])
        self.assertEqual(saved["frames_available"], 1)
        self.assertEqual(saved["shot_count"], 1)
        self.assertEqual(saved["shots"][0]["keyframes"][0]["timestamp_seconds"], 6.0)

        reopened = LibraryStore(self.root / "frametrace.db", self.root / "downloads", self.root / "analysis")
        item_reopened = reopened.get(self.item["id"])
        self.assertTrue(item_reopened["preprocessed"])
        self.assertEqual(item_reopened["preprocess"]["detector"], "transnetv2")

        # Replace with a second run (e.g. force rerun with another detector)
        run2 = "2" * 32
        rel2, size2 = self._write_fake_jpg(self.item["id"], run2)
        saved2, stale2 = reopened.save_preprocess(self.item["id"], self._run_payload(run2, rel2, size2, detector="pyscenedetect_adaptive"))
        self.assertEqual(stale2, run1)
        self.assertEqual(saved2["detector"], "pyscenedetect_adaptive")
        self.assertEqual(saved2["created_at"], saved["created_at"])

        # Removing frame on disk is reported honestly
        kf_id = saved2["shots"][0]["keyframes"][0]["id"]
        kf_path, _ = reopened.get_keyframe_path(self.item["id"], kf_id)
        kf_path.unlink()
        after_unlink = reopened.get_preprocess(self.item["id"])
        self.assertFalse(after_unlink["files_intact"])
        self.assertEqual(after_unlink["frames_available"], 0)
        self.assertFalse(after_unlink["shots"][0]["keyframes"][0]["available"])
        self.assertIsNone(reopened.get_keyframe_path(self.item["id"], kf_id))

        # Deleting bookmark cascades rows and removes analysis directory
        self.assertTrue(reopened.delete(self.item["id"]))
        self.assertFalse((self.root / "analysis" / f"bookmark-{self.item['id']}").exists())

    def test_save_rejects_traversal_and_out_of_range_timecode(self):
        run1 = "3" * 32
        rel1, size1 = self._write_fake_jpg(self.item["id"], run1)
        bad_ts = self._run_payload(run1, rel1, size1)
        bad_ts["shots"][0]["keyframes"][0]["timestamp_seconds"] = 99.0
        with self.assertRaises(ValueError):
            self.store.save_preprocess(self.item["id"], bad_ts)

        bad_path = self._run_payload(run1, f"bookmark-{self.item['id']}/{run1}/../escape.jpg", size1)
        with self.assertRaises(ValueError):
            self.store.save_preprocess(self.item["id"], bad_path)


class PreprocessMediaAndApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("preprocess-api-")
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
            status, _, data = self.request("GET", f"/api/preprocess/{task_id}")
            self.assertEqual(status, 200)
            task = data["task"]
            if task["status"] in ("completed", "failed", "cancelled"):
                return task
            time.sleep(0.05)
        self.fail(f"Preprocess task {task_id} did not finish within {timeout}s")

    def test_probe_extract_rotation_and_corrupt_media(self):
        ffmpeg = find_ffmpeg()
        ffprobe = find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("FFmpeg/FFprobe not installed")
        mp4 = self.root / "sample.mp4"
        _make_synthetic_mp4(ffmpeg, mp4, duration_each=2.0, with_audio=True)
        info = probe_media(mp4, ffprobe)
        self.assertAlmostEqual(info["duration_seconds"], 6.0, delta=0.25)
        self.assertEqual((info["width"], info["height"]), (320, 180))
        self.assertTrue(info["has_audio"])
        self.assertEqual(len(info["media_sha256"]), 64)

        jpg = self.root / "frame.jpg"
        w, h, n = extract_keyframe(ffmpeg, mp4, 3.0, jpg, duration=info["duration_seconds"], max_width=240)
        self.assertEqual((w, h), (240, 136))
        self.assertEqual(n, jpg.stat().st_size)
        self.assertEqual(_image_type(jpg.read_bytes()), "image/jpeg")

        # Silent rotated portrait video
        portrait = self.root / "portrait.mp4"
        _make_synthetic_mp4(ffmpeg, portrait, duration_each=1.0, with_audio=False, rotate=90)
        pinfo = probe_media(portrait, ffprobe)
        self.assertFalse(pinfo["has_audio"])
        self.assertEqual(pinfo["rotation"], 90)
        self.assertEqual((pinfo["width"], pinfo["height"]), (180, 320))
        pjpg = self.root / "portrait_frame.jpg"
        pw, ph, _ = extract_keyframe(ffmpeg, portrait, 1.5, pjpg, duration=pinfo["duration_seconds"])
        self.assertLess(pw, ph)

        # Corrupt media fails with retryable media_invalid
        bad = self.root / "corrupt.mp4"
        bad.write_bytes(b"not a valid video file at all" * 20)
        with self.assertRaises(PreprocessError) as ctx:
            probe_media(bad, ffprobe)
        self.assertEqual(ctx.exception.code, "media_invalid")

    def test_api_guards_errors_end_to_end_rerun_and_failure_preservation(self):
        ffmpeg = find_ffmpeg()
        ffprobe = find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("FFmpeg/FFprobe not installed")

        # /api/analyze remains 501; health remains honest
        self.assertEqual(self.request("POST", "/api/analyze", {"url": video()["url"]})[0], 501)
        health = self.request("GET", "/api/health")[2]
        self.assertFalse(health["capabilities"]["analysis"])
        self.assertFalse(health["capabilities"]["reports"])
        self.assertIn("preprocess", health["capabilities"])

        # Foreign origin / cross-site rejected on new routes
        self.assertEqual(self.request("GET", "/api/preprocess", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("POST", "/api/library/1/preprocess", {}, headers={"Origin": "https://evil.example"})[0], 403)

        # Create two bookmarks; bookmark 1 has verified downloaded MP4, bookmark 2 is undownloaded
        b1 = self.request("POST", "/api/library", video("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))[2]["item"]
        b2 = self.request("POST", "/api/library", video("https://vimeo.com/12345678", source="vimeo"))[2]["item"]

        # Undownloaded bookmark -> 409; nonexistent bookmark -> 404; bad input -> 400
        self.assertEqual(self.request("POST", f"/api/library/{b2['id']}/preprocess", {})[0], 409)
        self.assertEqual(self.request("POST", "/api/library/999999/preprocess", {})[0], 404)
        self.assertEqual(self.request("POST", f"/api/library/{b1['id']}/preprocess", {"detector": "bogus"})[0], 400)
        self.assertEqual(self.request("POST", f"/api/library/{b1['id']}/preprocess", {"unknown": 1})[0], 400)
        self.assertEqual(self.request("GET", f"/api/library/{b1['id']}/preprocess")[2]["preprocessed"], False)

        # Place real synthetic MP4 in downloads and register verified download record
        dl_dir = self.root / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        media = dl_dir / "sample_video.mp4"
        _make_synthetic_mp4(ffmpeg, media, duration_each=2.0, with_audio=True)
        self.server.store.record_download(b1["url"], "a" * 32, ["sample_video.mp4"])

        fake_caps = {
            "ffmpeg": True, "scene_detect": True, "pyscenedetect": True,
            "transnetv2": True, "pyav": True, "preprocess": True,
        }
        fake_worker_out = {
            "ok": True,
            "detector": "transnetv2",
            "device": "cuda",
            "backend": "pyav",
            "fallback_reason": None,
            "elapsed_seconds": 0.12,
            "shots": [
                {"start_seconds": 0.0, "end_seconds": 2.0, "start_frame": 0, "end_frame": 48},
                {"start_seconds": 2.0, "end_seconds": 4.0, "start_frame": 48, "end_frame": 96},
                {"start_seconds": 4.0, "end_seconds": 6.0, "start_frame": 96, "end_frame": 144},
            ],
        }
        with patch.object(self.server.preprocess, "capabilities", return_value=fake_caps), \
             patch("frametrace.preprocess.run_scene_worker", return_value=fake_worker_out):
            status, _, started = self.request("POST", f"/api/library/{b1['id']}/preprocess", {})
            self.assertEqual(status, 202)
            done = self._wait_task(started["task"]["id"])
            self.assertEqual(done["status"], "completed")
            self.assertEqual((done["shot_count"], done["frame_count"], done["detector"]), (3, 3, "transnetv2"))

            # Verify persisted result & JPEG serving
            status, _, payload = self.request("GET", f"/api/library/{b1['id']}/preprocess")
            self.assertEqual(status, 200)
            self.assertTrue(payload["preprocessed"])
            analysis = payload["analysis"]
            self.assertTrue(analysis["files_intact"])
            self.assertEqual(len(analysis["shots"]), 3)
            run1_id = analysis["run_id"]
            kf1 = analysis["shots"][0]["keyframes"][0]
            self.assertGreaterEqual(kf1["timestamp_seconds"], 0.0)
            self.assertLessEqual(kf1["timestamp_seconds"], 2.0)

            st_img, img_headers, img_bytes = self.request("GET", kf1["url"])
            self.assertEqual(st_img, 200)
            self.assertEqual(img_headers.get("Content-Type"), "image/jpeg")
            self.assertEqual(img_headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(_image_type(img_bytes), "image/jpeg")

            # Cross-bookmark keyframe access rejected
            self.assertEqual(self.request("GET", f"/api/library/{b2['id']}/keyframes/{kf1['id']}")[0], 404)

            # Without force=True, same video + auto reuses intact analysis (200)
            st_reuse, _, reused = self.request("POST", f"/api/library/{b1['id']}/preprocess", {})
            self.assertEqual(st_reuse, 200)
            self.assertTrue(reused["task"]["reused"])

            # Failed rerun must preserve prior valid DB & frames
            with patch("frametrace.preprocess.run_scene_worker", side_effect=PreprocessError("模拟检测器故障", "detect_failed")):
                st_fail, _, failed_start = self.request("POST", f"/api/library/{b1['id']}/preprocess", {"detector": "pyscenedetect", "force": True})
                self.assertEqual(st_fail, 202)
                failed = self._wait_task(failed_start["task"]["id"])
                self.assertEqual(failed["status"], "failed")
                self.assertEqual(failed["error_code"], "detect_failed")
            still_good = self.request("GET", f"/api/library/{b1['id']}/preprocess")[2]["analysis"]
            self.assertEqual(still_good["run_id"], run1_id)
            self.assertTrue(still_good["files_intact"])

            # Successful force rerun with PySceneDetect replaces DB & cleans old run directory
            psd_out = {**fake_worker_out, "detector": "pyscenedetect_adaptive", "device": "cpu"}
            with patch("frametrace.preprocess.run_scene_worker", return_value=psd_out):
                st_rerun, _, rerun_start = self.request("POST", f"/api/library/{b1['id']}/preprocess", {"detector": "pyscenedetect", "force": True})
                self.assertEqual(st_rerun, 202)
                done2 = self._wait_task(rerun_start["task"]["id"])
                self.assertEqual(done2["status"], "completed")
                self.assertEqual(done2["detector"], "pyscenedetect_adaptive")
            after_rerun = self.request("GET", f"/api/library/{b1['id']}/preprocess")[2]["analysis"]
            self.assertNotEqual(after_rerun["run_id"], run1_id)
            self.assertFalse((self.root / "analysis" / f"bookmark-{b1['id']}" / run1_id).exists())
            self.assertTrue(after_rerun["files_intact"])

    def test_cancel_preprocess_cleans_staging_and_preserves_state(self):
        ffmpeg = find_ffmpeg()
        ffprobe = find_ffprobe(ffmpeg)
        if not ffmpeg or not ffprobe:
            self.skipTest("FFmpeg/FFprobe not installed")
        b1 = self.request("POST", "/api/library", video("https://www.youtube.com/watch?v=9bZkp7q19f0"))[2]["item"]
        dl_dir = self.root / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        media = dl_dir / "cancel_sample.mp4"
        _make_synthetic_mp4(ffmpeg, media, duration_each=1.5, with_audio=False)
        self.server.store.record_download(b1["url"], "c" * 32, ["cancel_sample.mp4"])

        entered = threading.Event()
        def slow_worker(*args, cancel_check=None, **kwargs):
            entered.set()
            for _ in range(100):
                if cancel_check:
                    cancel_check()
                time.sleep(0.02)
            return {"ok": True, "detector": "pyscenedetect_adaptive", "shots": []}

        fake_caps = {
            "ffmpeg": True, "scene_detect": True, "pyscenedetect": True,
            "transnetv2": False, "pyav": True, "preprocess": True,
        }
        with patch.object(self.server.preprocess, "capabilities", return_value=fake_caps), \
             patch("frametrace.preprocess.run_scene_worker", side_effect=slow_worker):
            st, _, started = self.request("POST", f"/api/library/{b1['id']}/preprocess", {})
            self.assertEqual(st, 202)
            self.assertTrue(entered.wait(timeout=5))
            st_cancel, _, cancelled_ack = self.request("POST", f"/api/preprocess/{started['task']['id']}/cancel", {})
            self.assertEqual(st_cancel, 200)
            self.assertIn(cancelled_ack["task"]["status"], ("cancelling", "cancelled"))
            final = self._wait_task(started["task"]["id"])
            self.assertEqual(final["status"], "cancelled")
        self.assertEqual(self.request("GET", f"/api/library/{b1['id']}/preprocess")[2]["preprocessed"], False)
        staging = self.root / ".frametrace-analysis-staging"
        if staging.exists():
            self.assertEqual(list(staging.iterdir()), [])

    def test_real_worker_pyscenedetect_and_auto_cuda_fallback(self):
        ffmpeg = find_ffmpeg()
        ffprobe = find_ffprobe(ffmpeg)
        caps = self.server.preprocess.capabilities()
        if not ffmpeg or not ffprobe or not caps["preprocess"]:
            self.skipTest("Local analysis venv or FFmpeg not installed")
        mp4 = self.root / "real_worker_sample.mp4"
        subprocess.run([
            str(ffmpeg), "-v", "error", "-y",
            "-filter_complex",
            "testsrc2=s=320x180:r=24:d=2.0[v0];smptebars=s=320x180:r=24:d=2.0[v1];[v0][v1]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-an",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(mp4),
        ], check=True, capture_output=True, timeout=30)

        from frametrace.preprocess import preprocess_video
        out1 = self.root / "out_psd"
        res_psd = preprocess_video(mp4, out1, detector="pyscenedetect")
        self.assertEqual(res_psd["detector"], "pyscenedetect_adaptive")
        self.assertEqual(res_psd["shot_count"], 2)
        self.assertEqual(res_psd["frame_count"], 2)

        # Simulate GPU-absent environment on Windows (CUDA_VISIBLE_DEVICES="-1"):
        # Strategy B auto must fall back cleanly to PySceneDetect.
        import os
        out2 = self.root / "out_auto_nocuda"
        with patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": "-1"}):
            res_fb = preprocess_video(mp4, out2, detector="auto")
        self.assertEqual(res_fb["detector"], "pyscenedetect_adaptive")
        self.assertEqual(res_fb["detector_config"]["fallback_reason"], "cuda_unavailable")
        self.assertEqual(res_fb["shot_count"], 2)


if __name__ == "__main__":
    unittest.main()
