"""Optional instrumentation does not disable receiver protection."""
import logging

import pytest

from user import rtldavis as rtl
from user import rtldavis_receiver as receiver


@pytest.mark.parametrize("config,expected", [
    ({}, False),
    ({"diagnostic_summary_enabled": True}, True),
    ({"diagnostic_summary_enabled": True,
      "detailed_rf_diagnostics_enabled": False}, False),
    ({"detailed_rf_diagnostics_enabled": True}, True),
    ({"receiver_diagnostics_enabled": True}, True),
    ({"phase_c_diagnostics_enabled": True}, True),
    ({"receiver_diagnostics_enabled": False,
      "phase_c_diagnostics_enabled": True}, False),
    ({"receiver_diagnostics_enabled": True,
      "detailed_rf_diagnostics_enabled": False}, True),
])
def test_driver_selects_detailed_accounting(monkeypatch, tmp_path, config, expected):
    monkeypatch.setattr(receiver.Radio, "start", lambda self: None)
    config = dict(config, receiver_diagnostics_path=str(tmp_path))
    driver = rtl.RtldavisDriver(None, {"Rtldavis": config})
    rx = driver._radio.receiver
    rx.start(0)
    assert rx.detailed_diagnostics == expected
    assert (rx._demodulator.diagnostic_counts is not None) == expected
    assert ("timing_accepted_le_25_ms" in rx.diagnostic_counts) == expected
    assert rx.diagnostic_counts["timing_early_suppressed"] == 0


def test_basic_health_summary_omits_disabled_details(monkeypatch, caplog):
    monkeypatch.setattr(receiver.Radio, "start", lambda self: None)
    driver = rtl.RtldavisDriver(None, {"Rtldavis": {
        "diagnostic_summary_enabled": True,
        "detailed_rf_diagnostics_enabled": False,
    }})
    rx = driver._radio.receiver
    rx.start(0)
    driver._diagnostic_summary_next = 0
    rx.diagnostic_counts["missed_predictions"] = 3
    with caplog.at_level(logging.INFO):
        driver._maybe_log_diagnostic_summary()
    assert "RF health " in caplog.text
    assert "'missed_predictions': 3" in caplog.text
    assert "'timing_early_suppressed': 0" in caplog.text
    assert "timing_shadow_over_" not in caplog.text
    assert "RF diagnostics demodulator" not in caplog.text
