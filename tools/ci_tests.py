"""Run one CI partition from the repository root. Forward pytest's exit status."""

import argparse
import subprocess
import sys
from pathlib import Path

# Keep mixed Qt/worker modules together so the headless job needs no display.
UI = (
    "b2_fix02_cargo",
    "b2_fix03_cargo_ids",
    "b2_validation02_load_atomicity",
    "d02_save_load",
    "d04_gpu_renderer",
    "globe_gpu",
    "globe_widget",
    "m2_playable",
    "m3_ui",
    "m4_1_globe_ui",
    "m4_2_fix_load_meta",
    "m4_2_fix_save_politics",
    "m4_2_fix_ui_width",
    "m4_2_ui_1836",
    "map_zoom_pan",
)
UI_FILES = [f"tests/test_{name}.py" for name in UI]
SUITES = {
    "headless": ["-m", "not slow", "tests", *(f"--ignore={path}" for path in UI_FILES)],
    "ui": ["-m", "not slow", *UI_FILES],
    "slow": ["-m", "slow", "tests"],
    "windows": [
        "tests/test_build_m1_app.py",
        "tests/test_m2_playable.py::test_m2_packaging_artifacts",
    ],
    "windows-gpu": [
        "tests/test_d04_gpu_renderer.py::test_d04_real_window_uses_gpu_path",
        "tests/test_globe_widget.py::test_real_window_globe_image_and_picking_agree",
    ],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=SUITES)
    args = parser.parse_args()
    if args.suite.startswith("windows") and sys.platform != "win32":
        parser.error("Windows required (NOT_RUN)")
    return subprocess.call(
        [sys.executable, "-m", "pytest", "-ra", f"--junitxml=reports/{args.suite}-junit.xml",
         *SUITES[args.suite]],
        cwd=Path(__file__).resolve().parents[1],
    )


if __name__ == "__main__":
    sys.exit(main())
