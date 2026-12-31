"""YouTube stream inventory, selection and publication. No remote requests."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from frametrace import downloads as d
from frametrace.storage import LibraryStore
from frametrace.tools import find_yt_dlp
from tests.helpers import ROOT, workspace_temp


VIDEO = {"format_id": "248", "vcodec": "vp9", "acodec": "none"}
AUDIO = {"format_id": "251", "vcodec": "none", "acodec": "opus"}


class YouTubeAudioEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace_temp("yt-inventory-"))).resolve()
        self.file = self.root / "media.webm"
        self.file.write_bytes(b"test media")
        self.info = dict(VIDEO, filepath=str(self.file), formats=[VIDEO], requested_formats=[])
        self.ff = self.root / "ffmpeg"

    def check_result(self, changes, **kwargs):
        record = d.RESULT_PREFIX + json.dumps(self.info | changes)
        return d.final_media(record, self.root, self.ff, **kwargs)

    def test_only_matching_single_selection_with_no_audio_in_entire_inventory(self):
        with patch.object(d, "_probe_av", return_value=True) as probe:
            self.assertEqual(self.check_result({}, youtube=True), [self.file])
            probe.assert_called_once_with(self.file, self.ff, None, allow_video_only=True,
                                          sample_video=True, standalone_probe=True)
            probe.reset_mock()
            self.check_result({})
            probe.assert_called_once_with(self.file, self.ff, None)

    def test_ambiguous_or_contradictory_inventory_never_relaxes_probe(self):
        for change in (
            {"formats": []}, {"formats": None}, {"formats": [None]}, {"formats": [VIDEO, AUDIO]},
            {"formats": [VIDEO, dict(VIDEO, height=2160, acodec="aac", format_id="22")]},
            {"formats": [VIDEO, {"format_id": "999", "vcodec": "none"}]},
            {"formats": [VIDEO, {"acodec": "unknown"}]}, {"formats": [VIDEO, VIDEO]},
            {"format_id": "unlisted"}, {"vcodec": "av01"}, {"acodec": "aac"}, {"acodec": None},
            {"requested_formats": [VIDEO, AUDIO]}, {"requested_formats": [VIDEO]},
            {"requested_formats": None}, {"requested_formats": False},
        ):
            with self.subTest(change=change), patch.object(d, "_probe_av", return_value=False) as probe:
                self.assertEqual(self.check_result(change, youtube=True), [])
                probe.assert_called_once_with(self.file, self.ff, None, allow_video_only=False,
                                              sample_video=False, standalone_probe=True)

    def test_declared_audio_does_not_replace_the_file_probe(self):
        with patch.object(d, "_probe_av", return_value=False) as probe:
            self.assertEqual(self.check_result({"acodec": "opus", "formats": [VIDEO, AUDIO]}, youtube=True), [])
            self.assertEqual(self.check_result({"requested_formats": [VIDEO, AUDIO]}, youtube=True), [])
            self.assertEqual(probe.call_count, 2)

    def test_standalone_probe_and_missing_probe(self):
        doc = {"streams": [{"codec_name": "vp9", "codec_type": "video", "nb_read_frames": "3",
                            "disposition": {"attached_pic": 0}}]}
        with (patch("frametrace.preprocess.find_ffprobe") as lookup,
              patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                  [], 0, stdout=json.dumps(doc).encode())) as run):
            lookup.return_value = None
            self.assertEqual(self.check_result({}, youtube=True), [])
            run.assert_not_called()
            # Put the stand-in outside the media staging directory.
            with workspace_temp("yt-probe-") as tmp:
                probe = Path(tmp) / "ffprobe"
                probe.touch()
                lookup.return_value = probe
                for binary in (self.ff, None):
                    self.ff = binary
                    self.assertEqual(self.check_result({}, youtube=True), [self.file])
                    lookup.assert_called_with(binary)
                    self.assertEqual(run.call_args.args[0][0], str(probe))
                    self.assertEqual(self.check_result({"formats": [VIDEO, AUDIO]}, youtube=True), [])

    def test_single_frame_is_not_playable_silent_video(self):
        ffmpeg = d.find_ffmpeg()
        if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("requires local FFmpeg and FFprobe")
        self.ff = ffmpeg
        self.file.unlink()
        self.file = self.root / "media.mp4"
        self.info["filepath"] = str(self.file)
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64",
                        "-frames:v", "1", "-c:v", "mpeg4", self.file], check=True, timeout=15)
        self.assertEqual(self.check_result({}, youtube=True), [])


class YouTubeAudioPipelineTests(unittest.TestCase):
    def test_split_audio_silent_video_and_lost_audio_both_output_modes(self):
        ffmpeg = d.find_ffmpeg()
        exe = find_yt_dlp(ROOT)
        if not exe or not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("requires local yt-dlp, FFmpeg and FFprobe")
        probe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
        encoders = subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"], timeout=15)
        if not all(c in encoders for c in (b"libvpx-vp9 ", b"libopus ", b"libx264 ", b"aac ")):
            self.skipTest("fixture encoders unavailable")
        root = Path(self.enterContext(workspace_temp("yt-audio-"))).resolve()
        video, audio = root / "silent.webm", root / "tone.webm"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1",
                        "-an", "-c:v", "libvpx-vp9", "-cpu-used", "8", "-deadline", "realtime", video],
                       timeout=30, check=True)
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=d=1",
                        "-vn", "-c:a", "libopus", audio], timeout=30, check=True)
        streams = [dict(VIDEO, url=video.as_uri(), height=180, width=320, ext="webm"),
                   dict(AUDIO, url=audio.as_uri(), ext="webm")]
        fixture = root / "fixture.json"
        store = LibraryStore(root / "library.db")
        manager = d.DownloadManager(root / "downloads", exe, store)
        self.addCleanup(manager.close)
        attempt = manager._attempt
        evidence = []

        def local(task_id, target, args, *rest, **kwargs):
            # Keep the production selector, output template, subprocess and validation.
            cmd = args[:args.index("--")] + ["--enable-file-urls", "--load-info-json", str(fixture)]
            result = attempt(task_id, target, cmd, *rest, **kwargs)
            if result[0] == 0:
                info = json.loads(result[1][len(d.RESULT_PREFIX):])
                evidence.append(info)
                if scenario == "lost":
                    # Simulate a muxer returning success and claiming the audio is present.
                    shutil.copyfile(video, info["filepath"])
            return result

        for mode in ("original", "editing_mp4"):
            url = "https://youtu.be/" + ("fixtureAv01" if mode == "original" else "fixtureAv02")
            manager.set_preferences("480p" if mode == "original" else "best", mode)
            for scenario in ("silent", "split", "lost"):
                with self.subTest(mode=mode, scenario=scenario):
                    silent = scenario == "silent"
                    fixture.write_text(json.dumps(dict(id="fixture", title="Test", extractor="fixture",
                                                       formats=streams[:1] if silent else streams)), encoding="utf8")
                    before = store.get_download(url)
                    evidence.clear()
                    with patch.object(manager, "_attempt", local):
                        task = manager.start(url)
                        with manager._lock:
                            worker = manager._workers.get(task["id"])
                        if worker:
                            worker.join(45)
                        state = manager.get(task["id"])
                    self.assertEqual(len(evidence), 1, state)
                    self.assertNotIn("file:", json.dumps(evidence))
                    self.assertCountEqual(evidence[0]["formats"], [VIDEO] if silent else [VIDEO, AUDIO])
                    self.assertEqual(evidence[0]["requested_formats"], [] if silent else [VIDEO, AUDIO])
                    if scenario == "lost":
                        self.assertEqual(state["status"], "failed", state)
                        self.assertEqual(state["attempts"][-1]["category"], "validation")
                        self.assertEqual(state["files"], [])
                        self.assertEqual(store.get_download(url), before)
                        self.assertFalse((manager.staging / task["id"]).exists())
                        continue
                    self.assertEqual(state["status"], "completed", state)
                    self.assertEqual(len(state["files"]), 1)
                    out = manager.directory / state["files"][0]
                    doc = json.loads(subprocess.check_output([probe, "-v", "error", "-show_entries",
                                     "stream=codec_name,codec_type", "-of", "json", out], timeout=15))
                    codecs = {s["codec_type"]: s["codec_name"] for s in doc["streams"]}
                    expected = {"video": "vp9" if mode == "original" else "h264"}
                    if not silent:
                        expected["audio"] = "opus" if mode == "original" else "aac"
                    self.assertEqual(codecs, expected)
                    if mode == "editing_mp4":
                        self.assertEqual(out.suffix, ".mp4")
                    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", out, "-f", "null", "-"],
                                   check=True, timeout=20)
        self.assertEqual(len(list(manager.directory.iterdir())), 4)
