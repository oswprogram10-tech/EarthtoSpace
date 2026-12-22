"""Body orientation (spin) for the dated sky: IAU/NAIF text-PCK models and the DE440 lunar frames.

Conventions (checked against SPICE ``pxform`` in tests/test_sky_kernels.py when kernels are present):

* Every matrix ``M`` returned here maps ICRF (= SPICE "J2000") vectors into the body-fixed frame:
  ``v_body = M @ v_icrf``. Its rows are the body x/y/z axes in ICRF; ``M.T`` maps body -> ICRF.
* IAU model (NAIF pck00011.tpc, Archinal et al. 2018 WGCCRE report with NAIF's notes):
  ``RA = ra0 + ra1 T + ra2 T^2 + sum a_i sin(theta_i)``, ``DEC = dec0 + dec1 T + dec2 T^2 + sum d_i cos(theta_i)``,
  ``W = w0 + w1 d + w2 d^2 + sum w_i sin(theta_i)``; T = Julian centuries TDB past J2000, d = days TDB past J2000,
  theta_i polynomial in T (degree 1, or 2 when ``BODYn_MAX_PHASE_DEGREE = 2``, as for Mars).
  ``M = R3(W) R1(90 - DEC) R3(90 + RA)``.
* Moon: ``MOON_PA_DE440`` from the binary PCK (Euler angles phi, delta, psi: ``M = R3(psi) R1(delta) R3(phi)``)
  and ``MOON_ME_DE440_ME421`` = fixed TK rotation of PA (moon_de440_250416.tf). The lunar map frame is ME.

Policy for Earth (``EarthSpinPolicy``):
* ``GMST_UT`` (default): ``M = R3(GMST) P``, with P = IAU 1976 precession (Lieske 1977) from J2000 to date and
  GMST = ERA(UT1) + IAU 2006 polynomial (Capitaine et al. 2003, IERS Conventions 2010 eq. 5.32), UT1 = TT - Delta T.
  Nutation (< 0.005 deg), polar motion and the ICRF frame bias are left out. Against NAIF's ITRF93 kernel (measured
  Earth orientation) it agrees to <= 0.0033 deg for 1962-2010; after ~2015 the Delta T polynomial runs ahead of
  the real Earth (~6 s by 2026 = 0.025 deg), and the future depends on the Delta T forecast.
* ``IAU_TDB``: pck00011 IAU_EARTH evaluated at TDB (what SPICE's IAU_EARTH frame does): 0.05-0.13 deg off ITRF93.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

import numpy as np

DEG = math.pi / 180.0
ARCSEC = DEG / 3600.0
SECONDS_PER_DAY = 86400.0
DAYS_PER_CENTURY = 36525.0


def rot(axis: int, angle: float) -> np.ndarray:
    """SPICE ``rotate``: frame rotation by ``angle`` (rad) about axis 1/2/3 (maps vectors into the rotated frame)."""
    c, s = math.cos(angle), math.sin(angle)
    if axis == 1:
        return np.array([[1.0, 0.0, 0.0], [0.0, c, s], [0.0, -s, c]])
    if axis == 2:
        return np.array([[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]])
    if axis == 3:
        return np.array([[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0]])
    raise ValueError(axis)


class EarthSpinPolicy(str, Enum):
    GMST_UT = "gmst_ut"
    IAU_TDB = "iau_tdb"


@dataclass(frozen=True)
class IauModel:
    body: int
    ra: tuple[float, ...]
    dec: tuple[float, ...]
    pm: tuple[float, ...]
    nut_ra: tuple[float, ...]
    nut_dec: tuple[float, ...]
    nut_pm: tuple[float, ...]
    angles: tuple[tuple[float, ...], ...]  # theta_i polynomial coefficients (deg, deg/cy, deg/cy^2)
    radii_km: tuple[float, float, float]

    @classmethod
    def from_pck(cls, pck: dict, body: int) -> "IauModel":
        def get(key, default=()):
            return tuple(float(v) for v in pck.get(f"BODY{body}_{key}", default))

        system = body // 100 if body >= 100 else body
        if body == 10 or body < 10:
            system = body
        degree = int(pck.get(f"BODY{system}_MAX_PHASE_DEGREE", [1])[0])
        raw = [float(v) for v in pck.get(f"BODY{system}_NUT_PREC_ANGLES", [])]
        step = degree + 1
        angles = tuple(tuple(raw[i: i + step]) for i in range(0, len(raw), step))
        radii = get("RADII")
        if len(radii) != 3:
            raise KeyError(f"BODY{body}_RADII missing in PCK")
        pm = get("PM")
        if not pm:
            raise KeyError(f"BODY{body}_PM missing in PCK")
        return cls(body, get("POLE_RA"), get("POLE_DEC"), pm, get("NUT_PREC_RA"), get("NUT_PREC_DEC"),
                   get("NUT_PREC_PM"), angles, (radii[0], radii[1], radii[2]))

    def _thetas(self, t_cy: float) -> np.ndarray:
        return np.array([sum(c * t_cy**k for k, c in enumerate(poly)) for poly in self.angles]) * DEG

    @staticmethod
    def _poly(coef: tuple[float, ...], x: float) -> float:
        return sum(c * x**k for k, c in enumerate(coef))

    def pole_ra_dec_w(self, et: float, w_et: float | None = None) -> tuple[float, float, float]:
        """RA, DEC of the north pole and prime-meridian angle W, all in radians (W not reduced)."""
        t = et / SECONDS_PER_DAY / DAYS_PER_CENTURY
        th = self._thetas(t)
        ra = self._poly(self.ra, t) + float(np.dot(self.nut_ra, np.sin(th[: len(self.nut_ra)])))
        dec = self._poly(self.dec, t) + float(np.dot(self.nut_dec, np.cos(th[: len(self.nut_dec)])))
        we = et if w_et is None else w_et
        d = we / SECONDS_PER_DAY
        th_w = th if w_et is None else self._thetas(d / DAYS_PER_CENTURY)
        w = self._poly(self.pm, d) + float(np.dot(self.nut_pm, np.sin(th_w[: len(self.nut_pm)])))
        return ra * DEG, dec * DEG, w * DEG

    def matrix(self, et: float, w_et: float | None = None) -> np.ndarray:
        ra, dec, w = self.pole_ra_dec_w(et, w_et)
        return rot(3, w) @ rot(1, math.pi / 2 - dec) @ rot(3, math.pi / 2 + ra)

    def spin_rate_deg_per_day(self) -> float:
        """Linear W rate (deg/day). Negative = retrograde about the IAU north pole (Venus, Uranus)."""
        return self.pm[1]


def earth_gmst_matrix(jd_tt: float, delta_t_s: float) -> np.ndarray:
    """ICRF -> Earth-fixed (ITRF-like: +Z pole, +X Greenwich) for ``EarthSpinPolicy.GMST_UT``."""
    t = (jd_tt - 2451545.0) / DAYS_PER_CENTURY
    zeta = (2306.2181 * t + 0.30188 * t * t + 0.017998 * t**3) * ARCSEC
    z = (2306.2181 * t + 1.09468 * t * t + 0.018203 * t**3) * ARCSEC
    theta = (2004.3109 * t - 0.42665 * t * t - 0.041833 * t**3) * ARCSEC
    precession = rot(3, -z) @ rot(2, theta) @ rot(3, -zeta)
    du = jd_tt - delta_t_s / SECONDS_PER_DAY - 2451545.0  # UT1 days past J2000
    era = 2.0 * math.pi * ((0.7790572732640 + 1.00273781191135448 * du) % 1.0)
    gmst = era + (0.014506 + 4612.156534 * t + 1.3915817 * t * t - 0.00000044 * t**3
                  - 0.000029956 * t**4 - 0.0000000368 * t**5) * ARCSEC
    return rot(3, gmst) @ precession


def euler_313_matrix(phi: float, delta: float, psi: float) -> np.ndarray:
    return rot(3, psi) @ rot(1, delta) @ rot(3, phi)


def tk_matrix(angles: list[float], axes: list[int], unit: float) -> np.ndarray:
    """SPICE TKFRAME ANGLES -> matrix from the relative frame to the TK frame.

    SPICE builds ``eul2m(a1, a2, a3, ax1, ax2, ax3) = [a1]_ax1 [a2]_ax2 [a3]_ax3`` as the TK-frame -> relative
    rotation, so relative -> TK is its transpose. Verified against pxform (difference 5e-20)."""
    m = np.eye(3)
    for a, ax in zip(angles, axes):
        m = m @ rot(int(ax), a * unit)
    return m.T


def sub_point_lon_lat(m_icrf_to_body: np.ndarray, dir_icrf: np.ndarray) -> tuple[float, float]:
    """Planetocentric longitude/latitude (deg, east-positive, lon in (-180, 180]) of a direction from the body
    centre (e.g. the Moon->Earth vector gives the sub-Earth point = optical libration in ME)."""
    v = m_icrf_to_body @ (np.asarray(dir_icrf, dtype=np.float64) / np.linalg.norm(dir_icrf))
    lon = math.degrees(math.atan2(v[1], v[0]))
    lat = math.degrees(math.asin(max(-1.0, min(1.0, v[2]))))
    return lon, lat
