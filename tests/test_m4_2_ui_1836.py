"""M4-2f: 1836 on the earth globe (ownership, markers, click), A08 view locks, start screen."""

from __future__ import annotations

import os
import subprocess
import sys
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


def _window1836():
    from game.ui.main_window import MainWindow
    import json

    codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
    gbr = codes.index("GBR")
    w = MainWindow(str(S1836), player_country_id=gbr, start_worker=False)
    w.resize(1460, 900)
    return w


@pytest.fixture()
def win1836():
    _app()
    w = _window1836()
    yield w
    w.close()


def test_1836_opens_on_the_globe_with_owners_and_markers(win1836):
    from game.ui import main_window as mw

    w = win1836
    assert w.globe is not None and w._view_stack.currentWidget() is w.globe
    assert w._btn_layer_globe.isChecked()
    f = w.globe.frame
    assert f.province_region_index.shape[0] == w.globe.geo.n_provinces
    owned = f.province_region_index >= 0
    import json

    raw = json.loads(S1836.read_text(encoding="utf-8"))
    assert int(owned.sum()) == sum(len(v) for v in raw["geography"]["region_provinces"].values())  # 841
    assert set(np.unique(f.region_owner_id[f.province_region_index[owned]])) == set(range(6))
    # map labels use the short names since M42-011 (full names stay in the state and tooltips)
    assert len(w.globe.owner_names) == 6 and "프로이센" in w.globe.owner_names.values()
    kinds = w.globe.marker_kind
    assert kinds.count("capital") == 6 and kinds.count("port") > 50
    # camera starts on London; the centre pixel is the London state
    w.globe.resize(900, 700)
    cx, cy = w.globe.width() / 2.0, w.globe.height() / 2.0
    dense = w.globe.pick_at_cpu(cx, cy)
    from game.renderer.globe.picking import region_of_dense

    rid = region_of_dense(dense, f.province_region_index)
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


def test_markers_are_painted_on_the_globe():
    # Other UI tests can already own an offscreen QApplication. Select QPA before
    # starting a fresh interpreter, even when the parent explicitly uses offscreen.
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONOPTIMIZE="0")
    if sys.platform == "win32":
        env.update(QT_QPA_PLATFORM="windows", QT_OPENGL="desktop")
    elif env.get("QT_QPA_PLATFORM") in ("offscreen", "minimal"):
        pytest.skip(f"Qt {env['QT_QPA_PLATFORM']} does not support QOpenGLWidget desktop rendering")
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve())], cwd=ROOT, timeout=180,
        env=env, capture_output=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0 and "marker pixels verified" in result.stdout, result.stdout + result.stderr
    print(result.stdout.strip())


def _check_windows_driver(info):
    # ModernGL can also run on CPU rasterizers. Fail closed for an unverified driver.
    vendor, renderer = info["GL_VENDOR"], info["GL_RENDERER"]
    print(f"GL_VENDOR={vendor} GL_RENDERER={renderer}", flush=True)
    software = ("llvmpipe", "softpipe", "swiftshader", "software", "gdi generic", "basic render", "warp")
    assert renderer and not any(tag in renderer.lower() for tag in software), f"software GL: {renderer}"
    assert vendor.lower().startswith(("ati technologies", "amd", "nvidia", "intel", "qualcomm")), (
        f"unverified Windows hardware GL driver: {vendor} / {renderer}"
    )


def _check_marker_frame():
    from PySide6.QtTest import QTest

    app = _app()
    print(f"QPA={app.platformName()}", flush=True)
    if sys.platform == "win32":
        assert app.platformName() == "windows", "expected the Windows desktop QPA"
    w = _window1836()
    try:
        w.show()
        assert QTest.qWaitForWindowExposed(w, 10000), "1836 window never exposed"
        app.processEvents()
        globe = w.globe
        previous = globe.frames_drawn
        globe.markers_drawn = 0  # no credit for a previous paint
        image = globe.grabFramebuffer()  # synchronous paintGL
        ctx = globe.context()
        status = globe.renderer_status()
        print(f"{status} markers_drawn={globe.markers_drawn} size={image.size()}", flush=True)
        assert ctx and ctx.isValid() and globe.isValid(), f"GL context initialization failed: {status}"
        assert ctx.format().version() >= (3, 3), f"OpenGL 3.3 required, got {ctx.format().version()}"
        assert globe.using_gpu and not globe.gpu_error, status  # includes initialization/draw stage
        if sys.platform == "win32":
            _check_windows_driver(globe._ctx.info)
        frame = globe.last_record
        assert not image.isNull() and frame and frame.gpu and frame.serial > previous, status
        assert globe.markers_drawn >= 1, "no markers painted on the captured GPU frame"
        # With the same camera and labels, removing only the markers must change pixels.
        globe.set_markers([])
        plain, control = globe.capture_frame()
        assert control.gpu and control.serial > frame.serial and globe.markers_drawn == 0
        assert plain.size() == image.size() and plain != image, "markers did not change the framebuffer"
    finally:
        w.close()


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
        assert len(g.country_homes) == 6
        lab = {lb.text: lb for lb in g.labels.country_labels(pri, owner, g.owner_names, g.country_homes)}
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


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    _check_marker_frame()
    print("marker pixels verified")
