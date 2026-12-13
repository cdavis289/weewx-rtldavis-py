# Triggered wind sample evidence

Diagnostic package only; disabled by default. Requires the indexed gust
shadow. No weather observation, archive schema or RF decisions are changed.

```ini
wind_indexed_gust_shadow_enabled = True
wind_sample_capture_enabled = True
wind_sample_capture_path = /data/wind-sample-captures
wind_sample_history_seconds = 900
wind_sample_history_max_records = 1024
wind_sample_capture_post_seconds = 300
wind_sample_capture_max_bytes = 26214400
wind_sample_capture_max_pending = 4
```

An unexplained uplift in a coverage-qualified indexed archive triggers a
snapshot of the preceding 15 minutes and subsequent five minutes of decoded
frames. Half-up nearest-integer compatibility uses absolute tolerance 1e-9
mph; this is an unverified ISS hypothesis, not a weather selection policy.
The observer captures decoded frame timestamps, payload, transmitter, speed,
indexed sample disposition, gust and index when available. It cannot observe
frames dropped before decoding or establish why the ISS reported a peak.
Missing samples must be investigated against receiver diagnostics.

The rolling and post buffers, pending captures and writer queue are bounded.
Clock discontinuities end pending captures and reset history. Shutdown
finalizes pending evidence with an explicit completion reason. A single
asynchronous writer retains prior files and refuses new files when its
dedicated directory budget is exhausted. Counters are logged with diagnostic
summaries. Short or truncated histories are explicitly marked. Capture files
are JSON, separate from the existing continuous JSONL wind capture.

Each observed decoded frame has a sequence number. Sample disposition is returned
by the indexed history observer itself, not inferred from its most recent entry.
Nonfinite diagnostic values are represented by null plus a nonfinite flag.


Schema version 2 adds a separate RF slot timeline, recorded on the receiver
thread, with a bounded lock-protected history (four times the frame history
record limit). Accepted frames, timing-rejected candidates, missed prediction
deadlines and synchronization resets carry monotonic timestamps, zero-based
transmitter IDs and expected visit times where available. The capture also
identifies the configured wind transmitter. Accepted slot timestamps match
decoded frame monotonic timestamps; missing slots use the predicted visit
rather than the timeout timestamp when correlating with occurrence windows.
Sequence numbers distinguish repeated records and deduplicate the trigger
boundary. Eviction counters expose possible incomplete RF evidence. This
observer does not change scheduling or acceptance. A synchronization reset
or incomplete timeline must not be interpreted as proof of full RF coverage.
