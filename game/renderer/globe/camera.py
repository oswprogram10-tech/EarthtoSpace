"""Orbit camera for the 3D globe (design v4.1 9.8.2) — pure NumPy, no GL or Qt.

World frame: unit sphere at the origin, +Y = north pole, longitude 0 on +Z, longitude +90 on +X.
The camera sits ``distance`` globe radii above the surface point (pitch = lat, yaw = lon) and looks at
the centre. Everything that depends on the camera takes an immutable CameraSnapshot, so a rendered
frame and the picks made against it can share exactly the same camera (I03).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

PITCH_LIMIT = 85.0
# TODO(balance): presentation values (not game rules) — zoom range, step and drag speed.
DIST_MIN = 0.12
DIST_MAX = 6.0
DIST_DEFAULT = 2.2
ZOOM_STEP = 0.87  # distance multiplier per wheel notch (zoom in)
DRAG_DEG_PER_PX = 0.18  # at distance 1.0; scales with distance


@dataclass(frozen=True, slots=True)
class CameraSnapshot:
    yaw_deg: float
    pitch_deg: float
    distance: float
    fov_deg: float = 35.0
    site: float = 0.0

    @property
    def lift(self):
        # Keep the last wheel interval at full height. The camera still orbits
        # continuously and the original outer fade is unchanged below site .78.
        t = min(1., max(0., (self.site - .78) / .12))
        return self.site + (1.-self.site) * t*t*(3.-2.*t)


def wrap_deg(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def unit_of_latlon(lat_deg: float | np.ndarray, lon_deg: float | np.ndarray) -> np.ndarray:
    la, lo = np.deg2rad(lat_deg), np.deg2rad(lon_deg)
    return np.stack([np.cos(la) * np.sin(lo), np.sin(la), np.cos(la) * np.cos(lo)], axis=-1)


def latlon_of_unit(p: np.ndarray) -> tuple[float, float]:
    p = np.asarray(p, dtype=np.float64)
    n = p / np.linalg.norm(p)
    return math.degrees(math.asin(max(-1.0, min(1.0, float(n[1]))))), math.degrees(math.atan2(float(n[0]), float(n[2])))


def eye_position(s: CameraSnapshot) -> np.ndarray:
    target = unit_of_latlon(s.pitch_deg, s.yaw_deg)
    if s.site:
        # Orbit the geographic target instead of moving the target under the cursor.
        return target - basis(s)[2] * s.distance * (1.0 - .74 * s.site)
    return target * (1.0 + s.distance)


def basis(s: CameraSnapshot) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(right, up, forward) unit vectors of the camera."""
    if s.site:
        angle = math.radians(60 * s.site)
        r = unit_of_latlon(0., s.yaw_deg + 90.)
        nadir = -unit_of_latlon(s.pitch_deg, s.yaw_deg)
        north = np.cross(r, nadir)
        f = math.cos(angle)*nadir + math.sin(angle)*north
        return r, np.cross(r, f), f
    eye = eye_position(s)
    f = -eye / np.linalg.norm(eye)
    r = np.cross(f, np.array([0.0, 1.0, 0.0]))
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return r, u, f


def view_matrix(s: CameraSnapshot) -> np.ndarray:
    r, u, f = basis(s)
    eye = eye_position(s)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = r, u, -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


def clip_planes(s: CameraSnapshot) -> tuple[float, float]:
    near = max(1e-4, s.distance * (0.025 if s.site else 0.2))
    far = s.distance + 3.0
    return near, far


def proj_matrix(s: CameraSnapshot, aspect: float) -> np.ndarray:
    near, far = clip_planes(s)
    t = 1.0 / math.tan(math.radians(s.fov_deg) * 0.5)
    m = np.zeros((4, 4))
    m[0, 0] = t / aspect
    m[1, 1] = t
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = 2.0 * far * near / (near - far)
    m[3, 2] = -1.0
    return m


def mvp_matrix(s: CameraSnapshot, aspect: float) -> np.ndarray:
    return proj_matrix(s, aspect) @ view_matrix(s)


def ray_from_ndc(s: CameraSnapshot, x: float, y: float, aspect: float) -> tuple[np.ndarray, np.ndarray]:
    r, u, f = basis(s)
    t = math.tan(math.radians(s.fov_deg) * 0.5)
    d = f + r * (x * t * aspect) + u * (y * t)
    return eye_position(s), d / np.linalg.norm(d)


def ray_sphere(origin: np.ndarray, direction: np.ndarray, radius: float = 1.0) -> float | None:
    """Smallest positive t with |origin + t*direction| = radius (direction is unit length).

    Uses the closest point q of the ray to the centre (disc = r^2 - |q|^2), which stays accurate at the
    rim where b*b - c cancels; the globe shader uses the same form."""
    b = float(np.dot(origin, direction))
    q = origin - b * direction
    disc = radius * radius - float(np.dot(q, q))
    if disc < 0.0:
        return None
    sq = math.sqrt(disc)
    for t in (-b - sq, -b + sq):
        if t > 1e-9:
            return t
    return None


def latlon_at_ndc(s: CameraSnapshot, x: float, y: float, aspect: float, radius: float = 1.) -> tuple[float, float] | None:
    o, d = ray_from_ndc(s, x, y, aspect)
    t = ray_sphere(o, d, radius)
    if t is None:
        return None
    return latlon_of_unit(o + t * d)


def project_latlon(s: CameraSnapshot, lat: np.ndarray, lon: np.ndarray, aspect: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """NDC x, y of surface points and whether each faces the camera (front hemisphere)."""
    p = unit_of_latlon(np.asarray(lat, dtype=np.float64), np.asarray(lon, dtype=np.float64)).reshape(-1, 3)
    hom = np.concatenate([p, np.ones((p.shape[0], 1))], axis=1) @ mvp_matrix(s, aspect).T
    w = hom[:, 3]
    eye = eye_position(s)
    visible = (np.einsum("ij,ij->i", p, eye[None, :] - p) > 0.0) & (w > 0.0)
    return hom[:, 0] / np.where(w == 0, 1, w), hom[:, 1] / np.where(w == 0, 1, w), visible


def ndc_of_pixel(px: float, py: float, w: int, h: int) -> tuple[float, float]:
    return 2.0 * (px + 0.5) / w - 1.0, 1.0 - 2.0 * (py + 0.5) / h


class OrbitCamera:
    """Mutable camera driven by the widget; snapshot() freezes it for a frame."""

    def __init__(self, yaw_deg: float = 10.0, pitch_deg: float = 30.0, distance: float = DIST_DEFAULT, fov_deg: float = 35.0) -> None:
        self.mesh_enabled = False
        self.home = (yaw_deg, pitch_deg, distance)
        self.yaw_deg, self.pitch_deg, self.distance, self.fov_deg = yaw_deg, pitch_deg, distance, fov_deg

    def snapshot(self) -> CameraSnapshot:
        k = max(0., min(1., (.22-self.distance)/.1)) if self.mesh_enabled else 0.
        return CameraSnapshot(self.yaw_deg, self.pitch_deg, self.distance, self.fov_deg, k*k*(3.-2.*k))

    def reset(self) -> None:
        self.yaw_deg, self.pitch_deg, self.distance = self.home

    def look_at(self, lat: float, lon: float, distance: float | None = None) -> None:
        self.pitch_deg = max(-PITCH_LIMIT, min(PITCH_LIMIT, lat))
        self.yaw_deg = wrap_deg(lon)
        if distance is not None:
            self.distance = max(DIST_MIN, min(DIST_MAX, distance))

    def rotate_by(self, dx_px: float, dy_px: float, viewport_h: int) -> None:
        k = DRAG_DEG_PER_PX * self.distance * (600.0 / max(1, viewport_h))
        self.yaw_deg = wrap_deg(self.yaw_deg - dx_px * k)
        self.pitch_deg = max(-PITCH_LIMIT, min(PITCH_LIMIT, self.pitch_deg + dy_px * k))

    def zoom_at(self, steps: float, ndc_x: float, ndc_y: float, aspect: float,
                surface: np.ndarray | None = None, drawn: CameraSnapshot | None = None) -> None:
        """Wheel zoom keeping the surface point under the cursor fixed on screen (centre if off-globe)."""
        elevation = 0.
        if surface is not None and drawn is not None and drawn.site > 0.:
            target = latlon_of_unit(surface)
            # Convert the displayed radial offset back to full site scale. Multiple
            # wheel events may accumulate before the next frame is presented.
            elevation = max(0., float(np.linalg.norm(surface)) - 1.) / drawn.lift
        else:
            target = latlon_at_ndc(self.snapshot(), ndc_x, ndc_y, aspect)
        self.distance = max(DIST_MIN, min(DIST_MAX, self.distance * (ZOOM_STEP ** steps)))
        if target is None:
            return
        for _ in range(12):
            snap = self.snapshot()
            now = latlon_at_ndc(snap, ndc_x, ndc_y, aspect, 1. + snap.lift * elevation)
            if now is None:
                return
            dlat = target[0] - now[0]
            dlon = wrap_deg(target[1] - now[1])
            if abs(dlat) < 1e-5 and abs(dlon) < 1e-5:
                return
            self.yaw_deg = wrap_deg(self.yaw_deg + dlon)
            self.pitch_deg = max(-PITCH_LIMIT, min(PITCH_LIMIT, self.pitch_deg + dlat))
