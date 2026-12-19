from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import threading
from pathlib import Path
from typing import Callable

from config import INDEX_DIR
from modules.common import file_signature, which_or_raise
from modules.video_info import probe_video

_RECORD = struct.Struct(">dB")  # timestamp seconds, keyframe flag
_INDEX_LOCKS_GUARD = threading.Lock()
_INDEX_LOCKS: dict[str, threading.Lock] = {}


class FrameIndex:
    def __init__(self, data_path: Path, meta_path: Path):
        self.data_path = data_path
        self.meta_path = meta_path
        self.meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.count = int(self.meta["count"])
        self.synthetic = bool(self.meta.get("synthetic"))
        self._handle = data_path.open("rb")

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            pass

    def __enter__(self) -> "FrameIndex":
        return self

    def __exit__(self, *_args) -> None:
        self.close()

    def record(self, zero_based: int) -> tuple[float, bool]:
        if zero_based < 0 or zero_based >= self.count:
            raise IndexError("Frame number is out of range")
        if self.synthetic:
            timestamp = float(self.meta["first_timestamp"]) + zero_based / float(self.meta["fps"])
            return timestamp, False
        self._handle.seek(zero_based * _RECORD.size)
        raw = self._handle.read(_RECORD.size)
        if len(raw) != _RECORD.size:
            raise RuntimeError("Frame index is corrupted")
        timestamp, keyframe = _RECORD.unpack(raw)
        return timestamp, bool(keyframe)

    def iter_records(self, start: int = 0):
        if start < 0 or start > self.count:
            raise IndexError("Invalid initial index position")
        if self.synthetic:
            first = float(self.meta["first_timestamp"])
            fps = float(self.meta["fps"])
            for index in range(start, self.count):
                yield first + index / fps, False
            return
        self._handle.seek(start * _RECORD.size)
        for _ in range(start, self.count):
            raw = self._handle.read(_RECORD.size)
            if len(raw) != _RECORD.size:
                break
            yield _RECORD.unpack(raw)

    def nearest(self, timestamp: float) -> int:
        if self.synthetic:
            value = round((timestamp - float(self.meta["first_timestamp"])) * float(self.meta["fps"]))
            return max(0, min(self.count - 1, value))
        low, high = 0, self.count - 1
        while low < high:
            mid = (low + high) // 2
            value, _ = self.record(mid)
            if value < timestamp:
                low = mid + 1
            else:
                high = mid
        if low > 0:
            a = self.record(low - 1)[0]
            b = self.record(low)[0]
            if abs(a - timestamp) <= abs(b - timestamp):
                return low - 1
        return low

    def seek_anchor(self, zero_based: int) -> tuple[int, float]:
        target_ts, _ = self.record(zero_based)
        if self.synthetic:
            return zero_based, target_ts
        for index in range(zero_based, -1, -1):
            ts, keyframe = self.record(index)
            if keyframe:
                return index, ts
        return 0, self.record(0)[0]


def index_paths(path: Path) -> tuple[Path, Path]:
    key = file_signature(path)
    return INDEX_DIR / f"{key}.frames", INDEX_DIR / f"{key}.json"


def index_is_ready(path: Path) -> bool:
    data_path, meta_path = index_paths(path)
    if not data_path.is_file() or not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        expected_size = 0 if meta.get("synthetic") else int(meta["count"]) * _RECORD.size
        return meta.get("signature") == file_signature(path) and data_path.stat().st_size == expected_size
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return False


def _index_temp_paths(data_path: Path) -> tuple[Path, Path]:
    return data_path.with_suffix(".frames.tmp"), data_path.with_suffix(".progress.json")


def _load_checkpoint(path: Path, data_path: Path) -> dict | None:
    temporary, checkpoint_path = _index_temp_paths(data_path)
    if not temporary.is_file() or not checkpoint_path.is_file():
        return None
    try:
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("signature") != file_signature(path):
            return None
        count = int(checkpoint.get("count", 0))
        if count <= 0 or temporary.stat().st_size < count * _RECORD.size:
            return None
        keyframe_index = int(checkpoint.get("last_keyframe_index", 0))
        if keyframe_index < 0 or keyframe_index >= count:
            return None
        checkpoint["count"] = count
        checkpoint["last_keyframe_index"] = keyframe_index
        checkpoint["last_timestamp"] = float(checkpoint.get("last_timestamp", 0.0))
        checkpoint["last_keyframe_timestamp"] = float(checkpoint.get("last_keyframe_timestamp", 0.0))
        # Only trust bytes covered by the most recent durable checkpoint.
        with temporary.open("r+b") as handle:
            handle.truncate(count * _RECORD.size)
        return checkpoint
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def index_resume_available(path: Path) -> bool:
    """Whether a durable partial frame index can be resumed for this exact file."""
    try:
        data_path, _ = index_paths(path)
        return _load_checkpoint(path, data_path) is not None
    except (OSError, ValueError, RuntimeError):
        return False


def _write_checkpoint(
    output,
    checkpoint_path: Path,
    signature: str,
    count: int,
    last_timestamp: float,
    last_keyframe_index: int,
    last_keyframe_timestamp: float,
) -> None:
    output.flush()
    os.fsync(output.fileno())
    payload = {
        "signature": signature,
        "count": count,
        "last_timestamp": last_timestamp,
        "last_keyframe_index": last_keyframe_index,
        "last_keyframe_timestamp": last_keyframe_timestamp,
        "record_size": _RECORD.size,
    }
    temporary_meta = checkpoint_path.with_suffix(".json.tmp")
    temporary_meta.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary_meta, checkpoint_path)


def _parse_frame_record(line: str, previous_timestamp: float) -> tuple[bytes | None, float, bool]:
    timestamp_match = re.search(r"best_effort_timestamp_time=([^|,]+)", line)
    if not timestamp_match:
        return None, previous_timestamp, False
    try:
        timestamp = max(0.0, float(timestamp_match.group(1)))
    except ValueError:
        timestamp = previous_timestamp
    key_match = re.search(r"(?:^|\|)key_frame=(\d+)", line)
    keyframe = bool(int(key_match.group(1))) if key_match else False
    if timestamp < previous_timestamp:
        timestamp = previous_timestamp
    return _RECORD.pack(timestamp, 1 if keyframe else 0), timestamp, keyframe


def _ffprobe_process(path: Path, ffprobe: str, start_timestamp: float | None = None) -> subprocess.Popen:
    command = [
        ffprobe, "-v", "error", "-select_streams", "v:0",
        "-show_frames", "-show_entries", "frame=best_effort_timestamp_time,key_frame",
        "-of", "compact=p=0:nk=0",
    ]
    if start_timestamp is not None:
        command.extend(["-read_intervals", f"{max(0.0, start_timestamp):.6f}%"])
    command.append(str(path))
    return subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )


def _consume_full_index(
    path: Path,
    ffprobe: str,
    temporary: Path,
    checkpoint_path: Path,
    signature: str,
    progress: Callable[[int, str], None] | None,
    cancelled: Callable[[], bool] | None,
    register_process: Callable[[subprocess.Popen], None] | None,
    clear_process: Callable[[subprocess.Popen], None] | None,
) -> tuple[int, float, int, float]:
    count = 0
    last_ts = 0.0
    last_keyframe_index = 0
    last_keyframe_ts = 0.0
    checkpoint_interval = 2000
    process = _ffprobe_process(path, ffprobe)
    if register_process:
        register_process(process)
    try:
        with temporary.open("wb") as output:
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    if cancelled and cancelled():
                        raise InterruptedError("Indexing paused; checkpoint saved")
                    packed, timestamp, keyframe = _parse_frame_record(line, last_ts)
                    if packed is None:
                        continue
                    output.write(packed)
                    count += 1
                    last_ts = timestamp
                    if keyframe:
                        last_keyframe_index = count - 1
                        last_keyframe_ts = timestamp
                    if count % checkpoint_interval == 0:
                        _write_checkpoint(output, checkpoint_path, signature, count, last_ts,
                                          last_keyframe_index, last_keyframe_ts)
                        if progress:
                            progress(count, f"Indexed frames: {count:,}".replace(",", " "))
                return_code = process.wait()
                if cancelled and cancelled():
                    raise InterruptedError("Indexing paused; checkpoint saved")
                if return_code != 0:
                    stderr = process.stderr.read() if process.stderr else ""
                    raise RuntimeError(stderr.strip()[-1200:] or "FFprobe failed")
            except BaseException:
                if count:
                    _write_checkpoint(output, checkpoint_path, signature, count, last_ts,
                                      last_keyframe_index, last_keyframe_ts)
                raise
            if count:
                _write_checkpoint(output, checkpoint_path, signature, count, last_ts,
                                  last_keyframe_index, last_keyframe_ts)
    finally:
        if clear_process:
            clear_process(process)
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()
    return count, last_ts, last_keyframe_index, last_keyframe_ts


def _consume_resumed_index(
    path: Path,
    ffprobe: str,
    temporary: Path,
    checkpoint_path: Path,
    signature: str,
    checkpoint: dict,
    progress: Callable[[int, str], None] | None,
    cancelled: Callable[[], bool] | None,
    register_process: Callable[[subprocess.Popen], None] | None,
    clear_process: Callable[[subprocess.Popen], None] | None,
) -> tuple[int, float, int, float] | None:
    """Resume from the last known keyframe, verifying the saved suffix before appending."""
    start_count = int(checkpoint["count"])
    anchor_index = int(checkpoint["last_keyframe_index"])
    anchor_timestamp = float(checkpoint["last_keyframe_timestamp"])
    last_timestamp = float(checkpoint["last_timestamp"])
    previous_timestamp = 0.0
    if anchor_index > 0:
        with temporary.open("rb") as handle:
            handle.seek((anchor_index - 1) * _RECORD.size)
            raw = handle.read(_RECORD.size)
            if len(raw) != _RECORD.size:
                return None
            previous_timestamp = _RECORD.unpack(raw)[0]

    expected_count = start_count - anchor_index
    if expected_count <= 0 or expected_count > 250_000:
        return None

    process = _ffprobe_process(path, ffprobe, anchor_timestamp)
    if register_process:
        register_process(process)
    count = start_count
    scan_last_ts = previous_timestamp
    last_keyframe_index = int(checkpoint["last_keyframe_index"])
    last_keyframe_ts = anchor_timestamp
    checkpoint_interval = 2000
    matched = 0
    mismatch = False
    try:
        with temporary.open("rb") as expected, temporary.open("ab") as output:
            expected.seek(anchor_index * _RECORD.size)
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    if cancelled and cancelled():
                        raise InterruptedError("Resumed indexing paused; checkpoint saved")
                    packed, timestamp, keyframe = _parse_frame_record(line, scan_last_ts)
                    if packed is None:
                        continue
                    scan_last_ts = timestamp
                    if matched < expected_count:
                        saved_record = expected.read(_RECORD.size)
                        if packed != saved_record:
                            mismatch = True
                            break
                        matched += 1
                        continue
                    output.write(packed)
                    count += 1
                    last_timestamp = timestamp
                    if keyframe:
                        last_keyframe_index = count - 1
                        last_keyframe_ts = timestamp
                    if count % checkpoint_interval == 0:
                        _write_checkpoint(output, checkpoint_path, signature, count, last_timestamp,
                                          last_keyframe_index, last_keyframe_ts)
                        if progress:
                            progress(count, f"Indexing resumed: {count:,}".replace(",", " "))
                if mismatch:
                    return None
                return_code = process.wait()
                if cancelled and cancelled():
                    raise InterruptedError("Resumed indexing paused; checkpoint saved")
                if return_code != 0:
                    stderr = process.stderr.read() if process.stderr else ""
                    raise RuntimeError(stderr.strip()[-1200:] or "FFprobe failed")
                if matched != expected_count:
                    return None
            except BaseException:
                if count > start_count:
                    _write_checkpoint(output, checkpoint_path, signature, count, last_timestamp,
                                      last_keyframe_index, last_keyframe_ts)
                raise
            if count > start_count:
                _write_checkpoint(output, checkpoint_path, signature, count, last_timestamp,
                                  last_keyframe_index, last_keyframe_ts)
    finally:
        if clear_process:
            clear_process(process)
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()

    return count, last_timestamp, last_keyframe_index, last_keyframe_ts


def build_index(
    path: Path,
    progress: Callable[[int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    register_process: Callable[[subprocess.Popen], None] | None = None,
    clear_process: Callable[[subprocess.Popen], None] | None = None,
    wait_if_playing: Callable[[], None] | None = None,
) -> dict:
    """Build a single index per source signature; interrupted VFR scans resume from disk."""
    signature = file_signature(path)
    with _INDEX_LOCKS_GUARD:
        lock = _INDEX_LOCKS.setdefault(signature, threading.Lock())
    while not lock.acquire(timeout=0.1):
        if cancelled and cancelled():
            raise InterruptedError("Indexing cancelled while waiting in the queue")
    try:
        if cancelled and cancelled():
            raise InterruptedError("Indexing cancelled")
        if index_is_ready(path):
            data_path, meta_path = index_paths(path)
            return json.loads(meta_path.read_text(encoding="utf-8"))
        return _build_index_impl(
            path, progress=progress, cancelled=cancelled,
            register_process=register_process, clear_process=clear_process,
            wait_if_playing=wait_if_playing,
        )
    finally:
        lock.release()


def _build_index_impl(
    path: Path,
    progress: Callable[[int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    register_process: Callable[[subprocess.Popen], None] | None = None,
    clear_process: Callable[[subprocess.Popen], None] | None = None,
    wait_if_playing: Callable[[], None] | None = None,
) -> dict:
    if index_is_ready(path):
        data_path, meta_path = index_paths(path)
        return json.loads(meta_path.read_text(encoding="utf-8"))

    ffprobe = which_or_raise("ffprobe")
    signature = file_signature(path)
    data_path, meta_path = index_paths(path)
    temporary, checkpoint_path = _index_temp_paths(data_path)
    info = probe_video(path)
    animated_container = path.suffix.lower() in {".gif", ".apng", ".webp", ".png"}
    if not animated_container and info.get("is_cfr") and info.get("fps") and info.get("nb_frames"):
        temporary.unlink(missing_ok=True)
        checkpoint_path.unlink(missing_ok=True)
        count = int(info["nb_frames"])
        first_timestamp = float(info.get("start_time") or 0.0)
        temporary.touch()
        os.replace(temporary, data_path)
        meta = {
            "signature": file_signature(path),
            "path": str(path),
            "count": count,
            "record_size": 0,
            "size_bytes": 0,
            "synthetic": True,
            "fps": float(info["fps"]),
            "first_timestamp": first_timestamp,
            "last_timestamp": first_timestamp + (count - 1) / float(info["fps"]),
        }
        temp_meta = meta_path.with_suffix(".json.tmp")
        temp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        os.replace(temp_meta, meta_path)
        if progress:
            progress(count, f"CFR index ready: {count:,} frames".replace(",", " "))
        return meta

    checkpoint = _load_checkpoint(path, data_path)
    result = None
    if checkpoint:
        if progress:
            progress(int(checkpoint["count"]),
                     f"Resuming from checkpoint: {int(checkpoint['count']):,} frames".replace(",", " "))
        result = _consume_resumed_index(
            path, ffprobe, temporary, checkpoint_path, signature, checkpoint,
            progress, cancelled, register_process, clear_process,
        )

    if result is None:
        # If the seek anchor could not be matched exactly, restart safely from frame 0.
        temporary.unlink(missing_ok=True)
        checkpoint_path.unlink(missing_ok=True)
        result = _consume_full_index(
            path, ffprobe, temporary, checkpoint_path, signature,
            progress, cancelled, register_process, clear_process,
        )

    count, last_ts, last_keyframe_index, last_keyframe_ts = result
    if count == 0:
        temporary.unlink(missing_ok=True)
        checkpoint_path.unlink(missing_ok=True)
        raise RuntimeError("FFprobe returned no video frames")

    os.replace(temporary, data_path)
    checkpoint_path.unlink(missing_ok=True)
    meta = {
        "signature": signature,
        "path": str(path),
        "count": count,
        "record_size": _RECORD.size,
        "size_bytes": data_path.stat().st_size,
    }
    with data_path.open("rb") as handle:
        first = _RECORD.unpack(handle.read(_RECORD.size))[0]
        handle.seek((count - 1) * _RECORD.size)
        last = _RECORD.unpack(handle.read(_RECORD.size))[0]
    meta["first_timestamp"] = first
    meta["last_timestamp"] = last
    temp_meta = meta_path.with_suffix(".json.tmp")
    temp_meta.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    os.replace(temp_meta, meta_path)
    if progress:
        progress(count, f"Index ready: {count:,} frames".replace(",", " "))
    return meta

def open_index(path: Path) -> FrameIndex:
    data_path, meta_path = index_paths(path)
    if not index_is_ready(path):
        raise RuntimeError("Frame index is not ready yet")
    return FrameIndex(data_path, meta_path)
