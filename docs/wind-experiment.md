# Controlled wind gust experiment

## Purpose

Collect reusable wind observations for evaluating raw ISS gusts,
corrected ISS gusts, aligned receiver maxima and experimental
hybrid selection.

A controlled airflow experiment evaluates sensor and driver
response. It does not establish calibrated wind speed accuracy.

## Preparation

Use an isolated testing receiver and database. Confirm that
production retains its existing receiver and driver configuration.

Both receivers may observe the same physical transmitter.
Artificial wind will therefore also affect production observations.

Arrange appropriate handling of artificial measurements before
the experiment, particularly uploads to public weather services.

Enable the following settings in the experimental driver:

```ini
[Rtldavis]
    wind_capture_enabled = true
    wind_capture_path = /data/wind-captures
    wind_capture_duration_seconds = 3600
    wind_capture_max_bytes = 26214400
    wind_capture_queue_size = 1024

    wind_validation_enabled = true
    wind_validation_archive_enabled = true
    wind_validation_summary_seconds = 60

    wind_hybrid_shadow_enabled = true
```

Archive diagnostics require the corresponding archive schema
described in the configuration documentation.

Confirm receiver synchronization and verify that a new capture
file is receiving observations before starting the physical test.

## Suggested test sequence

| Profile | Suggested duration |
| --- | --- |
| Natural wind baseline | At least 10 minutes |
| Slow acceleration and deceleration | 30 seconds |
| Recovery | 60 seconds |
| Rapid acceleration and sudden stop | 15-20 seconds |
| Recovery | 60 seconds |
| Intermittent bursts | Three 5-10 second bursts |
| Recovery | 60 seconds |
| Moderate sustained airflow | 30 seconds |
| Recovery | 60 seconds |
| Higher airflow, if safely achievable | 15-20 seconds |
| Final natural wind recovery | At least 12 minutes |

Record the approximate UTC or local start and stop times of
each profile, including the time zone.

Short recovery periods intentionally allow overlapping gust
windows. They must not be interpreted as independent
ten-minute experiments.

The final recovery period allows earlier peaks to expire.

## Physical precautions

Use safe, secure access to the anemometer. Ground-level testing
is preferable when practical.

Do not use a concentrated high-velocity jet at close range,
exceed the sensor's rated limits, or attempt an experiment
from an unsafe working position.

Advertised blower nozzle velocity is not the wind velocity
at the anemometer. Use measured observations rather than
advertised blower speed when characterizing the experiment.

A measured gust of 25 mph or greater is useful for high-wind
validation, but must not be pursued at the expense of safety.

## Capture completion

Allow the capture duration to expire or gracefully stop the
experimental receiver after the final recovery period.

Preserve the complete capture file, experimental archive,
receiver logs, configuration and test-event timestamps.

Check the final capture record for observation counts, dropped
observations, write failures and the stop reason.

## Offline replay

From the driver source checkout:

```sh
python tools/replay-wind-capture.py \
    /path/to/wind-capture.jsonl \
    --output wind-comparison.json
```

The replay tool requires only the Python standard library and
the wind validation module from the source checkout. It does
not require an SDR or running WeeWX service.

The tool rejects incomplete captures, unsupported schemas,
invalid observations, backward timestamps, sequence gaps,
inconsistent accounting and dropped observations.

The output path must not already exist.

The JSON output contains individual ISS report comparisons and
summary statistics, including mean absolute error, bias, root
mean square error, maximum absolute error, selected gust source
and receiver coverage qualification.

The tool replays captured decoded observations. It does not
currently re-decode the original RF payloads.

Historical and strict qualification counts are reported separately.

## Acceptance considerations

Evaluate:

- Capture completeness and replay consistency.
- Receiver acquisition and synchronization.
- RF reception and diagnostic storage reliability.
- Response to gradual and abrupt wind changes.
- Peak retention across overlapping observation windows.
- Peak expiration after the final recovery period.
- Raw ISS, corrected ISS and receiver-aligned differences.
- Hybrid selection and fallback behavior.
- Historical versus strict receiver coverage.
- Normal-wind and high-wind validation separately.

Retain all original evidence for future replay.

Agreement with a receiver reference that is also an algorithm
input must not be interpreted as independent accuracy validation.

## Candidate 5 draft: receiver timing hardening

Candidate 5 uses a configurable symmetric `timing_tolerance` in seconds
(default 0.100). The guard compares the candidate against the next
unconsumed slot, rejects before learning or hopping, and leaves initial
acquisition and reacquisition unchanged. The deadline remains unchanged.
Disjoint absolute-error counters and shadow thresholds are included in RF
summary logs. A rejected slot is counted once as recovered, missed, or
unresolved on synchronization reset. Existing bounded receiver captures
include rejected payload and timing context. Instantaneous gust triggers
supplement existing archive and type-9 triggers. No change to the hybrid
wind correction is intended. Complete candidate 4 blower testing before
candidate 5 deployment. Draft: offline test and integration review required.

### Candidate 5 rolling receiver gust evidence

The optional gust collector now evaluates instantaneous, five-minute,
ten-minute and ISS-aligned receiver peaks on the LOOP path (before archive
aggregation). The original monotonic sample timestamp identifies each peak.
Sources sharing an origin are grouped and repeated rolling triggers for a
captured sample are suppressed using a bounded, process-local cache. The
mean of each receiver window supports the existing ratio threshold. Legacy
archive and Type 9 triggers remain independent because their scalar gusts
cannot reliably identify an originating RF sample. Neither archive fields
nor hybrid selection are modified. RF summaries expose the suppressed
receiver-trigger count under gust storage diagnostics.
