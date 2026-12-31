"""Offline Mac layout and contract checks. No Finder, signing or DMG success implied."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import unittest
import zipfile
from unittest.mock import Mock, patch

import server
from frametrace import __version__, mac_app
from frametrace.douyin_api import DouyinAPI, DouyinBridgeError, BRIDGE_SERVICE
from scripts import build_macos, build_release, setup_local_ai
from tests.helpers import workspace_temp, video
from tests.smoke_v09 import request, serving


class MacApplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(workspace_temp("mac-layout-"))).resolve()
        self.home = self.tmp / "测试 用户"
        self.root = self.bundle("Applications")
        self.state = self.home / "Library/Application Support/FrameTrace"
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(sys, "platform", "darwin"))

    def bundle(self, location):
        app = self.tmp / location / "FrameTrace.app/Contents"
        root = app / "Resources/FrameTrace"
        root.mkdir(parents=True)
        (app / "Info.plist").write_bytes(plistlib.dumps(build_macos.bundle_info()))
        return root

    def test_bundle_switch_reuses_library_settings_and_an_isolated_data_boundary(self):
        for index, root in enumerate([self.root, self.bundle("Replacement")]):
            with patch.object(server, "WORKSPACE", root), patch.object(server, "select_static_directory",
                    return_value=(root / "frontend/dist", "react")):
                for wrong in (root / "data", self.home / "other", self.state / "data/other"):
                    with self.assertRaises(ValueError):
                        server.create_server(0, wrong, tool_path=None)
                with serving(None) as srv:
                    self.assertEqual(srv.data_dir, self.state / "data")
                    self.assertEqual(srv.preprocess.workspace, self.state)
                    self.assertEqual(srv.pipeline.workspace, self.state)
                    health = request(srv, "GET", "/api/health")
                    self.assertTrue(health["capabilities"]["mac_app"])
                    self.assertEqual(health["version"], __version__)
                    if index == 0:
                        srv.store.save(video(notes="保留我的笔记"))
                        srv.settings.update({"glow_enabled": False})
                        (srv.data_dir / "douyin_cookie.txt").write_text("fixture", "utf8")
                    else:
                        self.assertEqual(srv.store.list()["items"][0]["notes"], "保留我的笔记")
                        self.assertFalse(srv.settings.get()["settings"]["glow_enabled"])
                        self.assertEqual((srv.data_dir / "douyin_cookie.txt").read_text("utf8"), "fixture")
                self.assertFalse(list(root.iterdir()))

    def test_source_and_windows_keep_original_scope(self):
        self.assertEqual(mac_app.user_workspace(self.tmp), self.tmp)
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(mac_app.user_workspace(self.root), self.root)
            self.assertFalse(self.state.exists())

    def test_finder_uses_bundled_paths_without_setting_up_ai(self):
        with patch.dict(os.environ, PATH="/untrusted", PYTHONPATH="bad", NODE_OPTIONS="bad"), patch("os.chdir"):
            data = mac_app.configure(self.root)
            self.assertEqual(data, self.state / "data")
            self.assertEqual(os.environ["PATH"].split(os.pathsep)[:2],
                             [str(self.root / "tools"), str(self.root / "runtime/node/bin")])
            self.assertNotIn("NODE_OPTIONS", os.environ)
            self.assertNotIn("PYTHONPATH", os.environ)
            self.assertFalse((self.state / "tools").exists())
            with patch("subprocess.run") as run:
                mac_app._install_ai(self.state, lambda: "zh")
            args = run.call_args_list[0].args[0]
            self.assertEqual(args[0], sys.executable)
            self.assertEqual(args[args.index("--workspace") + 1], str(self.state))
            self.assertNotIn("--with-douyin", args)

    def test_bundled_bridge_uses_mac_python_and_only_the_users_fixed_cookie_file(self):
        for rel in (build_macos.PYTHON, "tools/douyin-api/src/dtk/__init__.py",
                    "tools/douyin-api/guest/httpx/__init__.py", "tools/douyin-api/guest/wreq/__init__.py"):
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        process = Mock()
        process.poll.return_value = None
        health = dict(ok=True, service=BRIDGE_SERVICE, guest=True)
        posix = Mock(wraps=os, pathsep=os.pathsep, environ=os.environ)
        posix.name = "posix"
        with patch("frametrace.douyin_api.os", posix), patch("subprocess.Popen", return_value=process) as spawn, \
                patch.object(DouyinAPI, "health", return_value=health):
            for invalid in (self.tmp / "outside", self.state / "data/settings.json", self.root / "data/douyin_cookie.txt"):
                with self.assertRaises(DouyinBridgeError):
                    DouyinAPI.start(self.root, cookie_file=invalid)
            spawn.assert_not_called()
            client = DouyinAPI.start(self.root)
            try:
                self.assertTrue(client.guest)
                self.assertEqual(spawn.call_args.args[0][0], str(self.root / build_macos.PYTHON))
                env = spawn.call_args.kwargs["env"]
                self.assertEqual(env["FRAMETRACE_DOUYIN_COOKIE_FILE"], str(self.state / "data/douyin_cookie.txt"))
                self.assertIn(str(self.root / "tools/douyin-api/guest"), env["PYTHONPATH"])
            finally:
                client.close()

    def test_non_mac_and_invalid_notarization_fail_before_staging(self):
        out = self.tmp / "out"
        with patch.object(sys, "platform", "win32"), self.assertRaises(RuntimeError):
            build_macos.build(self.root, out, self.tmp)
        with patch("platform.machine", return_value="arm64"), self.assertRaises(ValueError):
            build_macos.build(self.root, out, self.tmp, profile="demo")
        self.assertFalse(out.exists())

    def test_mac_inputs_fail_closed_and_keep_existing_artifacts(self):
        for name in build_macos.INPUTS:
            (self.tmp / name).write_bytes(name.encode())
        manifest = "".join(f"{build_release.sha256_file(self.tmp / n)}  {n}\n" for n in build_macos.INPUTS)
        (self.tmp / "SHA256SUMS").write_text(manifest, "ascii")
        self.assertEqual(len(build_macos.verify_inputs(self.tmp)), len(build_macos.INPUTS))
        (self.tmp / "ffprobe").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "ffprobe"):
            build_macos.verify_inputs(self.tmp)
        artifact = self.tmp / "FrameTrace.dmg"
        artifact.write_bytes(b"existing")
        with patch("platform.machine", return_value="arm64"), self.assertRaises(FileExistsError):
            build_macos.build(self.root, self.tmp, self.tmp)
        self.assertEqual(artifact.read_bytes(), b"existing")

    def test_macho_id_is_not_a_load_but_external_dependencies_still_fail(self):
        lib = self.root / "libXau.6.dylib"
        name = "/DLC/PIL/.dylibs/libXau.6.dylib"
        own = f"{lib}:\n{name}\n"
        listing = f"{lib}:\n\t{name} (compatibility version 7.0.0, current version 7.0.0)\n"
        with patch("subprocess.check_output", side_effect=[
            listing + "\t@loader_path/libX.dylib\n\t/usr/lib/libSystem.B.dylib\n", own,
            listing + "\t/opt/homebrew/lib/libX.dylib\n", own,
            listing, f"{lib}:\n",
        ]):
            build_macos._check_dependencies(lib, "arm64")
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, "Non-relocatable"):
                    build_macos._check_dependencies(lib, "x86_64")

    def test_busy_image_retries_verification_but_bad_checksums_abort(self):
        busy = subprocess.CalledProcessError(1, "hdiutil", stderr="Resource temporarily unavailable")
        bad = subprocess.CalledProcessError(1, "hdiutil", stderr="checksum mismatch")
        with patch.object(build_macos, "run", side_effect=[busy, None, bad]) as run, \
                patch("time.sleep") as sleep, patch("sys.stderr"):
            build_macos.disk_operation("verify", "example.dmg")
            self.assertEqual(run.call_count, 2)
            with self.assertRaises(subprocess.CalledProcessError):
                build_macos.disk_operation("verify", "example.dmg")
            sleep.assert_called_once_with(2)

    def test_dmg_recipe_and_bundle_metadata(self):
        info = plistlib.loads((self.root.parents[1] / "Info.plist").read_bytes())
        self.assertEqual(info["CFBundleExecutable"], "FrameTrace")
        self.assertEqual(info["CFBundleShortVersionString"], __version__)
        self.assertTrue(info["LSUIElement"])
        with patch.object(Path, "symlink_to") as link, patch.object(build_macos, "run") as run:
            build_macos._disk_image(self.tmp, self.tmp / "FrameTrace.dmg", None, None)
            link.assert_called_once_with("/Applications", target_is_directory=True)
            self.assertEqual([c.args[1] for c in run.call_args_list], ["create", "verify"])
            self.assertIn("-srcfolder", run.call_args_list[0].args)

    def test_optional_ai_validates_workers_from_app_and_environment_from_user(self):
        venv = self.state / "tools/analysis/.venv"
        python = setup_local_ai._venv_python_path(venv)
        python.parent.mkdir(parents=True)
        python.touch()
        with patch.object(setup_local_ai, "MAC_APP", True), patch("subprocess.run") as run:
            run.return_value = Mock(returncode=0, stdout='{"missing":[]}')
            self.assertEqual(setup_local_ai._check_analysis_components(venv, self.state), (True, []))
            self.assertEqual(run.call_args.kwargs["cwd"], setup_local_ai.ROOT)
            self.assertEqual(run.call_args.args[0][0], str(python))

    def test_notary_rejection_stops_before_stapling(self):
        with patch.object(Path, "symlink_to"), patch.object(build_macos, "run") as run:
            run.return_value.stdout = '{"status":"Invalid","id":"rejected"}'
            with self.assertRaisesRegex(RuntimeError, "rejected"):
                build_macos._disk_image(self.tmp, self.tmp / "FrameTrace.dmg", "Developer ID", "demo")
            self.assertEqual(run.call_args.args[1:3], ("notarytool", "submit"))

    def test_failed_bundled_smoke_prevents_export_and_removes_staging(self):
        out = self.tmp / "out"
        with zipfile.ZipFile(self.tmp / "cobalt.zip", "w") as archive:
            archive.writestr(f"cobalt-{build_macos.COBALT}/api/package.json", '{"version":"11.7.1"}')
        for name in ("ffmpeg", "ffprobe", "ffmpeg-LICENSE"):
            (self.tmp / name).write_bytes(b"fixture")
        self.enterContext(patch("platform.machine", return_value="arm64"))
        for fn in ("verify_inputs", "_unpack", "_stage_python", "_stage_cobalt", "_launcher", "_sign"):
            self.enterContext(patch.object(build_macos, fn))
        with patch.object(build_macos, "run", side_effect=RuntimeError("smoke failed")) as run, \
                patch.object(build_macos, "_disk_image") as dmg:
            with self.assertRaisesRegex(RuntimeError, "smoke failed"):
                build_macos.build(build_release.ROOT, out, self.tmp)
            self.assertEqual(run.call_args.args[1], "--self-test")
            dmg.assert_not_called()
            self.assertEqual(list(out.iterdir()), [])
