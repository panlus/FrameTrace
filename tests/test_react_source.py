"""React source contracts and build-verifier fixtures, not browser acceptance.

These checks cover integration and safety promises. They never open production DBs.
"""
import hashlib
import json
import re
import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path

from tests.helpers import ROOT, workspace_temp


REACT = ROOT / "react-ui"
SRC = REACT / "src"


def source(relative):
    return (SRC / relative).read_text(encoding="utf-8")


class ReactSourceContracts(unittest.TestCase):
    def test_app_wires_all_routes_and_honest_shared_actions(self):
        text = source("App.tsx")
        for view in ("Discover", "Library", "Reports", "Settings"):
            self.assertTrue(f"from './views/{view}'" in text, f"App imports {view}")
            self.assertTrue(f"view==='{view.lower()}'&&<{view}" in text, f"App renders {view} route")
        for call in ("api.health(", "api.library(", "api.settings(", "api.download(", "api.analyze("):
            self.assertTrue(call in text, f"App uses {call}")
        self.assertTrue("setTotal(library.total)" in text, "Sidebar count comes from real library total")
        self.assertTrue("bookmarks.find(bookmark=>bookmark.url===item.url)" in text, "Demo matching requires an actual saved URL")
        self.assertTrue("api.analyze(item.url).catch" in text, "Unavailable analysis is surfaced as an API error")
        self.assertTrue("return()=>controller.abort()" in text, "App cleans up requests")

    def test_online_setup_installs_locally_then_builds_and_checks_exits(self):
        script = (ROOT / "setup-react.cmd").read_text(encoding="utf-8")
        self.assertTrue('cd /d "%~dp0react-ui"' in script, "Setup targets react-ui")
        self.assertTrue('npm_config_cache=%CD%\\.npm-cache' in script, "npm cache remains workspace-local")
        self.assertEqual(script.count("call npm.cmd install"), 1)
        self.assertTrue(script.index("call npm.cmd install") < script.index("call npm.cmd run build"))
        self.assertGreaterEqual(script.count("if errorlevel 1 goto failed"), 2)
        self.assertTrue("--ui legacy" in script, "Setup documents explicit fallback")
        self.assertNotRegex(script, r"(?i)npm(?:\.cmd)?\s+install[^\r\n]*(?:--global|\s-g(?:\s|$))")

    def test_build_verifier_marks_only_after_asset_hashing(self):
        text = (REACT / "scripts/verify-build.mjs").read_text(encoding="utf-8")
        self.assertTrue(".frametrace-build.json" in text)
        self.assertTrue("createHash('sha256')" in text)
        self.assertTrue("JSON.stringify({version:1,files}" in text)
        self.assertTrue(text.index("include(index)") < text.index("writeFileSync(temporary"))
        self.assertTrue(text.index("writeFileSync(temporary") < text.index("renameSync(temporary,marker)"))
        self.assertTrue("realpathSync" in text and "isSymbolicLink()" in text)

    def test_four_views_are_native_react_components(self):
        for view in ("Discover", "Library", "Reports", "Settings"):
            with self.subTest(view=view):
                text = source(f"views/{view}.tsx")
                self.assertRegex(text, rf"export function {view}\(")
                self.assertIn("return <", text)
        main = source("legacy-entry.tsx")
        route = source("main.tsx")
        self.assertIn("get('ui') ?? 'clean') === 'clean'", route)
        self.assertRegex(route, r"else\s*\{\s*void import\('\./legacy-entry'\)")
        self.assertIn("createRoot", main)
        self.assertIn("<React.StrictMode>", main)

    def test_real_api_endpoints_and_verbs_match_python_contract(self):
        text = source("api.ts")
        self.assertIn("fetch(`/api${path}`", text)
        self.assertIn("credentials: 'same-origin'", text)
        expected = {
            "health": ("/health", None), "discover": ("/discover", None),
            "library": ("/library", None), "bookmark": ("/library/${id}", None),
            "saveBookmark": ("/library", "POST"), "updateBookmark": ("/library/${id}", "PATCH"),
            "deleteBookmark": ("/library/${id}", "DELETE"),
            "folders": ("/folders", None), "createFolder": ("/folders", "POST"),
            "updateFolder": ("/folders/${id}", "PATCH"), "deleteFolder": ("/folders/${id}", "DELETE"),
            "tags": ("/tags", None), "settings": ("/settings", None),
            "updateSettings": ("/settings", "PATCH"), "downloads": ("/downloads", None),
            "downloadTask": ("/downloads/", None), "download": ("/downloads", "POST"),
            "analyze": ("/analyze", "POST"),
        }
        for method, (path, verb) in expected.items():
            with self.subTest(method=method):
                line = next(line for line in text.splitlines() if re.match(rf"\s*{method}: ", line))
                self.assertIn(path, line)
                if verb:
                    self.assertIn(f"'{verb}'", line)
        self.assertRegex(text, r"reorder: [\s\S]*?\('/library/order', \{ method: 'POST', body, keepalive:")
        self.assertIn("!response.ok", text)
        self.assertIn("throw new ApiError", text)
        self.assertNotIn("/bookmarks", text)

    def test_bookmark_mutations_include_persisted_user_fields(self):
        text = source("api.ts")
        save = next(line for line in text.splitlines() if "saveBookmark:" in line)
        for field in ("title", "notes", "tags", "folder_id"):
            self.assertIn(field, save)
        library = source("views/Library.tsx")
        for method in ("library", "folders", "tags", "updateBookmark", "deleteBookmark", "createFolder", "updateFolder", "deleteFolder"):
            self.assertIn(f"api.{method}(", library)
        self.assertRegex(library, r"api\.library\(\{\s*q:\s*search,\s*source,\s*folder,\s*tag\s*\}")
        self.assertIn("onChanged()", library)

    def test_discover_consumes_server_results_and_external_search(self):
        text = source("views/Discover.tsx")
        for feature in ("api.discover(", "api.saveBookmark(", "external_url", "result.items", "bookmark_id", "onDownload", "onAnalyze"):
            self.assertIn(feature, text)

    def test_official_border_beam_is_direct_import_and_md(self):
        text = source("components/SearchBox.tsx")
        self.assertRegex(text, r"import\s+\{\s*BorderBeam\s*\}\s+from\s+['\"]border-beam['\"]")
        self.assertRegex(text, r"<BorderBeam\s+size=['\"]sm['\"]")
        self.assertNotIn("beam-adapter", text)
        self.assertNotRegex(text, r"function\s+BorderBeam")

    def test_abort_cleanup_and_download_polling_exist(self):
        for file in ("views/Discover.tsx", "views/Library.tsx", "views/Settings.tsx", "hooks.ts"):
            with self.subTest(file=file):
                text = source(file)
                self.assertIn("AbortController", text)
                self.assertIn(".abort()", text)
        hooks = source("hooks.ts")
        self.assertIn("api.downloads(controller.signal)", hooks)
        self.assertIn("clearTimeout", hooks)

    def test_no_html_injection_iframe_or_legacy_script_bridge(self):
        for path in SRC.rglob("*"):
            if path.suffix not in (".ts", ".tsx"):
                continue
            with self.subTest(file=path.relative_to(SRC).as_posix()):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("dangerouslySetInnerHTML", text)
                self.assertNotRegex(text, r"(?i)<iframe\b")
                self.assertNotIn("frontend/js/", text)
                self.assertNotIn(".innerHTML", text)

    def test_external_links_are_hardened(self):
        for path in SRC.rglob("*.tsx"):
            text = path.read_text(encoding="utf-8")
            for anchor in re.findall(r"<a\s[^>]*(?:>|$)", text):
                if 'target="_blank"' in anchor:
                    self.assertIn("noopener", anchor, path.name)
                    self.assertIn("noreferrer", anchor, path.name)
        api = source("api.ts")
        self.assertIn("['https:', 'http:'].includes(url.protocol)", api)
        self.assertIn("!url.username && !url.password", api)

    def test_reports_are_two_url_linked_ui_only_demos(self):
        demo = source("demoReports.ts")
        self.assertEqual(len(re.findall(r"id:\s*'[^']+',\s*videoUrl:", demo)), 2)
        self.assertIn("videoKey(item.url)", demo)
        self.assertIn("videoKey(report.videoUrl)", demo)
        for file in ("demoReports.ts", "views/Reports.tsx", "components/ReportReader.tsx"):
            text = source(file)
            self.assertNotRegex(text, r"\bfetch\s*\(|\bapi\.\w+\s*\(|\b(?:localStorage|sessionStorage)\b|indexedDB")
        reader = source("components/ReportReader.tsx")
        self.assertIn("window.print()", reader)
        self.assertIn("<SampleFrame", reader)
        self.assertIn("<svg", source("components/SampleFrame.tsx"))
        self.assertIn("chapter", reader)
        self.assertIn("@media print", source("reports.css"))

    def test_settings_persist_and_reset_to_server_defaults(self):
        text = source("views/Settings.tsx")
        self.assertIn("api.settings(", text)
        self.assertIn("api.updateSettings(", text)
        self.assertIn("response.defaults", text)
        for field in ("glow_enabled", "reduced_motion", "download_directory", "report_directory", "download_quality", "subtitle_mode", "subtitle_languages"):
            self.assertIn(field, text)

    def test_accessible_folder_popover_and_modal(self):
        folder = source("components/FolderPicker.tsx")
        # Current installed primitives own keyboard, focus restoration and portal behavior.
        self.assertIn("<Choice", folder)
        self.assertIn("disabled={disabled}", folder)
        self.assertIn("value={current ? String(current.id) : 'unclassified'}", folder)
        controls = source("components/HaloControls.tsx")
        self.assertIn("options.some(option => option.value === next)", controls)
        self.assertIn("alignItemWithTrigger={false}", controls)
        select = source("components/ui/halo-select.tsx")
        for token in ("@base-ui/react/select", "SelectPrimitive.Trigger", "SelectPrimitive.Value", "SelectPrimitive.Item", "SelectPrimitive.ItemIndicator"):
            self.assertIn(token, select)
        self.assertNotIn('<select', folder)
        modal = source("components/Modal.tsx")
        for token in ("Dialog.Root", "Dialog.Portal", "Dialog.Content", "Dialog.Title", "onEscapeKeyDown", "onPointerDownOutside", "if (busy) event.preventDefault()", "if (!open && !busy) onClose()", "disabled={busy}"):
            self.assertIn(token, modal)

    def test_typed_models_cover_real_backend_responses(self):
        text = source("types.ts")
        for name in ("Bookmark", "Folder", "TagCatalog", "DownloadTask", "Capabilities", "Settings", "SettingsResponse", "LibraryResponse", "DiscoverResponse"):
            self.assertRegex(text, rf"export interface {name}\b")
        config = json.loads((REACT / "tsconfig.json").read_text(encoding="utf-8"))
        self.assertTrue(config["compilerOptions"]["strict"])
        self.assertTrue(config["compilerOptions"]["noEmit"])

    def test_pinned_real_packages_and_build_order(self):
        package = json.loads((REACT / "package.json").read_text(encoding="utf-8"))
        # Keep the same approved versions as the virtual grid checks in halo_environment.mjs.
        drag = {"@dnd-kit/dom": "0.5.4", "@dnd-kit/react": "0.5.4", "@tanstack/react-virtual": "3.15.4"}
        approved = {"react-markdown", "remark-gfm", *drag}
        baseline = json.loads((ROOT / "tests/evidence-design-r2/baseline.json").read_text(encoding="utf-8"))
        with zipfile.ZipFile(ROOT / baseline["archive"]) as snapshot:
            old_pkg = json.loads(snapshot.read("react-ui/package.json").decode("utf-8"))
            old_lock = json.loads(snapshot.read("react-ui/package-lock.json").decode("utf-8"))
        self.assertEqual(package["version"], old_pkg["version"])
        self.assertEqual(package["scripts"], old_pkg["scripts"])
        self.assertEqual(package["devDependencies"], old_pkg["devDependencies"])
        for dep, ver in old_pkg["dependencies"].items():
            self.assertEqual(package["dependencies"].get(dep), ver, dep)
        extra_deps = set(package["dependencies"]) - set(old_pkg["dependencies"])
        self.assertEqual(extra_deps, approved)
        cur_lock = json.loads((REACT / "package-lock.json").read_text(encoding="utf-8"))
        for dep, version in drag.items():
            self.assertEqual(package["dependencies"][dep], version)
            self.assertEqual(cur_lock["packages"]["node_modules/" + dep]["version"], version)
        self.assertEqual(cur_lock["version"], old_lock["version"])
        self.assertEqual(cur_lock["packages"][""]["version"], old_lock["packages"][""]["version"])
        for dep, ver in old_lock["packages"][""]["dependencies"].items():
            self.assertEqual(cur_lock["packages"][""]["dependencies"].get(dep), ver, dep)
        for name in ("@base-ui/react", "@radix-ui/themes", "lucide-react", "radix-ui", "sonner"):
            self.assertIn(name, package["dependencies"])
        for name, version in package["devDependencies"].items():
            self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)
        build = package["scripts"]["build"]
        self.assertLess(build.index("typecheck"), build.index("scripts/build.mjs"))
        staged = (REACT / "scripts/build.mjs").read_text(encoding="utf-8")
        self.assertLess(staged.index("run(resolve(project, 'react-ui/node_modules/vite/bin/vite.js')"), staged.index("run(resolve(project, 'react-ui/scripts/verify-build.mjs')"))
        self.assertLess(staged.index("run(resolve(project, 'react-ui/scripts/verify-build.mjs')"), staged.index("const retained = publishVerifiedBuild"))
        self.assertNotIn('rmSync', staged)
        self.assertEqual(package['version'], '0.10.18')
        self.assertNotIn("http", json.dumps(package))

    def test_vite_output_and_loopback_proxy(self):
        text = (REACT / "vite.config.ts").read_text(encoding="utf-8")
        self.assertIn("outDir: '../frontend/.dist-stage-manual'", text)
        self.assertIn("emptyOutDir: false", text)
        self.assertIn("base: '/'", text)
        self.assertIn("'/api'", text)
        self.assertIn("target: 'http://127.0.0.1:8765'", text)
        self.assertIn("host: '127.0.0.1'", text)
        self.assertNotIn("host: true", text)

    def test_original_source_snapshot_integrity_and_exclusions(self):
        archive = ROOT / "snapshots/frametrace-v0.6-source.zip"
        before = json.loads((ROOT / "snapshots/react-production-before.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), before["snapshot_sha256"])
        excluded = {"data", "snapshots", "node_modules", "__pycache__", ".git", ".tmp", "media"}
        with zipfile.ZipFile(archive) as snapshot:
            self.assertIsNone(snapshot.testzip())
            for name in snapshot.namelist():
                self.assertFalse(excluded.intersection(Path(name).parts), name)
            modules = [name for name in snapshot.namelist() if name.startswith("frametrace/") and name.endswith(".py")]
            self.assertGreaterEqual(len(modules), 6)
            for name in modules:
                # The historical SHA above pins the ORIGINAL archive byte for byte.
                # v0.10 intentionally evolves the backend; current modules need not
                # equal the pre-React snapshot. Validate archived source itself.
                compile(snapshot.read(name), name, "exec")


@unittest.skipUnless(shutil.which("node"), "Node is required for build-verifier fixture tests")
class ReactBuildVerifierTests(unittest.TestCase):
    """Execute the real verifier on fixture output, never frontend/dist."""

    def setUp(self):
        self.temp = workspace_temp("react-verifier-")
        self.root = Path(self.temp.name)
        self.script = self.root / "react-ui/scripts/verify-build.mjs"
        self.script.parent.mkdir(parents=True)
        self.script.write_bytes((REACT / "scripts/verify-build.mjs").read_bytes())
        self.dist = self.root / "frontend/dist"
        (self.dist / "assets").mkdir(parents=True)
        (self.dist / "index.html").write_text('<script type="module" src="/assets/app.js"></script>', encoding="utf-8")
        (self.dist / "assets/app.js").write_text('document.title="fixture";', encoding="utf-8")
        self.marker = self.dist / ".frametrace-build.json"

    def tearDown(self):
        self.temp.cleanup()

    def run_verifier(self):
        return subprocess.run(["node", str(self.script)], cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=10)

    def test_valid_output_produces_hashes_accepted_by_python_selector(self):
        from server import select_static_directory
        result = self.run_verifier()
        self.assertEqual(result.returncode, 0, "Fixture build verifier must succeed")
        marker = json.loads(self.marker.read_text(encoding="utf-8"))
        self.assertEqual(marker["version"], 1)
        self.assertEqual(set(marker["files"]), {"index.html", "assets/app.js"})
        for name, digest in marker["files"].items():
            self.assertEqual(digest, hashlib.sha256((self.dist / name).read_bytes()).hexdigest())
        self.assertEqual(select_static_directory(self.root), (self.dist, "react"))

    def test_missing_asset_removes_prior_activation_marker(self):
        self.assertEqual(self.run_verifier().returncode, 0)
        (self.dist / "assets/app.js").unlink()
        self.assertNotEqual(self.run_verifier().returncode, 0)
        self.assertFalse(self.marker.exists())

    def test_external_entrypoint_never_activates(self):
        (self.dist / "index.html").write_text('<script src="https://example.invalid/app.js"></script>', encoding="utf-8")
        self.assertNotEqual(self.run_verifier().returncode, 0)
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
