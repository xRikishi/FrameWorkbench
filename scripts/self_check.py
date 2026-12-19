from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.common import which_or_raise
from config import DATA_DIR, CACHE_DIR, LOG_DIR, OUTPUT_DIR

checks = {
    "Python": sys.version.split()[0],
    "Platform": sys.platform,
    "Flask": "installed" if importlib.util.find_spec("flask") else "MISSING",
    "Pillow": "installed" if importlib.util.find_spec("PIL") else "MISSING",
}
for binary in ("ffmpeg", "ffprobe"):
    try:
        checks[binary.title()] = which_or_raise(binary)
    except RuntimeError:
        checks[binary.title()] = "MISSING"
for name, path in (("Data", DATA_DIR), ("Cache", CACHE_DIR), ("Logs", LOG_DIR), ("Output", OUTPUT_DIR)):
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".frameworkbench_check"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        checks[name] = f"writable: {path}"
    except OSError as exc:
        checks[name] = f"NOT WRITABLE: {exc}"

for name, value in checks.items():
    print(f"{name:10} {value}")

required = ("Flask", "Pillow", "Ffmpeg", "Ffprobe")
missing = [name for name in required if checks.get(name) in {"MISSING", "NOT INSTALLED"}]
if sys.version_info < (3, 10):
    missing.append("Python 3.10+")
if missing:
    raise SystemExit("\nChecks failed: " + ", ".join(missing))
if any(str(value).startswith("NOT WRITABLE") for value in checks.values()):
    raise SystemExit("\nOne or more folders are not writable.")
print("\nEnvironment check passed.")
