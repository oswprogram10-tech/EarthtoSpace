"""Sunlight and screen emission are two separate channels.

* Sun (physical): direction from the lit point to the star, from real positions; irradiance falls with
  1/r^2 (presentation exposure brings it back to screen range). Every lit surface (bodies, rings, terrain,
  sea, sky) writes into the LIT target only.
* Emission (screen): the star's own disc and glow, markers, orbit lines, selection rings. They write into the
  EMISSIVE target only and are never darkened by night side, shadow or exposure.
The composite is ``tonemap(lit * exposure) ** (1/2.2) + emissive * emissive_gain`` (render.Composite); the same formula is
mirrored here on the CPU for tests.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

SOLAR_CONSTANT_AU = 1361.0  # W/m^2 at 1 AU (reference; presentation exposure normalises it)


def sun_direction(star_world, point_world) -> np.ndarray:
    v = np.asarray(star_world, np.float64) - np.asarray(point_world, np.float64)
    n = float(np.linalg.norm(v))
    if n == 0.0:
        raise ValueError("point at the star")
    return v / n


def irradiance(star_world, point_world, au_m: float = 1.495978707e11) -> float:
    d = float(np.linalg.norm(np.asarray(star_world, np.float64) - np.asarray(point_world, np.float64)))
    return SOLAR_CONSTANT_AU * (au_m / max(d, 1.0)) ** 2


@dataclass(frozen=True)
class LightParams:
    sun_dir: tuple[float, float, float]  # render axes, unit
    sun_intensity: float  # relative to 1 AU
    exposure: float = 1.0
    ambient: float = 0.02  # fill (planetshine/sky), lit channel
    emissive_gain: float = 1.0


def exposure_for(sun_intensity: float, key: float = 1.0) -> float:
    """Presentation auto-exposure: a body at 9.5 AU (1/90 of the light at 1 AU) stays readable. TODO(balance): presentation."""
    return 2.2 * key / max(1e-4, sun_intensity) ** 0.75


def tonemap(x):
    x = np.maximum(np.asarray(x, np.float64), 0.0)
    return x / (1.0 + x)


def composite(lit, emissive, exposure: float, emissive_gain: float):
    """CPU mirror of the composite shader (per channel)."""
    return np.clip(tonemap(np.asarray(lit) * exposure) ** (1.0 / 2.2) + np.asarray(emissive) * emissive_gain, 0.0, 1.0)


def lambert(normal, sun_dir, albedo, sun_intensity: float, ambient: float):
    n = np.asarray(normal, np.float64)
    s = np.asarray(sun_dir, np.float64)
    return np.asarray(albedo) * (ambient + sun_intensity * max(0.0, float(np.dot(n, s))))


def elevation_deg(sun_dir, up) -> float:
    return math.degrees(math.asin(max(-1.0, min(1.0, float(np.dot(sun_dir, up))))))
