"""Compare installed archive behavior in independent Python interpreters.

No SDR hardware is needed. This exercises real receiver and driver decisions
using captured payloads and synthetic IQ; it is not a live RF benchmark.
"""
import difflib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from package import build, VARIANTS


def run_probe(variant, mode, parent):
    archive = build(variant)
    destination = parent / (variant + "-" + mode)
    destination.mkdir()
    with zipfile.ZipFile(archive) as package:
        package.extractall(destination)
    root = destination / archive.stem
    probe = Path(__file__).with_name("package_behavior_probe.py")
    result = subprocess.run(
        [sys.executable, "-I", str(probe), str(root), mode],
        cwd=destination, check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def compare(reference, candidate, label):
    if reference != candidate:
        before = json.dumps(reference, sort_keys=True, indent=2).splitlines()
        after = json.dumps(candidate, sort_keys=True, indent=2).splitlines()
        difference = "\n".join(difflib.unified_diff(
            before, after, fromfile="standard", tofile=label, lineterm=""))
        raise AssertionError("Packaged behavior differs:\n" + difference)
    print("Equivalent core behavior:", label)


def main():
    with tempfile.TemporaryDirectory() as directory:
        parent = Path(directory)
        reference = run_probe("standard", "basic", parent)
        for variant in VARIANTS:
            if variant == "standard":
                continue
            for mode in ("basic", "research"):
                compare(reference, run_probe(variant, mode, parent),
                        variant + "/" + mode)


if __name__ == "__main__":
    main()
