"""Local 127.0.0.1 bridge for the bundled guest runtime or legacy optional venv.

Reuses unmodified Evil0ctal/Douyin_TikTok_Download_API (dtk) native
signing, URL expansion, TLS transport, response parsing, and media CDN domain
allowlists. Never logs or returns cookie secrets or signed query strings.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx
from dtk import __version__ as DTK_VERSION
from dtk.core.errors import DtkError, RateLimited, UpstreamRiskControl
from dtk.core.types import BrowserFamily, Platform
from dtk.media.domains import allowed_mirrors, is_media_url
from dtk.platforms.douyin.adapter import DouyinAdapter
from dtk.platforms.douyin.endpoints import CONTENT_DETAIL
from dtk.signing.base import RequestSpec as SignRequestSpec, SigningSession, StaticFingerprint
from dtk.signing.native.signer import NativeSigner
from dtk.signing.native.websign import pick_uifid
from dtk.transport.base import Fingerprint, RequestSpec as TransportRequestSpec, TransportIdentity
from dtk.transport.emulation import known_majors
from dtk.transport.wreq_transport import WreqTransport
from dtk.urls.expand import expand as expand_short_url

SERVICE_NAME = "frametrace-douyin-api"
DOUYIN_REFERER = "https://www.douyin.com/"
SHARE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
MAX_SHARE_BYTES = 4 << 20
MAX_BODY_BYTES = 16 * 1024
MAX_REDIRECTS = 4
CHUNK_SIZE = 256 * 1024
MAX_MEDIA_BYTES = 8 << 30
AWEME_ID_RE = re.compile(r"[1-9][0-9]{14,21}")
SHORT_CODE_RE = re.compile(r"/[A-Za-z0-9_-]{4,32}/?")
VIDEO_PATH_RE = re.compile(r"/video/([1-9][0-9]{14,21})/?")


class BridgeError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _rate_limited() -> BridgeError:
    return BridgeError(429, "rate_limited", "抖音请求过于频繁，请稍后重试。")


def _check_rate_limit(status: int | str | None) -> None:
    if status in (429, "429"):
        raise _rate_limited()


def parse_cookie_text(raw: str) -> dict[str, str]:
    """Parse raw Cookie header, EditThisCookie JSON, JSON dict, or Netscape cookies.txt."""
    text = raw.strip()
    if not text:
        return {}
    if text[0] in "[{":
        try:
            obj = json.loads(text)
            if isinstance(obj, list):
                return {
                    str(item["name"]).strip(): str(item["value"]).strip()
                    for item in obj
                    if isinstance(item, dict) and item.get("name") and item.get("value") is not None
                }
            if isinstance(obj, dict):
                return {
                    str(k).strip(): str(v).strip()
                    for k, v in obj.items()
                    if str(k).strip() and v is not None
                }
        except ValueError:
            pass
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if lines and all("\t" in line and len(line.split("\t")) >= 7 for line in lines):
        out: dict[str, str] = {}
        for line in lines:
            parts = line.split("\t")
            name = parts[5].strip()
            if name:
                out[name] = parts[6].strip()
        return out
    if text.lower().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    out = {}
    for part in text.replace("\r", ";").replace("\n", ";").split(";"):
        piece = part.strip()
        if "=" not in piece:
            continue
        key, val = piece.split("=", 1)
        key = key.strip()
        if key:
            out[key] = val.strip()
    return out


def validate_douyin_input(url: Any) -> tuple[str, str | None]:
    """Return (kind, value): ('aweme_id', id) or ('short_url', clean_url)."""
    if not isinstance(url, str):
        raise BridgeError(400, "invalid_url", "抖音链接必须是文本。")
    value = url.strip()
    if not value or len(value) > 2048 or re.search(r"[\x00-\x20\x7f\\]", value):
        raise BridgeError(400, "invalid_url", "抖音链接格式无效。")
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()
    if parts.scheme.lower() not in ("http", "https") or parts.port not in (None, 80, 443):
        raise BridgeError(400, "invalid_url", "仅支持公开抖音链接。")
    if parts.username is not None or parts.password is not None:
        raise BridgeError(400, "invalid_url", "链接不得包含认证信息。")
    if host in ("douyin.com", "www.douyin.com"):
        match = VIDEO_PATH_RE.fullmatch(parts.path)
        if match:
            return "aweme_id", match[1]
        modal_ids = [v for k, v in parse_qsl(parts.query, keep_blank_values=True) if k == "modal_id"]
        if len(modal_ids) == 1 and AWEME_ID_RE.fullmatch(modal_ids[0]):
            return "aweme_id", modal_ids[0]
        raise BridgeError(422, "unsupported_url", "仅支持抖音单视频链接或含 modal_id 的作品链接。")
    if host == "v.douyin.com" and SHORT_CODE_RE.fullmatch(parts.path) and not parts.query and not parts.fragment:
        return "short_url", f"https://v.douyin.com{parts.path}"
    raise BridgeError(422, "unsupported_url", "仅支持抖音单视频链接或 v.douyin.com 分享短链。")


def _extract_aweme_id_from_canonical(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in ("douyin.com", "www.douyin.com"):
        return None
    # DTK normalizes shared slides and notes to /note/<id>. This is only a
    # route hint. Use the same detail lookup to inspect every slide.
    match = re.fullmatch(r"/(?:video|note)/([1-9][0-9]{14,21})/?", parts.path)
    return match[1] if match else None


class CookieLoader:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._sig: tuple[int, int] | None = None
        self._cookies: dict[str, str] = {}

    def load(self) -> dict[str, str]:
        with self._lock:
            try:
                st = self.path.stat()
            except FileNotFoundError:
                self._sig = None
                self._cookies = {}
                return {}
            except OSError as exc:
                raise BridgeError(503, "cookie_unreadable", "无法访问 data/douyin_cookie.txt，请检查读取权限。") from exc
            sig = (st.st_mtime_ns, st.st_size)
            if sig != self._sig:
                if st.st_size > 256 * 1024:
                    raise BridgeError(503, "cookie_unreadable", "data/douyin_cookie.txt 过大，请仅保存所需字段。")
                try:
                    raw = self.path.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeError) as exc:
                    raise BridgeError(503, "cookie_unreadable", "请检查 data/douyin_cookie.txt 的读取权限与 UTF-8 编码。") from exc
                self._cookies = parse_cookie_text(raw)
                self._sig = sig
            return dict(self._cookies)

    def status(self) -> tuple[bool, bool, bool]:
        try:
            jar = self.load()
        except BridgeError:
            return False, False, True
        return bool(jar), bool(jar and pick_uifid(jar) is not None), False


def _share_item(html: str, aweme_id: str) -> dict[str, Any]:
    # Read the embedded JSON only. Never execute page scripts or select recommended works.
    match = re.search(r"window\._ROUTER_DATA\s*=\s*", html)
    if match:
        data, _ = json.JSONDecoder().raw_decode(html, match.end())
        for page in data["loaderData"].values():
            if not isinstance(page, dict):
                continue
            info = page.get("videoInfoRes")
            if not isinstance(info, dict):
                continue
            _check_rate_limit(info.get("status_code"))
            if info.get("status_code") != 0:
                continue
            for item in info.get("item_list") or []:
                if isinstance(item, dict) and str(item.get("aweme_id")) == aweme_id:
                    # Optional on mobile, required containers in the desktop schema.
                    item.setdefault("status", {})
                    item.setdefault("statistics", {})
                    return item
    raise ValueError("missing public video")


def _empty_video(value: Any) -> bool:
    """Distinguish empty video placeholders from possible media on a slide."""
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    return all(not field or (key in ("play_addr", "download_addr")
                             and isinstance(field, dict) and not any(field.values()))
               for key, field in value.items())


def _still_slide(image: Any) -> bool:
    if not isinstance(image, dict) or image.get("clip_type") not in (None, 2):
        return False
    urls = image.get("url_list")
    return (isinstance(urls, list) and any(isinstance(url, str) and url.strip() for url in urls)
            and _empty_video(image.get("video"))
            and not any(image.get(key) for key in ("live_photo", "live_photo_type", "video_id")))


def _play_url(url: str) -> str | None:
    # The mobile share endpoint includes an outro. Use the matching original playback
    # endpoint only on the official host, retaining the video's query unchanged.
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.scheme == "https" and parts.netloc == "aweme.snssdk.com"
            and parts.path in ("/aweme/v1/playwm/", "/aweme/v1/play/")
            and parts.query and not parts.fragment):
        return parts._replace(path="/aweme/v1/play/").geturl()
    return None


def _ranked_mirrors(media, *, public_share: bool) -> list[str]:
    # Rank DTK streams before flattening mirrors so a shared URL keeps its best rank.
    streams = [s for s in (media.video, *media.streams) if s is not None]
    streams.sort(key=lambda s: (
        not s.watermark, (s.width or 0) * (s.height or 0), s.bitrate or 0, s.size_bytes or 0,
    ), reverse=True)
    mirrors = {}
    for stream in streams:
        urls = [stream.url, *stream.urls]
        keep, _ = allowed_mirrors(urls, Platform.DOUYIN)
        for url in keep:
            mirrors[url] = None
        if public_share:
            for url in urls:
                if url and (play := _play_url(url)):
                    mirrors[play] = None
    return list(mirrors)


class DouyinEngine:
    def __init__(self, cookie_file: Path):
        self.cookies = CookieLoader(cookie_file)
        majors = known_majors(BrowserFamily.CHROME)
        self.major = max((m for m in majors if m <= 146), default=136)
        self.user_agent = (
            f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{self.major}.0.0.0 Safari/537.36"
        )
        self.fingerprint = Fingerprint(
            browser_family=BrowserFamily.CHROME,
            browser_major=self.major,
            user_agent=self.user_agent,
        )
        self.adapter = DouyinAdapter()
        self.signer = NativeSigner(Platform.DOUYIN)
        self.static_fp = StaticFingerprint(user_agent=self.user_agent)
        self.loop = asyncio.new_event_loop()
        self.transport: WreqTransport | None = None
        self._thread = threading.Thread(target=self._run_loop, name="douyin-async", daemon=True)
        self._ready = threading.Event()
        self._thread.start()
        self._ready.wait(timeout=10)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.transport = WreqTransport()
        self._ready.set()
        self.loop.run_forever()

    def close(self) -> None:
        if self.transport is not None and self.loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self.transport.close(), self.loop)
            try:
                fut.result(timeout=5)
            except Exception:
                pass
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)
        if not self._thread.is_alive():
            self.loop.close()

    def _run(self, coro: Any, timeout: float = 25.0) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return fut.result(timeout=timeout)
        except TimeoutError as exc:
            fut.cancel()
            raise BridgeError(504, "timed_out", "抖音接口请求超时。") from exc

    async def _expand_async(self, short_url: str) -> str:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False, trust_env=False) as client:
            async def fetcher(target: str) -> str | None:
                resp = await client.get(target, headers={"User-Agent": self.user_agent})
                _check_rate_limit(resp.status_code)
                return resp.headers.get("location") if 300 <= resp.status_code < 400 else None

            try:
                expanded = await expand_short_url(short_url, fetcher)
            except DtkError as exc:
                raise BridgeError(422, "unsupported_url", "抖音短链无法安全展开为受支持的单视频链接。") from exc
            except httpx.HTTPError as exc:
                raise BridgeError(502, "network_error", "抖音短链展开失败，请检查网络后重试。") from exc
        aweme_id = _extract_aweme_id_from_canonical(expanded)
        if not aweme_id:
            raise BridgeError(422, "unsupported_url", "此抖音短链未指向单个公开作品。")
        return f"https://www.douyin.com/video/{aweme_id}"

    def expand(self, url: str) -> str:
        kind, value = validate_douyin_input(url)
        if kind == "aweme_id":
            return f"https://www.douyin.com/video/{value}"
        return self._run(self._expand_async(value), timeout=15.0)

    async def _fetch_detail_async(self, aweme_id: str, jar: dict[str, str]) -> dict[str, Any]:
        assert self.transport is not None
        req = self.adapter.build_request(CONTENT_DETAIL, aweme_id=aweme_id)
        signed = await self.signer.sign(
            SignRequestSpec.of(req),
            self.static_fp,
            session=SigningSession(cookies=jar),
        )
        full_url = f"{req['url']}?{signed.query}" if signed.query else req["url"]
        headers = dict(req.get("headers") or {})
        headers.update(signed.headers)
        headers["User-Agent"] = self.user_agent
        identity = TransportIdentity(
            id="frametrace-local" if jar else "frametrace-public",
            platform=Platform.DOUYIN,
            fingerprint=self.fingerprint,
            cookies=jar,
        )
        try:
            resp = await self.transport.request(
                identity,
                TransportRequestSpec(url=full_url, method=req.get("method", "GET"), headers=headers),
                timeout=20.0,
            )
        except RateLimited as exc:
            raise _rate_limited() from exc
        except DtkError as exc:
            raise BridgeError(502, "network_error", "抖音接口网络请求失败，请检查网络后重试。") from exc

        _check_rate_limit(resp.status)
        if resp.status in (401, 403):
            raise BridgeError(
                503,
                "cookie_invalid",
                f"抖音拒绝了请求（{resp.status}），授权可能已失效或访问受限。请先在本机浏览器确认作品可访问。",
            )
        if resp.status in (200, 204) and not resp.body:
            raise BridgeError(502, "public_unavailable", "抖音没有返回公开详情，请先确认原作品能播放。")
        if resp.status != 200 or not resp.body:
            raise BridgeError(502, "extraction_failed", f"抖音详情接口返回异常（HTTP {resp.status}）。")
        try:
            payload = json.loads(resp.body)
        except (ValueError, RecursionError) as exc:
            raise BridgeError(502, "extraction_failed", "抖音详情接口未返回有效 JSON。") from exc
        if not isinstance(payload, dict):
            raise BridgeError(502, "extraction_failed", "抖音详情响应格式不受支持。")
        _check_rate_limit(payload.get("status_code"))
        try:
            content = self.adapter.parse_content(
                payload,
                fetched_at=datetime.datetime.now(datetime.timezone.utc),
            )
        except RateLimited as exc:
            raise _rate_limited() from exc
        except UpstreamRiskControl as exc:
            raise BridgeError(
                503,
                "cookie_invalid",
                "抖音未返回可用详情。授权可能已失效或作品访问受限，请先在本机网页确认。",
            ) from exc
        except (DtkError, ValueError, KeyError, AttributeError, TypeError) as exc:
            raise BridgeError(502, "extraction_failed", "抖音作品解析失败（作品可能已删除、仅自己可见或结构变更）。") from exc

        return self._detail(aweme_id, content)

    def _detail(self, aweme_id, content, *, public_share=False):
        canonical_url = f"https://www.douyin.com/video/{aweme_id}"
        if content.content_id and content.content_id != aweme_id:
            raise BridgeError(502, "extraction_failed", "抖音返回的作品编号与请求不匹配。")
        if content.is_deleted:
            raise BridgeError(422, "deleted", "平台已确认该作品被删除。")
        if content.is_private:
            raise BridgeError(422, "restricted", "此抖音作品限制访问，请在原平台确认播放权限。")
        if content.kind.value == "image_album":
            # DTK also calls mixed posts albums. Require an entirely still gallery.
            raw = content.raw or {}
            images = raw.get("images")
            if (isinstance(images, list) and images and _empty_video(raw.get("video"))
                    and not content.media.video and not content.media.streams
                    and all(_still_slide(image) for image in images)):
                raise BridgeError(422, "images_only", "该帖子仅含图片，无法收藏为视频。")

        covers = []
        for img in content.media.covers:
            for candidate in [img.url, *img.urls]:
                if candidate and candidate.startswith("https://") and is_media_url(candidate, Platform.DOUYIN):
                    if candidate not in covers:
                        covers.append(candidate)

        duration = round(content.duration_ms / 1000.0, 3) if content.duration_ms and content.duration_ms > 0 else None
        published_at = content.created_at.astimezone(datetime.timezone.utc).date().isoformat() if content.created_at else None
        title = (content.title or content.description or "").strip()
        if not title:
            title = f"抖音视频 {aweme_id}"
        return {
            "ok": True,
            "aweme_id": aweme_id,
            "canonical_url": canonical_url,
            "kind": content.kind.value,
            "title": title[:500],
            "description": (content.description or "")[:1000] or None,
            "author": (content.author.nickname if content.author else "")[:300],
            "duration": duration,
            "published_at": published_at,
            "thumbnail_url": covers[0] if covers else None,
            "thumbnails": covers[:4],
            "stream_urls": _ranked_mirrors(content.media, public_share=public_share),
        }

    async def _share_detail(self, aweme_id: str) -> dict[str, Any] | None:
        url = f"https://www.iesdouyin.com/share/video/{aweme_id}/"
        try:
            async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
                async with client.stream("GET", url, headers={"User-Agent": SHARE_UA}) as response:
                    _check_rate_limit(response.status_code)
                    if response.status_code != 200:
                        return None
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_SHARE_BYTES:
                            return None
                        body.extend(chunk)
            item = _share_item(body.decode("utf-8"), aweme_id)
            content = self.adapter.parse_content(
                {"aweme_detail": item}, fetched_at=datetime.datetime.now(datetime.timezone.utc),
            )
            detail = self._detail(aweme_id, content, public_share=True)
            if detail["kind"] == "video" and detail["stream_urls"]:
                return detail
        except RateLimited as exc:
            raise _rate_limited() from exc
        except (httpx.HTTPError, DtkError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
            # Missing or changed mobile data can still be served by the native detail API.
            pass
        return None

    async def _public_first(self, aweme_id: str) -> dict[str, Any]:
        # When the user has configured a valid local cookie (with UIFID/UIFID_TEMP),
        # query the desktop detail API first to get full-bitrate 4K/1080p streams,
        # falling back to the public mobile share page if the cookie is expired or refused.
        # Without a local cookie, use the zero-config public share page directly.
        cookie_err: BridgeError | None = None
        jar: dict[str, str] = {}
        try:
            jar = self.cookies.load()
        except BridgeError as exc:
            cookie_err = exc

        if pick_uifid(jar):
            try:
                desktop = await self._fetch_detail_async(aweme_id, jar)
                if desktop.get("kind") == "video" and desktop.get("stream_urls"):
                    return dict(desktop, _try_share=True)
            except BridgeError as exc:
                if exc.code not in ("cookie_invalid", "public_unavailable", "extraction_failed", "no_stream"):
                    raise
                detail = await self._share_detail(aweme_id)
                if detail:
                    return detail
                raise
            return await self._share_detail(aweme_id) or desktop

        detail = await self._share_detail(aweme_id)
        if detail:
            return detail
        if cookie_err is not None:
            raise cookie_err
        try:
            return await self._fetch_detail_async(aweme_id, {})
        except BridgeError as exc:
            if exc.code == "cookie_invalid":
                raise BridgeError(503, "public_unavailable", "公开访问受限，请稍后重试或先收藏。") from None
            raise

    def resolve(self, url: str, *, include_streams: bool = False) -> dict[str, Any]:
        canonical = self.expand(url)
        aweme_id = _extract_aweme_id_from_canonical(canonical)
        if not aweme_id:
            raise BridgeError(422, "unsupported_url", "无法识别有效的抖音视频编号。")
        detail = self._run(self._public_first(aweme_id), timeout=58.0)
        if not include_streams:
            detail = {k: v for k, v in detail.items() if k not in ("stream_urls", "_try_share")}
        return detail

    def download_candidates(self, url: str) -> Iterator[tuple[dict, str]]:
        detail = self.resolve(url, include_streams=True)
        if detail.get("kind") != "video":
            raise BridgeError(422, "unsupported_content", "此抖音作品不是单个视频（暂不支持图文下载）。")
        if not detail.get("stream_urls"):
            raise BridgeError(502, "no_stream", "未找到可下载的抖音视频流。")
        for mirror in detail["stream_urls"]:
            yield detail, mirror
        if detail.get("_try_share"):
            public = self._run(self._share_detail(detail["aweme_id"]))
            if public:
                for mirror in public["stream_urls"]:
                    yield public, mirror


class Download:
    """One finite candidate iterator, including across interrupted loopback responses."""

    def __init__(self, engine: DouyinEngine, url: str):
        self.url = url
        self.candidates = engine.download_candidates(url)
        self.visited: set[str] = set()


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port: int, token: str, engine: DouyinEngine):
        self.token = token
        self.engine = engine
        self._retries: dict[str, tuple[float, Download]] = {}
        self._retry_lock = threading.Lock()
        super().__init__(("127.0.0.1", port), BridgeHandler)

    def save_retry(self, key: str, download: Download) -> None:
        # Store only failed transfers. Signed URLs never leave the bridge.
        with self._retry_lock:
            now = time.monotonic()
            while self._retries:
                oldest = next(iter(self._retries))
                if len(self._retries) < 32 and self._retries[oldest][0] > now:
                    break
                del self._retries[oldest]
            self._retries[key] = now + 30, download

    def take_retry(self, key: str, url: str) -> Download:
        with self._retry_lock:
            entry = self._retries.pop(key, None)
        if not entry or entry[0] <= time.monotonic() or entry[1].url != url:
            raise BridgeError(502, "download_failed", "抖音视频传输中断，重试已失效。")
        return entry[1]


class BridgeHandler(BaseHTTPRequestHandler):
    server: BridgeServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _check_auth(self) -> bool:
        got = self.headers.get("X-FrameTrace-Token", "")
        if not got or not hmac.compare_digest(got, self.server.token):
            self._send_json(403, {"ok": False, "code": "forbidden", "message": "Forbidden"})
            return False
        return True

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or not raw_len.isdigit():
            raise BridgeError(400, "invalid_body", "Missing Content-Length")
        length = int(raw_len)
        if not 0 < length <= MAX_BODY_BYTES:
            raise BridgeError(413, "body_too_large", "Payload too large")
        body = self.rfile.read(length)
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise BridgeError(400, "invalid_json", "Invalid JSON") from exc
        if not isinstance(data, dict):
            raise BridgeError(400, "invalid_json", "JSON object required")
        return data

    def do_GET(self) -> None:
        if not self._check_auth():
            return
        if self.path == "/health":
            configured, has_uifid, unreadable = self.server.engine.cookies.status()
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": SERVICE_NAME,
                    "dtk_version": DTK_VERSION,
                    "guest": True,
                    "cookie_configured": configured,
                    "has_uifid": has_uifid,
                    "cookie_unreadable": unreadable,
                },
            )
            return
        self._send_json(404, {"ok": False, "code": "not_found", "message": "Not found"})

    def do_POST(self) -> None:
        if not self._check_auth():
            return
        self._download_started = False
        try:
            body = self._read_json()
            if self.path == "/expand":
                canonical = self.server.engine.expand(body.get("url"))
                self._send_json(200, {"ok": True, "canonical_url": canonical})
                return
            if self.path == "/resolve":
                detail = self.server.engine.resolve(body.get("url"), include_streams=False)
                self._send_json(200, detail)
                return
            if self.path == "/download":
                self._stream_download(body.get("url"), body.get("retry"))
                return
            self._send_json(404, {"ok": False, "code": "not_found", "message": "Not found"})
        except BridgeError as exc:
            if not self._download_started:
                self._send_json(exc.status, {"ok": False, "code": exc.code, "message": exc.message})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            if not self._download_started:
                self._send_json(500, {"ok": False, "code": "internal_error", "message": "抖音桥接服务发生内部错误。"})

    def _stream_download(self, url: str, retry: str | None = None) -> None:
        download = self.server.take_retry(retry, url) if retry else Download(self.server.engine, url)
        headers = {"Referer": DOUYIN_REFERER, "Accept": "*/*", "Accept-Encoding": "identity"}
        timeout = httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=10.0)
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            for detail, mirror in download.candidates:
                if mirror in download.visited:
                    continue
                current = mirror
                playback = _play_url(mirror) == mirror
                headers["User-Agent"] = SHARE_UA if playback else self.server.engine.user_agent
                for hop in range(MAX_REDIRECTS + 1):
                    if not (hop == 0 and playback) and not is_media_url(current, Platform.DOUYIN):
                        break
                    if current in download.visited:
                        break
                    download.visited.add(current)
                    try:
                        with client.stream("GET", current, headers=headers) as upstream:
                            last_status = upstream.status_code
                            _check_rate_limit(last_status)
                            if last_status in (301, 302, 303, 307, 308) and upstream.headers.get("location"):
                                current = urljoin(current, upstream.headers["location"])
                                continue
                            if last_status != 200:
                                break
                            content_type = (upstream.headers.get("content-type") or "video/mp4").split(";", 1)[0].strip().lower()
                            if not (content_type.startswith("video/") or content_type == "application/octet-stream"):
                                break
                            raw_len = upstream.headers.get("content-length")
                            if raw_len is not None and not raw_len.isdigit():
                                break
                            declared = int(raw_len) if raw_len is not None else None
                            # HTTP/1.x close-delimited EOF cannot distinguish a cut from success.
                            if (declared is None and upstream.http_version.startswith("HTTP/1.")
                                    and upstream.headers.get("transfer-encoding", "").lower() != "chunked"):
                                break
                            if declared is not None and not 0 < declared <= MAX_MEDIA_BYTES:
                                break
                            key = secrets.token_hex(16)
                            try:
                                self._relay(upstream, detail, declared, key)
                            except (httpx.HTTPError, ValueError):
                                # No final chunk and no more headers on this connection.
                                self.server.save_retry(key, download)
                            return
                    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                        if self._download_started:
                            return
                        break
                # Return control between candidates so cancellation and the queue deadline
                # are checked even during a long run of denied or timed-out mirrors.
                key = secrets.token_hex(16)
                self.server.save_retry(key, download)
                self._send_json(502, {"ok": False, "code": "download_failed", "retry": key})
                return
        raise BridgeError(502, "download_failed", "抖音视频流传输失败，请稍后重试。")

    def _relay(self, upstream: httpx.Response, detail: dict, declared: int | None, key: str) -> None:
        meta_header = base64.b64encode(
            json.dumps(
                {
                    "canonical_url": detail["canonical_url"],
                    "title": detail.get("title"),
                    "author": detail.get("author"),
                    "duration": detail.get("duration"),
                },
                ensure_ascii=False,
            ).encode("utf-8")
        ).decode("ascii")

        # Even a known byte count cannot prove a clean upstream EOF. HTTPResponse
        # requires the terminating chunk, which we only send after validation.
        self._download_started = True
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Transfer-Encoding", "chunked")
        if declared is not None:
            self.send_header("X-Douyin-Length", str(declared))
        self.send_header("X-Douyin-Retry", key)
        self.send_header("X-Douyin-Meta", meta_header)
        self.send_header("Connection", "close")
        self.end_headers()
        written = 0
        for chunk in upstream.iter_bytes(chunk_size=CHUNK_SIZE):
            if not chunk:
                continue
            written += len(chunk)
            if written > (declared or MAX_MEDIA_BYTES):
                raise ValueError("excess media bytes")
            self.wfile.write(b"%x\r\n" % len(chunk))
            self.wfile.write(chunk)
            self.wfile.write(b"\r\n")
        if not written or (declared is not None and written != declared):
            raise ValueError("incomplete media")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


def main() -> int:
    port_raw = os.environ.get("FRAMETRACE_DOUYIN_PORT", "")
    token = os.environ.get("FRAMETRACE_DOUYIN_TOKEN", "")
    cookie_raw = os.environ.get("FRAMETRACE_DOUYIN_COOKIE_FILE", "")
    if not port_raw.isdigit() or not 1 <= int(port_raw) <= 65535 or len(token) < 16 or not cookie_raw:
        print("Missing bridge configuration.", file=sys.stderr)
        return 2
    engine = DouyinEngine(Path(cookie_raw))
    server = BridgeServer(int(port_raw), token, engine)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
