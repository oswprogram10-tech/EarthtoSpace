"""Dated renderer with the real, verified JPL/NAIF kernels (skipped where they are not present; they are never in git).

The expected values are independent of our provider: JPL Horizons vectors, published eclipse / equinox dates and
the NOAA solar-position approximation. Set EARTHTOSPACE_SKY_KERNEL_DIR to run."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from game.engine1.adapters import dated_sky as D
from game.engine1.session import ExploreSession
from game.sky.contract import engine_world_m
from game.sky.provider import BODIES, ENV_KERNEL_DIR
from game.sky.timescale import et_from_tdb_calendar

KDIR = os.environ.get(ENV_KERNEL_DIR, "")
pytestmark = pytest.mark.skipif(not KDIR or not Path(KDIR, "de440.bsp").is_file(),
                                reason=f"{ENV_KERNEL_DIR} has no kernels: real-date rendering NOT checked here")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def source():
    s = D.load_source(KDIR)
    assert s.provider is not None, s.reason
    return s


@pytest.fixture(scope="module")
def ses(source):
    return ExploreSession(week=0, source=source, start_year=2035)


def at(ses, y, mo, d, h=0.0, mi=0.0, delta_t=81.0) -> float:
    """Scene time of a UT date (TDB ~ UT + Delta T)."""
    return et_from_tdb_calendar(y, mo, d + (h + mi / 60.0) / 24.0) + delta_t - ses.scene.epoch_et


def test_scene_equals_horizons_at_every_stored_game_instant(source):
    doc = json.loads((ROOT / "tests/data/sky/horizons_vectors.json").read_text(encoding="utf-8"))
    worst = {}
    for ins in doc["instants"]:
        s = ExploreSession(week=ins["week"], source=source, start_year=ins["start_year"])
        assert s.dated and ins["tdb"].startswith(D.hud_date(ins["start_year"], ins["week"]).sky_date)
        for k, b in BODIES.items():
            km = np.array(next(r for r in doc["ssb_states"][str(b.spk_id)] if r[0] == ins["jd_tdb"])[1:4])
            worst[k] = max(worst.get(k, 0.0), float(np.linalg.norm(s.scene.position(k, s.t_s) - engine_world_m(km))))
    assert worst["moon"] < 30.0 and worst["earth"] < 1.0, worst  # DE440 vs DE441, metres
    assert all(v < 0.05 for k, v in worst.items() if k not in ("moon", "earth")), worst


def test_published_eclipses_are_new_and_full_moons(ses):
    sky = ses.scene.sky
    p = D.moon_phase(sky(at(ses, 2035, 9, 2, 1, 56)))  # total solar eclipse of 2035-09-02
    assert p["elongation_deg"] < 0.5 and p["lit_fraction"] < 1e-4 and p["name"] == "삭(그믐)"
    p = D.moon_phase(sky(at(ses, 2036, 2, 11, 22, 12)))  # total lunar eclipse of 2036-02-11
    assert p["elongation_deg"] > 179.4 and p["lit_fraction"] > 0.9999 and p["name"] == "보름달"
    a, b = (D.moon_phase(sky(at(ses, 2035, 9, d))) for d in (6, 28))
    assert a["waxing"] and not b["waxing"]


def test_moon_keeps_its_near_side_to_earth_with_real_libration(ses):
    sub = np.array([D.moon_phase(ses.scene.sky(k * 86400.0))["sub_earth_lon_lat_deg"] for k in range(0, 365, 3)])
    assert 6.0 < np.abs(sub[:, 0]).max() < 8.2 and 6.0 < np.abs(sub[:, 1]).max() < 7.0


def test_seasons_and_saturn_ring_plane_crossings(ses):
    lat = lambda body, *d: D.subsolar(ses.scene.sky(at(ses, *d)), body)[1]  # noqa: E731
    # March equinox from Meeus, Astronomical Algorithms ch. 27 (JDE0 series + 24 terms): 2035-03-20 19:04:39 TT
    assert abs(lat("earth", 2035, 3, 20, 19, 3)) < 0.01 and lat("earth", 2035, 6, 21, 12) == pytest.approx(23.43, abs=0.01)
    early = ExploreSession(week=0, source=ses.source, start_year=1957)
    cross = lambda s, y, mo, d: (D.subsolar(s.scene.sky(at(s, y, mo, d - 5)), "saturn")[1],  # noqa: E731
                                 D.subsolar(s.scene.sky(at(s, y, mo, d + 5)), "saturn")[1])
    a = cross(early, 2025, 5, 6)  # sun crosses the ring plane southward
    b = cross(ses, 2039, 1, 22)  # and back northward
    assert a[0] > 0 > a[1] and b[0] < 0 < b[1]


def test_tongyeong_solar_time_matches_the_noaa_approximation(ses):
    """Equation of time (NOAA / Spencer series): true solar time = UT + longitude / 15 + E."""
    for mo, d, h in ((1, 5, 3.0), (2, 11, 5.0), (5, 14, 1.0), (7, 26, 9.0), (11, 3, 22.0)):
        doy = (et_from_tdb_calendar(2035, mo, float(d)) - et_from_tdb_calendar(2035, 1, 1.0)) / 86400.0
        g = 2.0 * math.pi / 365.0 * (doy + (h - 12.0) / 24.0)
        eot = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g)
                        - 0.040849 * math.sin(2 * g))
        want = (h + 128.43 / 15.0 + eot / 60.0) % 24.0
        got = D.local_solar_time_h(128.43, D.subsolar(ses.scene.sky(at(ses, 2035, mo, d, h)), "earth")[0], 361.0)
        assert abs((got - want + 12.0) % 24.0 - 12.0) * 60.0 < 1.5, (mo, d, got, want)  # minutes


def test_neptune_path_uses_only_supported_dates_and_closes(ses):
    p = ses.scene.guide_orbit("neptune", 0.0)
    au = np.linalg.norm(p, axis=1) / 1.495978707e11
    assert 29.7 < au.min() and au.max() < 30.5
    assert np.linalg.norm(p[0] - p[-1]) / np.linalg.norm(p[0]) < 0.05
