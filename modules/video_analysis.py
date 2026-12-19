from __future__ import annotations

import io
import json
import math
import os
import subprocess
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Iterator

from PIL import Image, ImageFilter, ImageStat

from config import ANALYSIS_DIR, FFMPEG_THREADS, MAX_ANALYSIS_DIMENSION
from modules.common import ensure_output_dir, reserve_output_path, which_or_raise
from modules.frame_extractor import extract_frame_at_time, extract_frames_batch
from modules.frame_index import build_index, index_is_ready, open_index
from modules.video_info import probe_video

MODES = {
    "quick": {"interval": 5.0, "min_gap": 2.0, "force_gap": 35.0, "max_per_minute": 5, "label": "Fast"},
    "balanced": {"interval": 2.0, "min_gap": 1.0, "force_gap": 20.0, "max_per_minute": 9, "label": "Balanced"},
    "full": {"interval": 0.0, "min_gap": 0.25, "force_gap": 10.0, "max_per_minute": 18, "label": "Full"},
}
GOALS = {"balanced", "motion", "diverse"}


def _iter_jpegs(stream, chunk_size: int = 65536) -> Iterator[bytes]:
    buffer = bytearray()
    start_marker, end_marker = b"\xff\xd8", b"\xff\xd9"
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        buffer.extend(chunk)
        while True:
            start = buffer.find(start_marker)
            if start < 0:
                if len(buffer) > 2:
                    del buffer[:-1]
                break
            if start:
                del buffer[:start]
            end = buffer.find(end_marker, 2)
            if end < 0:
                break
            end += 2
            yield bytes(buffer[:end])
            del buffer[:end]


def _features(jpeg: bytes) -> tuple[int, float, float, tuple[int, int, int]]:
    with Image.open(io.BytesIO(jpeg)) as image:
        gray = image.convert("L").resize((64, 36), Image.Resampling.BILINEAR)
        hash_image = gray.resize((9, 8), Image.Resampling.BILINEAR)
        px = list(hash_image.getdata())
        dhash = 0
        bit = 0
        for y in range(8):
            for x in range(8):
                if px[y * 9 + x] > px[y * 9 + x + 1]:
                    dhash |= 1 << bit
                bit += 1
        mean = ImageStat.Stat(gray).mean[0]
        color_probe = image.convert("RGB").resize((1, 1), Image.Resampling.BILINEAR)
        colors = tuple(int(value) for value in color_probe.getpixel((0, 0)))
        edge_deviation = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).stddev[0]
        brightness_penalty = abs(mean - 128.0) * 0.18
        score = max(0.0, edge_deviation - brightness_penalty)
        return dhash, mean, score, colors


def _hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def _color_distance(left: tuple, right: tuple) -> float:
    return sum(abs(a - b) for a, b in zip(left, right)) / 3.0


def _delta(left: dict, right: dict) -> float:
    return (
        _hamming(int(left["hash"]), int(right["hash"]))
        + abs(float(left["mean"]) - float(right["mean"])) / 8.0
        + _color_distance(left["colors"], right["colors"]) / 35.0
    )


def _evenly_spaced(items: list[dict], count: int) -> list[dict]:
    if len(items) <= count:
        return items
    if count <= 1:
        return [max(items, key=lambda item: item["score"])]
    selected = []
    used = set()
    for position in range(count):
        index = round(position * (len(items) - 1) / (count - 1))
        if index not in used:
            selected.append(items[index])
            used.add(index)
    return selected


def _deduplicate_candidates(chosen: list[dict], threshold: int = 5) -> list[dict]:
    deduped: list[dict] = []
    for sample in sorted(chosen, key=lambda item: item["timestamp"]):
        duplicate_at = None
        for idx in range(max(0, len(deduped) - 16), len(deduped)):
            prior = deduped[idx]
            if sample["timestamp"] - prior["timestamp"] > 45:
                continue
            if _hamming(int(sample["hash"]), int(prior["hash"])) <= threshold and _color_distance(sample["colors"], prior["colors"]) <= 8.0:
                duplicate_at = idx
                break
        if duplicate_at is None:
            deduped.append(sample)
        elif sample["score"] > deduped[duplicate_at]["score"]:
            deduped[duplicate_at] = sample
    return sorted(deduped, key=lambda item: item["timestamp"])


class _StreamingSelector:
    """Select useful samples online so full mode does not retain every frame in RAM."""
    def __init__(self, goal: str, settings: dict, sensitivity: int, frames_per_event: int):
        self.goal = goal
        self.settings = settings
        self.sensitivity = sensitivity
        self.frames_per_event = frames_per_event
        self.chosen: list[dict] = []
        self.previous: dict | None = None
        self.active_motion: list[dict] = []
        self.motion_events: list[list[dict]] = []
        self.last_active = -1e12
        self.best_sample: dict | None = None

    def feed(self, sample: dict) -> None:
        if self.best_sample is None or sample["score"] > self.best_sample["score"]:
            self.best_sample = sample
        if self.goal == "balanced":
            self._balanced(sample)
        elif self.goal == "diverse":
            self._diverse(sample)
        else:
            self._motion(sample)
        self.previous = sample

    def _balanced(self, sample: dict) -> None:
        threshold = max(3, 14 - self.sensitivity)
        min_gap = max(0.35, float(self.settings["min_gap"]) * (1.25 - self.sensitivity * 0.055))
        force_gap = float(self.settings["force_gap"])
        max_per_minute = int(self.settings["max_per_minute"] + self.sensitivity // 2)
        changed = self.previous is None or _delta(self.previous, sample) >= threshold
        last_ts = self.chosen[-1]["timestamp"] if self.chosen else -1e12
        if not self.chosen or (sample["timestamp"] - last_ts >= min_gap and (changed or sample["timestamp"] - last_ts >= force_gap)):
            recent = [i for i, item in enumerate(self.chosen) if sample["timestamp"] - item["timestamp"] < 60]
            if len(recent) >= max_per_minute:
                weakest = min(recent, key=lambda i: self.chosen[i]["score"])
                if sample["score"] > self.chosen[weakest]["score"]:
                    self.chosen.pop(weakest)
                    self.chosen.append(sample)
                    self.chosen.sort(key=lambda item: item["timestamp"])
            else:
                self.chosen.append(sample)

    def _diverse(self, sample: dict) -> None:
        distance_threshold = max(6.0, 18.0 - self.sensitivity * 1.2)
        max_per_minute = int(self.settings["max_per_minute"] + self.sensitivity)
        recent = [item for item in self.chosen if sample["timestamp"] - item["timestamp"] < 60]
        if not recent:
            self.chosen.append(sample)
            return
        nearest = min(_delta(sample, item) for item in recent[-max_per_minute:])
        enough_time = sample["timestamp"] - self.chosen[-1]["timestamp"] >= max(0.5, float(self.settings["min_gap"]) * 0.5)
        if nearest >= distance_threshold and enough_time:
            if len(recent) < max_per_minute:
                self.chosen.append(sample)
            else:
                weakest = min(recent, key=lambda item: item["score"])
                if sample["score"] > weakest["score"] * 1.10:
                    self.chosen.remove(weakest)
                    self.chosen.append(sample)

    def _finish_motion_group(self) -> None:
        if not self.active_motion:
            return
        group = self.active_motion
        chunk: list[dict] = []
        anchor = group[0]["timestamp"]
        for sample in group:
            if chunk and sample["timestamp"] - anchor > 6.0:
                self.motion_events.append(_evenly_spaced(chunk, self.frames_per_event))
                chunk = []
                anchor = sample["timestamp"]
            chunk.append(sample)
        if chunk:
            self.motion_events.append(_evenly_spaced(chunk, self.frames_per_event))
        self.active_motion = []

    def _motion(self, sample: dict) -> None:
        threshold = max(1.0, 5.3 - self.sensitivity * 0.65)
        delta = _delta(self.previous, sample) if self.previous is not None else 0.0
        if delta >= threshold:
            if self.active_motion and (sample["timestamp"] - self.last_active > 1.35 or sample["timestamp"] - self.active_motion[0]["timestamp"] > 6.0):
                self._finish_motion_group()
            if not self.active_motion and self.previous is not None:
                self.active_motion.append(self.previous)
            self.active_motion.append(sample)
            self.last_active = sample["timestamp"]
        elif self.active_motion and sample["timestamp"] - self.last_active > 1.35:
            self._finish_motion_group()

    def finish(self) -> list[dict]:
        if self.goal == "motion":
            self._finish_motion_group()
            # Cap the number of motion sequences per minute while preserving each selected sequence.
            by_minute: dict[int, list[list[dict]]] = {}
            for event in self.motion_events:
                if event:
                    minute = int(event[0]["timestamp"] // 60)
                    by_minute.setdefault(minute, []).append(event)
            max_events = max(1, (int(self.settings["max_per_minute"]) + self.sensitivity) // self.frames_per_event)
            kept_events = []
            for events in by_minute.values():
                events.sort(key=lambda event: sum(float(item["score"]) for item in event) / len(event), reverse=True)
                kept_events.extend(events[:max_events])
            chosen = [item for event in kept_events for item in event]
            # A static range still gets one representative frame.
            if not chosen and self.best_sample is not None:
                return [self.best_sample]
            # The same sample may have been retained at a range/event boundary.
            by_time = {round(item["timestamp"] * 1000): item for item in chosen}
            return sorted(by_time.values(), key=lambda item: item["timestamp"])
        if self.goal == "balanced":
            return _deduplicate_candidates(self.chosen, threshold=max(3, 8 - self.sensitivity // 2))
        return sorted(self.chosen, key=lambda item: item["timestamp"])

def _normalise_ranges(raw_ranges, duration: float) -> list[tuple[float, float]]:
    if not isinstance(raw_ranges, list) or not raw_ranges:
        return [(0.0, max(0.1, duration))]
    if len(raw_ranges) > 30:
        raise ValueError("You can specify up to 30 ranges")
    parsed: list[tuple[float, float]] = []
    for item in raw_ranges:
        if not isinstance(item, dict):
            raise ValueError("Invalid analysis range")
        try:
            start = max(0.0, float(item.get("start", 0)))
            end = min(float(duration), float(item.get("end", duration)))
        except (TypeError, ValueError):
            raise ValueError("Range time must be a number of seconds")
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            raise ValueError("The range end must be later than its start")
        parsed.append((start, end))
    parsed.sort()
    merged: list[list[float]] = []
    for start, end in parsed:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def save_analysis_frames(
    source: Path,
    result_doc: dict,
    frame_numbers: list[int] | None = None,
    context=None,
    timestamps: list[float] | None = None,
) -> list[dict]:
    """Save exact-index results in batches and time-derived results concurrently."""
    output_dir = ensure_output_dir()
    wanted = set(int(value) for value in frame_numbers) if frame_numbers is not None else None
    wanted_times = {round(float(value) * 1000) for value in timestamps} if timestamps is not None else None
    saved = [
        item for item in result_doc.get("results", [])
        if (wanted_times is not None and round(float(item["timestamp"]) * 1000) in wanted_times)
        or (wanted_times is None and (wanted is None or int(item["frame_number"]) in wanted))
    ]
    exact = bool(result_doc.get("exact_frame_numbers", True))
    saved.sort(key=(lambda item: int(item["frame_number"])) if exact else (lambda item: float(item["timestamp"])))
    todo = [item for item in saved if not (item.get("saved_path") and Path(item["saved_path"]).is_file())]
    result_path = ANALYSIS_DIR / f"{result_doc['job_id']}.json"
    if not todo:
        return saved

    frames = [int(item["frame_number"]) for item in todo]
    outputs = [
        reserve_output_path(
            f"{source.stem}_frame_{int(item['frame_number']):07d}" if exact
            else f"{source.stem}_at_{int(float(item['timestamp']) * 1000):012d}ms",
            "png", output_dir,
        )
        for item in todo
    ]

    def persist_progress(done: int, total: int) -> None:
        result_path.write_text(json.dumps(result_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        if context is not None:
            context.update(
                progress=86.0 + 13.0 * done / max(1, total),
                message=f"Saving frames: {done}/{total}",
                stage="Saving",
            )

    try:
        if exact:
            def on_progress(done: int, total: int) -> None:
                for index in range(min(done, len(todo))):
                    todo[index]["saved_path"] = str(outputs[index])
                persist_progress(done, total)

            extract_frames_batch(
                source, frames, outputs, output_format="png",
                cancellation=context.cancelled if context is not None else None,
                register_process=context.register_process if context is not None else None,
                clear_process=context.clear_process if context is not None else None,
                progress=on_progress,
            )
        else:
            # Time-derived candidates are independent. Each worker owns its own FFmpeg
            # process; TaskContext tracks a set of processes so cancellation stops all.
            max_workers = min(3, len(todo))
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="analysis-frame-save") as pool:
                future_map = {}
                for item, output in zip(todo, outputs):
                    if context is not None:
                        context.check_cancelled()
                    future = pool.submit(
                        extract_frame_at_time,
                        source,
                        float(item["timestamp"]),
                        output,
                        output_format="png",
                        cancellation=context.cancelled if context is not None else None,
                        register_process=context.register_process if context is not None else None,
                        clear_process=context.clear_process if context is not None else None,
                    )
                    future_map[future] = (item, output)
                done = 0
                for future in as_completed(future_map):
                    if context is not None:
                        context.check_cancelled()
                    item, output = future_map[future]
                    future.result()
                    item["saved_path"] = str(output)
                    done += 1
                    persist_progress(done, len(todo))
    except Exception:
        for target in outputs:
            if target.exists() and target.stat().st_size == 0:
                target.unlink(missing_ok=True)
        raise

    for item, output in zip(todo, outputs):
        if not item.get("saved_path") and output.is_file() and output.stat().st_size:
            item["saved_path"] = str(output)
    result_path.write_text(json.dumps(result_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return saved


def run_analysis(source: Path, mode: str, context, job_id: str, options: dict | None = None) -> dict:
    if mode not in MODES:
        raise ValueError("Unknown analysis mode")
    options = options or {}
    goal = str(options.get("goal", "balanced"))
    if goal not in GOALS:
        raise ValueError("Unknown frame selection goal")
    sensitivity = max(1, min(10, int(options.get("sensitivity", 6))))
    frames_per_event = max(3, min(7, int(options.get("frames_per_event", 5))))
    info = probe_video(source)
    duration = float(info.get("duration") or 0.0)
    ranges = _normalise_ranges(options.get("ranges"), duration)

    settings = dict(MODES[mode])
    custom_interval = options.get("sample_interval")
    if custom_interval not in (None, "", "auto"):
        try:
            settings["interval"] = max(0.1, min(30.0, float(custom_interval)))
        except (TypeError, ValueError):
            raise ValueError("Sampling interval must be between 0.1 and 30 seconds")
    elif goal == "motion" and mode != "full":
        settings["interval"] = 0.5 if mode == "quick" else 0.25
    elif goal == "diverse" and mode != "full":
        settings["interval"] = min(settings["interval"], 1.0)

    auto_save = bool(options.get("auto_save", True))
    needs_exact_index = mode == "full"
    context.update(
        progress=1,
        message="Checking the file and exact frame index…" if needs_exact_index else "Preparing timestamp-based samples…",
        stage="Preparing",
    )

    if needs_exact_index and not index_is_ready(source):
        estimate = max(1, int(duration * (info.get("fps") or 25)))

        def index_progress(count: int, message: str):
            pct = min(16.0, 2.0 + (count / estimate) * 14.0)
            context.update(progress=pct, message=message, stage="Frame indexing")

        build_index(
            source, progress=index_progress, cancelled=context.cancelled,
            register_process=context.register_process, clear_process=context.clear_process,
            wait_if_playing=context.wait_if_playing,
        )
    context.check_cancelled()

    interval = float(settings["interval"])
    expected_total = 0
    for start, end in ranges:
        expected_total += max(1, int((end - start) * (info.get("fps") or 25))) if mode == "full" else max(1, int((end - start) / interval) + 1)
    expected_total = max(1, expected_total)
    update_step = max(5, min(50, expected_total // 20 or 5))
    ffmpeg = which_or_raise("ffmpeg")
    selected: list[dict] = []
    scanned = 0

    index_context = open_index(source) if needs_exact_index else nullcontext(None)
    with index_context as index:
        for range_no, (range_start, range_end) in enumerate(ranges, start=1):
            selector = _StreamingSelector(goal, settings, sensitivity, frames_per_event)
            context.check_cancelled()
            if context.cancelled():
                raise InterruptedError("Task cancelled")
            command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", str(FFMPEG_THREADS)]
            if range_start > 0:
                command += ["-ss", f"{range_start:.6f}"]
            command += ["-i", str(source), "-t", f"{range_end - range_start:.6f}", "-map", "0:v:0", "-an", "-sn", "-dn"]
            if mode == "full":
                vf = f"scale='min({MAX_ANALYSIS_DIMENSION},iw)':-2:flags=fast_bilinear,format=yuvj420p"
            else:
                vf = f"fps=1/{interval:.6f},scale='min({MAX_ANALYSIS_DIMENSION},iw)':-2:flags=fast_bilinear,format=yuvj420p"
            command += ["-vf", vf, "-q:v", "5", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
            context.register_process(process)
            sample_no = 0
            index_start = index.nearest(range_start) if index is not None else 0
            if index is not None:
                while index_start + 1 < index.count and index.record(index_start)[0] < range_start:
                    index_start += 1
            try:
                assert process.stdout is not None
                for jpeg in _iter_jpegs(process.stdout):
                    context.check_cancelled()
                    context.wait_if_playing()
                    if mode == "full":
                        record_no = min(index.count - 1, index_start + sample_no)
                        timestamp = index.record(record_no)[0]
                    else:
                        timestamp = min(range_end, range_start + sample_no * interval)
                    dhash, mean, score, colors = _features(jpeg)
                    selector.feed({"timestamp": timestamp, "hash": dhash, "mean": mean, "colors": colors, "score": score, "range": range_no})
                    sample_no += 1
                    scanned += 1
                    if scanned % update_step == 0:
                        scan_pct = min(78.0, 17.0 + (scanned / expected_total) * 60.0)
                        context.update(
                            progress=scan_pct,
                            message=f"Range {range_no}/{len(ranges)}: processed {scanned:,} samples".replace(",", " "),
                            stage="Detecting changes",
                        )
                return_code = process.wait()
                if return_code != 0:
                    error = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
                    raise RuntimeError(error.strip()[-1200:] or "FFmpeg failed during analysis")
            finally:
                context.clear_process(process)
                if process.poll() is None:
                    process.terminate()
                    process.wait()
                if process.stdout:
                    process.stdout.close()
                if process.stderr:
                    process.stderr.close()
            selected.extend(selector.finish())

    context.check_cancelled()
    if scanned == 0:
        raise RuntimeError("Could not extract frames from the selected ranges")

    context.update(progress=80, message="Selecting frames and removing visual duplicates…", stage="Selection")
    selected = sorted(selected, key=lambda item: item["timestamp"])
    if not selected:
        # Very static clips still get one representative from the analysis samples.
        raise RuntimeError("No frames could be selected. Increase sensitivity or choose Balanced mode.")

    results: list[dict] = []
    if needs_exact_index:
        with open_index(source) as index:
            for position, candidate in enumerate(selected, start=1):
                context.check_cancelled()
                zero_based = index.nearest(float(candidate["timestamp"]))
                frame_number = zero_based + 1
                results.append({
                    "frame_number": frame_number,
                    "timestamp": index.record(zero_based)[0],
                    "exact_number": True,
                    "score": round(float(candidate["score"]), 3),
                    "saved_path": None,
                    "selected": True,
                })
                if position % 50 == 0:
                    context.update(progress=80 + (position / len(selected)) * 4, message=f"Frames prepared: {position}/{len(selected)}", stage="Building selection")
    else:
        fps = float(info.get("fps") or 0.0)
        first_timestamp = float(info.get("start_time") or 0.0)
        for position, candidate in enumerate(selected, start=1):
            context.check_cancelled()
            timestamp = max(0.0, float(candidate["timestamp"]))
            frame_number = max(1, round((timestamp - first_timestamp) * fps) + 1) if fps > 0 else position
            results.append({
                "frame_number": frame_number,
                "timestamp": timestamp,
                "exact_number": False,
                "score": round(float(candidate["score"]), 3),
                "saved_path": None,
                "selected": True,
            })
            if position % 50 == 0:
                context.update(progress=80 + (position / len(selected)) * 4, message=f"Frames prepared: {position}/{len(selected)}", stage="Building selection")

    # Collapse duplicate frame/time candidates from overlapping event ranges.
    unique: dict[int, dict] = {}
    for item in results:
        key = int(item["frame_number"]) if needs_exact_index else round(float(item["timestamp"]) * 1000)
        old = unique.get(key)
        if old is None or item["score"] > old["score"]:
            unique[key] = item
    results = sorted(unique.values(), key=lambda item: item["timestamp"])

    result_doc = {
        "job_id": job_id,
        "source": str(source),
        "source_name": source.name,
        "mode": mode,
        "mode_label": settings["label"],
        "goal": goal,
        "goal_label": {"balanced": "Balanced selection", "motion": "Motion sequence", "diverse": "Maximum visual diversity"}[goal],
        "sensitivity": sensitivity,
        "frames_per_event": frames_per_event,
        "ranges": [{"start": start, "end": end} for start, end in ranges],
        "sample_interval": None if mode == "full" else interval,
        "sample_count": scanned,
        "candidate_count": len(results),
        "exact_frame_numbers": needs_exact_index,
        "auto_saved": auto_save,
        "results": results,
    }
    result_path = ANALYSIS_DIR / f"{job_id}.json"
    result_path.write_text(json.dumps(result_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    if auto_save:
        context.update(progress=86, message=f"Saving {len(results)} full-resolution frames…", stage="Saving")
        saved = save_analysis_frames(source, result_doc, context=context)
        context.update(progress=99, message=f"Frames saved: {len(saved)}", stage="Saving")
    else:
        context.update(progress=99, message=f"Selection ready: {len(results)} frames. Awaiting review", stage="Preview")
    return {"job_id": job_id, "result_path": str(result_path), "candidate_count": len(results), "auto_saved": auto_save}


def read_results(job_id: str) -> dict | None:
    if not job_id or any(ch not in "0123456789abcdef" for ch in job_id.lower()):
        return None
    path = ANALYSIS_DIR / f"{job_id}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
