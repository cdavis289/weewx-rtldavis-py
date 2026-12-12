# Experimental index-aware gust shadow

Enable only in the diagnostics variant under [Rtldavis]:

    wind_indexed_gust_shadow_enabled = True

Default is false. The standard package rejects this option.

For each new archive event, the observer logs a comparison in mph using
fractional RF reception timestamps, the actual archive interval, and the
raw Type 9 gust. A report received at time t with index i is hypothesized
to describe a gust in (t - (i+1)*60, t - i*60]. The entire bucket must be
inside the archive and the report must have arrived by the archive cutoff.
Ambiguous, historical and invalid reports are counted, not selected.

The log prefix is Wind indexed gust shadow. The record includes receiver
maximum, eligible ISS maximum, hybrid maximum, sample count, maximum gap,
coverage proxy, recovered flag and report counts. Partial coverage is
explicitly flagged. An interval with no receiver samples has no selected
gust. The observer retains bounded history and resets it on detected
clock steps. No archive fields, published gusts, database schema, or
receiver decisions change. No additional capture files are created.

The index interpretation remains experimental. The controlled replay
covered one artificial gust across 300 boundary alignments. Natural
weather validation is required. Receiver agreement is not independent
gust accuracy; the historical gust direction is unknown.

The implementation resides in the existing diagnostic controller and
wind validation module. Standard and diagnostics packages continue to
be generated from the same source tree using tools/package.py. Package
validation rejects the research option for standard, and the existing
behavioral equivalence probe exercises the enabled diagnostic observer.


## Continuous Type 9 evidence

Enable `wind_type9_log_enabled = True` in the diagnostics variant.
Default false; standard rejects it. The option emits one INFO
`Wind Type 9 report` per decoded wind-channel Type 9 frame (including
the suppressed zero/zero sentinel), with reception UTC and monotonic
timestamps, raw payload, transmitter, raw gust/index and decoded wind
speed. The shadow_input_present flag describes inputs, not proof that
history retained the report. With the indexed shadow also enabled,
`Wind indexed gust report` logs each report's actual archive classification
and inferred occurrence bounds, joined by fractional reception timestamp.
The existing archive summary and algorithm are unchanged. No new
persistent buffers or files are allocated; Docker log rotation must be
sized to retain the experiment. Logging is on the WeeWX loop thread,
not the radio thread. The logs are observational, not independent
proof of gust occurrence or unique physical peak identity.
