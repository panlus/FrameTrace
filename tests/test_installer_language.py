"""Offline checks for Inno's language selection, upgrade and uninstall paths."""

from pathlib import Path
import re
import shutil
import unittest

from scripts import build_release
from tests.helpers import ROOT, workspace_temp


ISS = (ROOT / "installer/FrameTrace.iss").read_text(encoding="utf-8-sig")
ZH = (ROOT / "installer/ChineseSimplified.isl").read_text(encoding="utf-8-sig")


def section(name, source=ISS):
    return source.split(f"[{name}]\n", 1)[1].split("\n[", 1)[0]


def messages(name, source, prefix=""):
    return dict(re.findall(rf"^{re.escape(prefix)}(\w+)=(.+)$", section(name, source), re.M))


class InstallerLanguageTests(unittest.TestCase):
    def test_ui_language_preselection_and_manual_override(self):
        setup = messages("Setup", ISS)
        self.assertEqual(setup["LanguageDetectionMethod"], "uilanguage")
        self.assertEqual(setup["ShowLanguageDialog"], "yes")
        self.assertEqual(setup["UsePreviousLanguage"], "no")
        languages = re.findall(r'^Name: "(\w+)"; MessagesFile: "([^"]+)"', section("Languages"), re.M)
        self.assertEqual(languages[0], ("english", "compiler:Default.isl"))
        self.assertEqual(dict(languages)["chinesesimplified"], "compiler:Default.isl,ChineseSimplified.isl")
        self.assertEqual(dict(languages)["chinesehant"], dict(languages)["chinesesimplified"])
        # Inno does not match Traditional and Simplified Chinese by primary ID alone.
        self.assertEqual(messages("LangOptions", ZH)["LanguageID"], "$0804")
        self.assertEqual(messages("LangOptions", ISS, "chinesehant.")["LanguageID"], "$0404")

    def test_both_languages_cover_tasks_shortcuts_and_exit_prompts(self):
        en = messages("CustomMessages", ISS, "english.")
        zh = messages("CustomMessages", ZH)
        used = set(re.findall(r"\{cm:(\w+)|CustomMessage\('(\w+)'\)", ISS))
        keys = {constant or code for constant, code in used}
        inherited = {"CreateDesktopIcon", "AdditionalIcons", "UninstallProgram", "LaunchProgram"}
        self.assertFalse(keys - inherited - en.keys())
        self.assertFalse(keys - zh.keys())
        for key in keys - inherited - {"SetupLanguage"}:
            self.assertNotRegex(en[key], r"[\u4e00-\u9fff]")
            self.assertRegex(zh[key], r"[\u4e00-\u9fff]")
        self.assertEqual((zh["SetupLanguage"], en["SetupLanguage"]), ("zh", "en"))
        self.assertIn("--pause-on-error --language {cm:SetupLanguage}", section("Run"))
        self.assertNotIn("--language", section("Icons"))
        self.assertNotRegex(section("Icons") + section("Run") + section("Tasks"), r"[\u4e00-\u9fff]")

    def test_upgrade_preserves_identity_and_replaces_only_owned_shortcuts(self):
        setup = messages("Setup", ISS)
        self.assertEqual(setup["AppId"], "{{7A9E42F0-8E1C-4B6D-9D82-53F21B9E1110}")
        self.assertEqual(setup["UsePreviousGroup"], "no")
        self.assertEqual(setup["DefaultGroupName"], "{cm:ProductName}")
        self.assertIn("ssPostInstall", section("Code"))
        self.assertIn("CompareText(Shortcut.TargetPath, Target)", section("Code"))
        for source, prefix in ((ZH, ""), (ISS, "english.")):
            labels = messages("CustomMessages", source, prefix)
            for key in ("ProductName", "InitLocalAIShortcut"):
                self.assertIn(f"'{labels[key]}'", section("Code"))

    def test_upgrade_and_uninstall_keep_exit_guard_and_data(self):
        for installing in ("True", "False"):
            self.assertIn(f"CheckFrameTraceExit({installing})", section("Code"))
        self.assertIn("MB_RETRYCANCEL", section("Code"))
        self.assertIn("IDCANCEL) <> IDRETRY", section("Code"))
        self.assertIn("ResultCode = 4", section("Code"))
        self.assertNotIn("data", section("UninstallDelete").lower())
        self.assertEqual(messages("Setup", ISS)["UninstallDisplayName"], "{cm:ProductName}")
        for source, prefix in ((ZH, ""), (ISS, "english.")):
            labels = messages("Messages", source, prefix)
            for key in ("ConfirmUninstall", "UninstalledAll", "UninstalledMost"):
                self.assertIn("%1", labels[key])
                self.assertIn("data", labels[key])

    def test_compile_isolated_fixture_when_iscc_available(self):
        try:
            build_release.find_iscc()
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        with workspace_temp("iscc-") as tmp:
            workspace = Path(tmp)
            stage = workspace / "stage"
            for name in ("installer/FrameTrace.iss", "installer/ChineseSimplified.isl",
                         "assets/frametrace.ico", "frametrace/launcher.py"):
                dest = (workspace if name.startswith("installer/") else stage) / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, dest)
            result = build_release.compile_inno_installer(workspace, stage, workspace)
            self.assertGreater(result["installer_bytes"], 0)
