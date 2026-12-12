"""Read-only, schematic solar navigation for the graphics lab.

Coordinates are pixels from the top left. Distances are camera altitudes in
radii of the focused body, *not* simulation distances. See ORBIT_DATA.md for
the origins of the reference values and the deliberate visual corrections.
"""

from dataclasses import dataclass
from math import cos, hypot, isfinite, radians, sin, sqrt, tan

import numpy as np

AU_KM = 149_597_870.7
OVERVIEW = 2_000_000.0
TILT = 0.52  # projected minor / major axis, common diagram plane
FOCAL = 0.5 / tan(radians(22.5))


@dataclass(frozen=True, slots=True)
class Body:
    radius_km: float
    orbit_km: float  # reference semimajor axis relative to parent
    parent: str | None
    ring: float  # diagram radius relative to Pluto, not physical units
    phase: float  # fixed illustration in degrees, not an ephemeris
    marker: float  # minimum visual radius in px at 720p
    gas: bool = False


# JPL physical parameters and approximate elements, NASA facts and SBDB.
# The Earth radius agrees with game.geo.sea_lanes.EARTH_RADIUS_KM. Keeping
# the constant here avoids importing any game runtime in a standalone build.
BODIES = {
    "earth": Body(6371.0, AU_KM, "sun", 0.30, 325, 11),
    "moon": Body(1737.4, 384_400, "earth", 0.0, 330, 5),
    "mars": Body(3389.5, 1.52371034 * AU_KM, "sun", 0.42, 135, 9),
    "phobos": Body(11.08, 9375, "mars", 0.0, 165, 4),
    "mercury": Body(2439.4, 0.38709927 * AU_KM, "sun", 0.15, 35, 7),
    "venus": Body(6051.8, 0.72333566 * AU_KM, "sun", 0.22, 205, 10),
    "jupiter": Body(69_911, 5.202887 * AU_KM, "sun", 0.59, 20, 20, True),
    "saturn": Body(58_232, 9.53667594 * AU_KM, "sun", 0.70, 220, 17, True),
    "uranus": Body(25_362, 19.18916464 * AU_KM, "sun", 0.81, 105, 13, True),
    "neptune": Body(24_622, 30.06992276 * AU_KM, "sun", 0.91, 305, 13, True),
    "bennu": Body(0.24222, 1.13 * AU_KM, "sun", 0.36, 77.5, 5),
    "ceres": Body(469.7, 2.77 * AU_KM, "sun", 0.50, 260, 6),
    "pluto": Body(1188.3, 5.9e9, "sun", 1.00, 167.5, 7),
    "haumea": Body(798, 43.1 * AU_KM, "sun", 0.95, 55, 6),
    "ryugu": Body(0.448, 1.19 * AU_KM, "sun", 0.54, 342.5, 5),
    "sun": Body(700_000, 0.0, None, 0.0, 0, 26),
}


@dataclass(frozen=True, slots=True)
class Disk:
    name: str
    x: float
    y: float
    r: float


@dataclass(frozen=True, slots=True)
class Orbit:
    name: str
    points: np.ndarray
    alpha: float = 1.0


# 2.5 degree intervals include each chosen phase, so orbit and disk centres
# agree exactly even when a ring is magnified. Repeat vertex zero for strips.
_ANGLE = np.linspace(0, 2 * np.pi, 145)
_CIRCLE = np.column_stack((np.cos(_ANGLE), TILT * np.sin(_ANGLE)))
_CIRCLE[-1] = _CIRCLE[0]


def _offset(body: Body, radius: float) -> tuple[float, float]:
    angle = radians(body.phase)
    return radius * cos(angle), radius * sin(angle) * TILT


def _fade(value: float, start: float, end: float) -> float:
    x = min(1.0, max(0.0, (value - start) / (end - start)))
    return x * x * (3 - 2 * x)


def layout(
    body: str, distance: float, w: int, h: int, extended: bool = True
) -> tuple[list[Disk], list[Orbit]]:
    """Return visible disks in paint order, followed separately by orbit lines.

    The last disk is the focused sphere. The renderer paints the lines first.
    The same computed disk list should be kept for pointer hit-testing.
    """
    if not isfinite(distance) or distance <= 0 or min(w, h) <= 0:
        raise ValueError("Layout requires positive finite altitude and viewport size")
    focus = BODIES[body]
    cx, cy = w * 0.5, h * 0.5
    apparent = h * FOCAL / sqrt(distance * (distance + 2))
    if apparent >= hypot(cx, cy):
        return [Disk(body, cx, cy, apparent)], []

    # At the widest view, fit the entire orbit diagram even when the focus
    # is on an outer planet. Reserve space for satellite offsets and labels.
    main = BODIES[focus.parent] if focus.parent not in (None, "sun") else focus
    dx, dy = _offset(main, main.ring)
    fit = min(cx / (1 + abs(dx)), cy / (TILT + abs(dy))) * 0.81
    scale = fit * max(1.0, OVERVIEW / distance) ** 0.275
    marker_scale = max(0.55, min(1.6, min(w / 960, h / 720)))
    pos = {"sun": (0.0, 0.0)}
    radii = {}
    for name, data in BODIES.items():
        if not extended and name in ("haumea", "ryugu") and name != body:
            continue
        if data.parent == "sun":
            radii[name] = data.ring * scale
            pos[name] = _offset(data, radii[name])

    # Local moon diagrams have a separate scale. Compress Earth–Moon, and
    # enlarge Mars–Phobos. A smooth floor keeps both pairs selectable at AU
    # scale. Non-focused satellites stay attached to their primary markers.
    for satellite, ratio in (("moon", 20.0), ("phobos", 3.0)):
        data = BODIES[satellite]
        local = body in (satellite, data.parent)
        offset = 40 * marker_scale
        radii[satellite] = hypot(offset, ratio * apparent) if local else offset
        px, py = pos[data.parent]
        dx, dy = _offset(data, radii[satellite])
        pos[satellite] = px + dx, py + dy

    # Float64 relative to focus before conversion to screen units. No solar
    # positions in kilometres are ever handed to a float32 surface shader.
    ox, oy = pos[body]
    screen = {n: (cx + (x - ox), cy + (y - oy)) for n, (x, y) in pos.items()}
    orbits = []
    for name, radius in radii.items():
        parent = BODIES[name].parent
        if parent == "sun":
            alpha = _fade(distance, 90, 400)
        elif body in (name, parent):
            alpha = (
                _fade(distance, 13, 22) if name == "moon" else _fade(distance, 1.8, 3.3)
            )
        else:
            alpha = 1.0
        alpha *= 1.0 - _fade(radius / max(w, h), 3, 4)
        if not alpha:
            continue
        x, y = screen[parent]
        # Reject huge rails in local views, or rings wholly off-screen.
        if x + radius < 0 or x - radius > w:
            continue
        if y + TILT * radius < 0 or y - TILT * radius > h:
            continue
        orbits.append(Orbit(name, _CIRCLE * radius + (x, y), alpha))

    disks = []
    for name, (x, y) in screen.items():
        if name == body:
            continue
        r = max(4.0, BODIES[name].marker * marker_scale)
        if (name, body) in (("moon", "earth"), ("earth", "moon")):
            r = max(r, apparent * BODIES[name].radius_km / focus.radius_km)
        elif name == "mars" and body == "phobos":
            # A physically sized Mars would obscure a Phobos-centred view.
            r = max(r, apparent * 1.4)
        if -r <= x <= w + r and -r <= y <= h + r:
            disks.append(Disk(name, x, y, r))
    disks.append(Disk(body, cx, cy, max(focus.marker * marker_scale, apparent, 4.0)))
    return disks, orbits


def pick(disks: list[Disk], x: float, y: float, pad: float = 4.0) -> str | None:
    """Hit a visible disk first. Extra pointer slop never hides another disk."""
    nearest, gap = None, float(pad)
    for d in reversed(disks):
        error = hypot(x - d.x, y - d.y) - d.r
        if error <= 0:
            return d.name
        if error < gap:
            nearest, gap = d.name, error
    return nearest
