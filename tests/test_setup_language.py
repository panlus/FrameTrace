"""Offline language checks for the installer, standalone shortcut and macOS app."""

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import setup_local_ai as setup
from tests.helpers import workspace_temp


class SetupLanguageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(workspace_temp("ai setup-")))
        self.args = ["--workspace", str(self.root), "--backend", "cpu"]
        self.enterContext(patch.object(setup, "detect_compute_backend", return_value={"label": "CPU", "backend": "cpu"}))

    def test_isolated_launch_honors_preference_and_one_time_override(self):
        data = self.root / "data"
        data.mkdir()
        saved = data / "settings.json"
        saved.write_text('{"language":"zh"}', encoding="utf-8")
        # The writable workspace is a data directory, not a source of modules.
        (self.root / "frametrace.py").write_text("raise AssertionError()", encoding="utf-8")
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(setup.__file__).resolve()),
               *self.args, "--dry-run"]
        for language, expected, unexpected in (
            ([], "本地 AI 环境", "Local AI setup"),
            (["--language", "en"], "Local AI setup", "本地 AI 环境"),
        ):
            run = subprocess.run(cmd + language, cwd=self.root, timeout=20, check=True,
                                 capture_output=True, encoding="utf-8")
            self.assertIn(expected, run.stdout)
            self.assertNotIn(unexpected, run.stdout)
            self.assertEqual(saved.read_text(encoding="utf-8"), '{"language":"zh"}')
            self.assertFalse((self.root / "tools").exists())

    def test_system_default_does_not_write_settings_or_install_anything(self):
        for language, title in (("zh", "本地 AI 环境"), ("en", "Local AI setup")):
            with (patch("frametrace.settings.system_language", return_value=language),
                  patch.object(setup.subprocess, "run") as run, redirect_stdout(io.StringIO()) as output):
                self.assertEqual(setup.main([*self.args, "--dry-run"]), 0)
                self.assertIn(title, output.getvalue())
                run.assert_not_called()
                self.assertFalse(list(self.root.iterdir()))

    def test_commands_are_identical_in_both_languages(self):
        for backend in ("cpu", "cuda", "macos"):
            zh, en = (setup.build_install_plan(self.root, backend=backend, include_douyin=True, english=english)
                      for english in (False, True))
            self.assertEqual([s["cmd"] for s in zh], [s["cmd"] for s in en])
            for a, b in zip(zh, en):
                self.assertNotEqual(a["title"], b["title"])
                self.assertNotRegex(b["title"], r"[\u4e00-\u9fff]")

    def test_dependency_probe_reports_english_component_names(self):
        python = setup._venv_python_path(self.root)
        python.parent.mkdir(parents=True)
        python.touch()
        response = subprocess.CompletedProcess([], 0, '{"missing":[]}')
        with patch.object(setup.subprocess, "run", return_value=response) as run:
            setup._check_analysis_components(self.root, self.root, english=True)
        code = run.call_args.args[0][-1]
        with patch("importlib.import_module", side_effect=ImportError), redirect_stdout(io.StringIO()) as output:
            exec(code, {})
        missing = json.loads(output.getvalue())["missing"]
        self.assertIn("audioread audio input", missing)
        self.assertIn("Audio-Separator vocal separation", missing)
        self.assertNotRegex(" ".join(missing), r"[\u4e00-\u9fff]")

    def test_repair_keeps_progress_and_reinstalls_audioread(self):
        (self.root / "tools/analysis/.venv").mkdir(parents=True)
        for language, title in (("en", "Repair audioread"), ("zh", "修复人声分离的 audioread")):
            missing = setup._analysis_labels(language == "en")["audioread"]
            with (patch.object(setup, "_check_analysis_components", side_effect=[(False, [missing]), (True, [])]) as check,
                  patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run,
                  redirect_stdout(io.StringIO()) as output):
                self.assertEqual(setup.main([*self.args, "--language", language]), 0)
                self.assertIn(f"[3/5] {title}", output.getvalue())
                self.assertIn("[5/5]", output.getvalue())
                self.assertEqual(run.call_args_list[2].args[0][-3:], ["--force-reinstall", "--no-deps", setup.AUDIOREAD])
                self.assertEqual([c.kwargs["english"] for c in check.call_args_list], [language == "en"] * 2)

    def test_failure_keeps_exit_code_pause_and_platform_retry_instructions(self):
        for language, bundle, message, prompt in (
            ("en", True, "menu bar", "Press Enter"),
            ("zh", True, "菜单栏", "按回车键"),
            ("en", False, "installation directory", "Press Enter"),
            ("zh", False, "安装目录运行", "按回车键"),
        ):
            with (patch.object(setup, "MAC_APP", bundle),
                  patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 17)),
                  patch("builtins.input", side_effect=EOFError) as pause,
                  redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as error):
                self.assertEqual(setup.main([*self.args, "--language", language, "--pause-on-error"]), 17)
                self.assertIn(message, error.getvalue())
                self.assertIn("17", error.getvalue())
                self.assertIn(prompt, pause.call_args.args[0])
                if language == "en":
                    self.assertNotRegex(error.getvalue(), r"[\u4e00-\u9fff]")
                if bundle:
                    self.assertNotIn("setup-", error.getvalue())

    def test_mac_post_install_check_uses_menu_bar_and_localized_diagnostic(self):
        with (patch.object(setup, "MAC_APP", True),
              patch.object(setup, "_check_analysis_components", return_value=(False, ["PyAV video decoding"])),
              patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)),
              redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as error):
            self.assertEqual(setup.main([*self.args, "--language", "en"]), 1)
            self.assertIn("PyAV video decoding", error.getvalue())
            self.assertIn("menu bar", error.getvalue())
            self.assertNotIn("setup-", error.getvalue())
