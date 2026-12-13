"""Exercise bounded triggered wind evidence without hardware."""
import json

from user.rtldavis_wind_sample_capture import WindSampleCapture
from user.rtldavis_wind_validation import IndexedGustShadow


def result(receiver=1.25, iss=2.0):
    return dict(receiver_mph=receiver, eligible_iss_mph=iss,
                recovered=True, coverage_proxy=True, archive_end=1000)


def record(stamp):
    return dict(timestamp_utc=stamp, monotonic=stamp,
                wind_speed_mph=1.25, sample_disposition="accepted")


def test_trigger_and_post_capture(tmp_path):
    capture = WindSampleCapture(tmp_path, post_seconds=5)
    capture.start()
    for stamp in range(100, 1001, 3):
        capture.observe(record(stamp))
    assert not capture.trigger(result(1.5625), [], now=1000)
    assert not capture.trigger(result(5.875, 6.000000000000001), [], now=1000)
    assert capture.trigger(result(), [{"index": 0}], now=1000)
    capture.observe(record(1003))
    capture.tick(1005)
    assert capture.close()
    files = list(tmp_path.glob("wind-sample-*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text())
    assert saved["pre_full_span"]
    assert len(saved["pre"]) == 301
    assert saved["post"] == [dict(record(1003), sequence=302)]
    assert saved["completion_reason"] == "post_window_complete"
    assert capture.counts["written"] == 1


def test_bounds_and_clock_reset(tmp_path):
    capture = WindSampleCapture(tmp_path, max_records=2, max_pending=1)
    for stamp in (100, 103, 106):
        capture.observe(record(stamp))
    assert len(capture.history) == 2
    assert capture.trigger(result(), [], now=106)
    assert not capture.trigger(result(), [], now=107)
    capture.observe(record(90))
    saved = capture.queue.get_nowait()
    assert saved["completion_reason"] == "clock_reset"
    assert not saved["pre_full_span"]
    assert capture.counts["clock_resets"] == 1
    assert capture.counts["dropped_captures"] == 1


def test_storage_limit_preserves_evidence(tmp_path):
    existing = tmp_path / "wind-sample-existing.json"
    existing.write_bytes(b"x" * 4096)
    capture = WindSampleCapture(tmp_path, max_bytes=4096, post_seconds=0)
    capture.start()
    capture.observe(record(1000))
    assert capture.trigger(result(), [], now=1000)
    assert capture.close()
    assert existing.read_bytes() == b"x" * 4096
    assert capture.counts["storage_refusals"] == 1


def test_shadow_returns_exact_disposition():
    shadow = IndexedGustShadow()
    assert shadow.observe(100, 100, speed=1.25) == "accepted"
    assert shadow.observe(103, 103, speed=float("nan")) == "invalid_wind_speed"
    assert shadow.observe(106, 106, speed=-1) == "invalid_wind_speed"
    assert shadow.observe(109, 109) == "no_wind_speed"
    assert shadow.observe(float("nan"), 112, speed=2) == "invalid_timestamp"
    assert list(shadow.samples) == [(100, 1.25)]


def test_shutdown_and_nonfinite_evidence(tmp_path):
    capture = WindSampleCapture(tmp_path)
    capture.start()
    row = record(1000)
    row["wind_speed_mph"] = float("nan")
    row["sample_disposition"] = "invalid_wind_speed"
    capture.observe(row)
    assert capture.trigger(result(), [], now=1000)
    assert capture.close()
    assert capture.close()
    capture.observe(record(1003))
    assert not capture.trigger(result(), [], now=1003)
    saved = json.loads(next(tmp_path.glob("wind-sample-*.json")).read_text())
    assert saved["completion_reason"] == "shutdown"
    assert saved["pre"][0]["wind_speed_mph"] is None
    assert saved["pre"][0]["wind_speed_mph_nonfinite"]
    assert saved["pre"][0]["sample_disposition"] == "invalid_wind_speed"
    assert saved["post"] == []
    assert capture.counts["written"] == 1


def test_overlapping_captures_independent(tmp_path):
    capture = WindSampleCapture(tmp_path, post_seconds=5)
    capture.observe(record(100))
    assert capture.trigger(result(), [], now=100)
    capture.observe(record(103))
    assert capture.trigger(result(), [], now=103)
    capture.observe(record(106))
    capture.tick(108)
    first = capture.queue.get_nowait()
    second = capture.queue.get_nowait()
    assert [r["sequence"] for r in first["post"]] == [2]
    assert [r["sequence"] for r in second["pre"]] == [1, 2]
    assert [r["sequence"] for r in second["post"]] == [3]


def test_rf_slot_snapshot_preserves_misses_and_deduplicates_boundary(tmp_path):
    capture = WindSampleCapture(tmp_path, post_seconds=5)
    capture.wind_transmitter = 7
    capture.observe_slot(dict(outcome="missed", monotonic=997,
                              transmitter=7, expected_visit_monotonic=996.8))
    capture.observe_slot(dict(outcome="accepted", monotonic=1000,
                              transmitter=7, expected_visit_monotonic=1000))
    capture.observe(record(1000))
    assert capture.trigger(result(), [], now=1000)
    capture.observe_slot(dict(outcome="timing_rejected", monotonic=1003,
                              transmitter=7, expected_visit_monotonic=1003.2))
    capture.observe_slot(dict(outcome="accepted", monotonic=1003.2,
                              transmitter=7, expected_visit_monotonic=1003.2))
    capture.tick(1005)
    saved = capture.queue.get_nowait()
    assert saved["schema_version"] == 2
    assert saved["wind_transmitter"] == 7
    assert [row["outcome"] for row in saved["rf_slots"]] == [
        "missed", "accepted", "timing_rejected", "accepted"]
    assert [row["sequence"] for row in saved["rf_slots"]] == [1, 2, 3, 4]
    assert saved["rf_slots"][0]["expected_visit_monotonic"] == 996.8


def test_rf_slot_history_is_bounded(tmp_path):
    capture = WindSampleCapture(tmp_path, max_records=2, post_seconds=0)
    for stamp in range(20):
        capture.observe_slot(dict(outcome="missed", monotonic=stamp,
                                  transmitter=7))
    assert len(capture.slot_history) == 8
    assert capture.trigger(result(), [], now=19)
    saved = capture.queue.get_nowait()
    assert saved["rf_slot_evictions_at_trigger"] == 12
    assert [row["sequence"] for row in saved["rf_slots"]] == list(range(13, 21))


def test_receiver_slot_observer_failure_is_isolated():
    from user.rtldavis_receiver import Receiver

    receiver = Receiver("US", [7])
    def fail(record):
        raise RuntimeError("observer failure")

    receiver.slot_observer = fail
    receiver._observe_slot("missed", 100, 7, 99.8)
