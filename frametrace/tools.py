"""Optional yt-dlp integration. No installs, shell, account tokens or global config."""
from __future__ import annotations

import json
import copy
import math
import os
import re
from collections import OrderedDict
from datetime import datetime, timezone
from http.client import HTTPException
import shutil
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .sources import SourceError, external_search_url, extract_share_url, parse_metadata_url, parse_video_url, safe_thumbnail, select_thumbnail


class ToolError(RuntimeError):
    def __init__(self, message: str, code: str = "extraction_failed"):
        super().__init__(message)
        self.code = code


def douyin_unavailable(state: str) -> ToolError:
    if state == "missing":
        setup = r".\setup-local-ai.cmd --douyin-only" if os.name == "nt" else "./setup-macos.command"
        return ToolError(f"未安装抖音组件。请在程序目录运行 {setup}，完成后退出并重开帧迹。", "douyin_missing")
    if state == "failed":
        return ToolError("抖音组件启动失败。请完全退出帧迹后重开，再重试。", "douyin_start_failed")
    return ToolError("抖音组件未启用。请用桌面启动器打开帧迹，或用 --douyin-api 启动服务。", "douyin_disabled")


SETUP_MESSAGE = "未检测到可用的 yt-dlp。Windows 请运行项目 setup-yt-dlp.cmd，macOS 请运行 brew install yt-dlp 或放入 tools/yt-dlp，然后重启 FrameTrace；信息补全不需要 ffmpeg。"
VIMEO_PUBLIC_FAILURE = "Vimeo 公开元数据暂不可用；视频可能受限或网络不可达。可稍后重试或仅收藏链接。"
OEMBED_MAX_BYTES = 256 * 1024
METADATA_MAX_BYTES = 8_000_000
STDERR_TAIL_CHARS = 4096
# Keep every field consumed by _video/select_thumbnail, including the type guard.
# Search retains the entries envelope, but requests flat candidates only.
METADATA_FIELDS = ("_type", "id", "webpage_url", "original_url", "title", "uploader",
                   "channel", "duration", "upload_date", "release_date", "description",
                   "thumbnail", "thumbnails")
METADATA_TEMPLATE = "%(.{" + ",".join(METADATA_FIELDS) + "})j"
BILI_MAX_BYTES = 256 * 1024
BILI_DETAIL_TIMEOUT = 2.0
BILI_SEARCH_BUDGET = 8.0
XHS_HTML_MAX_BYTES = 2 * 1024 * 1024
XHS_ENRICH_TIMEOUT = 5.0
XHS_IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)
XHS_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
)
XHS_ORIGIN_VIDEO_HOST = "sns-video-bd.xhscdn.com"


class _XhsNoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise URLError("Xiaohongshu redirects are disabled")


def _mana_video_id(url: str) -> str | None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in ("manamana.net", "www.manamana.net", "m.manamana.net") or parts.path.rstrip("/") != "/video/detail":
        return None
    ids = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "id"]
    if len(ids) == 1 and re.fullmatch(r"[1-9][0-9]{0,14}", ids[0]):
        return ids[0]
    return None


def _mana_safe_resource_url(base_host: str, raw_key: object) -> str | None:
    if not isinstance(raw_key, str):
        return None
    key = raw_key.strip()
    if not key or len(key) > 512 or re.search(r"[\x00-\x20\x7f\\]", key):
        return None
    if key.startswith(("https://", "http://")):
        parsed = urlsplit(key)
        if (parsed.hostname or "").lower() == base_host and parsed.port in (None, 80, 443) and ".." not in parsed.path:
            return f"https://{base_host}{parsed.path}" + (f"?{parsed.query}" if parsed.query else "")
        return None
    key = key.lstrip("/")
    if not key or ".." in key or not re.fullmatch(r"[A-Za-z0-9/_=.+-]+", key):
        return None
    return f"https://{base_host}/{key}"


def _mana_video_data(video_id: str, *, timeout: float = 12.0) -> dict:
    """Fetch public MANA video detail metadata and direct multi-quality MP4 streams."""
    if not isinstance(video_id, str) or not re.fullmatch(r"[1-9][0-9]{0,14}", video_id):
        raise ToolError("MANA 视频 ID 无效。", "unsupported_url")
    endpoint = f"https://www.manamana.net/api/video/detail?videoId={video_id}"
    request = Request(
        endpoint,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://www.manamana.net/video/detail?id={video_id}",
        },
    )
    opener = build_opener(_XhsNoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200 or (urlsplit(response.geturl()).hostname or "").lower() != "www.manamana.net":
                raise ToolError("MANA 公开接口返回了异常响应。")
            doc = json.loads(response.read(2 * 1024 * 1024).decode("utf-8", "replace"))
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise ToolError("无法读取 MANA 作品详情，请稍后重试或确认该作品为公开视频。") from exc
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict) or not data:
        raise ToolError("未找到该 MANA 公开视频作品，可能已被作者下架或设为私密。")
    title = str(data.get("title") or "").strip()
    en_title = str(data.get("enTitle") or "").strip()
    if not title:
        title = en_title
    author = str(data.get("nickName") or "").strip()
    if not author and isinstance(data.get("creatorList"), list):
        for creator in data["creatorList"]:
            if isinstance(creator, dict) and str(creator.get("nickName") or "").strip():
                author = str(creator["nickName"]).strip()
                break
    thumb = safe_thumbnail(_mana_safe_resource_url("image.manamana.net", data.get("thumb")))
    intro = str(data.get("introductionText") or data.get("enIntroductionText") or "").strip()
    intro = re.sub(r"\s+", " ", intro)
    duration = None
    for candidate in (data.get("duration"),):
        try:
            val = float(candidate)
            if not isinstance(candidate, bool) and math.isfinite(val) and 0 < val <= 31536000:
                duration = val
                break
        except (TypeError, ValueError):
            pass
    published_at = None
    ct = data.get("createTime")
    if isinstance(ct, (int, float)) and not isinstance(ct, bool) and 100000000000 <= ct <= 4102444800000:
        published_at = datetime.fromtimestamp(ct / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
    elif isinstance(data.get("date"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["date"].strip()):
        published_at = data["date"].strip()

    qd_raw = data.get("qiniuData")
    qd = None
    if isinstance(qd_raw, str) and qd_raw.strip():
        try:
            qd = json.loads(qd_raw)
        except ValueError:
            qd = None
    elif isinstance(qd_raw, dict):
        qd = qd_raw
    streams: dict[str, str] = {}
    if isinstance(qd, dict):
        if duration is None:
            try:
                val = float(qd.get("duration"))
                if not isinstance(qd.get("duration"), bool) and math.isfinite(val) and 0 < val <= 31536000:
                    duration = val
            except (TypeError, ValueError):
                pass
        res_map = qd.get("resource") if isinstance(qd.get("resource"), dict) else {}
        for quality_key, field in (("1080p", "s1080"), ("720p", "s720"), ("480p", "s480")):
            u = _mana_safe_resource_url("video.manamana.net", res_map.get(field))
            if u:
                streams[quality_key] = u
        orig = _mana_safe_resource_url("video.manamana.net", qd.get("key") or qd.get("hash"))
        if orig:
            streams["orig"] = orig
    direct_url = _mana_safe_resource_url("video.manamana.net", data.get("url"))
    if direct_url and "orig" not in streams:
        streams["orig"] = direct_url

    return {
        "video_id": video_id,
        "title": title,
        "author": author,
        "thumbnail_url": thumb,
        "duration": duration,
        "published_at": published_at,
        "description": intro[:1600],
        "streams": streams,
    }


def _xhs_note_id(url: str) -> str | None:
    match = re.fullmatch(r"/explore/([0-9a-f]{24})/?", urlsplit(url).path)
    return match[1] if match else None


def _post_identity(source: str, url: str) -> str | None:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if source == "xiaohongshu":
        return _xhs_note_id(url)
    if source == "x":
        match = re.fullmatch(r"/(?:[A-Za-z0-9_]+|i/web)/status/([0-9]+)", path)
        return match[1] if match else None
    if source == "pinterest":
        match = re.fullmatch(r"/pin/([0-9]+)", path)
        return match[1] if match else None
    if source == "reddit":
        if (parts.hostname or "").lower() == "v.redd.it":
            match = re.fullmatch(r"/([a-z0-9]+)", path)
            return match[1] if match else None
        match = re.fullmatch(r"/(?:(?:r|user)/[A-Za-z0-9_-]+/)?comments/([a-z0-9]+)(?:/[A-Za-z0-9_-]+)?", path)
        if not match:
            match = re.fullmatch(r"/video/([a-z0-9]+)", path)
        return match[1] if match else None
    if source == "instagram":
        match = re.fullmatch(r"/(?:p|reel|tv)/([A-Za-z0-9_-]+)", path)
        return match[1] if match else None
    return None


def _x_syndication_token(tweet_id: str) -> str:
    value = (int(tweet_id) / 1e15) * math.pi
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    whole = int(value)
    frac = value - whole
    out = ""
    while whole:
        out = chars[whole % 36] + out
        whole //= 36
    out = (out or "0") + "."
    for _ in range(12):
        frac *= 36
        digit = int(frac)
        out += chars[digit]
        frac -= digit
    return re.sub(r"(?:0+|\.)", "", out)


class _PinnedHostRedirect(HTTPRedirectHandler):
    def __init__(self, allowed_hosts: tuple[str, ...]):
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        if parts.scheme != "https" or (parts.hostname or "").lower() not in self.allowed_hosts or parts.port not in (None, 443):
            raise URLError("Redirect outside pinned host rejected")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _public_json(endpoint: str, allowed_hosts: tuple[str, ...], *, timeout: float = 10.0) -> dict:
    request = Request(endpoint, headers={
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    })
    opener = build_opener(ProxyHandler({}), _PinnedHostRedirect(allowed_hosts))
    with opener.open(request, timeout=timeout) as response:
        final = urlsplit(response.geturl())
        if final.scheme != "https" or (final.hostname or "").lower() not in allowed_hosts or response.status != 200:
            raise ValueError("Unexpected public metadata response")
        length = response.headers.get("Content-Length")
        if length is not None and (not length.isdecimal() or int(length) > OEMBED_MAX_BYTES):
            raise ValueError("Oversized public metadata response")
        raw = response.read(OEMBED_MAX_BYTES + 1)
        if len(raw) > OEMBED_MAX_BYTES:
            raise ValueError("Oversized public metadata response")
    info = json.loads(raw)
    if not isinstance(info, dict):
        raise ValueError("Invalid public metadata JSON")
    return info


def _xhs_origin_video_url(key: object) -> str | None:
    """Build a strictly allowlisted original video URL from Xiaohongshu's originVideoKey."""
    if not isinstance(key, str):
        return None
    cleaned = key.strip()
    if (not 10 <= len(cleaned) <= 200 or ".." in cleaned
            or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+){0,3}", cleaned)):
        return None
    return f"https://{XHS_ORIGIN_VIDEO_HOST}/{cleaned}"


def _xhs_best_cover(note: dict) -> str | None:
    images = note.get("imageList")
    candidates: list[str] = []
    if isinstance(images, list) and images and isinstance(images[0], dict):
        img0 = images[0]
        info_list = img0.get("infoList")
        if isinstance(info_list, list):
            for scene in ("H5_DTL", "WB_DFT"):
                for entry in info_list:
                    if isinstance(entry, dict) and entry.get("imageScene") == scene and isinstance(entry.get("url"), str):
                        candidates.append(entry["url"])
        for key in ("urlDefault", "url"):
            if isinstance(img0.get(key), str):
                candidates.append(img0[key])
    for candidate in candidates:
        safe = safe_thumbnail(candidate)
        if safe:
            host = (urlsplit(safe).hostname or "").lower()
            if host == "xhscdn.com" or host.endswith(".xhscdn.com"):
                return safe
    return None


def _xhs_read_initial_state(target_url: str, user_agent: str) -> dict | None:
    request = Request(target_url, headers={
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Sec-Fetch-Mode": "navigate",
        "Accept-Encoding": "gzip",
    })
    opener = build_opener(ProxyHandler({}), _XhsNoRedirect())
    try:
        with opener.open(request, timeout=XHS_ENRICH_TIMEOUT) as response:
            if response.status != 200 or urlsplit(response.geturl()).hostname != "www.xiaohongshu.com":
                return None
            raw = response.read(XHS_HTML_MAX_BYTES + 1)
            if len(raw) > XHS_HTML_MAX_BYTES:
                return None
            encoding = (response.headers.get("Content-Encoding") or "").strip().lower()
        if encoding == "gzip":
            decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
            raw = decomp.decompress(raw, XHS_HTML_MAX_BYTES + 1)
            if len(raw) > XHS_HTML_MAX_BYTES or decomp.unconsumed_tail:
                return None
        elif encoding not in ("", "identity"):
            return None
        html = raw.decode("utf-8", errors="replace")
        match = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*</script>", html, re.S)
        if not match:
            return None
        state = json.loads(re.sub(r"\bundefined\b", "null", match[1]))
        return state if isinstance(state, dict) else None
    except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError, TypeError, RecursionError, zlib.error) as exc:
        if isinstance(exc, HTTPError):
            exc.close()
        return None


def _xhs_extract_note_fields(note: dict) -> dict:
    title = note.get("title")
    clean_title = " ".join(title.replace("\x00", "").split())[:500] if isinstance(title, str) and title.strip() else None
    user = note.get("user")
    nickname = (user.get("nickName") or user.get("nickname")) if isinstance(user, dict) else None
    author = " ".join(nickname.replace("\x00", "").split())[:300] if isinstance(nickname, str) and nickname.strip() else None
    published_at = None
    stamp_ms = note.get("time")
    if isinstance(stamp_ms, (int, float)) and not isinstance(stamp_ms, bool) and 0 < stamp_ms <= 253402300799000:
        published_at = datetime.fromtimestamp(stamp_ms / 1000, timezone.utc).date().isoformat()
    video = note.get("video") if isinstance(note.get("video"), dict) else {}
    consumer = video.get("consumer") if isinstance(video.get("consumer"), dict) else {}
    return {
        "title": clean_title,
        "author": author,
        "published_at": published_at,
        "thumbnail_url": _xhs_best_cover(note),
        "origin_video_url": _xhs_origin_video_url(consumer.get("originVideoKey")),
    }


def _xhs_page_data(url: str, note_id: str) -> dict:
    """Best-effort anonymous lookup of author, date, HD cover, and originVideoKey."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "www.xiaohongshu.com" or parts.port is not None:
        return {}
    if not re.fullmatch(r"[0-9a-f]{24}", note_id):
        return {}
    query = ("?" + parts.query) if parts.query else ""
    h5_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}{query}"
    state = _xhs_read_initial_state(h5_url, XHS_IOS_UA)
    if isinstance(state, dict):
        h5_note = (((state.get("noteData") or {}).get("data") or {}).get("noteData"))
        if isinstance(h5_note, dict) and (not h5_note.get("noteId") or h5_note.get("noteId") == note_id):
            data = _xhs_extract_note_fields(h5_note)
            if any(data.values()):
                return data
    pc_state = _xhs_read_initial_state(url, XHS_DESKTOP_UA)
    if isinstance(pc_state, dict):
        pc_note = (((pc_state.get("note") or {}).get("noteDetailMap") or {}).get(note_id) or {}).get("note")
        if isinstance(pc_note, dict):
            return _xhs_extract_note_fields(pc_note)
    return {}


def _xhs_page_fields(url: str, note_id: str) -> tuple[str | None, str | None, str | None]:
    """Return (author, published_at, hd_thumbnail_url) from Xiaohongshu's anonymous page."""
    data = _xhs_page_data(url, note_id)
    return data.get("author"), data.get("published_at"), data.get("thumbnail_url")


class _BiliNoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise URLError("Bilibili redirects are disabled")


def _bili_identity(url: str) -> tuple[str, str]:
    canonical = parse_metadata_url(url)
    # Only an exact canonical single-video identity; never forward query/headers.
    match = re.fullmatch(r"https://www\.bilibili\.com/video/(av([1-9][0-9]{0,18})|BV[A-Za-z0-9]{10})/", canonical["url"])
    if canonical["source"] != "bilibili" or not match or url != canonical["url"]:
        raise ValueError("Invalid Bilibili detail identity")
    return ("aid", match[2]) if match[2] else ("bvid", match[1])


def _bili_public(url: str) -> dict:
    """Worker-only anonymous request. The parent enforces a hard wall-clock limit."""
    key, identifier = _bili_identity(url)
    endpoint = "https://api.bilibili.com/x/web-interface/view?" + key + "=" + identifier
    request = Request(endpoint, headers={"Accept": "application/json", "User-Agent": "FrameTrace/0.10.5"})
    # Independent opener: no environment proxies, cookies, auth, or redirects.
    opener = build_opener(ProxyHandler({}), _BiliNoRedirect())
    try:
        with opener.open(request, timeout=1.5) as response:
            if response.status != 200 or response.geturl() != endpoint:
                raise ValueError("Unexpected Bilibili response")
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > BILI_MAX_BYTES):
                raise ValueError("Oversized Bilibili response")
            raw = response.read(BILI_MAX_BYTES + 1)
            if len(raw) > BILI_MAX_BYTES:
                raise ValueError("Oversized Bilibili response")
    except HTTPError as exc:
        exc.close()
        raise
    info = json.loads(raw)
    if not isinstance(info, dict) or type(info.get("code")) is not int or info["code"] != 0:
        raise ValueError("Bilibili public detail unavailable")
    data = info.get("data")
    if (not isinstance(data, dict) or type(data.get("aid")) is not int
            or not 0 < data["aid"] < 10**19 or not isinstance(data.get("bvid"), str)
            or not re.fullmatch(r"BV[A-Za-z0-9]{10}", data["bvid"])
            or str(data[key]) != identifier):
        raise ValueError("Mismatched Bilibili response identity")
    date = None
    stamp = data.get("pubdate")
    if type(stamp) is int and 0 < stamp <= 253402300799:
        date = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y%m%d")
    pic = safe_thumbnail(data.get("pic"))
    if pic and not any((urlsplit(pic).hostname or "").endswith("." + host)
                       or urlsplit(pic).hostname == host for host in ("hdslb.com", "biliimg.com")):
        pic = None
    owner = data.get("owner")
    result = Resolver._video({"webpage_url": url, "title": data.get("title"),
                              "thumbnail": pic, "uploader": owner.get("name") if isinstance(owner, dict) else None,
                              "duration": data.get("duration"), "upload_date": date,
                              "description": data.get("desc")})
    if result is None:
        raise ValueError("Missing Bilibili title")
    result.update(verified=False, metadata_resolved_at=None, metadata_status="partial")
    return result


def _bili_detail(url: str, timeout: float) -> dict:
    _bili_identity(url)
    # subprocess.run kills AND waits on timeout, including stuck DNS/slow bodies.
    # No executor threads, detached tasks, retries, shell, or yt-dlp here.
    completed = subprocess.run([sys.executable, "-B", "-m", "frametrace.tools", "--bili-detail", url],
                               cwd=Path(__file__).resolve().parent.parent, shell=False,
                               capture_output=True, text=True, encoding="utf-8", errors="strict",
                               timeout=min(BILI_DETAIL_TIMEOUT, timeout),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if completed.returncode or len(completed.stdout.encode("utf-8")) > BILI_MAX_BYTES:
        raise ValueError("Bilibili detail unavailable")
    result = json.loads(completed.stdout)
    if not isinstance(result, dict) or result.get("url") != url or result.get("verified") is not False:
        raise ValueError("Invalid detail worker response")
    return result


def _bili_enrich(items: list[dict]) -> None:
    deadline = time.monotonic() + BILI_SEARCH_BUDGET
    for video in items[:8]:
        if video["verified"] or ("title" not in video["missing_fields"] and video.get("thumbnail_url")):
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            detail = _bili_detail(video["url"], remaining)
        except (SourceError, ValueError, TypeError, OSError, subprocess.SubprocessError, HTTPException, RecursionError) as exc:
            # A single failure (including 412) stops the whole enrichment stage.
            if isinstance(exc, HTTPError):
                exc.close()
            break
        for field in tuple(video["missing_fields"]):
            if field in ("title", "thumbnail_url", "author", "duration", "published_at", "description_snippet"):
                if detail.get(field) is not None and detail[field] != "":
                    video[field] = detail[field]
                    video["missing_fields"].remove(field)
        video.update(verified=False, metadata_resolved_at=None,
                     metadata_status="unverified" if "title" in video["missing_fields"] else "partial")


def _vimeo_endpoint(url: str) -> bool:
    """Every redirect must stay on the fixed public HTTPS API host."""
    try:
        parts = urlsplit(url)
        return (not re.search(r"[\x00-\x20\x7f\\]", url) and parts.scheme == "https"
                and parts.hostname == "vimeo.com" and parts.port in (None, 443)
                and parts.username is None and parts.password is None)
    except (TypeError, ValueError):
        return False


class _VimeoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _vimeo_endpoint(newurl):
            raise URLError("Vimeo redirect rejected")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen(request: Request, *, timeout: int):
    # A per-call opener never inherits cookies, authentication or proxy handlers.
    return build_opener(ProxyHandler({}), _VimeoRedirect()).open(request, timeout=timeout)


def find_yt_dlp(workspace: Path) -> str | None:
    relatives = (
        ("tools/yt-dlp.exe", "tools/yt-dlp/yt-dlp.exe", "tools/yt-dlp")
        if os.name == "nt"
        else ("tools/yt-dlp", "tools/yt-dlp/yt-dlp")
    )
    for relative in relatives:
        candidate = workspace / relative
        if (candidate.is_file() and os.access(candidate, os.X_OK)
                and candidate.resolve().is_relative_to(workspace.resolve())
                and candidate.resolve().is_relative_to((workspace / "tools").resolve())):
            if candidate.suffix.lower() in (".exe", ""):
                return str(candidate.resolve())
    found = shutil.which("yt-dlp")
    if found and Path(found).suffix.lower() not in (".bat", ".cmd", ".ps1"):
        return found
    return None


def _message(stderr: str) -> str:
    # Do not return multi-megabyte logs or terminal control sequences to the UI.
    lines = [line.strip() for line in stderr[-STDERR_TAIL_CHARS:].splitlines() if line.strip()]
    message = lines[-1] if lines else "yt-dlp 未返回可用结果。"
    return "".join(char for char in message if ord(char) >= 32)[:600]


class Resolver:
    CACHE_TTL = 300
    CACHE_LIMIT = 128

    def __init__(self, executable: str | None, douyin_api=None):
        self.executable = executable
        self.douyin_api = douyin_api
        self.douyin_state = "disabled"
        self._cache = OrderedDict()
        self._cache_lock = threading.Lock()

    def _remember(self, video: dict) -> None:
        with self._cache_lock:
            self._cache[video["url"]] = (time.monotonic(), copy.deepcopy(video))
            self._cache.move_to_end(video["url"])
            while len(self._cache) > self.CACHE_LIMIT:
                self._cache.popitem(last=False)

    def confirmed(self, url: str) -> dict | None:
        """Server-produced, short-lived metadata; client fields never enter here."""
        try:
            url = parse_metadata_url(url)["url"]
        except SourceError:
            return None
        with self._cache_lock:
            entry = self._cache.get(url)
            if entry is None:
                return None
            if time.monotonic() - entry[0] >= self.CACHE_TTL:
                del self._cache[url]
                return None
            return copy.deepcopy(entry[1])

    def _douyin_resolve(self, requested_url: str) -> dict:
        if self.douyin_api is None:
            raise douyin_unavailable(self.douyin_state)
        data = self.douyin_api.resolve(requested_url)
        if not isinstance(data, dict):
            raise ToolError("抖音解析服务返回了无效的元数据。")
        canonical = data.get("canonical_url")
        if not isinstance(canonical, str) or not re.fullmatch(r"https://www\.douyin\.com/video/[1-9][0-9]{14,21}", canonical):
            raise ToolError("抖音解析服务未返回有效的规范视频链接。")
        if requested_url.startswith("https://www.douyin.com/video/") and canonical != requested_url:
            raise ToolError("抖音返回的视频链接与请求不匹配。")
        upload_date = None
        published = data.get("published_at")
        if isinstance(published, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", published, re.ASCII):
            upload_date = published.replace("-", "")
        thumbnails = [{"url": u} for u in (data.get("thumbnails") or []) if isinstance(u, str)]
        resolved = self._video(
            {
                "webpage_url": requested_url,
                "title": data.get("title"),
                "uploader": data.get("author"),
                "thumbnail": data.get("thumbnail_url"),
                "thumbnails": thumbnails,
                "duration": data.get("duration"),
                "upload_date": upload_date,
                "description": data.get("description"),
            },
            requested_url,
        )
        if resolved is None or resolved["url"] != requested_url:
            raise ToolError("未取得此抖音视频的有效元数据。")
        return resolved

    def _mana_resolve(self, requested_url: str) -> dict:
        vid = _mana_video_id(requested_url)
        if not vid:
            raise ToolError("请使用有效的 MANA 视频作品页链接（/video/detail?id=...）。", "unsupported_url")
        data = _mana_video_data(vid)
        upload_date = data["published_at"].replace("-", "") if isinstance(data.get("published_at"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["published_at"]) else None
        resolved = self._video(
            {
                "webpage_url": requested_url,
                "title": data.get("title"),
                "uploader": data.get("author"),
                "thumbnail": data.get("thumbnail_url"),
                "duration": data.get("duration"),
                "upload_date": upload_date,
                "description": data.get("description"),
            },
            requested_url,
        )
        if resolved is None or resolved["url"] != requested_url:
            raise ToolError("未取得此 MANA 视频的有效元数据。")
        return resolved

    def resolve(self, url: str) -> dict:
        try:
            video = parse_metadata_url(url)
        except SourceError as exc:
            raise ToolError(str(exc), "unsupported_url") from exc
        if video["source"] == "douyin":
            resolved = self._douyin_resolve(video["url"])
            self._remember(resolved)
            return resolved
        if video["source"] == "mana":
            resolved = self._mana_resolve(video["url"])
            self._remember(resolved)
            return resolved
        try:
            info = self._extract(video["url"])
            if video["source"] == "x" and isinstance(info, dict) and info.get("_type") == "playlist":
                entries = info.get("entries")
                if isinstance(entries, list) and entries and isinstance(entries[0], dict):
                    info = entries[0]
            if video["source"] in ("xiaohongshu", "x", "pinterest", "reddit", "instagram"):
                expected_id = _post_identity(video["source"], video["url"])
                candidate = info.get("webpage_url") or info.get("original_url") or video["url"] if isinstance(info, dict) else None
                if (not isinstance(info, dict) or not expected_id
                        or not isinstance(candidate, str) or _post_identity(video["source"], candidate) != expected_id):
                    raise ToolError("未取得此视频的有效元数据，或提取器返回了不同/不受支持的视频链接。")
                info = {**info, "webpage_url": video["url"]}
            resolved = self._video(info, video["url"])
            if resolved is None or resolved["url"] != video["url"]:
                raise ToolError("未取得此视频的有效元数据，或提取器返回了不同/不受支持的视频链接。")
            if video["source"] == "xiaohongshu":
                note_id = _xhs_note_id(video["url"])
                if note_id:
                    enriched = _xhs_page_fields(video["url"], note_id)
                    author = enriched[0] if isinstance(enriched, tuple) and len(enriched) > 0 else None
                    published_at = enriched[1] if isinstance(enriched, tuple) and len(enriched) > 1 else None
                    hd_thumb = safe_thumbnail(enriched[2]) if isinstance(enriched, tuple) and len(enriched) > 2 else None
                    if author and not resolved.get("author"):
                        resolved["author"] = author
                        if "author" in resolved["missing_fields"]:
                            resolved["missing_fields"].remove("author")
                    if published_at and not resolved.get("published_at"):
                        resolved["published_at"] = published_at
                        if "published_at" in resolved["missing_fields"]:
                            resolved["missing_fields"].remove("published_at")
                    if hd_thumb and (not resolved.get("thumbnail_url")
                                     or "!h5_1080" in urlsplit(hd_thumb).path.lower()
                                     or "!nd_prv_" in urlsplit(resolved["thumbnail_url"]).path.lower()):
                        resolved["thumbnail_url"] = hd_thumb
                        if "thumbnail_url" in resolved["missing_fields"]:
                            resolved["missing_fields"].remove("thumbnail_url")
                    resolved["metadata_status"] = "partial" if resolved["missing_fields"] else "complete"
            elif video["source"] == "pinterest" and not resolved.get("author"):
                try:
                    public = self._pinterest_public(video["url"], timeout=4.0)
                    if public.get("author"):
                        resolved["author"] = public["author"]
                        if "author" in resolved["missing_fields"]:
                            resolved["missing_fields"].remove("author")
                        resolved["metadata_status"] = "partial" if resolved["missing_fields"] else "complete"
                except ToolError:
                    pass
        except ToolError as primary_error:
            if video["source"] == "vimeo":
                # Use the same validated canonical identity for every metadata operation.
                # This retrieves metadata only; it does not establish download access.
                resolved = self._vimeo_public(video["url"])
            elif video["source"] in ("x", "pinterest", "reddit"):
                fallback_fn = {"x": self._x_public, "pinterest": self._pinterest_public, "reddit": self._reddit_public}[video["source"]]
                try:
                    resolved = fallback_fn(video["url"])
                except ToolError:
                    raise primary_error from None
            else:
                raise
        self._remember(resolved)
        return resolved

    @staticmethod
    def _vimeo_public(canonical_url: str) -> dict:
        endpoint = "https://vimeo.com/api/oembed.json?url=" + quote(canonical_url, safe="")
        request = Request(endpoint, headers={"Accept": "application/json", "User-Agent": "FrameTrace/0.10.4"})
        try:
            with urlopen(request, timeout=10) as response:
                if not _vimeo_endpoint(response.geturl()) or response.status != 200:
                    raise ValueError("Unexpected Vimeo response")
                length = response.headers.get("Content-Length")
                if length is not None and (not length.isdecimal() or int(length) > OEMBED_MAX_BYTES):
                    raise ValueError("Oversized Vimeo response")
                raw = response.read(OEMBED_MAX_BYTES + 1)
                if len(raw) > OEMBED_MAX_BYTES:
                    raise ValueError("Oversized Vimeo response")
            info = json.loads(raw)
            if not isinstance(info, dict):
                raise ValueError("Invalid Vimeo metadata")
            identifier = info.get("video_id")
            if (isinstance(identifier, bool) or not isinstance(identifier, (int, str))
                    or str(identifier) != canonical_url.rsplit("/", 1)[1]
                    or info.get("provider_name") != "Vimeo" or info.get("type") != "video"):
                raise ValueError("Mismatched Vimeo identity")
            privacy = info.get("privacy")
            if (info.get("private") or info.get("is_private") or info.get("error")
                    or (privacy is not None and privacy not in ("public", "anybody")
                        and not (isinstance(privacy, dict) and privacy.get("view") in ("public", "anybody")))):
                raise ValueError("Restricted Vimeo metadata")
            title = info.get("title")
            title = " ".join(title.replace("\x00", "").split()) if isinstance(title, str) else ""
            if not title or title.lower() in ("private video", "password protected video", "password-protected video"):
                raise ValueError("Missing public Vimeo title")
            thumbnail = safe_thumbnail(info.get("thumbnail_url"))
            if thumbnail:
                host = urlsplit(thumbnail).hostname or ""
                if host != "vimeocdn.com" and not host.endswith(".vimeocdn.com"):
                    thumbnail = None
            upload_date = None
            value = info.get("upload_date")
            if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?)?", value, re.ASCII):
                try:
                    upload_date = datetime.fromisoformat(value).strftime("%Y%m%d")
                except ValueError:
                    pass
            resolved = Resolver._video({"webpage_url": canonical_url, "title": title,
                                        "uploader": info.get("author_name"), "thumbnail": thumbnail,
                                        "description": info.get("description"), "duration": info.get("duration"),
                                        "upload_date": upload_date}, canonical_url)
            if resolved is None:
                raise ValueError("Missing public Vimeo title")
            return resolved
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError, TypeError, RecursionError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            raise ToolError(VIMEO_PUBLIC_FAILURE, "public_metadata_unavailable") from exc

    @staticmethod
    def _x_public(canonical_url: str) -> dict:
        tweet_id = _post_identity("x", canonical_url)
        if not tweet_id:
            raise ToolError("X 公开元数据暂不可用。", "public_metadata_unavailable")
        endpoint = f"https://cdn.syndication.twimg.com/tweet-result?id={tweet_id}&token={_x_syndication_token(tweet_id)}"
        try:
            info = _public_json(endpoint, ("cdn.syndication.twimg.com",))
            if str(info.get("id_str") or "") != tweet_id:
                raise ValueError("Mismatched X tweet identity")
            text = info.get("text")
            title = " ".join(text.replace("\x00", "").split()) if isinstance(text, str) else ""
            user = info.get("user") if isinstance(info.get("user"), dict) else {}
            author = user.get("name") or user.get("screen_name")
            if not title and isinstance(author, str) and author.strip():
                title = f"{author.strip()} - X {tweet_id}"
            if not title:
                raise ValueError("Missing X title")
            media_list = info.get("mediaDetails") if isinstance(info.get("mediaDetails"), list) else []
            first_media = media_list[0] if media_list and isinstance(media_list[0], dict) else {}
            thumbnail = safe_thumbnail(first_media.get("media_url_https"))
            if thumbnail and not ((urlsplit(thumbnail).hostname or "").endswith(".twimg.com") or urlsplit(thumbnail).hostname == "twimg.com"):
                thumbnail = None
            duration_ms = (first_media.get("video_info") or {}).get("duration_millis") if isinstance(first_media.get("video_info"), dict) else None
            duration = duration_ms / 1000.0 if isinstance(duration_ms, (int, float)) and not isinstance(duration_ms, bool) and duration_ms > 0 else None
            upload_date = None
            created = info.get("created_at")
            if isinstance(created, str):
                try:
                    upload_date = datetime.fromisoformat(created.replace("Z", "+00:00")).strftime("%Y%m%d")
                except ValueError:
                    pass
            resolved = Resolver._video({"webpage_url": canonical_url, "title": title,
                                        "uploader": author, "thumbnail": thumbnail,
                                        "description": text if isinstance(text, str) else None,
                                        "duration": duration, "upload_date": upload_date}, canonical_url)
            if resolved is None:
                raise ValueError("Invalid X metadata")
            return resolved
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError, TypeError, RecursionError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            raise ToolError("X 公开元数据暂不可用；帖子可能受限或网络不可达。", "public_metadata_unavailable") from exc

    @staticmethod
    def _pinterest_public(canonical_url: str, *, timeout: float = 10.0) -> dict:
        endpoint = "https://www.pinterest.com/oembed.json?url=" + quote(canonical_url + "/", safe="")
        try:
            info = _public_json(endpoint, ("www.pinterest.com",), timeout=timeout)
            if info.get("provider_name") != "Pinterest":
                raise ValueError("Unexpected Pinterest provider")
            title = info.get("title")
            title = " ".join(title.replace("\x00", "").split()) if isinstance(title, str) else ""
            if not title:
                raise ValueError("Missing Pinterest title")
            thumbnail = safe_thumbnail(info.get("thumbnail_url"))
            if thumbnail and not ((urlsplit(thumbnail).hostname or "").endswith(".pinimg.com") or urlsplit(thumbnail).hostname == "pinimg.com"):
                thumbnail = None
            resolved = Resolver._video({"webpage_url": canonical_url, "title": title,
                                        "uploader": info.get("author_name"), "thumbnail": thumbnail}, canonical_url)
            if resolved is None:
                raise ValueError("Invalid Pinterest metadata")
            return resolved
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError, TypeError, RecursionError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            raise ToolError("Pinterest 公开元数据暂不可用。", "public_metadata_unavailable") from exc

    @staticmethod
    def _reddit_public(canonical_url: str) -> dict:
        if (urlsplit(canonical_url).hostname or "").lower() != "www.reddit.com":
            raise ToolError("Reddit 短媒体链接暂不支持公开元数据回退。", "public_metadata_unavailable")
        endpoint = "https://www.reddit.com/oembed?url=" + quote(canonical_url, safe="")
        try:
            info = _public_json(endpoint, ("www.reddit.com",))
            if str(info.get("provider_name") or "").lower() != "reddit":
                raise ValueError("Unexpected Reddit provider")
            title = info.get("title")
            title = " ".join(title.replace("\x00", "").split()) if isinstance(title, str) else ""
            if not title:
                raise ValueError("Missing Reddit title")
            resolved = Resolver._video({"webpage_url": canonical_url, "title": title,
                                        "uploader": info.get("author_name")}, canonical_url)
            if resolved is None:
                raise ValueError("Invalid Reddit metadata")
            return resolved
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException, ValueError, TypeError, RecursionError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            raise ToolError("Reddit 公开元数据暂不可用。", "public_metadata_unavailable") from exc

    def _extract(self, target: str) -> dict:
        if not self.executable:
            raise ToolError(SETUP_MESSAGE, "tool_missing")
        # Do not apply a per-video print template to ytsearch8:/bilisearch8:.
        # Only already validated, supported single-video URLs use projection.
        try:
            single = parse_metadata_url(target)
        except SourceError:
            single = None
        projected = single is not None and single["source"] in ("youtube", "bilibili")
        output = ["--print", METADATA_TEMPLATE] if projected else ["--dump-single-json"]
        extractor = {
            "tiktok": "TikTok",
            "xiaohongshu": "XiaoHongShu",
            "x": "twitter",
            "pinterest": "Pinterest",
            "reddit": "Reddit",
            "instagram": "Instagram",
        }.get(single["source"]) if single else None
        if extractor:
            output = ["--use-extractors", extractor, *output]
        search = target.startswith(("ytsearch8:", "bilisearch8:"))
        if search:
            output += ["--flat-playlist", "--ignore-errors", "--no-abort-on-error"]
        args = [self.executable, "--ignore-config", "--js-runtimes", "node", "--no-cache-dir", "--no-playlist", "--skip-download",
                *output, "--no-warnings", "--socket-timeout", "12", "--retries", "1", "--", target]
        try:
            result = subprocess.run(args, shell=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise ToolError("解析超时（40 秒），可以稍后重试或在原平台打开。", "timed_out") from exc
        except OSError as exc:
            raise ToolError(SETUP_MESSAGE, "tool_missing") from exc
        if result.returncode:
            raise ToolError(_message(result.stderr))
        if len(result.stdout.encode("utf-8")) > METADATA_MAX_BYTES:
            raise ToolError("平台返回数据过大，已停止解析。")
        try:
            result = json.loads(result.stdout)
        except (ValueError, TypeError) as exc:
            raise ToolError("yt-dlp 未返回有效的 JSON 元数据。") from exc
        if not isinstance(result, dict):
            raise ToolError("yt-dlp 元数据格式不受支持。")
        return result

    @staticmethod
    def _video(info: dict, fallback: str | None = None) -> dict | None:
        if not isinstance(info, dict) or info.get("_type", "video") != "video" or "entries" in info:
            return None
        candidate = info.get("webpage_url") or info.get("original_url") or fallback
        if not candidate:
            return None
        try:
            video = parse_metadata_url(candidate)
        except SourceError:
            return None
        title = info.get("title")
        if not isinstance(title, str):
            return None
        title = " ".join(title.replace("\x00", "").split())
        if not title:
            return None
        author = info.get("uploader") or info.get("channel")
        video.update(title=title[:500], author=" ".join(author.replace("\x00", "").split())[:300] if isinstance(author, str) else "",
                     thumbnail_url=select_thumbnail(info), verified=True)
        duration = info.get("duration")
        if isinstance(duration, (float, int)) and not isinstance(duration, bool) and 0 <= duration <= 31536000:
            video["duration"] = duration
        video["published_at"] = None
        for field in ("upload_date", "release_date"):
            value = info.get(field)
            if isinstance(value, str) and len(value) == 8 and value.isascii() and value.isdigit():
                try:
                    video["published_at"] = datetime.strptime(value, "%Y%m%d").date().isoformat()
                    break
                except ValueError:
                    pass
        description = info.get("description")
        video["description_snippet"] = " ".join(description.replace("\x00", "").split())[:500] if isinstance(description, str) else None
        video["metadata_resolved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        video["missing_fields"] = [field for field in ("author", "thumbnail_url", "duration", "published_at", "description_snippet")
                                   if video.get(field) is None or video.get(field) == ""]
        video["metadata_status"] = "partial" if video["missing_fields"] else "complete"
        return video

    @staticmethod
    def _search_video(info: dict, source: str) -> dict | None:
        """Normalize search identities without promoting summaries to confirmed metadata."""
        if (not isinstance(info, dict) or "entries" in info or info.get("error")
                or info.get("_type", "video") not in ("video", "url", "url_transparent")
                or info.get("is_live") or info.get("is_upcoming")
                or info.get("live_status") in ("is_live", "is_upcoming")):
            return None
        # Duration, dates and descriptions also occur in flat search summaries.
        # Only actual video results with format records can use the old validator.
        formats = info.get("formats")
        full = (info.get("_type", "video") == "video" and isinstance(formats, list)
                and any(isinstance(f, dict) and isinstance(f.get("url"), str)
                        and f["url"].startswith(("https://", "http://")) for f in formats))
        identities = [info.get(key) for key in ("webpage_url", "original_url")
                      if info.get(key) is not None and info.get(key) != ""]
        # For full records `url` can be a media transport URL, not a page identity.
        if not full and info.get("url") is not None and info.get("url") != "":
            identities.append(info["url"])
        if not identities:
            identities = [info.get("id")]
        canonical = None
        for value in identities:
            if not isinstance(value, str):
                return None
            if source == "youtube" and re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
                value = "https://www.youtube.com/watch?v=" + value
            elif source == "bilibili" and re.fullmatch(r"BV[A-Za-z0-9]{10}", value):
                value = "https://www.bilibili.com/video/" + value + "/"
            try:
                parsed = parse_metadata_url(value)
            except SourceError:
                return None
            if (parsed["source"] != source or urlsplit(value).path.startswith("/live/")
                    or (canonical is not None and canonical != parsed["url"])):
                return None
            canonical = parsed["url"]
        # Never rescue an explicitly unsafe page with an otherwise plausible ID.
        if full:
            return Resolver._video(info, canonical)
        title = info.get("title")
        has_title = isinstance(title, str) and bool(title.replace("\x00", "").strip())
        candidate = dict(info, _type="video", webpage_url=canonical,
                         title=title if has_title else canonical)
        video = Resolver._video(candidate)
        if video:
            video.update(verified=False, metadata_resolved_at=None,
                         metadata_status="partial" if has_title else "unverified")
            if not has_title:
                video["missing_fields"].append("title")
        return video

    def discover(self, query: str, source: str) -> dict:
        if not isinstance(query, str) or not query.strip() or len(query) > 4096:
            raise SourceError("请输入视频链接或搜索关键词。")
        query = query.strip()
        extracted_share = extract_share_url(query)
        if extracted_share:
            query = extracted_share
        # Any scheme or common domain-like input is treated as a URL, never as an extractor argument.
        is_url = "://" in query or query.lower().startswith(("http:", "https:", "file:", "javascript:", "data:", "ftp:"))
        if is_url:
            video = parse_video_url(query)
            try:
                if (video["source"] == "douyin" and self.douyin_api is not None
                        and urlsplit(video["url"]).hostname == "v.douyin.com"):
                    expanded = self.douyin_api.expand(video["url"])
                    if not isinstance(expanded, str) or not re.fullmatch(r"https://www\.douyin\.com/video/[1-9][0-9]{14,21}", expanded):
                        raise ToolError("短链未指向受支持的抖音单视频。", "unsupported_url")
                    video = parse_video_url(expanded)
                    query = video["url"]
                resolved = self.resolve(query)
                message = "已获取视频信息；平台未提供部分字段。" if resolved["missing_fields"] else "已获取视频信息。"
                if video["source"] == "vimeo":
                    message += " 仅核实元数据，不代表可下载。"
                return {"status": "resolved", "items": [resolved], "message": message, "external_url": video["url"]}
            except ToolError as exc:
                return {"status": "unverified", "items": [video], "external_url": video["url"],
                        "error_code": exc.code,
                        "message": f"解析失败：{exc} 仍可仅收藏此链接（元数据未核实）。"}
        external = external_search_url(source, query)
        if source not in ("youtube", "bilibili"):
            return {"status": "external", "items": [], "external_url": external, "message": "请在原平台搜索，再粘贴视频链接进行收藏。"}
        if not self.executable:
            return {"status": "external", "items": [], "external_url": external,
                    "message": "未检测到 yt-dlp，站内结果暂不可用。可前往原平台搜索后粘贴链接。"}
        try:
            info = self._extract(("ytsearch8:" if source == "youtube" else "bilisearch8:") + query)
            entries = info.get("entries", [])
            if not isinstance(entries, list):
                raise ToolError("搜索返回格式不受支持。")
            items, seen = [], set()
            for entry in entries[:8]:
                try:
                    video = self._search_video(entry, source)
                except (SourceError, ToolError, ValueError, TypeError, OverflowError):
                    # A malformed candidate must not discard its usable siblings.
                    continue
                if video and video["url"] not in seen:
                    seen.add(video["url"])
                    if video["verified"]:
                        self._remember(video)
                    items.append(video)
            if source == "bilibili":
                _bili_enrich(items)
            return {"status": "results", "items": items, "external_url": external,
                    "message": f"找到 {len(items)} 个视频。" if items else "本次未取得可展示视频，可尝试原平台搜索。"}
        except ToolError as exc:
            return {"status": "error", "items": [], "external_url": external, "error_code": exc.code, "message": "搜索失败：" + str(exc)}


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--bili-detail":
        sys.exit(2)
    try:
        print(json.dumps(_bili_public(sys.argv[2]), ensure_ascii=False))
    except (SourceError, HTTPError, URLError, TimeoutError, OSError, HTTPException,
            ValueError, TypeError, OverflowError, RecursionError):
        sys.exit(1)
