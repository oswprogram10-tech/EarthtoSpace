"""Engine 1.0 foundation (R1): the switch, the app entry and the explore page wiring.

Qt offscreen for the controller logic (no GL draw); the real entry point (build/m2_app.py) with real GL under an
X display or xvfb-run for the full flow (skipped, not passed, where neither exists)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_switch_default_off():
    from game.engine1 import ENV, enabled

    assert ENV == "EARTHTOSPACE_ENGINE1"
    assert not enabled({})
    for v in ("", "0", "off", "no", "garbage"):
        assert not enabled({ENV: v})
    for v in ("1", "on", " TRUE ", "yes"):
        assert enabled({ENV: v})


def test_entry_point_imports_the_package_only_behind_the_switch():
    src = (ROOT / "build" / "m2_app.py").read_text(encoding="utf-8")
    guard = src.index('if os.environ.get("EARTHTOSPACE_ENGINE1"):')
    imp = src.index("from game.engine1 import install")
    assert guard < imp and src.count("game.engine1") == 1
    for p in (ROOT / "game").rglob("*.py"):  # nothing else in the game names the package
        if "engine1" in p.parts:
            continue
        assert "engine1" not in p.read_text(encoding="utf-8"), p


def test_package_never_touches_game_state_saves_or_other_views():
    pkg = ROOT / "game" / "engine1"
    text = "\n".join(p.read_text(encoding="utf-8") for p in pkg.rglob("*.py"))
    for banned in ("game.core.commands", "enqueue_command", "save_simulation", "persistence", "set_paused",
                   "giants_view", "detail_map", "surface_hub.dialog", "renderer.globe"):
        assert banned not in text, banned


def test_install_is_a_no_op_when_off(monkeypatch):
    monkeypatch.delenv("EARTHTOSPACE_ENGINE1", raising=False)
    from game.engine1 import install

    class _Win:
        pass

    w = _Win()
    assert install(w) is None and not hasattr(w, "engine1")


# ---------------------------------------------------------------- controller wiring (Qt offscreen, no GL draw)
@pytest.fixture()
def fake_win(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QStackedWidget, QWidget

    app = QApplication.instance() or QApplication([])

    class _RF:
        week = 0

    class _Diff:
        render_frame = _RF()

    class Win(QMainWindow):
        def __init__(self):
            super().__init__()
            self._view_stack = QStackedWidget()
            self.viewport = QWidget()
            self.globe = QWidget()
            self._view_stack.addWidget(self.viewport)
            self._view_stack.addWidget(self.globe)
            self.setCentralWidget(self._view_stack)
            self._lbl_status = QLabel()
            self.current_diff = _Diff()
            self.solar = True
            self.layers = []

        def layer_unlocked(self, layer):
            return self.solar

        def switch_layer(self, layer):
            self.layers.append(layer)

    w = Win()
    yield app, w
    ctl = getattr(w, "engine1", None)
    if ctl is not None:
        ctl.dispose()
    w.deleteLater()
    app.processEvents()


def test_controller_opens_page_and_closes_back_to_the_entry_page(fake_win):
    app, w = fake_win
    from game.engine1 import install

    ctl = install(w, force=True)
    assert ctl is w.engine1 and ctl.action.objectName() == "engine1_explore" and ctl.action.shortcut().toString() == "F9"
    w._view_stack.setCurrentWidget(w.viewport)
    assert ctl.open()
    assert w._view_stack.currentWidget() is ctl.page
    assert ctl.session.breadcrumb() == ["태양계"]
    ctl.page.exit_requested.emit()
    assert ctl.page is None and w._view_stack.currentWidget() is w.viewport
    # entered from the globe page: the path starts at Earth; a page change (layer button) closes the page
    w._view_stack.setCurrentWidget(w.globe)
    assert ctl.open()
    assert ctl.session.breadcrumb() == ["태양계", "지구"]
    w._view_stack.setCurrentWidget(w.viewport)
    assert ctl.page is None and ctl.counters["closed"] == 2


def test_locked_solar_view_skips_the_overview(fake_win):
    app, w = fake_win
    from game.engine1 import install

    w.solar = False
    ctl = install(w, force=True)
    w._view_stack.setCurrentWidget(w.viewport)
    assert ctl.open()
    page = ctl.page
    assert ctl.session.breadcrumb() == ["태양계", "지구"] and page.min_depth == 1
    assert not page.go_back()  # back from Earth leaves the page instead of showing the locked overview
    assert ctl.page is None


def test_missing_asset_hands_back_to_existing_views(fake_win):
    app, w = fake_win
    from game.engine1 import install
    from game.engine1.nav import View

    ctl = install(w, force=True)
    w._view_stack.setCurrentWidget(w.viewport)
    ctl.open()
    ctl._on_legacy("earth")
    assert ctl.page is None and w.layers == [100] and "지구본" in w._lbl_status.text()
    calls = []

    class _Act:
        def trigger(self):
            calls.append("surface")

    w.surface_action = _Act()
    ctl.open()
    ctl._on_legacy("moon")
    assert calls == ["surface"] and ctl.page is None
    ctl.open()
    ses = ctl.session
    for v in (View("body", "earth"), View("body", "moon"), View("site", "shackleton")):
        ses.nav.open(v, 0.0, ses.t_s)
        ses.nav.finish(ses.t_s)
    ctl._on_legacy("shackleton")  # a site: one level back, the page stays
    ses.nav.finish(ses.t_s)
    assert ctl.page is not None and ses.nav.current == View("body", "moon")


# ---------------------------------------------------------------- the real game entry point, real GL
def test_real_app_flow_system_earth_moon_shackleton_and_back(tmp_path):
    cmd = [sys.executable, str(ROOT / "tools" / "engine1_flow_capture.py"), "--out", str(tmp_path)]
    env = dict(os.environ, QT_QPA_PLATFORM="xcb", PYTHONPATH=str(ROOT))
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") is None:
            pytest.skip("no X display and no xvfb-run: real-app flow NOT checked here")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24"] + cmd
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env, cwd=str(ROOT))
    assert r.returncode == 0, r.stderr[-3000:]
    rep = json.loads((tmp_path / "engine1_flow_2035_1.json").read_text(encoding="utf-8"))
    if not rep.get("steps"):
        pytest.skip("no GL window here: real-app flow NOT checked")
    names = [s["name"] for s in rep["steps"]]
    views = [s["view"] for s in rep["steps"]]
    assert names[:8] == ["1_system", "2_earth", "3_moon", "4_shackleton", "5_shackleton_sunlit", "6_back_moon",
                         "7_back_earth", "8_back_system"]
    assert views[:8] == ["system:sun", "body:earth", "body:moon", "site:shackleton", "site:shackleton", "body:moon",
                         "body:earth", "system:sun"]
    for s in rep["steps"][1:4]:
        assert s["click"]["clicked"] and s["click"]["hop_started"]  # real mouse clicks on drawn rings
    assert rep["steps"][3]["site"] is not None and rep["steps"][2]["site"] is None  # props only in the detail
    assert rep["moon_camera_restored"]
    assert rep["lod_jitter"]["changes_during_jitter"] == 0
    sun = rep["sun"]
    assert sun["elev_sunlit_deg"] > 0 > sun["elev_start_deg"] or sun["elev_sunlit_deg"] > sun["elev_start_deg"]
    assert max(v or 0 for v in sun["shadow_lit_fraction_sunlit"].values()) > 0.1
    c = rep["closed"]
    assert c["page_none"] and c["same_as_before"] and c["gpu_releases"] == 1
    assert rep["state_hash_unchanged"] and rep["week_unchanged"]
    assert rep["counters"]["failed"] == 0 and rep["counters"]["legacy"] == 0
