"""Plan an editing copy from actual streams, without changing source selection."""
import json
import math
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .download_files import checked_path, media_file
from .tools import ToolError

LOCAL_INPUT = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm,flv,avi,ogg,mpegts"]
VALIDATION_ERROR = "无法确认剪辑兼容 MP4 的视频或音轨，请重试或改用原始音视频流。"
CONVERSION_ERROR = "剪辑兼容 MP4 处理失败，请检查磁盘空间和 FFmpeg，或改用原始音视频流。"


@dataclass(frozen=True)
class Tracks:
    mp4: bool
    video: int
    copy_video: bool
    size: tuple[int, int]
    audio: tuple[tuple[int, bool], ...]
    duration: float
    millisecond_rate: str | None = None

    @property
    def needs_encoding(self):
        return not self.copy_video or not all(copy for _, copy in self.audio)


def inspect_tracks(file: Path, ffmpeg: Path) -> Tracks:
    try:
        if not media_file(file):
            raise ValueError
        probe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
        result = subprocess.run([
            str(probe), "-v", "error", *LOCAL_INPUT, "-show_entries",
            "stream=index,codec_type,codec_name,width,height,pix_fmt,time_base,start_pts,r_frame_rate,avg_frame_rate:"
            "stream_disposition=attached_pic:"
            "format=duration,format_name:format_tags=major_brand", "-of", "json", str(file)
        ], capture_output=True, timeout=20, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout)
        container, streams = data["format"], data["streams"]
        video = next(s for s in streams if s["codec_type"] == "video"
                     and not s.get("disposition", {}).get("attached_pic"))
        size = int(video["width"]), int(video["height"])
        duration = float(container["duration"])
        if min(size) <= 0 or not math.isfinite(duration) or duration <= 0:
            raise ValueError
        # MOV, MP4 and 3GP share a demuxer. A renamed QuickTime file still needs remuxing.
        brand = container.get("tags", {}).get("major_brand", "").strip().lower()
        mp4 = (file.suffix.lower() == ".mp4" and "mp4" in container["format_name"].split(",")
               and brand.startswith(("iso", "mp4", "avc", "m4v", "dash", "msnv")))
        copy_video = video["codec_name"] == "h264" and video["pix_fmt"] in ("yuv420p", "yuvj420p")
        audio = tuple((int(s["index"]), s["codec_name"] == "aac") for s in streams if s["codec_type"] == "audio")
        rate = None
        if (copy_video and not mp4 and video.get("time_base") == "1/1000" and video.get("start_pts") == 0
                and video.get("r_frame_rate") == video.get("avg_frame_rate")):
            rate = video.get("avg_frame_rate")
        return Tracks(mp4, int(video["index"]), copy_video, size, audio, duration, rate)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, AttributeError, subprocess.SubprocessError):
        raise ToolError(VALIDATION_ERROR, "format_validation") from None


def _fixed_time_base(source, ffmpeg, tracks):
    """Recover a constant frame grid only if every timestamp agrees to the nearest ms."""
    if not tracks.millisecond_rate:
        return None
    try:
        fps = Fraction(tracks.millisecond_rate)
        # Matroska can report 59.94 as 19001/317. Every packet must still match the grid below.
        broadcast = Fraction(round(fps * 1001 / 1000) * 1000, 1001)
        if abs(fps - broadcast) * 1_000_000 <= fps:
            fps = broadcast
        if not 1 <= fps <= 240 or (1000 / fps).denominator == 1:
            return None
        # Bound the optional packet scan. Leave long, variable-rate or ambiguous inputs untouched.
        limit = 200_000
        if tracks.duration * fps >= limit:
            return None
        probe = ffmpeg.with_name("ffprobe" + ffmpeg.suffix)
        packets = subprocess.run([
            str(probe), "-v", "error", *LOCAL_INPUT, "-select_streams", str(tracks.video),
            "-read_intervals", f"%+#{limit}", "-show_entries", "packet=pts,dts", "-of", "csv=p=0", str(source)
        ], capture_output=True, timeout=10, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = packets.stdout.splitlines()
        if not 2 <= len(rows) < limit:
            return None
        # Decode order differs from display order with B-frames. Check both independently.
        step = 1000 * fps.denominator
        seen = bytearray(len(rows))
        previous = None

        def frame_index(stamp):
            ticks = int(stamp) * fps.numerator
            frame = round(ticks / step)
            if abs(ticks - frame * step) * 2 > fps.numerator:
                raise ValueError
            return frame

        for row in rows:
            pts, dts = row.split(b",")
            index = frame_index(pts)
            if not 0 <= index < len(rows) or seen[index]:
                return None
            seen[index] = 1
            if dts != b"N/A":
                frame = frame_index(dts)
                if previous is not None and frame != previous + 1:
                    return None
                previous = frame
        return f"{fps.denominator}/{fps.numerator}"
    except (OSError, ValueError, ArithmeticError, subprocess.SubprocessError):
        return None


def editing_copy(source: Path, ffmpeg: Path, run) -> Path:
    before = inspect_tracks(source, ffmpeg)
    if before.mp4 and not before.needs_encoding:
        return source

    output = checked_path(source.with_name("media.edit.mp4"))
    if output.exists():
        raise ToolError(CONVERSION_ERROR, "format_conversion")
    inputs = [str(ffmpeg), "-nostdin", "-v", "error", "-xerror", "-n", *LOCAL_INPUT,
              "-noautorotate", "-i", str(source)]
    audio_map = [arg for index, _ in before.audio for arg in ("-map", f"0:{index}")]
    audio_options = []
    for index, (_, compatible) in enumerate(before.audio):
        audio_options.extend([f"-c:a:{index}", "copy"] if compatible else
                             [f"-c:a:{index}", "aac", f"-b:a:{index}", "192k"])
    expected_size = before.size
    video_options = ["-c:v", "copy"]
    if not before.copy_video:
        video_options = ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
                         "-pix_fmt", "yuv420p", "-fps_mode:v", "passthrough"]
        expected_size = tuple(dim + dim % 2 for dim in before.size)
        if expected_size != before.size:
            # Keep every source pixel. Only the right or bottom edge may grow by one.
            video_options.extend(["-vf", f"format=yuv444p,pad={expected_size[0]}:{expected_size[1]}:0:0"])
    time_base = _fixed_time_base(source, ffmpeg, before)
    if time_base:
        # Only a verified zero-based video grid can use this correction. Preserve AAC priming
        # instead of moving video to the nearest frame after a negative audio start.
        inputs.append("-copyts")
        rate = 1 / Fraction(time_base)
        try:
            version = subprocess.check_output([str(ffmpeg), "-version"], timeout=5,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            raise ToolError(CONVERSION_ERROR, "format_conversion") from None
        if re.match(rb"ffmpeg version n?6\.0(?!\d)", version):
            # In 6.0 a pending audio encoder can leave setts in input milliseconds.
            # Stage only the audio, so all streams are copied when the MP4 clock starts.
            if before.needs_encoding:
                audio = checked_path(source.with_name("media.edit.m4a"))
                if audio.exists():
                    raise ToolError(CONVERSION_ERROR, "format_conversion")
                run([*inputs, *audio_map, *audio_options, "-f", "mp4", str(audio)], audio, "transcoding")
                inputs.extend([*LOCAL_INPUT, "-i", str(audio)])
                audio_map, audio_options = ["-map", "1:a"], ["-c:a", "copy"]
            scale, step = rate.numerator, rate.denominator
            video_options.extend(["-video_track_timescale", str(scale), "-bsf:v",
                                  f"setts=time_base=1/{scale}:pts=round(PTS/{step})*{step}:"
                                  f"dts=round(DTS/{step})*{step}:duration={step}"])
        else:
            video_options.extend(["-r:v", str(rate), "-bsf:v",
                                  f"setts=time_base={time_base}:pts=PTS:dts=DTS:duration=1"])
    args = [*inputs, "-map", f"0:{before.video}", *audio_map, *video_options, *audio_options,
            "-movflags", "+faststart", "-f", "mp4", str(output)]
    run(args, output, "transcoding" if before.needs_encoding else "remuxing")
    after = inspect_tracks(output, ffmpeg)
    if (not after.mp4 or after.needs_encoding or after.size != expected_size
            or len(after.audio) != len(before.audio)
            or abs(after.duration - before.duration) > max(0.5, before.duration * 0.001)):
        raise ToolError(VALIDATION_ERROR, "format_validation")
    return output
