"""Local appearance settings, custom download directory, and deferred preferences.

SettingsStore validates and persists path strings without creating or opening
directories; DownloadManager and LibraryStore consume `download_directory`.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
import uuid
from functools import cached_property
from pathlib import Path


def system_language() -> str:
    """Use the signed-in user's display language, independent of browser and region."""
    try:
        if sys.platform == "win32":
            import ctypes
            # PRIMARYLANGID covers Simplified and Traditional Chinese UI variants.
            ui = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "zh" if ui & 0x3ff == 0x04 else "en"
        if sys.platform == "darwin":
            # AppleLanguages is ordered. Do not select Chinese from a secondary preference.
            languages = subprocess.run(
                ["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                capture_output=True, check=True, timeout=1.5, encoding="utf-8",
            ).stdout
            first = re.match(r'^\s*\(\s*"?([a-zA-Z]+)(?=[-_"\s,)])', languages)
            if first and first.group(1).lower() == "zh":
                return "zh"
    except (OSError, AttributeError, ImportError, UnicodeError, subprocess.SubprocessError):
        pass
    return "en"


class SettingsError(Exception):
    """The local settings file cannot safely be read or replaced."""


def windows_directory(value: object) -> str:
    """Validate a drive-qualified Windows directory without accessing it."""
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError("目录必须是最多 1024 个字符的 Windows 绝对路径。")
    path = value.replace("/", "\\")
    if not re.match(r"^[A-Za-z]:\\", path) or any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ValueError("请填写带盘符的 Windows 绝对目录，例如 D:\\VideoReferences。")
    # Do not silently normalize traversal, device names, ADS or ambiguous names.
    tail = path[3:]
    if tail.endswith("\\"):
        tail = tail[:-1]
    components = tail.split("\\") if tail else []
    for part in components:
        if (not part or part in (".", "..") or part.endswith((".", " "))
                or any(c in '<>:"|?*' for c in part)
                or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])", part.split(".")[0].rstrip(" "))):
            raise ValueError("目录包含无效名称、保留设备名或路径跳转。")
    return path[0].upper() + ":\\" + "\\".join(components)


def posix_directory(value: object) -> str:
    """Validate a standard POSIX/macOS absolute directory without accessing it."""
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError("目录必须是最多 1024 个字符的绝对路径。")
    if not value.startswith("/") or value.startswith("//") or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("请填写以 / 开头的绝对目录，例如 /Users/name/Movies/FrameTrace。")
    tail = value[1:]
    if tail.endswith("/"):
        tail = tail[:-1]
    components = tail.split("/") if tail else []
    for part in components:
        if not part or part in (".", ".."):
            raise ValueError("目录包含无效名称或路径跳转。")
    return "/" + "/".join(components)


def local_directory(value: object) -> str:
    """Validate a platform-appropriate local absolute directory string."""
    return windows_directory(value) if os.name == "nt" else posix_directory(value)


class SettingsStore:
    """Atomic JSON persistence confined to an application's workspace data dir."""

    filename = "settings.json"

    def __init__(self, data_dir: Path, workspace: Path):
        self.workspace = Path(workspace).absolute()
        self.path = Path(data_dir).absolute() / self.filename
        self._lock = threading.RLock()
        # A manual selection is optional. Restoring download/appearance defaults
        # must not turn a system default into a choice or clear a user's choice.
        self.defaults = {
            "download_directory": str(Path(data_dir).absolute() / "downloads"),
            "report_directory": str(Path(data_dir).absolute() / "reports"),
            "download_quality": "best",
            "download_format": "editing_mp4",
            "subtitle_mode": "none",
            "subtitle_languages": "",
            "glow_enabled": True,
            "reduced_motion": False,
        }
        self._check_path(self.path)

    def _check_path(self, target: Path):
        try:
            relative = target.relative_to(self.workspace)
        except ValueError as exc:
            raise SettingsError("设置文件必须位于 FrameTrace 工作区内。") from exc
        if any(part in (".", "..") for part in relative.parts):
            raise SettingsError("设置文件路径无效。")
        current = self.workspace
        for component in (None, *relative.parts):
            if component is not None:
                current = current / component
            try:
                info = current.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise SettingsError("设置文件及目录不得使用符号链接或重解析点。")
            if current == target and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                raise SettingsError("设置文件必须是独立的普通文件。")

    def _validate(self, patch: object) -> dict:
        if not isinstance(patch, dict) or set(patch) - self.defaults.keys() - {"language"}:
            raise ValueError("设置只能包含已支持的字段。")
        result = dict(patch)
        for key, value in result.items():
            if key in ("download_directory", "report_directory"):
                result[key] = local_directory(value)
            elif key == "language":
                if value not in ("zh", "en"):
                    raise ValueError("界面语言必须是 zh 或 en。")
            elif key == "download_quality":
                if not isinstance(value, str) or value not in ("best", "1080p", "720p", "480p"):
                    raise ValueError("下载画质必须是 best、1080p、720p 或 480p。")
            elif key == "download_format":
                if not isinstance(value, str) or value not in ("original", "editing_mp4"):
                    raise ValueError("下载格式必须是原始音视频流或剪辑兼容 MP4。")
            elif key == "subtitle_mode":
                if not isinstance(value, str) or value not in ("none", "original", "auto"):
                    raise ValueError("字幕偏好必须是 none、original 或 auto。")
            elif key == "subtitle_languages":
                if not isinstance(value, str) or len(value) > 120:
                    raise ValueError("字幕语言最多 120 个字符。")
                languages = [item.strip() for item in value.split(",")] if value.strip() else []
                if len(languages) > 10 or any(not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language) for language in languages):
                    raise ValueError("字幕语言使用逗号分隔的语言代码，例如 zh-Hans,en；最多 10 项。")
                result[key] = ",".join(dict.fromkeys(languages))
            elif type(value) is not bool:
                raise ValueError("外观设置必须是布尔值。")
        return result

    def _read(self) -> dict:
        self._check_path(self.path)
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(16385)
        except FileNotFoundError:
            return dict(self.defaults)
        if len(raw) > 16384:
            raise SettingsError(f"设置文件超过大小限制，请检查 data/{self.filename}。")
        try:
            stored = json.loads(raw.decode("utf-8"))
            validated = self._validate(stored)
        except (ValueError, UnicodeDecodeError) as exc:
            raise SettingsError(f"设置文件内容无效，请检查 data/{self.filename}；原文件未被覆盖。") from exc
        return self.defaults | validated

    @cached_property
    def _system_language(self) -> str:
        # Other stores reuse atomic writes but provide their own responses.
        return system_language()

    def _response(self, settings: dict) -> dict:
        return {
            "settings": settings,
            "system_language": self._system_language,
            "defaults": dict(self.defaults),
            "capabilities": {"custom_output_paths": True, "download_preferences": True},
        }

    def language(self) -> str:
        with self._lock:
            try:
                return self._read().get("language") or self._system_language
            except (SettingsError, OSError, ValueError):
                return self._system_language

    def get(self) -> dict:
        with self._lock:
            try:
                return self._response(self._read())
            except OSError as exc:
                raise SettingsError("无法读取本地设置，请检查 data 目录权限。") from exc

    def update(self, patch: object) -> dict:
        # A stale 1.2.0 tab must never replace an existing application preference.
        migrate = isinstance(patch, dict) and set(patch) == {"migrate_language"}
        validated = self._validate({"language": patch["migrate_language"]} if migrate else patch)
        with self._lock:
            temporary = self.path.with_name(f".settings-{uuid.uuid4().hex}.tmp")
            try:
                settings = self._read()
                if migrate and "language" in settings:
                    return self._response(settings)
                settings.update(validated)
                self._check_path(self.path)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with temporary.open("xb") as stream:
                    stream.write((json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                # Windows may briefly deny replacing an otherwise writable settings file.
                for attempt in range(3):
                    self._check_path(self.path)
                    self._check_path(temporary)
                    try:
                        os.replace(temporary, self.path)
                        break
                    except PermissionError as exc:
                        if attempt == 2 or getattr(exc, "winerror", None) not in (5, 32):
                            raise
                        time.sleep(0.02)
                return self._response(settings)
            except OSError as exc:
                raise SettingsError("无法保存本地设置，请检查 data 目录权限。") from exc
            finally:
                try:
                    temporary.lstat()
                except FileNotFoundError:
                    pass
                else:
                    self._check_path(temporary)
                    temporary.unlink()


def desktop_language(data_dir: Path) -> str:
    """Read the same preference before the server starts, without writing defaults."""
    try:
        return SettingsStore(data_dir, data_dir.parent).language()
    except (SettingsError, OSError, ValueError):
        # The startup error dialog must also work when settings cannot be loaded.
        return system_language()
