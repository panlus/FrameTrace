"""FrameTrace client for the unmodified local Cobalt API."""
from email.message import Message
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import time
from urllib.parse import urljoin, urlsplit

from .tools import ToolError


class CompatibilityError(ToolError):
    pass


class CobaltImage(ToolError):
    """The validated tunnel returned an image, possibly a Reel cover."""


class CobaltFetchError(ToolError):
    """The local API was unavailable or its extractor failed to fetch the post."""


def find_node(root: Path) -> str | None:
    """Prefer bundled runtime/node executable, falling back to system PATH."""
    root_s = os.path.abspath(os.fspath(root))
    relatives = (
        ("runtime/node/node.exe", "tools/node/node.exe")
        if os.name == "nt"
        else ("runtime/node/bin/node", "runtime/node/node", "tools/node/bin/node", "tools/node/node")
    )
    for rel in relatives:
        cand = os.path.join(root_s, *rel.split("/"))
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return os.path.realpath(cand)
    return shutil.which("node")


def cobalt_installed(root: Path) -> bool:
    root = Path(root).resolve()
    return (
        (root / "tools/cobalt/api/src/cobalt.js").is_file()
        and any((root / base / "isolated-vm/package.json").is_file()
                for base in ("tools/cobalt/node_modules", "tools/cobalt/api/node_modules"))
    )


class Cobalt:
    def __init__(self, process, port):
        self.process = process
        self.owner = None
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"

    def local(self):
        if self.process.poll() is not None:
            raise CompatibilityError("本机 Cobalt 已停止。")
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)

    def api(self, payload=None):
        conn = self.local()
        try:
            conn.request("GET" if payload is None else "POST", "/",
                         None if payload is None else json.dumps(payload),
                         {"Content-Type": "application/json", "Accept": "application/json"})
            response = conn.getresponse()
            document = json.loads(response.read(65537))
            if not isinstance(document, dict):
                raise ValueError
            if response.status != 200 and document.get("status") != "error":
                raise ToolError(f"Cobalt HTTP {response.status}")
            return document
        except (OSError, http.client.HTTPException):
            raise CobaltFetchError("本机 Cobalt 请求失败或超时。") from None
        except ValueError:
            raise ToolError("本机 Cobalt 请求失败或超时。") from None
        finally:
            conn.close()

    def close(self):
        if self.owner:
            self.owner.close()
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=8)

    @classmethod
    def start(cls, root):
        api = root / "tools/cobalt/api"
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if k.upper() in
               {"PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "PATHEXT", "COMSPEC"}}
        env.update(API_URL=f"http://127.0.0.1:{port}/", API_PORT=str(port), API_LISTEN_ADDRESS="127.0.0.1")
        try:
            from .downloads import find_ffmpeg
            ffmpeg = find_ffmpeg(root) or shutil.which("ffmpeg")
        except Exception:
            ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            env["FFMPEG_BIN"] = str(ffmpeg)
        node_bin = find_node(root) or "node"
        flags = ["--no-node-snapshot"] if (root / "runtime/node/bin/node").is_file() and os.name == "posix" else []
        proc = subprocess.Popen([node_bin, *flags, "src/cobalt.js"], cwd=api, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        client = cls(proc, port)
        try:
            if os.name == "nt":
                from .downloads import WindowsProcessOwner
                client.owner = WindowsProcessOwner(proc)
            for _ in range(60):
                if proc.poll() is not None:
                    break
                try:
                    info = client.api().get("cobalt", {})
                    if info.get("version") == "11.7.1" and info.get("url", "").rstrip("/") == client.origin:
                        if os.name == "nt":
                            # Verify that this exact child owns the listener on Windows.
                            rows = subprocess.check_output(["netstat", "-ano", "-p", "tcp"], timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).splitlines()
                            if any(len(cols := row.split()) == 5 and cols[1] == f"127.0.0.1:{port}".encode()
                                   and cols[-1] == str(proc.pid).encode() for row in rows):
                                return client
                        else:
                            return client
                except (ToolError, subprocess.SubprocessError):
                    pass
                time.sleep(.1)
            raise CompatibilityError("本机 Cobalt 启动或所有权校验失败。")
        except BaseException:
            client.close()
            raise

    def download(self, url, target, tick, quality="720", limit=8 << 30, *, always_proxy=True, filenames=None):
        doc = self.api({"url": url, "videoQuality": quality, "downloadMode": "auto", "alwaysProxy": always_proxy})
        status = doc.get("status")
        if status == "error":
            detail = doc.get("error")
            code = detail.get("code") if isinstance(detail, dict) else None
            code = code if isinstance(code, str) and re.fullmatch(r"error\.[a-z0-9_.]{1,90}", code) else "error"
            if code == "error.api.fetch.empty":
                raise ToolError("帖子中未找到可下载的视频（error.api.fetch.empty）。", "no_video")
            if code in {"error.api.service.unsupported", "error.api.link.unsupported"}:
                raise CompatibilityError(code)
            if code in {"error.api.fetch.critical", "error.api.fetch.fail"}:
                raise CobaltFetchError(code)
            raise ToolError(code)
        if status == "picker":
            raise ToolError("此帖子包含多项媒体，请选择单个视频。")
        if status not in ("redirect", "tunnel"):
            raise ToolError("Cobalt 未提供可下载的单个视频。")
        if always_proxy and status != "tunnel":
            raise ToolError("Cobalt 未返回请求的受管隧道。")
        location = doc.get("url")
        try:
            for hop in range(4):
                tick(0, None)
                if not isinstance(location, str) or re.search(r"[\x00-\x20\x7f\\]", location):
                    raise ToolError("Cobalt 媒体地址无效。")
                parts = urlsplit(location)
                if parts.username is not None or parts.password is not None or parts.fragment:
                    raise ToolError("Cobalt 媒体地址无效。")
                if status == "tunnel":
                    if parts.scheme + "://" + parts.netloc != self.origin or parts.path != "/tunnel":
                        raise ToolError("Cobalt 隧道来源无效。")
                    conn = self.local()
                else:
                    conn = public_connection(parts)
                try:
                    conn.request("GET", parts.path + ("?" + parts.query if parts.query else ""))
                    res = conn.getresponse()
                    if res.status in (301, 302, 303, 307, 308) and res.getheader("Location"):
                        if status == "tunnel":
                            raise ToolError("受管隧道意外重定向。")
                        location = urljoin(location, res.getheader("Location"))
                        continue
                    if res.status != 200:
                        raise ToolError(f"Cobalt 媒体 HTTP {res.status}")
                    disposition = Message()
                    disposition["Content-Disposition"] = res.getheader("Content-Disposition") or ""
                    names = (doc.get("filename"), disposition.get_filename())
                    mime = (res.getheader("Content-Type") or "").partition(";")[0].strip().lower()
                    if mime.startswith("image/"):
                        raise CobaltImage("此帖返回的是图片，没有视频。", "no_video")
                    if mime.startswith("audio/"):
                        raise ToolError("此帖返回的是图片或音频，没有视频。", "no_video")
                    # Only a staging name. The manager checks the container and both
                    # streams with FFprobe before anything is published.
                    hints = {"video/mp4": ".mp4", "video/webm": ".webm",
                             "video/x-matroska": ".mkv", "video/quicktime": ".mov"}
                    suffixes = (Path(n).suffix.lower() for n in reversed(names) if isinstance(n, str))
                    suffix = hints.get(mime) or next((s for s in suffixes if s in hints.values()), ".mp4")
                    path = target / ("media" + suffix)
                    total = int(res.getheader("Content-Length")) if res.getheader("Content-Length") else None
                    if total is not None and not 0 < total <= limit:
                        raise ToolError("媒体大小超出范围。")
                    size = 0
                    with path.open("xb") as stream:
                        while chunk := res.read1(256 * 1024):
                            size += len(chunk)
                            if size > limit:
                                raise ToolError("媒体大小超出范围。")
                            tick(size, total)
                            stream.write(chunk)
                    if not size or total is not None and size != total:
                        raise ToolError("媒体传输不完整。")
                    if filenames is not None and status == "tunnel":
                        filenames.extend(names)
                    return path
                finally:
                    conn.close()
            raise ToolError("媒体重定向过多。")
        except (OSError, ValueError, http.client.HTTPException):
            raise ToolError("Cobalt 媒体传输失败或超时。") from None


def public_connection(parts):
    host = parts.hostname
    if parts.scheme != "https" or parts.port not in (443, None) or not host or not host.isascii():
        raise ToolError("仅支持公开 HTTPS 媒体地址。")
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, addr in records:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None) or ip.version == 6 and (ip.sixtofour or ip.teredo or ip in ipaddress.ip_network("64:ff9b::/96")):
            raise ToolError("拒绝非公开媒体地址。")
    if not records:
        raise ToolError("媒体域名无法解析。")
    # Connect to the validated numeric address. TLS verifies the original hostname.
    conn = http.client.HTTPSConnection(host, timeout=8)
    raw = socket.create_connection((records[0][4][0], 443), timeout=8)
    try:
        conn.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    except BaseException:
        raw.close()
        raise
    return conn
