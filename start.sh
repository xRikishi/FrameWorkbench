#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "FFmpeg/FFprobe not found. Run: pkg install ffmpeg"
  exit 1
fi
if ! python -c 'import flask, PIL' >/dev/null 2>&1; then
  echo "Flask or Pillow is missing. Run: bash install.sh"
  exit 1
fi

printf 'Starting FrameWorkbench…\n'
printf 'Open: http://127.0.0.1:5000\n'
printf 'Press Ctrl+C in Termux to stop the server.\n\n'
python app.py
