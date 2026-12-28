"""Local AI environment management, Whisper model cache detection, and multi-source download.

Reuses `SettingsStore` for `data/local_ai.json`, `scripts/setup_local_ai.py` for isolated venv
initialization/repair, and `WindowsProcessOwner` for clean child-process teardown.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import uuid

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from . import __version__
from .download_files import checked_path
from .downloads import WindowsProcessOwner, find_ffmpeg, stop_process
from .douyin_api import DouyinAPI
from .mac_app import is_bundle
from .settings import SettingsStore
from .tools import ToolError

ALLOWED_WHISPER_SOURCES = ("auto", "modelscope", "hf_mirror", "huggingface")
WHISPER_SOURCE_LABELS = {
    "auto": "自动（优先 HF，超时切魔搭）",
    "modelscope": "魔搭社区（国内直连）",
    "hf_mirror": "HF 国内镜像",
    "huggingface": "Hugging Face 官方",
}

DEFAULT_VOCAL_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
LARGE_V3_TURBO_REPO = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
LARGE_V3_TURBO_FLAT_DIR = "faster-whisper-large-v3-turbo"

# Verified SHA-256 hashes & exact byte sizes (matching both Hugging Face and ModelScope).
LARGE_V3_TURBO_FILES: tuple[tuple[str, int, str], ...] = (
    ("config.json", 2263, "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e"),
    ("preprocessor_config.json", 340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
    ("tokenizer.json", 2710337, "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd"),
    ("vocabulary.json", 1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
    ("model.bin", 1617884929, "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
)
LARGE_V3_TURBO_TOTAL_BYTES = sum(size for _, size, _ in LARGE_V3_TURBO_FILES)
LARGE_V3_TURBO_MODEL_BIN_BYTES = 1617884929

_CHUNK_BYTES = 256 * 1024
_SOURCE_TIMEOUT_SECONDS = 15.0
_STALL_WINDOW_SECONDS = 15.0
_STALL_MIN_BYTES = 256 * 1024 * 15  # < 256 KiB/s sustained for 15s -> auto fallback to ModelScope

_STEP_RE = re.compile(r"^\[(\d+)/(\d+)\]\s*(.+?)\s*$")
_HARDWARE_TTL = 60.0
_USER_AGENT = f"FrameTrace/{__version__}"

_MODEL_REPOS: dict[str, tuple[str, str]] = {
    "tiny": ("Systran", "faster-whisper-tiny"),
    "base": ("Systran", "faster-whisper-base"),
    "small": ("Systran", "faster-whisper-small"),
    "medium": ("Systran", "faster-whisper-medium"),
    "large-v2": ("Systran", "faster-whisper-large-v2"),
    "large-v3": ("Systran", "faster-whisper-large-v3"),
    "large-v3-turbo": ("mobiuslabsgmbh", "faster-whisper-large-v3-turbo"),
    "turbo": ("mobiuslabsgmbh", "faster-whisper-large-v3-turbo"),
}


class LocalAIError(ToolError):
    """Structured error for local AI setup and model download operations."""


class _DownloadCancelled(Exception):
    pass


class LocalAIConfigStore(SettingsStore):
    """Atomic JSON persistence for `data/local_ai.json` (never created on read)."""

    filename = "local_ai.json"

    def __init__(self, data_dir: Path, workspace: Path):
        super().__init__(data_dir, workspace)
        self.defaults = {
            "whisper_download_source": "auto",
        }

    def _validate(self, patch: object) -> dict:
        if not isinstance(patch, dict) or set(patch) - self.defaults.keys():
            raise ValueError("本地 AI 设置仅支持 whisper_download_source。")
        result = dict(patch)
        if "whisper_download_source" in result:
            val = result["whisper_download_source"]
            if not isinstance(val, str) or val not in ALLOWED_WHISPER_SOURCES:
                raise ValueError("下载源仅支持 auto、modelscope、hf_mirror 或 huggingface。")
        return result

    def _response(self, settings: dict) -> dict:
        return dict(settings)


def _canonical_whisper_name(model_name: str) -> str:
    return "large-v3-turbo" if model_name in ("large-v3-turbo", "turbo") else model_name


def _is_valid_whisper_dir(directory: Path, canonical_name: str) -> bool:
    if not directory.is_dir():
        return False
    try:
        if canonical_name == "large-v3-turbo":
            for name, expected_size, _ in LARGE_V3_TURBO_FILES:
                item = directory / name
                if not item.is_file() or item.stat().st_size != expected_size:
                    return False
            return True
        config_file = directory / "config.json"
        model_bin = directory / "model.bin"
        tokenizer_json = directory / "tokenizer.json"
        vocab_json = directory / "vocabulary.json"
        vocab_txt = directory / "vocabulary.txt"
        if not config_file.is_file() or config_file.stat().st_size <= 0:
            return False
        if not tokenizer_json.is_file() or tokenizer_json.stat().st_size <= 0:
            return False
        if not model_bin.is_file() or model_bin.stat().st_size <= 1_000_000:
            return False
        has_vocab = (
            (vocab_json.is_file() and vocab_json.stat().st_size > 0)
            or (vocab_txt.is_file() and vocab_txt.stat().st_size > 0)
        )
        return has_vocab
    except OSError:
        return False


def _corrupted_marker_path(whisper_cache_dir: Path) -> Path:
    return Path(whisper_cache_dir) / f".{LARGE_V3_TURBO_FLAT_DIR}.corrupted.json"


def _fingerprint_turbo_files(directory: Path) -> dict[str, list[int]]:
    fp: dict[str, list[int]] = {}
    for name, _, _ in LARGE_V3_TURBO_FILES:
        item = directory / name
        try:
            st = item.stat()
            if item.is_file():
                fp[name] = [int(st.st_size), int(st.st_mtime_ns)]
        except OSError:
            continue
    return fp


def mark_whisper_model_corrupted(
    whisper_cache_dir: Path,
    target_dir: Path,
    bad_files: list[str],
) -> None:
    """Persist a lightweight corruption marker keyed by (size, mtime_ns) so UI exposes re-download."""
    marker = _corrupted_marker_path(whisper_cache_dir)
    payload = {
        "target_dir": str(Path(target_dir).resolve()),
        "bad_files": list(bad_files),
        "files": _fingerprint_turbo_files(Path(target_dir)),
    }
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        tmp = marker.with_name(f".{marker.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, marker)
    except OSError:
        pass


def clear_whisper_model_corrupted(whisper_cache_dir: Path) -> None:
    try:
        _corrupted_marker_path(whisper_cache_dir).unlink(missing_ok=True)
    except OSError:
        pass


def _is_marked_corrupted(whisper_cache_dir: Path, candidate_dir: Path) -> bool:
    marker = _corrupted_marker_path(whisper_cache_dir)
    if not marker.is_file():
        return False
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        if data.get("target_dir") != str(Path(candidate_dir).resolve()):
            return False
        recorded = data.get("files")
        if not isinstance(recorded, dict):
            return False
        return recorded == _fingerprint_turbo_files(Path(candidate_dir))
    except (OSError, ValueError):
        return False


def _iter_valid_whisper_candidates(whisper_cache_dir: Path, model_name: str = "large-v3-turbo"):
    cache_dir = Path(whisper_cache_dir)
    if not cache_dir.is_dir():
        return
    canon = _canonical_whisper_name(model_name)
    flat_candidates = [
        cache_dir / f"faster-whisper-{canon}",
        cache_dir / canon,
    ]
    for cand in flat_candidates:
        if _is_valid_whisper_dir(cand, canon):
            yield cand.resolve()

    repo = _MODEL_REPOS.get(model_name) or _MODEL_REPOS.get(canon)
    if repo is not None:
        owner, name = repo
        snapshots_dir = cache_dir / f"models--{owner}--{name}" / "snapshots"
        if snapshots_dir.is_dir():
            try:
                entries = sorted(
                    (p for p in snapshots_dir.iterdir() if p.is_dir()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
            except OSError:
                entries = []
            for snap in entries:
                if _is_valid_whisper_dir(snap, canon):
                    yield snap.resolve()


def resolve_cached_whisper_model(whisper_cache_dir: Path, model_name: str = "large-v3-turbo") -> Path | None:
    """Locate a complete, unflagged cached faster-whisper model directory (flat or HF Hub snapshot layout)."""
    cache_dir = Path(whisper_cache_dir)
    canon = _canonical_whisper_name(model_name)
    for cand in _iter_valid_whisper_candidates(cache_dir, model_name):
        if canon == "large-v3-turbo" and _is_marked_corrupted(cache_dir, cand):
            continue
        return cand
    return None


def resolve_cached_vocal_model(
    separator_cache_dir: Path,
    filename: str = DEFAULT_VOCAL_MODEL,
) -> Path | None:
    """Return path if the BS-RoFormer vocal separation checkpoint is cached and non-trivial."""
    target = Path(separator_cache_dir) / filename
    try:
        if target.is_file() and target.stat().st_size > 1_000_000:
            return target.resolve()
    except OSError:
        return None
    return None


def _build_source_url(source: str, filename: str) -> str:
    quoted = quote(filename, safe=".")
    if source == "modelscope":
        return f"https://www.modelscope.cn/api/v1/models/{LARGE_V3_TURBO_REPO}/repo?Revision=master&FilePath={quoted}"
    if source == "hf_mirror":
        return f"https://hf-mirror.com/{LARGE_V3_TURBO_REPO}/resolve/main/{quoted}"
    if source == "huggingface":
        return f"https://huggingface.co/{LARGE_V3_TURBO_REPO}/resolve/main/{quoted}"
    if source == "hf_endpoint":
        endpoint = os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
        if endpoint.startswith(("https://", "http://")):
            return f"{endpoint}/{LARGE_V3_TURBO_REPO}/resolve/main/{quoted}"
    raise ValueError(f"Unsupported whisper download source: {source}")


def _source_order(source: str) -> list[str]:
    if source == "auto":
        env_ep = os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
        if env_ep.startswith(("https://", "http://")) and "huggingface.co" not in env_ep.lower():
            return ["hf_endpoint", "modelscope", "huggingface"]
        return ["huggingface", "modelscope", "hf_mirror"]
    if source in ("modelscope", "hf_mirror", "huggingface"):
        return [source]
    raise ValueError("下载源仅支持 auto、modelscope、hf_mirror 或 huggingface。")


def _verify_file_sha256(path: Path, expected_size: int, expected_sha256: str) -> bool:
    try:
        if not path.is_file() or path.stat().st_size != expected_size:
            return False
        with path.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest() == expected_sha256
    except OSError:
        return False


def verify_whisper_model_integrity(
    whisper_cache_dir: Path,
    model_name: str = "large-v3-turbo",
) -> tuple[bool, list[str]]:
    """Run full SHA-256 integrity verification on a cached large-v3-turbo directory.

    Marks corrupted caches unavailable so Settings exposes the re-download button without
    hashing 1.62 GB during hot GET /api/local-ai polling.
    """
    cache_dir = Path(whisper_cache_dir)
    if _canonical_whisper_name(model_name) != "large-v3-turbo":
        return resolve_cached_whisper_model(cache_dir, model_name) is not None, []
    candidates = list(_iter_valid_whisper_candidates(cache_dir, "large-v3-turbo"))
    if not candidates:
        return False, [name for name, _, _ in LARGE_V3_TURBO_FILES]
    target_dir = candidates[0]
    bad: list[str] = []
    for name, expected_size, expected_sha in LARGE_V3_TURBO_FILES:
        if not _verify_file_sha256(target_dir / name, expected_size, expected_sha):
            bad.append(name)
    if bad:
        mark_whisper_model_corrupted(cache_dir, target_dir, bad)
        return False, bad
    clear_whisper_model_corrupted(cache_dir)
    return True, []


def _cleanup_stale_part_files(target_dir: Path) -> int:
    """Remove leftover *.part files once the exclusive download lock is held."""
    if not target_dir.is_dir():
        return 0
    removed = 0
    try:
        entries = list(target_dir.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.name.endswith(".part"):
                entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def _try_acquire_file_lock(fh) -> bool:
    if os.name == "nt":
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _release_file_lock(fh) -> None:
    try:
        if os.name == "nt":
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def _whisper_download_lock(lock_path: Path, *, cancel_check=None, on_progress=None, poll_interval: float = 0.25):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+b")
    acquired = False
    notified = False
    try:
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"\0")
            fh.flush()
        while True:
            if cancel_check:
                cancel_check()
            if _try_acquire_file_lock(fh):
                acquired = True
                break
            if not notified and on_progress:
                notified = True
                on_progress({
                    "source": "waiting",
                    "switched_from": None,
                    "file": "",
                    "downloaded_bytes": 0,
                    "total_bytes": LARGE_V3_TURBO_TOTAL_BYTES,
                    "percent": None,
                    "speed_bps": None,
                    "message": "检测到另一任务正在下载语音模型，等待完成后直接复用…",
                })
            time.sleep(poll_interval)
        yield
    finally:
        if acquired:
            _release_file_lock(fh)
        try:
            fh.close()
        except OSError:
            pass


def _download_whisper_model_locked(
    cache_dir: Path,
    target_dir: Path,
    *,
    order: list[str],
    on_progress=None,
    cancel_check=None,
    opener_factory=None,
    files: tuple[tuple[str, int, str], ...] = LARGE_V3_TURBO_FILES,
    timeout: float = _SOURCE_TIMEOUT_SECONDS,
    stall_window: float = _STALL_WINDOW_SECONDS,
    stall_min_bytes: int = _STALL_MIN_BYTES,
) -> tuple[Path, str]:
    target_dir.mkdir(parents=True, exist_ok=True)
    total_bytes = sum(size for _, size, _ in files)
    open_url = opener_factory or (lambda req, t: urlopen(req, timeout=t))

    verified_done = 0
    for name, expected_size, expected_sha in files:
        dest = target_dir / name
        if _verify_file_sha256(dest, expected_size, expected_sha):
            verified_done += expected_size

    last_error: str = ""
    switched_from: str | None = None
    for idx, src_key in enumerate(order):
        if cancel_check:
            cancel_check()
        if idx > 0 and on_progress:
            prev_label = WHISPER_SOURCE_LABELS.get(order[idx - 1], order[idx - 1])
            curr_label = WHISPER_SOURCE_LABELS.get(src_key, src_key)
            switched_from = order[idx - 1]
            on_progress({
                "source": src_key,
                "switched_from": switched_from,
                "file": "",
                "downloaded_bytes": verified_done,
                "total_bytes": total_bytes,
                "percent": round(100.0 * verified_done / max(1, total_bytes), 1),
                "speed_bps": None,
                "message": f"{prev_label} 连接失败或较慢，已自动切换至{curr_label}…",
            })

        try:
            bytes_done = 0
            for name, expected_size, expected_sha in files:
                if cancel_check:
                    cancel_check()
                dest = target_dir / name
                if _verify_file_sha256(dest, expected_size, expected_sha):
                    bytes_done += expected_size
                    continue

                part = target_dir / f".{name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.part"
                url = _build_source_url(src_key, name)
                req = Request(url, headers={"User-Agent": _USER_AGENT})
                hasher = hashlib.sha256()
                file_bytes = 0
                win_start = time.monotonic()
                win_bytes = 0
                last_emit = 0.0
                speed_bps: float | None = None

                try:
                    with open_url(req, timeout) as resp:
                        status = getattr(resp, "status", 200)
                        if status != 200:
                            raise OSError(f"HTTP {status}")
                        with part.open("wb") as out:
                            while True:
                                if cancel_check:
                                    cancel_check()
                                chunk = resp.read(_CHUNK_BYTES)
                                if not chunk:
                                    break
                                out.write(chunk)
                                hasher.update(chunk)
                                clen = len(chunk)
                                file_bytes += clen
                                win_bytes += clen
                                now = time.monotonic()
                                if file_bytes > expected_size:
                                    raise OSError(f"{name} 文件大小超出预期")
                                elapsed_win = now - win_start
                                if elapsed_win >= stall_window:
                                    if win_bytes < stall_min_bytes and idx + 1 < len(order):
                                        raise TimeoutError(f"{name} 下载速度过低，触发自动切换下载源")
                                    speed_bps = win_bytes / max(0.001, elapsed_win)
                                    win_start = now
                                    win_bytes = 0
                                if on_progress and (now - last_emit >= 0.4 or file_bytes == expected_size):
                                    last_emit = now
                                    cur_done = bytes_done + file_bytes
                                    if speed_bps is None and elapsed_win >= 0.5:
                                        speed_bps = win_bytes / max(0.001, elapsed_win)
                                    on_progress({
                                        "source": src_key,
                                        "switched_from": switched_from,
                                        "file": name,
                                        "downloaded_bytes": cur_done,
                                        "total_bytes": total_bytes,
                                        "percent": round(min(100.0, 100.0 * cur_done / max(1, total_bytes)), 1),
                                        "speed_bps": round(speed_bps, 1) if speed_bps is not None else None,
                                    })
                    if file_bytes != expected_size:
                        raise OSError(f"{name} 下载不完整（{file_bytes}/{expected_size} B）")
                    if hasher.hexdigest() != expected_sha:
                        raise OSError(f"{name} SHA-256 校验失败")
                    os.replace(part, dest)
                    bytes_done += file_bytes
                    verified_done = max(verified_done, bytes_done)
                except BaseException:
                    part.unlink(missing_ok=True)
                    raise
            if files is LARGE_V3_TURBO_FILES:
                clear_whisper_model_corrupted(cache_dir)
            return target_dir.resolve(), src_key
        except _DownloadCancelled:
            raise
        except (HTTPError, URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            if cancel_check:
                cancel_check()
            last_error = f"{WHISPER_SOURCE_LABELS.get(src_key, src_key)}：{exc}"
            continue

    raise LocalAIError(f"语音模型下载失败（已尝试 {len(order)} 个源）：{last_error}", "download_failed")


def download_whisper_model(
    whisper_cache_dir: Path,
    *,
    source: str = "auto",
    on_progress=None,
    cancel_check=None,
    opener_factory=None,
    files: tuple[tuple[str, int, str], ...] = LARGE_V3_TURBO_FILES,
    timeout: float = _SOURCE_TIMEOUT_SECONDS,
    stall_window: float = _STALL_WINDOW_SECONDS,
    stall_min_bytes: int = _STALL_MIN_BYTES,
) -> tuple[Path, str]:
    """Download and SHA-256-verify faster-whisper large-v3-turbo with auto fallback to ModelScope."""
    cache_dir = Path(whisper_cache_dir)
    order = _source_order(source)
    if files is LARGE_V3_TURBO_FILES:
        existing = resolve_cached_whisper_model(cache_dir, "large-v3-turbo")
        if existing is not None:
            return existing, "cached"

    target_dir = cache_dir / LARGE_V3_TURBO_FLAT_DIR
    lock_path = cache_dir / f".{LARGE_V3_TURBO_FLAT_DIR}.download.lock"
    with _whisper_download_lock(lock_path, cancel_check=cancel_check, on_progress=on_progress):
        _cleanup_stale_part_files(target_dir)
        if files is LARGE_V3_TURBO_FILES:
            existing = resolve_cached_whisper_model(cache_dir, "large-v3-turbo")
            if existing is not None:
                return existing, "cached"
        elif all(_verify_file_sha256(target_dir / name, sz, sha) for name, sz, sha in files):
            return target_dir.resolve(), "cached"
        return _download_whisper_model_locked(
            cache_dir,
            target_dir,
            order=order,
            on_progress=on_progress,
            cancel_check=cancel_check,
            opener_factory=opener_factory,
            files=files,
            timeout=timeout,
            stall_window=stall_window,
            stall_min_bytes=stall_min_bytes,
        )


def detect_hardware_summary() -> dict:
    """Detect NVIDIA GPU (CUDA), Apple Silicon (MPS/CPU), or CPU-only mode."""
    if sys.platform == "darwin":
        arch = platform.machine().lower()
        if arch in ("arm64", "aarch64"):
            return {"backend": "macos", "label": "Apple Silicon (MPS / CPU)", "gpu_name": "", "is_cpu_only": False}
        return {"backend": "macos", "label": f"macOS ({arch})", "gpu_name": "", "is_cpu_only": True}

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi is None and os.name == "nt":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/nvidia-smi.exe"
        if candidate.is_file():
            nvidia_smi = str(candidate)

    if nvidia_smi:
        try:
            proc = subprocess.run(
                [nvidia_smi, "--query-gpu=name,driver_version", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            if proc.returncode == 0:
                first_line = next((ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()), "")
                if first_line:
                    gpu_name = first_line.split(",", 1)[0].strip()
                    return {
                        "backend": "cuda",
                        "label": f"NVIDIA CUDA GPU（{gpu_name}）",
                        "gpu_name": gpu_name,
                        "is_cpu_only": False,
                    }
        except (OSError, subprocess.SubprocessError):
            pass

    return {"backend": "cpu", "label": "CPU 通用模式（未检测到 NVIDIA 独显）", "gpu_name": "", "is_cpu_only": True}


def _select_base_python(app_root: Path) -> Path:
    if os.name == "nt":
        bundled = app_root / "runtime/python/python.exe"
        if bundled.is_file():
            return bundled.resolve()
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            py312 = Path(local_app) / "Programs/Python/Python312/python.exe"
            if py312.is_file():
                return py312.resolve()
    return Path(sys.executable).resolve()


class LocalAIManager:
    """Manages local AI diagnostics, config, in-app setup/repair, and model pre-download."""

    def __init__(
        self,
        data_dir: Path,
        workspace: Path,
        *,
        app_root: Path | None = None,
        busy_check=None,
        coord_lock: threading.RLock | None = None,
    ):
        self.data_dir = Path(data_dir).resolve()
        self.workspace = Path(workspace).resolve()
        self.app_root = Path(app_root or workspace).resolve()
        self.config_store = LocalAIConfigStore(self.data_dir, self.workspace)
        self._busy_check = busy_check or (lambda: False)
        self._coord_lock = coord_lock if coord_lock is not None else threading.RLock()
        self._lock = threading.Lock()
        self._task: dict | None = None
        self._process: subprocess.Popen | None = None
        self._cancel_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._closing = False
        self._hw_cache: tuple[float, dict] | None = None

    def _hardware(self) -> dict:
        now = time.monotonic()
        with self._lock:
            if self._hw_cache and now - self._hw_cache[0] < _HARDWARE_TTL:
                return dict(self._hw_cache[1])
        info = detect_hardware_summary()
        with self._lock:
            self._hw_cache = (now, info)
        return dict(info)

    def get_download_source(self) -> str:
        try:
            return self.config_store.get()["whisper_download_source"]
        except Exception:
            return "auto"

    def update_config(self, patch: object) -> dict:
        self.config_store.update(patch)
        return self.status()

    def status(self) -> dict:
        from .preprocess import analysis_capabilities, find_analysis_runtime, find_ffprobe
        from .transcribe import transcribe_capabilities

        prep = analysis_capabilities(self.workspace)
        tr = transcribe_capabilities(self.workspace)
        ffmpeg_path = find_ffmpeg(self.workspace)
        ffprobe_path = find_ffprobe(ffmpeg_path, self.workspace)
        venv_dir = self.workspace / "tools/analysis/.venv"
        venv_stale_hint = DouyinAPI._venv_stale_hint(venv_dir)
        py_exe, _ = find_analysis_runtime(self.workspace)
        cache_dir = self.workspace / "tools/analysis/cache"
        whisper_cache = cache_dir / "whisper"
        separator_cache = cache_dir / "audio_separator"
        whisper_model_dir = resolve_cached_whisper_model(whisper_cache, "large-v3-turbo")
        vocal_model_path = resolve_cached_vocal_model(separator_cache, DEFAULT_VOCAL_MODEL)

        with self._lock:
            task_snap = dict(self._task) if self._task else None

        cfg = {"whisper_download_source": self.get_download_source()}
        hw = self._hardware()
        return {
            "config": cfg,
            "hardware": hw,
            "paths": {
                "workspace": str(self.workspace),
                "venv_dir": str(venv_dir),
                "cache_dir": str(cache_dir),
                "whisper_cache_dir": str(whisper_cache),
                "whisper_manual_dir": str(whisper_cache / LARGE_V3_TURBO_FLAT_DIR),
                "separator_cache_dir": str(separator_cache),
                "setup_log": str(self.data_dir / "setup-ai.log"),
            },
            "components": {
                "ffmpeg": {
                    "ready": bool(prep.get("ffmpeg_bin")),
                    "path": str(ffmpeg_path) if ffmpeg_path else None,
                    "message": "已检测到" if prep.get("ffmpeg_bin") else "未检测到 ffmpeg 可执行文件",
                },
                "ffprobe": {
                    "ready": bool(prep.get("ffprobe")),
                    "path": str(ffprobe_path) if ffprobe_path else None,
                    "message": "已检测到" if prep.get("ffprobe") else ("已检测到 FFmpeg，但缺少配套 FFprobe" if prep.get("ffmpeg_bin") else "未检测到 ffprobe 可执行文件"),
                },
                "venv": {
                    "ready": bool(py_exe and not venv_stale_hint),
                    "exists": venv_dir.is_dir(),
                    "stale": bool(venv_stale_hint),
                    "path": str(venv_dir),
                    "message": venv_stale_hint if venv_stale_hint else ("已就绪" if py_exe else "尚未初始化"),
                },
                "scene_detect": {
                    "ready": bool(prep.get("scene_detect")),
                    "pyscenedetect": bool(prep.get("pyscenedetect")),
                    "transnetv2": bool(prep.get("transnetv2")),
                    "pyav": bool(prep.get("pyav")),
                },
                "faster_whisper": {
                    "ready": bool(tr.get("faster_whisper")),
                    "model_name": "large-v3-turbo",
                    "model_cached": whisper_model_dir is not None,
                    "model_path": str(whisper_model_dir) if whisper_model_dir else None,
                    "model_bytes": LARGE_V3_TURBO_TOTAL_BYTES,
                },
                "vocal_separation": {
                    "ready": bool(tr.get("vocal_separation")),
                    "model_name": DEFAULT_VOCAL_MODEL,
                    "model_cached": vocal_model_path is not None,
                    "model_path": str(vocal_model_path) if vocal_model_path else None,
                },
            },
            "ready": {
                "media_tools": bool(prep.get("ffmpeg")),
                "preprocess": bool(prep.get("preprocess")),
                "transcribe": bool(tr.get("transcribe")),
                "vocal_separation": bool(tr.get("transcribe") and tr.get("vocal_separation")),
                "whisper_model": whisper_model_dir is not None,
            },
            "task": task_snap,
        }

    def _is_busy_locked(self) -> bool:
        return bool(self._task and self._task.get("status") in ("queued", "running", "cancelling"))

    def is_setup_busy(self) -> bool:
        with self._lock:
            return bool(
                self._task
                and self._task.get("kind") in ("install", "repair")
                and self._task.get("status") in ("queued", "running", "cancelling")
            )

    def start_setup(self, mode: str = "install") -> dict:
        if mode not in ("install", "repair"):
            raise ValueError("mode 仅支持 install 或 repair。")
        force = mode == "repair"

        script = self.app_root / "scripts/setup_local_ai.py"
        if not script.is_file():
            raise LocalAIError("未找到本地 AI 初始化脚本 scripts/setup_local_ai.py。", "script_missing")

        base_py = _select_base_python(self.app_root)
        cmd = [str(base_py), "-u", "-B", str(script), "--workspace", str(self.workspace)]
        if is_bundle(self.app_root):
            cmd.extend(["--backend", "macos"])
        if force:
            cmd.append("--force")

        with self._coord_lock:
            if self._busy_check():
                action_label = "修复" if force else "安装或补齐"
                raise LocalAIError(f"正在执行视频分析任务，请等待任务结束后再{action_label}本地 AI 环境。", "busy")
            with self._lock:
                if self._closing:
                    raise LocalAIError("服务正在停止，无法启动初始化任务。", "closing")
                if self._is_busy_locked():
                    raise LocalAIError("已有本地 AI 安装或下载任务正在运行。", "busy")
                self._cancel_event.clear()
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                task = {
                    "id": uuid.uuid4().hex,
                    "kind": mode,
                    "status": "running",
                    "percent": 2,
                    "step_index": 0,
                    "step_total": 4,
                    "source": None,
                    "speed_bps": None,
                    "message": "正在启动本地 AI 环境初始化…",
                    "log_tail": [],
                    "created_at": now,
                    "completed_at": None,
                }
                self._task = task
                worker = threading.Thread(
                    target=self._run_setup,
                    args=(task["id"], cmd),
                    daemon=True,
                    name="local-ai-setup",
                )
                self._worker = worker
                worker.start()
                return dict(task)

    def ensure_whisper_model(
        self,
        *,
        model: str = "large-v3-turbo",
        source: str | None = None,
        on_progress=None,
        cancel_check=None,
    ) -> tuple[Path | None, str, float]:
        """Ensure large-v3-turbo is downloaded under the cross-process lock before starting worker."""
        if _canonical_whisper_name(model) != "large-v3-turbo":
            return None, "skipped", 0.0
        whisper_cache = self.workspace / "tools/analysis/cache/whisper"
        existing = resolve_cached_whisper_model(whisper_cache, model)
        if existing is not None:
            return existing, "cached", 0.0
        effective_source = source if source is not None else self.get_download_source()
        t0 = time.monotonic()
        try:
            checked_path(whisper_cache)
            path, used_source = download_whisper_model(
                whisper_cache,
                source=effective_source,
                on_progress=on_progress,
                cancel_check=cancel_check,
            )
            return path, used_source, round(max(0.0, time.monotonic() - t0), 3)
        except _DownloadCancelled as exc:
            raise LocalAIError("已取消语音模型下载。", "cancelled") from exc

    def _run_setup(self, task_id: str, cmd: list[str]) -> None:
        log_path = self.data_dir / "setup-ai.log"
        owner = None
        proc = None
        tail: list[str] = []
        try:
            checked_path(log_path)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ)
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env.pop("PYTHONNOUSERSITE", None)

            if self._cancel_event.is_set() or self._closing:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                with self._lock:
                    if self._task and self._task["id"] == task_id:
                        self._task.update(status="cancelled", message="已取消本地 AI 环境初始化。", completed_at=now)
                return

            proc = subprocess.Popen(
                cmd,
                cwd=str(self.workspace),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            if os.name == "nt" and hasattr(proc, "_handle"):
                owner = WindowsProcessOwner(proc)
                proc._frametrace_owner = owner
            aborted_at_launch = False
            with self._lock:
                self._process = proc
                if (
                    self._cancel_event.is_set()
                    or self._closing
                    or not self._task
                    or self._task["id"] != task_id
                    or self._task["status"] == "cancelling"
                ):
                    aborted_at_launch = True
            if aborted_at_launch:
                stop_process(proc, force=True)
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                with self._lock:
                    if self._task and self._task["id"] == task_id:
                        self._hw_cache = None
                        self._task.update(status="cancelled", message="已取消本地 AI 环境初始化。", completed_at=now)
                return

            with log_path.open("w", encoding="utf-8") as log_fh:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    if self._cancel_event.is_set() or self._closing:
                        stop_process(proc, force=True)
                        break
                    log_fh.write(raw_line)
                    log_fh.flush()
                    line = raw_line.strip()
                    if not line:
                        continue
                    tail.append(line[:240])
                    if len(tail) > 12:
                        del tail[:-12]
                    match = _STEP_RE.match(line)
                    with self._lock:
                        if not self._task or self._task["id"] != task_id:
                            continue
                        if self._cancel_event.is_set() or self._task["status"] == "cancelling":
                            break
                        if match:
                            idx, total = int(match[1]), max(1, int(match[2]))
                            self._task["step_index"] = idx
                            self._task["step_total"] = total
                            self._task["percent"] = min(96, max(5, int(round((idx - 0.5) / total * 95))))
                            self._task["message"] = f"步骤 {idx}/{total}：{match[3]}"
                        elif self._task["status"] == "running":
                            if any(k in line for k in ("Downloading", "Installing", "Collecting", "Successfully", "检测到", "已就绪")):
                                self._task["message"] = line[:160]
                        self._task["log_tail"] = list(tail)

            if self._cancel_event.is_set() or self._closing:
                if proc.poll() is None:
                    stop_process(proc, force=True)
            rc = proc.wait(timeout=15)
            cancelled = self._cancel_event.is_set()
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with self._lock:
                if self._task and self._task["id"] == task_id:
                    self._hw_cache = None
                    if cancelled or self._task["status"] == "cancelling":
                        self._task.update(status="cancelled", message="已取消本地 AI 环境初始化。", completed_at=now)
                    elif rc == 0:
                        self._task.update(status="completed", percent=100, message="本地 AI 环境初始化完成，已可直接使用。", completed_at=now)
                    else:
                        last_err = tail[-1] if tail else f"退出码 {rc}"
                        self._task.update(status="failed", message=f"初始化未完成（退出码 {rc}）：{last_err[:180]}", completed_at=now)
        except Exception as exc:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with self._lock:
                if self._task and self._task["id"] == task_id:
                    if self._cancel_event.is_set() or self._task["status"] == "cancelling":
                        self._task.update(status="cancelled", message="已取消本地 AI 环境初始化。", completed_at=now)
                    else:
                        self._task.update(status="failed", message=f"初始化启动失败：{type(exc).__name__}: {exc}"[:240], completed_at=now)
        finally:
            if proc is not None:
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
                if proc.poll() is None:
                    stop_process(proc, force=True)
            if owner is not None:
                owner.close()
            with self._lock:
                if self._process is proc:
                    self._process = None
                self._worker = None

    def start_model_download(self, source: str | None = None) -> tuple[dict, bool]:
        """Download large-v3-turbo weights into tools/analysis/cache/whisper. Returns (task, reused)."""
        effective_source = source if source is not None else self.get_download_source()
        if not isinstance(effective_source, str) or effective_source not in ALLOWED_WHISPER_SOURCES:
            raise ValueError("下载源仅支持 auto、modelscope、hf_mirror 或 huggingface。")

        whisper_cache = self.workspace / "tools/analysis/cache/whisper"
        existing = resolve_cached_whisper_model(whisper_cache, "large-v3-turbo")
        if existing is not None:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            task = {
                "id": uuid.uuid4().hex,
                "kind": "download_model",
                "status": "completed",
                "percent": 100,
                "step_index": 1,
                "step_total": 1,
                "source": "cached",
                "speed_bps": None,
                "message": "默认语音模型 large-v3-turbo 已在本地缓存，无需重复下载。",
                "log_tail": [],
                "created_at": now,
                "completed_at": now,
            }
            with self._lock:
                if not self._is_busy_locked():
                    self._task = task
            return dict(task), True

        with self._lock:
            if self._closing:
                raise LocalAIError("服务正在停止，无法开始下载。", "closing")
            if self._is_busy_locked():
                raise LocalAIError("已有本地 AI 安装或下载任务正在运行。", "busy")
            self._cancel_event.clear()
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            task = {
                "id": uuid.uuid4().hex,
                "kind": "download_model",
                "status": "running",
                "percent": 0,
                "step_index": 1,
                "step_total": 1,
                "source": effective_source,
                "speed_bps": None,
                "message": f"准备下载默认语音模型 large-v3-turbo（{WHISPER_SOURCE_LABELS.get(effective_source, effective_source)}）…",
                "log_tail": [],
                "created_at": now,
                "completed_at": None,
            }
            self._task = task
            worker = threading.Thread(
                target=self._run_model_download,
                args=(task["id"], whisper_cache, effective_source),
                daemon=True,
                name="local-ai-model-dl",
            )
            self._worker = worker
            worker.start()
            return dict(task), False

    def _run_model_download(self, task_id: str, whisper_cache: Path, source: str) -> None:
        def cancel_check():
            if self._cancel_event.is_set() or self._closing:
                raise _DownloadCancelled()

        def on_progress(info: dict):
            with self._lock:
                if not self._task or self._task["id"] != task_id or self._task["status"] != "running":
                    return
                src_key = info.get("source")
                pct = info.get("percent")
                spd = info.get("speed_bps")
                msg = info.get("message")
                if not msg:
                    label = WHISPER_SOURCE_LABELS.get(str(src_key), str(src_key or ""))
                    fname = info.get("file") or "模型文件"
                    msg = f"正在从 {label} 下载 {fname}…"
                self._task.update(
                    source=src_key,
                    percent=int(round(float(pct))) if isinstance(pct, (int, float)) else self._task["percent"],
                    speed_bps=spd,
                    message=str(msg)[:200],
                )

        try:
            checked_path(whisper_cache)
            _, used_source = download_whisper_model(
                whisper_cache,
                source=source,
                on_progress=on_progress,
                cancel_check=cancel_check,
            )
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with self._lock:
                if self._task and self._task["id"] == task_id:
                    label = WHISPER_SOURCE_LABELS.get(used_source, used_source)
                    self._task.update(
                        status="completed",
                        percent=100,
                        source=used_source,
                        speed_bps=None,
                        message=f"默认语音模型 large-v3-turbo 已就绪（来源：{label}）。",
                        completed_at=now,
                    )
        except _DownloadCancelled:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with self._lock:
                if self._task and self._task["id"] == task_id:
                    self._task.update(status="cancelled", speed_bps=None, message="已取消语音模型下载。", completed_at=now)
        except Exception as exc:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with self._lock:
                if self._task and self._task["id"] == task_id:
                    self._task.update(status="failed", speed_bps=None, message=str(exc)[:240], completed_at=now)
        finally:
            with self._lock:
                self._worker = None

    def cancel(self) -> dict | None:
        proc = None
        with self._lock:
            if not self._task or self._task["status"] not in ("queued", "running"):
                return dict(self._task) if self._task else None
            self._cancel_event.set()
            self._task.update(status="cancelling", message="正在取消本地 AI 任务…")
            proc = self._process
            snap = dict(self._task)
        if proc is not None:
            stop_process(proc, force=True)
        return snap

    def open_folder(self) -> bool:
        from .launcher import open_local_folder

        cache_dir = self.workspace / "tools/analysis/cache"
        whisper_dir = cache_dir / "whisper"
        checked_path(cache_dir)
        checked_path(whisper_dir)
        whisper_dir.mkdir(parents=True, exist_ok=True)
        return open_local_folder(cache_dir)

    def close(self) -> None:
        with self._lock:
            self._closing = True
            self._cancel_event.set()
            proc = self._process
            worker = self._worker
        if proc is not None:
            stop_process(proc, force=True)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5)
