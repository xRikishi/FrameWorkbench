from __future__ import annotations

import os
import subprocess
import threading
import uuid
from pathlib import Path

from config import FFMPEG_THREADS, PROXY_DIR
from modules.common import file_signature, which_or_raise

_PROXY_LOCKS_GUARD = threading.Lock()
_PROXY_LOCKS: dict[str, threading.Lock] = {}


def get_animation_proxy(source: Path) -> Path:
    """Create a temporary browser-compatible MP4 preview; frame extraction still uses the original."""
    key = file_signature(source)
    with _PROXY_LOCKS_GUARD:
        lock = _PROXY_LOCKS.setdefault(key, threading.Lock())
    with lock:
        output = PROXY_DIR / f"{key}.mp4"
        if output.is_file() and output.stat().st_size > 0:
            return output
        return _build_animation_proxy(source, key, output)


def _build_animation_proxy(source: Path, key: str, output: Path) -> Path:
    ffmpeg = which_or_raise("ffmpeg")
    temporary = PROXY_DIR / f".{key}.{uuid.uuid4().hex[:8]}.tmp.mp4"
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", str(FFMPEG_THREADS), "-i", str(source),
        "-map", "0:v:0", "-an", "-fps_mode", "passthrough",
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2:flags=fast_bilinear",
        "-c:v", "libx264", "-threads", str(FFMPEG_THREADS), "-preset", "ultrafast", "-crf", "12",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temporary),
    ]
    result = subprocess.run(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )
    if result.returncode != 0 or not temporary.exists() or temporary.stat().st_size == 0:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(result.stderr.strip()[-1000:] or "Could not prepare the animation for browser playback")
    os.replace(temporary, output)
    return output
