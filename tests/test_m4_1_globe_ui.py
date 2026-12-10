"""M4-1: the 3D globe as a fourth view of the main window (offscreen; the real window is in gui_smoke_windows)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture()
def win():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.main_window import MainWindow

    _app = QApplication.instance() or QApplication([])
    w = MainWindow("data/scenario_2035.json", start_worker=False)
    yield w
    w.close()


def test_globe_view_opens_and_switches_back(win):
    from game.renderer.picking import VIEW_LAYER_SOLAR
    from game.ui import main_window as mw

    assert win.globe is None  # created on first use only
    win.switch_layer(mw.VIEW_LAYER_GLOBE)
    assert win.globe is not None and win._view_stack.currentWidget() is win.globe
    assert win.globe.geo is not None and win.globe.geo.n_provinces > 4000
    assert win.globe.style.theme_id  # a resolved theme, never empty
    assert win._btn_layer_globe.isChecked()
    win.switch_layer(VIEW_LAYER_SOLAR)
    assert win._view_stack.currentWidget() is win.viewport and win.viewport._view_layer == VIEW_LAYER_SOLAR
    g = win.globe
    win.switch_layer(mw.VIEW_LAYER_GLOBE)
    assert win.globe is g  # not rebuilt
    # simulation updates reach the globe
    win._on_state_diff(win.worker.request_initial_snapshot())
    assert win.globe.frame is win.current_diff.render_frame


def test_missing_map_keeps_the_game_on_the_node_view(win, monkeypatch, tmp_path):
    from game.renderer.picking import VIEW_LAYER_EARTH
    from game.ui import main_window as mw

    monkeypatch.setattr(mw, "EARTH_GEO_DIR", tmp_path / "nowhere")
    win.switch_layer(mw.VIEW_LAYER_GLOBE)
    assert win.globe is None and win.globe_error
    assert win._view_stack.currentWidget() is win.viewport and win.viewport._view_layer == VIEW_LAYER_EARTH
    assert "지구본을 열 수 없습니다" in win._lbl_status.text()


def test_broken_theme_add_on_is_reported_and_the_globe_still_opens(win, monkeypatch, tmp_path):
    """A04: a non-UTF-8 theme.json in the user folder used to make ThemeRegistry() raise, so the globe
    could not open at all. Now the globe opens with the default theme and the status bar lists it."""
    from game.themes import loader
    from game.ui import main_window as mw

    bad = tmp_path / "bad_theme"
    bad.mkdir()
    (bad / "theme.json").write_bytes('{"theme_id": "user.bad", "display_name": "한글"}'.encode("cp949"))
    monkeypatch.setattr(loader, "DEFAULT_USER_DIR", tmp_path)
    monkeypatch.setattr(loader.ThemeRegistry.__init__, "__defaults__", (loader.BUILTIN_DIR, tmp_path, None))
    win.switch_layer(mw.VIEW_LAYER_GLOBE)
    assert win.globe is not None and win.globe.style.theme_id == "builtin.antique"
    assert "애드온 문제 1건" in win._lbl_status.text()
    assert "UTF-8" in win._lbl_status.toolTip()
