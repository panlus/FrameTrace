"""Shared final-file validation and non-overwriting, same-volume publication."""
import os
import re
import unicodedata
from pathlib import Path

MEDIA = {'.mp4', '.mkv', '.webm', '.mov', '.flv', '.avi', '.m4v', '.ogv', '.ts'}
DEVICE = re.compile(r'^(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\.|$)', re.I)
TEMP = re.compile(r'\.(?:f[\w-]+|temp|part|ytdl|tmp)(?:\.|$)', re.I)


def safe_basename(name):
    return (isinstance(name, str) and bool(name) and name not in ('.', '..')
            and name == name.rstrip(' .') and not DEVICE.match(name)
            and not any(c in '<>:"/\\|?*' or unicodedata.category(c).startswith('C') for c in name)
            and len(name.encode('utf-16-le')) // 2 <= 255)


def checked_path(path):
    """Reject links on every ancestor, including junctions within the same root."""
    path = Path(path).absolute()
    if path.resolve() != path or any(
        p.is_symlink() or getattr(p, 'is_junction', lambda: False)()
        for p in (path, *path.parents)
    ):
        raise ValueError('Unsafe linked download path')
    return path


def media_file(path):
    checked_path(path)
    return (safe_basename(path.name) and path.suffix.lower() in MEDIA
            and not TEMP.search(path.name) and path.is_file() and path.stat().st_size > 0)


def component(value, fallback):
    if not isinstance(value, str):
        return fallback
    value = ''.join('_' if c in '<>:"/\\|?*' else c for c in value
                    if not unicodedata.category(c).startswith('C')).strip().rstrip(' .')
    if not value:
        return fallback
    if DEVICE.match(value):
        value = '_' + value
    # Avoid names that our persistence verifier would classify as a partial stream.
    return TEMP.sub('_', value)


def truncate(value, units):
    return value.encode('utf-16-le')[:units * 2].decode('utf-16-le', 'ignore').rstrip(' .')


def publish_media(source, directory, info, task_id):
    """Windows rename fails if destination exists; POSIX uses exclusive hard-link.

    No exists/replace race, and no partial copy is ever visible in Downloads.
    Both operations fail across volumes. Only this task's source is unlinked.
    """
    title = component(info.get('title'), '视频 ' + task_id[:12])
    author = next((component(info.get(key), '') for key in
                   ('uploader', 'channel', 'creator', 'artist') if component(info.get(key), '')), '作者未知')
    checked_path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    checked_path(directory)
    # Stay below traditional Windows MAX_PATH, including collision suffix.
    budget = min(220, 240 - len(str(directory).encode('utf-16-le')) // 2 - 1)
    if budget < 40:
        raise ValueError('Download directory path too long')
    stem_budget = budget - len(source.suffix) - 12
    author = truncate(author, min(60, stem_budget // 3))
    stem = truncate(title, stem_budget - len(author.encode('utf-16-le')) // 2 - 3) + ' - ' + author
    for index in range(1, 10001):
        destination = directory / (stem + (f' ({index})' if index > 1 else '') + source.suffix.lower())
        checked_path(directory)
        if not media_file(source):
            raise ValueError('Final media is no longer valid')
        if source.stat().st_dev != directory.stat().st_dev:
            raise ValueError('Staging and Downloads must share a volume')
        try:
            if os.name == 'nt':
                os.rename(source, destination)  # MoveFileEx without REPLACE_EXISTING.
            else:
                try:
                    os.link(source, destination, follow_symlinks=False)
                    source.unlink()
                except FileExistsError:
                    raise
                except OSError:
                    # External exFAT / FAT32 / SMB drives on macOS do not support hard-links:
                    # claim the filename atomically with O_CREAT | O_EXCL, then same-volume replace.
                    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                    os.close(fd)
                    try:
                        os.replace(source, destination)
                    except BaseException:
                        try:
                            destination.unlink()
                        except OSError:
                            pass
                        raise
            return destination
        except FileExistsError:
            continue
    raise FileExistsError('Too many filename collisions')


def recycle_media(path: Path) -> None:
    """Request the OS trash operation for one verified local media file, never retry as unlink."""
    import subprocess
    import sys

    if not path.is_absolute() or not media_file(path):
        raise ValueError("视频文件已变更，请重新确认。")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes as w

        class FileOperation(ctypes.Structure):
            _fields_ = [("hwnd", w.HWND), ("wFunc", w.UINT), ("pFrom", w.LPCWSTR),
                        ("pTo", w.LPCWSTR), ("fFlags", w.WORD), ("aborted", w.BOOL),
                        ("mappings", w.LPVOID), ("progress", w.LPCWSTR)]

        # SHFileOperationW requires a double-NUL-terminated absolute path list.
        # FO_DELETE with ALLOWUNDO, SILENT, NOCONFIRMATION and NOERRORUI.
        names = ctypes.create_unicode_buffer(str(path) + "\0")
        op = FileOperation(None, 3, ctypes.cast(names, w.LPCWSTR), None, 0x40 | 4 | 16 | 0x400)
        if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) or op.aborted:
            raise OSError("系统未完成删除。")
    elif sys.platform == "darwin":
        script = 'on run argv\n tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)\nend run'
        subprocess.run(["/usr/bin/osascript", "-e", script, str(path)], check=True,
                       timeout=60, capture_output=True)
    else:
        subprocess.run(["gio", "trash", "--", str(path)], check=True, timeout=60, capture_output=True)
    if path.exists():
        raise OSError("文件仍在原处。")
