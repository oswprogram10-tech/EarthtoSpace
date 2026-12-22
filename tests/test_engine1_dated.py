"""Dated renderer integration (ETS-M5D-DATED-RENDERER-R1) without kernels: a stand-in ephemeris (engine1_sky_stub)
with the real contract types feeds the real adapter, frame builder, page and GL renderer. Real kernels:
tests/test_engine1_dated_kernels.py. The real app: tools/engine1_dated_capture.py."""

from __future__ import annotations

import dataclasses
import json
import math
import socket
from pathlib import Path

import numpy as np
import pytest

import test_engine1_e3 as e3
from engine1_sky_stub import ET0, FIXTURE, IAU, StubProvider
from game.engine1.adapters import dated_sky as D
from game.engine1.adapters import earthtospace as A
from game.engine1.camera import OrbitState
from game.engine1.frame import spin_guides
from game.engine1.nav import BODY, SITE, SystemSpace, View
from game.engine1.scene import latlon_unit
from game.engine1.session import HOUR_RANGE, ExploreSession
from game.sky.contract import engine_body_to_world, engine_world_m
from game.sky.provider import BODIES, ENV_KERNEL_DIR
from game.sky.timescale import RANGE_END_ET, RANGE_START_ET, instant_from_game_week

ROOT = Path(__file__).resolve().parents[1]
W, H = 400, 240


def dated(week: int = 0, start_year: int = 2035, hour: float = 0.0, snapshot=None) -> ExploreSession:
    return ExploreSession(snapshot, week, hour, source=D.SkySource(StubProvider()), start_year=start_year)


def goto(ses, *path):
    ses.reset_path()
    ses.nav.orbits.clear()
    for level, focus in path:
        assert ses.nav.open(View(level, focus), 0.0, ses.t_s), focus
        ses.nav.finish(ses.t_s)


# ---------------------------------------------------------------- 1. time: the test reference, apart from the game
def test_scene_time_is_the_roadmap_reference_and_the_hud_gap_is_stated():
    from game.core.state_diff import _format_week_date

    for start, week in ((1836, 0), (1957, 77), (2035, 0), (2035, 51), (2035, 52), (2035, 3380)):
        ses = dated(week, start)
        assert ses.scene.sky(ses.t_s).snap.et_tdb_s == instant_from_game_week(start, week).et
        assert D.hud_date(start, week).label == _format_week_date(week, start)  # the game's own label, unchanged
    h = D.hud_date(2035, 3380)
    assert (h.label, h.sky_date, h.ahead_days) == ("2100년 W01", "2099-10-12", 81.0)
    line = dated(3380).date_line()
    assert "2099-10-12 00:00 TDB" in line and "2100년 W01" in line and "HUD가 실제 날짜보다 81일 앞섬" in line
    assert "시험 기준" in line
    # 52 weeks = 364 days: exactly one week per tick, also across the HUD's new year (no yearly re-anchoring)
    ets = [dated(w).scene.sky(dated(w).t_s).snap.et_tdb_s for w in (51, 52, 53)]
    assert np.diff(ets).tolist() == [604800.0, 604800.0]


def test_preview_moves_the_picture_only_and_stays_in_the_supported_dates():
    ses = dated(10)
    a = ses.scene.position("earth", ses.t_s)
    assert ses.set_hour(30.0) == 30.0 and ses.week == 10
    assert ses.scene.sky(ses.t_s).snap.et_tdb_s == instant_from_game_week(2035, 10, 30.0).et
    assert not np.allclose(a, ses.scene.position("earth", ses.t_s))
    assert "미리보기 +1.25일(표시만)" in ses.date_line()
    ses.set_hour(1e9)
    assert ses.hour == HOUR_RANGE
    first = dated(0, 1836)
    assert first.set_hour(-500.0) == 0.0 and first.dated  # nothing before 1836-01-01
    last = dated(13827, 1836)  # 2100-12-31
    last.set_hour(500.0)
    assert last.dated and 23.0 < last.hour < 24.0
    gone = dated(13828, 1836)  # 2101-01-07: outside
    assert not gone.dated and "밖" in gone.date_line() and "도식" in gone.date_line()


# ---------------------------------------------------------------- 2. no kernels: the labelled schematic, no network
def test_without_kernels_the_old_schematic_is_shown_and_named(monkeypatch, tmp_path):
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.delenv(ENV_KERNEL_DIR, raising=False)
    plain = A.build_scene()
    bad = tmp_path / "bad"
    bad.mkdir()
    for f in ("de440.bsp", "pck00011.tpc", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf"):
        (bad / f).write_bytes(b"not a kernel")
    for kdir, why in ((None, "지정되지 않음"), (tmp_path / "none", "파일이 없음"), (bad, "검증 실패")):
        src = D.load_source(kdir)
        assert src.provider is None and why in src.reason
        ses = ExploreSession(week=3, source=src, start_year=2035)
        assert not ses.dated and ses.facts() == []
        assert "도식" in ses.date_line() and "실제 날짜의 하늘이 아님" in ses.date_line() and why in ses.date_line()
        assert why in ses.sky_report() and ENV_KERNEL_DIR in ses.sky_report()
        for b in plain.bodies:
            assert ses.scene.bodies[b] == plain.bodies[b]
            assert np.array_equal(ses.scene.position(b, ses.t_s), plain.position(b, ses.t_s))
            assert np.array_equal(ses.scene.body_rotation(b, ses.t_s), plain.body_rotation(b, ses.t_s))
    unknown = ExploreSession(source=D.SkySource(StubProvider()))  # kernels, but no start year
    assert not unknown.dated and "시작 연도" in unknown.date_line()


def test_only_one_adapter_reads_the_sky_package():
    users = [p.relative_to(ROOT).as_posix() for p in (ROOT / "game").rglob("*.py")
             if p.parent.name != "sky" and "game.sky" in p.read_text(encoding="utf-8")]
    assert users == ["game/engine1/adapters/dated_sky.py"]
    for p in (ROOT / "game" / "core").glob("*.py"):  # the economy and saves never see engine or sky
        src = p.read_text(encoding="utf-8")
        assert "engine1" not in src and "dated_sky" not in src, p


# ---------------------------------------------------------------- 3. one instant -> one snapshot -> everything drawn
def test_everything_in_a_frame_comes_from_one_snapshot():
    ses = dated(0)
    pv = ses.source.provider
    t = ses.t_s
    for path in ((), ((BODY, "earth"),), ((BODY, "earth"), (BODY, "moon"), (SITE, "shackleton")), ((BODY, "saturn"),)):
        goto(ses, *path)
        ses.scene._cache.clear()
        pv.snapshots.clear()
        fr = ses.frame(0.0, W, H)
        ses.facts(), ses.date_line()
        assert pv.snapshots == [ET0] and fr.t_s == t and fr.dated
        snap = ses.scene.sky(t).snap
        space_rot = np.eye(3)
        if fr.view.level == SITE:
            space_rot = ses.scene.site_frame("shackleton", t)[1].T
        for bd in fr.bodies:
            if bd.id == "sun":
                continue
            b = snap.bodies[bd.id]
            want = space_rot @ (engine_world_m(b.sun_direction) / 1000.0)
            assert np.allclose(bd.sun_dir, want, atol=1e-6), bd.id
            assert np.allclose(bd.rot, space_rot @ engine_body_to_world(b.icrf_to_body), atol=1e-6), bd.id
            assert bd.sun_intensity == pytest.approx(b.irradiance_w_m2 / 1361.0, rel=1e-6)
    assert {b.id for b in fr.bodies} == set(BODIES)  # the Sun, eight planets and the Moon


def test_positions_and_radii_are_physical_and_the_overview_compression_is_separate():
    ses = dated(0)
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))["ssb_states"]
    sc, t = ses.scene, ses.t_s
    before = {b: sc.position(b, t) for b in sc.bodies}
    for k, b in BODIES.items():
        km = np.array(next(r for r in rows[str(b.spk_id)] if r[0] == 2464328.5)[1:4])
        assert np.linalg.norm(before[k] - engine_world_m(km)) < 1.0  # metres: JPL Horizons itself at this instant
        assert sc.bodies[k].radius_m == IAU[k][4] * 1000.0
        assert sc.bodies[k].flattening == pytest.approx((IAU[k][4] - IAU[k][5]) / IAU[k][4])
    goto(ses)
    fr = ses.frame(0.0, W, H)
    ss = SystemSpace(sc, ses.nav.mapping, t)
    shown = np.linalg.norm(ss.body_point("neptune")) / np.linalg.norm(ss.body_point("earth"))
    real = np.linalg.norm(before["neptune"] - before["sun"]) / np.linalg.norm(before["earth"] - before["sun"])
    assert real > 28.0 and shown < 5.0  # compressed on screen only
    for k in sc.bodies:
        if k in ("sun", "moon"):
            continue
        d, p = before[k] - before["sun"], ss.body_point(k)
        assert float(d @ p) / np.linalg.norm(d) / np.linalg.norm(p) == pytest.approx(1.0, abs=1e-12)  # true direction
    assert {b.id for b in fr.bodies} >= {"moon"}  # dated overview: the Moon beside Earth, in its true direction
    for k in sc.bodies:
        assert np.array_equal(sc.position(k, t), before[k])
    goto(ses, (BODY, "earth"))
    moon = next(b for b in ses.frame(0.0, W, H).bodies if b.id == "moon")
    assert moon.radius == 1737400.0 and moon.distance == pytest.approx(
        np.linalg.norm(before["moon"] - before["earth"] - ses.nav.camera(ses.nav.current, t).eye64), rel=1e-12)


def test_paths_come_from_the_same_ephemeris_and_pass_through_the_bodies():
    for start, week in ((1836, 0), (2035, 0), (2035, 3443)):  # also at both ends of the supported window
        ses = dated(week, start)
        sc, t = ses.scene, ses.t_s
        et = sc.epoch_et + t
        asked = []
        pv = ses.source.provider
        real = pv.trajectory
        pv.trajectory = lambda b, c, times, real=real: asked.extend(times) or real(b, c, times)
        for b, spec in sc.bodies.items():
            if spec.orbit is None:
                continue
            path = sc.guide_orbit(b, t)
            here = sc.position(b, t) - sc.position(spec.orbit_parent, t)
            assert np.abs(path - here).max(-1).min() == 0.0, b
            assert path.shape[0] in (D.GUIDE_N + 1, D.GUIDE_N + 2)
        assert min(asked) >= RANGE_START_ET and max(asked) < RANGE_END_ET
        assert min(asked) <= et + 27.4 * 86400 and max(asked) >= et - 27.4 * 86400
    ses = dated(0)
    goto(ses)
    fr = ses.frame(0.0, W, H)
    assert len(fr.orbit_lines) == 8
    eye = fr.camera.eye64
    for pts, b in zip(fr.orbit_lines, ses.scene.children("sun")):
        p = SystemSpace(ses.scene, ses.nav.mapping, ses.t_s).body_point(b) - eye
        assert np.abs(pts - p).max(-1).min() < 1e-6
    goto(ses, (BODY, "earth"))
    assert len(ses.frame(0.0, W, H).guide_lines) == 1  # the Moon's real path around Earth


# ---------------------------------------------------------------- 4. spin, phase, local solar time
def _lon0_step(ses, body: str, hours: float) -> float:
    """Degrees the prime meridian turned about the body's own north pole in ``hours`` (+ = eastward)."""
    r0 = ses.scene.body_rotation(body, ses.t_s)
    r1 = ses.scene.body_rotation(body, ses.t_s + hours * 3600.0)
    v = r0.T @ r1 @ latlon_unit(0.0, 0.0)
    return math.degrees(math.atan2(v[0], v[2]))


def test_venus_turns_backwards_and_the_arrow_says_so():
    ses = dated(0)
    assert _lon0_step(ses, "venus", 24.0) == pytest.approx(-1.4813688, abs=1e-6)
    assert ses.scene.body_rotation("venus", ses.t_s)[1, 1] > 0.99  # its north is ecliptic north: clockwise seen from above
    assert _lon0_step(ses, "earth", 1.0) == pytest.approx(15.041, abs=1e-3)
    assert _lon0_step(ses, "mars", 1.0) > 14.0 and _lon0_step(ses, "uranus", 1.0) < -20.0
    for body in ("venus", "uranus", "earth", "mars"):
        rate = ses.scene.spin_rate_deg_day(body)
        assert np.sign(rate) == np.sign(_lon0_step(ses, body, 0.5))
        arrow = spin_guides(0.0, rate)[3][0]
        assert np.sign(arrow[-1, 0]) == np.sign(rate)  # from longitude 0 toward +X (east) or -X (west)
    goto(ses, (BODY, "venus"))
    assert any("역방향" in f for f in ses.facts())
    ses.show_spin = True
    assert len(ses.frame(0.0, W, H).guide_lines) == 11


def test_moon_faces_earth_and_the_phase_view_shows_the_stated_fraction():
    ses = dated(0)
    p = D.moon_phase(ses.scene.sky(ses.t_s))
    assert abs(p["elongation_deg"] - 94.8) < 0.1 and p["name"] == "하현달" and not p["waxing"]
    assert max(abs(v) for v in p["sub_earth_lon_lat_deg"]) < 1e-6  # the stub locks longitude 0 on Earth
    goto(ses, (BODY, "earth"), (BODY, "moon"))
    assert ses.face_parent()
    fr = ses.frame(0.0, W, H)
    bd = next(b for b in fr.bodies if b.id == "moon")
    to_eye = np.asarray(bd.ro, np.float64) / np.linalg.norm(bd.ro)
    want = ses.scene.position("earth", ses.t_s) - ses.scene.position("moon", ses.t_s)
    assert float(to_eye @ want) / np.linalg.norm(want) > 0.999999
    assert (1.0 + float(to_eye @ np.asarray(bd.sun_dir))) / 2.0 == pytest.approx(p["lit_fraction"], abs=1e-4)
    # half a month later the other half is lit
    ses.set_hour(14.77 * 24)
    q = D.moon_phase(ses.scene.sky(ses.t_s))
    assert q["waxing"] and q["name"] == "상현달"
    goto(ses, (BODY, "saturn"))
    assert not ses.face_parent()


def test_local_solar_time_runs_forward_and_noon_is_on_the_meridian():
    assert D.local_solar_time_h(40.0, 40.0, 360.0) == 12.0
    assert D.local_solar_time_h(55.0, 40.0, 360.0) == 13.0  # east of the subsolar point: afternoon
    assert D.local_solar_time_h(55.0, 40.0, -1.5) == 11.0  # retrograde: the sun comes from the west
    assert D.local_solar_time_h(-175.0, 175.0, 360.0) == pytest.approx(12.0 + 10.0 / 15.0)
    assert D.hhmm(23.999) == "23:59"
    ses = dated(0)
    for body in ("earth", "venus", "mars"):
        rate = ses.scene.spin_rate_deg_day(body)
        lst = [D.local_solar_time_h(10.0, D.subsolar(ses.scene.sky(ses.t_s + s), body)[0], rate) for s in (0.0, 3600.0)]
        assert 0.0 < (lst[1] - lst[0]) % 24.0 < 1.1, body
    # at local solar noon the sun stands on the site's meridian, at its highest
    goto(ses, (BODY, "earth"), (SITE, "tongyeong"))
    best = max(range(0, 1440), key=lambda m: _elev(ses, m / 60.0))
    ses.hour = best / 60.0
    lon = D.subsolar(ses.scene.sky(ses.t_s), "earth")[0]
    assert D.local_solar_time_h(128.43, lon, 361.0) == pytest.approx(12.0, abs=0.02)
    assert any("현지 태양시 1" in f for f in ses.facts())


def _elev(ses, h: float) -> float:
    ses.hour = h
    return ses.sun_elevation_deg("tongyeong")


def test_site_stands_on_the_ellipsoid():
    ses = dated(0)
    sc, t = ses.scene, ses.t_s
    o, basis = sc.site_frame("tongyeong", t)
    p = sc.body_rotation("earth", t).T @ (o - sc.position("earth", t)) / 1000.0
    a, c = IAU["earth"][4], IAU["earth"][5]
    assert (p[0] ** 2 + p[2] ** 2) / a**2 + p[1] ** 2 / c**2 == pytest.approx(1.0, abs=1e-9)
    up = sc.body_rotation("earth", t).T @ basis[:, 1]
    assert math.degrees(math.asin(up[1])) == pytest.approx(34.84, abs=1e-9)  # geodetic latitude, as the maps use
    assert np.allclose(basis.T @ basis, np.eye(3), atol=1e-12)


# ---------------------------------------------------------------- 5. what is approximate or missing is said
def test_barycentre_approximation_and_undated_bodies_are_listed():
    ses = dated(0)
    text = ses.sky_report()
    for n, lim in (("목성", "221"), ("토성", "312"), ("천왕성", "45"), ("해왕성", "75")):
        assert f"{n}: 위치는 계 질량중심 근사(행성 중심과 표본 최대 {lim} km 차이)" in text
    assert "화성: 위치는 계 질량중심 근사" in text and "지구: 위치" not in text
    names = ses.unsupported()
    assert len(names) == len(set(names)) == 32 and {"포보스", "타이탄", "세레스", "명왕성"} <= set(names)
    assert all(n in text for n in names) and "일식·월식 그림자" in text
    goto(ses)
    assert any("32개" in f for f in ses.facts())
    goto(ses, (BODY, "jupiter"))
    assert any("질량중심" in f for f in ses.facts())


# ---------------------------------------------------------------- 6. the round trip and "no buildings on a globe"
class _Snap:
    start_year = 2035
    region_codes = ("luna_shackleton",)
    region_display_names = ("섀클턴",)
    bldg_keys = ("building.a", "building.hab")
    bldg_region_id = np.array([0, 0], np.int64)
    bldg_level = np.array([1, 2], np.int64)


def test_round_trip_in_the_dated_scene_with_buildings_only_in_the_detail():
    ses = dated(4, snapshot=_Snap())
    goto(ses)
    cams = {}
    path = [View(BODY, "earth"), View(BODY, "moon"), View(SITE, "shackleton")]
    for v in path:
        assert ses.nav.open(v, 0.0, ses.t_s)
        for k in range(0, 29):  # every frame of the flight, at the wall times the page would draw
            fr = ses.frame(k * 0.05, W, H)
            assert fr.dated and fr.legacy is None
            assert not (fr.level != SITE and v.level != SITE and fr.site is not None)
        ses.nav.finish(ses.t_s)
        fr = ses.frame(0.0, W, H)
        cams[v] = fr.camera
        assert (fr.site is not None) == (v.level == SITE)  # a globe never carries the site patch or its buildings
    assert len(fr.site.props) == 2
    for v in (path[1], path[0]):
        assert ses.back(0.0)
        ses.nav.finish(ses.t_s)
        fr = ses.frame(0.0, W, H)
        assert ses.nav.current == v and fr.site is None and fr.camera == cams[v]
    assert ses.back(0.0)
    ses.nav.finish(ses.t_s)
    assert ses.breadcrumb() == ["태양계"]


# ---------------------------------------------------------------- 7. pixels (EGL): rings, sea, ellipsoid patch, lines
@pytest.fixture(scope="module")
def gl():
    moderngl = pytest.importorskip("moderngl")
    try:
        ctx = moderngl.create_standalone_context(require=330, backend="egl")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no EGL context: {exc}: GL path NOT checked here")
    from game.engine1.render import EngineRenderer

    ses = dated(0)
    r = EngineRenderer(ctx, ses.assets, site_radius_m=lambda s: ses.radii[s])
    r.set_site_sizes(ses.halfs)
    yield ctx, r, ses
    r.release()
    ctx.release()


def test_ring_shadow_falls_where_the_dated_sun_puts_it(gl):
    _, _, ses = gl
    seen = []
    for hour in (0.0, -183.0 * 24):
        ses.hour = hour
        fr, bd = e3._saturn(ses, 40.0, 25.0)
        sub = D.subsolar(ses.scene.sky(ses.t_s), "saturn")[1]
        assert sub < -15.0  # southern side lit: the shadow lies on the north, which this camera sees
        fr0, _ = e3._with_rings(fr, bd, dataclasses.replace(bd.rings, shadow_on_planet=0.0))
        g = e3._geometry(fr, bd)
        ratio = e3._render(gl, ses, fr)[1][..., :3].mean(-1) / np.maximum(e3._render(gl, ses, fr0)[1][..., :3].mean(-1), 1e-6)
        visible = (g["tP"] > 0) & ~((g["tR"] > 0) & (g["tR"] < g["tP"]) & (g["dens"] > 0)) & (g["ndl"] > 0.1)
        want, clear = visible & g["ring_shadow_on_planet"], visible & (g["ring_shadow_density"] == 0.0)
        assert want.sum() > 50 and clear.sum() > 300
        assert (ratio[want] < 0.92).mean() > 0.95 and (np.abs(ratio[clear] - 1.0) < 0.01).mean() > 0.97
        seen.append(sub)
    ses.hour = 0.0
    assert abs(seen[0] - seen[1]) > 0.5  # the ring tilt toward the sun follows the date


def test_sea_moves_and_land_stays_on_the_dated_ellipsoid(gl):
    _, _, ses = gl
    e3.test_sea_moves_land_stays_and_the_coast_is_the_half_contour(gl)
    assert ses.dated and ses.scene.bodies["earth"].flattening > 0.003


def test_patch_hole_sits_under_the_patch_on_the_ellipsoid(gl):
    """On a flattened body the ellipsoid normal misses the centre by ~20 km at mid latitude: the hole must follow."""
    _, r, ses = gl
    goto(ses, (BODY, "earth"), (SITE, "tongyeong"))
    ses.nav.set_orbit(OrbitState(0.0, 89.0, 90000.0, 45.0), ses.t_s)
    fr = ses.frame(0.0, W, H)
    assert abs(fr.site.cut_off[1]) * 6378.0 > 15.0  # km
    e, n, ok = e3._plane_hits(fr)
    half = ses.halfs["tongyeong"]
    inside = ok & (np.abs(e) < 0.96 * half) & (np.abs(n) < 0.96 * half)
    outside = ok & ((np.abs(e) > 1.04 * half) | (np.abs(n) > 1.04 * half))
    orig = r._draw_site
    r._draw_site = lambda *a, **k: None  # the body pass only
    fr.sky = "space"
    try:
        lit = e3._render(gl, ses, fr)[1]
    finally:
        r._draw_site = orig
    assert inside.sum() > 5000 and outside.sum() > 5000
    assert (lit[inside][:, 3] == 0.0).all() and (lit[outside][:, 3] > 0.5).all()


def test_spin_and_path_lines_are_hidden_behind_the_body(gl):
    ctx, r, ses = gl
    goto(ses, (BODY, "venus"))
    st = ses.nav.orbit(ses.nav.current, ses.t_s)
    rot = ses.scene.body_rotation("venus", ses.t_s)
    green = []
    for side in (1.0, -1.0):  # looking at longitude 0, then at its antipode
        v = rot @ latlon_unit(0.0, 0.0) * side
        ses.nav.set_orbit(OrbitState(math.degrees(math.atan2(v[0], v[2])), 0.0, st.distance, st.fov_deg), ses.t_s)
        ses.show_spin = True
        fr = ses.frame(0.0, W, H)
        fr.markers = []
        e3._render(gl, ses, fr)
        emis = r.read_targets()[1]
        green.append(int(((emis[..., 0] > 0.7) & (emis[..., 2] < 0.4)).sum()))  # the orange prime meridian
    ses.show_spin = False
    assert green[0] > 100 and green[1] < 0.1 * green[0], green


# ---------------------------------------------------------------- 8. the page: load, time move, play, pixel size
@pytest.fixture()
def page_win(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QStackedWidget, QWidget

    from game.engine1 import install

    monkeypatch.setattr(D, "load_source", lambda *_: D.SkySource(StubProvider()))
    app = QApplication.instance() or QApplication([])

    class Worker(QObject):
        load_finished = Signal(object)
        commands = []

        def read_snapshot(self):
            return _Snap()

        def enqueue_command(self, c):
            self.commands.append(c)

    class Box:
        pass

    class Win(QMainWindow):
        def __init__(self):
            super().__init__()
            self._view_stack = QStackedWidget()
            self._view_stack.addWidget(QWidget())
            self.setCentralWidget(self._view_stack)
            self._lbl_status = QLabel()
            self.worker = Worker()
            self.scenario_meta = Box()
            self.scenario_meta.start_year = 2035
            self.current_diff = Box()
            self.current_diff.render_frame = Box()
            self.current_diff.render_frame.week = 3
            self.solar = True

        def layer_unlocked(self, _layer):
            return self.solar

    w = Win()
    ctl = install(w, force=True)
    assert ctl.open()
    yield app, w, ctl
    ctl.dispose()
    w.deleteLater()
    app.processEvents()


def test_page_follows_game_weeks_and_preview_never_touches_the_game(page_win):
    app, w, ctl = page_win
    page, ses = ctl.page, ctl.session
    assert "2035-01-22 00:00 TDB" in page.lbl_date.full_text()
    page.set_hour(48)
    assert "2035-01-24 00:00" in page.lbl_date.full_text() and page.slider.value() == 48
    w.current_diff.render_frame.week = 60  # the game moved on
    page._tick()
    assert ses.week == 60 and "2036-02-27 00:00" in page.lbl_date.full_text()  # 60 weeks + 2 preview days
    assert "HUD가 실제 날짜보다 1일 앞섬" in page.lbl_date.full_text()
    page.set_play(1)
    page._play_at -= 0.2
    page._tick()
    assert ses.hour > 48.5 and w.current_diff.render_frame.week == 60 and w.worker.commands == []
    page.reset_preview()
    assert ses.hour == 0 and page._play == 0
    page.btn_sky.setChecked(True)
    assert "포보스" in page.sky_panel.toPlainText()


def test_loading_another_game_shows_that_games_date(page_win):
    app, w, ctl = page_win
    ctl.page.set_hour(500)
    w.scenario_meta.start_year, w.current_diff.render_frame.week = 1957, 0
    w.worker.load_finished.emit(object())
    app.processEvents()
    assert ctl.page is not None and ctl.session.hour == 0 and ctl.session.start_year == 1957
    assert "1957-01-01 00:00 TDB" in ctl.page.lbl_date.full_text()
    w.solar = False  # a game whose solar view is still locked closes the overview
    w.worker.load_finished.emit(object())
    app.processEvents()
    assert ctl.page is None and ctl.counters["failed"] == 0


def test_device_size_rounds_like_qt_and_loses_no_pixel_at_125_percent(page_win):
    from PySide6.QtCore import QSize

    from game.engine1.widget import device_size

    class Fake:
        def __init__(self, w, h, r):
            self._s, self._r = QSize(w, h), r

        def size(self):
            return self._s

        def devicePixelRatioF(self):  # noqa: N802
            return self._r

    short = 0
    for r in (1.0, 1.25, 1.5, 1.75, 2.0):
        for w in range(1000, 1012):
            got = device_size(Fake(w, w - 300, r))
            qt = QSize(w, w - 300) * r  # QOpenGLWidget sizes its framebuffer with this product
            assert got == (qt.width(), qt.height())
            short += int(w * r) < got[0]
    assert short > 0  # truncating (the old code) is one pixel short at some of these sizes


def test_buttons_are_never_changed_while_qt_is_painting(page_win):
    """A frame reports from inside paintGL: the page may only touch its widgets after that paint (it crashed Qt)."""
    app, w, ctl = page_win
    page, calls = ctl.page, []
    page.gl.last_frame = ctl.session.frame(0.0, W, H)
    page._describe = lambda *a: calls.append(a)
    page.gl.frame_drawn.emit()
    assert calls == []
    app.processEvents()
    assert calls
