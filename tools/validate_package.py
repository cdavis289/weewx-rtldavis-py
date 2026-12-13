"""Validate the packaged standalone RTL-Davis extension."""

import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from package import build, modules_for, VARIANTS


def validate(variant='legacy'):
    """Check archive contents, installer manifest and isolated imports."""
    package = build(variant)
    expected_modules = modules_for(variant)
    root_name = package.stem

    with tempfile.TemporaryDirectory() as directory:
        destination = Path(directory)

        with zipfile.ZipFile(package) as archive:
            assert archive.testzip() is None, "Corrupt ZIP archive"

            names = set(archive.namelist())
            prefix = f"{root_name}/bin/user/"

            modules = {
                name.removeprefix(prefix)
                for name in names
                if name.startswith(prefix)
                and name.endswith(".py")
            }

            assert modules == expected_modules, (
                f"Missing: {expected_modules - modules}; "
                f"Unexpected: {modules - expected_modules}"
            )

            assert not any(
                "__pycache__" in name or name.endswith(".pyc")
                for name in names
            ), "Generated Python files included"

            assert not any(
                "rtldavis_ab_diagnostics.py" in name
                for name in names
            ), "Obsolete A/B module included"

            assert f"{root_name}/install.py" in names
            archive.extractall(destination)

        root = destination / root_name
        installer = ast.parse(
            (root / "install.py").read_text()
        )

        manifest = [
            ast.literal_eval(node.value)
            for node in ast.walk(installer)
            if isinstance(node, ast.keyword)
            and node.arg == "files"
        ]

        expected_manifest = [
            ("bin/user", sorted(
                f"bin/user/{name}" for name in expected_modules
            ))
        ]

        assert len(manifest) == 1
        actual_manifest = [
            (target, sorted(files))
            for target, files in manifest[0]
        ]
        assert actual_manifest == expected_manifest

        # Isolated Python process: imports must come from the archive,
        # not the repository checkout or an existing user installation.
        code = """
import importlib
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "bin"))

for name in sys.argv[2:-1]:
    module = importlib.import_module("user." + name)
    location = Path(module.__file__).resolve()
    assert location.parent == root / "bin/user", location
    print("Imported:", module.__name__)

sys.path.insert(0, str(root))
installer = importlib.import_module("install")
installer.loader()
print("Installer loaded successfully")

from user import rtldavis as driver
from user import rtldavis_receiver as receiver
expected = sys.argv[-1]
assert driver.DRIVER_VARIANT == expected
receiver.Radio.start = lambda self: None
station = driver.RtldavisDriver(None, {"Rtldavis": {
    "diagnostic_summary_enabled": True,
    "wind_gust10_enabled": True,
}})
rx = station._radio.receiver
rx.start(0.0)
assert rx.timing_tolerance == 0.100
assert (rx._demodulator.diagnostic_counts is None) == (expected == "standard")
if expected == "standard":
    assert "windGust10" in station.sensor_map
    assert "user.rtldavis_diagnostic_controller" not in sys.modules
    for option in ("receiver_diagnostics_enabled", "phase_c_diagnostics_enabled",
                   "wind_validation_archive_enabled", "wind_validation_enabled",
                   "wind_capture_enabled", "wind_hybrid_shadow_enabled",
                   "wind_indexed_gust_shadow_enabled",
                   "wind_type9_log_enabled", "wind_sample_capture_enabled",
                   "gust_diagnostics_enabled", "frame_diagnostics_enabled",
                   "detailed_rf_diagnostics_enabled"):
        try:
            driver.RtldavisDriver(None, {"Rtldavis": {option: True}})
        except ValueError as exc:
            assert "diagnostics variant" in str(exc), str(exc)
        else:
            raise AssertionError("Unsupported option accepted: " + option)
print("Variant configuration verified:", expected)
"""

        subprocess.run(
            [
                sys.executable, "-I", "-c", code, str(root),
                *sorted(Path(name).stem for name in expected_modules),
                'standard' if variant == 'standard' else 'diagnostics',
            ],
            cwd=destination,
            check=True,
        )

    print("Package validation passed:", package)


if __name__ == "__main__":
    for variant in VARIANTS:
        validate(variant)
