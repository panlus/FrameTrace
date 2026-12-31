"""Desktop zero-console launcher and system-tray supervisor for FrameTrace.

Features:
- Per-`data_dir` OS file lock + `data_id` verification: prevents cross-library confusion
  and concurrent startup races while focusing the running instance on repeat double-clicks.
- Authenticated loopback `--stop` command + Win32 process-exit verification for safe,
  graceful shutdown during Windows installer upgrades and uninstallation.
- Standalone chromeless desktop window via local Edge/Chrome `--app=http://127.0.0.1:<port>`
  with automatic fallback to the system default browser.
- System tray icon (`pystray` + `Pillow`, graceful headless fallback when absent) with
  "打开主界面 / 打开数据与日志目录 / 退出帧迹" and deterministic teardown of Cobalt & Douyin sidecars.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
from datetime import datetime
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import re
import webbrowser

# Inno extracts this new file before copying the application. Its stop-only
# entry point must work with the old embedded Python and no application imports.
if __package__:
    from . import __version__, mac_app
    from .cobalt import Cobalt, cobalt_installed, find_node
    from .douyin_api import DouyinAPI
    from .export_report import find_chromium_browser
    from .settings import SettingsError, desktop_language
    from .tools import ToolError
elif __name__ != "__main__" or "--stop" not in sys.argv:
    raise SystemExit(2)

WORKSPACE = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8765
MAX_LOG_BYTES = 256 * 1024
INSTANCE_FILENAME = ".launcher-instance.json"
LOCK_FILENAME = ".launcher.lock"

# Brand palette matching react-ui/src/cult-tailwind.css & BrandMark.tsx
BRAND_BG_RGB = (12, 17, 32, 255)       # #0c1120
BRAND_BORDER_RGB = (36, 52, 78, 255)   # subtle slate border
BRAND_BLUE_RGB = (86, 199, 255, 255)   # #56C7FF


def compute_data_id(data_dir: Path) -> str:
    """Deterministic non-sensitive identifier for a normalized data directory."""
    norm = str(Path(data_dir).resolve()).casefold()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def build_brand_icon_image(size: int = 256):
    """Render the exact FrameTrace `<BrandMark />` blue 'F' + underscore glyph via Pillow."""
    from PIL import Image, ImageDraw

    scale = 4
    canvas_px = size * scale
    img = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(1, round(canvas_px * 0.03))
    radius = round(canvas_px * 0.22)
    border_w = max(2, round(canvas_px * 0.02))
    draw.rounded_rectangle(
        [pad, pad, canvas_px - 1 - pad, canvas_px - 1 - pad],
        radius=radius,
        fill=BRAND_BG_RGB,
        outline=BRAND_BORDER_RGB,
        width=border_w,
    )

    def pt(x: float, y: float) -> tuple[int, int]:
        return (round(x / 40.0 * canvas_px), round(y / 40.0 * canvas_px))

    f_polygon = [
        pt(7, 6),
        pt(33, 6),
        pt(33, 14),
        pt(15, 14),
        pt(15, 21),
        pt(29, 21),
        pt(29, 29),
        pt(15, 29),
        pt(15, 34),
        pt(7, 34),
    ]
    draw.polygon(f_polygon, fill=BRAND_BLUE_RGB)
    x0, y0 = pt(27, 31)
    x1, y1 = pt(33, 34)
    draw.rectangle([x0, y0, x1, y1], fill=BRAND_BLUE_RGB)

    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
    return img.resize((size, size), resample=resample)


def write_brand_ico(target: Path) -> Path:
    """Generate a multi-resolution Windows `.ico` file for FrameTrace.exe and /favicon.ico."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    master = build_brand_icon_image(256)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(target, format="ICO", sizes=sizes)
    return target


def is_frametrace_alive(port: int, *, expected_data_id: str | None = None, timeout: float = 1.2) -> bool:
    """Return True iff `127.0.0.1:<port>/api/health` responds as a live FrameTrace server (for expected_data_id if given)."""
    if not isinstance(port, int) or not 1 <= port <= 65535:
        return False
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/api/health", headers={"Accept": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            return False
        raw = resp.read(32768)
        doc = json.loads(raw.decode("utf-8"))
        if not (isinstance(doc, dict) and doc.get("ok") is True and doc.get("app") == "FrameTrace"):
            return False
        if expected_data_id is not None:
            actual_id = doc.get("data_id")
            if actual_id != expected_data_id:
                return False
        return True
    except (OSError, http.client.HTTPException, ValueError, UnicodeDecodeError):
        return False
    finally:
        try:
            conn.close()
        except OSError:
            pass


def read_instance_marker(data_dir: Path) -> dict | None:
    marker = Path(data_dir) / INSTANCE_FILENAME
    try:
        if not marker.is_file() or marker.stat().st_size > 4096:
            return None
        doc = json.loads(marker.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def read_recorded_port(data_dir: Path) -> int | None:
    doc = read_instance_marker(data_dir)
    if not doc:
        return None
    port = doc.get("port")
    if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535:
        return port
    return None


def find_running_instance_port(preferred_port: int, data_dir: Path, *, expected_data_id: str | None = None) -> int | None:
    """Probe the recorded instance port and preferred port range for an active matching FrameTrace server."""
    target_id = expected_data_id or compute_data_id(data_dir)
    candidates: list[int] = []
    recorded = read_recorded_port(data_dir)
    if recorded is not None:
        candidates.append(recorded)
    if preferred_port not in candidates:
        candidates.append(preferred_port)
    for port in candidates:
        if is_frametrace_alive(port, expected_data_id=target_id):
            return port
    return None


class _DataDirLock:
    """OS kernel file lock per data_dir to serialize concurrent double-click startups."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / LOCK_FILENAME
        self._fh = None

    def try_acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        locking = False
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                if fh.tell() == 0 and self.path.stat().st_size == 0:
                    fh.write(b"L")
                    fh.flush()
                fh.seek(0)
                locking = True
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                locking = True
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fh = fh
            return True
        except OSError as exc:
            fh.close()
            if locking and exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                return False
            raise

    def release(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            fh.close()
        except OSError:
            pass


def _write_instance_marker(data_dir: Path, port: int, *, stop_token: str = "", activate_token: str = "") -> Path | None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        marker = data_dir / INSTANCE_FILENAME
        payload = {
            "port": port,
            "pid": os.getpid(),
            "data_id": compute_data_id(data_dir),
            "stop_token": stop_token,
            "activate_token": activate_token,
            "version": __version__,
            "started_at": datetime.now().isoformat(timespec="seconds"),
        }
        encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if os.name != "nt":
            tmp = marker.with_name(f".launcher-instance-{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
            os.chmod(tmp, 0o600)
            os.replace(tmp, marker)
        else:
            marker.write_bytes(encoded)
        return marker
    except OSError:
        return None


def _remove_instance_marker(marker: Path | None) -> None:
    if marker is None:
        return
    try:
        if marker.is_file():
            doc = json.loads(marker.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and doc.get("pid") == os.getpid():
                marker.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def _win32_query_process_image(pid: int) -> Path | None:
    """Return the verified executable path of `pid` on Windows, or None if not running / inaccessible."""
    if os.name != "nt" or not isinstance(pid, int) or pid <= 0:
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        exit_code = ctypes.c_ulong(0)
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) and exit_code.value != STILL_ACTIVE:
            return None
        buf_len = ctypes.c_ulong(2048)
        buf = ctypes.create_unicode_buffer(2048)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return None
        return Path(buf.value[: buf_len.value]).resolve()
    except OSError:
        return None
    finally:
        kernel32.CloseHandle(handle)


def _win32_wait_process_exit(pid: int, timeout: float) -> bool:
    if os.name != "nt" or not isinstance(pid, int) or pid <= 0:
        return True
    SYNCHRONIZE = 0x00100000
    WAIT_OBJECT_0 = 0x00000000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such process
    try:
        res = kernel32.WaitForSingleObject(handle, max(0, int(timeout * 1000)))
        return res == WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def _lock_free(data_dir: Path) -> bool:
    lock = _DataDirLock(data_dir)
    try:
        return lock.try_acquire()
    finally:
        lock.release()


# Allow for a pending window launch (5s), WM_CLOSE and HTTP drain, download
# cleanup (8s) and SQLite commit/reply (11s). A normal stop returns immediately.
def stop_running_instance(data_dir: Path, *, app_root: Path = WORKSPACE, timeout: float = 30.0) -> str:
    """Safely request graceful exit of the exact FrameTrace instance owning `data_dir`.

    Never sends blind signals to unverified PIDs.
    """
    data_dir = Path(data_dir).resolve()
    doc = read_instance_marker(data_dir)
    if not doc:
        if (data_dir / INSTANCE_FILENAME).exists():
            return "invalid_marker"
        return "no_marker" if _lock_free(data_dir) else "busy"

    target_data_id = compute_data_id(data_dir)
    recorded_id = doc.get("data_id")
    if isinstance(recorded_id, str) and recorded_id and recorded_id != target_data_id:
        return "mismatched_marker"

    port = doc.get("port")
    pid = doc.get("pid")
    stop_token = doc.get("stop_token")

    valid_pid = type(pid) is int and 0 < pid <= 0xffffffff
    if recorded_id != target_data_id:
        # 1.1.1 has neither a lock nor an authenticated shutdown endpoint.
        # A live marker is a reason to prompt, never authority to signal a PID.
        image = _win32_query_process_image(pid) if valid_pid else None
        if (is_frametrace_alive(port) or (image and image.parent == (app_root / "runtime/python").resolve())
                or (valid_pid and not image and not _win32_wait_process_exit(pid, 0))):
            return "manual_exit_required"
        return "stale_marker" if _lock_free(data_dir) else "busy"

    # Only authenticated loopback shutdown may change a running process.
    if (
        isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535
        and isinstance(stop_token, str) and stop_token
        and is_frametrace_alive(port, expected_data_id=target_data_id)
    ):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        sent = False
        try:
            conn.request(
                "POST",
                "/api/system/shutdown",
                body=b"{}",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "X-FrameTrace-Stop-Token": stop_token,
                },
            )
            resp = conn.getresponse()
            resp.read(4096)
            sent = resp.status == 200
        except (OSError, http.client.HTTPException):
            sent = False
        finally:
            try:
                conn.close()
            except OSError:
                pass

        if sent:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not is_frametrace_alive(port, expected_data_id=target_data_id, timeout=0.4):
                    break
                time.sleep(0.15)
            else:
                return "stop_timeout"
            if valid_pid and pid != os.getpid():
                if not _win32_wait_process_exit(pid, max(0.0, deadline - time.monotonic())):
                    return "stop_timeout"
            # In-process and non-Windows callers have no process wait. The
            # listener can already be down while a save still owns the lock.
            while not _lock_free(data_dir):
                if read_instance_marker(data_dir) not in (None, doc):
                    return "busy"
                if time.monotonic() >= deadline:
                    return "stop_timeout"
                time.sleep(0.1)
            return "stopped_gracefully"

    if not _lock_free(data_dir) or is_frametrace_alive(port):
        return "busy"
    if valid_pid and not _win32_wait_process_exit(pid, 0):
        return "untouched_unverified_pid"
    return "stale_marker"


def _window_app_id(hwnd: int) -> str:
    """Read PKEY_AppUserModel_ID through the shell's IPropertyStore (COM initialized by caller)."""
    import uuid

    iid = uuid.UUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99").bytes_le
    key = uuid.UUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3").bytes_le + (5).to_bytes(4, "little")
    ptr = ctypes.c_void_p
    store = ptr()
    if ctypes.windll.shell32.SHGetPropertyStoreForWindow(ptr(hwnd), iid, ctypes.byref(store)):
        return ""
    table = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ptr))).contents
    value = ctypes.create_string_buffer(32)  # PROPVARIANT, VT_LPWSTR data at offset 8
    try:
        get_value = ctypes.WINFUNCTYPE(ctypes.c_long, ptr, ptr, ptr)(table[5])
        if get_value(store, key, value) or ctypes.c_ushort.from_buffer(value).value != 31:
            return ""
        address = ptr.from_buffer(value, 8).value
        return ctypes.wstring_at(address) if address else ""
    finally:
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ptr)(table[2])(store)  # Release


def _matches_app_id(app_id: str, marker: str) -> bool:
    # Chromium uses host + path (not port/query) and may retain only the final
    # ten path characters. Ordinary tabs have a different AppUserModelID.
    if not marker or len(marker) != 10:
        return False
    for path in (marker, "/ft" + marker):
        key = "127.0.0.1_" + path
        if app_id.endswith("." + key) or ("." + key + ".") in app_id:
            return True
    return False


def _win32_app_window(marker: str, *, activate: bool = False, close: bool = False) -> bool:
    """Match a Chromium app HWND, even when its process hosts unrelated windows."""
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    for fn in (user.IsIconic, user.IsWindowVisible, user.SetForegroundWindow):
        fn.argtypes = [wintypes.HWND]
    text = ctypes.create_unicode_buffer(128)
    found = False

    @callback_type
    def visit(hwnd, _):
        nonlocal found
        if not user.IsWindowVisible(hwnd):
            return True
        if not user.GetClassNameW(hwnd, text, len(text)) or text.value != "Chrome_WidgetWin_1":
            return True
        if not _matches_app_id(_window_app_id(hwnd), marker):
            return True
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        image = _win32_query_process_image(pid.value)
        if not image or image.name.lower() not in {"chrome.exe", "msedge.exe", "chromium.exe"}:
            return True
        if close:
            if _matches_app_id(_window_app_id(hwnd), marker):
                found = bool(user.PostMessageW(hwnd, 0x0010, 0, 0))  # WM_CLOSE, never kill a browser
            return not found
        found = True
        if activate:
            if user.IsIconic(hwnd):
                user.ShowWindowAsync(hwnd, 9)
            user.SetForegroundWindow(hwnd)
        return False

    hr = ctypes.windll.ole32.CoInitializeEx(None, 2)
    try:
        user.EnumWindows(visit, 0)
    finally:
        if hr >= 0:
            ctypes.windll.ole32.CoUninitialize()
    return found


def _activate_existing(port: int, data_dir: Path) -> None:
    url = f"http://127.0.0.1:{port}/"
    record = read_instance_marker(data_dir) if sys.platform in ("win32", "darwin") else None
    if not record or record.get("port") != port or not record.get("activate_token"):
        open_app_window(url)  # Older launchers, server.py and other platforms.
        return
    if record.get("data_id") != compute_data_id(data_dir):
        return
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("POST", "/api/system/activate", body=b"{}", headers={
            "Content-Type": "application/json", "X-FrameTrace-Activate": record["activate_token"]})
        conn.getresponse().read(1024)
    except (OSError, http.client.HTTPException):
        # The owner may already be opening the window. Never race it with a second launch.
        pass
    finally:
        conn.close()


def open_app_window(url: str, *, browser_finder=None) -> str:
    """Open FrameTrace in a chromeless Chromium/Edge `--app` window, or fall back to default browser."""
    browser = (browser_finder or find_chromium_browser)()
    if browser is not None:
        cmd = [str(browser), f"--app={url}"]
        kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.Popen(cmd, **kwargs)
            return "app_window"
        except OSError:
            pass
    # A fallback tab must keep normal browser link handling.
    webbrowser.open(re.sub(r"/ft[0-9a-f]{10}$", "/", url))
    return "default_browser"


def open_local_folder(folder: Path) -> bool:
    """Open the data/logs directory in Windows Explorer or macOS Finder."""
    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(str(target))
            return True
        if sys.platform == "darwin":
            subprocess.Popen(
                ["/usr/bin/open", str(target)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
    except OSError:
        return False
    return False


def _show_error_dialog(title: str, message: str) -> bool:
    if sys.platform == "win32":
        try:
            return bool(ctypes.windll.user32.MessageBoxW(0, message, title, 0x00000010))
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            subprocess.run(
                [
                    "/usr/bin/osascript",
                    "-e",
                    "on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv) as critical\nend run",
                    "--",
                    title,
                    message,
                ],
                capture_output=True,
                timeout=30,
                check=True,
            )
            return True
        except Exception:
            pass
    try:
        if sys.stderr is not None:
            print(f"{title}: {message}", file=sys.stderr, flush=True)
    except OSError:
        pass
    return False


class _BoundedLogStream:
    """Safe UTF-8 file sink for pythonw.exe where sys.stdout / sys.stderr are None."""

    def __init__(self, log_path: Path):
        self.log_path = Path(log_path)
        self._lock = threading.Lock()
        self.encoding = "utf-8"

    def write(self, text: str) -> int:
        if not text:
            return 0
        raw = text.encode("utf-8", errors="replace")
        with self._lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                if self.log_path.is_file() and self.log_path.stat().st_size + len(raw) > MAX_LOG_BYTES:
                    tail = self.log_path.read_bytes()[-(MAX_LOG_BYTES // 2):]
                    self.log_path.write_bytes(tail)
                with self.log_path.open("ab") as fh:
                    fh.write(raw)
            except OSError:
                pass
        return len(text)

    def flush(self) -> None:
        return


def _ensure_stdio(data_dir: Path) -> _BoundedLogStream:
    sink = _BoundedLogStream(data_dir / "launcher.log")
    if sys.stdout is None:
        sys.stdout = sink  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = sink  # type: ignore[assignment]
    return sink


def _log(sink: _BoundedLogStream, line: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{stamp}] {line}\n"
    sink.write(formatted)
    try:
        if sys.stdout is not None and sys.stdout is not sink:
            sys.stdout.write(formatted)
            sys.stdout.flush()
    except OSError:
        pass


class DesktopSupervisor:
    """Owns the HTTP server, optional Cobalt/Douyin sidecars, and optional pystray loop."""

    def __init__(self, server, *, data_dir: Path, sink: _BoundedLogStream, data_lock: _DataDirLock | None = None):
        self.server = server
        self.data_dir = Path(data_dir)
        self.sink = sink
        self.data_lock = data_lock
        self.port: int = server.server_port
        self.url = f"http://127.0.0.1:{self.port}/"
        self.stop_token = secrets.token_hex(32)
        self.server.stop_token = self.stop_token
        self.server.on_shutdown_request = self.shutdown
        self._window_lock = threading.Lock()
        self._opening_until = 0.0
        self._app_started = False
        if sys.platform in ("win32", "darwin"):
            self.server.activate_token = secrets.token_hex(32)
            self.server.on_activate_request = self.open_window
            self.server.window_id = secrets.token_hex(5)
        self.marker: Path | None = None
        self.tray_icon = None
        self._language = self.server.settings.language()
        self._language_lock = threading.Lock()
        self.server.on_language_change = self._language_changed
        self._stop_lock = threading.Lock()
        self._stopped = threading.Event()
        self._server_thread = threading.Thread(
            target=self._serve,
            name="frametrace-http-server",
            daemon=True,
        )

    def language(self) -> str:
        return self._language

    def _tray_title(self) -> str:
        name = "FrameTrace 帧迹" if self.language() == "zh" else "FrameTrace"
        return f"{name} v{__version__} (127.0.0.1:{self.port})"

    def _language_changed(self) -> None:
        # Concurrent PATCH handlers can finish out of order. Read the latest commit.
        try:
            with self._language_lock:
                language = self.server.settings.language()
                if language == self._language or self._stopped.is_set():
                    return
                self._language = language
                if self.tray_icon is not None:
                    self._tray_call(self._refresh_tray)
        except Exception as exc:
            # The preference is already saved, even if the native tray is unavailable.
            _log(self.sink, f"Tray language update failed ({type(exc).__name__}).")

    @staticmethod
    def _tray_call(action, *args) -> None:
        # pystray runs setup on a worker. AppKit owns the status item on the main thread.
        if sys.platform == "darwin" and threading.current_thread() is not threading.main_thread():
            from PyObjCTools.AppHelper import callAfter
            callAfter(action, *args)
        else:
            action(*args)

    def _refresh_tray(self) -> None:
        icon = self.tray_icon
        if icon is not None and not self._stopped.is_set():
            icon.title = self._tray_title()
            icon.update_menu()

    def open_window(self) -> str:
        if os.name != "nt":
            return open_app_window(self.url + ("ft" + self.server.window_id if sys.platform == "darwin" else ""))
        with self._window_lock:
            if self._stopped.is_set():
                return "stopped"
            marker = self.server.window_id
            if _win32_app_window(marker, activate=True):
                self._opening_until = 0
                return "existing"
            if time.monotonic() < self._opening_until:
                return "opening"
            mode = open_app_window(self.url + "ft" + marker)
            self._app_started = mode == "app_window"
            # Popen may return long before Chromium creates an HWND, or exit
            # immediately after forwarding the URL to a different process.
            self._opening_until = time.monotonic() + (20 if mode == "app_window" else 2)
            if mode == "app_window":
                threading.Thread(target=self._watch_open, args=(marker, self._opening_until),
                                 daemon=True, name="frametrace-window").start()
            return mode

    def _watch_open(self, marker: str, deadline: float) -> None:
        while time.monotonic() < deadline and not self._stopped.wait(0.1):
            with self._window_lock:
                if deadline != self._opening_until:
                    return
                if _win32_app_window(marker, activate=False):
                    self._opening_until = 0
                    return

    def _close_app_window(self) -> None:
        with self._window_lock:
            if not self._app_started:
                return
            # Keep HTTP alive briefly for a launch racing with tray exit.
            deadline = min(self._opening_until, time.monotonic() + 5)
            self._opening_until = 0
            self._app_started = False
            while not _win32_app_window(self.server.window_id, close=True):
                if time.monotonic() >= deadline:
                    return
                time.sleep(0.1)
        # PostMessageW only queued WM_CLOSE. Keep accepting pagehide/keepalive
        # requests briefly, only when we actually asked an app window to close.
        time.sleep(0.5)

    def _serve(self) -> None:
        try:
            self.server.serve_forever(poll_interval=0.25)
        except Exception as exc:
            _log(self.sink, f"HTTP server loop exited unexpectedly: {type(exc).__name__}")
        finally:
            self._stopped.set()

    def start_sidecars(self, *, enable_cobalt: bool = True, enable_douyin: bool = True, workspace: Path = WORKSPACE) -> None:
        if enable_cobalt:
            if not cobalt_installed(workspace):
                _log(self.sink, "可选 Cobalt 侧车未安装，已跳过（主流平台下载不受影响）。")
            elif find_node(workspace) is None:
                _log(self.sink, "未检测到 Node.js 运行时，已跳过可选 Cobalt 侧车。")
            else:
                try:
                    self.server.downloads.cobalt = Cobalt.start(workspace)
                    _log(self.sink, f"Cobalt 11.7.1 已就绪: {self.server.downloads.cobalt.origin}")
                except (OSError, ToolError) as exc:
                    _log(self.sink, f"可选 Cobalt 侧车未就绪（{exc}），已自动跳过。")

        if enable_douyin:
            if not DouyinAPI.installed(workspace):
                self.server.resolver.douyin_state = self.server.downloads.douyin_state = "missing"
                _log(self.sink, "可选抖音解析侧车未安装，已跳过（其余 10 个平台正常可用）。")
            else:
                try:
                    douyin_client = DouyinAPI.start(workspace, cookie_file=self.data_dir / "douyin_cookie.txt")
                    self.server.resolver.douyin_api = douyin_client
                    self.server.downloads.douyin_api = douyin_client
                    _log(self.sink, f"Douyin API 已就绪: {douyin_client.origin}")
                except (OSError, ToolError) as exc:
                    self.server.resolver.douyin_state = self.server.downloads.douyin_state = "failed"
                    _log(self.sink, f"可选抖音解析侧车未就绪（{exc}），已自动跳过。")

    def start_http(self) -> None:
        self.marker = _write_instance_marker(self.data_dir, self.port, stop_token=self.stop_token,
                                             activate_token=self.server.activate_token)
        self._server_thread.start()
        _log(self.sink, f"FrameTrace v{__version__} 已启动: {self.url} (UI={self.server.ui})")

    def shutdown(self) -> None:
        with self._stop_lock:
            if self._stopped.is_set() and self.marker is None and self.data_lock is None:
                return
            self._stopped.set()
            _log(self.sink, "正在退出 FrameTrace 并清理后台子进程...")
            icon = self.tray_icon
            self.tray_icon = None
            if icon is not None:
                try:
                    self._tray_call(icon.stop)
                except Exception:
                    pass
            if os.name == "nt":
                try:
                    self._close_app_window()
                except OSError:
                    _log(self.sink, "未能确认应用窗口，已保留浏览器窗口。")
            try:
                if self._server_thread.is_alive():
                    self.server.shutdown()
            except Exception:
                pass
            try:
                self.server.server_close()
            except Exception:
                pass
            if getattr(self.server.downloads, "cobalt", None):
                try:
                    self.server.downloads.cobalt.close()
                except Exception:
                    pass
                self.server.downloads.cobalt = None
            if getattr(self.server.downloads, "douyin_api", None):
                try:
                    self.server.downloads.douyin_api.close()
                except Exception:
                    pass
                self.server.downloads.douyin_api = None
                self.server.resolver.douyin_api = None
            _remove_instance_marker(self.marker)
            self.marker = None
            if self.data_lock is not None:
                self.data_lock.release()
                self.data_lock = None
            _log(self.sink, "FrameTrace 已干净退出。")

    def run_tray_or_wait(self, *, enable_tray: bool = True, open_on_start: bool = True) -> None:
        pystray_mod = None
        tray_image = None
        if enable_tray:
            try:
                import pystray as _pystray
                tray_image = build_brand_icon_image(64)
                pystray_mod = _pystray
            except Exception as exc:
                _log(self.sink, f"系统托盘模块不可用（{type(exc).__name__}），已降级为后台常驻模式。")

        if pystray_mod is not None and tray_image is not None:
            extra = mac_app.menu_items(pystray_mod, self) if mac_app.is_bundle(WORKSPACE) else ()
            menu = pystray_mod.Menu(
                pystray_mod.MenuItem(
                    lambda item: "打开主界面" if self.language() == "zh" else "Open FrameTrace",
                    lambda _icon, _item: self.open_window(),
                    default=True,
                ),
                pystray_mod.MenuItem(
                    lambda item: "打开数据与日志目录" if self.language() == "zh" else "Open Data and Logs Folder",
                    lambda _icon, _item: open_local_folder(self.data_dir),
                ),
                *extra,
                pystray_mod.Menu.SEPARATOR,
                pystray_mod.MenuItem(
                    lambda item: "退出帧迹" if self.language() == "zh" else "Quit FrameTrace",
                    lambda _icon, _item: threading.Thread(target=self.shutdown, daemon=True).start(),
                ),
            )
            icon = pystray_mod.Icon(
                "FrameTrace",
                tray_image,
                self._tray_title(),
                menu,
            )

            def _show_tray(ready_icon) -> None:
                with self._stop_lock:
                    if self._stopped.is_set():
                        ready_icon.stop()
                        return
                    self.tray_icon = ready_icon
                    ready_icon.visible = True
                    if ready_icon.title != self._tray_title():
                        self._refresh_tray()

            def _on_ready(ready_icon) -> None:
                self._tray_call(_show_tray, ready_icon)
                if open_on_start:
                    time.sleep(0.15)
                    if self._stopped.is_set():
                        return
                    mode = self.open_window()
                    _log(self.sink, f"已唤起主界面窗口 ({mode})。")

            icon.run(setup=_on_ready)
            return

        if open_on_start:
            mode = self.open_window()
            _log(self.sink, f"已唤起主界面窗口 ({mode})。")
        while not self._stopped.is_set():
            self._stopped.wait(0.5)


def _bind_server_with_fallback(preferred_port: int, *, explicit_port: bool, data_dir: Path, ui: str):
    import server as server_mod

    ports = [preferred_port] if explicit_port else [preferred_port, *range(preferred_port + 1, preferred_port + 11)]
    last_exc: Exception | None = None
    for candidate in ports:
        try:
            return server_mod.create_server(candidate, data_dir=data_dir, ui=ui)
        except OSError as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    raise OSError("无法绑定本机回环端口。")


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Panlus.FrameTrace.Desktop.1")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="FrameTrace 帧迹 · 桌面无黑框启动器与系统托盘")
    parser.add_argument("--port", type=int, default=None, help="本机监听端口（默认 8765，占用时自动顺延）")
    parser.add_argument("--no-open", action="store_true", help="启动后不自动弹出主界面窗口")
    parser.add_argument("--no-tray", action="store_true", help="禁用系统托盘图标")
    parser.add_argument("--no-cobalt", action="store_true", help="不尝试启动可选 Cobalt 侧车")
    parser.add_argument("--no-douyin-api", action="store_true", help="不尝试启动可选抖音解析侧车")
    parser.add_argument("--ui", choices=("auto", "react", "legacy"), default="auto", help="前端界面模式")
    parser.add_argument("--data-dir", type=str, default=None, help="工作区内的数据目录（默认 data/）")
    parser.add_argument("--stop", action="store_true", help="安全验证并优雅停止当前数据目录对应的运行中实例")
    parser.add_argument("--write-icon", type=str, default=None, help="仅生成品牌 .ico 图标文件并退出")
    args = parser.parse_args(argv)

    if args.write_icon:
        out = write_brand_ico(Path(args.write_icon))
        print(f"Wrote icon: {out}")
        return 0

    data_dir = (Path(args.data_dir) if args.data_dir else WORKSPACE / "data").resolve()
    if args.stop:
        try:
            result = stop_running_instance(data_dir, app_root=data_dir.parent)
        except OSError:
            return 4
        return 0 if result in ("no_marker", "stale_marker", "stopped_gracefully") else 3

    def startup_error(zh: str, en: str) -> None:
        if desktop_language(data_dir) == "zh":
            shown = _show_error_dialog("FrameTrace 启动失败", zh)
        else:
            shown = _show_error_dialog("FrameTrace could not start", en)
        if not shown and mac_app.is_bundle(WORKSPACE):
            # Let the native bootstrap show its fallback instead of suppressing both alerts.
            raise RuntimeError("Could not display the startup error")

    explicit_port = args.port is not None
    preferred_port = args.port if args.port is not None else DEFAULT_PORT
    if not 1 <= preferred_port <= 65535:
        startup_error("端口号必须在 1–65535 之间。", "The port must be between 1 and 65535.")
        return 2

    sink = _ensure_stdio(data_dir)
    target_data_id = compute_data_id(data_dir)

    # Fast check if a healthy instance for THIS exact data_dir is already answering
    existing_port = find_running_instance_port(preferred_port, data_dir, expected_data_id=target_data_id)
    if existing_port is not None:
        url = f"http://127.0.0.1:{existing_port}/"
        _log(sink, f"检测到已有运行中的 FrameTrace 实例 ({url})，直接唤起界面。")
        if not args.no_open:
            _activate_existing(existing_port, data_dir)
        return 0

    # Acquire per-data_dir OS lock so rapid double-clicks wait for the first instance instead of spawning two servers
    data_lock = _DataDirLock(data_dir)
    try:
        if not data_lock.try_acquire():
            wait_deadline = time.monotonic() + 8.0
            while time.monotonic() < wait_deadline:
                existing_port = find_running_instance_port(preferred_port, data_dir, expected_data_id=target_data_id)
                if existing_port is not None:
                    url = f"http://127.0.0.1:{existing_port}/"
                    _log(sink, f"等待首个实例启动完成 ({url})，直接唤起界面。")
                    if not args.no_open:
                        _activate_existing(existing_port, data_dir)
                    return 0
                if data_lock.try_acquire():
                    break
                time.sleep(0.15)
            else:
                _log(sink, "同一数据目录已有另一 FrameTrace 实例正在初始化中，本次重复启动已忽略。")
                return 0
    except OSError as exc:
        startup_error(
            f"无法写入数据目录或创建启动锁，请检查目录权限。\n{data_dir}\n{exc}",
            f"Cannot write to the data folder or create the startup lock. Check folder permissions.\n{data_dir}\n{exc}",
        )
        return 4

    try:
        srv = _bind_server_with_fallback(
            preferred_port,
            explicit_port=explicit_port,
            data_dir=data_dir,
            ui=args.ui,
        )
    except (OSError, ValueError, sqlite3.Error, SettingsError) as exc:
        data_lock.release()
        msg = f"FrameTrace 无法启动本地服务：{exc}"
        _log(sink, msg)
        detail = ("Check settings.json and folder permissions." if isinstance(exc, SettingsError)
                  else "Check the port and data folder permissions.")
        startup_error(msg, f"Could not start the local service. {detail}\n{sink.log_path}")
        return 1

    supervisor = DesktopSupervisor(srv, data_dir=data_dir, sink=sink, data_lock=data_lock)

    def _handle_signal(_signum, _frame) -> None:
        threading.Thread(target=supervisor.shutdown, daemon=True).start()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except (OSError, ValueError):
                pass

    pdf_log = logging.getLogger("frametrace.export_report")
    previous = pdf_log.level, pdf_log.propagate
    handler = logging.StreamHandler(sink)
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s"))
    pdf_log.setLevel(logging.INFO)
    pdf_log.propagate = False
    pdf_log.addHandler(handler)
    try:
        supervisor.start_sidecars(
            enable_cobalt=not args.no_cobalt,
            enable_douyin=not args.no_douyin_api,
            workspace=WORKSPACE,
        )
        supervisor.start_http()
        supervisor.run_tray_or_wait(
            enable_tray=not args.no_tray,
            open_on_start=not args.no_open,
        )
    except KeyboardInterrupt:
        pass
    finally:
        supervisor.shutdown()
        pdf_log.removeHandler(handler)
        pdf_log.setLevel(previous[0])
        pdf_log.propagate = previous[1]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
