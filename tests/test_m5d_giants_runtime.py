"""M5-D giants runtime R1: default-OFF observation view for Jupiter, Saturn, Uranus and Neptune.

Covers the switch, the spec (rings only where the concept has values, no game objects), the picture (Jupiter
bands, Saturn ring, Uranus tilt with ring/planet occlusion both ways, Neptune's blue distinct from Uranus),
GPU/CPU agreement, and the window flow (solar view mark -> observation -> back) with the game state, save bytes,
viewport transform and existing node clicks unchanged. The real GL window path is driven by
tools/m5d_giants_capture.py (xvfb / Windows).
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
S2035 = ROOT / "data" / "scenario_2035.json"
S1957 = ROOT / "data" / "scenario_1957.json"
S1836 = ROOT / "data" / "scenario_1836.json"


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ----------------------------------------------------------------------------- switch
def test_switch_values_and_default_off():
    from game.giants_view import ENV, enabled, mode

    assert ENV == "EARTHTOSPACE_GIANTS_VIEW"
    assert mode({}) == "off" and not enabled({})
    for v in ("", "0", "off", "no", "garbage"):
        assert mode({ENV: v}) == "off"
    for v in ("1", "on", "GPU", " true "):
        assert mode({ENV: v}) == "gpu"
    assert mode({ENV: "low"}) == "low"


def test_entry_point_imports_the_package_only_behind_the_switch():
    src = (ROOT / "build" / "m2_app.py").read_text(encoding="utf-8")
    guard = src.index('if os.environ.get("EARTHTOSPACE_GIANTS_VIEW"):')
    imp = src.index("from game.giants_view import install")
    assert guard < imp and src.count("from game.giants_view") == 1
    # nothing else in the game references the package
    for p in list((ROOT / "game").rglob("*.py")):
        if "giants_view" in p.parts:
            continue
        assert "giants_view" not in p.read_text(encoding="utf-8"), p


def test_shared_render_and_window_files_are_not_touched_by_the_package():
    """The package hooks in from outside: viewport, main window, picking, surface atlas and detail map code
    never name it, and it never imports the detail map, the globe or the surface atlas."""
    pkg = ROOT / "game" / "giants_view"
    text = "\n".join(p.read_text(encoding="utf-8") for p in pkg.glob("*.py"))
    for banned in ("detail_map", "renderer.globe", "surface_hub", "game.core.commands", "enqueue", "save_simulation",
                   "persistence"):
        assert banned not in text, banned


# ----------------------------------------------------------------------------- spec
def test_spec_scope_rings_and_provenance():
    from game.giants_view.spec import load_spec

    s = load_spec()
    b = s["bodies"]
    assert tuple(b) == ("jupiter", "saturn", "uranus", "neptune")
    assert b["saturn"]["rings"]["kind"] == "saturn_concept" and b["uranus"]["rings"]["kind"] == "thin_set"
    for k in ("jupiter", "neptune"):
        assert b[k]["rings"] is None
        prior = b[k]["rings_in_prior_concept"]
        assert prior["present"] is True and prior["drawn_here"] is False
    # physics copied unchanged from the R2 contract (tools/m5d_preview/gas_giants_contract.json @ 1960e8e)
    assert [b[k]["flattening"] for k in b] == [0.06487, 0.09796, 0.02293, 0.01708]
    assert [b[k]["obliquity_deg"] for k in b] == [3.13, 26.73, 97.77, 28.32]
    assert b["uranus"]["presentation"]["pole_azimuth_deg"] == 55.0
    assert len(b["uranus"]["rings"]["bands"]) == 10
    pv = s["provenance"]
    assert pv["contract_commit"] == "1960e8e732baa960bd4a783ab0955f39e2438c48"
    assert len(pv["contract_sha256"]) == 64
    assert "self-made candidate" in s["status"] and "does NOT replace" in s["status"]
    # no game objects: no province, facility, city, picking or owner field anywhere in the spec
    keys: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                keys.append(k.lower())
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(s)
    tokens = {t for k in keys for t in k.split("_")}
    for word in ("province", "provinces", "facility", "facilities", "city", "cities", "building", "buildings",
                 "owner", "picking", "landing", "settlement"):
        assert word not in tokens, word


def test_spec_refuses_a_ring_without_values(tmp_path):
    from game.giants_view.spec import SpecError, load_spec

    s = json.loads((ROOT / "assets" / "giants" / "giants_spec.json").read_text(encoding="utf-8"))
    s["bodies"]["jupiter"]["rings_in_prior_concept"]["drawn_here"] = True
    p = tmp_path / "s.json"
    p.write_text(json.dumps(s), encoding="utf-8")
    with pytest.raises(SpecError):
        load_spec(p)
    s["schema"] = "other"
    p.write_text(json.dumps(s), encoding="utf-8")
    with pytest.raises(SpecError):
        load_spec(p)


def test_uranus_pole_is_tilted_by_its_obliquity():
    from game.giants_view.spec import _rot_y, _rot_z, load_spec

    s = load_spec()
    for k, b in s["bodies"].items():
        m = _rot_y(b["presentation"]["pole_azimuth_deg"]) @ _rot_z(b["obliquity_deg"])
        pole_w = m @ np.array([0.0, 1.0, 0.0])
        assert math.degrees(math.acos(np.clip(pole_w[1], -1, 1))) == pytest.approx(b["obliquity_deg"], abs=1e-9)


# ----------------------------------------------------------------------------- picture
def _egl():
    try:
        import moderngl

        return moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # pragma: no cover - CI machines without EGL
        pytest.skip(f"no EGL context: {exc}")


@pytest.fixture(scope="module")
def gl():
    ctx = _egl()
    yield ctx
    ctx.release()


def _render(gl, key, layers=None, cam=None, size=256):
    from game.giants_view.shading import ALL_LAYERS, render_offscreen
    from game.giants_view.spec import Camera, load_spec

    s = load_spec()
    return render_offscreen(s, key, cam or Camera.default(s), size, size, ALL_LAYERS if layers is None else layers, ctx=gl)


def _ring_plane_hit(key, cam, size):
    """Independent ray / ring-annulus test in the body frame (not the shader's code)."""
    from game.giants_view.spec import frames, load_spec, ring_params

    s = load_spec()
    fr, rp = frames(s, key, cam), ring_params(s, key)
    xs = (np.arange(size) + 0.5) / size * 2 - 1
    nx, ny = np.meshgrid(xs, -xs)
    d = fr["fwd"] + (nx * fr["tan_half"])[..., None] * fr["right"] + (ny * fr["tan_half"])[..., None] * fr["up"]
    t = -fr["eye"][1] / d[..., 1]
    p = fr["eye"] + d * t[..., None]
    r = np.hypot(p[..., 0], p[..., 2])
    return (t > 0) & (r >= rp["r_in"] + 0.05) & (r <= rp["r_out"] - 0.05)


def test_jupiter_has_latitude_bands(gl):
    img = _render(gl, "jupiter", layers=1, size=320)
    lum = img[..., :3] @ np.array([0.2126, 0.7152, 0.0722])
    lit = img[..., 3] > 0.99
    rows, cols = np.nonzero(lit)
    cy, cx = int(rows.mean()), int(cols.mean())
    col = lum[lit[:, cx], cx]
    col_profile = lum[:, cx][lit[:, cx]]
    row_profile = lum[cy, :][lit[cy, :]]
    # many alternating bands along the meridian; smooth along a parallel (only lighting)
    trimmed = col_profile[len(col_profile) // 6: -len(col_profile) // 6]
    swings = np.sum(np.abs(np.diff(np.sign(np.diff(np.convolve(trimmed, np.ones(3) / 3, "valid"))))) > 0)
    assert swings >= 8
    detrend = lambda v: v - np.convolve(v, np.ones(15) / 15, "same")  # noqa: E731
    assert np.std(detrend(col_profile)[10:-10]) > 2.5 * np.std(detrend(row_profile)[10:-10])
    assert col.size > 50


def test_saturn_ring_front_covers_the_planet_and_back_is_hidden(gl):
    from game.giants_view.spec import Camera, load_spec

    s = load_spec()
    cam = Camera.default(s)
    B = _render(gl, "saturn", layers=1, cam=cam)[..., 3] > 0.5
    body = _render(gl, "saturn", layers=3, cam=cam)  # planet with its atmosphere, no ring
    rings = _render(gl, "saturn", layers=4, cam=cam)
    comp = _render(gl, "saturn", layers=7, cam=cam)
    R = rings[..., 3] > 0.5
    annulus = _ring_plane_hit("saturn", cam, 256)
    front = B & R
    hidden = B & annulus & ~R
    outside = R & ~B
    assert front.sum() > 200 and hidden.sum() > 200 and outside.sum() > 2000
    # opaque concept ring: where it is in front the picture is the ring; behind, the planet
    assert np.abs(comp[front][:, :3] - rings[front][:, :3]).max() < 1e-4
    assert np.abs(comp[hidden][:, :3] - body[hidden][:, :3]).max() < 1e-4


def test_uranus_ring_is_tilted_and_occludes_both_ways_when_turned(gl):
    from game.giants_view.spec import Camera, load_spec

    s = load_spec()
    rings = _render(gl, "uranus", layers=4)
    ys, xs = np.nonzero(rings[..., 3] > 0.05)
    cov = np.cov(np.stack([xs - xs.mean(), -(ys - ys.mean())]))
    w, v = np.linalg.eigh(cov)
    major = v[:, np.argmax(w)]
    angle = abs(math.degrees(math.atan2(major[1], major[0])))
    angle = min(angle, 180 - angle)
    assert angle > 55.0  # the 97.77 deg pole puts the ring near upright on screen (Saturn's is near flat)
    srings = _render(gl, "saturn", layers=4)
    ys2, xs2 = np.nonzero(srings[..., 3] > 0.05)
    w2, v2 = np.linalg.eigh(np.cov(np.stack([xs2 - xs2.mean(), -(ys2 - ys2.mean())])))
    m2 = v2[:, np.argmax(w2)]
    a2 = abs(math.degrees(math.atan2(m2[1], m2[0])))
    assert min(a2, 180 - a2) < 35.0
    # turned toward edge-on the thin ring crosses the disc: its near arc covers the planet, its far arc is hidden
    cam = Camera(30.0, 14.0, 12.5)
    B = _render(gl, "uranus", layers=1, cam=cam)[..., 3] > 0.5
    body = _render(gl, "uranus", layers=3, cam=cam)
    rings = _render(gl, "uranus", layers=4, cam=cam)
    comp = _render(gl, "uranus", layers=7, cam=cam)
    R = rings[..., 3] > 0.3
    annulus = _ring_plane_hit("uranus", cam, 256) & (rings[..., 3] >= 0)  # plane hit inside the ring set span
    front = B & R
    hidden = B & annulus & (rings[..., 3] == 0)
    assert front.sum() > 20 and hidden.sum() > 200
    ring_rgb = np.array(s["bodies"]["uranus"]["presentation"]["ring_colour"])
    # in front: the grey ring blends over the planet (closer to grey than the bare planet)
    d_comp = np.linalg.norm(comp[front][:, :3] - body[front][:, :3], axis=1)
    assert np.median(d_comp) > 0.03
    assert np.abs(comp[hidden][:, :3] - body[hidden][:, :3]).max() < 1e-4
    assert ring_rgb.std() < 0.05  # the contract's neutral grey


@pytest.mark.parametrize("yaw", [30.0, 45.0, 60.0, 240.0])
def test_thin_rings_stay_on_the_ring_set_near_edge_on(gl, yaw):
    """Regression: near edge-on, rays almost along the ring plane must not draw a line across the screen."""
    from game.giants_view.spec import Camera, frames, load_spec, ring_params

    s = load_spec()
    cam = Camera(yaw, 14.0, 9.0)
    size = 256
    a = _render(gl, "uranus", layers=4, cam=cam, size=size)[..., 3]
    fr, rp = frames(s, "uranus", cam), ring_params(s, "uranus")
    xs = (np.arange(size) + 0.5) / size * 2 - 1
    nx, ny = np.meshgrid(xs, -xs)
    d = fr["fwd"] + (nx * fr["tan_half"])[..., None] * fr["right"] + (ny * fr["tan_half"])[..., None] * fr["up"]
    t = -fr["eye"][1] / d[..., 1]
    p = fr["eye"] + d * t[..., None]
    r = np.hypot(p[..., 0], p[..., 2])
    near = (t > 0) & (r > rp["r_in"] - 0.25) & (r < rp["r_out"] + 0.25)
    assert (a > 0.02).sum() > 50
    assert not ((a > 0.02) & ~near).any()


def _disc_hue(img):
    import colorsys

    m = img[..., 3] > 0.99
    rgb = img[m][:, :3].mean(axis=0)
    h, _, sat = colorsys.rgb_to_hls(*np.clip(rgb, 0, 1))
    return h * 360.0, rgb


def test_neptune_blue_is_distinct_from_uranus_cyan(gl):
    hu, rgb_u = _disc_hue(_render(gl, "uranus", layers=3))
    hn, rgb_n = _disc_hue(_render(gl, "neptune", layers=3))
    assert 165 < hu < 195 and 205 < hn < 235 and hn - hu > 20
    assert rgb_n[2] > 1.5 * rgb_n[1] and abs(rgb_u[1] - rgb_u[2]) < 0.12 * rgb_u[2]
    from game.giants_view.spec import load_spec

    t = load_spec()["bodies"]
    assert t["neptune"]["atmosphere"]["tint"][2] > 2 * t["neptune"]["atmosphere"]["tint"][1]


def test_jupiter_and_neptune_draw_no_ring(gl):
    for k in ("jupiter", "neptune"):
        assert float(_render(gl, k, layers=4)[..., 3].max()) == 0.0


def test_gpu_and_low_spec_cpu_paths_agree(gl):
    from game.giants_view.shading import render_cpu, to_rgb8
    from game.giants_view.spec import Camera, load_spec

    s = load_spec()
    for k in s["bodies"]:
        g = to_rgb8(_render(gl, k, size=160)).astype(int)
        c = to_rgb8(render_cpu(s, k, Camera.default(s), 160, 160, quality="normal")).astype(int)
        d = np.abs(g - c)
        assert d.mean() < 0.3 and np.percentile(d, 99.5) <= 6, (k, d.mean())


def test_low_spec_render_is_fast_and_deterministic():
    import time

    from game.giants_view.shading import render_cpu
    from game.giants_view.spec import Camera, load_spec

    s = load_spec()
    t = time.perf_counter()
    a = render_cpu(s, "saturn", Camera.default(s), 300, 200)
    elapsed = time.perf_counter() - t
    b = render_cpu(s, "saturn", Camera.default(s), 300, 200)
    assert np.array_equal(a, b) and elapsed < 3.0


# ----------------------------------------------------------------------------- window flow
@pytest.fixture()
def win2035():
    _app()
    from game.ui.main_window import MainWindow

    w = MainWindow(str(S2035), player_country_id=0, start_worker=False)
    w.resize(1460, 900)
    w.show()
    yield w
    ctl = getattr(w, "giants_view", None)
    if ctl is not None:
        ctl.dispose()
    w.close()


def _click(widget, x, y):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(round(x)), int(round(y))))


def _pump():
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    for _ in range(3):
        QApplication.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_install_is_none_when_off(win2035, monkeypatch):
    from game.giants_view import install

    monkeypatch.delenv("EARTHTOSPACE_GIANTS_VIEW", raising=False)
    assert install(win2035) is None and not hasattr(win2035, "giants_view")


def test_marks_only_on_the_solar_layer_and_click_opens_then_back(win2035):
    from game.giants_view import install
    from game.renderer.picking import VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR

    w = win2035
    ctl = install(w, force_mode="low")
    assert ctl is not None and w.giants_view is ctl
    vp = w.viewport
    core = w.worker._core
    h0 = core.state.compute_state_hash()
    for layer in (VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT):
        w.switch_layer(layer)
        _pump()
        assert not ctl.solar_active()
        for _k, x, y in ctl.marks():
            _click(vp, x, y)
        assert ctl.page is None and ctl.counters["opened"] == 0
    w.switch_layer(VIEW_LAYER_SOLAR)
    vp.zoom_at(1.3, 300.0, 200.0)
    vp.pan_by(12.0, -7.0)
    _pump()
    t0 = vp.view_transform()
    assert ctl.solar_active()
    keys = []
    for key, x, y in ctl.marks():
        _click(vp, x, y)
        _pump()
        page = ctl.page
        assert page is not None and w._view_stack.currentWidget() is page and page.key == key
        assert page.surface.frames_drawn >= 0 and "자체 제작 후보" in page.lbl_info.text()
        keys.append(key)
        page.btn_back.click()
        assert w._view_stack.indexOf(page) == -1
        _pump()
        assert ctl.page is None and w._view_stack.currentWidget() is vp
    assert keys == ["jupiter", "saturn", "uranus", "neptune"]
    assert vp.view_transform() == t0 and vp._view_layer == VIEW_LAYER_SOLAR
    assert ctl.counters == {"opened": 4, "closed": 4, "failed": 0, "clicks_consumed": 4}
    assert core.state.compute_state_hash() == h0


def test_esc_layer_switch_and_body_combo(win2035):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from game.giants_view import install
    from game.renderer.picking import VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR

    w = win2035
    ctl = install(w, force_mode="low")
    w.switch_layer(VIEW_LAYER_SOLAR)
    _pump()
    assert ctl.open("uranus")
    page = ctl.page
    page.combo_body.setCurrentIndex(page.combo_body.findData("neptune"))
    assert page.key == "neptune" and page.surface.key == "neptune"
    QTest.keyClick(page, Qt.Key.Key_Escape)
    _pump()
    assert ctl.page is None and w._view_stack.currentWidget() is w.viewport
    assert ctl.open("saturn")
    w.switch_layer(VIEW_LAYER_ORBIT)  # a layer button while observing leaves and frees the page
    _pump()
    assert ctl.page is None and w._view_stack.currentWidget() is w.viewport
    assert ctl.open("saturn") is False  # not on the solar layer


def test_existing_node_click_is_never_taken(win2035):
    from game.giants_view import install
    from game.renderer.picking import VIEW_LAYER_SOLAR, ScreenNode

    w = win2035
    ctl = install(w, force_mode="low")
    w.switch_layer(VIEW_LAYER_SOLAR)
    _pump()
    key, x, y = ctl.marks()[0]
    assert ctl.hit(x, y) == key
    vp = w.viewport
    fake = ScreenNode(region_idx=7, px=x + 3, py=y, radius_px=15.0, name="n", explored=True, has_alert=False)
    vp.last_paint = (vp.paint_serial, (vp.width(), vp.height()), (fake,))
    assert ctl.hit(x, y) is None
    got = []
    vp.region_selected.connect(got.append)
    vp._screen_nodes = [fake]
    _click(vp, x, y)
    _pump()
    assert ctl.page is None and got == [7]


def test_gpu_failure_returns_to_the_solar_view_and_load_failure_stays(win2035, monkeypatch):
    from game.giants_view import install
    from game.giants_view import view as gv
    from game.renderer.picking import VIEW_LAYER_SOLAR

    w = win2035
    ctl = install(w, force_mode="gpu")
    w.switch_layer(VIEW_LAYER_SOLAR)
    _pump()
    h0 = w.worker._core.state.compute_state_hash()
    assert ctl.open("jupiter")
    page = ctl.page
    page.surface._fail("초기화", RuntimeError("no GL 3.3"))
    _pump()
    assert ctl.page is None and w._view_stack.currentWidget() is w.viewport
    # R2: the status bar is one cut line, so it carries only the way back; the full text is in the wrapped notice
    assert ctl.counters["failed"] == 1 and "EARTHTOSPACE_GIANTS_VIEW=low" in w._lbl_status.text()
    assert ctl.notice.isVisible() and "태양계 화면으로 돌아왔습니다" in ctl.notice.label.text()
    assert "EARTHTOSPACE_GIANTS_VIEW=low" in ctl.notice.label.text()

    class Broken(gv.GiantObservePage):
        def __init__(self, *a, **k):
            raise OSError("missing file")

    monkeypatch.setattr(gv, "GiantObservePage", Broken)
    assert ctl.open("saturn") is False
    assert w._view_stack.currentWidget() is w.viewport and ctl.counters["failed"] == 2
    assert w.worker._core.state.compute_state_hash() == h0


def test_broken_spec_leaves_the_game_as_before(win2035, monkeypatch, tmp_path):
    from game.giants_view import install, spec

    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(spec, "SPEC_FILE", bad)
    monkeypatch.setattr(spec.load_spec, "__defaults__", (bad,))
    assert install(win2035, force_mode="gpu") is None
    assert "거대행성 관측을 켤 수 없습니다" in win2035._lbl_status.text()
    from PySide6.QtWidgets import QWidget

    assert win2035.viewport.findChild(QWidget, "GiantsSolarMarks") is None


def test_1836_has_no_solar_view_so_nothing_opens():
    _app()
    from game.giants_view import install
    from game.ui.main_window import MainWindow

    codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
    w = MainWindow(str(S1836), player_country_id=codes.index("GBR"), start_worker=False)
    try:
        ctl = install(w, force_mode="low")
        assert ctl is not None and not ctl.solar_active()
        assert ctl.open("jupiter") is False and ctl.page is None
        ctl.dispose()
    finally:
        w.close()


SAVE_SCRIPT = r"""
import os, sys, json, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
scen, use_view = sys.argv[2], sys.argv[3] == "1"
from PySide6.QtWidgets import QApplication
app = QApplication([])
from game.core.persistence import save_simulation
from game.ui.main_window import MainWindow
from game.renderer.picking import VIEW_LAYER_SOLAR
w = MainWindow(scen, player_country_id=0, start_worker=False)
w.show(); app.processEvents()
core = w.worker._core
if use_view:
    from game.giants_view import install
    ctl = install(w, force_mode="low")
    w.switch_layer(VIEW_LAYER_SOLAR); app.processEvents()
for week in range(6):
    if use_view:
        for k in ("jupiter", "saturn", "uranus", "neptune"):
            assert ctl.open(k); app.processEvents(); ctl.page.surface.image(); ctl.close(); app.processEvents()
    core.step_week()
out = os.path.join(tempfile.mkdtemp(), "s.sav")
save_simulation(core, out)
print(json.dumps({"hash": str(core.state.compute_state_hash()), "bytes": open(out, "rb").read().hex()}))
w.close()
"""


@pytest.mark.parametrize("scenario", [S2035, S1957])
def test_game_state_and_save_bytes_are_unchanged(scenario):
    _app()
    outs = []
    for flag in ("0", "1"):
        r = subprocess.run([sys.executable, "-c", SAVE_SCRIPT, str(ROOT), str(scenario), flag],
                           capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr[-2000:]
        outs.append(json.loads(r.stdout.strip().splitlines()[-1]))
    assert outs[0]["hash"] == outs[1]["hash"]
    assert outs[0]["bytes"] == outs[1]["bytes"]


# ----------------------------------------------------------------------------- R2 (Windows review defects)
# GLSL 3.30 built-in function names (core + deprecated noise*). A user function with one of these names and a
# different return type is a compile error on strict drivers (AMD Radeon refused "float noise3(vec3)").
GLSL_BUILTINS = set("""
radians degrees sin cos tan asin acos atan sinh cosh tanh asinh acosh atanh pow exp log exp2 log2 sqrt inversesqrt
abs sign floor trunc round roundEven ceil fract mod modf min max clamp mix step smoothstep isnan isinf
floatBitsToInt floatBitsToUint intBitsToFloat uintBitsToFloat length distance dot cross normalize faceforward
reflect refract matrixCompMult outerProduct transpose determinant inverse lessThan lessThanEqual greaterThan
greaterThanEqual equal notEqual any all not textureSize texture textureProj textureLod textureOffset texelFetch
texelFetchOffset textureProjOffset textureLodOffset textureProjLod textureProjLodOffset textureGrad
textureGradOffset textureProjGrad textureProjGradOffset dFdx dFdy fwidth noise1 noise2 noise3 noise4
""".split())


def _frag_function_names():
    import re

    from game.giants_view.shading import FRAG

    return re.findall(r"^\s*(?:float|vec[234]|int|bool|void)\s+(\w+)\s*\(", FRAG, re.M)


def test_r2_shader_defines_no_glsl_builtin_name():
    """Runs everywhere (no GL needed): the shader's own functions avoid every GLSL 3.30 built-in name."""
    names = _frag_function_names()
    assert "vnoise3" in names and "main" in names
    assert not set(names) & GLSL_BUILTINS, set(names) & GLSL_BUILTINS


def test_r2_shader_compiles_with_strict_reference_compiler(tmp_path):
    """glslangValidator (Khronos reference front end) refuses the R1 overload like the AMD driver did."""
    import shutil

    exe = shutil.which("glslangValidator")
    if exe is None:
        pytest.skip("glslangValidator not installed: strict compile NOT checked here")
    from game.giants_view.shading import FRAG, VERT

    for name, src in (("giant.vert", VERT), ("giant.frag", FRAG)):
        f = tmp_path / name
        f.write_text(src.strip() + "\n", encoding="utf-8")
        r = subprocess.run([exe, str(f)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
    bad = tmp_path / "r1.frag"
    bad.write_text(FRAG.replace("vnoise3", "noise3").strip() + "\n", encoding="utf-8")
    r = subprocess.run([exe, str(bad)], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "noise3" in r.stdout  # the check itself would catch the R1 defect


def test_r2_switching_bodies_replaces_moons_and_status(win2035):
    from game.giants_view import install
    from game.renderer.picking import VIEW_LAYER_SOLAR

    w = win2035
    ctl = install(w, force_mode="low")
    w.switch_layer(VIEW_LAYER_SOLAR)
    _pump()
    assert ctl.open("jupiter")
    page = ctl.page
    assert "이오" in page.lbl_info.text() and "목성" in w._lbl_status.text()
    expected = {"saturn": ("타이탄", "토성"), "uranus": ("미란다", "천왕성"), "neptune": ("트리톤", "해왕성"),
                "jupiter": ("이오", "목성")}
    others = {"이오", "타이탄", "미란다", "트리톤"}
    for key in ("neptune", "uranus", "saturn", "jupiter", "neptune"):
        page.combo_body.setCurrentIndex(page.combo_body.findData(key))
        k = "neptune" if key == "neptune" else key
        moon, name = expected[k]
        text = page.lbl_info.text()
        assert moon in text and not ({m for m in others if m != moon} & {m for m in others if m in text})
        assert w._lbl_status.text().startswith(name) and name in page.lbl_title.text()
    # a second mark click while observing switches the body the same way
    assert ctl.open("saturn") and page.key == "saturn" and "타이탄" in page.lbl_info.text()
    assert "트리톤" not in page.lbl_info.text() and w._lbl_status.text().startswith("토성")


def test_r2_missing_info_is_cleared_not_kept(win2035):
    _app()
    from game.giants_view.spec import load_spec
    from game.giants_view.view import GiantObservePage

    page = GiantObservePage(load_spec(), "jupiter", "low", lambda k: "위성 A" if k == "jupiter" else "")
    try:
        assert "위성 A" in page.lbl_info.text()
        page.show_body("neptune")
        assert "위성 A" not in page.lbl_info.text() and page.info_extra == ""
    finally:
        page.release()
        page.deleteLater()


NOTICE_SCRIPT = r"""
import json, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1.25"
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication, QLabel
app = QApplication([])
from game.ui.main_window import MainWindow
from game.giants_view import install
from game.renderer.picking import VIEW_LAYER_SOLAR
w = MainWindow(os.path.join(sys.argv[1], "data", "scenario_2035.json"), player_country_id=0, start_worker=False)
w.resize(int(sys.argv[2]), int(sys.argv[3])); w.show(); app.processEvents()
ctl = install(w, force_mode="gpu")
w.switch_layer(VIEW_LAYER_SOLAR); app.processEvents()
assert ctl.open("neptune")
ctl.page.surface._fail("초기화", RuntimeError("GLSL compile error: 'noise3' : overloaded functions must have the same return type " * 2))
for _ in range(5): app.processEvents()
n, vp = ctl.notice, w.viewport
lab, sc = n.label, n.scroll
fm = lab.fontMetrics()
first_two = lab.text().split("\n")[:2]
print(json.dumps({
  "dpr": w.devicePixelRatioF(), "visible": n.isVisible(), "notice": n.geometry().getRect(), "vp": vp.rect().getRect(),
  "label_w": lab.width(), "scroll_view_w": sc.viewport().width(), "scroll_view_h": sc.viewport().height(),
  "label_h": lab.height(), "line_h": fm.lineSpacing(), "vbar_max": sc.verticalScrollBar().maximum(),
  "vbar_value": sc.verticalScrollBar().value(), "wrap": lab.wordWrap(), "first_two": first_two,
  "first_two_h": lab.heightForWidth(lab.width()) if False else fm.boundingRect(0, 0, lab.width(), 10000, 0x1000, "\n".join(first_two)).height(),
  "status_shown": QLabel.text(w._lbl_status), "status_full": w._lbl_status.text(), "status_elided": w._lbl_status.is_elided(),
  "close": n.btn_close.isVisible(), "on_solar": w._view_stack.currentWidget() is vp}))
n.btn_close.click(); app.processEvents()
print(json.dumps({"closed": not n.isVisible()}))
w.close()
"""


@pytest.mark.parametrize("size", [(1460, 900), (1100, 700), (900, 620)])
def test_r2_failure_notice_wraps_and_keeps_the_low_spec_way_visible_at_125_percent(size):
    _app()
    r = subprocess.run([sys.executable, "-c", NOTICE_SCRIPT, str(ROOT), str(size[0]), str(size[1])],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    lines = r.stdout.strip().splitlines()
    out, closed = json.loads(lines[-2]), json.loads(lines[-1])
    assert out["dpr"] == pytest.approx(1.25) and out["visible"] and out["on_solar"] and out["wrap"]
    x, y, nw, nh = out["notice"]
    _, _, vw, vh = out["vp"]
    assert x >= 0 and y >= 0 and x + nw <= vw and y + nh <= vh  # the whole box is inside the map area
    assert out["label_w"] <= out["scroll_view_w"]  # wrapped, never cut on the right
    assert "EARTHTOSPACE_GIANTS_VIEW=low" in out["first_two"][1]
    assert out["vbar_value"] == 0 and out["first_two_h"] <= out["scroll_view_h"]  # the way back is in view
    assert out["label_h"] <= out["scroll_view_h"] or out["vbar_max"] > 0  # the rest fits or scrolls
    # the one-line status bar may be cut, but what it shows still starts with the failure and the way back
    assert out["status_full"].startswith("거대행성 관측 실패 · 저사양: EARTHTOSPACE_GIANTS_VIEW=low")
    assert out["close"] and closed["closed"]


# ----------------------------------------------------------------------------- R3 (GL objects released once)
class _HalfCtx:
    """A context whose third object (the vertex array) cannot be made: GiantRenderer must undo the first two."""

    def __init__(self, ctx):
        self.ctx, self.made = ctx, []

    def program(self, **kw):
        self.made.append(self.ctx.program(**kw))
        return self.made[-1]

    def buffer(self, data):
        self.made.append(self.ctx.buffer(data))
        return self.made[-1]

    def vertex_array(self, *_a, **_k):
        raise RuntimeError("injected: no vertex array")


def test_r3_half_made_renderer_releases_what_it_made(gl):
    import moderngl

    from game.giants_view.shading import GiantRenderer

    half = _HalfCtx(gl)
    with pytest.raises(RuntimeError, match="no vertex array"):
        GiantRenderer(half)
    assert len(half.made) == 2  # program and buffer were made ...
    assert all(isinstance(o.mglo, moderngl.InvalidObject) for o in half.made)  # ... and released


def test_r3_renderer_release_acts_once(gl):
    import moderngl

    from game.giants_view.shading import GiantRenderer

    r = GiantRenderer(gl)
    objs = (r.prog, r.vbo, r.vao)
    r.release()
    r.release()
    assert r.released and all(isinstance(o.mglo, moderngl.InvalidObject) for o in objs)


GL_WIDGET_SCRIPT = r"""
import json, os, sys
os.environ["QT_QPA_PLATFORM"] = "xcb"
sys.path.insert(0, sys.argv[1])
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget
app = QApplication([])
from game.giants_view.spec import load_spec
from game.giants_view.view import GiantGL

def pump(n=20):
    for _ in range(n):
        app.processEvents()

def flush():  # run deleteLater now (processEvents alone leaves deferred deletes to the event loop)
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    pump(5)

top = QWidget(); lay = QHBoxLayout(top); top.resize(900, 400)
probe = QOpenGLWidget(); lay.addWidget(probe)  # same window: its context shares objects with the giant's
top.show(); pump()
if probe.context() is None or not probe.context().isValid():
    print(json.dumps({"skip": "no GL context on this display"})); sys.exit(0)

def alive(ids):
    probe.makeCurrent()
    f = QOpenGLContext.currentContext().extraFunctions()
    r = {"program": bool(f.glIsProgram(ids["program"])), "buffer": bool(f.glIsBuffer(ids["buffer"]))}
    probe.doneCurrent()
    return r

def make():
    g = GiantGL(load_spec(), "jupiter"); lay.addWidget(g); g.show()
    for _ in range(50):
        pump(4)
        if g.frames_drawn >= 1:
            break
    ids = g.gl_object_ids()
    seen = {"calls": 0}
    orig = g.renderer.release
    def look():
        orig()
        seen["calls"] += 1
        cur = QOpenGLContext.currentContext()
        f = cur.extraFunctions()
        seen["owner_current"] = QOpenGLContext.areSharing(cur, probe.context()) and cur is not probe.context()
        seen["alive_in_owner"] = {"program": bool(f.glIsProgram(ids["program"])), "buffer": bool(f.glIsBuffer(ids["buffer"])),
                                  "vertex_array": bool(f.glIsVertexArray(ids["vertex_array"]))}
    g.renderer.release = look
    return g, ids, seen

out = {}
# a: Qt deletes the widget without any release call: the context-destroy hook releases, once
g, ids, seen = make()
out["a_open"] = {"frames": g.frames_drawn, "alive": alive(ids)}
g.deleteLater(); flush()
out["a_deleted"] = {"alive": alive(ids), "seen": seen}
# b: a draw failure after the first frame: released inside paintGL, once; later page release and deletion add nothing
g, ids, seen = make()
def broken(*_a, **_k):
    raise RuntimeError("injected draw failure")
g.renderer.draw = broken
g.update(); pump(30)
out["b_failed"] = {"error": g.error, "releases": g.gpu_releases, "alive": alive(ids), "seen": dict(seen)}
g.release_gpu(); g.release_gpu()
out["b_again"] = {"releases": g.gpu_releases}
g.deleteLater(); flush()
out["b_deleted"] = {"alive": alive(ids), "seen": seen}
# c: normal release twice, then deletion
g, ids, seen = make()
g.release_gpu(); g.release_gpu()
out["c_released"] = {"releases": g.gpu_releases, "alive": alive(ids), "note": g.release_note, "renderer": g.renderer is None}
g.deleteLater(); flush()
out["c_deleted"] = {"alive": alive(ids), "seen": seen}
print(json.dumps(out))
"""


def test_r3_gl_widget_releases_its_objects_once_in_its_own_context():
    """Real GL (needs an X display: DISPLAY, or xvfb-run). Program and buffer are asked about from a widget
    in the same window (shared objects); the vertex array, never shared, inside the owning context."""
    import shutil

    cmd = [sys.executable, "-c", GL_WIDGET_SCRIPT, str(ROOT)]
    if not os.environ.get("DISPLAY"):
        if shutil.which("xvfb-run") is None:
            pytest.skip("no X display and no xvfb-run: real GL release NOT checked here")
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24"] + cmd
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    if "skip" in out:
        pytest.skip(out["skip"] + ": real GL release NOT checked here")
    gone = {"program": False, "buffer": False}
    in_owner = {"program": False, "buffer": False, "vertex_array": False}
    assert out["a_open"]["frames"] >= 1 and out["a_open"]["alive"] == {"program": True, "buffer": True}
    a = out["a_deleted"]
    assert a["alive"] == gone and a["seen"]["calls"] == 1 and a["seen"]["owner_current"]
    assert a["seen"]["alive_in_owner"] == in_owner
    b = out["b_failed"]
    assert b["error"].startswith("그리기 실패") and b["releases"] == 1 and b["alive"] == gone
    assert b["seen"]["calls"] == 1 and b["seen"]["owner_current"] and b["seen"]["alive_in_owner"] == in_owner
    assert out["b_again"]["releases"] == 1 and out["b_deleted"]["seen"]["calls"] == 1
    assert out["b_deleted"]["alive"] == gone
    c = out["c_released"]
    assert c["releases"] == 1 and c["alive"] == gone and c["renderer"] and c["note"] == ""
    assert out["c_deleted"]["seen"]["calls"] == 1 and out["c_deleted"]["alive"] == gone
