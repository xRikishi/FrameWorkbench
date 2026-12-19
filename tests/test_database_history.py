import sqlite3
import tempfile
from contextlib import closing
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import database


class RecentHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "frame_workbench.sqlite3"
        self.db_patch = patch.object(database, "DB_PATH", self.db_path)
        self.db_patch.start()
        database.initialize([])

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_history_keeps_up_to_500_recent_files(self):
        paths = []
        for index in range(501):
            path = self.root / f"clip_{index:03}.mp4"
            path.write_bytes(b"video")
            paths.append(path)
            database.add_recent(path)

        recent = database.get_recent()
        self.assertEqual(len(recent), 500)
        self.assertEqual(recent[0]["path"], str(paths[-1]))
        self.assertNotIn(str(paths[0]), {item["path"] for item in recent})
        # Viewing metadata is retained even after the history window evicts the row.
        database.mark_viewed(paths[0])
        self.assertEqual(database.get_recent_map()[str(paths[0])]["view_status"], "Viewed")

    def test_progress_is_saved_and_survives_reopening(self):
        path = self.root / "clip.mp4"
        path.write_bytes(b"video")
        database.add_recent(path)
        database.update_progress(path, 42.75, 120.0, updated_at_ms=1000)

        saved = database.get_progress(path)
        self.assertEqual(saved["position_seconds"], 42.75)
        self.assertEqual(saved["duration_seconds"], 120.0)
        self.assertFalse(saved["completed"])

        database.add_recent(path)
        self.assertEqual(database.get_progress(path), saved)

    def test_old_delayed_autosave_does_not_replace_newer_progress(self):
        path = self.root / "clip.mp4"
        path.write_bytes(b"video")
        database.add_recent(path)
        database.update_progress(path, 80.0, 120.0, updated_at_ms=2000)
        database.update_progress(path, 20.0, 120.0, updated_at_ms=1500)
        self.assertEqual(database.get_progress(path)["position_seconds"], 80.0)

    def test_existing_database_is_migrated_without_losing_history(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("DROP TABLE recent")
            db.execute(
                "CREATE TABLE recent ("
                "path TEXT PRIMARY KEY, name TEXT NOT NULL, "
                "opened_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            db.execute(
                "INSERT INTO recent(path, name, opened_at) VALUES (?, ?, ?)",
                (str(self.root / "legacy.mp4"), "legacy.mp4", "2026-12-01 10:00:00"),
            )
            db.commit()

        database.initialize([])
        recent = database.get_recent()
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["name"], "legacy.mp4")
        self.assertEqual(recent[0]["position_seconds"], 0.0)
        with closing(sqlite3.connect(self.db_path)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(recent)")}
        self.assertIn("position_seconds", columns)
        self.assertIn("completed", columns)

    def test_view_status_is_automatic_and_monotonic(self):
        path = self.root / "viewed.mp4"
        path.write_bytes(b"video")
        self.assertNotIn(str(path), database.get_recent_map())
        database.add_recent(path)
        self.assertEqual(database.get_recent_map()[str(path)]["view_status"], "Opened")
        database.mark_viewed(path)
        self.assertEqual(database.get_recent_map()[str(path)]["view_status"], "Viewed")
        database.add_recent(path)
        self.assertEqual(database.get_recent_map()[str(path)]["view_status"], "Viewed")

    def test_user_processing_status_can_exist_before_first_open(self):
        path = self.root / "not_opened.mp4"
        path.write_bytes(b"video")
        database.set_processing_status(path, "In Progress")
        state = database.get_recent_map()[str(path)]
        self.assertEqual(state["view_status"], "Not Opened")
        self.assertEqual(state["processing_status"], "In Progress")
        database.set_processing_status(path, "Completed")
        self.assertEqual(database.get_file_state(path)["processing_status"], "Completed")

    def test_invalid_processing_status_is_rejected(self):
        path = self.root / "invalid.mp4"
        path.write_bytes(b"video")
        with self.assertRaises(ValueError):
            database.set_processing_status(path, "Unknown status")

    def test_legacy_localized_status_values_are_migrated_to_english(self):
        path = self.root / "legacy_status.mp4"
        path.write_bytes(b"video")
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute(
                "INSERT INTO recent(path, name, opened_at, position_seconds, view_status) VALUES (?, ?, ?, ?, ?)",
                (str(path), path.name, "2026-12-01 10:00:00", 12.0, "\u041e\u0442\u043a\u0440\u044b\u0432\u0430\u043b\u0441\u044f"),
            )
            db.execute(
                "INSERT INTO file_state(path, view_status, processing_status) VALUES (?, ?, ?)",
                (str(path), "\u041f\u0440\u043e\u0441\u043c\u0430\u0442\u0440\u0438\u0432\u0430\u043b\u0441\u044f", "\u0412 \u0440\u0430\u0431\u043e\u0442\u0435"),
            )
            db.commit()
        database.initialize([])
        state = database.get_file_state(path)
        self.assertEqual(state["view_status"], "Viewed")
        self.assertEqual(state["processing_status"], "In Progress")
        self.assertEqual(database.get_recent_map()[str(path)]["view_status"], "Viewed")

    def test_full_session_round_trips_as_json(self):
        path = self.root / "session.mp4"
        path.write_bytes(b"video")
        session = {
            "position_seconds": 34.5,
            "completed": False,
            "playback_rate": 1.5,
            "volume": 0.65,
            "analysis": {"mode": "full", "ranges": [{"start": "00:10", "end": "00:25"}]},
        }
        database.save_session(path, session)
        self.assertEqual(database.get_file_state(path)["session"], session)



if __name__ == "__main__":
    unittest.main()
