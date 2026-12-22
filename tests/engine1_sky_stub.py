"""A stand-in for game.sky.SkyProvider without kernels (CI): same interface and real contract types.

Positions at 2035-01-01 00:00 TDB are the stored JPL Horizons vectors; away from that instant every body runs on a
uniform circle in its own orbit plane (test geometry, NOT an ephemeris; the game never uses it). Poles and spin
rates are the linear WGCCRE 2015 terms typed below; the Moon keeps longitude 0 toward Earth."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from game.sky import contract as C
from game.sky.orientation import IauModel, earth_gmst_matrix
from game.sky.provider import BODIES
from game.sky.timescale import SkyInstant, et_from_tdb_calendar, instant_from_et

FIXTURE = Path(__file__).resolve().parent / "data" / "sky" / "horizons_vectors.json"
ET0 = et_from_tdb_calendar(2035, 1, 1.0)
IAU = {  # pole RA, pole DEC (deg), W0, W rate (deg/day), equatorial radius, polar radius (km)
    "sun": (286.13, 63.87, 84.176, 14.1844, 695700.0, 695700.0),
    "mercury": (281.0103, 61.4155, 329.5988, 6.1385108, 2440.53, 2438.26),
    "venus": (272.76, 67.16, 160.20, -1.4813688, 6051.8, 6051.8),
    "earth": (0.0, 90.0, 190.147, 360.9856235, 6378.1366, 6356.7519),
    "moon": (269.9949, 66.5392, 38.3213, 13.17635815, 1737.4, 1737.4),
    "mars": (317.269202, 54.432516, 176.049863, 350.891982443297, 3396.19, 3376.20),
    "jupiter": (268.056595, 64.495303, 284.95, 870.5360000, 71492.0, 66854.0),
    "saturn": (40.589, 83.537, 38.90, 810.7939024, 60268.0, 54364.0),
    "uranus": (257.311, -15.175, 203.81, -501.1600928, 25559.0, 24973.0),
    "neptune": (299.36, 43.46, 249.978, 541.1397757, 24764.0, 24341.0),
}
PERIOD_D = {"mercury": 87.969, "venus": 224.701, "earth": 365.256, "mars": 686.98, "jupiter": 4332.59,
            "saturn": 10759.22, "uranus": 30685.4, "neptune": 60189.0, "moon": 27.3217}


def _fixture_states() -> dict:
    d = json.loads(FIXTURE.read_text(encoding="utf-8"))
    jd = next(i["jd_tdb"] for i in d["instants"] if i["label"] == "start_2035_w0")
    out = {}
    for k, b in BODIES.items():
        r = next(r for r in d["ssb_states"][str(b.spk_id)] if r[0] == jd)
        out[k] = (np.array(r[1:4]), np.array(r[4:7]))
    return out


class StubProvider:
    def __init__(self):
        self.s0 = _fixture_states()
        self.models = {k: IauModel(BODIES[k].naif_id, (v[0],), (v[1],), (v[2], v[3]), (), (), (), (), (v[4], v[4], v[5]))
                       for k, v in IAU.items()}
        self.snapshots = []  # et of every snapshot built

    def _circle(self, body: str, parent: str, et: float):
        r0, v0 = (self.s0[body][i] - self.s0[parent][i] for i in (0, 1))
        r = float(np.linalg.norm(r0))
        e1 = r0 / r
        e2 = v0 - e1 * float(v0 @ e1)
        e2 /= np.linalg.norm(e2)
        w = 2.0 * math.pi / (PERIOD_D[body] * 86400.0)
        a = w * (et - ET0)
        return r0 * math.cos(a) + e2 * r * math.sin(a), (e2 * math.cos(a) - e1 * math.sin(a)) * r * w

    def state(self, body, t, center="ssb"):
        et = t.et if isinstance(t, SkyInstant) else float(t)
        if body == "sun":
            p, v = self.s0["sun"][0].copy(), np.zeros(3)
        elif body == "moon":
            pe, ve = self.state("earth", et)
            pm, vm = self._circle("moon", "earth", et)
            p, v = pe + pm, ve + vm
        else:
            p, v = self._circle(body, "sun", et)
            p = p + self.s0["sun"][0]
        if center != "ssb":
            pc, vc = self.state(center, et)
            p, v = p - pc, v - vc
        return p, v

    def trajectory(self, body, center, times):
        return np.array([self.state(body, t, center)[0] for t in times])

    def icrf_to_body(self, body, t):
        et = t.et if isinstance(t, SkyInstant) else float(t)
        if body == "earth":
            i = instant_from_et(et)
            return earth_gmst_matrix(i.jd_tt, i.delta_t_s)
        if body == "moon":
            x = -self.state("moon", et, "earth")[0]
            x /= np.linalg.norm(x)
            z = C.ICRF_TO_ECLIPJ2000[2] - x * float(C.ICRF_TO_ECLIPJ2000[2] @ x)
            z /= np.linalg.norm(z)
            return np.stack([x, np.cross(z, x), z])
        return self.models[body].matrix(et)

    def body_state(self, body, t):
        info = BODIES[body]
        p, v = self.state(body, t)
        radii = self.models[body].radii_km
        d = self.state("sun", t)[0] - p
        r = float(np.linalg.norm(d))
        sun = body == "sun"
        return C.BodyRenderState(info.naif_id, body, p, v, self.icrf_to_body(body, t), radii, C.flattening(radii),
                                 np.zeros(3) if sun else d / r, 0.0 if sun else r, None if sun else C.irradiance_w_m2(r),
                                 sun, info.center_kind, info.center_offset_bound_km, "stub", "stub")

    def snapshot(self, t):
        self.snapshots.append(t.et)
        return C.SkySnapshot(t.et, t.iso_tdb(), t.iso_tt(), t.source, {k: self.body_state(k, t) for k in BODIES})
