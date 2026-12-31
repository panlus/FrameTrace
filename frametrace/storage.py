"""SQLite persistence. Each operation owns a connection for HTTP thread safety."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from .download_files import MEDIA, TEMP, checked_path, media_file, recycle_media, safe_basename
from .sources import SOURCES, SourceError, parse_video_url, safe_thumbnail

FOLDER_COLORS = ("cyan", "blue", "purple", "pink", "amber", "green")
FOLDER_ICONS = ("folder", "bookmark", "star", "film", "book", "lightbulb", "image", "layers")
_UNSET = object()


def _folder_attribute(value: object, allowed: tuple[str, ...], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"收藏夹{field}无效，请使用提供的选项。")
    return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value: object, maximum: int, field: str) -> str:
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise ValueError(f"{field}必须是文本，且不超过 {maximum} 个字符。")
    return value.strip()


def _tags(value: object) -> list[str]:
    if not isinstance(value, list) or len(value) > 30:
        raise ValueError("标签必须是列表，最多 30 个。")
    tags = {}
    for item in value:
        tag = _text(item, 50, "标签")
        if tag:
            tags.setdefault(tag.casefold(), tag)
    return list(tags.values())


def _plain_markdown_text(text: object) -> str:
    if not isinstance(text, str) or not text:
        return ""
    cleaned = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"```[a-zA-Z0-9_+-]*\n?", " ", cleaned)
    cleaned = cleaned.replace("```", " ")
    cleaned = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|>\s*|[-*_]{3,}\s*$)", "", cleaned)
    cleaned = re.sub(r"[*_~`]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _extract_highlights_text(facts_obj: object) -> str:
    if not isinstance(facts_obj, dict):
        return ""
    hl = facts_obj.get("highlights")
    if not isinstance(hl, dict):
        return ""
    parts: list[str] = []
    for key in ("heading", "core_thesis"):
        val = _plain_markdown_text(hl.get(key))
        if val:
            parts.append(val)
    items = hl.get("items")
    if isinstance(items, list):
        for entry in items:
            if not isinstance(entry, dict):
                continue
            label = _plain_markdown_text(entry.get("label"))
            content = _plain_markdown_text(entry.get("content"))
            if label and content:
                parts.append(f"{label}: {content}")
            elif label or content:
                parts.append(label or content)
    return "\n".join(parts)


def _strip_model_prefix(model: object) -> str:
    if not isinstance(model, str):
        return ""
    return model[7:] if model.lower().startswith("models/") else model


def _build_snippet_parts(text: str, terms: list[str], *, max_len: int = 160) -> tuple[str, list[dict]]:
    compact = re.sub(r"\s+", " ", (text or "").strip())
    if not compact:
        return "", []
    clean_terms = [t for t in terms if t]
    if not clean_terms:
        clipped = compact[:max_len] + ("…" if len(compact) > max_len else "")
        return clipped, [{"text": clipped, "hit": False}]
    pattern = re.compile("|".join(re.escape(t) for t in sorted(clean_terms, key=len, reverse=True)), re.IGNORECASE)
    first = pattern.search(compact)
    if first is None:
        clipped = compact[:max_len] + ("…" if len(compact) > max_len else "")
        return clipped, [{"text": clipped, "hit": False}]
    start = max(0, first.start() - max_len // 3)
    end = min(len(compact), start + max_len)
    if end - start < max_len and start > 0:
        start = max(0, end - max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(compact) else ""
    window = compact[start:end]
    parts: list[dict] = []
    if prefix:
        parts.append({"text": prefix, "hit": False})
    pos = 0
    for match in pattern.finditer(window):
        if match.start() > pos:
            parts.append({"text": window[pos:match.start()], "hit": False})
        parts.append({"text": match.group(0), "hit": True})
        pos = match.end()
    if pos < len(window):
        parts.append({"text": window[pos:], "hit": False})
    if suffix:
        parts.append({"text": suffix, "hit": False})
    return prefix + window + suffix, parts


def compute_media_sha256(path: Path) -> str:
    """Explicit download, relink and analysis checks always verify the bytes."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class LibraryOrderConflict(ValueError):
    """The client ordered a stale snapshot of a collection."""


class LibraryStore:
    SCHEMA_VERSION = 12

    def __init__(self, db_path: str | Path, download_directory: str | Path | None = None,
                 analysis_directory: str | Path | None = None):
        self.db_path = Path(db_path)
        self.download_directory = checked_path(Path(download_directory or self.db_path.parent / "downloads"))
        self.analysis_directory = checked_path(Path(analysis_directory or self.db_path.parent / "analysis"))
        # One verdict per persisted URL, including negative results. Polling only
        # revalidates a changed file identity or a changed expected fingerprint.
        self._media_checks: dict[str, tuple[tuple, str]] = {}
        self._media_lock = threading.Lock()
        self._pin_lock = threading.Lock()
        self._pinned_runs: dict[tuple[int, str], int] = {}
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > self.SCHEMA_VERSION:
                raise ValueError("资料库由更新版本创建，请使用对应版本；未修改数据库结构。")
            db.execute("PRAGMA journal_mode=WAL")
            # executescript commits implicitly; use individual statements inside one
            # write transaction so a failed upgrade never leaves a partial version.
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > self.SCHEMA_VERSION:
                raise ValueError("资料库版本高于当前程序支持的版本。")
            if version < 1:
                db.execute("""CREATE TABLE IF NOT EXISTS bookmarks (
                    id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL, title TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
                    thumbnail_url TEXT, duration REAL, verified INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS bookmarks_source ON bookmarks(source)")
                db.execute("""CREATE TABLE IF NOT EXISTS segments (
                    id INTEGER PRIMARY KEY, bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    start_seconds REAL NOT NULL CHECK(start_seconds >= 0), end_seconds REAL,
                    text TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
                    CHECK(end_seconds IS NULL OR end_seconds >= start_seconds)
                )""")
                db.execute("PRAGMA user_version=1")
            if version < 2:
                db.execute("""CREATE TABLE IF NOT EXISTS folders (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                )""")
                columns = {row["name"] for row in db.execute("PRAGMA table_info(bookmarks)")}
                if "folder_id" not in columns:
                    db.execute("ALTER TABLE bookmarks ADD COLUMN folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL")
                db.execute("CREATE INDEX IF NOT EXISTS bookmarks_folder ON bookmarks(folder_id)")
                db.execute("""CREATE TABLE IF NOT EXISTS download_records (
                    url TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE,
                    files TEXT NOT NULL, completed_at TEXT NOT NULL
                )""")
                db.execute("PRAGMA user_version=2")
            if version < 3:
                # Additive defaults preserve every existing folder and bookmark.
                # Both columns and the version are committed in this transaction.
                db.execute("""ALTER TABLE folders ADD COLUMN color TEXT NOT NULL DEFAULT 'blue'
                    CHECK(color IN ('cyan','blue','purple','pink','amber','green'))""")
                db.execute("""ALTER TABLE folders ADD COLUMN icon TEXT NOT NULL DEFAULT 'folder'
                    CHECK(icon IN ('folder','bookmark','star','film','book','lightbulb','image','layers'))""")
                db.execute("PRAGMA user_version=3")
            if version < 4:
                # Keep vocabulary independent of bookmark membership and folders.
                # Seeding reads existing tags without rewriting any bookmark row.
                db.execute("""CREATE TABLE tag_catalog (
                    tag_key TEXT PRIMARY KEY NOT NULL,
                    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 50)
                )""")
                for row in db.execute("SELECT tags FROM bookmarks ORDER BY id"):
                    self._register_tags(db, _tags(json.loads(row["tags"])))
                db.execute("PRAGMA user_version=4")
            if version < 5:
                # Metadata is additive; never rewrite user content or edit timestamps.
                db.execute("ALTER TABLE bookmarks ADD COLUMN published_at TEXT")
                db.execute("ALTER TABLE bookmarks ADD COLUMN description_snippet TEXT")
                db.execute("ALTER TABLE bookmarks ADD COLUMN metadata_resolved_at TEXT")
                db.execute("PRAGMA user_version=5")
            if version < 6:
                # M2 visual preprocessing tables are additive; keep segments untouched for M3 transcript/notes.
                db.execute("""CREATE TABLE IF NOT EXISTS media_analyses (
                    id INTEGER PRIMARY KEY,
                    bookmark_id INTEGER NOT NULL UNIQUE REFERENCES bookmarks(id) ON DELETE CASCADE,
                    download_task_id TEXT,
                    media_relpath TEXT NOT NULL,
                    media_sha256 TEXT NOT NULL,
                    duration_seconds REAL NOT NULL CHECK(duration_seconds > 0),
                    width INTEGER NOT NULL CHECK(width > 0),
                    height INTEGER NOT NULL CHECK(height > 0),
                    fps REAL CHECK(fps IS NULL OR fps > 0),
                    video_codec TEXT NOT NULL DEFAULT '',
                    audio_codec TEXT NOT NULL DEFAULT '',
                    has_audio INTEGER NOT NULL DEFAULT 0 CHECK(has_audio IN (0, 1)),
                    detector TEXT NOT NULL,
                    detector_config TEXT NOT NULL DEFAULT '{}',
                    run_id TEXT NOT NULL,
                    shot_count INTEGER NOT NULL CHECK(shot_count >= 1),
                    frame_count INTEGER NOT NULL CHECK(frame_count >= 1),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )""")
                db.execute("""CREATE TABLE IF NOT EXISTS shots (
                    id INTEGER PRIMARY KEY,
                    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    shot_index INTEGER NOT NULL CHECK(shot_index >= 1),
                    start_seconds REAL NOT NULL CHECK(start_seconds >= 0),
                    end_seconds REAL NOT NULL CHECK(end_seconds >= start_seconds),
                    start_frame INTEGER CHECK(start_frame IS NULL OR start_frame >= 0),
                    end_frame INTEGER CHECK(end_frame IS NULL OR (start_frame IS NOT NULL AND end_frame >= start_frame)),
                    UNIQUE(bookmark_id, shot_index)
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS shots_bookmark ON shots(bookmark_id, shot_index)")
                db.execute("""CREATE TABLE IF NOT EXISTS keyframes (
                    id INTEGER PRIMARY KEY,
                    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    shot_id INTEGER NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
                    frame_index INTEGER NOT NULL CHECK(frame_index >= 1),
                    timestamp_seconds REAL NOT NULL CHECK(timestamp_seconds >= 0),
                    relpath TEXT NOT NULL,
                    width INTEGER NOT NULL CHECK(width > 0),
                    height INTEGER NOT NULL CHECK(height > 0),
                    bytes INTEGER NOT NULL CHECK(bytes > 0),
                    UNIQUE(shot_id, frame_index)
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS keyframes_bookmark ON keyframes(bookmark_id, timestamp_seconds, id)")
                db.execute("CREATE INDEX IF NOT EXISTS keyframes_shot ON keyframes(shot_id, frame_index)")
                db.execute("PRAGMA user_version=6")
            if version < 7:
                # M3 speech/lyrics transcription metadata; keeps existing 6-column segments table untouched.
                db.execute("""CREATE TABLE IF NOT EXISTS media_transcripts (
                    id INTEGER PRIMARY KEY,
                    bookmark_id INTEGER NOT NULL UNIQUE REFERENCES bookmarks(id) ON DELETE CASCADE,
                    download_task_id TEXT,
                    media_relpath TEXT NOT NULL,
                    media_sha256 TEXT NOT NULL,
                    duration_seconds REAL NOT NULL CHECK(duration_seconds > 0),
                    has_audio INTEGER NOT NULL DEFAULT 0 CHECK(has_audio IN (0, 1)),
                    status TEXT NOT NULL CHECK(status IN ('completed', 'skipped_no_audio', 'skipped_no_speech')),
                    language TEXT NOT NULL DEFAULT '',
                    language_probability REAL CHECK(language_probability IS NULL OR (language_probability >= 0 AND language_probability <= 1)),
                    engine TEXT NOT NULL,
                    model TEXT NOT NULL,
                    mode TEXT NOT NULL CHECK(mode IN ('speech', 'music', 'vocal_sep')),
                    device TEXT NOT NULL DEFAULT '',
                    compute_type TEXT NOT NULL DEFAULT '',
                    config_json TEXT NOT NULL DEFAULT '{}',
                    segment_count INTEGER NOT NULL CHECK(segment_count >= 0),
                    full_text TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS segments_bookmark ON segments(bookmark_id, start_seconds, id)")
                db.execute("PRAGMA user_version=7")
            if version < 8:
                # M4 multi-model 1:N analysis reports and reusable visual observation cache.
                db.execute("""CREATE TABLE IF NOT EXISTS vision_observations (
                    id INTEGER PRIMARY KEY,
                    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    preprocess_run_id TEXT NOT NULL,
                    vision_provider_name TEXT NOT NULL,
                    vision_model TEXT NOT NULL,
                    frame_ids_json TEXT NOT NULL DEFAULT '[]',
                    observations_json TEXT NOT NULL DEFAULT '[]',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    UNIQUE(bookmark_id, preprocess_run_id, vision_model)
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS vision_observations_bookmark ON vision_observations(bookmark_id, created_at DESC)")
                db.execute("""CREATE TABLE IF NOT EXISTS analysis_reports (
                    id INTEGER PRIMARY KEY,
                    bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
                    preprocess_run_id TEXT,
                    media_sha256 TEXT NOT NULL DEFAULT '',
                    provider_id TEXT NOT NULL DEFAULT '',
                    provider_name TEXT NOT NULL,
                    model TEXT NOT NULL,
                    vision_provider_name TEXT NOT NULL DEFAULT '',
                    vision_model TEXT NOT NULL DEFAULT '',
                    pipeline_mode TEXT NOT NULL CHECK(pipeline_mode IN ('single_vlm', 'two_stage', 'text_only')),
                    prompt_focus TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    abstract TEXT NOT NULL DEFAULT '',
                    question TEXT NOT NULL DEFAULT '',
                    suggested_tags_json TEXT NOT NULL DEFAULT '[]',
                    facts_json TEXT NOT NULL DEFAULT '{}',
                    chapters_json TEXT NOT NULL DEFAULT '[]',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS analysis_reports_bookmark ON analysis_reports(bookmark_id, created_at DESC, id DESC)")
                db.execute("CREATE INDEX IF NOT EXISTS analysis_reports_created ON analysis_reports(created_at DESC, id DESC)")
                db.execute("PRAGMA user_version=8")
            if version < 9:
                # M6 unified full-text search index across bookmarks, report metadata/chapters, and transcript segments.
                self._create_search_schema(db)
                self._backfill_search_docs(db)
                db.execute("PRAGMA user_version=9")
            if version < 10:
                # v1.1 external relink directory bindings while preserving 4-column download_records compatibility.
                db.execute("""CREATE TABLE IF NOT EXISTS download_links (
                    url TEXT PRIMARY KEY,
                    base_dir TEXT NOT NULL,
                    media_sha256 TEXT NOT NULL DEFAULT ''
                )""")
                db.execute("PRAGMA user_version=10")
            if version < 11:
                # Reports keep their original parent and file paths after removal.
                db.execute("""CREATE TABLE IF NOT EXISTS removed_bookmarks (
                    bookmark_id INTEGER PRIMARY KEY REFERENCES bookmarks(id) ON DELETE CASCADE
                )""")
                db.execute("""CREATE VIEW IF NOT EXISTS active_bookmarks AS
                    SELECT * FROM bookmarks WHERE id NOT IN (SELECT bookmark_id FROM removed_bookmarks)""")
                db.execute("PRAGMA user_version=11")
            dl_link_cols = {r["name"] for r in db.execute("PRAGMA table_info(download_links)")}
            if dl_link_cols and "media_sha256" not in dl_link_cols:
                db.execute("ALTER TABLE download_links ADD COLUMN media_sha256 TEXT NOT NULL DEFAULT ''")
            needs_ids = "snapshot_segment_id" not in {r["name"] for r in db.execute("PRAGMA table_info(search_docs)")}
            if needs_ids:
                db.execute("ALTER TABLE search_docs ADD COLUMN snapshot_segment_id INTEGER")
            if version < 12 or needs_ids:
                db.execute("""CREATE TABLE IF NOT EXISTS pending_frames (
                    relpath TEXT PRIMARY KEY, bookmark_id INTEGER NOT NULL)""")
                db.execute("""CREATE INDEX IF NOT EXISTS search_transcript_time
                    ON search_docs(bookmark_id,start_seconds) WHERE doc_type='transcript_segment'""")
                for bid, in db.execute("SELECT DISTINCT bookmark_id FROM analysis_reports").fetchall():
                    self._freeze_legacy_reports(db, bid, upgrade=True)
                db.execute("PRAGMA user_version=12")
            self._ensure_library_order(db)
            self._ensure_fts(db)

    @staticmethod
    def _ensure_library_order(db):
        # Additive to schema 12. Membership changes from another running instance
        # must also update both orders, including SET NULL when removing a folder.
        db.execute("""CREATE TABLE IF NOT EXISTS library_positions (
            bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
            scope TEXT NOT NULL, position INTEGER NOT NULL,
            PRIMARY KEY(bookmark_id, scope)) WITHOUT ROWID""")
        db.execute("CREATE INDEX IF NOT EXISTS library_scope ON library_positions(scope, position)")
        db.execute("""CREATE TABLE IF NOT EXISTS library_undo (
            scope TEXT PRIMARY KEY, ids TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS library_revisions (
            scope TEXT PRIMARY KEY, revision INTEGER NOT NULL CHECK(revision >= 0))""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS library_drop_folder AFTER DELETE ON folders BEGIN
            DELETE FROM library_revisions WHERE scope=CAST(old.id AS TEXT);
            DELETE FROM library_undo WHERE scope=CAST(old.id AS TEXT);
        END""")
        for event, row in (("INSERT", "new"), ("DELETE", "old")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS library_undo_{event} AFTER {event} ON library_positions BEGIN
                DELETE FROM library_undo WHERE scope={row}.scope;
            END""")

        # The same membership drives startup repair and reads. Only missing slots
        # use Newest first, after all surviving manual positions in each scope.
        db.execute("""CREATE VIEW IF NOT EXISTS library_members AS
            SELECT id AS bookmark_id, 'all' AS scope, created_at FROM active_bookmarks
            UNION ALL
            SELECT b.id, COALESCE(CAST(f.id AS TEXT), 'unclassified'), b.created_at
            FROM active_bookmarks b LEFT JOIN folders f ON f.id=b.folder_id""")
        db.execute("""DELETE FROM library_positions AS p WHERE NOT EXISTS (
            SELECT 1 FROM library_members m WHERE m.bookmark_id=p.bookmark_id AND m.scope=p.scope)""")
        db.execute("""INSERT INTO library_positions
            SELECT m.bookmark_id, m.scope,
                COALESCE((SELECT MAX(position) FROM library_positions WHERE scope=m.scope), 0)
                + ROW_NUMBER() OVER (PARTITION BY m.scope ORDER BY julianday(m.created_at) DESC, m.bookmark_id DESC)
            FROM library_members m LEFT JOIN library_positions p USING(bookmark_id, scope)
            WHERE p.bookmark_id IS NULL""")
        for table in ("library_undo", "library_revisions"):
            db.execute(f"""DELETE FROM {table} WHERE scope NOT IN ('all', 'unclassified')
                AND scope NOT IN (SELECT CAST(id AS TEXT) FROM folders)""")

        db.execute("""CREATE TRIGGER IF NOT EXISTS library_hide AFTER INSERT ON removed_bookmarks BEGIN
            DELETE FROM library_positions WHERE bookmark_id=new.bookmark_id;
        END""")
        # Only insert active cards. Purging the last report of a hidden bookmark
        # also deletes its removed_bookmarks row via CASCADE, without restoring it.
        add_folder = """
            INSERT INTO library_positions
            SELECT b.id, COALESCE(CAST(b.folder_id AS TEXT), 'unclassified'),
                (SELECT COALESCE(MIN(position), 0) - 1 FROM library_positions
                 WHERE scope=COALESCE(CAST(b.folder_id AS TEXT), 'unclassified'))
            FROM active_bookmarks AS b WHERE b.id={bid};"""
        for name, event, bid in (("add", "INSERT ON bookmarks", "new.id"),
                                 ("restore", "DELETE ON removed_bookmarks", "old.bookmark_id")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS library_{name} AFTER {event} BEGIN
                INSERT INTO library_positions
                SELECT id, 'all', (SELECT COALESCE(MIN(position), 0) - 1 FROM library_positions WHERE scope='all')
                FROM active_bookmarks WHERE id={bid};
                {add_folder.format(bid=bid)}
            END""")
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS library_move AFTER UPDATE OF folder_id ON bookmarks
            WHEN old.folder_id IS NOT new.folder_id BEGIN
                DELETE FROM library_positions WHERE bookmark_id=new.id AND scope!='all';
                {add_folder.format(bid="new.id")}
            END""")

    def set_download_directory(self, download_directory: str | Path, *, startup: bool = False) -> Path:
        target = checked_path(Path(download_directory))
        if not startup and target != self.download_directory:
            self.prepare_directory_change()
        self.download_directory = target
        return target

    def prepare_directory_change(self) -> None:
        # v1.1.1 default-root downloads had NO link row. Never learn their
        # identity from a candidate in the destination directory.
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT r.*, b.id AS bookmark_id FROM download_records r
                LEFT JOIN bookmarks b ON b.url=r.url
                LEFT JOIN download_links l ON l.url=r.url WHERE l.url IS NULL""").fetchall()
            for row in rows:
                digest = self._legacy_digest(db, row)
                # An empty link with no base is an explicitly unresolved record.
                db.execute("INSERT INTO download_links(url,base_dir,media_sha256) VALUES(?,?,?)",
                           (row["url"], "", digest))

    def _legacy_digest(self, db, row) -> str:
        try:
            files = json.loads(row["files"])
            if not self._valid_relative_media_names(row["task_id"], files):
                return ""
            args = (row["bookmark_id"], row["task_id"], files[0])
            hashes = {r[0] for r in db.execute("""
                SELECT media_sha256 FROM media_analyses WHERE bookmark_id=? AND download_task_id=? AND media_relpath=?
                UNION SELECT media_sha256 FROM media_transcripts WHERE bookmark_id=? AND download_task_id=? AND media_relpath=?
                """, args + args) if r[0]}
            if hashes:
                return hashes.pop() if len(hashes) == 1 else ""
            base = self._resolve_base_directory(row["base_dir"] if "base_dir" in row.keys() else "")
            if base and self._verified_files(row["task_id"], files, base):
                return compute_media_sha256(base / files[0])
        except (OSError, TypeError, ValueError):
            pass
        return ""

    @staticmethod
    def _register_tags(db, tags):
        db.executemany("INSERT OR IGNORE INTO tag_catalog(tag_key,name) VALUES(?,?)",
                       [(tag.casefold(), tag) for tag in tags])

    def _create_search_schema(self, db):
        db.execute("""CREATE TABLE IF NOT EXISTS search_docs (
            id INTEGER PRIMARY KEY,
            doc_type TEXT NOT NULL CHECK(doc_type IN ('bookmark', 'report_meta', 'report_chapter', 'transcript_segment')),
            bookmark_id INTEGER NOT NULL REFERENCES bookmarks(id) ON DELETE CASCADE,
            report_id INTEGER REFERENCES analysis_reports(id) ON DELETE CASCADE,
            chapter_id TEXT NOT NULL DEFAULT '',
            chapter_index INTEGER,
            segment_id INTEGER REFERENCES segments(id) ON DELETE CASCADE,
            snapshot_segment_id INTEGER,
            start_seconds REAL,
            end_seconds REAL,
            title TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            extra TEXT NOT NULL DEFAULT ''
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS search_docs_bookmark ON search_docs(bookmark_id, doc_type)")
        db.execute("CREATE INDEX IF NOT EXISTS search_docs_report ON search_docs(report_id, doc_type)")
        db.execute("CREATE INDEX IF NOT EXISTS search_docs_segment ON search_docs(segment_id)")
        db.execute("CREATE INDEX IF NOT EXISTS search_docs_type ON search_docs(doc_type, bookmark_id)")
        # Keep bookmark and transcript segment search documents synchronized via triggers.
        db.execute("""CREATE TRIGGER IF NOT EXISTS bookmarks_search_ai AFTER INSERT ON bookmarks BEGIN
            INSERT INTO search_docs(doc_type, bookmark_id, title, body, extra)
            VALUES(
                'bookmark',
                new.id,
                new.title,
                trim(COALESCE(new.author, '') || char(10) || COALESCE(new.tags, '') || char(10) || COALESCE(new.description_snippet, '') || char(10) || COALESCE(new.notes, '')),
                trim(COALESCE(new.source, '') || ' ' || COALESCE(new.url, ''))
            );
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS bookmarks_search_au AFTER UPDATE ON bookmarks BEGIN
            DELETE FROM search_docs WHERE doc_type = 'bookmark' AND bookmark_id = old.id;
            INSERT INTO search_docs(doc_type, bookmark_id, title, body, extra)
            VALUES(
                'bookmark',
                new.id,
                new.title,
                trim(COALESCE(new.author, '') || char(10) || COALESCE(new.tags, '') || char(10) || COALESCE(new.description_snippet, '') || char(10) || COALESCE(new.notes, '')),
                trim(COALESCE(new.source, '') || ' ' || COALESCE(new.url, ''))
            );
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS bookmarks_search_ad AFTER DELETE ON bookmarks BEGIN
            DELETE FROM search_docs WHERE bookmark_id = old.id;
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS segments_search_ai AFTER INSERT ON segments BEGIN
            INSERT INTO search_docs(doc_type, bookmark_id, segment_id, start_seconds, end_seconds, title, body, extra)
            VALUES(
                'transcript_segment',
                new.bookmark_id,
                new.id,
                new.start_seconds,
                new.end_seconds,
                '',
                trim(COALESCE(new.text, '') || CASE WHEN COALESCE(new.notes, '') != '' THEN char(10) || new.notes ELSE '' END),
                ''
            );
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS segments_search_au AFTER UPDATE ON segments BEGIN
            DELETE FROM search_docs WHERE doc_type = 'transcript_segment' AND segment_id = old.id;
            INSERT INTO search_docs(doc_type, bookmark_id, segment_id, start_seconds, end_seconds, title, body, extra)
            VALUES(
                'transcript_segment',
                new.bookmark_id,
                new.id,
                new.start_seconds,
                new.end_seconds,
                '',
                trim(COALESCE(new.text, '') || CASE WHEN COALESCE(new.notes, '') != '' THEN char(10) || new.notes ELSE '' END),
                ''
            );
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS segments_search_ad AFTER DELETE ON segments BEGIN
            DELETE FROM search_docs WHERE doc_type = 'transcript_segment' AND segment_id = old.id;
        END""")

    def _index_report_row(self, db, row: sqlite3.Row) -> None:
        report_id = row["id"]
        bookmark_id = row["bookmark_id"]
        db.execute("DELETE FROM search_docs WHERE report_id = ?", (report_id,))
        try:
            facts_obj = json.loads(row["facts_json"]) if row["facts_json"] else {}
        except (ValueError, TypeError):
            facts_obj = {}
        try:
            suggested_tags = json.loads(row["suggested_tags_json"]) if row["suggested_tags_json"] else []
        except (ValueError, TypeError):
            suggested_tags = []
        # Report transcripts survive replacement/deletion of the live segments.
        # Their timecodes belong to this version, never a foreign key to a reused segment ID.
        snapshot = facts_obj.get("transcript_snapshot") or {}
        db.executemany("""INSERT INTO search_docs(doc_type, bookmark_id, report_id, snapshot_segment_id, start_seconds, end_seconds, body)
            VALUES('transcript_segment',?,?,?,?,?,?)""", (
            (bookmark_id, report_id, seg.get("id"), seg["start_seconds"], seg["end_seconds"], seg["text"])
            for seg in snapshot.get("segments", [])
        ))
        highlights_text = _extract_highlights_text(facts_obj)
        meta_body = "\n".join(
            part for part in (
                _plain_markdown_text(row["abstract"]),
                _plain_markdown_text(row["question"]),
                _plain_markdown_text(row["prompt_focus"]),
                highlights_text,
            )
            if part
        )
        meta_extra = " ".join(
            part for part in (
                *(facts_obj.get("source_snapshot") or {}).values(),
                row["category"] or "",
                _strip_model_prefix(row["model"]),
                row["provider_name"] or "",
                " ".join(str(t) for t in suggested_tags if isinstance(t, str)),
            )
            if part
        )
        db.execute(
            """INSERT INTO search_docs(doc_type, bookmark_id, report_id, title, body, extra)
               VALUES('report_meta', ?, ?, ?, ?, ?)""",
            (bookmark_id, report_id, row["title"] or "", meta_body, meta_extra),
        )
        try:
            chapters = json.loads(row["chapters_json"]) if row["chapters_json"] else []
        except (ValueError, TypeError):
            chapters = []
        if not isinstance(chapters, list):
            return
        chapter_rows = []
        for idx, ch in enumerate(chapters, start=1):
            if not isinstance(ch, dict):
                continue
            ch_id = str(ch.get("id") or f"ch-{idx}")
            ch_index = ch.get("chapter_index") if isinstance(ch.get("chapter_index"), int) else idx
            start_s = ch.get("start_seconds")
            end_s = ch.get("end_seconds")
            ch_title = _plain_markdown_text(ch.get("title") or "")
            ch_body = "\n".join(
                part for part in (
                    _plain_markdown_text(ch.get("summary")),
                    _plain_markdown_text(ch.get("body")),
                    _plain_markdown_text(ch.get("observation")),
                    _plain_markdown_text(ch.get("method")),
                    _plain_markdown_text(ch.get("takeaway")),
                )
                if part
            )
            chapter_rows.append((
                bookmark_id,
                report_id,
                ch_id,
                ch_index,
                float(start_s) if isinstance(start_s, (int, float)) else 0.0,
                float(end_s) if isinstance(end_s, (int, float)) else None,
                ch_title,
                ch_body,
                row["title"] or "",
            ))
        if chapter_rows:
            db.executemany(
                """INSERT INTO search_docs(
                    doc_type, bookmark_id, report_id, chapter_id, chapter_index,
                    start_seconds, end_seconds, title, body, extra
                ) VALUES('report_chapter', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                chapter_rows,
            )

    def _backfill_search_docs(self, db) -> None:
        db.execute("DELETE FROM search_docs")
        db.execute("""INSERT INTO search_docs(doc_type, bookmark_id, title, body, extra)
            SELECT
                'bookmark',
                id,
                title,
                trim(COALESCE(author, '') || char(10) || COALESCE(tags, '') || char(10) || COALESCE(description_snippet, '') || char(10) || COALESCE(notes, '')),
                trim(COALESCE(source, '') || ' ' || COALESCE(url, ''))
            FROM bookmarks ORDER BY id""")
        db.execute("""INSERT INTO search_docs(doc_type, bookmark_id, segment_id, start_seconds, end_seconds, title, body, extra)
            SELECT
                'transcript_segment',
                bookmark_id,
                id,
                start_seconds,
                end_seconds,
                '',
                trim(COALESCE(text, '') || CASE WHEN COALESCE(notes, '') != '' THEN char(10) || notes ELSE '' END),
                ''
            FROM segments ORDER BY id""")
        for row in db.execute("SELECT * FROM analysis_reports ORDER BY id"):
            self._index_report_row(db, row)

    def rebuild_search_index(self) -> dict:
        """Idempotently rebuild search_docs and its FTS5 virtual index."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._backfill_search_docs(db)
            if self.fts5 and db.execute("SELECT 1 FROM sqlite_master WHERE name='search_docs_fts'").fetchone():
                db.execute("INSERT INTO search_docs_fts(search_docs_fts) VALUES('rebuild')")
            counts = {
                row["doc_type"]: row["cnt"]
                for row in db.execute("SELECT doc_type, COUNT(*) AS cnt FROM search_docs GROUP BY doc_type")
            }
            total = sum(counts.values())
        return {"total": total, "counts": counts, "fts5": self.fts5, "trigram": self.fts5_trigram}

    def _ensure_fts(self, db):
        existed = db.execute("SELECT 1 FROM sqlite_master WHERE name='bookmarks_fts'").fetchone()
        self.fts5_trigram = False
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS bookmarks_fts USING fts5(title,author,notes,tags,source,url,content='bookmarks',content_rowid='id')")
            db.execute("""CREATE TRIGGER IF NOT EXISTS bookmarks_ai AFTER INSERT ON bookmarks BEGIN
                INSERT INTO bookmarks_fts(rowid,title,author,notes,tags,source,url) VALUES(new.id,new.title,new.author,new.notes,new.tags,new.source,new.url);
            END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS bookmarks_ad AFTER DELETE ON bookmarks BEGIN
                INSERT INTO bookmarks_fts(bookmarks_fts,rowid,title,author,notes,tags,source,url) VALUES('delete',old.id,old.title,old.author,old.notes,old.tags,old.source,old.url);
            END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS bookmarks_au AFTER UPDATE ON bookmarks BEGIN
                INSERT INTO bookmarks_fts(bookmarks_fts,rowid,title,author,notes,tags,source,url) VALUES('delete',old.id,old.title,old.author,old.notes,old.tags,old.source,old.url);
                INSERT INTO bookmarks_fts(rowid,title,author,notes,tags,source,url) VALUES(new.id,new.title,new.author,new.notes,new.tags,new.source,new.url);
            END""")
            if not existed:
                db.execute("INSERT INTO bookmarks_fts(bookmarks_fts) VALUES('rebuild')")
            self.fts5 = True
        except sqlite3.OperationalError as exc:
            if "no such module" not in str(exc).lower():
                raise
            self.fts5 = False

        if not self.fts5:
            return

        search_fts_existed = db.execute("SELECT 1 FROM sqlite_master WHERE name='search_docs_fts'").fetchone()
        if not search_fts_existed:
            try:
                db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS search_docs_fts "
                    "USING fts5(title, body, extra, content='search_docs', content_rowid='id', tokenize='trigram')"
                )
                self.fts5_trigram = True
            except sqlite3.OperationalError:
                db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS search_docs_fts "
                    "USING fts5(title, body, extra, content='search_docs', content_rowid='id')"
                )
                self.fts5_trigram = False
        else:
            ddl = db.execute("SELECT sql FROM sqlite_master WHERE name='search_docs_fts'").fetchone()
            self.fts5_trigram = bool(ddl and ddl["sql"] and "trigram" in ddl["sql"].lower())

        db.execute("""CREATE TRIGGER IF NOT EXISTS search_docs_ai AFTER INSERT ON search_docs BEGIN
            INSERT INTO search_docs_fts(rowid, title, body, extra) VALUES(new.id, new.title, new.body, new.extra);
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS search_docs_ad AFTER DELETE ON search_docs BEGIN
            INSERT INTO search_docs_fts(search_docs_fts, rowid, title, body, extra) VALUES('delete', old.id, old.title, old.body, old.extra);
        END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS search_docs_au AFTER UPDATE ON search_docs BEGIN
            INSERT INTO search_docs_fts(search_docs_fts, rowid, title, body, extra) VALUES('delete', old.id, old.title, old.body, old.extra);
            INSERT INTO search_docs_fts(rowid, title, body, extra) VALUES(new.id, new.title, new.body, new.extra);
        END""")
        if not search_fts_existed:
            db.execute("INSERT INTO search_docs_fts(search_docs_fts) VALUES('rebuild')")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.create_function("tag_key", 1, str.casefold, deterministic=True)
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _item(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        item = dict(row)
        item["tags"] = json.loads(item["tags"])
        item["verified"] = bool(item["verified"])
        item["download"] = self.get_download(item["url"])
        item["downloaded"] = item["download"] is not None
        item["missing_download"] = None if item["downloaded"] else self.get_missing_download(item["url"])
        item["preprocess"] = self.get_preprocess_summary(item["id"])
        item["preprocessed"] = item["preprocess"] is not None
        item["transcript"] = self.get_transcript_summary(item["id"])
        item["transcribed"] = item["transcript"] is not None
        stats = self._analysis_stats(item["id"])
        item["report_count"] = stats["cnt"]
        item["report_available"] = stats["cnt"] > 0
        item["latest_report_id"] = stats["latest_id"]
        item["removal_counts"] = {key: stats[key] for key in ("shots", "frames", "segments")}
        return item

    @staticmethod
    def _library_orders(db):
        undo = {row[0] for row in db.execute("SELECT scope FROM library_undo")}
        revisions = dict(db.execute("SELECT scope, revision FROM library_revisions"))
        scopes = ["all", "unclassified", *(str(row[0]) for row in db.execute("SELECT id FROM folders"))]
        orders = {scope: {"ids": [], "can_undo": scope in undo, "revision": revisions.get(scope, 0)}
                  for scope in scopes}
        for scope, bid in db.execute("""SELECT m.scope, m.bookmark_id
                FROM library_members m LEFT JOIN library_positions p USING(bookmark_id, scope)
                ORDER BY m.scope, p.position IS NULL, p.position,
                    CASE WHEN p.position IS NULL THEN julianday(m.created_at) END DESC, m.bookmark_id DESC"""):
            orders[scope]["ids"].append(bid)
        return orders

    def set_library_order(self, data: dict) -> dict:
        """Compare and change a complete, unfiltered scope in a single transaction."""
        scope = data.get("folder")
        undo = data.get("undo") is True
        if (not isinstance(scope, str) or not re.fullmatch(r"all|unclassified|[1-9][0-9]{0,15}", scope)
                or set(data) - {"revision"} != {"folder", "previous", "undo" if undo else "ids"}):
            raise ValueError("请指定排序范围和完整的收藏顺序。")
        expected = data.get("revision")
        if "revision" in data and (type(expected) is not int or expected < 0):
            raise ValueError("排序版本必须是非负整数。")

        def checked_ids(ids):
            if not isinstance(ids, list):
                raise ValueError("收藏顺序必须是无重复的编号列表。")
            members = {self._id(i, "收藏") for i in ids}
            if len(members) != len(ids):
                raise ValueError("收藏顺序必须是无重复的编号列表。")
            return members

        previous = data["previous"]
        members = checked_ids(previous)
        if not undo and checked_ids(data["ids"]) != members:
            raise ValueError("排序不能增加或移除收藏。")

        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if scope.isdigit() and not db.execute("SELECT 1 FROM folders WHERE id=?", (int(scope),)).fetchone():
                raise LibraryOrderConflict
            version = db.execute("SELECT revision FROM library_revisions WHERE scope=?", (scope,)).fetchone()
            revision = version[0] if version else 0
            if expected is not None and revision != expected:
                raise LibraryOrderConflict
            rows = db.execute("""SELECT bookmark_id, position FROM library_positions
                WHERE scope=? ORDER BY position""", (scope,)).fetchall()
            if [r[0] for r in rows] != previous:
                raise LibraryOrderConflict
            saved = db.execute("SELECT ids FROM library_undo WHERE scope=?", (scope,)).fetchone()
            if undo:
                if not saved:
                    raise LibraryOrderConflict
                ids = json.loads(saved[0])
                if checked_ids(ids) != members:
                    raise LibraryOrderConflict
                db.execute("DELETE FROM library_undo WHERE scope=?", (scope,))
                can_undo = False
            else:
                ids = data["ids"]
                can_undo = saved is not None
                if ids != previous:
                    db.execute("INSERT OR REPLACE INTO library_undo VALUES (?,?)", (scope, json.dumps(previous)))
                    can_undo = True
                elif expected is None:
                    return {"ids": ids, "can_undo": can_undo}
            if ids != previous:
                # Reuse existing slots and touch only displaced cards.
                db.executemany("UPDATE library_positions SET position=? WHERE bookmark_id=? AND scope=?",
                               ((position, bid, scope) for bid, (old, position) in zip(ids, rows) if bid != old))
            # A versioned drag back to the original order fences out an older
            # request still in flight without replacing the undo snapshot.
            db.execute("INSERT OR REPLACE INTO library_revisions VALUES (?,?)", (scope, revision + 1))
            result = {"ids": ids, "can_undo": can_undo}
            if expected is not None:
                result["revision"] = revision + 1
            return result

    def list(self, q: str = "", source: str = "all", folder: str | int = "all", tag: str = "") -> dict:
        q = _text(q, 500, "搜索词")
        tag = _text(tag, 50, "标签")
        if source not in ("all", *SOURCES):
            raise ValueError("未知视频平台。")
        clauses, args = [], []
        if folder == "unclassified":
            clauses.append("folder_id IS NULL")
        elif folder != "all":
            if isinstance(folder, str) and re.fullmatch(r"[1-9][0-9]{0,15}", folder):
                folder = int(folder)
            folder = self._id(folder, "收藏夹")
            with self._connect() as db:
                self._require_folder(db, folder)
            clauses.append("folder_id = ?")
            args.append(folder)
        if source != "all":
            clauses.append("source = ?")
            args.append(source)
        if tag:
            # Compare JSON members, never substring-search the serialized array.
            # This predicate participates in SQL before rows/counts are returned.
            clauses.append("EXISTS (SELECT 1 FROM json_each(bookmarks.tags) AS member WHERE tag_key(member.value) = ?)")
            args.append(tag.casefold())
        if q:
            # LIKE ensures Chinese substring matches even with FTS5's default tokenizer.
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            fields = ("title", "author", "notes", "tags", "source", "url")
            search_clause = " OR ".join(f"{field} LIKE ? ESCAPE '\\'" for field in fields)
            search_args = ["%" + escaped + "%"] * len(fields)
            tokens = re.findall(r"\w+", q, flags=re.UNICODE)
            if self.fts5 and tokens:
                search_clause += " OR id IN (SELECT rowid FROM bookmarks_fts WHERE bookmarks_fts MATCH ?)"
                search_args.append(" AND ".join('"' + token.replace('"', '""') + '"' for token in tokens))
            clauses.append("(" + search_clause + ")")
            args.extend(search_args)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._connect() as db:
            db.execute("BEGIN")
            total = db.execute("SELECT COUNT(*) FROM active_bookmarks").fetchone()[0]
            rows = db.execute("SELECT * FROM active_bookmarks AS bookmarks" + where + " ORDER BY updated_at DESC, id DESC", args).fetchall()
            result = {"total": total, "filtered": len(rows)}
            if not clauses:
                result["orders"] = self._library_orders(db)
        result["items"] = [self._item(row) for row in rows]
        return result

    def list_tags(self) -> dict:
        with self._connect() as db:
            rows = db.execute("""SELECT catalog.name, COALESCE(usage.count,0) AS count
                FROM tag_catalog AS catalog
                LEFT JOIN (
                    SELECT tag_key(member.value) AS key, COUNT(DISTINCT bookmarks.id) AS count
                    FROM active_bookmarks AS bookmarks, json_each(bookmarks.tags) AS member
                    GROUP BY tag_key(member.value)
                ) AS usage ON usage.key = catalog.tag_key
                ORDER BY catalog.tag_key""").fetchall()
        return {"tags": [dict(row) for row in rows]}

    def bookmark_for_download(self, url):
        with self._connect() as db:
            row = db.execute("SELECT id,title,author,verified FROM active_bookmarks WHERE url=?", (url,)).fetchone()
            return dict(row) if row else None

    def fill_media_fields(self, url, duration, title, author):
        placeholder = parse_video_url(url)["title"]
        with self._connect() as db:
            db.execute("""UPDATE bookmarks SET duration=COALESCE(duration, ?),
                       title=CASE WHEN title IN ('', ?, url) THEN COALESCE(?, title) ELSE title END,
                       author=CASE WHEN author='' THEN COALESCE(?, author) ELSE author END
                       WHERE url=? AND id NOT IN (SELECT bookmark_id FROM removed_bookmarks)
                         AND ((duration IS NULL AND ? IS NOT NULL)
                         OR (title IN ('', ?, url) AND ? IS NOT NULL)
                         OR (author='' AND ? IS NOT NULL))""",
                       (duration, placeholder, title, author, url, duration, placeholder, title, author))

    def get(self, item_id: int, *, include_removed: bool = False) -> dict | None:
        item_id = self._id(item_id, "收藏")
        table = "bookmarks" if include_removed else "active_bookmarks"
        with self._connect() as db:
            return self._item(db.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone())

    def save(self, data: dict, *, confirmed_metadata: dict | None = None,
             youtube_preview: dict | None = None) -> tuple[dict, bool]:
        if not isinstance(data, dict):
            raise ValueError("收藏内容必须是 JSON 对象。")
        parsed = parse_video_url(data.get("url", ""))
        title = _text(data.get("title", parsed["title"]), 500, "标题") or parsed["title"]
        author = _text(data.get("author", ""), 300, "作者")
        notes = _text(data.get("notes", ""), 20000, "笔记")
        tags = _tags(data.get("tags", []))
        duration = data.get("duration")
        if duration is not None and (isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 <= duration <= 31536000):
            raise ValueError("视频时长无效。")
        folder_id = data.get("folder_id")
        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_folder(db, folder_id)
            cursor = db.execute("""INSERT OR IGNORE INTO bookmarks
              (url,source,title,author,thumbnail_url,duration,verified,notes,tags,created_at,updated_at,folder_id)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (parsed["url"], parsed["source"], title, author,
                safe_thumbnail(data.get("thumbnail_url")), duration, 0, notes,
                json.dumps(tags, ensure_ascii=False), now, now, folder_id))
            row = db.execute("SELECT * FROM bookmarks WHERE url=?", (parsed["url"],)).fetchone()
            restored = not cursor.rowcount and db.execute(
                "SELECT 1 FROM removed_bookmarks WHERE bookmark_id=?", (row["id"],)
            ).fetchone() is not None
            if restored:
                # A new membership must reject writes from jobs started before removal.
                created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
                db.execute("""UPDATE bookmarks SET created_at=?, updated_at=?, folder_id=COALESCE(?,folder_id)
                              WHERE id=?""", (created_at, created_at, folder_id, row["id"]))
                # Restore directly into its final folder, leaving the old folder's undo intact.
                db.execute("DELETE FROM removed_bookmarks WHERE bookmark_id=?", (row["id"],))
            if confirmed_metadata is not None:
                self._apply_metadata(db, row, confirmed_metadata, new=cursor.rowcount > 0)
            elif youtube_preview is not None and not cursor.rowcount:
                self._fill_youtube_preview(db, row, youtube_preview)
            if restored or confirmed_metadata is not None or youtube_preview is not None:
                row = db.execute("SELECT * FROM bookmarks WHERE id=?", (row["id"],)).fetchone()
            item = self._item(row)
            self._register_tags(db, item["tags"])
            return item, restored or cursor.rowcount > 0

    @staticmethod
    def _apply_metadata(db, row, metadata: dict, *, new: bool = False):
        """Only server-confirmed Resolver output may enter this internal path."""
        parsed = parse_video_url(row["url"])
        if (metadata.get("verified") is not True
                or parse_video_url(metadata.get("url", ""))["url"] != parsed["url"]):
            raise ValueError("解析结果与收藏链接不匹配。")
        title = _text(metadata.get("title", ""), 500, "标题")
        if not title:
            raise ValueError("解析结果缺少标题。")
        values = {"verified": 1, "metadata_resolved_at": _now()}
        # A saved non-placeholder title is user-owned, even on reparse.
        if new or row["title"] in ("", parsed["title"], row["url"]):
            values["title"] = title
        author = metadata.get("author")
        if isinstance(author, str) and author.strip():
            values["author"] = _text(author, 300, "作者")
        thumbnail = safe_thumbnail(metadata.get("thumbnail_url"))
        if thumbnail:
            values["thumbnail_url"] = thumbnail
        duration = metadata.get("duration")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and 0 <= duration <= 31536000:
            values["duration"] = duration
        published = metadata.get("published_at")
        if isinstance(published, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", published):
            try:
                values["published_at"] = date.fromisoformat(published).isoformat()
            except ValueError:
                pass
        description = metadata.get("description_snippet")
        if isinstance(description, str) and description.strip():
            values["description_snippet"] = _text(description, 500, "简介")
        db.execute("UPDATE bookmarks SET " + ",".join(key + "=?" for key in values) + " WHERE id=?",
                   [*values.values(), row["id"]])

    @staticmethod
    def _fill_youtube_preview(db, row, preview: dict):
        """Only fill gaps on the current row, including after an edit during resolution."""
        parsed = parse_video_url(row["url"])
        if (parsed["source"] != "youtube" or preview.get("url") != parsed["url"]
                or preview.get("verified") is not False or preview.get("metadata_status") != "partial"):
            raise ValueError("预览信息与收藏链接不匹配。")
        if row["verified"]:
            return
        values = {}
        if row["title"] in ("", parsed["title"], row["url"]) and preview.get("title"):
            values["title"] = _text(preview["title"], 500, "标题")
        if not row["author"] and preview.get("author"):
            values["author"] = _text(preview["author"], 300, "作者")
        thumbnail = safe_thumbnail(preview.get("thumbnail_url"))
        if not row["thumbnail_url"] and thumbnail:
            values["thumbnail_url"] = thumbnail
        if values:
            db.execute("UPDATE bookmarks SET " + ",".join(key + "=?" for key in values) + " WHERE id=?",
                       [*values.values(), row["id"]])

    def enrich(self, item_id: int, metadata: dict, *, youtube_preview: bool = False) -> dict | None:
        item_id = self._id(item_id, "收藏")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM active_bookmarks WHERE id=?", (item_id,)).fetchone()
            if row is None:
                return None
            if youtube_preview:
                self._fill_youtube_preview(db, row, metadata)
            else:
                self._apply_metadata(db, row, metadata)
            return self._item(db.execute("SELECT * FROM active_bookmarks WHERE id=?", (item_id,)).fetchone())

    def update(self, item_id: int, data: dict) -> dict | None:
        item_id = self._id(item_id, "收藏")
        if not isinstance(data, dict) or not data or set(data) - {"title", "notes", "tags", "folder_id"}:
            raise ValueError("只能编辑标题、笔记、标签和收藏夹。")
        values = {}
        if "title" in data:
            values["title"] = _text(data["title"], 500, "标题")
            if not values["title"]:
                raise ValueError("标题不能为空。")
        if "notes" in data:
            values["notes"] = _text(data["notes"], 20000, "笔记")
        if "tags" in data:
            values["tags"] = json.dumps(_tags(data["tags"]), ensure_ascii=False)
        if "folder_id" in data:
            values["folder_id"] = data["folder_id"]
        values["updated_at"] = _now()
        with self._connect() as db:
            if "folder_id" in data:
                self._require_folder(db, data["folder_id"])
            cursor = db.execute("UPDATE bookmarks SET " + ",".join(key + "=?" for key in values)
                                + " WHERE id=? AND id NOT IN (SELECT bookmark_id FROM removed_bookmarks)",
                                [*values.values(), item_id])
            if cursor.rowcount and "tags" in values:
                self._register_tags(db, json.loads(values["tags"]))
            return self._item(db.execute("SELECT * FROM active_bookmarks WHERE id=?", (item_id,)).fetchone())

    _CACHE_TABLES = ("keyframes", "shots", "media_analyses", "segments", "media_transcripts", "vision_observations")

    @staticmethod
    def _payload_size(db, table, bid):
        # Logical bytes, excluding SQLite page overhead, free pages and search indexes.
        fields = [r["name"] for r in db.execute(f"PRAGMA table_info({table})")]
        expr = "+".join(f'COALESCE(length(CAST("{name}" AS BLOB)),0)' for name in fields)
        return db.execute(f"SELECT COALESCE(SUM({expr}),0) FROM {table} WHERE bookmark_id=?", (bid,)).fetchone()[0]

    def _frame_paths(self, db, bid):
        """Classify by run-qualified path. Directory entries supply sizes for this scan only."""
        required = set()
        candidates = {r[0] for r in db.execute("SELECT relpath FROM keyframes WHERE bookmark_id=?", (bid,))}
        candidates.update(r[0] for r in db.execute("SELECT relpath FROM pending_frames WHERE bookmark_id=?", (bid,)))
        # Older versions kept whole superseded runs. Check each parent once and
        # never follow leaf links. Deletion independently validates every path.
        sizes = {}
        root = checked_path(self.analysis_directory / f"bookmark-{bid}")
        if root.is_dir():
            for run in root.iterdir():
                if not re.fullmatch(r"[a-f0-9]{32}", run.name) or not checked_path(run).is_dir():
                    continue
                with os.scandir(run) as files:
                    for file in files:
                        if not file.name.endswith(".jpg") or not file.is_file(follow_symlinks=False):
                            continue
                        rel = f"bookmark-{bid}/{run.name}/{file.name}"
                        sizes[rel] = file.stat(follow_symlinks=False).st_size
                        if re.fullmatch(r"shot_?[0-9]+_f[0-9]+\.jpg", file.name):
                            candidates.add(rel)
        reports = db.execute("SELECT facts_json, chapters_json FROM analysis_reports WHERE bookmark_id=?", (bid,))
        for row in reports:
            facts = json.loads(row["facts_json"])
            frames = facts.get("keyframe_snapshot", {})
            used = {str(kid) for ch in json.loads(row["chapters_json"]) for kid in ch.get("keyframe_ids", [])}
            cover = str(facts.get("cover_keyframe_id"))
            if frames:
                # Preserve the same fallback cover used by the report reader.
                for key in sorted(frames, key=lambda k: (k != cover, frames[k].get("timestamp_seconds", 0), int(k))):
                    entry = frames[key]
                    if sizes.get(entry.get("relpath")):
                        used.add(key)
                        break
            for key, entry in frames.items():
                rel = entry["relpath"]
                candidates.add(rel)
                if key in used or key == cover:
                    required.add(rel)
        return required, candidates - required, sizes

    def _frame_path(self, bid, rel):
        if not re.fullmatch(rf"bookmark-{bid}/[a-f0-9]{{32}}/[A-Za-z0-9_.-]+\.jpg", rel):
            raise ValueError("分析图片路径无效，已停止清理。")
        return checked_path(self.analysis_directory / rel)

    def _video_target(self, url):
        item = self.get_download(url)
        if not item:
            return None
        path = self.download_media_path(item["id"])
        if not path:
            return None
        stamp = self._media_stamp(path)
        token = hashlib.sha256(repr((url, item["id"], stamp)).encode()).hexdigest()
        return {"path": str(path), "bytes": stamp[3], "token": token}

    def storage_usage(self, bookmark_id=None):
        result = dict(video_bytes=0, report_bytes=0, cache_bytes=0, reports=0, images=0)
        with self._connect() as db:
            db.execute("BEGIN")
            if bookmark_id is not None:
                row = db.execute("SELECT url FROM active_bookmarks WHERE id=?", (bookmark_id,)).fetchone()
                if not row:
                    return None
                bids = [bookmark_id]
                result["video"] = self._video_target(row["url"])
                result["video_bytes"] = (result["video"] or {}).get("bytes", 0)
            else:
                bids = [r[0] for r in db.execute("SELECT id FROM bookmarks UNION SELECT bookmark_id FROM pending_frames")]
                paths = {Path(d["directory"]) / name for d in self.list_downloads() for name in d["files"]}
                result["video_bytes"] = sum(path.stat().st_size for path in paths if path.is_file())
            for bid in bids:
                result["reports"] += db.execute("SELECT COUNT(*) FROM analysis_reports WHERE bookmark_id=?", (bid,)).fetchone()[0]
                result["report_bytes"] += self._payload_size(db, "analysis_reports", bid)
                result["cache_bytes"] += sum(self._payload_size(db, table, bid) for table in self._CACHE_TABLES)
                required, unused, sizes = self._frame_paths(db, bid)
                result["images"] += sum(bool(sizes.get(rel)) for rel in required)
                result["report_bytes"] += sum(sizes.get(rel, 0) for rel in required)
                result["cache_bytes"] += sum(sizes.get(rel, 0) for rel in unused)
        return result

    def _queue_cache(self, db, bid):
        self._freeze_legacy_reports(db, bid)
        _, unused, _ = self._frame_paths(db, bid)
        db.executemany("INSERT OR IGNORE INTO pending_frames VALUES(?,?)", ((rel, bid) for rel in unused))
        for table in self._CACHE_TABLES:
            db.execute(f"DELETE FROM {table} WHERE bookmark_id=?", (bid,))

    def _drain_frames(self, bid=None):
        # Never unlink before the SQL commit. Keep failed files visible and retryable in Settings.
        failed = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ids = [bid] if bid is not None else [r[0] for r in db.execute("SELECT DISTINCT bookmark_id FROM pending_frames")]
            for owner in ids:
                required, _, _ = self._frame_paths(db, owner)
                required.update(r[0] for r in db.execute("SELECT relpath FROM keyframes WHERE bookmark_id=?", (owner,)))
                dirs = set()
                for rel, in db.execute("SELECT relpath FROM pending_frames WHERE bookmark_id=?", (owner,)).fetchall():
                    try:
                        path = self._frame_path(owner, rel)
                        with self._pin_lock:
                            if (owner, path.parent.name) in self._pinned_runs:
                                failed += 1
                                continue
                            if rel not in required:
                                path.unlink(missing_ok=True)
                        dirs.add(path.parent)
                        db.execute("DELETE FROM pending_frames WHERE relpath=?", (rel,))
                    except (OSError, ValueError):
                        failed += 1
                for directory in [*dirs, self.analysis_directory / f"bookmark-{owner}"]:
                    try:
                        checked_path(directory).rmdir()  # empty directories only
                    except (OSError, ValueError):
                        pass
        return failed

    def clear_analysis_cache(self):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            with self._pin_lock:
                if self._pinned_runs:
                    raise ValueError("正在分析视频，请在任务结束后再清理。")
            for bid, in db.execute("SELECT id FROM bookmarks").fetchall():
                self._queue_cache(db, bid)
        return self._drain_frames()

    def delete(self, item_id: int, *, video_token=None, warnings=None) -> bool:
        item_id = self._id(item_id, "收藏")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT url FROM active_bookmarks WHERE id=?", (item_id,)).fetchone()
            if not row:
                return False
            self._queue_cache(db, item_id)
            if db.execute("SELECT 1 FROM analysis_reports WHERE bookmark_id=?", (item_id,)).fetchone():
                db.execute("INSERT INTO removed_bookmarks(bookmark_id) VALUES(?)", (item_id,))
            else:
                db.execute("DELETE FROM bookmarks WHERE id=?", (item_id,))
            if video_token is not None:
                try:
                    video = self._video_target(row["url"])
                    if not video or video["token"] != video_token:
                        raise ValueError("原片已变化或未找到，未移除收藏。请重新确认。")
                    db.execute("DELETE FROM download_links WHERE url=?", (row["url"],))
                    db.execute("DELETE FROM download_records WHERE url=?", (row["url"],))
                    recycle_media(Path(video["path"]))
                except (OSError, subprocess.SubprocessError) as exc:
                    raise ValueError("本地视频删除失败，未移除收藏。请检查文件占用和权限。") from exc
        failed = self._drain_frames(item_id)
        if failed and warnings is not None:
            warnings.append(f"{failed} 张缓存图片未能清理，可在设置中重试。")
        return True

    @staticmethod
    def _id(value: object, field: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 9999999999999999:
            raise ValueError(f"{field}编号必须是有效正整数。")
        return value

    def _require_folder(self, db, folder_id):
        if folder_id is not None:
            folder_id = self._id(folder_id, "收藏夹")
            if not db.execute("SELECT 1 FROM folders WHERE id=?", (folder_id,)).fetchone():
                raise ValueError("收藏夹不存在或已删除，请重新选择。")

    def list_folders(self) -> dict:
        with self._connect() as db:
            items = [dict(row) for row in db.execute("""SELECT f.*, COUNT(b.id) AS count FROM folders f
                LEFT JOIN active_bookmarks b ON b.folder_id=f.id GROUP BY f.id ORDER BY f.id""")]
            total = db.execute("SELECT COUNT(*) FROM active_bookmarks").fetchone()[0]
            unclassified = db.execute("SELECT COUNT(*) FROM active_bookmarks WHERE folder_id IS NULL").fetchone()[0]
        return {"items": items, "total": total, "unclassified": unclassified}

    def create_folder(self, name: str, *, color: str = "blue", icon: str = "folder") -> dict:
        name = _text(name, 80, "收藏夹名称")
        if not name:
            raise ValueError("收藏夹名称不能为空。")
        color = _folder_attribute(color, FOLDER_COLORS, "颜色")
        icon = _folder_attribute(icon, FOLDER_ICONS, "图标")
        now = _now()
        with self._connect() as db:
            try:
                cursor = db.execute("INSERT INTO folders(name,created_at,updated_at,color,icon) VALUES(?,?,?,?,?)",
                                    (name, now, now, color, icon))
            except sqlite3.IntegrityError as exc:
                raise ValueError("同名收藏夹已存在。") from exc
            return {"id": cursor.lastrowid, "name": name, "created_at": now, "updated_at": now,
                    "color": color, "icon": icon, "count": 0}

    def update_folder(self, folder_id: int, name: object = _UNSET, *,
                      color: object = _UNSET, icon: object = _UNSET) -> dict | None:
        folder_id = self._id(folder_id, "收藏夹")
        values = {}
        if name is not _UNSET:
            values["name"] = _text(name, 80, "收藏夹名称")
            if not values["name"]:
                raise ValueError("收藏夹名称不能为空。")
        if color is not _UNSET:
            values["color"] = _folder_attribute(color, FOLDER_COLORS, "颜色")
        if icon is not _UNSET:
            values["icon"] = _folder_attribute(icon, FOLDER_ICONS, "图标")
        if not values:
            raise ValueError("请提供收藏夹名称、颜色或图标。")
        values["updated_at"] = _now()
        with self._connect() as db:
            try:
                changed = db.execute("UPDATE folders SET " + ",".join(key + "=?" for key in values)
                                     + " WHERE id=?", [*values.values(), folder_id]).rowcount
            except sqlite3.IntegrityError as exc:
                raise ValueError("同名收藏夹已存在。") from exc
            if not changed:
                return None
            return dict(db.execute("""SELECT f.*, COUNT(b.id) AS count FROM folders f
                LEFT JOIN active_bookmarks b ON b.folder_id=f.id WHERE f.id=? GROUP BY f.id""", (folder_id,)).fetchone())

    def delete_folder(self, folder_id: int) -> bool:
        folder_id = self._id(folder_id, "收藏夹")
        with self._connect() as db:
            # Foreign key SET NULL moves every item to unclassified in this transaction.
            return db.execute("DELETE FROM folders WHERE id=?", (folder_id,)).rowcount > 0

    def _resolve_base_directory(self, base_dir: object = "") -> Path | None:
        if base_dir is None or base_dir == "":
            try:
                return checked_path(self.download_directory)
            except (OSError, ValueError):
                return None
        if not isinstance(base_dir, str) or len(base_dir) > 1024 or "\x00" in base_dir:
            return None
        candidate = Path(base_dir)
        if not candidate.is_absolute():
            return None
        try:
            return checked_path(candidate)
        except (OSError, ValueError):
            return None

    def _valid_relative_media_names(self, task_id: str, files: object) -> list[str] | None:
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-f0-9]{32}", task_id):
            return None
        if not isinstance(files, list) or not files or len(files) > 100:
            return None
        cleaned: list[str] = []
        for relative in files:
            if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative or "\x00" in relative:
                return None
            parts = relative.split("/")
            if not (len(parts) == 1 or (len(parts) == 2 and parts[0] == task_id)):
                return None
            if not all(safe_basename(part) for part in parts):
                return None
            leaf = parts[-1]
            if Path(leaf).suffix.lower() not in MEDIA or TEMP.search(leaf):
                return None
            cleaned.append(relative)
        return list(dict.fromkeys(cleaned))

    def _verified_files(self, task_id: str, files: object, base_directory: Path | None = None) -> tuple[list[str], int] | None:
        cleaned = self._valid_relative_media_names(task_id, files)
        if not cleaned:
            return None
        verified, size = [], 0
        try:
            root = checked_path(base_directory if base_directory is not None else self.download_directory)
            for relative in cleaned:
                parts = relative.split("/")
                path = root.joinpath(*parts)
                if not path.resolve().is_relative_to(root) or not media_file(path):
                    return None
                length = path.stat().st_size
                if length <= 0:
                    return None
                verified.append(relative)
                size += length
        except (OSError, ValueError):
            return None
        return list(dict.fromkeys(verified)), size

    @staticmethod
    def _media_stamp(path: Path) -> tuple:
        st = path.stat()
        return path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    def record_download(self, url: str, task_id: str, files: list[str], *, base_dir: str = "") -> dict:
        """Called by DownloadManager only after the extractor exits successfully."""
        url = parse_video_url(url)["url"]
        base_path = self._resolve_base_directory(base_dir)
        if base_path is None:
            raise ValueError("下载目录无效或包含不安全链接。")
        result = self._verified_files(task_id, files, base_path)
        if not result:
            raise ValueError("下载文件缺失、为空或不在任务目录内，不能保存成功记录。")
        verified, _ = result
        primary_file = base_path.joinpath(*verified[0].split("/"))
        stamp = self._media_stamp(primary_file)
        media_sha = compute_media_sha256(primary_file)
        if stamp != self._media_stamp(primary_file):
            raise ValueError("媒体文件正在变化，请等待写入完成后重试。")
        active_root = checked_path(self.download_directory)
        stored_base = "" if not base_dir or base_path == active_root else str(base_path)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT id FROM bookmarks WHERE url=?", (url,)).fetchone()
            if owner:
                self._freeze_legacy_reports(db, owner["id"])
            db.execute("""INSERT INTO download_records(url,task_id,files,completed_at) VALUES(?,?,?,?)
                ON CONFLICT(url) DO UPDATE SET task_id=excluded.task_id, files=excluded.files, completed_at=excluded.completed_at""",
                (url, task_id, json.dumps(verified, ensure_ascii=False), _now()))
            db.execute("""INSERT INTO download_links(url,base_dir,media_sha256) VALUES(?,?,?)
                ON CONFLICT(url) DO UPDATE SET base_dir=excluded.base_dir, media_sha256=excluded.media_sha256""",
                (url, stored_base, media_sha))
        with self._media_lock:
            self._media_checks[url] = ((stamp, media_sha), media_sha)
        return self.get_download(url)

    def relink_download(self, bookmark_id: int, file_path: str | Path) -> dict | None:
        """Bind an existing verified local media file to a saved bookmark."""
        bookmark_id = self._id(bookmark_id, "收藏")
        if isinstance(file_path, Path):
            raw_path = str(file_path)
        elif isinstance(file_path, str):
            raw_path = file_path.strip()
        else:
            raise ValueError("文件路径必须是文本。")
        if not raw_path or len(raw_path) > 1024 or any(ord(c) < 32 or ord(c) == 127 for c in raw_path):
            raise ValueError("请选择有效的本地视频文件路径。")
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            raise ValueError("请提供完整的绝对路径。")
        try:
            resolved = checked_path(candidate)
        except (OSError, ValueError) as exc:
            raise ValueError("目标文件或所在目录包含不安全的符号链接/重解析点。") from exc
        if not resolved.exists() or not resolved.is_file():
            raise ValueError("所选视频文件不存在，请重新选择。")
        if not media_file(resolved):
            raise ValueError("所选文件不是有效的非空视频媒体（支持 mp4/mkv/webm/mov 等常见格式）。")
        new_sha = compute_media_sha256(resolved)
        with self._connect() as db:
            bm_row = db.execute("SELECT url FROM active_bookmarks WHERE id=?", (bookmark_id,)).fetchone()
            if bm_row is None:
                return None
            url = bm_row["url"]
            existing = db.execute(
                """SELECT r.*, b.id AS bookmark_id, l.base_dir, l.media_sha256 AS link_sha256
                   FROM download_records r JOIN bookmarks b ON b.url=r.url
                   LEFT JOIN download_links l ON l.url = r.url
                   WHERE r.url=?""",
                (url,),
            ).fetchone()
            prev_sha = existing["link_sha256"] if existing else ""
            if existing and (prev_sha is None or (not prev_sha and existing["base_dir"])):
                prev_sha = self._legacy_digest(db, existing)
            same_content = bool(prev_sha and prev_sha == new_sha)
            if existing and same_content and re.fullmatch(r"[a-f0-9]{32}", existing["task_id"]):
                task_id = existing["task_id"]
            else:
                task_id = uuid.uuid4().hex
        active_root = checked_path(self.download_directory)
        stored_base = "" if resolved.parent == active_root else str(resolved.parent)
        self.record_download(url, task_id, [resolved.name], base_dir=stored_base)
        return self.get(bookmark_id)

    def _download_item(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        try:
            files = json.loads(row["files"])
        except (ValueError, TypeError):
            return None
        row_keys = row.keys()
        stored_base = row["base_dir"] if "base_dir" in row_keys and row["base_dir"] else ""
        expected_sha = row["link_sha256"] if "link_sha256" in row_keys and row["link_sha256"] else ""
        if not stored_base and "link_sha256" in row_keys and row["link_sha256"] == "":
            return None
        base_path = self._resolve_base_directory(stored_base)
        if base_path is None:
            return None
        result = self._verified_files(row["task_id"], files, base_path)
        if not result:
            return None
        files, size = result
        if expected_sha:
            primary_path = base_path.joinpath(*files[0].split("/"))
            try:
                key = (self._media_stamp(primary_path), expected_sha)
                with self._media_lock:
                    prior = self._media_checks.get(row["url"])
                if prior is None or prior[0] != key:
                    prior = (key, compute_media_sha256(primary_path))
                    if self._media_stamp(primary_path) != key[0]:
                        return None
                    with self._media_lock:
                        self._media_checks[row["url"]] = prior
                if prior[1] != expected_sha:
                    return None
            except OSError:
                return None
        return {"id": row["task_id"], "task_id": row["task_id"], "url": row["url"], "status": "completed",
                "files": files, "bytes": size, "created_at": row["completed_at"], "completed_at": row["completed_at"],
                "directory": str(base_path), "relinked": bool(stored_base),
                "message": f"已下载，文件已核实保留在 {base_path}。", "persisted": True}

    def _missing_download_item(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        try:
            files = json.loads(row["files"])
        except (ValueError, TypeError):
            return None
        cleaned = self._valid_relative_media_names(row["task_id"], files)
        if not cleaned:
            return None
        stored_base = row["base_dir"] if "base_dir" in row.keys() and row["base_dir"] else ""
        base_path = self._resolve_base_directory(stored_base)
        if base_path is None:
            return None
        if self._download_item(row) is not None:
            return None
        return {
            "task_id": row["task_id"],
            "files": cleaned,
            "directory": str(base_path),
            "relinked": bool(stored_base),
            "completed_at": row["completed_at"],
        }

    def get_download(self, url: str) -> dict | None:
        url = parse_video_url(url)["url"]
        with self._connect() as db:
            row = db.execute(
                """SELECT r.*, COALESCE(l.base_dir, '') AS base_dir, l.media_sha256 AS link_sha256
                   FROM download_records r
                   LEFT JOIN download_links l ON l.url = r.url
                   WHERE r.url=?""",
                (url,),
            ).fetchone()
        return self._download_item(row)

    def get_missing_download(self, url: str) -> dict | None:
        url = parse_video_url(url)["url"]
        with self._connect() as db:
            row = db.execute(
                """SELECT r.*, COALESCE(l.base_dir, '') AS base_dir, l.media_sha256 AS link_sha256
                   FROM download_records r
                   LEFT JOIN download_links l ON l.url = r.url
                   WHERE r.url=?""",
                (url,),
            ).fetchone()
        return self._missing_download_item(row)

    def list_downloads(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT r.*, COALESCE(l.base_dir, '') AS base_dir, l.media_sha256 AS link_sha256
                   FROM download_records r
                   LEFT JOIN download_links l ON l.url = r.url
                   ORDER BY r.completed_at DESC, r.task_id DESC"""
            ).fetchall()
        return [item for row in rows if (item := self._download_item(row)) is not None]

    def download_media_path(self, task_id: str) -> Path | None:
        """Resolve only a registered successful task through the existing verifier."""
        if not isinstance(task_id, str) or not re.fullmatch(r"[a-f0-9]{32}", task_id):
            return None
        with self._connect() as db:
            rows = db.execute(
                """SELECT r.*, COALESCE(l.base_dir, '') AS base_dir, l.media_sha256 AS link_sha256
                   FROM download_records r
                   LEFT JOIN download_links l ON l.url = r.url
                   WHERE r.task_id=?""",
                (task_id,),
            ).fetchall()
        if len(rows) != 1:
            return None
        item = self._download_item(rows[0])
        if item is None:
            return None
        base_path = self._resolve_base_directory(rows[0]["base_dir"])
        if base_path is None:
            return None
        return base_path.joinpath(*item["files"][0].split("/"))

    def bookmark_download_media(self, bookmark_id: int, *, include_removed: bool = False) -> tuple[dict, dict, Path] | None:
        """Return (bookmark, download_record, verified_media_path) for a bookmark, or None."""
        bookmark_id = self._id(bookmark_id, "收藏")
        bookmark = self.get(bookmark_id, include_removed=include_removed)
        if bookmark is None:
            return None
        download = bookmark.get("download")
        if not download or not download.get("files"):
            return None
        path = self.download_media_path(download["id"])
        if path is None:
            return None
        return bookmark, download, path

    @contextmanager
    def pin_preprocess_run(self, bookmark_id: int, run_id: str | None):
        """Pin an in-flight preprocess run_id so concurrent re-cuts never delete its keyframe folder."""
        if not run_id or not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            yield
            return
        key = (int(bookmark_id), run_id)
        with self._pin_lock:
            self._pinned_runs[key] = self._pinned_runs.get(key, 0) + 1
        try:
            yield
        finally:
            with self._pin_lock:
                rem = self._pinned_runs.get(key, 1) - 1
                if rem <= 0:
                    self._pinned_runs.pop(key, None)
                else:
                    self._pinned_runs[key] = rem

    def cleanup_unreferenced_analysis_runs(self, bookmark_id: int) -> list[str]:
        """Remove superseded keyframe run directories ONLY when unreferenced by reports or active jobs."""
        bookmark_id = self._id(bookmark_id, "收藏")
        bm_dir = self.analysis_directory / f"bookmark-{bookmark_id}"
        if not bm_dir.is_dir():
            return []
        keep: set[str] = set()
        with self._pin_lock:
            for (bid, rid), count in self._pinned_runs.items():
                if bid == bookmark_id and count > 0:
                    keep.add(rid)
        with self._connect() as db:
            cur = db.execute("SELECT run_id FROM media_analyses WHERE bookmark_id=?", (bookmark_id,)).fetchone()
            if cur and cur["run_id"]:
                keep.add(cur["run_id"])
            for r_row in db.execute(
                "SELECT preprocess_run_id, facts_json FROM analysis_reports WHERE bookmark_id=?",
                (bookmark_id,),
            ):
                if r_row["preprocess_run_id"]:
                    keep.add(r_row["preprocess_run_id"])
                try:
                    f_obj = json.loads(r_row["facts_json"]) if r_row["facts_json"] else {}
                except (ValueError, TypeError):
                    f_obj = {}
                kf_snap = f_obj.get("keyframe_snapshot")
                if isinstance(kf_snap, dict):
                    for snap_item in kf_snap.values():
                        if isinstance(snap_item, dict) and isinstance(snap_item.get("run_id"), str):
                            keep.add(snap_item["run_id"])

        removed: list[str] = []
        try:
            entries = list(bm_dir.iterdir())
        except OSError:
            return []
        for entry in entries:
            if entry.is_dir() and re.fullmatch(r"[a-f0-9]{32}", entry.name) and entry.name not in keep:
                self._remove_analysis_dir(entry)
                removed.append(entry.name)
        return removed

    @staticmethod
    def _verify_bookmark_identity(db, bookmark_id: int, *,
                                  expected_created_at: str | None = None,
                                  expected_url: str | None = None) -> sqlite3.Row:
        row = db.execute("SELECT id, url, created_at FROM active_bookmarks WHERE id=?", (bookmark_id,)).fetchone()
        if row is None:
            raise ValueError("此收藏不存在或已删除。")
        if expected_created_at and row["created_at"] != expected_created_at:
            raise ValueError("原收藏已被移除，在途任务结果已中止写入。")
        if expected_url and row["url"] != expected_url:
            raise ValueError("原收藏链接已变更，在途任务结果已中止写入。")
        return row

    def _remove_analysis_dir(self, directory: Path) -> None:
        try:
            checked_path(self.analysis_directory)
            target = checked_path(directory)
            if (target.resolve().is_relative_to(self.analysis_directory)
                    and target != self.analysis_directory
                    and target.exists() and target.is_dir()):
                shutil.rmtree(target, ignore_errors=True)
        except (OSError, ValueError):
            pass

    def _verified_analysis_file(self, bookmark_id: int, run_id: str, relpath: object) -> tuple[Path, int] | None:
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            return None
        if not isinstance(relpath, str) or not relpath or "\\" in relpath or ":" in relpath or "\x00" in relpath:
            return None
        parts = relpath.split("/")
        if len(parts) != 3 or parts[0] != f"bookmark-{bookmark_id}" or parts[1] != run_id:
            return None
        if not safe_basename(parts[2]) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.jpg", parts[2]):
            return None
        try:
            checked_path(self.analysis_directory)
            path = checked_path(self.analysis_directory.joinpath(*parts))
            if not path.resolve().is_relative_to(self.analysis_directory) or not path.is_file():
                return None
            size = path.stat().st_size
            if size <= 0:
                return None
            return path, size
        except (OSError, ValueError):
            return None

    @staticmethod
    def _analysis_summary_row(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        try:
            config = json.loads(row["detector_config"])
            if not isinstance(config, dict):
                config = {}
        except (ValueError, TypeError):
            config = {}
        return {
            "bookmark_id": row["bookmark_id"],
            "run_id": row["run_id"],
            "download_task_id": row["download_task_id"],
            "media_relpath": row["media_relpath"],
            "media_sha256": row["media_sha256"],
            "duration_seconds": row["duration_seconds"],
            "width": row["width"],
            "height": row["height"],
            "fps": row["fps"],
            "video_codec": row["video_codec"],
            "audio_codec": row["audio_codec"],
            "has_audio": bool(row["has_audio"]),
            "detector": row["detector"],
            "detector_config": config,
            "shot_count": row["shot_count"],
            "frame_count": row["frame_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _current_artifact(db, bookmark_id, table):
        return db.execute(f"""SELECT a.* FROM {table} a JOIN bookmarks b ON a.bookmark_id=b.id
            LEFT JOIN download_links l ON l.url=b.url
            WHERE b.id=? AND (COALESCE(l.media_sha256,'')='' OR l.media_sha256=a.media_sha256)""",
            (bookmark_id,)).fetchone()

    def get_preprocess_summary(self, bookmark_id: int) -> dict | None:
        bookmark_id = self._id(bookmark_id, "收藏")
        with self._connect() as db:
            row = self._current_artifact(db, bookmark_id, "media_analyses")
        return self._analysis_summary_row(row)

    @staticmethod
    def _finite_number(value: object, field: str, *, minimum: float = 0.0, maximum: float = 31536000.0,
                       strict_min: bool = False) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{field}必须是有效数值。")
        number = float(value)
        if not math.isfinite(number) or number > maximum or (number <= minimum if strict_min else number < minimum):
            raise ValueError(f"{field}超出有效范围。")
        return number

    @staticmethod
    def _positive_int(value: object, field: str, *, maximum: int = 16384) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
            raise ValueError(f"{field}必须是有效正整数。")
        return value

    def save_preprocess(self, bookmark_id: int, run: dict, *,
                        expected_created_at: str | None = None,
                        expected_url: str | None = None) -> tuple[dict, str | None]:
        """Atomically persist verified M2 media metadata, shots, and keyframes."""
        bookmark_id = self._id(bookmark_id, "收藏")
        if not isinstance(run, dict):
            raise ValueError("预处理结果必须是对象。")
        run_id = run.get("run_id")
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise ValueError("run_id 无效。")
        download_task_id = run.get("download_task_id")
        if download_task_id is not None and (not isinstance(download_task_id, str) or not re.fullmatch(r"[a-f0-9]{32}", download_task_id)):
            raise ValueError("download_task_id 无效。")
        media_relpath = _text(run.get("media_relpath", ""), 500, "媒体路径")
        if not media_relpath or "\\" in media_relpath or ":" in media_relpath or any(p in ("", ".", "..") for p in media_relpath.split("/")):
            raise ValueError("媒体相对路径无效。")
        media_sha256 = run.get("media_sha256")
        if not isinstance(media_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", media_sha256):
            raise ValueError("媒体哈希无效。")
        duration = self._finite_number(run.get("duration_seconds"), "视频时长", minimum=0.0, strict_min=True)
        width = self._positive_int(run.get("width"), "视频宽度")
        height = self._positive_int(run.get("height"), "视频高度")
        raw_fps = run.get("fps")
        fps = None if raw_fps is None else self._finite_number(raw_fps, "视频帧率", minimum=0.0, maximum=1000.0, strict_min=True)
        video_codec = _text(run.get("video_codec", ""), 64, "视频编码")
        audio_codec = _text(run.get("audio_codec", ""), 64, "音频编码")
        has_audio = run.get("has_audio")
        if not isinstance(has_audio, bool):
            raise ValueError("has_audio 必须是布尔值。")
        detector = _text(run.get("detector", ""), 64, "检测器")
        if not detector or not re.fullmatch(r"[a-z0-9_.-]+", detector):
            raise ValueError("检测器标识无效。")
        detector_config = run.get("detector_config", {})
        if not isinstance(detector_config, dict):
            raise ValueError("检测器配置必须是对象。")
        config_json = json.dumps(detector_config, ensure_ascii=False, allow_nan=False)
        if len(config_json) > 16384:
            raise ValueError("检测器配置过大。")

        raw_shots = run.get("shots")
        if not isinstance(raw_shots, list) or not 1 <= len(raw_shots) <= 2000:
            raise ValueError("镜头列表必须包含 1 到 2000 个镜头。")

        normalized_shots: list[dict] = []
        total_frames = 0
        for expected_idx, shot in enumerate(raw_shots, start=1):
            if not isinstance(shot, dict):
                raise ValueError("镜头记录必须是对象。")
            shot_index = shot.get("shot_index", expected_idx)
            if isinstance(shot_index, bool) or shot_index != expected_idx:
                raise ValueError("镜头序号必须从 1 连续递增。")
            start_s = self._finite_number(shot.get("start_seconds"), "镜头起始时间", minimum=0.0, maximum=duration + 0.05)
            end_s = self._finite_number(shot.get("end_seconds"), "镜头结束时间", minimum=0.0, maximum=duration + 0.05)
            start_s = round(min(max(0.0, start_s), duration), 4)
            end_s = round(min(max(start_s, end_s), duration), 4)
            start_frame = shot.get("start_frame")
            end_frame = shot.get("end_frame")
            if start_frame is not None or end_frame is not None:
                if (isinstance(start_frame, bool) or isinstance(end_frame, bool)
                        or not isinstance(start_frame, int) or not isinstance(end_frame, int)
                        or start_frame < 0 or end_frame < start_frame):
                    raise ValueError("镜头帧号无效。")
            raw_kfs = shot.get("keyframes")
            if not isinstance(raw_kfs, list) or not raw_kfs:
                raise ValueError(f"镜头 #{expected_idx} 缺少代表帧。")
            normalized_kfs: list[dict] = []
            for expected_kidx, kf in enumerate(raw_kfs, start=1):
                if not isinstance(kf, dict):
                    raise ValueError("关键帧记录必须是对象。")
                frame_index = kf.get("frame_index", expected_kidx)
                if isinstance(frame_index, bool) or frame_index != expected_kidx:
                    raise ValueError("关键帧序号必须从 1 连续递增。")
                ts = self._finite_number(kf.get("timestamp_seconds"), "关键帧时间码", minimum=0.0, maximum=duration + 0.05)
                if ts < start_s - 0.05 or ts > end_s + 0.05:
                    raise ValueError("关键帧时间码超出所属镜头范围。")
                ts = round(min(max(start_s, ts), end_s, duration), 4)
                verified = self._verified_analysis_file(bookmark_id, run_id, kf.get("relpath"))
                if verified is None:
                    raise ValueError("关键帧文件缺失、为空或路径越界。")
                _, actual_size = verified
                kf_width = self._positive_int(kf.get("width"), "关键帧宽度")
                kf_height = self._positive_int(kf.get("height"), "关键帧高度")
                declared_bytes = kf.get("bytes", actual_size)
                if isinstance(declared_bytes, bool) or declared_bytes != actual_size:
                    raise ValueError("关键帧字节数与磁盘文件不一致。")
                normalized_kfs.append({
                    "frame_index": frame_index,
                    "timestamp_seconds": ts,
                    "relpath": kf["relpath"],
                    "width": kf_width,
                    "height": kf_height,
                    "bytes": actual_size,
                })
                total_frames += 1
                if total_frames > 2000:
                    raise ValueError("关键帧总数超过上限（2000）。")
            normalized_shots.append({
                "shot_index": shot_index,
                "start_seconds": start_s,
                "end_seconds": end_s,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "keyframes": normalized_kfs,
            })

        now = _now()
        previous_run_id: str | None = None
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._verify_bookmark_identity(
                db, bookmark_id, expected_created_at=expected_created_at, expected_url=expected_url,
            )
            existing = db.execute("SELECT run_id, created_at FROM media_analyses WHERE bookmark_id=?", (bookmark_id,)).fetchone()
            if existing is not None:
                previous_run_id = existing["run_id"]
                created_at = existing["created_at"]
            else:
                created_at = now
            self._freeze_legacy_reports(db, bookmark_id)
            db.execute("DELETE FROM shots WHERE bookmark_id=?", (bookmark_id,))
            db.execute("""INSERT INTO media_analyses(
                    bookmark_id, download_task_id, media_relpath, media_sha256,
                    duration_seconds, width, height, fps, video_codec, audio_codec, has_audio,
                    detector, detector_config, run_id, shot_count, frame_count, created_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(bookmark_id) DO UPDATE SET
                    download_task_id=excluded.download_task_id,
                    media_relpath=excluded.media_relpath,
                    media_sha256=excluded.media_sha256,
                    duration_seconds=excluded.duration_seconds,
                    width=excluded.width,
                    height=excluded.height,
                    fps=excluded.fps,
                    video_codec=excluded.video_codec,
                    audio_codec=excluded.audio_codec,
                    has_audio=excluded.has_audio,
                    detector=excluded.detector,
                    detector_config=excluded.detector_config,
                    run_id=excluded.run_id,
                    shot_count=excluded.shot_count,
                    frame_count=excluded.frame_count,
                    updated_at=excluded.updated_at""",
                (bookmark_id, download_task_id, media_relpath, media_sha256,
                 round(duration, 4), width, height, round(fps, 4) if fps is not None else None,
                 video_codec, audio_codec, 1 if has_audio else 0,
                 detector, config_json, run_id, len(normalized_shots), total_frames, created_at, now))
            for shot in normalized_shots:
                cursor = db.execute(
                    "INSERT INTO shots(bookmark_id, shot_index, start_seconds, end_seconds, start_frame, end_frame) VALUES(?,?,?,?,?,?)",
                    (bookmark_id, shot["shot_index"], shot["start_seconds"], shot["end_seconds"],
                     shot["start_frame"], shot["end_frame"]),
                )
                shot_id = cursor.lastrowid
                db.executemany(
                    "INSERT INTO keyframes(bookmark_id, shot_id, frame_index, timestamp_seconds, relpath, width, height, bytes) VALUES(?,?,?,?,?,?,?,?)",
                    [(bookmark_id, shot_id, kf["frame_index"], kf["timestamp_seconds"],
                      kf["relpath"], kf["width"], kf["height"], kf["bytes"]) for kf in shot["keyframes"]],
                )
        stale_run = previous_run_id if previous_run_id and previous_run_id != run_id else None
        return self.get_preprocess(bookmark_id), stale_run

    def get_preprocess(self, bookmark_id: int) -> dict | None:
        bookmark_id = self._id(bookmark_id, "收藏")
        with self._connect() as db:
            db.execute("BEGIN")
            row = self._current_artifact(db, bookmark_id, "media_analyses")
            if row is None:
                return None
            shot_rows = db.execute("SELECT * FROM shots WHERE bookmark_id=? ORDER BY shot_index", (bookmark_id,)).fetchall()
            kf_rows = db.execute("SELECT * FROM keyframes WHERE bookmark_id=? ORDER BY shot_id, frame_index", (bookmark_id,)).fetchall()
        summary = self._analysis_summary_row(row)
        run_id = summary["run_id"]
        frames_by_shot: dict[int, list[dict]] = {}
        available_count = 0
        for kf in kf_rows:
            verified = self._verified_analysis_file(bookmark_id, run_id, kf["relpath"])
            available = verified is not None
            if available:
                available_count += 1
            frames_by_shot.setdefault(kf["shot_id"], []).append({
                "id": kf["id"],
                "shot_id": kf["shot_id"],
                "frame_index": kf["frame_index"],
                "timestamp_seconds": kf["timestamp_seconds"],
                "relpath": kf["relpath"],
                "width": kf["width"],
                "height": kf["height"],
                "bytes": kf["bytes"],
                "available": available,
                "url": f"/api/library/{bookmark_id}/keyframes/{kf['id']}",
            })
        shots = []
        for shot in shot_rows:
            shots.append({
                "id": shot["id"],
                "shot_index": shot["shot_index"],
                "start_seconds": shot["start_seconds"],
                "end_seconds": shot["end_seconds"],
                "duration_seconds": round(max(0.0, shot["end_seconds"] - shot["start_seconds"]), 4),
                "start_frame": shot["start_frame"],
                "end_frame": shot["end_frame"],
                "keyframes": frames_by_shot.get(shot["id"], []),
            })
        return {
            **summary,
            "frames_available": available_count,
            "files_intact": available_count == summary["frame_count"],
            "shots": shots,
        }

    def get_keyframe_path(self, bookmark_id: int, keyframe_id: int, *,
                          report_id: int | None = None) -> tuple[Path, dict] | None:
        bookmark_id = self._id(bookmark_id, "收藏")
        keyframe_id = self._id(keyframe_id, "关键帧")
        if report_id is not None:
            report_id = self._id(report_id, "分析报告")
            with self._connect() as db:
                rep_row = db.execute(
                    "SELECT preprocess_run_id, media_sha256, facts_json FROM analysis_reports WHERE id=? AND bookmark_id=?",
                    (report_id, bookmark_id),
                ).fetchone()
                if rep_row is None:
                    return None
                try:
                    facts_obj = json.loads(rep_row["facts_json"]) if rep_row["facts_json"] else {}
                except (ValueError, TypeError):
                    facts_obj = {}
                kf_snap = facts_obj.get("keyframe_snapshot")
                if isinstance(kf_snap, dict):
                    entry = kf_snap.get(str(keyframe_id))
                    if not isinstance(entry, dict):
                        return None
                    snap_run_id = entry.get("run_id") or rep_row["preprocess_run_id"]
                    verified = self._verified_analysis_file(bookmark_id, snap_run_id, entry.get("relpath"))
                    if verified is None:
                        return None
                    path, size = verified
                    return path, {
                        "id": keyframe_id,
                        "bookmark_id": bookmark_id,
                        "shot_id": entry.get("shot_id", 0),
                        "frame_index": entry.get("frame_index", 1),
                        "timestamp_seconds": entry.get("timestamp_seconds", 0.0),
                        "relpath": entry.get("relpath", ""),
                        "width": entry.get("width", 0),
                        "height": entry.get("height", 0),
                        "bytes": size,
                        "run_id": snap_run_id,
                    }
                if not rep_row["preprocess_run_id"]:
                    return None
        with self._connect() as db:
            row = db.execute(
                """SELECT k.id, k.bookmark_id, k.shot_id, k.frame_index, k.timestamp_seconds,
                          k.relpath, k.width, k.height, k.bytes, m.run_id, m.media_sha256
                   FROM keyframes AS k
                   JOIN media_analyses AS m ON m.bookmark_id = k.bookmark_id
                   WHERE k.id=? AND k.bookmark_id=?""",
                (keyframe_id, bookmark_id),
            ).fetchone()
        if row is None:
            return None
        if report_id is not None and (rep_row["preprocess_run_id"] != row["run_id"] or
                (rep_row["media_sha256"] and rep_row["media_sha256"] != row["media_sha256"])):
            return None
        verified = self._verified_analysis_file(bookmark_id, row["run_id"], row["relpath"])
        if verified is None:
            return None
        path, _ = verified
        return path, dict(row)

    @staticmethod
    def _transcript_summary_row(row: sqlite3.Row | None, *, include_text: bool = False) -> dict | None:
        if row is None:
            return None
        try:
            config = json.loads(row["config_json"])
            if not isinstance(config, dict):
                config = {}
        except (ValueError, TypeError):
            config = {}
        data = {
            "bookmark_id": row["bookmark_id"],
            "download_task_id": row["download_task_id"],
            "media_relpath": row["media_relpath"],
            "media_sha256": row["media_sha256"],
            "duration_seconds": row["duration_seconds"],
            "has_audio": bool(row["has_audio"]),
            "status": row["status"],
            "language": row["language"],
            "language_probability": row["language_probability"],
            "engine": row["engine"],
            "model": row["model"],
            "mode": row["mode"],
            "device": row["device"],
            "compute_type": row["compute_type"],
            "config": config,
            "segment_count": row["segment_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_text:
            data["full_text"] = row["full_text"]
        return data

    def get_transcript_summary(self, bookmark_id: int) -> dict | None:
        bookmark_id = self._id(bookmark_id, "收藏")
        with self._connect() as db:
            row = self._current_artifact(db, bookmark_id, "media_transcripts")
        return self._transcript_summary_row(row, include_text=False)

    def save_transcript(self, bookmark_id: int, run: dict, *,
                        expected_created_at: str | None = None,
                        expected_url: str | None = None) -> dict:
        """Atomically persist M3 transcript metadata and timestamped segments."""
        bookmark_id = self._id(bookmark_id, "收藏")
        if not isinstance(run, dict):
            raise ValueError("转录结果必须是对象。")
        status = run.get("status")
        if status not in ("completed", "skipped_no_audio", "skipped_no_speech"):
            raise ValueError("转录状态无效。")
        mode = run.get("mode")
        if mode not in ("speech", "music", "vocal_sep"):
            raise ValueError("转录模式无效。")
        download_task_id = run.get("download_task_id")
        if download_task_id is not None and (not isinstance(download_task_id, str) or not re.fullmatch(r"[a-f0-9]{32}", download_task_id)):
            raise ValueError("download_task_id 无效。")
        media_relpath = _text(run.get("media_relpath", ""), 500, "媒体路径")
        if not media_relpath or "\\" in media_relpath or ":" in media_relpath or any(p in ("", ".", "..") for p in media_relpath.split("/")):
            raise ValueError("媒体相对路径无效。")
        media_sha256 = run.get("media_sha256")
        if not isinstance(media_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", media_sha256):
            raise ValueError("媒体哈希无效。")
        duration = self._finite_number(run.get("duration_seconds"), "视频时长", minimum=0.0, strict_min=True)
        has_audio = run.get("has_audio")
        if not isinstance(has_audio, bool):
            raise ValueError("has_audio 必须是布尔值。")
        language = _text(run.get("language", ""), 32, "语种")
        raw_prob = run.get("language_probability")
        prob = None if raw_prob is None else round(self._finite_number(raw_prob, "语种置信度", minimum=0.0, maximum=1.0), 4)
        engine = _text(run.get("engine", ""), 64, "转录引擎")
        if not engine or not re.fullmatch(r"[a-z0-9_.-]+", engine):
            raise ValueError("转录引擎标识无效。")
        model = _text(run.get("model", ""), 128, "转录模型")
        if not model:
            raise ValueError("转录模型不能为空。")
        device = _text(run.get("device", ""), 32, "设备")
        compute_type = _text(run.get("compute_type", ""), 32, "计算精度")
        config = run.get("config", {})
        if not isinstance(config, dict):
            raise ValueError("转录配置必须是对象。")
        config_json = json.dumps(config, ensure_ascii=False, allow_nan=False)
        if len(config_json) > 16384:
            raise ValueError("转录配置过大。")

        raw_segments = run.get("segments", [])
        if not isinstance(raw_segments, list) or len(raw_segments) > 20000:
            raise ValueError("转录句段列表无效或超出上限（20000）。")
        normalized_segments: list[tuple[float, float, str, str]] = []
        for seg in raw_segments:
            if not isinstance(seg, dict):
                raise ValueError("转录句段必须是对象。")
            start_s = self._finite_number(seg.get("start_seconds"), "句段开始时间", minimum=0.0, maximum=duration + 0.2)
            end_s = self._finite_number(seg.get("end_seconds"), "句段结束时间", minimum=0.0, maximum=duration + 0.2)
            start_s = round(min(max(0.0, start_s), duration), 4)
            end_s = round(min(max(start_s, end_s), duration), 4)
            text = _text(seg.get("text", ""), 4000, "句段文本")
            notes = _text(seg.get("notes", ""), 4000, "句段备注")
            if not text:
                continue
            normalized_segments.append((start_s, end_s, text, notes))

        if status == "completed" and not normalized_segments:
            raise ValueError("已完成转录必须包含至少一条非空句段。")
        if status != "completed" and normalized_segments:
            raise ValueError("已跳过状态不得包含非空转录句段。")

        full_text = "\n".join(item[2] for item in normalized_segments)[:2_000_000]
        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._verify_bookmark_identity(
                db, bookmark_id, expected_created_at=expected_created_at, expected_url=expected_url,
            )
            existing = db.execute("SELECT created_at FROM media_transcripts WHERE bookmark_id=?", (bookmark_id,)).fetchone()
            created_at = existing["created_at"] if existing is not None else now
            self._freeze_legacy_reports(db, bookmark_id)
            db.execute("DELETE FROM segments WHERE bookmark_id=?", (bookmark_id,))
            if normalized_segments:
                db.executemany(
                    "INSERT INTO segments(bookmark_id, start_seconds, end_seconds, text, notes) VALUES(?,?,?,?,?)",
                    [(bookmark_id, s, e, t, n) for s, e, t, n in normalized_segments],
                )
            db.execute(
                """INSERT INTO media_transcripts(
                    bookmark_id, download_task_id, media_relpath, media_sha256,
                    duration_seconds, has_audio, status, language, language_probability,
                    engine, model, mode, device, compute_type, config_json,
                    segment_count, full_text, created_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(bookmark_id) DO UPDATE SET
                    download_task_id=excluded.download_task_id,
                    media_relpath=excluded.media_relpath,
                    media_sha256=excluded.media_sha256,
                    duration_seconds=excluded.duration_seconds,
                    has_audio=excluded.has_audio,
                    status=excluded.status,
                    language=excluded.language,
                    language_probability=excluded.language_probability,
                    engine=excluded.engine,
                    model=excluded.model,
                    mode=excluded.mode,
                    device=excluded.device,
                    compute_type=excluded.compute_type,
                    config_json=excluded.config_json,
                    segment_count=excluded.segment_count,
                    full_text=excluded.full_text,
                    updated_at=excluded.updated_at""",
                (bookmark_id, download_task_id, media_relpath, media_sha256,
                 round(duration, 4), 1 if has_audio else 0, status, language, prob,
                 engine, model, mode, device, compute_type, config_json,
                 len(normalized_segments), full_text, created_at, now),
            )
        return self.get_transcript(bookmark_id)

    def get_transcript(self, bookmark_id: int) -> dict | None:
        bookmark_id = self._id(bookmark_id, "收藏")
        with self._connect() as db:
            db.execute("BEGIN")
            row = self._current_artifact(db, bookmark_id, "media_transcripts")
            if row is None:
                return None
            seg_rows = db.execute(
                "SELECT id, start_seconds, end_seconds, text, notes FROM segments WHERE bookmark_id=? ORDER BY start_seconds, id",
                (bookmark_id,),
            ).fetchall()
        summary = self._transcript_summary_row(row, include_text=True)
        summary["segments"] = [
            {
                "id": seg["id"],
                "start_seconds": seg["start_seconds"],
                "end_seconds": seg["end_seconds"],
                "text": seg["text"],
                "notes": seg["notes"],
            }
            for seg in seg_rows
        ]
        return summary

    def last_report_skipped_transcript(self, bookmark_id: int, digest: str) -> bool:
        with self._connect() as db:
            row = db.execute("""SELECT facts_json FROM analysis_reports
                WHERE bookmark_id=? AND media_sha256=? ORDER BY id DESC LIMIT 1""",
                (bookmark_id, digest)).fetchone()
        return bool(row and json.loads(row[0]).get("transcript_status") == "skipped_by_user")

    def count_reports(self, bookmark_id: int) -> int:
        return self.report_stats(bookmark_id)[0]

    def report_stats(self, bookmark_id: int) -> tuple[int, int | None]:
        stats = self._analysis_stats(bookmark_id)
        return stats["cnt"], stats["latest_id"]

    def _analysis_stats(self, bookmark_id: int) -> sqlite3.Row:
        # Count stored inputs even if relinking changed the current media digest.
        bookmark_id = self._id(bookmark_id, "收藏")
        with self._connect() as db:
            return db.execute("""SELECT COUNT(*) AS cnt, MAX(id) AS latest_id,
                COALESCE((SELECT shot_count FROM media_analyses WHERE bookmark_id=?1), 0) AS shots,
                COALESCE((SELECT frame_count FROM media_analyses WHERE bookmark_id=?1), 0) AS frames,
                COALESCE((SELECT segment_count FROM media_transcripts WHERE bookmark_id=?1),
                         (SELECT COUNT(*) FROM segments WHERE bookmark_id=?1)) AS segments
                FROM analysis_reports WHERE bookmark_id=?1""", (bookmark_id,)).fetchone()

    def save_vision_observation(self, bookmark_id: int, data: dict, *,
                                expected_created_at: str | None = None,
                                expected_url: str | None = None) -> dict:
        """Cache objective per-frame/shot visual facts for reuse across reasoning models."""
        bookmark_id = self._id(bookmark_id, "收藏")
        if not isinstance(data, dict):
            raise ValueError("视觉观察结果必须是对象。")
        run_id = data.get("preprocess_run_id")
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise ValueError("preprocess_run_id 无效。")
        provider_name = _text(data.get("vision_provider_name", ""), 120, "视觉模型配置名")
        vision_model = _text(data.get("vision_model", ""), 128, "视觉模型名")
        if not provider_name or not vision_model:
            raise ValueError("视觉观察记录缺少模型标识。")
        frame_ids = data.get("frame_ids", [])
        if not isinstance(frame_ids, list) or not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in frame_ids):
            raise ValueError("frame_ids 必须是正整数列表。")
        observations = data.get("observations", [])
        if not isinstance(observations, list) or not observations:
            raise ValueError("observations 必须是非空列表。")
        usage = data.get("usage", {})
        if not isinstance(usage, dict):
            raise ValueError("usage 必须是对象。")
        frame_ids_json = json.dumps(frame_ids, ensure_ascii=False, allow_nan=False)
        obs_json = json.dumps(observations, ensure_ascii=False, allow_nan=False)
        usage_json = json.dumps(usage, ensure_ascii=False, allow_nan=False)
        if len(obs_json) > 512 * 1024:
            raise ValueError("视觉观察结果超过大小上限。")
        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._verify_bookmark_identity(
                db, bookmark_id, expected_created_at=expected_created_at, expected_url=expected_url,
            )
            db.execute(
                """INSERT INTO vision_observations(
                    bookmark_id, preprocess_run_id, vision_provider_name, vision_model,
                    frame_ids_json, observations_json, usage_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(bookmark_id, preprocess_run_id, vision_model) DO UPDATE SET
                    vision_provider_name=excluded.vision_provider_name,
                    frame_ids_json=excluded.frame_ids_json,
                    observations_json=excluded.observations_json,
                    usage_json=excluded.usage_json,
                    created_at=excluded.created_at""",
                (bookmark_id, run_id, provider_name, vision_model, frame_ids_json, obs_json, usage_json, now),
            )
        return self.get_vision_observation(bookmark_id, run_id, vision_model)

    def get_vision_observation(self, bookmark_id: int, preprocess_run_id: str,
                               vision_model: str | None = None) -> dict | None:
        bookmark_id = self._id(bookmark_id, "收藏")
        if not isinstance(preprocess_run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", preprocess_run_id):
            return None
        with self._connect() as db:
            if vision_model:
                row = db.execute(
                    """SELECT * FROM vision_observations
                       WHERE bookmark_id=? AND preprocess_run_id=? AND vision_model=?""",
                    (bookmark_id, preprocess_run_id, vision_model),
                ).fetchone()
            else:
                row = db.execute(
                    """SELECT * FROM vision_observations
                       WHERE bookmark_id=? AND preprocess_run_id=?
                       ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (bookmark_id, preprocess_run_id),
                ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "bookmark_id": row["bookmark_id"],
            "preprocess_run_id": row["preprocess_run_id"],
            "vision_provider_name": row["vision_provider_name"],
            "vision_model": row["vision_model"],
            "frame_ids": json.loads(row["frame_ids_json"]),
            "observations": json.loads(row["observations_json"]),
            "usage": json.loads(row["usage_json"]),
            "created_at": row["created_at"],
        }

    @staticmethod
    def snapshot_inputs(facts, chapters, run_id, frames, transcript):
        """Freeze only the supplied inputs. An empty snapshot is final, never a live lookup."""
        if "keyframe_snapshot" not in facts:
            wanted = {kid for ch in chapters for kid in ch.get("keyframe_ids", [])}
            wanted.update(k for k in (facts.get("sampled_keyframe_ids") or []) if type(k) is int)
            if frames:
                cover = min(frames, key=lambda k: (k["timestamp_seconds"], k["id"]))["id"]
                facts["cover_keyframe_id"] = cover
                wanted.add(cover)
            fields = ("shot_id", "frame_index", "timestamp_seconds", "relpath", "width", "height")
            facts["keyframe_snapshot"] = {
                str(k["id"]): {"run_id": run_id, **{field: k[field] for field in fields}}
                for k in frames if k["id"] in wanted
            }
        if "transcript_snapshot" in facts:
            return
        status = facts.get("transcript_status")
        if not transcript or status not in (None, "", "completed"):
            facts["transcript_snapshot"] = {
                "status": status if status and status != "completed" else "unavailable",
                "segments": [], "segment_count": 0,
            }
            return
        fields = ("bookmark_id", "media_sha256", "status", "language", "language_probability",
                  "engine", "model", "mode", "device")
        segments = [{field: seg[field] for field in ("id", "start_seconds", "end_seconds", "text")}
                    for seg in transcript["segments"]]
        facts["transcript_snapshot"] = {
            **{field: transcript.get(field) for field in fields}, "segment_count": len(segments),
            "truncated": False, "segments": segments,
        }

    def _snapshot_stored_inputs(self, db, facts, chapters, bid, run_id, digest, created_at=None):
        if "keyframe_snapshot" in facts and "transcript_snapshot" in facts:
            return
        frames = []
        if run_id and "keyframe_snapshot" not in facts:
            frames = db.execute("""SELECT k.* FROM keyframes k JOIN media_analyses a
                ON k.bookmark_id=a.bookmark_id WHERE k.bookmark_id=? AND a.run_id=?
                AND (?='' OR a.media_sha256=?)""", (bid, run_id, digest, digest)).fetchall()
        transcript = None
        if "transcript_snapshot" not in facts and digest and facts.get("transcript_status") in (None, "", "completed"):
            row = db.execute("SELECT * FROM media_transcripts WHERE bookmark_id=? AND media_sha256=?",
                             (bid, digest)).fetchone()
            # A matching video alone cannot distinguish successive transcriptions.
            if (row and row["status"] == "completed"
                    and (created_at is None or (row["updated_at"] and row["updated_at"] <= created_at))
                    and all(facts.get("transcript_" + key, row[key]) == row[key]
                            for key in ("language", "model", "mode", "segment_count"))):
                transcript = dict(row)
                transcript["segments"] = db.execute(
                    "SELECT id,start_seconds,end_seconds,text FROM segments WHERE bookmark_id=? ORDER BY start_seconds,id",
                    (bid,)).fetchall()
        self.snapshot_inputs(facts, chapters, run_id, frames, transcript)

    @staticmethod
    def _source_snapshot(db, bid, facts):
        row = db.execute("SELECT title,url,source,author FROM bookmarks WHERE id=?", (bid,)).fetchone()
        return {name: facts.get("bookmark_" + name) or row[name] for name in row.keys()}

    def _freeze_legacy_reports(self, db, bookmark_id, *, upgrade=False):
        # Finish old reports before replacing or removing any live input.
        sql = "SELECT * FROM analysis_reports WHERE bookmark_id=?"
        if not upgrade:
            sql += """ AND (instr(facts_json, '"keyframe_snapshot"')=0
                        OR instr(facts_json, '"transcript_snapshot"')=0)"""
        for row in db.execute(sql, (bookmark_id,)).fetchall():
            facts = json.loads(row["facts_json"])
            facts.setdefault("source_snapshot", self._source_snapshot(db, bookmark_id, facts))
            old = facts.get("transcript_snapshot") or {}
            if old.get("truncated"):
                del facts["transcript_snapshot"]
            self._snapshot_stored_inputs(db, facts, json.loads(row["chapters_json"]), bookmark_id,
                                         row["preprocess_run_id"], row["media_sha256"], row["created_at"])
            if old.get("truncated"):
                # Never splice text from an unrelated replacement into a historical report.
                recovered = facts["transcript_snapshot"]["segments"]
                prefix = old["segments"]
                if len(recovered) <= len(prefix) or recovered[:len(prefix)] != prefix:
                    facts["transcript_snapshot"] = old
            encoded = json.dumps(facts, ensure_ascii=False)
            if encoded != row["facts_json"]:
                db.execute("UPDATE analysis_reports SET facts_json=? WHERE id=?", (encoded, row["id"]))
            self._index_report_row(db, dict(row, facts_json=encoded))

    def save_report(self, bookmark_id: int, report: dict, *,
                    expected_created_at: str | None = None,
                    expected_url: str | None = None) -> dict:
        """Persist a new 1:N AI analysis report for bookmark_id without overwriting prior reports."""
        bookmark_id = self._id(bookmark_id, "收藏")
        if not isinstance(report, dict):
            raise ValueError("分析报告必须是对象。")
        pipeline_mode = report.get("pipeline_mode")
        if pipeline_mode not in ("single_vlm", "two_stage", "text_only"):
            raise ValueError("pipeline_mode 无效。")
        preprocess_run_id = report.get("preprocess_run_id")
        if preprocess_run_id is not None and (not isinstance(preprocess_run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", preprocess_run_id)):
            raise ValueError("preprocess_run_id 无效。")
        media_sha256 = report.get("media_sha256", "")
        if media_sha256 and (not isinstance(media_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", media_sha256)):
            raise ValueError("media_sha256 无效。")
        provider_id = _text(report.get("provider_id", ""), 64, "模型配置编号")
        provider_name = _text(report.get("provider_name", ""), 120, "模型配置名")
        model = _text(report.get("model", ""), 128, "模型名")
        if not provider_name or not model:
            raise ValueError("分析报告缺少模型名称。")
        vision_provider_name = _text(report.get("vision_provider_name", ""), 120, "视觉模型配置名")
        vision_model = _text(report.get("vision_model", ""), 128, "视觉模型名")
        prompt_focus = _text(report.get("prompt_focus", ""), 500, "分析焦点")
        title = _text(report.get("title", ""), 300, "报告标题")
        if not title:
            raise ValueError("报告标题不能为空。")
        category = _text(report.get("category", ""), 80, "报告分类")
        abstract = _text(report.get("abstract", ""), 4000, "报告摘要")
        question = _text(report.get("question", ""), 1000, "研究问题")
        suggested_tags = _tags(report.get("suggested_tags", []))
        facts = report.get("facts", {})
        if not isinstance(facts, dict):
            raise ValueError("facts 必须是对象。")
        usage = report.get("usage", {})
        if not isinstance(usage, dict):
            raise ValueError("usage 必须是对象。")

        raw_chapters = report.get("chapters")
        if not isinstance(raw_chapters, list) or not 1 <= len(raw_chapters) <= 50:
            raise ValueError("报告必须包含 1 到 50 个章节。")
        normalized_chapters: list[dict] = []
        for idx, ch in enumerate(raw_chapters, start=1):
            if not isinstance(ch, dict):
                raise ValueError("章节必须是对象。")
            start_s = self._finite_number(ch.get("start_seconds", 0.0), "章节开始时间", minimum=0.0)
            end_s = self._finite_number(ch.get("end_seconds", start_s), "章节结束时间", minimum=start_s)
            ch_title = _text(ch.get("title", ""), 200, "章节标题")
            if not ch_title:
                raise ValueError(f"第 {idx} 章缺少标题。")
            kf_ids = ch.get("keyframe_ids", [])
            if not isinstance(kf_ids, list) or not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in kf_ids):
                raise ValueError("章节 keyframe_ids 必须是正整数列表。")
            normalized_chapters.append({
                "id": _text(ch.get("id", f"ch-{idx}"), 64, "章节标识") or f"ch-{idx}",
                "chapter_index": idx,
                "start_seconds": round(start_s, 4),
                "end_seconds": round(end_s, 4),
                "title": ch_title,
                "summary": _text(ch.get("summary", ""), 4000, "章节概述"),
                "body": _text(ch.get("body", ""), 16000, "章节正文"),
                "observation": _text(ch.get("observation", ""), 6000, "画面观察"),
                "method": _text(ch.get("method", ""), 6000, "方法拆解"),
                "takeaway": _text(ch.get("takeaway", ""), 2000, "创作启发"),
                "keyframe_ids": list(dict.fromkeys(kf_ids))[:12],
            })

        facts_copy = dict(facts)
        core_facts_for_limit = {k: v for k, v in facts_copy.items() if k not in ("keyframe_snapshot", "transcript_snapshot")}
        tags_json = json.dumps(suggested_tags, ensure_ascii=False, allow_nan=False)
        core_facts_json = json.dumps(core_facts_for_limit, ensure_ascii=False, allow_nan=False)
        chapters_json = json.dumps(normalized_chapters, ensure_ascii=False, allow_nan=False)
        usage_json = json.dumps(usage, ensure_ascii=False, allow_nan=False)
        if len(chapters_json) + len(core_facts_json) > 1024 * 1024:
            raise ValueError("分析报告内容超过 1 MB 上限。")

        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._verify_bookmark_identity(
                db, bookmark_id, expected_created_at=expected_created_at, expected_url=expected_url,
            )

            facts_copy["source_snapshot"] = self._source_snapshot(db, bookmark_id, facts_copy)
            self._snapshot_stored_inputs(db, facts_copy, normalized_chapters, bookmark_id,
                                         preprocess_run_id, media_sha256)
            facts_json = json.dumps(facts_copy, ensure_ascii=False, allow_nan=False)
            cursor = db.execute(
                """INSERT INTO analysis_reports(
                    bookmark_id, preprocess_run_id, media_sha256,
                    provider_id, provider_name, model, vision_provider_name, vision_model,
                    pipeline_mode, prompt_focus, title, category, abstract, question,
                    suggested_tags_json, facts_json, chapters_json, usage_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (bookmark_id, preprocess_run_id, media_sha256,
                 provider_id, provider_name, model, vision_provider_name, vision_model,
                 pipeline_mode, prompt_focus, title, category, abstract, question,
                 tags_json, facts_json, chapters_json, usage_json, now),
            )
            report_id = cursor.lastrowid
            inserted_row = db.execute("SELECT * FROM analysis_reports WHERE id=?", (report_id,)).fetchone()
            if inserted_row is not None:
                self._index_report_row(db, inserted_row)
        return self.get_report(report_id)

    def _hydrate_report_row(self, db, row: sqlite3.Row, *, include_chapters: bool = True) -> dict:
        report_id = row["id"]
        bookmark_id = row["bookmark_id"]
        chapters = json.loads(row["chapters_json"]) if include_chapters else None
        facts_obj = json.loads(row["facts_json"])
        if include_chapters:
            self._snapshot_stored_inputs(db, facts_obj, chapters, bookmark_id, row["preprocess_run_id"],
                                         row["media_sha256"], row["created_at"])
        figure_map = facts_obj.get("figure_map") if isinstance(facts_obj.get("figure_map"), dict) else {}
        kf_snap = facts_obj.get("keyframe_snapshot") if isinstance(facts_obj.get("keyframe_snapshot"), dict) else None

        if include_chapters and isinstance(chapters, list):
            kf_map: dict[int, dict] = {}
            if kf_snap is not None:
                for raw_kid, entry in kf_snap.items():
                    if not isinstance(entry, dict) or not str(raw_kid).isdigit():
                        continue
                    kid = int(raw_kid)
                    snap_run = entry.get("run_id") or row["preprocess_run_id"]
                    verified = self._verified_analysis_file(bookmark_id, snap_run, entry.get("relpath"))
                    raw_fig = figure_map.get(str(kid))
                    fig_num = int(raw_fig) if isinstance(raw_fig, int) and raw_fig > 0 else None
                    kf_map[kid] = {
                        "id": kid,
                        "shot_id": entry.get("shot_id", 0),
                        "timestamp_seconds": entry.get("timestamp_seconds", 0.0),
                        "width": entry.get("width", 0),
                        "height": entry.get("height", 0),
                        "available": verified is not None,
                        "url": f"/api/library/{bookmark_id}/keyframes/{kid}?report={report_id}",
                        "figure_number": fig_num,
                    }
            for ch in chapters:
                ch["keyframes"] = [
                    kf_map[kid] if kid in kf_map else {
                        "id": kid,
                        "shot_id": 0,
                        "timestamp_seconds": ch.get("start_seconds", 0.0),
                        "width": 0,
                        "height": 0,
                        "available": False,
                        "url": f"/api/library/{bookmark_id}/keyframes/{kid}?report={report_id}",
                        "figure_number": int(figure_map[str(kid)]) if str(kid) in figure_map and isinstance(figure_map[str(kid)], int) else None,
                    }
                    for kid in ch.get("keyframe_ids", [])
                ]
                # Keep historical CleanReports contract: omit unavailable frames unless explicitly tracked
                ch["keyframes"] = [item for item in ch["keyframes"] if item.get("available")]

        cover_keyframe_url = None
        resolved_cover = None
        if kf_snap is not None:
            cover_id = facts_obj.get("cover_keyframe_id")
            candidate_entries: list[tuple[float, int, dict]] = []
            for raw_kid, entry in kf_snap.items():
                if isinstance(entry, dict) and str(raw_kid).isdigit():
                    candidate_entries.append((float(entry.get("timestamp_seconds") or 0.0), int(raw_kid), entry))
            candidate_entries.sort(key=lambda t: (0 if t[1] == cover_id else 1, t[0], t[1]))
            for _, kid, entry in candidate_entries:
                snap_run = entry.get("run_id") or row["preprocess_run_id"]
                if self._verified_analysis_file(bookmark_id, snap_run, entry.get("relpath")) is not None:
                    resolved_cover = kid
                    cover_keyframe_url = f"/api/library/{bookmark_id}/keyframes/{kid}?report={report_id}"
                    break
        elif row["preprocess_run_id"]:
            prep_row = db.execute("SELECT run_id, media_sha256 FROM media_analyses WHERE bookmark_id=?", (bookmark_id,)).fetchone()
            if (prep_row is not None and prep_row["run_id"] == row["preprocess_run_id"]
                    and (not row["media_sha256"] or row["media_sha256"] == prep_row["media_sha256"])):
                first_kf = db.execute(
                    "SELECT id, relpath FROM keyframes WHERE bookmark_id=? ORDER BY timestamp_seconds, id LIMIT 1",
                    (bookmark_id,),
                ).fetchone()
                if first_kf is not None and self._verified_analysis_file(bookmark_id, prep_row["run_id"], first_kf["relpath"]) is not None:
                    cover_keyframe_url = f"/api/library/{bookmark_id}/keyframes/{first_kf['id']}?report={report_id}"

        source = facts_obj.get("source_snapshot") or {}
        public_facts = (
            facts_obj
            if include_chapters
            else {k: v for k, v in facts_obj.items() if k not in ("keyframe_snapshot", "transcript_snapshot")}
        )
        result = {
            "id": report_id,
            "bookmark_id": bookmark_id,
            "bookmark_removed": bool(row["bookmark_removed"]),
            "bookmark_title": source.get("title", row["bookmark_title"]),
            "bookmark_url": source.get("url", row["bookmark_url"]),
            "bookmark_source": source.get("source", row["bookmark_source"]),
            "bookmark_author": source.get("author", row["bookmark_author"]),
            "cover_keyframe_url": cover_keyframe_url,
            "preprocess_run_id": row["preprocess_run_id"],
            "media_sha256": row["media_sha256"],
            "provider_id": row["provider_id"],
            "provider_name": row["provider_name"],
            "model": row["model"][7:] if isinstance(row["model"], str) and row["model"].lower().startswith("models/") else row["model"],
            "vision_provider_name": row["vision_provider_name"],
            "vision_model": row["vision_model"][7:] if isinstance(row["vision_model"], str) and row["vision_model"].lower().startswith("models/") else row["vision_model"],
            "pipeline_mode": row["pipeline_mode"],
            "prompt_focus": row["prompt_focus"],
            "template": facts_obj.get("analysis_template") or "visual",
            "highlights": facts_obj.get("highlights") if isinstance(facts_obj.get("highlights"), dict) else None,
            "section_labels": facts_obj.get("section_labels") if isinstance(facts_obj.get("section_labels"), dict) else None,
            "title": row["title"],
            "category": row["category"],
            "abstract": row["abstract"],
            "question": row["question"],
            "suggested_tags": json.loads(row["suggested_tags_json"]),
            "facts": public_facts,
            "usage": json.loads(row["usage_json"]),
            "ai_generated": True,
            "chapter_count": len(json.loads(row["chapters_json"])) if not include_chapters else len(chapters),
            "created_at": row["created_at"],
        }
        if include_chapters:
            result["chapters"] = chapters
            result["cover_keyframe_id"] = resolved_cover
        return result

    def get_report(self, report_id: int) -> dict | None:
        report_id = self._id(report_id, "分析报告")
        with self._connect() as db:
            db.execute("BEGIN")
            row = db.execute(
                """SELECT r.*, b.title AS bookmark_title, b.url AS bookmark_url,
                          b.source AS bookmark_source, b.author AS bookmark_author,
                          b.id IN (SELECT bookmark_id FROM removed_bookmarks) AS bookmark_removed
                   FROM analysis_reports AS r
                   JOIN bookmarks AS b ON b.id = r.bookmark_id
                   WHERE r.id=?""",
                (report_id,),
            ).fetchone()
            if row is None:
                return None
            return self._hydrate_report_row(db, row, include_chapters=True)

    def _search_where_clause(self, terms: list[str]) -> tuple[str, list, bool]:
        """Return (sql_predicate_on_alias_d, params, used_fts_join)."""
        fts_terms = [t for t in terms if len(t) >= 3]
        like_terms = [t for t in terms if len(t) < 3] if self.fts5_trigram else list(terms)
        clauses: list[str] = []
        params: list = []
        used_fts = False
        if self.fts5 and self.fts5_trigram and fts_terms:
            match_expr = " AND ".join('"' + t.replace('"', '""') + '"' for t in fts_terms)
            clauses.append("d.id IN (SELECT rowid FROM search_docs_fts WHERE search_docs_fts MATCH ?)")
            params.append(match_expr)
            used_fts = True
        for term in like_terms:
            like = "%" + _escape_like(term) + "%"
            clauses.append("(d.title LIKE ? ESCAPE '\\' OR d.body LIKE ? ESCAPE '\\' OR d.extra LIKE ? ESCAPE '\\')")
            params.extend([like, like, like])
        return (" AND ".join(clauses) if clauses else "1=1"), params, used_fts

    def search(self, q: str = "", *, scope: str = "all", bookmark_id: int | None = None, limit: int = 50) -> dict:
        """Full-library FTS5 search across bookmarks, report metadata/chapters, and transcript segments."""
        q = _text(q, 500, "搜索词")
        if scope not in ("all", "bookmarks", "reports", "transcripts"):
            raise ValueError("搜索范围仅支持 all、bookmarks、reports 或 transcripts。")
        if bookmark_id is not None:
            bookmark_id = self._id(bookmark_id, "收藏")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("返回条数必须是 1 到 200 之间的整数。")

        engine = "fts5_trigram" if (self.fts5 and self.fts5_trigram) else ("fts5" if self.fts5 else "like")
        empty_counts = {"total": 0, "bookmarks": 0, "reports": 0, "transcripts": 0}
        if not q:
            return {"query": "", "scope": scope, "engine": engine, "counts": empty_counts, "results": []}

        terms = list(dict.fromkeys(part for part in re.split(r"\s+", q) if part))[:8]
        predicate, pred_params, used_fts = self._search_where_clause(terms)

        current_segment = """(d.doc_type != 'transcript_segment' OR d.report_id IS NOT NULL OR (
            NOT EXISTS (SELECT 1 FROM search_docs snap WHERE snap.doc_type='transcript_segment'
                AND snap.report_id IS NOT NULL AND snap.bookmark_id=d.bookmark_id
                AND snap.start_seconds=d.start_seconds AND snap.end_seconds=d.end_seconds AND snap.body=d.body)
            AND NOT EXISTS (
            SELECT 1 FROM bookmarks bm JOIN download_links dl ON dl.url=bm.url
            JOIN media_transcripts mt ON mt.bookmark_id=bm.id
            WHERE bm.id=d.bookmark_id AND dl.media_sha256!='' AND dl.media_sha256!=mt.media_sha256)))"""
        # Only bookmark hits require a library card.
        visible = "(d.doc_type != 'bookmark' OR d.bookmark_id NOT IN (SELECT bookmark_id FROM removed_bookmarks))"
        base_clauses = [predicate, current_segment, visible]
        base_params = list(pred_params)
        if bookmark_id is not None:
            base_clauses.append("d.bookmark_id = ?")
            base_params.append(bookmark_id)
        base_where = " AND ".join(base_clauses)

        scope_types = {
            "all": None,
            "bookmarks": ("bookmark",),
            "reports": ("report_meta", "report_chapter"),
            "transcripts": ("transcript_segment",),
        }[scope]

        query_clauses = list(base_clauses)
        query_params = list(base_params)
        if scope_types is not None:
            placeholders = ",".join("?" for _ in scope_types)
            query_clauses.append(f"d.doc_type IN ({placeholders})")
            query_params.extend(scope_types)
        query_where = " AND ".join(query_clauses)

        fts_match_for_rank = None
        if used_fts and self.fts5_trigram:
            fts_terms = [t for t in terms if len(t) >= 3]
            if fts_terms:
                fts_match_for_rank = " AND ".join('"' + t.replace('"', '""') + '"' for t in fts_terms)

        with self._connect() as db:
            count_rows = db.execute(
                f"SELECT d.doc_type, COUNT(*) AS cnt FROM search_docs AS d WHERE {base_where} GROUP BY d.doc_type",
                base_params,
            ).fetchall()
            raw_counts = {row["doc_type"]: int(row["cnt"]) for row in count_rows}
            counts = {
                "bookmarks": raw_counts.get("bookmark", 0),
                "reports": raw_counts.get("report_meta", 0) + raw_counts.get("report_chapter", 0),
                "transcripts": raw_counts.get("transcript_segment", 0),
            }
            counts["total"] = counts["bookmarks"] + counts["reports"] + counts["transcripts"]

            if fts_match_for_rank is not None:
                # Avoid executing the FTS5 MATCH subquery twice when joining search_docs_fts directly.
                extra_clauses: list[str] = [current_segment, visible]
                extra_params: list = []
                for term in terms:
                    if len(term) < 3:
                        like = "%" + _escape_like(term) + "%"
                        extra_clauses.append("(d.title LIKE ? ESCAPE '\\' OR d.body LIKE ? ESCAPE '\\' OR d.extra LIKE ? ESCAPE '\\')")
                        extra_params.extend([like, like, like])
                if bookmark_id is not None:
                    extra_clauses.append("d.bookmark_id = ?")
                    extra_params.append(bookmark_id)
                if scope_types is not None:
                    placeholders = ",".join("?" for _ in scope_types)
                    extra_clauses.append(f"d.doc_type IN ({placeholders})")
                    extra_params.extend(scope_types)
                extra_sql = (" AND " + " AND ".join(extra_clauses)) if extra_clauses else ""
                rows = db.execute(
                    f"""SELECT d.*,
                               b.title AS bookmark_title, b.source AS bookmark_source, b.author AS bookmark_author,
                               b.folder_id AS bookmark_folder_id,
                               r.title AS report_title, r.model AS report_model, r.provider_name AS report_provider_name,
                               r.category AS report_category, r.created_at AS report_created_at,
                               (SELECT MAX(ar.id) FROM analysis_reports AS ar WHERE ar.bookmark_id = d.bookmark_id) AS latest_report_id,
                               bm25(search_docs_fts, 4.0, 1.5, 1.0) AS rank_score
                        FROM search_docs_fts
                        JOIN search_docs AS d ON d.id = search_docs_fts.rowid
                        JOIN bookmarks AS b ON b.id = d.bookmark_id
                        LEFT JOIN analysis_reports AS r ON r.id = d.report_id
                        WHERE search_docs_fts MATCH ?{extra_sql}
                        ORDER BY rank_score ASC, d.id DESC
                        LIMIT ?""",
                    [fts_match_for_rank, *extra_params, limit],
                ).fetchall()
            else:
                first_like = "%" + _escape_like(terms[0]) + "%"
                rows = db.execute(
                    f"""SELECT d.*,
                               b.title AS bookmark_title, b.source AS bookmark_source, b.author AS bookmark_author,
                               b.folder_id AS bookmark_folder_id,
                               r.title AS report_title, r.model AS report_model, r.provider_name AS report_provider_name,
                               r.category AS report_category, r.created_at AS report_created_at,
                               (SELECT MAX(ar.id) FROM analysis_reports AS ar WHERE ar.bookmark_id = d.bookmark_id) AS latest_report_id,
                               CASE
                                   WHEN d.title LIKE ? ESCAPE '\\' THEN 0.0
                                   WHEN d.body LIKE ? ESCAPE '\\' THEN 1.0
                                   ELSE 2.0
                               END AS rank_score
                        FROM search_docs AS d
                        JOIN bookmarks AS b ON b.id = d.bookmark_id
                        LEFT JOIN analysis_reports AS r ON r.id = d.report_id
                        WHERE {query_where}
                        ORDER BY rank_score ASC, d.id DESC
                        LIMIT ?""",
                    [first_like, first_like, *query_params, limit],
                ).fetchall()

        results: list[dict] = []
        pattern = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.IGNORECASE)
        for row in rows:
            doc_type = row["doc_type"]
            title_text = row["title"] or ""
            body_text = row["body"] or ""
            extra_text = row["extra"] or ""
            if pattern.search(body_text):
                snippet_source = body_text
                match_field = "body"
            elif pattern.search(title_text):
                snippet_source = title_text if not body_text else f"{title_text} — {body_text}"
                match_field = "title"
            elif pattern.search(extra_text):
                snippet_source = extra_text
                match_field = "meta"
            else:
                snippet_source = body_text or title_text or extra_text
                match_field = "body"
            snippet, snippet_parts = _build_snippet_parts(snippet_source, terms)
            results.append({
                "id": row["id"],
                "kind": doc_type,
                "bookmark_id": row["bookmark_id"],
                "bookmark_title": row["bookmark_title"],
                "bookmark_source": row["bookmark_source"],
                "bookmark_author": row["bookmark_author"],
                "bookmark_folder_id": row["bookmark_folder_id"],
                "report_id": row["report_id"],
                "report_title": row["report_title"],
                "report_model": _strip_model_prefix(row["report_model"]) if row["report_model"] else None,
                "report_provider_name": row["report_provider_name"],
                "report_category": row["report_category"],
                "report_created_at": row["report_created_at"],
                "latest_report_id": row["latest_report_id"],
                "chapter_id": row["chapter_id"] or None,
                "chapter_index": row["chapter_index"],
                "chapter_title": row["title"] if doc_type == "report_chapter" else None,
                "segment_id": row["snapshot_segment_id"] if row["report_id"] else row["segment_id"],
                "start_seconds": row["start_seconds"],
                "end_seconds": row["end_seconds"],
                "match_field": match_field,
                "snippet": snippet,
                "snippet_parts": snippet_parts,
            })

        return {
            "query": q,
            "scope": scope,
            "engine": engine if used_fts else "like",
            "counts": counts,
            "results": results,
        }

    def list_reports(self, bookmark_id: int | None = None, q: str = "") -> list[dict]:
        q = _text(q, 500, "搜索词")
        clauses, args = [], []
        if bookmark_id is not None:
            bookmark_id = self._id(bookmark_id, "收藏")
            clauses.append("r.bookmark_id = ?")
            args.append(bookmark_id)
        if q:
            escaped = _escape_like(q)
            like = "%" + escaped + "%"
            terms = list(dict.fromkeys(part for part in re.split(r"\s+", q) if part))[:8]
            doc_pred, doc_args, _ = self._search_where_clause(terms)
            clauses.append(
                "(r.title LIKE ? ESCAPE '\\' OR r.category LIKE ? ESCAPE '\\' "
                "OR r.abstract LIKE ? ESCAPE '\\' OR r.model LIKE ? ESCAPE '\\' "
                "OR r.provider_name LIKE ? ESCAPE '\\' OR b.title LIKE ? ESCAPE '\\' "
                f"OR r.id IN (SELECT d.report_id FROM search_docs AS d WHERE d.report_id IS NOT NULL AND {doc_pred}))"
            )
            args.extend([like] * 6)
            args.extend(doc_args)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._connect() as db:
            rows = db.execute(
                """SELECT r.*, b.title AS bookmark_title, b.url AS bookmark_url,
                          b.source AS bookmark_source, b.author AS bookmark_author,
                          b.id IN (SELECT bookmark_id FROM removed_bookmarks) AS bookmark_removed
                   FROM analysis_reports AS r
                   JOIN bookmarks AS b ON b.id = r.bookmark_id"""
                + where + " ORDER BY r.created_at DESC, r.id DESC",
                args,
            ).fetchall()
            return [self._hydrate_report_row(db, row, include_chapters=False) for row in rows]

    def delete_report(self, report_id: int, *, warnings=None) -> bool:
        report_id = self._id(report_id, "分析报告")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT bookmark_id FROM analysis_reports WHERE id=?", (report_id,)).fetchone()
            if row is None:
                return False
            bookmark_id = row["bookmark_id"]
            self._freeze_legacy_reports(db, bookmark_id)
            before, _, _ = self._frame_paths(db, bookmark_id)
            db.execute("DELETE FROM analysis_reports WHERE id=?", (report_id,))
            remaining, _, _ = self._frame_paths(db, bookmark_id)
            db.executemany("INSERT OR IGNORE INTO pending_frames VALUES(?,?)",
                           ((rel, bookmark_id) for rel in before - remaining))
            if db.execute("SELECT 1 FROM removed_bookmarks WHERE bookmark_id=?", (bookmark_id,)).fetchone():
                self._queue_cache(db, bookmark_id)
            db.execute("""DELETE FROM bookmarks WHERE id=?
                AND id IN (SELECT bookmark_id FROM removed_bookmarks)
                AND NOT EXISTS (SELECT 1 FROM analysis_reports WHERE bookmark_id=bookmarks.id)""",
                (bookmark_id,))
        failed = self._drain_frames(bookmark_id)
        if failed and warnings is not None:
            warnings.append(f"{failed} 张缓存图片未能清理，可在设置中重试。")
        return True
