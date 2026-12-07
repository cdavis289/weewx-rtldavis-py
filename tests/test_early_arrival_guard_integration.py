"""Regression tests for the early arrival guard in Receiver._accept.

Run: PYTHONPATH=bin python -m pytest -q tests/test_early_arrival_guard_integration.py
"""
import pytest
from user import rtldavis_dsp as dsp
from user import rtldavis_receiver as receiver

TX = 7
PERIOD = receiver.transmitter_period(TX)


def candidate(frequency_error=0.0):
    body = bytes([0x80 | TX, 2, 128, 0x25, 0x18, 1])
    return dsp.Candidate(0, body + dsp.crc16(body).to_bytes(2, 'big'), frequency_error)


def primed(tolerance=0.100):
    rx = receiver.Receiver('US', [TX], timing_tolerance=tolerance)
    rx.start(0.0)
    assert rx._accept(candidate(), 1000.0, rx.channel, rx.frequency) is not None
    assert not rx._syncing
    return rx


def snapshot(rx):
    return (tuple(rx._last_visit), tuple(rx._last_hop), rx._deadline,
            rx.channel, rx.frequency, rx.offset, dict(rx.learned),
            tuple(rx.counts), tuple(rx._missed), dict(rx._accepted),
            dict(rx._last_accepted_payload))


def test_receiver_guard_rejects_nov18_candidate_without_state_mutation():
    rx = primed()
    before = snapshot(rx)
    assert rx._accept(candidate(-6152.383), 1002.1773002,
                      rx.channel, rx.frequency) is None
    assert snapshot(rx) == before
    assert rx.diagnostic_counts['timing_early_suppressed'] == 1


def test_receiver_guard_keeps_next_legitimate_frame():
    rx = primed()
    assert rx._accept(candidate(-6152.383), 1002.1773002,
                      rx.channel, rx.frequency) is None
    assert rx._accept(candidate(-12), 1003.0, rx.channel, rx.frequency) is not None
    assert rx._last_visit[0] == pytest.approx(1003.0)


@pytest.mark.parametrize('early_seconds', [0.0, 0.05, 0.25, 0.299])
def test_receiver_guard_allows_normal_and_moderate_early_arrivals(early_seconds):
    rx = primed(0.300)
    assert rx._accept(candidate(), 1003.0 - early_seconds,
                      rx.channel, rx.frequency) is not None


def test_receiver_guard_does_not_block_search_reacquisition():
    rx = primed()
    for _ in range(receiver.MAX_MISSED + 1):
        rx._timeout(rx._deadline)
    assert rx._syncing
    assert rx._accept(candidate(), rx._deadline + 1.0,
                      rx.channel, rx.frequency) is not None
    assert not rx._syncing

@pytest.mark.parametrize('offset', [-0.100, -0.016, 0.0, 0.016, 0.100])
def test_candidate5_accepts_in_window(offset):
    rx = primed()
    assert rx._accept(candidate(), 1003.0 + offset,
                      rx.channel, rx.frequency) is not None


@pytest.mark.parametrize('offset', [-0.101, 0.101, 0.256444])
def test_candidate5_rejects_off_schedule(offset):
    rx = primed()
    before = snapshot(rx)
    assert rx._accept(candidate(), 1003.0 + offset,
                      rx.channel, rx.frequency) is None
    assert snapshot(rx) == before


def test_candidate5_real_false_gust_packet():
    rx = primed()
    payload = bytes.fromhex('ef6e9f29020694cd')
    assert dsp.crc16(payload) == 0
    bad = dsp.Candidate(0, payload, 4095.220260218738)
    before = snapshot(rx)
    assert rx._accept(bad, 1002.743556, rx.channel, rx.frequency) is None
    assert snapshot(rx) == before
    assert rx._accept(candidate(), 1003.0, rx.channel, rx.frequency) is not None
    assert rx.diagnostic_counts['timing_rejection_recovered'] == 1


def test_candidate5_rejection_slot_missed():
    rx = primed()
    assert rx._accept(candidate(), 1002.743556,
                      rx.channel, rx.frequency) is None
    rx._timeout(rx._deadline)
    assert rx.diagnostic_counts['timing_rejection_missed'] == 1
