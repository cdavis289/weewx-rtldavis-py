"""Driver diagnostic lifecycle and reporting.

This transitional controller operates on driver-owned state to preserve
existing callbacks and compatibility while extracting orchestration.
Receiver decisions and weather packet decoding remain in the driver/core.
"""
import logging
import time

import weewx.units

from weeutil.weeutil import tobool
from user.rtldavis_driver_support import (
    StandardController, WIND_VALIDATION_ARCHIVE_GROUPS, _receiver_diagnostic_option)

from user.rtldavis_gust_diagnostics import GustDiagnostics
from user.rtldavis_wind_sample_capture import WindSampleCapture
from user.rtldavis_diagnostic_storage import prune_captures
from user.rtldavis_frame_diagnostics import FrameDiagnostics
from user.rtldavis_wind_validation import (
    IndexedGustShadow, WindCapture, WindHistory, select_hybrid_gust)

# Opt-in diagnostic archive observations. Speed values in LOOP packets
# use METRICWX, durations use seconds, timestamps use Unix epoch seconds.


# Preserve the existing logger name for downstream log consumers.
log = logging.getLogger("user.rtldavis")






class DiagnosticController(StandardController):
    """Manage diagnostic operations without owning receiver decisions."""

    @staticmethod
    def configure_observers(self, stn_dict):
        self._indexed_gust_shadow = (
            IndexedGustShadow() if tobool(
                stn_dict.get('wind_indexed_gust_shadow_enabled', False))
            else None)
        self._wind_sample_capture = None
        if tobool(stn_dict.get('wind_sample_capture_enabled', False)):
            if self._indexed_gust_shadow is None:
                raise ValueError("Wind sample capture requires indexed gust shadow")
            self._wind_sample_capture = WindSampleCapture(
                stn_dict.get('wind_sample_capture_path', '/data/wind-sample-captures'),
                history_seconds=stn_dict.get('wind_sample_history_seconds', 900),
                max_records=stn_dict.get('wind_sample_history_max_records', 1024),
                post_seconds=stn_dict.get('wind_sample_capture_post_seconds', 300),
                max_bytes=stn_dict.get('wind_sample_capture_max_bytes', 25 * 1024 * 1024),
                max_pending=stn_dict.get('wind_sample_capture_max_pending', 4))
        self._wind_type9_log_enabled = tobool(
            stn_dict.get('wind_type9_log_enabled', False))
        self._frame_diagnostics = (FrameDiagnostics() if tobool(
            stn_dict.get('frame_diagnostics_enabled', False)) else None)
        self._wind_hybrid_shadow_enabled = tobool(
            stn_dict.get('wind_hybrid_shadow_enabled', False))
        self._wind_history = (
            WindHistory() if (
                self._wind_validation_archive_enabled
                or self._wind_hybrid_shadow_enabled
                or tobool(stn_dict.get('wind_validation_enabled', False)))
            else None
        )
        self._wind_summary_seconds = max(1, int(stn_dict.get("wind_validation_summary_seconds", 60))) if self._wind_history is not None else None
        self._wind_summary_next = time.monotonic() + self._wind_summary_seconds if self._wind_summary_seconds is not None else None
        self._wind_capture = None
        if tobool(stn_dict.get('wind_capture_enabled', False)):
            self._wind_capture = WindCapture(
                stn_dict.get('wind_capture_path', '/data/wind-captures'),
                duration_seconds=stn_dict.get(
                    'wind_capture_duration_seconds', 3600),
                max_bytes=stn_dict.get(
                    'wind_capture_max_bytes', 25 * 1024 * 1024),
                queue_size=stn_dict.get(
                    'wind_capture_queue_size', 1024))
        self._gust_diagnostics = None
        if tobool(stn_dict.get('gust_diagnostics_enabled', False)):
            self._gust_diagnostics = GustDiagnostics(
                stn_dict.get('gust_diagnostics_path', '/data/gust-diagnostics'),
                absolute_mph=stn_dict.get('gust_absolute_threshold_mph', 50),
                ratio=stn_dict.get('gust_ratio_threshold', 5),
                ratio_minimum_mph=stn_dict.get('gust_ratio_minimum_mph', 25),
                before_seconds=stn_dict.get('gust_capture_before_seconds', 300),
                after_seconds=stn_dict.get('gust_capture_after_seconds', 60),
                max_files=stn_dict.get('gust_diagnostics_max_files', 100),
                max_frames=stn_dict.get('gust_capture_max_frames', 4096),
                max_events=stn_dict.get('gust_capture_max_events', 128),
                max_pending=stn_dict.get('gust_capture_max_pending', 8),
                max_capture_seconds=stn_dict.get(
                    'gust_capture_max_seconds', 180),
                retry_seconds=stn_dict.get(
                    'diagnostic_write_retry_seconds', 30))

    @staticmethod
    def detailed_rf_enabled(stn_dict):
        """Preserve full telemetry for existing summary/capture configurations."""
        capture = tobool(_receiver_diagnostic_option(
            stn_dict, "diagnostics_enabled", False))
        summary = tobool(stn_dict.get("diagnostic_summary_enabled", False))
        return capture or tobool(stn_dict.get(
            "detailed_rf_diagnostics_enabled", summary))

    @staticmethod
    def configure_receiver(self, stn_dict, receiver):
        sample_capture = getattr(self, '_wind_sample_capture', None)
        if sample_capture is not None:
            receiver.slot_observer = sample_capture.observe_slot
            sample_capture.wind_transmitter = self.channels['wind_channel'] - 1
        self._receiver_diagnostics = None
        self._receiver_path = None
        self._receiver_max_files = 100
        if tobool(_receiver_diagnostic_option(stn_dict, "diagnostics_enabled", False)):
            from user.rtldavis_receiver_diagnostics import ReceiverDiagnostics
            self._receiver_diagnostics = ReceiverDiagnostics(
                before_seconds=float(_receiver_diagnostic_option(stn_dict, "before_seconds", 180)),
                after_seconds=float(_receiver_diagnostic_option(stn_dict, "after_seconds", 60)),
                max_events=int(_receiver_diagnostic_option(stn_dict, "max_events", 20000)),
                max_pending=int(_receiver_diagnostic_option(stn_dict, "max_pending", 8)),
                sample_summary_seconds=float(_receiver_diagnostic_option(stn_dict, "sample_summary_seconds", 1)))
            self._receiver_path = _receiver_diagnostic_option(stn_dict, "diagnostics_path", "/data/phase-c-diagnostics")
            self._receiver_max_files = max(1, int(_receiver_diagnostic_option(stn_dict, "max_files", 100)))
            receiver.receiver_diagnostics = self._receiver_diagnostics
        self._diagnostic_storage_max_bytes = max(
            0, int(stn_dict.get(
                'diagnostic_storage_max_bytes', 50 * 1024 * 1024)))
        self._diagnostic_cleanup_seconds = max(
            1, int(stn_dict.get('diagnostic_cleanup_seconds', 300)))
        self._diagnostic_write_retry_seconds = max(
            1, int(stn_dict.get('diagnostic_write_retry_seconds', 30)))
        self._diagnostic_cleanup_next = 0.0
        self._receiver_retry_at = 0.0
        self._receiver_write_failures = 0

        self._diagnostic_storage_groups = []

        if self._gust_diagnostics is not None:
            self._diagnostic_storage_groups.append((
                self._gust_diagnostics.directory,
                'gust',
                self._gust_diagnostics.max_files))
            self._gust_diagnostics.retention_callback = (
                self._prune_diagnostic_storage)

        if self._receiver_diagnostics is not None:
            self._diagnostic_storage_groups.append((
                self._receiver_path,
                'receiver',
                self._receiver_max_files))

        # Clean existing captures before starting the radio.
        self._maybe_prune_diagnostic_storage()

        self._diagnostic_summary_seconds = max(1, int(stn_dict.get(
            'diagnostic_summary_seconds', 300))) if tobool(stn_dict.get(
            'diagnostic_summary_enabled', False)) else None
        self._diagnostic_summary_next = time.monotonic() + self._diagnostic_summary_seconds if self._diagnostic_summary_seconds else None
        self._diagnostic_summary_previous = {}

    @staticmethod
    def start(self):
        if getattr(self, '_wind_sample_capture', None) is not None:
            self._wind_sample_capture.start()
        if self._wind_capture is not None:
            self._wind_capture.start()

    @staticmethod
    def shutdown(self):
        try:
            capture = getattr(self, '_wind_sample_capture', None)
            if capture is not None and not capture.close():
                log.warning('Wind sample capture shutdown timed out')
        except Exception:
            log.exception('Wind sample capture shutdown failed')
        try:
            capture = getattr(self, '_wind_capture', None)
            if capture is not None and not capture.close():
                log.warning("Wind capture shutdown timed out")
        except Exception:
            log.exception("Wind capture shutdown failed")
        try:
            if self._gust_diagnostics is not None:
                self._gust_diagnostics.flush()
        except Exception:
            log.exception("Gust diagnostic shutdown flush failed")
        try:
            if self._receiver_diagnostics is not None:
                self._receiver_diagnostics.finalize()
                self._maybe_write_receiver_captures(shutdown=True)
        except Exception:
            log.exception("Receiver diagnostic shutdown flush failed")

    @staticmethod
    def _maybe_log_wind_summary(self):
        if self._wind_history is None or self._wind_summary_next is None:
            return
        now = time.monotonic()
        if now < self._wind_summary_next:
            return
        self._wind_summary_next = now + self._wind_summary_seconds
        try:
            summary = self._wind_history.snapshot(now)
            log.info("Wind validation rx5=%s mph rx10=%s mph tx10=%s mph tx10_corrected=%s mph rx10_at_iss=%s mph tx_age=%s s tx_fresh=%s samples5=%d samples10=%d span=%.1f s", summary["rxWindGust5"], summary["rxWindGust10"], summary["issWindGust10"], summary["issWindGust10Corrected"], summary["rxWindGust10AtIss"], summary["issAgeSeconds"], summary["issFresh"], summary["rxSampleCount5"], summary["rxSampleCount10"], summary["rxHistorySpanSeconds"])
            if getattr(self, "_wind_hybrid_shadow_enabled", False):
                hybrid = select_hybrid_gust(summary)
                log.info(
                    "Wind hybrid shadow selected=%s mph source=%s "
                    "reason=%s qualified=%s strict_qualified=%s "
                    "raw_hybrid=%s mph corrected_hybrid=%s mph "
                    "current_rx_valid=%s aligned_max_gap=%s s "
                    "current_max_gap=%s s",
                    hybrid["selected_mph"], hybrid["source"],
                    hybrid["reason"], hybrid["comparison_qualified"],
                    hybrid["selection_qualified"],
                    hybrid["raw_hybrid_mph"],
                    hybrid["corrected_hybrid_mph"],
                    hybrid["current_receiver_valid"],
                    summary["issRxMaxGapSeconds"],
                    summary["rxMaxGapSeconds"])
        except Exception:
            log.exception("Wind validation summary failed")

    @staticmethod
    def validate_config(config):
        """Full variant accepts existing research settings."""

    @staticmethod
    def _maybe_log_diagnostic_summary(self):
        StandardController._maybe_log_diagnostic_summary(
            self, DiagnosticController._extra_summary_sources)

    @staticmethod
    def _extra_summary_sources(self, receiver):
        sources = []
        demodulator = receiver._demodulator
        if demodulator is not None and demodulator.diagnostic_counts is not None:
            sources.append(('demodulator', demodulator.diagnostic_counts))
        if self._frame_diagnostics is not None:
            sources.append(('frame', self._frame_diagnostics.counts))
        diagnostics = getattr(self, "_receiver_diagnostics", None)
        if diagnostics is not None:
            sources.append(("receiver_storage", {
                "dropped_captures": diagnostics.dropped_captures,
                "write_failures": getattr(
                    self, "_receiver_write_failures", 0),
            }))
        gust = getattr(self, "_gust_diagnostics", None)
        if gust is not None:
            sources.append(("gust_storage", {
                "dropped_captures": gust.dropped_captures,
                "write_failures": gust.write_failures,
                "duplicate_receiver_triggers": gust.duplicate_receiver_triggers,
            }))
        sample_capture = getattr(self, '_wind_sample_capture', None)
        if sample_capture is not None:
            sources.append(('wind_sample_storage', dict(sample_capture.counts)))
        return sources

    @staticmethod
    def _prune_diagnostic_storage(self):
        if not self._diagnostic_storage_groups:
            return

        try:
            result = prune_captures(
                self._diagnostic_storage_groups,
                max_bytes=self._diagnostic_storage_max_bytes)

            if result['removed_files']:
                log.info(
                    "Diagnostic retention removed=%d bytes=%d "
                    "retained=%d retained_bytes=%d",
                    result['removed_files'],
                    result['removed_bytes'],
                    result['retained_files'],
                    result['retained_bytes'])
        except OSError:
            log.exception("Diagnostic storage cleanup failed")

    @staticmethod
    def _maybe_prune_diagnostic_storage(self):
        if not self._diagnostic_storage_groups:
            return

        now = time.monotonic()

        if now < self._diagnostic_cleanup_next:
            return

        self._diagnostic_cleanup_next = (
            now + self._diagnostic_cleanup_seconds)

        self._prune_diagnostic_storage()

    @staticmethod
    def _maybe_write_receiver_captures(self, shutdown=False):
        """Persist completed receiver captures on the WeeWX loop thread."""
        if self._receiver_diagnostics is None:
            return
        if not shutdown and time.monotonic() < self._receiver_retry_at:
            return
        try:
            from user.rtldavis_receiver_diagnostics import persist_captures
            for path in persist_captures(self._receiver_diagnostics,
                                         self._receiver_path,
                                         max_files=self._receiver_max_files,
                                         retention_callback=self._prune_diagnostic_storage,
                                         max_captures=None if shutdown else 1):
                log.info("Receiver capture saved: %s", path)
        except Exception:
            self._receiver_write_failures = (
                getattr(self, "_receiver_write_failures", 0) + 1)
            self._receiver_retry_at = (
                time.monotonic() + self._diagnostic_write_retry_seconds)
            log.exception("Receiver capture persistence failed")

    @staticmethod
    def register_wind_archive_units():
        """Register optional archive observation units for diagnostic packages."""
        weewx.units.obs_group_dict.update(WIND_VALIDATION_ARCHIVE_GROUPS)

    @staticmethod
    def configure_wind_archive(self, config_dict):
        if self._wind_validation_archive_enabled:
            # Keep the corrected report and diagnostic bundle associated.
            # StdArchive initializes its accumulator after driver loading.
            if self.sensor_map['windGust10'] != 'wind_gust_10_corrected':
                raise ValueError("wind validation archive requires the default windGust10 mapping")
            if any(name in self.sensor_map for name in WIND_VALIDATION_ARCHIVE_GROUPS
                   if name != 'windGust10'):
                raise ValueError("wind validation archive observations are reserved")
            accumulator = config_dict.setdefault('Accumulator', {})
            for name in WIND_VALIDATION_ARCHIVE_GROUPS:
                options = accumulator.setdefault(name, {})
                if options.get('extractor', 'last') != 'last':
                    raise ValueError("%s requires the last accumulator extractor" % name)
                options['extractor'] = 'last'

    @staticmethod
    def observe_archive(self, event):
        """Add experimental report age and inspect archive gusts."""
        shadow = getattr(self, '_indexed_gust_shadow', None)
        if shadow is not None:
            try:
                sample_capture = getattr(self, '_wind_sample_capture', None)
                reports = []

                def observe_report(report):
                    if sample_capture is not None:
                        reports.append(report)
                    if getattr(self, '_wind_type9_log_enabled', False):
                        DiagnosticController._log_indexed_report(report)

                result = shadow.archive(
                    float(event.record['dateTime']),
                    float(event.record['interval']) * 60,
                    report_observer=(
                        observe_report
                        if sample_capture is not None or getattr(self, '_wind_type9_log_enabled', False)
                        else None))
                if result is not None:
                    log.info("Wind indexed gust shadow %s", result)
                    if sample_capture is not None:
                        sample_capture.trigger(result, reports)
            except Exception:
                log.exception("Indexed gust archive shadow failed")
        if self._wind_validation_archive_enabled:
            # Derive age from the actual archived report, not live history:
            # archive generation can occur after a newer LOOP packet arrives.
            report_time = event.record.get('windGust10Timestamp')
            if report_time is not None:
                age = event.record['dateTime'] - report_time
                event.record['windGust10Age'] = age
                if age < 0:
                    log.warning('Wind archive report timestamp exceeds archive end: age=%s s', age)
        # The archive record uses the configured WeeWX unit system. Ratios are
        # unit-independent, but absolute thresholds are expressed in mph.
        if self._gust_diagnostics is not None:
            try:
                record = event.record
                gust = record.get('windGust')
                avg = record.get('windSpeed')
                if gust is not None:
                    units = record['usUnits']
                    speed_unit, _ = weewx.units.getStandardUnitType(units, 'windGust')
                    gust_mph = weewx.units.convert((gust, speed_unit, 'group_speed'), 'mile_per_hour')[0]
                    avg_mph = None
                    if avg is not None:
                        avg_unit, _ = weewx.units.getStandardUnitType(units, 'windSpeed')
                        avg_mph = weewx.units.convert((avg, avg_unit, 'group_speed'), 'mile_per_hour')[0]
                    self._gust_diagnostics.check(gust_mph, avg_mph,
                        timestamp=time.time(),
                        archive_timestamp=record.get('dateTime'),
                        rx_check_percent=record.get('rxCheckPercent'),
                        source='archive')
            except Exception:
                log.exception('Gust diagnostics archive capture failed')

    @staticmethod
    def idle(self):
        capture = getattr(self, '_wind_sample_capture', None)
        if capture is not None:
            try:
                capture.tick()
            except Exception:
                log.exception('Wind sample capture idle failed')
        if self._gust_diagnostics is not None:
            try:
                self._gust_diagnostics.tick()
            except Exception:
                log.exception('Gust diagnostics idle flush failed')

    @staticmethod
    def _log_indexed_report(report):
        """Emit exactly the classification used by the archive observer."""
        log.info("Wind indexed gust report %s", report)

    @staticmethod
    def observe_frame(self, frame, data, mph_to_mps, frame_time, reception_timestamp):
        """Observe decoded readings and return only optional archive additions."""
        shadow = getattr(self, '_indexed_gust_shadow', None)
        sample_disposition = 'no_wind_speed'
        if shadow is not None and 'wind_speed' in data:
            try:
                gust = data.get('wind_gust')
                sample_disposition = shadow.observe(
                    reception_timestamp, frame_time,
                    speed=data['wind_speed'] / mph_to_mps,
                    gust=gust / mph_to_mps if gust is not None else None,
                    index=frame.payload[5] >> 4 if gust is not None else None)
            except Exception:
                sample_disposition = "shadow_error"
                log.exception("Indexed gust frame shadow failed")
        sample_capture = getattr(self, "_wind_sample_capture", None)
        if sample_capture is not None:
            try:
                speed = data.get("wind_speed")
                gust = data.get("wind_gust")
                sample_capture.observe(dict(
                    timestamp_utc=reception_timestamp, monotonic=frame_time,
                    transmitter=int(frame.transmitter), payload=bytes(frame.payload).hex(),
                    wind_speed_mph=speed / mph_to_mps if speed is not None else None,
                    sample_disposition=sample_disposition,
                    iss_gust_mph=gust / mph_to_mps if gust is not None else None,
                    index=frame.payload[5] >> 4 if gust is not None else None,
                    frequency_offset_hz=float(frame.frequency_offset)))
            except Exception:
                log.exception("Wind sample observation failed")
        if getattr(self, '_wind_type9_log_enabled', False):
            try:
                payload = frame.payload
                # Observe only decoded wind-channel Type 9 frames, including
                # the zero/zero sentinel deliberately suppressed by the decoder.
                if (len(payload) == 8 and payload[0] >> 4 == 9
                        and 'wind_speed' in data):
                    log.info("Wind Type 9 report %s", dict(
                        timestamp_utc=reception_timestamp,
                        monotonic=frame_time,
                        transmitter=int(frame.transmitter),
                        payload=bytes(payload).hex(),
                        gust_raw_mph=int(payload[3]),
                        index=int(payload[5] >> 4),
                        receiver_speed_mph=data['wind_speed'] / mph_to_mps,
                        shadow_input_present=(
                            shadow is not None and data.get('wind_gust') is not None),
                        decoded_gust_mph=(
                            data['wind_gust'] / mph_to_mps
                            if data.get('wind_gust') is not None else None)))
            except Exception:
                log.exception("Wind Type 9 report logging failed")
        capture = getattr(self, '_wind_capture', None)
        if capture is not None and (
                'wind_speed' in data or 'wind_gust' in data):
            try:
                speed = data.get('wind_speed')
                gust = data.get('wind_gust')
                corrected = data.get('wind_gust_10_corrected')
                capture.observe({
                    'monotonic': float(frame_time),
                    'timestamp_utc': reception_timestamp,
                    'transmitter': int(frame.transmitter),
                    'payload': bytes(frame.payload).hex(),
                    'message_type': int(frame.payload[0] >> 4),
                    'wind_speed_mph': (
                        float(speed / mph_to_mps)
                        if speed is not None else None),
                    'wind_speed_raw': data.get('wind_speed_raw'),
                    'wind_speed_fraction': data.get('wind_speed_fraction'),
                    'wind_direction': data.get('wind_dir'),
                    'iss_gust_raw_mph': (
                        float(gust / mph_to_mps)
                        if gust is not None else None),
                    'iss_gust_corrected_mph': (
                        float(corrected / mph_to_mps)
                        if corrected is not None else None),
                    'frequency_offset_hz': float(frame.frequency_offset),
                })
            except Exception:
                log.exception("Wind observation capture failed")
        wind_archive = {}
        receiver_peaks = []
        if self._wind_history is not None:
            try:
                if 'wind_speed' in data:
                    self._wind_history.observe_wind(
                        data['wind_speed'] / mph_to_mps, frame_time)
                if 'wind_gust' in data:
                    self._wind_history.observe_iss(
                        data['wind_gust'] / mph_to_mps, frame_time,
                        corrected_mph=data['wind_gust_10_corrected'] / mph_to_mps)
                if self._wind_validation_archive_enabled and 'wind_speed' in data:
                    wind_archive = self._wind_archive_observations(
                        frame_time, 'wind_gust' in data, reception_timestamp)
                if self._gust_diagnostics is not None and 'wind_speed' in data:
                    receiver_peaks = self._wind_history.receiver_peak_observations(
                        frame_time, 'wind_gust' in data)
            except Exception:
                log.exception('Wind validation history update failed')
        if self._frame_diagnostics is not None:
            try:
                labels = self._frame_diagnostics.inspect(frame.payload, time.time(), data)
                if labels:
                    log.warning('RF frame diagnostic flags: %s payload=%s',
                                ','.join(labels), frame.payload.hex())
            except Exception:
                log.exception('RF frame diagnostics failed')
        if self._gust_diagnostics is not None:
            try:
                self._gust_diagnostics.observe(
                    frame.payload, timestamp=time.time(),
                    transmitter=frame.transmitter,
                    frequency_offset=frame.frequency_offset,
                    counts=list(frame.counts),
                    observation_monotonic=getattr(frame, 'time', None))
                if 'wind_speed' in data:
                    origin = getattr(frame, 'time', None)
                    if origin is None and self._wind_history is not None:
                        origin = frame_time
                    receiver_peaks.insert(0, (
                        'instantaneous', origin,
                        data['wind_speed'] / mph_to_mps, None))
                    self._gust_diagnostics.check_receiver_observations(
                        receiver_peaks, timestamp=time.time())
                if 'wind_gust' in data:
                    self._gust_diagnostics.check(
                        data['wind_gust'] / mph_to_mps,
                        timestamp=time.time(), source='type9',
                        gust_index_raw=frame.payload[5] >> 4)
            except Exception:
                log.exception('Gust diagnostics frame capture failed')
        return wind_archive

    @staticmethod
    def wind_archive_observations(self, frame_time, is_report, mph_to_mps, reception_timestamp):
        """Build rolling observations and an atomic latest-report bundle.

        Report timestamps estimate host RF reception time from the monotonic
        frame clock and the current wall clock, not the transmitter clock.
        All report fields are emitted together only on valid Type 9 reports.
        """
        summary = self._wind_history.snapshot(frame_time)
        result = {
            'windGust5Rx': summary['rxWindGust5'] * mph_to_mps,
            'windGust10Rx': summary['rxWindGust10'] * mph_to_mps,
            'windGust5RxSamples': summary['rxSampleCount5'],
            'windGust10RxSamples': summary['rxSampleCount10'],
            'windGust10RxSpan': summary['rxHistorySpanSeconds'],
        }
        if is_report:
            result.update({
                'windGust10Raw': summary['issWindGust10'] * mph_to_mps,
                'windGust10RxAtIss': summary['rxWindGust10AtIss'] * mph_to_mps,
                'windGust10Timestamp': reception_timestamp,
                'windGust10RxSamplesAtIss': summary['issRxSampleCount'],
                'windGust10RxSpanAtIss': summary['issRxHistorySpanSeconds'],
            })
        return result
