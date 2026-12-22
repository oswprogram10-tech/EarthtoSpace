"""Dated sky (game/sky) checks that need no kernel files and no network (they run in CI).

Kernel-dependent checks (DE440 vs SPICE/Horizons) are in tests/test_sky_kernels.py and skip without kernels.
"""

from __future__ import annotations

import json
import math
import socket
import struct
from pathlib import Path

import numpy as np
import pytest

from game.sky import contract as C
from game.sky.daf import BinaryPck, DafError, SpkKernel
from game.sky.naif_text import parse_text_kernel
from game.sky.orientation import ARCSEC, IauModel, earth_gmst_matrix, tk_matrix
from game.sky.provider import ENV_KERNEL_DIR, SkyDataUnavailable, SkyProvider, SkyRangeError, resolve_kernel_dir
from game.sky.timescale import (RANGE_END_ET, RANGE_START_ET, TimeRangeError, calendar_from_jd, delta_t_seconds,
                                et_from_tdb_calendar, et_from_tt, instant_from_et, instant_from_game_week,
                                instant_from_tdb_calendar, instant_from_tt_calendar, jd_from_calendar,
                                last_week_on_or_before, tdb_minus_tt, tt_from_et, week_of_hud_label)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "data" / "sky" / "horizons_vectors.json"


# ---------------------------------------------------------------------------------------------- time scales
def test_julian_dates():
    assert jd_from_calendar(2000, 1, 1.5) == 2451545.0  # J2000.0
    assert jd_from_calendar(2035, 1, 1.0) == 2464328.5
    assert jd_from_calendar(1836, 1, 1.0) == 2391644.5
    assert jd_from_calendar(1957, 10, 4.0) == 2436115.5  # Sputnik 1 launch date (0h)
    for jd in (2391644.5, 2436115.5, 2464328.5, 2488433.5):
        y, m, d = calendar_from_jd(jd)
        assert jd_from_calendar(y, m, d) == jd


def test_tdb_minus_tt_is_small_and_periodic():
    vals = [tdb_minus_tt(s) for s in np.linspace(-5.2e9, 3.2e9, 5000)]
    assert max(abs(v) for v in vals) < 1.7e-3
    assert max(vals) > 1.6e-3 and min(vals) < -1.6e-3
    for tt in (-5.0e9, 0.0, 3.1e9):
        assert abs(tt_from_et(et_from_tt(tt)) - tt) < 1e-9


def test_delta_t_polynomial_values():
    # Espenak & Meeus table values at the segment anchors (source formulas in game/sky/timescale.py).
    assert delta_t_seconds(1800.0) == pytest.approx(13.72)
    assert delta_t_seconds(1900.0) == pytest.approx(-2.79)
    assert delta_t_seconds(1950.0) == pytest.approx(29.07)
    assert delta_t_seconds(2000.0) == pytest.approx(63.86)
    assert 200.0 < delta_t_seconds(2100.9) < 210.0
    with pytest.raises(TimeRangeError):
        delta_t_seconds(1799.0)


def test_game_week_test_reference_is_start_jan1_tdb_plus_whole_weeks():
    """ETS-M5D-CODEX-REFERENCE-SUMMARY: start_year Jan 1 00:00 TDB + 604800 s x week (test reference, not a
    confirmed game policy). No re-anchoring on 1 January."""
    for start in (1836, 1957, 2035):
        i0 = instant_from_game_week(start, 0)
        assert i0.et == et_from_tdb_calendar(start, 1, 1.0)
        assert i0.calendar_tdb == (start, 1, 1.0)
        last = last_week_on_or_before(start, 2100, 12, 31.0)
        ets = [instant_from_game_week(start, w).et for w in range(0, last + 1)]
        steps = np.diff(np.array(ets))
        assert np.all(steps == 604800.0), start  # every step is exactly one week, also across 1 January
        assert instant_from_game_week(start, last).calendar_tdb[0] == 2100


def test_hud_label_2100_w01_from_2035_is_2099_10_12():
    w = week_of_hud_label(2035, 2100, 1)
    assert w == 3380
    assert instant_from_game_week(2035, w).calendar_tdb == (2099, 10, 12.0)
    # the 52-week game year is 364 days: the HUD year runs ahead of the real date
    w1836 = week_of_hud_label(1836, 2100, 52)
    assert instant_from_game_week(1836, w1836).calendar_tdb[0] == 2100
    with pytest.raises(ValueError):
        week_of_hud_label(2035, 2100, 53)


def test_last_week_by_end_of_2100_per_start():
    assert last_week_on_or_before(1836, 2100, 12, 31.0) == 13827
    assert instant_from_game_week(1836, 13827).calendar_tdb == (2100, 12, 31.0)
    assert instant_from_game_week(1957, last_week_on_or_before(1957, 2100, 12, 31.0)).calendar_tdb == (2100, 12, 28.0)
    assert instant_from_game_week(2035, last_week_on_or_before(2035, 2100, 12, 31.0)).calendar_tdb == (2100, 12, 27.0)
    with pytest.raises(TimeRangeError):
        instant_from_game_week(1836, 13827 + 1)  # 2101-01-07 TDB: outside the validated window


def test_preview_hours_are_display_only():
    auth = instant_from_game_week(2035, 10)
    prev = instant_from_game_week(2035, 10, preview_hours=36.0)
    assert prev.et - auth.et == 36 * 3600.0
    assert "display only" in prev.source and "display only" not in auth.source
    with pytest.raises(ValueError):
        instant_from_game_week(2035, 10, preview_hours=168.0)
    with pytest.raises(ValueError):
        instant_from_game_week(2035, 10, preview_hours=-1.0)


def test_tt_tdb_and_delta_t_are_derived_from_the_tdb_instant():
    i = instant_from_tdb_calendar(2035, 1, 1.0)
    assert abs((i.jd_tdb - i.jd_tt) * 86400.0) < 1.7e-3
    assert i.delta_t_s == pytest.approx(81.0, abs=0.1)
    j = instant_from_et(i.et)
    assert j.jd_tt == i.jd_tt and j.delta_t_s == i.delta_t_s


def test_range_limits():
    instant_from_tdb_calendar(1836, 1, 1.0)
    instant_from_tdb_calendar(2100, 12, 31.99)
    instant_from_tt_calendar(2100, 12, 31.99)
    with pytest.raises(TimeRangeError):
        instant_from_tdb_calendar(1835, 12, 31.0)
    with pytest.raises(TimeRangeError):
        instant_from_tdb_calendar(2101, 1, 1.0)
    with pytest.raises(SkyRangeError):
        SkyProvider._et(RANGE_START_ET - 1.0)
    with pytest.raises(SkyRangeError):
        SkyProvider._et(RANGE_END_ET)


# ---------------------------------------------------------------------------------------------- text kernels
def test_text_kernel_parser():
    text = r"""
ignored = ( 1 2 3 )
\begindata
   BODY999_RADII = ( 1.5D3, 2.0E3 3 )
   NAME          = 'O''BRIEN'
   LIST          = ( 1 2 )
   LIST         += ( 3 )
   WHEN          = @2000-JAN-01
\begintext
   BODY999_RADII = ( 9 9 9 )
"""
    d = parse_text_kernel(text)
    assert d["BODY999_RADII"] == [1500.0, 2000.0, 3.0]
    assert d["NAME"] == ["O'BRIEN"]
    assert d["LIST"] == [1.0, 2.0, 3.0]
    assert d["WHEN"] == ["@2000-JAN-01"]
    assert "ignored" not in d


# ---------------------------------------------------------------------------------------------- DAF / SPK
def _write_synthetic_spk(path: Path, coefs: np.ndarray, mid: float, radius: float) -> None:
    """A one-record SPK type-2 file laid out as in the NAIF DAF Required Reading."""
    ncoef = coefs.shape[1]
    rsize = 2 + 3 * ncoef
    data = np.concatenate([[mid, radius], coefs.ravel(), [mid - radius, 2 * radius, rsize, 1]])
    start_word = 3 * 128 + 1
    end_word = start_word + data.size - 1
    rec1 = bytearray(1024)
    rec1[0:8] = b"DAF/SPK "
    rec1[8:16] = struct.pack("<ii", 2, 6)
    rec1[16:76] = b"synthetic".ljust(60)
    rec1[76:88] = struct.pack("<iii", 2, 2, end_word + 1)
    rec1[88:96] = b"LTL-IEEE"
    rec2 = bytearray(1024)
    rec2[0:24] = struct.pack("<ddd", 0.0, 0.0, 1.0)
    rec2[24:40] = struct.pack("<dd", mid - radius, mid + radius)
    rec2[40:64] = struct.pack("<6i", 499, 4, 1, 2, start_word, end_word)
    rec3 = bytearray(b" " * 1024)
    rec3[0:40] = b"SYNTHETIC SEGMENT".ljust(40)
    payload = data.astype("<f8").tobytes()
    payload += b"\0" * (-len(payload) % 1024)
    path.write_bytes(bytes(rec1 + rec2 + rec3) + payload)


def test_synthetic_spk_type2_roundtrip(tmp_path):
    rng = np.random.default_rng(7)
    coefs = rng.normal(size=(3, 9)) * 1000.0
    mid, radius = 1.0e8, 4.0e5
    f = tmp_path / "synthetic.bsp"
    _write_synthetic_spk(f, coefs, mid, radius)
    k = SpkKernel(f)
    assert k.pairs() == [(499, 4)]
    assert k.coverage(499, 4) == (mid - radius, mid + radius)
    for s in (-1.0, -0.3, 0.0, 0.77, 1.0):
        et = mid + s * radius
        p, v = k.state(499, 4, et)
        expect = np.polynomial.chebyshev.chebval(s, coefs.T)
        dexpect = np.polynomial.chebyshev.chebval(s, np.polynomial.chebyshev.chebder(coefs.T)) / radius
        assert np.allclose(p, expect, rtol=0, atol=1e-9)
        assert np.allclose(v, dexpect, rtol=0, atol=1e-12)
    with pytest.raises(DafError):
        k.state(499, 4, mid + 2 * radius)
    with pytest.raises(DafError):
        BinaryPck(f)  # an SPK is not a binary PCK


def test_non_daf_file_rejected(tmp_path):
    f = tmp_path / "x.bsp"
    f.write_bytes(b"NAIF/DAF" + b"\0" * 2000)
    with pytest.raises(DafError):
        SpkKernel(f)


# ---------------------------------------------------------------------------------------------- orientation
# pck00011.tpc values (NAIF generic_kernels/pck/pck00011.tpc), copied for kernel-free checks.
PCK_SUBSET = {
    "BODY299_POLE_RA": [272.76, 0.0, 0.0], "BODY299_POLE_DEC": [67.16, 0.0, 0.0],
    "BODY299_PM": [160.20, -1.4813688, 0.0], "BODY299_RADII": [6051.8, 6051.8, 6051.8],
    "BODY399_POLE_RA": [0.0, -0.641, 0.0], "BODY399_POLE_DEC": [90.0, -0.557, 0.0],
    "BODY399_PM": [190.147, 360.9856235, 0.0], "BODY399_RADII": [6378.1366, 6378.1366, 6356.7519],
}


def _spin_sense(model: IauModel, et: float = 0.0, dt: float = 600.0) -> float:
    """+1 if the prime meridian turns counter-clockwise about the IAU north pole (prograde), -1 if clockwise."""
    m0, m1 = model.matrix(et), model.matrix(et + dt)
    x0, x1, pole = m0[0], m1[0], m0[2]  # body +X (prime meridian) and +Z (north pole) in ICRF
    return float(np.sign(np.dot(np.cross(x0, x1), pole)))


def test_venus_spins_retrograde():
    venus = IauModel.from_pck(PCK_SUBSET, 299)
    earth = IauModel.from_pck(PCK_SUBSET, 399)
    assert venus.spin_rate_deg_per_day() < 0
    assert 360.0 / abs(venus.spin_rate_deg_per_day()) == pytest.approx(243.018, abs=0.01)  # sidereal days
    for et in (-5.0e9, 0.0, 3.1e9):
        assert _spin_sense(venus, et) == -1.0
        assert _spin_sense(earth, et) == 1.0
    # Venus's IAU north pole points to the ecliptic north side (dec +67 deg) while it spins clockwise about it,
    # i.e. its angular momentum points to ecliptic south.
    pole_ecl = C.ICRF_TO_ECLIPJ2000 @ venus.matrix(0.0)[2]
    assert pole_ecl[2] > 0.99


def test_matrices_are_rotations():
    venus = IauModel.from_pck(PCK_SUBSET, 299)
    for m in (venus.matrix(1.0e9), earth_gmst_matrix(2464328.5, 81.0),
              tk_matrix([67.8526, 78.6944, 0.2785], [3, 2, 1], ARCSEC)):
        assert np.allclose(m @ m.T, np.eye(3), atol=1e-13)
        assert np.linalg.det(m) == pytest.approx(1.0, abs=1e-13)


def test_earth_gmst_spins_once_per_sidereal_day():
    m0 = earth_gmst_matrix(2464328.5, 81.0)
    m1 = earth_gmst_matrix(2464328.5 + 0.99726957, 81.0)  # one sidereal day later
    assert np.abs(m0 - m1).max() < 1e-4


# ---------------------------------------------------------------------------------------------- contract
def test_engine_axis_mapping_is_right_handed_and_matches_engine1():
    from game.engine1.scene import latlon_unit

    p = C.NAIF_TO_ENGINE_AXES
    assert np.linalg.det(p) == pytest.approx(1.0)
    north_ecl_icrf = C.ICRF_TO_ECLIPJ2000.T @ np.array([0.0, 0.0, 1.0])
    assert np.allclose(C.engine_world_m(north_ecl_icrf * 1e-3), [0.0, 1.0, 0.0], atol=1e-15)
    for lat, lon in ((0.0, 0.0), (0.0, 90.0), (90.0, 0.0), (30.0, -45.0)):
        la, lo = math.radians(lat), math.radians(lon)
        naif = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
        assert np.allclose(p @ naif, latlon_unit(lat, lon), atol=1e-15)
    assert np.allclose(C.engine_body_to_world(np.eye(3)) @ C.engine_body_to_world(np.eye(3)).T, np.eye(3))


def test_irradiance_inverse_square():
    assert C.irradiance_w_m2(C.AU_KM) == pytest.approx(1361.0)
    assert C.irradiance_w_m2(5.2 * C.AU_KM) == pytest.approx(1361.0 / 5.2**2)


# ---------------------------------------------------------------------------------------------- no data / no network
def test_missing_kernels_raise_unavailable_without_network(monkeypatch, tmp_path):
    def no_network(*a, **k):
        raise AssertionError("network use attempted")

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.delenv(ENV_KERNEL_DIR, raising=False)
    with pytest.raises(SkyDataUnavailable):
        SkyProvider()
    with pytest.raises(SkyDataUnavailable):
        SkyProvider(tmp_path)
    (tmp_path / "de440.bsp").write_bytes(b"x")
    with pytest.raises(SkyDataUnavailable):
        resolve_kernel_dir(tmp_path)


def test_sky_package_is_independent_of_game_state_and_renderer():
    for f in (ROOT / "game" / "sky").glob("*.py"):
        src = f.read_text(encoding="utf-8")
        for banned in ("game.core", "game.engine1", "game.renderer", "game.ui", "PySide6", "moderngl",
                       "urllib", "requests", "socket", "http.client", "spiceypy"):
            assert f"import {banned}" not in src and f"from {banned}" not in src, (f.name, banned)
    # only the engine 1.0 display adapter uses the dated sky (ETS-M5D-DATED-RENDERER-R1; opt-in, default OFF)
    for f in (ROOT / "game").rglob("*.py"):
        if f.parent.name == "sky" or f == ROOT / "game" / "engine1" / "adapters" / "dated_sky.py":
            continue
        src = f.read_text(encoding="utf-8")
        assert "game.sky" not in src and "from ..sky" not in src, f


def test_no_kernel_files_in_repo_assets():
    banned = {".bsp", ".bpc", ".tpc", ".tls", ".tf", ".bc", ".tm"}
    hits = [p for p in (ROOT / "assets").rglob("*") if p.suffix.lower() in banned]
    assert hits == []
    man = json.loads((ROOT / "assets" / "sky" / "kernel_manifest.json").read_text(encoding="utf-8"))
    assert man["redistribution"] == "NOT_APPROVED"
    req = {e["file"] for e in man["files"] if e["required"]}
    assert req == {"de440.bsp", "pck00011.tpc", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf"}
    for e in man["files"]:
        assert len(e["sha256"]) == 64 and e["bytes"] > 0 and e["url"].startswith("https://")


# ---------------------------------------------------------------------------------------------- real dates, stored fixture
def _fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_fixture_instants_are_game_week_reference_instants():
    d = _fixture()
    assert d["time_reference"].startswith("start_year Jan 1 00:00 TDB + 604800 s")
    for ins in d["instants"]:
        assert ins["et_tdb_s"] == instant_from_game_week(ins["start_year"], ins["week"]).et, ins["label"]
    labels = [i["label"] for i in d["instants"]]
    assert labels[:3] == ["start_1836_w0", "start_1957_w0", "start_2035_w0"]
    assert next(i for i in d["instants"] if i["label"] == "start_2035_hud_2100_W01")["tdb"].startswith("2099-10-12")
    assert d["query_common"]["VEC_CORR"] == "NONE" and d["query_common"]["TIME_TYPE"] == "TDB"
    assert d["query_common"]["REF_SYSTEM"] == "ICRF" and d["query_common"]["OUT_UNITS"] == "KM-S"


def test_same_elapsed_week_gives_a_different_sky_per_start_year():
    """Weeks 0 and 26 of 1836, 1957 and 2035 (same elapsed game time) must not show the same sky."""
    d = _fixture()
    order = [ins["jd_tdb"] for ins in d["instants"]]  # Horizons rows come sorted by time: index by JD
    st = {k: np.array([{r[0]: r for r in v}[jd][1:4] for jd in order]) for k, v in d["ssb_states"].items()}
    ecl = C.ICRF_TO_ECLIPJ2000

    def helio_lon(tgt, i):
        p = ecl @ (st[tgt][i] - st["10"][i])
        return math.degrees(math.atan2(p[1], p[0])) % 360.0

    def elong(i):
        m, s = st["301"][i] - st["399"][i], st["10"][i] - st["399"][i]
        return math.degrees(math.acos(np.dot(m, s) / np.linalg.norm(m) / np.linalg.norm(s)))

    def sep(a, b):
        return abs((a - b + 180.0) % 360.0 - 180.0)

    pairs_w0 = ((0, 1), (0, 2), (1, 2))  # rows 0-2: week 0 of 1836 / 1957 / 2035
    pairs_w26 = ((3, 4), (3, 5), (4, 5))  # rows 3-5: week 26
    for i, j in pairs_w0 + pairs_w26:
        for tgt in ("4", "5", "6"):  # Mars, Jupiter, Saturn barycentres
            assert sep(helio_lon(tgt, i), helio_lon(tgt, j)) > 10.0, (tgt, i, j)
        # Earth at the same calendar date is near the same heliocentric longitude (the calendar is solar)
        assert sep(helio_lon("399", i), helio_lon("399", j)) < 3.0
    for i, j in pairs_w0:
        assert abs(elong(i) - elong(j)) > 10.0  # week 0 Moon phase: 146.8 / 3.5 / 94.8 deg
    # (week 26 Moon elongation of 1957 and 2035 differs by only 8.3 deg: a real coincidence, not checked)


def test_fixture_centre_offsets_are_within_declared_bounds():
    from game.sky.provider import BODIES

    d = _fixture()
    for key, b in BODIES.items():
        if b.center_kind != C.CENTER_BARYCENTER:
            continue
        off = d["centre_offsets"][f"{b.naif_id}-{b.spk_id}"]
        worst = max(x["max_norm_km"] for x in off["dense"])
        worst = max(worst, max(math.sqrt(r[1] ** 2 + r[2] ** 2 + r[3] ** 2) for r in off["at_instants"]))
        assert worst <= b.center_offset_bound_km, (key, worst)
