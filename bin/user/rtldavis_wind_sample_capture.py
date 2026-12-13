"""Bounded diagnostic-only wind evidence around unexplained indexed uplifts."""
from collections import deque
from datetime import datetime, timezone
import json
import logging
from math import floor, isclose, isfinite
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

log = logging.getLogger(__name__)


class WindSampleCapture:
    """Retain decoded frame evidence; persist bounded triggered snapshots off-loop."""

    def __init__(self, directory, history_seconds=900, max_records=1024,
                 post_seconds=300, max_bytes=25 * 1024 * 1024, max_pending=4):
        self.directory = Path(directory)
        self.history_seconds = int(history_seconds)
        self.max_records = int(max_records)
        self.post_seconds = int(post_seconds)
        self.max_bytes = int(max_bytes)
        self.max_pending = int(max_pending)
        if not (900 <= self.history_seconds <= 7200
                and 1 <= self.max_records <= 8192
                and 0 <= self.post_seconds <= 600
                and self.max_bytes >= 4096
                and 1 <= self.max_pending <= 16):
            raise ValueError("Invalid wind sample capture limits")
        self.history = deque(maxlen=self.max_records)
        # RF producer and archive consumer run on different threads.
        # Only immutable copies of bounded slot records cross this lock.
        self.slot_lock = Lock()
        self.slot_history = deque(maxlen=self.max_records * 4)
        self.slot_sequence = 0
        self.slot_evictions = 0
        self.wind_transmitter = None
        self.pending = []
        self.queue = Queue(maxsize=self.max_pending)
        self.stop = Event()
        self.thread = None
        self.last = None
        self.history_start = None
        self.history_evictions = 0
        self.sequence = 0
        self.closed = False
        self.counts = dict(triggers=0, written=0, dropped_captures=0,
                           write_failures=0, storage_refusals=0, clock_resets=0)

    def start(self):
        if self.thread is not None or self.closed:
            raise RuntimeError("Wind sample capture already started or closed")
        self.thread = Thread(target=self._writer, daemon=True,
                             name="rtldavis-wind-sample-capture")
        self.thread.start()

    def observe_slot(self, record):
        """Record receiver decisions without touching archive-owned state."""
        if self.closed:
            return
        stamp = record["monotonic"]
        if not isfinite(stamp):
            return
        with self.slot_lock:
            self.slot_sequence += 1
            if len(self.slot_history) == self.slot_history.maxlen:
                self.slot_evictions += 1
            self.slot_history.append(dict(record, sequence=self.slot_sequence))

    def _slot_snapshot(self, lower, upper):
        with self.slot_lock:
            rows = [row for row in self.slot_history
                    if lower <= row["monotonic"] <= upper]
            return rows, self.slot_evictions

    def _submit(self, capture, reason):
        post, evictions = self._slot_snapshot(
            capture["trigger_monotonic"],
            capture["trigger_monotonic"] + self.post_seconds)
        # Trigger-boundary events may appear in both snapshots. Deduplicate
        # by receiver event sequence, not by timestamps or payloads.
        merged = {row["sequence"]: row for row in capture.pop("rf_slots_pre")}
        merged.update((row["sequence"], row) for row in post)
        capture["rf_slots"] = sorted(merged.values(), key=lambda row: row["sequence"])
        capture["rf_slot_evictions_at_completion"] = evictions
        capture["completion_reason"] = reason
        try:
            self.queue.put_nowait(capture)
        except Full:
            self.counts["dropped_captures"] += 1

    def tick(self, now=None):
        """Finalize expired captures even when no frames arrive."""
        now = monotonic() if now is None else now
        remaining = []
        for deadline, capture in self.pending:
            if now >= deadline:
                self._submit(capture, "post_window_complete")
            else:
                remaining.append((deadline, capture))
        self.pending = remaining

    def observe(self, record):
        """Observe every decoded frame, even if it has no wind sample."""
        if self.closed:
            return
        stamp, mono = record["timestamp_utc"], record["monotonic"]
        if not isfinite(stamp) or not isfinite(mono):
            return
        if self.last is not None:
            old_stamp, old_mono = self.last
            if (stamp < old_stamp or mono < old_mono
                    or abs((stamp - old_stamp) - (mono - old_mono)) > 1):
                for _, capture in self.pending:
                    self._submit(capture, "clock_reset")
                self.pending.clear()
                self.history.clear()
                self.history_start = None
                self.counts["clock_resets"] += 1
        self.tick(mono)
        self.last = stamp, mono
        if self.history_start is None:
            self.history_start = mono
        while self.history and self.history[0]["monotonic"] < mono - self.history_seconds:
            self.history.popleft()
        if len(self.history) == self.max_records:
            self.history_evictions += 1
        self.sequence += 1
        record = dict(record, sequence=self.sequence)
        for key in ("wind_speed_mph", "iss_gust_mph", "frequency_offset_hz"):
            value = record.get(key)
            if value is not None and not isfinite(value):
                record[key] = None
                record[key + "_nonfinite"] = True
        self.history.append(record)
        for _, capture in self.pending:
            if len(capture["post"]) < self.max_records:
                capture["post"].append(record)
            else:
                capture["post_truncated"] = True

    def trigger(self, result, reports, now=None):
        """Capture only qualified uplifts incompatible with half-up rounding."""
        if self.closed:
            return False
        receiver, iss = result["receiver_mph"], result["eligible_iss_mph"]
        if (not result["coverage_proxy"] or not result["recovered"]
                or receiver is None or iss is None
                or isclose(floor(receiver + 0.5), iss, rel_tol=0.0, abs_tol=1e-9)):
            return False
        now = monotonic() if now is None else now
        self.tick(now)
        self.counts["triggers"] += 1
        if len(self.pending) >= self.max_pending:
            self.counts["dropped_captures"] += 1
            return False
        history = [row for row in self.history
                   if now - self.history_seconds <= row["monotonic"] <= now]
        slots, slot_evictions = self._slot_snapshot(now - self.history_seconds, now)
        capture = dict(schema_version=2, trigger=dict(result), reports=list(reports),
                       wind_transmitter=self.wind_transmitter,
                       rf_slots_pre=slots, rf_slot_evictions_at_trigger=slot_evictions,
                       trigger_monotonic=now,
                       history_seconds=self.history_seconds,
                       post_seconds=self.post_seconds, pre=history, post=[],
                       pre_full_span=bool(history and self.history_start is not None
                                          and self.history_start <= now - self.history_seconds
                                          and history[0]["monotonic"] <= now - self.history_seconds + 4),
                       history_evictions=self.history_evictions,
                       post_truncated=False)
        self.pending.append((now + self.post_seconds, capture))
        self.tick(now)
        return True

    def _writer(self):
        while not self.stop.is_set() or not self.queue.empty():
            try:
                capture = self.queue.get(timeout=0.2)
            except Empty:
                continue
            try:
                payload = json.dumps(capture, allow_nan=False, separators=(",", ":")).encode()
                self.directory.mkdir(parents=True, exist_ok=True)
                used = sum(p.stat().st_size for p in self.directory.glob("wind-sample-*.json")
                           if p.is_file() and not p.is_symlink())
                if used + len(payload) > self.max_bytes:
                    self.counts["storage_refusals"] += 1
                    continue
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                path = self.directory / ("wind-sample-%s-%s.json" % (stamp, uuid4().hex))
                temporary = path.with_suffix(".tmp")
                try:
                    with temporary.open("xb") as stream:
                        stream.write(payload)
                    temporary.rename(path)
                finally:
                    temporary.unlink(missing_ok=True)
                self.counts["written"] += 1
                log.info("Wind sample capture saved: %s", path)
            except Exception:
                self.counts["write_failures"] += 1
                log.exception("Wind sample capture persistence failed")

    def close(self, timeout=5):
        self.closed = True
        for _, capture in self.pending:
            self._submit(capture, "shutdown")
        self.pending.clear()
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout)
            return not self.thread.is_alive()
        return True
