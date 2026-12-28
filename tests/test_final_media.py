"""Offline regressions for bounded after_move evidence."""
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace import downloads as d
from tests.helpers import workspace_temp


class FinalMediaTests(unittest.TestCase):
    def test_oversized_diagnostic_and_oversized_final(self):
        valid = d.RESULT_PREFIX + '{"filepath":"fixture.mp4"}'
        large = "x" * (d.MAX_LINE + 1)
        for lines, expected in [
            ([large, valid], valid),
            ([valid, d.RESULT_PREFIX + large], ""),
            ([d.RESULT_PREFIX + large, valid], ""),
        ]:
            reader = d.OutputReader(io.StringIO("\n".join(lines)), lambda line: None)
            reader.read()
            self.assertEqual(reader.final, expected)
            self.assertLessEqual(len(reader.tail), 12000)

    def test_reel_requires_real_streams_even_with_declared_codecs(self):
        with workspace_temp("reel-probe-") as tmp:
            root = Path(tmp).resolve()
            file = root / "media.mkv"
            file.write_bytes(b"fixture")
            evidence = d.RESULT_PREFIX + json.dumps({"filepath": str(file), "vcodec": "vp9", "acodec": "aac"})
            with patch.object(d, "_probe_av", return_value=False) as probe:
                self.assertEqual(d.final_media(evidence, root, root / "ffmpeg.exe", require_probe=True), [])
                probe.assert_called_once_with(file, root / "ffmpeg.exe", None)

    def test_probe_only_after_unique_safe_evidence(self):
        with workspace_temp("final-evidence-") as tmp:
            root = Path(tmp).resolve()
            file = root / "media.mkv"
            file.write_bytes(b"fixture")
            evidence = d.RESULT_PREFIX + json.dumps({"filepath": str(file)})
            with patch.object(d, "_probe_av", return_value=True) as probe:
                for bad in ("", evidence + "\n" + evidence,
                            evidence.replace("media.mkv", "missing.mkv"),
                            d.RESULT_PREFIX + json.dumps({"filepath": str(root.parent / file.name)})):
                    self.assertEqual(d.final_media(bad, root, root / "ffmpeg.exe"), [])
                probe.assert_not_called()
                self.assertEqual(d.final_media(evidence, root, root / "ffmpeg.exe"), [file])
                (root / "other.mp4").touch()
                self.assertEqual(d.final_media(evidence, root, root / "ffmpeg.exe"), [])
                probe.assert_called_once()

    def test_generated_media_decodes_and_probe_rejects_invalid_bytes(self):
        ffmpeg = d.find_ffmpeg()
        if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            self.skipTest("requires local FFmpeg and ffprobe")
        with workspace_temp("final-decode-") as tmp:
            for ext in ("mp4", "mkv"):
                file = Path(tmp).resolve() / ("media." + ext)
                subprocess.run([str(ffmpeg), "-v", "error", "-f", "lavfi", "-i",
                                "color=s=32x32:d=0.2", "-f", "lavfi", "-i", "anullsrc",
                                "-t", "0.2", "-c:v", "mpeg4", "-c:a", "aac", str(file)],
                               check=True, timeout=15)
                self.assertTrue(d._probe_av(file, ffmpeg))
                subprocess.run([str(ffmpeg), "-v", "error", "-xerror", "-i", str(file),
                                "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                               check=True, timeout=15)
            invalid = Path(tmp) / "bad.mp4"
            invalid.write_bytes(b"invalid media")
            self.assertFalse(d._probe_av(invalid, ffmpeg))

    def test_installed_template_on_already_present_fixture(self):
        exe = Path(d.__file__).resolve().parents[1] / "tools/yt-dlp.exe"
        if not exe.is_file():
            self.skipTest("requires bundled yt-dlp")
        with workspace_temp("final-template-") as tmp:
            file = Path(tmp).resolve() / "media.mp4"
            file.write_bytes(b"existing fixture")
            info = dict(id="fixture", title="fixture", extractor="generic", extractor_key="Generic",
                        url="fixture-only:unused", ext="mp4", vcodec="h264", acodec="aac",
                        description="x" * (d.MAX_LINE + 1))
            result = subprocess.run([str(exe), "--ignore-config", "--no-cache-dir",
                                     "--load-info-json", "-", "--no-overwrites", "--no-simulate",
                                     "--no-post-overwrites", "-o", str(file), "--print", d.FINAL_TEMPLATE],
                                    input=json.dumps(info), text=True, capture_output=True,
                                    timeout=30, check=True)
            line = result.stdout.strip()
            self.assertTrue(line.startswith(d.RESULT_PREFIX))
            self.assertEqual(json.loads(line[len(d.RESULT_PREFIX):]),
                             dict(filepath=str(file), vcodec="h264", acodec="aac", title="fixture"))
            self.assertEqual(file.read_bytes(), b"existing fixture")
