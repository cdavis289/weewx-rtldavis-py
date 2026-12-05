"""Replay captured wind observations without hardware or WeeWX services."""

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "bin")
)

from user.rtldavis_wind_validation import WindHistory


MIN_RECEIVER_SAMPLES = 180
MIN_RECEIVER_SPAN = 590
MAX_RECEIVER_SPAN = 600


def number(value, name, optional=False):
    """Validate a finite, nonnegative numeric observation."""
    if value is None and optional:
        return None

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError("Invalid %s: %r" % (name, value))

    return float(value)


def count(value, name):
    """Validate capture accounting counters."""
    if type(value) is not int or value < 0:
        raise ValueError("Invalid %s: %r" % (name, value))
    return value


def load_capture(path):
    """Read and validate one complete capture session."""
    observations = []
    header = None
    footer = None
    last_timestamp = None

    with Path(path).open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            try:
                record = json.loads(line)
            except ValueError as exc:
                raise ValueError(
                    "Invalid JSON at line %d" % line_number
                ) from exc

            if not isinstance(record, dict):
                raise ValueError("Expected a JSON object")

            kind = record.get("kind")

            if footer is not None:
                raise ValueError("Unexpected record after footer")

            if line_number == 1:
                if kind != "header":
                    raise ValueError("Missing capture header")

                if record.get("schema_version") != 1:
                    raise ValueError("Unsupported capture schema")

                if record.get("speed_units") != "mph":
                    raise ValueError("Unsupported speed units")

                if record.get("timestamp_units") != "seconds":
                    raise ValueError("Unsupported timestamp units")

                header = record
                continue

            if kind == "footer":
                footer = record
                continue

            if kind != "observation":
                raise ValueError("Unexpected capture record kind")

            expected = len(observations) + 1
            sequence = count(record.get("sequence"), "sequence")

            if sequence != expected:
                raise ValueError(
                    "Sequence gap: expected %d, found %d"
                    % (expected, sequence)
                )

            timestamp = number(
                record.get("monotonic"), "monotonic")

            number(
                record.get("timestamp_utc"), "timestamp_utc")

            if (
                last_timestamp is not None
                and timestamp < last_timestamp
            ):
                raise ValueError("Observation clock moved backward")

            last_timestamp = timestamp

            speed = number(
                record.get("wind_speed_mph"),
                "wind_speed_mph", optional=True)

            raw = number(
                record.get("iss_gust_raw_mph"),
                "iss_gust_raw_mph", optional=True)

            corrected = number(
                record.get("iss_gust_corrected_mph"),
                "iss_gust_corrected_mph", optional=True)

            if speed is None and raw is None:
                raise ValueError("Empty wind observation")

            if corrected is not None and raw is None:
                raise ValueError(
                    "Corrected gust without raw ISS report")

            observations.append(record)

    if header is None or footer is None:
        raise ValueError("Incomplete capture: missing header or footer")

    if footer.get("schema_version") != 1:
        raise ValueError("Unsupported footer schema")

    seen = count(
        footer.get("observations_seen"), "observations_seen")

    written = count(
        footer.get("observations_written"), "observations_written")

    dropped = count(
        footer.get("observations_dropped"), "observations_dropped")

    queue_drops = count(
        footer.get("queue_drops"), "queue_drops")

    failures = count(
        footer.get("write_failures"), "write_failures")

    if seen != written + dropped:
        raise ValueError("Inconsistent capture accounting")

    if written != len(observations):
        raise ValueError("Capture record count mismatch")

    if dropped or queue_drops or failures:
        raise ValueError("Capture contains lost observations")

    if footer.get("reason") not in (
        "duration", "shutdown", "complete"
    ):
        raise ValueError(
            "Capture ended unexpectedly: %s"
            % footer.get("reason")
        )

    if not observations:
        raise ValueError("Capture contains no observations")

    return header, observations, footer


def replay(observations):
    """Reconstruct wind history and compare aligned gust reports."""
    history = WindHistory()
    reports = []

    for observation in observations:
        timestamp = observation["monotonic"]
        speed = observation.get("wind_speed_mph")
        raw = observation.get("iss_gust_raw_mph")
        corrected = observation.get("iss_gust_corrected_mph")

        if speed is not None:
            history.observe_wind(speed, timestamp)

        if raw is None:
            continue

        history.observe_iss(
            raw, timestamp, corrected_mph=corrected)

        snapshot = history.snapshot(timestamp)

        reference = snapshot["rxWindGust10AtIss"]
        samples = snapshot["issRxSampleCount"]
        span = snapshot["issRxHistorySpanSeconds"]

        qualified = (
            reference is not None
            and samples >= MIN_RECEIVER_SAMPLES
            and MIN_RECEIVER_SPAN <= span <= MAX_RECEIVER_SPAN
        )

        # Exploratory comparisons only. Do not promote unqualified
        # receiver windows into the hybrid calculation.
        raw_hybrid = None
        corrected_hybrid = None
        source = None

        if qualified:
            raw_hybrid = max(raw, reference)

            if corrected is not None:
                corrected_hybrid = max(corrected, reference)

            if raw > reference:
                source = "iss"
            elif reference > raw:
                source = "receiver"
            else:
                source = "equal"

        reports.append({
            "sequence": observation["sequence"],
            "monotonic": timestamp,
            "timestamp_utc": observation["timestamp_utc"],
            "raw_iss_mph": raw,
            "corrected_iss_mph": corrected,
            "receiver_at_iss_mph": reference,
            "receiver_samples": samples,
            "receiver_span_seconds": span,
            "qualified": qualified,
            "raw_hybrid_mph": raw_hybrid,
            "corrected_hybrid_mph": corrected_hybrid,
            "raw_hybrid_source": source,
        })

    return reports


def metrics(reports, field):
    """Calculate agreement with the aligned receiver reference."""
    errors = [
        row[field] - row["receiver_at_iss_mph"]
        for row in reports
        if row["qualified"] and row[field] is not None
    ]

    if not errors:
        return {
            "count": 0,
            "mae_mph": None,
            "bias_mph": None,
            "rmse_mph": None,
            "max_absolute_error_mph": None,
        }

    return {
        "count": len(errors),
        "mae_mph": statistics.mean(map(abs, errors)),
        "bias_mph": statistics.mean(errors),
        "rmse_mph": math.sqrt(
            statistics.mean(error ** 2 for error in errors)),
        "max_absolute_error_mph": max(map(abs, errors)),
    }


def summarize(observations, reports, footer):
    """Summarize coverage and comparison results."""
    qualified = [row for row in reports if row["qualified"]]

    speeds = [
        row["wind_speed_mph"]
        for row in observations
        if row.get("wind_speed_mph") is not None
    ]

    sources = {
        source: sum(
            row["raw_hybrid_source"] == source
            for row in qualified
        )
        for source in ("iss", "receiver", "equal")
    }

    return {
        "capture_stop_reason": footer["reason"],
        "observation_count": len(observations),
        "observation_span_seconds": (
            observations[-1]["monotonic"]
            - observations[0]["monotonic"]
        ),
        "peak_observed_wind_mph": max(speeds, default=None),
        "iss_report_count": len(reports),
        "qualified_report_count": len(qualified),
        "excluded_report_count": len(reports) - len(qualified),
        "receiver_qualification": {
            "minimum_samples": MIN_RECEIVER_SAMPLES,
            "minimum_span_seconds": MIN_RECEIVER_SPAN,
            "maximum_span_seconds": MAX_RECEIVER_SPAN,
        },
        "raw_hybrid_sources": sources,
        "comparisons": {
            field: metrics(reports, field)
            for field in (
                "raw_iss_mph",
                "corrected_iss_mph",
                "raw_hybrid_mph",
                "corrected_hybrid_mph",
            )
        },
        "reference_limitation": (
            "Receiver agreement is not independent accuracy. "
            "The receiver reference is also a hybrid input."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "capture", type=Path, help="Wind capture JSONL file")

    parser.add_argument(
        "--output", type=Path,
        help="Write detailed JSON results to a new file")

    args = parser.parse_args()

    try:
        header, observations, footer = load_capture(args.capture)
        reports = replay(observations)
        summary = summarize(observations, reports, footer)

        if args.output:
            result = {
                "capture_header": header,
                "summary": summary,
                "reports": reports,
            }

            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(
                    result, stream, indent=2, allow_nan=False)
                stream.write("\n")

        print(json.dumps(summary, indent=2, allow_nan=False))

    except (OSError, ValueError) as exc:
        print("Replay failed: %s" % exc, file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
