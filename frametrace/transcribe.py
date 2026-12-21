"""M3 local speech and MV lyrics transcription via faster-whisper + optional audio-separator."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from .download_files import checked_path
from .downloads import find_ffmpeg, stop_process
from .douyin_api import DouyinAPI
from .storage import compute_media_sha256
from .preprocess import (
    _run_owned_subprocess,
    find_analysis_runtime,
    find_ffprobe,
    probe_media,
)
from .tools import ToolError

ALLOWED_MODES = ("speech", "music", "vocal_sep")
DEFAULT_MODE = "speech"
ALLOWED_MODELS = (
    "tiny",
    "base",
    "small",
    "medium",
    "large-v2",
    "large-v3",
    "large-v3-turbo",
    "turbo",
)
DEFAULT_MODEL = "large-v3-turbo"
ALLOWED_DEVICES = ("auto", "cuda", "cpu")

TRANSCRIBE_TIMEOUT = 1800.0
TOTAL_TIMEOUT = 2400.0


class TranscribeError(ToolError):
    """Structured retryable transcription failure."""

    def __init__(self, message: str, code: str = "transcribe_failed"):
        super().__init__(message, code)


# The separator loads MDXC lazily. Only setup and the worker import the heavy stack.
_VOCAL_FILES = (
    "audio_separator/separator/__init__.py",
    "audio_separator/separator/architectures/mdxc_separator.py",
    "audio_separator/separator/uvr_lib_v5/roformer/bs_roformer.py",
    "audioread/__init__.py", "torch/__init__.py", "onnxruntime/__init__.py",
    "librosa/__init__.py", "rotary_embedding_torch/__init__.py", "ml_collections/__init__.py",
)


def _transcription_tools(python: Path | None, sites: list[Path]) -> tuple[bool, bool]:
    if not python or not python.is_file() or not Path(__file__).with_name("transcribe_worker.py").is_file():
        return False, False
    whisper = any((sp / "faster_whisper").is_dir() for sp in sites)
    return whisper, whisper and all(any((sp / entry).is_file() for sp in sites) for entry in _VOCAL_FILES)


PROGRESS_PREFIX = "FRAMETRACE_TR_PROGRESS:"


def transcribe_capabilities(workspace: Path | None = None, *, ffmpeg: Path | None = None) -> dict:
    """Fast filesystem-only capability probe (safe for GET /api/health and unit tests)."""
    root = (workspace or Path(__file__).resolve().parents[1]).resolve()
    ffmpeg_path = ffmpeg if ffmpeg is not None else find_ffmpeg(root)
    ffprobe_path = find_ffprobe(ffmpeg_path, root)
    python_exe, site_paths = find_analysis_runtime(root)
    has_fw, has_sep = _transcription_tools(python_exe, site_paths)
    ffmpeg_ready = bool(ffmpeg_path and ffprobe_path)
    return {
        "ffmpeg": ffmpeg_ready,
        "ffmpeg_bin": bool(ffmpeg_path),
        "ffprobe": bool(ffprobe_path),
        "venv_stale": bool(DouyinAPI._venv_stale_hint(root / "tools/analysis/.venv")),
        "faster_whisper": has_fw,
        "vocal_separation": has_sep,
        "transcribe": ffmpeg_ready and has_fw,
    }


def transcribe_missing_message(caps: dict, *, workspace: Path, mode: str = "speech") -> str:
    """Return a specific, actionable Chinese diagnostic message for missing transcription deps."""
    has_ffmpeg_bin = bool(caps.get("ffmpeg_bin", caps.get("ffmpeg")))
    has_ffprobe = bool(caps.get("ffprobe", caps.get("ffmpeg")))
    if not has_ffmpeg_bin and not has_ffprobe:
        return "未检测到 FFmpeg 与 FFprobe，转录暂不可用。"
    if not has_ffmpeg_bin:
        return "未检测到 FFmpeg，无法解码音轨。"
    if not has_ffprobe:
        return "已检测到 FFmpeg，但缺少配套的 FFprobe（用于读取音轨信息）。请安装完整版 FFmpeg 或将 ffprobe 放入 tools/ 目录。"
    venv_dir = Path(workspace) / "tools/analysis/.venv"
    stale = DouyinAPI._venv_stale_hint(venv_dir)
    if stale or caps.get("venv_stale"):
        return "本地 AI 运行环境（tools/analysis/.venv）来自其他设备或原 Python 已失效，请前往「设置 → 本地分析环境」点击修复。"
    if not venv_dir.is_dir():
        return "FFmpeg 已就绪，但尚未初始化本地 AI 分析环境（tools/analysis/.venv）。请前往「设置 → 本地分析环境」一键安装。"
    if not caps.get("faster_whisper"):
        return "本地 AI 环境缺少 faster-whisper 语音转录组件，请前往「设置 → 本地分析环境」一键补齐。"
    if mode == "vocal_sep" and not caps.get("vocal_separation"):
        from .mac_app import ROOT, is_bundle
        if is_bundle(ROOT):
            return "人声分离依赖不完整，请在「设置 → 本地分析环境」修复，或切换为普通转录。"
        return "人声分离依赖不完整，请前往「设置 → 本地分析环境」补齐，或切换为普通转录。"
    return "语音转录环境未就绪，请前往「设置 → 本地分析环境」检查。"


def _validate_language(language: object) -> str | None:
    if language is None or language == "":
        return None
    if not isinstance(language, str) or not re.fullmatch(r"[a-z]{2,3}", language.strip().lower()):
        raise ValueError("language 必须是 2-3 位 ISO 语种代码（如 zh、en、ja），或留空自动检测。")
    return language.strip().lower()


def normalize_segments(raw_segments: list[dict] | None, duration: float) -> list[dict]:
    """Clamp timestamps to [0, duration], strip whitespace, and drop empty or invalid items."""
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise TranscribeError("视频时长无效，无法归一化转录句段。", "media_invalid")
    duration = round(float(duration), 4)
    cleaned: list[dict] = []
    if not isinstance(raw_segments, list):
        return cleaned
    for entry in raw_segments:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        try:
            start = float(entry["start_seconds"])
            end = float(entry["end_seconds"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)):
            continue
        start = round(min(max(0.0, start), duration), 4)
        end = round(min(max(start, end), duration), 4)
        cleaned.append({
            "start_seconds": start,
            "end_seconds": end,
            "text": text[:4000],
            "notes": "",
        })
    cleaned.sort(key=lambda item: (item["start_seconds"], item["end_seconds"]))
    return cleaned


def run_transcribe_worker(media_path: Path, *, workspace: Path,
                          mode: str = DEFAULT_MODE,
                          model: str = DEFAULT_MODEL,
                          language: str | None = None,
                          device: str = "auto",
                          vocal_model: str | None = None,
                          download_source: str = "auto",
                          work_dir: Path | None = None,
                          ffmpeg: Path | None = None,
                          analysis_python: Path | None = None,
                          analysis_site_packages: list[Path] | None = None,
                          timeout: float = TRANSCRIBE_TIMEOUT,
                          on_phase=None,
                          cancel_check=None,
                          on_process=None) -> dict:
    """Invoke frametrace/transcribe_worker.py inside the isolated Python 3.12 analysis venv."""
    if mode not in ALLOWED_MODES:
        raise ValueError(f"不支持的转录模式：{mode}。")
    if model not in ALLOWED_MODELS:
        raise ValueError(f"不支持的转录模型：{model}。")
    if device not in ALLOWED_DEVICES:
        raise ValueError(f"不支持的计算设备：{device}。")
    language = _validate_language(language)

    if analysis_python is None or analysis_site_packages is None:
        analysis_python, analysis_site_packages = find_analysis_runtime(workspace)
    worker_script = Path(__file__).resolve().with_name("transcribe_worker.py")
    if not analysis_python or not analysis_python.is_file() or not worker_script.is_file():
        stale = DouyinAPI._venv_stale_hint(workspace / "tools/analysis/.venv")
        if stale:
            raise TranscribeError(f"tools/analysis/.venv 不可用：{stale}", "tool_missing")
        raise TranscribeError("未检测到本地分析运行环境（tools/analysis/.venv），无法执行语音转录。", "tool_missing")

    cache_root = (workspace / "tools/analysis/cache").resolve()
    whisper_cache = cache_root / "whisper"
    separator_cache = cache_root / "audio_separator"
    hf_cache = cache_root / "huggingface"
    for folder in (whisper_cache, separator_cache, hf_cache):
        folder.mkdir(parents=True, exist_ok=True)

    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in {
            "PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
            "LOCALAPPDATA", "APPDATA", "PATHEXT", "COMSPEC",
            "CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES",
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
            "HF_ENDPOINT",
        }
    }
    if ffmpeg is not None:
        ffmpeg_dir = str(ffmpeg.parent)
        env["PATH"] = ffmpeg_dir + os.pathsep + env.get("PATH", "")
    env.update(
        PYTHONNOUSERSITE="1",
        PYTHONPATH=os.pathsep.join(str(p) for p in analysis_site_packages),
        PYTHONIOENCODING="utf-8",
        PYTHONUTF8="1",
        TORCH_HOME=str(cache_root / "torch"),
        XDG_CACHE_HOME=str(cache_root / "xdg"),
        HF_HOME=str(hf_cache),
        HUGGINGFACE_HUB_CACHE=str(hf_cache / "hub"),
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HUB_DISABLE_PROGRESS_BARS="1",
    )
    payload = {
        "video_path": str(media_path),
        "mode": mode,
        "model": model,
        "language": language,
        "device": device,
        "vocal_model": vocal_model,
        "download_source": download_source,
        "whisper_cache_dir": str(whisper_cache),
        "separator_cache_dir": str(separator_cache),
        "work_dir": str(work_dir) if work_dir else None,
        "ffmpeg_path": str(ffmpeg) if ffmpeg else None,
    }

    def handle_stderr_line(line: str) -> None:
        if on_phase is None or not line.startswith(PROGRESS_PREFIX):
            return
        raw = line[len(PROGRESS_PREFIX):].strip()
        if not raw or len(raw) > 8192:
            return
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if isinstance(event, dict) and isinstance(event.get("phase"), str):
            on_phase(event["phase"], event)

    code, stdout, stderr = _run_owned_subprocess(
        [str(analysis_python), "-u", "-B", str(worker_script)],
        cwd=workspace,
        env=env,
        stdin_data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        timeout=timeout,
        cancel_check=cancel_check,
        on_process=on_process,
        on_stderr_line=handle_stderr_line if on_phase is not None else None,
    )
    try:
        document = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        err_hint = stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:] or [""]
        raise TranscribeError(f"语音转录子进程返回无效结果（退出码 {code}）。{err_hint[0][:200]}", "transcribe_failed") from exc
    if not isinstance(document, dict):
        raise TranscribeError("语音转录子进程响应结构无效。", "transcribe_failed")
    if not document.get("ok"):
        err_code = str(document.get("code") or "transcribe_failed")
        if err_code not in ("tool_missing", "media_invalid", "transcribe_failed", "timed_out"):
            err_code = "transcribe_failed"
        message = str(document.get("message") or "语音转录失败。")[:400]
        raise TranscribeError(message, err_code)
    return document


def transcribe_video(media_path: Path, *,
                     workspace: Path | None = None,
                     ffmpeg: Path | None = None,
                     ffprobe: Path | None = None,
                     analysis_python: Path | None = None,
                     analysis_site_packages: list[Path] | None = None,
                     mode: str = DEFAULT_MODE,
                     model: str = DEFAULT_MODEL,
                     language: str | None = None,
                     device: str = "auto",
                     vocal_model: str | None = None,
                     download_source: str = "auto",
                     work_dir: Path | None = None,
                     on_phase=None,
                     cancel_check=None,
                     on_process=None) -> dict:
    """Standalone M3 pipeline: ffprobe audio check -> optional vocal separation -> faster-whisper."""
    root = (workspace or Path(__file__).resolve().parents[1]).resolve()
    ffmpeg_path = ffmpeg or find_ffmpeg(root)
    ffprobe_path = ffprobe or find_ffprobe(ffmpeg_path, root)
    if not ffmpeg_path or not ffprobe_path:
        raise TranscribeError("未检测到 FFmpeg/FFprobe，无法读取媒体音频信息。", "tool_missing")
    if mode not in ALLOWED_MODES:
        raise ValueError(f"不支持的转录模式：{mode}。")
    if model not in ALLOWED_MODELS:
        raise ValueError(f"不支持的转录模型：{model}。")
    language = _validate_language(language)

    media_path = checked_path(media_path)
    if cancel_check:
        cancel_check()
    if on_phase:
        on_phase("probing", {})
    probe = probe_media(media_path, ffprobe_path)

    if not probe["has_audio"]:
        return {
            **probe,
            "status": "skipped_no_audio",
            "language": "",
            "language_probability": None,
            "engine": "faster-whisper",
            "model": model,
            "mode": mode,
            "device": "none",
            "compute_type": "",
            "config": {
                "requested_mode": mode,
                "requested_model": model,
                "requested_language": language,
                "skip_reason": "no_audio_stream",
            },
            "segments": [],
            "segment_count": 0,
            "full_text": "",
        }

    if cancel_check:
        cancel_check()
    if on_phase:
        on_phase("separating" if mode == "vocal_sep" else "transcribing", {
            "mode": mode,
            "model": model,
        })

    worker_out = run_transcribe_worker(
        media_path,
        workspace=root,
        mode=mode,
        model=model,
        language=language,
        device=device,
        vocal_model=vocal_model,
        download_source=download_source,
        work_dir=work_dir,
        ffmpeg=ffmpeg_path,
        analysis_python=analysis_python,
        analysis_site_packages=analysis_site_packages,
        on_phase=on_phase,
        cancel_check=cancel_check,
        on_process=on_process,
    )

    segments = normalize_segments(worker_out.get("segments"), probe["duration_seconds"])
    status = "completed" if segments else "skipped_no_speech"
    full_text = "\n".join(seg["text"] for seg in segments)
    raw_prob = worker_out.get("language_probability")
    prob = None
    if isinstance(raw_prob, (int, float)) and not isinstance(raw_prob, bool) and math.isfinite(raw_prob):
        prob = round(min(max(0.0, float(raw_prob)), 1.0), 4)

    config = {
        "requested_mode": mode,
        "requested_model": model,
        "requested_language": language,
        "resolved_model": worker_out.get("resolved_model", model),
        "vad_filter": worker_out.get("vad_filter"),
        "vocal_separated": bool(worker_out.get("vocal_separated")),
        "vocal_model": worker_out.get("vocal_model"),
        "fallback_reason": worker_out.get("fallback_reason"),
        "model_downloaded": bool(worker_out.get("model_downloaded")),
        "download_source_used": worker_out.get("download_source_used"),
        "elapsed_model_download_seconds": worker_out.get("elapsed_model_download_seconds"),
        "elapsed_model_load_seconds": worker_out.get("elapsed_model_load_seconds"),
        "elapsed_audio_decode_seconds": worker_out.get("elapsed_audio_decode_seconds"),
        "elapsed_separate_seconds": worker_out.get("elapsed_separate_seconds"),
        "elapsed_transcribe_seconds": worker_out.get("elapsed_transcribe_seconds"),
        "vad_retry_used": bool(worker_out.get("vad_retry_used")),
        "filtered_hallucinations": worker_out.get("filtered_hallucinations", 0),
    }
    return {
        **probe,
        "status": status,
        "language": str(worker_out.get("language") or "")[:32],
        "language_probability": prob,
        "engine": str(worker_out.get("engine") or "faster-whisper")[:64],
        "model": str(worker_out.get("model") or model)[:128],
        "mode": mode,
        "device": str(worker_out.get("device") or "")[:32],
        "compute_type": str(worker_out.get("compute_type") or "")[:32],
        "config": config,
        "segments": segments,
        "segment_count": len(segments),
        "full_text": full_text,
    }


class TranscribeManager:
    """Bounded background M3 transcription runner (independent from M2 preprocess)."""

    def __init__(self, data_dir: Path, store, workspace: Path, *,
                 ffmpeg: Path | None = None,
                 analysis_python: Path | None = None,
                 analysis_site_packages: list[Path] | None = None):
        self.data_dir = checked_path(data_dir)
        self.staging = self.data_dir / ".frametrace-transcribe-staging"
        self.store = store
        self.workspace = Path(workspace).resolve()
        self.ffmpeg = ffmpeg
        self.analysis_python = analysis_python
        self.analysis_site_packages = analysis_site_packages
        self._tasks: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(1)
        self._processes: dict[str, subprocess.Popen] = {}
        self._workers: dict[str, threading.Thread] = {}
        self._closing = False
        self._clock = time.monotonic

    def capabilities(self) -> dict:
        if self.analysis_python is not None and self.analysis_site_packages is not None:
            ffmpeg_path = self.ffmpeg or find_ffmpeg(self.workspace)
            ffprobe_path = find_ffprobe(ffmpeg_path, self.workspace)
            ffmpeg_ready = bool(ffmpeg_path and ffprobe_path)
            has_fw, has_sep = _transcription_tools(self.analysis_python, self.analysis_site_packages)
            return {
                "ffmpeg": ffmpeg_ready,
                "ffmpeg_bin": bool(ffmpeg_path),
                "ffprobe": bool(ffprobe_path),
                "venv_stale": bool(DouyinAPI._venv_stale_hint(self.workspace / "tools/analysis/.venv")),
                "faster_whisper": has_fw,
                "vocal_separation": has_sep,
                "transcribe": ffmpeg_ready and has_fw,
            }
        return transcribe_capabilities(self.workspace, ffmpeg=self.ffmpeg)

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(task) for task in reversed(list(self._tasks.values()))]

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._tasks.get(task_id)
            return dict(task) if task else None

    def start(self, bookmark_id: int, *, mode: str = DEFAULT_MODE,
              model: str = DEFAULT_MODEL, language: str | None = None,
              force: bool = False) -> dict:
        if isinstance(bookmark_id, bool) or not isinstance(bookmark_id, int) or bookmark_id <= 0:
            raise ValueError("收藏编号必须是有效正整数。")
        if not isinstance(mode, str) or mode not in ALLOWED_MODES:
            raise ValueError("mode 仅支持 speech、music 或 vocal_sep。")
        if not isinstance(model, str) or model not in ALLOWED_MODELS:
            raise ValueError(f"model 仅支持：{', '.join(ALLOWED_MODELS)}。")
        language = _validate_language(language)
        if not isinstance(force, bool):
            raise ValueError("force 必须是布尔值。")

        bookmark = self.store.get(bookmark_id)
        if bookmark is None:
            raise TranscribeError("此收藏不存在或已删除。", "not_found")
        resolved = self.store.bookmark_download_media(bookmark_id)
        if resolved is None:
            raise TranscribeError("此收藏尚未下载或本地视频文件缺失，请先完成下载后再转录。", "media_not_downloaded")
        _, download_record, media_path = resolved

        caps = self.capabilities()
        if not caps["ffmpeg"] or not caps["faster_whisper"] or (mode == "vocal_sep" and not caps["vocal_separation"]):
            raise TranscribeError(transcribe_missing_message(caps, workspace=self.workspace, mode=mode), "tool_missing")

        current_sha = compute_media_sha256(media_path)
        existing = self.store.get_transcript_summary(bookmark_id)
        if (not force and existing is not None
                and existing.get("download_task_id") == download_record["id"]
                and existing.get("media_sha256") == current_sha
                and (existing.get("status") == "skipped_no_audio"
                     or (existing.get("mode") == mode and existing.get("model") == model
                         and (language is None or existing.get("language") == language)))):
            task_id = uuid.uuid4().hex
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            task = {
                "id": task_id,
                "bookmark_id": bookmark_id,
                "status": "completed",
                "phase": "completed",
                "reused": True,
                "transcript_status": existing["status"],
                "mode": existing["mode"],
                "model": existing["model"],
                "language": existing["language"],
                "segment_count": existing["segment_count"],
                "message": "已复用现有转录结果（如需重跑请传 force=true）。",
                "created_at": now,
                "completed_at": now,
            }
            with self._lock:
                self._trim_history()
                self._tasks[task_id] = task
            return dict(task)

        if not self._slots.acquire(blocking=False):
            raise TranscribeError("已有语音转录任务正在运行，请等待当前任务完成后再试。", "busy")

        task_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        task = {
            "id": task_id,
            "bookmark_id": bookmark_id,
            "status": "queued",
            "phase": "queued",
            "reused": False,
            "transcript_status": None,
            "mode": mode,
            "model": model,
            "language": language,
            "segment_count": None,
            "message": "等待语音转录开始。",
            "created_at": now,
        }
        with self._lock:
            if self._closing:
                self._slots.release()
                raise TranscribeError("服务正在停止，无法创建新任务。", "closing")
            self._trim_history()
            self._tasks[task_id] = task
            worker = threading.Thread(
                target=self._run,
                args=(
                    task_id, bookmark_id, bookmark["created_at"], bookmark["url"],
                    download_record, media_path, mode, model, language,
                ),
                daemon=True,
                name="transcribe-" + task_id[:8],
            )
            self._workers[task_id] = worker
            worker.start()
            return dict(task)

    def _trim_history(self) -> None:
        if len(self._tasks) >= 100:
            for key, item in list(self._tasks.items()):
                if key not in self._workers and item["status"] in ("completed", "failed", "cancelled"):
                    del self._tasks[key]
                    break

    def cancel_for_bookmark(self, bookmark_id: int) -> None:
        procs: list[subprocess.Popen] = []
        with self._lock:
            for tid, task in self._tasks.items():
                if task.get("bookmark_id") == bookmark_id and task["status"] in ("queued", "running"):
                    task.update(status="cancelling", message="原收藏已移除，正在取消语音转录任务。")
                    p = self._processes.get(tid)
                    if p is not None:
                        procs.append(p)
        for p in procs:
            stop_process(p, force=True)

    def cancel(self, task_id: str) -> dict | None:
        proc = None
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if task["status"] in ("queued", "running"):
                task.update(status="cancelling", message="正在取消语音转录任务。")
                proc = self._processes.get(task_id)
            snapshot = dict(task)
        if proc is not None:
            stop_process(proc, force=True)
        return snapshot

    def close(self) -> None:
        with self._lock:
            self._closing = True
            processes = list(self._processes.values())
            workers = list(self._workers.values())
            for task in self._tasks.values():
                if task["status"] in ("queued", "running"):
                    task.update(status="failed", message="服务已停止，语音转录已终止。")
        for proc in processes:
            stop_process(proc, force=True)
        for worker in workers:
            if worker is not threading.current_thread():
                worker.join(timeout=8)

    def _update(self, task_id: str, **values) -> None:
        with self._lock:
            task = self._tasks[task_id]
            if task["status"] in ("completed", "failed", "cancelling", "cancelled"):
                return
            task.update(values)

    def _set_process(self, task_id: str, proc: subprocess.Popen | None) -> None:
        with self._lock:
            if proc is None:
                self._processes.pop(task_id, None)
            else:
                self._processes[task_id] = proc

    def _check_abort(self, task_id: str, deadline: float) -> None:
        with self._lock:
            if self._closing:
                raise TranscribeError("服务已停止，语音转录已终止。", "cancelled")
            if self._tasks[task_id]["status"] == "cancelling":
                raise TranscribeError("语音转录任务已取消。", "cancelled")
        if self._clock() >= deadline:
            raise TranscribeError("语音转录达到总时长上限（40 分钟），任务已停止。", "timed_out")

    def _run(self, task_id: str, bookmark_id: int, bm_created_at: str, bm_url: str,
             download_record: dict, media_path: Path,
             mode: str, model: str, language: str | None) -> None:
        work_dir = self.staging / task_id
        deadline = self._clock() + TOTAL_TIMEOUT
        try:
            checked_path(self.staging)
            self.staging.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=False)

            self._update(task_id, status="running", phase="probing", message="正在检查媒体音轨信息。")

            def on_phase(phase: str, _info: dict):
                messages = {
                    "probing": "正在用 FFprobe 检查音轨信息。",
                    "separating": "正在使用 GPU 分离纯净人声轨并准备转录。",
                    "transcribing": "正在使用 faster-whisper 转录语音与时间码。",
                }
                self._update(task_id, phase=phase, message=messages.get(phase, "正在处理语音转录。"))

            result = transcribe_video(
                media_path,
                workspace=self.workspace,
                ffmpeg=self.ffmpeg,
                analysis_python=self.analysis_python,
                analysis_site_packages=self.analysis_site_packages,
                mode=mode,
                model=model,
                language=language,
                work_dir=work_dir,
                on_phase=on_phase,
                cancel_check=lambda: self._check_abort(task_id, deadline),
                on_process=lambda proc: self._set_process(task_id, proc),
            )
            self._check_abort(task_id, deadline)
            self._update(task_id, phase="saving", message="正在写入带时间戳的转录句段。")

            saved = self.store.save_transcript(bookmark_id, {
                "download_task_id": download_record["id"],
                "media_relpath": download_record["files"][0],
                "media_sha256": result["media_sha256"],
                "duration_seconds": result["duration_seconds"],
                "has_audio": result["has_audio"],
                "status": result["status"],
                "language": result["language"],
                "language_probability": result["language_probability"],
                "engine": result["engine"],
                "model": result["model"],
                "mode": result["mode"],
                "device": result["device"],
                "compute_type": result["compute_type"],
                "config": result["config"],
                "segments": result["segments"],
            }, expected_created_at=bm_created_at, expected_url=bm_url)

            done_messages = {
                "skipped_no_audio": "视频不含音轨，已自动跳过语音转录。",
                "skipped_no_speech": "未检测到有效人声或歌词（可能为纯配乐），已跳过。",
                "completed": f"已完成转录（语种 {saved['language'] or '未知'}，共 {saved['segment_count']} 条句段）。",
            }
            with self._lock:
                task = self._tasks[task_id]
                if task["status"] == "cancelling":
                    task.update(status="cancelled", phase="cancelled", message="语音转录任务已取消。")
                else:
                    task.update(
                        status="completed",
                        phase="completed",
                        transcript_status=saved["status"],
                        language=saved["language"],
                        segment_count=saved["segment_count"],
                        device=saved["device"],
                        completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        message=done_messages.get(saved["status"], "转录完成。"),
                    )
        except Exception as exc:
            with self._lock:
                task = self._tasks[task_id]
                cancelled = task["status"] == "cancelling" or (isinstance(exc, TranscribeError) and exc.code == "cancelled")
                if cancelled:
                    task.update(status="cancelled", phase="cancelled", message="语音转录任务已取消，原有数据保持不变。")
                else:
                    code = exc.code if isinstance(exc, (TranscribeError, ToolError)) else "transcribe_failed"
                    msg = str(exc) if isinstance(exc, (TranscribeError, ValueError, ToolError)) else "语音转录失败，请重试。"
                    task.update(status="failed", phase="failed", error_code=code, message=msg[:400])
        finally:
            if work_dir.exists():
                shutil.rmtree(work_dir, ignore_errors=True)
            with self._lock:
                self._processes.pop(task_id, None)
                self._workers.pop(task_id, None)
            self._slots.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FrameTrace M3 本地语音与 MV 歌词转录 CLI")
    parser.add_argument("video", nargs="?", help="本地视频/音频文件路径")
    parser.add_argument("--mode", choices=ALLOWED_MODES, default=DEFAULT_MODE, help="转录模式（speech / music / vocal_sep）")
    parser.add_argument("--model", choices=ALLOWED_MODELS, default=DEFAULT_MODEL, help="Whisper 模型（默认 large-v3-turbo）")
    parser.add_argument("--language", default=None, help="可选语种代码（如 zh、en、ja），默认自动检测")
    parser.add_argument("--device", choices=ALLOWED_DEVICES, default="auto", help="计算设备（auto / cuda / cpu）")
    parser.add_argument("--check", action="store_true", help="仅检查本机转录依赖状态")
    args = parser.parse_args(argv)

    workspace = Path(__file__).resolve().parents[1]
    if args.check:
        print(json.dumps(transcribe_capabilities(workspace), ensure_ascii=False, indent=2))
        return 0
    if not args.video:
        parser.error("请提供媒体文件路径，或使用 --check。")
    work_dir = workspace / "tests/.tmp" / f"cli-transcribe-{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = transcribe_video(
            Path(args.video),
            workspace=workspace,
            mode=args.mode,
            model=args.model,
            language=args.language,
            device=args.device,
            work_dir=work_dir,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (TranscribeError, ToolError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
