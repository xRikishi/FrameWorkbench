from __future__ import annotations

import os
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def environment_value(name: str, default: str | None = None) -> str | None:
    """Read a FrameWorkbench setting, falling back to its legacy VideoPlayer name."""
    return os.environ.get(f"FRAMEWORKBENCH_{name}") or os.environ.get(f"VIDEOPLAYER_{name}") or default


def _legacy_user_data_home() -> Path | None:
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        return (Path(root).expanduser() / "VideoPlayer") if root else (Path.home() / "AppData" / "Local" / "VideoPlayer")
    if "com.termux" in str(Path.home()).lower() or Path("/data/data/com.termux").exists():
        return None
    root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return root / "VideoPlayer"


def _user_data_home() -> Path:
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        return Path(root).expanduser() / "FrameWorkbench" if root else Path.home() / "AppData" / "Local" / "FrameWorkbench"
    if "com.termux" in str(Path.home()).lower() or Path("/data/data/com.termux").exists():
        return BASE_DIR
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "FrameWorkbench"


def _migrate_legacy_home(target: Path) -> Path:
    """Move the old default data directory when the new one does not exist."""
    legacy = _legacy_user_data_home()
    if legacy and legacy != target and legacy.is_dir() and not target.exists():
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            legacy.rename(target)
        except OSError:
            # Keep using the new location; users can still recover the legacy folder manually.
            pass
    return target


def _env_path(name: str, fallback: Path) -> Path:
    value = environment_value(name)
    return Path(value).expanduser() if value else fallback


_APP_HOME = _migrate_legacy_home(_user_data_home())
DATA_DIR = _env_path("DATA", _APP_HOME / "data")
CACHE_DIR = _env_path("CACHE", _APP_HOME / "cache")
LOG_DIR = _env_path("LOGS", _APP_HOME / "logs")
DB_PATH = DATA_DIR / "frame_workbench.sqlite3"
_LEGACY_DB_PATH = DATA_DIR / "player.sqlite3"
if _LEGACY_DB_PATH.is_file() and not DB_PATH.exists():
    try:
        _LEGACY_DB_PATH.replace(DB_PATH)
        for suffix in ("-wal", "-shm"):
            old_sidecar = Path(f"{_LEGACY_DB_PATH}{suffix}")
            if old_sidecar.exists():
                old_sidecar.replace(Path(f"{DB_PATH}{suffix}"))
    except OSError:
        pass

INDEX_DIR = CACHE_DIR / "indexes"
FRAME_CACHE_DIR = CACHE_DIR / "frames"
ANALYSIS_DIR = CACHE_DIR / "analysis"
PROXY_DIR = CACHE_DIR / "proxies"


def _default_roots() -> list[Path]:
    if Path("/storage/emulated/0").is_dir():
        shared = Path("/storage/emulated/0")
        return [shared / "Movies", shared / "Download", shared / "DCIM"]
    home = Path.home()
    candidates = [home / "Videos", home / "Downloads", home / "Pictures", home / "Desktop"]
    if os.name == "nt":
        onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
        if onedrive:
            cloud = Path(onedrive)
            candidates.extend([cloud / "Videos", cloud / "Downloads", cloud / "Pictures"])
    return candidates


DEFAULT_ROOTS = _default_roots()

if os.name == "nt":
    _default_output = Path.home() / "Pictures" / "VideoFrames"
elif Path("/storage/emulated/0").is_dir():
    _default_output = Path("/storage/emulated/0/Pictures/VideoFrames")
else:
    _default_output = Path.home() / "Pictures" / "VideoFrames"
OUTPUT_DIR = _env_path("OUTPUT", _default_output)

VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mkv", ".mov", ".avi", ".webm", ".m2ts", ".mts",
    ".mpg", ".mpeg", ".3gp", ".3g2", ".ts", ".ogv", ".wmv", ".flv",
}
ANIMATION_EXTENSIONS = {".gif", ".apng", ".webp", ".png"}
SUPPORTED_EXTENSIONS = VIDEO_EXTENSIONS | ANIMATION_EXTENSIONS

MAX_RECENT = 500
DEFAULT_ANALYSIS_THREADS = max(1, min(4, (os.cpu_count() or 4) // 2))
MAX_ANALYSIS_DIMENSION = 384
MAX_PREVIEW_DIMENSION = 1280
FRAME_RAM_CACHE_MB = max(16, min(96, int(environment_value("FRAME_CACHE_MB", "48"))))
FRAME_ENGINE_WORKERS = max(2, min(3, (os.cpu_count() or 4) // 3 or 2))
BACKGROUND_TASK_WORKERS = 2
FFMPEG_THREADS = max(1, min(4, (os.cpu_count() or 4) // max(2, FRAME_ENGINE_WORKERS + 1)))

for directory in (DATA_DIR, CACHE_DIR, LOG_DIR, INDEX_DIR, FRAME_CACHE_DIR, ANALYSIS_DIR, PROXY_DIR):
    directory.mkdir(parents=True, exist_ok=True)
