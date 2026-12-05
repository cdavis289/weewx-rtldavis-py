"""Regression tests for offline wind observation replay."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


TOOL = (
    Path(__file__).resolve().parents[1]
    / "tools/replay-wind-capture.py"
)

spec = importlib.util.spec_from_file_location(
    "wind_replay", TOOL)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


def observation(sequence, timestamp, speed, raw=None,
                corrected=None):
    return {
        "kind": "observation",
        "sequence": sequence,
        "monotonic": timestamp,
        "timestamp_utc": 1796429400 + timestamp,
        "wind_speed_mph": speed,
        "iss_gust_raw_mph": raw,
        "iss_gust_corrected_mph": corrected,
    }


def capture_records():
    header = {
        "kind": "header",
        "schema_version": 1,
        "speed_units": "mph",
        "timestamp_units": "seconds",
    }

    observations = []

    for index in range(201):
        timestamp = index * 3

        observations.append(observation(
            index + 1,
            timestamp,
            35 if timestamp == 300 else 5,
            raw=30 if timestamp == 600 else None,
            corrected=32 if timestamp == 600 else None,
        ))

    footer = {
        "kind": "footer",
        "schema_version": 1,
        "reason": "shutdown",
        "observations_seen": len(observations),
        "observations_written": len(observations),
        "observations_dropped": 0,
        "queue_drops": 0,
        "write_failures": 0,
    }

    return [header, *observations, footer]


def write_capture(tmp_path, records):
    path = tmp_path / "capture.jsonl"

    path.write_text(
        "".join(json.dumps(record) + "\n"
                for record in records)
    )

    return path


def test_valid_capture_and_replay(tmp_path):
    path = write_capture(tmp_path, capture_records())

    header, observations, footer = replay.load_capture(path)
    reports = replay.replay(observations)

    assert len(observations) == 201
    assert len(reports) == 1

    row = reports[0]

    assert row["qualified"]
    assert row["receiver_samples"] == 201
    assert row["receiver_span_seconds"] == 600
    assert row["receiver_at_iss_mph"] == 35
    assert row["raw_iss_mph"] == 30
    assert row["corrected_iss_mph"] == 32
    assert row["raw_hybrid_mph"] == 35
    assert row["corrected_hybrid_mph"] == 35
    assert row["raw_hybrid_source"] == "receiver"

    summary = replay.summarize(
        observations, reports, footer)

    assert summary["qualified_report_count"] == 1
    assert summary["peak_observed_wind_mph"] == 35

    assert (
        summary["comparisons"]["raw_iss_mph"]["mae_mph"]
        == 5
    )

    assert (
        summary["comparisons"]["corrected_iss_mph"]["mae_mph"]
        == 3
    )

    assert (
        summary["comparisons"]["raw_hybrid_mph"]["mae_mph"]
        == 0
    )


def test_insufficient_history_is_excluded():
    reports = replay.replay([
        observation(1, 100, 5),
        observation(2, 103, 10, raw=12, corrected=13),
    ])

    row = reports[0]

    assert not row["qualified"]
    assert row["raw_hybrid_mph"] is None
    assert row["corrected_hybrid_mph"] is None


def test_iss_dominant_hybrid():
    observations = capture_records()[1:-1]

    observations[-1]["iss_gust_raw_mph"] = 40

    row = replay.replay(observations)[0]

    assert row["qualified"]
    assert row["raw_hybrid_mph"] == 40
    assert row["raw_hybrid_source"] == "iss"


def test_rolling_peak_expiration():
    observations = capture_records()[1:-1]

    for timestamp in range(603, 904, 3):
        observations.append(observation(
            len(observations) + 1,
            timestamp,
            5,
            raw=5 if timestamp == 903 else None,
            corrected=5 if timestamp == 903 else None,
        ))

    reports = replay.replay(observations)

    assert len(reports) == 2
    assert reports[0]["receiver_at_iss_mph"] == 35
    assert reports[1]["qualified"]
    assert reports[1]["receiver_at_iss_mph"] == 5
    assert reports[1]["raw_hybrid_source"] == "equal"


def test_missing_footer_is_rejected(tmp_path):
    path = write_capture(
        tmp_path, capture_records()[:-1])

    with pytest.raises(ValueError, match="Incomplete"):
        replay.load_capture(path)


def test_sequence_gap_is_rejected(tmp_path):
    records = capture_records()
    del records[10]

    path = write_capture(tmp_path, records)

    with pytest.raises(ValueError, match="Sequence gap"):
        replay.load_capture(path)


def test_dropped_observations_are_rejected(tmp_path):
    records = capture_records()

    records[-1]["observations_seen"] += 1
    records[-1]["observations_dropped"] = 1
    records[-1]["queue_drops"] = 1

    path = write_capture(tmp_path, records)

    with pytest.raises(ValueError, match="lost observations"):
        replay.load_capture(path)


def test_clock_rollback_is_rejected(tmp_path):
    records = capture_records()
    records[10]["monotonic"] = 1

    path = write_capture(tmp_path, records)

    with pytest.raises(ValueError, match="clock moved backward"):
        replay.load_capture(path)


@pytest.mark.parametrize(
    "value", [-1, float("nan"), float("inf"), True])
def test_invalid_speed_is_rejected(tmp_path, value):
    records = capture_records()
    records[5]["wind_speed_mph"] = value

    path = write_capture(tmp_path, records)

    with pytest.raises(ValueError, match="Invalid wind_speed"):
        replay.load_capture(path)


def test_unsupported_schema_is_rejected(tmp_path):
    records = capture_records()
    records[0]["schema_version"] = 999

    path = write_capture(tmp_path, records)

    with pytest.raises(ValueError, match="Unsupported capture"):
        replay.load_capture(path)


def test_storage_limited_capture_is_rejected(tmp_path):
    records = capture_records()
    records[-1]["reason"] = "storage_limit"

    path = write_capture(tmp_path, records)

    with pytest.raises(ValueError, match="ended unexpectedly"):
        replay.load_capture(path)


def test_cli_preserves_existing_output(tmp_path):
    path = write_capture(tmp_path, capture_records())

    output = tmp_path / "existing.json"
    output.write_text("preserve")

    result = subprocess.run([
        sys.executable,
        str(TOOL),
        str(path),
        "--output",
        str(output),
    ], capture_output=True, text=True)

    assert result.returncode == 1
    assert output.read_text() == "preserve"


def test_cli_writes_detailed_results(tmp_path):
    path = write_capture(tmp_path, capture_records())
    output = tmp_path / "results.json"

    result = subprocess.run([
        sys.executable,
        str(TOOL),
        str(path),
        "--output",
        str(output),
    ], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr

    summary = json.loads(result.stdout)
    detailed = json.loads(output.read_text())

    assert summary["qualified_report_count"] == 1
    assert detailed["summary"] == summary
    assert detailed["reports"][0]["raw_hybrid_mph"] == 35
