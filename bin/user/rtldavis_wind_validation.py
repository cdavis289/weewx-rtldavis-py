"""Passive wind history for future ISS gust comparison.

This module does not modify weather observations or write archive data.
All speeds are expressed in mph.
"""

from collections import deque
from datetime import datetime, timezone
import json
import logging
from math import isfinite
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic, time
from uuid import uuid4


def maximum_window_gap(samples, now, window_seconds):
    """Return the largest uncovered interval in a receiver window."""
    timestamps = [now - window_seconds]
    timestamps.extend(when for when, _ in samples)
    timestamps.append(now)

    return max(
        later - earlier
        for earlier, later in zip(
            timestamps, timestamps[1:])
    )


class WindHistory:
    """Maintain bounded receiver wind history and ISS gust reports."""

    def __init__(self, window_seconds=600, iss_max_age_seconds=120):
        self.window_seconds = float(window_seconds)
        self.iss_max_age_seconds = float(iss_max_age_seconds)
        if self.window_seconds <= 0 or self.iss_max_age_seconds <= 0:
            raise ValueError("Window and maximum ISS age must be positive")
        self.samples = deque()
        self.latest_iss = None
        self.last_timestamp = None

    def reset(self):
        """Discard history, including the previous ISS reference."""
        self.samples.clear()
        self.latest_iss = None
        self.last_timestamp = None

    def _advance(self, timestamp):
        now = float(timestamp)
        if not isfinite(now):
            raise ValueError("Timestamp must be finite")

        # A clock moving backward invalidates the rolling history.
        if self.last_timestamp is not None and now < self.last_timestamp:
            self.reset()

        self.last_timestamp = now
        cutoff = now - self.window_seconds

        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()

        return now

    def observe_wind(self, speed_mph, timestamp):
        """Record a decoded wind sample without changing its value."""
        now = self._advance(timestamp)

        if speed_mph is None:
            return

        speed = float(speed_mph)
        if not isfinite(speed) or speed < 0:
            return

        self.samples.append((now, speed))

    def observe_iss(self, gust_mph, timestamp, corrected_mph=None):
        """Record the latest independently reported ISS gust."""
        now = self._advance(timestamp)

        if gust_mph is None:
            return

        gust = float(gust_mph)
        if not isfinite(gust) or gust < 0:
            return

        corrected = None
        if corrected_mph is not None:
            value = float(corrected_mph)
            if isfinite(value) and value >= 0:
                corrected = value
        # Compare at the report timestamp rather than at a later log tick.
        rx_max = max((speed for _, speed in self.samples), default=None)
        self.latest_iss = (
            now, gust, corrected, rx_max, len(self.samples),
            now - self.samples[0][0] if self.samples else 0,
            maximum_window_gap(
                self.samples, now, self.window_seconds),
        )

    def receiver_peak_observations(self, timestamp, is_report=False):
        """Return peak identities and means for diagnostic-only capture.

        The earliest equal maximum is retained as the rolling peak identity.
        This method does not mutate history or the ISS report bundle.
        """
        now = float(timestamp)
        samples = [(when, speed) for when, speed in self.samples
                   if now - self.window_seconds <= when <= now]
        windows = [
            ('windGust5Rx', [sample for sample in samples
                             if sample[0] >= now - 300]),
            ('windGust10Rx', samples),
        ]
        if is_report:
            windows.append(('windGust10RxAtIss', samples))
        observations = []
        for source, window in windows:
            if window:
                origin, speed = max(window, key=lambda sample: sample[1])
                average = sum(value for _, value in window) / len(window)
                observations.append((source, origin, speed, average))
        return observations

    def snapshot(self, timestamp):
        """Return diagnostic measurements without advancing observation time."""
        now = float(timestamp)
        if not isfinite(now):
            raise ValueError("Timestamp must be finite")

        # Log ticks may run ahead of queued RF frames. Do not prune or
        # advance the observation clock here: a delayed ISS report still
        # needs the receiver samples from its own ten-minute window.
        samples = [
            (when, speed) for when, speed in self.samples
            if now - self.window_seconds <= when <= now
        ]
        five_minute = [
            speed for when, speed in samples
            if when >= now - 300
        ]
        ten_minute = [speed for _, speed in samples]

        # A historical snapshot cannot refer to a future ISS report.
        latest_iss = self.latest_iss
        if latest_iss is not None and latest_iss[0] > now:
            latest_iss = None
        iss_age = None if latest_iss is None else now - latest_iss[0]

        return {
            "timestamp": now,
            "rxWindGust5": max(five_minute) if five_minute else None,
            "rxWindGust10": max(ten_minute) if ten_minute else None,
            "rxSampleCount5": len(five_minute),
            "rxSampleCount10": len(ten_minute),
            "rxMaxGapSeconds": maximum_window_gap(
                samples, now, self.window_seconds),
            "rxLatestSampleAgeSeconds": (
                now - samples[-1][0] if samples else None
            ),
            "rxHistorySpanSeconds": (
                now - samples[0][0] if samples else 0
            ),
            "issWindGust10": (
                latest_iss[1] if latest_iss else None
            ),
            "issWindGust10Corrected": (
                latest_iss[2] if latest_iss else None
            ),
            "rxWindGust10AtIss": (
                latest_iss[3] if latest_iss else None
            ),
            "issRxSampleCount": latest_iss[4] if latest_iss else None,
            "issRxHistorySpanSeconds": latest_iss[5] if latest_iss else None,
            "issRxMaxGapSeconds": (
                latest_iss[6] if latest_iss else None
            ),
            "issAgeSeconds": iss_age,
            "issFresh": (
                iss_age is not None
                and iss_age <= self.iss_max_age_seconds
            ),
        }



class WindCapture:
    """Optional bounded, asynchronous wind observation capture.

    Capture files contain versioned JSON Lines records. The producer
    never performs filesystem operations or waits for queue capacity.
    """

    SCHEMA_VERSION = 1
    FOOTER_RESERVE = 1024

    def __init__(self, directory, duration_seconds=3600,
                 max_bytes=25 * 1024 * 1024, queue_size=1024):
        self.directory = Path(directory)
        self.duration_seconds = int(duration_seconds)
        self.max_bytes = int(max_bytes)
        self.queue_size = int(queue_size)

        if not 1 <= self.duration_seconds <= 86400:
            raise ValueError("Wind capture duration must be 1-86400 seconds")
        if self.max_bytes < 4096:
            raise ValueError("Wind capture byte limit must be at least 4096")
        if not 1 <= self.queue_size <= 65536:
            raise ValueError("Invalid wind capture queue size")

        self._queue = Queue(maxsize=self.queue_size)
        self._stop = Event()
        self._lock = Lock()
        self._thread = None
        self._deadline = None
        self.path = None
        self.sequence = 0
        self.written = 0
        self.dropped = 0
        self.write_failures = 0
        self.reason = None

    def start(self):
        """Start one bounded capture session."""
        if self._thread is not None:
            raise RuntimeError("Wind capture already started")

        self._deadline = monotonic() + self.duration_seconds
        self._thread = Thread(
            target=self._writer,
            name="rtldavis-wind-capture",
            daemon=True,
        )
        self._thread.start()

    def observe(self, observation):
        """Queue an observation without blocking on filesystem I/O."""
        with self._lock:
            if self._stop.is_set() or self._deadline is None:
                return False

            if monotonic() >= self._deadline:
                self.reason = self.reason or "duration"
                self._stop.set()
                return False

            self.sequence += 1

            record = dict(observation)
            record["kind"] = "observation"
            record["sequence"] = self.sequence

            try:
                self._queue.put_nowait(record)
            except Full:
                self.dropped += 1
                return False

            return True

    @staticmethod
    def _encode(record):
        return (
            json.dumps(
                record,
                allow_nan=False,
                separators=(",", ":"),
            ) + "\n"
        ).encode("utf-8")

    STOP_REASON_PRIORITY = {
        "complete": 0,
        "shutdown": 1,
        "duration": 2,
        "storage_limit": 3,
        "write_failure": 4,
    }

    def _request_stop(self, reason):
        """Stop capture while preserving the most significant reason."""
        with self._lock:
            current = self.STOP_REASON_PRIORITY.get(self.reason, -1)
            incoming = self.STOP_REASON_PRIORITY[reason]

            if incoming > current:
                self.reason = reason

            self._stop.set()

    def _writer(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)

            # Existing captures are retained. Refuse to exceed the
            # configured storage budget instead of deleting evidence.
            used = sum(
                path.stat().st_size
                for path in self.directory.glob("wind-*.jsonl")
                if path.is_file() and not path.is_symlink()
            )
            budget = self.max_bytes - used

            if budget < 4096:
                self._request_stop("storage_limit")
                return

            stamp = datetime.now(timezone.utc).strftime(
                "%Y%m%dT%H%M%SZ"
            )

            self.path = self.directory / (
                "wind-%s-%s.jsonl" % (stamp, uuid4().hex)
            )

            total = 0

            with self.path.open("xb") as stream:
                header = self._encode({
                    "kind": "header",
                    "schema_version": self.SCHEMA_VERSION,
                    "speed_units": "mph",
                    "timestamp_units": "seconds",
                    "started_utc": time(),
                    "duration_seconds": self.duration_seconds,
                    "queue_size": self.queue_size,
                })

                stream.write(header)
                total += len(header)
                stream.flush()

                while True:
                    if monotonic() >= self._deadline:
                        self._request_stop("duration")

                    if self._stop.is_set() and self._queue.empty():
                        break

                    try:
                        record = self._queue.get(timeout=0.2)
                    except Empty:
                        continue

                    encoded = self._encode(record)

                    if total + len(encoded) + self.FOOTER_RESERVE > budget:
                        self._request_stop("storage_limit")
                        break

                    stream.write(encoded)
                    stream.flush()
                    total += len(encoded)
                    self.written += 1

                self._request_stop("complete")

                footer = self._encode({
                    "kind": "footer",
                    "schema_version": self.SCHEMA_VERSION,
                    "reason": self.reason,
                    "finished_utc": time(),
                    "observations_seen": self.sequence,
                    "observations_written": self.written,
                    "observations_dropped": self.sequence - self.written,
                    "queue_drops": self.dropped,
                    "write_failures": self.write_failures,
                })

                stream.write(footer)
                stream.flush()

        except Exception:
            self.write_failures += 1
            self._request_stop("write_failure")
            logging.getLogger(__name__).exception(
                "Wind observation capture failed"
            )

        finally:
            self._request_stop("complete")
            logging.getLogger(__name__).info(
                "Wind capture finished: reason=%s seen=%d "
                "written=%d dropped=%d write_failures=%d",
                self.reason, self.sequence, self.written,
                self.sequence - self.written, self.write_failures,
            )

    def close(self, timeout=5):
        """Request shutdown and drain queued observations."""
        self._request_stop("shutdown")

        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()

        return True



# Preserve the Candidate 3 comparison qualification thresholds.
MIN_RECEIVER_SAMPLES = 180
MIN_RECEIVER_SPAN = 590
MAX_RECEIVER_SPAN = 600
MAX_RECEIVER_SAMPLE_AGE = 10
MAX_RECEIVER_GAP = 12


def valid_wind_speed(value):
    """Return whether a wind speed is finite and nonnegative."""
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and isfinite(value)
        and value >= 0
    )


def qualified_receiver_window(speed, samples, span):
    """Check receiver history coverage for a gust comparison."""
    return (
        valid_wind_speed(speed)
        and type(samples) is int
        and samples >= MIN_RECEIVER_SAMPLES
        and valid_wind_speed(span)
        and MIN_RECEIVER_SPAN <= span <= MAX_RECEIVER_SPAN
    )


def select_hybrid_gust(snapshot):
    """Select a diagnostic ten-minute gust without changing weather data.

    Fresh ISS observations use their report-aligned receiver window.
    Without a fresh ISS observation, a qualified current receiver
    window may provide the fallback.

    All speeds are in mph.
    """
    raw = snapshot.get("issWindGust10")
    corrected = snapshot.get("issWindGust10Corrected")
    aligned = snapshot.get("rxWindGust10AtIss")
    current = snapshot.get("rxWindGust10")

    iss_valid = (
        snapshot.get("issFresh") is True
        and valid_wind_speed(raw)
    )

    aligned_comparable = qualified_receiver_window(
        aligned,
        snapshot.get("issRxSampleCount"),
        snapshot.get("issRxHistorySpanSeconds"),
    )

    aligned_gap = snapshot.get("issRxMaxGapSeconds")

    aligned_valid = (
        aligned_comparable
        and valid_wind_speed(aligned_gap)
        and aligned_gap <= MAX_RECEIVER_GAP
    )

    latest_age = snapshot.get("rxLatestSampleAgeSeconds")

    current_valid = (
        qualified_receiver_window(
            current,
            snapshot.get("rxSampleCount10"),
            snapshot.get("rxHistorySpanSeconds"),
        )
        and valid_wind_speed(latest_age)
        and latest_age <= MAX_RECEIVER_SAMPLE_AGE
        and valid_wind_speed(snapshot.get("rxMaxGapSeconds"))
        and snapshot["rxMaxGapSeconds"] <= MAX_RECEIVER_GAP
    )

    result = {
        "selected_mph": None,
        "source": "unavailable",
        "reason": "no_valid_observation",
        "iss_valid": iss_valid,
        "aligned_receiver_valid": aligned_valid,
        "current_receiver_valid": current_valid,
        "comparison_qualified": iss_valid and aligned_comparable,
        "selection_qualified": iss_valid and aligned_valid,
        "raw_hybrid_mph": (
            max(raw, aligned)
            if iss_valid and aligned_comparable else None
        ),
        "corrected_hybrid_mph": (
            max(corrected, aligned)
            if (
                iss_valid and aligned_comparable
                and valid_wind_speed(corrected)
            ) else None
        ),
    }

    if iss_valid and aligned_valid:
        selected = max(raw, aligned)

        if raw > aligned:
            source = "iss"
        elif aligned > raw:
            source = "receiver"
        else:
            source = "equal"

        result.update({
            "selected_mph": selected,
            "source": source,
            "reason": "aligned_comparison",
            "comparison_qualified": True,
            "raw_hybrid_mph": selected,
            "corrected_hybrid_mph": (
                max(corrected, aligned)
                if valid_wind_speed(corrected) else None
            ),
        })

    elif iss_valid:
        result.update({
            "selected_mph": raw,
            "source": "iss",
            "reason": (
                "receiver_gap_unqualified"
                if aligned_comparable
                else "receiver_unqualified"
            ),
        })

    elif current_valid:
        result.update({
            "selected_mph": current,
            "source": "receiver",
            "reason": "iss_unavailable_or_stale",
        })

    return result


class IndexedGustShadow:
    """Bounded experimental archive attribution in mph and UTC seconds."""

    def __init__(self):
        self.samples = deque(maxlen=8192)
        self.reports = deque(maxlen=8192)
        self.last_timestamp = None
        self.last_monotonic = None
        self.last_archive = None
        self.coverage_start = None

    def observe(self, timestamp, monotonic_timestamp, speed=None,
                gust=None, index=None):
        """Store a decoded arrival and return its exact sample disposition."""
        if not isfinite(timestamp) or not isfinite(monotonic_timestamp):
            return "invalid_timestamp"
        if self.last_timestamp is not None and (
                timestamp < self.last_timestamp
                or monotonic_timestamp < self.last_monotonic
                or abs((timestamp - self.last_timestamp)
                       - (monotonic_timestamp - self.last_monotonic)) > 1):
            self.samples.clear()
            self.reports.clear()
            self.coverage_start = None
        self.last_timestamp = timestamp
        self.last_monotonic = monotonic_timestamp
        if self.coverage_start is None:
            self.coverage_start = timestamp
        disposition = "no_wind_speed" if speed is None else "invalid_wind_speed"
        if speed is not None and isfinite(speed) and speed >= 0:
            self.samples.append((timestamp, speed))
            disposition = "accepted"
        if gust is not None:
            self.reports.append((timestamp, gust, index))
        for history in (self.samples, self.reports):
            while history and history[0][0] < timestamp - 7200:
                history.popleft()
        return disposition

    def archive(self, end, interval, report_observer=None):
        """Compare only observations available by the archive cutoff."""
        if (not isfinite(end) or not isfinite(interval)
                or not 0 < interval <= 3600):
            raise ValueError("Unsupported indexed gust archive interval")
        if self.last_archive is not None and end <= self.last_archive:
            return None
        self.last_archive = end
        start = end - interval
        samples = [(t, speed) for t, speed in self.samples
                   if start < t <= end]
        receiver = max((speed for _, speed in samples), default=None)
        gap = maximum_window_gap(samples, end, interval)
        complete = (
            self.coverage_start is not None
            and self.coverage_start <= start + 4
            and len(samples) >= interval / 3 * 0.95
            and gap <= 12
        )
        counts = dict(eligible=0, historical=0, ambiguous=0, invalid=0)
        eligible = []
        for timestamp, gust, index in self.reports:
            if not start < timestamp <= end:
                continue
            if (type(index) is not int or not 0 <= index <= 9
                    or not isfinite(gust) or not 0 <= gust < 255):
                classification = "invalid"
                lower = upper = None
            else:
                upper = timestamp - index * 60
                lower = upper - 60
                if upper <= start:
                    classification = "historical"
                elif lower < start or upper > end:
                    classification = "ambiguous"
                else:
                    classification = "eligible"
                    eligible.append(gust)
            counts[classification] += 1
            if report_observer is not None:
                try:
                    report_observer(dict(
                        archive_end=end, interval_seconds=interval,
                        timestamp_utc=timestamp, gust_mph=gust, index=index,
                        occurrence_lower_utc=lower, occurrence_upper_utc=upper,
                        classification=classification))
                except Exception:
                    logging.getLogger(__name__).exception(
                        "Indexed gust report observer failed")
        iss = max(eligible, default=None)
        selected = receiver
        if receiver is not None and iss is not None:
            selected = max(receiver, iss)
        return dict(
            archive_end=end, interval_seconds=interval,
            receiver_mph=receiver, eligible_iss_mph=iss,
            indexed_mph=selected, samples=len(samples),
            max_gap_seconds=gap, coverage_proxy=complete,
            recovered=receiver is not None and selected > receiver,
            **counts)
