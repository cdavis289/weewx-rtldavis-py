"""Regression tests for shared, fractional LOOP reception timestamps."""
from types import SimpleNamespace

import pytest
import weewx
from weewx.accum import Accum, initialize
from weeutil.weeutil import TimeSpan
from user import rtldavis as rtl
from user import rtldavis_receiver


# Fractional reception timestamps retained in Candidate 6D archive evidence.
FIXTURES = [
    (1796777100, 1796777100.4796681),
    (1796779500, 1796779500.4516077),
    (1796780700, 1796780700.4388952),
    (1796782200, 1796782200.4243314),
    (1796782800, 1796782800.4186385),
]


def station(monkeypatch, research=True):
    monkeypatch.setattr(rtldavis_receiver.Radio, 'start', lambda self: None)
    config = {'Rtldavis': {'iss_channel': 8,
                         'wind_validation_archive_enabled': research}}
    return rtl.RtldavisDriver(None, config), config


def frame(timestamp, gust=11):
    return rtldavis_receiver.Frame(
        7, bytes([0x97, 3, 4, gust, 0, 0x10, 0, 0]),
        timestamp, (1,), 0, 0.0)


def set_clock(monkeypatch, reception, delay=2.0):
    # Simulate a queued frame processed after its reception.
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: 100.0 + delay)
    monkeypatch.setattr(rtl.time, 'time', lambda: reception + delay)


@pytest.mark.parametrize('boundary,reception', FIXTURES)
def test_live_boundary_fixtures(monkeypatch, boundary, reception):
    driver, config = station(monkeypatch)
    set_clock(monkeypatch, reception)
    captured = []
    driver._wind_capture = SimpleNamespace(observe=captured.append)
    packet = driver._frame_to_packet(frame(100.0))
    assert packet['dateTime'] == reception
    assert packet['windGust10Timestamp'] == reception
    assert captured[0]['timestamp_utc'] == reception

    initialize(config)
    try:
        acc = Accum(TimeSpan(boundary, boundary + 300))
        acc.addRecord(weewx.units.to_US(packet))
        record = acc.getRecord()
        assert record['dateTime'] == boundary + 300
        assert record['windGust10Timestamp'] == reception
        assert record['windGust10Raw'] == pytest.approx(11)
        assert record['windGust10'] == pytest.approx(12)
        assert record['windGust10RxSamplesAtIss'] == 1
        driver.new_archive_record(SimpleNamespace(record=record))
        assert record['windGust10Age'] == boundary + 300 - reception
        assert record['windGust10Age'] > 0
    finally:
        initialize({})


@pytest.mark.parametrize('offset', [-0.499, -0.001, 0.0, 0.001, 0.479, 0.501])
def test_native_interval_assignment(monkeypatch, offset):
    engine = pytest.importorskip('weewx.engine')
    if not hasattr(engine, 'ArchivePeriods'):
        pytest.skip('ArchivePeriods introduced in WeeWX 5.6')
    boundary = FIXTURES[0][0]
    reception = boundary + offset
    driver, config = station(monkeypatch)
    set_clock(monkeypatch, reception)
    initialize(config)
    try:
        packet = weewx.units.to_US(driver._frame_to_packet(frame(100.0)))
        expected = boundary if offset <= 0 else boundary + 300
        periods = engine.ArchivePeriods(300)
        assert periods.stop_of(packet['dateTime']) == expected
        assert periods.add_packet(packet)
        records = [acc.getRecord() for acc in periods.pop_ended(expected + 15)]
        assert len(records) == 1
        assert records[0]['dateTime'] == expected
        assert records[0]['windGust10Timestamp'] == reception
    finally:
        initialize({})


def test_shared_timestamp_without_research(monkeypatch):
    driver, _ = station(monkeypatch, research=False)
    reception = FIXTURES[0][1]
    set_clock(monkeypatch, reception)
    packet = driver._frame_to_packet(frame(100.0))
    assert packet['dateTime'] == reception
    assert 'windGust10Timestamp' not in packet


def test_missing_frame_time_falls_back_to_wall_clock(monkeypatch):
    driver, _ = station(monkeypatch)
    reception = FIXTURES[0][1]
    set_clock(monkeypatch, reception, delay=0.0)
    original = frame(100.0)
    missing = SimpleNamespace(payload=original.payload, counts=original.counts,
                              transmitter=original.transmitter,
                              channel=original.channel,
                              frequency_offset=original.frequency_offset)
    packet = driver._frame_to_packet(missing)
    assert packet['dateTime'] == reception
    assert packet['windGust10Timestamp'] == reception


def test_future_report_age_is_not_hidden(monkeypatch, caplog):
    driver, _ = station(monkeypatch)
    boundary, reception = FIXTURES[0]
    record = {'dateTime': boundary, 'usUnits': weewx.US,
              'windGust10Timestamp': reception}
    driver.new_archive_record(SimpleNamespace(record=record))
    assert record['windGust10Age'] == boundary - reception
    assert 'timestamp exceeds archive end' in caplog.text
