"""FrameTrace client for the local Douyin API bridge (Evil0ctal/dtk)."""
from __future__ import annotations

import base64
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import tempfile

from .mac_app import user_workspace
from .tools import ToolError

BRIDGE_SERVICE = "frametrace-douyin-api"


class DouyinBridgeError(ToolError):
    """The local Douyin bridge failed to start or answer."""


def _bridge_error(doc: dict, status: int) -> ToolError:
    code = doc.get("code")
    if code not in ("unsupported_url", "unsupported_content", "timed_out", "cookie_missing",
                    "deleted", "restricted", "images_only",
                    "cookie_invalid", "cookie_unreadable", "public_unavailable", "no_stream", "network_error",
                    "size_out_of_range", "rate_limited", "download_failed", "internal_error"):
        code = "extraction_failed"
    message = doc.get("message")
    if not isinstance(message, str) or not message.strip():
        message = f"本机抖音解析服务返回 HTTP {status}。"
    return ToolError(message[:400], code)


class DouyinAPI:
    def __init__(self, process, port: int, token: str):
        self.process = process
        self.owner = None
        self.sandbox = None
        self.guest = False
        self.port = port
        self.token = token
        self.origin = f"http://127.0.0.1:{port}"

    def _conn(self, *, timeout: float = 25.0) -> http.client.HTTPConnection:
        if self.process is not None and self.process.poll() is not None:
            raise DouyinBridgeError("本机抖音解析服务已停止，请完全退出帧迹后重开。", "douyin_stopped")
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        headers = {
            "X-FrameTrace-Token": self.token,
            "Accept": "application/json",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _request_json(self, method: str, path: str, payload: dict | None = None, *, timeout: float = 25.0) -> dict:
        conn = self._conn(timeout=timeout)
        try:
            body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            conn.request(method, path, body=body, headers=self._headers(json_body=payload is not None))
            response = conn.getresponse()
            raw = response.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ToolError("本机抖音解析服务返回数据过大。")
            document = json.loads(raw.decode("utf-8"))
            if not isinstance(document, dict):
                raise ValueError("Invalid bridge response")
            if response.status != 200 or document.get("ok") is False:
                raise _bridge_error(document, response.status)
            return document
        except ToolError:
            raise
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            raise DouyinBridgeError("本机抖音解析服务请求失败或超时。") from None
        finally:
            conn.close()

    def health(self) -> dict:
        return self._request_json("GET", "/health", timeout=5.0)

    def expand(self, url: str) -> str:
        doc = self._request_json("POST", "/expand", {"url": url}, timeout=15.0)
        canonical = doc.get("canonical_url")
        if not isinstance(canonical, str) or not canonical.startswith("https://www.douyin.com/video/"):
            raise ToolError("抖音短链未能展开为有效的视频链接。")
        return canonical

    def resolve(self, url: str) -> dict:
        return self._request_json("POST", "/resolve", {"url": url}, timeout=80.0)

    def download(self, url: str, target: Path, tick, *, limit: int = 8 << 30, metadata: dict | None = None) -> Path:
        path = target / "media.mp4"
        payload = {"url": url}
        seen = set()
        while True:
            tick(0, None)
            conn = self._conn(timeout=100.0)
            try:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                conn.request("POST", "/download", body=body, headers=self._headers(json_body=True))
                with closing(conn.getresponse()) as response:
                    if response.status != 200:
                        raw = response.read(16 * 1024)
                        try:
                            doc = json.loads(raw.decode("utf-8"))
                        except ValueError:
                            doc = {}
                        if not isinstance(doc, dict):
                            doc = {}
                        if response.status != 502 or doc.get("code") != "download_failed" or not doc.get("retry"):
                            raise _bridge_error(doc, response.status)
                        key = doc["retry"]
                    else:
                        try:
                            self._save_media(response, path, tick, limit)
                        except http.client.IncompleteRead:
                            key = response.getheader("X-Douyin-Retry")
                        else:
                            self._read_metadata(response, metadata)
                            return path
                    if not isinstance(key, str) or not key or key in seen:
                        raise ToolError("抖音视频传输不完整。", "download_failed")
                    seen.add(key)
                    payload["retry"] = key
            except (OSError, ValueError, http.client.HTTPException):
                raise ToolError("抖音视频传输失败或超时。", "download_failed") from None
            finally:
                conn.close()

    @staticmethod
    def _read_metadata(response, metadata: dict | None) -> None:
        meta_b64 = response.getheader("X-Douyin-Meta")
        if metadata is not None and isinstance(meta_b64, str) and len(meta_b64) <= 8192:
            try:
                decoded = json.loads(base64.b64decode(meta_b64).decode("utf-8"))
                if isinstance(decoded, dict):
                    metadata.update(decoded)
            except ValueError:
                pass

    @staticmethod
    def _save_media(response, path: Path, tick, limit: int) -> None:
        raw_total = response.getheader("X-Douyin-Length") or response.getheader("Content-Length")
        total = int(raw_total) if raw_total is not None else None
        if total is None and not response.chunked:
            raise ToolError("抖音视频缺少可验证的传输长度。", "download_failed")
        if total is not None and not 0 < total <= limit:
            raise ToolError("媒体大小超出范围。", "size_out_of_range")
        size = 0
        stream = path.open("xb")
        try:
            with stream:
                while chunk := response.read1(256 * 1024):
                    size += len(chunk)
                    if size > (total or limit):
                        raise ToolError("媒体大小超出范围。", "size_out_of_range")
                    tick(size, total)
                    stream.write(chunk)
                if not size or (total is not None and size != total):
                    raise ToolError("抖音视频传输不完整。", "download_failed")
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def close(self) -> None:
        if self.owner:
            self.owner.close()
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=4)
        if self.sandbox:
            self.sandbox.cleanup()

    @staticmethod
    def installed(root: Path) -> bool:
        base = root / "tools/douyin-api"
        return (base / "src").is_dir() and ((base / "guest").is_dir() or (base / ".venv").is_dir())

    @staticmethod
    def _parse_pyvenv_cfg(cfg: Path) -> dict[str, str]:
        values: dict[str, str] = {}
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return values
        for line in text.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                values[k.strip().lower()] = v.strip()
        return values

    @classmethod
    def _venv_stale_hint(cls, venv_dir: Path) -> str | None:
        """Detect a .venv copied from another host or whose base Python was uninstalled."""
        if not venv_dir.is_dir():
            return None
        cfg = venv_dir / "pyvenv.cfg"
        values = cls._parse_pyvenv_cfg(cfg) if cfg.is_file() else {}
        if os.name == "nt":
            if values.get("executable") or values.get("home"):
                candidates: list[Path] = []
                if values.get("executable"):
                    candidates.append(Path(values["executable"]))
                if values.get("home"):
                    candidates.append(Path(values["home"]) / "python.exe")
                if not any(c.is_file() and c.name.lower() == "python.exe" for c in candidates):
                    return f"检测到 {venv_dir.name} 来自其他设备或原 Python 已失效（pyvenv.cfg 指向的解释器不存在），请在本机重新初始化该虚拟环境。"
        else:
            bin_py = venv_dir / "bin/python"
            bin_py3 = venv_dir / "bin/python3"
            if (bin_py.is_symlink() and not bin_py.exists()) or (bin_py3.is_symlink() and not bin_py3.exists()):
                return f"检测到 {venv_dir.name} 虚拟环境软链接已失效（可能从其他设备复制），请在本机重新运行初始化脚本重建该环境。"
            if values.get("home") and not Path(values["home"]).exists():
                return f"检测到 {venv_dir.name} 来自其他设备或原 Python 已失效（pyvenv.cfg 指向的路径不存在），请在本机重新运行初始化脚本重建该环境。"
        return None

    @classmethod
    def _resolve_venv_python(cls, venv_dir: Path) -> tuple[Path, list[Path]]:
        """Launch the real interpreter directly on Windows (avoid venvlauncher child PIDs) and discover POSIX site-packages."""
        if not venv_dir.is_dir():
            return venv_dir / ".venv_missing", []
        if cls._venv_stale_hint(venv_dir) is not None:
            return venv_dir / ".venv_stale_pyvenv_cfg", []
        if os.name == "nt":
            site_dir = venv_dir / "Lib/site-packages"
            site_paths = [site_dir.resolve()] if site_dir.is_dir() else []
            fallback = venv_dir / "Scripts/python.exe"
            cfg = venv_dir / "pyvenv.cfg"
            if cfg.is_file() and site_paths:
                values = cls._parse_pyvenv_cfg(cfg)
                candidates = []
                if values.get("executable"):
                    candidates.append(Path(values["executable"]))
                if values.get("home"):
                    candidates.append(Path(values["home"]) / "python.exe")
                for candidate in candidates:
                    if candidate.is_file() and candidate.name.lower() == "python.exe":
                        return candidate.resolve(), site_paths
            return fallback, site_paths

        site_paths = [
            p.resolve()
            for p in sorted((venv_dir / "lib").glob("python*/site-packages"), reverse=True)
            if p.is_dir()
        ]
        if not site_paths and (venv_dir / "lib/site-packages").is_dir():
            site_paths = [(venv_dir / "lib/site-packages").resolve()]
        for rel in ("bin/python", "bin/python3"):
            candidate = venv_dir / rel
            if candidate.is_file():
                return candidate, site_paths
        return venv_dir / "bin/python", site_paths

    @classmethod
    def start(cls, root: Path, *, cookie_file: Path | None = None) -> "DouyinAPI":
        root = Path(root).resolve()
        api_dir = root / "tools/douyin-api"
        venv_dir = api_dir / ".venv"
        guest = api_dir / "guest"
        if guest.is_dir():
            python_exe = root / ("runtime/python/python.exe" if os.name == "nt" else "runtime/python/bin/python3.12")
            extra_paths = [guest]
            if not all((guest / name).is_file() for name in (
                    "httpx/__init__.py", "wreq/__init__.py")):
                raise DouyinBridgeError("抖音组件不完整，请重新安装帧迹。", "tool_missing")
        else:
            python_exe, extra_paths = cls._resolve_venv_python(venv_dir)
        bridge = Path(__file__).resolve().with_name("douyin_bridge.py")
        if not python_exe.is_file():
            stale = cls._venv_stale_hint(venv_dir)
            if stale:
                raise DouyinBridgeError(f"tools/douyin-api/.venv 不可用：{stale}", "tool_missing")
            raise DouyinBridgeError("未检测到 tools/douyin-api/.venv，请先部署抖音解析依赖。", "tool_missing")
        if not bridge.is_file():
            raise DouyinBridgeError("未找到 frametrace/douyin_bridge.py。", "tool_missing")
        state = user_workspace(root)
        default_cookie = state / "data/douyin_cookie.txt"
        cookie_path = (cookie_file if cookie_file is not None else default_cookie).resolve()
        if not cookie_path.is_relative_to(state) or (state != root and cookie_path != default_cookie):
            raise DouyinBridgeError("抖音 Cookie 路径必须位于 FrameTrace 工作区内。")

        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        token = secrets.token_hex(32)
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATHEXT", "COMSPEC"}
        }
        py_paths = [str(api_dir / "src"), *(str(p) for p in extra_paths)]
        env.update(
            FRAMETRACE_DOUYIN_PORT=str(port),
            FRAMETRACE_DOUYIN_TOKEN=token,
            FRAMETRACE_DOUYIN_COOKIE_FILE=str(cookie_path),
            PYTHONNOUSERSITE="1",
            PYTHONPATH=os.pathsep.join(py_paths),
            PYTHONIOENCODING="utf-8",
        )
        sandbox = None
        if guest.is_dir():
            sandbox = tempfile.TemporaryDirectory(prefix="ft-dy-", ignore_cleanup_errors=True)
            home = sandbox.name
            env.update(HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home,
                       TMP=home, TEMP=home, TMPDIR=home, PYTHONUTF8="1")
        proc = subprocess.Popen(
            [str(python_exe), "-B", str(bridge)],
            cwd=api_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        client = cls(proc, port, token)
        client.sandbox = sandbox
        try:
            if os.name == "nt":
                from .downloads import WindowsProcessOwner

                client.owner = WindowsProcessOwner(proc)
            for _ in range(180 if guest.is_dir() else 80):
                if proc.poll() is not None:
                    break
                try:
                    info = client.health()
                    if info.get("ok") is True and info.get("service") == BRIDGE_SERVICE:
                        client.guest = info.get("guest") is True
                        if os.name == "nt":
                            rows = subprocess.check_output(["netstat", "-ano", "-p", "tcp"], timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).splitlines()
                            if any(
                                len(cols := row.split()) == 5
                                and cols[1] == f"127.0.0.1:{port}".encode()
                                and cols[-1] == str(proc.pid).encode()
                                for row in rows
                            ):
                                return client
                        else:
                            return client
                except (ToolError, subprocess.SubprocessError):
                    pass
                time.sleep(0.1)
            raise DouyinBridgeError("本机抖音解析服务启动或所有权校验失败。", "tool_missing")
        except BaseException:
            client.close()
            raise
