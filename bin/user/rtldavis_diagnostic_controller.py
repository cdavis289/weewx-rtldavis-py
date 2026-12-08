"""Driver diagnostic lifecycle and reporting.

This transitional controller operates on driver-owned state to preserve
existing callbacks and compatibility while extracting orchestration.
Receiver decisions and weather packet decoding remain in the driver/core.
"""
import logging
import time

from weeutil.weeutil import tobool
from user.rtldavis_gust_diagnostics import GustDiagnostics
from user.rtldavis_diagnostic_storage import prune_captures
from user.rtldavis_frame_diagnostics import FrameDiagnostics
from user.rtldavis_wind_validation import (
    WindCapture, WindHistory, select_hybrid_gust)

# Preserve the existing logger name for downstream log consumers.
log = logging.getLogger("user.rtldavis")


def _receiver_diagnostic_option(config, option, default):
    """Prefer production names while accepting legacy settings."""
    return config.get(
        "receiver_" + option,
        config.get("phase_c_" + option, default),
    )



class DiagnosticController:
    """Manage diagnostic operations without owning receiver decisions."""

    @staticmethod
    def configure_observers(self, stn_dict):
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
        if self._wind_capture is not None:
            self._wind_capture.start()

    @staticmethod
    def shutdown(self):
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
    def _maybe_log_diagnostic_summary(self):
        if self._diagnostic_summary_next is None:
            return
        now = time.monotonic()
        if now < self._diagnostic_summary_next:
            return
        self._diagnostic_summary_next = now + self._diagnostic_summary_seconds
        receiver = self._radio.receiver
        radio_counts = dict(self._radio.diagnostic_counts)
        max_queue_depth = radio_counts.pop('max_queue_depth', 0)
        sources = [
            ('receiver', receiver.diagnostic_counts),
            ('radio', radio_counts),
        ]
        log.info('RF diagnostics radio max_queue_depth=%d',
                 max_queue_depth)
        last_frame = receiver._last_frame
        frame_age = (
            round(max(0.0, now - last_frame), 3)
            if last_frame is not None else None
        )
        log.info(
            'RF health usb_mode=%s connected=%s syncing=%s '
            'locked=%s frequency_offset_hz=%.1f '
            'last_frame_age_seconds=%s frame_queue_depth=%d',
            'synchronous' if self._radio._synchronous else 'asynchronous',
            self._radio._dongle is not None,
            getattr(receiver, '_syncing', None),
            receiver.locked,
            receiver.offset,
            frame_age,
            self._radio.frames.qsize(),
        )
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
        for label, counts in sources:
            counts = dict(counts)
            previous = self._diagnostic_summary_previous.get(label, {})
            delta = {key: value - previous.get(key, 0)
                     for key, value in counts.items()}
            self._diagnostic_summary_previous[label] = dict(counts)
            log.info('RF diagnostics %s interval=%ds counters=%s',
                     label, self._diagnostic_summary_seconds, delta)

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
