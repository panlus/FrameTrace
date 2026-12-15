"""Bounded, credential-free CDN image cache for persisted bookmarks only."""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import os
from pathlib import Path
import queue
import re
import socket
import ssl
import tempfile
import threading
import time
from urllib.parse import parse_qsl, urlsplit

from .sources import safe_thumbnail

MAX_IMAGE_BYTES = 5 * 1024 * 1024
TIMEOUT = 10
_DNS_SLOTS = threading.BoundedSemaphore(4)
_FAKE_IP_RANGE = ipaddress.IPv4Network("198.18.0.0/15")


class ThumbnailError(Exception):
    """A public thumbnail could not be fetched safely."""


class FakeIPOnly(ThumbnailError):
    """All DNS answers are benchmark IPv4 addresses. No connection was made."""


_TIKTOK_THUMB_QUERY_KEYS = frozenset({
    "dr", "x-expires", "x-signature", "t", "ps", "shp", "shcp", "idc",
    "lk3s", "nonce", "refresh_token", "biz_tag", "from", "s",
})
_DOUYIN_THUMB_QUERY_KEYS = _TIKTOK_THUMB_QUERY_KEYS | frozenset({"l", "sc", "se"})
_TWIMG_QUERY_KEYS = frozenset({"format", "name"})
_REDDIT_PREVIEW_QUERY_KEYS = frozenset({"width", "auto", "s", "format"})
_VIMEOCDN_QUERY_KEYS = frozenset({"region", "mw", "mh", "q"})


def browser_thumbnail_url(saved_url):
    """Redirect only to canonical, static CDN assets, never an arbitrary CDN endpoint."""
    validated = safe_thumbnail(saved_url)
    if not validated or validated != saved_url:
        return None
    if re.fullmatch(r"https://(?:i[0-9]\.hdslb\.com/bfs/archive/[0-9a-f]{40}\.(?:jpg|jpeg|png|webp)"
                    r"|i\.ytimg\.com/(?:vi/[A-Za-z0-9_-]{11}/(?:maxresdefault|sddefault|hqdefault)\.jpg"
                    r"|vi_webp/[A-Za-z0-9_-]{11}/(?:maxresdefault|sddefault|hqdefault)\.webp)"
                    r"|sns-(?:webpic|img)-[a-z0-9-]+\.xhscdn\.com/[A-Za-z0-9/_!.-]+"
                    r"|i\.pinimg\.com/[A-Za-z0-9/_.-]+\.(?:jpg|jpeg|png|webp)"
                    r"|i\.redd\.it/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)"
                    r"|image\.manamana\.net/[A-Za-z0-9/_.-]+)", validated):
        parts = urlsplit(validated)
        if ".." not in parts.path and not parts.query and not parts.fragment:
            return validated
    parts = urlsplit(validated)
    if parts.scheme != "https" or parts.port is not None or parts.fragment or ".." in parts.path:
        return None
    host = parts.hostname or ""
    if (host == "i.vimeocdn.com"
            and re.fullmatch(r"/video/[A-Za-z0-9_.-]+(?:\.(?:jpg|jpeg|png|webp))?", parts.path)):
        if not parts.query:
            return validated
        try:
            fields = parse_qsl(parts.query, keep_blank_values=False, strict_parsing=True)
        except ValueError:
            return None
        if fields and all(key in _VIMEOCDN_QUERY_KEYS and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", val)
                          for key, val in fields):
            return validated
    if (re.fullmatch(r"p[0-9]{1,3}[a-z0-9-]*\.(?:tiktokcdn(?:-us|-eu)?|muscdn)\.com", host)
            and re.fullmatch(r"/[A-Za-z0-9/_~.-]+", parts.path)):
        if not parts.query:
            return validated
        try:
            fields = parse_qsl(parts.query, keep_blank_values=False, strict_parsing=True)
        except ValueError:
            return None
        if fields and all(key in _TIKTOK_THUMB_QUERY_KEYS and re.fullmatch(r"[A-Za-z0-9_%+./=-]{1,256}", val)
                          for key, val in fields):
            return validated
    if (re.fullmatch(r"p[0-9]{1,3}[a-z0-9-]*\.(?:douyinpic|byteimg|ibyteimg)\.com", host)
            and re.fullmatch(r"/[A-Za-z0-9/_~:.-]+", parts.path)):
        if not parts.query:
            return validated
        try:
            fields = parse_qsl(parts.query, keep_blank_values=False, strict_parsing=True)
        except ValueError:
            return None
        if fields and all(key in _DOUYIN_THUMB_QUERY_KEYS and re.fullmatch(r"[A-Za-z0-9_%+./=-]{1,256}", val)
                          for key, val in fields):
            return validated
    if (host == "pbs.twimg.com"
            and re.fullmatch(r"/(?:ext_tw_video_thumb|amplify_video_thumb|tweet_video_thumb|media)/[A-Za-z0-9/_.-]+\.(?:jpg|jpeg|png|webp)", parts.path)):
        if not parts.query:
            return validated
        try:
            fields = parse_qsl(parts.query, keep_blank_values=False, strict_parsing=True)
        except ValueError:
            return None
        if fields and all(key in _TWIMG_QUERY_KEYS and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", val)
                          for key, val in fields):
            return validated
    if (re.fullmatch(r"(?:external-)?preview\.redd\.it", host)
            and re.fullmatch(r"/[A-Za-z0-9/_.-]+\.(?:jpg|jpeg|png|webp)", parts.path)):
        if not parts.query:
            return validated
        try:
            fields = parse_qsl(parts.query, keep_blank_values=False, strict_parsing=True)
        except ValueError:
            return None
        if fields and all(key in _REDDIT_PREVIEW_QUERY_KEYS and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", val)
                          for key, val in fields):
            return validated
    return None


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ThumbnailError("封面获取超时，请稍后重试。")
    return remaining


def _public_address(host, deadline):
    """Bound DNS latency; refuse mixed public/private answers before connecting."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ThumbnailError("封面地址不受支持。")
    if not _DNS_SLOTS.acquire(blocking=False):
        raise ThumbnailError("封面服务繁忙，请稍后重试。")
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))
        except OSError as exc:
            result.put(exc)
        finally:
            _DNS_SLOTS.release()

    threading.Thread(target=resolve, name="thumbnail-dns", daemon=True).start()
    try:
        addresses = result.get(timeout=_remaining(deadline))
    except queue.Empty as exc:
        raise ThumbnailError("封面获取超时，请稍后重试。") from exc
    if isinstance(addresses, Exception) or not addresses:
        raise ThumbnailError("封面地址暂时无法解析。")
    if all(family == socket.AF_INET and socktype == socket.SOCK_STREAM and address[1] == 443
           and ipaddress.ip_address(address[0]) in _FAKE_IP_RANGE
           for family, socktype, _, _, address in addresses):
        raise FakeIPOnly("封面地址不受支持。")
    for family, socktype, protocol, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if (family not in (socket.AF_INET, socket.AF_INET6) or socktype != socket.SOCK_STREAM
                or not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved
                or getattr(ip, "ipv4_mapped", None) is not None
                or getattr(ip, "sixtofour", None) is not None or getattr(ip, "teredo", None) is not None):
            raise ThumbnailError("封面地址不受支持。")
    return addresses[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """No proxy, second DNS lookup, redirects or credential/cookie handlers."""

    def __init__(self, host, address, deadline):
        super().__init__(host, timeout=_remaining(deadline), context=ssl.create_default_context())
        self.address = address
        self.deadline = deadline

    def connect(self):
        family, socktype, protocol, _, address = self.address
        transport = socket.socket(family, socktype, protocol)
        try:
            transport.settimeout(_remaining(self.deadline))
            transport.connect(address)
            transport.settimeout(_remaining(self.deadline))
            self.sock = self._context.wrap_socket(transport, server_hostname=self.host)
        except BaseException:
            transport.close()
            raise


def _image_type(body):
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if len(body) >= 16 and body[4:8] == b"ftyp":
        box_size = int.from_bytes(body[:4], "big")
        if 16 <= box_size <= min(len(body), 4096) and box_size % 4 == 0:
            brands = [body[8:12]] + [body[i:i + 4] for i in range(16, box_size, 4)]
            if b"avif" in brands or b"avis" in brands:
                return "image/avif"
    return None


def fetch_thumbnail(url, deadline=None):
    """Accept CDN images only; never fetch a page or follow any redirect."""
    deadline = deadline or time.monotonic() + TIMEOUT
    safe = safe_thumbnail(url)
    if not safe:
        raise ThumbnailError("封面地址不受支持。")
    parsed = urlsplit(safe)
    if parsed.scheme != "https":
        raise ThumbnailError("封面地址不受支持。")
    address = _public_address(parsed.hostname, deadline)
    connection = _PinnedHTTPSConnection(parsed.hostname, address, deadline)
    timer = None
    response = None
    try:
        headers = {"User-Agent": "FrameTrace/0.10.1 public-thumbnail", "Accept": "image/jpeg,image/png,image/webp,image/avif",
                   "Accept-Encoding": "identity"}
        if any(parsed.hostname == domain or parsed.hostname.endswith("." + domain) for domain in ("hdslb.com", "biliimg.com")):
            headers["Referer"] = "https://www.bilibili.com/"
        elif any(parsed.hostname == domain or parsed.hostname.endswith("." + domain) for domain in ("douyinpic.com", "byteimg.com", "ibyteimg.com")):
            headers["Referer"] = "https://www.douyin.com/"
        elif parsed.hostname == "xhscdn.com" or parsed.hostname.endswith(".xhscdn.com"):
            headers["Referer"] = "https://www.xiaohongshu.com/"
        connection.connect()
        transport = connection.sock
        transport.settimeout(_remaining(deadline))

        def abort_read():
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        # Header parsing and slow chunked bodies share one wall-clock deadline.
        timer = threading.Timer(_remaining(deadline), abort_read)
        timer.daemon = True
        timer.start()
        connection.request("GET", parsed.path + ("?" + parsed.query if parsed.query else ""), headers=headers)
        transport.settimeout(_remaining(deadline))
        response = connection.getresponse()
        if response.status != 200:
            raise ThumbnailError("封面暂时不可用。")
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type not in ("image/jpeg", "image/png", "image/webp", "image/avif"):
            raise ThumbnailError("封面不是受支持的图片。")
        if response.getheader("Content-Encoding", "identity").lower() not in ("", "identity"):
            raise ThumbnailError("封面编码不受支持。")
        declared = response.getheader("Content-Length")
        if declared is not None and (not declared.isascii() or not declared.isdigit() or int(declared) > MAX_IMAGE_BYTES):
            raise ThumbnailError("封面超过 5 MB 限制或长度无效。")
        chunks, length = [], 0
        while True:
            transport.settimeout(_remaining(deadline))
            chunk = response.read1(min(65536, MAX_IMAGE_BYTES + 1 - length))
            if not chunk:
                break
            chunks.append(chunk)
            length += len(chunk)
            if length > MAX_IMAGE_BYTES:
                raise ThumbnailError("封面超过 5 MB 限制。")
        body = b"".join(chunks)
        if (not body or _image_type(body) != content_type
                or (declared is not None and len(body) != int(declared))):
            raise ThumbnailError("封面内容无效或不完整。")
        return content_type, body
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise ThumbnailError("封面暂时无法获取，请稍后重试。") from exc
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        connection.close()


def _extract_local_thumbnail(media_path: Path, workspace: Path) -> tuple[str, bytes] | None:
    """Fallback cover extraction: pick a representative non-black frame from local media via FFmpeg."""
    try:
        candidate = Path(media_path)
        if not candidate.is_file():
            return None
        from .downloads import find_ffmpeg
        from .preprocess import PreprocessError, _run_owned_subprocess, extract_keyframe
    except Exception:
        return None
    ffmpeg = find_ffmpeg(workspace) or find_ffmpeg(Path(__file__).resolve().parents[1])
    if ffmpeg is None:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="frametrace-thumb-") as tmp_dir:
            out_path = Path(tmp_dir) / "cover.jpg"
            # Skip common 0.0s fade-in-from-black frames using FFmpeg's representative thumbnail filter.
            vf = "thumbnail=n=24,scale='min(960,iw)':-2"
            for seek in ("1.5", "0.0"):
                if out_path.exists():
                    out_path.unlink()
                cmd = [
                    str(ffmpeg), "-v", "error", "-nostdin", "-protocol_whitelist", "file",
                    "-ss", seek, "-i", str(candidate),
                    "-frames:v", "1", "-vf", vf, "-q:v", "3",
                    "-an", "-sn", "-dn", "-f", "image2", "-vcodec", "mjpeg", "-y", str(out_path),
                ]
                code, _, _ = _run_owned_subprocess(cmd, timeout=15.0)
                if code == 0 and out_path.is_file():
                    body = out_path.read_bytes()
                    if 0 < len(body) <= MAX_IMAGE_BYTES and _image_type(body) == "image/jpeg":
                        return "image/jpeg", body
            extract_keyframe(ffmpeg, candidate, 0.0, out_path, duration=0.0, max_width=960)
            body = out_path.read_bytes()
    except (PreprocessError, OSError):
        return None
    if not body or len(body) > MAX_IMAGE_BYTES or _image_type(body) != "image/jpeg":
        return None
    return "image/jpeg", body


class ThumbnailCache:
    class _KeyLock:
        def __init__(self):
            self.lock = threading.Lock()
            self.users = 0  # Includes callers waiting to acquire the lock.

    def __init__(self, data_dir: Path, workspace: Path):
        self.workspace = Path(workspace).resolve()
        self.root = Path(data_dir).absolute() / "thumb-cache"
        self._registry_lock = threading.Lock()
        self._key_locks = {}

    def _check_path(self, target):
        target = Path(target).absolute()
        if not target.is_relative_to(self.workspace) or not target.resolve().is_relative_to(self.root):
            raise ThumbnailError("封面缓存目录不可用。")
        for path in [target, *target.parents]:
            if path == self.workspace:
                break
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ThumbnailError("封面缓存目录不可用。")

    def _write_cache_atomic(self, target: Path, body: bytes) -> None:
        self._check_path(target)
        self.root.mkdir(parents=True, exist_ok=True)
        self._check_path(target)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(prefix=".thumb-", suffix=".tmp", dir=self.root, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            self._check_path(target)
            os.replace(temporary, target)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def _read_cached(self, target: Path) -> tuple[str, bytes] | None:
        self._check_path(target)
        if not target.exists():
            return None
        with target.open("rb") as cached:
            body = cached.read(MAX_IMAGE_BYTES + 1)
        mime = _image_type(body)
        if 0 < len(body) <= MAX_IMAGE_BYTES and mime:
            return mime, body
        return None

    def _local_target(self, item_id: int, fallback_media: Path, url: str | None = None) -> Path:
        seed = (
            f"v2-local-fallback\n{item_id}\n{url}\n{Path(fallback_media).name}"
            if url
            else f"v2-local\n{item_id}\n{Path(fallback_media).name}"
        )
        return self.root / (hashlib.sha256(seed.encode("utf-8")).hexdigest() + ".thumb")

    def _with_key_lock(self, key: str, deadline: float, fn):
        with self._registry_lock:
            entry = self._key_locks.get(key)
            if entry is None:
                entry = self._key_locks[key] = self._KeyLock()
            entry.users += 1
        acquired = False
        try:
            acquired = entry.lock.acquire(timeout=_remaining(deadline))
            if not acquired:
                raise ThumbnailError("封面服务繁忙，请稍后重试。")
            return fn()
        finally:
            if acquired:
                entry.lock.release()
            with self._registry_lock:
                entry.users -= 1
                if entry.users == 0:
                    del self._key_locks[key]

    def get_local(self, bookmark: dict, fallback_media: Path):
        """Serve or extract a representative local cover frame without touching remote cover cache."""
        item_id = bookmark.get("id")
        if type(item_id) is not int or item_id <= 0 or fallback_media is None:
            raise ThumbnailError("此收藏暂无可用本地封面。")
        deadline = time.monotonic() + TIMEOUT
        target = self._local_target(item_id, fallback_media)
        return self._with_key_lock(target.stem, deadline, lambda: self._get_local_locked(target, fallback_media))

    def _get_local_locked(self, target: Path, fallback_media: Path):
        try:
            cached = self._read_cached(target)
            if cached is not None:
                return cached
            local = _extract_local_thumbnail(fallback_media, self.workspace)
            if local is None:
                raise ThumbnailError("无法从本地视频提取可用封面。")
            mime, body = local
            self._write_cache_atomic(target, body)
            return mime, body
        except OSError as exc:
            raise ThumbnailError("封面缓存暂时不可用。") from exc

    def get(self, bookmark: dict, *, fallback_media: Path | None = None):
        item_id = bookmark.get("id")
        url = safe_thumbnail(bookmark.get("thumbnail_url"))
        if type(item_id) is not int or item_id <= 0 or (not url and fallback_media is None):
            raise ThumbnailError("此收藏暂无可用封面。")
        if not url:
            return self.get_local(bookmark, fallback_media)
        deadline = time.monotonic() + TIMEOUT
        key = hashlib.sha256(f"v2\n{item_id}\n{url}".encode("utf-8")).hexdigest()
        target = self.root / (key + ".thumb")
        local_target = self._local_target(item_id, fallback_media, url) if fallback_media is not None else None
        return self._with_key_lock(
            key,
            deadline,
            lambda: self._get_locked(target, url, deadline, fallback_media=fallback_media, local_target=local_target),
        )

    def _get_locked(self, target, url, deadline, *, fallback_media: Path | None = None, local_target: Path | None = None):
        try:
            cached = self._read_cached(target)
            if cached is not None:
                return cached
            if local_target is not None:
                cached_local = self._read_cached(local_target)
                if cached_local is not None:
                    return cached_local
            try:
                mime, body = fetch_thumbnail(url, deadline)
            except FakeIPOnly:
                # Prefer canonical static remote covers (302 in browser) over local frame fallback!
                if browser_thumbnail_url(url):
                    raise
                if fallback_media is None or local_target is None:
                    raise
                return self._get_local_locked(local_target, fallback_media)
            except ThumbnailError:
                if fallback_media is None or local_target is None:
                    raise
                return self._get_local_locked(local_target, fallback_media)
            self._write_cache_atomic(target, body)
            return mime, body
        except OSError as exc:
            raise ThumbnailError("封面缓存暂时不可用。") from exc
