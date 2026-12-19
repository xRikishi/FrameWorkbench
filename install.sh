#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

if ! command -v pkg >/dev/null 2>&1; then
  echo "This installer is intended for Termux on Android."
  echo "On other Linux distributions, install FFmpeg, Pillow, and Flask manually; see README.md."
  exit 1
fi

pkg update
pkg install -y python ffmpeg python-pillow
python -m pip install -r requirements.txt

# Android will show the storage permission prompt if it has not been granted yet.
termux-setup-storage || true

mkdir -p data cache logs
printf '\nInstallation complete. Run: bash start.sh\n'
printf 'Then open this address in your browser: http://127.0.0.1:5000\n'
