"""M4-2f: 1836 on the earth globe (ownership, markers, click), A08 view locks, start screen. Offscreen."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("scenario,orbit,solar", [
    ("scenario_1836.json", False, False),
    ("scenario_1957.json", True, True),   # space age: known nodes, none explored yet
    ("scenario_2035.json", True, True),
])
def test_view_unlock_rule(scenario, orbit, solar):
    import json

    from game.core.constants import LAYER_BY_NAME
    from game.renderer.picking import VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR
    from game.ui.scenario_meta import view_unlocked

    raw = json.loads((ROOT / "data" / scenario).read_text(encoding="utf-8"))
    layer = np.array([LAYER_BY_NAME[r["layer"]] for r in raw["regions"]], dtype=np.int32)
    flags = np.array([1 if r.get("explored", True) else 0 for r in raw["regions"]], dtype=np.int32)
    era = int(raw["era"])
    assert view_unlocked(VIEW_LAYER_EARTH, layer, flags, era)
    assert view_unlocked(VIEW_LAYER_ORBIT, layer, flags, era) is orbit
    assert view_unlocked(VIEW_LAYER_SOLAR, layer, flags, era) is solar
    # before the space age a known but unexplored node does not open the view
    assert not view_unlocked(VIEW_LAYER_SOLAR, np.array([3]), np.array([0]), 3)
    assert view_unlocked(VIEW_LAYER_SOLAR, np.array([3]), np.array([1]), 3)


@pytest.fixture()
def win1836():
    _app()
    from game.ui.main_window import MainWindow
    import json

    codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
    gbr = codes.index("GBR")
    w = MainWindow(str(S1836), player_country_id=gbr, start_worker=False)
    w.resize(1460, 900)
    yield w
    w.close()


def test_1836_opens_on_the_globe_with_owners_and_markers(win1836):
    from game.ui import main_window as mw

    w = win1836
    assert w.globe is not None and w._view_stack.currentWidget() is w.globe
    assert w._btn_layer_globe.isChecked()
    f = w.globe.frame
    # WORLD-APPLY-01: the globe draws the finer 1836 layer while the game's frame stays on the base
    # provinces; every shown piece maps to a base province (or none) and the mapped table covers the map.
    pd_ = w.globe.parent_dense
    if pd_ is None:
        assert f.province_region_index.shape[0] == w.globe.geo.n_provinces
    else:
        assert pd_.shape[0] == w.globe.geo.n_provinces
        assert int(pd_.max()) < f.province_region_index.shape[0]
    shown_pri = w.globe._frame_arrays()[0]
    assert shown_pri.shape[0] == w.globe.geo.n_provinces
    owned = f.province_region_index >= 0
    import json

    raw = json.loads(S1836.read_text(encoding="utf-8"))
    assert int(owned.sum()) == sum(len(v) for v in raw["geography"]["region_provinces"].values())  # 841
    assert set(np.unique(f.region_owner_id[f.province_region_index[owned]])) == set(range(6))
    # map labels use the short names since M42-011 (full names stay in the state and tooltips)
    # the 1836 layer also names read-only and display polities (owner ids >= READONLY_OWNER0)
    from game.renderer.globe.widget import READONLY_OWNER0

    game_names = {k: v for k, v in w.globe.owner_names.items() if k < READONLY_OWNER0}
    assert sorted(game_names) == list(range(6)) and "프로이센" in game_names.values()
    kinds = w.globe.marker_kind
    assert kinds.count("capital") == 6 and kinds.count("port") > 50
    # camera starts on London; the centre pixel is the London state
    w.globe.resize(900, 700)
    cx, cy = w.globe.width() / 2.0, w.globe.height() / 2.0
    dense = w.globe.pick_at_cpu(cx, cy)
    from game.renderer.globe.picking import region_of_dense

    rid = region_of_dense(dense, shown_pri)  # the pick is a piece of the shown layer
    assert rid >= 0 and f.node_codes[rid] == "hist1836.GBR_LONDON"
    assert w.region_inspector._get_selected().region_id == rid  # inspector opens on the capital
    w._on_region_selected(rid)  # what a click does
    assert w.region_inspector is not None and w._panel_stack.currentIndex() == 0
    _ = mw


def test_1836_space_views_are_locked(win1836):
    from game.renderer.picking import VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR

    w = win1836
    assert not w._btn_layer_orbit.isEnabled() and not w._btn_layer_solar.isEnabled()
    for lv in (VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR):
        w.switch_layer(lv)  # e.g. a keyboard shortcut or an old saved view
        assert w._view_stack.currentWidget() is w.globe
        assert "아직 열리지 않은 화면" in w._lbl_status.text()


def test_2035_still_starts_on_the_orbit_view():
    _app()
    from game.renderer.picking import VIEW_LAYER_ORBIT
    from game.ui.main_window import MainWindow

    w = MainWindow(str(ROOT / "data" / "scenario_2035.json"), start_worker=False)
    try:
        assert w.globe is None and w._view_stack.currentWidget() is w.viewport
        assert w.viewport._view_layer == VIEW_LAYER_ORBIT
        assert w._btn_layer_orbit.isEnabled() and w._btn_layer_solar.isEnabled()
    finally:
        w.close()


def test_start_screen_lists_1836():
    _app()
    from game.ui.country_select import CountrySelectDialog

    d = CountrySelectDialog(scenario_path=ROOT / "data" / "scenario_2035.json")
    labels = [d._scen_combo.itemText(i) for i in range(d._scen_combo.count())]
    assert any(t.startswith("1836년") for t in labels)
    d._scen_combo.setCurrentIndex(next(i for i, t in enumerate(labels) if t.startswith("1836년")))
    texts = [d._list.item(i).text() for i in range(d._list.count())]
    assert len(texts) == 6 and any("[GBR]" in t and "주 73개" in t for t in texts)
    assert not any("발사장" in t for t in texts)
    d.close()


def test_markers_are_painted_on_the_globe(win1836):
    w = win1836
    if not w.globe.using_gpu:
        pytest.skip("markers are drawn over the GPU globe; this offscreen platform has no GL")
    w.globe.resize(900, 700)
    w.globe.grabFramebuffer()
    assert w.globe.markers_drawn >= 1


def test_country_label_sits_on_the_core_not_overseas():
    """France owns Algerian coast in 1836; its label must stay in metropolitan France (not Spain)."""
    _app()
    from game.ui.main_window import MainWindow

    import json

    codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
    w = MainWindow(str(S1836), player_country_id=codes.index("FRA"), start_worker=False)
    try:
        g = w.globe
        pri, _rgba, owner = g._frame_arrays()
        # read-only countries on the 1836 layer (JOSEON-BIND-01) get homes too, under READONLY_OWNER0;
        # every one of the 6 game countries must have its own
        from game.renderer.globe.widget import READONLY_OWNER0

        assert {k for k in g.country_homes if k < READONLY_OWNER0} == set(range(6))
        assert all(k >= READONLY_OWNER0 for k in g.country_homes if k not in range(6))
        # CLOSURE-04 display polities share names with game countries (e.g. British North America is also
        # "영국"), so the game countries' own labels are taken with every non-game owner masked out
        game_owner = np.where(owner < READONLY_OWNER0, owner, -1)
        lab = {lb.text: lb for lb in g.labels.country_labels(pri, game_owner, g.owner_names, g.country_homes)}
        assert len(lab) == 6
        fra = lab["프랑스"]  # short names on the map since M42-011
        assert 43.0 < fra.lat < 50.0 and -2.0 < fra.lon < 7.0, (fra.lat, fra.lon)
        gbr = lab["영국"]
        assert 50.0 < gbr.lat < 58.0 and -6.0 < gbr.lon < 2.0, (gbr.lat, gbr.lon)  # not Australia or Canada
        usa = lab["미국"]
        assert 30.0 < usa.lat < 45.0 and -95.0 < usa.lon < -70.0, (usa.lat, usa.lon)
        # without homes (other scenarios) the largest block is used: still a single land block
        assert g.labels.country_labels(pri, owner, g.owner_names)
    finally:
        w.close()
