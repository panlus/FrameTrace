"""v1.1.1 cross-platform (macOS/POSIX) compatibility and P2 polish regressions."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import frametrace
from frametrace.ai_providers import (
    AIProviderStore,
    ProviderCallError,
    _send_completion_request,
    list_provider_models,
)
from frametrace.cobalt import Cobalt
from frametrace.douyin_api import DouyinAPI, DouyinBridgeError
from frametrace.downloads import find_ffmpeg
from frametrace.export_report import find_chromium_browser
from frametrace import native_dialogs
from frametrace.preprocess import PreprocessError, run_scene_worker
from frametrace.settings import SettingsStore, local_directory, posix_directory, windows_directory
from frametrace.tools import find_yt_dlp
from frametrace.transcribe import TranscribeError, run_transcribe_worker
from server import WORKSPACE
from tests.helpers import video, workspace_temp
from tests.smoke_v09 import request, serving


class CrossPlatformAndP2Tests(unittest.TestCase):
    def test_version_unified_to_1_1_4(self):
        self.assertEqual(frametrace.__version__, "1.1.4")
        with workspace_temp("v112-ver-") as tmp, serving(Path(tmp)) as srv:
            health = request(srv, "GET", "/api/health")
            self.assertEqual(health["version"], "1.1.4")

    def test_posix_directory_validation_and_local_dispatch(self):
        self.assertEqual(posix_directory("/Users/example/Movies/FrameTrace/"), "/Users/example/Movies/FrameTrace")
        self.assertEqual(posix_directory("/"), "/")
        for bad in ("", "relative/path", "C:\\Windows", "//network/share", "/Users/../etc", "/Users/./test", "/Users//double", "/bad\x00path"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                posix_directory(bad)

        with patch("frametrace.settings.os.name", "posix"):
            self.assertEqual(local_directory("/Volumes/Media/Refs/"), "/Volumes/Media/Refs")
            with self.assertRaises(ValueError):
                local_directory("D:\\Refs")
        with patch("frametrace.settings.os.name", "nt"):
            self.assertEqual(local_directory("d:/Refs/"), "D:\\Refs")
            self.assertEqual(windows_directory("d:/Refs/"), "D:\\Refs")

    def test_macos_open_file_and_reveal_in_finder(self):
        task_id = "c" * 32
        with workspace_temp("v111-macopen-") as tmp, serving(Path(tmp)) as srv:
            media = srv.store.download_directory / "clip.mp4"
            media.parent.mkdir(parents=True, exist_ok=True)
            media.write_bytes(b"mp4-bytes")
            srv.store.record_download(video()["url"], task_id, ["clip.mp4"])

            with patch("server.sys.platform", "darwin"), patch("server.subprocess.run") as run_mock:
                self.assertEqual(request(srv, "POST", f"/api/downloads/{task_id}/open-file", {}), {"ok": True})
                self.assertEqual(run_mock.call_args.args[0], ["/usr/bin/open", str(media)])

                self.assertEqual(request(srv, "POST", f"/api/downloads/{task_id}/open-folder", {}), {"ok": True})
                self.assertEqual(run_mock.call_args.args[0], ["/usr/bin/open", "-R", str(media)])

                run_mock.side_effect = OSError("Finder unavailable")
                err = request(srv, "POST", f"/api/downloads/{task_id}/open-folder", {}, expected=500)
                self.assertEqual(err["error"]["code"], "open_failed")

    def test_macos_osascript_native_pickers_and_server_routes(self):
        with patch("frametrace.native_dialogs.sys.platform", "darwin"), \
             patch("frametrace.settings.os.name", "posix"):
            ok_dir = SimpleNamespace(returncode=0, stdout="/Users/example/Movies/FrameTrace/\n", stderr="")
            with patch("frametrace.native_dialogs.subprocess.run", return_value=ok_dir) as run_mock:
                chosen = native_dialogs.pick_directory(title="选择目录")
                self.assertEqual(chosen, "/Users/example/Movies/FrameTrace")
                cmd = run_mock.call_args.args[0]
                self.assertEqual(cmd[0], "/usr/bin/osascript")
                self.assertIn("choose folder", cmd[2])

            cancelled = SimpleNamespace(returncode=0, stdout="\n", stderr="")
            with patch("frametrace.native_dialogs.subprocess.run", return_value=cancelled):
                self.assertIsNone(native_dialogs.pick_directory())
                self.assertIsNone(native_dialogs.pick_media_file())

            ok_file = SimpleNamespace(returncode=0, stdout="/Users/example/Movies/demo.mp4\n", stderr="")
            with patch("frametrace.native_dialogs.subprocess.run", return_value=ok_file) as run_mock:
                chosen_file = native_dialogs.pick_media_file()
                self.assertTrue(chosen_file.endswith("demo.mp4"))
                cmd = run_mock.call_args.args[0]
                self.assertIn("choose file", cmd[2])
                self.assertIn("mp4", cmd)

        with workspace_temp("v111-macpick-") as tmp, serving(Path(tmp)) as srv:
            with patch("server.sys.platform", "darwin"), \
                 patch("server.pick_directory", return_value="/Users/example/Movies"):
                res = request(srv, "POST", "/api/system/pick-directory", {})
                self.assertEqual(res, {"cancelled": False, "path": "/Users/example/Movies"})

    def test_macos_find_chromium_browser(self):
        with workspace_temp("v111-macbrowser-") as tmp:
            fake_home = Path(tmp)
            chrome = fake_home / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
            chrome.parent.mkdir(parents=True, exist_ok=True)
            chrome.write_bytes(b"fake-mach-o")
            with patch.dict(os.environ, {"FRAMETRACE_PDF_BROWSER": ""}, clear=False), \
                 patch("frametrace.export_report.sys.platform", "darwin"), \
                 patch("frametrace.export_report.Path.home", return_value=fake_home), \
                 patch("frametrace.export_report.Path.is_file", autospec=True, side_effect=lambda p: p == chrome):
                found = find_chromium_browser()
                self.assertEqual(found, chrome)

    def test_cobalt_start_skips_netstat_on_non_windows(self):
        fake_proc = MagicMock()
        fake_proc.poll.return_value = None
        fake_proc.pid = 43210

        with workspace_temp("v111-cobalt-posix-") as tmp:
            root = Path(tmp)
            (root / "tools/cobalt/api").mkdir(parents=True)
            with patch("frametrace.cobalt.os.name", "posix"), \
                 patch("frametrace.cobalt.subprocess.Popen", return_value=fake_proc), \
                 patch("frametrace.cobalt.subprocess.check_output") as check_out, \
                 patch.object(Cobalt, "api", side_effect=lambda payload=None: {"cobalt": {"version": "11.7.1", "url": f"http://127.0.0.1:{client_port['p']}/"}}):
                client_port = {"p": 0}
                orig_init = Cobalt.__init__

                def capture_init(self_c, process, port):
                    client_port["p"] = port
                    orig_init(self_c, process, port)

                with patch.object(Cobalt, "__init__", capture_init):
                    client = Cobalt.start(root)
                self.assertIsNotNone(client)
                check_out.assert_not_called()
                client.close()

    def test_posix_venv_site_packages_stale_pyvenv_and_extensionless_tools(self):
        with workspace_temp("v111-venv-") as tmp:
            root = Path(tmp)
            venv = root / "tools/analysis/.venv"
            sp = venv / "lib/python3.12/site-packages"
            bin_py = venv / "bin/python3"
            sp.mkdir(parents=True)
            bin_py.parent.mkdir(parents=True)
            bin_py.write_bytes(b"#!/bin/sh\n")

            with patch("frametrace.douyin_api.os.name", "posix"):
                resolved_py, site_paths = DouyinAPI._resolve_venv_python(venv)
                self.assertEqual(resolved_py, bin_py)
                self.assertEqual(site_paths, [sp.resolve()])

            # Stale cross-machine pyvenv.cfg detection
            (venv / "pyvenv.cfg").write_text(
                "home = /nonexistent/other_machine/python312/bin\nexecutable = /nonexistent/other_machine/python312/bin/python3.12\n",
                encoding="utf-8",
            )
            for simulated_os in ("nt", "posix"):
                with patch("frametrace.douyin_api.os.name", simulated_os):
                    hint = DouyinAPI._venv_stale_hint(venv)
                    self.assertIsNotNone(hint)
                    self.assertIn("pyvenv.cfg", hint)
                    stale_py, stale_sp = DouyinAPI._resolve_venv_python(venv)
                    self.assertFalse(stale_py.is_file())
                    self.assertEqual(stale_sp, [])

            media = root / "sample.mp4"
            media.write_bytes(b"data")
            with self.assertRaises(PreprocessError) as prep_ctx:
                run_scene_worker(media, workspace=root)
            self.assertIn("pyvenv.cfg", str(prep_ctx.exception))
            with self.assertRaises(TranscribeError) as tr_ctx:
                run_transcribe_worker(media, workspace=root)
            self.assertIn("pyvenv.cfg", str(tr_ctx.exception))

            dy_venv = root / "tools/douyin-api/.venv"
            dy_venv.mkdir(parents=True)
            (dy_venv / "pyvenv.cfg").write_text("home = Z:\\NoSuchMachine\\Python312\n", encoding="utf-8")
            with self.assertRaises(DouyinBridgeError) as dy_ctx:
                DouyinAPI.start(root)
            self.assertIn("pyvenv.cfg", str(dy_ctx.exception))

            # Extensionless tools/ffmpeg & tools/yt-dlp on POSIX
            tools_dir = root / "tools"
            tools_dir.mkdir(exist_ok=True)
            ff = tools_dir / "ffmpeg"
            ff.write_bytes(b"#!/bin/sh\n")
            ff.chmod(0o755)
            yt = tools_dir / "yt-dlp"
            yt.write_bytes(b"#!/bin/sh\n")
            yt.chmod(0o755)
            yt_exe = tools_dir / "yt-dlp.exe"
            yt_exe.write_bytes(b"MZ")
            with patch("frametrace.downloads.os.name", "posix"):
                self.assertEqual(find_ffmpeg(root, ""), ff.resolve())
            with patch("frametrace.tools.os.name", "posix"):
                self.assertEqual(find_yt_dlp(root), str(yt.resolve()))

    def test_posix_ai_providers_0600_batch_filter_and_402_max_tokens_hint(self):
        with workspace_temp("v111-p2-") as tmp:
            data_dir = Path(tmp)
            store = AIProviderStore(data_dir, WORKSPACE)
            with patch("frametrace.ai_providers.os.name", "posix"), \
                 patch("frametrace.ai_providers.os.chmod") as chmod_mock:
                store.create({
                    "name": "Test OpenRouter",
                    "base_url": "https://openrouter.ai/api/v1",
                    "model": "google/gemini-3.8-flash",
                    "api_key": "sk-or-v1-testsecret123456",
                    "supports_vision": True,
                })
                chmod_mock.assert_called()
                self.assertEqual(chmod_mock.call_args.args[1], 0o600)

        # OpenRouter :batch async models must be filtered out
        fake_models_doc = json.dumps({
            "data": [
                {"id": "openai/gpt-6.3-astra", "architecture": {"input_modalities": ["text", "image", "video"], "output_modalities": ["text"]}},
                {"id": "openai/gpt-6.3-astra:batch", "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}},
                {"id": "anthropic/claude-sonnet-4.6:batch", "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}},
            ]
        }).encode("utf-8")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        with patch("frametrace.ai_providers.urlopen", return_value=_FakeResp(fake_models_doc)):
            listed = list_provider_models({
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": "sk-or-test",
                "model": "",
                "supports_vision": True,
            })
        ids = [m["id"] for m in listed["models"]]
        self.assertIn("openai/gpt-6.3-astra", ids)
        self.assertFalse(any(":batch" in mid for mid in ids), ids)

        # HTTP 402 lower max_tokens actionable Chinese message
        err_body = json.dumps({
            "error": {
                "message": "This request requires more credits, or fewer max_tokens. You requested up to 32768 tokens, which can only afford 11200.",
                "code": 402,
            }
        }).encode("utf-8")
        http_402 = HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            402,
            "Payment Required",
            hdrs=None,
            fp=io.BytesIO(err_body),
        )
        with patch("frametrace.ai_providers.build_opener") as opener_mock:
            opener_mock.return_value.open.side_effect = http_402
            with self.assertRaises(ProviderCallError) as ctx:
                _send_completion_request(
                    "https://openrouter.ai/api/v1/chat/completions",
                    "sk-or-test",
                    {"model": "openai/gpt-6.3-astra", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 32768},
                    timeout=10.0,
                )
        self.assertEqual(ctx.exception.code, "insufficient_balance")
        self.assertEqual(ctx.exception.status, 402)
        self.assertIn("底层调试参数", str(ctx.exception))
        self.assertIn("最大输出 Token", str(ctx.exception))

    def test_third_party_notices_complete(self):
        notices = (WORKSPACE / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
        for term in ("Stack.tsx", "react-markdown", "remark-gfm", "Python-Markdown", "Simple Icons", "pystray", "Pillow"):
            self.assertIn(term, notices)


if __name__ == "__main__":
    unittest.main()
