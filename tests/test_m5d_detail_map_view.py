"""M5-D detail map R1: default-OFF detail page, explicit enter/exit, globe counter-examples.

The globe must never create, load or draw a detail object, whatever its zoom. These tests use the real
1836 MainWindow (offscreen), a synthetic scene + kit (always available) and, when present, the local scenes
built by tools/m5d_detail_map.py. The GL-window path (xvfb / Windows) is driven by tools/m5d_detail_capture.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
LOCAL_SCENES = ROOT / "local_data" / "m5d_detail_scenes"
LOCAL_KIT = ROOT / "local_data" / "m5d_detail_kit"
JEOLLA_UID = 1019078490


def _app():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ----------------------------------------------------------------------------- synthetic data
def _box(hx, hz, h, col):
    p = np.array([[x, y, z] for x in (-hx, hx) for y in (0, h) for z in (-hz, hz)], np.float32)
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    idx = np.array([[a, b, c, a, c, d] for a, b, c, d in faces], np.uint32).reshape(-1)
    nrm = p / np.linalg.norm(p, axis=1, keepdims=True)
    return {"pos": p, "nrm": nrm.astype(np.float32), "col": np.tile(np.array(col, np.float32), (8, 1)), "idx": idx}


def _write_kit(d: Path, models: dict[str, tuple[str, dict]]) -> None:
    (d / "models").mkdir(parents=True)
    man = {"schema": "test", "models": {}}
    for mid, (kind, m) in models.items():
        arrs = {f"{lod}_{k}": m[k] for lod in ("near", "far") for k in ("pos", "nrm", "col", "idx")}
        np.savez(d / "models" / f"{mid}.npz", **arrs)
        h = hashlib.sha256()
        for lod in ("near", "far"):
            for k in ("pos", "nrm", "col", "idx"):
                h.update(np.ascontiguousarray(arrs[f"{lod}_{k}"]).tobytes())
        man["models"][mid] = {"kind": kind, "footprint_r_m": 5.0, "height_m": 4.0, "arrays_sha256": h.hexdigest()}
    (d / "kit_manifest.json").write_text(json.dumps(man), encoding="utf-8")


def _write_scene(d: Path, sid="test_scene", state="hist1836.JOS_JEOLLA", n=26, step=4.0) -> None:
    d.mkdir(parents=True, exist_ok=True)
    W = (n - 1) * step
    heights = np.zeros((n, n), np.float32)
    water = np.zeros((n, n), bool)
    water[:, :3] = True
    np.savez(d / f"{sid}_terrain.npz", heights=heights, water=water, stream=np.zeros((n, n), bool), step_m=np.float32(step))
    scene = {"schema": "ets.m5d.detail_scene/1", "id": sid, "state": state, "region_uid": JEOLLA_UID, "name": "시험 장면 · 아주 긴 이름으로 지도 폭을 밀어내는지 확인하는 장면 " * 3,
             "window_m": W, "anchor": [W / 2, W / 2], "terrain": {"file": f"{sid}_terrain.npz", "step_m": step},
             "roads": [{"id": "main", "class": "main", "width_m": 3.6, "points": [[20, 60, 0], [90, 60, 0]]}],
             "houses": [{"id": "h000", "model": "house_x", "x": W / 2, "y": W / 2, "z": 0.0, "scale": 1.0, "yaw_deg": 0.0}],
             "fields": [{"id": "f000", "type": "paddy", "polygon": [[60, 70], [90, 70], [90, 95], [60, 95]]}],
             "facilities": [], "nature": [{"e": "shrub", "x": 30.0, "y": 30.0, "z": 0.0, "s": 1.0, "yaw": 0.0}],
             "nature_models": {"shrub": "shrub_x"}, "validation": {"house_overlap": 0}}
    # the game opens an old-format scene only under a reviewed pilot's exact id, so the summary names that one
    for name in dict.fromkeys((sid, "jeolla_beopseongpo")):
        (d / f"{name}.json").write_text(json.dumps(dict(scene, id=name), ensure_ascii=False), encoding="utf-8")
    np.savez(d / "jeolla_beopseongpo_terrain.npz", **np.load(d / f"{sid}_terrain.npz"))
    (d / "summary.json").write_text(json.dumps({"states": {"jeolla_beopseongpo": {"state": state}}}), encoding="utf-8")


@pytest.fixture()
def synthetic(tmp_path, monkeypatch):
    scenes, kit = tmp_path / "scenes", tmp_path / "kit"
    _write_scene(scenes)
    _write_kit(kit, {"house_x": ("house", _box(4, 3, 4, (0.8, 0.2, 0.1))), "shrub_x": ("nature", _box(1, 1, 1, (0.1, 0.5, 0.1)))})
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_SCENES", str(scenes))
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_KIT", str(kit))
    return scenes, kit


def _gl():
    moderngl = pytest.importorskip("moderngl")
    for kw in ({"backend": "egl"}, {}):
        try:
            return moderngl.create_standalone_context(require=330, **kw)
        except Exception:
            continue
    pytest.skip("no standalone GL 3.3 context on this machine")


# ----------------------------------------------------------------------------- switch / config
def test_switch_is_off_by_default_and_named_once(monkeypatch):
    from game.renderer import detail_map
    from game.ui.main_window import MainWindow

    monkeypatch.delenv(detail_map.ENV, raising=False)
    assert not detail_map.enabled() and not MainWindow.detail_map_enabled()
    for v in ("0", "true", "yes", ""):
        monkeypatch.setenv(detail_map.ENV, v)
        assert not detail_map.enabled() and not MainWindow.detail_map_enabled()
    monkeypatch.setenv(detail_map.ENV, "1")
    assert detail_map.enabled() and MainWindow.detail_map_enabled()


def test_near_radius_matches_the_placement_config():
    from game.renderer.detail_map.scene import NEAR_RADIUS_M

    cfg = json.loads((ROOT / "tools" / "m5d_detail" / "states_1836.json").read_text(encoding="utf-8"))
    assert NEAR_RADIUS_M == float(cfg["near_radius_m"])


def test_globe_code_never_references_the_detail_map():
    for p in sorted((ROOT / "game" / "renderer" / "globe").glob("*.py")):
        assert "detail_map" not in p.read_text(encoding="utf-8"), p.name


# ----------------------------------------------------------------------------- switch OFF: nothing imported
OFF_SCRIPT = r"""
import json, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.pop("EARTHTOSPACE_DETAIL_MAP", None)
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication
app = QApplication([])
from game.ui.main_window import MainWindow
S = os.path.join(sys.argv[1], "data", "scenario_1836.json")
codes = [c["code"] for c in json.load(open(S, encoding="utf-8"))["countries"]]
w = MainWindow(S, player_country_id=codes.index("GBR"), start_worker=False)
w.resize(1460, 900); w.show(); app.processEvents()
g = w.globe
g.look_at(35.36, 126.44, 0.6)
for _ in range(40):
    g.camera.zoom_at(1.0, 0.0, 0.0, 1.3)
g.repaint(); app.processEvents()
g.select_readonly(1019078490); w._on_readonly_state_selected(1019078490); app.processEvents()
ok = w.enter_detail_map("hist1836.JOS_JEOLLA")
print(json.dumps({"mods": sorted(m for m in sys.modules if m.startswith("game.renderer.detail_map")),
                  "button": not w._btn_detail_map.isHidden(), "entered": ok, "view": w._detail_view is not None,
                  "distance": g.camera.distance}))
w.close()
"""


def test_switch_off_globe_max_zoom_imports_and_draws_nothing():
    _app()
    r = subprocess.run([sys.executable, "-c", OFF_SCRIPT, str(ROOT)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["mods"] == [] and out["button"] is False and out["entered"] is False and out["view"] is False
    from game.renderer.globe.camera import DIST_MIN

    assert out["distance"] == pytest.approx(DIST_MIN)


# ----------------------------------------------------------------------------- switch ON: round trip
@pytest.fixture()
def win1836(monkeypatch):
    _app()
    from game.ui.main_window import MainWindow

    codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
    w = MainWindow(str(S1836), player_country_id=codes.index("GBR"), start_worker=False)
    w.resize(1460, 900)
    w.show()
    yield w
    w.close()


def _select_jeolla(w):
    assert w.globe.select_readonly(JEOLLA_UID)
    w._on_readonly_state_selected(JEOLLA_UID)


def _zoom_globe(w, lat=35.36, lon=126.44):
    from PySide6.QtWidgets import QApplication

    g = w.globe
    g.look_at(lat, lon, 0.6)
    for _ in range(40):
        g.camera.zoom_at(1.0, 0.0, 0.0, 1.3)
    g.repaint()
    QApplication.processEvents()


def test_button_only_for_a_state_with_a_scene(synthetic, win1836, monkeypatch):
    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    w._refresh_detail_button()
    assert w._btn_detail_map.isHidden()  # nothing selected yet
    _select_jeolla(w)
    assert not w._btn_detail_map.isHidden()
    gangwon = 1454598767  # a Joseon state without a scene in the synthetic set
    assert w.globe.select_readonly(gangwon)
    w._on_readonly_state_selected(gangwon)
    assert w._btn_detail_map.isHidden()
    assert w.enter_detail_map() is False and w._detail_view is None
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "0")
    _select_jeolla(w)
    assert w._btn_detail_map.isHidden()


def test_round_trip_keeps_globe_selection_camera_and_sim_and_globe_draws_no_detail(synthetic, win1836, monkeypatch):
    from game.ui.main_window import VIEW_LAYER_GLOBE

    w = win1836
    g = w.globe
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)
    _zoom_globe(w)
    from game.renderer.detail_map import scene as sc

    sc.reset_counters()
    _zoom_globe(w)  # globe at max zoom with the switch ON: still nothing
    assert all(v == 0 for v in sc.COUNTERS.values())
    h0 = w.worker._core.state.compute_state_hash()
    cam0 = (g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance)
    size0 = (g.width(), g.height())
    assert w.enter_detail_map() is True
    v = w._detail_view
    assert w._view_stack.currentWidget() is v and v.gl is not None and v.scene.counts()["houses"] == 1
    assert w._btn_detail_map.isHidden() and w._btn_review_1836.isHidden()
    assert v.gl.camera is None or v.gl.camera is not g.camera
    assert sc.COUNTERS["scene_loads"] == 1 and sc.COUNTERS["model_files_loaded"] == 2
    v.btn_back.click()
    assert w._detail_view is None and w._view_stack.currentWidget() is g
    assert w._view_stack.indexOf(v) == -1
    assert g.selected_readonly_uid() == JEOLLA_UID
    from PySide6.QtWidgets import QApplication

    QApplication.processEvents()
    assert (g.width(), g.height()) == size0  # a long state name does not widen the map area
    assert (g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance) == cam0
    after_exit = dict(sc.COUNTERS)
    assert after_exit["renderers_released"] == after_exit["renderers_created"]
    for _ in range(3):
        _zoom_globe(w)
    assert sc.COUNTERS == after_exit  # back on the globe, zoomed in: nothing created, loaded or drawn
    assert w.worker._core.state.compute_state_hash() == h0
    # a layer button while on the detail page leaves it (and frees it) first
    assert w.enter_detail_map("hist1836.JOS_JEOLLA")
    w.switch_layer(VIEW_LAYER_GLOBE)
    assert w._detail_view is None and w._view_stack.currentWidget() is g


def test_missing_model_shows_the_reason_and_draws_nothing(synthetic, win1836, monkeypatch, tmp_path):
    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    kit = tmp_path / "kit_partial"
    _write_kit(kit, {"house_x": ("house", _box(4, 3, 4, (0.8, 0.2, 0.1)))})
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_KIT", str(kit))
    _select_jeolla(w)
    assert w.enter_detail_map() is False
    v = w._detail_view
    assert v is not None and v.gl is None and v.scene is None
    assert "shrub_x" in w.detail_map_error and "shrub_x" in v.lbl_message.text()
    v.btn_back.click()
    assert w._detail_view is None


def test_a_pilot_with_a_foreign_year_table_shows_the_reason_and_draws_nothing(synthetic, win1836, monkeypatch):
    """R3 P1: {"1836": <Djenne uid>}, {} and null added to a reviewed pilot (they opened it as Djenne, or crashed)."""
    from game.renderer.detail_map import scene as sc

    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    p = synthetic[0] / "jeolla_beopseongpo.json"
    good = p.read_text(encoding="utf-8")
    h0 = w.worker._core.state.compute_state_hash()
    _select_jeolla(w)
    sc.reset_counters()
    for bad in ({"1836": 961868411}, {}, None):
        p.write_text(json.dumps(dict(json.loads(good), region_uid_by_year=bad)), encoding="utf-8")
        assert w.enter_detail_map() is False
        v = w._detail_view
        assert v is not None and v.gl is None and v.scene is None
        assert "region_uid_by_year" in w.detail_map_error and "region_uid_by_year" in v.lbl_message.text()
        assert all(n == 0 for n in sc.COUNTERS.values())  # nothing read, nothing made on the GPU
        v.btn_back.click()
        assert w._detail_view is None and w._view_stack.currentWidget() is w.globe
        assert w.globe.selected_readonly_uid() == JEOLLA_UID and not w._btn_detail_map.isHidden()
    p.write_text(good, encoding="utf-8")
    assert w.enter_detail_map() is True and w._detail_view.scene.region_uid == JEOLLA_UID
    w.exit_detail_map()
    assert w.worker._core.state.compute_state_hash() == h0


def test_tampered_model_is_refused(synthetic):
    scenes, kit = synthetic
    from game.renderer.detail_map.scene import SceneUnavailable, load_scene

    f = kit / "models" / "house_x.npz"
    z = dict(np.load(f))
    z["near_pos"] = z["near_pos"] * 2.0
    np.savez(f, **z)
    with pytest.raises(SceneUnavailable, match="house_x"):
        load_scene(scenes, kit, "test_scene")


def test_failed_validation_scene_is_refused(synthetic):
    scenes, kit = synthetic
    from game.renderer.detail_map.scene import SceneUnavailable, load_scene

    p = scenes / "test_scene.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["validation"]["house_overlap"] = 1
    p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(SceneUnavailable, match="house_overlap"):
        load_scene(scenes, kit, "test_scene")


# ----------------------------------------------------------------------------- renderer (standalone GL)
def _render(ctx, r, cam, W=320, H=240):
    fbo = ctx.framebuffer(color_attachments=[ctx.texture((W, H), 4)], depth_attachment=ctx.depth_texture((W, H)))
    st = r.render(fbo, W, H, cam)
    img = np.frombuffer(fbo.read(components=4), np.uint8).reshape(H, W, 4)[::-1]
    fbo.release()
    return st, img


def test_renderer_draws_the_house_where_the_scene_puts_it_and_frees_everything(synthetic):
    scenes, kit = synthetic
    ctx = _gl()
    from game.renderer.detail_map.renderer import DetailRenderer
    from game.renderer.detail_map.scene import COUNTERS, load_scene, reset_counters

    reset_counters()
    s = load_scene(scenes, kit, "test_scene")
    r = DetailRenderer(ctx, s)
    cam = r.default_camera()
    cam.distance, cam.pitch_deg = 40.0, 60.0
    st, img = _render(ctx, r, cam)
    assert st["draw_calls"] == 3 and st["instances"] == 2  # terrain + the house + the shrub (one LOD each)
    c = img[120, 160, :3].astype(int)  # screen centre = the house (red box)
    assert c[0] > 120 and c[0] > c[1] + 40 and c[0] > c[2] + 40
    assert st["near_instances"] >= 1
    cam.distance = 900.0
    st2, _ = _render(ctx, r, cam)
    assert st2["near_instances"] == 0 and st2["far_instances"] >= 1  # the house is always drawn, far LOD
    r.release()
    assert COUNTERS["renderers_released"] == COUNTERS["renderers_created"] == 1
    with pytest.raises(RuntimeError):
        r.render(None, 1, 1, cam)


def test_ground_overlay_paints_paddy_road_and_sea(synthetic):
    scenes, kit = synthetic
    from game.renderer.detail_map.scene import PADDY, ROAD, SEA, load_scene

    s = load_scene(scenes, kit, "test_scene")
    g = s.ground_rgba
    k = g.shape[0] / s.window_m
    assert tuple(g[int(82 * k), int(75 * k), :3]) == PADDY[:3]
    assert tuple(g[int(60 * k), int(50 * k), :3]) == ROAD["main"][:3]
    assert tuple(g[int(50 * k), int(2 * k), :3]) == SEA[:3]
    assert g[int(20 * k), int(50 * k), 3] == 0  # open ground: no overlay


@pytest.mark.skipif(not (LOCAL_SCENES / "summary.json").is_file() or not (LOCAL_KIT / "kit_manifest.json").is_file(),
                    reason="local scenes/kit not built (tools/m5d_detail_kit.py, tools/m5d_detail_map.py)")
def test_local_scenes_render_with_both_lods():
    ctx = _gl()
    from game.renderer.detail_map.renderer import DetailRenderer
    from game.renderer.detail_map.scene import load_scene

    summary = json.loads((LOCAL_SCENES / "summary.json").read_text(encoding="utf-8"))
    assert len(summary["states"]) >= 3
    for sid, row in sorted(summary["states"].items()):
        s = load_scene(LOCAL_SCENES, LOCAL_KIT, sid)
        assert s.counts()["houses"] == row["counts"]["houses"]
        assert s.counts()["nature"] == row["counts"]["nature"]
        r = DetailRenderer(ctx, s)
        cam = r.default_camera()
        h = s.raw["houses"][0]
        cam.tx, cam.tz, cam.ty = h["x"], h["y"], h["z"]
        cam.distance = 90.0
        st, _ = _render(ctx, r, cam)
        assert st["near_instances"] >= 1 and st["far_instances"] >= 1 and st["triangles"] > 0
        r.release()


# ----------------------------------------------------------------------------- R2: stale button, real clicks
def _click_latlon(w, lat, lon):
    """A real mouse click on the globe page at (lat, lon) of the 2D software map (offscreen Qt has no GL)."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    g = w.globe
    assert not g.using_gpu  # this test drives the ordinary (software) Qt path; the GL path: tools/m5d_detail_capture.py
    r = g._fallback_rect(g.width(), g.height())
    x = r.x() + (lon + 180.0) / 360.0 * r.width()
    y = r.y() + (90.0 - lat) / 180.0 * r.height()
    QTest.mouseClick(g, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(round(x)), int(round(y))))
    QApplication.processEvents()


def test_button_follows_real_clicks_water_other_states_and_game_regions(synthetic, win1836, monkeypatch):
    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    from game.renderer.detail_map import scene as sc

    sc.reset_counters()
    opened = []
    orig = w._open_map_detail
    monkeypatch.setattr(w, "_open_map_detail", lambda d: (opened.append(d), orig(d)))
    btn = w._btn_detail_map
    jeolla = (35.0, 127.0)  # inside Jeolla on the 2D map
    cases = [("water 35N 125E", (35.0, 125.0), True), ("Tokyo", (35.68, 139.69), True), ("London", (51.5, -0.12), False),
             ("Gangwon (no scene in this set)", (37.6, 128.5), False)]
    for name, (lat, lon), via_map_detail in cases:
        _click_latlon(w, *jeolla)
        assert w._selected_readonly_code() == "hist1836.JOS_JEOLLA" and not btn.isHidden(), name
        n0 = len(opened)
        _click_latlon(w, lat, lon)
        assert btn.isHidden(), f"stale detail button after clicking {name}"
        assert (len(opened) > n0) == via_map_detail, name
        assert w.enter_detail_map() is False and w._detail_view is None  # a stale press could not open it either
    _click_latlon(w, 35.0, 125.0)
    md = w.region_inspector.map_detail
    assert md is not None and md.kind == "water"
    # the inspector and globe selections drew no detail object at any point
    assert all(v == 0 for v in sc.COUNTERS.values())


COLD_SCRIPT = r"""
import json, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["EARTHTOSPACE_DETAIL_MAP"] = "1"
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication
app = QApplication([])
from game.ui.main_window import MainWindow
from game.renderer.globe.camera import DIST_MAX, DIST_MIN
S = os.path.join(sys.argv[1], "data", "scenario_1836.json")
codes = [c["code"] for c in json.load(open(S, encoding="utf-8"))["countries"]]
w = MainWindow(S, player_country_id=codes.index("GBR"), start_worker=False)
w.resize(1460, 900); w.show(); app.processEvents()
g = w.globe
g.select_readonly(1019078490); w._on_readonly_state_selected(1019078490); app.processEvents()
dists = []
d = DIST_MAX
g.look_at(35.36, 126.44, d)
while True:
    g.repaint(); app.processEvents(); dists.append(round(g.camera.distance, 4))
    if g.camera.distance <= DIST_MIN + 1e-9:
        break
    g.camera.zoom_at(1.0, 0.0, 0.0, 1.3)
print(json.dumps({"mods": sorted(m for m in sys.modules if m.startswith("game.renderer.detail_map")),
                  "button": not w._btn_detail_map.isHidden(), "dists": dists}))
w.close()
"""


def test_cold_globe_every_zoom_step_loads_no_detail_module():
    _app()
    r = subprocess.run([sys.executable, "-c", COLD_SCRIPT, str(ROOT)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    from game.renderer.globe.camera import DIST_MAX, DIST_MIN

    assert out["dists"][0] == pytest.approx(DIST_MAX, abs=1e-3) and out["dists"][-1] == pytest.approx(DIST_MIN, abs=1e-3)
    assert len(out["dists"]) > 10
    # switch ON and a state selected: only the switch/path module, never the scene, renderer or view modules
    assert out["mods"] == ["game.renderer.detail_map"]


# ----------------------------------------------------------------------------- R2: frustum culling, drawn surface
def test_frustum_culling_skips_only_what_cannot_be_seen(synthetic):
    scenes, kit = synthetic
    ctx = _gl()
    from game.renderer.detail_map.renderer import DetailRenderer
    from game.renderer.detail_map.scene import load_scene

    s = load_scene(scenes, kit, "test_scene")
    views = [(40.0, 60.0, 0.0), (60.0, 30.0, 135.0), (25.0, 20.0, 260.0)]  # the shrub is out of view in some
    skipped = 0
    for dist, pitch, yaw in views:
        imgs, stats = [], []
        for on in (False, True):
            r = DetailRenderer(ctx, s, frustum_cull=on)
            cam = r.default_camera()
            cam.distance, cam.pitch_deg, cam.yaw_deg = dist, pitch, yaw
            st, img = _render(ctx, r, cam)
            imgs.append(img)
            stats.append(st)
            r.release()
        assert np.array_equal(imgs[0], imgs[1]), (dist, pitch, yaw)
        assert stats[1]["instances"] <= stats[0]["instances"]
        skipped += stats[0]["instances"] - stats[1]["instances"]
    assert skipped >= 1  # at least one view really skipped an instance


@pytest.mark.skipif(not (LOCAL_SCENES / "summary.json").is_file(), reason="local scenes not built")
def test_local_scene_instances_sit_on_the_drawn_surface_and_off_drawn_streams():
    from game.renderer.detail_map.scene import STREAM_VISIBLE, mask_value, mesh_height

    kitm = json.loads((LOCAL_KIT / "kit_manifest.json").read_text(encoding="utf-8"))["models"]
    summary = json.loads((LOCAL_SCENES / "summary.json").read_text(encoding="utf-8"))
    for sid in sorted(summary["states"]):
        sc = json.loads((LOCAL_SCENES / f"{sid}.json").read_text(encoding="utf-8"))
        t = np.load(LOCAL_SCENES / sc["terrain"]["file"])
        H, S, step = t["heights"], t["stream"], float(t["step_m"])
        n = sc["nature"]
        x, y, z = (np.array([o[k] for o in n]) for k in ("x", "y", "z"))
        assert np.abs(z - mesh_height(H, step, x, y)).max() <= 2e-3, sid  # no floating / sunk origins
        ok = set(sc["stream_ok_entries"])
        assert ok == {"wet_reed_a", "wet_cattail_a", "wet_sedge_a"}
        ang = np.linspace(0, 2 * np.pi, 9)[:-1]
        for o in n:
            if o["e"] in ok:
                continue
            r = kitm[sc["nature_models"][o["e"]]]["footprint_r_m"] * o["s"] * 0.6
            v = mask_value(S, step, np.r_[o["x"], o["x"] + r * np.cos(ang)], np.r_[o["y"], o["y"] + r * np.sin(ang)])
            assert (v <= STREAM_VISIBLE).all(), (sid, o)
        for h in sc["houses"]:
            fp = np.array(h["footprint"])
            ts = np.linspace(0, 1, 30)
            pts = np.vstack([fp[i] + (fp[(i + 1) % 4] - fp[i]) * ts[:, None] for i in range(4)])
            assert h["z"] <= mesh_height(H, step, pts[:, 0], pts[:, 1]).min() + 1e-4, (sid, h["id"])
        assert sc["hydrology"]["historical_1836"] is False
        for c in sc["crossings"]:
            assert c["kind"] == "ford" and c["status"] == "ground_only" and c["class"] != "door"


@pytest.mark.skipif(not (LOCAL_SCENES / "summary.json").is_file() or not (LOCAL_KIT / "kit_manifest.json").is_file(),
                    reason="local scenes / kit not built")
def test_local_scenes_meet_the_drawn_water_and_keep_dry_plants_off_it():
    """M5-D R3 (Codex): Beopseongpo's landing ended 3.4-5.5 m short of the drawn sea and 20 nature centres stood
    on the drawn water (mask > 0.5). Checked here against the mask the ground overlay paints (water & ~stream)."""
    from game.renderer.detail_map.scene import ROAD, SEA, STREAM_VISIBLE, ground_overlay, mask_value

    kitm = json.loads((LOCAL_KIT / "kit_manifest.json").read_text(encoding="utf-8"))["models"]
    summary = json.loads((LOCAL_SCENES / "summary.json").read_text(encoding="utf-8"))
    ang = np.linspace(0, 2 * np.pi, 9)[:-1]
    for sid in sorted(summary["states"]):
        sc = json.loads((LOCAL_SCENES / f"{sid}.json").read_text(encoding="utf-8"))
        t = np.load(LOCAL_SCENES / sc["terrain"]["file"])
        sea, step = t["water"] & ~t["stream"], float(t["step_m"])
        shore_ok = set(sc["shore_ok_entries"])
        assert shore_ok == {"marsh_grass_tussock", "wet_reed_a", "driftwood_split"}
        n = sc["nature"]
        x, y = np.array([o["x"] for o in n]), np.array([o["y"] for o in n])
        assert (mask_value(sea, step, x, y) <= 0.5).all(), sid  # no centre past the drawn shoreline
        for o in n:
            if o["e"] in shore_ok:
                continue
            r = kitm[sc["nature_models"][o["e"]]]["footprint_r_m"] * o["s"] * 0.6
            v = mask_value(sea, step, np.r_[o["x"], o["x"] + r * np.cos(ang)], np.r_[o["y"], o["y"] + r * np.sin(ang)])
            assert (v <= STREAM_VISIBLE).all(), (sid, o)
        for r in sc["roads"]:
            if r["id"] != "landing":
                continue
            end = r["points"][-1]
            assert mask_value(sea, step, [end[0]], [end[1]])[0] >= 0.5, sid  # the landing meets the drawn water
            # and the texture the GPU gets is water-coloured there (the sea colour is painted over the road end)
            tex = ground_overlay(sc, t["water"], t["stream"], float(sc["window_m"]), size=1024)
            k = 1024 / float(sc["window_m"])
            px = tex[int(end[1] * k), int(end[0] * k)][:3].astype(float)
            d_sea = np.linalg.norm(px - np.array(SEA[:3]))
            d_road = np.linalg.norm(px - np.array(ROAD["landing"][:3]))
            assert d_sea < d_road, (sid, px.tolist())  # the water colour dominates the road end
            fac = next(f for f in sc["facilities"] if f.get("road") == "landing")
            assert fac["shore_point"] == end[:2]


def _press(w, btn):
    """A real mouse press on a top-bar / page button."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def test_layer_switch_hides_the_button_and_entry_needs_the_globe_page_and_layer(synthetic, win1836, monkeypatch):
    """M5-D R3 (Codex): Beopseongpo selected, then the 지구 layer: the button stayed, opened the detail map,
    and came back to the globe page with the 지구 tab still checked."""
    from game.ui.main_window import VIEW_LAYER_EARTH, VIEW_LAYER_GLOBE

    w = win1836
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    from game.renderer.detail_map import scene as sc

    sc.reset_counters()
    g, btn = w.globe, w._btn_detail_map
    h0 = w.worker._core.state.compute_state_hash()

    def page():
        return ("globe" if w._view_stack.currentWidget() is g else
                "viewport" if w._view_stack.currentWidget() is w.viewport else
                "detail" if w._detail_view is not None and w._view_stack.currentWidget() is w._detail_view else "?",
                w._layer_group.checkedId())

    _click_latlon(w, 35.0, 127.0)
    assert w._selected_readonly_code() == "hist1836.JOS_JEOLLA" and not btn.isHidden()
    assert page() == ("globe", VIEW_LAYER_GLOBE)
    # 1. the real 지구 tab: the button goes away at once
    _press(w, w._btn_layer_earth)
    assert page() == ("viewport", VIEW_LAYER_EARTH)
    assert btn.isHidden(), "stale detail button after switching to the 지구 layer"
    # 2. neither the stale button nor a direct call opens it from there (with or without a state code)
    btn.click()
    assert w._detail_view is None
    assert w.enter_detail_map() is False and w.enter_detail_map("hist1836.JOS_JEOLLA") is False
    assert w._detail_view is None and page() == ("viewport", VIEW_LAYER_EARTH)
    # the same when the page and the tab disagree (either one alone is not enough)
    w._view_stack.setCurrentWidget(g)
    assert w.enter_detail_map("hist1836.JOS_JEOLLA") is False and w._detail_view is None
    w.switch_layer(VIEW_LAYER_EARTH)
    assert sc.COUNTERS["scene_loads"] == 0 and sc.COUNTERS["renderers_created"] == 0
    # 3. back to the 지구본 3D tab: the selection is still there, so is the button
    _press(w, w._btn_layer_globe)
    assert page() == ("globe", VIEW_LAYER_GLOBE) and not btn.isHidden()
    _press(w, btn)
    assert page()[0] == "detail" and btn.isHidden()
    # 4. the 지구 tab from the detail page: the page is freed and we land on the 지구 layer, button hidden
    _press(w, w._btn_layer_earth)
    assert w._detail_view is None and page() == ("viewport", VIEW_LAYER_EARTH) and btn.isHidden()
    # 5. the detail page's own back button returns to the globe page with the globe tab active
    _press(w, w._btn_layer_globe)
    assert w.enter_detail_map("hist1836.JOS_JEOLLA") is True
    _press(w, w._detail_view.btn_back)
    assert w._detail_view is None and page() == ("globe", VIEW_LAYER_GLOBE) and not btn.isHidden()
    # 6. a locked space tab falls back to the globe: page, tab and button agree
    w.switch_layer(VIEW_LAYER_EARTH)
    from game.ui.main_window import VIEW_LAYER_ORBIT

    if not w.layer_unlocked(VIEW_LAYER_ORBIT):
        w.switch_layer(VIEW_LAYER_ORBIT)
        assert page() == ("globe", VIEW_LAYER_GLOBE) and not btn.isHidden()
    assert sc.COUNTERS["scene_loads"] == 2  # only the two real entries
    assert sc.COUNTERS["renderers_released"] == sc.COUNTERS["renderers_created"]
    assert g.selected_readonly_uid() == JEOLLA_UID
    assert w.worker._core.state.compute_state_hash() == h0


def test_gl_start_failure_is_shown_in_words_and_the_way_back_and_reentry_work(synthetic, win1836, monkeypatch):
    """M5-D R4 (Codex): with a good kit, a failing Qt GL start (initializeGL) only stored the error inside the
    widget: an empty single-colour area under the normal "표시 전용" title and status. The failure is injected
    here only (moderngl.create_context raising, as when the context cannot be created)."""
    import moderngl
    from PySide6.QtWidgets import QApplication

    from game.renderer.detail_map import scene as sc
    from game.renderer.detail_map.view import GL_FAILED_MESSAGE
    from game.ui.main_window import VIEW_LAYER_GLOBE

    w = win1836
    g = w.globe
    monkeypatch.setenv("EARTHTOSPACE_DETAIL_MAP", "1")
    _select_jeolla(w)
    _zoom_globe(w)
    sc.reset_counters()
    state0 = ((g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance), g.selected_readonly_uid(),
              w._layer_group.checkedId())
    h0 = w.worker._core.state.compute_state_hash()
    secret = r"C:\Users\someone\EarthtoSpace\local_data\m5d_detail_kit\house.glb"
    real_create = moderngl.create_context

    def boom(*a, **k):
        raise RuntimeError(f"GLXBadFBConfig while opening {secret}")

    def state():
        return ((g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance), g.selected_readonly_uid(),
                w._layer_group.checkedId())

    # 1. a normal entry, then Qt's first initializeGL fails
    assert w.enter_detail_map() is True
    v = w._detail_view
    assert "표시 전용" in v.lbl_title.text() and "표시 전용" in w._lbl_status.text()
    assert v.failure == "" and v.lbl_message.isHidden() and not v.gl.isHidden()
    monkeypatch.setattr(moderngl, "create_context", boom)
    v.gl.initializeGL()  # what Qt calls when the page is first shown
    assert v.gl.renderer is None and secret in v.gl.error  # kept for diagnosis only
    QApplication.processEvents()  # the page changes after Qt's call has returned
    assert v.failure == GL_FAILED_MESSAGE == w.detail_map_error == w._lbl_status.text()
    assert not v.lbl_message.isHidden() and v.lbl_message.text() == GL_FAILED_MESSAGE and v.gl.isHidden()
    assert "표시 전용" not in v.lbl_title.text() and "시작하지 못했습니다" in v.lbl_title.text()
    for text in (v.lbl_title.text(), v.lbl_message.text(), w._lbl_status.text(), w._lbl_status.toolTip()):
        assert secret not in text and "RuntimeError" not in text and "GLX" not in text and "local_data" not in text
        assert ":\\" not in text and "/" not in text  # no file path of any kind
    assert any("\uac00" <= ch <= "\ud7a3" for ch in GL_FAILED_MESSAGE)  # Korean words
    assert not v.btn_back.isHidden() and v.btn_back.isEnabled()
    # 2. the page's own way back: globe page and tab, camera, selection and layer as they were
    v.btn_back.click()
    assert w._detail_view is None and w._view_stack.currentWidget() is g
    assert state() == state0 and state0[2] == VIEW_LAYER_GLOBE and not w._btn_detail_map.isHidden()
    assert w._lbl_status.text() == "지구본으로 돌아왔습니다"
    v._on_gl_failed()  # a late report from the left page changes nothing
    w._on_detail_view_failed(v, GL_FAILED_MESSAGE)
    assert w._lbl_status.text() == "지구본으로 돌아왔습니다" and w.detail_map_error == GL_FAILED_MESSAGE
    # 3. the next entry, GL fine again: normal page, normal title and status, no trace of the failure
    monkeypatch.setattr(moderngl, "create_context", real_create)
    assert w.enter_detail_map() is True
    v2 = w._detail_view
    QApplication.processEvents()
    assert v2 is not v and v2.failure == "" and w.detail_map_error == ""
    assert "표시 전용" in v2.lbl_title.text() and "표시 전용" in w._lbl_status.text()
    assert v2.lbl_message.isHidden() and not v2.gl.isHidden()
    # 4. a failure still queued from the previous entry is delivered after a new entry: it stays out of it
    v2.btn_back.click()
    assert w.enter_detail_map() is True
    v3 = w._detail_view
    monkeypatch.setattr(moderngl, "create_context", boom)
    v3.gl.initializeGL()  # fails, its page report is queued
    monkeypatch.setattr(moderngl, "create_context", real_create)
    v3.btn_back.click()  # left before the report was delivered
    assert w.enter_detail_map() is True
    v4 = w._detail_view
    QApplication.processEvents()  # the stale report arrives now
    assert v4.failure == "" and "표시 전용" in w._lbl_status.text() and w.detail_map_error == ""
    assert v4.lbl_message.isHidden() and "표시 전용" in v4.lbl_title.text()
    v4.btn_back.click()
    assert state() == state0
    assert sc.COUNTERS["renderers_released"] == sc.COUNTERS["renderers_created"]
    assert w.worker._core.state.compute_state_hash() == h0
