"""M6 real report export: standalone Markdown, Markdown+Keyframes ZIP bundle, and headless Chromium PDF."""
from __future__ import annotations

import html
import io
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit

from .storage import LibraryStore

try:
    import markdown as _markdown_lib
except ImportError:  # pragma: no cover - optional if environment lacks markdown
    _markdown_lib = None


class ExportError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")
_FIGURE_REF_RE = re.compile(
    r"(?:图|Fig\.?|Figure)\s*(\d{1,3})"
    r"(?:\s*(?:[-–—~～至到])\s*(?:图\s*)?(\d{1,3})"
    r"|((?:\s*(?:、|,|，|和|与|及)\s*(?:图\s*)?\d{1,3})+))?",
    re.IGNORECASE,
)
_WINDOWS_RESERVED = re.compile(r"(?i)^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])$")


def format_timecode(seconds: float | int | None) -> str:
    if seconds is None or isinstance(seconds, bool):
        return "00:00"
    try:
        total = max(0, round(float(seconds)))
    except (TypeError, ValueError):
        return "00:00"
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def format_timecode_slug(seconds: float | int | None) -> str:
    tc = format_timecode(seconds)
    parts = tc.split(":")
    if len(parts) == 3:
        return f"{parts[0]}h{parts[1]}m{parts[2]}s"
    return f"{parts[0]}m{parts[1]}s"


def safe_http_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.username or parsed.password:
        return None
    return value.strip()


def safe_export_stem(report: dict) -> str:
    raw = str(report.get("title") or f"report-{report.get('id', 'export')}").strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned or _WINDOWS_RESERVED.match(cleaned):
        cleaned = "FrameTrace-Report"
    cleaned = cleaned[:60].rstrip(" .")
    rid = report.get("id")
    suffix = f"-r{rid}" if isinstance(rid, int) else ""
    return f"{cleaned}{suffix}"


def content_disposition_attachment(filename: str, fallback_ascii: str) -> str:
    safe_ascii = re.sub(r'[^A-Za-z0-9._-]+', "_", fallback_ascii).strip("_") or "frametrace-report"
    encoded = quote(filename, safe="")
    return f'attachment; filename="{safe_ascii}"; filename*=UTF-8\'\'{encoded}'


def _english_report(report: dict) -> bool:
    """Exports use the language saved at generation time. Older reports were Chinese."""
    facts = report.get("facts")
    return isinstance(facts, dict) and facts.get("report_language") == "en"


def template_label(template: object, *, en: bool = False) -> str:
    return {
        "tutorial": "Technical workflow" if en else "技术管线",
        "interview": "Interview insights" if en else "访谈观点",
        "visual": "Visual analysis" if en else "视觉影像",
    }.get(str(template or ""), "Deep research" if en else "深度研究")


def format_iso_date(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value[:16]


def _split_markdown_blocks(markdown_text: str) -> list[dict]:
    lines = markdown_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[dict] = []
    buf: list[str] = []
    fence_char = ""
    fence_len = 0

    def flush(heading: bool = False, code_fence: bool = False):
        joined = "\n".join(buf).strip()
        if joined:
            blocks.append({"text": joined, "heading": heading, "code_fence": code_fence})
        buf.clear()

    for line in lines:
        if fence_char:
            buf.append(line)
            close_match = _FENCE_RE.match(line)
            if (close_match and close_match.group(1)[0] == fence_char
                    and len(close_match.group(1)) >= fence_len
                    and line.strip() == close_match.group(1)):
                fence_char = ""
                fence_len = 0
                flush(False, True)
            continue

        open_match = _FENCE_RE.match(line)
        if open_match:
            flush()
            fence_char = open_match.group(1)[0]
            fence_len = len(open_match.group(1))
            buf.append(line)
            continue

        if not line.strip():
            flush()
            continue

        if _HEADING_RE.match(line):
            flush()
            blocks.append({"text": line.strip(), "heading": True, "code_fence": False})
            continue

        buf.append(line)

    flush(False, bool(fence_char))
    return blocks


def _extract_mentioned_figures(text: str) -> list[int]:
    prose = re.sub(r"`[^`]*`", " ", text)
    found: list[int] = []
    seen: set[int] = set()

    def push(num: int):
        if num > 0 and num not in seen:
            seen.add(num)
            found.append(num)

    for match in _FIGURE_REF_RE.finditer(prose):
        start = int(match.group(1))
        if match.group(2):
            end = int(match.group(2))
            if end >= start and end - start <= 12:
                for num in range(start, end + 1):
                    push(num)
            else:
                push(start)
                push(end)
        elif match.group(3):
            push(start)
            for extra in re.findall(r"\d{1,3}", match.group(3)):
                push(int(extra))
        else:
            push(start)
    return found


def interleave_chapter_figures(markdown_text: str, frames: list[dict]) -> list[dict]:
    """Mirror react-ui/src/clean/reportFigures.ts deterministic figure placement."""
    trimmed = (markdown_text or "").strip()
    if not frames:
        return [{"kind": "markdown", "text": trimmed}] if trimmed else []
    if not trimmed:
        return [{"kind": "figures", "frames": frames}]

    frame_by_no: dict[int, dict] = {}
    for frame in frames:
        fno = frame["figure_no"]
        if fno not in frame_by_no:
            frame_by_no[fno] = frame

    blocks = _split_markdown_blocks(trimmed)
    placed: set[int] = set()
    deferred: list[int] = []
    segments: list[dict] = []
    md_buf: list[str] = []

    def flush_md():
        if md_buf:
            segments.append({"kind": "markdown", "text": "\n\n".join(md_buf)})
            md_buf.clear()

    def collect(nums: list[int]) -> list[dict]:
        out: list[dict] = []
        for num in nums:
            if num in placed:
                continue
            frame = frame_by_no.get(num)
            if frame is not None:
                placed.add(num)
                out.append(frame)
        return out

    for block in blocks:
        md_buf.append(block["text"])
        mentioned = [] if block["code_fence"] else _extract_mentioned_figures(block["text"])
        if block["heading"]:
            deferred.extend(mentioned)
            continue
        candidates = [*deferred, *mentioned] if deferred else mentioned
        deferred.clear()
        to_place = collect(candidates)
        if to_place:
            flush_md()
            segments.append({"kind": "figures", "frames": to_place})

    flush_md()
    remaining = [frame for frame in frames if frame["figure_no"] not in placed]
    if remaining:
        segments.append({"kind": "figures", "frames": remaining})
    return segments


def _prepare_chapters_with_frames(store: LibraryStore, report: dict) -> tuple[list[dict], list[dict]]:
    """Resolve verified local keyframe paths and deterministic figure numbers for every chapter."""
    bookmark_id = report["bookmark_id"]
    fallback_fig = 1
    chapters_prepared: list[dict] = []
    all_assets: list[dict] = []
    seen_assets: dict[int, dict] = {}

    snapshot = (report.get("facts") or {}).get("keyframe_snapshot") or {}
    for chapter in report.get("chapters") or []:
        expected = {kid for kid in chapter.get("keyframe_ids", []) if str(kid) in snapshot}
        available = {frame["id"] for frame in chapter.get("keyframes", []) if frame.get("available")}
        if expected - available:
            raise ExportError("asset_missing", "报告配图缺失或无法读取，请检查分析目录后重试。")
        frames: list[dict] = []
        for kf in chapter.get("keyframes") or []:
            if not kf.get("available"):
                continue
            raw_fno = kf.get("figure_number")
            fno = int(raw_fno) if isinstance(raw_fno, int) and raw_fno > 0 else fallback_fig
            fallback_fig = max(fallback_fig + 1, fno + 1)
            kf_id = kf.get("id")
            if not isinstance(kf_id, int):
                continue
            if kf_id in seen_assets:
                asset = seen_assets[kf_id]
            else:
                report_id = report.get("id") if isinstance(report.get("id"), int) else None
                found = store.get_keyframe_path(bookmark_id, kf_id, report_id=report_id)
                if found is None:
                    raise ExportError("asset_missing", "报告配图已不可用，导出已停止。")
                path, _ = found
                ts_slug = format_timecode_slug(kf.get("timestamp_seconds"))
                asset_name = f"fig-{fno:02d}-{ts_slug}.jpg"
                asset = {
                    "id": kf_id,
                    "figure_no": fno,
                    "timestamp_seconds": kf.get("timestamp_seconds", 0.0),
                    "timecode": format_timecode(kf.get("timestamp_seconds")),
                    "width": kf.get("width") or 960,
                    "height": kf.get("height") or 540,
                    "path": path,
                    "asset_rel": f"assets/{asset_name}",
                    "asset_name": asset_name,
                }
                seen_assets[kf_id] = asset
                all_assets.append(asset)
            frames.append({**asset, "figure_no": fno})
        chapters_prepared.append({"chapter": chapter, "frames": frames})
    # Chapter assets already travel with the export. Include a separate cover
    # only when it would otherwise be omitted.
    cover = report.get("cover_keyframe_id")
    if cover and cover not in seen_assets:
        found = store.get_keyframe_path(bookmark_id, cover, report_id=report["id"])
        if found is None:
            raise ExportError("asset_missing", "报告封面不可用，请检查文件。")
        all_assets.append({"path": found[0], "asset_name": "cover.jpg", "asset_rel": "assets/cover.jpg", "cover": True})
    return chapters_prepared, all_assets


def _resolve_report_transcript(store: LibraryStore, report: dict) -> dict | None:
    """Return the transcript snapshot pinned when the report was created, or confirmed during upgrade."""
    facts = report.get("facts") if isinstance(report.get("facts"), dict) else {}
    snap = facts.get("transcript_snapshot")
    if isinstance(snap, dict):
        return snap if snap.get("segments") else None
    return None


def _segment_count(count: int, en: bool) -> str:
    if en:
        return f"{count} segment" if count == 1 else f"{count} segments"
    return f"{count} 段"


def _transcript_heading(transcript: dict, en: bool) -> str:
    lang = transcript.get("language") or ("Auto" if en else "自动")
    count = _segment_count(len(transcript["segments"]), en)
    return f"Full transcript ({count} · {lang})" if en else f"语音 / 歌词转录全文（{count} · {lang}）"


def _chapter_section_labels(report: dict) -> tuple[str, str, str]:
    labels = report.get("section_labels") if isinstance(report.get("section_labels"), dict) else {}
    en = _english_report(report)
    return (
        str(labels.get("observation") or ("Observation" if en else "观察")),
        str(labels.get("method") or ("Method" if en else "方法")),
        str(labels.get("takeaway") or ("Takeaway" if en else "启发")),
    )


def _facts_summary_items(report: dict, *, technical_only: bool = False) -> list[tuple[str, str]]:
    facts = report.get("facts") if isinstance(report.get("facts"), dict) else {}
    en = _english_report(report)
    items: list[tuple[str, str]] = []
    if not technical_only:
        if report.get("bookmark_title"):
            items.append(("Original video" if en else "原视频", str(report["bookmark_title"])))
        if report.get("bookmark_author"):
            items.append(("Author / channel" if en else "作者 / 频道", str(report["bookmark_author"])))
        if report.get("bookmark_source"):
            items.append(("Platform" if en else "平台", str(report["bookmark_source"])))
        if url := safe_http_url(report.get("bookmark_url")):
            items.append(("Source URL" if en else "原站链接", url))
    items.append(("Perspective" if en else "分析视角", template_label(report.get("template"), en=en)))
    model_str = f"{report.get('provider_name', '')} · {report.get('model', '')}".strip(" ·")
    if model_str:
        items.append(("Analysis model" if en else "分析模型", model_str))
    if report.get("pipeline_mode") == "two_stage" and report.get("vision_model"):
        items.append(("Vision model" if en else "视觉眼模型", str(report["vision_model"])))
    if facts.get("native_video_used"):
        items.append(("Visual input", "Native audio and video") if en else ("画面输入", "原生音视频流"))
    if facts.get("web_search_engine") or facts.get("web_sources"):
        engine = facts.get("web_search_engine") or "Web"
        items.append(("Web search", f"Enabled ({engine})") if en else ("联网检索", f"已开启（{engine}）"))
    created = format_iso_date(report.get("created_at"))
    if created:
        items.append(("Generated" if en else "生成时间", created))
    dur = facts.get("duration_seconds")
    if isinstance(dur, (int, float)):
        items.append(("Duration" if en else "视频时长", format_timecode(dur)))
    w, h = facts.get("width"), facts.get("height")
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
        ar = f" ({facts['aspect_ratio']})" if facts.get("aspect_ratio") else ""
        items.append(("Resolution" if en else "画面分辨率", f"{w}×{h}{ar}"))
    if facts.get("shot_count"):
        shots, frames = facts["shot_count"], facts.get("frame_count", 0)
        items.append(("Shots / keyframes", f"{shots} / {frames}") if en else ("镜头 / 关键帧", f"{shots} 镜头 / {frames} 帧"))
    pacing = facts.get("pacing")
    if isinstance(pacing, dict) and isinstance(pacing.get("avg_shot_seconds"), (int, float)):
        avg, cuts = pacing["avg_shot_seconds"], pacing.get("cuts_per_minute", 0)
        items.append(("Pacing", f"{avg:.1f}s avg. · ~{cuts} cuts/min") if en else ("剪辑节奏", f"平均 {avg:.1f}s · 约 {cuts} 切/分"))
    if facts.get("transcript_segment_count"):
        lang = facts.get("transcript_language") or ("Auto" if en else "自动")
        items.append(("Transcript" if en else "语音转录", f"{lang} · {_segment_count(facts['transcript_segment_count'], en)}"))
    return items


def render_report_markdown(
    store: LibraryStore,
    report: dict,
    *,
    with_images: bool = False,
    include_transcript: bool = True,
) -> tuple[str, list[dict]]:
    """Build clean Markdown document for a report; returns (markdown_text, asset_list)."""
    chapters_prepared, assets = _prepare_chapters_with_frames(store, report)
    en = _english_report(report)
    separator = ": " if en else "："
    lines: list[str] = []
    lines.append(f"# {report['title']}")
    lines.append("")

    if with_images and any(asset.get("cover") for asset in assets):
        lines.extend([f"![{'Report cover' if en else '报告封面'}](assets/cover.jpg)", ""])
    meta_items = _facts_summary_items(report)
    if meta_items:
        lines.append("| Item | Details |" if en else "| 项目 | 内容 |")
        lines.append("| --- | --- |")
        for key, val in meta_items:
            safe_val = val.replace("|", "\\|").replace("\n", " ")
            if key in ("原站链接", "Source URL"):
                safe_val = f"<{safe_val}>"
            lines.append(f"| {key} | {safe_val} |")
        lines.append("")

    if report.get("suggested_tags"):
        tag_str = " · ".join(f"`{t}`" for t in report["suggested_tags"])
        lines.append(f"**{'Suggested tags' if en else '建议标签'}**{separator}{tag_str}")
        lines.append("")

    if report.get("abstract"):
        lines.append("## Abstract" if en else "## 摘要")
        lines.append("")
        lines.append(report["abstract"].strip())
        lines.append("")

    if report.get("question") or report.get("prompt_focus"):
        lines.append("## Research question" if en else "## 研究问题")
        lines.append("")
        if report.get("question"):
            lines.append(report["question"].strip())
            lines.append("")
        if report.get("prompt_focus"):
            lines.append(f"> {'Analysis focus' if en else '指定分析焦点'}{separator}{report['prompt_focus'].strip()}")
            lines.append("")

    highlights = report.get("highlights")
    if isinstance(highlights, dict):
        heading = highlights.get("heading") or ("Highlights" if en else "核心速览")
        lines.append(f"## {heading}")
        lines.append("")
        if highlights.get("core_thesis"):
            for quote_line in str(highlights["core_thesis"]).strip().splitlines():
                lines.append(f"> {quote_line}")
            lines.append("")
        for entry in highlights.get("items") or []:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "").strip()
            content = str(entry.get("content") or "").strip()
            if label and content:
                lines.append(f"- **{label}**{separator}{content}")
            elif label or content:
                lines.append(f"- {label or content}")
        if highlights.get("items"):
            lines.append("")

    obs_label, method_label, take_label = _chapter_section_labels(report)

    def append_figures(frames: list[dict]):
        if not frames:
            return
        for frame in frames:
            cap = f"{'Figure' if en else '图'} {frame['figure_no']} · {frame['timecode']}"
            if with_images:
                lines.append(f"![{cap}]({frame['asset_rel']})")
                lines.append(f"*{cap}*")
            else:
                lines.append(f"> **[{cap}]**")
            lines.append("")

    for item in chapters_prepared:
        ch = item["chapter"]
        frames = item["frames"]
        tc_range = f"{format_timecode(ch.get('start_seconds'))} — {format_timecode(ch.get('end_seconds'))}"
        lines.append(f"## {ch.get('chapter_index', '')}. {ch['title']} (`{tc_range}`)")
        lines.append("")
        if ch.get("summary"):
            lines.append(ch["summary"].strip())
            lines.append("")

        body_text = (ch.get("body") or "").strip()
        if body_text:
            for seg in interleave_chapter_figures(body_text, frames):
                if seg["kind"] == "markdown":
                    lines.append(seg["text"])
                    lines.append("")
                else:
                    append_figures(seg["frames"])
        else:
            append_figures(frames)
            if ch.get("observation"):
                lines.append(f"### {obs_label}")
                lines.append("")
                lines.append(ch["observation"].strip())
                lines.append("")
            if ch.get("method"):
                lines.append(f"### {method_label}")
                lines.append("")
                lines.append(ch["method"].strip())
                lines.append("")
            if ch.get("takeaway"):
                lines.append(f"### {take_label}")
                lines.append("")
                for qline in ch["takeaway"].strip().splitlines():
                    lines.append(f"> {qline}")
                lines.append("")

    facts = report.get("facts") if isinstance(report.get("facts"), dict) else {}
    web_sources = facts.get("web_sources") if isinstance(facts.get("web_sources"), list) else []
    valid_sources = [
        (str(src.get("title") or "").strip(), safe_url)
        for src in web_sources
        if isinstance(src, dict) and (safe_url := safe_http_url(src.get("url")))
    ]
    if valid_sources:
        lines.append("## Web sources" if en else "## 联网检索参考来源")
        lines.append("")
        for title, url in valid_sources:
            label = title or url
            lines.append(f"- [{label}]({url})")
        lines.append("")

    if include_transcript:
        transcript = _resolve_report_transcript(store, report)
        if transcript and transcript.get("segments"):
            lines.append(f"## {_transcript_heading(transcript, en)}")
            lines.append("")
            for seg in transcript["segments"]:
                lines.append(f"- `{format_timecode(seg.get('start_seconds'))}` {seg.get('text', '').strip()}")
            lines.append("")

    lines.append("---")
    lines.append("*Exported from FrameTrace*" if en else "*由 FrameTrace 帧迹本地视频研究资料库导出*")
    lines.append("")
    return "\n".join(lines), assets


def export_markdown_file(store: LibraryStore, report_id: int, *, include_transcript: bool = True) -> dict:
    report = store.get_report(report_id)
    if report is None:
        raise ExportError("not_found", "此分析报告不存在或已删除。")
    md_text, _ = render_report_markdown(store, report, with_images=False, include_transcript=include_transcript)
    stem = safe_export_stem(report)
    filename = f"{stem}.md"
    return {
        "bytes": md_text.encode("utf-8"),
        "mime": "text/markdown; charset=utf-8",
        "filename": filename,
        "ascii_filename": f"frametrace-report-r{report['id']}.md",
    }


def export_markdown_zip(store: LibraryStore, report_id: int, *, include_transcript: bool = True) -> dict:
    report = store.get_report(report_id)
    if report is None:
        raise ExportError("not_found", "此分析报告不存在或已删除。")
    md_text, assets = render_report_markdown(store, report, with_images=True, include_transcript=include_transcript)
    stem = safe_export_stem(report)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{stem}/report.md", md_text.encode("utf-8"))
        for asset in assets:
            path: Path = asset["path"]
            try:
                img_bytes = path.read_bytes()
            except OSError as exc:
                raise ExportError("asset_read", "无法读取报告配图，导出已停止。") from exc
            # JPEG is already compressed; ZIP_STORED avoids wasted CPU.
            zf.writestr(f"{stem}/{asset['asset_rel']}", img_bytes, compress_type=zipfile.ZIP_STORED)
    filename = f"{stem}.zip"
    return {
        "bytes": buf.getvalue(),
        "mime": "application/zip",
        "filename": filename,
        "ascii_filename": f"frametrace-report-r{report['id']}.zip",
    }


# ---------------------------------------------------------------------------
# Safe HTML sanitization & Chromium Headless PDF export
# ---------------------------------------------------------------------------

_ALLOWED_TAGS = frozenset({
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6",
    "strong", "b", "em", "i", "del", "s", "code", "pre",
    "blockquote", "ul", "ol", "li",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td",
    "a", "span", "sup", "sub",
})
_VOID_TAGS = frozenset({"br", "hr"})
_DROP_CONTENT_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "svg"})


class _SafeMarkdownHTMLSanitizer(HTMLParser):
    """Allowlist HTML sanitizer for model-generated Markdown rendered to PDF HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth or t not in _ALLOWED_TAGS:
            return
        safe_attrs: list[str] = []
        if t == "a":
            for k, v in attrs:
                if k.lower() == "href" and (url := safe_http_url(v)):
                    safe_attrs.append(f'href="{html.escape(url, quote=True)}"')
        elif t in ("th", "td"):
            for k, v in attrs:
                if k.lower() == "align" and v in ("left", "center", "right"):
                    safe_attrs.append(f'style="text-align:{v}"')
        attr_sql = (" " + " ".join(safe_attrs)) if safe_attrs else ""
        self.out.append(f"<{t}{attr_sql}>")

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth or t not in _ALLOWED_TAGS or t in _VOID_TAGS:
            return
        self.out.append(f"</{t}>")

    def handle_data(self, data: str):
        if not self._skip_depth:
            self.out.append(html.escape(data))

    def handle_entityref(self, name: str):
        if not self._skip_depth:
            self.out.append(f"&{name};")

    def handle_charref(self, name: str):
        if not self._skip_depth:
            self.out.append(f"&#{name};")


def _md_to_safe_html(text: str) -> str:
    if not text or not text.strip():
        return ""
    if _markdown_lib is None:
        raise ExportError("pdf_markdown_missing", "缺少 Python markdown 库，无法渲染 PDF。")
    raw_html = _markdown_lib.markdown(
        text,
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="html",
    )
    sanitizer = _SafeMarkdownHTMLSanitizer()
    sanitizer.feed(raw_html)
    sanitizer.close()
    return "".join(sanitizer.out)


def _chromium_browsers() -> Iterator[Path]:
    """Locate an installed Chromium/Edge executable for offline headless PDF printing."""
    override = os.environ.get("FRAMETRACE_PDF_BROWSER", "").strip()
    if override:
        candidate = Path(override)
        if candidate.is_file():
            yield candidate
        return  # An explicit PDF browser is exclusive.

    candidates: list[Path] = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates.extend([
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        ])
        if local_app:
            candidates.append(Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            candidates.append(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe")
    elif sys.platform == "darwin":
        app_roots = [Path("/Applications")]
        try:
            app_roots.append(Path.home() / "Applications")
        except RuntimeError:
            pass
        for app_root in app_roots:
            candidates.extend([
                app_root / "Google Chrome.app/Contents/MacOS/Google Chrome",
                app_root / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                app_root / "Chromium.app/Contents/MacOS/Chromium",
            ])
    for name in ("msedge", "chrome", "chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    seen = set()
    for path in candidates:
        if path.is_file() and path.resolve() not in seen:
            seen.add(path.resolve())
            yield path


def find_chromium_browser() -> Path | None:
    return next(_chromium_browsers(), None)


def export_capabilities() -> dict:
    browser = find_chromium_browser()
    return {
        "export_markdown": True,
        "export_pdf": bool(_markdown_lib is not None and browser is not None),
    }


def _css_quoted_string(value: str, max_len: int = 38) -> str:
    clean = re.sub(r"\s+", " ", (value or "").strip())
    if len(clean) > max_len:
        clean = clean[: max_len - 1].rstrip() + "…"
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"').replace("</", "<\\/")
    return f'"{escaped}"'


_TITLE_SPLIT_RE = re.compile(r"^(.{4,24}?)(?:：\s*|:\s+|\s*——\s*|\s+—\s+)(.{6,})$")
_PROTECT_PHRASE_RE = re.compile(r"(《[^《》]{1,16}》|“[^“”]{1,12}”|「[^「」]{1,12}」)")


def _protect_title_phrases(text: str) -> str:
    """Escape title text and keep short quoted/book-titled phrases unbroken across line wraps."""
    parts: list[str] = []
    cursor = 0
    for match in _PROTECT_PHRASE_RE.finditer(text):
        if match.start() > cursor:
            parts.append(html.escape(text[cursor:match.start()]))
        parts.append(f'<span class="nowrap-phrase">{html.escape(match.group(1))}</span>')
        cursor = match.end()
    if cursor < len(text):
        parts.append(html.escape(text[cursor:]))
    return "".join(parts)


def _split_academic_title(title: str) -> tuple[str, str | None]:
    """Split long 'Main: Subtitle' Chinese/English report titles into academic main + subtitle lines."""
    clean = re.sub(r"\s+", " ", (title or "").strip())
    if len(clean) <= 16:
        return clean, None
    match = _TITLE_SPLIT_RE.match(clean)
    if match:
        main_part = match.group(1).strip()
        sub_part = match.group(2).strip()
        if main_part and sub_part:
            return main_part, sub_part
    return clean, None


def _build_academic_pdf_css(running_title: str, *, en: bool = False) -> str:
    """Modern academic working-paper / monograph stylesheet (W3C CLREQ + Booktabs + CSS Paged Media)."""
    running_title_css = _css_quoted_string(running_title)
    return f"""
:root {{
  --ft-brand: #0369a1;
  --ft-brand-accent: #0284c7;
}}
@page {{
  size: A4;
  margin: 22mm 20mm 22mm 20mm;
  @top-left {{
    content: "{'FrameTrace' if en else 'FrameTrace · 帧迹'}";
    font-family: "Poppins", "Inter", "Noto Sans SC", "Microsoft YaHei", sans-serif;
    font-size: 8pt;
    font-weight: 600;
    letter-spacing: 0.02em;
    color: #0369a1;
    border-bottom: 0.5pt solid #cbd5e1;
    padding-bottom: 4pt;
    margin-bottom: 8pt;
    vertical-align: bottom;
  }}
  @top-right {{
    content: {running_title_css};
    font-family: "Times New Roman", "Noto Serif SC", "Songti SC", "SimSun", serif;
    font-size: 8pt;
    color: #52525b;
    border-bottom: 0.5pt solid #cbd5e1;
    padding-bottom: 4pt;
    margin-bottom: 8pt;
    vertical-align: bottom;
  }}
  @bottom-center {{
    content: "— " counter(page) " / " counter(pages) " —";
    font-family: "Times New Roman", "Georgia", serif;
    font-size: 8.5pt;
    color: #52525b;
  }}
}}
@page :first {{
  margin-top: 17mm;
  @top-left {{ content: none; border-bottom: none; }}
  @top-right {{ content: none; border-bottom: none; }}
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  background: #ffffff;
  color: #18181b;
  font-family: "Times New Roman", "PT Serif", "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", serif;
  font-size: 11pt;
  line-height: 1.82;
  font-variant-numeric: lining-nums;
  text-rendering: optimizeLegibility;
  font-kerning: normal;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}}
.paper-masthead {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12pt;
  padding-bottom: 7pt;
  border-bottom: 0.9pt solid var(--ft-brand-accent);
  font-family: "Noto Sans SC", "Source Sans Pro", "Microsoft YaHei", sans-serif;
  font-size: 8pt;
  letter-spacing: 0.03em;
  color: #52525b;
}}
.masthead-brand {{
  display: inline-flex;
  align-items: center;
  gap: 6.5pt;
}}
.masthead-logo {{
  width: 21pt;
  height: 21pt;
  flex: none;
  color: var(--ft-brand-accent);
}}
.masthead-wordmark {{
  display: flex;
  flex-direction: column;
  gap: 1pt;
  line-height: 1;
}}
.masthead-en {{
  font-family: "Poppins", "Inter", "Segoe UI", sans-serif;
  font-size: 11.5pt;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: #09090b;
}}
.masthead-zh {{
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 6.8pt;
  font-weight: 600;
  letter-spacing: 0.24em;
  color: var(--ft-brand);
}}
.paper-title-block {{
  text-align: center;
  padding: 18pt 4pt 14pt;
}}
.paper-title-block p {{
  text-align: center;
}}
.nowrap-phrase {{
  white-space: nowrap;
}}
h1.paper-title {{
  margin: 0 auto 7pt;
  max-width: 96%;
  font-family: "Times New Roman", "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", serif;
  font-size: 19pt;
  line-height: 1.36;
  font-weight: 700;
  color: #09090b;
  letter-spacing: 0.015em;
  text-wrap: balance;
}}
p.paper-subtitle {{
  margin: 0 auto 11pt;
  max-width: 94%;
  font-family: "Times New Roman", "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", serif;
  font-size: 12.6pt;
  line-height: 1.5;
  font-weight: 600;
  color: #27272a;
  text-wrap: balance;
}}
.paper-subject {{
  margin: 0 0 4pt;
  font-size: 10pt;
  color: #3f3f46;
}}
.paper-byline {{
  margin: 0;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 8.5pt;
  line-height: 1.6;
  color: #52525b;
}}
.paper-byline a {{
  color: var(--ft-brand);
  text-decoration: underline;
  text-underline-offset: 2pt;
  word-break: break-all;
}}
.paper-abstract {{
  margin: 4pt 0 16pt;
  padding: 11pt 10pt;
  border-top: 1.2pt solid #18181b;
  border-bottom: 0.75pt solid #a1a1aa;
}}
.paper-abstract-label {{
  margin: 0 0 6pt;
  text-align: center;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 9.2pt;
  font-weight: 700;
  letter-spacing: 0.28em;
  color: var(--ft-brand);
}}
.paper-abstract p {{
  margin: 0 0 7pt;
  font-size: 10pt;
  line-height: 1.76;
  color: #27272a;
}}
.paper-abstract p:last-child {{
  margin-bottom: 0;
}}
.paper-keywords {{
  margin-top: 8pt;
  padding-top: 6pt;
  border-top: 0.4pt solid #e4e4e7;
  font-size: 9.2pt;
  line-height: 1.6;
  color: #3f3f46;
}}
.paper-keywords strong {{
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 8.8pt;
  color: var(--ft-brand);
}}
.paper-table-block {{
  margin: 0 0 18pt;
  break-inside: avoid;
}}
.table-caption {{
  margin: 0 0 5pt;
  text-align: center;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 8.8pt;
  font-weight: 600;
  color: #27272a;
}}
.table-caption-num {{
  color: var(--ft-brand);
  margin-right: 5pt;
}}
/* Booktabs three-line academic table */
table.booktabs, .prose table {{
  width: 100%;
  border-collapse: collapse;
  border-top: 1.35pt solid #18181b;
  border-bottom: 1.35pt solid #18181b;
  margin: 10pt 0 14pt;
  font-size: 9pt;
  line-height: 1.55;
  break-inside: avoid;
}}
table.booktabs {{
  margin: 0;
  font-size: 8.6pt;
}}
table.booktabs th, table.booktabs td,
.prose th, .prose td {{
  border: none;
  padding: 5pt 7pt;
  text-align: left;
  vertical-align: top;
}}
table.booktabs thead th,
.prose thead th,
.prose tr:first-child th {{
  border-bottom: 0.75pt solid #52525b;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-weight: 600;
  color: #18181b;
  background: transparent;
}}
table.booktabs tbody th {{
  width: 19%;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-weight: 600;
  color: #52525b;
  white-space: nowrap;
}}
table.booktabs tbody td {{
  width: 31%;
  color: #18181b;
  word-break: break-word;
}}
table.booktabs tbody tr + tr td,
table.booktabs tbody tr + tr th,
.prose tbody tr + tr td {{
  border-top: 0.35pt solid #e4e4e7;
}}
.paper-section {{
  margin-top: 18pt;
}}
.paper-chapter {{
  margin-top: 22pt;
  padding-top: 10pt;
  border-top: 0.5pt solid #d4d4d8;
}}
.chapter-head {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12pt;
  margin: 0 0 10pt;
  break-after: avoid;
  page-break-after: avoid;
}}
.chapter-head h2 {{
  margin: 0;
}}
.chapter-num {{
  font-family: "Times New Roman", "Georgia", serif;
  font-weight: 700;
  margin-right: 5pt;
  color: var(--ft-brand);
}}
.timecode {{
  display: inline-block;
  flex-shrink: 0;
  font-family: "Source Code Pro", Consolas, ui-monospace, monospace;
  font-size: 8.4pt;
  font-weight: 600;
  color: var(--ft-brand);
  letter-spacing: 0.02em;
}}
h2 {{
  margin: 0 0 9pt;
  font-family: "Noto Sans SC", "Source Sans Pro", "Microsoft YaHei", sans-serif;
  font-size: 13pt;
  line-height: 1.4;
  font-weight: 700;
  color: #09090b;
  break-after: avoid;
  page-break-after: avoid;
}}
h3 {{
  margin: 13pt 0 6pt;
  font-family: "Noto Sans SC", "Source Sans Pro", "Microsoft YaHei", sans-serif;
  font-size: 11pt;
  line-height: 1.45;
  font-weight: 700;
  color: #18181b;
  break-after: avoid;
  page-break-after: avoid;
}}
h4 {{
  margin: 10pt 0 4pt;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 10.2pt;
  font-weight: 700;
  color: #27272a;
  break-after: avoid;
}}
p {{
  margin: 0 0 10.5pt;
  text-indent: 0;
  text-align: justify;
  text-justify: inter-ideograph;
  line-break: strict;
  hanging-punctuation: allow-end;
  word-break: break-word;
  orphans: 3;
  widows: 3;
}}
.chapter-lead p {{
  color: #3f3f46;
  font-size: 10.4pt;
}}
strong {{
  color: #09090b;
  font-weight: 700;
}}
em {{
  font-style: italic;
}}
ul, ol {{
  margin: 0 0 11pt;
  padding-left: 1.6em;
}}
li {{
  margin-bottom: 4.5pt;
  text-align: justify;
  text-justify: inter-ideograph;
}}
blockquote {{
  margin: 11pt 0 12pt;
  padding: 2pt 0 2pt 13pt;
  border-left: 1.8pt solid #52525b;
  background: transparent;
  color: #3f3f46;
}}
blockquote p:last-child {{ margin-bottom: 0; }}
.thesis-quote {{
  margin: 6pt 0 12pt;
  padding: 4pt 0 4pt 13pt;
  border-left: 2.2pt solid var(--ft-brand-accent);
  font-size: 10.6pt;
  color: #18181b;
}}
.highlights-dl {{
  margin: 6pt 0 0;
}}
.highlight-row {{
  padding: 6pt 0;
  break-inside: avoid;
}}
.highlight-row + .highlight-row {{
  border-top: 0.4pt solid #e4e4e7;
}}
.highlight-row dt {{
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-weight: 700;
  font-size: 9.6pt;
  color: var(--ft-brand);
  margin-bottom: 3pt;
}}
.highlight-row dd {{
  margin: 0;
  font-size: 10.2pt;
  line-height: 1.72;
  color: #27272a;
}}
.highlight-row dd p:last-child {{
  margin-bottom: 0;
}}
.focus-note {{
  margin: 4pt 0 0;
  font-size: 9.6pt;
  color: #52525b;
}}
.focus-note strong {{
  color: var(--ft-brand);
}}
code {{
  font-family: "Source Code Pro", Consolas, ui-monospace, monospace;
  font-size: 9pt;
  background: #f4f4f5;
  padding: 0.5pt 3.5pt;
  border-radius: 2pt;
  color: #18181b;
}}
pre {{
  background: #fafafa;
  border: 0.5pt solid #d4d4d8;
  border-left: 2pt solid var(--ft-brand-accent);
  padding: 8pt 10pt;
  overflow-x: auto;
  font-size: 8.6pt;
  line-height: 1.55;
  break-inside: avoid;
}}
pre code {{ background: none; padding: 0; }}
figure.fig-group {{
  margin: 13pt 0 15pt;
  break-inside: avoid;
  page-break-inside: avoid;
}}
.fig-grid-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10pt;
}}
.fig-item img {{
  display: block;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 82mm;
  margin: 0 auto;
  border: 0.5pt solid #d4d4d8;
}}
.fig-grid-2 .fig-item img {{
  max-height: 56mm;
}}
figcaption, .fig-cap {{
  margin-top: 5pt;
  text-align: center;
  font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif;
  font-size: 8.6pt;
  line-height: 1.45;
  color: #3f3f46;
}}
figcaption strong, .fig-cap strong {{
  color: var(--ft-brand);
  margin-right: 6pt;
}}
.fig-tc {{
  font-family: "Source Code Pro", Consolas, ui-monospace, monospace;
  font-size: 8.2pt;
  color: #52525b;
}}
.references-list {{
  list-style: none;
  counter-reset: ref-idx;
  padding: 0;
  margin: 6pt 0 0;
  font-size: 9.2pt;
  line-height: 1.65;
  color: #27272a;
}}
.references-list li {{
  counter-increment: ref-idx;
  position: relative;
  padding-left: 2.2em;
  margin-bottom: 5pt;
  word-break: break-all;
}}
.references-list li::before {{
  content: "[" counter(ref-idx) "]";
  position: absolute;
  left: 0;
  font-family: "Source Code Pro", Consolas, ui-monospace, monospace;
  font-size: 8.5pt;
  font-weight: 600;
  color: var(--ft-brand);
}}
.references-list a {{
  color: #18181b;
  text-decoration: none;
  font-weight: 600;
}}
.ref-url {{
  display: block;
  font-family: "Source Code Pro", Consolas, ui-monospace, monospace;
  font-size: 8pt;
  color: var(--ft-brand);
}}
.transcript-list {{
  list-style: none;
  padding: 0;
  margin: 8pt 0 0;
  font-size: 9.4pt;
  line-height: 1.68;
}}
.transcript-list li {{
  display: flex;
  gap: 10pt;
  padding: 2.5pt 0;
  border-bottom: 0.3pt solid #f4f4f5;
  color: #27272a;
}}
.transcript-list .timecode {{
  flex: 0 0 42pt;
  margin: 0;
  color: var(--ft-brand);
}}
"""


def build_report_print_html(
    store: LibraryStore,
    report: dict,
    *,
    asset_dir: Path,
    include_transcript: bool = True,
) -> str:
    """Build self-contained academic working-paper HTML with copied local keyframe assets."""
    chapters_prepared, assets = _prepare_chapters_with_frames(store, report)
    assets_out = asset_dir / "assets"
    assets_out.mkdir(parents=True, exist_ok=True)
    for asset in assets:
        src: Path = asset["path"]
        dst = assets_out / asset["asset_name"]
        try:
            shutil.copyfile(src, dst)
        except OSError as exc:
            raise ExportError("asset_read", "无法复制报告配图，导出已停止。") from exc

    esc = html.escape
    facts = report.get("facts") if isinstance(report.get("facts"), dict) else {}
    en = _english_report(report)
    masthead_bits = [template_label(report.get("template"), en=en)]
    model_line = f"{report.get('provider_name') or ''} · {report.get('model') or ''}".strip(" ·")
    if model_line:
        masthead_bits.append(model_line)
    created_date = format_iso_date(report.get("created_at"))
    if created_date:
        masthead_bits.append(created_date.split(" ")[0])

    main_title, sub_title = _split_academic_title(str(report.get("title") or ""))
    secondary_wordmark = "" if en else '<span class="masthead-zh">帧迹</span>'
    parts: list[str] = [
        "<!doctype html>",
        '<html lang="en">' if en else '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{esc(report['title'])}</title>",
        f"<style>{_build_academic_pdf_css(main_title, en=en)}</style>",
        "</head>",
        "<body>",
        '<div class="paper-masthead">',
        '<div class="masthead-brand">'
        '<svg class="masthead-logo" viewBox="0 0 40 40" fill="none" aria-hidden="true">'
        '<path d="M7 6h26v8H15v7h14v8H15v5H7V6Z" fill="currentColor"/>'
        '<path d="M27 31h6v3h-6z" fill="currentColor"/>'
        "</svg>"
        '<div class="masthead-wordmark">'
        '<span class="masthead-en">FrameTrace</span>'
        f"{secondary_wordmark}</div></div>",
        f'<span>{esc("  |  ".join(masthead_bits))}</span>',
        "</div>",
        '<header class="paper-title-block">',
        f'<h1 class="paper-title">{_protect_title_phrases(main_title)}</h1>',
    ]
    if sub_title:
        parts.append(f'<p class="paper-subtitle">{_protect_title_phrases(sub_title)}</p>')

    if report.get("bookmark_title"):
        subject = esc(str(report["bookmark_title"]))
        subject = f"Original video: {subject}" if en else f"研究对象：《{subject}》"
        parts.append(f'<p class="paper-subject">{subject}</p>')

    byline_bits: list[str] = []
    if report.get("bookmark_author"):
        byline_bits.append(("Author / channel: " if en else "作者 / 频道：") + esc(str(report["bookmark_author"])))
    if report.get("bookmark_source"):
        byline_bits.append(("Platform: " if en else "平台：") + esc(str(report["bookmark_source"])))
    if facts.get("native_video_used"):
        byline_bits.append("Native audio and video analysis" if en else "原生音视频流分析")
    if facts.get("web_search_engine") or facts.get("web_sources"):
        byline_bits.append("Includes web research" if en else "含联网背景检索")
    source_url = safe_http_url(report.get("bookmark_url"))
    if byline_bits or source_url:
        byline_html = " · ".join(byline_bits)
        if source_url:
            link_html = f'<a href="{esc(source_url, quote=True)}">{esc(source_url)}</a>'
            byline_html = f"{byline_html}<br>{link_html}" if byline_html else link_html
        parts.append(f'<p class="paper-byline">{byline_html}</p>')
    parts.append("</header>")
    if any(asset.get("cover") for asset in assets):
        cover_alt = "Report cover" if en else "报告封面"
        parts.append(f'<figure><img src="assets/cover.jpg" alt="{cover_alt}"></figure>')

    abstract_text = str(report.get("abstract") or "").strip()
    tags = [str(t).strip() for t in (report.get("suggested_tags") or []) if str(t).strip()]
    if abstract_text or tags:
        parts.append('<section class="paper-abstract">')
        if abstract_text:
            parts.append(f'<div class="paper-abstract-label">{"Abstract" if en else "摘　要"}</div>')
            parts.append(f"<p>{esc(abstract_text)}</p>")
        if tags:
            tag_label = "Keywords: " if en else "关键词："
            tag_list = ("; " if en else "；").join(tags)
            parts.append(f'<div class="paper-keywords"><strong>{tag_label}</strong>{esc(tag_list)}</div>')
        parts.append("</section>")

    # Compact Booktabs three-line table for technical & production facts
    tech_items = _facts_summary_items(report, technical_only=True)
    if tech_items:
        parts.append('<div class="paper-table-block">')
        number, caption = ("Table 1", "Video details and analysis settings") if en else ("表 1", "片源技术事实与分析配置")
        parts.append(f'<div class="table-caption"><span class="table-caption-num">{number}</span>{caption}</div>')
        parts.append('<table class="booktabs"><tbody>')
        for idx in range(0, len(tech_items), 2):
            left_k, left_v = tech_items[idx]
            right = tech_items[idx + 1] if idx + 1 < len(tech_items) else None
            parts.append("<tr>")
            parts.append(f"<th>{esc(left_k)}</th><td>{esc(left_v)}</td>")
            if right:
                parts.append(f"<th>{esc(right[0])}</th><td>{esc(right[1])}</td>")
            else:
                parts.append("<th></th><td></td>")
            parts.append("</tr>")
        parts.append("</tbody></table></div>")

    if report.get("question") or report.get("prompt_focus"):
        parts.append('<section class="paper-section prose">')
        parts.append("<h2>Research question</h2>" if en else "<h2>研究问题</h2>")
        if report.get("question"):
            parts.append(_md_to_safe_html(report["question"]))
        if report.get("prompt_focus"):
            focus = "Analysis focus: " if en else "指定分析焦点："
            parts.append(f'<p class="focus-note"><strong>{focus}</strong>{esc(report["prompt_focus"])}</p>')
        parts.append("</section>")

    highlights = report.get("highlights")
    if isinstance(highlights, dict):
        parts.append('<section class="paper-section prose">')
        heading = highlights.get("heading") or ("Highlights" if en else "核心速览")
        parts.append(f"<h2>{esc(str(heading))}</h2>")
        if highlights.get("core_thesis"):
            parts.append(f'<blockquote class="thesis-quote">{_md_to_safe_html(str(highlights["core_thesis"]))}</blockquote>')
        hl_items = highlights.get("items") or []
        if hl_items:
            parts.append('<dl class="highlights-dl">')
            for entry in hl_items:
                if not isinstance(entry, dict):
                    continue
                parts.append('<div class="highlight-row">')
                parts.append(f"<dt>{esc(str(entry.get('label') or ''))}</dt>")
                parts.append(f"<dd>{_md_to_safe_html(str(entry.get('content') or ''))}</dd>")
                parts.append("</div>")
            parts.append("</dl>")
        parts.append("</section>")

    obs_label, method_label, take_label = _chapter_section_labels(report)

    def render_figure_group(frames: list[dict], ch_title: str) -> str:
        if not frames:
            return ""
        single = len(frames) == 1
        opening, closing = ("<figcaption>", "</figcaption>") if single else ('<div class="fig-cap">', "</div>")
        figure, sep, keyframe = ("Figure", " ", "Keyframe") if en else ("图", "", "关键帧")
        items_html = []
        for f in frames:
            label = f"{figure} {f['figure_no']}"
            tc = f" ({f['timecode']})" if en else f"（{f['timecode']}）"
            alt = esc(f"{ch_title} {label}{tc}")
            items_html.append(
                '<div class="fig-item">'
                f'<img src="{esc(f["asset_rel"])}" alt="{alt}">'
                f'{opening}<strong>{esc(label)}</strong>{sep}{keyframe} <span class="fig-tc">({esc(f["timecode"])})</span>{closing}'
                "</div>"
            )
        if single:
            return f'<figure class="fig-group">{items_html[0]}</figure>'
        return f'<figure class="fig-group"><div class="fig-grid-2">{"".join(items_html)}</div></figure>'

    for idx, item in enumerate(chapters_prepared, start=1):
        ch = item["chapter"]
        frames = item["frames"]
        tc_range = f"{format_timecode(ch.get('start_seconds'))} — {format_timecode(ch.get('end_seconds'))}"
        ch_num = ch.get("chapter_index") or idx
        ch_title_clean = re.sub(r"^\d+[\.、\s]+", "", str(ch["title"]).strip())
        parts.append('<section class="paper-chapter prose">')
        parts.append(
            '<div class="chapter-head">'
            f'<h2><span class="chapter-num">{esc(str(ch_num))}.</span>{esc(ch_title_clean)}</h2>'
            f'<span class="timecode">{esc(tc_range)}</span>'
            "</div>"
        )
        if ch.get("summary"):
            parts.append(f'<div class="chapter-lead">{_md_to_safe_html(ch["summary"])}</div>')
        body_text = (ch.get("body") or "").strip()
        if body_text:
            for seg in interleave_chapter_figures(body_text, frames):
                if seg["kind"] == "markdown":
                    parts.append(_md_to_safe_html(seg["text"]))
                else:
                    parts.append(render_figure_group(seg["frames"], ch["title"]))
        else:
            parts.append(render_figure_group(frames, ch["title"]))
            if ch.get("observation"):
                parts.append(f"<h3>{esc(obs_label)}</h3>{_md_to_safe_html(ch['observation'])}")
            if ch.get("method"):
                parts.append(f"<h3>{esc(method_label)}</h3>{_md_to_safe_html(ch['method'])}")
            if ch.get("takeaway"):
                parts.append(f"<h3>{esc(take_label)}</h3><blockquote>{_md_to_safe_html(ch['takeaway'])}</blockquote>")
        parts.append("</section>")

    web_sources = facts.get("web_sources") if isinstance(facts.get("web_sources"), list) else []
    valid_sources = [
        (str(src.get("title") or "").strip(), safe_url)
        for src in web_sources
        if isinstance(src, dict) and (safe_url := safe_http_url(src.get("url")))
    ]
    if valid_sources:
        parts.append('<section class="paper-chapter">')
        parts.append("<h2>References and web sources</h2>" if en else "<h2>参考文献与联网来源</h2>")
        parts.append('<ol class="references-list">')
        for title, url in valid_sources:
            parts.append(
                f'<li><a href="{esc(url, quote=True)}">{esc(title or url)}</a>'
                f'<span class="ref-url">{esc(url)}</span></li>'
            )
        parts.append("</ol></section>")

    if include_transcript:
        transcript = _resolve_report_transcript(store, report)
        if transcript and transcript.get("segments"):
            appendix = "Appendix · " if en else "附录　"
            parts.append('<section class="paper-chapter">')
            parts.append(f"<h2>{appendix}{esc(_transcript_heading(transcript, en))}</h2>")
            parts.append('<ol class="transcript-list">')
            for seg in transcript["segments"]:
                parts.append(
                    "<li>"
                    f'<span class="timecode">{esc(format_timecode(seg.get("start_seconds")))}</span>'
                    f"<span>{esc(str(seg.get('text') or '').strip())}</span>"
                    "</li>"
                )
            parts.append("</ol></section>")

    parts.append("</body></html>")
    return "\n".join(parts)


def _complete_print(data: bytes, title: str) -> bool:
    """Check Chromium's single-revision print output before recovering a failed process."""
    if len(data) < 512 or not data.startswith(b"%PDF-"):
        return False
    end = re.search(rb"startxref\s+([0-9]{1,15})\s+%%EOF\s*\Z", data[-128:])
    if not end:
        return False
    offset = int(end[1])
    # Chromium emits a classic xref table. A tail alone doesn't establish
    # completeness: check the declared rows against their object offsets.
    table = data[offset:]
    header = re.match(rb"xref\s+0\s+(\d{1,9})\s+", table)
    if not header or not re.search(rb"/Type\s*/Page\b", data):
        return False
    rows, trailer, info = table[header.end():].partition(b"trailer")
    entries = rows.splitlines()
    if not trailer or len(entries) != int(header[1]) or b"/Root " not in info or b"/Type /Catalog" not in data:
        return False
    for number, entry in enumerate(entries):
        if not re.fullmatch(rb"\d{10} \d{5} [nf] *", entry):
            return False
        if entry[17:18] == b"n":
            obj = b"%d %d obj" % (number, int(entry[11:16]))
            if not data.startswith(obj, int(entry[:10]), offset):
                return False
    # A browser error page can itself be a complete PDF. Compare the Skia title
    # with the document we generated, without logging either value.
    title = re.sub(r"[ \t\r\n\f]+", " ", title).strip(" ")
    if not title:
        return True
    literal = re.sub(rb"([\\()])", rb"\\\1", title.encode())
    wide = b"FEFF" + title.encode("utf-16-be").hex().upper().encode()
    return b"/Title (" + literal + b")" in data or b"/Title <" + wide + b">" in data


def _print_pdf(browsers: list[Path], html_file: Path, title: str, timeout: float) -> bytes:
    logger = logging.getLogger(__name__)
    deadline = time.monotonic() + timeout
    failures = []
    code = "pdf_timeout"
    for i, browser in enumerate(browsers):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        until = time.monotonic() + remaining / (len(browsers) - i)
        name = {"msedge": "Edge", "microsoft edge": "Edge", "chrome": "Chrome",
                "google chrome": "Chrome", "google-chrome": "Chrome", "chromium": "Chromium",
                "chromium-browser": "Chromium"}.get(browser.stem.lower(), "指定浏览器")
        work = html_file.parent / f"attempt-{i}"
        work.mkdir()
        pdf_file = work / "report.pdf"
        cmd = [
            str(browser), "--headless=new", "--disable-gpu", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
            "--disable-sync", "--no-pdf-header-footer", f"--user-data-dir={work / 'profile'}",
            f"--print-to-pdf={pdf_file}", html_file.as_uri(),
        ]
        rc = None
        valid = None
        try:
            proc = subprocess.run(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                timeout=max(0.01, until - time.monotonic()),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            rc = proc.returncode
            code, stage = "pdf_render_failed", "未生成文件"
            # Some launchers exit just before the final write or file unlock.
            grace = min(until, time.monotonic() + 0.8)
            while True:
                try:
                    data = pdf_file.read_bytes()
                    if _complete_print(data, title):
                        valid = data
                        stage = "校验通过"
                        break
                    stage = "文件校验失败"
                except FileNotFoundError:
                    pass
                except OSError:
                    stage = "读取失败"
                delay = grace - time.monotonic()
                if delay <= 0:
                    break
                time.sleep(min(0.1, delay))
        except subprocess.TimeoutExpired:
            code, stage = "pdf_timeout", "渲染超时"
        except OSError as exc:
            code, stage = "pdf_exec_failed", f"启动失败（系统码 {exc.errno}）"
        reason = f"{name} {stage}，退出码 {rc if rc is not None else '无'}，{'有' if pdf_file.is_file() else '无'}产物"
        level = logging.WARNING if valid is None or rc else logging.INFO
        logger.log(level, "PDF 尝试 %d/%d · %s", i + 1, len(browsers), reason)
        if valid is not None:
            logger.info("PDF 最终成功 · %s · %d 字节", name, len(valid))
            return valid
        failures.append(reason)
    logger.warning("PDF 最终失败 · %s · 共尝试 %d 次", code, len(failures))
    detail = "。".join(failures) or "生成超时"
    raise ExportError(code, f"PDF 导出失败。{detail}。请使用浏览器打印。")


def export_pdf_file(store: LibraryStore, report_id: int, *, include_transcript: bool = True, timeout: float = 45.0) -> dict:
    report = store.get_report(report_id)
    if report is None:
        raise ExportError("not_found", "此分析报告不存在或已删除。")
    if _markdown_lib is None:
        raise ExportError("pdf_markdown_missing", "本机缺少 Python markdown 库，无法服务端生成 PDF；请改用浏览器打印。")
    browsers = list(_chromium_browsers())
    if not browsers:
        reason = ("指定的 PDF 浏览器不可用" if os.environ.get("FRAMETRACE_PDF_BROWSER", "").strip()
                  else "未检测到本机 Microsoft Edge 或 Google Chrome")
        logging.getLogger(__name__).warning("PDF 最终失败 · pdf_browser_missing")
        raise ExportError("pdf_browser_missing", f"{reason}，请改用浏览器打印。")

    try:
        with tempfile.TemporaryDirectory(prefix="frametrace-pdf-", ignore_cleanup_errors=True) as tmp:
            html_file = Path(tmp) / "report.html"
            html_doc = build_report_print_html(
                store, report, asset_dir=html_file.parent, include_transcript=include_transcript,
            )
            html_file.write_text(html_doc, encoding="utf-8")
            pdf_bytes = _print_pdf(browsers, html_file, report["title"], timeout)
    except OSError as exc:
        logging.getLogger(__name__).warning("PDF 最终失败 · 临时文件操作 · 系统码 %s", exc.errno)
        raise ExportError("pdf_render_failed", f"PDF 临时文件操作失败（系统码 {exc.errno}），请使用浏览器打印。") from None

    stem = safe_export_stem(report)
    filename = f"{stem}.pdf"
    return {
        "bytes": pdf_bytes,
        "mime": "application/pdf",
        "filename": filename,
        "ascii_filename": f"frametrace-report-r{report['id']}.pdf",
    }
