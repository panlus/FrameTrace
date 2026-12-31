"""Report exports use the saved generation language, independent of the source video."""
import io
import unittest
import zipfile
from pathlib import Path

from frametrace import export_report as export
from frametrace.storage import LibraryStore
from tests.helpers import workspace_temp
from tests.test_m6_search_export import _seed_full_fixture


class ReportLanguageExportTests(unittest.TestCase):
    def setUp(self):
        temp = workspace_temp("report-language-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = LibraryStore(self.root / "test.db", self.root / "downloads", self.root / "analysis")
        self.old = _seed_full_fixture(self.store)["report"]
        self.report = self.store.save_report(self.old["bookmark_id"], {
            **self.old, "title": "A study of light", "abstract": "Light and space.",
            "question": "How does the light change?", "suggested_tags": ["Lighting", "Camera"],
            "facts": {
                **self.old["facts"], "report_language": "en", "analysis_template": "tutorial",
                "transcript_language": "zh", "transcript_segment_count": 2,
                "highlights": {"core_thesis": "Lighting defines the space."},
            },
            "chapters": [
                {**self.old["chapters"][0], "title": "Opening", "summary": "",
                 "body": "A corridor in Figure 1.\n\nThe camera moves forward."},
                {**self.old["chapters"][1], "title": "Closing", "body": "", "method": "Backlight."},
            ],
        })

    def test_markdown_and_zip_preserve_source_text_and_original_report(self):
        rid = self.report["id"]
        text = export.export_markdown_file(self.store, rid)["bytes"].decode()
        for label in ("## Abstract", "## Research question", "## Highlights", "### Method",
                      "Technical workflow", "## Web sources", "Full transcript (2 segments · zh)",
                      self.old["bookmark_title"], self.old["prompt_focus"], "焦散折射镜头", "Exported from FrameTrace"):
            self.assertIn(label, text)
        self.assertNotIn("## 摘要", text)
        self.assertIn(f"| Source URL | <{self.old['bookmark_url']}> |", text)
        data = export.export_markdown_zip(self.store, rid, include_transcript=False)["bytes"]
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            body = archive.read(next(name for name in archive.namelist() if name.endswith("/report.md"))).decode()
            self.assertLess(body.index("![Figure 1 · 00:12](assets/fig-01-00m12s.jpg)"), body.index("The camera moves"))
            self.assertNotIn("焦散折射镜头", body)
        old = export.export_markdown_file(self.store, self.old["id"])["bytes"].decode()
        self.assertIn("## 摘要", old)
        self.assertIn("图 1 · 00:12", old)
        self.assertNotIn("## Abstract", old)

    def test_print_html_uses_english_captions_and_preserves_chinese_sources(self):
        if not export._markdown_lib:
            self.skipTest("Python Markdown unavailable")
        html = export.build_report_print_html(self.store, self.report, asset_dir=self.root)
        for label in ('<html lang="en">', 'content: "FrameTrace";', "Technical workflow", "Table 1",
                      "Video details and analysis settings", "Abstract", "Keywords", "Research question",
                      "References and web sources", "Appendix · Full transcript", "焦散折射镜头"):
            self.assertIn(label, html)
        self.assertLess(html.index("<strong>Figure 1</strong> Keyframe"), html.index("The camera moves"))
        self.assertNotIn("帧迹", html)
        self.assertNotIn("片源技术事实", html)
        legacy = export.build_report_print_html(self.store, self.old, asset_dir=self.root)
        self.assertIn('<html lang="zh-CN">', legacy)
        self.assertIn("片源技术事实与分析配置", legacy)
        self.assertIn("<strong>图 1</strong>关键帧", legacy)

    def test_english_pdf_preserves_transcript(self):
        if not export.export_capabilities()["export_pdf"]:
            self.skipTest("PDF export unavailable")
        data = export.export_pdf_file(self.store, self.report["id"])["bytes"]
        self.assertTrue(data.startswith(b"%PDF-"))
        try:
            import pymupdf
        except ImportError:
            return
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            raw = " ".join(page.get_text() for page in doc)
        self.assertIn("Figure 1 Keyframe", " ".join(raw.split()))
        text = "".join(raw.split())
        for phrase in ("Astudyoflight", "Figure1", "Researchquestion", "Fulltranscript", "焦散折射镜头"):
            self.assertIn(phrase, text)
        self.assertNotIn("片源技术事实", text)
