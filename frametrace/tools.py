"""Optional yt-dlp integration. No installs, shell, account tokens or global config."""
from __future__ import annotations

import base64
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
from urllib.parse import parse_qsl, quote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, OpenerDirector, ProxyHandler, Request, build_opener

from .mac_app import is_bundle
from .sources import SourceError, extract_share_url, parse_metadata_url, parse_video_url, safe_thumbnail, select_thumbnail, x_post_parts


class ToolError(RuntimeError):
    def __init__(self, message: str, code: str = "extraction_failed"):
        super().__init__(message)
        self.code = code
        self.preview: dict | None = None


def douyin_unavailable(state: str) -> ToolError:
    if state == "missing":
        if is_bundle(Path(__file__).resolve().parents[1]):
            return ToolError("未检测到内置抖音组件。请从原 DMG 重新安装 FrameTrace.app。", "douyin_missing")
        setup = r".\setup-local-ai.cmd --douyin-only" if os.name == "nt" else "./setup-macos.command"
        return ToolError(f"未安装抖音组件。请在程序目录运行 {setup}，完成后退出并重开帧迹。", "douyin_missing")
    if state == "failed":
        return ToolError("抖音组件启动失败。请完全退出帧迹后重开，再重试。", "douyin_start_failed")
    return ToolError("抖音组件未启用。请用桌面启动器打开帧迹，或用 --douyin-api 启动服务。", "douyin_disabled")


SETUP_MESSAGE = "内置 yt-dlp 不可用，请从原 DMG 重新安装 FrameTrace.app。" if is_bundle(Path(__file__).resolve().parents[1]) else "未检测到可用的 yt-dlp。Windows 请运行项目 setup-yt-dlp.cmd，macOS 请运行 brew install yt-dlp 或放入 tools/yt-dlp，然后重启 FrameTrace；信息补全不需要 ffmpeg。"
VIMEO_PUBLIC_FAILURE = "Vimeo 公开元数据暂不可用；视频可能受限或网络不可达。可稍后重试或仅收藏链接。"
OEMBED_MAX_BYTES = 256 * 1024
YOUTUBE_OEMBED_TIMEOUT = 5.0
_YOUTUBE_PREVIEWS = threading.BoundedSemaphore(4)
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
    if source == "x":
        return x_post_parts(url)[0]
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if source == "xiaohongshu":
        return _xhs_note_id(url)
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


def _x_extracted(info: dict, url: str) -> dict:
    """A yt-dlp playlist can omit photos. Never use its offset as an X index."""
    post_id, index = x_post_parts(url)
    entries = info.get("entries", [info]) if isinstance(info, dict) else []
    selected = None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get("_type", "video") != "video":
            continue
        if entry.get("display_id") and str(entry["display_id"]) != post_id:
            continue
        links = [entry.get(k) for k in ("webpage_url", "original_url") if entry.get(k)]
        ids = [x_post_parts(link) if isinstance(link, str) else (None, None) for link in links]
        if not ids or any(key != post_id or index and slot != index for key, slot in ids):
            continue
        if _has_video(entry):
            if selected is not None:
                # Two entries echoing the same requested URL cannot identify the selection.
                raise ToolError(_RETRY["extraction_failed"])
            selected = {**entry, "title": entry.get("title") or info.get("title")}
            if not index:
                break
    if selected is not None:
        return selected
    raise ToolError(_RETRY["extraction_failed"])


def _x_video(media: object) -> bool:
    if not isinstance(media, dict):
        return False
    details = media.get("video_info")
    return (media.get("type") in ("video", "animated_gif")
            or isinstance(details, dict) and bool(details.get("duration_millis") or details.get("variants")))


def _x_media(media, index, *, quoted=None, extra=False, text=False):
    """Only a complete post can prove that it contains no video."""
    if isinstance(media, list) and media:
        if index:
            if index > len(media) or (isinstance(media[index - 1], dict)
                                     and media[index - 1].get("type") == "photo"):
                raise ToolError(_UNAVAILABLE["invalid_media_index"], "invalid_media_index")
            return media[index - 1] if _x_video(media[index - 1]) else None
        video = next((item for item in media if _x_video(item)), None)
        if video:
            return video
    if isinstance(quoted, list) and any(_x_video(item) for item in quoted):
        raise ToolError(_UNAVAILABLE["quoted_video"], "quoted_video")
    if not extra:
        if isinstance(media, list) and media and all(isinstance(m, dict) and m.get("type") == "photo" for m in media):
            raise ToolError(_UNAVAILABLE["images_only"], "images_only")
        # Syndication can omit mediaDetails. Only a complete text post qualifies,
        # including when the copied URL names a nonexistent video slot.
        if text and media in (None, []):
            raise ToolError(_UNAVAILABLE["text_only"], "text_only")
    return None


def _x_post_evidence(output: str, url: str) -> None:
    """Read only yt-dlp's in-memory public post response on extraction failure.

    The syndication endpoint may be unavailable. Reuse the extractor's existing
    response, never log the diagnostic stream or return it to the UI.
    """
    post_id, index = x_post_parts(url)
    lines = iter(output.splitlines())
    for line in lines:
        if not (line.startswith("[twitter] Dumping request to https://x.com/i/api/graphql/")
                and line.partition("?")[0].endswith("/TweetResultByRestId")):
            continue
        encoded = next(lines, "")
        if len(encoded) > OEMBED_MAX_BYTES * 2:
            continue
        try:
            result = json.loads(base64.b64decode(encoded, validate=True))["data"]["tweetResult"]["result"]
            if result.get("__typename") == "TweetWithVisibilityResults":
                result = result["tweet"]
            post = result["legacy"]
            if result.get("rest_id") != post_id or post.get("id_str") != post_id:
                continue
            entities = post["entities"]
            media = post.get("extended_entities", {}).get("media")
            quote = result.get("quoted_status_result", {}).get("result", {})
            quoted = quote.get("legacy", {}).get("extended_entities", {}).get("media")
            extra = (post.get("is_quote_status") is not False or quote or result.get("card")
                     or post.get("retweeted_status_result") or entities.get("urls") or post.get("truncated"))
            text = (isinstance(post.get("full_text"), str) and post["full_text"].strip()
                    and not entities.get("media") and "extended_entities" not in post)
            _x_media(media, index, quoted=quoted, extra=extra, text=text)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            continue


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


def _public_endpoint(url: str, allowed_hosts: tuple[str, ...]) -> bool:
    """Only the fixed HTTPS origin, without userinfo or a non-standard port."""
    target = urlsplit(url)
    return (not re.search(r"[\x00-\x20\x7f\\]", url) and target.scheme == "https"
            and any(target.netloc.lower() in (host, host + ":443") for host in allowed_hosts)
            and not target.fragment)


def _open_public_metadata(request: Request, allowed_hosts: tuple[str, ...], timeout: float, *,
                          youtube_oembed: bool = False):
    # Use the OS/environment proxy policy, but no cookie jar, origin auth or
    # implicit redirects. ProxyHandler mutates requests, so rebuild every hop
    # from public headers only, even if the next hop bypasses the proxy.
    deadline = time.monotonic() + timeout
    opener = OpenerDirector()
    opener.add_handler(ProxyHandler())
    opener.add_handler(HTTPSHandler())
    headers = {k: v for k, v in request.header_items() if k.lower() in ("accept", "user-agent")}
    endpoint = request.full_url
    if youtube_oembed:
        expected = sorted(parse_qsl(urlsplit(endpoint).query))
    for _ in range(3):  # initial request and at most two redirects
        if not _public_endpoint(endpoint, allowed_hosts):
            raise ValueError("Unexpected public metadata target")
        if youtube_oembed:
            target = urlsplit(endpoint)
            if (target.hostname != "www.youtube.com" or target.path != "/oembed"
                    or sorted(parse_qsl(target.query, keep_blank_values=True)) != expected):
                raise ValueError("Unexpected YouTube oEmbed target")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        response = opener.open(Request(endpoint, headers=headers), timeout=remaining)
        if response.status == 200 and response.geturl() == endpoint:
            return response
        with response:
            location = response.headers.get("Location")
            if (response.status not in (301, 302, 303, 307, 308) or not location
                    or re.search(r"[\x00-\x20\x7f\\]", location)):
                raise ValueError("Unexpected public metadata response")
            endpoint = urljoin(endpoint, location)
    raise ValueError("Too many public metadata redirects")


def _public_json(endpoint: str, allowed_hosts: tuple[str, ...], *, timeout: float = 10.0,
                 youtube_oembed: bool = False) -> dict:
    request = Request(endpoint, headers={
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    })
    with _open_public_metadata(request, allowed_hosts, timeout, youtube_oembed=youtube_oembed) as response:
        if not _public_endpoint(response.geturl(), allowed_hosts) or response.status != 200:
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


def _youtube_preview(canonical_url: str) -> dict | None:
    """Best-effort public fields only. A preview never confirms an extractor result."""
    endpoint = "https://www.youtube.com/oembed?url=" + quote(canonical_url, safe="") + "&format=json"
    if not _YOUTUBE_PREVIEWS.acquire(blocking=False):
        return None
    result = None

    def fetch():
        nonlocal result
        try:
            info = _public_json(endpoint, ("www.youtube.com",), timeout=YOUTUBE_OEMBED_TIMEOUT, youtube_oembed=True)
            if info.get("provider_name") != "YouTube" or info.get("type") != "video":
                return
            cover = safe_thumbnail(info.get("thumbnail_url"))
            video_id = canonical_url.rsplit("=", 1)[-1]
            if cover and not re.fullmatch(r"https://i\.ytimg\.com/(?:vi|vi_webp)/" + video_id
                                          + r"/[A-Za-z0-9_-]+\.(?:jpg|webp)", cover):
                cover = None
            item = Resolver._video({"title": info.get("title"), "uploader": info.get("author_name"),
                                    "thumbnail": cover}, canonical_url)
            if item:
                # Reject unpaired surrogates before the API or SQLite must encode them.
                (item["title"] + item["author"]).encode("utf-8")
                item.update(verified=False, metadata_status="partial", metadata_resolved_at=None)
                result = item
        except (OSError, HTTPException, ValueError, TypeError, OverflowError, RecursionError):
            pass
        finally:
            _YOUTUBE_PREVIEWS.release()

    # Socket timeouts alone do not bound DNS or slow, trickling responses.
    worker = threading.Thread(target=fetch, name="youtube-oembed", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        _YOUTUBE_PREVIEWS.release()
        return None
    worker.join(YOUTUBE_OEMBED_TIMEOUT)
    return None if worker.is_alive() else result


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
    origin = _xhs_origin_video_url(consumer.get("originVideoKey"))
    kind = "video" if origin or note.get("type") == "video" else None
    images = note.get("imageList")
    if isinstance(images, list) and not any(note.get(key) for key in (
            "video", "videoUrl", "videoId", "videoInfo", "quotedNote", "quote", "isQuote", "hasMore")):
        # A normal note can contain live photos. Inspect every entry, including
        # the ones after the cover, before calling a note an image-only post.
        for image in images:
            if not isinstance(image, dict) or not isinstance(image.get("video"), dict):
                continue
            nested = image["video"].get("consumer")
            origin = _xhs_origin_video_url(nested.get("originVideoKey")) if isinstance(nested, dict) else None
            if origin:
                kind = "video"
                break
        if (note.get("type") == "normal" and images and note.get("imageCount", len(images)) == len(images)
                and all(isinstance(image, dict) and (image.get("urlDefault") or image.get("url") or image.get("infoList"))
                        and not any(image.get(key) for key in ("video", "videoUrl", "videoInfo", "livePhoto", "stream"))
                        for image in images)):
            kind = "images_only"
        elif note.get("type") == "text" and not images and isinstance(note.get("desc"), str) and note["desc"].strip():
            kind = "text_only"
    return {
        "title": clean_title or (note["desc"].strip()[:500] if isinstance(note.get("desc"), str) else None),
        "author": author,
        "published_at": published_at,
        "thumbnail_url": _xhs_best_cover(note),
        "origin_video_url": origin,
        "media_kind": kind,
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
        note_data = state.get("noteData")
        data = note_data.get("data") if isinstance(note_data, dict) else None
        h5_note = data.get("noteData") if isinstance(data, dict) else None
        identity = (h5_note.get("noteId") or h5_note.get("id")) if isinstance(h5_note, dict) else None
        if isinstance(h5_note, dict) and identity in (None, note_id):
            data = _xhs_extract_note_fields(h5_note)
            if not identity:
                # Older H5 pages can enrich an existing video without providing an ID.
                # Their media type is not evidence for rejecting the submitted URL.
                data["media_kind"] = None
            if any(data.values()):
                return data
    pc_state = _xhs_read_initial_state(url, XHS_DESKTOP_UA)
    if isinstance(pc_state, dict):
        note = pc_state.get("note")
        details = note.get("noteDetailMap") if isinstance(note, dict) else None
        entry = details.get(note_id) if isinstance(details, dict) else None
        pc_note = entry.get("note") if isinstance(entry, dict) else None
        if isinstance(pc_note, dict) and pc_note.get("noteId", note_id) == note_id:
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


def urlopen(request: Request, *, timeout: int):
    return _open_public_metadata(request, ("vimeo.com",), timeout)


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


YTDLP_DOWNLOAD_SOURCES = frozenset({"youtube", "bilibili", "xiaohongshu", "vimeo", "pinterest", "tiktok"})

_UNAVAILABLE = {
    "images_only": "该帖子仅含图片，无法收藏为视频。",
    "text_only": "该帖子仅含文字，无法收藏为视频。",
    "quoted_video": "视频来自引用的原帖，请打开原帖并复制它的链接。",
    "invalid_media_index": "此序号没有可用视频，请从原帖重新复制视频链接。",
    "login_required": "平台要求登录，请先在原平台登录并确认视频可播放。",
    "protected_account": "该账号已设为受保护状态，请在原平台确认访问权限。",
    "restricted": "此内容的访问受到限制，请在原平台确认是否可播放。",
    "deleted": "平台已确认该内容被删除。",
    "unsupported_url": "请检查链接格式，复制完整的公开帖子或视频链接。",
}
_RETRY = {
    "youtube_bot_check": "YouTube 要求进行人机验证，当前网络 IP 可能受到限制。请尝试切换网络后重新解析，或稍后重试。",
    "timed_out": "解析超时，请稍后重试。",
    "network_error": "暂时无法连接平台，请检查网络后重试。",
    "rate_limited": "平台请求过于频繁，请稍后重试。",
    "tool_missing": "未检测到可用的 yt-dlp，请检查下载组件。",
    "response_too_large": "平台返回数据过大，已停止解析。",
    "short_link": "短链接暂时无法核实，请从浏览器复制完整链接。",
    "douyin_missing": "未检测到抖音组件，请检查平台设置。",
    "douyin_disabled": "抖音组件未启用，请使用桌面启动器打开帧迹。",
    "douyin_start_failed": "抖音组件启动失败，请退出帧迹后重新打开。",
    "douyin_stopped": "本机抖音服务已停止，请重新打开帧迹。",
    "cookie_missing": "未找到本机平台登录信息，请检查平台设置。",
    "cookie_invalid": "登录信息已失效或访问受限，请在原平台确认视频可播放。",
    "cookie_unreadable": "无法读取本机登录信息，请检查平台设置。",
    "public_unavailable": "抖音没有返回公开详情，请在原平台确认视频可播放。",
    "no_stream": "暂时未能核实可播放的视频流。",
    "extraction_failed": "暂时无法核实视频，请确认原帖能播放后重试。",
}


def is_youtube_bot_check(reason: str) -> bool:
    reason = re.sub(r"https?://\S+", "", reason.strip().lower())
    if reason.startswith(("warning:", "[info]", "[download]")):
        return False
    return bool(re.search(r"\bsign in to confirm you(?:['’]re| are) not a bot\b", reason))


def _extract_error(stderr: str, source: str) -> ToolError:
    """Classify only explicit errors. A 404 or 'no video found' proves no content type."""
    lines = stderr[-STDERR_TAIL_CHARS:].lower().splitlines()
    fatal = next((line for line in reversed(lines) if line.startswith("error:")), "")
    reason = re.sub(r"https?://\S+", "", fatal or (lines[-1] if lines else ""))
    code = "extraction_failed"
    if source == "x" and re.search(r"\b(?:video #\d+ is unavailable|media #\d+ is not a video)\b", reason):
        code = "invalid_media_index"
    elif re.search(r"\b(?:tweet|post|video|content) (?:has been|was|is) deleted(?: by [^.!]+)?(?:[.!]|$)", reason):
        code = "deleted"
    elif re.search(r"\b(?:protected account|tweets are protected|account is protected|protected tweets?)\b", reason):
        code = "protected_account"
    elif source == "youtube" and is_youtube_bot_check(reason):
        code = "youtube_bot_check"
    elif re.search(r"\b(?:login required|(?:log|sign) in to (?:watch|view|confirm|access)|"
                   r"only works when logged-in|authentication is required|requires (?:login|authentication)|"
                   r"you must (?:log|sign) in)\b", reason):
        code = "login_required"
    elif re.search(r"\b(?:private video|(?:video|post|account) is private|not available in your (?:country|region)|"
                   r"geo[- ]restricted|access (?:is )?restricted|age[- ]restricted)\b", reason):
        code = "restricted"
    elif re.search(r"\b(?:timed out|timeout)\b", reason):
        code = "timed_out"
    elif "http error 429" in reason or "too many requests" in reason:
        code = "rate_limited"
    elif re.search(r"network is unreachable|connection (?:refused|reset)|name resolution|getaddrinfo failed", reason):
        code = "network_error"
    return ToolError(_UNAVAILABLE.get(code) or _RETRY[code], code)


def discovery_success(source: str, metadata: dict, download_sources: set[str]) -> dict:
    message = "已获取视频信息；平台未提供部分字段。" if metadata.get("missing_fields") else "已获取视频信息。"
    if source == "vimeo":
        message += " 仅核实元数据，不代表可下载。"
    can_download = source in download_sources
    if not can_download:
        message += " 本机下载组件暂不可用，可先收藏。"
    return {"status": "resolved", "message": message, "can_download": can_download}


def discovery_failure(video: dict, error: ToolError, download_sources: set[str]) -> dict:
    code = error.code
    url, source = video["url"], video["source"]
    if code == "unsupported_url" and urlsplit(url).hostname in ("b23.tv", "xhslink.com", "www.xhslink.com"):
        code = "short_link"
    blocked = code in _UNAVAILABLE and not (code == "login_required" and source in ("bilibili", "vimeo"))
    message = _UNAVAILABLE.get(code) or _RETRY.get(code, _RETRY["extraction_failed"])
    if code == "youtube_bot_check":
        video = error.preview or dict(video, metadata_status="unverified")
    can_download = (not blocked and code != "youtube_bot_check" and source in download_sources
                    and not (source == "xiaohongshu" and code == "short_link")
                    and code not in ("douyin_missing", "douyin_disabled", "douyin_start_failed", "douyin_stopped"))
    if not blocked:
        if source == "xiaohongshu" and code == "short_link":
            message = "可先收藏短链接。解析或下载请打开笔记，复制浏览器地址栏中的完整链接。"
        elif can_download:
            message += " 可先收藏链接，也可单独尝试下载。"
        else:
            message += " 可先收藏链接。"
    return {"status": "unavailable" if blocked else "unverified", "items": [] if blocked else [video],
            "can_download": can_download,
            "external_url": url, "error_code": code, "message": message}


def _has_video(info: dict, *, require_stream: bool = False) -> bool:
    """Evidence from a social extractor, never a title or preview image alone."""
    def non_video(fmt):
        return (fmt.get("media_type") in ("image", "photo", "text", "audio")
                or fmt.get("vcodec") in ("none", "images")
                or fmt.get("ext") in ("jpg", "jpeg", "png", "webp", "avif", "m4a", "mp3", "aac", "opus", "wav"))

    if non_video(info):
        return False
    duration = info.get("duration")
    if not require_stream and (info.get("media_type") == "video"
                               or type(duration) in (float, int) and 0 < duration <= 31536000):
        return True
    formats = info.get("formats")
    formats = formats if isinstance(formats, list) else []
    # For TikTok, a slideshow's duration and cover can belong to its soundtrack.
    # Prefer the actual formats to summary fields when the extractor supplies them.
    candidates = formats if require_stream and formats else [info, *formats]
    for fmt in candidates:
        if not isinstance(fmt, dict) or non_video(fmt):
            continue
        codec = fmt.get("vcodec")
        if fmt.get("media_type") == "video" or (isinstance(codec, str) and codec and codec != "unknown"):
            return True
        if (fmt.get("ext") in ("mp4", "webm", "mov", "mkv", "m4v")
                and (not require_stream or fmt.get("acodec") in (None, "none") or fmt.get("height"))):
            return True
    return False


def _tiktok_matches(info: dict, url: str) -> bool:
    """Reject conflicting identities on either the post or the selected entry."""
    if info.get("id") is not None and str(info["id"]) != url.rsplit("/", 1)[-1]:
        return False
    try:
        return all(parse_metadata_url(info[key])["url"] == url
                   for key in ("webpage_url", "original_url") if info.get(key))
    except SourceError:
        return False


def _social_video(info: dict, *, tiktok_url: str | None = None) -> dict:
    if not isinstance(info, dict) or (tiktok_url and not _tiktok_matches(info, tiktok_url)):
        raise ToolError(_RETRY["extraction_failed"])
    entries = info.get("entries", [info])
    for entry in entries if isinstance(entries, list) else []:
        if (isinstance(entry, dict) and entry.get("_type", "video") == "video"
                and _has_video(entry, require_stream=bool(tiktok_url))
                and (not tiktok_url or entry is info or _tiktok_matches(entry, tiktok_url))):
            return {**entry, "title": entry.get("title") or info.get("title")}
    raise ToolError(_RETRY["extraction_failed"])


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
        return self._cached(url, verified=True)

    def youtube_preview(self, url: str) -> dict | None:
        item = self._cached(url, verified=False)
        return item if item and item["source"] == "youtube" else None

    def _cached(self, url: str, *, verified: bool) -> dict | None:
        """Server-produced, short-lived metadata; previews can never confirm a save."""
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
            return copy.deepcopy(entry[1]) if entry[1]["verified"] is verified else None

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
        if data.get("kind") == "image_album" or (data.get("kind") != "video" and not _has_video(data)):
            raise ToolError(_RETRY["extraction_failed"])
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
        info = None
        try:
            info = self._extract(video["url"])
            if video["source"] == "x":
                info = _x_extracted(info, video["url"])
            elif video["source"] == "tiktok":
                info = _social_video(info, tiktok_url=video["url"])
            if video["source"] in ("xiaohongshu", "x", "pinterest", "reddit", "instagram"):
                expected_id = _post_identity(video["source"], video["url"])
                candidate = info.get("webpage_url") or info.get("original_url") or video["url"] if isinstance(info, dict) else None
                if (not isinstance(info, dict) or not expected_id
                        or not isinstance(candidate, str) or _post_identity(video["source"], candidate) != expected_id):
                    raise ToolError("未取得此视频的有效元数据，或提取器返回了不同/不受支持的视频链接。")
                if video["source"] != "x":
                    info = _social_video(info)
                    selected_url = info.get("webpage_url") or info.get("original_url") or video["url"]
                    if not isinstance(selected_url, str) or _post_identity(video["source"], selected_url) != expected_id:
                        raise ToolError(_RETRY["extraction_failed"])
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
                    public = self._pinterest_public(video["url"], timeout=4.0, enrich=True)
                    if public.get("author"):
                        resolved["author"] = public["author"]
                        if "author" in resolved["missing_fields"]:
                            resolved["missing_fields"].remove("author")
                        resolved["metadata_status"] = "partial" if resolved["missing_fields"] else "complete"
                except ToolError:
                    pass
        except ToolError as primary_error:
            if video["source"] == "youtube" and primary_error.code == "youtube_bot_check":
                with self._cache_lock:
                    self._cache.pop(video["url"], None)
                primary_error.preview = _youtube_preview(video["url"])
                if primary_error.preview:
                    self._remember(primary_error.preview)
                raise
            if primary_error.code in _UNAVAILABLE or primary_error.code in ("timed_out", "rate_limited"):
                raise
            if video["source"] == "vimeo":
                # Use the same validated canonical identity for every metadata operation.
                # This retrieves metadata only; it does not establish download access.
                resolved = self._vimeo_public(video["url"])
            elif video["source"] == "xiaohongshu":
                note_id = _xhs_note_id(video["url"])
                if not note_id or primary_error.code != "extraction_failed":
                    raise
                if info is not None:
                    candidate = info.get("webpage_url") or info.get("original_url") or video["url"]
                    if not isinstance(candidate, str) or _xhs_note_id(candidate) != note_id:
                        raise
                data = _xhs_page_data(video["url"], note_id)
                kind = data.get("media_kind")
                if kind in ("images_only", "text_only"):
                    raise ToolError(_UNAVAILABLE[kind], kind) from None
                if kind != "video":
                    raise
                resolved = self._video({"title": data.get("title"), "uploader": data.get("author"),
                                        "thumbnail": data.get("thumbnail_url"),
                                        "upload_date": (data.get("published_at") or "").replace("-", "")}, video["url"])
                if not resolved:
                    raise
            elif video["source"] in ("x", "pinterest", "reddit"):
                fallback_fn = {"x": self._x_public, "pinterest": self._pinterest_public, "reddit": self._reddit_public}[video["source"]]
                try:
                    resolved = fallback_fn(video["url"])
                except ToolError as fallback_error:
                    if fallback_error.code in _UNAVAILABLE:
                        raise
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
                if not _public_endpoint(response.geturl(), ("vimeo.com",)) or response.status != 200:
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
        tweet_id, index = x_post_parts(canonical_url)
        if not tweet_id:
            raise ToolError("X 公开元数据暂不可用。", "public_metadata_unavailable")
        endpoint = f"https://cdn.syndication.twimg.com/tweet-result?id={tweet_id}&token={_x_syndication_token(tweet_id)}"
        try:
            info = _public_json(endpoint, ("cdn.syndication.twimg.com",))
            if str(info.get("id_str") or "") != tweet_id:
                raise ValueError("Mismatched X tweet identity")
            text = info.get("text")
            title = " ".join(text.replace("\x00", "").split()) if isinstance(text, str) else ""
            quote = info.get("quoted_tweet") or info.get("quoted_status")
            quoted = quote.get("mediaDetails") if isinstance(quote, dict) else None
            entities = info.get("entities") if isinstance(info.get("entities"), dict) else {}
            extra = (info.get("is_quote_status") or info.get("truncated") or entities.get("urls")
                     or any(info.get(key) is not None for key in ("quoted_tweet", "quoted_status", "card",
                                                                "video", "retweeted_status", "extended_entities")))
            media = _x_media(info.get("mediaDetails"), index, quoted=quoted, extra=extra,
                             text=bool(title and isinstance(info.get("entities"), dict)
                                       and not entities.get("media") and not info.get("photos")))
            if not media:
                raise ValueError("No confirmed X video")
            user = info.get("user") if isinstance(info.get("user"), dict) else {}
            author = user.get("name") or user.get("screen_name")
            if not title and isinstance(author, str) and author.strip():
                title = f"{author.strip()} - X {tweet_id}"
            if not title:
                raise ValueError("Missing X title")
            thumbnail = safe_thumbnail(media.get("media_url_https"))
            if thumbnail and not ((urlsplit(thumbnail).hostname or "").endswith(".twimg.com") or urlsplit(thumbnail).hostname == "twimg.com"):
                thumbnail = None
            duration_ms = media["video_info"].get("duration_millis") if isinstance(media.get("video_info"), dict) else None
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
    def _pinterest_public(canonical_url: str, *, timeout: float = 10.0, enrich: bool = False) -> dict:
        endpoint = "https://www.pinterest.com/oembed.json?url=" + quote(canonical_url + "/", safe="")
        try:
            info = _public_json(endpoint, ("www.pinterest.com",), timeout=timeout)
            if info.get("provider_name") != "Pinterest":
                raise ValueError("Unexpected Pinterest provider")
            if not enrich and info.get("type") != "video":
                raise ValueError("Pinterest oEmbed did not identify a video")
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
            if info.get("type") != "video":
                raise ValueError("Reddit oEmbed did not identify a video")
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
        single = parse_metadata_url(target)
        projected = single["source"] in ("youtube", "bilibili")
        output = ["--print", METADATA_TEMPLATE] if projected else ["--dump-single-json"]
        if single["source"] == "x":
            output.extend(("--dump-pages", "--no-quiet"))
        extractor = {
            "tiktok": "TikTok",
            "xiaohongshu": "XiaoHongShu",
            "x": "twitter",
            "pinterest": "Pinterest",
            "reddit": "Reddit",
            "instagram": "Instagram",
        }.get(single["source"])
        if extractor:
            output = ["--use-extractors", extractor, *output]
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
            error = _extract_error(result.stderr, single["source"])
            if (single["source"] == "x" and error.code == "extraction_failed"
                    and result.stdout and len(result.stdout) <= METADATA_MAX_BYTES):
                _x_post_evidence(result.stdout, target)
            raise error
        if len(result.stdout.encode("utf-8")) > METADATA_MAX_BYTES:
            raise ToolError(_RETRY["response_too_large"], "response_too_large")
        if single["source"] == "x":
            result.stdout = result.stdout.rstrip().rsplit("\n", 1)[-1]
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

    def _normalize_entries(self, entries: list, source: str) -> list[dict]:
        """Normalize previously extracted candidates independently of link discovery."""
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
        return items

    def discover(self, query: str, source: str, *, download_sources: set[str] | None = None) -> dict:
        # Standalone metadata callers do not have a DownloadManager or Cobalt service.
        if download_sources is None:
            download_sources = set(YTDLP_DOWNLOAD_SOURCES) if self.executable else set()
            if self.douyin_api is not None:
                download_sources.add("douyin")
        if not isinstance(query, str) or not query.strip() or len(query) > 4096:
            raise SourceError("请粘贴视频链接或含链接的分享文案。")
        query = query.strip()
        query = extract_share_url(query) or query
        if not query.lower().startswith(("http://", "https://")):
            raise SourceError("请粘贴视频链接或含链接的分享文案。")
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
            return {**discovery_success(video["source"], resolved, download_sources),
                    "items": [resolved], "external_url": video["url"]}
        except ToolError as exc:
            return discovery_failure(video, exc, download_sources)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--bili-detail":
        sys.exit(2)
    try:
        print(json.dumps(_bili_public(sys.argv[2]), ensure_ascii=False))
    except (SourceError, HTTPError, URLError, TimeoutError, OSError, HTTPException,
            ValueError, TypeError, OverflowError, RecursionError):
        sys.exit(1)
