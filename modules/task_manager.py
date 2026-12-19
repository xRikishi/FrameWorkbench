from __future__ import annotations

import atexit
import queue
import threading
import uuid
import time
from datetime import datetime, timezone
from typing import Any, Callable

from config import BACKGROUND_TASK_WORKERS


class TaskContext:
    def __init__(self, task_id: str, manager: "TaskManager"):
        self.task_id = task_id
        self.manager = manager
        self.cancel_event = threading.Event()
        self._process_lock = threading.Lock()
        self._processes = set()

    def update(self, progress: float | None = None, message: str | None = None, **extra: Any) -> None:
        self.manager.update(self.task_id, progress=progress, message=message, **extra)

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancelled():
            raise InterruptedError("Task cancelled by user")

    def wait_if_playing(self) -> None:
        """Legacy compatibility hook: background work is no longer paused during playback."""
        self.check_cancelled()

    def register_process(self, process) -> None:
        with self._process_lock:
            self._processes.add(process)
            should_stop = self.cancelled()
        if should_stop and process.poll() is None:
            self._stop_process(process)

    def clear_process(self, process) -> None:
        with self._process_lock:
            self._processes.discard(process)

    @staticmethod
    def _stop_process(process) -> None:
        try:
            process.terminate()
            process.wait(timeout=1.5)
        except Exception:
            try:
                process.kill()
            except OSError:
                pass

    def terminate_process(self) -> None:
        with self._process_lock:
            processes = tuple(self._processes)
        for process in processes:
            if process.poll() is None:
                self._stop_process(process)


class TaskManager:
    """Small priority scheduler for long-running analysis and indexing tasks."""

    PRIORITIES = {
        "frame_save": 3,
        "frame_batch_save": 5,
        "analysis": 20,
        "frame_index": 80,
    }

    def __init__(self, workers: int = BACKGROUND_TASK_WORKERS):
        self.lock = threading.RLock()
        self.tasks: dict[str, dict[str, Any]] = {}
        self.contexts: dict[str, TaskContext] = {}
        self.playback_active = False
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._sequence = 0
        self._threads: list[threading.Thread] = []
        self._shutdown = False
        for number in range(max(1, workers)):
            thread = threading.Thread(target=self._worker, name=f"frameworkbench-bg-{number + 1}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def set_playback_active(self, active: bool) -> None:
        with self.lock:
            self.playback_active = bool(active)

    def is_playback_active(self) -> bool:
        with self.lock:
            return self.playback_active

    def submit(self, kind: str, runner: Callable[[TaskContext], Any], priority: int | None = None) -> str:
        task_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        context = TaskContext(task_id, self)
        with self.lock:
            if self._shutdown:
                raise RuntimeError("Background task manager is already shutting down")
            self.contexts[task_id] = context
            self.tasks[task_id] = {
                "id": task_id, "kind": kind, "status": "queued", "progress": 0,
                "message": "Queued", "created_at": now, "updated_at": now,
                "elapsed_seconds": 0, "eta_seconds": None,
                "_started_monotonic": None, "_eta_monotonic": None,
            }
            self._sequence += 1
            sequence = self._sequence
        self._queue.put((self.PRIORITIES.get(kind, 50) if priority is None else priority,
                         sequence, task_id, context, runner))
        return task_id

    def _worker(self) -> None:
        while True:
            _, _, task_id, context, runner = self._queue.get()
            try:
                if task_id is None:  # shutdown sentinel
                    return
                with self.lock:
                    task = self.tasks.get(task_id)
                    cancelled = task is None or task.get("status") == "cancelled" or context.cancelled()
                if cancelled:
                    with self.lock:
                        self.contexts.pop(task_id, None)
                    continue
                self._run(task_id, context, runner)
            finally:
                self._queue.task_done()

    def _run(self, task_id: str, context: TaskContext, runner: Callable[[TaskContext], Any]) -> None:
        with self.lock:
            task = self.tasks.get(task_id)
            if task is None or context.cancelled():
                self.contexts.pop(task_id, None)
                return
            task["_started_monotonic"] = time.monotonic()
        self.update(task_id, status="running", message="Starting")
        try:
            result = runner(context)
            if context.cancelled():
                self.update(task_id, status="cancelled", message="Cancelled")
            else:
                self.update(task_id, status="completed", progress=100, message="Completed", result=result)
        except InterruptedError as exc:
            self.update(task_id, status="cancelled", message=str(exc))
        except Exception as exc:
            self.update(task_id, status="error", message=str(exc)[-1500:])
        finally:
            with self.lock:
                self.contexts.pop(task_id, None)

    def update(self, task_id: str, **fields: Any) -> None:
        with self.lock:
            task = self.tasks.get(task_id)
            if not task:
                return
            task.update(fields)
            started = task.get("_started_monotonic")
            if started is not None:
                elapsed = max(0.0, time.monotonic() - started)
                task["elapsed_seconds"] = round(elapsed)
                progress = float(task.get("progress") or 0)
                if task.get("status") == "running" and progress >= 3.0 and elapsed >= 1.0:
                    estimate = elapsed * max(0.0, 100.0 - progress) / max(progress, 0.1)
                    previous = task.get("eta_seconds")
                    previous_at = task.get("_eta_monotonic")
                    if previous is not None and previous_at is not None:
                        previous = max(0.0, previous - (time.monotonic() - previous_at))
                    task["eta_seconds"] = int(estimate if previous is None else previous * 0.65 + estimate * 0.35)
                    task["_eta_monotonic"] = time.monotonic()
                elif task.get("status") in {"completed", "error", "cancelled"}:
                    task["eta_seconds"] = 0
                    task["_eta_monotonic"] = time.monotonic()
            task["updated_at"] = datetime.now(timezone.utc).isoformat()

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self.lock:
            item = self.tasks.get(task_id)
            if item is None:
                return None
            started = item.get("_started_monotonic")
            if started is not None:
                now = time.monotonic()
                item["elapsed_seconds"] = round(max(0.0, now - started))
                eta_at = item.get("_eta_monotonic")
                if eta_at is not None and item.get("status") == "running":
                    item["eta_seconds"] = max(0, int((item.get("eta_seconds") or 0) - (now - eta_at)))
                    item["_eta_monotonic"] = now
            return {key: value for key, value in item.items() if not key.startswith("_")}

    def cancel(self, task_id: str) -> bool:
        with self.lock:
            context = self.contexts.get(task_id)
            task = self.tasks.get(task_id)
            if context is None or task is None or task.get("status") in {"completed", "error", "cancelled"}:
                return False
            context.cancel_event.set()
            queued = task.get("_started_monotonic") is None
            if queued:
                task["status"] = "cancelled"
                task["message"] = "Cancelled before starting"
                self.contexts.pop(task_id, None)
            else:
                task["status"] = "cancelling"
                task["message"] = "Stopping…"
        context.terminate_process()
        return True


    def shutdown(self, timeout: float = 6.0) -> None:
        """Stop active background work cleanly so indexers can flush checkpoints."""
        with self.lock:
            if self._shutdown:
                return
            self._shutdown = True
            active = list(self.contexts.items())
            for task_id, context in active:
                task = self.tasks.get(task_id)
                context.cancel_event.set()
                if task is not None:
                    queued = task.get("_started_monotonic") is None
                    task["status"] = "cancelled" if queued else "cancelling"
                    task["message"] = "Application is shutting down — saving state…"

        # Terminating FFprobe releases the indexer, whose exception path writes
        # the last partial index and its checkpoint to disk.
        for _task_id, context in active:
            context.terminate_process()

        with self.lock:
            for _ in self._threads:
                self._sequence += 1
                self._queue.put((float("inf"), self._sequence, None, None, None))

        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self._threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))


TASKS = TaskManager()
atexit.register(TASKS.shutdown)
