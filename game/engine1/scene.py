"""Generic scene description: bodies, rings and sites with real (float64, metres) geometry.

Nothing here knows a name: an adapter fills the specs. Frames:
* world: inertial, +Y = ecliptic north, X/Z = ecliptic plane, origin at the star;
* body-fixed: +Y = north pole, longitude 0 on +Z, +X = longitude 90 E (the existing globe convention);
* site (ENU): origin on the body's reference sphere under the site, columns (east, up, north).
A child body's orbit is around its ``orbit_parent`` body centre in the world frame. Orbits here are presentation
circles from the adapter (not an ephemeris). An adapter that has an ephemeris subclasses Scene and overrides
``position``, ``body_rotation``, ``guide_orbit``, ``spin_rate_deg_day``, ``dated``, ``drawn`` and ``rotation_known``:
every reader goes through these, always with one ``t_s`` per frame.
Latitudes are geodetic: on a flattened body a site stands on the ellipsoid, its up is the ellipsoid normal.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Orbit:
    a_m: float
    period_s: float
    phase_deg: float = 0.0
    inclination_deg: float = 0.0


@dataclass(frozen=True)
class RingSpec:
    inner: float  # equatorial radii
    outer: float
    gaps: tuple[tuple[float, float], ...] = ()  # (start, end) in normalised v = (r - inner) / (outer - inner)
    inner_clear_v: float = 0.0
    color: tuple[float, float, float] = (0.92, 0.8, 0.62)
    opacity: float = 0.85
    shadow_on_planet: float = 0.62


@dataclass(frozen=True)
class BodySpec:
    id: str
    label: str
    kind: str  # "star" | "planet" | "satellite"
    radius_m: float
    orbit_parent: str | None = None
    orbit: Orbit | None = None
    flattening: float = 0.0
    obliquity_deg: float = 0.0
    rotation_period_s: float = 0.0  # 0: no spin
    rotation_phase_deg: float = 0.0
    surface: str = "flat"  # renderer style: "star" | "albedo" | "height" | "banded" | "flat"
    color: tuple[float, float, float] = (0.6, 0.6, 0.6)
    rings: RingSpec | None = None
    asset: str | None = None  # asset key (levels resolved by the renderer's asset store)
    legacy: str | None = None  # what the existing game shows for this body (fallback target), adapter-defined


@dataclass(frozen=True)
class Prop:
    """A structure drawn on a site detail only (never on a globe): east/north metres from the site origin."""

    east_m: float
    north_m: float
    size_m: float
    height_m: float
    color: tuple[float, float, float] = (0.78, 0.78, 0.74)
    label: str = ""


@dataclass(frozen=True)
class SiteSpec:
    id: str
    label: str
    body: str
    lat_deg: float
    lon_deg: float
    half_size_m: float
    style: str = "terrain"  # "terrain" | "coast"
    asset: str | None = None
    props: tuple[Prop, ...] = ()
    look_azimuth_deg: float | None = None  # preferred first view direction (from north toward east); None: sun-based
    view_pitch_deg: float = 32.0
    view_distance_halfs: float = 1.25


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], np.float64)


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], np.float64)


def latlon_unit(lat_deg: float, lon_deg: float) -> np.ndarray:
    la, lo = math.radians(lat_deg), math.radians(lon_deg)
    return np.array([math.cos(la) * math.sin(lo), math.sin(la), math.cos(la) * math.cos(lo)])


def ellipsoid_point(lat_deg: float, lon_deg: float, flattening: float) -> np.ndarray:
    """Surface point (equatorial radii, body-fixed) at a geodetic latitude; the unit vector itself on a sphere."""
    n = latlon_unit(lat_deg, lon_deg)
    if flattening == 0.0:
        return n
    k = (1.0 - flattening) ** 2
    v = np.array([n[0], n[1] * k, n[2]])
    return v / math.sqrt(n[0] ** 2 + n[2] ** 2 + k * n[1] ** 2)


ORBIT_POINTS = 128  # segments of a presentation circle


@dataclass
class Scene:
    bodies: dict[str, BodySpec]
    sites: dict[str, SiteSpec] = field(default_factory=dict)
    star: str = ""

    def __post_init__(self) -> None:
        stars = [b.id for b in self.bodies.values() if b.kind == "star"]
        if len(stars) != 1:
            raise ValueError("a scene has exactly one star")
        self.star = stars[0]
        for b in self.bodies.values():
            if b.orbit_parent is not None and b.orbit_parent not in self.bodies:
                raise ValueError(f"{b.id}: unknown orbit parent {b.orbit_parent}")
            if (b.orbit is None) != (b.orbit_parent is None):
                raise ValueError(f"{b.id}: orbit and orbit parent go together")
        for s in self.sites.values():
            if s.body not in self.bodies:
                raise ValueError(f"site {s.id}: unknown body {s.body}")

    # ------------------------------------------------------------------ positions (world, float64)
    def orbit_offset(self, body: str, t_s: float) -> np.ndarray:
        b = self.bodies[body]
        if b.orbit is None:
            return np.zeros(3)
        o = b.orbit
        m = 2.0 * math.pi * (t_s / o.period_s) + math.radians(o.phase_deg)
        v = np.array([o.a_m * math.cos(m), 0.0, -o.a_m * math.sin(m)])
        return _rot_x(math.radians(o.inclination_deg)) @ v

    def position(self, body: str, t_s: float) -> np.ndarray:
        p = np.zeros(3)
        b = body
        while b is not None:
            p = p + self.orbit_offset(b, t_s)
            b = self.bodies[b].orbit_parent
        return p

    def dated(self, t_s: float) -> bool:
        """True when the bodies at ``t_s`` come from an ephemeris; False: the adapter's presentation circles."""
        return False

    def drawn(self, body: str, t_s: float) -> bool:
        """False when ``body`` has no place at ``t_s`` (an adapter may know a body only at some instants): it is then
        neither drawn nor offered as a target."""
        return True

    def rotation_known(self, body: str, t_s: float) -> bool:
        """False when the body is drawn without a known facing side (no spin guides on it)."""
        return True

    def guide_orbit(self, body: str, t_s: float) -> np.ndarray:
        """(N, 3) float64 metres relative to the orbit parent: the line this body follows (here: a flat circle)."""
        ph = 2.0 * math.pi * np.arange(ORBIT_POINTS + 1) / ORBIT_POINTS
        a = self.bodies[body].orbit.a_m
        return np.stack([a * np.cos(ph), np.zeros_like(ph), -a * np.sin(ph)], -1)

    def spin_rate_deg_day(self, body: str) -> float:
        """Signed spin about the +Y (north) pole, degrees per day; negative = retrograde, 0 = none given."""
        p = self.bodies[body].rotation_period_s
        return 360.0 * 86400.0 / p if p else 0.0

    def chain(self, body: str) -> list[str]:
        out, b = [], body
        while b is not None:
            out.append(b)
            b = self.bodies[b].orbit_parent
        return out

    def children(self, body: str) -> list[str]:
        return sorted(k for k, b in self.bodies.items() if b.orbit_parent == body)

    # ------------------------------------------------------------------ orientation
    def body_rotation(self, body: str, t_s: float) -> np.ndarray:
        """3x3: body-fixed -> world (tilt about world X by obliquity, spin about the pole)."""
        b = self.bodies[body]
        spin = 0.0
        if b.rotation_period_s:
            spin = 2.0 * math.pi * (t_s / b.rotation_period_s) + math.radians(b.rotation_phase_deg)
        return _rot_x(math.radians(b.obliquity_deg)) @ _rot_y(spin)

    def surface_point(self, body: str, lat_deg: float, lon_deg: float, t_s: float, height_m: float = 0.0) -> np.ndarray:
        b = self.bodies[body]
        rot = self.body_rotation(body, t_s)
        return (self.position(body, t_s) + rot @ ellipsoid_point(lat_deg, lon_deg, b.flattening) * b.radius_m
                + rot @ latlon_unit(lat_deg, lon_deg) * height_m)

    def site_frame(self, site: str, t_s: float) -> tuple[np.ndarray, np.ndarray]:
        """(origin world, 3x3 basis with columns east, up, north) of a site."""
        s = self.sites[site]
        rot = self.body_rotation(s.body, t_s)
        up = rot @ latlon_unit(s.lat_deg, s.lon_deg)
        pole = rot @ np.array([0.0, 1.0, 0.0])
        east = np.cross(pole, up)
        if np.linalg.norm(east) < 1e-9:  # exactly at a pole: longitude decides east
            east = rot @ latlon_unit(0.0, s.lon_deg + 90.0)
        east /= np.linalg.norm(east)
        north = np.cross(up, east)
        b = self.bodies[s.body]
        origin = self.position(s.body, t_s) + rot @ ellipsoid_point(s.lat_deg, s.lon_deg, b.flattening) * b.radius_m
        return origin, np.column_stack([east, up, north])
