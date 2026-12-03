"""Driver integration tests for optional passive wind validation."""

from types import SimpleNamespace

import pytest

from user import rtldavis as rtl
from user import rtldavis_receiver


def make_driver(monkeypatch, enabled=False, archive_gust=False):
    monkeypatch.setattr(
        rtldavis_receiver.Radio, 'start', lambda self: None
    )
    return rtl.RtldavisDriver(None, {
        'Rtldavis': {
            'wind_validation_enabled': str(enabled).lower(),
            'wind_gust10_enabled': str(archive_gust).lower()
        }
    })


def make_frame(message, speed, timestamp, channel=1, gust=0):
    payload = bytearray(8)
    payload[0] = (message << 4) | (channel - 1)
    payload[1] = speed
    payload[2] = 128
    if message == 9:
        payload[3] = gust
        payload[5] = 0x10

    return SimpleNamespace(
        payload=bytes(payload),
        time=timestamp,
        counts=(1, 1, 1, 1),
        transmitter=channel - 1,
        channel=1,
        frequency_offset=0,
    )


def test_disabled_by_default(monkeypatch):
    driver = make_driver(monkeypatch)
    assert driver._wind_history is None


def test_wind_history_records_decoded_speed(monkeypatch):
    driver = make_driver(monkeypatch, enabled=True)

    frame = make_frame(8, 7, 100)
    packet = driver._frame_to_packet(frame)
    result = driver._wind_history.snapshot(100)

    assert result["rxSampleCount10"] == 1
    assert result["rxWindGust10"] == pytest.approx(
        packet["windSpeed"] / rtl.MPH_TO_MPS
    )


def test_iss_gust_recorded_without_packet_changes(monkeypatch):
    driver = make_driver(monkeypatch, enabled=True)

    frame = make_frame(9, 3, 100, gust=11)
    packet = driver._frame_to_packet(frame)
    result = driver._wind_history.snapshot(100)

    assert result["issWindGust10"] == 11
    assert result["rxSampleCount10"] == 1
    assert packet["windGust"] == pytest.approx(
        11 * rtl.MPH_TO_MPS
    )


def test_separate_anemometer_channel(monkeypatch):
    driver = make_driver(monkeypatch, enabled=True)
    driver.channels["anemometer"] = 2
    driver.channels["wind_channel"] = 2

    driver._frame_to_packet(make_frame(8, 30, 100, channel=1))
    result = driver._wind_history.snapshot(100)
    assert result["rxSampleCount10"] == 0

    driver._frame_to_packet(make_frame(8, 5, 101, channel=2))
    result = driver._wind_history.snapshot(101)
    assert result["rxSampleCount10"] == 1


def test_disabled_and_enabled_packets_match(monkeypatch):
    disabled = make_driver(monkeypatch)
    enabled = make_driver(monkeypatch, enabled=True)

    frame = make_frame(9, 3, 100, gust=11)

    assert disabled._frame_to_packet(frame) == enabled._frame_to_packet(frame)


@pytest.mark.parametrize("raw, direction", [(0, 0), (2, 128), (11, 4),
                                           (58, 110), (117, 165), (151, 128)])
def test_corrected_gust_is_opt_in_and_raw_unchanged(monkeypatch, raw, direction):
    driver = make_driver(monkeypatch, enabled=True, archive_gust=True)
    frame = make_frame(9, 3, 100, gust=raw)
    payload = bytearray(frame.payload)
    payload[2] = direction
    frame.payload = bytes(payload)
    packet = driver._frame_to_packet(frame)
    expected = round(rtl.calc_wind_speed_ec(raw, direction))
    assert packet["windGust"] == pytest.approx(raw * rtl.MPH_TO_MPS)
    assert packet["windGust10"] == pytest.approx(expected * rtl.MPH_TO_MPS)
    result = driver._wind_history.snapshot(100)
    assert result["issWindGust10"] == pytest.approx(raw)
    assert result["issWindGust10Corrected"] == pytest.approx(expected)
    assert rtl.weewx.units.obs_group_dict["windGust10"] == "group_speed"
    converted = rtl.weewx.units.to_US(packet)
    assert converted["windGust10"] == pytest.approx(expected)


def test_gust_correction_known_table_value(monkeypatch):
    driver = make_driver(monkeypatch, archive_gust=True)
    frame = make_frame(9, 3, 100, gust=11)
    payload = bytearray(frame.payload)
    payload[2] = 4
    frame.payload = bytes(payload)
    packet = driver._frame_to_packet(frame)
    assert packet["windGust10"] == pytest.approx(12 * rtl.MPH_TO_MPS)


def test_independent_gust_disabled_by_default(monkeypatch):
    driver = make_driver(monkeypatch, enabled=True)
    packet = driver._frame_to_packet(make_frame(9, 3, 100, gust=11))
    assert "windGust10" not in packet
    assert driver._wind_history.snapshot(100)["issWindGust10Corrected"] is not None


def test_independent_gust_respects_wind_channel_and_missing_reports(monkeypatch):
    driver = make_driver(monkeypatch, enabled=True, archive_gust=True)
    driver.channels["anemometer"] = 2
    driver.channels["wind_channel"] = 2
    packet = driver._frame_to_packet(make_frame(9, 3, 100, channel=1, gust=11))
    assert "windGust10" not in packet
    assert "windGust" not in packet
    frame = make_frame(9, 3, 101, channel=2)
    payload = bytearray(frame.payload)
    payload[5] = 0
    frame.payload = bytes(payload)
    packet = driver._frame_to_packet(frame)
    assert "windGust10" not in packet
    packet = driver._frame_to_packet(make_frame(9, 3, 102, channel=2, gust=11))
    assert "windGust10" in packet
    assert "windGust10" not in driver._frame_to_packet(make_frame(8, 3, 103, channel=2))


def test_archive_accumulator_uses_latest_corrected_gust(monkeypatch):
    from weewx.accum import Accum
    from weeutil.weeutil import TimeSpan

    driver = make_driver(monkeypatch, archive_gust=True)
    acc = Accum(TimeSpan(0, 300))
    for timestamp, gust in [(100, 20), (200, 11)]:
        frame = make_frame(9, 3, timestamp, gust=gust)
        payload = bytearray(frame.payload)
        payload[2] = 4
        frame.payload = bytes(payload)
        packet = rtl.weewx.units.to_US(driver._frame_to_packet(frame))
        packet["dateTime"] = timestamp
        acc.addRecord(packet)
    result = acc.getRecord()
    assert result["windGust10"] == pytest.approx(12)
    assert result["windGust"] == pytest.approx(20)
