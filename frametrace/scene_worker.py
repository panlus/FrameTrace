"""Isolated Python 3.12 dual-engine shot detection worker (TransNetV2 + PySceneDetect).

Protocol:
  - Normal mode: reads one JSON request object from stdin, writes one JSON result object to stdout.
  - Probe mode (`--capabilities`): writes runtime capability JSON to stdout.
All library stdout chatter is redirected to stderr so stdout stays strictly parseable JSON.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
from pathlib import Path
import sys
import time


def _probe_capabilities() -> dict:
    info = {
        "ok": True,
        "python": sys.version.split()[0],
        "pyav": False,
        "pyscenedetect": False,
        "transnetv2": False,
        "torch": False,
        "cuda": False,
        "cuda_device": None,
    }
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import av  # noqa: F401
            info["pyav"] = True
        except Exception:
            pass
        try:
            import scenedetect  # noqa: F401
            info["pyscenedetect"] = True
        except Exception:
            pass
        try:
            import torch
            info["torch"] = True
            if torch.cuda.is_available():
                info["cuda"] = True
                info["cuda_device"] = torch.cuda.get_device_name(0)
        except Exception:
            pass
        try:
            import transnetv2_pytorch  # noqa: F401
            info["transnetv2"] = True
        except Exception:
            pass
    return info


def _decode_frames_pyav(video_path: str):
    """Decode video frames to 48x27 RGB24 numpy array with true per-frame PTS seconds."""
    import av
    import numpy as np

    frames = []
    timestamps = []
    duration_seconds = None
    with av.open(video_path) as container:
        video_stream = next((s for s in container.streams if s.type == "video"), None)
        if video_stream is None:
            raise ValueError("视频不包含有效视频轨。")
        video_stream.thread_type = "AUTO"
        tb = float(video_stream.time_base) if video_stream.time_base is not None else None
        avg_fps = float(video_stream.average_rate) if video_stream.average_rate and float(video_stream.average_rate) > 0 else 25.0
        if container.duration is not None and container.duration > 0:
            duration_seconds = float(container.duration) / float(av.time_base)
        elif video_stream.duration is not None and tb is not None and video_stream.duration > 0:
            duration_seconds = float(video_stream.duration) * tb

        base_ts = None
        last_ts = 0.0
        for idx, frame in enumerate(container.decode(video_stream)):
            if frame.pts is not None and tb is not None:
                raw_ts = float(frame.pts) * tb
                if base_ts is None:
                    base_ts = raw_ts
                ts = max(0.0, raw_ts - base_ts)
            else:
                ts = idx / avg_fps
            if timestamps and ts < last_ts:
                ts = last_ts
            last_ts = ts
            timestamps.append(ts)
            rgb = frame.reformat(width=48, height=27, format="rgb24").to_ndarray()
            frames.append(rgb)

    if not frames:
        raise ValueError("无法从视频中解码任何画面帧。")
    if duration_seconds is None or not math.isfinite(duration_seconds) or duration_seconds <= 0:
        step = (timestamps[-1] - timestamps[-2]) if len(timestamps) >= 2 and timestamps[-1] > timestamps[-2] else (1.0 / 25.0)
        duration_seconds = max(timestamps[-1] + step, step)
    return np.stack(frames, axis=0), timestamps, duration_seconds


def _run_transnetv2(video_path: str, *, threshold: float | None = None, require_cuda: bool = False) -> dict:
    import numpy as np
    import torch
    from transnetv2_pytorch import TransNetV2

    started = time.monotonic()
    has_cuda = torch.cuda.is_available()
    if require_cuda and not has_cuda:
        raise RuntimeError("cuda_unavailable")
    device = "cuda" if has_cuda else "cpu"
    thr = 0.5 if threshold is None else float(threshold)
    if not 0.01 <= thr <= 0.99:
        raise ValueError("TransNetV2 threshold 必须在 0.01 到 0.99 之间。")

    frames_np, timestamps, duration_seconds = _decode_frames_pyav(video_path)
    model = TransNetV2(device=device)
    model.eval()

    total_frames = len(frames_np)
    chunk_size = 30000
    if total_frames <= chunk_size:
        tensor = torch.from_numpy(frames_np).to(model.device)
        single_pred, _ = model.predict_frames(tensor, quiet=True)
        single_np = single_pred.cpu().detach().numpy()
    else:
        # Process huge videos in overlapping chunks so VRAM stays bounded (< ~150 MB).
        overlap = 50
        probs = np.zeros(total_frames, dtype=np.float32)
        pos = 0
        while pos < total_frames:
            win_start = max(0, pos - overlap)
            win_end = min(total_frames, pos + chunk_size + overlap)
            chunk = torch.from_numpy(frames_np[win_start:win_end]).to(model.device)
            pred, _ = model.predict_frames(chunk, quiet=True)
            pred_np = pred.cpu().detach().numpy()
            keep_from = pos - win_start
            keep_to = min(pos + chunk_size, total_frames) - win_start
            probs[pos:pos + (keep_to - keep_from)] = pred_np[keep_from:keep_to]
            pos += chunk_size
            del chunk
            if device == "cuda":
                torch.cuda.empty_cache()
        single_np = probs

    scenes = model.predictions_to_scenes(single_np, threshold=thr)
    shots = []
    for scene in scenes:
        sf = max(0, min(int(scene[0]), total_frames - 1))
        ef = max(sf, min(int(scene[1]), total_frames - 1))
        start_s = timestamps[sf]
        if ef + 1 < total_frames:
            end_s = timestamps[ef + 1]
        else:
            end_s = max(duration_seconds, timestamps[ef])
        shots.append({
            "start_seconds": round(float(start_s), 4),
            "end_seconds": round(float(max(start_s, end_s)), 4),
            "start_frame": sf,
            "end_frame": ef,
        })

    if device == "cuda":
        torch.cuda.empty_cache()

    return {
        "ok": True,
        "detector": "transnetv2",
        "device": device,
        "backend": "pyav",
        "threshold": thr,
        "fallback_reason": None,
        "frame_count_decoded": total_frames,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "shots": shots,
    }


def _run_pyscenedetect(video_path: str, *, mode: str = "adaptive", threshold: float | None = None) -> dict:
    from scenedetect import AdaptiveDetector, ContentDetector, SceneManager, open_video

    started = time.monotonic()
    backend_used = "pyav"
    try:
        video = open_video(video_path, backend="pyav")
    except Exception:
        backend_used = "opencv"
        video = open_video(video_path, backend="opencv")

    if mode == "content":
        thr = 27.0 if threshold is None else float(threshold)
        detector_obj = ContentDetector(threshold=thr)
        detector_name = "pyscenedetect_content"
    else:
        thr = 3.0 if threshold is None else float(threshold)
        detector_obj = AdaptiveDetector(adaptive_threshold=thr)
        detector_name = "pyscenedetect_adaptive"

    scene_manager = SceneManager()
    scene_manager.add_detector(detector_obj)
    scene_manager.detect_scenes(video=video, show_progress=False)
    scene_list = scene_manager.get_scene_list(start_in_scene=True)

    shots = []
    for start_tc, end_tc in scene_list:
        start_s = float(start_tc.get_seconds())
        end_s = float(end_tc.get_seconds())
        sf = int(start_tc.get_frames())
        ef = max(sf, int(end_tc.get_frames()))
        shots.append({
            "start_seconds": round(max(0.0, start_s), 4),
            "end_seconds": round(max(start_s, end_s), 4),
            "start_frame": sf,
            "end_frame": ef,
        })

    return {
        "ok": True,
        "detector": detector_name,
        "device": "cpu",
        "backend": backend_used,
        "threshold": thr,
        "fallback_reason": None,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "shots": shots,
    }


def _execute(request: dict) -> dict:
    video_path = request.get("video_path")
    detector = request.get("detector", "auto")
    threshold = request.get("threshold")
    if not isinstance(video_path, str) or not video_path or not Path(video_path).is_file():
        return {"ok": False, "code": "media_invalid", "message": "视频文件不存在或不可读。"}

    if detector == "auto":
        # Strategy B: prefer TransNetV2 on CUDA when available; fall back automatically to PySceneDetect.
        fallback_reason = None
        try:
            import torch
            import transnetv2_pytorch  # noqa: F401
            if torch.cuda.is_available():
                return _run_transnetv2(video_path, threshold=threshold, require_cuda=True)
            fallback_reason = "cuda_unavailable"
        except ModuleNotFoundError:
            fallback_reason = "transnetv2_not_installed"
        except Exception as exc:
            fallback_reason = f"transnetv2_failed:{type(exc).__name__}"

        try:
            result = _run_pyscenedetect(video_path, mode="adaptive", threshold=threshold)
            result["fallback_reason"] = fallback_reason
            return result
        except ModuleNotFoundError:
            # If PySceneDetect is absent but TransNetV2 exists on CPU, use it as last resort.
            try:
                result = _run_transnetv2(video_path, threshold=threshold, require_cuda=False)
                result["fallback_reason"] = f"{fallback_reason};pyscenedetect_not_installed"
                return result
            except Exception as exc:
                return {"ok": False, "code": "tool_missing", "message": f"未安装可用的镜头检测引擎：{exc}"}
        except Exception as exc:
            return {"ok": False, "code": "detect_failed", "message": f"镜头检测失败：{exc}"}

    if detector == "transnetv2":
        try:
            return _run_transnetv2(video_path, threshold=threshold, require_cuda=False)
        except ModuleNotFoundError as exc:
            return {"ok": False, "code": "tool_missing", "message": f"未安装 TransNetV2 依赖：{exc}"}
        except ValueError as exc:
            return {"ok": False, "code": "media_invalid", "message": str(exc)}
        except Exception as exc:
            return {"ok": False, "code": "detect_failed", "message": f"TransNetV2 镜头检测失败：{exc}"}

    if detector in ("pyscenedetect", "pyscenedetect_adaptive", "pyscenedetect_content"):
        mode = "content" if detector == "pyscenedetect_content" else "adaptive"
        try:
            return _run_pyscenedetect(video_path, mode=mode, threshold=threshold)
        except ModuleNotFoundError as exc:
            return {"ok": False, "code": "tool_missing", "message": f"未安装 PySceneDetect 依赖：{exc}"}
        except Exception as exc:
            return {"ok": False, "code": "detect_failed", "message": f"PySceneDetect 镜头检测失败：{exc}"}

    return {"ok": False, "code": "detect_failed", "message": f"不支持的检测器：{detector}"}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    real_stdout = sys.stdout
    try:
        if "--capabilities" in args:
            result = _probe_capabilities()
        else:
            raw = sys.stdin.read()
            request = json.loads(raw)
            if not isinstance(request, dict):
                result = {"ok": False, "code": "detect_failed", "message": "无效的输入请求。"}
            else:
                with contextlib.redirect_stdout(sys.stderr):
                    result = _execute(request)
    except Exception as exc:
        result = {"ok": False, "code": "detect_failed", "message": f"分析子进程异常：{type(exc).__name__}: {exc}"}
    real_stdout.write(json.dumps(result, ensure_ascii=False))
    real_stdout.flush()
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
