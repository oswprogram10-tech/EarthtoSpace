"""S32 runtime R1: the 18 moons + Triton in the explore page through the S32 adapter, default OFF. No kernels needed.

The base sky is tests/engine1_sky_stub.py (test geometry). The satellite adapter is a stand-in with ExtendedSky's
interface (catalogue entries, file states, ExtBodyState answers): it checks what the scene and the page do with each
answer. The real files are checked in tests/test_engine1_satellites_kernels.py.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from engine1_sky_stub import StubProvider

from game.engine1.adapters import dated_sky as D
from game.engine1.nav import BODY, SITE, SYSTEM, View
from game.engine1.session import ExploreSession
from game.sky import source_catalog as SC
from game.sky.contract import engine_body_to_world, engine_world_m
from game.sky.ext_provider import ExtBodyState, ExtFile, size_of, tdb_day
from game.sky.orientation import IauModel
from game.sky.timescale import RANGE_END_ET, last_week_on_or_before

ROOT = Path(__file__).resolve().parents[1]
CAT = SC.load()
CENTER = {4: "mars", 5: "jupiter", 6: "saturn", 7: "uranus", 8: "neptune"}
URANUS_NEPTUNE = {"miranda", "ariel", "umbriel", "titania", "oberon", "triton"}
SATURN = {"mimas", "enceladus", "tethys", "dione", "rhea", "titan", "iapetus"}


class FakeExt:
    """ExtendedSky's interface for the 19 moons over a StubProvider: each moon on a circle around its planet."""

    def __init__(self, base: StubProvider, missing=(), no_rotation=(), raises=(), gap_after: float | None = None):
        self.base = base
        self.bodies = {b["body_id"]: b for b in CAT["bodies"] if b["body_id"] in D.SATELLITES}
        self.missing, self.no_rotation, self.raises, self.gap_after = set(missing), set(no_rotation), set(raises), gap_after
        files = {CAT["sources"][b["orbit"]["source"]]["title"] for b in self.bodies.values()}
        gone = {CAT["sources"][self.bodies[k]["orbit"]["source"]]["title"] for k in self.missing}
        self.files = {n: ExtFile(n, n, "missing" if n in gone else "ok", "") for n in sorted(files)}
        self.calls, self.closed = 0, 0
        self.models = {k: IauModel(b["naif_id"], tuple(b["rotation"]["pole_ra"]), tuple(b["rotation"]["pole_dec"]),
                                   tuple(b["rotation"]["prime_meridian"]), (), (), (), (), size_of(b)[0])
                       for k, b in self.bodies.items()}

    def offset(self, k: str, et: float) -> np.ndarray:
        i = D.SATELLITES.index(k)
        a = (1.0e5 + 3.0e4 * i) * (1.0 if k != "triton" else -1.0)
        w = 2.0 * math.pi / (86400.0 * 360.0 / abs(self.bodies[k]["rotation"]["prime_meridian"][1]))
        return np.array([a * math.cos(w * et + i), a * math.sin(w * et + i), 1.0e3 * i])

    def body_state(self, k: str, et: float) -> ExtBodyState:
        self.calls += 1
        if k in self.raises:
            raise RuntimeError("damaged segment")
        b = self.bodies[k]
        c = b["orbit"]["center_naif_id"]
        gone = k in self.missing or (self.gap_after is not None and et > self.gap_after)
        planet = self.base.state(CENTER[c], et)
        off = None if gone else self.offset(k, et)
        rot = None if (gone or k in self.no_rotation) else self.models[k].matrix(et)
        name = CAT["sources"][b["orbit"]["source"]]["title"]
        sol = b["orbit"]["solution"]["id"]
        eph = "DE442" if k in URANUS_NEPTUNE else "DE440"
        return ExtBodyState(
            k, b["naif_id"], b["parent_id"], c, et, tdb_day(et), None if gone else planet[0] + off,
            None if gone else planet[1], off, off, "none" if gone else SC.position_evidence(b, tdb_day(et)),
            "" if gone else f"{name} ({sol}) + de440.bsp", "file_missing" if gone else "",
            "" if gone else f"{name}: {b['naif_id']} wrt {c} ({sol})", None if gone else eph,
            "" if gone else f"de440.bsp: {c} wrt 0", (not gone) and eph != "DE440",
            rot, "none" if rot is None else "approximate", "" if rot is None else "pck00011.tpc",
            ("file_missing" if gone else "no_rotation_model") if rot is None else "", None,
            size_of(b)[0], "triaxial_radii", "pck00011")

    def close(self) -> None:
        self.closed += 1


def source(**kw) -> D.SkySource:
    base = StubProvider()
    return D.SkySource(base, satellites=D.SatelliteSource(FakeExt(base, **kw), D.SAT_OPEN))


def session(src, year=2035, week=0) -> ExploreSession:
    return ExploreSession(week=week, source=src, start_year=year)


def goto(ses, *views) -> None:
    for v in views:
        assert ses.nav.open(v, 0.0, ses.t_s), v
        ses.nav.finish(ses.t_s)


# ------------------------------------------------------------------------------------------- switch, default off
def test_switch_is_off_by_default_and_needs_base_files_and_a_folder(monkeypatch):
    monkeypatch.delenv(D.ENV_SATELLITES, raising=False)
    monkeypatch.delenv(D.ENV_SATELLITE_DIR, raising=False)
    assert D.SATELLITES_DEFAULT_ON is False and not D.satellites_switch()
    assert D.open_satellites(StubProvider()).state == D.SAT_OFF
    monkeypatch.setenv(D.ENV_SATELLITES, "0")
    assert D.open_satellites(StubProvider()).state == D.SAT_OFF
    monkeypatch.setenv(D.ENV_SATELLITES, "1")
    assert D.open_satellites(None).state == D.SAT_NO_BASE
    assert D.open_satellites(StubProvider()).state == D.SAT_NO_DIR
    monkeypatch.setenv(D.ENV_SATELLITE_DIR, "  ")
    assert D.open_satellites(StubProvider()).state == D.SAT_NO_DIR
    # the stub has no DE440 centres: the adapter refuses to start, which is a named state, not an exception
    monkeypatch.setenv(D.ENV_SATELLITE_DIR, str(ROOT))
    s = D.open_satellites(StubProvider())
    assert s.state == D.SAT_FAILED and s.sky is None and str(ROOT) not in s.reason()


def test_off_the_page_never_loads_the_adapter_and_shows_the_ten_bodies():
    code = ("import sys; from engine1_sky_stub import StubProvider; from game.engine1.adapters import dated_sky as D;"
            "from game.engine1.session import ExploreSession;"
            "s = ExploreSession(week=0, source=D.load_source(None), start_year=2035);"
            "t = ExploreSession(week=0, source=D.SkySource(StubProvider()), start_year=2035);"
            "assert t.dated and len(t.scene.bodies) == 10, t.scene.bodies.keys(); t.frame(0.0, 320, 200); t.sky_report();"
            "assert 'game.sky.ext_provider' not in sys.modules and 'game.sky.spk_ext' not in sys.modules")
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARTHTOSPACE_SKY")}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120,
                       env=dict(env, PYTHONPATH=f"{ROOT}{os.pathsep}{ROOT / 'tests'}", QT_QPA_PLATFORM="offscreen"))
    assert r.returncode == 0, r.stderr[-2000:]


def test_off_keeps_the_existing_lists_and_says_how_to_switch_on():
    ses = session(D.SkySource(StubProvider()))
    assert ses.scene.moons() == [] and len(ses.unsupported()) == 32
    text = ses.sky_report()
    assert "위성 19개 실제 위치(시험): 꺼짐(기본값)" in text and D.ENV_SATELLITES in text
    assert "실제 위치 지원 10개" in text and "실제 위치 미구현 32개" in text
    assert "  화성권: 포보스, 데이모스" in text and "  해왕성권: 트리톤" in text
    goto(ses, View(BODY, "saturn"))
    assert ses.nav.targets(t_s=ses.t_s) == []


# ------------------------------------------------------------------------------------------- on, every file present
def test_on_adds_the_19_moons_at_their_states_exactly():
    src = source()
    ses = session(src)
    assert ses.scene.moons() == list(D.SATELLITES) and len(ses.scene.bodies) == 29
    inst = ses.scene.sky(ses.t_s)
    for k in D.SATELLITES:
        st = src.satellites.sky.body_state(k, inst.snap.et_tdb_s)
        b = ses.scene.bodies[k]
        assert b.kind == "satellite" and b.orbit_parent == CAT["bodies"][[x["body_id"] for x in CAT["bodies"]].index(k)]["parent_id"]
        assert b.radius_m == size_of(src.satellites.sky.bodies[k])[0][0] * 1000.0 and b.orbit.a_m == 0.0
        assert np.array_equal(ses.scene.position(k, ses.t_s), engine_world_m(st.position_km))
        assert np.array_equal(ses.scene.body_rotation(k, ses.t_s), engine_body_to_world(st.icrf_to_body))
        assert ses.scene.spin_rate_deg_day(k) == src.satellites.sky.bodies[k]["rotation"]["prime_meridian"][1]
        assert ses.labels[k] == src.satellites.sky.bodies[k]["name_ko"]
    assert ses.scene.spin_rate_deg_day("triton") < 0  # retrograde, as published
    # the ten keep exactly what the base sky gives
    for k in ("sun", "earth", "moon", "saturn"):
        assert np.array_equal(ses.scene.position(k, ses.t_s), engine_world_m(inst.snap.bodies[k].position_km))


def test_on_moons_can_be_opened_from_their_planet_and_say_where_they_come_from():
    ses = session(source())
    assert {v.focus for v in ses.nav.targets(t_s=ses.t_s)} == {"mercury", "venus", "earth", "mars", "jupiter",
                                                               "saturn", "uranus", "neptune"}
    goto(ses, View(BODY, "saturn"))
    assert {v.focus for v in ses.nav.targets(t_s=ses.t_s)} == SATURN
    assert not any(f.startswith("위성 ") for f in ses.facts())
    fr = ses.frame(0.0, 640, 400)
    assert {m.view.focus for m in fr.markers} == SATURN and len(fr.guide_lines) == 7
    assert all(len(g.pts) == D.GUIDE_N + 2 for g in fr.guide_lines)
    goto(ses, View(BODY, "titan"))
    facts = ses.facts()
    assert facts[0].startswith("자전 15.945일 정방향") and facts[1].startswith("태양 직하점")
    assert "현지 태양시" in facts[2] and "기하학적" in facts[2]
    assert facts[3].startswith("위치 출처: sat441.bsp: 606 wrt 6 (sat441) + de440.bsp: 6 wrt 0")
    assert facts[4] == "자전 출처: pck00011.tpc · 근사 모델" and len(facts) == 5
    assert ses.face_parent()


def test_uranus_and_neptune_moons_carry_the_de442_ura182_nep098_attribution():
    ses = session(source())
    inst = ses.scene.sky(ses.t_s)
    for k in D.SATELLITES:
        lines = D.moon_lines(inst, k)
        mixed = [x for x in lines if "DE442" in x]
        assert bool(mixed) == (k in URANUS_NEPTUNE), (k, lines)
    assert "(ura182)" in D.moon_lines(inst, "ariel")[0] and "ura184_part-3.bsp" in D.moon_lines(inst, "ariel")[0]
    assert "(nep098)" in D.moon_lines(inst, "triton")[0] and "기준점은 DE440" in D.moon_lines(inst, "triton")[1]
    text = ses.sky_report()
    assert "실제 위치 지원 29개" in text and "실제 위치 미구현 13개" in text and len(ses.unsupported()) == 13
    assert "화성권" not in text.split("날짜 위치가 없어 표시하지 않는 천체:")[1]
    assert "  카이퍼대·산란원반: 명왕성, 카론, 하우메아, 마케마케, 에리스" in text
    assert "  소행성대·근지구: 세레스, 베스타, 프시케, 팔라스, 히기에이아, 베누, 류구, 아포피스" in text


def test_on_the_system_view_draws_the_moons_and_the_schematic_draws_none():
    ses = session(source())
    fr = ses.frame(0.0, 640, 400)
    assert {b.id for b in fr.bodies} >= set(D.SATELLITES)
    late = session(source(), year=1836, week=last_week_on_or_before(1836, 2100, 12, 31.0) + 1)  # after 2100
    assert late.sky_state == D.OUT_OF_RANGE and not late.drawn_moons()
    fr = late.frame(0.0, 640, 400)
    assert not {b.id for b in fr.bodies} & set(D.SATELLITES)
    goto(late, View(BODY, "jupiter"))
    assert late.nav.targets(t_s=late.t_s) == [] and late.frame(0.0, 640, 400).guide_lines == []
    assert all("지원 날짜" in late.scene.moon_reason(k, late.t_s) for k in D.SATELLITES)
    assert len(late.unsupported()) == 32


# ------------------------------------------------------------------------------------------- per-moon fallbacks
def test_a_missing_file_hides_only_its_moons_with_the_reason():
    src = source(missing=SATURN)
    ses = session(src)
    assert set(ses.drawn_moons()) == {ses.scene.bodies[k].label for k in set(D.SATELLITES) - SATURN}
    goto(ses, View(BODY, "saturn"))
    assert ses.nav.targets(t_s=ses.t_s) == [] and not ses.nav.open(View(BODY, "titan"), 0.0, ses.t_s)
    assert ses.facts()[-1] == "위성 7개 그리지 않음(미마스, 엔셀라두스, 테티스, 디오네, 레아, 타이탄, 이아페투스) · 위성 커널 파일 없음"
    fr = ses.frame(0.0, 640, 400)
    assert not {b.id for b in fr.bodies} & SATURN and fr.guide_lines == [] and fr.markers == []
    text = ses.sky_report()
    assert "  타이탄: 그리지 않음 · 위성 커널 파일 없음" in text and "  sat441.bsp — 없음" in text
    assert "  mar099.bsp — 정상(크기·MD5·머리 쌍·형식 확인)" in text
    assert "  토성권: 타이탄, 엔셀라두스, 레아, 이아페투스, 미마스, 테티스, 디오네" in text
    assert len(ses.unsupported()) == 13 + 7
    # no position is invented: the hidden moon is kept at its planet
    assert np.array_equal(ses.scene.position("titan", ses.t_s), ses.scene.position("saturn", ses.t_s))


def test_a_moon_without_rotation_is_drawn_without_a_facing_side():
    ses = session(source(no_rotation={"io"}))
    goto(ses, View(BODY, "jupiter"), View(BODY, "io"))
    assert ses.scene.drawn("io", ses.t_s) and not ses.scene.rotation_known("io", ses.t_s)
    assert np.array_equal(ses.scene.body_rotation("io", ses.t_s), np.eye(3))
    facts = ses.facts()
    assert not any("현지 태양시" in f or "태양 직하점" in f for f in facts)
    assert facts[-1] == "자전: 표시 안 함 · 자전 모델 없음"
    ses.show_spin = True
    assert ses.frame(0.0, 640, 400).guide_lines == []  # no pole, meridian or spin arrow on an unknown facing side


def test_a_read_error_hides_the_moon_and_a_path_with_a_gap_is_not_drawn():
    ses = session(source(raises={"europa"}))
    assert not ses.scene.drawn("europa", ses.t_s)
    assert ses.scene.moon_reason("europa", ses.t_s) == "자료를 읽는 중 예기치 않은 오류"
    gap = session(source(gap_after=0.0), year=2000)  # every date after 2000-01-01 12:00 TDB has no file
    t = -86400.0 * 2 - gap.scene.epoch_et  # two days before: drawn, yet its one-turn path reaches into the gap
    assert gap.scene.drawn("titan", t) and len(gap.scene.guide_orbit("titan", t)) == 0
    assert len(gap.scene.guide_orbit("iapetus", t)) == 0
    assert len(gap.scene.guide_orbit("mimas", t)) == D.GUIDE_N + 2  # one turn = 0.94 day: ends before the gap
    far = -86400.0 * 400 - gap.scene.epoch_et
    assert len(gap.scene.guide_orbit("titan", far)) == D.GUIDE_N + 2


def test_a_view_of_a_moon_that_loses_its_place_steps_back_to_the_planet():
    ext = FakeExt(StubProvider())
    src = D.SkySource(ext.base, satellites=D.SatelliteSource(ext, D.SAT_OPEN))
    ses = session(src)
    goto(ses, View(BODY, "neptune"), View(BODY, "triton"))
    ext.gap_after = ses.scene.sky(ses.t_s).snap.et_tdb_s + 3600.0  # the file ends one hour later
    ses.scene._cache.clear()
    assert ses.set_hour(2.0) == 2.0 and ses.nav.current == View(BODY, "neptune")
    assert [v.focus for v in ses.nav.stack] == ["sun", "neptune"]
    assert not ses.leave_hidden()
    late = session(src, week=0)
    goto(late, View(BODY, "neptune"), View(BODY, "triton"))
    late.refresh(week=10_000)  # past 2100: the whole sky is the schematic
    assert late.nav.current == View(BODY, "neptune")


def test_same_inputs_same_picture_and_text():
    a, b = session(source(missing={"phobos"})), session(source(missing={"phobos"}))
    for ses in (a, b):
        goto(ses, View(BODY, "jupiter"))
    fa, fb = a.frame(0.0, 640, 400), b.frame(0.0, 640, 400)
    assert [x.id for x in fa.bodies] == [x.id for x in fb.bodies]
    assert all(np.array_equal(x.rot, y.rot) and x.ro == y.ro for x, y in zip(fa.bodies, fb.bodies))
    assert all(np.array_equal(x.pts, y.pts) for x, y in zip(fa.guide_lines, fb.guide_lines))
    assert a.sky_report() == b.sky_report() and a.facts() == b.facts()


def test_release_closes_the_satellite_files_once_per_call_and_tolerates_none():
    src = source()
    D.release_source(src)
    D.release_source(src)
    assert src.satellites.sky.closed == 2
    D.release_source(None)
    D.release_source(D.SkySource(None))


def test_status_lines_for_the_tool_list_the_five_files():
    src = source(missing={"triton"})
    lines = D.satellite_file_lines(src.satellites)
    assert lines[0] == "위성 19개 실제 위치(시험): 켜짐 · 공식 위성 커널을 검사함(위성마다 아래 상태)"
    assert [x.split(" — ")[0].strip() for x in lines[1:]] == list(D.SATELLITE_FILES)
    assert lines[-1] == "  nep098_part-1.bsp — 없음"
    for state in (D.SAT_OFF, D.SAT_NO_BASE, D.SAT_NO_DIR, D.SAT_FAILED):
        assert D.satellite_file_lines(D.SatelliteSource(state=state))[0].startswith("위성 19개 실제 위치(시험): ")


def test_satellite_bodies_need_an_open_adapter_and_their_planet():
    src = source()
    assert D.satellite_bodies(D.SkySource(StubProvider()), {"saturn": 1}) == {}
    only = D.satellite_bodies(src, {"saturn": 1, "neptune": 1})
    assert set(only) == SATURN | {"triton"}
    assert all(b.surface == "flat" and b.asset is None and b.rings is None for b in only.values())
    assert replace(only["titan"], label="x").label == "x"  # plain frozen specs


def test_the_window_end_is_never_asked_from_the_adapter():
    ses = session(source(), year=2100)
    lo, hi = ses.scene.t_range()
    assert ses.scene.epoch_et + hi == RANGE_END_ET - 1.0 and ses.scene.drawn("titan", hi)
    assert not ses.scene.dated(hi + 1.0) and not ses.scene.drawn("titan", hi + 1.0)


def test_site_views_are_unchanged():
    on, off = session(source()), session(D.SkySource(StubProvider()))
    for ses in (on, off):
        goto(ses, View(BODY, "earth"), View(BODY, "moon"), View(SITE, "shackleton"))
    assert on.facts() == off.facts() and on.frame(0.0, 640, 400).site.sun_enu == off.frame(0.0, 640, 400).site.sun_enu
    assert on.nav.stack[0] == View(SYSTEM, "sun")


def test_the_page_offers_buttons_only_for_moons_placed_now():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QPushButton

    from game.engine1.widget import Engine1Page

    app = QApplication.instance() or QApplication([])
    ses = session(source(missing={"titan", "rhea"}))
    page = Engine1Page(ses)
    try:
        ses.reset_path([View(BODY, "saturn")])
        page._rebuild_bar()
        names = {b.objectName() for b in page.findChildren(QPushButton) if b.objectName().startswith("Engine1Target_")
                 and b.parent() is not None and page.targets.indexOf(b) >= 0}
        assert names == {f"Engine1Target_{k}" for k in SATURN - {"titan", "rhea"}}
    finally:
        page.release()
        page.deleteLater()
        app.processEvents()
