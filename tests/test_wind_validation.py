"""Tests for passive receiver wind history."""

import pytest

from user.rtldavis_wind_validation import WindHistory


def test_rolling_maxima():
    history = WindHistory()
    history.observe_wind(12, 100)
    history.observe_wind(8, 500)
    history.observe_wind(4, 750)

    result = history.snapshot(750)

    assert result["rxWindGust5"] == 8
    assert result["rxWindGust10"] == 8
    assert result["rxSampleCount10"] == 2


def test_iss_reference_and_freshness():
    history = WindHistory(iss_max_age_seconds=60)
    history.observe_iss(14, 100)

    assert history.snapshot(150)["issFresh"]
    assert not history.snapshot(161)["issFresh"]
    assert history.snapshot(161)["issWindGust10"] == 14


def test_missing_samples():
    result = WindHistory().snapshot(100)

    assert result["rxWindGust5"] is None
    assert result["rxWindGust10"] is None
    assert result["issWindGust10"] is None
    assert not result["issFresh"]


def test_clock_rollback_resets_history():
    history = WindHistory()
    history.observe_wind(20, 200)
    history.observe_iss(25, 200)
    history.observe_wind(3, 100)

    result = history.snapshot(100)

    assert result["rxWindGust10"] == 3
    assert result["issWindGust10"] is None


def test_invalid_wind_samples_are_ignored():
    history = WindHistory()
    for speed in (-1, float("nan"), float("inf"), None):
        history.observe_wind(speed, 100)

    assert history.snapshot(100)["rxSampleCount10"] == 0


def test_snapshot_does_not_change_observations():
    history = WindHistory()
    history.observe_wind(7.5, 100)
    history.observe_iss(9.0, 100)

    result = history.snapshot(100)

    assert result["rxWindGust10"] == pytest.approx(7.5)
    assert result["issWindGust10"] == pytest.approx(9.0)


def test_corrected_iss_and_report_time_receiver_maximum():
    history = WindHistory()
    history.observe_wind(12, 100)
    history.observe_iss(11, 100, corrected_mph=12)
    history.observe_wind(17, 110)
    result = history.snapshot(120)
    assert result["issWindGust10"] == 11
    assert result["issWindGust10Corrected"] == 12
    assert result["rxWindGust10AtIss"] == 12
    assert result["rxWindGust10"] == 17
    history.reset()
    assert history.snapshot(130)["issWindGust10Corrected"] is None


@pytest.mark.parametrize("invalid", [-1, float("nan"), float("inf"), None])
def test_invalid_correction_keeps_raw_reference(invalid):
    history = WindHistory()
    history.observe_iss(11, 100, corrected_mph=invalid)
    result = history.snapshot(100)
    assert result["issWindGust10"] == 11
    assert result["issWindGust10Corrected"] is None


def test_delayed_frame_after_summary_preserves_history():
    history = WindHistory()
    history.observe_wind(12, 100)
    history.observe_iss(11, 100, corrected_mph=12)
    history.snapshot(160)
    history.observe_wind(4, 159.9)

    result = history.snapshot(161)

    assert result["rxSampleCount10"] == 2
    assert result["rxWindGust10"] == 12
    assert result["issWindGust10"] == 11
    assert result["issWindGust10Corrected"] == 12
    assert result["rxWindGust10AtIss"] == 12


def test_snapshot_does_not_prune_delayed_iss_window():
    history = WindHistory()
    history.observe_wind(20, 100)
    history.observe_wind(3, 690)

    assert history.snapshot(701)["rxWindGust10"] == 3
    assert history.snapshot(702)["rxWindGust10"] == 3
    history.observe_iss(19, 699, corrected_mph=20)
    result = history.snapshot(703)

    assert result["rxWindGust10"] == 3
    assert result["rxHistorySpanSeconds"] == 13
    assert result["issWindGust10"] == 19
    assert result["issWindGust10Corrected"] == 20
    assert result["rxWindGust10AtIss"] == 20
    assert result["issAgeSeconds"] == 4


def test_snapshot_window_boundaries_and_expiration():
    history = WindHistory()
    history.observe_wind(20, 100)
    history.observe_wind(10, 400)

    result = history.snapshot(700)
    assert result["rxWindGust10"] == 20
    assert result["rxWindGust5"] == 10
    assert result["rxHistorySpanSeconds"] == 600

    result = history.snapshot(1001)
    assert result["rxSampleCount10"] == 0
    assert result["rxWindGust10"] is None
    assert result["rxHistorySpanSeconds"] == 0

    history.observe_wind(4, 1002)
    assert len(history.samples) == 1


def test_historical_snapshot_does_not_reset_observations():
    history = WindHistory()
    history.observe_wind(7, 100)
    history.observe_wind(12, 120)
    history.observe_iss(11, 120, corrected_mph=12)

    result = history.snapshot(110)
    assert result["rxWindGust10"] == 7
    assert result["issWindGust10"] is None
    assert result["issAgeSeconds"] is None
    assert not result["issFresh"]

    result = history.snapshot(130)
    assert result["rxWindGust10"] == 12
    assert result["rxSampleCount10"] == 2
    assert result["issWindGust10Corrected"] == 12


def test_observation_rollback_after_snapshot_still_resets_history():
    history = WindHistory()
    history.observe_wind(20, 200)
    history.observe_iss(25, 200, corrected_mph=26)
    history.snapshot(250)
    history.observe_wind(3, 199)
    result = history.snapshot(251)

    assert result["rxSampleCount10"] == 1
    assert result["rxWindGust10"] == 3
    assert result["issWindGust10"] is None
    assert result["issWindGust10Corrected"] is None
    assert result["rxWindGust10AtIss"] is None


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -float("inf")])
def test_invalid_snapshot_timestamp(invalid):
    history = WindHistory()
    history.observe_wind(7, 100)
    with pytest.raises(ValueError, match="Timestamp must be finite"):
        history.snapshot(invalid)
    assert history.snapshot(101)["rxWindGust10"] == 7


def test_report_time_coverage_is_retained_until_next_report():
    history = WindHistory()
    history.observe_wind(10, 100)
    history.observe_wind(7, 200)
    history.observe_iss(9, 200, corrected_mph=10)
    history.observe_wind(15, 300)
    result = history.snapshot(350)

    assert result["rxSampleCount10"] == 3
    assert result["rxHistorySpanSeconds"] == 250
    assert result["issRxSampleCount"] == 2
    assert result["issRxHistorySpanSeconds"] == 100
    assert result["rxWindGust10AtIss"] == 10

    history.observe_iss(14, 300, corrected_mph=15)
    result = history.snapshot(350)
    assert result["issRxSampleCount"] == 3
    assert result["issRxHistorySpanSeconds"] == 200
    assert result["rxWindGust10AtIss"] == 15
    history.reset()
    result = history.snapshot(351)
    assert result["issRxSampleCount"] is None
    assert result["issRxHistorySpanSeconds"] is None
