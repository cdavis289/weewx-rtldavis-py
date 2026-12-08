"""Regression coverage for the extracted diagnostic lifecycle."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from user import rtldavis as rtl
from user import rtldavis_diagnostic_controller as orchestration
from user import rtldavis_receiver


def test_disabled_observers_and_storage(monkeypatch):
    monkeypatch.setattr(rtldavis_receiver.Radio, "start", lambda self: None)
    driver = rtl.RtldavisDriver(None, {"Rtldavis": {}})
    assert driver._frame_diagnostics is None
    assert driver._wind_history is None
    assert driver._wind_capture is None
    assert driver._gust_diagnostics is None
    assert driver._receiver_diagnostics is None
    assert driver._diagnostic_storage_groups == []
    assert driver._diagnostic_summary_next is None
    assert driver._radio.receiver.receiver_diagnostics is None
    driver._maybe_log_diagnostic_summary()
    driver._maybe_log_wind_summary()
    driver._maybe_write_receiver_captures()
    driver._maybe_prune_diagnostic_storage()


def test_shutdown_flushes_other_observers_even_when_one_fails():
    calls = []

    def fail():
        calls.append("wind")
        raise RuntimeError("capture failure")

    driver = SimpleNamespace(
        _wind_capture=SimpleNamespace(close=fail),
        _gust_diagnostics=SimpleNamespace(flush=lambda: calls.append("gust")),
        _receiver_diagnostics=SimpleNamespace(
            finalize=lambda: calls.append("receiver")),
        _maybe_write_receiver_captures=Mock(
            side_effect=lambda **kw: calls.append("persist")),
    )
    orchestration.DiagnosticController.shutdown(driver)
    assert calls == ["wind", "gust", "receiver", "persist"]
    driver._maybe_write_receiver_captures.assert_called_once_with(shutdown=True)


def test_driver_stops_radio_before_diagnostic_shutdown(monkeypatch):
    driver = object.__new__(rtl.RtldavisDriver)
    calls = []
    driver._radio = SimpleNamespace(stop=lambda: calls.append("radio"))
    monkeypatch.setattr(
        orchestration.DiagnosticController, "shutdown",
        staticmethod(lambda owner: calls.append("diagnostics")),
    )
    driver.closePort()
    assert calls == ["radio", "diagnostics"]


def test_driver_shutdown_runs_even_if_radio_stop_fails(monkeypatch):
    driver = object.__new__(rtl.RtldavisDriver)
    driver._radio = SimpleNamespace(stop=Mock(side_effect=RuntimeError("radio")))
    shutdown = Mock()
    monkeypatch.setattr(orchestration.DiagnosticController, "shutdown", shutdown)
    with pytest.raises(RuntimeError, match="radio"):
        driver.closePort()
    shutdown.assert_called_once_with(driver)
