from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from config import DEFAULT_ROOTS, OUTPUT_DIR, VIDEO_EXTENSIONS, ANIMATION_EXTENSIONS, environment_value

_OUTPUT_RESERVATION_LOCK = threading.Lock()


def reserve_output_path(stem: str, suffix: str, output_dir: Path | None = None) -> Path:
    """Atomically reserve a unique user-facing output filename."""
    folder = output_dir or OUTPUT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    safe_stem = "".join(ch if ch.isalnum() or ch in "-_ .()" else "_" for ch in stem).strip(" .")[:90] or "video"
    with _OUTPUT_RESERVATION_LOCK:
        candidate = folder / f"{safe_stem}.{suffix}"
        counter = 2
        while True:
            try:
                descriptor = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
                os.close(descriptor)
                return candidate
            except FileExistsError:
                candidate = folder / f"{safe_stem}_{counter}.{suffix}"
                counter += 1


def which_or_raise(binary: str) -> str:
    override = environment_value(binary.upper())
    found = str(Path(override).expanduser()) if override and Path(override).expanduser().is_file() else None
    if not found and override:
        found = shutil.which(override)
    if not found:
        found = shutil.which(binary)
    if not found and os.name == "nt":
        found = shutil.which(f"{binary}.exe")
    if not found:
        if os.name == "nt":
            detail = "Add the FFmpeg\\bin folder to PATH or set FRAMEWORKBENCH_FFMPEG / FRAMEWORKBENCH_FFPROBE."
        elif Path("/data/data/com.termux").exists():
            detail = "Install FFmpeg in Termux: pkg install ffmpeg"
        else:
            detail = "Install FFmpeg and add ffmpeg/ffprobe to PATH."
        raise RuntimeError(f"Command not found: {binary}. {detail}")
    return found


def run_json(command: list[str], timeout: int = 60) -> Any:
    proc = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )
    if proc.returncode != 0:
        message = proc.stderr.strip()[-1200:] or f"Exit code: {proc.returncode}"
        raise RuntimeError(message)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("FFprobe returned invalid JSON") from exc


def file_signature(path: Path) -> str:
    stat = path.stat()
    payload = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8", "surrogatepass")
    return hashlib.sha256(payload).hexdigest()[:32]


def is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def get_default_roots() -> list[Path]:
    roots: list[Path] = []
    for root in DEFAULT_ROOTS:
        try:
            resolved = root.resolve(strict=True)
            if resolved.is_dir() and resolved not in roots:
                roots.append(resolved)
        except (FileNotFoundError, PermissionError, OSError):
            continue
    return roots


def media_kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in ANIMATION_EXTENSIONS:
        return "animation"
    return "video" if suffix in VIDEO_EXTENSIONS else "unknown"


def ensure_output_dir() -> Path:
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        test = OUTPUT_DIR / ".frameworkbench_write_test"
        test.write_text("ok", encoding="utf-8")
        test.unlink(missing_ok=True)
        return OUTPUT_DIR
    except OSError:
        fallback = Path.home() / "VideoFrames"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def safe_display_name(path: Path) -> str:
    return path.name[:180]
