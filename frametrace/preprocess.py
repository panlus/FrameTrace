"""M2 local video preprocessing: ffprobe inspection, dual-engine shot detection, and FFmpeg keyframes."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import uuid

from .download_files import checked_path, media_file
from .downloads import WindowsProcessOwner, find_ffmpeg, stop_process
from .douyin_api import DouyinAPI
from .storage import compute_media_sha256
from .thumbnails import _image_type
from .tools import ToolError

ALLOWED_DETECTORS = (
    "auto",
    "transnetv2",
    "pyscenedetect",
    "pyscenedetect_adaptive",
    "pyscenedetect_content",
)
DEFAULT_DETECTOR = "auto"
DEFAULT_MAX_KEYFRAME_INTERVAL = 10.0
DEFAULT_MAX_FRAME_WIDTH = 1280
DEFAULT_MAX_FRAMES = 500

PROBE_TIMEOUT = 30.0
DETECT_TIMEOUT = 900.0
EXTRACT_TIMEOUT = 30.0
TOTAL_TIMEOUT = 1800.0
WORKER_POLL = 0.25
MAX_WORKER_STDOUT = 8 * 1024 * 1024


def detector_matches(requested: str, actual: str | None) -> bool:
    return requested == "auto" or requested == actual or (
        requested == "pyscenedetect" and actual == "pyscenedetect_adaptive"
    )


class PreprocessError(ToolError):
    """Structured retryable preprocessing failure."""

    def __init__(self, message: str, code: str = "preprocess_failed"):
        super().__init__(message, code)


def find_ffprobe(ffmpeg: Path | None = None, workspace: Path | None = None, path: str | None = None) -> Path | None:
    """Probe sibling directory first, then workspace tools/ and PATH without executing anything."""
    from .mac_app import ROOT, is_bundle, user_workspace

    candidates: list[Path] = []
    resolved_ffmpeg = ffmpeg or find_ffmpeg(workspace, path=path)
    if resolved_ffmpeg is not None:
        candidates.append(resolved_ffmpeg.with_name("ffprobe" + resolved_ffmpeg.suffix))

    root = (workspace or ROOT).resolve()
    if is_bundle(ROOT) and root == user_workspace(ROOT):
        root = ROOT
    if os.name == "nt":
        candidates.extend([
            root / "tools/ffprobe.exe",
            root / "tools/ffmpeg/bin/ffprobe.exe",
            root / "tools/ffprobe",
            root / "tools/ffmpeg/bin/ffprobe",
        ])
    else:
        candidates.extend([
            root / "tools/ffprobe",
            root / "tools/ffmpeg/bin/ffprobe",
            root / "tools/ffprobe.exe",
            root / "tools/ffmpeg/bin/ffprobe.exe",
        ])
    for entry in (os.environ.get("PATH", "") if path is None else path).split(os.pathsep):
        directory = Path(entry.strip('"'))
        if directory.is_absolute():
            candidates.append(directory / ("ffprobe.exe" if os.name == "nt" else "ffprobe"))

    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate.resolve(strict=True)
        except OSError:
            continue
    return None


def find_analysis_runtime(workspace: Path | None = None) -> tuple[Path | None, list[Path]]:
    """Locate the isolated Python 3.12 analysis venv without executing anything."""
    root = (workspace or Path(__file__).resolve().parents[1]).resolve()
    venv_dir = root / "tools/analysis/.venv"
    if not venv_dir.is_dir():
        return None, []
    python_exe, site_paths = DouyinAPI._resolve_venv_python(venv_dir)
    if not python_exe.is_file():
        return None, []
    return python_exe, site_paths


def analysis_capabilities(workspace: Path | None = None, *, ffmpeg: Path | None = None) -> dict:
    """Fast filesystem-only capability probe (safe for GET /api/health and unit tests)."""
    root = (workspace or Path(__file__).resolve().parents[1]).resolve()
    ffmpeg_path = ffmpeg if ffmpeg is not None else find_ffmpeg(root)
    ffprobe_path = find_ffprobe(ffmpeg_path, root)
    python_exe, site_paths = find_analysis_runtime(root)
    worker_script = Path(__file__).resolve().with_name("scene_worker.py")

    has_pyscenedetect = False
    has_transnetv2 = False
    has_pyav = False
    if python_exe and worker_script.is_file():
        for sp in site_paths:
            if (sp / "scenedetect").is_dir():
                has_pyscenedetect = True
            if (sp / "transnetv2_pytorch").is_dir():
                has_transnetv2 = True
            if (sp / "av").is_dir():
                has_pyav = True
    scene_detect_ready = bool(python_exe and worker_script.is_file() and (has_pyscenedetect or has_transnetv2))
    ffmpeg_ready = bool(ffmpeg_path and ffprobe_path)
    venv_stale = bool(DouyinAPI._venv_stale_hint(root / "tools/analysis/.venv"))
    return {
        "ffmpeg": ffmpeg_ready,
        "ffmpeg_bin": bool(ffmpeg_path),
        "ffprobe": bool(ffprobe_path),
        "venv_stale": venv_stale,
        "scene_detect": scene_detect_ready,
        "pyscenedetect": has_pyscenedetect,
        "transnetv2": has_transnetv2,
        "pyav": has_pyav,
        "preprocess": ffmpeg_ready and scene_detect_ready,
    }


def preprocess_missing_message(caps: dict, *, workspace: Path, detector: str = "auto") -> str:
    """Return a specific, actionable Chinese diagnostic message for missing preprocessing deps."""
    has_ffmpeg_bin = bool(caps.get("ffmpeg_bin", caps.get("ffmpeg")))
    has_ffprobe = bool(caps.get("ffprobe", caps.get("ffmpeg")))
    if not has_ffmpeg_bin and not has_ffprobe:
        return "未检测到 FFmpeg 与 FFprobe，无法处理本地视频。"
    if not has_ffmpeg_bin:
        return "未检测到 FFmpeg，无法提取视频关键帧。"
    if not has_ffprobe:
        return "已检测到 FFmpeg，但缺少配套的 FFprobe（用于读取视频时长与音轨信息）。请安装完整版 FFmpeg 或将 ffprobe 放入 tools/ 目录。"
    venv_dir = Path(workspace) / "tools/analysis/.venv"
    stale = DouyinAPI._venv_stale_hint(venv_dir)
    if stale or caps.get("venv_stale"):
        return "本地 AI 运行环境（tools/analysis/.venv）来自其他设备或原 Python 已失效，请前往「设置 → 本地分析环境」点击修复。"
    if not venv_dir.is_dir():
        return "FFmpeg 已就绪，但尚未初始化本地 AI 分析环境（tools/analysis/.venv）。请前往「设置 → 本地分析环境」一键安装。"
    if detector == "transnetv2" and not caps.get("transnetv2"):
        return "当前本地 AI 环境缺少 TransNetV2 深度切镜组件，请前往「设置 → 本地分析环境」补齐或切换为自动检测。"
    if detector.startswith("pyscenedetect") and not caps.get("pyscenedetect"):
        return "当前本地 AI 环境缺少 PySceneDetect 组件，请前往「设置 → 本地分析环境」补齐。"
    if not caps.get("scene_detect"):
        return "本地 AI 环境缺少镜头切分组件（PySceneDetect / TransNetV2），请前往「设置 → 本地分析环境」一键修复。"
    return "本地镜头切分环境未就绪，请前往「设置 → 本地分析环境」检查。"


def _parse_rate(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
        except ValueError:
            return None
        if den <= 0 or num <= 0:
            return None
        fps = num / den
    else:
        try:
            fps = float(raw)
        except ValueError:
            return None
    if not math.isfinite(fps) or not 0 < fps <= 1000.0:
        return None
    return round(fps, 4)


def _stream_rotation(stream: dict) -> int:
    tags = stream.get("tags")
    if isinstance(tags, dict):
        raw = tags.get("rotate") or tags.get("ROTATE")
        if raw is not None:
            try:
                return int(round(float(raw))) % 360
            except (ValueError, TypeError):
                pass
    side_data = stream.get("side_data_list")
    if isinstance(side_data, list):
        for entry in side_data:
            if isinstance(entry, dict) and "rotation" in entry:
                try:
                    return int(round(float(entry["rotation"]))) % 360
                except (ValueError, TypeError):
                    continue
    return 0


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def probe_media(media_path: Path, ffprobe: Path, *, timeout: float = PROBE_TIMEOUT) -> dict:
    """Inspect local video container, streams, rotation, duration, audio presence, and SHA-256."""
    media_path = checked_path(media_path)
    if not media_file(media_path):
        raise PreprocessError("媒体文件缺失、为空或格式不受支持。", "media_missing")
    if not ffprobe.is_file():
        raise PreprocessError("未检测到 FFprobe，无法读取视频信息。", "tool_missing")
    cmd = [
        str(ffprobe),
        "-v", "error",
        "-protocol_whitelist", "file",
        "-show_entries",
        "format=duration,size,bit_rate,format_name"
        ":stream=index,codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,nb_frames,duration,pix_fmt"
        ":stream_disposition=attached_pic"
        ":stream_tags=rotate"
        ":stream_side_data=rotation",
        "-of", "json",
        str(media_path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        document = json.loads(result.stdout)
    except subprocess.TimeoutExpired as exc:
        raise PreprocessError("FFprobe 读取媒体信息超时，请重试。", "timed_out") from exc
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise PreprocessError("无法读取媒体文件，文件可能已损坏或格式不受支持。", "media_invalid") from exc

    streams = document.get("streams")
    fmt = document.get("format") or {}
    if not isinstance(streams, list) or not isinstance(fmt, dict):
        raise PreprocessError("媒体元数据格式无效。", "media_invalid")

    video_stream = None
    audio_stream = None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        codec_type = stream.get("codec_type")
        codec_name = str(stream.get("codec_name") or "").strip().lower()
        disposition = stream.get("disposition") if isinstance(stream.get("disposition"), dict) else {}
        if codec_name in ("", "unknown", "none"):
            continue
        if codec_type == "video" and not disposition.get("attached_pic") and video_stream is None:
            video_stream = stream
        elif codec_type == "audio" and audio_stream is None:
            audio_stream = stream

    if video_stream is None:
        raise PreprocessError("文件不含有效的视频轨，无法执行镜头切分。", "media_invalid")

    raw_width = video_stream.get("width")
    raw_height = video_stream.get("height")
    if (isinstance(raw_width, bool) or isinstance(raw_height, bool)
            or not isinstance(raw_width, int) or not isinstance(raw_height, int)
            or raw_width <= 0 or raw_height <= 0):
        raise PreprocessError("无法识别视频画面尺寸。", "media_invalid")

    rotation = _stream_rotation(video_stream)
    width, height = (raw_height, raw_width) if rotation in (90, 270) else (raw_width, raw_height)

    duration = None
    for candidate in (fmt.get("duration"), video_stream.get("duration")):
        try:
            value = float(candidate)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and 0 < value <= 31536000.0:
            duration = round(value, 4)
            break
    if duration is None:
        raise PreprocessError("无法识别有效视频时长，文件可能已损坏。", "media_invalid")

    fps = _parse_rate(video_stream.get("avg_frame_rate")) or _parse_rate(video_stream.get("r_frame_rate"))
    size = media_path.stat().st_size
    return {
        "duration_seconds": duration,
        "width": width,
        "height": height,
        "coded_width": raw_width,
        "coded_height": raw_height,
        "rotation": rotation,
        "fps": fps,
        "video_codec": str(video_stream.get("codec_name") or "").strip()[:64],
        "audio_codec": str(audio_stream.get("codec_name") or "").strip()[:64] if audio_stream else "",
        "has_audio": audio_stream is not None,
        "file_size_bytes": size,
        "media_sha256": file_sha256(media_path),
    }


def normalize_shots(raw_shots: list[dict] | None, duration: float) -> tuple[list[dict], bool]:
    """Clamp shot bounds to [0, duration], enforce monotonic 1..N indices, fallback to single shot."""
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise PreprocessError("视频时长无效，无法归一化镜头。", "media_invalid")
    duration = round(float(duration), 4)
    cleaned: list[dict] = []
    if isinstance(raw_shots, list):
        ordered = []
        for entry in raw_shots:
            if not isinstance(entry, dict):
                continue
            try:
                start = float(entry["start_seconds"])
                end = float(entry["end_seconds"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (math.isfinite(start) and math.isfinite(end)):
                continue
            start = max(0.0, min(start, duration))
            end = max(start, min(end, duration))
            sf = entry.get("start_frame")
            ef = entry.get("end_frame")
            if (isinstance(sf, bool) or isinstance(ef, bool)
                    or not isinstance(sf, int) or not isinstance(ef, int)
                    or sf < 0 or ef < sf):
                sf, ef = None, None
            ordered.append((start, end, sf, ef))
        ordered.sort(key=lambda item: (item[0], item[1]))
        prev_end = 0.0
        for start, end, sf, ef in ordered:
            start = max(start, prev_end)
            end = max(start, min(end, duration))
            if end - start <= 1e-4 and len(ordered) > 1:
                continue
            cleaned.append({
                "start_seconds": round(start, 4),
                "end_seconds": round(end, 4),
                "start_frame": sf,
                "end_frame": ef,
            })
            prev_end = end
    if not cleaned:
        return [{
            "shot_index": 1,
            "start_seconds": 0.0,
            "end_seconds": duration,
            "start_frame": 0,
            "end_frame": None,
        }], True
    for index, shot in enumerate(cleaned, start=1):
        shot["shot_index"] = index
    return cleaned, False


def plan_keyframes(shots: list[dict], duration: float, *,
                   max_interval: float = DEFAULT_MAX_KEYFRAME_INTERVAL,
                   max_frames: int = DEFAULT_MAX_FRAMES) -> list[list[float]]:
    """Compute interior representative timestamps per shot (1 frame/shot, <= max_interval for long shots)."""
    if not shots:
        return []
    max_interval = max(1.0, float(max_interval))
    max_frames = max(1, min(int(max_frames), 2000))
    counts: list[int] = []
    durations: list[float] = []
    for shot in shots:
        shot_dur = max(0.0, float(shot["end_seconds"]) - float(shot["start_seconds"]))
        durations.append(shot_dur)
        counts.append(1 if shot_dur <= max_interval else max(1, math.ceil(shot_dur / max_interval)))

    total = sum(counts)
    if total > max_frames:
        if len(shots) <= max_frames:
            # Guarantee every shot gets at least 1 frame, then distribute extras to longest shots.
            extra_budget = max_frames - len(shots)
            base = [1] * len(shots)
            extras_wanted = [c - 1 for c in counts]
            wanted_sum = sum(extras_wanted)
            if extra_budget > 0 and wanted_sum > 0:
                raw_alloc = [extra_budget * w / wanted_sum for w in extras_wanted]
                floored = [min(extras_wanted[i], int(math.floor(raw_alloc[i]))) for i in range(len(shots))]
                remainder = extra_budget - sum(floored)
                order = sorted(
                    range(len(shots)),
                    key=lambda i: (raw_alloc[i] - floored[i], durations[i]),
                    reverse=True,
                )
                for idx in order:
                    if remainder <= 0:
                        break
                    if floored[idx] < extras_wanted[idx]:
                        floored[idx] += 1
                        remainder -= 1
                counts = [base[i] + floored[i] for i in range(len(shots))]
            else:
                counts = base
        else:
            # More shots than frame cap: keep 1 frame per shot up to max_frames is handled by caller,
            # here keep 1 per shot and cap counts to 1.
            counts = [1] * len(shots)

    safe_eof = max(0.0, duration - min(0.04, duration * 0.1))
    schedule: list[list[float]] = []
    for shot, count in zip(shots, counts):
        start = float(shot["start_seconds"])
        end = float(shot["end_seconds"])
        shot_dur = max(0.0, end - start)
        upper = min(end, safe_eof) if start <= safe_eof else end
        timestamps: list[float] = []
        for idx in range(count):
            t = start + shot_dur * (idx + 0.5) / count
            t = min(max(start, t), upper, duration)
            timestamps.append(round(t, 4))
        schedule.append(timestamps)
    return schedule


def jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """Parse JPEG width/height directly from SOF markers without external dependencies."""
    if not data.startswith(b"\xff\xd8"):
        return None
    pos = 2
    length = len(data)
    sof_markers = {
        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
    }
    while pos + 4 <= length:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < length and data[pos] == 0xFF:
            pos += 1
        if pos >= length:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > length:
            break
        seg_len = struct.unpack(">H", data[pos:pos + 2])[0]
        if seg_len < 2 or pos + seg_len > length:
            break
        if marker in sof_markers and seg_len >= 7:
            height, width = struct.unpack(">HH", data[pos + 3:pos + 7])
            if width > 0 and height > 0:
                return width, height
            return None
        pos += seg_len
    return None


def _run_owned_subprocess(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
                          stdin_data: bytes | None = None, timeout: float = 60.0,
                          cancel_check=None, on_process=None, on_stderr_line=None) -> tuple[int, bytes, bytes]:
    """Run a child process inside a Windows Job Object with cancellation and bounded timeout."""
    process = subprocess.Popen(
        args,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    owner = None
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    stdout_size = 0
    stderr_size = 0

    def drain(stream, bucket: list[bytes], limit: int, counter_name: str):
        nonlocal stdout_size, stderr_size
        import codecs

        decoder = codecs.getincrementaldecoder("utf-8")("replace") if (counter_name == "stderr" and on_stderr_line is not None) else None
        pending_line = ""
        try:
            read_fn = getattr(stream, "read1", stream.read)
            read_size = 4096 if (counter_name == "stderr" and on_stderr_line is not None) else 65536
            while chunk := read_fn(read_size):
                current = stdout_size if counter_name == "stdout" else stderr_size
                if current < limit:
                    take = chunk[:limit - current]
                    bucket.append(take)
                if counter_name == "stdout":
                    stdout_size += len(chunk)
                else:
                    stderr_size += len(chunk)
                if decoder is not None and on_stderr_line is not None:
                    text = decoder.decode(chunk, final=False)
                    if text:
                        pending_line += text
                        while "\n" in pending_line:
                            line, pending_line = pending_line.split("\n", 1)
                            line = line.rstrip("\r")
                            if line:
                                try:
                                    on_stderr_line(line)
                                except Exception:
                                    pass
                        if len(pending_line) > 32768:
                            pending_line = pending_line[-8192:]
            if decoder is not None and on_stderr_line is not None:
                tail = pending_line + decoder.decode(b"", final=True)
                tail = tail.strip()
                if tail:
                    try:
                        on_stderr_line(tail)
                    except Exception:
                        pass
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    try:
        if os.name == "nt" and hasattr(process, "_handle"):
            owner = WindowsProcessOwner(process)
            process._frametrace_owner = owner
        if on_process is not None:
            on_process(process)
        t_out = threading.Thread(target=drain, args=(process.stdout, stdout_chunks, MAX_WORKER_STDOUT, "stdout"), daemon=True)
        t_err = threading.Thread(target=drain, args=(process.stderr, stderr_chunks, 65536, "stderr"), daemon=True)
        t_out.start()
        t_err.start()
        if stdin_data is not None and process.stdin is not None:
            try:
                process.stdin.write(stdin_data)
                process.stdin.flush()
            except OSError:
                pass
            finally:
                try:
                    process.stdin.close()
                except OSError:
                    pass
        deadline = time.monotonic() + timeout
        while True:
            if cancel_check is not None:
                cancel_check()
            if time.monotonic() >= deadline:
                stop_process(process, force=True)
                raise PreprocessError("本地视频处理子进程超时，请重试。", "timed_out")
            try:
                code = process.wait(timeout=WORKER_POLL)
                break
            except subprocess.TimeoutExpired:
                continue
        t_out.join(timeout=5)
        t_err.join(timeout=5)
        return code, b"".join(stdout_chunks), b"".join(stderr_chunks)
    except BaseException:
        stop_process(process, force=True)
        raise
    finally:
        if on_process is not None:
            on_process(None)
        if owner is not None:
            owner.close()


def extract_keyframe(ffmpeg: Path, media_path: Path, timestamp: float, output_path: Path, *,
                     duration: float, max_width: int = DEFAULT_MAX_FRAME_WIDTH,
                     cancel_check=None, on_process=None) -> tuple[int, int, int]:
    """Extract a single JPEG frame at timestamp via FFmpeg with auto-rotation and width capping."""
    max_width = max(160, min(int(max_width), 4096))
    vf = f"scale='min({max_width},iw)':-2"
    base_tail = [
        "-frames:v", "1",
        "-vf", vf,
        "-q:v", "3",
        "-an", "-sn", "-dn",
        "-f", "image2",
        "-vcodec", "mjpeg",
        "-y",
        str(output_path),
    ]
    attempts: list[list[str]] = []
    if timestamp > 2.0:
        coarse = max(0.0, timestamp - 2.0)
        fine = timestamp - coarse
        attempts.append([
            str(ffmpeg), "-v", "error", "-nostdin", "-protocol_whitelist", "file",
            "-ss", f"{coarse:.4f}", "-i", str(media_path), "-ss", f"{fine:.4f}", *base_tail,
        ])
    attempts.append([
        str(ffmpeg), "-v", "error", "-nostdin", "-protocol_whitelist", "file",
        "-i", str(media_path), "-ss", f"{timestamp:.4f}", *base_tail,
    ])
    if duration > 0 and timestamp >= max(0.0, duration - 0.5):
        attempts.append([
            str(ffmpeg), "-v", "error", "-nostdin", "-protocol_whitelist", "file",
            "-sseof", "-0.1", "-i", str(media_path), *base_tail,
        ])

    for cmd in attempts:
        if output_path.exists():
            try:
                output_path.unlink()
            except OSError:
                pass
        code, _, _ = _run_owned_subprocess(
            cmd,
            timeout=EXTRACT_TIMEOUT,
            cancel_check=cancel_check,
            on_process=on_process,
        )
        if code == 0 and output_path.is_file():
            body = output_path.read_bytes()
            if body and _image_type(body) == "image/jpeg":
                dims = jpeg_dimensions(body)
                if dims is not None:
                    return dims[0], dims[1], len(body)
    raise PreprocessError(f"FFmpeg 无法在 {timestamp:.2f}s 位置提取有效关键帧。", "extract_failed")


def build_analysis_video_proxy(
    video_path: Path,
    output_path: Path,
    *,
    workspace: Path | None = None,
    ffmpeg: Path | None = None,
    width: int | None = None,
    height: int | None = None,
    fps: float | None = None,
    video_codec: str = "",
    has_audio: bool = True,
    max_width: int = 1280,
    max_fps: int = 24,
    timeout: float = 180.0,
    cancel_check=None,
    on_process=None,
) -> Path:
    """Build or reuse a compact 720p H.264 + AAC analysis proxy MP4 for native video models."""
    root = (workspace or Path(__file__).resolve().parents[1]).resolve()
    try:
        src = checked_path(Path(video_path))
    except (OSError, ValueError) as exc:
        raise PreprocessError("视频路径无效或包含不安全的符号链接。", "unsafe_path") from exc
    if not media_file(src):
        raise PreprocessError("无法读取有效的本地视频文件。", "missing_file")
    dst = Path(output_path).resolve()
    if not dst.is_relative_to(root):
        raise PreprocessError("代理视频输出路径越出工作区边界。", "unsafe_path")

    try:
        src_size = src.stat().st_size
    except OSError as exc:
        raise PreprocessError("无法读取本地视频文件。", "missing_file") from exc
    if (
        src.suffix.lower() == ".mp4"
        and 0 < src_size <= 18 * 1024 * 1024
        and (video_codec or "").lower() == "h264"
        and (width is None or width <= max_width)
    ):
        return src

    ffmpeg_exe = ffmpeg or find_ffmpeg(root)
    if ffmpeg_exe is None:
        raise PreprocessError("未找到 FFmpeg，无法生成分析用轻量视频流。", "tool_missing")

    dst.parent.mkdir(parents=True, exist_ok=True)
    vf_parts = [f"scale='min({int(max_width)},iw)':-2"]
    if fps is None or fps > max_fps + 0.5:
        vf_parts.append(f"fps={int(max_fps)}")
    vf = ",".join(vf_parts)
    audio_map = ["-map", "0:a:0?"] if has_audio else ["-an"]
    audio_enc = ["-c:a", "aac", "-b:a", "128k", "-ac", "2"] if has_audio else []

    encoder_profiles = [
        ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "28", "-maxrate", "1800k", "-bufsize", "3600k", "-pix_fmt", "yuv420p"],
        ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-maxrate", "1800k", "-bufsize", "3600k", "-pix_fmt", "yuv420p"],
    ]
    last_err = ""
    for enc_flags in encoder_profiles:
        if cancel_check:
            cancel_check()
        dst.unlink(missing_ok=True)
        cmd = [
            str(ffmpeg_exe), "-y", "-v", "error",
            "-i", str(src),
            "-map", "0:v:0", *audio_map,
            "-vf", vf,
            *enc_flags,
            *audio_enc,
            "-movflags", "+faststart",
            str(dst),
        ]
        rc, _, stderr_b = _run_owned_subprocess(
            cmd,
            timeout=timeout,
            cancel_check=cancel_check,
            on_process=on_process,
        )
        if rc == 0 and dst.is_file() and dst.stat().st_size > 256:
            return dst
        last_err = stderr_b.decode("utf-8", errors="replace").strip()[:200]
        dst.unlink(missing_ok=True)

    suffix = f"（{last_err}）" if last_err else ""
    raise PreprocessError(f"无法生成分析用轻量音视频代理文件{suffix}。", "proxy_encode_failed")


def run_scene_worker(media_path: Path, *, workspace: Path, detector: str = DEFAULT_DETECTOR,
                     analysis_python: Path | None = None, analysis_site_packages: list[Path] | None = None,
                     threshold: float | None = None, timeout: float = DETECT_TIMEOUT,
                     cancel_check=None, on_process=None) -> dict:
    """Invoke frametrace/scene_worker.py inside the isolated Python 3.12 analysis venv."""
    if detector not in ALLOWED_DETECTORS:
        raise ValueError(f"不支持的镜头检测器：{detector}。")
    if analysis_python is None or analysis_site_packages is None:
        analysis_python, analysis_site_packages = find_analysis_runtime(workspace)
    worker_script = Path(__file__).resolve().with_name("scene_worker.py")
    if not analysis_python or not analysis_python.is_file() or not worker_script.is_file():
        stale = DouyinAPI._venv_stale_hint(workspace / "tools/analysis/.venv")
        if stale:
            raise PreprocessError(f"tools/analysis/.venv 不可用：{stale}", "tool_missing")
        raise PreprocessError("未检测到本地分析运行环境（tools/analysis/.venv），无法执行镜头切分。", "tool_missing")

    cache_dir = (workspace / "tools/analysis/cache").resolve()
    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in {
            "PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
            "LOCALAPPDATA", "APPDATA", "PATHEXT", "COMSPEC",
            "CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES",
        }
    }
    env.update(
        PYTHONNOUSERSITE="1",
        PYTHONPATH=os.pathsep.join(str(p) for p in analysis_site_packages),
        PYTHONIOENCODING="utf-8",
        TORCH_HOME=str(cache_dir / "torch"),
        XDG_CACHE_HOME=str(cache_dir / "xdg"),
    )
    payload = {
        "video_path": str(media_path),
        "detector": detector,
        "threshold": threshold,
    }
    code, stdout, stderr = _run_owned_subprocess(
        [str(analysis_python), "-B", str(worker_script)],
        cwd=workspace,
        env=env,
        stdin_data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        timeout=timeout,
        cancel_check=cancel_check,
        on_process=on_process,
    )
    try:
        document = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        err_hint = stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:] or [""]
        raise PreprocessError(f"镜头检测子进程返回无效结果（退出码 {code}）。{err_hint[0][:160]}", "detect_failed") from exc
    if not isinstance(document, dict):
        raise PreprocessError("镜头检测子进程响应结构无效。", "detect_failed")
    if not document.get("ok"):
        err_code = str(document.get("code") or "detect_failed")
        if err_code not in ("tool_missing", "media_invalid", "detect_failed", "timed_out"):
            err_code = "detect_failed"
        message = str(document.get("message") or "镜头切分失败。")[:400]
        raise PreprocessError(message, err_code)
    return document


def preprocess_video(media_path: Path, frames_dir: Path, *,
                     workspace: Path | None = None,
                     ffmpeg: Path | None = None,
                     ffprobe: Path | None = None,
                     analysis_python: Path | None = None,
                     analysis_site_packages: list[Path] | None = None,
                     detector: str = DEFAULT_DETECTOR,
                     threshold: float | None = None,
                     max_keyframe_interval: float = DEFAULT_MAX_KEYFRAME_INTERVAL,
                     max_width: int = DEFAULT_MAX_FRAME_WIDTH,
                     max_frames: int = DEFAULT_MAX_FRAMES,
                     relpath_prefix: str = "",
                     on_phase=None,
                     cancel_check=None,
                     on_process=None) -> dict:
    """Standalone M2 pipeline: ffprobe -> shot detection -> FFmpeg keyframes."""
    root = (workspace or Path(__file__).resolve().parents[1]).resolve()
    ffmpeg_path = ffmpeg or find_ffmpeg(root)
    ffprobe_path = ffprobe or find_ffprobe(ffmpeg_path, root)
    if not ffmpeg_path or not ffprobe_path:
        raise PreprocessError("未检测到 FFmpeg/FFprobe，请确认已安装并加入 PATH。", "tool_missing")
    if detector not in ALLOWED_DETECTORS:
        raise ValueError(f"不支持的镜头检测器：{detector}。")

    media_path = checked_path(media_path)
    frames_dir = checked_path(frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    checked_path(frames_dir)

    if cancel_check:
        cancel_check()
    if on_phase:
        on_phase("probing", {})
    probe = probe_media(media_path, ffprobe_path)

    if cancel_check:
        cancel_check()
    if on_phase:
        on_phase("detecting", {"duration_seconds": probe["duration_seconds"]})
    detected = run_scene_worker(
        media_path,
        workspace=root,
        detector=detector,
        analysis_python=analysis_python,
        analysis_site_packages=analysis_site_packages,
        threshold=threshold,
        cancel_check=cancel_check,
        on_process=on_process,
    )

    shots, single_shot_fallback = normalize_shots(detected.get("shots"), probe["duration_seconds"])
    if len(shots) > 2000:
        raise PreprocessError(f"检测到的镜头数量（{len(shots)}）超过上限（2000）。", "detect_failed")
    schedule = plan_keyframes(
        shots,
        probe["duration_seconds"],
        max_interval=max_keyframe_interval,
        max_frames=max_frames,
    )
    total_frames = sum(len(ts_list) for ts_list in schedule)

    if on_phase:
        on_phase("extracting", {
            "shot_count": len(shots),
            "total_frames": total_frames,
            "extracted_frames": 0,
            "detector": detected.get("detector"),
        })

    extracted_frames = 0
    prefix = relpath_prefix.rstrip("/")
    for shot, timestamps in zip(shots, schedule):
        shot_frames = []
        for frame_index, ts in enumerate(timestamps, start=1):
            if cancel_check:
                cancel_check()
            filename = f"shot_{shot['shot_index']:04d}_f{frame_index:02d}.jpg"
            out_file = frames_dir / filename
            width, height, size = extract_keyframe(
                ffmpeg_path,
                media_path,
                ts,
                out_file,
                duration=probe["duration_seconds"],
                max_width=max_width,
                cancel_check=cancel_check,
                on_process=on_process,
            )
            extracted_frames += 1
            if on_phase:
                on_phase("extracting", {
                    "shot_count": len(shots),
                    "total_frames": total_frames,
                    "extracted_frames": extracted_frames,
                    "detector": detected.get("detector"),
                })
            shot_frames.append({
                "frame_index": frame_index,
                "timestamp_seconds": ts,
                "filename": filename,
                "relpath": f"{prefix}/{filename}" if prefix else filename,
                "width": width,
                "height": height,
                "bytes": size,
            })
        shot["keyframes"] = shot_frames

    actual_detector = str(detected.get("detector") or detector)
    detector_config = {
        "requested": detector,
        "engine": actual_detector,
        "device": detected.get("device"),
        "backend": detected.get("backend"),
        "threshold": detected.get("threshold", threshold),
        "fallback_reason": detected.get("fallback_reason"),
        "single_shot_fallback": single_shot_fallback,
        "max_keyframe_interval": float(max_keyframe_interval),
        "max_frame_width": int(max_width),
        "elapsed_detect_seconds": detected.get("elapsed_seconds"),
    }
    return {
        **probe,
        "detector": actual_detector,
        "detector_config": detector_config,
        "shot_count": len(shots),
        "frame_count": extracted_frames,
        "shots": shots,
    }


def _publish_staging_dir(staging_dir: Path, final_dir: Path, root: Path) -> None:
    checked_path(root)
    checked_path(staging_dir)
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    checked_path(final_dir.parent)
    if not final_dir.resolve().is_relative_to(root):
        raise PreprocessError("分析输出目录越界。", "preprocess_failed")
    if final_dir.exists():
        raise PreprocessError("分析运行目录冲突，请重试。", "preprocess_failed")
    os.rename(staging_dir, final_dir)


class PreprocessManager:
    """Bounded background M2 preprocessing runner with Job Object cancellation and atomic publish."""

    def __init__(self, analysis_dir: Path, store, workspace: Path, *,
                 ffmpeg: Path | None = None,
                 analysis_python: Path | None = None,
                 analysis_site_packages: list[Path] | None = None):
        self.directory = checked_path(analysis_dir)
        self.staging = self.directory.parent / ".frametrace-analysis-staging"
        self.store = store
        self.workspace = Path(workspace).resolve()
        self.ffmpeg = ffmpeg
        self.analysis_python = analysis_python
        self.analysis_site_packages = analysis_site_packages
        if store is not None and store.analysis_directory != self.directory:
            raise ValueError("预处理任务和数据库必须使用同一分析输出目录。")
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
            worker_script = Path(__file__).resolve().with_name("scene_worker.py")
            has_py = self.analysis_python.is_file() and worker_script.is_file()
            has_psd = any((sp / "scenedetect").is_dir() for sp in self.analysis_site_packages) if has_py else False
            has_tn = any((sp / "transnetv2_pytorch").is_dir() for sp in self.analysis_site_packages) if has_py else False
            has_av = any((sp / "av").is_dir() for sp in self.analysis_site_packages) if has_py else False
            scene_ready = bool(has_py and (has_psd or has_tn))
            return {
                "ffmpeg": ffmpeg_ready,
                "ffmpeg_bin": bool(ffmpeg_path),
                "ffprobe": bool(ffprobe_path),
                "venv_stale": bool(DouyinAPI._venv_stale_hint(self.workspace / "tools/analysis/.venv")),
                "scene_detect": scene_ready,
                "pyscenedetect": has_psd,
                "transnetv2": has_tn,
                "pyav": has_av,
                "preprocess": ffmpeg_ready and scene_ready,
            }
        return analysis_capabilities(self.workspace, ffmpeg=self.ffmpeg)

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(task) for task in reversed(list(self._tasks.values()))]

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._tasks.get(task_id)
            return dict(task) if task else None

    def start(self, bookmark_id: int, *, detector: str = DEFAULT_DETECTOR,
              max_keyframe_interval: float = DEFAULT_MAX_KEYFRAME_INTERVAL,
              threshold: float | None = None,
              force: bool = False) -> dict:
        if isinstance(bookmark_id, bool) or not isinstance(bookmark_id, int) or bookmark_id <= 0:
            raise ValueError("收藏编号必须是有效正整数。")
        if not isinstance(detector, str) or detector not in ALLOWED_DETECTORS:
            raise ValueError("detector 仅支持 auto、transnetv2、pyscenedetect、pyscenedetect_adaptive 或 pyscenedetect_content。")
        if isinstance(max_keyframe_interval, bool) or not isinstance(max_keyframe_interval, (int, float)) or not math.isfinite(max_keyframe_interval) or not 1.0 <= max_keyframe_interval <= 300.0:
            raise ValueError("max_keyframe_interval 必须在 1 到 300 秒之间。")
        if threshold is not None and (isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or not 0.01 <= threshold <= 100.0):
            raise ValueError("threshold 参数超出有效范围。")
        if not isinstance(force, bool):
            raise ValueError("force 必须是布尔值。")

        bookmark = self.store.get(bookmark_id)
        if bookmark is None:
            raise PreprocessError("此收藏不存在或已删除。", "not_found")
        resolved = self.store.bookmark_download_media(bookmark_id)
        if resolved is None:
            raise PreprocessError("此收藏尚未下载或本地视频文件缺失，请先完成下载后再预处理。", "media_not_downloaded")
        _, download_record, media_path = resolved

        caps = self.capabilities()
        if not caps["ffmpeg"] or not caps["scene_detect"]:
            raise PreprocessError(preprocess_missing_message(caps, workspace=self.workspace, detector=detector), "tool_missing")
        if detector == "transnetv2" and not caps["transnetv2"]:
            raise PreprocessError(preprocess_missing_message(caps, workspace=self.workspace, detector=detector), "tool_missing")
        if detector.startswith("pyscenedetect") and not caps["pyscenedetect"]:
            raise PreprocessError(preprocess_missing_message(caps, workspace=self.workspace, detector=detector), "tool_missing")

        current_sha = compute_media_sha256(media_path)
        existing = self.store.get_preprocess(bookmark_id)
        if (not force and existing is not None and existing.get("files_intact")
                and existing.get("download_task_id") == download_record["id"]
                and existing.get("media_sha256") == current_sha
                and detector_matches(detector, existing.get("detector"))):
            # Reuse intact result when same media & detector without force=True.
            task_id = uuid.uuid4().hex
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            task = {
                "id": task_id,
                "bookmark_id": bookmark_id,
                "status": "completed",
                "phase": "completed",
                "reused": True,
                "detector": existing["detector"],
                "requested_detector": detector,
                "shot_count": existing["shot_count"],
                "frame_count": existing["frame_count"],
                "run_id": existing["run_id"],
                "message": "已复用现有的完整预处理结果（如需重切请传 force=true）。",
                "created_at": now,
                "completed_at": now,
            }
            with self._lock:
                self._trim_history()
                self._tasks[task_id] = task
            return dict(task)

        if not self._slots.acquire(blocking=False):
            raise PreprocessError("已有预处理任务正在运行，请等待当前视频处理完成后再试。", "busy")

        task_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        task = {
            "id": task_id,
            "bookmark_id": bookmark_id,
            "status": "queued",
            "phase": "queued",
            "reused": False,
            "detector": None,
            "requested_detector": detector,
            "shot_count": None,
            "frame_count": None,
            "extracted_frames": 0,
            "total_frames": None,
            "run_id": None,
            "message": "等待视频预处理开始。",
            "created_at": now,
        }
        with self._lock:
            if self._closing:
                self._slots.release()
                raise PreprocessError("服务正在停止，无法创建新任务。", "closing")
            self._trim_history()
            self._tasks[task_id] = task
            worker = threading.Thread(
                target=self._run,
                args=(
                    task_id, bookmark_id, bookmark["created_at"], bookmark["url"],
                    download_record, media_path, detector, float(max_keyframe_interval), threshold,
                ),
                daemon=True,
                name="preprocess-" + task_id[:8],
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
                    task.update(status="cancelling", message="原收藏已移除，正在取消预处理任务。")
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
                task.update(status="cancelling", message="正在取消预处理任务。")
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
                    task.update(status="failed", message="服务已停止，预处理任务已终止。")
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
                raise PreprocessError("服务已停止，预处理已终止。", "cancelled")
            if self._tasks[task_id]["status"] == "cancelling":
                raise PreprocessError("预处理任务已取消。", "cancelled")
        if self._clock() >= deadline:
            raise PreprocessError("预处理达到总时长上限（30 分钟），任务已停止。", "timed_out")

    def _run(self, task_id: str, bookmark_id: int, bm_created_at: str, bm_url: str,
             download_record: dict, media_path: Path,
             detector: str, max_keyframe_interval: float, threshold: float | None) -> None:
        run_id = uuid.uuid4().hex
        staging_dir = self.staging / run_id
        final_dir = self.directory / f"bookmark-{bookmark_id}" / run_id
        published = False
        deadline = self._clock() + TOTAL_TIMEOUT
        try:
            checked_path(self.directory)
            checked_path(self.staging)
            self.staging.mkdir(parents=True, exist_ok=True)
            staging_dir.mkdir(parents=True, exist_ok=False)

            self._update(task_id, status="running", phase="probing", run_id=run_id, message="正在读取视频信息与切分镜头。")

            def on_phase(phase: str, info: dict):
                messages = {
                    "probing": "正在用 FFprobe 读取视频元数据。",
                    "detecting": "正在执行镜头边界检测。",
                    "extracting": "正在提取代表关键帧。",
                }
                patch = {"phase": phase, "message": messages.get(phase, "正在预处理视频。")}
                for key in ("shot_count", "total_frames", "extracted_frames", "detector"):
                    if key in info and info[key] is not None:
                        patch[key] = info[key]
                self._update(task_id, **patch)

            result = preprocess_video(
                media_path,
                staging_dir,
                workspace=self.workspace,
                ffmpeg=self.ffmpeg,
                analysis_python=self.analysis_python,
                analysis_site_packages=self.analysis_site_packages,
                detector=detector,
                threshold=threshold,
                max_keyframe_interval=max_keyframe_interval,
                relpath_prefix=f"bookmark-{bookmark_id}/{run_id}",
                on_phase=on_phase,
                cancel_check=lambda: self._check_abort(task_id, deadline),
                on_process=lambda proc: self._set_process(task_id, proc),
            )
            self._check_abort(task_id, deadline)
            self._update(task_id, phase="saving", message="正在写入关键帧与镜头时间码记录。")
            self.directory.mkdir(parents=True, exist_ok=True)
            _publish_staging_dir(staging_dir, final_dir, self.directory)
            published = True

            record_payload = {
                "run_id": run_id,
                "download_task_id": download_record["id"],
                "media_relpath": download_record["files"][0],
                "media_sha256": result["media_sha256"],
                "duration_seconds": result["duration_seconds"],
                "width": result["width"],
                "height": result["height"],
                "fps": result["fps"],
                "video_codec": result["video_codec"],
                "audio_codec": result["audio_codec"],
                "has_audio": result["has_audio"],
                "detector": result["detector"],
                "detector_config": result["detector_config"],
                "shots": result["shots"],
            }
            saved, _ = self.store.save_preprocess(
                bookmark_id,
                record_payload,
                expected_created_at=bm_created_at,
                expected_url=bm_url,
            )
            self.store.cleanup_unreferenced_analysis_runs(bookmark_id)

            with self._lock:
                task = self._tasks[task_id]
                if task["status"] == "cancelling":
                    task.update(status="cancelled", phase="cancelled", message="预处理任务已取消。")
                else:
                    task.update(
                        status="completed",
                        phase="completed",
                        detector=saved["detector"],
                        shot_count=saved["shot_count"],
                        frame_count=saved["frame_count"],
                        extracted_frames=saved["frame_count"],
                        total_frames=saved["frame_count"],
                        completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        message=f"已完成镜头切分（{saved['shot_count']} 个镜头，{saved['frame_count']} 张关键帧）。",
                    )
        except Exception as exc:
            if published:
                self.store._remove_analysis_dir(final_dir)
            with self._lock:
                task = self._tasks[task_id]
                cancelled = task["status"] == "cancelling" or (isinstance(exc, PreprocessError) and exc.code == "cancelled")
                if cancelled:
                    task.update(status="cancelled", phase="cancelled", message="预处理任务已取消，原有数据保持不变。")
                else:
                    code = exc.code if isinstance(exc, PreprocessError) else "preprocess_failed"
                    msg = str(exc) if isinstance(exc, (PreprocessError, ValueError, ToolError)) else "视频预处理失败，请重试。"
                    task.update(status="failed", phase="failed", error_code=code, message=msg[:400])
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            with self._lock:
                self._processes.pop(task_id, None)
                self._workers.pop(task_id, None)
            self._slots.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FrameTrace M2 本地视频切镜头与关键帧提取 CLI")
    parser.add_argument("video", nargs="?", help="本地视频文件路径")
    parser.add_argument("--out", help="关键帧输出目录（必须位于当前工作区或指定目录）")
    parser.add_argument("--detector", choices=ALLOWED_DETECTORS, default=DEFAULT_DETECTOR, help="镜头检测器模式（默认 auto）")
    parser.add_argument("--max-interval", type=float, default=DEFAULT_MAX_KEYFRAME_INTERVAL, help="单镜头最大抽帧间隔秒数（默认 10）")
    parser.add_argument("--max-width", type=int, default=DEFAULT_MAX_FRAME_WIDTH, help="关键帧最大宽度像素（默认 1280）")
    parser.add_argument("--threshold", type=float, default=None, help="可选检测阈值覆盖")
    parser.add_argument("--check", action="store_true", help="仅检查本机预处理依赖状态")
    args = parser.parse_args(argv)

    workspace = Path(__file__).resolve().parents[1]
    if args.check:
        print(json.dumps(analysis_capabilities(workspace), ensure_ascii=False, indent=2))
        return 0
    if not args.video or not args.out:
        parser.error("请提供视频文件路径和 --out 输出目录，或使用 --check。")
    try:
        result = preprocess_video(
            Path(args.video),
            Path(args.out),
            workspace=workspace,
            detector=args.detector,
            threshold=args.threshold,
            max_keyframe_interval=args.max_interval,
            max_width=args.max_width,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (PreprocessError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
