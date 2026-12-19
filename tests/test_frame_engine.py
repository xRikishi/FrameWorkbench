import subprocess
import sys
import threading
import time
import unittest
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path
from concurrent.futures import TimeoutError

from modules.frame_engine import ByteLRUCache, FrameEngine
from modules.task_manager import TaskContext
from modules import frame_index


class FrameEngineTests(unittest.TestCase):
    def test_priority_queue_orders_pending_jobs(self):
        engine = FrameEngine(workers=1)
        blocker_started = threading.Event()
        release_blocker = threading.Event()
        order = []

        def blocker(_context):
            blocker_started.set()
            if not release_blocker.wait(3):
                raise TimeoutError("test blocker timed out")
            order.append("blocker")

        first = engine.submit(blocker, priority=50)
        self.assertTrue(blocker_started.wait(2))
        low = engine.submit(lambda _ctx: order.append("low"), priority=80)
        high = engine.submit(lambda _ctx: order.append("high"), priority=1)
        release_blocker.set()

        first.result(timeout=3)
        high.result(timeout=3)
        low.result(timeout=3)
        self.assertEqual(order, ["blocker", "high", "low"])

    def test_interactive_lane_is_not_blocked_by_background_save(self):
        engine = FrameEngine(workers=2)
        background_started = threading.Event()
        release_background = threading.Event()
        interactive_done = threading.Event()

        def background(_context):
            background_started.set()
            if not release_background.wait(3):
                raise TimeoutError("background blocker timed out")

        slow = engine.submit(background, priority=1)
        self.assertTrue(background_started.wait(2))
        fast = engine.submit(lambda _ctx: interactive_done.set(), priority=0)
        self.assertTrue(interactive_done.wait(2), "interactive seek was blocked by a background save")
        self.assertTrue(fast.done())
        release_background.set()
        slow.result(timeout=3)
        fast.result(timeout=3)

    def test_latest_seek_cancels_previous_request(self):
        engine = FrameEngine(workers=1)
        started = threading.Event()

        def slow(context):
            started.set()
            while not context.cancelled():
                time.sleep(0.01)
            context.check_cancelled()

        previous = engine.submit(slow, priority=5, replace_group="seek:test")
        self.assertTrue(started.wait(2))
        latest = engine.submit(lambda _ctx: "latest", priority=1, replace_group="seek:test")
        with self.assertRaises(InterruptedError):
            previous.result(timeout=3)
        self.assertEqual(latest.result(timeout=3), "latest")



    def test_concurrent_index_builds_are_serialized(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data_path = root / "clip.frames"
            meta_path = root / "clip.json"
            meta = {"signature": "test-signature", "count": 42}
            ready = {"value": False}
            builds = {"count": 0}
            guard = threading.Lock()

            def is_ready(_path):
                return ready["value"]

            def implementation(_path, **_kwargs):
                with guard:
                    builds["count"] += 1
                time.sleep(0.08)
                data_path.write_bytes(b"index")
                meta_path.write_text(json.dumps(meta), encoding="utf-8")
                ready["value"] = True
                return meta

            with patch.object(frame_index, "file_signature", return_value="test-signature"), \
                 patch.object(frame_index, "index_is_ready", side_effect=is_ready), \
                 patch.object(frame_index, "index_paths", return_value=(data_path, meta_path)), \
                 patch.object(frame_index, "_build_index_impl", side_effect=implementation):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(lambda _n: frame_index.build_index(Path("clip.mp4")), range(2)))
            self.assertEqual(builds["count"], 1)
            self.assertEqual(results, [meta, meta])

    def test_task_context_stops_multiple_processes(self):
        context = TaskContext("test", manager=None)
        processes = [
            subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
            for _ in range(2)
        ]
        for process in processes:
            context.register_process(process)
        context.cancel_event.set()
        context.terminate_process()
        for process in processes:
            process.wait(timeout=3)
            self.assertIsNotNone(process.poll())
            context.clear_process(process)

    def test_lru_cache_obeys_byte_limit(self):
        cache = ByteLRUCache(max_bytes=5)
        cache.put("a", b"123")
        cache.put("b", b"45")
        self.assertEqual(cache.get("a"), b"123")
        cache.put("c", b"67")
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), b"123")
        self.assertEqual(cache.get("c"), b"67")


if __name__ == "__main__":
    unittest.main()
