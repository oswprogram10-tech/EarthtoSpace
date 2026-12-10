"""Globe picking: screen -> ray -> surface -> lat/lon -> ID-map pixel -> dense province -> region.

Two paths (A02):
- GPU (canonical while the globe is drawn with OpenGL): GlobeRenderer.pick_pixel draws the encoded id
  of one pixel with exactly the arithmetic of the visible frame, so it returns the province that frame
  drew there, edges included. It needs no surface model, so it also fits irregular bodies later.
- CPU (this module): the same ray and the same unit sphere in float64. Used without GL, for the zoom
  anchor and for checks. It agrees with the GPU except where moving the ray by about 1e-3 pixel
  crosses a texel edge or the rim: there the GPU's single-precision arithmetic may land on the other
  side (cpu_id_frame reports that margin per pixel).

Both use the CameraSnapshot of the frame that was drawn (I03) and the map contract's pixel rule
(game.geo.schema.pixel_of_latlon). The lookup itself is O(1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from game.geo.schema import pixel_of_latlon
from game.renderer.globe.camera import CameraSnapshot, basis, eye_position, latlon_of_unit, ray_from_ndc, ray_sphere


@dataclass(frozen=True, slots=True)
class SurfaceHit:
    point: tuple[float, float, float]
    lat: float
    lon: float


class SurfaceModel(Protocol):
    """A body a camera ray can hit. The unit sphere is the only one now; an irregular body (M5) gives
    its own intersect (mesh or height field) and keeps the same lat/lon -> id-map lookup."""

    def intersect(self, origin: np.ndarray, direction: np.ndarray) -> SurfaceHit | None: ...


class UnitSphere:
    def intersect(self, origin: np.ndarray, direction: np.ndarray) -> SurfaceHit | None:
        t = ray_sphere(origin, direction)
        if t is None:
            return None
        p = origin + t * direction
        lat, lon = latlon_of_unit(p)
        return SurfaceHit((float(p[0]), float(p[1]), float(p[2])), lat, lon)


UNIT_SPHERE = UnitSphere()


def surface_hit_at_ndc(snapshot: CameraSnapshot, ndc_x: float, ndc_y: float, aspect: float,
                       surface: SurfaceModel = UNIT_SPHERE) -> SurfaceHit | None:
    o, d = ray_from_ndc(snapshot, ndc_x, ndc_y, aspect)
    return surface.intersect(o, d)


def map_texel(lat: float, lon: float, w: int, h: int) -> tuple[float, float]:
    """Continuous id-map coordinates (x, y) of a point; floor() of them is the texel."""
    return ((lon + 180.0) % 360.0) / 360.0 * w, (90.0 - lat) / 180.0 * h


def dense_at_latlon(lat: float, lon: float, dense_map: np.ndarray) -> int:
    h, w = dense_map.shape
    x, y = pixel_of_latlon(np.array([lat]), np.array([lon]), w, h)
    return int(dense_map[int(y[0]), int(x[0])])


def pick(snapshot: CameraSnapshot, ndc_x: float, ndc_y: float, aspect: float, dense_map: np.ndarray,
         surface: SurfaceModel = UNIT_SPHERE) -> int:
    """Dense province under the cursor (CPU path), or -1 off the globe."""
    hit = surface_hit_at_ndc(snapshot, ndc_x, ndc_y, aspect, surface)
    if hit is None:
        return -1
    return dense_at_latlon(hit.lat, hit.lon, dense_map)


# How close to a decision boundary single precision may land on the other side (A02). Measured on the
# Natural Earth map over 18 views (distance 0.12-6, scaling 100-150 %): every GPU/CPU difference lay
# within 0.2 of these limits, so they carry a 5x margin. Both stay far below one texel / one pixel.
FLOAT32_DEG_TOL = 2e-4     # distance of the hit to a province-changing texel edge, in degrees (~22 m)
FLOAT32_PIXEL_TOL = 1e-3   # ray movement, in screen pixels, that crosses such an edge or the rim


def cpu_id_frame(snapshot: CameraSnapshot, size: tuple[int, int], dense_map: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """CPU pick of every pixel of a frame (vectorised, same formulas as pick()).

    Returns (dense ids [H, W] with -1 off the globe, uncertain [H, W] bool). A pixel is uncertain when
    its hit lies within FLOAT32_DEG_TOL degrees of an edge to another province, or when moving its ray
    by FLOAT32_PIXEL_TOL pixel crosses such an edge or the globe rim: there the GPU's float32 arithmetic
    may legitimately answer differently. Every other pixel must agree exactly."""
    w, h = int(size[0]), int(size[1])
    mh, mw = dense_map.shape
    r, u, f = basis(snapshot)
    t = np.tan(np.radians(snapshot.fov_deg) * 0.5)
    xs = 2.0 * (np.arange(w) + 0.5) / w - 1.0
    ys = 1.0 - 2.0 * (np.arange(h) + 0.5) / h
    nx, ny = np.meshgrid(xs, ys)
    d = f[None, None, :] + r[None, None, :] * (nx * t * (w / h))[..., None] + u[None, None, :] * (ny * t)[..., None]
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    o = eye_position(snapshot)
    b = d @ o
    q = o[None, None, :] - b[..., None] * d
    disc = 1.0 - np.einsum("ijk,ijk->ij", q, q)
    hit = disc >= 0.0
    pnt = q - np.sqrt(np.where(hit, disc, 0.0))[..., None] * d
    pnt /= np.linalg.norm(pnt, axis=-1, keepdims=True)
    lat = np.degrees(np.arcsin(np.clip(pnt[..., 1], -1.0, 1.0)))
    lon = np.degrees(np.arctan2(pnt[..., 0], pnt[..., 2]))
    tx, ty = map_texel(lat, lon, mw, mh)
    ix = np.floor(tx).astype(np.int64) % mw
    iy = np.clip(np.floor(ty).astype(np.int64), 0, mh - 1)
    ids = np.where(hit, dense_map[iy, ix], -1)

    def _rate(a: np.ndarray, wrap: float = 0.0) -> np.ndarray:
        """How fast a changes per screen pixel (central differences; wrapped steps for longitude)."""
        def _step(dif: np.ndarray) -> np.ndarray:
            return (dif + wrap / 2) % wrap - wrap / 2 if wrap else dif

        def _central(dif: np.ndarray, axis: int) -> np.ndarray:
            first = np.take(dif, [0], axis=axis)
            last = np.take(dif, [-1], axis=axis)
            padded = np.concatenate([first, dif, last], axis=axis)
            n = padded.shape[axis]
            return 0.5 * (np.take(padded, range(0, n - 1), axis=axis) + np.take(padded, range(1, n), axis=axis))

        gx = _central(_step(np.diff(a, axis=1)), 1)
        gy = _central(_step(np.diff(a, axis=0)), 0)
        return np.maximum(np.hypot(gx, gy), 1e-12)

    # Only texel edges with another province on the far side can change the answer.
    fx, fy = tx - np.floor(tx), ty - np.floor(ty)
    nx_i = (ix + np.where(fx < 0.5, -1, 1)) % mw
    ny_i = np.clip(iy + np.where(fy < 0.5, -1, 1), 0, mh - 1)
    dx_tex = np.where(dense_map[iy, nx_i] != dense_map[iy, ix], np.minimum(fx, 1.0 - fx), np.inf)
    dy_tex = np.where(dense_map[ny_i, ix] != dense_map[iy, ix], np.minimum(fy, 1.0 - fy), np.inf)
    edge_tex = np.where(hit, np.minimum(dx_tex, dy_tex), np.inf)
    edge_px = np.where(hit, np.minimum(dx_tex / _rate(tx, float(mw)), dy_tex / _rate(ty)), np.inf)
    rim_px = np.abs(disc) / _rate(disc)
    edge_deg = np.minimum(dx_tex * (360.0 / mw), dy_tex * (180.0 / mh))
    uncertain = (edge_deg < FLOAT32_DEG_TOL) | (np.minimum(edge_px, rim_px) < FLOAT32_PIXEL_TOL)
    return ids.astype(np.int64), uncertain


def region_of_dense(dense: int, province_region_index: np.ndarray) -> int:
    if 0 <= dense < province_region_index.shape[0]:
        return int(province_region_index[dense])
    return -1
