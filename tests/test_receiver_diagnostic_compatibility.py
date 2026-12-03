"""Compatibility tests for production receiver diagnostic naming."""

import os

import pytest

from user.rtldavis import _receiver_diagnostic_option

from user.rtldavis_diagnostic_storage import (
    list_captures,
    prune_captures,
)


OPTIONS = [
    "diagnostics_enabled",
    "diagnostics_path",
    "before_seconds",
    "after_seconds",
    "max_events",
    "max_pending",
    "max_files",
    "sample_summary_seconds",
]


@pytest.mark.parametrize("option", OPTIONS)
def test_default_configuration(option):
    assert _receiver_diagnostic_option(
        {}, option, "default"
    ) == "default"


@pytest.mark.parametrize("option", OPTIONS)
def test_legacy_configuration(option):
    config = {"phase_c_" + option: "legacy"}

    assert _receiver_diagnostic_option(
        config, option, "default"
    ) == "legacy"


@pytest.mark.parametrize("option", OPTIONS)
def test_production_configuration(option):
    config = {"receiver_" + option: "production"}

    assert _receiver_diagnostic_option(
        config, option, "default"
    ) == "production"


@pytest.mark.parametrize("option", OPTIONS)
def test_production_configuration_takes_precedence(option):
    config = {
        "phase_c_" + option: "legacy",
        "receiver_" + option: "production",
    }

    assert _receiver_diagnostic_option(
        config, option, "default"
    ) == "production"


def test_explicit_false_overrides_legacy_true():
    config = {
        "phase_c_diagnostics_enabled": True,
        "receiver_diagnostics_enabled": False,
    }

    assert _receiver_diagnostic_option(
        config, "diagnostics_enabled", True
    ) is False


def test_mixed_capture_formats_are_recognized(tmp_path):
    legacy = tmp_path / (
        "phase-c-20261124T120000Z-"
        + "a" * 32
        + ".json"
    )

    production = tmp_path / (
        "receiver-20261202T120000Z-"
        + "b" * 32
        + ".json"
    )

    unrelated = tmp_path / "receiver-backup.json"

    legacy.write_text("{}")
    production.write_text("{}")
    unrelated.write_text("{}")

    expected = {legacy, production}

    assert {
        item.path
        for item in list_captures(tmp_path, "receiver")
    } == expected

    assert {
        item.path
        for item in list_captures(tmp_path, "phase_c")
    } == expected


def test_mixed_capture_formats_share_retention(tmp_path):
    legacy = tmp_path / (
        "phase-c-20261124T120000Z-"
        + "a" * 32
        + ".json"
    )

    production = tmp_path / (
        "receiver-20261202T120000Z-"
        + "b" * 32
        + ".json"
    )

    legacy.write_text("{}")
    production.write_text("{}")

    os.utime(legacy, (100, 100))
    os.utime(production, (200, 200))

    result = prune_captures([
        (tmp_path, "receiver", 1),
    ])

    assert result["removed_files"] == 1
    assert result["retained_files"] == 1
    assert not legacy.exists()
    assert production.exists()


def test_new_capture_uses_production_filename(tmp_path):
    import json
    import re

    from user.rtldavis_receiver_diagnostics import (
        ReceiverDiagnostics,
        persist_captures,
    )

    diagnostics = ReceiverDiagnostics(
        before_seconds=0,
        after_seconds=0,
        clock=lambda: 100,
    )

    diagnostics.trigger("test", timestamp=100)

    paths = persist_captures(
        diagnostics,
        tmp_path,
        timestamp=101,
    )

    assert len(paths) == 1

    assert re.fullmatch(
        r"receiver-\d{8}T\d{6}Z-[0-9a-f]{32}\.json",
        paths[0].name,
    )

    assert json.loads(paths[0].read_text())["reason"] == "test"


def test_mixed_formats_share_gust_byte_budget(tmp_path):
    legacy = tmp_path / (
        "phase-c-20261124T120000Z-" + "a" * 32 + ".json"
    )

    production = tmp_path / (
        "receiver-20261202T120000Z-" + "b" * 32 + ".json"
    )

    gust = tmp_path / (
        "gust-20261202T120000000000Z-000001.json"
    )

    unrelated = tmp_path / "phase-c-backup.json"

    for path, timestamp in [
        (legacy, 100),
        (production, 200),
        (gust, 300),
        (unrelated, 50),
    ]:
        path.write_bytes(b"x" * 100)
        os.utime(path, (timestamp, timestamp))

    result = prune_captures(
        [
            (tmp_path, "receiver", 100),
            (tmp_path, "gust", 100),
        ],
        max_bytes=200,
    )

    assert result["removed_files"] == 1
    assert result["retained_files"] == 2
    assert result["retained_bytes"] == 200

    assert not legacy.exists()
    assert production.exists()
    assert gust.exists()
    assert unrelated.exists()
