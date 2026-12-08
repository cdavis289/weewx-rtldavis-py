# Driver variant baseline

This document defines the behavioral boundary for separating the standard
and diagnostic RTL-Davis extension packages. It is a design inventory,
not a declaration that the experimental algorithms are production-ready.

## Reference revisions

- Upstream: [weewx-packages/weewx-rtldavis @ 6cae09f](https://github.com/weewx-packages/weewx-rtldavis/tree/6cae09fe8fe98f7b61ee8f27d558a1d9990a9c56)
- Fork / Candidate 5: [65c52a0](https://github.com/cdavis289/weewx-rtldavis-py/tree/65c52a03d2f33bf0446f8953ea91dda971bbfacc)

These are snapshot comparisons, not a reconstruction of the historical fork
point. Candidate 5 remains the behavioral reference for this refactor.

## Functional ownership

| Area | Shared standard core | Optional diagnostics |
| --- | --- | --- |
| DSP | IQ processing, CRC, zero-payload rejection, candidate voting | CRC attempt counters and demodulation summaries |
| Receiver | Transmitter discovery, burst guard, bidirectional expected-slot guard, frequency learning, hopping, synchronization, probation, timeouts | Timing histograms, shadow thresholds, payload evidence, detailed synchronization and hop events |
| Radio | USB streaming, tuning, fallback, reconnects, basic health counters | Per-block processing, queue latency, tuning-duration events |
| Driver | Sensor decoding, calibration, rain processing, mapping, reception percentages, normal LOOP/archive observations | Frame plausibility checks, capture orchestration, diagnostic storage and retention |
| Wind | Existing instantaneous and raw Type 9 decoding; preserve opt-in corrected Type 9 mapping | Rolling validation history, evidence qualification, aligned archive bundle, hybrid shadow selection, timed capture |

Basic operational telemetry should remain available: accepted and missed frames,
burst and timing rejections, rejected-slot outcomes, synchronization changes,
USB errors and queue high-water mark. The detailed metrics and capture formats
remain supported by the diagnostic variant. Existing log consumers must be
checked before changing or removing any fields.

## Module boundaries

The original upstream has three modules: rtldavis.py, rtldavis_receiver.py and
rtldavis_dsp.py. In Candidate 5 the four dedicated frame, gust, receiver and
storage diagnostic modules are optional candidates. rtldavis_wind_validation.py
contains research algorithms and capture infrastructure; any subsequently
validated production algorithm should be extracted into the shared core rather
than making the core depend on capture infrastructure.

The main driver currently imports several diagnostic modules unconditionally
and coordinates initialization, archive hooks, frame observation, periodic
maintenance and shutdown. Extract these responsibilities behind a small optional
controller. The radio already bypasses sample/tune instrumentation when
receiver_diagnostics is None; preserve that behavior. The DSP decoder already
accepts an optional diagnostic_counts argument, although Demodulator currently
allocates the dictionary unconditionally.

## Behavioral contract

- Both packages are built from one commit and use the same receiver and DSP.
- Preserve the upstream burst guard and Candidate 5 timing guard ordering.
- Rejecting an off-schedule frame must not alter acceptance timestamps,
  frequency learning, hop schedule, deadline, counts or weather output.
  Observational counters and pending rejection evidence may change.
- The next legitimate frame must be accepted on its original expected channel.
- Preserve normal acquisition, probation, timeout and multiple-transmitter behavior.
- Preserve standard LOOP and archive observations, including rxCheckPercent.
- Preserve explicitly supported wind_gust10_enabled mapping independently
  of experimental wind_validation_archive_enabled.
- Diagnostics must not be required to import or run the standard package.
- Disabled expensive instrumentation must not construct event dictionaries,
  retain capture buffers or start writer threads.
- Diagnostic configuration and legacy phase_c aliases remain compatible in
  the diagnostic package. Unsupported options in a standard package should
  produce an actionable error, not silent loss of functionality.
- Validate installer manifests, isolated imports, and switching between variants.
  Do not delete existing user archives or diagnostic evidence on upgrade.

## Live timing regression evidence

Two receiver-event captures from the locked Candidate 5 experiment provide
real CRC-valid rejected and recovered payload pairs. The new regression tests
exercise Receiver._accept with normalized monotonic time and the actual RF
channels, tuned frequencies, and measured frequency errors. These are derived
receiver-decision fixtures, not raw IQ replay or a counterfactual reconstruction
of what upstream would have published.

| Capture UTC | RF channel | Rejected error | Recovered error |
| --- | --- | --- | --- |
| 2026-12-08 02:54:28 | 24 | -287.835 ms | +0.420 ms |
| 2026-12-08 10:12:07 | 13 | -697.044 ms | -0.111 ms |

The live captures show that the expected slot was recovered before the next
hop; subsequent receptions stayed locked. Two cases establish observed behavior,
not a general rejection accuracy rate or proof of erroneous gust publication
without the guard. The capture timestamps identify saved files, not precise
over-the-air UTC timestamps.

## Implementation sequence

1. Establish this inventory and capture-derived receiver regression tests.
2. Extract driver diagnostic orchestration without changing packet behavior.
3. Separate receiver/DSP instrumentation, preserving basic health telemetry.
4. Isolate experimental wind validation and archive configuration.
5. Add variant-aware packaging, installer manifests and isolated validation.
6. Exercise both packages with identical inputs and compare core outcomes.
7. Integrate Docker selection, documentation and release workflow.

Keep the live Candidate 5 experiment and existing production installation
unchanged during this work. Extended RF validation and performance measurement
remain necessary before production deployment.

## PR 4 extraction boundary

Experimental archive configuration, unit registration, report age, per-frame
capture/history/inspection and idle gust flushing now reside in the diagnostic
controller. The core retains raw and corrected Type 9 decoding and sensor
mapping. The full package still registers all experimental unit groups at
import time for compatibility; variant-aware loading is the next step.
The controller still uses driver-owned state and returns only explicit
experimental archive additions to the core packet path.

## Package variants

Build with `python tools/package.py --variant standard`, `--variant diagnostics`,
or `--variant all`. The no-argument command and legacy unsuffixed ZIP remain
full diagnostic builds for compatibility. All archives use the same extension
identity and driver version. Standard contains only five shared modules; the
full package adds six research modules. A generated package identity selects
the controller explicitly, so leftover research files cannot activate the
standard driver. Use a clean install or uninstall the previous extension
before changing variants; preserve configuration, databases and evidence and
review enabled research options before installing standard. Standard supports
basic RF summaries and opt-in corrected Type 9 gust but rejects enabled
research options. Existing full diagnostic configurations continue working.
Docker image import manifests and variant selection are deferred to PR 7.

## Package behavioral equivalence gate

Run `python tools/check_package_equivalence.py` after installing the test
requirements. The gate compares the standard archive against both full
archive filenames with basic and research accounting enabled as appropriate.
Each probe runs in a separate isolated interpreter against extracted modules.
It checks capture-derived timing rejection and recovery, normal weather LOOP
packets (with and without corrected Type 9 gust), rain counter rejection,
archive reception percentages, and synthetic valid/corrupt IQ decoding.
Detailed-only counters and experimental archive additions are not part of the
normal-weather contract. Research archive output is covered separately by the
existing wind tests. This gate does not establish live RF equivalence or
measure runtime overhead. CI runs it across the supported matrix.
