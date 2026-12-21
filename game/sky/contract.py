"""Renderer contract for the dated sky (definition only: nothing in the game reads it yet).

What a renderer receives per body for ONE authoritative instant (the integer game week; preview hours are
display-only):

* ``position_km``  float64 (3,), ICRF axes, origin = Solar System Barycentre (SSB), geometric (no light time,
  no aberration; the same as JPL Horizons ``VEC_CORR = NONE``).
* ``velocity_km_s`` float64 (3,), same frame.
* ``icrf_to_body`` float64 (3, 3): ``v_body = icrf_to_body @ v_icrf``; body axes are NAIF body-fixed
  (+Z north pole, +X prime meridian, +Y 90 deg east).
* ``radii_km`` (a, b, c) and ``flattening`` = (a - c) / a, from NAIF pck00011.
* ``sun_direction`` unit vector body -> Sun, same instant, geometric; ``sun_distance_km``.
* ``irradiance_w_m2`` = 1361 * (1 au / r)^2 (Sun: ``None``; the Sun is ``emissive``). Lighting and exposure
  must keep these two apart: the Sun's own brightness is not a lit surface.
* ``center_kind``: ``"body_center"`` or ``"system_barycenter_as_center"`` (Mars..Neptune: DE440 has no planet-
  centre segment, so the system barycentre stands in; ``center_offset_bound_km`` gives the measured bound).

The system-overview compression and minimum marker sizes in the Engine 1.0 ``coords.DisplayMapping`` are
display-only transforms of these real values; near a body the renderer must use the real radius.

``engine_world_m`` / ``engine_body_to_world`` are a *proposed* axis mapping into Engine 1.0 coordinates (+Y =
ecliptic north). The mapping is a user decision and is not used by any screen in R1.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

SOLAR_CONSTANT_W_M2 = 1361.0  # at 1 au; same reference as Engine 1.0 ``lighting.SOLAR_CONSTANT_AU``
AU_KM = 149597870.7  # IAU 2012 Resolution B2
OBLIQUITY_J2000_ARCSEC = 84381.448  # IAU 1976 J2000 mean obliquity; SPICE ECLIPJ2000 uses this value

CENTER_BODY = "body_center"
CENTER_BARYCENTER = "system_barycenter_as_center"


@dataclass(frozen=True)
class BodyRenderState:
    body_id: int
    name: str
    position_km: np.ndarray
    velocity_km_s: np.ndarray
    icrf_to_body: np.ndarray
    radii_km: tuple[float, float, float]
    flattening: float
    sun_direction: np.ndarray
    sun_distance_km: float
    irradiance_w_m2: float | None
    emissive: bool
    center_kind: str
    center_offset_bound_km: float | None
    position_source: str
    orientation_source: str

    def __post_init__(self):
        for nm, shape in (("position_km", (3,)), ("velocity_km_s", (3,)), ("icrf_to_body", (3, 3)),
                          ("sun_direction", (3,))):
            a = getattr(self, nm)
            if a.dtype != np.float64 or a.shape != shape:
                raise TypeError(f"{nm} must be float64 {shape}, got {a.dtype} {a.shape}")


@dataclass(frozen=True)
class SkySnapshot:
    et_tdb_s: float  # TDB seconds past J2000 (authoritative instant)
    iso_tdb: str
    iso_tt: str
    source: str
    bodies: dict[str, BodyRenderState] = field(default_factory=dict)
    frame: str = "ICRF"
    origin: str = "SSB"
    length_unit: str = "km"
    time_scale: str = "TDB"
    corrections: str = "none (geometric)"


def irradiance_w_m2(distance_km: float) -> float:
    return SOLAR_CONSTANT_W_M2 * (AU_KM / distance_km) ** 2


def flattening(radii_km: tuple[float, float, float]) -> float:
    return (radii_km[0] - radii_km[2]) / radii_km[0]


_EPS = OBLIQUITY_J2000_ARCSEC * math.pi / (180.0 * 3600.0)
#: ICRF (equatorial J2000) -> ecliptic J2000 (SPICE ECLIPJ2000): rotation by +epsilon about X.
ICRF_TO_ECLIPJ2000 = np.array([[1.0, 0.0, 0.0],
                               [0.0, math.cos(_EPS), math.sin(_EPS)],
                               [0.0, -math.sin(_EPS), math.cos(_EPS)]])
#: Proposed NAIF-style (x, y, z) -> Engine 1.0 (X, Y, Z) = (y, z, x): a cyclic, right-handed permutation that puts
#: +Z (ecliptic / body north) on engine +Y. For body axes it matches Engine 1.0 ``scene.latlon_unit``
#: (lon 0 on +Z, lon 90 E on +X, north on +Y).
NAIF_TO_ENGINE_AXES = np.array([[0.0, 1.0, 0.0],
                                [0.0, 0.0, 1.0],
                                [1.0, 0.0, 0.0]])


def engine_world_m(position_km: np.ndarray) -> np.ndarray:
    """Proposed Engine 1.0 world position (float64 metres, +Y = ecliptic north) of an ICRF km vector."""
    return NAIF_TO_ENGINE_AXES @ (ICRF_TO_ECLIPJ2000 @ np.asarray(position_km, np.float64)) * 1000.0


def engine_body_to_world(icrf_to_body: np.ndarray) -> np.ndarray:
    """Proposed Engine 1.0 ``body-fixed -> world`` 3x3 (both in engine axes), the shape ``frame.BodyDraw.rot`` uses."""
    p = NAIF_TO_ENGINE_AXES
    return p @ ICRF_TO_ECLIPJ2000 @ np.asarray(icrf_to_body, np.float64).T @ p.T
