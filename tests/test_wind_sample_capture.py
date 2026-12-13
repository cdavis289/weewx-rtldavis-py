"""Exercise bounded triggered wind evidence without hardware."""
import json

from user.rtldavis_wind_sample_capture import WindSampleCapture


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
    assert saved["post"] == [record(1003)]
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
