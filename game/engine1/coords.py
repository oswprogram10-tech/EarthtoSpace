"""Real coordinates vs display coordinates, and the camera-relative local origin.

* Real (world) positions are float64 metres in one inertial frame (+Y = ecliptic north, X/Z = ecliptic
  plane). They are never sent to the GPU as they are: float32 has 24 bits, so a point 1.4e12 m from the
  origin (an outer planet) is only known to ~1e5 m.
* Render positions are ``(world - origin)`` computed in float64 and only then cast to float32. The origin is
  the camera eye (camera-relative rendering), so everything near the camera keeps sub-millimetre precision.
* Display positions are a separate mapping used only where real scale cannot be shown (the system overview):
  heliocentric distance is compressed logarithmically (direction kept), body radii are inflated to a minimum,
  and a child body is placed around its parent's display disc in its real direction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

AU = 1.495978707e11  # metres


def as_world(p) -> np.ndarray:
    a = np.asarray(p, dtype=np.float64)
    if a.shape[-1] != 3:
        raise ValueError("world positions are 3-vectors")
    return a


def to_render(world, origin) -> np.ndarray:
    """float32 render coordinates: the subtraction happens in float64, then the cast."""
    return (as_world(world) - as_world(origin)).astype(np.float32)


def naive_render(world, origin) -> np.ndarray:
    """What a renderer without a local origin would get (cast first, subtract on the GPU). For checks only."""
    return as_world(world).astype(np.float32) - as_world(origin).astype(np.float32)


def render_error_m(world, origin) -> tuple[float, float]:
    """(camera-relative error, naive error) in metres for one point; for tests and the report."""
    exact = as_world(world) - as_world(origin)
    rel = float(np.max(np.abs(to_render(world, origin).astype(np.float64) - exact)))
    naive = float(np.max(np.abs(naive_render(world, origin).astype(np.float64) - exact)))
    return rel, naive


@dataclass(frozen=True)
class DisplayMapping:
    """System-overview mapping, display units (DU). Pure presentation: real positions stay untouched.

    r_display = scale * log(1 + r / r0); a body's display radius is max(min_radius, radius * radius_gain);
    a child (satellite) sits at parent_display + dir(child - parent) * parent_display_radius * child_gap."""

    r0_m: float = 0.3 * AU
    scale: float = 1.0
    min_radius: float = 0.035
    radius_gain: float = 0.0  # 0: every body uses min_radius scaled by size class below
    size_exponent: float = 0.25
    reference_radius_m: float = 6.371e6
    child_gap: float = 2.6

    def radial(self, r_m: float) -> float:
        return self.scale * math.log1p(max(0.0, r_m) / self.r0_m)

    def point(self, rel_star_m) -> np.ndarray:
        """Display position of a point given relative to the star (heliocentric), direction preserved."""
        v = as_world(rel_star_m)
        r = float(np.linalg.norm(v))
        if r == 0.0:
            return np.zeros(3)
        return v / r * self.radial(r)

    def points(self, rel_star_m) -> np.ndarray:
        """``point`` for an (N, 3) array."""
        v = as_world(rel_star_m)
        r = np.linalg.norm(v, axis=-1, keepdims=True)
        return v * (self.scale * np.log1p(r / self.r0_m) / np.maximum(r, 1e-300))

    def radius(self, radius_m: float) -> float:
        k = (max(radius_m, 1.0) / self.reference_radius_m) ** self.size_exponent
        return max(self.min_radius * 0.5, self.min_radius * k + self.radius_gain * radius_m / self.r0_m)

    def child_point(self, parent_display, parent_display_radius: float, rel_parent_m) -> np.ndarray:
        v = as_world(rel_parent_m)
        n = float(np.linalg.norm(v))
        d = v / n if n > 0 else np.array([1.0, 0.0, 0.0])
        return as_world(parent_display) + d * parent_display_radius * self.child_gap
