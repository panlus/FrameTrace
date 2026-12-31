"""Offline download preference, publication and local FFmpeg regressions."""
import json
import shutil
import subprocess
import sys
import threading
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from frametrace import download_format as fmt, downloads as d
from tests.helpers import video, workspace_temp


class FormatTests(unittest.TestCase):
    def setUp(self):
        tmp = workspace_temp("output-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manager = d.DownloadManager(self.root / "downloads", "fixture")
        self.addCleanup(self.manager.close)
        self.manager.set_preferences("720p", "editing_mp4")

    def finish(self, task):
        with self.manager._lock:
            worker = self.manager._workers.get(task["id"])
        if worker:
            worker.join(15)
            self.assertFalse(worker.is_alive())
        return self.manager.get(task["id"])

    def test_snapshot_before_worker_and_missing_tools(self):
        gate = threading.Event()
        run = self.manager._run

        def blocked(*args):
            gate.wait(5)
            return run(*args)

        with patch.object(self.manager, "_run", blocked), patch.object(d, "find_ffmpeg", return_value=None):
            task = self.manager.start(video()["url"])
            self.manager.set_preferences("480p", "original")
            gate.set()
            state = self.finish(task)
        self.assertEqual((state["download_quality"], state["download_format"]), ("720p", "editing_mp4"))
        self.assertEqual((state["status"], state["error_code"]), ("failed", "format_unavailable"))
        self.assertFalse(self.manager.directory.exists())

    def test_audio_only_reencode_and_validation_failure(self):
        source = self.root / "media.mkv"
        source.write_bytes(b"source")
        original = fmt.Tracks(False, 1, True, (640, 360), ((2, True), (3, False)), 3.0)
        missing = fmt.Tracks(True, 0, True, (640, 360), ((1, True),), 3.0)

        def run(args, output, phase):
            self.assertEqual(phase, "transcoding")
            for option, codec in (("-c:v", "copy"), ("-c:a:0", "copy"), ("-c:a:1", "aac")):
                self.assertEqual(args[args.index(option) + 1], codec)
            self.assertEqual([args[i+1] for i, arg in enumerate(args) if arg == "-map"], ["0:1", "0:2", "0:3"])

        with patch.object(fmt, "inspect_tracks", side_effect=[original, missing]), self.assertRaises(d.ToolError) as exc:
            fmt.editing_copy(source, Path("ffmpeg"), run)
        self.assertEqual(exc.exception.code, "format_validation")

    def attempt(self, task_id, target, *args, **kwargs):
        source = target / "media.mkv"
        source.write_bytes(b"fixture")
        self.manager._update(task_id, attempts=[{}], phase="downloading", percent=100)
        result = {"filepath": str(source), "vcodec": "vp9", "acodec": "opus"}
        return 0, d.RESULT_PREFIX + json.dumps(result), "", None

    def check_interruption(self, cancel):
        self.manager.directory.mkdir()
        existing = self.manager.directory / "media.mp4"
        existing.write_bytes(b"existing")
        fake = self.root / "ffmpeg"
        fake.with_name("ffprobe").touch()
        tracks = fmt.Tracks(False, 0, False, (320, 180), ((1, False),), 2.0)
        started = threading.Event()
        popen = subprocess.Popen

        def converter(args, **kwargs):
            Path(args[-1]).write_bytes(b"unfinished")
            proc = popen([sys.executable, "-c", "import time; time.sleep(10)" if cancel else "raise SystemExit(1)"], **kwargs)
            started.set()
            return proc

        with patch.object(d, "find_ffmpeg", return_value=fake), patch.object(self.manager, "_attempt", self.attempt), \
                patch.object(d, "_probe_av", return_value=True), \
                patch.object(fmt, "inspect_tracks", return_value=tracks), patch.object(subprocess, "Popen", converter):
            task = self.manager.start(video()["url"])
            self.assertTrue(started.wait(4))
            if cancel:
                active = self.manager.get(task["id"])
                self.assertEqual(active["phase"], "transcoding")
                self.assertIsNone(active.get("percent"))
                self.manager.cancel(task["id"])
            state = self.finish(task)
        self.assertEqual(state["status"], "cancelled" if cancel else "failed")
        if not cancel:
            self.assertEqual(state["error_code"], "format_conversion")
        self.assertEqual(list(self.manager.directory.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"existing")
        self.assertFalse((self.manager.staging / task["id"]).exists())
        self.assertFalse(self.manager._processes)

    def test_cancel_transcode(self):
        self.check_interruption(True)

    def test_encoder_error(self):
        self.check_interruption(False)

    def test_bilibili_undeclared_audio_requires_real_video_and_never_overrides_a_merge(self):
        file = self.root / "media.mp4"
        file.write_bytes(b"fixture")
        info = {"filepath": str(file), "vcodec": "hevc"}
        ffmpeg = self.root / "ffmpeg"
        with patch.object(d, "_probe_av", return_value=True) as probe:
            evidence = d.RESULT_PREFIX + json.dumps(info)
            self.assertEqual(d.final_media(evidence, self.root, ffmpeg, bilibili=True), [file])
            probe.assert_called_once_with(file, ffmpeg, None, allow_video_only=True, sample_video=True)
            probe.return_value = False
            self.assertEqual(d.final_media(evidence, self.root, ffmpeg, bilibili=True), [])
            merged = dict(info, requested_formats=[{"vcodec": "hevc", "acodec": "none"}])
            self.assertEqual(d.final_media(d.RESULT_PREFIX + json.dumps(merged), self.root, ffmpeg, bilibili=True), [])
            probe.assert_called_with(file, ffmpeg, None)

    def test_frame_grid_checks_b_frames_and_preserves_variable_timing(self):
        tracks = fmt.Tracks(False, 0, True, (640, 360), (), 2.0, "30000/1001")
        for packets, expected in (
            (b"0,N/A\n100,N/A\n33,0\n67,33\n", "1001/30000"),
            (b"0,N/A\n133,N/A\n33,0\n67,33\n", None),  # missing frame
            (b"0,N/A\n100,N/A\n36,0\n67,33\n", None),  # variable presentation
            (b"0,N/A\n100,N/A\n33,0\n67,67\n", None),  # decode gap
        ):
            with self.subTest(packets=packets), patch.object(subprocess, "run") as scan:
                scan.return_value.stdout = packets
                self.assertEqual(fmt._fixed_time_base(Path("media.mkv"), Path("ffmpeg"), tracks), expected)

    def test_near_ntsc_rate_still_requires_the_full_packet_grid(self):
        tracks = fmt.Tracks(False, 0, True, (640, 360), (), 2.0, "19001/317")
        with patch.object(subprocess, "run") as scan:
            scan.return_value.stdout = b"0,0\n17,17\n33,33\n50,50\n"
            self.assertEqual(fmt._fixed_time_base(Path("video.mkv"), Path("ffmpeg"), tracks), "1001/60000")
            scan.return_value.stdout = b"0,0\n17,17\n37,37\n50,50\n"
            self.assertIsNone(fmt._fixed_time_base(Path("video.mkv"), Path("ffmpeg"), tracks))

    def test_odd_dimensions_preserve_final_row_and_column(self):
        ffmpeg = d.find_ffmpeg()
        if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("Local FFmpeg and FFprobe required")
        encoders = subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"])
        if not all(name in encoders for name in (b"libx264 ", b"libvpx-vp9 ")):
            self.skipTest("Fixture encoders unavailable")
        for w, h in ((161, 90), (160, 91), (161, 91)):
            with self.subTest(w=w, h=h):
                folder = self.root / f"{w}x{h}"
                folder.mkdir()
                source = folder / "in.mkv"
                subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                                f"nullsrc=s={w}x{h}:r=2:d=1,format=yuv420p,geq=lum=230:cb=128:cr=128",
                                "-c:v", "libvpx-vp9", "-lossless", "1", source], check=True)
                output = fmt.editing_copy(source, ffmpeg, lambda args, *_: subprocess.run(args, check=True))
                width, height = fmt.inspect_tracks(output, ffmpeg).size
                self.assertEqual((width, height), (w + w % 2, h + h % 2))
                frame = subprocess.check_output([ffmpeg, "-v", "error", "-i", output, "-frames:v", "1",
                                                 "-pix_fmt", "gray", "-f", "rawvideo", "-"])
                self.assertEqual(len(frame), width * height)
                self.assertGreater(min(frame[y * width + x] for y in range(h) for x in range(w)), 200)
                if w % 2:
                    self.assertLess(max(frame[w::width]), 40)
                if h % 2:
                    self.assertLess(max(frame[-width:]), 40)

    def test_negative_aac_start_does_not_delay_video_by_one_frame(self):
        ffmpeg = d.find_ffmpeg()
        if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("Local FFmpeg and FFprobe required")
        if b"libx264 " not in subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"]):
            self.skipTest("Fixture encoder unavailable")
        source = self.root / "priming.mkv"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=128x96:r=30000/1001:d=1",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1", "-af", "asetpts=PTS-1008",
                        "-c:v", "libx264", "-bf", "3", "-c:a", "aac", "-avoid_negative_ts", "disabled", source],
                       check=True)

        def tracks(path):
            return json.loads(subprocess.check_output([
                ffmpeg.with_name("ffprobe" + ffmpeg.suffix), "-v", "error", "-show_entries",
                "stream=start_time,avg_frame_rate", "-of", "json", path]))["streams"]

        self.assertLess(float(tracks(source)[1]["start_time"]), 0)
        output = fmt.editing_copy(source, ffmpeg, lambda args, *_: subprocess.run(args, check=True))
        video, audio = tracks(output)
        self.assertEqual(video["avg_frame_rate"], "30000/1001")
        self.assertEqual(float(video["start_time"]), 0)
        self.assertLess(abs(float(audio["start_time"])), .002)

    def test_silent_ntsc_remux_preserves_all_presentation_times(self):
        ffmpeg = d.find_ffmpeg()
        if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("Local FFmpeg and FFprobe required")
        if b"libx264 " not in subprocess.check_output([str(ffmpeg), "-hide_banner", "-encoders"]):
            self.skipTest("Fixture encoder unavailable")
        source = self.root / "ntsc.mkv"
        subprocess.run([str(ffmpeg), "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        "testsrc2=s=128x96:r=30000/1001:d=1", "-an", "-c:v", "libx264", str(source)], check=True)

        def remux(args, output, phase):
            self.assertEqual(phase, "remuxing")
            self.assertEqual(args[args.index("-c:v") + 1], "copy")
            subprocess.run(args, check=True)

        output = fmt.editing_copy(source, ffmpeg, remux)
        probe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
        result = json.loads(subprocess.check_output([str(probe), "-v", "error", "-show_entries",
            "stream=avg_frame_rate,time_base:packet=pts", "-of", "json", str(output)]))
        self.assertEqual(len(result["streams"]), 1)
        self.assertEqual(result["streams"][0]["avg_frame_rate"], "30000/1001")
        base = Fraction(result["streams"][0]["time_base"])
        self.assertEqual(sorted(p["pts"] * base for p in result["packets"]),
                         [i * Fraction(1001, 30000) for i in range(30)])

    def test_real_remux_transcode_and_silent_publish(self):
        ffmpeg = d.find_ffmpeg()
        if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("Local FFmpeg and FFprobe required")
        encoders = subprocess.check_output([str(ffmpeg), "-hide_banner", "-encoders"])
        if any(name not in encoders for name in (b"libx264 ", b"libvpx-vp9 ", b"aac ")):
            self.skipTest("Fixture encoders unavailable")
        source = self.root / "source.mkv"
        silent = self.root / "silent.webm"
        subprocess.run([str(ffmpeg), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=1",
                        "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-c:a", "aac", str(source),
                        "-an", "-c:v", "libvpx-vp9", str(silent)], check=True)

        class LocalSource:
            def download(self, url, target, tick, **options):
                self.quality = options["quality"]
                return Path(shutil.copyfile(fixture, target / ("media" + fixture.suffix)))

        self.manager.cobalt = LocalSource()
        with patch.object(self.manager, "_convert", wraps=self.manager._convert) as convert:
            for n, (fixture, mode, phase) in enumerate(((source, "original", None), (source, "editing_mp4", "remuxing"),
                                                         (silent, "editing_mp4", "transcoding")), 1):
                self.manager.set_preferences("720p", mode)
                state = self.finish(self.manager.start("https://x.com/Studio/status/1234/video/1"))
                self.assertEqual(state["status"], "completed", state)
                self.assertEqual(self.manager.cobalt.quality, "720")
                self.assertEqual(len(list(self.manager.directory.iterdir())), n)
                self.assertFalse((self.manager.staging / state["id"]).exists())
                output = self.manager.directory / state["files"][0]
                if not phase:
                    convert.assert_not_called()
                    self.assertEqual(fixture.read_bytes(), output.read_bytes())
                else:
                    self.assertEqual(convert.call_args.args[3], phase)
                    tracks = fmt.inspect_tracks(output, ffmpeg)
                    self.assertTrue(tracks.mp4 and not tracks.needs_encoding)
                    self.assertEqual(tracks.size, (160, 90))
                    self.assertEqual(bool(tracks.audio), fixture == source)
                    self.assertEqual(fmt.editing_copy(output, ffmpeg, self.fail), output)
