"""Dated renderer R1 inside the real game with real GL (tools/engine1_dated_capture.py) under an X display or xvfb-run.
Skipped, not passed, where neither exists; the dated run also needs the kernels (EARTHTOSPACE_SKY_KERNEL_DIR)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from game.sky.provider import ENV_KERNEL_DIR

ROOT = Path(__file__).resolve().parents[1]
BOTH = {"system_bodies", "date_or_schematic_label", "round_trip", "shackleton_detail_drawn", "saturn_ring_shadow",
        "tongyeong_waves", "no_buildings_on_a_globe", "exploring_changes_nothing", "load_returns_to_the_saved_date",
        "every_pixel_drawn", "path_buttons_visible", "window_not_widened_by_the_page", "closed_to_the_entry_page",
        "same_simulation_with_and_without_the_page"}
DATED = {"venus_turns_backwards", "moon_phase_changes", "local_solar_time", "one_week_is_seven_real_days"}


def _run(tmp_path, *extra) -> dict:
    cmd = [sys.executable, str(ROOT / "tools" / "engine1_dated_capture.py"), "--out", str(tmp_path), *extra]
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") is None:
            pytest.skip("no X display and no xvfb-run: real-app flow NOT checked here")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1700x1100x24", *cmd]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=str(ROOT),
                       env=dict(os.environ, QT_QPA_PLATFORM="xcb", PYTHONPATH=str(ROOT)))
    path = tmp_path / "engine1_dated.json"
    assert path.exists(), r.stdout[-2000:] + r.stderr[-3000:]
    rep = json.loads(path.read_text(encoding="utf-8"))
    assert rep["finished"], rep.get("error")
    assert r.returncode == 0 and all(c["ok"] for c in rep["checks"].values()), \
        {k: c["detail"] for k, c in rep["checks"].items() if not c["ok"]}
    return rep


def test_schematic_without_kernels_at_125_percent(tmp_path):
    rep = _run(tmp_path, "--no-kernels", "--scale", "1.25")
    assert set(rep["checks"]) == BOTH and not rep["dated"] and rep["dpr"] == 1.25


@pytest.mark.skipif(not os.environ.get(ENV_KERNEL_DIR), reason="no kernels: the dated app flow is NOT checked here")
def test_dated_flow_at_125_percent(tmp_path):
    rep = _run(tmp_path, "--scale", "1.25")
    assert set(rep["checks"]) == BOTH | DATED and rep["dated"]
