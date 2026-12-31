"""Bounded background downloads; intentionally independent from the library."""
from __future__ import annotations

import codecs
import io
import json
import math
import os
import re
import sqlite3
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .download_format import CONVERSION_ERROR, LOCAL_INPUT, editing_copy
from .download_files import checked_path, media_file, publish_media, safe_basename
from .cobalt import CobaltFetchError, CobaltImage, CompatibilityError
from .sources import POST_ROUTES, parse_video_url
from .mac_app import ROOT, is_bundle, user_workspace
from .tools import (Resolver, ToolError, YTDLP_DOWNLOAD_SOURCES, douyin_unavailable, is_youtube_bot_check,
                    _mana_video_data, _mana_video_id, _post_identity, _xhs_note_id, _xhs_page_data)


PROGRESSIVE_FORMAT = "best[ext=mp4]/best"
MERGE_FORMAT = "bv*+ba/b"
DOWNLOAD_QUALITIES = ("best", "1080p", "720p", "480p")
_COBALT_QUALITY_MAP = {"best": "max", "1080p": "1080", "720p": "720", "480p": "480"}


def _ytdlp_format(quality: str, has_ffmpeg: bool) -> str:
    if quality not in DOWNLOAD_QUALITIES or quality == "best":
        return MERGE_FORMAT if has_ffmpeg else PROGRESSIVE_FORMAT
    cap = int(quality[:-1])
    if has_ffmpeg:
        return f"bv*[height<={cap}]+ba/b[height<={cap}]"
    return f"best[height<={cap}][ext=mp4]/best[height<={cap}]"


def _cobalt_quality(quality: str) -> str:
    return _COBALT_QUALITY_MAP.get(quality, "max")
RESULT_PREFIX = "FRAMETRACE_FINAL:"
FINAL_TEMPLATE = "after_move:" + RESULT_PREFIX + "%(.{filepath,vcodec,acodec,title,uploader,channel,creator,artist,duration})j"
# Project codecs from the same extraction that produced the file. Never print
# format URLs, HTTP headers, or the complete info dictionary.
YOUTUBE_FINAL_TEMPLATE = (
    "after_move:" + RESULT_PREFIX + "{"
    + ",".join(f'"{key}":%({key}|null)j' for key in
               ("filepath", "format_id", "vcodec", "acodec", "title", "uploader", "channel", "creator", "artist", "duration"))
    + ',"formats":%(formats.:.{format_id,vcodec,acodec}|[])j'
    + ',"requested_formats":%(requested_formats.:.{format_id,vcodec,acodec}|[])j}'
)
PROGRESS_PREFIX = "FRAMETRACE_PROGRESS:"
POST_PREFIX = "FRAMETRACE_POST:"
PROGRESS_KEYS = ("phase", "percent", "speed_bps", "eta_seconds", "down_bytes", "total_bytes", "is_estimate")
MAX_LINE = 1024 * 1024


# All deadlines use elapsed monotonic time, never wall-clock timestamps.
PREPARING_TIMEOUT = 180
DOWNLOAD_TIMEOUT = 300
PROCESSING_TIMEOUT = 900
TOTAL_TIMEOUT = 21600
WATCHDOG_POLL = 1.0


class DownloadWatchdog:
    """Access only under DownloadManager._lock (reader and worker share it)."""
    def __init__(self, now):
        self.started = self.active = now
        self.phase = "preparing"
        self.context = None
        self.streams = {}

    def observe(self, phase, info, now):
        # processing -> merging is one bounded postprocessing interval.
        category = "processing" if phase in ("processing", "merging") else phase
        changed = category != self.phase
        if changed:
            self.phase, self.active = category, now
        if category != "downloading":
            return
        context = info.get("filename") or info.get("tmpfilename")
        if not isinstance(context, str): context = None
        if changed:
            self.context = context
            self.streams = {}
        fresh = context not in self.streams
        down = progress_values(info)["down_bytes"]
        fragment = info.get("fragment_index")
        if type(fragment) is not int or fragment < 0: fragment = None
        previous_down, previous_fragment = self.streams.get(context, (None, None))
        # High-water marks: duplicate/regressing bytes and repeated fragments do not count.
        growth = down is not None and (previous_down is None or down > previous_down)
        fragment_growth = fragment is not None and (previous_fragment is None or fragment > previous_fragment)
        if fresh or growth or fragment_growth:
            self.active = now
        self.context = context
        self.streams[context] = (max(down or 0, previous_down or 0),
                                 max(fragment or 0, previous_fragment or 0))

    def expired(self, now):
        if now - self.started >= TOTAL_TIMEOUT:
            return "下载任务达到总计 6 小时上限"
        limit, message = {
            "preparing": (PREPARING_TIMEOUT, "准备/提取阶段超过 180 秒无有效活动"),
            "downloading": (DOWNLOAD_TIMEOUT, "下载停滞：连续 300 秒无实际进展"),
            "processing": (PROCESSING_TIMEOUT, "后处理停滞：处理/合并超过 900 秒"),
        }[self.phase]
        return message if now - self.active >= limit else None


def stop_process(process, *, force=False):
    """Only the owned Popen handle; never use PID lookup or taskkill."""
    try:
        if process.poll() is None:
            (process.kill if force else process.terminate)()
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        try: process.wait(timeout=2)
        except subprocess.TimeoutExpired: pass
    except OSError:
        pass
    finally:
        owner = getattr(process, "_frametrace_owner", None)
        if owner is not None: owner.stop()


class WindowsProcessOwner:
    """Private Job Object tracks descendants by kernel handles, not reusable PIDs.

    Assign immediately after Popen, before publishing the process to close().
    Failure to assign is fatal; never fall back to taskkill or process enumeration.
    """
    def __init__(self, process, api=None):
        import ctypes
        from ctypes import wintypes
        self.lock = threading.Lock()
        self.handle = None
        self.api = api or ctypes.WinDLL("kernel32", use_last_error=True)
        if api is None:
            signatures = {
                "CreateJobObjectW": ([ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
                "AssignProcessToJobObject": ([wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
                "TerminateJobObject": ([wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
                "CloseHandle": ([wintypes.HANDLE], wintypes.BOOL),
            }
            for name, (args, result) in signatures.items():
                fn = getattr(self.api, name)
                fn.argtypes, fn.restype = args, result
        handle = self.api.CreateJobObjectW(None, None)
        if not handle: raise OSError("Cannot create download process job")
        if not self.api.AssignProcessToJobObject(handle, int(process._handle)):
            self.api.CloseHandle(handle)
            raise OSError("Cannot isolate download process job")
        self.handle = handle

    def stop(self):
        with self.lock:
            if self.handle is not None:
                self.api.TerminateJobObject(self.handle, 1)

    def close(self):
        with self.lock:
            if self.handle is not None:
                self.api.TerminateJobObject(self.handle, 1)
                self.api.CloseHandle(self.handle)
                self.handle = None


def progress_values(info):
    def number(key):
        value = info.get(key)
        return value if type(value) in (int, float) and 0 <= value <= 2**53 - 1 and math.isfinite(value) else None
    down, total = number("downloaded_bytes"), number("total_bytes")
    estimate = False
    if not total:
        total = number("total_bytes_estimate") or None
        estimate = total is not None
    percent = 100 * down / total if total and down is not None and down <= total else None
    return dict(phase="downloading", percent=percent, speed_bps=number("speed"),
                eta_seconds=number("eta"), down_bytes=down, total_bytes=total, is_estimate=estimate)


class OutputReader:
    """One draining reader: bounded lines/tail, separate bounded final evidence."""
    def __init__(self, pipe, on_line, *, authorized=False):
        self.pipe, self.on_line = pipe, on_line
        self.diagnostic = DownloadDiagnostic(authorized)
        self.tail = ""
        self.final = ""
        self.final_count = 0
        self.error = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.read, daemon=True, name="download-output")

    def read(self):
        pending, oversized = "", False
        try:
            try:
                fd = self.pipe.fileno()
                os.set_blocking(fd, False)
            except (AttributeError, io.UnsupportedOperation):
                fd = None  # In-memory test streams only; Popen always has a pipe FD.
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while not self.stop.is_set():
                if fd is None:
                    chunk = self.pipe.readline(8192)
                else:
                    try:
                        raw = os.read(fd, 8192)
                    except BlockingIOError:
                        self.stop.wait(.02)
                        continue
                    chunk = decoder.decode(raw, final=not raw)
                    if raw and not chunk: continue
                if not chunk:
                    if pending and not oversized: self.line(pending)
                    break
                self.tail = (self.tail + chunk)[-12000:]
                parts = chunk.split("\n")
                for i, part in enumerate(parts):
                    if not oversized:
                        if len(pending) + len(part) > MAX_LINE:
                            if (pending + part).lstrip().startswith(RESULT_PREFIX):
                                self.final_count = 2
                                self.final = ""
                            pending, oversized = "", True
                        else:
                            pending += part
                    if i < len(parts) - 1:
                        if not oversized: self.line(pending)
                        pending, oversized = "", False
        except (OSError, ValueError) as exc:
            self.error = exc
        finally:
            self.pipe.close()

    def line(self, line):
        line = line.strip()
        if line.startswith(RESULT_PREFIX):
            self.final_count = min(2, self.final_count + 1)
            self.final = line if self.final_count == 1 else ""
        self.diagnostic.observe(line)
        self.on_line(line)



def find_ffmpeg(workspace: Path | None = None, path: str | None = None) -> Path | None:
    """Probe files only; never execute a tool or search the working directory."""
    root = (workspace or ROOT).resolve()
    if is_bundle(ROOT) and root == user_workspace(ROOT):
        root = ROOT
    if os.name == "nt":
        candidates = [
            root / "tools/ffmpeg.exe",
            root / "tools/ffmpeg/bin/ffmpeg.exe",
            root / "tools/ffmpeg",
            root / "tools/ffmpeg/bin/ffmpeg",
        ]
    else:
        candidates = [
            root / "tools/ffmpeg",
            root / "tools/ffmpeg/bin/ffmpeg",
            root / "tools/ffmpeg.exe",
            root / "tools/ffmpeg/bin/ffmpeg.exe",
        ]
    for entry in (os.environ.get("PATH", "") if path is None else path).split(os.pathsep):
        directory = Path(entry.strip('"'))
        if directory.is_absolute():
            candidates.append(directory / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate.resolve(strict=True)
        except OSError:
            continue
    return None


COOKIE_PREFIX = "浏览器登录状态读取失败："
DIAGNOSTIC_MESSAGES = {
    "youtube_bot_check": "YouTube 要求进行人机验证，当前网络 IP 可能受到限制。请尝试切换网络后重新下载，或稍后重试。",
    "cookie_copy": COOKIE_PREFIX + "无法复制 Cookie 数据库；仅凭此错误不能确认是占用还是权限问题。",
    "cookie_locked": COOKIE_PREFIX + "Cookie 数据库被占用或锁定。",
    "cookie_profile_missing": COOKIE_PREFIX + "未找到浏览器配置文件（profile）。",
    "cookie_database_missing": COOKIE_PREFIX + "未找到浏览器 Cookie 数据库。",
    "cookie_dpapi": COOKIE_PREFIX + "Windows DPAPI 解密失败。",
    "cookie_app_bound": COOKIE_PREFIX + "浏览器 App-bound 解密失败。",
    "cookie_decrypt": COOKIE_PREFIX + "Cookie 解密失败，未确认具体机制。",
    "cookie_read": COOKIE_PREFIX + "无法打开或读取 Cookie 数据库。",
    "file_permission": "下载进程缺少文件访问权限，请检查文件或目录权限。",
    "extract": "平台信息提取失败，未能取得可用的视频信息。",
    "transfer": "媒体传输失败，未能完整接收媒体数据。",
    "merge": "音视频流合并失败。",
    "postprocess": "媒体后处理失败，未确认是否发生在合并步骤。",
    "validation": "yt-dlp 已退出，但未产生可确认的完整音视频文件（最终路径、流信息或文件校验未通过）。",
}


class DownloadDiagnostic:
    """Keep only safe evidence across the whole attempt, independently of the raw retry tail."""
    def __init__(self, authorized):
        self.authorized = authorized
        self.category = "unknown"
        self.cookie_hint = None
        self.fatal_seen = False
        self.bot_check = False

    def category_for(self, url: str) -> str:
        # The same sign-in text from another site must keep its original diagnosis.
        if self.bot_check:
            try:
                if parse_video_url(url)["source"] == "youtube":
                    return "youtube_bot_check"
            except ValueError:
                pass
        return self.category

    def observe(self, line):
        line = line.strip().lower()
        if not line or line.startswith(("frametrace_", "[download]", "[info]", "cookie:", "authorization:")):
            if line.startswith(("frametrace_", "[download]")):
                self.cookie_hint = None
            return
        line = re.sub(r"https?://\S+", "", line)
        fatal = line.startswith(("error:", "attributeerror:"))
        warning = line.startswith("warning:")
        if self.authorized and line.startswith(("[cookies] extracted ", "extracted ")):
            self.cookie_hint = None
        cookie = None
        if self.authorized and any(term in line for term in ("cookie", "dpapi", "app-bound", "app bound", "profile")):
            if "cookie" in line and any(term in line for term in ("database is locked", "database is busy", "used by another process", "winerror 32")):
                cookie = "cookie_locked"
            elif re.search(r"(?:could not|unable to|failed to) copy (?:\w+ ){0,3}cookies? database", line):
                cookie = "cookie_copy"
            elif re.search(r"(?:could not find|cannot find|no such) (?:\w+ ){0,3}cookies? database|cookies? database (?:was )?(?:not found|does not exist)", line):
                cookie = "cookie_database_missing"
            elif re.search(r"(?:could not find|cannot find|no such|no) (?:\w+ ){0,3}profiles?\b|profile\b.*(?:not found|does not exist)", line):
                cookie = "cookie_profile_missing"
            elif re.search(r"(?:failed to|could not|cannot|unable to) decrypt|decryption failed", line):
                cookie = ("cookie_dpapi" if "dpapi" in line else "cookie_app_bound" if re.search(r"app[- ]bound", line) else "cookie_decrypt")
            elif re.search(r"(?:could not|cannot|unable to|failed to) (?:open|read|load|extract) (?:\w+ ){0,3}cookies?", line):
                cookie = "cookie_read"
        if warning:
            if cookie:
                self.cookie_hint = cookie
            return
        if self.fatal_seen and not fatal:
            return
        self.bot_check = line.startswith("error:") and is_youtube_bot_check(line)
        if cookie:
            category = cookie
        elif re.search(r"['\"]?nonetype['\"]? object has no attribute ['\"]decode['\"]", line):
            category = self.cookie_hint or "unknown"
        elif match := re.search(r"\bhttp(?: error| status(?: code)?)?[ :]+([345][0-9]{2})\b|\b(403) forbidden\b", line):
            category = "http_" + (match[1] or match[2])
        elif any(term in line for term in ("only works when logged-in", "log in to", "login required", "sign in to")):
            category = "session_insufficient" if self.authorized else "login_required"
        elif "permission denied" in line or "access is denied" in line:
            category = "file_permission"
        elif "requested format is not available" in line:
            category = "format_unavailable"
        elif re.search(r"(?:failed to|unable to|could not) (?:extract|download (?:webpage|json|video info))|extraction failed", line):
            category = "extract"
        elif re.search(r"unable to download (?:video|audio) data|did not get any data blocks|fragment \d+ not found|giving up after \d+ (?:fragment )?retries", line):
            category = "transfer"
        elif re.search(r"(?:unable to|failed to|could not) merg(?:e|ing)|merg(?:er|ing|e)\b.*failed", line):
            category = "merge"
        elif line.startswith("error: postprocessing:"):
            category = "postprocess"
        elif fatal:
            category = "unknown"
        else:
            return
        self.category = category
        self.cookie_hint = category if category.startswith("cookie_") else None
        self.fatal_seen |= fatal


def download_error(stderr: str | DownloadDiagnostic, url: str, ffmpeg: Path | None, *, authorized=False) -> str:
    if isinstance(stderr, str):
        diagnostic = DownloadDiagnostic(authorized)
        for line in stderr.splitlines():
            diagnostic.observe(line)
    else:
        diagnostic = stderr
    category = diagnostic.category_for(url)
    platform = "Vimeo " if url.startswith("https://vimeo.com/") else "平台"
    if category.startswith("http_"):
        return f"{platform}返回 HTTP {category[5:]}，本次请求未成功。"
    if category == "session_insufficient":
        return f"{platform}仍要求登录，本次授权下载失败；未取得平台认可的有效登录状态。"
    if category == "login_required":
        return f"{platform}要求登录，本次匿名下载失败。如要使用登录状态，请从下载选项中手动选择已登录浏览器。"
    if category == "format_unavailable":
        detected = "已检测到 FFmpeg" if ffmpeg else "未检测到 FFmpeg"
        return f"当前下载条件下无可用的所请求格式。{detected}，请检查平台格式或访问限制。"
    return DIAGNOSTIC_MESSAGES.get(category, f"{platform}下载失败，已隐藏可能包含隐私的底层日志。")


def vimeo_player_retry(url: str, stderr: str) -> bool:
    match = re.fullmatch(r"https://vimeo\.com/([1-9][0-9]{0,14})", url)
    if not match:
        return False
    errors = [line.strip() for line in stderr.splitlines() if line.strip().startswith("ERROR:")]
    if len(errors) != 1 or re.search(r"\b403\b|\bprivate\b|(?<!--)\bpassword\b|\bdrm\b", stderr, re.I):
        return False
    return bool(re.match(
        rf"ERROR: \[vimeo\] {match[1]}: The web client only works when logged-in(?:[., ]|$)",
        errors[0], re.I))


def _probe_av(file: Path, ffmpeg: Path | None, media_info=None, *, allow_video_only: bool = False,
              sample_video: bool = False, standalone_probe: bool = False) -> bool:
    if standalone_probe:
        # Source installations may put FFprobe and FFmpeg in separate directories.
        from .preprocess import find_ffprobe
        probe = find_ffprobe(ffmpeg)
    else:
        probe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix) if ffmpeg else None
    if not probe or not probe.is_file():
        return False
    try:
        # A still AVIF can look like an ordinary AV1 track in an MP4 container.
        # Sample only the first few video packets, never decode the whole clip.
        sample = ["-read_intervals", "%+#8", "-count_frames"] if sample_video else []
        if sample_video and allow_video_only:
            sample.extend(["-select_streams", "V"])
        result = subprocess.run(
            [str(probe), "-v", "error", *LOCAL_INPUT,
             *sample, "-show_entries", "stream=codec_type,codec_name,nb_read_frames:stream_disposition=attached_pic:"
             "format=duration,format_name:format_tags=title,artist",
             "-of", "json", str(file)], capture_output=True, timeout=20, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        document = json.loads(result.stdout)
        streams = document["streams"]
        if media_info is not None:
            media_info.update(document.get("format") or {})
        if not isinstance(streams, list):
            return False
        valid = [s for s in streams if isinstance(s, dict)
                 and s.get("codec_name") not in (None, "", "unknown", "none")
                 and isinstance(s.get("disposition"), dict) and not s["disposition"].get("attached_pic")]
        kinds = {s.get("codec_type") for s in valid}
        if media_info is not None:
            media_info["has_video"] = "video" in kinds
        if sample_video and not any(s.get("codec_type") == "video" and int(s.get("nb_read_frames") or 0) >= 2
                                    for s in valid):
            return False
        return ("video" in kinds) if allow_video_only else ({"video", "audio"} <= kinds)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return False


def _youtube_video_only(info: dict) -> bool:
    """A video-only selection alone says nothing about the rest of the source."""
    formats = info.get("formats")
    selected_id = info.get("format_id")
    if (not isinstance(formats, list) or not formats or info.get("requested_formats") != []
            or info.get("acodec") != "none" or not isinstance(selected_id, str) or not selected_id):
        return False
    matches = 0
    for stream in formats:
        if not isinstance(stream, dict) or stream.get("acodec") != "none":
            return False
        if stream.get("format_id") == selected_id:
            if stream.get("vcodec") != info.get("vcodec"):
                return False
            matches += 1
    return matches == 1


def final_media(stdout: str, target: Path, ffmpeg: Path | None, media_info=None, *, allow_video_only: bool = False,
                require_probe: bool = False, instagram_id: str | None = None, sample_video: bool = False,
                bilibili: bool = False, youtube: bool = False) -> list[Path]:
    """Require after_move evidence and validate the selected streams before publication."""
    lines = [line[len(RESULT_PREFIX):] for line in stdout.splitlines() if line.startswith(RESULT_PREFIX)]
    if len(lines) != 1:
        return []
    try:
        info = json.loads(lines[0])
        if not isinstance(info, dict) or not isinstance(info.get("filepath"), str):
            return []
        if instagram_id and (info.get("id") != instagram_id or info.get("playlist_id") is not None
                             or info.get("playlist_index") is not None):
            return []
        selected = info.get("requested_formats")
        if selected:
            if not ffmpeg or not isinstance(selected, list) or not all(isinstance(f, dict) for f in selected):
                return []
        else:
            selected = [info]
        def has_codec(key):
            return any(isinstance(f.get(key), str) and f[key].lower() not in ("", "none", "unknown", "null") for f in selected)
        file = Path(info["filepath"])
        if not file.is_absolute() or file.parent != target or not media_file(file):
            return []
        # Bilibili can return a silent DASH track without declaring acodec.
        # Never relax validation for a declared audio stream or an incomplete merge.
        if bilibili and not info.get("requested_formats") and info.get("acodec") is None and has_codec("vcodec"):
            allow_video_only = sample_video = True
        declared_av = has_codec("vcodec") and has_codec("acodec")
        if youtube:
            # Even a successful merge can leave a video file with no audio stream.
            if not declared_av and list(target.iterdir()) != [file]:
                return []
            silent = has_codec("vcodec") and _youtube_video_only(info)
            if not _probe_av(file, ffmpeg, media_info, allow_video_only=silent,
                             sample_video=silent, standalone_probe=True):
                return []
            return [file]
        if require_probe or sample_video or not declared_av:
            if not ffmpeg or list(target.iterdir()) != [file]:
                return []
            if sample_video or allow_video_only:
                probed = _probe_av(file, ffmpeg, media_info, allow_video_only=allow_video_only, sample_video=sample_video)
            else:
                probed = _probe_av(file, ffmpeg, media_info)
            if not probed:
                return []
        return [file]
    except (ValueError, OSError, RecursionError):
        return []


def archive_label(value):
    """Discard transport identifiers and placeholders before using a media label."""
    if not isinstance(value, str) or not value.strip() or len(value) > 300:
        return None
    value = value.strip()
    if re.search(r"[\x00-\x1f\\?=#%]|://|(?:^|\s)/[^ ]", value):
        return None
    words = re.findall(r"[^\W_]+", value.casefold())
    generic = {"vimeo", "video", "media", "download", "clip", "untitled", "unknown", "audio",
               "cobalt", "hd", "sd", "mp4", "stream", "file", "master", "source", "??", "????"}
    if not words or all(word in generic or re.fullmatch(r"[0-9a-f]{8,}|[0-9]+p?", word) for word in words):
        return None
    return value


class DownloadManager:
    def __init__(self, directory: Path, executable: str | None, store=None):
        self.directory = checked_path(directory)
        self._default_directory = self.directory
        self.staging = self.directory.parent / ".frametrace-download-staging"
        self.quality = "best"
        self.download_format = "original"  # Direct callers without a settings store preserve streams.
        self.executable = executable
        self.cobalt = None
        self.douyin_api = None
        self.douyin_state = "disabled"
        self.store = store
        if store is not None and store.download_directory != self.directory:
            raise ValueError("下载任务和数据库必须使用同一下载目录。")
        self._tasks: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(2)
        self._processes: dict[str, subprocess.Popen] = {}
        self._closing = False
        self._watchdogs = {}
        self._clock = time.monotonic
        self._workers: dict[str, threading.Thread] = {}

    def set_directory(self, directory: Path | str) -> Path:
        resolved = checked_path(Path(directory))
        with self._lock:
            self.directory = resolved
            if resolved == self._default_directory:
                self.staging = resolved.parent / ".frametrace-download-staging"
            else:
                self.staging = resolved / ".frametrace-staging"
            return self.directory

    def set_quality(self, quality: str) -> str:
        return self.set_preferences(quality)

    def set_preferences(self, quality: str, download_format: str | None = None) -> str:
        if download_format is not None and download_format not in ("original", "editing_mp4"):
            raise ValueError("下载格式必须是原始音视频流或剪辑兼容 MP4。")
        if not isinstance(quality, str) or quality not in DOWNLOAD_QUALITIES:
            raise ValueError("下载画质必须是 best、1080p、720p 或 480p。")
        with self._lock:
            self.quality = quality
            if download_format is not None:
                self.download_format = download_format
            return self.quality

    def _cobalt_archive(self, url, filenames, media):
        video = parse_video_url(url)
        saved = self.store.bookmark_for_download(url) if self.store else None
        has_bookmark = saved is not None
        if video["source"] == "vimeo" and (not saved or not saved["verified"] or not saved["author"]):
            try:
                public = Resolver._vimeo_public(url)
                if archive_label(public.get("title")):
                    saved = self.store.enrich(saved["id"], public) if saved else public
            except ToolError:
                pass
        try:
            duration = float(media.get("duration"))
        except (ValueError, TypeError):
            duration = None
        if duration is not None and not 0 < duration <= 31536000:
            duration = None

        tags = {k.lower(): v for k, v in (media.get("tags") or {}).items()}
        title = archive_label(tags.get("title"))
        author = archive_label(tags.get("artist"))
        if has_bookmark:
            self.store.fill_media_fields(url, duration, title, author)
        for name in filenames:
            if not title and safe_basename(name) and Path(name).suffix.lower() in (".mp4", ".webm", ".mkv", ".mov"):
                title = archive_label(Path(name).stem)
        if saved and saved["verified"]:
            title = saved["title"] or title
            author = saved["author"] or author
        if not title and video["source"] == "vimeo":
            title = "Vimeo " + url.rsplit("/", 1)[1]
        return {"title": title, "uploader": author}

    def _ytdlp_archive(self, url, info, media):
        if not self.store or not isinstance(info, dict):
            return
        if not self.store.bookmark_for_download(url):
            return
        duration = None
        for candidate in (info.get("duration"), (media or {}).get("duration")):
            try:
                value = float(candidate)
            except (ValueError, TypeError):
                continue
            if not isinstance(candidate, bool) and math.isfinite(value) and 0 < value <= 31536000:
                duration = value
                break
        title = archive_label(info.get("title"))
        author = next((label for key in ("uploader", "channel", "creator", "artist")
                       if (label := archive_label(info.get(key)))), None)
        if duration is not None or title is not None or author is not None:
            self.store.fill_media_fields(url, duration, title, author)

    def _download_mana(self, url: str, target: Path, quality: str, tick) -> tuple[Path, dict]:
        vid = _mana_video_id(url)
        if not vid:
            raise ToolError("MANA 下载仅支持公开视频作品页链接（/video/detail?id=...）。")
        meta = _mana_video_data(vid)
        streams = meta.get("streams") or {}
        order = {
            "best": ("1080p", "orig", "720p", "480p"),
            "1080p": ("1080p", "720p", "480p"),
            "720p": ("720p", "480p"),
            "480p": ("480p",),
        }.get(quality, ("1080p", "orig", "720p", "480p"))
        stream_url = next((streams[k] for k in order if k in streams), None)
        if not stream_url:
            if streams:
                raise ToolError(f"该 MANA 作品未提供符合当前画质上限（{quality}）的视频流，可在设置中调高画质上限后重试。")
            raise ToolError("该 MANA 作品未提供可下载的视频流。")
        if (urlsplit(stream_url).hostname or "").lower() != "video.manamana.net":
            raise ToolError("MANA 视频流地址校验失败。")
        req = Request(
            stream_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
                "Referer": "https://www.manamana.net/",
            },
        )
        out_path = target / "media.mp4"
        limit = 8 << 30
        downloaded = 0
        try:
            with urlopen(req, timeout=30) as resp:
                if (urlsplit(resp.geturl()).hostname or "").lower() != "video.manamana.net":
                    raise ToolError("MANA 视频流重定向到非预期域名。")
                raw_len = resp.headers.get("Content-Length")
                total = int(raw_len) if raw_len and raw_len.isdigit() and int(raw_len) > 0 else None
                if total is not None and total > limit:
                    raise ToolError("视频文件超过 8 GB 安全上限。")
                tick(0, total)
                last_tick = self._clock()
                with out_path.open("wb") as handle:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > limit:
                            raise ToolError("视频文件超过 8 GB 安全上限。")
                        handle.write(chunk)
                        now = self._clock()
                        if now - last_tick >= 0.25:
                            tick(downloaded, total)
                            last_tick = now
                tick(downloaded, total)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            try:
                if out_path.exists():
                    out_path.unlink()
            except OSError:
                pass
            raise ToolError("MANA 视频流下载中断，请检查网络后重试。") from exc
        if downloaded <= 0 or not out_path.is_file():
            out_path.unlink(missing_ok=True)
            raise ToolError("MANA 视频流为空，下载失败。")
        if total is not None and downloaded != total:
            out_path.unlink(missing_ok=True)
            raise ToolError("MANA 视频流传输不完整，半截文件已清理，请重试。")
        return out_path, meta

    def _mana_archive(self, url, meta, media):
        saved = self.store.bookmark_for_download(url) if self.store else None
        duration = meta.get("duration")
        if duration is None:
            try:
                val = float((media or {}).get("duration"))
                if math.isfinite(val) and 0 < val <= 31536000:
                    duration = val
            except (TypeError, ValueError):
                duration = None
        title = archive_label(meta.get("title"))
        author = archive_label(meta.get("author"))
        if saved is not None and (duration is not None or title is not None or author is not None):
            self.store.fill_media_fields(url, duration, title, author)
        if saved and saved["verified"]:
            title = saved["title"] or title
            author = saved["author"] or author
        return {"title": title, "uploader": author}

    def _douyin_archive(self, url, meta, media):
        saved = self.store.bookmark_for_download(url) if self.store else None
        duration = None
        for candidate in ((meta or {}).get("duration"), (media or {}).get("duration")):
            try:
                value = float(candidate)
            except (ValueError, TypeError):
                continue
            if not isinstance(candidate, bool) and math.isfinite(value) and 0 < value <= 31536000:
                duration = value
                break
        tags = {k.lower(): v for k, v in ((media or {}).get("tags") or {}).items()}
        title = archive_label((meta or {}).get("title")) or archive_label(tags.get("title"))
        author = archive_label((meta or {}).get("author")) or archive_label(tags.get("artist"))
        if saved is not None and (duration is not None or title is not None or author is not None):
            self.store.fill_media_fields(url, duration, title, author)
        if saved and saved["verified"]:
            title = saved["title"] or title
            author = saved["author"] or author
        return {"title": title, "uploader": author}

    def _checked_task(self, task: dict) -> dict:
        if task["status"] == "completed" and self.store is not None:
            record = self.store.get_download(task["url"])
            if record and record["id"] == task["id"]:
                return {**task, **record}
            return {**task, "status": "missing", "files": [], "bytes": 0,
                    "message": "下载文件已移走、删除或无法验证，可重新下载。"}
        return task

    def list(self) -> list[dict]:
        with self._lock:
            tasks = [dict(task) for task in reversed(list(self._tasks.values()))]
        current_ids = {task["id"] for task in tasks}
        checked = [self._checked_task(task) for task in tasks]
        if self.store is not None:
            checked.extend(task for task in self.store.list_downloads() if task["id"] not in current_ids)
        return checked

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            item = self._tasks.get(task_id)
            item = dict(item) if item else None
        if item:
            return self._checked_task(item)
        if self.store is not None:
            return next((item for item in self.store.list_downloads() if item["id"] == task_id), None)
        return None

    def available_sources(self) -> set[str]:
        """Routes that can start locally. Platform access is checked by the task."""
        def ready(client):
            process = getattr(client, "process", None)
            return bool(client) and (process is None or process.poll() is None)

        sources = set(YTDLP_DOWNLOAD_SOURCES) if self.executable else set()
        ffmpeg = find_ffmpeg()
        if ffmpeg and ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
            sources.add("mana")
            if ready(self.douyin_api):
                sources.add("douyin")
            if ready(self.cobalt):
                sources.update((*POST_ROUTES, "vimeo"))
        return sources

    def start(self, url: str, browser_cookies=None) -> dict:
        video = parse_video_url(url)
        if browser_cookies is not None:
            if type(browser_cookies) is not str or browser_cookies not in ("chrome", "edge", "firefox"):
                raise ValueError("browser_cookies 仅接受 null、chrome、edge 或 firefox。")
            if video["source"] not in ("bilibili", "vimeo"):
                raise ValueError("浏览器登录状态仅允许用于 Bilibili 或 Vimeo 的本次下载。")
        if video["source"] == "douyin" and self.douyin_api is None:
            raise douyin_unavailable(self.douyin_state)
        if (not self.executable
                and not (self.cobalt and not browser_cookies and video["source"] in (*POST_ROUTES, "vimeo"))
                and not (self.douyin_api and not browser_cookies and video["source"] == "douyin")
                and not (not browser_cookies and video["source"] == "mana")):
            raise ToolError("未检测到 yt-dlp，下载暂不可用。仅收藏功能可正常使用。")
        if video["source"] == "vimeo":
            # parse_video_url canonicalizes only recognized public single-video routes.
            if not re.fullmatch(r"https://vimeo\.com/[1-9][0-9]{0,14}", video["url"]):
                raise ValueError("Vimeo 下载仅支持公开的数字单视频链接。")
        elif video["source"] == "xiaohongshu":
            if not re.fullmatch(r"https://www\.xiaohongshu\.com/explore/[0-9a-f]{24}/?(?:\?[^#]*)?", video["url"]):
                raise ToolError("小红书下载仅支持公开的单篇 explore 笔记链接。")
        elif video["source"] == "douyin":
            if not (re.fullmatch(r"https://www\.douyin\.com/video/[1-9][0-9]{14,21}", video["url"])
                    or re.fullmatch(r"https://v\.douyin\.com/[A-Za-z0-9_-]{4,32}/?", video["url"])):
                raise ToolError("抖音下载仅支持公开的单视频链接或 v.douyin.com 分享短链。")
        elif video["source"] == "mana":
            if not re.fullmatch(r"https://www\.manamana\.net/video/detail\?id=[1-9][0-9]{0,14}", video["url"]):
                raise ToolError("MANA 下载仅支持公开视频作品页链接（/video/detail?id=...）。")
        elif video["source"] in POST_ROUTES:
            if not self.cobalt and video["source"] not in ("pinterest", "tiktok"):
                if is_bundle(ROOT):
                    raise ToolError("内置 Cobalt 未启动。请从菜单栏退出并重开 FrameTrace.app。")
                raise ToolError("本机 Cobalt 不可用（X / Instagram / Reddit / Vimeo 下载依赖 Cobalt 服务；Windows 安装版已内置，macOS 或源码目录请先初始化 tools/cobalt 与 Node.js）。")
        elif video["source"] not in ("youtube", "bilibili"):
            raise ToolError("此平台暂仅支持原站链接收藏。")
        if not self._slots.acquire(blocking=False):
            raise ToolError("已有 2 个下载任务正在运行，请稍后再试。")
        task_id = uuid.uuid4().hex
        task = {"id": task_id, "status": "queued", "url": video["url"], "message": "本次使用浏览器登录状态下载，等待开始。" if browser_cookies else "等待下载开始。",
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": []}
        with self._lock:
            if self._closing:
                self._slots.release()
                raise ToolError("服务正在停止，无法创建新任务。")
            if video["source"] == "douyin":
                for existing in self._tasks.values():
                    if existing["url"] == video["url"] and existing["status"] in ("queued", "running", "cancelling"):
                        self._slots.release()
                        return dict(existing)
            # Retain a bounded task history. Completed files remain on disk.
            if len(self._tasks) >= 100:
                for key, item in list(self._tasks.items()):
                    if key not in self._workers and item["status"] in ("completed", "failed", "cancelled"):
                        del self._tasks[key]
                        break
            task.update(download_quality=self.quality, download_format=self.download_format)
            self._tasks[task_id] = task
            worker = threading.Thread(target=self._run, args=(task_id, browser_cookies), daemon=True, name="download-" + task_id[:8])
            self._workers[task_id] = worker
            worker.start()
            return dict(task)

    def cancel(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is not None:
                if task["status"] in ("queued", "running"):
                    for key in PROGRESS_KEYS:
                        task.pop(key, None)
                    task.update(status="cancelling", message="正在取消下载。")
                snapshot = dict(task)
        return self._checked_task(snapshot) if task is not None else self.get(task_id)

    def _check_cancelled(self, task_id):
        # Caller holds the same lock used for cancellation and publication.
        if self._tasks[task_id]["status"] == "cancelling":
            raise ToolError("正在取消下载。")

    def close(self) -> None:
        """Stop owned child processes when the server shuts down."""
        with self._lock:
            self._closing = True
            processes = list(self._processes.values())
            workers = list(self._workers.values())
            for task in self._tasks.values():
                if task["status"] in ("queued", "running"):
                    for key in PROGRESS_KEYS: task.pop(key, None)
                    task.update(status="failed", message="服务已停止，下载已终止。可能留下 .part 文件。")
        for process in processes:
            stop_process(process)

        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(timeout=8)

    def _update(self, task_id: str, **values) -> None:
        with self._lock:
            task = self._tasks[task_id]
            if task["status"] in ("completed", "failed", "cancelling", "cancelled"):
                return
            if values.get("status") in ("completed", "failed", "cancelled"):
                for key in PROGRESS_KEYS: task.pop(key, None)
            task.update(values)

    def _progress(self, task_id, line):
        info, phase = {}, None
        if line.startswith(PROGRESS_PREFIX):
            try:
                info = json.loads(line[len(PROGRESS_PREFIX):])
            except (ValueError, RecursionError):
                return
            if not isinstance(info, dict): return
            if info.get("status") == "downloading": phase = "downloading"
            elif info.get("status") == "finished": phase = "processing"
        elif line.startswith(POST_PREFIX):
            phase = "merging"
        if phase is None: return
        with self._lock:
            task = self._tasks[task_id]
            if task["status"] != "running": return
            watchdog = self._watchdogs.get(task_id)
            if watchdog is not None: watchdog.observe(phase, info, self._clock())
            values = progress_values(info) if phase == "downloading" else {
                **{key: None for key in PROGRESS_KEYS if key != "phase"}, "phase": phase}
            task.update(values)

    def _wait(self, task_id, process, output=None):
        written = 0
        while True:
            size = output.stat().st_size if output is not None and output.is_file() else 0
            with self._lock:
                if size > written:
                    written = size
                    self._watchdogs[task_id].active = self._clock()
                if self._closing: raise ToolError("服务已停止，下载已终止。可能留下 .part 文件。")
                self._check_cancelled(task_id)
                reason = self._watchdogs[task_id].expired(self._clock())
            if reason:
                raise ToolError(reason + "，任务已停止。可能留下 .part 文件。")
            try:
                process.wait(timeout=WATCHDOG_POLL)
                return
            except subprocess.TimeoutExpired:
                # A short wait expiration is a poll, not a failed download.
                continue

    def _attempt(self, task_id, target, args, started, browser_cookies, *, fallback=False):
        owner = process = None
        attempted = False
        category = "process_error"
        try:
            # Registration and shutdown use one lock so close() cannot miss a newly created process.
            with self._lock:
                self._check_cancelled(task_id)
                if self._closing:
                    raise ToolError("服务已停止，下载已终止。")
                if self.directory.resolve() != self.directory or target.resolve() != target:
                    raise ToolError("下载目录不安全，任务已停止。")
                task_url = self._tasks[task_id]["url"]
                attempted = True
                process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                           encoding="utf-8", errors="replace", shell=False,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if os.name == "nt" and hasattr(process, "_handle"):
                    try:
                        owner = WindowsProcessOwner(process)
                        process._frametrace_owner = owner
                    except OSError:
                        stop_process(process, force=True)
                        process.stdout.close()
                        raise
                self._processes[task_id] = process
                self._watchdogs[task_id] = DownloadWatchdog(self._clock())
                self._watchdogs[task_id].started = started
            reader = OutputReader(process.stdout, lambda line: self._progress(task_id, line), authorized=browser_cookies is not None)
            reader.thread.start()
            try:
                self._wait(task_id, process)
            except BaseException:
                category = "interrupted"
                stop_process(process, force=True)
                raise
            finally:
                reader.thread.join(timeout=5)
                reader_incomplete = reader.thread.is_alive()
                if reader_incomplete:
                    reader.stop.set()
                    reader.thread.join(timeout=1)
            if reader_incomplete or reader.error:
                category = "output_read"
                raise ToolError("下载输出读取未正常结束，无法确认最终文件。")
            category = reader.diagnostic.category_for(task_url) if process.returncode else "process_ok"
            return process.returncode, reader.final, reader.tail, reader.diagnostic
        finally:
            if owner is not None:
                owner.close()
            with self._lock:
                if attempted:
                    task = self._tasks[task_id]
                    attempt = {"mode": browser_cookies or "anonymous", "fallback": fallback,
                               "exit_code": process.returncode if process is not None else None, "category": category}
                    task["attempts"] = [*task.get("attempts", []), attempt]
                self._processes.pop(task_id, None)
                self._watchdogs.pop(task_id, None)

    def _convert(self, task_id, args, output, phase, started):
        message = "正在转码…" if phase == "transcoding" else "正在封装…"
        self._update(task_id, phase=phase, message=message)
        process = None
        try:
            with self._lock:
                self._check_cancelled(task_id)
                if self._closing:
                    raise ToolError("服务已停止，下载已终止。")
                checked_path(output)
                process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, shell=False,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self._processes[task_id] = process
                watch = self._watchdogs[task_id] = DownloadWatchdog(started)
                watch.observe("processing", {}, self._clock())
            self._wait(task_id, process, output)
            if process.returncode:
                raise ToolError(CONVERSION_ERROR, "format_conversion")
        except OSError:
            raise ToolError(CONVERSION_ERROR, "format_conversion") from None
        finally:
            if process is not None:
                stop_process(process, force=True)
                with self._lock:
                    self._processes.pop(task_id, None)
                    self._watchdogs.pop(task_id, None)

    def _run(self, task_id: str, browser_cookies=None) -> None:
        with self._lock:
            run_directory = self.directory
            run_staging = self.staging
            run_quality = self._tasks[task_id].get("download_quality", self.quality)
            run_format = self._tasks[task_id].get("download_format", self.download_format)
        task_started = self._clock()
        format_files = []
        target = run_staging / task_id
        created = False
        rejected_x = None
        rejected_youtube = False
        source = None
        instagram_id = None
        try:
            if not re.fullmatch(r"[a-f0-9]{32}", task_id):
                raise ValueError("Invalid task ID")
            checked_path(run_directory)
            checked_path(target)
            if run_directory.resolve() != run_directory or target.resolve() != target:
                raise ToolError("下载目录不安全，任务已停止。")
            target.mkdir(parents=True, exist_ok=False)
            created = True
            checked_path(target)
            if run_directory.resolve() != run_directory or target.resolve() != target or target.is_junction():
                raise ToolError("下载目录不安全，任务已停止。")
            task = self.get(task_id)
            ffmpeg = find_ffmpeg()
            if run_format == "editing_mp4" and (not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file()):
                raise ToolError("剪辑兼容 MP4 需要 FFmpeg 和 FFprobe，请检查下载组件或改用原始音视频流。", "format_unavailable")
            self._update(task_id, status="running", message=("本次使用浏览器登录状态下载；" if browser_cookies else "") + f"正在下载，完成后文件会保存到 {run_directory}。")
            source = parse_video_url(task["url"])["source"]
            filenames = []
            media_info = {}
            douyin_meta = {}
            mana_meta = {}
            xhs_meta = {}
            xhs_origin = None
            cobalt_file = None
            douyin_file = None
            mana_file = None
            cobalt_fallback = False
            if source == "mana" and not browser_cookies:
                deadline = self._clock() + TOTAL_TIMEOUT
                started_at = self._clock()
                def tick(size, total):
                    with self._lock:
                        self._check_cancelled(task_id)
                        if self._closing or self._clock() >= deadline:
                            raise ToolError("下载已停止或超时。")
                    elapsed = max(self._clock() - started_at, 0.001)
                    speed = size / elapsed if size > 0 else None
                    eta = (total - size) / speed if total and speed and total > size else None
                    self._update(task_id, phase="downloading", down_bytes=size, total_bytes=total,
                                 percent=100 * size / total if total else None,
                                 speed_bps=speed, eta_seconds=eta)
                tick(0, None)
                if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
                    raise ToolError("MANA 下载需要 FFprobe 校验视频流。")
                mana_file, mana_meta = self._download_mana(task["url"], target, run_quality, tick)
            elif source == "douyin" and self.douyin_api and not browser_cookies:
                deadline = self._clock() + TOTAL_TIMEOUT
                def tick(size, total):
                    with self._lock:
                        self._check_cancelled(task_id)
                        if self._closing or self._clock() >= deadline:
                            raise ToolError("下载已停止或超时。")
                    self._update(task_id, phase="downloading", down_bytes=size, total_bytes=total,
                                 percent=100 * size / total if total else None)
                tick(0, None)
                if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
                    raise ToolError("抖音下载需要 FFprobe 校验音视频流。")
                douyin_file = self.douyin_api.download(task["url"], target, tick, metadata=douyin_meta)
            elif self.cobalt and not browser_cookies and source in (*POST_ROUTES, "vimeo"):
                deadline = self._clock() + TOTAL_TIMEOUT
                def tick(size, total):
                    with self._lock:
                        self._check_cancelled(task_id)
                        if self._closing or self._clock() >= deadline:
                            raise ToolError("下载已停止或超时。")
                    self._update(task_id, phase="downloading", down_bytes=size, total_bytes=total,
                                 percent=100 * size / total if total else None)
                tick(0, None)
                try:
                    if not ffmpeg or not ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
                        raise CobaltFetchError("Cobalt 下载需要 FFprobe 校验音视频流。")
                    cobalt_file = self.cobalt.download(task["url"], target, tick, quality=_cobalt_quality(run_quality), filenames=filenames)
                except CobaltImage:
                    # A single video may be shared as either /p/ or /reel/.
                    # Keep its bookmark URL and bind the anonymous retry to its shortcode.
                    if (source != "instagram" or not urlsplit(task["url"]).path.startswith(("/p/", "/reel/"))
                            or not self.executable or any(target.iterdir())):
                        raise
                    instagram_id = _post_identity(source, task["url"])
                    if not instagram_id:
                        raise
                    tick(0, None)
                    cobalt_fallback = True
                    self._update(task_id, phase="preparing", attempts=[{"engine": "cobalt", "category": "image",
                                                                       "message": "仅返回封面，改用原帖获取视频。"}])
                except (CompatibilityError, CobaltFetchError) as exc:
                    if source in ("pinterest", "tiktok") and self.executable and not any(target.iterdir()):
                        cobalt_fallback = True
                        self._update(task_id, phase="preparing", attempts=[{"engine": "cobalt", "category": "unavailable",
                                                                           "message": str(exc)}])
                    elif not (source == "vimeo" and isinstance(exc, CompatibilityError) and self.executable):
                        raise
            if mana_file:
                code = 0
                _stdout = RESULT_PREFIX + json.dumps({"filepath": str(mana_file)})
                self._update(task_id, attempts=[{"engine": "mana_direct"}])
            elif douyin_file:
                code = 0
                _stdout = RESULT_PREFIX + json.dumps({"filepath": str(douyin_file)})
                self._update(task_id, attempts=[{"engine": "douyin_api"}])
            elif cobalt_file:
                code = 0
                _stdout = RESULT_PREFIX + json.dumps({"filepath": str(cobalt_file)})
                self._update(task_id, attempts=[{"engine": "cobalt"}])
            else:
                extractor = {"instagram": "Instagram", "pinterest": "Pinterest", "tiktok": "TikTok", "xiaohongshu": "XiaoHongShu"}.get(source)
                def build_ytdlp_args(use_extractor, target_url, output_name="media.%(ext)s"):
                    template = FINAL_TEMPLATE
                    if source == "youtube":
                        template = YOUTUBE_FINAL_TEMPLATE
                    elif instagram_id:
                        template = FINAL_TEMPLATE.replace("{filepath", "{id,playlist_id,playlist_index,filepath")
                    return [self.executable, "--ignore-config", "--js-runtimes", "node", "--no-cache-dir", "--no-playlist", "--restrict-filenames",
                            *(["--use-extractors", use_extractor] if use_extractor else []),
                            *(["--use-extractors", "Vimeo", "--match-filter",
                               "!is_live & live_status!=?is_upcoming & live_status!=?post_live"]
                              if target_url.startswith("https://vimeo.com/") else []),
                            *(["--match-filter", f"id={instagram_id} & !playlist_id & !playlist_index"]
                              if instagram_id else []),
                            "--progress", "--newline", "--progress-delta", "0.5",
                            "--progress-template", "download:" + PROGRESS_PREFIX + "%(progress)j",
                            "--progress-template", "postprocess:" + POST_PREFIX + "%(progress.status)s", "--no-overwrites", "--socket-timeout", "15", "--retries", "1",
                            "--fragment-retries", "1", "--max-filesize", "8G",
                            "--format", _ytdlp_format(run_quality, bool(ffmpeg)),
                            *( ["--ffmpeg-location", str(ffmpeg), "--format-sort", "res",
                                "--format-sort-force", "--merge-output-format", "mp4/mkv"] if ffmpeg else [] ),
                            "--no-simulate", "--print", template,
                            *( ["--cookies-from-browser", browser_cookies] if browser_cookies else [] ),
                            "--paths", str(target), "--output", output_name, "--", target_url]

                started = self._clock()
                if source == "xiaohongshu" and ffmpeg and ffmpeg.with_name("ffprobe" + ffmpeg.suffix).is_file():
                    nid = _xhs_note_id(task["url"])
                    if nid:
                        xhs_meta = _xhs_page_data(task["url"], nid) or {}
                        xhs_origin = xhs_meta.get("origin_video_url")
                if xhs_origin:
                    code, _stdout, stderr, diagnostic = self._attempt(
                        task_id, target, build_ytdlp_args("generic", xhs_origin, output_name="media.mp4"), started, browser_cookies, fallback=cobalt_fallback
                    )
                    if code and not any(target.iterdir()):
                        xhs_origin = None
                        self._update(task_id, **{key: None for key in PROGRESS_KEYS if key != "phase"}, phase="preparing")
                        code, _stdout, stderr, diagnostic = self._attempt(
                            task_id, target, build_ytdlp_args(extractor, task["url"]), started, browser_cookies, fallback=True
                        )
                else:
                    args = build_ytdlp_args(extractor, task["url"])
                    code, _stdout, stderr, diagnostic = self._attempt(task_id, target, args, started, browser_cookies,
                                                                     fallback=cobalt_fallback)
                    if (code and browser_cookies is None and not _stdout
                            and vimeo_player_retry(task["url"], stderr) and not any(target.iterdir())):
                        self._update(task_id, **{key: None for key in PROGRESS_KEYS if key != "phase"}, phase="preparing")
                        player = "https://player.vimeo.com/video/" + task["url"].rsplit("/", 1)[1]
                        code, _stdout, stderr, diagnostic = self._attempt(task_id, target, [*args[:-1], player], started, None, fallback=True)
            self._update(task_id, **{key: None for key in PROGRESS_KEYS if key != "phase"}, phase="processing")
            if self._closing:
                raise ToolError("服务已停止，下载已终止。可能留下 .part 文件。")
            if code != 0:
                if diagnostic.category_for(task["url"]) == "youtube_bot_check":
                    raise ToolError(DIAGNOSTIC_MESSAGES["youtube_bot_check"], "youtube_bot_check")
                if instagram_id and diagnostic.category == "login_required":
                    raise ToolError("Instagram 要求登录，本次匿名下载无法继续。")
                if instagram_id and re.search(
                        rf"^ERROR: \[Instagram\] {re.escape(instagram_id)}: (?:There is )?no video in this post\b",
                        stderr, re.I | re.M):
                    raise ToolError("此帖没有可下载的视频流。", "no_video")
                raise ToolError(download_error(diagnostic, task["url"], ffmpeg))
            if cobalt_file and source == "x":
                files = final_media(_stdout, target, ffmpeg, media_info, allow_video_only=True, sample_video=True)
            elif source == "youtube":
                files = final_media(_stdout, target, ffmpeg, media_info, youtube=True)
            elif source == "bilibili":
                files = final_media(_stdout, target, ffmpeg, media_info, bilibili=True)
            elif mana_file or xhs_origin:
                files = final_media(_stdout, target, ffmpeg, media_info, allow_video_only=True)
            elif instagram_id:
                files = final_media(_stdout, target, ffmpeg, media_info, require_probe=True, instagram_id=instagram_id)
            else:
                files = final_media(_stdout, target, ffmpeg, media_info)
            rejected_youtube = source == "youtube" and not files
            with self._lock:
                # A probe can finish after a cancellation. Do not backfill metadata or start conversion.
                self._check_cancelled(task_id)
                if self._closing:
                    raise ToolError("服务已停止，下载已终止。")
                attempts = self._tasks[task_id]["attempts"]
                self._tasks[task_id]["attempts"] = [*attempts[:-1], {**attempts[-1], "category": "validated" if files else "validation"}]
            if not files:
                if mana_file:
                    raise ToolError("MANA 媒体未通过 FFprobe 视频流校验。")
                if douyin_file:
                    raise ToolError("抖音媒体未通过 FFprobe 音视频双流校验。")
                if cobalt_file and source == "x":
                    rejected_x = cobalt_file
                    if media_info.get("has_video") is False:
                        raise ToolError("此帖未返回可下载的视频。", "no_video")
                    raise ToolError("X 媒体未通过 FFprobe 视频流校验。", "unknown_media")
                if cobalt_file or instagram_id:
                    if media_info.get("has_video") is False:
                        raise ToolError("此帖没有可下载的视频流。", "no_video")
                    if "has_video" not in media_info:
                        raise ToolError("无法识别媒体格式，请检查原帖是否为单条视频。", "unknown_media")
                    if instagram_id:
                        raise ToolError("Instagram 媒体未通过 FFprobe 音视频双流校验。")
                    raise ToolError("Cobalt 媒体未通过 FFprobe 音视频双流校验。")
                raise ToolError(DIAGNOSTIC_MESSAGES["validation"])
            info = json.loads(_stdout[len(RESULT_PREFIX):])
            if mana_file:
                info = self._mana_archive(task["url"], mana_meta, media_info)
            elif douyin_file:
                info = self._douyin_archive(task["url"], douyin_meta, media_info)
            elif cobalt_file:
                container = media_info.get("format_name", "").split(",")[0]
                suffix = {"mov": ".mp4", "matroska": ".mkv", "flv": ".flv", "avi": ".avi",
                          "ogg": ".ogv", "mpegts": ".ts"}.get(container)
                if suffix and not (container == "mov" and cobalt_file.suffix == ".mov"
                                   or container == "matroska" and cobalt_file.suffix == ".webm"):
                    if suffix != cobalt_file.suffix:
                        files[0] = cobalt_file.rename(cobalt_file.with_suffix(suffix))
                info = self._cobalt_archive(task["url"], filenames, media_info)
            else:
                if xhs_origin:
                    saved_xhs = self.store.bookmark_for_download(task["url"]) if self.store else None
                    xhs_title = (saved_xhs["title"] if saved_xhs and saved_xhs["verified"] else None) or xhs_meta.get("title")
                    xhs_author = (saved_xhs["author"] if saved_xhs and saved_xhs["verified"] and saved_xhs.get("author") else None) or xhs_meta.get("author")
                    info = {**info, "title": xhs_title, "uploader": xhs_author}
                self._ytdlp_archive(task["url"], info, media_info)
            if run_format == "editing_mp4":
                format_files.append(files[0])

                def convert(args, output, phase):
                    format_files.append(output)
                    self._convert(task_id, args, output, phase, task_started)

                files[0] = editing_copy(files[0], ffmpeg, convert)
            self._update(task_id, phase="finalizing", message="正在保存文件…")
            # Commit and publish under the same shutdown lock: close() cannot mark a
            # task failed while its success record is being written.
            with self._lock:
                self._check_cancelled(task_id)
                if self._closing:
                    raise ToolError("服务已停止，下载已终止。")
                published = publish_media(files[0], run_directory,
                                          info, task_id)
                files = [published]
                relative_files = [published.name]
                # Keep output discoverable even if SQLite fails; never delete a published file.
                self._tasks[task_id]["files"] = relative_files
                if self.store is not None:
                    base_override = "" if run_directory == self.directory else str(run_directory)
                    self.store.record_download(task["url"], task_id, relative_files, base_dir=base_override)
                for key in PROGRESS_KEYS: self._tasks[task_id].pop(key, None)
                self._tasks[task_id].update(status="completed", message="下载完成。文件已保存；此操作不会添加到资料库。",
                                           files=relative_files, bytes=sum(path.stat().st_size for path in files))
        except ToolError as exc:
            self._update(task_id, status="failed", message=str(exc), error_code=exc.code)
        except (OSError, ValueError, sqlite3.Error):
            self._update(task_id, status="failed", message="下载进程或文件写入失败，请检查 tools/yt-dlp 与当前下载目录权限。")
        finally:
            if created:
                try:
                    checked_path(target)
                    with self._lock:
                        status = self._tasks[task_id]["status"]
                    for entry in format_files:
                        if entry.parent == target and checked_path(entry).is_file():
                            entry.unlink()
                    if (status == "cancelling" or rejected_x or rejected_youtube
                            or (source == "instagram" and status == "failed")):
                        # Only direct, regular outputs of this worker in its fresh private directory.
                        for entry in target.iterdir():
                            if rejected_x and entry != rejected_x:
                                continue
                            # Missing after_move can leave a resumable .part, even on exit 0.
                            # Only discard finished YouTube media unless the user cancelled.
                            if rejected_youtube and status != "cancelling" and not media_file(entry):
                                continue
                            checked_path(entry)
                            if entry.is_file() and entry.name.startswith("media."):
                                entry.unlink()
                    target.rmdir()
                    if run_staging.name == ".frametrace-staging":
                        try:
                            run_staging.rmdir()
                        except OSError:
                            pass
                except (OSError, ValueError):
                    pass
            with self._lock:
                self._processes.pop(task_id, None)
                self._watchdogs.pop(task_id, None)
                if self._tasks[task_id]["status"] == "cancelling":
                    self._tasks[task_id].update(status="cancelled", message="下载已取消。")
                self._workers.pop(task_id, None)
            self._slots.release()
