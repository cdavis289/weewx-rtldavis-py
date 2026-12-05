"""Synthetic wind profiles for Candidate 4 gust validation."""

import pytest

from user.rtldavis_wind_validation import (
    WindHistory,
    select_hybrid_gust,
)


def feed_profile(history, start, end, profile, step=3):
    """Feed deterministic wind observations at nominal RF cadence."""
    for timestamp in range(start, end + 1, step):
        history.observe_wind(
            profile(timestamp), timestamp)


def report(history, timestamp, raw, corrected=None):
    """Record an ISS report and evaluate the shared hybrid."""
    history.observe_iss(
        raw, timestamp, corrected_mph=corrected)

    snapshot = history.snapshot(timestamp)

    return snapshot, select_hybrid_gust(snapshot)


@pytest.mark.parametrize("peak", [25, 35, 47, 50, 75])
def test_high_wind_short_burst(peak):
    history = WindHistory()

    feed_profile(
        history, 0, 600,
        lambda t: peak if 300 <= t <= 315 else 5,
    )

    snapshot, result = report(
        history, 600, peak - 2, peak - 1)

    assert snapshot["rxWindGust10AtIss"] == peak
    assert result["comparison_qualified"]
    assert result["selected_mph"] == peak
    assert result["source"] == "receiver"


def test_slow_ramp_up_and_down():
    history = WindHistory()

    def profile(t):
        if 300 <= t <= 330:
            return 5 + (t - 300)
        if 330 < t <= 360:
            return 35 - (t - 330)
        return 5

    feed_profile(history, 0, 600, profile)

    snapshot, result = report(history, 600, 33, 34)

    assert snapshot["rxWindGust10AtIss"] == 35
    assert result["comparison_qualified"]
    assert result["selected_mph"] == 35


def test_fast_ramp_and_abrupt_stop():
    history = WindHistory()

    feed_profile(
        history, 0, 600,
        lambda t: 40 if 300 <= t < 318 else 5,
    )

    snapshot, result = report(history, 600, 38, 39)

    assert snapshot["rxWindGust10AtIss"] == 40
    assert result["selected_mph"] == 40


def test_single_sample_gust_is_retained():
    history = WindHistory()

    feed_profile(
        history, 0, 600,
        lambda t: 35 if t == 300 else 5,
    )

    snapshot, result = report(history, 600, 32, 34)

    assert snapshot["rxWindGust10AtIss"] == 35
    assert result["selected_mph"] == 35


def test_repeated_bursts_select_highest_peak():
    history = WindHistory()

    def profile(t):
        if 210 <= t <= 219:
            return 25
        if 300 <= t <= 309:
            return 40
        if 390 <= t <= 399:
            return 30
        return 5

    feed_profile(history, 0, 600, profile)

    snapshot, result = report(history, 600, 38, 39)

    assert snapshot["rxWindGust10AtIss"] == 40
    assert result["selected_mph"] == 40


def test_sustained_wind_then_recovery():
    history = WindHistory()

    feed_profile(
        history, 0, 600,
        lambda t: 30 if 300 <= t <= 345 else 5,
    )

    snapshot, result = report(history, 600, 28, 29)

    assert snapshot["rxWindGust10AtIss"] == 30
    assert result["selected_mph"] == 30

    feed_profile(history, 603, 948, lambda t: 5)

    snapshot, result = report(history, 948, 5, 5)

    assert snapshot["rxWindGust10AtIss"] == 5
    assert result["comparison_qualified"]
    assert result["selected_mph"] == 5


def test_peak_expiration_exact_boundary():
    history = WindHistory()

    feed_profile(
        history, 0, 600,
        lambda t: 47 if t == 0 else 5,
    )

    snapshot, result = report(history, 600, 45, 46)

    assert snapshot["rxWindGust10AtIss"] == 47
    assert result["selected_mph"] == 47

    history.observe_wind(5, 603)

    snapshot, result = report(history, 603, 5, 5)

    assert snapshot["rxWindGust10AtIss"] == 5
    assert result["comparison_qualified"]
    assert result["selected_mph"] == 5


def test_older_peak_expires_before_newer_peak():
    history = WindHistory()

    def profile(t):
        if t == 0:
            return 47
        if t == 300:
            return 35
        return 5

    feed_profile(history, 0, 600, profile)

    _, result = report(history, 600, 45, 46)
    assert result["selected_mph"] == 47

    history.observe_wind(5, 603)

    _, result = report(history, 603, 33, 34)
    assert result["selected_mph"] == 35

    feed_profile(history, 606, 903, lambda t: 5)

    _, result = report(history, 903, 5, 5)
    assert result["selected_mph"] == 5


def test_sparse_observations_do_not_qualify():
    history = WindHistory()

    feed_profile(
        history, 0, 600,
        lambda t: 50 if t == 300 else 5,
        step=6,
    )

    snapshot, result = report(history, 600, 30, 31)

    assert snapshot["rxWindGust10AtIss"] == 50
    assert snapshot["issRxSampleCount"] == 101
    assert not result["comparison_qualified"]
    assert result["selected_mph"] == 30
    assert result["reason"] == "receiver_unqualified"


def test_receiver_coverage_recovers_after_packet_loss():
    history = WindHistory()

    feed_profile(history, 0, 600, lambda t: 5, step=6)

    _, result = report(history, 600, 6, 6)
    assert not result["comparison_qualified"]

    feed_profile(history, 603, 1200, lambda t: 10)

    snapshot, result = report(history, 1200, 9, 10)

    assert snapshot["issRxSampleCount"] == 201
    assert result["comparison_qualified"]
    assert result["selected_mph"] == 10


def test_stale_iss_peak_not_retained_by_hybrid():
    history = WindHistory()

    feed_profile(history, 0, 600, lambda t: 5)

    _, result = report(history, 600, 50, 51)

    assert result["selected_mph"] == 50

    feed_profile(history, 603, 723, lambda t: 5)

    result = select_hybrid_gust(
        history.snapshot(723))

    assert not result["iss_valid"]
    assert result["current_receiver_valid"]
    assert result["selected_mph"] == 5
    assert result["source"] == "receiver"


def test_receiver_fallback_freshness_boundary():
    history = WindHistory()

    feed_profile(history, 0, 600, lambda t: 12)

    result = select_hybrid_gust(
        history.snapshot(610))

    assert result["current_receiver_valid"]
    assert result["selected_mph"] == 12

    result = select_hybrid_gust(
        history.snapshot(611))

    assert not result["current_receiver_valid"]
    assert result["selected_mph"] is None


def test_iss_dominant_high_wind():
    history = WindHistory()

    feed_profile(history, 0, 600, lambda t: 35)

    _, result = report(history, 600, 47, 49)

    assert result["comparison_qualified"]
    assert result["selected_mph"] == 47
    assert result["corrected_hybrid_mph"] == 49
    assert result["source"] == "iss"


def test_clock_reset_requires_new_receiver_history():
    history = WindHistory()

    feed_profile(history, 1000, 1600, lambda t: 50)

    _, result = report(history, 1600, 48, 49)
    assert result["comparison_qualified"]

    history.observe_wind(5, 100)

    snapshot, result = report(history, 100, 6, 6)

    assert snapshot["issRxSampleCount"] == 1
    assert snapshot["rxWindGust10AtIss"] == 5
    assert not result["comparison_qualified"]
    assert result["selected_mph"] == 6


def test_receiver_sample_count_boundary():
    history = WindHistory()

    timestamps = [
        timestamp
        for timestamp in range(0, 601, 3)
        if timestamp not in range(3, 66, 3)
    ]

    assert len(timestamps) == 180

    for timestamp in timestamps:
        history.observe_wind(30, timestamp)

    snapshot, result = report(history, 600, 28, 29)

    assert snapshot["issRxSampleCount"] == 180
    assert result["comparison_qualified"]
    assert snapshot["issRxMaxGapSeconds"] == 66
    assert not result["selection_qualified"]
    assert result["raw_hybrid_mph"] == 30
    assert result["selected_mph"] == 28
    assert result["reason"] == "receiver_gap_unqualified"


def test_zero_wind_remains_valid():
    history = WindHistory()

    feed_profile(history, 0, 600, lambda t: 0)

    snapshot, result = report(history, 600, 0, 0)

    assert snapshot["rxWindGust10AtIss"] == 0
    assert result["comparison_qualified"]
    assert result["selected_mph"] == 0
    assert result["source"] == "equal"


@pytest.mark.parametrize(
    "gap, expected_qualified",
    [(9, True), (12, True), (15, False), (30, False)],
)
def test_maximum_receiver_gap_boundary(
        gap, expected_qualified):
    history = WindHistory()

    for timestamp in range(0, 601, 3):
        if 300 < timestamp < 300 + gap:
            continue

        history.observe_wind(35, timestamp)

    snapshot, result = report(history, 600, 30, 32)

    assert snapshot["issRxMaxGapSeconds"] == gap
    assert result["comparison_qualified"]
    assert result["selection_qualified"] == expected_qualified

    assert result["raw_hybrid_mph"] == 35

    expected = 35 if expected_qualified else 30
    assert result["selected_mph"] == expected


def test_report_aligned_gap_is_retained():
    history = WindHistory()

    for timestamp in range(0, 601, 3):
        if 30 < timestamp < 60:
            continue
        history.observe_wind(35, timestamp)

    snapshot, result = report(history, 600, 30, 32)

    assert snapshot["issRxMaxGapSeconds"] == 30
    assert not result["selection_qualified"]

    feed_profile(history, 603, 663, lambda t: 10)

    snapshot = history.snapshot(663)
    result = select_hybrid_gust(snapshot)

    # Current coverage recovered, but the earlier ISS
    # report must retain its original coverage assessment.
    assert snapshot["rxMaxGapSeconds"] == 3
    assert snapshot["issRxMaxGapSeconds"] == 30
    assert result["current_receiver_valid"]
    assert not result["selection_qualified"]
    assert result["selected_mph"] == 30


def test_gap_qualification_recovers_with_new_report():
    history = WindHistory()

    for timestamp in range(0, 601, 3):
        if 30 < timestamp < 60:
            continue
        history.observe_wind(35, timestamp)

    _, result = report(history, 600, 30, 32)
    assert not result["selection_qualified"]

    feed_profile(history, 603, 663, lambda t: 35)

    snapshot, result = report(history, 663, 30, 32)

    assert snapshot["issRxMaxGapSeconds"] == 3
    assert result["selection_qualified"]
    assert result["selected_mph"] == 35


def test_receiver_only_fallback_rejects_large_gap():
    history = WindHistory()

    for timestamp in range(0, 601, 3):
        if 300 < timestamp < 330:
            continue

        history.observe_wind(35, timestamp)

    result = select_hybrid_gust(
        history.snapshot(600))

    assert not result["current_receiver_valid"]
    assert result["selected_mph"] is None


def test_window_gap_includes_trailing_boundary():
    history = WindHistory()

    feed_profile(history, 0, 600, lambda t: 35)

    assert history.snapshot(610)["rxMaxGapSeconds"] == 10

    assert history.snapshot(615)["rxMaxGapSeconds"] == 15


def test_empty_window_reports_full_gap():
    history = WindHistory()

    snapshot = history.snapshot(600)

    assert snapshot["rxMaxGapSeconds"] == 600
    assert snapshot["issRxMaxGapSeconds"] is None
