import io
import json
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from threading import Thread

from frametrace.export_report import (
    export_capabilities,
    export_markdown_file,
    export_markdown_zip,
    export_pdf_file,
    interleave_chapter_figures,
    safe_export_stem,
)
from frametrace.storage import LibraryStore
from server import create_server
from tests.helpers import video, workspace_temp


def _tiny_jpeg_bytes() -> bytes:
    """Valid minimal 1x1 JPEG image bytes for offline fixture keyframes."""
    return bytes.fromhex(
        "ffd8ffe000104a46494600010101004800480000ffdb0043000302020202020302"
        "02020303030304060404040404080606050609080a0a090809090a0c0f0c0a0b"
        "0e0b09090d110d0e0f101011100a0c12131210130f101010ffc0000b08000100"
        "0101011100ffc40014000100000000000000000000000000000009ffc4001410"
        "010000000000000000000000000000000000ffda0008010100003f00d2cf20ffd9"
    )


def _seed_full_fixture(store: LibraryStore, *, media_sha256: str = "b" * 64) -> dict:
    bm, _ = store.save(video(
        url="https://www.youtube.com/watch?v=m6search001",
        title="赛博工业光影与三维空间研究",
        author="Panlus Lab",
        notes="重点观察体积光与金属材质反射。",
        tags=["布光", "Octane", "三维影像"],
    ))
    bid = bm["id"]
    run_id = "a" * 32
    run_dir = store.analysis_directory / f"bookmark-{bid}" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    jpg = _tiny_jpeg_bytes()
    kf1_path = run_dir / "shot001_f01.jpg"
    kf2_path = run_dir / "shot002_f01.jpg"
    kf1_path.write_bytes(jpg)
    kf2_path.write_bytes(jpg)

    prep, _ = store.save_preprocess(bid, {
        "run_id": run_id,
        "media_relpath": "fixture/demo.mp4",
        "media_sha256": media_sha256,
        "duration_seconds": 95.0,
        "width": 1920,
        "height": 1080,
        "fps": 24.0,
        "video_codec": "h264",
        "audio_codec": "aac",
        "has_audio": True,
        "detector": "transnetv2",
        "shots": [
            {
                "shot_index": 1,
                "start_seconds": 0.0,
                "end_seconds": 40.0,
                "keyframes": [{
                    "frame_index": 1,
                    "timestamp_seconds": 12.0,
                    "relpath": f"bookmark-{bid}/{run_id}/shot001_f01.jpg",
                    "width": 1280,
                    "height": 720,
                    "bytes": len(jpg),
                }],
            },
            {
                "shot_index": 2,
                "start_seconds": 40.0,
                "end_seconds": 95.0,
                "keyframes": [{
                    "frame_index": 1,
                    "timestamp_seconds": 65.0,
                    "relpath": f"bookmark-{bid}/{run_id}/shot002_f01.jpg",
                    "width": 1280,
                    "height": 720,
                    "bytes": len(jpg),
                }],
            },
        ],
    })
    kf1_id = prep["shots"][0]["keyframes"][0]["id"]
    kf2_id = prep["shots"][1]["keyframes"][0]["id"]

    tr = store.save_transcript(bid, {
        "status": "completed",
        "mode": "speech",
        "media_relpath": "fixture/demo.mp4",
        "media_sha256": media_sha256,
        "duration_seconds": 95.0,
        "has_audio": True,
        "language": "zh",
        "language_probability": 0.99,
        "engine": "faster-whisper",
        "model": "large-v3-turbo",
        "segments": [
            {"start_seconds": 5.0, "end_seconds": 11.0, "text": "开场采用极简低饱和工业灰调与顶光压暗。"},
            {"start_seconds": 52.0, "end_seconds": 61.5, "text": "中段切入焦散折射镜头，突出空间纵深。"},
        ],
    })

    report = store.save_report(bid, {
        "preprocess_run_id": run_id,
        "media_sha256": media_sha256,
        "provider_name": "Gemini",
        "model": "models/gemini-4-carbon",
        "pipeline_mode": "single_vlm",
        "prompt_focus": "关注光影与节奏",
        "title": "极简工业空间的布光与运镜拆解",
        "category": "数字展演视觉",
        "abstract": "围绕低照度侧逆光与长镜头空间推进展开系统拆解。",
        "question": "片中如何通过少量主光建立深邃空间感？",
        "suggested_tags": ["侧逆光", "空间构成"],
        "facts": {
            "duration_seconds": 95.0,
            "width": 1920,
            "height": 1080,
            "aspect_ratio": "16:9",
            "fps": 24.0,
            "shot_count": 2,
            "frame_count": 2,
            "analysis_template": "visual",
            "figure_map": {str(kf1_id): 1, str(kf2_id): 2},
            "highlights": {
                "heading": "核心速览",
                "core_thesis": "以克制的冷灰主调配合高频局部轮廓光构建空间秩序。",
                "items": [
                    {"label": "视觉技法", "content": "采用**丁达尔体积光**与漫反射雾效衔接前景与远景。"},
                ],
            },
            "web_search_engine": "deepseek",
            "web_sources": [
                {"title": "Octane Volumetric Lighting Guide", "url": "https://example.com/octane-guide"},
                {"title": "Unsafe Link", "url": "javascript:alert(1)"},
            ],
        },
        "chapters": [
            {
                "id": "ch-1",
                "title": "开场空间定调与轮廓光",
                "start_seconds": 0.0,
                "end_seconds": 40.0,
                "summary": "建立极简几何空间坐标系。",
                "body": "在 00:12 处（见图 1），镜头以匀速推轨穿过暗部走廊。\n\n| 参数 | 观察 |\n| --- | --- |\n| 色温 | 5600K 冷白 |\n\n<script>alert('xss')</script>第二段补充镜头景深与材质高光过渡。",
                "keyframe_ids": [kf1_id],
            },
            {
                "id": "ch-2",
                "title": "中段焦散高潮与收束",
                "start_seconds": 40.0,
                "end_seconds": 95.0,
                "body": "在 01:05 处（见图 2），利用**Anamorphic 变形宽银幕**光斑形成高潮。",
                "keyframe_ids": [kf2_id],
            },
        ],
    })
    return {"bookmark": bm, "preprocess": prep, "transcript": tr, "report": report}


class M6SearchAndExportStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("m6-store-")
        self.store = LibraryStore(
            Path(self.temp.name) / "frametrace.db",
            Path(self.temp.name) / "downloads",
            Path(self.temp.name) / "analysis",
        )
        self.fx = _seed_full_fixture(self.store)

    def tearDown(self):
        self.temp.cleanup()

    def test_fts5_global_search_covers_bookmarks_reports_chapters_and_transcripts(self):
        # 3+ char CJK & English terms hit trigram FTS5 directly
        r_chapter = self.store.search("Anamorphic")
        self.assertEqual(r_chapter["engine"], "fts5_trigram")
        self.assertEqual(r_chapter["counts"]["reports"], 1)
        hit = r_chapter["results"][0]
        self.assertEqual(hit["kind"], "report_chapter")
        self.assertEqual(hit["chapter_id"], "ch-2")
        self.assertEqual(hit["start_seconds"], 40.0)
        self.assertTrue(any(p["hit"] and p["text"].lower() == "anamorphic" for p in hit["snippet_parts"]))

        # Highlights inside report_meta are searchable
        r_hl = self.store.search("丁达尔体积光", scope="reports")
        self.assertEqual(len(r_hl["results"]), 1)
        self.assertEqual(r_hl["results"][0]["kind"], "report_meta")
        self.assertEqual(r_hl["results"][0]["report_id"], self.fx["report"]["id"])

        # Transcript segment hit includes exact start_seconds and latest_report_id
        r_tr = self.store.search("焦散折射", scope="transcripts")
        self.assertEqual(len(r_tr["results"]), 1)
        tr_hit = r_tr["results"][0]
        self.assertEqual(tr_hit["kind"], "transcript_segment")
        self.assertEqual(tr_hit["start_seconds"], 52.0)
        self.assertEqual(tr_hit["latest_report_id"], self.fx["report"]["id"])

        # 2-char Chinese short keyword seamlessly falls back and finds across all scopes
        r_short = self.store.search("空间")
        self.assertGreaterEqual(r_short["counts"]["total"], 3)
        self.assertGreaterEqual(r_short["counts"]["bookmarks"], 1)
        self.assertGreaterEqual(r_short["counts"]["reports"], 1)
        self.assertGreaterEqual(r_short["counts"]["transcripts"], 1)

        # list_reports(q=...) penetrates chapter body text
        reports_by_body = self.store.list_reports(q="匀速推轨")
        self.assertEqual([r["id"] for r in reports_by_body], [self.fx["report"]["id"]])

    def test_triggers_keep_search_index_synced_on_update_delete_and_rebuild(self):
        bid = self.fx["bookmark"]["id"]
        rid = self.fx["report"]["id"]

        self.store.update(bid, {"notes": "全新关键词：极简光斑矩阵"})
        self.assertEqual(len(self.store.search("光斑矩阵", scope="bookmarks")["results"]), 1)
        self.assertEqual(len(self.store.search("金属材质反射", scope="bookmarks")["results"]), 0)

        # Delete report removes report_meta & report_chapter docs from FTS5
        self.assertTrue(self.store.delete_report(rid))
        self.assertEqual(self.store.search("Anamorphic")["counts"]["total"], 0)
        self.assertEqual(self.store.search("丁达尔体积光")["counts"]["total"], 0)

        # Rebuild is idempotent and passes FTS5 integrity-check
        rebuilt1 = self.store.rebuild_search_index()
        rebuilt2 = self.store.rebuild_search_index()
        self.assertEqual(rebuilt1["total"], rebuilt2["total"])
        with self.store._connect() as db:
            db.execute("INSERT INTO search_docs_fts(search_docs_fts) VALUES('integrity-check')")

    def test_markdown_and_zip_exports_include_interleaved_figures_and_transcript(self):
        rid = self.fx["report"]["id"]
        md_res = export_markdown_file(self.store, rid, include_transcript=True)
        text = md_res["bytes"].decode("utf-8")
        self.assertTrue(md_res["filename"].endswith(f"-r{rid}.md"))
        self.assertIn("# 极简工业空间的布光与运镜拆解", text)
        self.assertIn("核心速览", text)
        self.assertIn("图 1 · 00:12", text)
        self.assertIn("00:52", text)
        self.assertIn("Octane Volumetric Lighting Guide", text)
        self.assertNotIn("javascript:alert", text)

        zip_res = export_markdown_zip(self.store, rid, include_transcript=False)
        self.assertTrue(zip_res["filename"].endswith(f"-r{rid}.zip"))
        with zipfile.ZipFile(io.BytesIO(zip_res["bytes"])) as zf:
            names = zf.namelist()
            md_names = [n for n in names if n.endswith("/report.md")]
            jpg_names = [n for n in names if n.endswith(".jpg")]
            self.assertEqual(len(md_names), 1)
            self.assertEqual(len(jpg_names), 2)
            md_body = zf.read(md_names[0]).decode("utf-8")
            self.assertIn("![图 1 · 00:12](assets/fig-01-00m12s.jpg)", md_body)
            self.assertIn("![图 2 · 01:05](assets/fig-02-01m05s.jpg)", md_body)
            # Figure 1 must appear BEFORE paragraph 2 because paragraph 1 cited 图 1
            self.assertLess(md_body.index("assets/fig-01-00m12s.jpg"), md_body.index("第二段补充镜头景深"))
            self.assertNotIn("语音 / 歌词转录全文", md_body)

    def test_pdf_export_generates_real_pdf_with_text_and_sanitizes_html(self):
        caps = export_capabilities()
        if not caps["export_pdf"]:
            self.skipTest("PDF export toolchain unavailable in this environment")
        rid = self.fx["report"]["id"]
        pdf_res = export_pdf_file(self.store, rid, include_transcript=True)
        self.assertEqual(pdf_res["mime"], "application/pdf")
        self.assertTrue(pdf_res["bytes"].startswith(b"%PDF-"))
        self.assertTrue(pdf_res["filename"].endswith(f"-r{rid}.pdf"))
        try:
            import pymupdf
        except ImportError:
            return
        with pymupdf.open(stream=pdf_res["bytes"], filetype="pdf") as doc:
            self.assertGreaterEqual(len(doc), 1)
            extracted = "\n".join(page.get_text() for page in doc)
            self.assertIn("极简工业空间的布光与运镜拆解", extracted)
            self.assertIn("Anamorphic", extracted)
            self.assertIn("焦散折射镜头", extracted)
            self.assertIn("片源技术事实与分析配置", extracted)
            self.assertIn("参考文献与联网来源", extracted)
            self.assertNotIn("alert('xss')", extracted)

    def test_safe_export_stem_and_figure_interleaving_helpers(self):
        from frametrace.export_report import _split_academic_title, _protect_title_phrases
        self.assertEqual(safe_export_stem({"id": 7, "title": 'A/B:C*"D?<>|'}), "A B C D-r7")
        self.assertEqual(safe_export_stem({"id": 3, "title": "CON"}), "FrameTrace-Report-r3")
        main_t, sub_t = _split_academic_title("三次移焦与默片留白：拆解爆款 AIGC 短剧《性转马尔福》的纵深调度与工艺边界")
        self.assertEqual(main_t, "三次移焦与默片留白")
        self.assertEqual(sub_t, "拆解爆款 AIGC 短剧《性转马尔福》的纵深调度与工艺边界")
        self.assertIn('<span class="nowrap-phrase">《性转马尔福》</span>', _protect_title_phrases(sub_t))
        segs = interleave_chapter_figures("段落一引用图 2。\n\n段落二。", [{"figure_no": 1}, {"figure_no": 2}])
        self.assertEqual([s["kind"] for s in segs], ["markdown", "figures", "markdown", "figures"])
        self.assertEqual(segs[1]["frames"][0]["figure_no"], 2)
        self.assertEqual(segs[3]["frames"][0]["figure_no"], 1)


class M6SearchAndExportAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_temp("m6-api-")
        self.server = create_server(0, data_dir=Path(self.temp.name), tool_path=None)
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.fx = _seed_full_fixture(self.server.store)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def _get(self, path: str) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(self.base + path, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, dict(err.headers.items()), err.read()

    def test_health_and_search_api_endpoints(self):
        status, _, body = self._get("/api/health")
        self.assertEqual(status, 200)
        caps = json.loads(body)["capabilities"]
        self.assertTrue(caps["global_search"])
        self.assertTrue(caps["export_markdown"])
        self.assertIsInstance(caps["export_pdf"], bool)

        q = urllib.parse.quote("焦散折射")
        status, _, body = self._get(f"/api/search?q={q}&scope=all")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["counts"]["transcripts"], 1)
        self.assertEqual(payload["results"][0]["start_seconds"], 52.0)

        # Invalid params rejected with 400
        status, _, _ = self._get("/api/search?q=test&unknown=1")
        self.assertEqual(status, 400)
        status, _, _ = self._get("/api/search?q=test&scope=invalid")
        self.assertEqual(status, 400)

    def test_report_export_http_endpoints(self):
        rid = self.fx["report"]["id"]
        for fmt, expected_mime in (
            ("md", "text/markdown; charset=utf-8"),
            ("md_zip", "application/zip"),
        ):
            status, headers, body = self._get(f"/api/reports/{rid}/export?format={fmt}")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Content-Type"), expected_mime)
            self.assertIn("attachment;", headers.get("Content-Disposition", ""))
            self.assertGreater(len(body), 100)

        if export_capabilities()["export_pdf"]:
            status, headers, body = self._get(f"/api/reports/{rid}/export?format=pdf")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get("Content-Type"), "application/pdf")
            self.assertTrue(body.startswith(b"%PDF-"))

        status, _, _ = self._get(f"/api/reports/{rid}/export?format=docx")
        self.assertEqual(status, 400)
        status, _, _ = self._get("/api/reports/999999/export?format=md")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
