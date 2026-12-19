# FrameWorkbench

**A local-first video player, frame inspection workspace, and keyframe extraction tool.**

FrameWorkbench is designed for reviewing video frame by frame, navigating long clips precisely, saving full-resolution stills, and finding useful keyframes without opening a heavyweight video editor. Media stays on your device: the application runs a small local web interface and binds only to `127.0.0.1`.

## Features

- **Local media browser** with configurable folders and a history of up to 500 recently opened files.
- **Playback controls** with speeds from `0.05×` to `16×`, custom speed input, volume control, and quick seeking.
- **Frame stepping** by 1, 5, 10, 20, 30, or 60 frames.
- **Frame export** to lossless PNG (default) or uncompressed TIFF.
- **Animated media support** for GIF, APNG, and animated WebP through a browser-compatible temporary proxy; extracted frames are taken from the original file.
- **Background frame indexing** with resumable checkpoints for variable-frame-rate (VFR) media.
- **Keyframe analysis** with Fast, Balanced, and Full modes, three selection goals, sensitivity controls, and custom time ranges.
- **Batch saving** of selected analysis results.
- **Playback progress and session restoration**, including the last position and analysis settings.
- **Keyboard shortcuts** for seeking, frame stepping, saving frames, and defining analysis ranges.

## Requirements

- Windows 10/11, or Android with Termux.
- Python 3.10 or newer.
- FFmpeg and FFprobe available on `PATH`.
- Python dependencies from `requirements.txt` (Flask and Pillow).
- A modern browser with HTML5 video support.

The project does not bundle FFmpeg. Install it separately and ensure both `ffmpeg` and `ffprobe` can be found from a new terminal session. On Windows, the installer also checks `tools\ffmpeg\bin` if you place a portable FFmpeg distribution there.

## Windows installation

1. Install Python 3.10 or newer. During setup, enable **Add Python to PATH**.
2. Install FFmpeg and make sure `ffmpeg.exe` and `ffprobe.exe` are available on `PATH`.
3. Download or clone this repository and extract it to a normal user-writable folder.
4. Double-click `install.bat`, or run `./install.ps1` from PowerShell.
5. After installation, launch the application with `start.bat`.
6. Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser.

The installer creates a project-local `.venv` and installs the Python dependencies. It does not modify the system Python installation.

### Windows command-line setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start.bat
```

Run the environment check at any time:

```powershell
.\.venv\Scripts\python.exe scripts\self_check.py
```

## Android / Termux installation

```bash
pkg update
pkg install -y python ffmpeg python-pillow
python -m pip install -r requirements.txt
termux-setup-storage
bash start.sh
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in the Android browser. Grant Termux storage access when prompted. On first launch, the file browser may need permission to access shared storage.

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `←` / `→` | Seek backward / forward by 5 seconds |
| `Ctrl` + `←` / `→` | Seek backward / forward by 30 seconds |
| `↓` / `↑` | Previous / next frame |
| `Ctrl` + `↓` / `↑` | Step backward / forward by 30 frames |
| `R` or `S` | Save the current frame |
| `Shift` + `R` | Add a new analysis range |
| `Shift` + `←` / `→` | Set the start / end of the most recently added range |
| `Space` | Play / pause |

The `R` and `S` shortcuts are detected by physical key code, so they work regardless of the active keyboard layout. Text inputs retain their normal typing behavior.

## Playback speed behavior

The selected playback speed is a player-wide preference and is retained when you open another file during the same application session. The application applies it both when a media source is assigned and again after the browser reports `loadedmetadata` and `canplay`. This compensates for browsers that reset `playbackRate` while initializing a new media resource. Changing the speed does not pause or restart playback.

## Data locations

By default, application data is stored outside the repository:

- **Windows:** `%LOCALAPPDATA%\FrameWorkbench`
- **Linux:** `~/.local/share/FrameWorkbench` (or `$XDG_DATA_HOME/FrameWorkbench`)
- **Termux:** the project directory

The data folder contains the SQLite history database, session state, and other application data. Indexes, previews, temporary animation proxies, analysis results, and logs are stored separately from your source videos. Exported images are written to `Pictures\VideoFrames` by default (or the equivalent Pictures directory on Android/Linux).

### Upgrading from VideoPlayer

When the new default data directory does not already exist, FrameWorkbench attempts to rename the previous `VideoPlayer` data directory to `FrameWorkbench`. It also migrates the old `player.sqlite3` database filename to `frame_workbench.sqlite3` and translates stored status labels. Existing video files and exported images are not moved or modified.

The previous `VIDEOPLAYER_*` environment variables are still accepted as compatibility aliases. Prefer the new `FRAMEWORKBENCH_*` names for new installations.

## Configuration

All overrides are optional:

| Environment variable | Purpose |
|---|---|
| `FRAMEWORKBENCH_PORT` | Local web server port (default `5000`) |
| `FRAMEWORKBENCH_DATA` | Application data directory |
| `FRAMEWORKBENCH_CACHE` | Cache and index directory |
| `FRAMEWORKBENCH_LOGS` | Log directory |
| `FRAMEWORKBENCH_OUTPUT` | Export directory |
| `FRAMEWORKBENCH_FFMPEG` | Explicit path to the FFmpeg executable |
| `FRAMEWORKBENCH_FFPROBE` | Explicit path to the FFprobe executable |
| `FRAMEWORKBENCH_FRAME_CACHE_MB` | RAM cache budget in MB (clamped to 16–96 MB) |

For example, in PowerShell:

```powershell
$env:FRAMEWORKBENCH_PORT = "5001"
$env:FRAMEWORKBENCH_OUTPUT = "D:\VideoFrames"
.\start.bat
```

## Tests

Run the test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```

The tests cover history persistence and migration, frame-index checkpoint resumption, frame-engine behavior, keyboard shortcuts, task-manager shutdown, media caching, and playback-speed persistence across file switches.

## Security and privacy

- The Flask server explicitly binds to `127.0.0.1` and rejects requests whose client address or `Host` header is not local.
- Do **not** change the bind address to `0.0.0.0` or expose this development server to a LAN or the public internet. The application does not implement user authentication or remote-access controls.
- Media is read from local folders and is not uploaded to a remote service by FrameWorkbench.
- The cache can be deleted while the application is stopped. This removes generated indexes, previews, proxies, and analysis data, but not source videos or exported still images.

## Troubleshooting

**FFmpeg or FFprobe is not found.** Install FFmpeg, add its `bin` directory to `PATH`, and open a new terminal. Alternatively, set `FRAMEWORKBENCH_FFMPEG` and `FRAMEWORKBENCH_FFPROBE` to executable paths.

**A VFR index takes a long time to build.** Playback, seeking, timestamp-based frame extraction, and Fast/Balanced analysis remain available while the exact index is being built. Full analysis and exact global frame numbering require the index. Interrupted indexing can resume from its latest valid checkpoint.

**The application starts on a different port.** Set `FRAMEWORKBENCH_PORT`, for example `$env:FRAMEWORKBENCH_PORT = "5001"` in PowerShell.

**A previous installation's data is not visible.** Check whether `%LOCALAPPDATA%\VideoPlayer` still exists. If so, close FrameWorkbench and move its contents to `%LOCALAPPDATA%\FrameWorkbench`, or set `FRAMEWORKBENCH_DATA` to the old data directory.

## Project structure

```text
FrameWorkbench/
├── app.py                  # Flask application and local API
├── config.py               # Paths, environment settings, and migration
├── modules/                # Database, indexing, extraction, analysis, tasks
├── scripts/                # Installation checks
├── static/                 # Front-end JavaScript, CSS, and favicon assets
├── templates/              # Main HTML interface
├── tests/                  # Regression and unit tests
├── install.bat / install.ps1
├── install.sh              # Termux installer
├── start.bat / start.ps1
└── start.sh                # Termux launcher
```

## License

No license file is included in this repository yet. Add the license you intend to publish under before inviting reuse or redistribution.
