"""Deterministic behavioral probe for an extracted extension archive.

Invoked by check_package_equivalence.py in isolated Python processes.
The probe itself is external to the archive; all driver code must be loaded
from the selected extracted package.
"""
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy


def main():
    root = Path(sys.argv[1]).resolve()
    mode = sys.argv[2]
    sys.path.insert(0, str(root / "bin"))

    from user import rtldavis as driver
    from user import rtldavis_dsp as dsp
    from user import rtldavis_receiver as receiver

    for module in (driver, dsp, receiver):
        assert Path(module.__file__).resolve().parent == root / "bin/user"

    receiver.Radio.start = lambda self: None
    clock = [1700000000.0]
    driver.time.time = lambda: clock[0]
    driver.time.monotonic = lambda: clock[0] - 1700000000.0

    def station(corrected=True):
        config = {
            "iss_channel": 8,
            "transceiver_frequency": "US",
            "wind_gust10_enabled": corrected,
            "diagnostic_summary_enabled": True,
            "detailed_rf_diagnostics_enabled": mode == "research",
        }
        if mode == "research":
            config.update(wind_validation_enabled=True,
                          wind_hybrid_shadow_enabled=True,
                          wind_indexed_gust_shadow_enabled=True,
                          wind_type9_log_enabled=True,
                          frame_diagnostics_enabled=True)
        result = driver.RtldavisDriver(None, {"Rtldavis": config})
        rx = result._radio.receiver
        rx.start(0.0)
        assert rx.detailed_diagnostics == (mode == "research")
        assert (rx._demodulator.diagnostic_counts is not None) == (mode == "research")
        return result

    def state(rx):
        return {
            "visits": list(rx._last_visit),
            "hops": list(rx._last_hop),
            "deadline": rx._deadline,
            "channel": rx.channel,
            "frequency": rx.frequency,
            "offset": rx.offset,
            "learned": sorted((list(key), value) for key, value in rx.learned.items()),
            "counts": list(rx.counts),
            "missed": list(rx._missed),
            "locked": rx.locked,
            "syncing": rx._syncing,
            "pending": sorted(rx._timing_pending.items()),
            "health": {key: value for key, value in rx.diagnostic_counts.items()
                       if not key.startswith(("timing_accepted_le_",
                                              "timing_rejected_le_",
                                              "timing_shadow_over_"))},
        }

    def crc_payload(body):
        return body + dsp.crc16(body).to_bytes(2, "big")

    def accept(rx, hex_payload, timestamp, channel, frequency, error):
        payload = bytes.fromhex(hex_payload)
        assert dsp.crc16(payload) == 0
        return rx._accept(dsp.Candidate(0, payload, error),
                          timestamp, channel, frequency)

    def capture_cases():
        # Decoded candidate pairs from live Candidate 5 captures. Time is
        # normalized and probation is completed explicitly, not IQ replay.
        cases = [
            ("e700965703002c72", 7, 905933507, 34.45450188573689,
             24, 914463366, "0717cf732019c823", 985.2676446149113,
             287.835, "570096ff7300cbba", -57.03318096778469, .420, 34),
            ("570029ff710b398c", 32, 918478199, -11.607631555951167,
             13, 908944166, "5f03ff0e96efb56b", -4504.096295263808,
             697.044, "570029ff710b398c", -10.602104340438187, -.111, 36),
        ]
        results = []
        for (previous, prev_channel, prev_freq, prev_error, channel,
             frequency, bad, bad_error, early, good, good_error,
             recovery, next_channel) in cases:
            clock[0] = 1700001000.0
            stn = station()
            rx = stn._radio.receiver
            first = accept(rx, previous, 1000, prev_channel, prev_freq, prev_error)
            assert first is not None and rx.locked and not rx._syncing
            rx._probation = None
            assert rx.channel == channel
            before = state(rx)
            first_packet = stn._frame_to_packet(first)
            expected = 1000 + receiver.transmitter_period(7)
            assert accept(rx, bad, expected - early / 1000,
                          channel, frequency, bad_error) is None
            rejected = state(rx)
            assert rejected["visits"] == before["visits"]
            assert rejected["learned"] == before["learned"]
            assert rejected["channel"] == channel
            assert rejected["counts"] == before["counts"]
            assert rejected["health"]["timing_early_suppressed"] == 1
            frame = accept(rx, good, expected + recovery / 1000,
                           channel, frequency, good_error)
            assert frame is not None and frame.payload.hex() == good
            assert rx.channel == next_channel and rx.locked and not rx._syncing
            assert rx.diagnostic_counts["timing_rejection_recovered"] == 1
            clock[0] += 3
            packet = stn._frame_to_packet(frame)
            results.append({"first_packet": first_packet, "before": before,
                            "rejected": rejected, "recovered": state(rx),
                            "packet": packet})
        return results

    def weather_cases():
        results = []
        for corrected in (False, True):
            clock[0] = 1700000000.0
            stn = station(corrected)
            packets = []
            # Type 8 temperature, Type 9 gust, Type A humidity and Type E
            # rain counter payloads exercise the ordinary decoding path.
            bodies = [
                bytes([0x87, 7, 128, 0x25, 0x18, 0]),
                bytes([0x97, 3, 4, 11, 0, 0x10]),
                bytes([0xA7, 5, 128, 0x32, 0x10, 0]),
                bytes([0xE7, 3, 128, 115, 0, 0]),
            ]
            for i, body in enumerate(bodies, 1):
                clock[0] = 1700000000.0 + 3 * i
                frame = receiver.Frame(7, crc_payload(body), 3 * i,
                                       (i,), 0, 0.0)
                packets.append(stn._frame_to_packet(frame))
            assert packets[1]["windGust"] == 11 * driver.MPH_TO_MPS
            assert ("windGust10" in packets[1]) == corrected
            # Use a fresh baseline: the weather sequence may have included rain.
            stn.last_rain_count = None
            stn._rain_candidate = None
            rain = [stn._data_to_packet({"rain_count": count})["rain"]
                    for count in (115, 49, 115, 116)]
            assert rain == [0, None, 0, stn.rain_per_tip]
            stn.stats["activeTrIds"][0] = 7
            stn.stats["last_ts"] = 1700000000
            stn.stats["last_cnt"][0] = 0
            stn.stats["curr_cnt"][0] = 99
            clock[0] = 1700000300
            event = SimpleNamespace(record={"dateTime": int(clock[0]),
                                            "interval": 5,
                                            "usUnits": driver.weewx.METRICWX})
            stn.new_archive_record(event)
            assert event.record["rxCheckPercent"] == 99.0
            results.append({"packets": packets, "rain": rain,
                            "archive": event.record})
        return results

    def iq_cases():
        good = crc_payload(bytes([0x87, 2, 128, 0x25, 0x18, 7]))
        bad = bytearray(good)
        bad[3] ^= 1
        outcomes = []
        for data, expected in ((good, [good.hex()]), (bytes(bad), [])):
            reversed_bits = [int(format(value, "08b")[::-1], 2) for value in data]
            bits = [(value >> bit) & 1 for value in [0xCB, 0x89] + reversed_bits
                    for bit in range(7, -1, -1)]
            burst = numpy.repeat(numpy.array(bits) * 2.0 - 1.0,
                                 dsp.SYMBOL_LENGTH) * 4800.0
            deviation = numpy.concatenate((numpy.zeros(3000), burst, numpy.zeros(3000)))
            fs = receiver.SAMPLE_RATE
            phase = numpy.cumsum(2 * math.pi * (deviation - fs / 4) / fs)
            raw = numpy.empty(2 * len(phase), dtype=numpy.uint8)
            raw[0::2] = numpy.round(127.4 + 60 * numpy.cos(phase))
            raw[1::2] = numpy.round(127.4 + 60 * numpy.sin(phase))
            demodulator = station()._radio.receiver._demodulator
            found = demodulator.feed(raw.tobytes()) + demodulator.flush()
            decoded = [item.payload.hex() for item in found]
            assert decoded == expected
            outcomes.append(decoded)
        return outcomes

    print(json.dumps({"timing": capture_cases(), "weather": weather_cases(),
                      "iq": iq_cases()}, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
