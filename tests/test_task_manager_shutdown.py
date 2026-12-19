import tempfile
import threading
import time
import unittest
from pathlib import Path

from modules.task_manager import TaskManager


class TaskManagerShutdownTests(unittest.TestCase):
    def test_shutdown_cancels_worker_and_allows_it_to_flush_state(self):
        manager = TaskManager(workers=1)
        started = threading.Event()
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = Path(directory) / "checkpoint.txt"

            def runner(context):
                started.set()
                while not context.cancelled():
                    time.sleep(0.005)
                checkpoint.write_text("saved", encoding="utf-8")
                raise InterruptedError("stopped")

            task_id = manager.submit("frame_index", runner)
            self.assertTrue(started.wait(1.0), "worker did not start")
            manager.shutdown(timeout=2.0)

            self.assertTrue(checkpoint.is_file())
            self.assertEqual(checkpoint.read_text(encoding="utf-8"), "saved")
            self.assertEqual(manager.get(task_id)["status"], "cancelled")
            with self.assertRaises(RuntimeError):
                manager.submit("frame_index", runner)


if __name__ == "__main__":
    unittest.main()
