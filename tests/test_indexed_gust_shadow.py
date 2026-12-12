"""Regression tests for passive archive-specific Type 9 attribution."""
from types import SimpleNamespace
from unittest.mock import Mock

from user.rtldavis_wind_validation import IndexedGustShadow
from user.rtldavis_diagnostic_controller import DiagnosticController


def test_peak_and_historical_exclusion():
    shadow = IndexedGustShadow()
    shadow.observe(100, 100, 75)
    shadow.observe(120, 120, 4, 76, 0)
    shadow.observe(240, 240, 5, 76, 2)
    shadow.observe(320, 320, 7, 76, 3)
    result = shadow.archive(300, 300)
    assert result["receiver_mph"] == 75
    assert result["indexed_mph"] == 76
    assert result["eligible"] == 2
    assert result["recovered"]
    result = shadow.archive(600, 300)
    assert result["indexed_mph"] == 7
    assert result["historical"] == 1


def test_boundary_and_invalid():
    shadow = IndexedGustShadow()
    shadow.observe(330, 330, 7, 76, 0)
    shadow.observe(360, 360, 4, 90, 15)
    result = shadow.archive(600, 300)
    assert result["ambiguous"] == 1
    assert result["invalid"] == 1
    assert result["indexed_mph"] == 7


def test_future_report_and_duplicate_archive():
    shadow = IndexedGustShadow()
    shadow.observe(299.9, 299.9, 10)
    shadow.observe(300.1, 300.1, 90, 90, 1)
    result = shadow.archive(300, 300)
    assert result["indexed_mph"] == 10
    assert shadow.archive(300, 300) is None


def test_exact_boundary():
    shadow = IndexedGustShadow()
    shadow.observe(300, 300, 5, 20, 0)
    assert shadow.archive(300, 300)["indexed_mph"] == 20
    assert shadow.archive(600, 300)["indexed_mph"] is None


def test_partial_coverage_and_empty():
    shadow = IndexedGustShadow()
    shadow.observe(120, 120, None, 76, 0)
    result = shadow.archive(300, 300)
    assert not result["coverage_proxy"]
    assert result["indexed_mph"] is None


def test_full_coverage():
    shadow = IndexedGustShadow()
    for t in range(3, 301, 3):
        shadow.observe(t, t, 5)
    assert shadow.archive(300, 300)["coverage_proxy"]


def test_clock_step_discards_history():
    shadow = IndexedGustShadow()
    shadow.observe(120, 120, 75, 76, 0)
    shadow.observe(150, 123, 7)
    result = shadow.archive(300, 300)
    assert result["indexed_mph"] == 7
    assert not result["coverage_proxy"]


def test_archive_observer_does_not_mutate_record():
    shadow = IndexedGustShadow()
    shadow.observe(120, 120, 75, 76, 0)
    owner = SimpleNamespace(
        _indexed_gust_shadow=shadow,
        _wind_validation_archive_enabled=False,
        _gust_diagnostics=None)
    record = dict(dateTime=300, interval=5, windGust=75)
    event = SimpleNamespace(record=record.copy())
    DiagnosticController.observe_archive(owner, event)
    assert event.record == record


def test_frame_observer_does_not_emit_weather_fields():
    shadow = Mock()
    owner = SimpleNamespace(
        _indexed_gust_shadow=shadow,
        _wind_history=None,
        _frame_diagnostics=None,
        _gust_diagnostics=None)
    frame = SimpleNamespace(payload=bytes.fromhex("9702002d00100000"))
    data = dict(wind_speed=2, wind_gust=45)
    assert DiagnosticController.observe_frame(
        owner, frame, data, 1, 120, 120) == {}
    shadow.observe.assert_called_once_with(
        120, 120, speed=2, gust=45, index=1)
    assert data == dict(wind_speed=2, wind_gust=45)


def test_report_observer_matches_selection_and_is_passive():
    shadow = IndexedGustShadow()
    plain = IndexedGustShadow()
    for item in (shadow, plain):
        item.observe(310, 310, 4, 20, 0)
        item.observe(370, 370, 5, 20, 2)
        item.observe(430, 430, 7, 20, 0)
        item.observe(490, 490, 6, 20, 15)
        item.observe(601, 601, 99, 99, 0)
    reports = []
    result = shadow.archive(600, 300, report_observer=reports.append)
    assert result == plain.archive(600, 300)
    assert [r["classification"] for r in reports] == [
        "ambiguous", "historical", "eligible", "invalid"]
    assert reports[2]["occurrence_lower_utc"] == 370
    assert reports[2]["occurrence_upper_utc"] == 430
    assert reports[3]["occurrence_lower_utc"] is None
    assert result["indexed_mph"] == 20


def test_type9_logging_includes_suppressed_zero_and_filters_other_frames(caplog):
    import logging
    owner = SimpleNamespace(
        _indexed_gust_shadow=None, _wind_type9_log_enabled=True,
        _wind_history=None, _frame_diagnostics=None, _gust_diagnostics=None)
    frame = SimpleNamespace(
        transmitter=8, payload=bytes.fromhex("9702000000000000"))
    with caplog.at_level(logging.INFO, logger="user.rtldavis"):
        DiagnosticController.observe_frame(owner, frame, {"wind_speed": 2}, 1, 120, 120)
        DiagnosticController.observe_frame(owner, frame, {}, 1, 121, 121)
        frame.payload = bytes.fromhex("8702000000000000")
        DiagnosticController.observe_frame(owner, frame, {"wind_speed": 2}, 1, 122, 122)
    messages = [r.message for r in caplog.records if r.message.startswith("Wind Type 9 report ")]
    assert len(messages) == 1
    assert "'gust_raw_mph': 0" in messages[0]
    assert "'index': 0" in messages[0]
    assert "'shadow_input_present': False" in messages[0]


def test_report_observer_failure_does_not_change_selection():
    shadow = IndexedGustShadow()
    shadow.observe(120, 120, 5, 20, 0)
    callback = Mock(side_effect=RuntimeError("logging failed"))
    assert shadow.archive(300, 300, report_observer=callback)["indexed_mph"] == 20
