# Configuration reference

Options belong in `[Rtldavis]` in `weewx.conf`.

| Option | Default | Meaning |
| --- | --- | --- |
| `driver` | | Must be `user.rtldavis`. |
| `transceiver_frequency` | `EU` | `EU`, `US` or `NZ`. |
| `iss_channel` | `1` | ISS transmitter channel, 1 through 8. |
| `anemometer_channel` | `0` | Separate wind transmitter, 1 through 8; 0 uses ISS wind. |
| `leaf_soil_channel` | `0` | Leaf/soil transmitter, 1 through 8; 0 disables it. |
| `temp_hum_1_channel`, `temp_hum_2_channel` | `0` | Extra temperature/humidity transmitters; 0 disables them. |
| `rain_bucket_type` | `1` | 1 for 0.2 mm, 0 for 0.01 inch per tip. |
| `device` | `0` | Dongle index, counted from 0, or the dongle's serial number. |
| `gain` | `auto` | Tuner gain in dB, or `auto`. The nearest gain the tuner supports is used. |
| `ppm` | `0` | Expected frequency error of the dongle in ppm. The frequency search starts there. |
| `debug_parse`, `debug_rain` | `0` | Parser detail level 0–3 and rain debug messages. WeeWX debug logging must also be enabled. |
| `debug_rtld` | `0` | 1 or more logs every hop and frame of the receiver. WeeWX debug logging must also be enabled. |
| `save_pct_good_per_transmitter` | `False` | Archive reception percentages for up to four active transmitters. |
| `log_humidity_raw` | `False` | Log changes in the unconverted humidity value. |
| `sensor_map` | built-in mapping | Nested mapping from WeeWX field names to decoded observations. Entries are merged into the built-in mapping. |

`weectl station reconfigure --driver=user.rtldavis` asks for
`transceiver_frequency`, `iss_channel` and `rain_bucket_type`. It proposes
bucket type 0 for the US band and 1 otherwise.

## Frequency correction

Until the first frame arrives, the receiver searches five tuning offsets around
`ppm`: 0, -60, +60, +120 and -120 kHz. Each step lasts one synchronization
period: 18 seconds in the EU band and 136 seconds in the US and NZ bands with
an ISS on channel 1, up to 21 and 159 seconds on channel 8. Once a frame arrives, the receiver corrects the tuning for each
transmitter and channel from the frequency error of every frame. The log
reports the offset found, in kHz and ppm.

Set `ppm` only to shorten the search for a dongle known to be far off, or to
avoid the EU limitation in the README. The receiver never changes the dongle's
own frequency correction.

## Observations

Standard output includes temperature, humidity, wind speed/direction, transmitter
reported gust, rain, rain rate, radiation, UV and transmitter battery status.
Rain comes only from `iss_channel`, wind only from the selected wind transmitter.
Wind speed has a resolution of 1/16 mph from transmitters that send it, such
as newer Vantage Vue ISS, and of 1 mph from the others.
`windGust` is the ISS's stored peak, whose reporting window is defined by the
transmitter. Its direction is unavailable. WeeWX still aggregates LOOP wind
samples for archive records. This legacy mapping remains unchanged by the
optional corrected `windGust10` observation described below.

Extra stations provide `temp_1`, `temp_2`, `humid_1`, `humid_2`, `soil_temp_1` through
`soil_temp_4`, `soil_moisture_1` through `soil_moisture_4`, `leaf_temp_1`,
`leaf_temp_2`, `leaf_wetness_1` and `leaf_wetness_2`. Configure output fields in
`[[sensor_map]]`. The default mapping is in `RtldavisDriver.DEFAULT_SENSOR_MAP`.
An I2C BMP280 or BME280 requires its own WeeWX service; this driver reads no I2C sensor.

## Legacy database fields

For existing databases, diagnostic mappings retain the original field aliases:

| Decoded observation | Database field | Unit |
| --- | --- | --- |
| `pct_good_0` … `pct_good_2` | `extraTemp1` … `extraTemp3` | percent |
| `pct_good_3` | `leafTemp2` | percent |
| `freqError0` … `freqError4` | `consBatteryVoltage`, `hail`, `hailRate`, `heatingTemp`, `heatingVoltage` | hertz |

These fields have diagnostic units when the driver loads. Do not also use them
for their usual temperature, battery or precipitation meanings. Give additional
observations different output names and add matching database columns and WeeWX
unit groups. Overall reception uses the standard `rxCheckPercent` field.

Reception statistics start after the first archive establishes a baseline.
They count the first four configured transmitters, ordered by channel. A silent
transmitter contributes zero reception.

`freqError0` … `freqError4` hold the learned offset in Hz of one transmitter on
each of the five EU channels, from the channel's table frequency. With several
transmitters, the stored transmitter changes every two days. US and NZ offsets
are not stored. The values ride on the observation packet of the same frame.

## Rejected readings

The receiver checks the frame CRC. One burst can decode at several sample
offsets; the payload most of these decodes agree on is used, and a second
frame from the same transmitter within two seconds is ignored. Frames of eight
zero bytes, which pass the CRC, are discarded. The driver discards frames whose
message type no transmitter sends: 0, 1, 0xB, 0xD and 0xF from an ISS,
anemometer or temperature/humidity station.

Rain counter changes below zero are treated as wraparound only below -100.
Changes above 60 tips are rejected. Rejected counters do not replace the last
valid baseline; repeating the rejected value establishes a new baseline with
zero rain. A reset or long reception gap can lose rain because the seven-bit
counter cannot distinguish every wrap from corruption.

Digital temperature sentinels `0xFFC` and `0xFF8`, invalid thermistor resistances,
and zero rain-tip intervals produce missing observations.
CRC and timing checks cannot reject every plausible, isolated corrupt frame.
Use WeeWX's `[StdQC]` for local observation ranges.


## Optional corrected transmitter gust archive

The Type 9 gust is calibrated with the same Envoy table used for instantaneous
wind speed (WeatheredScientist/weewx-rtldavis issue #620). Type 9 contains no
direction for the historical peak, so its current raw direction byte is used
as an approximation. The correction is rounded to whole mph before conversion
to METRICWX. This is a calibration, not a plausibility filter; erroneous peaks
can still be reported.

By default the additional observation is disabled. The existing raw
`windGust` mapping, raw gust capture triggers, and standard instantaneous
wind speed are unchanged.

    [Rtldavis]
        wind_gust10_enabled = false

To store the additional field in an existing database:

1. Back up the database, verify its integrity, and stop the writer.
2. Using the installed WeeWX version, the same configuration and **the same
   timezone as the production WeeWX process**, check whether `windGust10`
   already exists. If absent, run the supported command (example):

       weectl database add-column windGust10 --config=/data/weewx.conf --binding=wx_binding

   A day-summary manager also creates the scalar daily summary table.
   For a new archive, either include the REAL column in the chosen schema or
   add it once the archive is created. This driver never modifies schemas
   automatically.
3. Set `wind_gust10_enabled = true` and start WeeWX. Verify fresh archive rows
   and unit conversion, and verify the standard gust observation is unchanged.
   Do not backfill historical values from averaged wind direction.

WeeWX 5.6 uses the last-value accumulator extractor for `windGust10`: it is
the latest corrected transmitter rolling peak in the interval, not a new
maximum of overlapping rolling windows. Do not substitute it for standard
gust statistics without a separate selection policy. Custom sensor maps
can override the default mapping. Existing external consumers may ignore or
need to be configured for the new field.

## Optional wind validation history (experimental)

Disabled by default. This feature records rolling decoded wind-speed maxima and the latest type-9 gust from the configured wind transmitter. Unless the separate archive option below is enabled, it does not filter observations, change LOOP packets, or modify archive records.

Configuration:

    [Rtldavis]
        wind_validation_enabled = false
        wind_validation_summary_seconds = 60

When enabled, the driver logs a summary every 60 seconds by default, including receiver five- and ten-minute maxima, raw transmitter-reported gust
(`tx10`), Envoy-corrected transmitter gust (`tx10_corrected`), receiver maximum
at the latest transmitter report (`rx10_at_iss`), report age, freshness, and sample counts.
Compare fresh reports with adequate receiver history; the report-time receiver
maximum is retained until the next valid Type 9 report.

The internal field name issWindGust10 refers to the configured wind transmitter, which may be a separate anemometer rather than the ISS. The transmitter reporting window and receiver rolling window may not align. Missing RF frames can also make receiver maxima incomplete. These comparisons are diagnostic only.

## Optional permanent wind validation observations

Enable with:

    [Rtldavis]
        wind_validation_archive_enabled = true

This is disabled by default. Enabling it also enables wind history,
periodic wind validation summaries and the corrected `windGust10` mapping.
It does not change standard windSpeed, windGust, windGustDir or gust capture
thresholds. The driver supplies last-value extractors in memory before
StdArchive initializes; do not override these with other extractors or
remap the reserved diagnostic names in sensor_map.

The following scalar observations are stored in the configured archive
unit system. Speed fields are converted by WeeWX as usual.

| Observation | Meaning | Unit |
| --- | --- | --- |
| windGust10 | Latest corrected transmitter peak | speed |
| windGust10Raw | Latest raw transmitter peak | speed |
| windGust5Rx | Rolling receiver five-minute maximum at last wind sample | speed |
| windGust10Rx | Rolling receiver ten-minute maximum at last wind sample | speed |
| windGust10RxAtIss | Receiver maximum at latest valid Type 9 report | speed |
| windGust10Age | Archive end minus report reception timestamp (nonnegative) | second |
| windGust10Timestamp | Estimated host reception time of latest valid Type 9 report | Unix epoch seconds |
| windGust5RxSamples | Receiver five-minute sample count at last wind sample | count |
| windGust10RxSamples | Receiver ten-minute sample count at last wind sample | count |
| windGust10RxSpan | Receiver history span at last wind sample | second |
| windGust10RxSamplesAtIss | Receiver ten-minute sample count at latest Type 9 report | count |
| windGust10RxSpanAtIss | Receiver history span at latest Type 9 report | second |

The report-specific fields are emitted together on each valid Type 9
report and archived from the latest such report in the interval.
An interval without a valid report has no report-specific values; previous
reports are not copied forward. Rolling receiver fields are taken from
the last wind observation in that archive interval, not necessarily the
report time or exact archive boundary. Report age is computed from the
archived report timestamp, not from live history that may have advanced
past the archive boundary. Reception time is estimated by translating the
receiver's monotonic frame timestamp using the host clock; it is not an
ISS measurement timestamp and wall-clock adjustments may affect it.
Age is clamped at zero for subsecond rounding or clock differences.
Incomplete history is retained as evidence; counts and spans indicate
coverage but do not establish complete RF reception or exact transmitter
window alignment. No gust validation or rejection is performed.

For a new archive include all twelve REAL columns and corresponding scalar
daily summaries in the schema. For an existing archive:

1. Stop the writer, back up the database and verify integrity.
2. Use the installed WeeWX version, configuration and station timezone.
   Inspect the existing columns and add only missing names individually
   using `weectl database add-column NAME --config=/data/weewx.conf
   --binding=wx_binding`. A DaySummaryManager creates scalar daily summary
   tables. If `windGust10` already exists, only the other eleven columns
   need adding.
3. Enable the option, restart, verify fresh values, archive units, missing
   report handling, daily summary tables, and unchanged standard gusts.

The driver never migrates databases automatically. Historical values stay
NULL; do not backfill them from unrelated archive observations. External
publishers and reports may need separate configuration. These observations
are intended for diagnostics, not as a substitute for standard gust
statistics. Keep timestamp and age fields out of ordinary weather graphs
unless explicitly desired.

## Optional gust-anomaly evidence capture

Disabled by default. This is a diagnostic recorder, **not** a wind filter:
all gusts continue into WeeWX unchanged. Captures contain decoded eight-byte
Davis payloads and receiver metadata, **not** raw SDR IQ samples. The feature
uses bounded history, capture duration, frame and event counts, and pending
captures. Completed JSON files are written atomically and subject to retention limits. Ensure the destination directory is writable and persistent.

```ini
[Rtldavis]
    gust_diagnostics_enabled = false
    gust_diagnostics_path = /data/gust-diagnostics
    gust_absolute_threshold_mph = 50
    gust_ratio_threshold = 5
    gust_ratio_minimum_mph = 25
    gust_capture_before_seconds = 300
    gust_capture_after_seconds = 60
    gust_diagnostics_max_files = 100
    gust_capture_max_frames = 4096
    gust_capture_max_events = 128
    gust_capture_max_pending = 8
    gust_capture_max_seconds = 180
```

A type-9 frame at or above the absolute threshold triggers capture immediately.
At archive close, a high gust can also trigger capture when its ratio to the
five-minute average wind speed exceeds the configured threshold. Relative
checks require a positive average speed. Evidence includes frames received
before and after the trigger, subject to the configured window and the receiver
actually receiving those frames. The capture file is finalized after the
post-trigger window or when the driver closes normally. A diagnostic write
failure is logged but does not affect weather readings.

Overlapping triggers can extend an active capture up to the configured
maximum post-trigger duration (at least the configured after-window).
Frame and event limits discard oldest entries. Failed writes are queued
for retry; a full pending queue discards its oldest capture. Unwritten
memory evidence may be lost on restart. Fractional speeds are preserved
in threshold comparisons.


## Optional RF frame diagnostics (experimental)

```ini
[Rtldavis]
    frame_diagnostics_enabled = false
```

When enabled, log diagnostic-only labels for accepted frames: identical or
changed payloads received on the same transmitter channel within 500 ms, and
out-of-bounds decoded temperature, humidity, wind, or UV readings. The driver
still forwards all observations unchanged. Counters are held in memory and
accessible at `driver._frame_diagnostics.counts` for test inspection.

**Scope:** This is not a direct port of Go's CRC, burst or time gates. The
Python receiver already rejects second decodes inside its own 2.5-second
burst guard, before the WeeWX driver sees them. Consequently these counters
measure only frames reaching the driver, and cannot quantify pre-acceptance
CRC failures or suppressed bursts. Do not compare these counts directly with
Go decoder statistics. Reception percentages are unchanged.


## Receiver diagnostic counters

Receiver counters are independent of optional capture features and are
included in periodic summaries when enabled.

| Counter | Meaning |
| --- | --- |
| `accepted` | Accepted frames. |
| `burst_suppressed` | Burst guard rejections. |
| `burst_identical`, `burst_different` | Suppressed candidates classified by payload equality. |
| `timing_early_suppressed` | Candidates rejected more than 300 ms before their predicted visit. |
| `missed_predictions` | Missed expected frame visits. |
| `sync_losses` | Synchronization or frequency-lock loss events. |
| `sync_acquired` | Synchronization acquisitions. |

The early guard is exempt during acquisition and reacquisition. Rejected
candidates do not re-anchor the schedule or update learned offsets.
The timing counter is initialized to zero; CRC counters are separate.

## Periodic RF diagnostic summaries

```ini
[Rtldavis]
    diagnostic_summary_enabled = false
    diagnostic_summary_seconds = 300
```

When enabled, the driver logs interval deltas for accepted frames, suppressed
bursts (identical and differing payloads), demodulator CRC-valid, CRC-failed,
and zero-payload threshold attempts, and optional frame-level flags. These are
**threshold attempts**, not independent over-the-air frames, and cannot be
compared directly with Go's CRC or reception counts. The original decoding,
frame acceptance, and `rxCheckPercent` calculation remain unchanged.
The first summary includes counts accumulated since the receiver started.

### Detailed RF accounting

By default, detailed RF accounting (CRC threshold attempts, absolute timing
histograms and shadow timing thresholds) is enabled if periodic RF summaries
or receiver captures are enabled. With neither enabled, it is skipped.
To request basic health summaries without detailed accounting:

```ini
[Rtldavis]
    diagnostic_summary_enabled = true
    detailed_rf_diagnostics_enabled = false
```

Basic counters (accepted frames, burst suppressions, early/late rejections,
rejection outcomes, missed predictions, synchronization and USB health)
remain available. Absent detailed counters are omitted, not reported as zero.
Receiver captures always enable detailed accounting to retain evidence
compatibility. Existing summary/capture configurations retain their previous
counter fields without changes. The actual timing guard and CRC checks remain
active regardless of the accounting setting. The standalone Python Receiver
and Demodulator constructors retain their detailed-accounting defaults for
compatibility with existing callers.

The periodic summary also includes:

- Early timing guard suppressions, including zero-count intervals.
- Missed frame predictions, synchronization losses and acquisitions.
- USB zero sample blocks and dropped sample blocks.
- USB stream restarts and tuning errors.
- Maximum USB queue depth since the radio was initialized, reported
  separately as a cumulative high-water mark rather than an interval delta.

Synchronization acquisition, loss, frequency lock loss and probation
failure are reported in the normal driver log. Acquisition events include
elapsed acquisition and recovery durations when available.

These diagnostics do not require an A/B experiment recorder. Periodic
summaries are disabled by default.

## Optional receiver diagnostic capture

Disabled by default. Receiver event metadata is held in bounded memory
and saved atomically after synchronization anomalies. No raw IQ is saved.

```ini
[Rtldavis]
    receiver_diagnostics_enabled = false
    receiver_diagnostics_path = /data/phase-c-diagnostics
    receiver_before_seconds = 180
    receiver_after_seconds = 60
    receiver_max_events = 20000
    receiver_sample_summary_seconds = 1
    receiver_max_pending = 8
    receiver_max_files = 100
```

Evidence includes candidate acceptance and rejection, early timing guard
metadata, demodulation statistics, synchronization and hardware timing.
The history duration is an upper bound: high event rates may exhaust the
count limit sooner. Repeated triggers do not extend an active capture.
Persistence runs on the WeeWX loop thread, not the RF producer.

## Shared diagnostic storage retention

```ini
[Rtldavis]
    diagnostic_storage_max_bytes = 52428800
    diagnostic_cleanup_seconds = 300
    diagnostic_write_retry_seconds = 30
```

The combined default budget is 50 MiB. Retention first enforces each
collector's file-count limit, then removes oldest remaining captures by
modification time until the combined budget is met. Cleanup runs at
startup, after successful writes and periodically. Failed writes are
retried after the configured delay.

Only recognized completed capture filenames in enabled collectors are
eligible. Unrelated files, symlink entries, historical A/B files and logs
are excluded. Disabled collectors are not cleaned. This is a retention
limit, not a hard filesystem quota: temporary files and writes may exceed
it, and filesystem errors may prevent enforcement. Zero bytes retains no
completed captures; an oversized capture may be removed immediately.

## Historical A/B diagnostics

The Go/Python comparison recorder has been removed from the production
driver. Its former `ab_*` configuration options are no longer used and
should be removed from existing configurations.

Historical experiment data is not modified or deleted by this change.
See the [development history](development-history.md) and the historical
[A/B crossover procedure](ab-crossover-test.md) for background.


### Standalone receiver health and diagnostic persistence

Periodic RF health summaries include USB read mode, connection status,
synchronization status, frequency-lock status, frequency offset,
last accepted frame age and decoded-frame queue depth.

The `usb_reconnections` counter records successful device reopenings
after the initial connection. It is separate from
`usb_stream_restarts`, which records stream restarts within a session.

When receiver diagnostics are enabled, routine sample-processing events
are aggregated according to `receiver_sample_summary_seconds`:

- `1` (default): one-second sample-processing summaries.
- `0`: individual sample-processing records.
- Larger values: longer aggregation intervals.

Processing errors and other RF diagnostic events remain individual
records. Summaries retain sample counts, total sample bytes, latency
totals and maximum latency and queue-depth measurements.

Other diagnostic events can split aggregation intervals. The configured
pre-trigger duration is a target, subject to the bounded event limit
and actual receiver activity.

Routine persistence writes at most one capture per persistence call.
Graceful shutdown stops the radio and attempts to persist pending and
active captures. Active captures finalized before their scheduled end
are marked `incomplete`.

Shutdown bypasses the normal retry delay, but evidence cannot be
guaranteed to survive forced termination or unavailable storage.

Periodic diagnostic summaries report capture write failures and
dropped captures when the corresponding collectors are enabled.

The shared capture storage budget and retention policies remain
unchanged. Persistence remains synchronous on the consumer thread.


### Legacy receiver diagnostic configuration

The production `receiver_*` diagnostic settings replace the
previous `phase_c_*` settings. Existing configurations remain
supported. When both names are configured, the production
`receiver_*` setting takes precedence.

The default capture directory remains `/data/phase-c-diagnostics`
for compatibility with existing deployments and volume mounts.

New captures use the `receiver-` filename prefix. Historical
`phase-c-` captures remain recognized by diagnostic retention
and count toward the same storage limits.


## Experimental wind observation capture and hybrid gust validation

The Candidate 4 experimental implementation provides optional wind
observation capture, offline replay and diagnostic hybrid gust selection.
These features are disabled by default and do not modify standard
weather observations.

### Wind observation capture

```ini
[Rtldavis]
    wind_capture_enabled = false
    wind_capture_path = /data/wind-captures
    wind_capture_duration_seconds = 3600
    wind_capture_max_bytes = 26214400
    wind_capture_queue_size = 1024
```

| Option | Description |
| --- | --- |
| `wind_capture_enabled` | Enable one capture session per driver startup. |
| `wind_capture_path` | Directory for versioned JSON Lines capture files. |
| `wind_capture_duration_seconds` | Capture duration, from 1 to 86400 seconds. |
| `wind_capture_max_bytes` | Storage budget for wind capture files, minimum 4096 bytes. |
| `wind_capture_queue_size` | Bounded observation queue, from 1 to 65536 records. |

The capture records accepted wind-bearing frames after decoding,
including the original RF payload, transmitter identifier, monotonic
observation timestamp, estimated UTC timestamp, decoded wind speed,
raw speed, fractional speed, wind direction, raw and corrected ISS
gusts, and frequency offset.

All captured wind speeds are expressed in mph.

A background writer handles filesystem operations. If its queue
becomes full, observations are dropped rather than waiting for queue
capacity. Capture accounting identifies dropped observations and
write failures.

Existing capture files are preserved. Capture stops when the storage
budget is exhausted. Use a dedicated directory for each receiver;
the storage budget assumes one writer per directory.

A graceful driver shutdown drains the observation queue subject to
the bounded shutdown timeout. Unexpected process termination may
leave a capture without its final summary.

Capture can operate independently of wind validation, archive
diagnostics and hybrid shadow mode.

### Hybrid gust shadow mode

```ini
[Rtldavis]
    wind_hybrid_shadow_enabled = false
    wind_validation_summary_seconds = 60
```

Shadow mode enables passive receiver wind history and periodically
logs an experimental ten-minute hybrid gust.

The selected gust is not written into standard `windGust` or
`windGust10` observations. Existing archive diagnostics retain
their established meanings.

When both a fresh ISS report and its aligned receiver window
qualify, the selected gust is the maximum of the raw ISS gust
and the aligned receiver maximum.

When the ISS report is fresh but the aligned receiver window
does not qualify, the raw ISS gust is retained.

When the ISS report is missing or stale, a qualified current
receiver window may supply the selected gust. Otherwise the
selected gust is unavailable.

### Qualification criteria

| Criterion | Threshold |
| --- | --- |
| Receiver history window | 600 seconds |
| Minimum receiver sample count | 180 |
| Minimum receiver history span | 590 seconds |
| Maximum receiver history span | 600 seconds |
| Maximum ISS report age | 120 seconds |
| Strict maximum uncovered window gap | 12 seconds |
| Maximum current receiver sample age for fallback | 10 seconds |

Maximum-gap calculations include the leading and trailing
boundaries of the receiver history window.

Historical comparison metrics retain the original sample-count
and span qualification criteria. Strict hybrid selection also
requires the maximum-gap criterion.

The thresholds are experimental and are not independently
validated measurement accuracy guarantees.

Shadow summaries distinguish historical comparison qualification
from strict selection qualification, and report selected source,
selection reason, competing hybrid values and receiver coverage.

### Experimental limitations

The receiver reference is also an input to the hybrid algorithm.
Consequently, agreement with the receiver is not independent
evidence of absolute gust accuracy.

The hybrid calculation does not alter RF acquisition,
demodulation, synchronization, early-arrival handling or standard
weather observations.

Synthetic tests establish algorithm behavior under simulated
conditions. Physical high-wind response and long-term hardware
reliability require separate validation.

See [the controlled wind experiment procedure](wind-experiment.md)
for capture and replay instructions.
