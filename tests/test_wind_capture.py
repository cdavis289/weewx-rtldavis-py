"""Tests for optional asynchronous wind observation capture."""

import json
from time import monotonic, sleep

from user.rtldavis_wind_validation import WindCapture
from test_wind_validation_driver import make_driver, make_frame


def records(capture):
    return [
        json.loads(line)
        for line in capture.path.read_text().splitlines()
    ]


def test_capture_round_trip(tmp_path):
    capture = WindCapture(tmp_path)
    capture.start()

    for index in range(20):
        assert capture.observe({
            "monotonic": index * 3,
            "wind_speed_mph": index / 2,
        })

    assert capture.close()

    result = records(capture)

    assert result[0]["kind"] == "header"
    assert result[0]["schema_version"] == 1
    assert result[0]["speed_units"] == "mph"
    assert len(result) == 22
    assert result[-1]["kind"] == "footer"
    assert result[-1]["observations_written"] == 20
    assert result[-1]["observations_dropped"] == 0

    assert [
        record["sequence"] for record in result[1:-1]
    ] == list(range(1, 21))


def test_capture_stops_after_close(tmp_path):
    capture = WindCapture(tmp_path)
    capture.start()

    assert capture.observe({"wind_speed_mph": 10})
    assert capture.close()
    assert not capture.observe({"wind_speed_mph": 20})

    assert records(capture)[-1]["observations_written"] == 1


def test_capture_duration_expires(tmp_path):
    capture = WindCapture(tmp_path, duration_seconds=1)
    capture.start()

    assert capture.observe({"wind_speed_mph": 10})

    deadline = monotonic() + 5

    while capture._thread.is_alive() and monotonic() < deadline:
        sleep(0.05)

    assert not capture._thread.is_alive()
    assert not capture.observe({"wind_speed_mph": 20})
    assert records(capture)[-1]["reason"] == "duration"


def test_storage_budget_is_bounded(tmp_path):
    capture = WindCapture(tmp_path, max_bytes=4096)
    capture.start()

    for index in range(100):
        capture.observe({
            "wind_speed_mph": index,
            "payload": "a" * 512,
        })

    assert capture.close()

    result = records(capture)

    assert capture.path.stat().st_size <= 4096
    assert result[-1]["observations_dropped"] > 0
    assert result[-1]["observations_seen"] == capture.sequence


def test_existing_capture_is_preserved(tmp_path):
    existing = tmp_path / "wind-existing.jsonl"
    existing.write_bytes(b"x" * 4096)

    capture = WindCapture(tmp_path, max_bytes=4096)
    capture.start()

    assert capture.close()

    assert existing.read_bytes() == b"x" * 4096
    assert capture.path is None
    assert capture.reason == "storage_limit"


def test_unwritable_capture_path(tmp_path):
    invalid = tmp_path / "not-a-directory"
    invalid.write_text("preserve")

    capture = WindCapture(invalid)
    capture.start()

    assert capture.close()

    assert capture.write_failures == 1
    assert not capture.observe({"wind_speed_mph": 10})
    assert invalid.read_text() == "preserve"


def test_capture_disabled_by_default(monkeypatch):
    driver = make_driver(monkeypatch)
    assert driver._wind_capture is None


def test_capture_preserves_driver_packet(monkeypatch, tmp_path):
    baseline = make_driver(monkeypatch)
    driver = make_driver(monkeypatch)

    capture = WindCapture(tmp_path)
    capture.start()
    driver._wind_capture = capture

    try:
        frame = make_frame(9, 7, monotonic(), gust=30)

        from user import rtldavis as rtl

        # Freeze the driver's clock projection only during packet comparison.
        # Restore real clocks before waiting for the asynchronous writer.
        with monkeypatch.context() as clock:
            clock.setattr(rtl.time, 'time', lambda: 1700000200.25)
            clock.setattr(rtl.time, 'monotonic', lambda: frame.time + 0.25)
            expected = baseline._frame_to_packet(frame)
            actual = driver._frame_to_packet(frame)

        assert actual == expected

    finally:
        assert capture.close()

    result = records(capture)
    observation = result[1]

    assert observation["kind"] == "observation"
    assert observation["message_type"] == 9
    assert observation["iss_gust_raw_mph"] == 30
    assert observation["wind_speed_mph"] is not None
    assert observation["payload"] == frame.payload.hex()
    assert observation["timestamp_utc"] == actual["dateTime"] == 1700000200.0


def test_storage_limit_overrides_shutdown(tmp_path):
    capture = WindCapture(tmp_path)

    capture._request_stop("shutdown")
    capture._request_stop("storage_limit")

    assert capture.reason == "storage_limit"


def test_shutdown_does_not_override_storage_limit(tmp_path):
    capture = WindCapture(tmp_path)

    capture._request_stop("storage_limit")
    capture._request_stop("shutdown")

    assert capture.reason == "storage_limit"


def test_write_failure_has_highest_priority(tmp_path):
    capture = WindCapture(tmp_path)

    capture._request_stop("shutdown")
    capture._request_stop("storage_limit")
    capture._request_stop("write_failure")
    capture._request_stop("complete")

    assert capture.reason == "write_failure"


def test_duration_overrides_routine_shutdown(tmp_path):
    capture = WindCapture(tmp_path)

    capture._request_stop("shutdown")
    capture._request_stop("duration")
    capture._request_stop("complete")

    assert capture.reason == "duration"


def test_full_queue_does_not_block_producer(monkeypatch, tmp_path):
    from threading import Event

    entered = Event()
    release = Event()
    original = WindCapture._writer

    def delayed_writer(self):
        entered.set()
        if release.wait(5):
            original(self)

    monkeypatch.setattr(WindCapture, "_writer", delayed_writer)

    capture = WindCapture(tmp_path, queue_size=2)
    capture.start()

    try:
        assert entered.wait(2)

        assert capture.observe({"wind_speed_mph": 10})
        assert capture.observe({"wind_speed_mph": 20})

        # The writer is blocked and the queue is full.
        # Additional observations must be rejected immediately.
        assert not capture.observe({"wind_speed_mph": 30})
        assert not capture.observe({"wind_speed_mph": 40})

        assert capture.sequence == 4
        assert capture.dropped == 2

    finally:
        release.set()
        assert capture.close()

    result = records(capture)
    footer = result[-1]

    assert footer["observations_seen"] == 4
    assert footer["observations_written"] == 2
    assert footer["observations_dropped"] == 2
    assert footer["queue_drops"] == 2


def test_driver_capture_configuration(monkeypatch, tmp_path):
    from user import rtldavis as rtl
    from user import rtldavis_receiver

    monkeypatch.setattr(
        rtldavis_receiver.Radio, "start", lambda self: None
    )
    monkeypatch.setattr(
        rtldavis_receiver.Radio, "stop", lambda self: None
    )

    driver = rtl.RtldavisDriver(None, {
        "Rtldavis": {
            "wind_capture_enabled": "true",
            "wind_capture_path": str(tmp_path),
            "wind_capture_duration_seconds": "120",
            "wind_capture_max_bytes": "65536",
            "wind_capture_queue_size": "32",
        }
    })

    capture = driver._wind_capture

    try:
        assert capture is not None
        assert capture.duration_seconds == 120
        assert capture.max_bytes == 65536
        assert capture.queue_size == 32

        # Capture must not require archive diagnostics.
        assert driver._wind_history is None

        frame = make_frame(9, 7, monotonic(), gust=30)
        driver._frame_to_packet(frame)

    finally:
        driver.closePort()

    assert not capture._thread.is_alive()

    result = records(capture)

    assert result[-1]["reason"] == "shutdown"
    assert result[-1]["observations_written"] == 1
    assert result[-1]["observations_dropped"] == 0


def test_capture_respects_wind_channel(monkeypatch, tmp_path):
    driver = make_driver(monkeypatch)

    driver.channels["anemometer"] = 2
    driver.channels["wind_channel"] = 2

    capture = WindCapture(tmp_path)
    capture.start()
    driver._wind_capture = capture

    try:
        now = monotonic()

        driver._frame_to_packet(
            make_frame(8, 30, now, channel=1)
        )

        driver._frame_to_packet(
            make_frame(9, 7, now + 3, channel=2, gust=25)
        )

    finally:
        assert capture.close()

    result = records(capture)

    assert result[-1]["observations_written"] == 1
    assert result[1]["iss_gust_raw_mph"] == 25


def test_capture_failure_preserves_weather_output(
        monkeypatch, tmp_path):
    baseline = make_driver(monkeypatch)
    driver = make_driver(monkeypatch)

    invalid = tmp_path / "not-a-directory"
    invalid.write_text("preserve")

    capture = WindCapture(invalid)
    capture.start()
    assert capture.close()
    driver._wind_capture = capture

    from user import rtldavis as rtl

    frame = make_frame(9, 7, monotonic(), gust=30)
    monkeypatch.setattr(rtl.time, 'time', lambda: 1700000200.25)
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: frame.time + 0.25)

    assert driver._frame_to_packet(frame) == \
        baseline._frame_to_packet(frame)

    assert capture.write_failures == 1


def test_invalid_capture_configuration(tmp_path):
    import pytest

    for options in (
        {"duration_seconds": 0},
        {"duration_seconds": 86401},
        {"max_bytes": 4095},
        {"queue_size": 0},
        {"queue_size": 65537},
    ):
        with pytest.raises(ValueError):
            WindCapture(tmp_path, **options)
