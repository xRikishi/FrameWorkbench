from __future__ import annotations

import queue
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable

from config import FRAME_ENGINE_WORKERS, FRAME_RAM_CACHE_MB


class FrameJobContext:
    def __init__(self):
        self.cancel_event = threading.Event()
        self._lock = threading.Lock()
        self._process = None

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancelled():
            raise InterruptedError("Frame request is no longer current")

    def register_process(self, process) -> None:
        with self._lock:
            self._process = process
            stop = self.cancelled()
        if stop and process.poll() is None:
            self._terminate(process)

    def clear_process(self, process) -> None:
        with self._lock:
            if self._process is process:
                self._process = None

    @staticmethod
    def _terminate(process) -> None:
        try:
            process.terminate()
            process.wait(timeout=1.0)
        except Exception:
            try:
                process.kill()
            except OSError:
                pass

    def cancel(self) -> None:
        self.cancel_event.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            self._terminate(process)


@dataclass(order=True)
class _WorkItem:
    priority: int
    sequence: int
    future: Future = field(compare=False)
    context: FrameJobContext = field(compare=False)
    callback: Callable[[FrameJobContext], Any] = field(compare=False)
    dedupe_key: str | None = field(compare=False, default=None)
    replace_group: str | None = field(compare=False, default=None)
    created_at: float = field(compare=False, default_factory=time.monotonic)


class FrameEngine:
    """Dedicated interactive lane plus a bounded background frame-worker lane."""

    def __init__(self, workers: int = FRAME_ENGINE_WORKERS):
        total_workers = max(1, workers)
        self._interactive_queue: queue.PriorityQueue[_WorkItem] = queue.PriorityQueue()
        self._background_queue: queue.PriorityQueue[_WorkItem] = queue.PriorityQueue()
        self._lock = threading.RLock()
        self._sequence = 0
        self._dedupe: dict[str, _WorkItem] = {}
        self._groups: dict[str, _WorkItem] = {}
        self._threads: list[threading.Thread] = []
        self._mixed_mode = total_workers == 1

        # When resources permit, reserve one worker exclusively for latency-sensitive
        # seek/preview requests. Long-running saves cannot occupy this lane.
        if total_workers == 1:
            worker = threading.Thread(target=self._worker, args=(None,), name="frame-engine-mixed", daemon=True)
            worker.start()
            self._threads.append(worker)
        else:
            interactive = threading.Thread(
                target=self._worker, args=(self._interactive_queue,),
                name="frame-engine-interactive", daemon=True,
            )
            interactive.start()
            self._threads.append(interactive)
            for index in range(total_workers - 1):
                worker = threading.Thread(
                    target=self._worker, args=(self._background_queue,),
                    name=f"frame-engine-background-{index + 1}", daemon=True,
                )
                worker.start()
                self._threads.append(worker)

    def submit(
        self,
        callback: Callable[[FrameJobContext], Any],
        *,
        priority: int = 10,
        dedupe_key: str | None = None,
        replace_group: str | None = None,
    ) -> Future:
        with self._lock:
            if dedupe_key:
                existing = self._dedupe.get(dedupe_key)
                if existing and not existing.future.done() and not existing.context.cancelled():
                    return existing.future
            if replace_group:
                previous = self._groups.get(replace_group)
                if previous and not previous.future.done():
                    previous.context.cancel()
                    if not previous.future.running():
                        previous.future.cancel()
            self._sequence += 1
            item = _WorkItem(
                priority=priority,
                sequence=self._sequence,
                future=Future(),
                context=FrameJobContext(),
                callback=callback,
                dedupe_key=dedupe_key,
                replace_group=replace_group,
            )
            if dedupe_key:
                self._dedupe[dedupe_key] = item
            if replace_group:
                self._groups[replace_group] = item
            if self._mixed_mode:
                target_queue = self._background_queue
            else:
                target_queue = self._interactive_queue if priority <= 0 else self._background_queue
            target_queue.put(item)
            return item.future

    def _worker(self, work_queue: queue.PriorityQueue | None) -> None:
        # The one-worker fallback services both queues by always checking the
        # interactive queue first, then blocking briefly on the background queue.
        while True:
            if work_queue is None:
                try:
                    item = self._interactive_queue.get_nowait()
                    active_queue = self._interactive_queue
                except queue.Empty:
                    try:
                        item = self._background_queue.get(timeout=0.05)
                        active_queue = self._background_queue
                    except queue.Empty:
                        continue
            else:
                item = work_queue.get()
                active_queue = work_queue
            try:
                if item.context.cancelled() or item.future.cancelled():
                    continue
                if not item.future.set_running_or_notify_cancel():
                    continue
                try:
                    item.context.check_cancelled()
                    result = item.callback(item.context)
                    item.context.check_cancelled()
                except BaseException as exc:
                    if not item.future.done():
                        item.future.set_exception(exc)
                else:
                    if not item.future.done():
                        item.future.set_result(result)
            finally:
                with self._lock:
                    if item.dedupe_key and self._dedupe.get(item.dedupe_key) is item:
                        self._dedupe.pop(item.dedupe_key, None)
                    if item.replace_group and self._groups.get(item.replace_group) is item:
                        self._groups.pop(item.replace_group, None)
                active_queue.task_done()


class ByteLRUCache:
    def __init__(self, max_bytes: int):
        self.max_bytes = max(1, max_bytes)
        self._bytes = 0
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def put(self, key: str, value: bytes) -> None:
        if len(value) > self.max_bytes:
            return
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self._bytes -= len(old)
            self._items[key] = value
            self._bytes += len(value)
            while self._bytes > self.max_bytes and self._items:
                _, removed = self._items.popitem(last=False)
                self._bytes -= len(removed)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0


FRAME_ENGINE = FrameEngine()
FRAME_BYTES_CACHE = ByteLRUCache(FRAME_RAM_CACHE_MB * 1024 * 1024)
