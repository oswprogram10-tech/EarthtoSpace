"""S32 runtime R2: nothing of the explore page stays mapped when the Qt event loop of the application returns.

Windows R1 check (d81e697): the controller's dispose() was never called by the real program, so the five satellite
kernels were still mapped when app.exec() returned. Each scenario runs tests/engine1_exit_probe.py in its own
process (a real QApplication and exec(), the controller installed and opened as the game does, five synthetic SPK
files really mapped with the game's SpkFile) and reads what it reports.

GL: with a GL context (Xvfb / a desktop) every page's GL objects are released exactly once; without one (the
offscreen platform) none were made and none are released. ETS_TEST_REQUIRE_GL=1 makes a missing context a failure.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests" / "engine1_exit_probe.py"
ZERO = {"spk_open": 0, "proc_maps": 0}

pytest.importorskip("PySide6")


def probe(scenario: str, tmp_path: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARTHTOSPACE_")}
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    r = subprocess.run([sys.executable, str(PROBE), scenario, str(tmp_path / "kernels")], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stderr[-3000:]
    rep = json.loads(r.stdout.strip().splitlines()[-1])
    linux = sys.platform.startswith("linux")
    for key in ("maps_at_quit", "maps_after_return"):
        got = rep[key]
        assert got["spk_open"] == 0 and (got["proc_maps"] == 0 if linux else got["proc_maps"] == -1), (key, rep)
    assert rep["files_renamed"], rep  # Windows: a mapped file cannot be renamed
    for made, n in zip(rep["gpu_made"], rep["gpu_releases"]):
        assert n == (1 if made else 0), rep
    if os.environ.get("ETS_TEST_REQUIRE_GL") == "1":
        assert all(rep["gpu_made"]), rep
    return rep


@pytest.mark.parametrize("scenario", ["close", "quit"])
def test_normal_end_releases_kernels_and_gpu_before_exec_returns(scenario, tmp_path):
    rep = probe(scenario, tmp_path)
    assert rep["maps_open"] == {"spk_open": 5, "proc_maps": 5 if sys.platform.startswith("linux") else -1}, rep
    assert rep["exit_code"] == 0 and rep["disposed"] is True and rep["dispose_errors"] == [], rep
    assert rep["sky_close_calls"] == 1 and rep["counters"]["opened"] == rep["counters"]["closed"] == 1, rep
    assert rep["menu_action_left"] is False and len(rep["gpu_releases"]) == 1, rep


def test_an_error_that_ends_the_program_with_a_code_still_releases(tmp_path):
    rep = probe("error_exit", tmp_path)
    assert rep["exit_code"] == 3 and rep["notes"] == ["unhandled RuntimeError: slot failed"], rep
    assert rep["disposed"] is True and rep["dispose_errors"] == [] and rep["sky_close_calls"] == 1, rep


def test_a_close_the_window_ignores_keeps_everything_until_the_real_end(tmp_path):
    rep = probe("ignored_close", tmp_path)
    kept = rep["after_ignored_close"]
    assert kept["disposed"] is False and kept["visible"] is True and kept["spk_open"] == 5, rep
    assert rep["disposed"] is True and rep["sky_close_calls"] == 1, rep


def test_dispose_is_idempotent_and_reentrant(tmp_path):
    rep = probe("reentry", tmp_path)
    assert rep["after_explicit_dispose"] == ZERO and rep["open_after_dispose"] is False, rep
    assert rep["sky_close_calls"] == 1 and rep["dispose_errors"] == [] and rep["counters"]["closed"] == 1, rep


def test_a_failing_page_release_does_not_keep_the_kernels(tmp_path):
    rep = probe("page_error", tmp_path)
    assert rep["dispose_errors"] == ["page: RuntimeError: release failed"], rep
    assert rep["sky_close_calls"] == 1 and rep["exit_code"] == 0, rep


def test_each_opened_page_releases_its_gpu_once(tmp_path):
    rep = probe("reopen", tmp_path)
    assert rep["counters"]["opened"] == rep["counters"]["closed"] == 2 and len(rep["gpu_releases"]) == 2, rep
    assert rep["sky_close_calls"] == 1, rep  # the kernels are opened once, for the session, and released once


@pytest.mark.parametrize("scenario", ["never_opened", "satellites_off"])
def test_nothing_opened_or_switch_off_ends_cleanly(scenario, tmp_path):
    rep = probe(scenario, tmp_path)
    assert rep["maps_open" if scenario == "satellites_off" else "maps_at_quit"]["spk_open"] == 0, rep
    assert rep["disposed"] is True and rep["dispose_errors"] == [] and rep["sky_close_calls"] == 0, rep


def test_engine_switch_off_installs_nothing(tmp_path):
    rep = probe("disabled", tmp_path)
    assert rep["installed"] is False and rep["engine1_imported_adapter"] is False and rep["exit_code"] == 0, rep
