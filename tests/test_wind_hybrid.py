"""Tests for shared diagnostic hybrid wind gust selection."""

import pytest

from user.rtldavis_wind_validation import (
    WindHistory,
    select_hybrid_gust,
)
from test_wind_validation_driver import make_driver, make_frame


def qualified_snapshot(**overrides):
    snapshot = {
        "issWindGust10": 30,
        "issWindGust10Corrected": 32,
        "issFresh": True,
        "rxWindGust10AtIss": 35,
        "issRxSampleCount": 201,
        "issRxHistorySpanSeconds": 600,
        "rxWindGust10": 35,
        "rxSampleCount10": 201,
        "rxHistorySpanSeconds": 600,
        "rxLatestSampleAgeSeconds": 0,
        "rxMaxGapSeconds": 3,
        "issRxMaxGapSeconds": 3,
    }

    snapshot.update(overrides)
    return snapshot


@pytest.mark.parametrize(
    "raw, reference, expected, source",
    [
        (30, 35, 35, "receiver"),
        (40, 35, 40, "iss"),
        (35, 35, 35, "equal"),
        (0, 0, 0, "equal"),
    ],
)
def test_aligned_hybrid_selection(
        raw, reference, expected, source):
    result = select_hybrid_gust(qualified_snapshot(
        issWindGust10=raw,
        rxWindGust10AtIss=reference,
    ))

    assert result["comparison_qualified"]
    assert result["selected_mph"] == expected
    assert result["raw_hybrid_mph"] == expected
    assert result["source"] == source


def test_corrected_hybrid_is_independent_comparison():
    result = select_hybrid_gust(qualified_snapshot(
        issWindGust10Corrected=40,
    ))

    assert result["selected_mph"] == 35
    assert result["corrected_hybrid_mph"] == 40


@pytest.mark.parametrize(
    "overrides",
    [
        {"issRxSampleCount": 179},
        {"issRxHistorySpanSeconds": 589.9},
        {"issRxHistorySpanSeconds": 600.1},
        {"rxWindGust10AtIss": None},
    ],
)
def test_unqualified_aligned_receiver_falls_back_to_iss(
        overrides):
    result = select_hybrid_gust(
        qualified_snapshot(**overrides))

    assert not result["comparison_qualified"]
    assert result["selected_mph"] == 30
    assert result["source"] == "iss"
    assert result["reason"] == "receiver_unqualified"
    assert result["raw_hybrid_mph"] is None


def test_stale_iss_uses_current_receiver():
    result = select_hybrid_gust(qualified_snapshot(
        issFresh=False,
        rxWindGust10AtIss=80,
        rxWindGust10=15,
    ))

    assert result["selected_mph"] == 15
    assert result["source"] == "receiver"
    assert not result["comparison_qualified"]


def test_missing_iss_uses_current_receiver():
    result = select_hybrid_gust(qualified_snapshot(
        issFresh=False,
        issWindGust10=None,
    ))

    assert result["selected_mph"] == 35
    assert result["source"] == "receiver"


def test_stale_receiver_is_not_used_as_fallback():
    result = select_hybrid_gust(qualified_snapshot(
        issFresh=False,
        rxLatestSampleAgeSeconds=11,
    ))

    assert result["selected_mph"] is None
    assert result["source"] == "unavailable"


def test_no_observations_available():
    result = select_hybrid_gust(
        WindHistory().snapshot(100))

    assert result["selected_mph"] is None
    assert not result["comparison_qualified"]
    assert result["source"] == "unavailable"


@pytest.mark.parametrize(
    "invalid",
    [-1, float("nan"), float("inf"), True],
)
def test_invalid_iss_gust_is_not_selected(invalid):
    result = select_hybrid_gust(qualified_snapshot(
        issWindGust10=invalid,
    ))

    assert not result["iss_valid"]
    assert result["selected_mph"] == 35


def test_aligned_window_not_replaced_by_later_peak():
    result = select_hybrid_gust(qualified_snapshot(
        rxWindGust10AtIss=35,
        rxWindGust10=50,
    ))

    assert result["selected_mph"] == 35


def test_current_receiver_sample_age():
    history = WindHistory()
    history.observe_wind(10, 100)

    assert history.snapshot(103)[
        "rxLatestSampleAgeSeconds"] == 3

    assert history.snapshot(701)[
        "rxLatestSampleAgeSeconds"] is None


def test_shadow_disabled_by_default(monkeypatch):
    driver = make_driver(monkeypatch)

    assert not driver._wind_hybrid_shadow_enabled
    assert driver._wind_history is None


def test_shadow_mode_preserves_weather_output(
        monkeypatch, caplog):
    import logging
    from time import monotonic

    from user import rtldavis as rtl
    from user import rtldavis_receiver

    monkeypatch.setattr(
        rtldavis_receiver.Radio,
        "start", lambda self: None,
    )

    baseline = make_driver(monkeypatch)

    shadow = rtl.RtldavisDriver(None, {
        "Rtldavis": {
            "wind_hybrid_shadow_enabled": "true",
        },
    })

    assert shadow._wind_history is not None
    assert not shadow._wind_validation_archive_enabled

    timestamp = monotonic()
    frame = make_frame(9, 7, timestamp, gust=30)

    with monkeypatch.context() as clock:
        clock.setattr(rtl.time, 'time', lambda: 1700000200.25)
        clock.setattr(rtl.time, 'monotonic', lambda: timestamp + 0.25)
        expected = baseline._frame_to_packet(frame)
        actual = shadow._frame_to_packet(frame)

    assert actual == expected
    assert "windGust10" not in actual

    shadow._wind_summary_next = 0

    with caplog.at_level(logging.INFO):
        shadow._maybe_log_wind_summary()

    assert "Wind hybrid shadow selected=" in caplog.text
    assert "reason=receiver_unqualified" in caplog.text
