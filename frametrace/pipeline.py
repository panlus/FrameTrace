"""M5 one-click end-to-end analysis pipeline: M2 preprocess -> M3 transcribe -> M4 report.

Reuses intact M2/M3 artifacts automatically unless explicitly forced, persists each stage
atomically so partial progress is never lost on retry, and isolates failures per stage.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import uuid

from .ai_providers import AIProviderStore, MAX_ALLOWED_FRAMES, live_modalities
from .analyze import (
    AnalyzeError,
    DEFAULT_TEMPLATE,
    DEFAULT_VISION_MODE,
    run_bookmark_analysis,
    validate_analysis_options,
)
from .download_files import checked_path
from .downloads import stop_process
from .preprocess import (
    ALLOWED_DETECTORS,
    DEFAULT_DETECTOR,
    DEFAULT_MAX_FRAME_WIDTH,
    DEFAULT_MAX_KEYFRAME_INTERVAL,
    PreprocessError,
    _publish_staging_dir,
    detector_matches,
    preprocess_missing_message,
    preprocess_video,
)
from .storage import LibraryStore, compute_media_sha256
from .tools import ToolError
from .transcribe import (
    ALLOWED_MODELS,
    ALLOWED_MODES,
    DEFAULT_MODEL,
    DEFAULT_MODE,
    TranscribeError,
    _validate_language,
    transcribe_video,
)

PIPELINE_TOTAL_TIMEOUT = 3600.0
PIPELINE_TRANSCRIBE_MODES = ("auto",) + ALLOWED_MODES + ("none",)
MIN_FRAME_WIDTH = 640
MAX_FRAME_WIDTH = 2560
MAX_ERROR_LOG_BYTES = 256 * 1024


def _fmt_mmss(seconds: float | int | None) -> str:
    if seconds is None or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
        return "00:00"
    total = int(round(seconds))
    mins, secs = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"


def _prep_interval_ok(existing_prep: dict | None, requested_interval: float) -> bool:
    cfg = existing_prep.get("detector_config") if isinstance(existing_prep, dict) else None
    raw = cfg.get("max_keyframe_interval") if isinstance(cfg, dict) else None
    try:
        cached = float(raw) if raw is not None else float(DEFAULT_MAX_KEYFRAME_INTERVAL)
    except (TypeError, ValueError):
        cached = float(DEFAULT_MAX_KEYFRAME_INTERVAL)
    return cached <= float(requested_interval) + 0.01


def _prep_width_ok(existing_prep: dict | None, requested_width: int) -> bool:
    cfg = existing_prep.get("detector_config") if isinstance(existing_prep, dict) else None
    raw = cfg.get("max_frame_width") if isinstance(cfg, dict) else None
    try:
        cached = int(raw) if raw is not None else int(DEFAULT_MAX_FRAME_WIDTH)
    except (TypeError, ValueError):
        cached = int(DEFAULT_MAX_FRAME_WIDTH)
    return cached >= int(requested_width)


class PipelineError(ToolError):
    """Structured retryable end-to-end pipeline error."""

    def __init__(self, message: str, code: str = "pipeline_failed"):
        super().__init__(message, code)


class PipelineManager:
    """Orchestrates M2 -> M3 -> M4 for a downloaded bookmark with stage reuse & cancellation."""

    def __init__(self, data_dir: Path, store: LibraryStore, provider_store: AIProviderStore,
                 preprocess_mgr, transcribe_mgr, workspace: Path, *, local_ai_mgr=None,
                 coord_lock: threading.RLock | None = None):
        self.data_dir = checked_path(data_dir)
        self.analysis_dir = store.analysis_directory
        self.staging_preprocess = self.data_dir / ".frametrace-analysis-staging"
        self.staging_transcribe = self.data_dir / ".frametrace-transcribe-staging"
        self.store = store
        self.provider_store = provider_store
        self.preprocess_mgr = preprocess_mgr
        self.transcribe_mgr = transcribe_mgr
        self.local_ai_mgr = local_ai_mgr
        self.workspace = Path(workspace).resolve()
        self._coord_lock = coord_lock if coord_lock is not None else threading.RLock()
        self._tasks: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(4)
        self._gpu_lock = threading.Lock()
        self._processes: dict[str, subprocess.Popen] = {}
        self._workers: dict[str, threading.Thread] = {}
        self._closing = False
        self._clock = time.monotonic

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(t) for t in reversed(list(self._tasks.values()))]

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            t = self._tasks.get(task_id)
            return dict(t) if t else None

    def start(self, bookmark_id: int, *,
              provider_id: str | None = None,
              vision_provider_id: str | None = None,
              model: str | None = None,
              vision_model: str | None = None,
              vision_mode: str = DEFAULT_VISION_MODE,
              template: str = DEFAULT_TEMPLATE,
              report_language: str = "zh",
              thinking_enabled: bool | None = None,
              reasoning_effort: str | None = None,
              temperature: float | None = None,
              max_tokens: int | None = None,
              detector: str = DEFAULT_DETECTOR,
              max_keyframe_interval: float | None = None,
              max_frame_width: int | None = None,
              transcribe_mode: str = DEFAULT_MODE,
              transcribe_model: str = DEFAULT_MODEL,
              transcribe_language: str | None = None,
              prompt_focus: str = "",
              max_frames: int | None = None,
              force_preprocess: bool = False,
              force_transcribe: bool = False,
              reuse_vision_cache: bool = True,
              web_search: bool = False) -> dict:
        if isinstance(bookmark_id, bool) or not isinstance(bookmark_id, int) or bookmark_id <= 0:
            raise ValueError("收藏编号必须是有效正整数。")
        if provider_id is not None and (not isinstance(provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", provider_id)):
            raise ValueError("provider_id 无效。")
        if vision_provider_id is not None and (not isinstance(vision_provider_id, str) or not re.fullmatch(r"[a-f0-9]{16,32}", vision_provider_id)):
            raise ValueError("vision_provider_id 无效。")
        if not isinstance(detector, str) or detector not in ALLOWED_DETECTORS:
            raise ValueError("detector 参数不受支持。")
        if max_keyframe_interval is None:
            req_interval = float(DEFAULT_MAX_KEYFRAME_INTERVAL)
        elif (isinstance(max_keyframe_interval, bool)
              or not isinstance(max_keyframe_interval, (int, float))
              or not math.isfinite(max_keyframe_interval)
              or not 1.0 <= float(max_keyframe_interval) <= 60.0):
            raise ValueError("max_keyframe_interval 必须是 1 到 60 之间的秒数。")
        else:
            req_interval = round(float(max_keyframe_interval), 2)
        if max_frame_width is None:
            req_width = int(DEFAULT_MAX_FRAME_WIDTH)
        elif isinstance(max_frame_width, bool) or not isinstance(max_frame_width, int) or not MIN_FRAME_WIDTH <= max_frame_width <= MAX_FRAME_WIDTH:
            raise ValueError(f"max_frame_width 必须是 {MIN_FRAME_WIDTH} 到 {MAX_FRAME_WIDTH} 之间的整数像素值。")
        else:
            req_width = int(max_frame_width)
        if not isinstance(transcribe_mode, str) or transcribe_mode not in PIPELINE_TRANSCRIBE_MODES:
            raise ValueError("transcribe_mode 仅支持 auto、speech、music、vocal_sep 或 none。")
        if not isinstance(transcribe_model, str) or transcribe_model not in ALLOWED_MODELS:
            raise ValueError("transcribe_model 不受支持。")
        tr_lang = _validate_language(transcribe_language)
        opts = validate_analysis_options(
            template=template, report_language=report_language,
            model=model, vision_model=vision_model, vision_mode=vision_mode,
            thinking_enabled=thinking_enabled, reasoning_effort=reasoning_effort,
            temperature=temperature, max_tokens=max_tokens,
            max_frames=max_frames, prompt_focus=prompt_focus,
            reuse_vision_cache=reuse_vision_cache, web_search=web_search,
        )
        for flag_name, flag in (("force_preprocess", force_preprocess), ("force_transcribe", force_transcribe)):
            if type(flag) is not bool:
                raise ValueError(f"{flag_name} 必须是布尔值。")

        bookmark = self.store.get(bookmark_id)
        if bookmark is None:
            raise PipelineError("此收藏不存在或已删除。", "not_found")
        resolved = self.store.bookmark_download_media(bookmark_id)
        if resolved is None:
            raise PipelineError("此收藏尚未下载本地视频，请先完成下载后再启动深度分析。", "media_not_downloaded")
        _, download_record, media_path = resolved

        provider = self.provider_store.get_secret(provider_id) if provider_id else self.provider_store.get_default_secret()
        if provider is None:
            raise PipelineError("尚未配置 AI 模型 API，请先到「设置 → AI 模型与分析 API」填写（如 DeepSeek API Key）。", "provider_missing")
        if vision_provider_id:
            vp = self.provider_store.get_secret(vision_provider_id)
            if vp is None:
                raise PipelineError("指定的视觉模型配置不存在。", "provider_missing")
            modalities = live_modalities(vp)
            has_vision = modalities[0] if modalities is not None else vp["supports_vision"]
            if not has_vision and not opts["vision_model"]:
                raise PipelineError("指定的视觉模型不支持图片输入。", "vision_required")

        # Validate local tool availability only if that stage actually needs to execute.
        current_media_sha = compute_media_sha256(media_path)
        existing_prep = self.store.get_preprocess(bookmark_id)
        need_prep = force_preprocess or not (
            existing_prep is not None
            and existing_prep.get("files_intact")
            and existing_prep.get("download_task_id") == download_record["id"]
            and existing_prep.get("media_sha256") == current_media_sha
            and detector_matches(detector, existing_prep.get("detector"))
            and _prep_interval_ok(existing_prep, req_interval)
            and _prep_width_ok(existing_prep, req_width)
        )
        if need_prep:
            pcaps = self.preprocess_mgr.capabilities()
            if (
                not pcaps["preprocess"]
                or (detector == "transnetv2" and not pcaps.get("transnetv2"))
                or (detector.startswith("pyscenedetect") and not pcaps.get("pyscenedetect"))
            ):
                raise PipelineError(preprocess_missing_message(pcaps, workspace=self.workspace, detector=detector), "tool_missing")

        # Atomically check local AI setup state and register this analysis task under coord_lock.
        effective_model = opts["model"] or provider["model"]
        task_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        task = {
            "id": task_id,
            "bookmark_id": bookmark_id,
            "bookmark_title": bookmark["title"],
            "status": "queued",
            "phase": "queued",
            "percent": 0,
            "provider_id": provider["id"],
            "provider_name": provider["name"],
            "model": effective_model,
            "template": opts["template"],
            "report_language": opts["report_language"],
            "detector": detector,
            "transcribe_mode": transcribe_mode,
            "transcribe_language": tr_lang or "",
            "report_id": None,
            "steps": {"preprocess": "pending", "transcribe": "pending", "analyze": "pending"},
            "timings": {},
            "warnings": [],
            "message": f"排队中，准备使用「{provider['name']} / {effective_model}」执行深度分析。",
            "created_at": now,
        }
        with self._coord_lock:
            if self.local_ai_mgr is not None and hasattr(self.local_ai_mgr, "is_setup_busy") and self.local_ai_mgr.is_setup_busy():
                raise PipelineError("本地 AI 环境正在安装或修复，请等待完成后再启动深度分析。", "busy")
            if not self._slots.acquire(blocking=False):
                raise PipelineError("同时进行的深度分析任务已达上限（4 个），请等待其中一个完成后再启动。", "busy")
            with self._lock:
                if self._closing:
                    self._slots.release()
                    raise PipelineError("服务正在停止，无法创建新任务。", "closing")
                if len(self._tasks) >= 100:
                    for key, item in list(self._tasks.items()):
                        if key not in self._workers and item["status"] in ("completed", "failed", "cancelled"):
                            del self._tasks[key]
                            break
                self._tasks[task_id] = task
                worker = threading.Thread(
                    target=self._run,
                    args=(
                        task_id, bookmark_id, bookmark["created_at"], bookmark["url"],
                        download_record, media_path, current_media_sha,
                        provider["id"], vision_provider_id, detector, req_interval, req_width,
                        transcribe_mode, transcribe_model, tr_lang,
                        opts, force_preprocess, force_transcribe,
                    ),
                    daemon=True,
                    name="pipeline-" + task_id[:8],
                )
                self._workers[task_id] = worker
                worker.start()
                return dict(task)

    def cancel_for_bookmark(self, bookmark_id: int) -> None:
        procs: list[subprocess.Popen] = []
        with self._lock:
            for tid, task in self._tasks.items():
                if task.get("bookmark_id") == bookmark_id and task["status"] in ("queued", "running"):
                    task.update(status="cancelling", message="原收藏已移除，正在取消深度分析任务。")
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
                task.update(status="cancelling", message="正在取消深度分析任务。")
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
                    task.update(status="failed", message="服务已停止，深度分析任务已终止。")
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

    def _set_step(self, task_id: str, step: str, state: str) -> None:
        with self._lock:
            task = self._tasks[task_id]
            if task["status"] in ("completed", "failed", "cancelling", "cancelled"):
                return
            steps = dict(task.get("steps") or {})
            steps[step] = state
            task["steps"] = steps

    def _set_process(self, task_id: str, proc: subprocess.Popen | None) -> None:
        with self._lock:
            if proc is None:
                self._processes.pop(task_id, None)
            else:
                self._processes[task_id] = proc

    def _check_abort(self, task_id: str, deadline: float) -> None:
        with self._lock:
            if self._closing or self._tasks[task_id]["status"] == "cancelling":
                raise PipelineError("深度分析任务已取消。", "cancelled")
        if self._clock() >= deadline:
            raise PipelineError("深度分析超过总时长上限，任务已停止。", "timed_out")

    def _acquire_gpu(self, task_id: str, deadline: float, waiting_message: str) -> None:
        if self._gpu_lock.acquire(blocking=False):
            return
        self._update(task_id, status="queued", phase="queued", message=waiting_message)
        while not self._gpu_lock.acquire(timeout=0.25):
            self._check_abort(task_id, deadline)
        try:
            self._check_abort(task_id, deadline)
        except Exception:
            self._gpu_lock.release()
            raise

    def _log_failure(self, *, task_id: str, bookmark_id: int, provider_name: str, model: str,
                     reasoning_effort: str, phase: str, error_code: str, message: str, elapsed_seconds: float) -> None:
        """Append one compact, secret-free diagnostic line to data/analysis_errors.log."""
        try:
            log_path = self.data_dir / "analysis_errors.log"
            checked_path(self.data_dir)
            if not log_path.resolve().is_relative_to(self.workspace):
                return
            if log_path.exists() and log_path.stat().st_size > MAX_ERROR_LOG_BYTES:
                tail = log_path.read_bytes()[-MAX_ERROR_LOG_BYTES // 2:]
                nl = tail.find(b"\n")
                log_path.write_bytes(tail[nl + 1:] if nl != -1 else tail)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "task_id": task_id,
                "bookmark_id": bookmark_id,
                "provider_name": provider_name,
                "model": model,
                "reasoning_effort": reasoning_effort,
                "phase": phase,
                "error_code": error_code,
                "elapsed_seconds": round(max(0.0, elapsed_seconds), 1),
                "message": message[:400],
            }
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _log_timings(self, *, task_id: str, bookmark_id: int, status: str, timings: dict) -> None:
        """Append one compact, secret-free stage timing record to data/analysis_timings.log."""
        try:
            log_path = self.data_dir / "analysis_timings.log"
            checked_path(self.data_dir)
            if not log_path.resolve().is_relative_to(self.workspace):
                return
            if log_path.exists() and log_path.stat().st_size > MAX_ERROR_LOG_BYTES:
                tail = log_path.read_bytes()[-MAX_ERROR_LOG_BYTES // 2:]
                nl = tail.find(b"\n")
                log_path.write_bytes(tail[nl + 1:] if nl != -1 else tail)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "task_id": task_id,
                "bookmark_id": bookmark_id,
                "status": status,
                **timings,
            }
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _run(self, task_id: str, bookmark_id: int, bm_created_at: str, bm_url: str,
             download_record: dict, media_path: Path, current_media_sha: str,
             provider_id: str, vision_provider_id: str | None, detector: str,
             max_keyframe_interval: float, max_frame_width: int,
             transcribe_mode: str, transcribe_model: str, transcribe_language: str | None,
             opts: dict, force_preprocess: bool, force_transcribe: bool) -> None:
        started_at = self._clock()
        deadline = started_at + PIPELINE_TOTAL_TIMEOUT
        prep_staging: Path | None = None
        tr_staging: Path | None = None
        warnings: list[str] = []
        timings: dict = {}
        final_status = "failed"
        try:
            self._update(task_id, status="running", phase="preprocessing", percent=5, message="步骤 1/3：检查或切分视频镜头与关键帧…")

            def _prep_reusable():
                ep = self.store.get_preprocess(bookmark_id)
                ok = (
                    not force_preprocess
                    and ep is not None
                    and ep.get("files_intact")
                    and ep.get("download_task_id") == download_record["id"]
                    and ep.get("media_sha256") == current_media_sha
                    and detector_matches(detector, ep.get("detector"))
                    and _prep_interval_ok(ep, max_keyframe_interval)
                    and _prep_width_ok(ep, max_frame_width)
                )
                return ep if ok else None

            def _tr_reusable():
                et = self.store.get_transcript_summary(bookmark_id)
                if (
                    force_transcribe
                    or et is None
                    or et.get("download_task_id") != download_record["id"]
                    or et.get("media_sha256") != current_media_sha
                ):
                    return None
                if et.get("status") == "skipped_no_audio" or transcribe_mode == "auto":
                    return et
                lm = (not transcribe_language) or (et.get("language") == transcribe_language)
                if et.get("mode") == transcribe_mode and et.get("model") == transcribe_model and lm:
                    return et
                return None

            # --- Stage 1: M2 Preprocess (serialize local GPU/CPU only when compute is needed) ---
            media_has_audio: bool | None = None
            media_duration: float = 0.0
            reusable_prep = _prep_reusable()
            if reusable_prep is not None:
                if "has_audio" in reusable_prep and reusable_prep.get("has_audio") is not None:
                    media_has_audio = bool(reusable_prep["has_audio"])
                media_duration = float(reusable_prep.get("duration_seconds") or 0.0)
                self._set_step(task_id, "preprocess", "reused")
                self._update(task_id, percent=35, message=f"步骤 1/3：已复用现有镜头切分（{reusable_prep['shot_count']} 镜头 / {reusable_prep['frame_count']} 帧）。")
            else:
                self._acquire_gpu(task_id, deadline, "排队等待本地显卡完成另一视频的镜头切分…")
                try:
                    self._update(task_id, status="running", phase="preprocessing", percent=8, message="步骤 1/3：正在切分视频镜头与关键帧…")
                    reusable_prep = _prep_reusable()
                    if reusable_prep is not None:
                        if "has_audio" in reusable_prep and reusable_prep.get("has_audio") is not None:
                            media_has_audio = bool(reusable_prep["has_audio"])
                        media_duration = float(reusable_prep.get("duration_seconds") or 0.0)
                        self._set_step(task_id, "preprocess", "reused")
                        self._update(task_id, percent=35, message=f"步骤 1/3：已复用现有镜头切分（{reusable_prep['shot_count']} 镜头 / {reusable_prep['frame_count']} 帧）。")
                    else:
                        self._set_step(task_id, "preprocess", "running")
                        run_id = uuid.uuid4().hex
                        checked_path(self.staging_preprocess)
                        self.staging_preprocess.mkdir(parents=True, exist_ok=True)
                        prep_staging = self.staging_preprocess / run_id
                        prep_staging.mkdir(parents=True, exist_ok=False)
                        final_dir = self.analysis_dir / f"bookmark-{bookmark_id}" / run_id

                        def on_prep_phase(phase: str, info: dict):
                            if phase == "detecting":
                                self._update(task_id, phase="preprocessing", percent=15, message="步骤 1/3：正在检测视频镜头边界…")
                            elif phase == "extracting":
                                done = int(info.get("extracted_frames") or 0)
                                total = int(info.get("total_frames") or 1)
                                pct = 20 + int(15 * min(done, total) / max(1, total))
                                self._update(task_id, phase="preprocessing", percent=pct, message=f"步骤 1/3：正在提取代表关键帧（{done}/{total}）…")

                        prep_t0 = self._clock()
                        prep_res = preprocess_video(
                            media_path,
                            prep_staging,
                            workspace=self.workspace,
                            ffmpeg=self.preprocess_mgr.ffmpeg,
                            analysis_python=self.preprocess_mgr.analysis_python,
                            analysis_site_packages=self.preprocess_mgr.analysis_site_packages,
                            detector=detector,
                            max_keyframe_interval=max_keyframe_interval,
                            max_width=max_frame_width,
                            relpath_prefix=f"bookmark-{bookmark_id}/{run_id}",
                            on_phase=on_prep_phase,
                            cancel_check=lambda: self._check_abort(task_id, deadline),
                            on_process=lambda p: self._set_process(task_id, p),
                        )
                        timings["preprocess_seconds"] = round(max(0.0, self._clock() - prep_t0), 2)
                        self._check_abort(task_id, deadline)
                        self.analysis_dir.mkdir(parents=True, exist_ok=True)
                        _publish_staging_dir(prep_staging, final_dir, self.analysis_dir)
                        prep_staging = None
                        try:
                            self.store.save_preprocess(bookmark_id, {
                                "run_id": run_id,
                                "download_task_id": download_record["id"],
                                "media_relpath": download_record["files"][0],
                                "media_sha256": prep_res["media_sha256"],
                                "duration_seconds": prep_res["duration_seconds"],
                                "width": prep_res["width"],
                                "height": prep_res["height"],
                                "fps": prep_res["fps"],
                                "video_codec": prep_res["video_codec"],
                                "audio_codec": prep_res["audio_codec"],
                                "has_audio": prep_res["has_audio"],
                                "detector": prep_res["detector"],
                                "detector_config": prep_res["detector_config"],
                                "shots": prep_res["shots"],
                            }, expected_created_at=bm_created_at, expected_url=bm_url)
                        except Exception:
                            self.store._remove_analysis_dir(final_dir)
                            raise
                        self.store.cleanup_unreferenced_analysis_runs(bookmark_id)
                        if "has_audio" in prep_res and prep_res.get("has_audio") is not None:
                            media_has_audio = bool(prep_res["has_audio"])
                        media_duration = float(prep_res.get("duration_seconds") or 0.0)
                        self._set_step(task_id, "preprocess", "completed")
                        self._update(task_id, percent=35, timings=dict(timings), message=f"步骤 1/3：镜头切分完成（{prep_res['shot_count']} 镜头 / {prep_res['frame_count']} 帧）。")
                finally:
                    self._gpu_lock.release()

            self._check_abort(task_id, deadline)

            # --- Stage 2: M3 Transcribe (serialize local GPU only when compute is needed) ---
            # Only an explicit skip on this media should carry over to auto.
            previous_skip = (transcribe_mode == "auto" and not force_transcribe
                             and self.store.last_report_skipped_transcript(bookmark_id, current_media_sha))
            existing_tr_summary = self.store.get_transcript_summary(bookmark_id)
            matching_tr_summary = (
                existing_tr_summary
                if existing_tr_summary is not None and existing_tr_summary.get("media_sha256") == current_media_sha
                else None
            )
            if previous_skip and matching_tr_summary is None:
                effective_tr_mode = "none"
            elif transcribe_mode == "auto":
                prev_mode = matching_tr_summary.get("mode") if isinstance(matching_tr_summary, dict) else None
                effective_tr_mode = prev_mode if prev_mode in ALLOWED_MODES else DEFAULT_MODE
            else:
                effective_tr_mode = transcribe_mode

            transcript_usable = False
            transcript_reason = "skipped_by_user" if effective_tr_mode == "none" else "skipped_unavailable"
            if effective_tr_mode == "none":
                self._set_step(task_id, "transcribe", "skipped")
                self._update(task_id, phase="transcribing", percent=65, message="步骤 2/3：已跳过语音转录（无旁白 / 纯视觉模式）。")
            else:
                reusable_tr = _tr_reusable()
                if reusable_tr is not None:
                    transcript_usable = True
                    self._set_step(task_id, "transcribe", "reused")
                    self._update(task_id, phase="transcribing", percent=65, message="步骤 2/3：已复用现有语音/歌词转录结果。")
                elif media_has_audio is False:
                    self.store.save_transcript(bookmark_id, {
                        "download_task_id": download_record["id"],
                        "media_relpath": download_record["files"][0],
                        "media_sha256": current_media_sha,
                        "duration_seconds": media_duration,
                        "has_audio": False,
                        "status": "skipped_no_audio",
                        "language": "",
                        "language_probability": None,
                        "engine": "faster-whisper",
                        "model": transcribe_model,
                        "mode": effective_tr_mode,
                        "device": "none",
                        "compute_type": "",
                        "config": {
                            "requested_mode": effective_tr_mode,
                            "requested_model": transcribe_model,
                            "requested_language": transcribe_language,
                            "skip_reason": "no_audio_stream",
                        },
                        "segments": [],
                    }, expected_created_at=bm_created_at, expected_url=bm_url)
                    transcript_usable = True
                    transcript_reason = "skipped_no_audio"
                    self._set_step(task_id, "transcribe", "skipped_no_audio")
                    self._update(task_id, phase="transcribing", percent=65, message="步骤 2/3：视频无音轨，已跳过语音转录并继续视觉分析。")
                else:
                    tcaps = self.transcribe_mgr.capabilities()
                    if not tcaps["transcribe"] or (effective_tr_mode == "vocal_sep" and not tcaps["vocal_separation"]):
                        self._set_step(task_id, "transcribe", "skipped")
                        warnings.append("语音转录组件不可用，已跳过转录并仅基于镜头与关键帧继续分析。")
                        self._update(task_id, phase="transcribing", percent=65, warnings=list(warnings), message="步骤 2/3：语音转录环境未就绪，已跳过并继续视觉分析。")
                    else:
                        dl_source = self.local_ai_mgr.get_download_source() if self.local_ai_mgr is not None else "auto"
                        pre_dl_seconds = 0.0
                        pre_dl_source: str | None = None
                        skip_after_dl_failure = False

                        def _emit_dl_progress(info: dict) -> None:
                            custom_msg = info.get("message")
                            raw_pct = info.get("percent")
                            dl_pct = float(raw_pct) if isinstance(raw_pct, (int, float)) and math.isfinite(raw_pct) else None
                            mapped = 41 + int(8 * min(100.0, max(0.0, dl_pct)) / 100.0) if dl_pct is not None else 42
                            if custom_msg:
                                msg = f"步骤 2/3：{custom_msg}"
                            else:
                                src_name = {"modelscope": "魔搭社区", "hf_mirror": "HF 镜像", "huggingface": "Hugging Face", "auto": "自动源"}.get(str(info.get("source") or ""), str(info.get("source") or ""))
                                pct_txt = f" {dl_pct:.0f}%" if dl_pct is not None else ""
                                spd = info.get("speed_bps")
                                spd_txt = f" · {spd / 1048576:.1f} MiB/s" if isinstance(spd, (int, float)) and spd > 0 else ""
                                msg = f"步骤 2/3：首次使用，正在下载语音模型（{src_name}{pct_txt}{spd_txt}）…"
                            self._update(task_id, phase="transcribing", percent=mapped, message=msg)

                        # Download large-v3-turbo BEFORE acquiring GPU slot and OUTSIDE the 30-min
                        # transcribe subprocess timeout / 60-min pipeline total timeout so slow networks
                        # (e.g., 512 KiB/s -> ~52 min) do not abort an active model download.
                        if self.local_ai_mgr is not None and hasattr(self.local_ai_mgr, "ensure_whisper_model"):
                            self._update(task_id, status="running", phase="transcribing", percent=40, message="步骤 2/3：检查语音模型缓存…")
                            dl_wall_t0 = self._clock()
                            try:
                                _, used_src, dl_elapsed = self.local_ai_mgr.ensure_whisper_model(
                                    model=transcribe_model,
                                    source=dl_source,
                                    on_progress=_emit_dl_progress,
                                    cancel_check=lambda: self._check_abort(task_id, math.inf),
                                )
                            except ToolError as exc:
                                if exc.code == "cancelled":
                                    raise PipelineError(str(exc), "cancelled") from exc
                                skip_after_dl_failure = True
                                transcript_reason = "failed"
                                self._set_step(task_id, "transcribe", "skipped")
                                warnings.append(f"语音模型下载失败，已跳过语音转录并继续视觉分析：{exc}")
                                self._update(task_id, phase="transcribing", percent=65, warnings=list(warnings), message="步骤 2/3：语音模型下载失败，已跳过语音转录并继续视觉分析。")
                            except Exception as exc:
                                skip_after_dl_failure = True
                                transcript_reason = "failed"
                                self._set_step(task_id, "transcribe", "skipped")
                                warnings.append(f"语音模型下载失败，已跳过语音转录并继续视觉分析：{exc}")
                                self._update(task_id, phase="transcribing", percent=65, warnings=list(warnings), message="步骤 2/3：语音模型下载失败，已跳过语音转录并继续视觉分析。")
                            else:
                                if used_src not in ("cached", "skipped"):
                                    pre_dl_seconds = dl_elapsed or round(max(0.0, self._clock() - dl_wall_t0), 3)
                                    pre_dl_source = used_src
                                    timings["model_download_seconds"] = pre_dl_seconds
                                    timings["download_source_used"] = used_src
                            finally:
                                dl_wall = max(0.0, self._clock() - dl_wall_t0)
                                deadline += dl_wall

                        if skip_after_dl_failure:
                            self._check_abort(task_id, deadline)
                        else:
                            self._acquire_gpu(task_id, deadline, "排队等待本地显卡完成另一视频的语音转录…")
                            try:
                                self._update(task_id, status="running", phase="transcribing", percent=40, message="步骤 2/3：准备执行语音/歌词转录…")
                                reusable_tr = _tr_reusable()
                                if reusable_tr is not None:
                                    transcript_usable = True
                                    self._set_step(task_id, "transcribe", "reused")
                                    self._update(task_id, phase="transcribing", percent=65, message="步骤 2/3：已复用现有语音/歌词转录结果。")
                                else:
                                    self._set_step(task_id, "transcribe", "running")
                                    checked_path(self.staging_transcribe)
                                    self.staging_transcribe.mkdir(parents=True, exist_ok=True)
                                    tr_staging = self.staging_transcribe / task_id
                                    tr_staging.mkdir(parents=True, exist_ok=False)

                                    def on_tr_phase(phase: str, info: dict):
                                        dev = str(info.get("device") or "")
                                        dev_tag = "GPU" if dev == "cuda" else "CPU 模式（较慢）" if dev == "cpu" else ""
                                        if phase == "separating":
                                            self._update(task_id, phase="transcribing", percent=42, message="步骤 2/3：正在分离 MV 人声轨…")
                                        elif phase == "downloading_model":
                                            _emit_dl_progress(info)
                                        elif phase == "loading_model":
                                            suffix = f"（{dev_tag}）" if dev_tag else ""
                                            self._update(task_id, phase="transcribing", percent=50, message=f"步骤 2/3：正在加载语音模型{suffix}…")
                                        elif phase == "decoding_audio":
                                            self._update(task_id, phase="transcribing", percent=51, message="步骤 2/3：正在解码音频波形…")
                                        elif phase in ("transcribing", "vad_retry"):
                                            proc_s = info.get("processed_seconds")
                                            total_s = info.get("total_seconds")
                                            seg_cnt = int(info.get("segment_count") or 0)
                                            if isinstance(total_s, (int, float)) and total_s > 0 and isinstance(proc_s, (int, float)):
                                                ratio = min(1.0, max(0.0, float(proc_s) / float(total_s)))
                                                pct = 52 + int(round(12 * ratio))
                                                label = "补充扫描" if phase == "vad_retry" else "正在转录"
                                                prefix = f"{dev_tag} · " if dev_tag else ""
                                                seg_txt = f" · 已识别 {seg_cnt} 段" if seg_cnt > 0 else ""
                                                self._update(task_id, phase="transcribing", percent=min(64, pct), message=f"步骤 2/3：{label}（{prefix}{_fmt_mmss(proc_s)} / {_fmt_mmss(total_s)}{seg_txt}）…")
                                            else:
                                                self._update(task_id, phase="transcribing", percent=52, message="步骤 2/3：正在执行语音/歌词转录…")

                                    try:
                                        tr_t0 = self._clock()
                                        tr_res = transcribe_video(
                                            media_path,
                                            workspace=self.workspace,
                                            ffmpeg=self.transcribe_mgr.ffmpeg,
                                            analysis_python=self.transcribe_mgr.analysis_python,
                                            analysis_site_packages=self.transcribe_mgr.analysis_site_packages,
                                            mode=effective_tr_mode,
                                            model=transcribe_model,
                                            language=transcribe_language,
                                            download_source=dl_source,
                                            work_dir=tr_staging,
                                            on_phase=on_tr_phase,
                                            cancel_check=lambda: self._check_abort(task_id, deadline),
                                            on_process=lambda p: self._set_process(task_id, p),
                                        )
                                        tr_cfg = tr_res.get("config") or {}
                                        timings["transcribe_stage_seconds"] = round(max(0.0, self._clock() - tr_t0), 2)
                                        if tr_cfg.get("elapsed_model_download_seconds"):
                                            timings["model_download_seconds"] = tr_cfg["elapsed_model_download_seconds"]
                                        elif pre_dl_seconds:
                                            timings["model_download_seconds"] = pre_dl_seconds
                                        if tr_cfg.get("elapsed_model_load_seconds") is not None:
                                            timings["model_load_seconds"] = tr_cfg["elapsed_model_load_seconds"]
                                        if tr_cfg.get("elapsed_separate_seconds") is not None:
                                            timings["separate_seconds"] = tr_cfg["elapsed_separate_seconds"]
                                        if tr_cfg.get("elapsed_transcribe_seconds") is not None:
                                            timings["transcribe_seconds"] = tr_cfg["elapsed_transcribe_seconds"]
                                        if tr_res.get("device"):
                                            timings["transcribe_device"] = tr_res["device"]
                                        if tr_cfg.get("fallback_reason"):
                                            timings["fallback_reason"] = tr_cfg["fallback_reason"]
                                        if pre_dl_source:
                                            timings["download_source_used"] = pre_dl_source
                                        elif tr_cfg.get("download_source_used"):
                                            timings["download_source_used"] = tr_cfg["download_source_used"]
                                        self._check_abort(task_id, deadline)
                                        self.store.save_transcript(bookmark_id, {
                                            "download_task_id": download_record["id"],
                                            "media_relpath": download_record["files"][0],
                                            "media_sha256": tr_res["media_sha256"],
                                            "duration_seconds": tr_res["duration_seconds"],
                                            "has_audio": tr_res["has_audio"],
                                            "status": tr_res["status"],
                                            "language": tr_res["language"],
                                            "language_probability": tr_res["language_probability"],
                                            "engine": tr_res["engine"],
                                            "model": tr_res["model"],
                                            "mode": tr_res["mode"],
                                            "device": tr_res["device"],
                                            "compute_type": tr_res["compute_type"],
                                            "config": tr_res["config"],
                                            "segments": tr_res["segments"],
                                        }, expected_created_at=bm_created_at, expected_url=bm_url)
                                        transcript_usable = True
                                        self._set_step(task_id, "transcribe", tr_res["status"])
                                        self._update(task_id, percent=65, timings=dict(timings), message="步骤 2/3：语音/歌词转录阶段完成。")
                                    except (TranscribeError, PreprocessError) as exc:
                                        if exc.code == "cancelled":
                                            raise
                                        # Preserve M2 results and continue visual analysis when voice step fails!
                                        transcript_reason = "failed"
                                        self._set_step(task_id, "transcribe", "failed")
                                        warnings.append(f"语音转录失败已跳过（不影响视觉分析）：{exc}")
                                        self._update(task_id, percent=65, warnings=list(warnings), message="步骤 2/3：转录失败已记录，继续基于关键帧生成视觉报告…")
                            finally:
                                self._gpu_lock.release()

            self._check_abort(task_id, deadline)

            # --- Stage 3: M4 Multi-model AI Analysis ---
            self._set_step(task_id, "analyze", "running")
            self._update(task_id, phase="analyzing", percent=72, message="步骤 3/3：正在调用 AI 模型解读关键帧与结构…")

            def on_an_phase(phase: str, info: dict):
                if phase == "web_search":
                    self._update(task_id, phase="web_search", percent=74, message="步骤 3/3：正在联网检索作品背景与技法参考…")
                elif phase == "video_proxy":
                    self._update(task_id, phase="video_proxy", percent=80, message="步骤 3/3：正在准备轻量音视频流并上传分析…")
                elif phase == "vision":
                    b_tot = int(info.get("batch_total") or 1)
                    b_idx = int(info.get("batch_index") or 1)
                    suffix = f"（第 {b_idx}/{b_tot} 批）" if b_tot > 1 else ""
                    self._update(task_id, phase="vision", percent=76 + min(8, int(8 * b_idx / max(1, b_tot))), message=f"步骤 3/3：视觉模型（{info.get('vision_model', '')}）正在记录画面事实{suffix}…")
                elif phase == "synthesizing":
                    mode_note = "（原生音视频流）" if info.get("native_video") else ""
                    self._update(task_id, phase="synthesizing", percent=88, message=f"步骤 3/3：主模型（{info.get('model', '')}）正在撰写结构化研究报告{mode_note}…")
                elif phase == "saving":
                    self._update(task_id, phase="saving", percent=96, message="步骤 3/3：正在保存分析报告…")

            an_t0 = self._clock()
            report = run_bookmark_analysis(
                bookmark_id,
                self.store,
                self.provider_store,
                provider_id=provider_id,
                vision_provider_id=vision_provider_id,
                model=opts["model"],
                vision_model=opts["vision_model"],
                vision_mode=opts["vision_mode"],
                template=opts["template"],
                report_language=opts["report_language"],
                thinking_enabled=opts["thinking_enabled"],
                reasoning_effort=opts["reasoning_effort"],
                temperature=opts["temperature"],
                max_tokens=opts["max_tokens"],
                prompt_focus=opts["prompt_focus"],
                max_frames=opts["max_frames"],
                reuse_vision_cache=opts["reuse_vision_cache"],
                web_search=opts["web_search"],
                transcript_reason=transcript_reason,
                ignore_transcript=(effective_tr_mode == "none" or not transcript_usable),
                high_detail=(max_frame_width > 1280),
                media_path=media_path,
                expected_media_sha256=current_media_sha,
                expected_created_at=bm_created_at,
                expected_url=bm_url,
                pipeline_timings={
                    **timings,
                    "total_before_analyze_seconds": round(max(0.0, self._clock() - started_at), 2),
                },
                workspace=self.workspace,
                on_phase=on_an_phase,
                on_process=lambda proc: self._set_process(task_id, proc),
                cancel_check=lambda: self._check_abort(task_id, deadline),
            )
            timings["analyze_seconds"] = round(max(0.0, self._clock() - an_t0), 2)
            timings["total_seconds"] = round(max(0.0, self._clock() - started_at), 2)
            for rw in (report.get("facts") or {}).get("warnings") or []:
                if isinstance(rw, str) and rw not in warnings:
                    warnings.append(rw)
            def _cleanup_staging() -> None:
                if prep_staging is not None and prep_staging.exists():
                    shutil.rmtree(prep_staging, ignore_errors=True)
                if tr_staging is not None and tr_staging.exists():
                    shutil.rmtree(tr_staging, ignore_errors=True)

            self._set_step(task_id, "analyze", "completed")
            _cleanup_staging()
            final_status = "completed"
            with self._lock:
                task = self._tasks[task_id]
                if task["status"] == "cancelling":
                    final_status = "cancelled"
                    task.update(status="cancelled", phase="cancelled", timings=dict(timings), message="深度分析任务已取消。")
                else:
                    task.update(
                        status="completed",
                        phase="completed",
                        percent=100,
                        report_id=report["id"],
                        model=report["model"],
                        timings=dict(timings),
                        warnings=warnings,
                        completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        message=f"分析完成：「{report['title']}」（{report['model']}）。",
                    )
        except Exception as exc:
            log_payload = None
            if prep_staging is not None and prep_staging.exists():
                shutil.rmtree(prep_staging, ignore_errors=True)
            if tr_staging is not None and tr_staging.exists():
                shutil.rmtree(tr_staging, ignore_errors=True)
            timings.setdefault("total_seconds", round(max(0.0, self._clock() - started_at), 2))
            with self._lock:
                task = self._tasks[task_id]
                cancelled = task["status"] == "cancelling" or (isinstance(exc, (PipelineError, PreprocessError, TranscribeError, AnalyzeError)) and exc.code == "cancelled")
                if cancelled:
                    final_status = "cancelled"
                    task.update(status="cancelled", phase="cancelled", timings=dict(timings), message="深度分析任务已取消，已完成的中间结果保留。")
                else:
                    code = exc.code if isinstance(exc, ToolError) else "pipeline_failed"
                    msg = str(exc) if isinstance(exc, (ToolError, ValueError)) else f"深度分析失败（{type(exc).__name__}），请重试。"
                    failed_phase = str(task.get("phase") or "failed")
                    task.update(status="failed", phase="failed", error_code=code, timings=dict(timings), warnings=warnings, message=msg[:400])
                    log_payload = {
                        "task_id": task_id,
                        "bookmark_id": bookmark_id,
                        "provider_name": str(task.get("provider_name") or ""),
                        "model": str(task.get("model") or ""),
                        "reasoning_effort": str(opts.get("reasoning_effort") or ""),
                        "phase": failed_phase,
                        "error_code": code,
                        "message": msg[:400],
                        "elapsed_seconds": self._clock() - started_at,
                    }
            if log_payload is not None:
                self._log_failure(**log_payload)
        finally:
            if prep_staging is not None and prep_staging.exists():
                shutil.rmtree(prep_staging, ignore_errors=True)
            if tr_staging is not None and tr_staging.exists():
                shutil.rmtree(tr_staging, ignore_errors=True)
            timings.setdefault("total_seconds", round(max(0.0, self._clock() - started_at), 2))
            self._log_timings(task_id=task_id, bookmark_id=bookmark_id, status=final_status, timings=timings)
            with self._lock:
                self._processes.pop(task_id, None)
                self._workers.pop(task_id, None)
            self._slots.release()
