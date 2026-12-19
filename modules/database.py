from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import DB_PATH, MAX_RECENT

PROCESSING_STATUSES = {"", "In Progress", "Abandoned", "Completed", "Cancelled"}
VIEW_STATUSES = {"Not Opened", "Opened", "Viewed"}


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DB_PATH, timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=NORMAL")
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize(default_roots: list[Path]) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS recent (
                path TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                opened_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                opened_at_ms INTEGER NOT NULL DEFAULT 0,
                position_seconds REAL NOT NULL DEFAULT 0,
                duration_seconds REAL NOT NULL DEFAULT 0,
                progress_updated_at_ms INTEGER NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                view_status TEXT NOT NULL DEFAULT 'Opened'
            );
            CREATE TABLE IF NOT EXISTS file_state (
                path TEXT PRIMARY KEY,
                view_status TEXT NOT NULL DEFAULT 'Not Opened',
                processing_status TEXT NOT NULL DEFAULT '',
                session_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS roots (
                path TEXT PRIMARY KEY,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS analysis_jobs (
                id TEXT PRIMARY KEY,
                source_path TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                result_path TEXT
            );
            """
        )

        # Migrate databases created by earlier versions without discarding history.
        recent_columns = {row["name"] for row in db.execute("PRAGMA table_info(recent)")}
        migrations = {
            "opened_at_ms": "INTEGER NOT NULL DEFAULT 0",
            "position_seconds": "REAL NOT NULL DEFAULT 0",
            "duration_seconds": "REAL NOT NULL DEFAULT 0",
            "progress_updated_at_ms": "INTEGER NOT NULL DEFAULT 0",
            "completed": "INTEGER NOT NULL DEFAULT 0",
            "view_status": "TEXT NOT NULL DEFAULT 'Opened'",
        }
        for column, definition in migrations.items():
            if column not in recent_columns:
                db.execute(f"ALTER TABLE recent ADD COLUMN {column} {definition}")

        db.execute(
            "UPDATE recent SET opened_at_ms = "
            "CAST(strftime('%s', opened_at) AS INTEGER) * 1000 "
            "WHERE opened_at_ms = 0"
        )
        db.execute(
            "UPDATE recent SET view_status = 'Viewed' "
            "WHERE position_seconds > 0.5 AND view_status = 'Opened'"
        )
        file_state_columns = {row["name"] for row in db.execute("PRAGMA table_info(file_state)")}
        file_state_migrations = {
            "view_status": "TEXT NOT NULL DEFAULT 'Not Opened'",
            "processing_status": "TEXT NOT NULL DEFAULT ''",
            "session_json": "TEXT NOT NULL DEFAULT '{}'",
            "updated_at": "TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP",
        }
        for column, definition in file_state_migrations.items():
            if column not in file_state_columns:
                db.execute(f"ALTER TABLE file_state ADD COLUMN {column} {definition}")

        # Translate status values written by pre-English releases without losing history.
        for old_value, new_value in (
            ("\u041d\u0435\u0020\u043e\u0442\u043a\u0440\u044b\u0432\u0430\u043b\u0441\u044f", "Not Opened"),
            ("\u041e\u0442\u043a\u0440\u044b\u0432\u0430\u043b\u0441\u044f", "Opened"),
            ("\u041f\u0440\u043e\u0441\u043c\u0430\u0442\u0440\u0438\u0432\u0430\u043b\u0441\u044f", "Viewed"),
        ):
            db.execute("UPDATE recent SET view_status=? WHERE view_status=?", (new_value, old_value))
            db.execute("UPDATE file_state SET view_status=? WHERE view_status=?", (new_value, old_value))
        for old_value, new_value in (
            ("\u0412\u0020\u0440\u0430\u0431\u043e\u0442\u0435", "In Progress"),
            ("\u0417\u0430\u0431\u0440\u043e\u0448\u0435\u043d\u043e", "Abandoned"),
            ("\u0413\u043e\u0442\u043e\u0432\u043e", "Completed"),
            ("\u041e\u0442\u043c\u0435\u043d\u0435\u043d\u043e", "Cancelled"),
        ):
            db.execute("UPDATE file_state SET processing_status=? WHERE processing_status=?", (new_value, old_value))

        # Preserve automatic viewing state even after a file leaves the 500-item history.
        db.execute(
            "INSERT OR IGNORE INTO file_state(path, view_status) "
            "SELECT path, view_status FROM recent"
        )
        db.execute(
            "UPDATE recent SET view_status='Viewed' "
            "WHERE position_seconds > 0.5 AND view_status='Opened'"
        )
        db.execute(
            "UPDATE file_state SET view_status='Viewed' "
            "WHERE path IN (SELECT path FROM recent WHERE position_seconds > 0.5) "
            "AND view_status!='Viewed'"
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_recent_opened ON recent(opened_at_ms DESC)")

        for root in default_roots:
            db.execute("INSERT OR IGNORE INTO roots(path) VALUES (?)", (str(root),))


def add_root(path: Path) -> None:
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO roots(path) VALUES (?)", (str(path),))


def list_roots() -> list[Path]:
    with connect() as db:
        rows = db.execute("SELECT path FROM roots ORDER BY path").fetchall()
    result: list[Path] = []
    for row in rows:
        path = Path(row["path"])
        try:
            resolved = path.resolve(strict=True)
            if resolved.is_dir():
                result.append(resolved)
        except (OSError, FileNotFoundError):
            continue
    return result


def add_recent(path: Path) -> None:
    now_ms = int(time.time() * 1000)
    opened_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with connect() as db:
        db.execute(
            "INSERT INTO recent(path, name, opened_at, opened_at_ms, view_status) "
            "VALUES (?, ?, ?, ?, 'Opened') "
            "ON CONFLICT(path) DO UPDATE SET "
            "name=excluded.name, opened_at=excluded.opened_at, opened_at_ms=excluded.opened_at_ms, "
            "view_status=CASE WHEN recent.view_status='Viewed' "
            "THEN recent.view_status ELSE 'Opened' END",
            (str(path), path.name, opened_at, now_ms),
        )
        db.execute(
            "DELETE FROM recent WHERE path NOT IN "
            "(SELECT path FROM recent ORDER BY opened_at_ms DESC, opened_at DESC LIMIT ?)",
            (MAX_RECENT,),
        )
        db.execute(
            "INSERT INTO file_state(path, view_status) VALUES (?, 'Opened') "
            "ON CONFLICT(path) DO UPDATE SET "
            "view_status=CASE WHEN file_state.view_status='Viewed' "
            "THEN file_state.view_status ELSE 'Opened' END, updated_at=CURRENT_TIMESTAMP",
            (str(path),),
        )


def mark_viewed(path: Path) -> None:
    with connect() as db:
        db.execute(
            "UPDATE recent SET view_status='Viewed' WHERE path=?",
            (str(path),),
        )
        db.execute(
            "INSERT INTO file_state(path, view_status) VALUES (?, 'Viewed') "
            "ON CONFLICT(path) DO UPDATE SET view_status='Viewed', updated_at=CURRENT_TIMESTAMP",
            (str(path),),
        )


def update_progress(
    path: Path,
    position_seconds: float,
    duration_seconds: float,
    completed: bool = False,
    updated_at_ms: int | None = None,
) -> None:
    """Persist playback progress without changing the file's last-opened order."""
    timestamp = int(updated_at_ms or time.time() * 1000)
    with connect() as db:
        db.execute(
            "UPDATE recent SET "
            "position_seconds = ?, duration_seconds = ?, "
            "progress_updated_at_ms = ?, completed = ? "
            "WHERE path = ? AND progress_updated_at_ms <= ?",
            (
                max(0.0, float(position_seconds)), max(0.0, float(duration_seconds)),
                timestamp, 1 if completed else 0, str(path), timestamp,
            ),
        )


def _progress_fields(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "position_seconds": float(row["position_seconds"] or 0),
        "duration_seconds": float(row["duration_seconds"] or 0),
        "completed": bool(row["completed"]),
        "view_status": row["view_status"] if "view_status" in row.keys() else "Not Opened",
    }


def _decode_session(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def get_file_state(path: Path) -> dict[str, Any]:
    with connect() as db:
        row = db.execute(
            "SELECT view_status, processing_status, session_json FROM file_state WHERE path=?",
            (str(path),),
        ).fetchone()
    if row is None:
        return {"view_status": "Not Opened", "processing_status": "", "session": {}}
    return {
        "view_status": row["view_status"] or "Not Opened",
        "processing_status": row["processing_status"] or "",
        "session": _decode_session(row["session_json"]),
    }


def set_processing_status(path: Path, status: str) -> None:
    if status not in PROCESSING_STATUSES:
        raise ValueError("Invalid processing status")
    with connect() as db:
        db.execute(
            "INSERT INTO file_state(path, processing_status) VALUES (?, ?) "
            "ON CONFLICT(path) DO UPDATE SET "
            "processing_status=excluded.processing_status, updated_at=CURRENT_TIMESTAMP",
            (str(path), status),
        )


def save_session(path: Path, session: dict[str, Any]) -> None:
    if not isinstance(session, dict):
        raise ValueError("Session state must be an object")
    encoded = json.dumps(session, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > 128 * 1024:
        raise ValueError("Session state is too large")
    with connect() as db:
        db.execute(
            "INSERT INTO file_state(path, session_json) VALUES (?, ?) "
            "ON CONFLICT(path) DO UPDATE SET "
            "session_json=excluded.session_json, updated_at=CURRENT_TIMESTAMP",
            (str(path), encoded),
        )


def get_progress(path: Path) -> dict[str, Any]:
    with connect() as db:
        row = db.execute(
            "SELECT position_seconds, duration_seconds, completed, view_status "
            "FROM recent WHERE path = ?",
            (str(path),),
        ).fetchone()
    if row is None:
        return {"position_seconds": 0.0, "duration_seconds": 0.0, "completed": False, "view_status": "Not Opened"}
    return _progress_fields(row)


def get_recent() -> list[dict[str, Any]]:
    with connect() as db:
        rows = db.execute(
            "SELECT r.path, r.name, r.opened_at, r.position_seconds, r.duration_seconds, "
            "r.completed, COALESCE(f.view_status, r.view_status) AS view_status, "
            "COALESCE(f.processing_status, '') AS processing_status "
            "FROM recent r LEFT JOIN file_state f ON f.path=r.path "
            "ORDER BY r.opened_at_ms DESC, r.opened_at DESC LIMIT ?",
            (MAX_RECENT,),
        ).fetchall()
    result = []
    for row in rows:
        path = Path(row["path"])
        result.append({
            "path": row["path"],
            "name": row["name"],
            "opened_at": row["opened_at"],
            "exists": path.is_file(),
            "processing_status": row["processing_status"] or "",
            **_progress_fields(row),
        })
    return result


def get_recent_map() -> dict[str, dict[str, Any]]:
    """Return viewing and user-selected states keyed by canonical file path."""
    result: dict[str, dict[str, Any]] = {}
    with connect() as db:
        rows = db.execute(
            "SELECT r.path, r.position_seconds, r.duration_seconds, r.completed, "
            "COALESCE(f.view_status, r.view_status) AS view_status, "
            "COALESCE(f.processing_status, '') AS processing_status "
            "FROM recent r LEFT JOIN file_state f ON f.path=r.path"
        ).fetchall()
        states = db.execute(
            "SELECT path, view_status, processing_status FROM file_state"
        ).fetchall()
    for row in rows:
        result[row["path"]] = {
            **_progress_fields(row),
            "processing_status": row["processing_status"] or "",
        }
    for row in states:
        if row["path"] not in result:
            result[row["path"]] = {
                "position_seconds": 0.0,
                "duration_seconds": 0.0,
                "completed": False,
                "view_status": row["view_status"] or "Not Opened",
                "processing_status": row["processing_status"] or "",
            }
    return result


def clear_recent() -> None:
    with connect() as db:
        db.execute("DELETE FROM recent")


def save_job(job_id: str, source_path: str, status: str, result_path: str | None = None) -> None:
    with connect() as db:
        db.execute(
            "INSERT INTO analysis_jobs(id, source_path, status, result_path) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET status=excluded.status, result_path=excluded.result_path",
            (job_id, source_path, status, result_path),
        )
