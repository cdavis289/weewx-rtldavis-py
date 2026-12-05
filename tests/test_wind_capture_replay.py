"""End-to-end driver capture and offline replay tests."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from time import monotonic

import pytest

from user.rtldavis_wind_validation import (
    WindCapture,
    WindHistory,
    select_hybrid_gust,
)
from test_wind_validation_driver import make_driver, make_frame


TOOL = (
    Path(__file__).resolve().parents[1]
    / "tools/replay-wind-capture.py"
)

spec = importlib.util.spec_from_file_location(
    "wind_capture_replay_tool", TOOL)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


def test_driver_capture_replays_successfully(
        monkeypatch, tmp_path):
    driver = make_driver(monkeypatch, enabled=True)
    capture = WindCapture(tmp_path)
    capture.start()
    driver._wind_capture = capture

    # Use deterministic synthetic timestamps independent of
    # runner uptime and the host monotonic clock origin.
    start = 1000.0
    online = None

    try:
        for index in range(201):
            timestamp = start + index * 3
            speed = 35 if index == 100 else 5

            if index == 200:
                frame = make_frame(
                    9, speed, timestamp, gust=30)
            else:
                frame = make_frame(
                    8, speed, timestamp)

            driver._frame_to_packet(frame)

        online = select_hybrid_gust(
            driver._wind_history.snapshot(start + 600))

    finally:
        assert capture.close()

    header, observations, footer = replay.load_capture(
        capture.path)

    assert header["schema_version"] == 1
    assert len(observations) == 201
    assert footer["observations_dropped"] == 0
    assert footer["write_failures"] == 0

    reports = replay.replay(observations)

    assert len(reports) == 1

    row = reports[0]

    assert row["qualified"]
    assert row["selection_qualified"]

    assert row["selected_hybrid_mph"] == pytest.approx(
        online["selected_mph"])

    assert row["selected_hybrid_source"] == online["source"]

    assert row["raw_hybrid_mph"] == pytest.approx(
        online["raw_hybrid_mph"])

    assert row["corrected_hybrid_mph"] == pytest.approx(
        online["corrected_hybrid_mph"])

    assert row["receiver_samples"] == 201
    assert row["receiver_max_gap_seconds"] == pytest.approx(3)

    output = tmp_path / "comparison.json"

    result = subprocess.run([
        sys.executable,
        str(TOOL),
        str(capture.path),
        "--output",
        str(output),
    ], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr

    summary = json.loads(result.stdout)
    detailed = json.loads(output.read_text())

    assert summary["observation_count"] == 201
    assert summary["qualified_report_count"] == 1
    assert summary["strictly_qualified_report_count"] == 1
    assert summary["gap_excluded_report_count"] == 0

    assert detailed["summary"] == summary


def test_replay_distinguishes_strict_coverage():
    observations = []
    history = WindHistory()

    for timestamp in range(0, 601, 3):
        if 300 < timestamp < 330:
            continue

        speed = 35

        history.observe_wind(speed, timestamp)

        observations.append({
            "sequence": len(observations) + 1,
            "monotonic": timestamp,
            "timestamp_utc": 1796429400 + timestamp,
            "wind_speed_mph": speed,
            "iss_gust_raw_mph": (
                30 if timestamp == 600 else None),
            "iss_gust_corrected_mph": (
                32 if timestamp == 600 else None),
        })

    history.observe_iss(30, 600, corrected_mph=32)

    online = select_hybrid_gust(history.snapshot(600))

    reports = replay.replay(observations)
    row = reports[0]

    assert row["qualified"]
    assert not row["selection_qualified"]
    assert row["receiver_max_gap_seconds"] == 30

    # Historical comparison remains available.
    assert row["raw_hybrid_mph"] == 35
    assert row["raw_hybrid_source"] == "receiver"

    # Strict live selection rejects the incomplete window.
    assert row["selected_hybrid_mph"] == 30
    assert row["selected_hybrid_source"] == "iss"

    assert row["selection_reason"] == (
        "receiver_gap_unqualified"
    )

    assert row["selected_hybrid_mph"] == online["selected_mph"]

    summary = replay.summarize(
        observations,
        reports,
        {"reason": "shutdown"},
    )

    assert summary["qualified_report_count"] == 1
    assert summary["strictly_qualified_report_count"] == 0
    assert summary["gap_excluded_report_count"] == 1
