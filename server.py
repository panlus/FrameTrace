"""FrameTrace local HTTP entrypoint. Run: python -B server.py [--port 8765] [--open]."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from frametrace import __version__
from frametrace.mac_app import is_bundle, user_workspace
from frametrace.updates import UpdateStore
from frametrace.ai_providers import (
    AIProviderStore,
    ProviderCallError,
    ProviderStoreError,
    list_models_for_draft,
    list_provider_models,
    test_provider_connection,
)
from frametrace.analyze import AnalyzeError, AnalyzeManager
from frametrace.cobalt import Cobalt, cobalt_installed, find_node
from frametrace.douyin_api import DouyinAPI
from frametrace.tools import douyin_unavailable
from frametrace.download_files import checked_path
from frametrace.downloads import DownloadManager
from frametrace.export_report import (
    ExportError,
    content_disposition_attachment,
    export_capabilities,
    export_markdown_file,
    export_markdown_zip,
    export_pdf_file,
)
from frametrace.native_dialogs import DialogError, pick_directory, pick_media_file
from frametrace.local_ai import LocalAIError, LocalAIManager
from frametrace.pipeline import PipelineError, PipelineManager
from frametrace.preprocess import PreprocessError, PreprocessManager
from frametrace.settings import SettingsError, SettingsStore, local_directory, windows_directory
from frametrace.sources import SOURCES, SourceError, parse_video_url
from frametrace.storage import LibraryOrderConflict, LibraryStore
from frametrace.thumbnails import FakeIPOnly, ThumbnailCache, ThumbnailError, _image_type, browser_thumbnail_url
from frametrace.tools import Resolver, ToolError, discovery_failure, discovery_success, find_yt_dlp
from frametrace.transcribe import TranscribeError, TranscribeManager

WORKSPACE = Path(__file__).resolve().parent
AUTO_TOOL = object()


class _BuildAssets(HTMLParser):
    """Read local entrypoint dependencies without executing frontend code."""

    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "script" and attrs.get("src"):
            self.references.append(attrs["src"])
        elif tag == "link" and set(attrs.get("rel", "").split()) & {"stylesheet", "modulepreload"}:
            self.references.append(attrs.get("href", ""))


def _verified_react_build(frontend: Path) -> bool:
    """Accept only a complete local build with the post-build SHA256 manifest.

    A partial Vite output must never switch the default UI. The manifest is
    generated only after TypeScript, Vite and the build verifier succeed.
    """
    dist = frontend / "dist"
    try:
        root = dist.resolve()
        if not root.is_relative_to(frontend.resolve()) or root == frontend.resolve():
            return False
        marker = dist / ".frametrace-build.json"
        if not marker.resolve().is_relative_to(root) or marker.stat().st_size > 1024 * 1024:
            return False
        manifest = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] != 1:
            return False
        files = manifest.get("files")
        if not isinstance(files, dict) or "index.html" not in files or not 2 <= len(files) <= 4096:
            return False
        if not any(name.startswith("assets/") and name.endswith(".js") for name in files):
            return False
        for name, expected in files.items():
            if (not isinstance(name, str) or not name or "\\" in name
                    or name.startswith("/") or any(part in ("", ".", "..") for part in name.split("/"))
                    or not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected)):
                return False
            target = (dist / name).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                return False
            if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                return False
        entry = _BuildAssets()
        entry.feed((dist / "index.html").read_text(encoding="utf-8"))
        if not entry.references:
            return False
        for reference in entry.references:
            parsed = urlsplit(reference)
            relative = unquote(parsed.path).lstrip("/")
            if parsed.scheme or parsed.netloc or not relative.startswith("assets/") or relative not in files:
                return False
        return True
    except (OSError, ValueError, TypeError, UnicodeError):
        return False


def select_static_directory(workspace: Path, ui: str = "auto") -> tuple[Path, str]:
    """Select React only after verification; explicit React fails closed."""
    if ui not in ("auto", "react", "legacy"):
        raise ValueError("UI 必须是 auto、react 或 legacy。")
    workspace = Path(workspace).resolve()
    frontend = workspace / "frontend"
    if not frontend.resolve().is_relative_to(workspace):
        raise ValueError("前端目录不得指向 FrameTrace 工作区外。")
    if ui != "legacy" and _verified_react_build(frontend):
        return frontend / "dist", "react"
    if ui == "react":
        raise ValueError("React 构建缺失或校验失败。请运行 setup-react.cmd，或使用 --ui legacy。")
    return frontend, "legacy"


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def _open_source(url: str) -> None:
    """Use the system URL handler, never a command shell or a browser profile."""
    parse_video_url(url)  # Same platform and scheme checks as link-only bookmarks.
    if (url != url.strip() or re.search(r'["<>]|%(?:00|0a|0d|22)', url, re.I)
            or not re.fullmatch(r"[A-Za-z0-9.-]+(?::(?:80|443))?", urlsplit(url).netloc)):
        raise SourceError("原作链接格式无效。")
    _open_in_browser(url)


def _open_in_browser(url: str) -> None:
    """Only for a validated source or a locally derived GitHub release link."""
    try:
        if sys.platform == "win32":
            os.startfile(url)
        elif sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", url], check=True, timeout=10, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            raise APIError(501, "open_unsupported", "请直接打开链接。")
    except (OSError, ValueError, subprocess.SubprocessError):
        raise APIError(500, "open_failed", "无法打开系统默认浏览器。") from None


def _open_douyin_config(data_dir: Path) -> None:
    """Only a fixed plain text file, never a request-supplied path or contents."""
    if sys.platform not in ("win32", "darwin"):
        raise APIError(501, "open_unsupported", "请用文本编辑器打开 data/douyin_cookie.txt。")
    try:
        path = checked_path(data_dir / "douyin_cookie.txt")
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            if not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError
        if sys.platform == "win32":
            editor = Path(os.environ["SystemRoot"]) / "System32" / "notepad.exe"
            os.startfile(str(editor), arguments=f'"{path}"')
        else:
            subprocess.run(["/usr/bin/open", "-a", "TextEdit", str(path)], check=True, timeout=10,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise APIError(500, "open_failed", "无法打开配置。请检查 data/douyin_cookie.txt 是否为可读写的普通文本文件。") from None


class FrameTraceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port: int, data_dir: Path, tool_path, ui: str = "auto"):
        self.workspace = WORKSPACE
        # Release packages ship compiled assets only. Keep the updater version numeric.
        self.source_build = (self.workspace / "react-ui/src/clean/CleanApp.tsx").is_file()
        self.data_dir = Path(data_dir).resolve()
        self.data_id = hashlib.sha256(str(self.data_dir).casefold().encode("utf-8")).hexdigest()[:16]
        self.stop_token: str | None = None
        self.on_shutdown_request = None
        self.activate_token = ""
        self.on_activate_request = None
        self.on_language_change = None
        self.window_id = ""
        self.static_dir, self.ui = select_static_directory(WORKSPACE, ui)
        state = user_workspace(WORKSPACE)
        self.settings = SettingsStore(data_dir, state)
        self.updates = UpdateStore(data_dir, state)
        self.ai_providers = AIProviderStore(data_dir, state)
        default_downloads = checked_path(data_dir / "downloads")
        self.store = LibraryStore(data_dir / "frametrace.db", default_downloads, data_dir / "analysis")
        self.thumbnails = ThumbnailCache(data_dir, state)
        self.resolver = Resolver(tool_path)
        self.downloads = DownloadManager(default_downloads, tool_path, self.store)
        try:
            configured = self.settings.get()["settings"]
            self.apply_download_directory(configured["download_directory"], ignore_invalid=True)
            self.downloads.set_preferences(configured["download_quality"], configured["download_format"])
        except (SettingsError, ValueError, OSError):
            pass
        self._coord_lock = threading.RLock()
        self._order_idle = threading.Condition()
        self._reading_orders = 0
        self._active_orders = 0
        self._orders_closing = False
        self.preprocess = PreprocessManager(data_dir / "analysis", self.store, state)
        self.transcribe = TranscribeManager(data_dir, self.store, state)
        self.analyzer = AnalyzeManager(self.store, self.ai_providers)
        self.local_ai = LocalAIManager(
            data_dir,
            state,
            app_root=WORKSPACE,
            busy_check=self._has_active_analysis,
            coord_lock=self._coord_lock,
        )
        self.pipeline = PipelineManager(
            data_dir,
            self.store,
            self.ai_providers,
            self.preprocess,
            self.transcribe,
            state,
            local_ai_mgr=self.local_ai,
            coord_lock=self._coord_lock,
        )
        # Never expose an all-interface or configurable host argument.
        super().__init__(("127.0.0.1", port), Handler)

    def _has_active_analysis(self) -> bool:
        managers = (self.pipeline, self.analyzer, self.preprocess, self.transcribe)
        return any(t["status"] in ("queued", "running", "cancelling") for manager in managers for t in manager.list())

    def apply_download_directory(self, directory: str | Path, *, ignore_invalid: bool = False) -> Path:
        try:
            resolved = checked_path(Path(directory))
        except (OSError, ValueError):
            if ignore_invalid:
                return self.store.download_directory
            raise ValueError("下载目录无效或包含不安全的符号链接/重解析点。") from None
        self.store.set_download_directory(resolved, startup=ignore_invalid)
        self.downloads.set_directory(resolved)
        return resolved

    @contextmanager
    def order_write(self, read_body):
        # Track only order uploads. Promote the request before dropping its
        # reader count so shutdown can never miss a write between the two.
        with self._order_idle:
            self._reading_orders += 1
        try:
            data = read_body(limit_kb=2048)
            with self._order_idle:
                if self._orders_closing:
                    raise APIError(503, "closing", "帧迹正在退出，暂时无法保存排序。")
                self._active_orders += 1
        finally:
            with self._order_idle:
                self._reading_orders -= 1
                if not self._reading_orders:
                    self._order_idle.notify_all()
        try:
            yield data
        finally:
            with self._order_idle:
                self._active_orders -= 1
                if not self._active_orders:
                    self._order_idle.notify_all()

    def server_close(self):
        with self._order_idle:
            # The listener has stopped. Give all in-flight bodies one shared
            # grace period, never the SQLite wait budget or a per-client delay.
            if self._reading_orders:
                self._order_idle.wait_for(lambda: self._reading_orders == 0, timeout=1.0)
            self._orders_closing = True
        self.local_ai.close()
        self.pipeline.close()
        self.analyzer.close()
        self.transcribe.close()
        self.preprocess.close()
        self.downloads.close()
        super().server_close()
        # Allow SQLite's 10-second busy timeout plus time for the commit and reply.
        with self._order_idle:
            if not self._order_idle.wait_for(lambda: self._active_orders == 0, timeout=11):
                print("退出时仍有排序未保存。", file=sys.stderr)


class Handler(BaseHTTPRequestHandler):
    server: FrameTraceServer
    server_version = f"FrameTrace/{__version__}"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        # Do not print URLs, user notes or subprocess data into console logs.
        return

    def _headers(self, status: int, mime: str, length: int, *, location: str | None = None, disposition: str | None = None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if location is not None:
            self.send_header("Location", location)
        if disposition is not None:
            self.send_header("Content-Disposition", disposition)
        # The official React BorderBeam component inserts a generated <style> element.
        beam_styles = " style-src-elem 'self' 'unsafe-inline';" if self.server.ui == "react" else ""
        self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline';{beam_styles} img-src 'self' https: http:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()

    def _json(self, value: dict, status: int = 200):
        body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def _request_guard(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        host_values = self.headers.get_all("Host", [])
        if len(host_values) != 1 or host_values[0].lower() not in hosts:
            raise APIError(403, "invalid_host", "仅允许本机地址访问。")
        guarded_request = (self.command not in ("GET", "HEAD")
                           or unquote(urlsplit(self.path).path) == "/api"
                           or unquote(urlsplit(self.path).path).startswith("/api/"))
        if guarded_request:
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + host_values[0].lower():
                raise APIError(403, "invalid_origin", "已拒绝跨站请求。请从 FrameTrace 本机页面操作。")
            if self.headers.get("Sec-Fetch-Site", "") == "cross-site":
                raise APIError(403, "cross_site", "已拒绝跨站请求。")

    def _discard_body(self, length: int, *, timeout: float) -> None:
        # Closing with unread bytes can reset the connection on Windows and hide
        # the error response. Never parse a rejected payload or wait unboundedly.
        remaining = min(max(length, 0), 2 * 1024 * 1024)
        deadline = time.monotonic() + timeout
        previous_timeout = self.connection.gettimeout()
        try:
            while remaining and (budget := deadline - time.monotonic()) > 0:
                self.connection.settimeout(budget)
                # One underlying receive per iteration lets the overall
                # deadline advance even while a client drips small chunks.
                chunk = self.rfile.read1(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, TimeoutError):
            pass
        finally:
            self.connection.settimeout(previous_timeout)

    def _body(self, *, limit_kb: int = 128) -> dict:
        if self.headers.get("Transfer-Encoding"):
            raise APIError(400, "invalid_body", "不支持分块请求。")
        if self.headers.get_content_type() != "application/json":
            raise APIError(415, "content_type", "请求必须使用 application/json。")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1:
            raise APIError(411, "content_length", "请求必须提供内容长度。")
        try:
            length = int(lengths[0])
        except ValueError as exc:
            raise APIError(400, "content_length", "内容长度无效。") from exc
        self._body_started = True
        if not 0 <= length <= limit_kb * 1024:
            self._discard_body(length, timeout=1.0)
            raise APIError(413, "body_too_large", f"请求内容超过 {limit_kb} KB 限制。")
        payload = self.rfile.read(length)
        if len(payload) != length:
            raise APIError(400, "invalid_body", "请求内容不完整。")
        try:
            data = json.loads(payload.decode("utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite")))
        except (UnicodeDecodeError, ValueError) as exc:
            raise APIError(400, "invalid_json", "JSON 内容无效。") from exc
        if not isinstance(data, dict):
            raise APIError(400, "invalid_json", "JSON 顶层必须是对象。")
        return data

    def _analysis_body(self) -> dict:
        data = self._body()
        if "report_language" not in data:
            # Older clients lack the current tab's language. Snapshot the app default at submission.
            data["report_language"] = self.server.settings.language()
        return data

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def do_PATCH(self):
        self._dispatch()

    def do_DELETE(self):
        self._dispatch()

    def do_OPTIONS(self):
        self._dispatch()

    def _dispatch(self):
        self._body_started = False
        try:
            self._request_guard()
            if len(self.path) > 16384:
                raise APIError(414, "url_too_long", "请求地址过长。")
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc:
                raise APIError(400, "invalid_path", "请求路径无效。")
            path = unquote(parsed.path)
            if path == "/api" or path.startswith("/api/"):
                self._api(path, parse_qs(parsed.query, keep_blank_values=True))
            elif self.command in ("GET", "HEAD"):
                self._static(path)
            else:
                raise APIError(405, "method_not_allowed", "此路径不支持该请求方法。")
        except APIError as exc:
            # A guard, bad query or unknown route can reject a request before _body().
            # Only drain a small, unambiguous upload. Never read a second body.
            if not self._body_started and "Transfer-Encoding" not in self.headers:
                sizes = self.headers.get_all("Content-Length", [])
                if len(sizes) == 1 and re.fullmatch(r"[0-9]{1,6}", sizes[0]):
                    length = int(sizes[0])
                    if 0 < length <= 128 * 1024:
                        self._discard_body(length, timeout=0.15)
            self._json({"error": {"code": exc.code, "message": exc.message}}, exc.status)
        except (SourceError, ValueError) as exc:
            self._json({"error": {"code": "invalid_input", "message": str(exc)}}, 400)
        except SettingsError as exc:
            self._json({"error": {"code": "settings_unavailable", "message": str(exc)}}, 503)
        except ProviderStoreError as exc:
            self._json({"error": {"code": "provider_store_unavailable", "message": str(exc)}}, 503)
        except sqlite3.Error:
            self._json({"error": {"code": "database_error", "message": "资料库暂时不可用，请稍后重试并检查 data 目录。"}}, 503)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            return
        except Exception as exc:
            print(f"FrameTrace internal error: {type(exc).__name__}", file=sys.stderr)
            self._json({"error": {"code": "internal_error", "message": "服务器遇到意外错误，请重试。"}}, 500)

    def _api(self, path: str, query: dict):
        method = "GET" if self.command == "HEAD" else self.command
        if method == "GET" and path == "/api/health":
            available = bool(self.server.resolver.executable)
            bundled_mac = is_bundle(self.server.workspace)
            cobalt_ready = bool(self.server.downloads.cobalt)
            douyin_ready = bool(self.server.downloads.douyin_api)
            prep_caps = self.server.preprocess.capabilities()
            tr_caps = self.server.transcribe.capabilities()
            exp_caps = export_capabilities()
            ai_configured = self.server.ai_providers.has_any()
            has_reports = bool(self.server.store.list_reports())
            self._json({"ok": True, "app": "FrameTrace", "version": __version__, "data_id": self.server.data_id,
                        "source_build": self.server.source_build,
                        "metadata_setup": None if available else "请从原 DMG 重新安装完整的 FrameTrace.app。" if bundled_mac else "Vimeo 公开视频信息可尝试公开元数据回退，无需 yt-dlp；其他元数据解析在 Windows 可运行项目根目录 setup-yt-dlp.cmd（macOS 可运行 brew install yt-dlp），然后重启 FrameTrace，无需 ffmpeg。公开元数据不代表可以下载。",
                        "capabilities": {"download_sources": sorted(self.server.downloads.available_sources()),
                                         **({"mac_app": True} if bundled_mac else {}), "yt_dlp": available, "metadata_resolution": available, "vimeo_public_metadata": True, "cobalt": cobalt_ready, "douyin_api": douyin_ready,
                                         "douyin_guest": getattr(self.server.downloads.douyin_api, "guest", False) is True,
                                         "douyin_state": "started" if douyin_ready else self.server.resolver.douyin_state,
                                         "system": sys.platform, "download": available or cobalt_ready or douyin_ready, "cancel_download": True, "fts5": self.server.store.fts5, "fts5_trigram": self.server.store.fts5_trigram, "global_search": True, "export_markdown": exp_caps["export_markdown"], "export_pdf": exp_caps["export_pdf"], "ffmpeg": prep_caps["ffmpeg"], "scene_detect": prep_caps["scene_detect"], "pyscenedetect": prep_caps["pyscenedetect"], "transnetv2": prep_caps["transnetv2"], "preprocess": prep_caps["preprocess"], "faster_whisper": tr_caps["faster_whisper"], "vocal_separation": tr_caps["vocal_separation"], "transcribe": tr_caps["transcribe"], "ai_providers": True, "ai_providers_configured": ai_configured, "multi_model_reports": True, "analysis": bool(prep_caps["preprocess"] and ai_configured), "folders": True, "tags": True, "persistent_downloads": True, "settings": True, "report_demo": True, "reports": has_reports}})
        elif method == "POST" and path in ("/api/douyin/open-config", "/api/douyin/check"):
            if query or self._body():
                raise APIError(400, "invalid_body", "此操作不接受路径、配置内容或其他参数。")
            client = self.server.resolver.douyin_api
            if client is None:
                error = douyin_unavailable(self.server.resolver.douyin_state)
                raise APIError(503, error.code, str(error))
            if path.endswith("/open-config"):
                _open_douyin_config(self.server.data_dir)
                self._json({"ok": True})
            else:
                try:
                    status = client.health()
                except ToolError as exc:
                    raise APIError(503, exc.code, str(exc)) from None
                self._json({"has_field": status.get("has_uifid") is True,
                            "unreadable": status.get("cookie_unreadable") is True})
        elif method == "POST" and path in ("/api/system/open-source", "/api/system/open-update"):
            if (not self.server.window_id
                    or self.headers.get_all("Origin") != ["http://" + self.headers["Host"].lower()]
                    or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                    or self.headers.get_all("X-FrameTrace-Desktop") != [self.server.window_id]):
                raise APIError(403, "forbidden", "请从帧迹桌面窗口打开。")
            body = self._body()
            if path == "/api/system/open-update":
                # The UI identifies the displayed release. Never accept a URL from it.
                release = self.server.updates.status()
                if (query or release["status"] != "available" or not release.get("url")
                        or body != {"version": release["version"]}):
                    raise APIError(400, "invalid_input", "请重新检查更新。")
                _open_in_browser(release["url"])
            else:
                if query or set(body) != {"url"}:
                    raise APIError(400, "invalid_input", "请提供单个原作链接。")
                _open_source(body["url"])
            self._json({"ok": True})
        elif method == "POST" and path == "/api/system/activate":
            provided = self.headers.get("X-FrameTrace-Activate", "")
            if (not self.server.activate_token or not provided.isascii()
                    or not hmac.compare_digest(provided, self.server.activate_token)
                    or not callable(self.server.on_activate_request)):
                raise APIError(403, "forbidden", "无法验证本机启动器。")
            if query or self._body():
                raise APIError(400, "invalid_input", "唤起请求不接受额外参数。")
            self._json({"ok": True, "mode": self.server.on_activate_request()})
        elif method == "POST" and path == "/api/system/shutdown":
            if query or self._body():
                raise APIError(400, "invalid_input", "关闭请求不接受额外参数。")
            expected = self.server.stop_token
            provided = self.headers.get("X-FrameTrace-Stop-Token", "")
            if not expected or not provided or not hmac.compare_digest(provided, expected):
                raise APIError(403, "forbidden", "缺少有效的本机实例关闭令牌。")
            cb = self.server.on_shutdown_request
            if callable(cb):
                threading.Thread(target=cb, daemon=True, name="frametrace-stop").start()
            else:
                threading.Thread(target=self.server.shutdown, daemon=True, name="frametrace-stop").start()
            self._json({"ok": True})
        elif method == "GET" and path == "/api/updates":
            self._json(self.server.updates.status())
        elif method == "POST" and path == "/api/updates":
            self._json(self.server.updates.perform(self._body()))
        elif method == "GET" and path == "/api/storage":
            self._json(self.server.store.storage_usage())
        elif method == "POST" and path == "/api/storage/clear-analysis":
            if query or self._body() != {"confirm": "clear-analysis"}:
                raise APIError(400, "invalid_input", "请先确认清理分析缓存。")
            if self.server._has_active_analysis():
                raise APIError(409, "busy", "正在分析视频，请在任务结束后再清理。")
            failed = self.server.store.clear_analysis_cache()
            self._json({"failed": failed, "usage": self.server.store.storage_usage()})
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/removal", path)):
            item = self.server.store.get(int(match[1]))
            usage = self.server.store.storage_usage(int(match[1])) if item else None
            if not usage:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            self._json({"item": item, "usage": usage})
        elif method == "GET" and path == "/api/local-ai":
            self._json(self.server.local_ai.status())
        elif method == "PATCH" and path == "/api/local-ai":
            self._json(self.server.local_ai.update_config(self._body()))
        elif method == "POST" and path == "/api/local-ai/setup":
            if query:
                raise APIError(400, "invalid_input", "初始化请求不接受查询参数。")
            body = self._body()
            if set(body) - {"mode"}:
                raise APIError(400, "invalid_input", "仅支持 mode 参数（install 或 repair）。")
            mode = body.get("mode", "install")
            try:
                task = self.server.local_ai.start_setup(mode=mode)
            except LocalAIError as exc:
                status = {"busy": 409, "closing": 503, "script_missing": 500}.get(exc.code, 500)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json({"task": task, "status": self.server.local_ai.status()}, 202)
        elif method == "POST" and path == "/api/local-ai/download-model":
            if query:
                raise APIError(400, "invalid_input", "模型下载不接受查询参数。")
            body = self._body()
            if set(body) - {"source"}:
                raise APIError(400, "invalid_input", "仅支持可选 source 参数。")
            try:
                task, reused = self.server.local_ai.start_model_download(source=body.get("source"))
            except LocalAIError as exc:
                status = {"busy": 409, "closing": 503}.get(exc.code, 500)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json({"task": task, "reused": reused, "status": self.server.local_ai.status()}, 200 if reused else 202)
        elif method == "POST" and path == "/api/local-ai/cancel":
            if query or self._body():
                raise APIError(400, "invalid_input", "取消请求不接受额外参数。")
            task = self.server.local_ai.cancel()
            self._json({"task": task, "status": self.server.local_ai.status()})
        elif method == "POST" and path == "/api/local-ai/open-folder":
            if query or self._body():
                raise APIError(400, "invalid_input", "打开目录不接受额外参数。")
            if sys.platform not in ("win32", "darwin"):
                raise APIError(501, "open_unsupported", "仅支持 Windows 与 macOS 本机打开目录。")
            try:
                ok = self.server.local_ai.open_folder()
            except (OSError, ValueError):
                raise APIError(500, "open_failed", "无法打开本地 AI 缓存目录，请检查目录权限。") from None
            if not ok:
                raise APIError(500, "open_failed", "系统无法打开本地 AI 缓存目录。")
            self._json({"ok": True})
        elif method == "GET" and path == "/api/settings":
            self._json(self.server.settings.get())
        elif method == "PATCH" and path == "/api/settings":
            body = self._body()
            if isinstance(body, dict) and isinstance(body.get("download_directory"), str):
                candidate = local_directory(body["download_directory"])
                try:
                    checked_path(Path(candidate))
                except (OSError, ValueError):
                    raise ValueError("下载目录包含不安全的符号链接/重解析点。") from None
                if Path(candidate) != self.server.store.download_directory:
                    self.server.store.prepare_directory_change()
            updated = self.server.settings.update(body)
            if ("language" in body or "migrate_language" in body) and self.server.on_language_change:
                self.server.on_language_change()
            if isinstance(body, dict) and "download_directory" in body:
                self.server.apply_download_directory(updated["settings"]["download_directory"])
            if isinstance(body, dict) and ("download_quality" in body or "download_format" in body):
                preferences = updated["settings"]
                self.server.downloads.set_preferences(preferences["download_quality"], preferences["download_format"])
            self._json(updated)
        elif method == "POST" and path in ("/api/system/pick-directory", "/api/system/pick-media-file"):
            if query:
                raise APIError(400, "invalid_input", "本机选择框不接受查询参数。")
            body = self._body()
            if set(body) - {"initial_dir"}:
                raise APIError(400, "invalid_input", "仅支持 initial_dir 可选参数。")
            initial_dir = body.get("initial_dir")
            if initial_dir is not None and (not isinstance(initial_dir, str) or len(initial_dir) > 1024 or "\x00" in initial_dir):
                raise APIError(400, "invalid_input", "initial_dir 必须是有效的路径字符串。")
            if sys.platform not in ("win32", "darwin"):
                raise APIError(501, "dialog_unsupported", "仅支持 Windows 与 macOS 本机目录与文件选择框。")
            try:
                chosen = (
                    pick_directory(initial_dir=initial_dir or str(self.server.store.download_directory))
                    if path.endswith("/pick-directory")
                    else pick_media_file(initial_dir=initial_dir or str(self.server.store.download_directory))
                )
            except DialogError as exc:
                raise APIError(500, "dialog_failed", str(exc)) from None
            self._json({"cancelled": chosen is None, "path": chosen})
        elif method == "GET" and path == "/api/library":
            result = self.server.store.list(query.get("q", [""])[0], query.get("source", ["all"])[0],
                                            query.get("folder", ["all"])[0], query.get("tag", [""])[0])
            self._json({**result, "data_id": self.server.data_id})
        elif method == "POST" and path == "/api/library/order":
            try:
                with self.server.order_write(self._body) as data:
                    self._json(self.server.store.set_library_order(data))
            except LibraryOrderConflict as exc:
                raise APIError(409, "order_conflict", "收藏或顺序已变化，请刷新资料库后重试。") from exc
            except ConnectionAbortedError:
                # A browser may already be gone when Windows delivers the reply.
                return
        elif method == "GET" and path == "/api/search":
            unknown_keys = set(query) - {"q", "scope", "bookmark_id", "limit"}
            if unknown_keys:
                raise APIError(400, "invalid_input", "全库搜索仅支持 q、scope、bookmark_id 和 limit 参数。")
            q_val = query.get("q", [""])[0]
            scope_val = query.get("scope", ["all"])[0] or "all"
            raw_bid = query.get("bookmark_id", [""])[0]
            bid = None
            if raw_bid:
                if not re.fullmatch(r"[1-9][0-9]{0,15}", raw_bid):
                    raise APIError(400, "invalid_input", "bookmark_id 必须是正整数。")
                bid = int(raw_bid)
            raw_limit = query.get("limit", [""])[0]
            limit_val = 50
            if raw_limit:
                if not re.fullmatch(r"[1-9][0-9]{0,3}", raw_limit):
                    raise APIError(400, "invalid_input", "limit 必须是 1 到 200 之间的正整数。")
                limit_val = int(raw_limit)
            self._json(self.server.store.search(q_val, scope=scope_val, bookmark_id=bid, limit=limit_val))
        elif method == "GET" and path == "/api/tags":
            self._json(self.server.store.list_tags())
        elif method == "GET" and path == "/api/folders":
            self._json(self.server.store.list_folders())
        elif method == "POST" and path == "/api/folders":
            data = self._body()
            if "name" not in data or set(data) - {"name", "color", "icon"}:
                raise ValueError("收藏夹需要名称，并只接受名称、颜色和图标字段。")
            self._json({"folder": self.server.store.create_folder(**data)}, 201)
        elif (match := re.fullmatch(r"/api/folders/([1-9][0-9]{0,15})", path)) and method in ("PATCH", "DELETE"):
            folder_id = int(match[1])
            if method == "PATCH":
                data = self._body()
                if not data or set(data) - {"name", "color", "icon"}:
                    raise ValueError("收藏夹只接受名称、颜色和图标字段，且至少提供一个字段。")
                folder = self.server.store.update_folder(folder_id, **data)
            else:
                folder = self.server.store.delete_folder(folder_id)
            if not folder:
                raise APIError(404, "not_found", "此收藏夹不存在或已删除。")
            self._json({"ok": True} if method == "DELETE" else {"folder": folder})
        elif method == "GET" and path == "/api/discover":
            source = query.get("source", ["youtube"])[0]
            if source not in SOURCES:
                raise SourceError("未知视频平台。")
            result = self.server.resolver.discover(query.get("q", [""])[0], source,
                                                   download_sources=self.server.downloads.available_sources())
            saved = {item["url"]: item for item in self.server.store.list()["items"]}
            for item in result.get("items", []):
                bookmark = saved.get(item["url"])
                download = self.server.store.get_download(item["url"])
                item.update(saved=bool(bookmark), bookmark_id=bookmark["id"] if bookmark else None,
                            downloaded=bool(download), download=download, report_available=False)
            self._json(result)
        elif method == "POST" and path == "/api/library":
            data = self._body()
            confirmed = self.server.resolver.confirmed(data.get("url", "")) if data.get("verified") is True else None
            preview = self.server.resolver.youtube_preview(data.get("url", "")) if data.get("verified") is False else None
            metadata = confirmed or preview
            if metadata is not None:
                # Ignore client-supplied metadata even when only a public preview is available.
                data = {**data, **{key: metadata.get(key) for key in
                        ("title", "author", "thumbnail_url", "duration")}}
            item, created = self.server.store.save(data, confirmed_metadata=confirmed, youtube_preview=preview)
            self._json({"item": item, "created": created, "enriched": confirmed is not None}, 201 if created else 200)
        elif method == "POST" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/(?:resolve|reparse)", path)):
            if self._body():
                raise APIError(400, "invalid_input", "补全信息只接受已保存收藏的 ID，不接受额外链接或字段。")
            item_id = int(match[1])
            saved = self.server.store.get(item_id)
            if saved is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            try:
                metadata = self.server.resolver.resolve(saved["url"])
            except ToolError as exc:
                status = {"tool_missing": 503, "timed_out": 504, "unsupported_url": 422,
                          "cookie_missing": 503, "cookie_invalid": 503, "cookie_unreadable": 503, "douyin_missing": 503,
                          "douyin_start_failed": 503, "douyin_disabled": 503}.get(exc.code, 502)
                # Rechecking a saved link must give Discover the same verdict as a fresh lookup.
                verdict = discovery_failure({"url": saved["url"], "source": saved["source"]}, exc,
                                            self.server.downloads.available_sources())
                payload = {"error": {"code": exc.code, "message": str(exc)},
                           "discovery": {key: verdict[key] for key in ("status", "error_code", "message", "can_download")}}
                if exc.code == "youtube_bot_check":
                    item = (self.server.store.enrich(item_id, exc.preview, youtube_preview=True)
                            if exc.preview else self.server.store.get(item_id))
                    if item is None:
                        raise APIError(404, "not_found", "解析期间此收藏已被删除。")
                    payload["item"] = item
                self._json(payload, status)
                return
            item = self.server.store.enrich(item_id, metadata)
            if item is None:
                raise APIError(404, "not_found", "解析期间此收藏已被删除。")
            verdict = discovery_success(saved["source"], metadata, self.server.downloads.available_sources())
            self._json({"item": item, "missing_fields": metadata.get("missing_fields", []), "discovery": verdict})
        elif method == "POST" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/relink", path)):
            if query:
                raise APIError(400, "invalid_input", "重新关联文件不接受查询参数。")
            body = self._body()
            if set(body) - {"path"}:
                raise APIError(400, "invalid_input", "重新关联文件仅接受 path 参数。")
            item = self.server.store.relink_download(int(match[1]), body.get("path"))
            if item is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            self._json({"item": item})
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/thumbnail", path)):
            if query:
                raise APIError(400, "invalid_input", "封面只接受已保存收藏的 ID，不接受链接或查询参数。")
            item = self.server.store.get(int(match[1]), include_removed=True)
            if item is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            media_info = self.server.store.bookmark_download_media(item["id"], include_removed=True)
            fallback_media = media_info[2] if media_info else None
            if not item.get("thumbnail_url") and fallback_media is None:
                raise APIError(404, "thumbnail_missing", "此收藏暂无可用封面，请先补全信息。")
            try:
                if fallback_media is not None:
                    mime, image = self.server.thumbnails.get(item, fallback_media=fallback_media)
                else:
                    mime, image = self.server.thumbnails.get(item)
            except FakeIPOnly as exc:
                location = browser_thumbnail_url(item.get("thumbnail_url"))
                if location:
                    self._headers(302, "text/plain", 0, location=location)
                    return
                raise APIError(502, "thumbnail_unavailable", str(exc)) from exc
            except ThumbnailError as exc:
                raise APIError(502, "thumbnail_unavailable", str(exc)) from exc
            self._headers(200, mime, len(image))
            if self.command != "HEAD":
                self.wfile.write(image)
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/thumbnail/local", path)):
            if query:
                raise APIError(400, "invalid_input", "本地封面回退不接受查询参数。")
            item = self.server.store.get(int(match[1]), include_removed=True)
            if item is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            media_info = self.server.store.bookmark_download_media(item["id"], include_removed=True)
            if not media_info:
                raise APIError(404, "thumbnail_missing", "此收藏暂无已下载的本地视频。")
            try:
                mime, image = self.server.thumbnails.get_local(item, media_info[2])
            except ThumbnailError as exc:
                raise APIError(502, "thumbnail_unavailable", str(exc)) from exc
            self._headers(200, mime, len(image))
            if self.command != "HEAD":
                self.wfile.write(image)
        elif (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})", path)) and method in ("GET", "PATCH", "DELETE"):
            item_id = int(match[1])
            if method == "GET":
                item = self.server.store.get(item_id)
            elif method == "PATCH":
                item = self.server.store.update(item_id, self._body())
            else:
                body = self._body() if self.headers.get("Content-Length", "0") != "0" else {}
                token = body.get("video_token")
                if query or (body and (set(body) != {"video_token"} or not isinstance(token, str)
                                       or not re.fullmatch(r"[a-f0-9]{64}", token))):
                    raise APIError(400, "invalid_input", "请重新确认要移除的收藏和本地视频。")
                warnings = []
                self.server.pipeline.cancel_for_bookmark(item_id)
                self.server.analyzer.cancel_for_bookmark(item_id)
                self.server.preprocess.cancel_for_bookmark(item_id)
                self.server.transcribe.cancel_for_bookmark(item_id)
                item = self.server.store.delete(item_id, video_token=token, warnings=warnings)
            if not item:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            self._json({"ok": True, "warnings": warnings} if method == "DELETE" else {"item": item})
        elif method == "GET" and path == "/api/downloads":
            self._json({"tasks": self.server.downloads.list()})
        elif method == "POST" and path == "/api/downloads":
            data = self._body()
            try:
                task = self.server.downloads.start(data.get("url", ""), browser_cookies=data.get("browser_cookies"))
            except ToolError as exc:
                raise APIError(503, exc.code if exc.code.startswith("douyin_") else "download_unavailable", str(exc)) from exc
            self._json({"task": task}, 202)
        elif method == "POST" and (match := re.fullmatch(r"/api/downloads/([a-f0-9]{32})/cancel", path)):
            if self._body() or query:
                raise APIError(400, "invalid_request", "取消任务不接受额外参数。")
            task = self.server.downloads.cancel(match[1])
            if task is None:
                raise APIError(404, "not_found", "下载任务不存在。")
            self._json({"task": task})
        elif method == "GET" and (match := re.fullmatch(r"/api/downloads/([a-f0-9]{32})", path)):
            task = self.server.downloads.get(match[1])
            if not task:
                raise APIError(404, "not_found", "此下载任务不存在，或已记录的文件已移走。")
            self._json({"task": task})
        elif method == "POST" and (match := re.fullmatch(r"/api/downloads/([a-f0-9]{32})/open-(file|folder)", path)):
            if self._body() or query:
                raise APIError(400, "invalid_body", "打开操作不接受路径或其他参数。")
            if sys.platform not in ("win32", "darwin"):
                raise APIError(501, "open_unsupported", "仅支持 Windows 与 macOS 本机打开。")
            task = self.server.downloads.get(match[1])
            media = self.server.store.download_media_path(match[1]) if task and task["status"] == "completed" else None
            if media is None:
                raise APIError(404, "media_unavailable", "已完成的下载文件不存在或无法安全验证。")
            try:
                if sys.platform == "win32":
                    os.startfile(str(media if match[2] == "file" else media.parent))
                else:
                    open_cmd = ["/usr/bin/open", str(media)] if match[2] == "file" else ["/usr/bin/open", "-R", str(media)]
                    subprocess.run(
                        open_cmd,
                        check=True,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                    )
            except (OSError, subprocess.SubprocessError):
                raise APIError(500, "open_failed", "系统无法打开此媒体或文件夹，请检查本机默认应用与访问权限。") from None
            self._json({"ok": True})
        elif method == "POST" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/preprocess", path)):
            if query:
                raise APIError(400, "invalid_input", "视频预处理不接受查询参数。")
            data = self._body()
            allowed = {"detector", "max_keyframe_interval", "threshold", "force"}
            if set(data) - allowed:
                raise APIError(400, "invalid_input", "预处理参数仅支持 detector、max_keyframe_interval、threshold 和 force。")
            try:
                with self.server._coord_lock:
                    if self.server.local_ai.is_setup_busy():
                        raise PreprocessError("本地 AI 环境正在安装或修复，请等待完成后再执行镜头切分。", "busy")
                    task = self.server.preprocess.start(int(match[1]), **data)
            except PreprocessError as exc:
                status = {
                    "not_found": 404,
                    "media_not_downloaded": 409,
                    "busy": 409,
                    "tool_missing": 503,
                    "closing": 503,
                }.get(exc.code, 500)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json({"task": task}, 200 if task.get("reused") else 202)
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/preprocess", path)):
            if query:
                raise APIError(400, "invalid_input", "读取预处理结果不接受查询参数。")
            item_id = int(match[1])
            if self.server.store.get(item_id, include_removed=True) is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            analysis = self.server.store.get_preprocess(item_id)
            self._json({"bookmark_id": item_id, "preprocessed": analysis is not None, "analysis": analysis})
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/keyframes/([1-9][0-9]{0,15})", path)):
            report_id_param: int | None = None
            if query:
                if set(query) != {"report"} or len(query["report"]) != 1 or not re.fullmatch(r"[1-9][0-9]{0,15}", query["report"][0]):
                    raise APIError(400, "invalid_input", "关键帧读取仅支持可选的 report 正整数参数。")
                report_id_param = int(query["report"][0])
            found = self.server.store.get_keyframe_path(int(match[1]), int(match[2]), report_id=report_id_param)
            if found is None:
                raise APIError(404, "keyframe_missing", "关键帧不存在或磁盘文件已缺失。")
            frame_path, _ = found
            try:
                body = frame_path.read_bytes()
            except OSError:
                raise APIError(404, "keyframe_missing", "关键帧文件无法读取。") from None
            if not body or len(body) > 10 * 1024 * 1024 or _image_type(body) != "image/jpeg":
                raise APIError(502, "keyframe_invalid", "关键帧文件格式无效或已损坏。")
            self._headers(200, "image/jpeg", len(body))
            if self.command != "HEAD":
                self.wfile.write(body)
        elif method == "GET" and path == "/api/preprocess":
            self._json({"tasks": self.server.preprocess.list()})
        elif method == "POST" and (match := re.fullmatch(r"/api/preprocess/([a-f0-9]{32})/cancel", path)):
            if self._body() or query:
                raise APIError(400, "invalid_request", "取消预处理任务不接受额外参数。")
            task = self.server.preprocess.cancel(match[1])
            if task is None:
                raise APIError(404, "not_found", "预处理任务不存在。")
            self._json({"task": task})
        elif method == "GET" and (match := re.fullmatch(r"/api/preprocess/([a-f0-9]{32})", path)):
            task = self.server.preprocess.get(match[1])
            if task is None:
                raise APIError(404, "not_found", "预处理任务不存在。")
            self._json({"task": task})
        elif method == "POST" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/transcript", path)):
            if query:
                raise APIError(400, "invalid_input", "语音转录不接受查询参数。")
            data = self._body()
            allowed = {"mode", "model", "language", "force"}
            if set(data) - allowed:
                raise APIError(400, "invalid_input", "转录参数仅支持 mode、model、language 和 force。")
            try:
                with self.server._coord_lock:
                    if self.server.local_ai.is_setup_busy():
                        raise TranscribeError("本地 AI 环境正在安装或修复，请等待完成后再执行语音转录。", "busy")
                    task = self.server.transcribe.start(int(match[1]), **data)
            except TranscribeError as exc:
                status = {
                    "not_found": 404,
                    "media_not_downloaded": 409,
                    "busy": 409,
                    "tool_missing": 503,
                    "closing": 503,
                }.get(exc.code, 500)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json({"task": task}, 200 if task.get("reused") else 202)
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/transcript", path)):
            if query:
                raise APIError(400, "invalid_input", "读取转录结果不接受查询参数。")
            item_id = int(match[1])
            if self.server.store.get(item_id, include_removed=True) is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            transcript = self.server.store.get_transcript(item_id)
            self._json({"bookmark_id": item_id, "transcribed": transcript is not None, "transcript": transcript})
        elif method == "GET" and path == "/api/transcribe":
            self._json({"tasks": self.server.transcribe.list()})
        elif method == "POST" and (match := re.fullmatch(r"/api/transcribe/([a-f0-9]{32})/cancel", path)):
            if self._body() or query:
                raise APIError(400, "invalid_request", "取消转录任务不接受额外参数。")
            task = self.server.transcribe.cancel(match[1])
            if task is None:
                raise APIError(404, "not_found", "转录任务不存在。")
            self._json({"task": task})
        elif method == "GET" and (match := re.fullmatch(r"/api/transcribe/([a-f0-9]{32})", path)):
            task = self.server.transcribe.get(match[1])
            if task is None:
                raise APIError(404, "not_found", "转录任务不存在。")
            self._json({"task": task})
        elif method == "GET" and path == "/api/ai-providers":
            self._json(self.server.ai_providers.list())
        elif method == "POST" and path == "/api/ai-providers":
            self._json({"provider": self.server.ai_providers.create(self._body())}, 201)
        elif method == "POST" and path == "/api/ai-providers/models":
            if query:
                raise APIError(400, "invalid_request", "拉取模型列表不接受查询参数。")
            data = self._body()
            if not isinstance(data, dict):
                raise APIError(400, "invalid_input", "请求体必须是 JSON 对象。")
            allowed = {"provider_id", "base_url", "api_key", "model", "supports_vision"}
            unknown = sorted(set(data) - allowed)
            if unknown:
                raise APIError(400, "invalid_input", f"不支持的参数：{', '.join(unknown)}。")
            pid = data.get("provider_id")
            base_url = data.get("base_url")
            api_key = data.get("api_key")
            model = data.get("model", "")
            supports_vision = data.get("supports_vision", True)
            if pid is not None:
                if not isinstance(pid, str) or not re.fullmatch(r"[a-f0-9]{16,32}", pid):
                    raise APIError(400, "invalid_input", "provider_id 无效。")
                saved = self.server.ai_providers.get_secret(pid)
                if saved is None:
                    raise APIError(404, "not_found", "此模型配置不存在或已删除。")
                if not base_url:
                    base_url = saved["base_url"]
                if not api_key:
                    api_key = saved["api_key"]
                if not model:
                    model = saved["model"]
            try:
                result = list_models_for_draft(
                    base_url, api_key, model=model, supports_vision=bool(supports_vision),
                )
            except ProviderCallError as exc:
                status = {
                    "auth_failed": 401,
                    "insufficient_balance": 402,
                    "model_not_found": 404,
                    "rate_limited": 429,
                }.get(exc.code, 502)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json(result)
        elif method == "GET" and (match := re.fullmatch(r"/api/ai-providers/([a-f0-9]{16,32})/models", path)):
            if query:
                raise APIError(400, "invalid_request", "拉取模型列表不接受查询参数。")
            secret = self.server.ai_providers.get_secret(match[1])
            if secret is None:
                raise APIError(404, "not_found", "此模型配置不存在或已删除。")
            try:
                result = list_provider_models(secret)
            except ProviderCallError as exc:
                status = {
                    "auth_failed": 401,
                    "insufficient_balance": 402,
                    "model_not_found": 404,
                    "rate_limited": 429,
                }.get(exc.code, 502)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json(result)
        elif method == "POST" and (match := re.fullmatch(r"/api/ai-providers/([a-f0-9]{16,32})/test", path)):
            if self._body() or query:
                raise APIError(400, "invalid_request", "模型连通性测试不接受额外参数。")
            secret = self.server.ai_providers.get_secret(match[1])
            if secret is None:
                raise APIError(404, "not_found", "此模型配置不存在或已删除。")
            try:
                result = test_provider_connection(secret)
            except ProviderCallError as exc:
                status = {
                    "auth_failed": 401,
                    "insufficient_balance": 402,
                    "model_not_found": 404,
                    "rate_limited": 429,
                }.get(exc.code, 502)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json(result)
        elif (match := re.fullmatch(r"/api/ai-providers/([a-f0-9]{16,32})", path)) and method in ("PATCH", "DELETE"):
            pid = match[1]
            if method == "PATCH":
                updated = self.server.ai_providers.update(pid, self._body())
                if updated is None:
                    raise APIError(404, "not_found", "此模型配置不存在或已删除。")
                self._json({"provider": updated})
            else:
                if not self.server.ai_providers.delete(pid):
                    raise APIError(404, "not_found", "此模型配置不存在或已删除。")
                self._json({"ok": True})
        elif method == "POST" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/reports", path)):
            if query:
                raise APIError(400, "invalid_input", "创建分析报告不接受查询参数。")
            data = self._analysis_body()
            allowed = {
                "report_language", "provider_id", "vision_provider_id", "model", "vision_model", "vision_mode",
                "template", "thinking_enabled", "reasoning_effort", "temperature", "max_tokens",
                "prompt_focus", "max_frames", "reuse_vision_cache", "web_search",
            }
            if set(data) - allowed:
                raise APIError(400, "invalid_input", "分析参数包含不受支持的字段。")
            try:
                task = self.server.analyzer.start(int(match[1]), **data)
            except AnalyzeError as exc:
                status = {
                    "not_found": 404,
                    "artifacts_missing": 409,
                    "busy": 409,
                    "provider_missing": 422,
                    "vision_required": 422,
                    "closing": 503,
                }.get(exc.code, 500)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json({"task": task}, 202)
        elif method == "GET" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/reports", path)):
            if query:
                raise APIError(400, "invalid_input", "查询收藏报告不接受查询参数。")
            item_id = int(match[1])
            if self.server.store.get(item_id, include_removed=True) is None:
                raise APIError(404, "not_found", "此收藏不存在或已删除。")
            self._json({"bookmark_id": item_id, "reports": self.server.store.list_reports(bookmark_id=item_id)})
        elif method == "GET" and path == "/api/reports":
            raw_bid = query.get("bookmark_id", [""])[0]
            bid = None
            if raw_bid:
                if not re.fullmatch(r"[1-9][0-9]{0,15}", raw_bid):
                    raise APIError(400, "invalid_input", "bookmark_id 必须是正整数。")
                bid = int(raw_bid)
            self._json({"reports": self.server.store.list_reports(bookmark_id=bid, q=query.get("q", [""])[0])})
        elif method == "GET" and (match := re.fullmatch(r"/api/reports/([1-9][0-9]{0,15})/export", path)):
            unknown_keys = set(query) - {"format", "include_transcript"}
            if unknown_keys:
                raise APIError(400, "invalid_input", "导出参数仅支持 format 与 include_transcript。")
            rid = int(match[1])
            fmt = (query.get("format", ["md_zip"])[0] or "md_zip").strip().lower()
            raw_tr = (query.get("include_transcript", ["1"])[0] or "1").strip().lower()
            if raw_tr not in ("1", "0", "true", "false"):
                raise APIError(400, "invalid_input", "include_transcript 必须为 1、0、true 或 false。")
            include_transcript = raw_tr in ("1", "true")
            try:
                if fmt == "md":
                    exported = export_markdown_file(self.server.store, rid, include_transcript=include_transcript)
                elif fmt == "md_zip":
                    exported = export_markdown_zip(self.server.store, rid, include_transcript=include_transcript)
                elif fmt == "pdf":
                    exported = export_pdf_file(self.server.store, rid, include_transcript=include_transcript)
                else:
                    raise APIError(400, "invalid_input", "导出格式仅支持 md_zip、md 或 pdf。")
            except ExportError as exc:
                status = {
                    "not_found": 404,
                    "pdf_markdown_missing": 503,
                    "pdf_browser_missing": 503,
                    "pdf_timeout": 504,
                }.get(exc.code, 502)
                raise APIError(status, exc.code, str(exc)) from exc
            body = exported["bytes"]
            disposition = content_disposition_attachment(exported["filename"], exported["ascii_filename"])
            self._headers(200, exported["mime"], len(body), disposition=disposition)
            if self.command != "HEAD":
                self.wfile.write(body)
        elif (match := re.fullmatch(r"/api/reports/([1-9][0-9]{0,15})", path)) and method in ("GET", "DELETE"):
            rid = int(match[1])
            if method == "GET":
                report = self.server.store.get_report(rid)
                if report is None:
                    raise APIError(404, "not_found", "此分析报告不存在或已删除。")
                self._json({"report": report})
            else:
                warnings = []
                if not self.server.store.delete_report(rid, warnings=warnings):
                    raise APIError(404, "not_found", "此分析报告不存在或已删除。")
                self._json({"ok": True, "warnings": warnings})
        elif method == "GET" and path == "/api/analysis-jobs":
            self._json({"tasks": self.server.analyzer.list()})
        elif method == "POST" and (match := re.fullmatch(r"/api/analysis-jobs/([a-f0-9]{32})/cancel", path)):
            if self._body() or query:
                raise APIError(400, "invalid_request", "取消分析任务不接受额外参数。")
            task = self.server.analyzer.cancel(match[1])
            if task is None:
                raise APIError(404, "not_found", "分析任务不存在。")
            self._json({"task": task})
        elif method == "GET" and (match := re.fullmatch(r"/api/analysis-jobs/([a-f0-9]{32})", path)):
            task = self.server.analyzer.get(match[1])
            if task is None:
                raise APIError(404, "not_found", "分析任务不存在。")
            self._json({"task": task})
        elif method == "POST" and (match := re.fullmatch(r"/api/library/([1-9][0-9]{0,15})/analyze", path)):
            if query:
                raise APIError(400, "invalid_input", "深度分析不接受查询参数。")
            data = self._analysis_body()
            allowed = {
                "report_language", "provider_id", "vision_provider_id", "model", "vision_model", "vision_mode",
                "template", "thinking_enabled", "reasoning_effort", "temperature", "max_tokens",
                "detector", "max_keyframe_interval", "max_frame_width", "transcribe_mode", "transcribe_model", "transcribe_language",
                "prompt_focus", "max_frames", "force_preprocess", "force_transcribe", "reuse_vision_cache", "web_search",
            }
            if set(data) - allowed:
                raise APIError(400, "invalid_input", "深度分析包含不受支持的参数。")
            try:
                task = self.server.pipeline.start(int(match[1]), **data)
            except PipelineError as exc:
                status = {
                    "not_found": 404,
                    "media_not_downloaded": 409,
                    "busy": 409,
                    "provider_missing": 422,
                    "vision_required": 422,
                    "tool_missing": 503,
                    "closing": 503,
                }.get(exc.code, 500)
                raise APIError(status, exc.code, str(exc)) from exc
            self._json({"task": task}, 202)
        elif method == "GET" and path == "/api/pipeline":
            self._json({"tasks": self.server.pipeline.list()})
        elif method == "POST" and (match := re.fullmatch(r"/api/pipeline/([a-f0-9]{32})/cancel", path)):
            if self._body() or query:
                raise APIError(400, "invalid_request", "取消深度分析任务不接受额外参数。")
            task = self.server.pipeline.cancel(match[1])
            if task is None:
                raise APIError(404, "not_found", "深度分析任务不存在。")
            self._json({"task": task})
        elif method == "GET" and (match := re.fullmatch(r"/api/pipeline/([a-f0-9]{32})", path)):
            task = self.server.pipeline.get(match[1])
            if task is None:
                raise APIError(404, "not_found", "深度分析任务不存在。")
            self._json({"task": task})
        elif method == "POST" and path == "/api/analyze":
            self._body()
            raise APIError(501, "analysis_not_implemented", "深度分析尚未实现（下一阶段）。需要真实接入转录、关键帧与 AI 报告依赖；当前不会启动下载或生成分析。")
        else:
            raise APIError(404, "not_found", "接口不存在或请求方法不受支持。")

    def _static(self, path: str):
        if "\\" in path or "\x00" in path or any(part in ("..", ".") for part in path.split("/")):
            raise APIError(403, "invalid_path", "禁止访问此路径。")
        if self.server.ui == "legacy" and path.lstrip("/").split("/")[0] == "dist":
            # An incomplete build must not be reachable through the legacy root.
            raise APIError(403, "invalid_path", "React 构建未启用。")
        desktop = self.server.window_id and path == "/ft" + self.server.window_id
        if path == "/" or desktop:
            path = "/index.html"
        root = self.server.static_dir.resolve()
        target = (root / path.lstrip("/")).resolve()
        allowed_suffixes = {".html", ".css", ".js", ".svg", ".png", ".ico", ".woff2"}
        if not target.is_relative_to(root) or target.suffix.lower() not in allowed_suffixes:
            raise APIError(403, "invalid_path", "禁止访问此路径。")
        if not target.is_file() and path == "/favicon.ico":
            fallback_ico = (self.server.workspace / "assets/frametrace.ico").resolve()
            if fallback_ico.is_relative_to(self.server.workspace.resolve()) and fallback_ico.is_file():
                target = fallback_ico
        if not target.is_file():
            raise APIError(404, "not_found", "页面资源不存在。")
        body = target.read_bytes()
        if desktop:
            title = (f'<title>FrameTrace 帧迹 v{__version__} · by Panlus Jing</title>'
                     f'<meta name="frametrace-desktop" content="{self.server.window_id}">').encode("utf-8")
            body = re.sub(rb"<title>[^<]*</title>", title, body, count=1)
        mime = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if mime.startswith("text/"):
            mime += "; charset=utf-8"
        self._headers(200, mime, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)


def create_server(port: int = 8765, data_dir: str | Path | None = None, tool_path=AUTO_TOOL, ui: str = "auto") -> FrameTraceServer:
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("端口必须为 0–65535 的整数。")
    state = user_workspace(WORKSPACE)
    data = (Path(data_dir) if data_dir is not None else state / "data").resolve()
    if not data.is_relative_to(state) or (state != WORKSPACE and data != state / "data"):
        raise ValueError("数据目录必须位于 FrameTrace 工作区内。")
    if any(not (data / child).resolve().is_relative_to(state) for child in ("frametrace.db", "downloads", "analysis")):
        raise ValueError("数据库、下载和分析目录不得通过链接指向 FrameTrace 工作区外。")
    if tool_path is AUTO_TOOL:
        tool_path = find_yt_dlp(WORKSPACE)
    return FrameTraceServer(port, data, tool_path, ui=ui)


def main() -> int:
    parser = argparse.ArgumentParser(description="FrameTrace 帧迹 · by Panlus Jing · 本地视频研究资料库")
    parser.add_argument("--port", type=int, default=8765, help="本机监听端口（默认 8765）")
    parser.add_argument("--open", action="store_true", help="启动后打开本机浏览器")
    parser.add_argument("--ui", choices=("react", "legacy"), default="auto", help="指定前端；默认优先使用已验证 React 构建，否则使用 legacy")
    parser.add_argument("--cobalt", action="store_true", help="启动受管本地 Cobalt")
    parser.add_argument("--douyin-api", action="store_true", help="启动受管本地抖音解析服务（tools/douyin-api）")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1–65535 之间")
    try:
        server = create_server(args.port, ui=args.ui)
    except (OSError, ValueError, sqlite3.Error, SettingsError) as exc:
        print(f"FrameTrace 启动失败：{exc}\n请检查端口是否占用，或使用 --port 8766。", file=sys.stderr)
        return 1
    if args.cobalt:
        if not cobalt_installed(WORKSPACE):
            print("提示：未安装可选 Cobalt 侧车组件（已跳过；YouTube / Bilibili / MANA / 小红书等主流下载不受影响）。", flush=True)
        elif find_node(WORKSPACE) is None:
            print("提示：未检测到本机 Node.js，已跳过可选 Cobalt 侧车组件（主流平台下载不受影响）。", flush=True)
        else:
            try:
                server.downloads.cobalt = Cobalt.start(WORKSPACE)
                print(f"Cobalt 11.7.1: {server.downloads.cobalt.origin}", flush=True)
            except (OSError, ToolError) as exc:
                print(f"提示：可选 Cobalt 组件未能启动（{exc}），已自动跳过。", file=sys.stderr)
    if args.douyin_api:
        if not DouyinAPI.installed(WORKSPACE):
            server.resolver.douyin_state = server.downloads.douyin_state = "missing"
            print("提示：未安装可选抖音解析侧车组件（已跳过；其余 10 个平台正常可用）。", flush=True)
        else:
            try:
                douyin_client = DouyinAPI.start(WORKSPACE, cookie_file=server.data_dir / "douyin_cookie.txt")
                server.resolver.douyin_api = douyin_client
                server.downloads.douyin_api = douyin_client
                print(f"Douyin API: {douyin_client.origin}", flush=True)
            except (OSError, ToolError) as exc:
                server.resolver.douyin_state = server.downloads.douyin_state = "failed"
                print(f"提示：可选抖音解析组件未能启动（{exc}），已自动跳过。", file=sys.stderr)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Frontend: {server.ui}", flush=True)
    print(f"FrameTrace 帧迹 · by Panlus Jing · v{__version__}\n{url}\n数据保存在项目 data/ 目录。按 Ctrl+C 退出。", flush=True)
    if args.open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nFrameTrace 已停止。")
    finally:
        server.server_close()
        if server.downloads.cobalt:
            server.downloads.cobalt.close()
        if server.downloads.douyin_api:
            server.downloads.douyin_api.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
