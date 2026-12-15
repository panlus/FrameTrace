"""v1.1.2 targeted regressions for the GPT-6.3 Astra v1.1.1 audit findings (#04, #05, section 2/3)."""
from __future__ import annotations

import errno
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from frametrace import download_files, launcher
from frametrace.ai_providers import _payload_has_video_url, _read_openai_responses_stream
from scripts import build_release, setup_local_ai
from server import WORKSPACE, create_server
from tests.helpers import ROOT, video, workspace_temp


class _FakeSSEResp:
    def __init__(self, lines: list[bytes]):
        self.headers = {"Content-Type": "text/event-stream"}
        self._lines = lines

    def __iter__(self):
        return iter(self._lines)


class V112AuditFixTests(unittest.TestCase):
    # ---- #04 bookmark id reuse must not receive in-flight writes ----
    def test_04_reused_bookmark_id_rejects_stale_identity(self):
        with workspace_temp("v112-reuse-") as tmp:
            srv = create_server(0, data_dir=Path(tmp), tool_path=None)
            try:
                store = srv.store
                a, _ = store.save(video(url="https://www.youtube.com/watch?v=reuseAAAA01", title="A"))
                a_created, a_url = a["created_at"], a["url"]
                self.assertTrue(store.delete(a["id"]))
                time.sleep(1.1)  # guarantee a different created_at second
                b, _ = store.save(video(url="https://www.youtube.com/watch?v=reuseBBBB02", title="B"))
                with store._connect() as db:
                    if b["id"] == a["id"]:
                        with self.assertRaises(ValueError):
                            store._verify_bookmark_identity(db, b["id"], expected_created_at=a_created, expected_url=a_url)
                    row = store._verify_bookmark_identity(db, b["id"], expected_created_at=b["created_at"], expected_url=b["url"])
                    self.assertEqual(row["id"], b["id"])
                self.assertEqual(store.list_reports(b["id"]), [])
            finally:
                srv.server_close()

    # ---- #05 safe stop: graceful for the real instance, untouched for unrelated PIDs ----
    def test_05_stop_running_instance_graceful_and_never_kills_unrelated(self):
        with workspace_temp("v112-stop-") as tmp:
            data_dir = Path(tmp) / "data"
            srv = create_server(0, data_dir=data_dir, tool_path=None)
            srv.stop_token = "t" * 43  # assigned by DesktopSupervisor in production
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            marker = launcher._write_instance_marker(data_dir, srv.server_port, stop_token=srv.stop_token)
            try:
                self.assertTrue(launcher.is_frametrace_alive(srv.server_port))
                self.assertEqual(launcher.stop_running_instance(data_dir, timeout=6.0), "stopped_gracefully")
                t.join(timeout=6.0)
                self.assertFalse(t.is_alive())
            finally:
                launcher._remove_instance_marker(marker)
                srv.server_close()

            # Unrelated live process recorded as stale PID: must remain untouched
            other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                (data_dir / launcher.INSTANCE_FILENAME).write_text(json.dumps({
                    "port": 1, "pid": other.pid, "data_id": launcher.compute_data_id(data_dir), "stop_token": "x",
                }), encoding="utf-8")
                result = launcher.stop_running_instance(data_dir, app_root=Path(tmp) / "fake-app", timeout=1.0)
                self.assertEqual(result, "untouched_unverified_pid")
                self.assertIsNone(other.poll())
            finally:
                other.kill()
                other.wait(timeout=5)

            # Marker from another data dir is ignored
            (data_dir / launcher.INSTANCE_FILENAME).write_text(json.dumps({"port": 1, "pid": 4, "data_id": "0" * 16}), encoding="utf-8")
            self.assertEqual(launcher.stop_running_instance(data_dir, timeout=0.5), "mismatched_marker")

    # ---- Section 2: OpenAI Responses premature EOF ----
    def test_openai_responses_premature_eof_is_incomplete_stream(self):
        resp = _FakeSSEResp([b'data: {"type":"response.output_text.delta","delta":"{\\"title\\": \\"half"}\n'])
        out = _read_openai_responses_stream(resp, deadline=time.monotonic() + 30)
        self.assertEqual(out["finish_reason"], "incomplete_stream")

    def test_video_url_payload_detection_for_one_step_fallback(self):
        with_video = {"messages": [{"role": "user", "content": [{"type": "video_url", "video_url": {"url": "data:video/mp4;base64,AA"}}]}]}
        images = {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA"}}]}]}
        self.assertTrue(_payload_has_video_url(with_video))
        self.assertFalse(_payload_has_video_url(images))

    # ---- Section 3: exFAT (no hard-link) publish fallback never overwrites ----
    def test_posix_publish_without_hardlink_does_not_overwrite(self):
        def no_link(*a, **k):
            raise OSError(errno.ENOTSUP, "Operation not supported")

        fake_os = SimpleNamespace(**{k: getattr(os, k) for k in ("open", "close", "replace", "O_WRONLY", "O_CREAT", "O_EXCL", "rename", "path")})
        fake_os.name = "posix"
        fake_os.link = no_link
        with workspace_temp("v112-exfat-") as tmp:
            d = Path(tmp) / "downloads"
            d.mkdir()
            existing = d / "Clip - Author.mp4"
            existing.write_bytes(b"KEEP")
            src = d / "staging.mp4"
            src.write_bytes(b"NEW-MEDIA")
            with patch.object(download_files, "os", fake_os), patch.object(download_files, "media_file", return_value=True):
                dst = download_files.publish_media(src, d, {"title": "Clip", "uploader": "Author"}, "a" * 32)
            self.assertEqual(existing.read_bytes(), b"KEEP")
            self.assertNotEqual(dst, existing)
            self.assertEqual(dst.read_bytes(), b"NEW-MEDIA")
            self.assertFalse(src.exists())

    # ---- Section 3: AppleScript must not stack two `on error` inside one try ----
    def test_applescript_single_on_error_per_try(self):
        src = (ROOT / "frametrace/native_dialogs.py").read_text(encoding="utf-8")
        depth_errors: list[int] = []
        for line in src.splitlines():
            s = line.strip()
            if s == "try":
                depth_errors.append(0)
            elif s.startswith("on error") and depth_errors:
                depth_errors[-1] += 1
                self.assertLessEqual(depth_errors[-1], 1, line)
            elif s == "end try" and depth_errors:
                depth_errors.pop()

    # ---- setup_local_ai: missing scenedetect is reported even when faster_whisper exists ----
    def test_setup_local_ai_detects_missing_shot_detection(self):
        with workspace_temp("v112-ai-") as tmp:
            venv = Path(tmp) / ".venv"
            py = setup_local_ai._venv_python_path(venv)
            py.parent.mkdir(parents=True)
            py.write_bytes(b"")
            fake = SimpleNamespace(returncode=0, stdout=json.dumps({"missing": ["PySceneDetect 镜头切分"]}, ensure_ascii=False), stderr="")
            with patch("scripts.setup_local_ai.subprocess.run", return_value=fake):
                ok, missing = setup_local_ai._check_analysis_components(venv, ROOT)
            self.assertFalse(ok)
            self.assertIn("PySceneDetect 镜头切分", missing)

    # ---- Release hygiene: build-host Scripts wrappers and stray node_modules are rejected ----
    def test_release_rejects_scripts_dir_and_node_modules_outside_cobalt(self):
        with workspace_temp("v112-pkg-") as tmp:
            stage = Path(tmp) / "stage"
            build_release.stage_common_app_files(ROOT, stage)
            build_release.verify_clean_stage(stage)
            nm = stage / "tools/cobalt/node_modules/express/index.js"
            nm.parent.mkdir(parents=True)
            nm.write_text("x", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                build_release.verify_clean_stage(stage)
            build_release.verify_clean_stage(stage, allow_cobalt_node_modules=True)
            bad = stage / "frontend/node_modules/x.js"
            bad.parent.mkdir(parents=True)
            bad.write_text("x", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                build_release.verify_clean_stage(stage, allow_cobalt_node_modules=True)

    def test_readme_has_no_build_machine_path(self):
        self.assertNotIn("ChatGPT_Projs", (ROOT / "README.md").read_text(encoding="utf-8"))
        notices = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("GPL-3.0-or-later", notices)
        self.assertIn("yt-dlp", notices)


if __name__ == "__main__":
    unittest.main()
