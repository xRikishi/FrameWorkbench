# Changelog

## 1.2.7 — FrameWorkbench GitHub release

- Renamed the application from VideoPlayer to **FrameWorkbench** across the interface, scripts, configuration, and documentation.
- Replaced all user-facing Russian text with English and standardized internal progress/status messages.
- Added a custom favicon and matching application mark.
- Fixed playback speed not being retained when a new video source is loaded. The selected rate is now reapplied after `loadedmetadata` and `canplay`.
- Made playback speed a player-wide preference when switching files; legacy per-file speed values are ignored so a previously saved session cannot unexpectedly override the current selection.
- Added a dedicated Custom state to the speed preset selector.
- Migrated previous VideoPlayer data directories, database filenames, and localized history statuses without intentionally deleting user data.
- Kept compatibility aliases for the old `VIDEOPLAYER_*` environment variables.
- Added regression tests for playback-speed switching and legacy status migration.

## 1.2.6 — Non-blocking high-speed playback

- Removed pre-buffer waiting when starting playback or changing speed.
- Playback-rate changes apply immediately without forcing pause/play or resetting the media pipeline.
- Pausing, seeking, and frame stepping no longer trigger another buffer warm-up.
- Added private caching for versioned media URLs while preserving HTTP Range and ETag support.
- Made the loading indicator non-blocking so it does not intercept player controls.

## 1.2.5 — Reliable shortcuts and frame saving

- Keyboard shortcuts use physical key codes and work independently of keyboard layout.
- Moved global shortcut handling to the capture phase so the timeline, video element, and controls cannot swallow navigation keys.
- Prevented repeated save tasks when the save key is held down.
- Frame saving waits for pending frame navigation and media seeking to finish.
- Timeline scrubbing is respected when saving the current frame.

## 1.2.4 — History, sessions, and resumable indexing

- Added separate automatic viewing and user-defined processing statuses.
- Added persistent per-file session settings and analysis-range restoration.
- Added resumable VFR frame indexing with checkpoint recovery.
- Added progress indicators and analysis-range highlights.
- Added database migrations that preserve existing history.

## 1.2.3 — Recent history and playback progress

- Expanded recent history to 500 files.
- Added automatic playback-position saving and session restoration.
- Added file status and progress indicators to the file browser.
- Added a Windows double-click installer wrapper.

## 1.2.2 — Frame-range shortcuts and PNG defaults

- Changed range creation to `Shift` + `R`, with boundaries set using `Shift` + arrow keys.
- Improved keyboard event capture while preserving normal text-input behavior.
- Made PNG the default frame export format.

## 1.2.1 — Windows-compatible installation

- Added a Windows PowerShell installer that finds Python 3.10+ and creates an isolated virtual environment.
- Added keyboard navigation, asynchronous frame saving, background indexing, and frame analysis.
- Improved synchronization between frame previews, frame stepping, and playback startup.
