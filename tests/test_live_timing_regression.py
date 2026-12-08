"""Receiver-decision regressions derived from two live Candidate 5 captures.

Times are normalized to the previous accepted frame at 1000 seconds.
These fixtures are decoded payloads, not raw IQ or full receiver state replay.
"""
import pytest

from user import rtldavis_dsp as dsp
from user import rtldavis_receiver as receiver


@pytest.mark.parametrize("detailed", [False, True])
@pytest.mark.parametrize(
    "previous,previous_channel,previous_frequency,previous_error,"
    "channel,frequency,bad,bad_error,early_ms,good,good_error,recovery_ms,"
    "next_channel",
    [
        pytest.param(
            "e700965703002c72", 7, 905933507, 34.45450188573689,
            24, 914463366, "0717cf732019c823", 985.2676446149113,
            287.835, "570096ff7300cbba", -57.03318096778469,
            0.420, 34, id="20261208T025428Z",
        ),
        pytest.param(
            "570029ff710b398c", 32, 918478199, -11.607631555951167,
            13, 908944166, "5f03ff0e96efb56b", -4504.096295263808,
            697.044, "570029ff710b398c", -10.602104340438187,
            -0.111, 36, id="20261208T101207Z",
        ),
    ],
)
def test_live_timing_rejection_preserves_slot(
    previous, previous_channel, previous_frequency, previous_error,
    channel, frequency, bad, bad_error, early_ms, good, good_error,
    recovery_ms, next_channel, detailed,
):
    tx = 7
    rx = receiver.Receiver("US", [tx], timing_tolerance=0.100,
                           detailed_diagnostics=detailed)
    rx.start(0.0)
    assert (rx._demodulator.diagnostic_counts is not None) == detailed

    def candidate(payload, error):
        payload = bytes.fromhex(payload)
        assert dsp.crc16(payload) == 0
        return dsp.Candidate(0, payload, error)

    prior = candidate(previous, previous_error)
    assert rx._accept(prior, 1000.0, previous_channel,
                      previous_frequency) is not None
    assert not rx._syncing
    assert rx.locked
    # The captures were taken after acquisition probation completed.
    # Normalize only that state; this is not a full historical replay.
    rx._probation = None
    assert rx.channel == channel
    expected = 1000.0 + receiver.transmitter_period(tx)

    def state():
        return (
            tuple(rx._last_visit), tuple(rx._last_hop), rx._deadline,
            rx.channel, rx.frequency, rx.offset, dict(rx.learned),
            tuple(rx.counts), tuple(rx._missed), dict(rx._accepted),
            dict(rx._last_accepted_payload), rx.locked, rx._syncing,
            rx._probation,
        )

    before = state()
    rejected_before = rx.diagnostic_counts["timing_early_suppressed"]
    recovered_before = rx.diagnostic_counts["timing_rejection_recovered"]
    assert rx._accept(candidate(bad, bad_error),
                      expected - early_ms / 1000, channel, frequency) is None
    assert state() == before
    assert rx.diagnostic_counts["timing_early_suppressed"] == rejected_before + 1
    assert rx._timing_pending[tx] == pytest.approx(expected)

    arrival = expected + recovery_ms / 1000
    frame = rx._accept(candidate(good, good_error), arrival, channel, frequency)
    assert frame is not None
    assert frame.payload == bytes.fromhex(good)
    assert rx._last_visit[0] == pytest.approx(arrival)
    assert rx.counts[0] == before[7][0] + 1
    assert rx.channel == next_channel
    assert not rx._syncing
    assert rx.locked
    assert rx._probation is None
    assert tx not in rx._timing_pending
    assert rx.diagnostic_counts["timing_rejection_recovered"] == recovered_before + 1

    timing_keys = [key for key in rx.diagnostic_counts
                   if key.startswith(("timing_accepted_le_",
                                      "timing_rejected_le_",
                                      "timing_shadow_over_"))]
    assert bool(timing_keys) == detailed
    if detailed:
        assert sum(rx.diagnostic_counts[key] for key in timing_keys
                   if key.startswith("timing_rejected_le_")) == 1
        assert rx.diagnostic_counts["timing_accepted_le_25_ms"] == 1
