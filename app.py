from __future__ import annotations

import io
import mimetypes
import math
import os
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import CancelledError, TimeoutError
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException

from config import SUPPORTED_EXTENSIONS, environment_value
from modules import database
from modules.common import ensure_output_dir, file_signature, get_default_roots, is_relative_to, media_kind, reserve_output_path, which_or_raise
from modules.frame_extractor import extract_frame, extract_frame_at_time, extract_frames_batch, preview_path, preview_time_path
from modules.animation_proxy import get_animation_proxy
from modules.frame_index import build_index, index_is_ready, index_resume_available, open_index
from modules.task_manager import TASKS
from modules.frame_engine import FRAME_ENGINE, FRAME_BYTES_CACHE
from modules.video_analysis import MODES, read_results, run_analysis, save_analysis_frames
from modules.video_info import probe_video

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
database.initialize(get_default_roots())

_index_tasks: dict[str, str] = {}
_index_lock = threading.RLock()
_frame_save_tasks: OrderedDict[str, dict] = OrderedDict()
_frame_save_lock = threading.RLock()
_analysis_save_locks_guard = threading.Lock()
_analysis_save_locks: dict[str, threading.Lock] = {}


def _reserve_output(stem: str, suffix: str) -> Path:
    return reserve_output_path(stem, suffix, ensure_output_dir())


def _preview_bytes(cache_key: str, cache_path: Path) -> bytes:
    cached = FRAME_BYTES_CACHE.get(cache_key)
    if cached is not None:
        return cached
    if not cache_path.is_file() or cache_path.stat().st_size == 0:
        raise RuntimeError("Preview could not be generated")
    payload = cache_path.read_bytes()
    FRAME_BYTES_CACHE.put(cache_key, payload)
    return payload


def _json_error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


def _allowed_roots() -> list[Path]:
    return database.list_roots()


def _resolve_allowed(raw_path: str, must_exist: bool = True) -> Path:
    if not isinstance(raw_path, str) or not raw_path or len(raw_path) > 2048:
        raise ValueError("Invalid path")
    try:
        candidate = Path(raw_path).expanduser().resolve(strict=must_exist)
    except (OSError, RuntimeError) as exc:
        raise ValueError("The path does not exist or is inaccessible") from exc
    roots = _allowed_roots()
    if not any(candidate == root or is_relative_to(candidate, root) for root in roots):
        raise PermissionError("The path is outside the allowed folders")
    return candidate


def _validate_media_file(raw_path: str) -> Path:
    path = _resolve_allowed(raw_path)
    if not path.is_file():
        raise ValueError("This is not a file")
    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError("This file format is not supported by the application")
    return path


def _task_runner_index(path: Path):
    def runner(context):
        info = probe_video(path)
        estimate = max(1, int((info.get("duration") or 0) * (info.get("fps") or 25)))
        meta = build_index(
            path,
            progress=lambda count, message: context.update(
                progress=min(99, (count / estimate) * 100),
                message=message,
            ),
            cancelled=context.cancelled,
            register_process=context.register_process,
            clear_process=context.clear_process,
        )
        return {"count": meta["count"], "last_timestamp": meta.get("last_timestamp")}
    return runner


@app.before_request
def restrict_to_localhost():
    address = request.remote_addr or ""
    if address not in {"127.0.0.1", "::1", "localhost"}:
        return _json_error("FrameWorkbench is only accessible from this device", 403)
    host = request.host.split(":", 1)[0].strip("[]").lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        return _json_error("Invalid Host header", 403)
    return None


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    if isinstance(error, HTTPException):
        return error
    app.logger.exception("Unhandled application error")
    return _json_error(str(error) or "Internal server error", 500)


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/playback-state")
def playback_state():
    body = request.get_json(silent=True) or {}
    TASKS.set_playback_active(bool(body.get("playing", False)))
    return jsonify({"ok": True})


@app.get("/api/health")
def health():
    status = {
        "ok": True, "ffmpeg": False, "ffprobe": False,
        "output_dir": str(ensure_output_dir()), "platform": os.name,
        "frame_workers": len(FRAME_ENGINE._threads),
    }
    try:
        which_or_raise("ffmpeg")
        status["ffmpeg"] = True
    except RuntimeError:
        pass
    try:
        which_or_raise("ffprobe")
        status["ffprobe"] = True
    except RuntimeError:
        pass
    return jsonify(status)


@app.get("/api/roots")
def roots():
    return jsonify({"roots": [{"path": str(root), "name": root.name or str(root)} for root in _allowed_roots()]})


@app.post("/api/roots/add")
def add_root():
    body = request.get_json(silent=True) or {}
    raw = body.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return _json_error("Provide a folder path")
    try:
        root = Path(raw).expanduser().resolve(strict=True)
        if not root.is_dir():
            return _json_error("The specified path is not a folder")
        database.add_root(root)
        return jsonify({"ok": True, "path": str(root)})
    except (OSError, RuntimeError) as exc:
        return _json_error(f"Could not add folder: {exc}")


@app.get("/api/browse")
def browse():
    raw = request.args.get("path", "").strip()
    if not raw:
        return jsonify({
            "current": None,
            "roots": [{"path": str(root), "name": root.name or str(root)} for root in _allowed_roots()],
            "directories": [],
            "files": [],
        })
    try:
        folder = _resolve_allowed(raw)
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except ValueError as exc:
        return _json_error(str(exc), 404)
    if not folder.is_dir():
        return _json_error("This is not a folder")

    directories = []
    files = []
    history_map = database.get_recent_map()
    try:
        entries = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    except PermissionError:
        return _json_error("Permission denied while reading the folder", 403)
    for item in entries:
        if item.name.startswith("."):
            continue
        try:
            resolved = item.resolve(strict=True)
            if not any(resolved == root or is_relative_to(resolved, root) for root in _allowed_roots()):
                continue
            if resolved.is_dir():
                directories.append({"name": item.name, "path": str(resolved)})
            elif resolved.is_file() and resolved.suffix.lower() in SUPPORTED_EXTENSIONS:
                stat = resolved.stat()
                history = history_map.get(str(resolved))
                files.append({
                    "name": item.name,
                    "path": str(resolved),
                    "size": stat.st_size,
                    "size_text": _format_size(stat.st_size),
                    "kind": media_kind(resolved),
                    "history": history,
                })
        except (OSError, PermissionError, RuntimeError):
            continue
    return jsonify({
        "current": str(folder),
        "parent": str(folder.parent) if any(folder.parent == root or is_relative_to(folder.parent, root) for root in _allowed_roots()) else None,
        "directories": directories,
        "files": files,
        "roots": [],
    })


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


@app.get("/api/recent")
def recent():
    items = database.get_recent()
    return jsonify({"items": [item for item in items if item["exists"]] + [item for item in items if not item["exists"]]})


@app.delete("/api/recent")
def clear_recent():
    database.clear_recent()
    return jsonify({"ok": True})


@app.post("/api/open")
def open_media():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
        info = probe_video(path)
        info["kind"] = media_kind(path)
        info["signature"] = file_signature(path)
        database.add_recent(path)
        progress = database.get_progress(path)
        file_state = database.get_file_state(path)
        return jsonify({
            "ok": True,
            "info": info,
            "index_ready": index_is_ready(path),
            "progress": progress,
            "session": file_state.get("session", {}),
            "processing_status": file_state.get("processing_status", ""),
        })
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except (ValueError, RuntimeError) as exc:
        return _json_error(str(exc))


@app.post("/api/progress")
def save_playback_progress():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
        position = float(body.get("position_seconds", 0))
        duration = float(body.get("duration_seconds", 0))
        if not math.isfinite(position) or not math.isfinite(duration):
            return _json_error("Invalid video position")
        position = max(0.0, position)
        duration = max(0.0, duration)
        if duration > 0:
            position = min(position, duration)

        # Keep a client-side ordering token so delayed autosave requests cannot
        # roll the saved position backwards. Reject implausibly skewed values.
        try:
            updated_at_ms = int(body.get("updated_at_ms", 0))
        except (TypeError, ValueError, OverflowError):
            updated_at_ms = 0
        now_ms = int(time.time() * 1000)
        if updated_at_ms <= 0 or updated_at_ms > now_ms + 5000 or updated_at_ms < now_ms - 86_400_000:
            updated_at_ms = now_ms

        database.update_progress(
            path,
            position,
            duration,
            completed=(body.get("completed") is True),
            updated_at_ms=updated_at_ms,
        )
        return jsonify({"ok": True})
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except (TypeError, ValueError, OverflowError, RuntimeError) as exc:
        return _json_error(str(exc) or "Invalid progress data")


@app.post("/api/viewed")
def mark_media_viewed():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
        database.mark_viewed(path)
        return jsonify({"ok": True, "view_status": "Viewed"})
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except ValueError as exc:
        return _json_error(str(exc), 400)


@app.post("/api/file-status")
def update_file_status():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
        status = body.get("status", "")
        if not isinstance(status, str):
            return _json_error("Status must be a string")
        database.set_processing_status(path, status)
        return jsonify({"ok": True, "processing_status": status})
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except (ValueError, TypeError) as exc:
        return _json_error(str(exc), 400)


@app.post("/api/session")
def save_file_session():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
        session = body.get("session", {})
        if not isinstance(session, dict):
            return _json_error("Session state has an invalid format")
        database.save_session(path, session)
        return jsonify({"ok": True})
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except (ValueError, TypeError) as exc:
        return _json_error(str(exc), 400)


def _send_versioned_media(file_path: Path, source_path: Path, mimetype: str):
    """Serve immutable, version-keyed media while preserving HTTP byte ranges."""
    current_signature = file_signature(source_path)
    requested_signature = request.args.get("v", "")
    if requested_signature and requested_signature != current_signature:
        return _json_error("The video changed after it was opened. Close and reopen the file.", 409)

    versioned = bool(requested_signature)
    cache_seconds = 1800 if versioned else 0
    response = send_file(
        file_path,
        mimetype=mimetype,
        conditional=True,
        etag=True,
        max_age=cache_seconds,
    )
    if versioned:
        # The URL includes a signature of the source file (path, size, mtime).
        # A changed file gets a new URL, so this response can be cached safely.
        response.headers["Cache-Control"] = "private, max-age=1800, immutable"
    else:
        # Compatibility for older clients that do not send a version token.
        response.headers["Cache-Control"] = "private, no-cache"
    response.headers["Accept-Ranges"] = "bytes"
    return response


@app.get("/animation-proxy")
def animation_proxy():
    try:
        path = _validate_media_file(request.args.get("path", ""))
        if media_kind(path) != "animation":
            return _json_error("The file is not a supported animation")
        proxy = get_animation_proxy(path)
        return _send_versioned_media(proxy, path, "video/mp4")
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except (ValueError, RuntimeError) as exc:
        return _json_error(str(exc))


@app.get("/media")
def media():
    try:
        path = _validate_media_file(request.args.get("path", ""))
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except ValueError as exc:
        return _json_error(str(exc), 404)
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    # Werkzeug handles HTTP Range requests and 206 responses for path-based files.
    return _send_versioned_media(path, path, mime)


@app.post("/api/frame/index")
def start_frame_index():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
    except (ValueError, PermissionError) as exc:
        return _json_error(str(exc), 403 if isinstance(exc, PermissionError) else 400)
    if index_is_ready(path):
        return jsonify({"ready": True})
    resume_available = index_resume_available(path)
    signature = file_signature(path)
    with _index_lock:
        task_id = _index_tasks.get(signature)
        if task_id:
            task = TASKS.get(task_id)
            if task and task.get("status") in {"queued", "running", "cancelling"}:
                return jsonify({"ready": False, "task_id": task_id, "resuming": resume_available})
        task_id = TASKS.submit("frame_index", _task_runner_index(path))
        _index_tasks[signature] = task_id
    return jsonify({"ready": False, "task_id": task_id, "resuming": resume_available})


@app.get("/api/tasks/<task_id>")
def task_status(task_id: str):
    item = TASKS.get(task_id)
    if not item:
        return _json_error("Task not found", 404)
    return jsonify(item)


@app.post("/api/tasks/<task_id>/cancel")
def cancel_task(task_id: str):
    if not TASKS.cancel(task_id):
        return _json_error("Task not found or already completed", 404)
    return jsonify({"ok": True})


@app.get("/api/frame/locate")
def locate_frame():
    try:
        path = _validate_media_file(request.args.get("path", ""))
        if not index_is_ready(path):
            return _json_error("The frame index is not ready yet", 409)
        with open_index(path) as index:
            if "frame" in request.args:
                zero_based = int(request.args.get("frame", "1")) - 1
                timestamp, _ = index.record(zero_based)
            else:
                timestamp = max(0.0, float(request.args.get("time", "0")))
                zero_based = index.nearest(timestamp)
                timestamp, _ = index.record(zero_based)
            return jsonify({"frame_number": zero_based + 1, "timestamp": timestamp, "frame_count": index.count})
    except PermissionError as exc:
        return _json_error(str(exc), 403)
    except (ValueError, RuntimeError, IndexError) as exc:
        return _json_error(str(exc))


@app.get("/api/frame/preview")
def frame_preview():
    try:
        path = _validate_media_file(request.args.get("path", ""))
        frame_number = int(request.args.get("frame", "1"))
        if not index_is_ready(path):
            return _json_error("The exact index is still being built. Use timestamp-based previews instead.", 409)
        signature = file_signature(path)
        cache_key = f"preview:{signature}:frame:{frame_number}"
        cached = FRAME_BYTES_CACHE.get(cache_key)
        if cached is None:
            preview_file = preview_path(path, frame_number)

            def create(context):
                if not preview_file.is_file() or preview_file.stat().st_size == 0:
                    extract_frame(
                        path, frame_number, preview_file, preview=True,
                        cancellation=context.cancelled, register_process=context.register_process,
                        clear_process=context.clear_process,
                    )
                return _preview_bytes(cache_key, preview_file)

            future = FRAME_ENGINE.submit(
                create, priority=10, dedupe_key=cache_key
            )
            cached = future.result(timeout=90)
        return send_file(io.BytesIO(cached), mimetype="image/jpeg", max_age=0)
    except (PermissionError, ValueError, RuntimeError, IndexError, InterruptedError, CancelledError, TimeoutError) as exc:
        return _json_error(str(exc) or "Preview request cancelled", 409 if isinstance(exc, (InterruptedError, CancelledError, TimeoutError)) else 400)


@app.get("/api/frame/preview-at")
def frame_preview_at_time():
    """Low-latency preview by timestamp; does not wait for a complete frame index."""
    try:
        path = _validate_media_file(request.args.get("path", ""))
        timestamp = float(request.args.get("time", "0"))
        if not math.isfinite(timestamp):
            raise ValueError("Timestamp must be a finite number")
        timestamp = max(0.0, timestamp)
        info = probe_video(path)
        if info.get("duration") and timestamp > float(info["duration"]) + 0.25:
            return _json_error("The requested timestamp is outside the video duration")
        signature = file_signature(path)
        stable_time = round(timestamp, 3)
        client_id = "".join(ch for ch in request.args.get("client", "default") if ch.isalnum() or ch in "-_")[:64] or "default"
        cache_key = f"preview:{signature}:time:{stable_time:.3f}"
        cached = FRAME_BYTES_CACHE.get(cache_key)
        if cached is None:
            preview_file = preview_time_path(path, stable_time)

            def create(context):
                if not preview_file.is_file() or preview_file.stat().st_size == 0:
                    extract_frame_at_time(
                        path, stable_time, preview_file, preview=True,
                        cancellation=context.cancelled, register_process=context.register_process,
                        clear_process=context.clear_process,
                    )
                return _preview_bytes(cache_key, preview_file)

            future = FRAME_ENGINE.submit(
                create, priority=0, dedupe_key=cache_key, replace_group=f"seek-client:{client_id}"
            )
            cached = future.result(timeout=90)
        response = send_file(io.BytesIO(cached), mimetype="image/jpeg", max_age=0)
        response.headers["X-Video-Time"] = f"{stable_time:.3f}"
        return response
    except (PermissionError, ValueError, RuntimeError, InterruptedError, CancelledError, TimeoutError) as exc:
        return _json_error(str(exc) or "Preview request cancelled", 409 if isinstance(exc, (InterruptedError, CancelledError, TimeoutError)) else 400)


@app.post("/api/frame/save")
def save_frame():
    body = request.get_json(silent=True) or {}
    reserved_output = None
    try:
        path = _validate_media_file(body.get("path", ""))
        image_format = str(body.get("format", "png")).lower()
        if image_format not in {"png", "tiff"}:
            return _json_error("Format must be PNG or TIFF")
        info = probe_video(path)
        raw_frame = body.get("frame")
        raw_time = body.get("time")
        exact_frame = None
        if raw_frame is not None and index_is_ready(path):
            exact_frame = int(raw_frame)
            if exact_frame < 1:
                return _json_error("Frame number must be positive")
            with open_index(path) as index:
                timestamp, _ = index.record(exact_frame - 1)
        elif raw_time is not None:
            timestamp = float(raw_time)
            if not math.isfinite(timestamp):
                raise ValueError("Timestamp must be a finite number")
            timestamp = max(0.0, timestamp)
        elif raw_frame is not None and info.get("fps"):
            # This is deliberately marked as a time-derived save until an exact VFR index exists.
            exact_frame = None
            timestamp = float(info.get("start_time") or 0.0) + (int(raw_frame) - 1) / float(info["fps"])
        else:
            return _json_error("Provide a frame number or timestamp")
        extension = "tiff" if image_format == "tiff" else "png"
        name = f"{path.stem}_frame_{exact_frame:07d}" if exact_frame is not None else f"{path.stem}_at_{int(timestamp * 1000):012d}ms"
        reserved_output = _reserve_output(name, extension)
        signature = file_signature(path)

        def save(context):
            if exact_frame is not None:
                extract_frame(
                    path, exact_frame, reserved_output, output_format=image_format,
                    cancellation=context.cancelled, register_process=context.register_process,
                    clear_process=context.clear_process,
                )
            else:
                extract_frame_at_time(
                    path, timestamp, reserved_output, output_format=image_format,
                    cancellation=context.cancelled, register_process=context.register_process,
                    clear_process=context.clear_process,
                )
            return str(reserved_output)

        future = FRAME_ENGINE.submit(save, priority=1, dedupe_key=None)
        saved_path = Path(future.result(timeout=180))
        return jsonify({"ok": True, "saved_path": str(saved_path), "output_dir": str(saved_path.parent),
                        "timestamp": timestamp, "frame_number": exact_frame, "exact_number": exact_frame is not None})
    except (PermissionError, ValueError, RuntimeError, IndexError, InterruptedError, CancelledError, TimeoutError) as exc:
        if reserved_output is not None and reserved_output.exists() and reserved_output.stat().st_size == 0:
            reserved_output.unlink(missing_ok=True)
        return _json_error(str(exc) or "Save cancelled", 409 if isinstance(exc, (InterruptedError, CancelledError, TimeoutError)) else 400)


@app.post("/api/frame/save-async")
def save_frame_async():
    """Submit a frame save directly to the interactive engine and return immediately."""
    body = request.get_json(silent=True) or {}
    reserved_output = None
    try:
        path = _validate_media_file(body.get("path", ""))
        image_format = str(body.get("format", "png")).lower()
        if image_format not in {"png", "tiff"}:
            return _json_error("Format must be PNG or TIFF")
        info = probe_video(path)
        raw_frame = body.get("frame")
        raw_time = body.get("time")
        exact_frame = None
        if raw_frame is not None and index_is_ready(path):
            exact_frame = int(raw_frame)
            if exact_frame < 1:
                return _json_error("Frame number must be positive")
            with open_index(path) as index:
                timestamp, _ = index.record(exact_frame - 1)
        elif raw_time is not None:
            timestamp = float(raw_time)
            if not math.isfinite(timestamp):
                raise ValueError("Timestamp must be a finite number")
            timestamp = max(0.0, timestamp)
        elif raw_frame is not None and info.get("fps"):
            exact_frame = None
            timestamp = float(info.get("start_time") or 0.0) + (int(raw_frame) - 1) / float(info["fps"])
        else:
            return _json_error("Provide a frame number or timestamp")

        extension = "tiff" if image_format == "tiff" else "png"
        name = (f"{path.stem}_frame_{exact_frame:07d}" if exact_frame is not None
                else f"{path.stem}_at_{int(timestamp * 1000):012d}ms")
        reserved_output = _reserve_output(name, extension)
        task_id = uuid.uuid4().hex[:16]

        def save(frame_context):
            try:
                if exact_frame is not None:
                    extract_frame(
                        path, exact_frame, reserved_output, output_format=image_format,
                        cancellation=frame_context.cancelled, register_process=frame_context.register_process,
                        clear_process=frame_context.clear_process,
                    )
                else:
                    extract_frame_at_time(
                        path, timestamp, reserved_output, output_format=image_format,
                        cancellation=frame_context.cancelled, register_process=frame_context.register_process,
                        clear_process=frame_context.clear_process,
                    )
                return str(reserved_output)
            except Exception:
                if reserved_output.exists() and reserved_output.stat().st_size == 0:
                    reserved_output.unlink(missing_ok=True)
                raise

        future = FRAME_ENGINE.submit(save, priority=1)
        with _frame_save_lock:
            # Keep recent status records for the browser to poll without allowing
            # completed Future objects (and their tracebacks) to grow indefinitely.
            cutoff = time.monotonic() - 900
            for key, value in list(_frame_save_tasks.items()):
                if value["created_at"] < cutoff and value["future"].done():
                    _frame_save_tasks.pop(key, None)
            _frame_save_tasks[task_id] = {
                "future": future, "created_at": time.monotonic(),
                "filename": reserved_output.name, "exact_number": exact_frame is not None,
            }
            while len(_frame_save_tasks) > 256:
                oldest_key, oldest = next(iter(_frame_save_tasks.items()))
                if not oldest["future"].done():
                    break
                _frame_save_tasks.pop(oldest_key, None)
        return jsonify({"ok": True, "task_id": task_id, "filename": reserved_output.name,
                        "timestamp": timestamp, "exact_number": exact_frame is not None})
    except (PermissionError, ValueError, RuntimeError, IndexError, TypeError) as exc:
        if reserved_output is not None and reserved_output.exists() and reserved_output.stat().st_size == 0:
            reserved_output.unlink(missing_ok=True)
        return _json_error(str(exc), 403 if isinstance(exc, PermissionError) else 400)


@app.get("/api/frame/saves/<task_id>")
def frame_save_status(task_id: str):
    with _frame_save_lock:
        record = _frame_save_tasks.get(task_id)
    if record is None:
        return _json_error("Save task not found", 404)
    future = record["future"]
    if not future.done():
        return jsonify({"status": "running" if future.running() else "queued",
                        "filename": record["filename"]})
    if future.cancelled():
        return jsonify({"status": "cancelled", "filename": record["filename"]})
    try:
        saved_path = future.result()
        return jsonify({"status": "completed", "saved_path": saved_path,
                        "filename": Path(saved_path).name, "exact_number": record["exact_number"]})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)[-1200:],
                        "filename": record["filename"]})


@app.post("/api/frame/save-batch")
def save_frame_batch():
    body = request.get_json(silent=True) or {}
    try:
        path = _validate_media_file(body.get("path", ""))
        frames = body.get("frames")
        image_format = str(body.get("format", "png")).lower()
        if not isinstance(frames, list) or not frames or len(frames) > 5000:
            return _json_error("Provide a list containing between 1 and 5,000 frames")
        if image_format not in {"png", "tiff"}:
            return _json_error("Format must be PNG or TIFF")
        frame_numbers = sorted(set(int(value) for value in frames))
        if any(value < 1 for value in frame_numbers):
            return _json_error("Frame numbers must be positive")
        if not index_is_ready(path):
            return _json_error("Wait for the exact frame index before batch-saving by frame number", 409)
        with open_index(path) as index:
            if frame_numbers[-1] > index.count:
                return _json_error("One of the requested frame numbers is outside the video")
    except (ValueError, PermissionError, TypeError) as exc:
        return _json_error(str(exc), 403 if isinstance(exc, PermissionError) else 400)

    def runner(context):
        output_dir = ensure_output_dir()
        extension = "tiff" if image_format == "tiff" else "png"
        outputs = []
        try:
            for number in frame_numbers:
                context.check_cancelled()
                outputs.append(_reserve_output(f"{path.stem}_frame_{number:07d}", extension))
            extract_frames_batch(
                path, frame_numbers, outputs, output_format=image_format,
                cancellation=context.cancelled, register_process=context.register_process,
                clear_process=context.clear_process,
                progress=lambda done, total: context.update(
                    progress=100.0 * done / max(1, total),
                    message=f"Frames saved: {done}/{total}", stage="Batch extraction",
                ),
            )
            return {"saved_count": len(outputs), "saved": [str(item) for item in outputs], "output_dir": str(output_dir)}
        except Exception:
            for target in outputs:
                if target.exists() and target.stat().st_size == 0:
                    target.unlink(missing_ok=True)
            raise

    task_id = TASKS.submit("frame_batch_save", runner)
    return jsonify({"ok": True, "task_id": task_id, "frame_count": len(frame_numbers)})


@app.post("/api/analysis/start")
def start_analysis():
    body = request.get_json(silent=True) or {}
    mode = body.get("mode", "balanced")
    if mode not in MODES:
        return _json_error("Invalid analysis mode")
    options = body.get("options", {})
    if not isinstance(options, dict):
        return _json_error("Analysis settings have an invalid format")
    try:
        path = _validate_media_file(body.get("path", ""))
    except (ValueError, PermissionError) as exc:
        return _json_error(str(exc), 403 if isinstance(exc, PermissionError) else 400)

    job_id = uuid.uuid4().hex[:12]
    database.save_job(job_id, str(path), "queued")

    def runner(context):
        database.save_job(job_id, str(path), "running")
        try:
            result = run_analysis(path, mode, context, job_id, options)
            database.save_job(job_id, str(path), "completed", result.get("result_path"))
            return result
        except InterruptedError:
            database.save_job(job_id, str(path), "cancelled")
            raise
        except Exception:
            database.save_job(job_id, str(path), "error")
            raise

    task_id = TASKS.submit("analysis", runner)
    return jsonify({"ok": True, "job_id": job_id, "task_id": task_id})


@app.get("/api/analysis/results/<job_id>")
def analysis_results(job_id: str):
    result = read_results(job_id)
    if result is None:
        return _json_error("Results are not ready or could not be found", 404)
    return jsonify(result)


@app.post("/api/analysis/save")
def save_analysis_result_frames():
    body = request.get_json(silent=True) or {}
    job_id = str(body.get("job_id", ""))
    result_doc = read_results(job_id)
    if result_doc is None:
        return _json_error("Analysis results not found", 404)
    try:
        source = _validate_media_file(result_doc.get("source", ""))
        requested = body.get("frames")
        requested_times = body.get("times")
        frame_numbers = None
        timestamps = None
        if requested_times is not None:
            if not isinstance(requested_times, list) or len(requested_times) > 5000:
                return _json_error("Invalid timestamp list")
            timestamps = [float(value) for value in requested_times]
            if any(not math.isfinite(value) or value < 0 for value in timestamps):
                return _json_error("Timestamps must be finite, non-negative numbers")
            available = {round(float(item["timestamp"]), 3) for item in result_doc.get("results", [])}
            timestamps = [value for value in timestamps if round(value, 3) in available]
        elif requested is not None:
            if not isinstance(requested, list) or len(requested) > 5000:
                return _json_error("Invalid frame list")
            available = {int(item["frame_number"]) for item in result_doc.get("results", [])}
            frame_numbers = [int(value) for value in requested if int(value) in available]
        count = len(timestamps) if timestamps is not None else (len(frame_numbers) if frame_numbers is not None else len(result_doc.get("results", [])))
        if count == 0:
            return _json_error("No frames selected for saving")
    except (ValueError, TypeError, PermissionError) as exc:
        return _json_error(str(exc), 403 if isinstance(exc, PermissionError) else 400)

    with _analysis_save_locks_guard:
        job_save_lock = _analysis_save_locks.setdefault(job_id, threading.Lock())

    def runner(context):
        # Multiple browser requests may ask to save overlapping selections from the
        # same analysis. Serialize updates and reload the latest result document only
        # after acquiring the lock, so one task cannot overwrite another task's paths.
        with job_save_lock:
            current_doc = read_results(job_id)
            if current_doc is None:
                raise RuntimeError("Analysis results are no longer available")
            saved = save_analysis_frames(
                source, current_doc, frame_numbers, context=context, timestamps=timestamps
            )
            return {"saved_count": sum(1 for item in saved if item.get("saved_path")),
                    "output_dir": str(ensure_output_dir())}

    task_id = TASKS.submit("frame_batch_save", runner)
    return jsonify({"ok": True, "task_id": task_id, "frame_count": count})


@app.get("/api/output")
def output_info():
    output_dir = ensure_output_dir()
    return jsonify({"path": str(output_dir)})


def main():
    database.initialize([])
    # Keep binding strictly to loopback. Do not expose this server to Wi-Fi/LAN.
    app.run(host="127.0.0.1", port=int(environment_value("PORT", "5000")), debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
