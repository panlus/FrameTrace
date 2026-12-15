"""Isolated Windows & macOS native folder/file picker using Python stdlib / OS native tools.

Windows spawns a short-lived tkinter child process so Tcl/Tk owns its STA thread;
macOS invokes /usr/bin/osascript (`choose folder` / `choose file`) with argv passing.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from .download_files import MEDIA
from .settings import local_directory

_PICKER_SCRIPT = r"""
import ctypes
import json
import sys
import tkinter as tk
from tkinter import filedialog

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

mode = sys.argv[1]
title = sys.argv[2]
initial_dir = sys.argv[3] or None
ext_pattern = sys.argv[4]

root = tk.Tk()
root.withdraw()
try:
    root.attributes("-topmost", True)
except Exception:
    pass
root.update_idletasks()

kwargs = {"parent": root, "title": title}
if initial_dir:
    kwargs["initialdir"] = initial_dir

if mode == "directory":
    chosen = filedialog.askdirectory(**kwargs)
else:
    chosen = filedialog.askopenfilename(
        filetypes=[("视频文件", ext_pattern), ("所有文件", "*.*")],
        **kwargs,
    )

root.destroy()
sys.stdout.write("FRAMETRACE_PICKER:" + json.dumps({"path": chosen or None}, ensure_ascii=True) + "\n")
sys.stdout.flush()
"""

_MARKER = "FRAMETRACE_PICKER:"

_MACOS_FOLDER_APPLESCRIPT = """
on run argv
    set promptText to item 1 of argv
    set initDir to item 2 of argv
    set chosen to missing value
    if initDir is not "" then
        try
            set defLoc to (POSIX file initDir as alias)
            set chosen to choose folder with prompt promptText default location defLoc
        on error errMsg number errNum
            if errNum is -128 then
                return ""
            end if
        end try
    end if
    if chosen is missing value then
        try
            set chosen to choose folder with prompt promptText
        on error errMsg number errNum
            if errNum is -128 then
                return ""
            end if
            error errMsg number errNum
        end try
    end if
    return POSIX path of chosen
end run
"""

_MACOS_FILE_APPLESCRIPT = """
on run argv
    set promptText to item 1 of argv
    set initDir to item 2 of argv
    set allowedTypes to items 3 thru -1 of argv
    set chosen to missing value
    if initDir is not "" then
        try
            set defLoc to (POSIX file initDir as alias)
            set chosen to choose file with prompt promptText default location defLoc of type allowedTypes
        on error errMsg number errNum
            if errNum is -128 then
                return ""
            end if
        end try
    end if
    if chosen is missing value then
        try
            set chosen to choose file with prompt promptText of type allowedTypes
        on error errMsg number errNum
            if errNum is -128 then
                return ""
            end if
            error errMsg number errNum
        end try
    end if
    return POSIX path of chosen
end run
"""


class DialogError(Exception):
    """Native picker failed or is unavailable on this platform."""


def _safe_initial_dir(initial_dir: str | Path | None) -> str:
    if not initial_dir:
        return ""
    try:
        candidate = Path(str(initial_dir).strip())
        if candidate.is_absolute() and candidate.is_dir():
            return str(candidate)
    except OSError:
        pass
    return ""


def _run_macos_picker(mode: str, *, title: str, initial_dir: str | Path | None = None, timeout: float = 300.0) -> str | None:
    safe_init = _safe_initial_dir(initial_dir)
    if mode == "directory":
        cmd = ["/usr/bin/osascript", "-e", _MACOS_FOLDER_APPLESCRIPT, "--", title, safe_init]
    else:
        media_types = [ext.lstrip(".") for ext in sorted(MEDIA)] + ["public.movie", "public.video"]
        cmd = ["/usr/bin/osascript", "-e", _MACOS_FILE_APPLESCRIPT, "--", title, safe_init, *media_types]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise DialogError("文件选择框等待超时，请重试。") from exc
    except OSError as exc:
        raise DialogError("无法启动 macOS 原生文件选择框。") from exc
    if proc.returncode != 0:
        raise DialogError("本机文件选择框启动失败，请直接手动输入路径。")
    raw = (proc.stdout or "").strip()
    return raw or None


def _run_picker(mode: str, *, title: str, initial_dir: str | Path | None = None, timeout: float = 300.0) -> str | None:
    if sys.platform == "darwin":
        return _run_macos_picker(mode, title=title, initial_dir=initial_dir, timeout=timeout)
    if sys.platform != "win32":
        raise DialogError("仅支持 Windows 与 macOS 本机目录与文件选择框。")
    ext_pattern = " ".join(f"*{ext}" for ext in sorted(MEDIA))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", _PICKER_SCRIPT, mode, title, _safe_initial_dir(initial_dir), ext_pattern],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired as exc:
        raise DialogError("文件选择框等待超时，请重试。") from exc
    except OSError as exc:
        raise DialogError("无法启动本机文件选择框。") from exc
    if proc.returncode != 0:
        raise DialogError("本机文件选择框启动失败，请直接手动输入路径。")
    marker_line = None
    for line in reversed((proc.stdout or "").splitlines()):
        idx = line.find(_MARKER)
        if idx != -1:
            marker_line = line[idx + len(_MARKER):].strip()
            break
    if marker_line is None:
        return None
    try:
        payload = json.loads(marker_line)
    except ValueError as exc:
        raise DialogError("无法解析本机文件选择框返回结果。") from exc
    raw = payload.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw.strip()


def pick_directory(initial_dir: str | Path | None = None, *, title: str = "选择视频下载目录") -> str | None:
    raw = _run_picker("directory", title=title, initial_dir=initial_dir)
    if raw is None:
        return None
    return local_directory(raw)


def pick_media_file(initial_dir: str | Path | None = None, *, title: str = "选择要重新关联的本地视频文件") -> str | None:
    raw = _run_picker("file", title=title, initial_dir=initial_dir)
    if raw is None:
        return None
    return str(Path(raw))
