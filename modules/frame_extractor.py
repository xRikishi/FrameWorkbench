from __future__ import annotations

import os
import subprocess
import tempfile
import uuid
from pathlib import Path

from config import FFMPEG_THREADS, FRAME_CACHE_DIR, MAX_PREVIEW_DIMENSION
from modules.frame_index import open_index
from modules.video_info import probe_video
from modules.common import file_signature, which_or_raise



def _pixel_format(info: dict) -> str:
    pix_fmt = (info.get("pix_fmt") or "").lower()
    bits = info.get("bits_per_raw_sample") or 0
    if bits > 8 or any(token in pix_fmt for token in ("10", "12", "14", "16")):
        return "rgb48be"
    return "rgb24"


def _process_options() -> dict:
    return {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    }


def _encode_options(info: dict, selected_format: str, preview: bool) -> list[str]:
    pixel_fmt = "yuvj420p" if preview else _pixel_format(info)
    if preview or selected_format in {"jpg", "jpeg"}:
        return ["-q:v", "3" if preview else "2", "-pix_fmt", "yuvj420p", "-f", "image2"]
    if selected_format == "tiff":
        tiff_pixel_fmt = "rgb48le" if pixel_fmt == "rgb48be" else "rgb24"
        return ["-c:v", "tiff", "-compression_algo", "raw", "-pix_fmt", tiff_pixel_fmt]
    return ["-c:v", "png", "-compression_level", "2", "-pred", "mixed", "-pix_fmt", pixel_fmt]


def _validate_format(output: Path, preview: bool, output_format: str | None) -> str:
    selected_format = (output_format or output.suffix.lstrip(".") or "png").lower()
    if preview:
        return "jpg"
    if selected_format not in {"png", "tiff", "jpg", "jpeg"}:
        raise ValueError("Supported formats are PNG, TIFF, and JPEG previews")
    return selected_format


def _run(command, cancellation=None, register_process=None, clear_process=None) -> None:
    process = subprocess.Popen(command, **_process_options())
    if register_process:
        register_process(process)
    try:
        while process.poll() is None:
            if cancellation and cancellation():
                process.terminate()
                try:
                    process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise InterruptedError("Frame extraction cancelled")
            try:
                process.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                continue
        error = process.stderr.read() if process.stderr else ""
        if process.returncode != 0:
            raise RuntimeError(error.strip()[-1200:] or f"FFmpeg exited with code {process.returncode}")
    finally:
        if clear_process:
            clear_process(process)
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stderr:
            process.stderr.close()


def _atomic_target(output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    return output.with_name(f".{output.stem}.{uuid.uuid4().hex[:10]}.tmp{output.suffix}")


def extract_frame(
    source: Path,
    frame_number: int,
    output: Path,
    preview: bool = False,
    max_dimension: int = MAX_PREVIEW_DIMENSION,
    output_format: str | None = None,
    cancellation=None,
    register_process=None,
    clear_process=None,
) -> Path:
    """Extract a 1-based display-order frame using the nearest indexed keyframe."""
    if frame_number < 1:
        raise ValueError("Frame numbering starts at 1")
    ffmpeg = which_or_raise("ffmpeg")
    info = probe_video(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open_index(source) as index:
        zero_based = frame_number - 1
        target_ts, _ = index.record(zero_based)
        anchor_index, anchor_ts = index.seek_anchor(zero_based)
        local_offset = zero_based - anchor_index

    if cancellation and cancellation():
        raise InterruptedError("Frame extraction cancelled")

    selected_format = _validate_format(output, preview, output_format)
    temporary = _atomic_target(output)
    temporary.unlink(missing_ok=True)
    filters = [] if local_offset == 0 else [f"select=eq(n\\,{local_offset})"]
    if preview:
        filters.append(f"scale='min({max_dimension},iw)':-2:flags=fast_bilinear")
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", str(FFMPEG_THREADS),
        "-ss", f"{anchor_ts:.9f}", "-i", str(source), "-map", "0:v:0", "-frames:v", "1", "-fps_mode", "passthrough",
    ]
    if filters:
        command += ["-vf", ",".join(filters)]
    command += _encode_options(info, selected_format, preview)
    if not preview and selected_format not in {"jpg", "jpeg"}:
        for key, option in (("color_primaries", "-color_primaries"),
                            ("color_transfer", "-color_trc"),
                            ("color_space", "-colorspace"),
                            ("color_range", "-color_range")):
            value = info.get(key)
            if value and value != "unknown":
                command += [option, str(value)]
    command += ["-y", str(temporary)]
    try:
        _run(command, cancellation, register_process, clear_process)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not create an image")
        os.replace(temporary, output)
        return output
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def extract_frame_at_time(
    source: Path,
    timestamp: float,
    output: Path,
    preview: bool = False,
    max_dimension: int = MAX_PREVIEW_DIMENSION,
    output_format: str | None = None,
    cancellation=None,
    register_process=None,
    clear_process=None,
) -> Path:
    """Extract the frame at/after a time position without requiring a full frame index."""
    timestamp = max(0.0, float(timestamp))
    info = probe_video(source)
    duration = float(info.get("duration") or 0.0)
    if duration and timestamp > duration + 0.25:
        raise ValueError("The requested timestamp is outside the video duration")
    ffmpeg = which_or_raise("ffmpeg")
    selected_format = _validate_format(output, preview, output_format)
    temporary = _atomic_target(output)
    temporary.unlink(missing_ok=True)
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", str(FFMPEG_THREADS),
        "-ss", f"{timestamp:.6f}", "-i", str(source), "-map", "0:v:0", "-frames:v", "1",
        "-fps_mode", "passthrough",
    ]
    if preview:
        command += ["-vf", f"scale='min({max_dimension},iw)':-2:flags=fast_bilinear"]
    command += _encode_options(info, selected_format, preview)
    if not preview and selected_format not in {"jpg", "jpeg"}:
        for key, option in (("color_primaries", "-color_primaries"),
                            ("color_transfer", "-color_trc"),
                            ("color_space", "-colorspace"),
                            ("color_range", "-color_range")):
            value = info.get(key)
            if value and value != "unknown":
                command += [option, str(value)]
    command += ["-y", str(temporary)]
    try:
        _run(command, cancellation, register_process, clear_process)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("Could not extract a frame at the requested timestamp")
        os.replace(temporary, output)
        return output
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def extract_frames_batch(
    source: Path,
    frame_numbers: list[int],
    outputs: list[Path],
    output_format: str = "png",
    cancellation=None,
    register_process=None,
    clear_process=None,
    progress=None,
) -> list[Path]:
    """Extract many indexed frames with one FFmpeg process per nearby group."""
    if len(frame_numbers) != len(outputs):
        raise ValueError("The number of frames does not match the number of output paths")
    if not frame_numbers:
        return []
    if output_format not in {"png", "tiff"}:
        raise ValueError("Batch saving supports PNG and TIFF")
    if any(int(number) < 1 for number in frame_numbers):
        raise ValueError("Frame numbers must start at 1")

    ffmpeg = which_or_raise("ffmpeg")
    info = probe_video(source)
    indexed = sorted(zip((int(n) for n in frame_numbers), outputs), key=lambda pair: pair[0])
    if len({number for number, _ in indexed}) != len(indexed):
        raise ValueError("The frame list contains duplicates")
    for _, target in indexed:
        target.parent.mkdir(parents=True, exist_ok=True)

    with open_index(source) as index:
        if indexed[-1][0] > index.count:
            raise IndexError("Frame number is outside the video")
        groups: list[list[tuple[int, Path]]] = []
        for pair in indexed:
            if not groups or pair[0] - groups[-1][-1][0] > 24:
                groups.append([pair])
            else:
                groups[-1].append(pair)

        completed = 0
        for group_no, group in enumerate(groups, start=1):
            if cancellation and cancellation():
                raise InterruptedError("Batch save cancelled")
            first_zero = group[0][0] - 1
            anchor_index, anchor_ts = index.seek_anchor(first_zero)
            offsets = [number - 1 - anchor_index for number, _ in group]
            select_expr = "+".join(f"eq(n\\,{offset})" for offset in offsets)
            selected_format = output_format
            with tempfile.TemporaryDirectory(prefix="vp_batch_", dir=str(group[0][1].parent)) as temp_dir:
                temp_root = Path(temp_dir)
                extension = "png" if selected_format == "png" else "tiff"
                pattern = temp_root / f"frame_%06d.{extension}"
                command = [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", str(FFMPEG_THREADS),
                    "-ss", f"{anchor_ts:.9f}", "-i", str(source), "-map", "0:v:0", "-vf", f"select={select_expr}",
                    "-fps_mode", "passthrough", "-start_number", "1",
                ]
                if selected_format == "png":
                    command += ["-c:v", "png", "-compression_level", "2", "-pred", "mixed", "-pix_fmt", _pixel_format(info)]
                else:
                    tiff_fmt = "rgb48le" if _pixel_format(info) == "rgb48be" else "rgb24"
                    command += ["-c:v", "tiff", "-compression_algo", "raw", "-pix_fmt", tiff_fmt]
                command += ["-y", str(pattern)]
                _run(command, cancellation, register_process, clear_process)
                generated = sorted(temp_root.glob(f"frame_*.{extension}"))
                if len(generated) != len(group):
                    # Decoder seek behaviour can vary by container; use exact indexed single-frame fallback.
                    for number, target in group:
                        if cancellation and cancellation():
                            raise InterruptedError("Batch save cancelled")
                        extract_frame(source, number, target, output_format=output_format,
                                      cancellation=cancellation, register_process=register_process,
                                      clear_process=clear_process)
                        completed += 1
                        if progress:
                            progress(completed, len(indexed))
                    continue
                for (_, target), temporary in zip(group, generated):
                    os.replace(temporary, target)
                    completed += 1
                    if progress:
                        progress(completed, len(indexed))
    return outputs


def preview_path(source: Path, frame_number: int) -> Path:
    key = file_signature(source)
    folder = FRAME_CACHE_DIR / key
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"frame_{frame_number:09d}.jpg"


def preview_time_path(source: Path, timestamp: float) -> Path:
    key = file_signature(source)
    folder = FRAME_CACHE_DIR / key
    folder.mkdir(parents=True, exist_ok=True)
    milliseconds = max(0, int(round(float(timestamp) * 1000)))
    return folder / f"time_{milliseconds:012d}.jpg"
