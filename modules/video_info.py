from __future__ import annotations

from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from modules.common import run_json, which_or_raise


def _fraction(value: str | None) -> float | None:
    if not value or value in {"N/A", "0/0"}:
        return None
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        return None


def probe_video(path: Path) -> dict:
    stat = path.stat()
    return dict(_probe_video_cached(str(path), stat.st_size, stat.st_mtime_ns))


@lru_cache(maxsize=48)
def _probe_video_cached(path_text: str, _size: int, _mtime_ns: int) -> dict:
    path = Path(path_text)
    ffprobe = which_or_raise("ffprobe")
    data = run_json([
        ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)
    ], timeout=90)
    streams = data.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeError("No video stream was found in the file")
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    duration = _safe_float(video.get("duration")) or _safe_float(fmt.get("duration")) or 0.0
    avg_fps = _fraction(video.get("avg_frame_rate"))
    nominal_fps = _fraction(video.get("r_frame_rate"))
    fps = avg_fps or nominal_fps
    nb_frames = _safe_int(video.get("nb_frames"))
    start_time = _safe_float(video.get("start_time")) or _safe_float(fmt.get("start_time")) or 0.0
    is_cfr = bool(avg_fps and nominal_fps and abs(avg_fps - nominal_fps) < 1e-9 and nb_frames and fps)
    return {
        "name": path.name,
        "path": str(path),
        "duration": duration,
        "duration_text": _format_duration(duration),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": fps,
        "fps_text": f"{fps:.3f}" if fps else "—",
        "avg_frame_rate": video.get("avg_frame_rate", "N/A"),
        "r_frame_rate": video.get("r_frame_rate", "N/A"),
        "nb_frames": nb_frames,
        "start_time": start_time,
        "is_cfr": is_cfr,
        "codec": video.get("codec_name", "unknown"),
        "profile": video.get("profile"),
        "pix_fmt": video.get("pix_fmt", "unknown"),
        "bits_per_raw_sample": _safe_int(video.get("bits_per_raw_sample")),
        "color_space": video.get("color_space"),
        "color_transfer": video.get("color_transfer"),
        "color_primaries": video.get("color_primaries"),
        "color_range": video.get("color_range"),
        "has_audio": audio is not None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "container": fmt.get("format_name", "unknown"),
        "size": path.stat().st_size,
    }


def _safe_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
