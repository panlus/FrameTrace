"""Isolated Python 3.12 transcription + vocal separation worker (faster-whisper + audio-separator).

Protocol:
  - Normal mode: reads one JSON request object from stdin, writes one JSON result object to stdout.
  - Probe mode (`--capabilities`): writes runtime capability JSON to stdout.
All library stdout/logging is redirected to stderr so stdout stays strictly parseable JSON.
"""
from __future__ import annotations

import contextlib
import gc
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

DEFAULT_VOCAL_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
PROGRESS_PREFIX = "FRAMETRACE_TR_PROGRESS:"


def _emit_progress(stream, phase: str, **fields) -> None:
    try:
        payload = {"phase": phase, **fields}
        stream.write(PROGRESS_PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
        stream.flush()
    except Exception:
        pass


def _register_cuda_dlls() -> None:
    """Reuse CUDA 12 / cuDNN 9 DLLs already bundled inside torch/lib on Windows."""
    if os.name != "nt":
        return
    try:
        import torch
        torch_lib = Path(torch.__file__).resolve().parent / "lib"
        if torch_lib.is_dir():
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(torch_lib))
            current = os.environ.get("PATH", "")
            if str(torch_lib) not in current:
                os.environ["PATH"] = str(torch_lib) + os.pathsep + current
    except Exception:
        pass


def check_vocal_imports() -> None:
    """Import the delayed BS-RoFormer path without allocating a model or fetching weights."""
    from audio_separator.separator import Separator
    from audio_separator.separator.architectures.mdxc_separator import MDXCSeparator
    from audio_separator.separator.uvr_lib_v5.roformer.bs_roformer import BSRoformer
    import audioread

    if not all(callable(entry) for entry in (Separator, MDXCSeparator, BSRoformer, audioread.audio_open)):
        raise ImportError("人声分离依赖入口不完整")


def _probe_capabilities() -> dict:
    info = {
        "ok": True,
        "python": sys.version.split()[0],
        "faster_whisper": False,
        "ctranslate2_cuda": False,
        "cuda_device": None,
        "audio_separator": False,
        "default_vocal_model": DEFAULT_VOCAL_MODEL,
    }
    with contextlib.redirect_stdout(sys.stderr):
        _register_cuda_dlls()
        try:
            import torch
            if torch.cuda.is_available():
                info["cuda_device"] = torch.cuda.get_device_name(0)
        except Exception:
            pass
        try:
            import ctranslate2
            import faster_whisper  # noqa: F401
            info["faster_whisper"] = True
            info["ctranslate2_cuda"] = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            pass
        try:
            check_vocal_imports()
            info["audio_separator"] = True
        except Exception:
            pass
    return info


def _extract_wav_for_separation(video_path: str, wav_path: Path, ffmpeg_path: str | None) -> Path:
    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    cmd = [
        ffmpeg_bin, "-v", "error", "-nostdin", "-y",
        "-protocol_whitelist", "file",
        "-i", video_path,
        "-vn", "-sn", "-dn",
        "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2",
        str(wav_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size <= 44:
        raise RuntimeError("FFmpeg 无法提取用于人声分离的 WAV 音轨。")
    return wav_path


def _decode_audio_16k_f32(audio_path: str, ffmpeg_path: str | None):
    """Decode any media/audio file to 16 kHz mono float32 numpy array via FFmpeg.

    Passing a decoded float32 waveform to faster-whisper avoids PyAV 19's removal of
    `metadata_errors` inside faster_whisper.audio.decode_audio without patching upstream.
    """
    import numpy as np

    ffmpeg_bin = ffmpeg_path or "ffmpeg"
    cmd = [
        ffmpeg_bin, "-v", "error", "-nostdin",
        "-protocol_whitelist", "file",
        "-i", audio_path,
        "-vn", "-sn", "-dn",
        "-ac", "1", "-ar", "16000",
        "-f", "f32le", "-acodec", "pcm_f32le",
        "pipe:1",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=300,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or len(proc.stdout) < 4:
        raise RuntimeError("FFmpeg 无法解码 16 kHz 单声道音频。")
    usable = len(proc.stdout) - (len(proc.stdout) % 4)
    return np.frombuffer(proc.stdout[:usable], dtype=np.float32).copy()


def _separate_vocals(video_path: str, work_dir: Path, cache_dir: Path, *,
                     vocal_model: str | None = None,
                     ffmpeg_path: str | None = None) -> tuple[Path, str, float]:
    import torch
    from audio_separator.separator import Separator

    started = time.monotonic()
    model_name = vocal_model or DEFAULT_VOCAL_MODEL
    wav_in = _extract_wav_for_separation(video_path, work_dir / "source_audio.wav", ffmpeg_path)
    sep_out_dir = work_dir / "stems"
    sep_out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    use_autocast = bool(torch.cuda.is_available())
    separator = Separator(
        log_level=logging.WARNING,
        model_file_dir=str(cache_dir),
        output_dir=str(sep_out_dir),
        output_format="WAV",
        output_single_stem="Vocals",
        use_autocast=use_autocast,
    )
    try:
        separator.load_model(model_filename=model_name)
        outputs = separator.separate(str(wav_in))
    finally:
        # Release GPU VRAM before loading faster-whisper (critical on 8 GB RTX 4060).
        del separator
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    if not outputs:
        raise RuntimeError("人声分离未产出有效音频文件。")
    candidates = [Path(p) if Path(p).is_absolute() else (sep_out_dir / p) for p in outputs]
    vocal_file = next((p for p in candidates if "vocal" in p.name.lower() and p.is_file()), None)
    if vocal_file is None:
        vocal_file = next((p for p in candidates if p.is_file()), None)
    if vocal_file is None or vocal_file.stat().st_size <= 44:
        raise RuntimeError("人声分离输出文件缺失或为空。")
    return vocal_file, model_name, round(time.monotonic() - started, 3)


def _select_whisper_device(requested_device: str) -> tuple[str, str, str | None]:
    import ctranslate2

    cuda_available = ctranslate2.get_cuda_device_count() > 0
    if requested_device == "cpu":
        return "cpu", "int8", None
    if requested_device == "cuda":
        if not cuda_available:
            raise RuntimeError("未检测到可用 CUDA 设备。")
        return "cuda", "float16", None
    if cuda_available:
        return "cuda", "float16", None
    return "cpu", "int8", "cuda_unavailable"


def _run_transcribe(request: dict, progress_stream=None) -> dict:
    _register_cuda_dlls()
    video_path = request.get("video_path")
    mode = request.get("mode", "speech")
    model_name = request.get("model", "large-v3-turbo")
    language = request.get("language") or None
    requested_device = request.get("device", "auto")
    vocal_model_req = request.get("vocal_model") or None
    download_source = request.get("download_source") or "auto"
    whisper_cache = Path(request.get("whisper_cache_dir") or tempfile.gettempdir())
    sep_cache = Path(request.get("separator_cache_dir") or tempfile.gettempdir())
    ffmpeg_path = request.get("ffmpeg_path")

    pstream = progress_stream or sys.stderr

    if not isinstance(video_path, str) or not video_path or not Path(video_path).is_file():
        return {"ok": False, "code": "media_invalid", "message": "媒体文件不存在或不可读。"}

    own_temp = None
    if request.get("work_dir"):
        work_dir = Path(request["work_dir"])
        work_dir.mkdir(parents=True, exist_ok=True)
    else:
        own_temp = tempfile.TemporaryDirectory(prefix="ft-tr-")
        work_dir = Path(own_temp.name)

    try:
        audio_input = video_path
        vocal_separated = False
        vocal_model_used = None
        elapsed_sep = None

        if mode == "vocal_sep":
            _emit_progress(pstream, "separating", model=vocal_model_req or DEFAULT_VOCAL_MODEL)
            try:
                vocal_path, vocal_model_used, elapsed_sep = _separate_vocals(
                    video_path,
                    work_dir,
                    sep_cache,
                    vocal_model=vocal_model_req,
                    ffmpeg_path=ffmpeg_path,
                )
                audio_input = str(vocal_path)
                vocal_separated = True
            except ModuleNotFoundError as exc:
                return {"ok": False, "code": "tool_missing", "message": f"未安装 audio-separator 依赖：{exc}"}

        from faster_whisper import WhisperModel

        device, compute_type, fallback_reason = _select_whisper_device(requested_device)
        t_stage = time.monotonic()

        # Resolve local model cache (flat or HF snapshot) and auto-download large-v3-turbo with ModelScope fallback.
        model_ref = model_name
        model_downloaded = False
        download_source_used = "cached"
        elapsed_model_download = 0.0
        try:
            root_dir = Path(__file__).resolve().parents[1]
            if str(root_dir) not in sys.path:
                sys.path.insert(0, str(root_dir))
            from frametrace.local_ai import download_whisper_model, resolve_cached_whisper_model

            cached_dir = resolve_cached_whisper_model(whisper_cache, model_name)
            if cached_dir is not None:
                model_ref = str(cached_dir)
            elif model_name in ("large-v3-turbo", "turbo"):
                dl_t0 = time.monotonic()
                _emit_progress(pstream, "downloading_model", source=download_source, percent=0.0, model=model_name)
                local_dir, used_src = download_whisper_model(
                    whisper_cache,
                    source=download_source,
                    on_progress=lambda info: _emit_progress(
                        pstream,
                        "downloading_model",
                        model=model_name,
                        source=info.get("source"),
                        switched_from=info.get("switched_from"),
                        file=info.get("file"),
                        percent=info.get("percent"),
                        speed_bps=info.get("speed_bps"),
                        message=info.get("message"),
                    ),
                )
                model_ref = str(local_dir)
                download_source_used = used_src
                model_downloaded = used_src != "cached"
                elapsed_model_download = round(time.monotonic() - dl_t0, 3)
            else:
                download_source_used = download_source
                if download_source == "hf_mirror" and not os.environ.get("HF_ENDPOINT"):
                    os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
                _emit_progress(pstream, "downloading_model", source=download_source, percent=None, model=model_name)
        except Exception as dl_exc:
            # If download_whisper_model failed, let the structured error surface clearly instead of hanging.
            if model_name in ("large-v3-turbo", "turbo") and type(dl_exc).__name__ == "LocalAIError":
                return {"ok": False, "code": "transcribe_failed", "message": str(dl_exc)[:400]}
            if download_source == "hf_mirror" and not os.environ.get("HF_ENDPOINT"):
                os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"

        load_t0 = time.monotonic()
        while True:
            _emit_progress(pstream, "loading_model", device=device, model=model_name, fallback_reason=fallback_reason, cached=(not model_downloaded))
            try:
                whisper_model = WhisperModel(
                    model_ref,
                    device=device,
                    compute_type=compute_type,
                    download_root=str(whisper_cache),
                )
                break
            except Exception as exc:
                if requested_device == "auto" and device == "cuda":
                    fallback_reason = f"cuda_init_failed:{type(exc).__name__}"
                    device, compute_type = "cpu", "int8"
                    continue
                # Only diagnose the cache after the last eligible device fails.
                if not model_downloaded and model_name in ("large-v3-turbo", "turbo"):
                    try:
                        from frametrace.local_ai import verify_whisper_model_integrity
                        ok, bad_files = verify_whisper_model_integrity(whisper_cache, model_name)
                        if not ok:
                            detail = "、".join(bad_files[:3])
                            raise RuntimeError(f"本地语音模型文件校验未通过（可能已损坏：{detail}），请在「设置 → 本地分析环境」重新下载模型。")
                    except RuntimeError:
                        raise
                    except Exception:
                        pass
                raise
        elapsed_model_load = round(time.monotonic() - load_t0, 3)

        if mode == "music":
            vad_filter = False
            vad_parameters = None
            condition_prev = False
        elif mode == "vocal_sep":
            # Isolated vocals have instrumental removed; gentle VAD preserves airy/soft singing
            # while cleanly skipping pure-instrumental silence.
            vad_filter = True
            vad_parameters = {"threshold": 0.3, "min_silence_duration_ms": 400}
            condition_prev = False
        else:
            vad_filter = True
            vad_parameters = {"min_silence_duration_ms": 500}
            condition_prev = True

        transcribe_kwargs = {
            "language": language,
            "beam_size": 5,
            "vad_filter": vad_filter,
            "condition_on_previous_text": condition_prev,
            "no_speech_threshold": 0.6,
            "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0,
        }
        if vad_parameters is not None:
            transcribe_kwargs["vad_parameters"] = vad_parameters

        def _collect(seg_iter, cutoff: float, logprob_cutoff: float = -1.0, *, total_dur: float = 0.0, progress_phase: str = "transcribing"):
            collected = []
            filtered = 0
            covered = 0.0
            last_emit = 0.0
            for seg in seg_iter:
                text = (seg.text or "").strip()
                if not text:
                    continue
                no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
                avg_logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
                if no_speech >= cutoff and avg_logprob < logprob_cutoff:
                    filtered += 1
                    continue
                start_s = float(seg.start)
                end_s = float(seg.end)
                if not (math.isfinite(start_s) and math.isfinite(end_s)):
                    continue
                s0 = round(max(0.0, start_s), 4)
                e0 = round(max(start_s, end_s), 4)
                covered += max(0.0, e0 - s0)
                collected.append({
                    "start_seconds": s0,
                    "end_seconds": e0,
                    "text": text,
                })
                now = time.monotonic()
                if len(collected) == 1 or now - last_emit >= 0.75:
                    last_emit = now
                    _emit_progress(
                        pstream,
                        progress_phase,
                        device=device,
                        fallback_reason=fallback_reason,
                        processed_seconds=round(min(e0, total_dur) if total_dur > 0 else e0, 1),
                        total_seconds=round(total_dur, 1),
                        segment_count=len(collected),
                    )
            return collected, filtered, covered

        dec_t0 = time.monotonic()
        _emit_progress(pstream, "decoding_audio", device=device, fallback_reason=fallback_reason)
        audio_wave = _decode_audio_16k_f32(audio_input, ffmpeg_path)
        elapsed_audio_decode = round(time.monotonic() - dec_t0, 3)
        audio_duration = len(audio_wave) / 16000.0
        audio_rms = float((audio_wave ** 2).mean() ** 0.5) if len(audio_wave) > 0 else 0.0

        tr_t0 = time.monotonic()
        _emit_progress(
            pstream,
            "transcribing",
            device=device,
            fallback_reason=fallback_reason,
            processed_seconds=0.0,
            total_seconds=round(audio_duration, 1),
            segment_count=0,
        )
        segments_iter, info = whisper_model.transcribe(audio_wave, **transcribe_kwargs)

        no_speech_cutoff = 0.8 if mode in ("music", "vocal_sep") else 0.85
        segments, filtered_hallucinations, covered_seconds = _collect(
            segments_iter, no_speech_cutoff, total_dur=audio_duration, progress_phase="transcribing"
        )

        # Auto-recover from Silero VAD starvation on stylized/AIGC/BGM-mixed speech:
        # if audible audio (>=12s, RMS>=0.015) yielded <12% speech coverage under VAD,
        # run one fast no-VAD pass with condition_on_previous_text=False and adopt it
        # only when it recovers materially more genuine speech.
        vad_retry_used = False
        if vad_filter and audio_duration >= 12.0 and audio_rms >= 0.015 and covered_seconds < audio_duration * 0.12:
            vad_retry_used = True
            _emit_progress(
                pstream,
                "vad_retry",
                device=device,
                fallback_reason=fallback_reason,
                processed_seconds=0.0,
                total_seconds=round(audio_duration, 1),
                segment_count=len(segments),
            )
            retry_kwargs = {
                **transcribe_kwargs,
                "vad_filter": False,
                "condition_on_previous_text": False,
            }
            retry_kwargs.pop("vad_parameters", None)
            alt_iter, alt_info = whisper_model.transcribe(audio_wave, **retry_kwargs)
            alt_segments, alt_filtered, alt_covered = _collect(
                alt_iter, 0.75, -0.9, total_dur=audio_duration, progress_phase="vad_retry"
            )
            alt_chars = sum(len(s["text"]) for s in alt_segments)
            if (
                len(alt_segments) > len(segments)
                and alt_covered > max(covered_seconds * 1.5, covered_seconds + 4.0)
                and alt_chars >= 6
            ):
                segments = alt_segments
                filtered_hallucinations = alt_filtered
                info = alt_info
                vad_filter = False
                fallback_reason = f"{fallback_reason};vad_starved_no_vad_retry" if fallback_reason else "vad_starved_no_vad_retry"

        elapsed_tr = round(time.monotonic() - tr_t0, 3)
        lang = str(getattr(info, "language", "") or "")
        lang_prob = getattr(info, "language_probability", None)
        if isinstance(lang_prob, (int, float)) and math.isfinite(lang_prob):
            lang_prob = round(min(max(0.0, float(lang_prob)), 1.0), 4)
        else:
            lang_prob = None

        del whisper_model
        gc.collect()
        return {
            "ok": True,
            "engine": "faster-whisper",
            "model": model_name,
            "resolved_model": model_name,
            "mode": mode,
            "device": device,
            "compute_type": compute_type,
            "language": lang,
            "language_probability": lang_prob,
            "vad_filter": vad_filter,
            "vad_retry_used": vad_retry_used,
            "vocal_separated": vocal_separated,
            "vocal_model": vocal_model_used,
            "fallback_reason": fallback_reason,
            "model_downloaded": model_downloaded,
            "download_source_used": download_source_used,
            "elapsed_model_download_seconds": elapsed_model_download,
            "elapsed_model_load_seconds": elapsed_model_load,
            "elapsed_audio_decode_seconds": elapsed_audio_decode,
            "elapsed_separate_seconds": elapsed_sep,
            "elapsed_transcribe_seconds": elapsed_tr,
            "elapsed_total_stage_seconds": round(time.monotonic() - t_stage, 3),
            "filtered_hallucinations": filtered_hallucinations,
            "segments": segments,
        }
    except ModuleNotFoundError as exc:
        return {"ok": False, "code": "tool_missing", "message": f"缺少转录依赖：{exc}"}
    except Exception as exc:
        return {"ok": False, "code": "transcribe_failed", "message": f"转录执行失败：{type(exc).__name__}: {exc}"}
    finally:
        if own_temp is not None:
            own_temp.cleanup()


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    real_stdout = sys.stdout
    real_stderr = sys.stderr
    try:
        if "--capabilities" in args:
            result = _probe_capabilities()
        else:
            raw = sys.stdin.read()
            request = json.loads(raw)
            if not isinstance(request, dict):
                result = {"ok": False, "code": "transcribe_failed", "message": "无效的转录请求。"}
            else:
                with contextlib.redirect_stdout(sys.stderr):
                    result = _run_transcribe(request, progress_stream=real_stderr)
    except Exception as exc:
        result = {"ok": False, "code": "transcribe_failed", "message": f"转录子进程异常：{type(exc).__name__}: {exc}"}
    real_stdout.write(json.dumps(result, ensure_ascii=False))
    real_stdout.flush()
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
