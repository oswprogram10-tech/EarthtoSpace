"""Float64 camera, camera-relative matrices and transitions.

A camera is an eye and a target in one space's coordinates (float64). The view matrix handed to the GPU is a
rotation only: the eye is the render origin (see coords.to_render), so the translation never loses precision.
Transitions interpolate (target, direction, distance): target linearly in float64, direction by slerp and
distance geometrically, with an optional pull-back mid-flight so a long hop (one body to another) shows both.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class OrbitState:
    """Orbit around a focus in a space: angles in that space's basis, distance in the space's units."""

    yaw_deg: float = 0.0
    pitch_deg: float = 20.0
    distance: float = 3.0
    fov_deg: float = 40.0

    def clamped(self, dmin: float, dmax: float, pmin: float = -89.0, pmax: float = 89.0) -> "OrbitState":
        return replace(self, pitch_deg=min(pmax, max(pmin, self.pitch_deg)),
                       distance=min(dmax, max(dmin, self.distance)), yaw_deg=(self.yaw_deg + 180.0) % 360.0 - 180.0)


@dataclass(frozen=True)
class Camera:
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float] = (0.0, 1.0, 0.0)
    fov_deg: float = 40.0

    @property
    def eye64(self) -> np.ndarray:
        return np.asarray(self.eye, np.float64)

    @property
    def target64(self) -> np.ndarray:
        return np.asarray(self.target, np.float64)

    def basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        f = self.target64 - self.eye64
        f /= np.linalg.norm(f)
        up = np.asarray(self.up, np.float64)
        r = np.cross(f, up)
        if np.linalg.norm(r) < 1e-9:  # looking along up: pick any side
            r = np.cross(f, np.array([1.0, 0.0, 0.0]) if abs(f[0]) < 0.9 else np.array([0.0, 0.0, 1.0]))
        r /= np.linalg.norm(r)
        u = np.cross(r, f)
        return r, u, f

    def view_rotation(self) -> np.ndarray:
        """4x4 float32 view matrix with no translation (camera-relative rendering)."""
        r, u, f = self.basis()
        m = np.eye(4)
        m[0, :3], m[1, :3], m[2, :3] = r, u, -f
        return m.astype(np.float32)

    def ray(self, ndc_x: float, ndc_y: float, aspect: float) -> np.ndarray:
        r, u, f = self.basis()
        t = math.tan(math.radians(self.fov_deg) * 0.5)
        d = f + r * ndc_x * t * aspect + u * ndc_y * t
        return d / np.linalg.norm(d)

    def project(self, p, aspect: float) -> tuple[float, float, float] | None:
        """NDC (x, y) and view depth of a point in this camera's space, or None behind the camera."""
        r, u, f = self.basis()
        v = np.asarray(p, np.float64) - self.eye64
        z = float(np.dot(v, f))
        if z <= 0.0:
            return None
        t = math.tan(math.radians(self.fov_deg) * 0.5)
        return float(np.dot(v, r) / (z * t * aspect)), float(np.dot(v, u) / (z * t)), z


def perspective(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    m = np.zeros((4, 4))
    m[0, 0], m[1, 1] = f / aspect, f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = 2.0 * far * near / (near - far)
    m[3, 2] = -1.0
    return m.astype(np.float32)


def orbit_camera(focus, basis: np.ndarray, st: OrbitState) -> Camera:
    """basis: 3x3, columns = the space's (x, up, z) axes at the focus."""
    y, p = math.radians(st.yaw_deg), math.radians(st.pitch_deg)
    d_local = np.array([math.cos(p) * math.sin(y), math.sin(p), math.cos(p) * math.cos(y)])
    b = np.asarray(basis, np.float64)
    eye = np.asarray(focus, np.float64) + b @ d_local * st.distance
    return Camera(tuple(eye), tuple(np.asarray(focus, np.float64)), tuple(b[:, 1]), st.fov_deg)


def ease(s: float) -> float:
    s = min(1.0, max(0.0, s))
    return s * s * (3.0 - 2.0 * s)


def _slerp(a: np.ndarray, b: np.ndarray, s: float) -> np.ndarray:
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    c = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if c > 0.9995:
        v = a + (b - a) * s
        return v / np.linalg.norm(v)
    th = math.acos(c)
    return (math.sin((1 - s) * th) * a + math.sin(s * th) * b) / math.sin(th)


@dataclass(frozen=True)
class CameraPath:
    """From camera a to camera b (same space). pull_back > 0 lifts the distance mid-flight."""

    a: Camera
    b: Camera
    pull_back: float = 0.0

    def at(self, s: float) -> Camera:
        e = ease(s)
        ta, tb = self.a.target64, self.b.target64
        da, db = self.a.eye64 - ta, self.b.eye64 - tb
        la, lb = float(np.linalg.norm(da)), float(np.linalg.norm(db))
        tgt = ta + (tb - ta) * e
        dist = math.exp(math.log(la) + (math.log(lb) - math.log(la)) * e) * (1.0 + self.pull_back * math.sin(math.pi * e))
        d = _slerp(da, db, e) * dist
        up = _slerp(np.asarray(self.a.up, float), np.asarray(self.b.up, float), e)
        fov = self.a.fov_deg + (self.b.fov_deg - self.a.fov_deg) * e
        return Camera(tuple(tgt + d), tuple(tgt), tuple(up), fov)
