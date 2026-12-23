"""Engine 1.0 foundation (R1): core math, navigation, LOD, lighting and adapter boundaries. No GL, no Qt."""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pytest

from game.engine1 import coords, lighting
from game.engine1.adapters import earthtospace as A
from game.engine1.assets import AssetStore, Provider
from game.engine1.camera import OrbitState
from game.engine1.frame import LodState, build_frame
from game.engine1.lod import LEGACY, AssetLevels, LodSelector, projected_radius_px
from game.engine1.nav import BODY, HANDOFF_RAD, SITE, SYSTEM, Navigator, SystemSpace, View
from game.engine1.render import cast_shadow, curvature_up, edge_feather
from game.engine1.session import ExploreSession

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "game" / "engine1"


@pytest.fixture(scope="module")
def ses() -> ExploreSession:
    return ExploreSession(week=0)


def _fresh(ses: ExploreSession) -> Navigator:
    return Navigator(ses.scene)


# ---------------------------------------------------------------- 1. real vs display coordinates, camera-relative
def test_camera_relative_precision_beats_naive_float32(ses):
    sc, t = ses.scene, ses.t_s
    for body, alt in (("moon", 2.0e3), ("saturn", 5.0e5), ("earth", 50.0)):
        c = sc.position(body, t)
        surf = c + np.array([0.0, sc.bodies[body].radius_m, 0.0])
        eye = surf + np.array([alt, alt, 0.0])
        rel, naive = coords.render_error_m(surf, eye)
        assert rel < 1e-3, (body, rel)  # camera-relative: sub-millimetre
        assert naive > 1.0, (body, naive)  # world-origin float32: metres to kilometres off
    p = sc.position("saturn", t)
    rel, naive = coords.render_error_m(p, p + np.array([1.0e4, 0.0, 0.0]))  # float32 step at 1.4e12 m is 131 km
    assert rel < 1e-6 and naive > 1e3


def test_display_mapping_keeps_direction_and_order(ses):
    m = coords.DisplayMapping()
    pts = [np.array([1.0, 0.2, -0.5]) * k * coords.AU for k in (0.4, 1.0, 5.2, 30.0)]
    rs = [float(np.linalg.norm(m.point(p))) for p in pts]
    assert rs == sorted(rs)
    for p in pts:
        d = m.point(p)
        assert np.allclose(d / np.linalg.norm(d), p / np.linalg.norm(p), atol=1e-12)
    # moons sit outside their parent's disc, toward their real direction
    ss = SystemSpace(ses.scene, m, ses.t_s)
    e, mo = ss.body_point("earth"), ss.body_point("moon")
    assert np.linalg.norm(mo - e) > ss.body_radius("earth")
    real = ses.scene.position("moon", ses.t_s) - ses.scene.position("earth", ses.t_s)
    assert np.dot((mo - e) / np.linalg.norm(mo - e), real / np.linalg.norm(real)) > 0.999


# ---------------------------------------------------------------- 2. LOD + hysteresis + legacy fallback
def test_lod_hysteresis_absorbs_jitter():
    sel = LodSelector((160.0, 700.0), hysteresis=0.15)
    sel.reset(100.0)
    assert sel.level == 0
    rng = np.random.default_rng(7)
    for v in 160.0 * (1.0 + rng.uniform(-0.06, 0.06, 400)):  # +-6% jitter around the threshold (band is 15%)
        sel.update(float(v))
    assert sel.changes <= 1
    sel.update(200.0)
    assert sel.level == 1
    sel.update(150.0)  # inside the band: stays
    assert sel.level == 1
    sel.update(130.0)
    assert sel.level == 0


def test_missing_assets_step_down_then_hand_back_to_legacy():
    assert AssetLevels((True, False, True)).resolve(1) == 0
    assert AssetLevels((False, False, True)).resolve(1) == LEGACY
    st = AssetStore()
    st.register("x", Provider(3, lambda: (_ for _ in ()).throw(OSError("gone")), lambda lv: None))
    assert st.levels("x").resolve(2) == LEGACY  # a failing probe never raises into the renderer


def test_missing_moon_asset_marks_frame_legacy(ses):
    nav = _fresh(ses)
    store = AssetStore()
    for k in ("earth_albedo",):
        store.register(k, ses.assets.providers[k])
    store.register("moon_height", Provider(3, lambda: (False, False, False), lambda lv: None))
    t = ses.t_s
    nav.open(View(BODY, "earth"), 0.0, t)
    nav.finish(t)
    nav.open(View(BODY, "moon"), 0.0, t)
    nav.finish(t)
    view, cam = nav.active(0.0, t)
    fr = build_frame(nav, view, cam, t, 640, 360, LodState(), store)
    assert fr.legacy == "moon"


def test_lod_jitter_in_frames_changes_at_most_once(ses):
    nav = _fresh(ses)
    t = ses.t_s
    nav.open(View(BODY, "earth"), 0.0, t)
    nav.finish(t)
    lod = LodState()
    R = ses.scene.bodies["earth"].radius_m
    # distance where the globe is ~700 px tall in radius (level 1 -> 2 threshold), +-4% jitter
    fov = nav.orbit(nav.current, t).fov_deg
    d0 = R / math.sin(math.atan(700.0 * math.tan(math.radians(fov) * 0.5) / 270.0))
    st = nav.orbit(nav.current, t)
    levels = []
    warm = None
    for k in range(120):
        d = d0 * (1.0 + 0.04 * math.sin(k * 1.7))
        nav.set_orbit(OrbitState(st.yaw_deg, st.pitch_deg, d, st.fov_deg), t)
        view, cam = nav.active(0.0, t)
        fr = build_frame(nav, view, cam, t, 960, 540, lod, ses.assets)
        levels.append(next(b.lod for b in fr.bodies if b.id == "earth"))
        if k == 0:
            warm = lod.body("earth").changes  # the first frame ramps up from level 0: not jitter
    assert lod.body("earth").changes - warm <= 1, levels
    assert projected_radius_px(R, d0, fov, 540) == pytest.approx(700.0, rel=1e-6)


# ---------------------------------------------------------------- 3. sunlight vs screen emission
def test_composite_keeps_emission_out_of_exposure():
    lit = np.array([[0.0, 0.0, 0.0], [0.4, 0.4, 0.4]])
    emis = np.array([[0.8, 0.6, 0.2], [0.0, 0.0, 0.0]])
    a = lighting.composite(lit, emis, 1.0, 1.0)
    b = lighting.composite(lit, emis, 4.0, 1.0)
    c = lighting.composite(lit, emis, 1.0, 0.5)
    assert np.allclose(a[0], b[0]) and not np.allclose(a[1], b[1])  # exposure moves lit only
    assert np.allclose(a[1], c[1]) and not np.allclose(a[0], c[0])  # gain moves emission only


def test_sunlight_follows_real_sun_distance(ses):
    sc, t = ses.scene, ses.t_s
    s_earth = lighting.irradiance(sc.position("sun", t), sc.position("earth", t))
    s_sat = lighting.irradiance(sc.position("sun", t), sc.position("saturn", t))
    assert 1300 < s_earth < 1420
    assert 10 < s_sat < 20  # ~1/90 of Earth's
    assert lighting.exposure_for(s_sat / 1361.0) > lighting.exposure_for(s_earth / 1361.0)


# ---------------------------------------------------------------- 4. navigation: path, hand-off, restore
def test_flow_system_earth_moon_shackleton_and_back(ses):
    nav = _fresh(ses)
    t = ses.t_s
    assert nav.current == View(SYSTEM, "sun")
    assert View(BODY, "moon") not in nav.targets()  # moons are reached from their planet
    for v in (View(BODY, "earth"), View(BODY, "moon"), View(SITE, "shackleton")):
        assert nav.open(v, 0.0, t)
        assert not nav.open(View(BODY, "mars"), 0.0, t)  # busy during a hop
        nav.finish(t)
        assert nav.current == v
    assert nav.targets() == []
    for v in (View(BODY, "moon"), View(BODY, "earth"), View(SYSTEM, "sun")):
        assert nav.back(0.0, t)
        nav.finish(t)
        assert nav.current == v
    assert not nav.back(0.0, t)
    assert nav.hops_done == 6


def test_breadcrumb_go_to_pops_one_hop_per_level(ses):
    nav = _fresh(ses)
    t = ses.t_s
    for v in (View(BODY, "earth"), View(BODY, "moon"), View(SITE, "shackleton")):
        nav.open(v, 0.0, t)
        nav.finish(t)
    assert nav.go_to(0, 0.0, t)
    nav.finish(t)
    assert nav.current == View(SYSTEM, "sun") and nav.hops_done == 6


def test_camera_state_is_restored_on_return(ses):
    nav = _fresh(ses)
    t = ses.t_s
    for v in (View(BODY, "earth"), View(BODY, "moon")):
        nav.open(v, 0.0, t)
        nav.finish(t)
    mine = OrbitState(12.0, -21.0, ses.scene.bodies["moon"].radius_m * 2.4, 40.0)
    nav.set_orbit(mine, t)
    nav.open(View(SITE, "shackleton"), 0.0, t)
    nav.finish(t)
    nav.set_orbit(OrbitState(80.0, 15.0, 9000.0, 45.0), t)
    site_state = nav.orbit(nav.current, t)
    nav.back(0.0, t)
    nav.finish(t)
    assert nav.orbit(nav.current, t) == mine
    nav.open(View(SITE, "shackleton"), 0.0, t)
    nav.finish(t)
    assert nav.orbit(nav.current, t) == site_state


def test_moon_is_not_a_child_of_the_globe_frame(ses):
    """The Moon's place and its view's camera never depend on Earth's spin or on the Earth view's camera."""
    spec = A.load_spec()
    a = A.build_scene(spec, [])
    spec2 = A.load_spec()
    spec2["bodies"]["earth"]["rotation_phase_deg"] = 123.0
    spec2["bodies"]["earth"]["rotation_period_s"] = 1234.5
    spec2["bodies"]["earth"]["obliquity_deg"] = 60.0
    b = A.build_scene(spec2, [])
    t = 987654.0
    assert not np.allclose(a.body_rotation("earth", t), b.body_rotation("earth", t))
    assert np.array_equal(a.position("moon", t), b.position("moon", t))
    cams = []
    for earth_orbit in (None, OrbitState(170.0, -60.0, 2.0e7, 40.0)):
        nav = Navigator(a)
        nav.open(View(BODY, "earth"), 0.0, t)
        nav.finish(t)
        if earth_orbit:
            nav.set_orbit(earth_orbit, t)
        nav.open(View(BODY, "moon"), 0.0, t)
        nav.finish(t)
        cams.append(nav.camera(nav.current, t).eye64)
    assert np.array_equal(cams[0], cams[1])


def _project_disc(cam, centre, radius, aspect=16 / 9):
    p = cam.project(centre, aspect)
    d = float(np.linalg.norm(np.asarray(centre) - cam.eye64))
    return np.array(p[:2]), math.asin(min(1.0, radius / d))


def test_system_body_handoff_shows_same_disc(ses):
    nav = _fresh(ses)
    t = ses.t_s
    for body in ("earth", "saturn", "mars"):
        cs, cb = nav.handoff_cameras(body, np.array([0.3, 0.4, 0.86]), 40.0, t)
        ss = SystemSpace(ses.scene, nav.mapping, t)
        p_s, a_s = _project_disc(cs, ss.body_point(body), ss.body_radius(body))
        p_b, a_b = _project_disc(cb, np.zeros(3), ses.scene.bodies[body].radius_m)
        assert np.allclose(p_s, p_b, atol=1e-9)
        assert a_s == pytest.approx(HANDOFF_RAD, rel=1e-9) and a_b == pytest.approx(HANDOFF_RAD, rel=1e-9)


def test_hop_camera_is_continuous(ses):
    nav = _fresh(ses)
    t = ses.t_s
    nav.open(View(BODY, "earth"), 0.0, t)
    nav.finish(t)
    nav.open(View(BODY, "moon"), 0.0, t)
    prev = None
    worst = 0.0
    for k in range(141):
        view, cam = nav.active(k * 0.01, t)
        e = nav.to_body_space(view, cam.eye64, "earth", t) if view.level != SYSTEM else None
        if prev is not None:
            worst = max(worst, float(np.linalg.norm(e - prev)))
        prev = e
    span = float(np.linalg.norm(ses.scene.position("moon", t) - ses.scene.position("earth", t)))
    assert worst < span * 0.08  # no teleport: every 10 ms step is a small share of the flight


# ---------------------------------------------------------------- 5. buildings/nature only in the site detail
def test_props_only_in_site_detail():
    snap = None
    s = ExploreSession(snapshot=snap, week=0)
    s.scene.sites["shackleton"].props  # noqa: B018 - exists (may be empty without a snapshot)
    t = s.t_s
    for v in (View(BODY, "earth"), View(BODY, "moon")):
        s.nav.open(v, 0.0, t)
        s.nav.finish(t)
        fr = s.frame(0.0, 640, 360)
        assert fr.site is None  # body level: no terrain patch, no props
    s.nav.open(View(SITE, "shackleton"), 0.0, t)
    s.nav.finish(t)
    fr = s.frame(0.0, 640, 360)
    assert fr.site is not None and fr.site.id == "shackleton"


def test_site_props_come_from_snapshot_buildings():
    class _Snap:
        region_codes = ("earth_x", "luna_shackleton")
        region_display_names = ("X", "섀클턴 기지")
        bldg_keys = ("building.a", "building.b", "building.c", "building.d", "building.e")
        bldg_region_id = np.array([0, 1, 1, 1, 1], np.int64)
        bldg_level = np.array([1, 1, 2, 0, 1], np.int64)  # one unbuilt (level 0) on the site region

    props = A.site_props(_Snap(), A.load_spec())
    assert len(props.get("shackleton", ())) == 3
    assert A.site_labels(_Snap(), A.load_spec())["shackleton"] == "섀클턴 기지"


# ---------------------------------------------------------------- 6. Shackleton terrain from the shipped LOLA grid
def test_shackleton_bowl_sits_at_the_site():
    sc = A.build_scene(A.load_spec(), [])
    s = sc.sites["shackleton"]
    h = A.moon_site_heights(s, 2).astype(np.float64)
    n = h.shape[0]
    xs = np.linspace(-s.half_size_m, s.half_size_m, n)
    e, nn = np.meshgrid(xs, xs[::-1])
    inner = np.hypot(e, nn) < 9000.0
    outer = (np.hypot(e, nn) > 14000.0) & (np.hypot(e, nn) < 20000.0)
    assert h[inner].min() < -1800.0  # the bowl floor
    assert np.median(h[outer]) - h[inner].min() > 2000.0  # rim-to-floor relief of a ~4 km deep crater


def test_cast_shadow_follows_sun_and_keeps_the_floor_dark():
    sc = A.build_scene(A.load_spec(), [])
    s = sc.sites["shackleton"]
    h = A.moon_site_heights(s, 1).astype(np.float64)
    n = h.shape[0]
    up = curvature_up(s.half_size_m, n, 1.7374e6) + h * edge_feather(n)
    masks = []
    for az in (0.0, 90.0, 180.0, 270.0):
        el = math.radians(1.8)
        sun = (math.sin(math.radians(az)) * math.cos(el), math.sin(el), math.cos(math.radians(az)) * math.cos(el))
        masks.append(cast_shadow(up, s.half_size_m, sun))
    for i in range(4):
        for j in range(i + 1, 4):
            assert np.abs(masks[i] - masks[j]).mean() > 0.05
    floor = (np.unravel_index(np.argmin(h), h.shape))
    assert all(m[floor] < 0.05 for m in masks)  # permanently shadowed floor at a 1.8 deg sun
    assert cast_shadow(up, s.half_size_m, (0.0, -0.5, 0.86)).max() == 0.0  # sun below: night


# ---------------------------------------------------------------- 7. the module never names EarthtoSpace content
NAMES = re.compile(r"earth|moon|luna|saturn|jupiter|shackleton|tongyeong|통영|섀클턴|지구|달\b|토성", re.I)


CORE_MODULES = ("coords", "camera", "lighting", "lod", "scene", "nav", "frame", "assets", "render", "shaders", "body_mesh")
# Integration layer (allowed to name the game): __init__ (switch), session (wires the adapter), controller,
# widget and glcontext (the app page), sky_load and pending (checking the kernel files behind the entry; S32 cold
# open R1), adapters/earthtospace.py (all names, orbits, assets and game reads),
# adapters/body_models.py (the registered body models: IDs, rights, units).


def test_core_modules_name_no_game_content():
    bad = []
    for m in CORE_MODULES:
        p = CORE / f"{m}.py"
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):  # code, comments and docstrings
            if NAMES.search(line):
                bad.append(f"{p.name}:{i}: {line.strip()}")
    assert bad == []
    unknown = {p.stem for p in CORE.glob("*.py")} - set(CORE_MODULES) - {"__init__", "session", "controller", "widget",
                                                                               "glcontext", "sky_load", "pending"}
    assert unknown == set()  # a new module is either core (scanned above) or named here as integration


def test_adapter_reads_only_existing_assets_with_hash_checks():
    assert A._earth_ids_ok() and A._moon_ok()
    src = (CORE / "adapters" / "earthtospace.py").read_text(encoding="utf-8")
    assert "urlopen" not in src and "requests" not in src
