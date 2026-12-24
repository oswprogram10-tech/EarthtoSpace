"""M5-D 1.0 dated bodies P1: Pluto and Charon in the explore page from the official NAIF plu060.bsp, default OFF.

CI has no plu060.bsp (135 MB, never in git, never redistributed), so the scene tests here run the REAL ExtendedSky over
SYNTHETIC plu060 files (a synthetic catalogue copy carries their sizes and hashes, as tests/test_sky_ext_adapter.py
does). The synthetic numbers at the four check instants are JPL Horizons vectors (tests/data/sky/
horizons_pluto_charon_4dates.json, tools/sky_pluto_fetch_horizons.py), so 9 / 999 / 901 are checked against official
numbers without any official file. The base sky is tests/engine1_sky_stub.py (test geometry) plus barycentre 9 from
Horizons. The last tests use the real files and skip without them (NOT_RUN in CI):
    EARTHTOSPACE_SKY_KERNEL_DIR  = folder with the DE440 set
    ETS_TEST_SKY_PLUTO_DIR       = folder with the official plu060.bsp (test-only name)
    ETS_TEST_SKY_SATELLITE_DIR   = (optional) the five satellite kernels, for the 29 + 2 = 31 count
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import test_engine1_satellites as TS
import test_sky_ext_adapter as TA
from engine1_sky_stub import StubProvider
from sky_ext_synth import cheb_segment, line_segment, spk_bytes

from game.engine1.adapters import dated_sky as D
from game.engine1.nav import BODY, View
from game.engine1.session import ExploreSession
from game.sky import ext_manifest
from game.sky import source_catalog as SC
from game.sky.contract import engine_world_m
from game.sky.ext_provider import ExtendedSky
from game.sky.timescale import et_from_tdb_calendar

ROOT = Path(__file__).resolve().parents[1]
CAT = SC.load()
MAN = ext_manifest.load()
H = json.loads((ROOT / "tests" / "data" / "sky" / "horizons_pluto_charon_4dates.json").read_text(encoding="utf-8"))
INSTANTS = list(H["instants_tdb"].items())  # (label, JD TDB)
DAY = 86400.0
# Comparison tolerance against Horizons, km: far below plu060's own Chebyshev fit error (1.7 m, plu060.cmt) and far
# above float64 rounding of ~1e4 km numbers. NOT Horizons' internal closure (about 1e-11 km), which is only reported.
TOL_KM = 1.0e-6


def et_of(jd: float) -> float:
    return (jd - 2451545.0) * DAY


def hv(key: str, i: int) -> tuple[np.ndarray, np.ndarray]:
    r = H["vectors"][key]["rows"][i]
    return np.array(r[1:4]), np.array(r[4:7])


class BaseSpk:
    """The two DE440 points ExtendedSky needs for Pluto and Charon: the Sun where the stub scene puts it, and the Pluto
    system barycentre 9 from Horizons near the four instants (straight line in between: test geometry)."""

    def __init__(self, stub: StubProvider):
        self.stub = stub

    def covers(self, target, center, lo, hi):
        return True

    def state(self, target, center, et):
        assert center == 0
        if target == 10:
            return self.stub.state("sun", et)
        assert target == 9, target
        i = min(range(len(INSTANTS)), key=lambda i: abs(et_of(INSTANTS[i][1]) - et))
        p, v = hv("9@0", i)
        return p + (et - et_of(INSTANTS[i][1])) * v, v


def plu_files(folder: Path, segments, cat: dict | None = None, raw: bytes | None = None) -> dict:
    """A synthetic plu060.bsp (``segments``) and pck00011.tpc, and the catalogue copy with their sizes and hashes."""
    cat = copy.deepcopy(CAT if cat is None else cat)
    raw = spk_bytes(segments) if raw is None else raw
    k = cat["sources"]["spk_plu060"]["kernel"]
    k.update(bytes=len(raw), md5=hashlib.md5(raw).hexdigest())
    (folder / "plu060.bsp").write_bytes(raw)
    pck = TA.pck_text(cat, "pck00011").encode()
    cat["sources"]["pck00011"]["kernel"].update(bytes=len(pck), sha256=hashlib.sha256(pck).hexdigest())
    (folder / "pck00011.tpc").write_bytes(pck)
    return cat


def date_segments(which=(999, 901), dates=range(len(INSTANTS))) -> list:
    """One exact straight-line record (one day) per body and instant: Horizons 999@9 and 901@9."""
    return [line_segment(n, 9, et_of(INSTANTS[i][1]), *hv(f"{n}@9", i)) for i in dates for n in which]


def circle_segments(center_et: float, days: float = 5.0, step_d: float = 0.5, deg: int = 13) -> list:
    """Charon on a circle around 9 with period 6.3872 d over +-``days`` around ``center_et``, Pluto opposite it with the
    plu060 mass ratio (test geometry, not an ephemeris), as Chebyshev records like the real file's."""
    rc, vc = hv("901@9", 2)
    e1, r = rc / np.linalg.norm(rc), float(np.linalg.norm(rc))
    e2 = vc - e1 * float(vc @ e1)
    e2 /= np.linalg.norm(e2)
    w = 2.0 * math.pi / (6.3872 * DAY)
    ratio = 106.1011388236118 / 869.3261226311508  # GM Charon / GM Pluto (plu060.cmt)

    def charon(t):
        a = w * (t - center_et)
        return r * (np.outer(np.cos(a), e1) + np.outer(np.sin(a), e2))

    start, step, n = center_et - days * DAY, step_d * DAY, int(round(2 * days / step_d))
    x = np.cos(np.pi * (np.arange(64) + 0.5) / 64)
    segs = {999: [], 901: []}
    for j in range(n):
        mid = start + (j + 0.5) * step
        c = charon(mid + x * step / 2)
        for target, xyz in ((901, c), (999, -ratio * c)):
            segs[target].append(np.stack([np.polynomial.chebyshev.chebfit(x, xyz[:, m], deg) for m in range(3)]))
    return [cheb_segment(t, 9, recs, start, step) for t, recs in segs.items()], charon


def open_ext(folder: Path, cat: dict, stub: StubProvider) -> ExtendedSky:
    return ExtendedSky(folder, SimpleNamespace(spk=BaseSpk(stub), kernel_dir=folder), TA.cat_bytes(cat),
                       TA.synced(cat), bodies=D.PLUTO_SYSTEM)


def source_with(folder: Path, cat: dict, satellites: bool = False) -> D.SkySource:
    stub = StubProvider()
    sat = D.SatelliteSource(TS.FakeExt(stub), D.SAT_OPEN) if satellites else D.SatelliteSource()
    return D.SkySource(stub, satellites=sat, pluto=D.PlutoSource(open_ext(folder, cat, stub), D.SAT_OPEN))


def at(src: D.SkySource, i: int) -> tuple[ExploreSession, float]:
    """The page at check instant ``i`` (scene time of that TDB instant from 1 January of its year)."""
    label, jd = INSTANTS[i]
    ses = ExploreSession(week=0, source=src, start_year=int(label[:4]))
    return ses, et_of(jd) - ses.scene.epoch_et


def drawn(ses: ExploreSession, t: float) -> set[str]:
    return {k for k in ses.scene.bodies if ses.scene.drawn(k, t)}


@pytest.fixture
def dates(tmp_path):
    cat = plu_files(tmp_path, date_segments())
    src = source_with(tmp_path, cat)
    yield SimpleNamespace(dir=tmp_path, cat=cat, src=src)
    D.release_source(src)


# ------------------------------------------------------------------------------------------- switch, default off
def test_switch_is_off_by_default_and_every_other_state_is_named(monkeypatch, tmp_path):
    monkeypatch.delenv(D.ENV_PLUTO, raising=False)
    monkeypatch.delenv(D.ENV_PLUTO_DIR, raising=False)
    assert D.PLUTO_DEFAULT_ON is False and not D.pluto_switch()
    assert D.open_pluto(StubProvider()).state == D.SAT_OFF
    for off in ("0", "off", "  "):
        monkeypatch.setenv(D.ENV_PLUTO, off)
        assert D.open_pluto(StubProvider()).state == D.SAT_OFF
    monkeypatch.setenv(D.ENV_PLUTO, "1")
    assert D.open_pluto(None).state == D.SAT_NO_BASE
    assert D.open_pluto(StubProvider()).state == D.SAT_NO_DIR
    monkeypatch.setenv(D.ENV_PLUTO_DIR, " ")
    assert D.open_pluto(StubProvider()).state == D.SAT_NO_DIR
    monkeypatch.setenv(D.ENV_PLUTO_DIR, str(tmp_path))
    s = D.open_pluto(StubProvider())  # the stub has no DE440 barycentre 9: refused by name, never an exception
    assert s.state == D.SAT_FAILED and s.sky is None and str(tmp_path) not in s.reason()
    for st in (D.SAT_OFF, D.SAT_NO_BASE, D.SAT_NO_DIR, D.SAT_FAILED):
        assert "그리지 않음" in D.PLU_STATE_KO[st] and "명왕성·카론" in D.PLU_STATE_KO[st]


def test_off_the_page_never_loads_the_adapter_and_the_counts_stay_10_and_29():
    code = ("import sys; from engine1_sky_stub import StubProvider;"
            "from game.engine1.adapters import dated_sky as D; from game.engine1.session import ExploreSession;"
            "s = D.load_source(None); assert s.pluto.state == D.SAT_OFF and s.pluto.sky is None;"
            "t = ExploreSession(week=0, source=D.SkySource(StubProvider()), start_year=2035);"
            "assert len(t.scene.bodies) == 10 and t.scene.pluto_system() == [] and len(t.unsupported()) == 32;"
            "assert 'game.sky.ext_provider' not in sys.modules and 'game.sky.spk_ext' not in sys.modules;"
            "import test_engine1_satellites as TS; u = ExploreSession(week=0, source=TS.source(), start_year=2035);"
            "assert len(u.scene.bodies) == 29 and 'pluto' not in u.scene.bodies and len(u.unsupported()) == 13;"
            "r = u.sky_report(); assert '명왕성·카론 실제 위치' not in r and D.ENV_PLUTO not in r and 'plu060' not in r;"
            "assert D.pluto_file_lines(D.PlutoSource()) == [] and u._moon_report(pluto=True) == [];"
            "assert '실제 위치 지원 29개' in r and '카이퍼대·산란원반: 명왕성, 카론, 하우메아, 마케마케, 에리스' in r")
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARTHTOSPACE_SKY")}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=180,
                       env=dict(env, PYTHONPATH=f"{ROOT}{os.pathsep}{ROOT / 'tests'}", QT_QPA_PLATFORM="offscreen"))
    assert r.returncode == 0, r.stderr[-2000:]


def test_the_shipped_catalogue_never_takes_a_synthetic_file_for_plu060(tmp_path):
    (tmp_path / "plu060.bsp").write_bytes(spk_bytes(date_segments()))
    stub = StubProvider()
    plu = D.open_pluto(SimpleNamespace(spk=BaseSpk(stub), kernel_dir=tmp_path), on=True, folder=tmp_path)
    try:
        assert plu.state == D.SAT_OPEN and plu.sky.files["plu060.bsp"].status == "rejected"
        assert set(plu.sky.bodies) == set(D.PLUTO_SYSTEM)  # never a file or body of the other 30
        src = D.SkySource(stub, pluto=plu)
        ses, t = at(src, 2)
        assert drawn(ses, t) == set(ses.scene.bodies) - {"pluto", "charon"} and len(ses.scene.bodies) == 12
        assert ses.scene.moon_reason("pluto", t) == ses.scene.moon_reason("charon", t) == D.PLU_REASON_KO["file_rejected"]
        assert "plu060.bsp — 검사 실패" in ses.sky_report() and "위성 커널" not in "".join(ses._moon_report(pluto=True))
    finally:
        D.release_source(D.SkySource(None, pluto=plu))


# ------------------------------------------------------------------------------- 9 / 999 / 901 on the four dates
@pytest.mark.parametrize("i", range(len(INSTANTS)))
def test_three_points_kept_apart_and_equal_to_horizons(dates, i):
    ses, t = at(dates.src, i)
    s = ses.scene.sky(t)
    label, jd = INSTANTS[i]
    assert s.snap.et_tdb_s == et_of(jd) and s.snap.iso_tdb.startswith(label[:10] + "T" + label[11:16])
    assert drawn(ses, t) == set(ses.scene.bodies) and len(ses.scene.bodies) == 12
    p, c = s.ext["pluto"], s.ext["charon"]
    bary = BaseSpk(None).state(9, 0, et_of(jd))[0]
    hp, hc, hcp = hv("999@9", i)[0], hv("901@9", i)[0], hv("901@999", i)[0]
    assert (p.naif_id, p.center_naif_id, p.parent_id) == (999, 9, "sun")
    assert (c.naif_id, c.center_naif_id, c.parent_id) == (901, 9, "pluto")
    assert np.max(np.abs(p.offset_from_center_km - hp)) < TOL_KM and np.max(np.abs(c.offset_from_center_km - hc)) < TOL_KM
    assert np.max(np.abs(p.position_km - (bary + hp))) < TOL_KM and np.max(np.abs(c.position_km - (bary + hc))) < TOL_KM
    assert np.max(np.abs(c.offset_from_parent_km - hcp)) < TOL_KM  # Charon from Pluto's own centre (999), not from 9
    assert np.array_equal(s.pos["pluto"], engine_world_m(p.position_km))
    assert np.array_equal(s.pos["charon"], engine_world_m(c.position_km))
    # three different points: barycentre about 2,100 km from Pluto, 17,500 km from Charon; Charon 19,600 km from Pluto
    assert 2_000 < np.linalg.norm(hp) < 2_300 and 17_300 < np.linalg.norm(hc) < 17_600
    assert 19_500 < np.linalg.norm(c.offset_from_parent_km) < 19_700
    sun = ses.scene.position("sun", t) / 1000.0
    assert np.allclose(p.offset_from_parent_km, p.position_km - BaseSpk(StubProvider()).state(10, 0, et_of(jd))[0])
    assert np.linalg.norm(s.pos["pluto"] / 1000.0 - sun) > 4.0e9  # around the Sun, not drawn at the barycentre's parent
    for k, st in (("pluto", p), ("charon", c)):
        assert st.position_evidence == SC.position_evidence(next(b for b in CAT["bodies"] if b["body_id"] == k),
                                                            st.day_tdb) == "predicted"
        assert st.rotation_evidence == "approximate" and st.rotation_source == "pck00011.tpc" and k in s.rot


def test_horizons_closure_is_reported_apart_from_the_comparison_tolerance():
    """Horizons' own Charon/Pluto consistency (901@9 - 999@9 vs 901@999), a property of the fixture: about 1e-11 km,
    six orders below TOL_KM. It is a fact about the reference, not the tolerance any comparison uses."""
    closure = [float(np.linalg.norm(hv("901@9", i)[0] - hv("999@9", i)[0] - hv("901@999", i)[0]))
               for i in range(len(INSTANTS))]
    assert max(closure) < 1.0e-9 < TOL_KM
    for key in ("999@9", "901@9", "901@999"):
        assert "plu060_merged" in H["vectors"][key]["header"][0]


# --------------------------------------------------------------------------- position, rotation, orbit, radius
def test_spin_and_orbit_period_are_separate_information(tmp_path):
    cat = copy.deepcopy(CAT)
    for b in cat["bodies"]:
        if b["body_id"] == "charon":
            b["rotation"]["prime_meridian"][1] = 100.0  # a spin rate that is not Charon's: the orbit must not follow
    cat = plu_files(tmp_path, date_segments(), cat)
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        sc = ses.scene
        assert sc.spin_rate_deg_day("charon") == 100.0 and sc.spin_rate_deg_day("pluto") == 56.3625225
        assert sc.bodies["charon"].orbit.period_s == 6.3872 * DAY and sc.bodies["pluto"].orbit.period_s == 90560.0 * DAY
        assert sc.bodies["charon"].orbit.a_m == 0.0 == sc.bodies["pluto"].orbit.a_m  # no presentation circle
        assert (sc.bodies["pluto"].kind, sc.bodies["charon"].kind) == ("planet", "satellite")
        assert (sc.bodies["pluto"].orbit_parent, sc.bodies["charon"].orbit_parent) == ("sun", "pluto")
        # physical radii (pck00011), never the overview's compressed size
        assert sc.bodies["pluto"].radius_m == 1188.3e3 and sc.bodies["charon"].radius_m == 606.0e3
    finally:
        D.release_source(src)


def test_light_is_the_sun_alone_and_the_body_view_uses_the_physical_radius(dates):
    ses, t = at(dates.src, 2)
    ses.hour = t / 3600.0
    ses.reset_path([View(BODY, "pluto")])
    fr = ses.frame(0.0, 320, 200)
    got = {b.id: b for b in fr.bodies}
    assert {"pluto", "charon"} <= set(got) and got["pluto"].radius_m == 1188.3e3
    au = float(np.linalg.norm(ses.scene.position("pluto", t) - ses.scene.position("sun", t))) / 1.495978707e11
    assert abs(got["pluto"].sun_intensity - 1.0 / au**2) < 1e-3 / au**2  # inverse square from the Sun, nothing else


def test_charon_path_comes_from_the_file_and_pluto_has_no_line_where_the_file_ends(tmp_path):
    et0 = et_of(INSTANTS[2][1])
    segs, charon = circle_segments(et0)
    cat = plu_files(tmp_path, segs)
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        s = ses.scene.sky(t)
        path = ses.scene.guide_orbit("charon", t)
        assert len(path) == D.GUIDE_N + 2  # every sample plus the body's own place
        here = s.pos["charon"] - s.pos["pluto"]
        assert any(np.array_equal(p, here) for p in path)
        r = np.linalg.norm(engine_world_m(charon(np.array([et0]))[0] * (1.0 + 106.1011388236118 / 869.3261226311508)))
        assert np.allclose(np.linalg.norm(path, axis=1), r, rtol=1e-6)
        assert ses.scene.guide_orbit("pluto", t).shape == (0, 3)  # 248 years are not in a 10-day file: no line
    finally:
        D.release_source(src)


# --------------------------------------------------------------------------------------- honest states per body
def test_missing_file_draws_neither_and_says_so(tmp_path):
    cat = plu_files(tmp_path, date_segments())
    (tmp_path / "plu060.bsp").unlink()
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        assert src.pluto.sky.files["plu060.bsp"].status == "missing"
        assert drawn(ses, t) == set(ses.scene.bodies) - {"pluto", "charon"} and len(ses.unsupported()) == 32
        for k in D.PLUTO_SYSTEM:
            assert ses.scene.moon_reason(k, t) == "plu060 파일 없음"
        text = ses.sky_report()
        assert "명왕성: 그리지 않음 · plu060 파일 없음" in text and "실제 위치 지원 10개" in text
    finally:
        D.release_source(src)


def test_damaged_file_is_rejected_for_both(tmp_path):
    cat = plu_files(tmp_path, date_segments())
    raw = bytearray((tmp_path / "plu060.bsp").read_bytes())
    raw[-100] ^= 0xFF  # the catalogue copy keeps the good file's MD5
    (tmp_path / "plu060.bsp").write_bytes(bytes(raw))
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        assert src.pluto.sky.files["plu060.bsp"].status == "rejected"
        assert drawn(ses, t) == set(ses.scene.bodies) - {"pluto", "charon"}
        assert ses.scene.moon_reason("charon", t) == D.PLU_REASON_KO["file_rejected"]
    finally:
        D.release_source(src)


def test_a_date_the_file_does_not_cover_is_named_and_never_bridged(tmp_path):
    cat = plu_files(tmp_path, date_segments(dates=(0, 1)))  # 1836 and 1957 only
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 1)
        assert {"pluto", "charon"} <= drawn(ses, t)
        ses, t = at(src, 2)
        assert not {"pluto", "charon"} & drawn(ses, t)
        assert ses.scene.moon_reason("pluto", t) == D.PLU_REASON_KO["outside_file"]
        assert ses.scene.guide_orbit("charon", t).shape == (0, 3)
    finally:
        D.release_source(src)


@pytest.mark.parametrize("which", [(999,), (901,)])
def test_a_file_without_one_of_the_two_bodies_is_rejected_whole(tmp_path, which):
    cat = plu_files(tmp_path, date_segments(which=which))
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        assert src.pluto.sky.files["plu060.bsp"].status == "rejected"
        assert not {"pluto", "charon"} & drawn(ses, t)
    finally:
        D.release_source(src)


def test_charon_missing_at_a_date_draws_pluto_alone(tmp_path):
    cat = plu_files(tmp_path, date_segments(which=(999,)) + date_segments(which=(901,), dates=(0, 1)))
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        assert "pluto" in drawn(ses, t) and "charon" not in drawn(ses, t)
        assert ses.scene.moon_reason("charon", t) == D.PLU_REASON_KO["outside_file"]
        assert ses.drawn_moons() == ["명왕성"] and len(ses.unsupported()) == 31
    finally:
        D.release_source(src)


def test_pluto_missing_at_a_date_draws_neither_as_charon_is_reached_through_pluto(tmp_path):
    cat = plu_files(tmp_path, date_segments(which=(901,)) + date_segments(which=(999,), dates=(0, 1)))
    src = source_with(tmp_path, cat)
    try:
        ses, t = at(src, 2)
        s = ses.scene.sky(t)
        assert s.ext["charon"].position_km is not None and s.ext["charon"].offset_from_parent_km is None
        assert not {"pluto", "charon"} & drawn(ses, t)
        assert ses.scene.moon_reason("charon", t) == D.PARENT_MISSING_KO
        assert np.array_equal(ses.scene.position("charon", t), ses.scene.position("sun", t))  # parked, never drawn
    finally:
        D.release_source(src)


def test_a_read_error_is_a_named_state_and_never_stops_the_page(dates):
    sky = dates.src.pluto.sky
    real = sky.body_state

    def broken(k, et):
        if k == "charon":
            raise RuntimeError("damaged segment")
        return real(k, et)

    sky.body_state = broken
    ses, t = at(dates.src, 2)
    assert "pluto" in drawn(ses, t) and "charon" not in drawn(ses, t)
    assert ses.scene.moon_reason("charon", t) == D.REASON_KO["unexpected"]
    ses.sky_report()


def test_load_source_drops_plu060_when_it_changed_during_the_check(tmp_path, monkeypatch):
    """load_source's own path (switch, folder, file ids): a plu060 accepted and then changed before the load ended is
    not used, and the page says so; the base sky stays."""
    import game.sky.ext_provider as EP

    cat = plu_files(tmp_path, date_segments())
    stub = StubProvider()
    real_cls = EP.ExtendedSky

    def checked_then_changed(folder, provider, control=None, bodies=None):
        sky = real_cls(folder, SimpleNamespace(spk=BaseSpk(stub), kernel_dir=tmp_path), TA.cat_bytes(cat),
                       TA.synced(cat), bodies=bodies, control=control)
        assert sky.files["plu060.bsp"].status == "ok"
        with (Path(folder) / "plu060.bsp").open("ab") as f:  # rewritten after the check, before the load ends
            f.write(b"\0" * 1024)
        return sky

    monkeypatch.setattr(EP, "ExtendedSky", checked_then_changed)
    monkeypatch.setattr(D, "open_sky", lambda kernel_dir, control=None: (stub, None))
    src = D.load_source(tmp_path, satellites=False, pluto=True, pluto_dir=tmp_path)
    try:
        assert src.provider is stub and src.pluto.state == D.SAT_FAILED and src.pluto.sky is None
        assert "확인하는 동안 파일이 바뀜" in src.pluto.reason()
        assert any(p.name == "plu060.bsp" for p, _i in src.files)
        ses, t = at(src, 2)
        assert len(ses.scene.bodies) == 10 and "확인하는 동안 파일이 바뀜" in ses.sky_report()
    finally:
        D.release_source(src)


def test_release_closes_plu060_and_is_safe_twice(dates):
    assert dates.src.pluto.sky._spk
    D.release_source(dates.src)
    D.release_source(dates.src)
    assert not dates.src.pluto.sky._spk


# ------------------------------------------------------------------------------------ the page: 31, text, facts
def test_with_the_19_moons_the_dated_sky_has_31_and_the_page_says_where_each_comes_from(tmp_path):
    cat = plu_files(tmp_path, date_segments())
    src = source_with(tmp_path, cat, satellites=True)
    try:
        ses, t = at(src, 2)
        assert t == 0.0 and len(ses.scene.bodies) == 31 and drawn(ses, t) == set(ses.scene.bodies)
        assert ses.scene.moons() == list(D.SATELLITES) and ses.scene.pluto_system() == ["pluto", "charon"]
        assert len(ses.unsupported()) == 11 and "명왕성" not in ses.unsupported()
        text = ses.sky_report()
        assert "실제 위치 지원 31개" in text and "실제 위치 미구현 11개" in text
        assert "명왕성·카론 실제 위치(시험): 켜짐" in text and "plu060.bsp — 정상" in text
        assert "카이퍼대·산란원반: 하우메아, 마케마케, 에리스" in text
        for line in D.PLUTO_LIMITS_KO:
            assert line in text
        assert "카론: 위치 출처: plu060.bsp: 901 wrt 9 (plu060) + de440.bsp: 9 wrt 0" in text
        assert "명왕성 본체(999)에서 19,594.2 km" in text
        ses.reset_path([View(BODY, "pluto")])
        facts = ses.facts()
        assert facts[0].startswith("자전 6.387일 · 자전축(오른손 방향)이 황도 북극에서 112.8° · 황도 기준 역행")
        assert "IAU 근사 자전" in facts[1] and "계 질량중심(9)에서 2,131.4 km" in facts
        ses.reset_path([View(BODY, "pluto"), View(BODY, "charon")])
        assert ses.nav.current == View(BODY, "charon") and any("명왕성 본체(999)에서" in f for f in ses.facts())
    finally:
        D.release_source(src)


def test_the_page_never_changes_the_week_or_the_scene_of_the_ten(dates):
    ses, t = at(dates.src, 2)
    base = ExploreSession(week=0, source=D.SkySource(dates.src.provider), start_year=2035)
    for k in base.scene.bodies:
        assert np.array_equal(ses.scene.position(k, t), base.scene.position(k, t))
        assert np.array_equal(ses.scene.body_rotation(k, t), base.scene.body_rotation(k, t))
    assert ses.week == 0 and ses.start_year == 2035


# ------------------------------------------------------------------------------- the official file (skipped in CI)
KDIR, PDIR = os.environ.get("EARTHTOSPACE_SKY_KERNEL_DIR", ""), os.environ.get("ETS_TEST_SKY_PLUTO_DIR", "")
SDIR = os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")
real = pytest.mark.skipif(not (KDIR and PDIR), reason="the official plu060.bsp and DE440 are not in the repository: "
                          "Pluto and Charon on the real file are NOT checked here (NOT_RUN)")


@pytest.fixture(scope="module")
def real_src():
    s = D.load_source(KDIR, satellites=bool(SDIR), satellite_dir=SDIR or None, pluto=True, pluto_dir=PDIR)
    yield s
    D.release_source(s)


@real
def test_real_plu060_is_checked_and_opens_only_the_two_bodies(real_src):
    assert real_src.provider is not None and real_src.pluto.state == D.SAT_OPEN
    assert real_src.pluto.sky.files["plu060.bsp"].status == "ok" and set(real_src.pluto.sky.bodies) == set(D.PLUTO_SYSTEM)


@real
@pytest.mark.parametrize("i", range(len(INSTANTS)))
def test_real_plu060_equals_horizons_on_the_four_dates(real_src, i):
    ses, t = at(real_src, i)
    s = ses.scene.sky(t)
    p, c = s.ext["pluto"], s.ext["charon"]
    assert np.max(np.abs(p.offset_from_center_km - hv("999@9", i)[0])) < TOL_KM
    assert np.max(np.abs(c.offset_from_center_km - hv("901@9", i)[0])) < TOL_KM
    assert np.max(np.abs(c.offset_from_parent_km - hv("901@999", i)[0])) < TOL_KM
    bary = real_src.provider.spk.state(9, 0, et_of(INSTANTS[i][1]))[0]
    assert np.array_equal(p.position_km, bary + p.offset_from_center_km)
    assert len(ses.scene.bodies) == (31 if SDIR else 12) and drawn(ses, t) == set(ses.scene.bodies)
    assert len(ses.scene.guide_orbit("pluto", t)) == D.GUIDE_N + 2 and len(ses.scene.guide_orbit("charon", t)) == D.GUIDE_N + 2


def test_check_instants_are_the_requested_tdb_dates():
    want = [(1836, 1, 1.5), (1957, 10, 4.0), (2035, 1, 1.0), (2100, 12, 31.0)]
    assert [et_of(jd) for _l, jd in INSTANTS] == [et_from_tdb_calendar(*w) for w in want]
