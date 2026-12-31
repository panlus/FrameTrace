"""Offline v1.1.3 upgrade, in-flight report and installer regressions."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import contextlib
import subprocess
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
import zipfile

from frametrace import ai_providers, analyze, launcher
from frametrace.downloads import DownloadManager
from frametrace.export_report import export_markdown_zip
from frametrace.storage import LibraryStore
from scripts import build_release, setup_local_ai
from tests.helpers import ROOT, video, workspace_temp
from tests.test_m6_search_export import _seed_full_fixture


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = workspace_temp("v113-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = LibraryStore(self.root / "frametrace.db")

    def legacy(self):
        fx = _seed_full_fixture(self.store)
        # Restore the v10 layout and original pre-snapshot report representation.
        with self.store._connect() as db:
            db.execute("ALTER TABLE download_links DROP COLUMN media_sha256")
            db.execute("UPDATE analysis_reports SET facts_json=?", (json.dumps({
                "transcript_status": "completed", "transcript_segment_count": 2,
                "transcript_model": "large-v3-turbo", "transcript_language": "zh",
            }),))
        self.store = LibraryStore(self.store.db_path)
        return fx

    def replace(self, *, transcript_first):
        s = self.store
        p, t = s.get_preprocess(1), s.get_transcript(1)
        t["segments"][0]["text"] = "replacement transcript"
        if transcript_first:
            s.save_transcript(1, t)
        run = "c" * 32
        for shot in p["shots"]:
            k = shot["keyframes"][0]
            src = s.analysis_directory / k["relpath"]
            k["relpath"] = k["relpath"].replace(p["run_id"], run)
            dst = s.analysis_directory / k["relpath"]
            dst.parent.mkdir(exist_ok=True)
            dst.write_bytes(src.read_bytes() + b"new")
            k["bytes"] = dst.stat().st_size
        s.save_preprocess(1, dict(p, run_id=run))
        s.cleanup_unreferenced_analysis_runs(1)
        if not transcript_first:
            s.save_transcript(1, t)

    def test_transcript_first_preserves_legacy_chapters_and_zip(self):
        fx = self.legacy()
        self.replace(transcript_first=True)
        r = self.store.get_report(1)
        self.assertEqual([k["timestamp_seconds"] for c in r["chapters"] for k in c["keyframes"]], [12, 65])
        self.assertTrue(r["cover_keyframe_url"])
        with zipfile.ZipFile(io.BytesIO(export_markdown_zip(self.store, 1)["bytes"])) as z:
            self.assertEqual(len(z.namelist()), 3)
            self.assertIsNone(z.testzip())
            md = z.read(next(n for n in z.namelist() if n.endswith(".md"))).decode()
            self.assertIn(fx["transcript"]["segments"][0]["text"], md)
            self.assertNotIn("replacement transcript", md)

    def test_uncertain_legacy_sources_never_use_current_artifacts(self):
        self.legacy()
        with self.store._connect() as db:
            db.execute("UPDATE analysis_reports SET preprocess_run_id=NULL, created_at='2001-01-01T00:00:00+00:00'")
        self.assertIsNone(self.store.get_keyframe_path(1, 1, report_id=1))
        self.replace(transcript_first=False)
        r = self.store.get_report(1)
        self.assertFalse(r["cover_keyframe_url"])
        self.assertFalse(r["facts"]["keyframe_snapshot"])
        self.assertEqual(r["facts"]["transcript_snapshot"]["status"], "unavailable")

    def analyze(self, **options):
        provider = {"name": "fixture", "id": "test", "model": "gpt-6.3-astra",
                    "base_url": "http://127.0.0.1:1/v1", "supports_vision": True, "max_frames": 8}
        store = Mock()
        store.get_default_secret.return_value = provider
        return analyze.run_bookmark_analysis(1, self.store, store, **options)

    @staticmethod
    def response():
        return {"content": json.dumps({"chapters": [{"title": "original", "keyframe_ids": [1, 2]}]}),
                "model": "gpt-6.3-astra", "finish_reason": "stop", "usage": {}}

    def test_inflight_report_uses_input_not_recut_tables(self):
        self.legacy()
        self.store.delete_report(1)
        def reply(*args, **kwargs):
            self.replace(transcript_first=False)
            return self.response()
        with patch.object(analyze, "chat_completion", side_effect=reply):
            r = self.analyze()
        self.assertTrue(r["cover_keyframe_url"])
        self.assertEqual(len(r["chapters"][0]["keyframes"]), 2)
        self.assertIn("开场采用", r["facts"]["transcript_snapshot"]["segments"][0]["text"])
        self.assertIn("replacement", self.store.get_transcript(1)["full_text"])

    def test_download_change_old_source_or_manual_only(self):
        old = self.root / "downloads"
        old.mkdir()
        other = self.root / "new"
        other.mkdir()
        for i in range(3):
            name = f"{i}.mp4"
            b, _ = self.store.save(video(url=f"https://www.youtube.com/watch?v={i:011d}"))
            if i != 2:
                (old / name).write_bytes(b"original")
            (other / name).write_bytes(b"original" if i == 1 else b"different")
            with self.store._connect() as db:
                db.execute("INSERT INTO download_records VALUES(?,?,?,?)",
                           (b["url"], f"{i:032x}", json.dumps([name]), "2026"))
        self.store.set_download_directory(other)
        self.store = LibraryStore(self.store.db_path, other)
        self.assertEqual([self.store.get(i)["downloaded"] for i in (1, 2, 3)], [False, True, False])
        self.store.set_download_directory(old)
        self.store.set_download_directory(other)
        self.assertFalse(self.store.get(3)["downloaded"])

    def test_swapped_media_filters_fts_and_like_preserves_history(self):
        self.legacy()
        path = self.root / "other.mp4"
        path.write_bytes(b"different")
        self.store.relink_download(1, path)
        b = self.store.get(1)
        self.assertFalse(b["preprocessed"] or b["transcribed"])
        self.assertIsNone(self.store.get_transcript(1))
        for text in ("焦散折射", "焦散"):
            result = self.store.search(text, scope="transcripts")
            # Historical report text stays searchable, stale live segments stay hidden.
            self.assertEqual([hit["report_id"] for hit in result["results"]], [1])
            self.assertEqual(result["counts"]["transcripts"], 1)
            self.assertEqual(result["results"][0]["segment_id"], 2)
        self.assertIn("焦散折射", self.store.get_report(1)["facts"]["transcript_snapshot"]["segments"][1]["text"])

    def test_poll_counts_and_negative_verdict(self):
        s = self.store
        s.download_directory.mkdir()
        for i in range(130):
            b, _ = s.save(video(url=f"https://www.youtube.com/watch?v={i:011d}"))
            f = s.download_directory / f"{i}.mp4"
            f.write_bytes(bytes([i]) * (2 * 1024 * 1024 + 1))
            s.record_download(b["url"], f"{i:032x}", [f.name])
        manager = DownloadManager(s.download_directory, None, s)
        with patch("hashlib.file_digest", wraps=hashlib.file_digest) as digest:
            for fn in (s.list, manager.list, s.list, manager.list):
                fn()
            self.assertEqual(digest.call_count, 0)
            f.write_bytes(b"changed")
            self.assertEqual(len(manager.list()), 129)
            s.list()
            self.assertEqual(digest.call_count, 1)

    def test_openrouter_catalog_overrides_text_default(self):
        model = "test/new-multimodal"
        provider = {"id": "p", "model": "test/text", "supports_vision": False,
                    "base_url": "https://openrouter.ai/api/v1"}
        doc = {"data": [{"id": model, "architecture": {"input_modalities": ["text", "image", "video"]}}]}
        with patch.object(ai_providers, "urlopen", return_value=io.BytesIO(json.dumps(doc).encode())):
            ai_providers.list_provider_models(provider)
        eff = analyze._resolve_effective_provider(provider, model=model)
        self.assertTrue(eff["supports_vision"])
        self.assertTrue(ai_providers.supports_openai_video_url(eff))
        self.assertFalse(provider["supports_vision"])
        self.legacy()
        providers = Mock()
        providers.get_default_secret.return_value = dict(provider, name="Router", max_frames=8)
        with patch.object(analyze, "chat_completion", return_value=self.response()) as call:
            r = analyze.run_bookmark_analysis(1, self.store, providers, model=model, ignore_transcript=True)
        self.assertEqual(r["pipeline_mode"], "single_vlm")
        self.assertTrue(call.call_args.args[0]["supports_vision"])

    def test_douyin_only_messages(self):
        dy = self.root / "tools/douyin-api"
        dy.mkdir(parents=True)
        (dy / "pyproject.toml").touch()
        for code in (1, 0):
            out = io.StringIO()
            with (patch.object(setup_local_ai, "detect_compute_backend", return_value={"label":"test", "backend":"cpu"}),
                  patch.object(setup_local_ai, "_venv_looks_healthy", side_effect=[False, True]),
                  patch.object(setup_local_ai.subprocess, "run", return_value=subprocess.CompletedProcess([], code)),
                  contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
                self.assertEqual(setup_local_ai.main(["--workspace", str(self.root), "--douyin-only", "--language", "zh"]), code)
            if code:
                self.assertIn("--douyin-only" if setup_local_ai.os.name == "nt" else "setup-macos.command", out.getvalue())
            else:
                self.assertIn("抖音解析组件安装完成", out.getvalue())
                self.assertNotIn("即可使用本地切镜头", out.getvalue())
            self.assertFalse((self.root / "tools/analysis").exists())

    def test_setup_checks_separator_entrypoint(self):
        venv = self.root / "venv"
        interpreter = setup_local_ai._venv_python_path(venv)
        interpreter.parent.mkdir(parents=True)
        interpreter.touch()
        with patch.object(setup_local_ai.subprocess, "run") as run:
            setup_local_ai._check_analysis_components(venv, ROOT)
        code = run.call_args.args[0][-1]
        out = io.StringIO()
        with patch("importlib.import_module", return_value=object()), contextlib.redirect_stdout(out):
            exec(code, {})
        self.assertEqual(json.loads(out.getvalue())["missing"], ["Audio-Separator 人声分离"])

    def test_cleanup_failure_survives_native_fallback(self):
        self.legacy()
        proxy = self.root / "proxy.mp4"
        proxy.write_bytes(b"proxy")
        opener = Mock()
        opener.open.side_effect = [
            io.BytesIO(b'{"id":"file-test"}'),
            HTTPError("http://127.0.0.1/", 400, "video rejected", {}, io.BytesIO(b"{}")),
            OSError("delete failed"),
        ]
        with (patch.object(analyze, "build_analysis_video_proxy", return_value=proxy),
              patch.object(ai_providers, "build_opener", return_value=opener),
              patch.object(analyze, "chat_completion", return_value=self.response())):
            r = self.analyze(vision_mode="native_video", media_path=proxy, expected_media_sha256="b"*64)
        self.assertEqual([c.args[0].method for c in opener.open.call_args_list], ["POST", "POST", "DELETE"])
        warnings = " ".join(r["facts"]["warnings"])
        self.assertIn("自动删除未确认", warnings)
        self.assertIn("回退", warnings)

    def test_stop_wait_failure_and_lock_error(self):
        doc = {"pid": 42, "port": 1234, "data_id": launcher.compute_data_id(self.root), "stop_token": "test"}
        with (patch.object(launcher, "read_instance_marker", return_value=doc),
              patch.object(launcher, "is_frametrace_alive", side_effect=[True, False]),
              patch.object(launcher.http.client, "HTTPConnection") as conn,
              patch.object(launcher, "_win32_wait_process_exit", return_value=False)):
            conn.return_value.getresponse.return_value.status = 200
            self.assertNotEqual(launcher.main(["--stop", "--data-dir", str(self.root)]), 0)
        with (patch.object(launcher, "find_running_instance_port", return_value=None),
              patch("builtins.open", side_effect=PermissionError()),
              patch.object(launcher, "_show_error_dialog") as dialog):
            self.assertEqual(launcher.main(["--no-open", "--data-dir", str(self.root)]), 4)
            self.assertIn("写入", dialog.call_args.args[1])

    def test_version_matched_node_license(self):
        with patch.object(build_release.subprocess, "check_output", return_value="v24.16.0"):
            with self.assertRaises(RuntimeError):
                build_release.verify_node_license(self.root)
            shutil.copyfile(ROOT / "installer/node-v24.16.0-LICENSE", self.root / "LICENSE")
            build_release.verify_node_license(self.root)
            (self.root / "LICENSE").write_text("MIT")
            with self.assertRaises(RuntimeError):
                build_release.verify_node_license(self.root)
