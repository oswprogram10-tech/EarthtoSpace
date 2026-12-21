"""Dated sky checks against the real NAIF/JPL kernels. Skipped unless EARTHTOSPACE_SKY_KERNEL_DIR points at them.

The kernels are not in git (assets/sky/kernel_manifest.json). SPICE comparisons additionally need ``spiceypy``
(dev/test oracle only, never a game dependency) and skip without it.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from game.sky import contract as C
from game.sky.provider import BODIES, ENV_KERNEL_DIR, SkyProvider, SkyRangeError
from game.sky.timescale import (DELTET_EB, DELTET_K, DELTET_M0, DELTET_M1, instant_from_et, instant_from_game_week,
                                instant_from_tdb_calendar, instant_from_tt_calendar, last_week_on_or_before,
                                week_of_hud_label)

ROOT = Path(__file__).resolve().parents[1]
KDIR = os.environ.get(ENV_KERNEL_DIR)
pytestmark = pytest.mark.skipif(not KDIR or not Path(KDIR, "de440.bsp").is_file(),
                                reason=f"{ENV_KERNEL_DIR} not set: NAIF/JPL kernels are not in the repository")
HZ_KEYS = {"10": "sun", "199": "mercury", "299": "venus", "399": "earth", "301": "moon", "3": "emb",
           "4": "mars_bary", "5": "jupiter_bary", "6": "saturn_bary", "7": "uranus_bary", "8": "neptune_bary"}


@pytest.fixture(scope="module")
def pv():
    return SkyProvider(KDIR)


@pytest.fixture(scope="module")
def spice():
    sp = pytest.importorskip("spiceypy")
    for f in ("naif0012.tls", "pck00011.tpc", "de440.bsp", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf"):
        sp.furnsh(str(Path(KDIR, f)))
    yield sp
    sp.kclear()


def _ets(n=150):
    return np.linspace(instant_from_game_week(1836, 0).et, instant_from_tdb_calendar(2100, 12, 31.99).et, n)


def test_de440_covers_1836_to_2100(pv):
    lo, hi = pv.spk.coverage(10, 0)
    assert lo < instant_from_game_week(1836, 0).et and hi > instant_from_tdb_calendar(2100, 12, 31.99).et
    assert pv.spk.pairs() == [(1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0), (7, 0), (8, 0), (9, 0), (10, 0),
                              (199, 1), (299, 2), (301, 3), (399, 3)]
    # DE440 carries no Mars..Neptune planet-centre segment: those bodies use their system barycentre
    for b in ("mars", "jupiter", "saturn", "uranus", "neptune"):
        assert BODIES[b].center_kind == C.CENTER_BARYCENTER
        assert (BODIES[b].naif_id, BODIES[b].spk_id) not in pv.spk.pairs()


def test_lsk_constants_match_kernel():
    from game.sky.naif_text import load_text_kernel

    d = load_text_kernel(Path(KDIR, "naif0012.tls"))
    assert d["DELTET/K"] == [DELTET_K] and d["DELTET/EB"] == [DELTET_EB]
    assert d["DELTET/M"] == [DELTET_M0, DELTET_M1]


def test_matches_horizons_fixture(pv):
    doc = json.loads((ROOT / "tests" / "data" / "sky" / "horizons_vectors.json").read_text(encoding="utf-8"))
    for tgt, rows in doc["ssb_states"].items():
        by_jd = {r[0]: r for r in rows}  # Horizons returns a time list sorted by time
        assert len(by_jd) == len(doc["instants"])
        for ins in doc["instants"]:
            r = by_jd[ins["jd_tdb"]]
            p, v = pv.state(HZ_KEYS[tgt], ins["et_tdb_s"])
            # Horizons uses DE441 (we use DE440); exact JD .5 time list, km. Bound: 0.05 km = 50 m
            assert np.linalg.norm(p - np.array(r[1:4])) < 0.05, (tgt, ins["label"])
            assert np.linalg.norm(v - np.array(r[4:7])) < 1e-6, (tgt, ins["label"])
    rel = {r[0]: r for r in doc["relative_states"]["301@399"]}
    for ins in doc["instants"]:
        r = rel[ins["jd_tdb"]]
        p, _ = pv.state("moon", ins["et_tdb_s"], "earth")
        assert np.linalg.norm(p - np.array(r[1:4])) * 1000.0 < 50.0, ins["label"]  # metres; Codex max 21.57 m


def test_spk_reader_matches_spice(pv, spice):
    for et in _ets():
        for key, b in BODIES.items():
            s, _ = spice.spkgeo(b.spk_id, float(et), "J2000", 0)
            p, v = pv.state(key, float(et))
            assert np.abs(p - s[:3]).max() < 1e-5
            assert np.abs(v - s[3:]).max() < 1e-10


def test_iau_frames_match_spice(pv, spice):
    for et in _ets(60):
        for key in BODIES:
            if key in ("earth", "moon"):
                continue
            assert np.abs(pv.icrf_to_body(key, float(et)) - spice.pxform("J2000", f"IAU_{key.upper()}", float(et))).max() < 1e-9
        pt = pv.with_earth_policy("iau_tdb")
        assert np.abs(pt.icrf_to_body("earth", float(et)) - spice.pxform("J2000", "IAU_EARTH", float(et))).max() < 1e-9


def test_moon_me_frame_and_libration_match_spice(pv, spice):
    for et in _ets(60):
        assert np.abs(pv.icrf_to_body("moon", float(et)) - spice.pxform("J2000", "MOON_ME_DE440_ME421", float(et))).max() < 1e-10
    lons, lats = [], []
    for k in range(0, 4 * 366):
        t = instant_from_et(instant_from_tt_calendar(2035, 1, 1.0).et + 21600.0 * k)  # every 6 h through 2035
        lon, lat = pv.moon_libration(t)
        pt, _, _ = spice.subpnt("INTERCEPT/ELLIPSOID", "MOON", t.et, "MOON_ME_DE440_ME421", "NONE", "EARTH")
        _, slon, slat = spice.reclat(pt)
        assert abs(lon - math.degrees(slon)) < 1e-7 and abs(lat - math.degrees(slat)) < 1e-7
        lons.append(lon)
        lats.append(lat)
    assert 6.5 < max(lons) < 8.5 and -8.5 < min(lons) < -6.5  # optical libration in longitude ~ +-7.9 deg
    assert 6.0 < max(lats) < 7.5 and -7.5 < min(lats) < -6.0  # in latitude ~ +-6.9 deg


def test_earth_policy_vs_itrf93(pv, spice):
    """Report-level bound in the measured-EOP era only (1962-2010); later years are ΔT forecasts."""
    if not Path(KDIR, "earth_1962_260806_2126_combined.bpc").is_file():
        pytest.skip("ITRF93 comparison kernel not present")
    spice.furnsh(str(Path(KDIR, "earth_1962_260806_2126_combined.bpc")))
    spice.furnsh(str(Path(KDIR, "earth_assoc_itrf93.tf")))
    for y in (1962, 1970, 1980, 1990, 2000, 2010):
        t = instant_from_tt_calendar(y, 7, 1.0)
        r = pv.icrf_to_body("earth", t) @ spice.pxform("J2000", "ITRF93", t.et).T
        assert math.degrees(math.acos(min(1.0, (np.trace(r) - 1) / 2))) < 0.005, y


def test_snapshot_contract(pv):
    t = instant_from_game_week(1957, 40)
    snap = pv.snapshot(t)
    assert set(snap.bodies) == set(BODIES)
    assert snap.frame == "ICRF" and snap.origin == "SSB" and snap.time_scale == "TDB"
    sun = snap.bodies["sun"]
    assert sun.emissive and sun.irradiance_w_m2 is None
    for k, b in snap.bodies.items():
        assert b.position_km.dtype == np.float64 and b.icrf_to_body.shape == (3, 3)
        if k == "sun":
            continue
        d = sun.position_km - b.position_km
        assert np.allclose(b.sun_direction, d / np.linalg.norm(d), atol=1e-15)
        assert b.irradiance_w_m2 == pytest.approx(1361.0 * (C.AU_KM / np.linalg.norm(d)) ** 2)
    e = snap.bodies["earth"]
    assert 1300 < e.irradiance_w_m2 < 1420
    assert snap.bodies["saturn"].flattening == pytest.approx((60268.0 - 54364.0) / 60268.0)
    assert snap.bodies["jupiter"].center_offset_bound_km == 221.0


def test_trajectory_uses_the_same_dated_data(pv):
    times = [instant_from_game_week(2035, w) for w in range(0, 104, 13)]
    tr = pv.trajectory("mars", "sun", times)
    for row, t in zip(tr, times):
        assert np.array_equal(row, pv.state("mars", t, "sun")[0])
    r = np.linalg.norm(tr, axis=1) / C.AU_KM
    assert 1.38 < r.min() and r.max() < 1.67  # Mars perihelion/aphelion


def test_range_errors(pv):
    with pytest.raises(SkyRangeError):
        pv.state("earth", instant_from_tdb_calendar(1835, 12, 31.0, check_range=False))
    with pytest.raises(SkyRangeError):
        pv.state("earth", instant_from_tdb_calendar(2101, 1, 1.0, check_range=False))


def test_same_elapsed_weeks_differ_across_start_years(pv):
    def lon(b, t):
        p = C.ICRF_TO_ECLIPJ2000 @ pv.state(b, t, "sun")[0]
        return math.degrees(math.atan2(p[1], p[0])) % 360.0

    def sep(a, b):
        return abs((a - b + 180.0) % 360.0 - 180.0)

    for w in (0, 26, 260):
        ts = [instant_from_game_week(s, w) for s in (1836, 1957, 2035)]
        for i, j in ((0, 1), (0, 2), (1, 2)):
            assert sep(lon("jupiter", ts[i]), lon("jupiter", ts[j])) > 10.0, w
            assert sep(lon("saturn", ts[i]), lon("saturn", ts[j])) > 10.0, w


def test_end_of_2100(pv):
    for start, day in ((1836, 31), (1957, 28), (2035, 27)):
        snap = pv.snapshot(instant_from_game_week(start, last_week_on_or_before(start, 2100, 12, 31.0)))
        assert snap.iso_tdb.startswith(f"2100-12-{day}")
    assert pv.snapshot(instant_from_game_week(2035, week_of_hud_label(2035, 2100, 1))).iso_tdb.startswith("2099-10-12")
