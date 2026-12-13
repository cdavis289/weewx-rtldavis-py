"""Shared operational health reporting and standard-package controller."""
import logging
import time

from weeutil.weeutil import tobool

log = logging.getLogger("user.rtldavis")

WIND_VALIDATION_ARCHIVE_GROUPS = {
    'windGust10': 'group_speed',
    'windGust10Raw': 'group_speed',
    'windGust5Rx': 'group_speed',
    'windGust10Rx': 'group_speed',
    'windGust10RxAtIss': 'group_speed',
    'windGust10Age': 'group_deltatime',
    'windGust10Timestamp': 'group_time',
    'windGust5RxSamples': 'group_count',
    'windGust10RxSamples': 'group_count',
    'windGust10RxSpan': 'group_deltatime',
    'windGust10RxSamplesAtIss': 'group_count',
    'windGust10RxSpanAtIss': 'group_deltatime',
}


def _receiver_diagnostic_option(config, option, default):
    """Prefer production names while accepting legacy settings."""
    return config.get(
        "receiver_" + option,
        config.get("phase_c_" + option, default),
    )


class StandardController:
    """Basic health only; never imports or allocates research observers."""

    @staticmethod
    def validate_config(config):
        unsupported = [
            name for name in (
                "frame_diagnostics_enabled", "gust_diagnostics_enabled",
                "wind_validation_enabled", "wind_validation_archive_enabled",
                "wind_capture_enabled", "wind_hybrid_shadow_enabled",
                "wind_indexed_gust_shadow_enabled",
                "wind_type9_log_enabled", "wind_sample_capture_enabled",
                "detailed_rf_diagnostics_enabled",
            ) if tobool(config.get(name, False))
        ]
        if tobool(_receiver_diagnostic_option(config, "diagnostics_enabled", False)):
            unsupported.append("receiver_diagnostics_enabled (or phase_c alias)")
        if unsupported:
            raise ValueError("Standard RTL-Davis package does not support: "
                             + ", ".join(unsupported)
                             + "; install the diagnostics variant or disable these options")

    @staticmethod
    def register_wind_archive_units():
        pass

    @staticmethod
    def configure_wind_archive(self, config_dict):
        reserved = set(WIND_VALIDATION_ARCHIVE_GROUPS) - {"windGust10"}
        if reserved.intersection(self.sensor_map):
            raise ValueError("Experimental wind mappings require the diagnostics variant")

    @staticmethod
    def configure_observers(self, stn_dict):
        pass

    @staticmethod
    def detailed_rf_enabled(stn_dict):
        return False

    @staticmethod
    def configure_receiver(self, stn_dict, receiver):
        self._diagnostic_summary_seconds = (
            max(1, int(stn_dict.get("diagnostic_summary_seconds", 300)))
            if tobool(stn_dict.get("diagnostic_summary_enabled", False)) else None
        )
        self._diagnostic_summary_next = (
            time.monotonic() + self._diagnostic_summary_seconds
            if self._diagnostic_summary_seconds else None
        )
        self._diagnostic_summary_previous = {}

    @staticmethod
    def _maybe_log_diagnostic_summary(self, extra_sources=None):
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
        if extra_sources is not None:
            sources.extend(extra_sources(self, receiver))
        for label, counts in sources:
            counts = dict(counts)
            previous = self._diagnostic_summary_previous.get(label, {})
            delta = {key: value - previous.get(key, 0)
                     for key, value in counts.items()}
            self._diagnostic_summary_previous[label] = dict(counts)
            log.info('RF diagnostics %s interval=%ds counters=%s',
                     label, self._diagnostic_summary_seconds, delta)


    @staticmethod
    def start(self):
        pass

    @staticmethod
    def shutdown(self):
        pass

    @staticmethod
    def observe_archive(self, event):
        pass

    @staticmethod
    def observe_frame(self, frame, data, mph_to_mps, frame_time, reception_timestamp):
        return {}

    @staticmethod
    def idle(self):
        pass

    @staticmethod
    def _maybe_log_wind_summary(self):
        pass

    @staticmethod
    def _prune_diagnostic_storage(self):
        pass

    @staticmethod
    def _maybe_prune_diagnostic_storage(self):
        pass

    @staticmethod
    def _maybe_write_receiver_captures(self, shutdown=False):
        pass

    @staticmethod
    def wind_archive_observations(self, frame_time, is_report, mph_to_mps, reception_timestamp):
        return {}
