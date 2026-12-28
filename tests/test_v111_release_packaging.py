"""v1.1.1 release packaging hygiene audit and local AI hardware auto-detection tests."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from scripts import build_release, setup_local_ai
from tests.helpers import ROOT, workspace_temp


class ReleasePackagingAndLocalAISetupTests(unittest.TestCase):
    def test_copy_excludes_experimental_login_and_browser(self):
        with workspace_temp("dy-exclusions-") as tmp:
            fixture, stage = Path(tmp) / "inputs", Path(tmp) / "stage"
            # Replace just these input directories, never create experimental files in the repo.
            for name in ("frametrace/douyin_login.py", "frametrace/douyin_bridge.py",
                         "tools/douyin-api/pyproject.toml", "tools/douyin-api/src/dtk/__init__.py",
                         "tools/douyin-api/browser/marker"):
                path = fixture / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            workspace = MagicMock()
            workspace.__truediv__.side_effect = lambda name: (
                fixture if name in ("frametrace", "tools/douyin-api") else ROOT
            ) / name
            build_release.stage_common_app_files(workspace, stage)
            self.assertTrue((stage / "frametrace/douyin_bridge.py").is_file())
            self.assertTrue((stage / "tools/douyin-api/src/dtk/__init__.py").is_file())
            self.assertFalse((stage / "frametrace/douyin_login.py").exists())
            self.assertFalse((stage / "tools/douyin-api/browser").exists())

    def test_stage_common_app_files_passes_hygiene_and_rejects_leaks(self):
        with workspace_temp("v111-pkg-") as tmp:
            stage = Path(tmp) / "stage-clean"
            build_release.stage_common_app_files(ROOT, stage)
            audit = build_release.verify_clean_stage(stage)
            self.assertGreater(audit["files"], 30)

            # Injecting any forbidden artifact must fail closed
            for leak_rel, is_dir in (
                ("data/frametrace.db", False),
                ("snapshots/old.zip", False),
                ("_待删除_20261203/foo.txt", False),
                ("frontend/.dist-previous-123/index.html", False),
                ("react-ui/node_modules/pkg/index.js", False),
                ("tools/analysis/.venv/pyvenv.cfg", False),
                ("runtime/python/python312._pth", False),
                ("runtime/python/Scripts/pip3.exe", False),
                ("ai_providers.json", False),
                ("douyin_cookie.txt", False),
                ("frametrace/douyin_login.py", False),
                ("tools/douyin-api/browser", True),
            ):
                with self.subTest(leak=leak_rel):
                    target = stage / leak_rel
                    if is_dir:
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(b"leak")
                    try:
                        with self.assertRaises(RuntimeError):
                            build_release.verify_clean_stage(stage)
                    finally:
                        # Clean up injected leak back to pristine stage
                        cur = target
                        if cur.is_file():
                            cur.unlink()
                            cur = cur.parent
                        while cur != stage and cur.is_dir() and not any(cur.iterdir()):
                            cur.rmdir()
                            cur = cur.parent
            # Re-verify clean after removing injected test leaks
            build_release.verify_clean_stage(stage)

    def test_setup_local_ai_gpu_cpu_macos_detection_and_dry_run(self):
        # 1. NVIDIA GPU detected via nvidia-smi
        fake_nvidia = SimpleNamespace(returncode=0, stdout="NVIDIA GeForce RTX 4090, 572.16\n", stderr="")
        with patch("scripts.setup_local_ai.sys.platform", "win32"), \
             patch("scripts.setup_local_ai.os.name", "nt"), \
             patch("scripts.setup_local_ai.shutil.which", return_value=r"C:\Windows\System32\nvidia-smi.exe"), \
             patch("scripts.setup_local_ai.subprocess.run", return_value=fake_nvidia):
            hw = setup_local_ai.detect_compute_backend()
            self.assertEqual(hw["backend"], "cuda")
            self.assertIn("RTX 4090", hw["label"])

            plan_cuda = setup_local_ai.build_install_plan(ROOT, backend="cuda", include_analysis=True, include_douyin=True)
            joined_cuda = "\n".join(" ".join(step["cmd"]) for step in plan_cuda)
            self.assertIn("https://download.pytorch.org/whl/cu128", joined_cuda)
            self.assertIn("onnxruntime-gpu", joined_cuda)
            self.assertIn("tools\\douyin-api", joined_cuda.replace("/", "\\"))

        # 2. Windows laptop without NVIDIA GPU -> lightweight CPU wheels
        with patch("scripts.setup_local_ai.sys.platform", "win32"), \
             patch("scripts.setup_local_ai.os.name", "nt"), \
             patch("scripts.setup_local_ai.shutil.which", return_value=None), \
             patch("scripts.setup_local_ai.Path.is_file", return_value=False):
            hw_cpu = setup_local_ai.detect_compute_backend()
            self.assertEqual(hw_cpu["backend"], "cpu")

        with patch("scripts.setup_local_ai.os.name", "nt"):
            plan_cpu = setup_local_ai.build_install_plan(ROOT, backend="cpu", include_analysis=True, include_douyin=False)
            joined_cpu = "\n".join(" ".join(step["cmd"]) for step in plan_cpu)
            self.assertIn("https://download.pytorch.org/whl/cpu", joined_cpu)
            self.assertNotIn("onnxruntime-gpu", joined_cpu)
            self.assertIn("onnxruntime", joined_cpu)

        # 3. macOS Apple Silicon
        with patch("scripts.setup_local_ai.sys.platform", "darwin"), \
             patch("scripts.setup_local_ai.platform.machine", return_value="arm64"):
            hw_mac = setup_local_ai.detect_compute_backend()
            self.assertEqual(hw_mac["backend"], "macos")
            self.assertIn("Apple Silicon", hw_mac["label"])

        # 4. Dry-run CLI exits 0 offline without mutating disk
        rc = setup_local_ai.main(["--workspace", str(ROOT), "--backend", "cpu", "--dry-run"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
