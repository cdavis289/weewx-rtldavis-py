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
    monkeypatch.setattr(rtl.time, 'time', lambda: 1700000200.25)
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: 200.25)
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


def test_archive_diagnostics_disabled_by_default(monkeypatch):
    driver = make_driver(monkeypatch, enabled=True, archive_gust=True)
    packet = driver._frame_to_packet(make_frame(9, 3, 100, gust=11))
    assert set(packet) & set(rtl.WIND_VALIDATION_ARCHIVE_GROUPS) == {'windGust10'}


def make_archive_driver(monkeypatch):
    from configobj import ConfigObj

    monkeypatch.setattr(rtldavis_receiver.Radio, 'start', lambda self: None)
    config = ConfigObj()
    config['Rtldavis'] = {'wind_validation_archive_enabled': 'true'}
    driver = rtl.RtldavisDriver(None, config)
    return driver, config


def test_archive_diagnostics_packet_units_and_report_alignment(monkeypatch):
    driver, config = make_archive_driver(monkeypatch)
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: 200.25)
    monkeypatch.setattr(rtl.time, 'time', lambda: 1700000200.25)
    assert driver._wind_history is not None
    for name in rtl.WIND_VALIDATION_ARCHIVE_GROUPS:
        assert config['Accumulator'][name]['extractor'] == 'last'

    first = driver._frame_to_packet(make_frame(8, 7, 100))
    assert 'windGust10Raw' not in first
    assert 'windGust10Timestamp' not in first
    frame = make_frame(9, 3, 200, gust=11)
    payload = bytearray(frame.payload)
    payload[2] = 4
    frame.payload = bytes(payload)
    packet = driver._frame_to_packet(frame)
    converted = rtl.weewx.units.to_US(packet)
    assert converted['windGust10'] == pytest.approx(12)
    assert converted['windGust10Raw'] == pytest.approx(11)
    assert converted['windGust10RxAtIss'] == pytest.approx(
        first['windSpeed'] / rtl.MPH_TO_MPS)
    assert converted['windGust10Timestamp'] == pytest.approx(1700000200)
    assert converted['windGust10RxSamplesAtIss'] == 2
    assert converted['windGust10RxSpanAtIss'] == 100
    assert converted['windGust10RxSamples'] == 2
    assert converted['windGust5RxSamples'] == 2
    assert converted['windGust10RxSpan'] == 100
    assert 'windGust10Age' not in packet
    metric = rtl.weewx.units.to_METRIC(packet)
    assert metric['windGust10Raw'] == pytest.approx(11 * rtl.MPH_TO_MPS * 3.6)
    assert metric['windGust10Timestamp'] == converted['windGust10Timestamp']
    assert metric['windGust10RxSpanAtIss'] == 100


def test_archive_diagnostics_latest_report_and_rolling_sample(monkeypatch):
    from weewx.accum import Accum, initialize
    from weeutil.weeutil import TimeSpan

    driver, config = make_archive_driver(monkeypatch)
    clock = [100]
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(rtl.time, 'time', lambda: 1700000000 + clock[0])
    initialize(config)
    try:
        acc = Accum(TimeSpan(1700000000, 1700000300))
        for timestamp, message, speed, gust in [
                (100, 9, 10, 20), (200, 9, 3, 11), (250, 8, 30, 0)]:
            clock[0] = timestamp
            frame = make_frame(message, speed, timestamp, gust=gust)
            payload = bytearray(frame.payload)
            payload[2] = 4
            frame.payload = bytes(payload)
            packet = rtl.weewx.units.to_US(driver._frame_to_packet(frame))
            acc.addRecord(packet)
        record = acc.getRecord()
        assert record['windGust10'] == pytest.approx(12)
        assert record['windGust10Raw'] == pytest.approx(11)
        assert record['windGust10Timestamp'] == 1700000200
        assert record['windGust10RxSamplesAtIss'] == 2
        assert record['windGust10RxSpanAtIss'] == 100
        assert record['windGust10RxSamples'] == 3
        assert record['windGust10RxSpan'] == 150
        assert record['windGust10Rx'] > record['windGust10RxAtIss']
        monkeypatch.setattr(driver, '_update_summaries', lambda: None)
        monkeypatch.setattr(driver, '_reset_stats', lambda: None)
        driver.new_archive_record(SimpleNamespace(record=record))
        assert record['windGust10Age'] == 100

        # A new interval with no valid report must not carry forward the
        # previous report bundle, even though rolling receiver data exists.
        clock[0] = 350
        acc = Accum(TimeSpan(1700000300, 1700000600))
        acc.addRecord(rtl.weewx.units.to_US(driver._frame_to_packet(
            make_frame(8, 5, 350))))
        record = acc.getRecord()
        driver.new_archive_record(SimpleNamespace(record=record))
        assert 'windGust10Rx' in record
        for name in ('windGust10', 'windGust10Raw', 'windGust10Timestamp',
                     'windGust10Age', 'windGust10RxAtIss',
                     'windGust10RxSamplesAtIss', 'windGust10RxSpanAtIss'):
            assert name not in record
    finally:
        initialize({})


def test_archive_diagnostics_invalid_report_and_other_channel(monkeypatch):
    driver, _ = make_archive_driver(monkeypatch)
    driver.channels['anemometer'] = 2
    driver.channels['wind_channel'] = 2
    packet = driver._frame_to_packet(make_frame(9, 3, 100, gust=11))
    assert not (set(packet) & set(rtl.WIND_VALIDATION_ARCHIVE_GROUPS))
    frame = make_frame(9, 3, 101, channel=2)
    payload = bytearray(frame.payload)
    payload[5] = 0
    frame.payload = bytes(payload)
    packet = driver._frame_to_packet(frame)
    assert 'windGust10Rx' in packet
    assert 'windGust10Raw' not in packet
    assert 'windGust10' not in packet


def test_archive_diagnostics_reject_conflicting_accumulator(monkeypatch):
    monkeypatch.setattr(rtldavis_receiver.Radio, 'start', lambda self: None)
    with pytest.raises(ValueError, match='last accumulator'):
        rtl.RtldavisDriver(None, {
            'Rtldavis': {'wind_validation_archive_enabled': 'true'},
            'Accumulator': {'windGust10Raw': {'extractor': 'avg'}},
        })


def test_rolling_gust_diagnostics_preserve_packets(monkeypatch, tmp_path):
    monkeypatch.setattr(rtl.time, 'time', lambda: 1700000200.25)
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: 200.25)
    import json

    monkeypatch.setattr(rtldavis_receiver.Radio, 'start', lambda self: None)
    config = {'Rtldavis': {
        'wind_validation_enabled': 'true',
        'gust_diagnostics_enabled': 'true',
        'gust_diagnostics_path': str(tmp_path),
        'gust_capture_after_seconds': '0',
    }}
    driver = rtl.RtldavisDriver(None, config)
    plain = make_driver(monkeypatch, enabled=True)
    for frame in (make_frame(8, 1, 100),
                  make_frame(8, 110, 103),
                  make_frame(8, 1, 106),
                  make_frame(9, 1, 109, gust=2)):
        assert driver._frame_to_packet(frame) == plain._frame_to_packet(frame)
    captures = list(tmp_path.glob('gust-*.json'))
    assert len(captures) == 1
    document = json.loads(captures[0].read_text())
    assert document['metadata']['observation_monotonic'] == 103
    assert set(document['metadata']['receiver_sources']) == {
        'instantaneous', 'windGust5Rx', 'windGust10Rx'}
    assert driver._gust_diagnostics.duplicate_receiver_triggers >= 2



def test_corrected_gust_without_research_observers(monkeypatch):
    driver = make_driver(monkeypatch, archive_gust=True)
    assert driver._wind_history is None
    assert driver._wind_capture is None
    assert driver._gust_diagnostics is None
    packet = driver._frame_to_packet(make_frame(9, 3, 100, gust=11))
    assert packet["windGust"] == pytest.approx(11 * rtl.MPH_TO_MPS)
    assert packet["windGust10"] == pytest.approx(
        round(rtl.calc_wind_speed_ec(11, 128)) * rtl.MPH_TO_MPS)
    assert set(packet) & set(rtl.WIND_VALIDATION_ARCHIVE_GROUPS) == {"windGust10"}


def test_shadow_and_history_do_not_modify_normal_packets(monkeypatch):
    monkeypatch.setattr(rtl.time, 'time', lambda: 1700000200.25)
    monkeypatch.setattr(rtl.time, 'monotonic', lambda: 200.25)
    plain = make_driver(monkeypatch, archive_gust=True)
    research = rtl.RtldavisDriver(None, {"Rtldavis": {
        "wind_gust10_enabled": True,
        "wind_hybrid_shadow_enabled": True,
    }})
    assert research._wind_history is not None
    for frame in (make_frame(8, 7, 100),
                  make_frame(9, 3, 103, gust=11),
                  make_frame(8, 5, 106)):
        assert research._frame_to_packet(frame) == plain._frame_to_packet(frame)
    assert research._wind_history.snapshot(106)["rxSampleCount10"] == 3
