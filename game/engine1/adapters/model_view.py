"""Inspection view and checks for the 42 registered bodies (display only, default OFF with the model hook).

The explore scene has positions for 10 bodies only (assets/engine1/earthtospace_scene.json); the other 32 IDs of
the body table have no orbit in the engine yet. ``inspection_frame`` therefore draws any of the 42 on its own: the
star at the origin, the body 1 AU away, no spin (body-fixed axes = world axes, so a camera at yaw 0 looks at
longitude 0 and one at pitch 90 at the north pole), through the same ``build_frame`` and ``EngineRenderer`` as the
explore page. The sun stands about 30 degrees east of longitude 0 and 20 degrees north of the equatorial plane. Used by
tools/m5d_body_render_check.py and the tests; the page itself does not open it.

Checks (numbers for a person, and pass/fail where a rule is clear):
* ``ring_check``: the rings are a flat part in the body's equatorial plane, at the radii of the existing view;
* ``orientation_check``: the prime meridian, the north pole and the handedness of a textured globe, by comparing the
  model's own texture with a reference map (Earth: the game's land/sea map) under the 8 ways a map can be put on
  wrongly (turned by 90/180/270 degrees of longitude, mirrored, upside down);
* ``near_far_check``: the Moon's near side (dark maria) faces longitude 0;
* ``scale_check``: the mesh in metres (pack unit applied) against main's radius (catches a 1000x unit mistake). The
  mesh's radius is the geometric mean of the semi-axes of the ellipsoid fitted to its body vertices (= the volume-
  equivalent radius of an ellipsoid), so a tri-axial body such as Haumea (1161 x 852 x 513 km) is judged by its
  shape and not by how its vertices happen to be spread. The model itself is never rescaled.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

import numpy as np

from game.body_assets import contract as C

from ..assets import AssetStore
from ..body_mesh import BodyMesh, sample_surface
from ..camera import OrbitState
from ..frame import LodState, RenderFrame, build_frame
from ..lod import LodSelector
from ..nav import BODY, Navigator, View
from ..scene import BodySpec, Orbit, RingSpec, Scene
from . import earthtospace as A

AU = 1.495978707e11
SUN_PHASE_DEG = 120.0  # the sun east of longitude 0 (see module doc)
SUN_TILT_DEG = -25.0  # orbit tilt: the sun ends up about 20 degrees NORTH of the equator (poles, ring faces lit)
FORCE = {0: (1e30, 2e30), 1: (-1.0, 1e30), 2: (-2.0, -1.0)}  # LodSelector thresholds that hold one engine level
RING_TOL = 0.15  # equatorial radii: model ring edges against the existing view's. TODO(balance): presentation check
ORIENT_MIN = 0.75  # land/sea agreement the right orientation must reach. TODO(balance): presentation check
IRREGULAR_SCALE = (0.75, 1.35)  # small irregular bodies: mesh radius / main's radius. TODO(balance)
ROUND_SCALE = (0.97, 1.03)
FIT_RMS_MAX = 0.05  # ellipsoid fit: rms of (|M^1/2 (v - c)| - 1) above this = not an ellipsoid. TODO(balance)


def _engine_spec() -> dict:
    return A.load_spec()


def inspection_scene(body_id: str, table=None) -> Scene:
    """The star and ``body_id`` (any of the 42). Radii and rings as the explore scene has them where it has the
    body, otherwise main's table (equatorial where known)."""
    table = table or C.body_table()
    ref = table[body_id]
    spec = _engine_spec()
    sun = spec["bodies"]["sun"]
    known = spec["bodies"].get(body_id)
    radius = float(known["radius_m"]) if known else (ref.radius_m if ref.radius_kind == "equatorial" else ref.mean_radius_m)
    flat = float(known.get("flattening", 0.0)) if known else float(ref.flattening)
    rings = A._rings_from(known["rings_from"]) if known and known.get("rings_from") else None
    star = BodySpec("sun", "sun", "star", float(sun["radius_m"]), surface="star", color=tuple(sun.get("color", (1, 0.9, 0.7))))
    if body_id == "sun":
        return Scene({"sun": star})
    body = BodySpec(body_id, ref.name_ko, "planet", radius, "sun", Orbit(AU, 1e15, SUN_PHASE_DEG, SUN_TILT_DEG), flattening=flat,
                    surface="flat", color=(0.55, 0.55, 0.55), rings=rings)
    return Scene({"sun": star, body_id: body})


@dataclass(frozen=True)
class Shot:
    name: str
    yaw_deg: float
    pitch_deg: float


SHOTS = (Shot("lon0", 0.0, 0.0), Shot("north", 0.0, 89.0), Shot("oblique", 35.0, 24.0))


def inspection_frame(models, body_id: str, level: int, shot: Shot, w: int, h: int, distance_m: float | None = None,
                     table=None) -> RenderFrame:
    """One frame of ``body_id`` at engine ``level`` (forced), from ``shot``. ``models`` None: the existing view."""
    sc = inspection_scene(body_id, table)
    nav = Navigator(sc)
    t = 0.0
    view = View(BODY, body_id)
    nav.stack.append(view)
    b = sc.bodies[body_id]
    frame_r = b.radius_m * (b.rings.outer if b.rings is not None else 1.0)
    if models is not None:
        mesh = models.mesh(body_id, C.glb_lod(level)) if level in C.GLB_LODS else None
        if mesh is not None:
            frame_r = max(frame_r, float(np.abs(mesh.extent()).max()) * models_unit(models, body_id, level))
    nav.orbits[view] = OrbitState(shot.yaw_deg, shot.pitch_deg, distance_m or frame_r * 2.9, 40.0)
    lod = LodState()
    lod.bodies[body_id] = LodSelector(FORCE[level])
    lod.bodies["sun"] = LodSelector(FORCE[level])
    cam = nav.camera(view, t, OrbitState(shot.yaw_deg, shot.pitch_deg, distance_m or frame_r * 2.9, 40.0))
    return build_frame(nav, view, cam, t, w, h, lod, AssetStore(), models=models)


def models_unit(models, body_id: str, level: int) -> float:
    m = models.registry.model(body_id, level)
    return m.metres_per_unit if m is not None else 1.0


# ---------------------------------------------------------------------------------------------- checks
def fit_ellipsoid(v: np.ndarray) -> dict | None:
    """Least-squares ellipsoid (any centre and orientation) through points ``v`` (N, 3): {"centre", "axes" (semi-axes,
    largest first, input units), "rms"}; None when the points do not describe one (too few, flat, or not definite)."""
    v = np.asarray(v, np.float64)
    v = np.unique(v, axis=0)
    if len(v) < 9:
        return None
    s = float(np.abs(v).max()) or 1.0
    x, y, z = (v / s).T  # scaled to about 1 for a well-conditioned system
    d = np.stack([x * x, y * y, z * z, 2 * x * y, 2 * x * z, 2 * y * z, 2 * x, 2 * y, 2 * z], 1)
    p, *_ = np.linalg.lstsq(d, np.ones(len(v)), rcond=None)
    a = np.array([[p[0], p[3], p[4]], [p[3], p[1], p[5]], [p[4], p[5], p[2]]])
    if abs(np.linalg.det(a)) < 1e-12:
        return None
    c = -np.linalg.solve(a, p[6:9])
    k = 1.0 + c @ a @ c
    if not np.isfinite(k) or k <= 0:
        return None
    lam = np.linalg.eigvalsh(a / k)
    if lam.min() <= 0:
        return None
    m = a / k
    q = np.sqrt(np.maximum(np.einsum("ni,ij,nj->n", v / s - c, m, v / s - c), 0.0))
    return {"centre": c * s, "axes": np.sort(1.0 / np.sqrt(lam))[::-1] * s, "rms": float(np.sqrt(np.mean((q - 1.0) ** 2)))}


def scale_check(mesh: BodyMesh, metres_per_unit: float, ref) -> dict:
    """The mesh radius in metres against main's radius. Radius = geometric mean of the fitted ellipsoid's semi-axes;
    if the body vertices are not an ellipsoid (an irregular body), the mean vertex distance is used and said so."""
    body = [p.vertices[:, :3] for p in mesh.parts if p.kind == "body"] or [p.vertices[:, :3] for p in mesh.parts]
    fit = fit_ellipsoid(np.concatenate(body))
    vm = mesh.body_radius * metres_per_unit
    if fit is not None and fit["rms"] <= FIT_RMS_MAX:
        axes = fit["axes"] * metres_per_unit
        r_m, method = float(np.prod(axes) ** (1.0 / 3.0)), "ellipsoid_geometric_mean"
    else:
        axes, r_m, method = None, vm, "mean_vertex_distance"
    k = r_m / ref.mean_radius_m
    lo, hi = IRREGULAR_SCALE if ref.irregular_shape else ROUND_SCALE
    return {"radius_m": r_m, "method": method, "main_radius_m": ref.mean_radius_m, "main_radius_kind": ref.radius_kind,
            "main_radius_basis": ref.radius_basis,
            "ratio": k, "ellipsoid_semi_axes_m": None if axes is None else [float(x) for x in axes],
            "ellipsoid_fit_rms": None if fit is None else fit["rms"], "mean_vertex_radius_m": vm,
            "mean_vertex_ratio": vm / ref.mean_radius_m,
            "extent_m": [float(x) * metres_per_unit for x in mesh.extent("body")], "ok": bool(lo <= k <= hi)}


def ring_check(mesh: BodyMesh, spec_ring: RingSpec | None) -> dict:
    """Ring edges in equatorial radii of the model's own body (largest X/Z half-axis of the body parts)."""
    out = {"ring_part": mesh.ring is not None, "expected": None if spec_ring is None else [spec_ring.inner, spec_ring.outer]}
    if mesh.ring is None:
        out["ok"] = spec_ring is None
        return out
    e = mesh.extent("body")
    inner, outer = (x / max(e[0], e[2]) for x in mesh.ring)
    flat = max(float(np.abs(p.vertices[:, 1]).max()) for p in mesh.parts if p.kind == "ring") / mesh.ring[1]
    out.update(inner_eq_radii=float(inner), outer_eq_radii=float(outer), thickness_over_outer=float(flat),
               blend=[p.alpha_mode for p in mesh.parts if p.kind == "ring"])
    out["ok"] = bool(spec_ring is not None and abs(inner - spec_ring.inner) <= RING_TOL
                     and abs(outer - spec_ring.outer) <= RING_TOL)
    return out


ORIENTATIONS = {"as_is": lambda la, lo: (la, lo), "lon+90": lambda la, lo: (la, lo + 90.0),
                "lon+180": lambda la, lo: (la, lo + 180.0), "lon+270": lambda la, lo: (la, lo + 270.0),
                "mirrored": lambda la, lo: (la, -lo), "mirrored+180": lambda la, lo: (la, 180.0 - lo),
                "upside_down": lambda la, lo: (-la, lo), "upside_down+180": lambda la, lo: (-la, lo + 180.0)}


def _grid(step: float = 4.0, max_lat: float = 60.0):
    la, lo = np.meshgrid(np.arange(-max_lat, max_lat + 1e-9, step), np.arange(-180.0, 180.0, step), indexing="ij")
    return la.reshape(-1), lo.reshape(-1)


def _wrap(lo):
    return (np.asarray(lo) + 180.0) % 360.0 - 180.0


def water_of(rgba: np.ndarray) -> np.ndarray:
    """1 where a linear colour reads as open water (blue above red and green), 0 land, NaN no surface."""
    w = ((rgba[:, 2] > rgba[:, 0] * 1.05) & (rgba[:, 2] > rgba[:, 1] * 0.95)).astype(np.float64)
    return np.where(np.isnan(rgba[:, 0]), np.nan, w)


def orientation_check(mesh: BodyMesh, reference) -> dict:
    """``reference(lat, lon) -> 0/1`` (1 = water). The model's colours at (lat, lon) are compared with the
    reference at the 8 placements; the correct globe agrees best with ``as_is``."""
    la, lo = _grid()
    model = water_of(sample_surface(mesh, la, lo))
    ok = ~np.isnan(model)
    scores = {}
    for name, f in ORIENTATIONS.items():
        a, b = f(la, lo)
        ref = reference(np.asarray(a, np.float64), _wrap(b))
        scores[name] = float((model[ok] == ref[ok]).mean()) if ok.any() else 0.0
    best = max(scores, key=scores.get)
    return {"agreement": scores, "best": best, "hit_fraction": float(ok.mean()),
            "ok": bool(best == "as_is" and scores["as_is"] >= ORIENT_MIN and ok.mean() > 0.9)}


def earth_reference(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """The game's own land/sea map (assets/maps/earth, hash-checked by the explore adapter)."""
    return (A.sample_equirect(A.earth_water(), lat, lon) > 0.5).astype(np.float64)


def near_far_check(mesh: BodyMesh) -> dict:
    """Mean linear brightness of the hemisphere around longitude 0 against the one around 180 (the Moon: the near
    side holds most of the dark maria)."""
    la, lo = _grid(4.0, 60.0)
    c = sample_surface(mesh, la, lo)
    y = 0.2126 * c[:, 0] + 0.7152 * c[:, 1] + 0.0722 * c[:, 2]
    near = np.abs(_wrap(lo)) <= 60.0
    far = np.abs(_wrap(lo)) >= 120.0
    a, b = float(np.nanmean(y[near])), float(np.nanmean(y[far]))
    return {"near_mean": a, "far_mean": b, "ratio": a / b if b > 0 else math.nan, "ok": bool(b > 0 and a / b < 0.97)}


def pole_check(mesh: BodyMesh, flattening: float) -> dict:
    """Polar half-axis (Y) over equatorial (X, Z): 1 - flattening."""
    e = mesh.extent("body")
    k = float(e[1] / max(e[0], e[2]))
    return {"polar_over_equatorial": k, "expected": 1.0 - flattening, "ok": bool(abs(k - (1.0 - flattening)) <= 0.004)}


def spec_rings(body_id: str) -> RingSpec | None:
    known = _engine_spec()["bodies"].get(body_id)
    return A._rings_from(known["rings_from"]) if known and known.get("rings_from") else None


def table_json() -> str:
    """The 42 IDs and which of them the explore scene can place (for the check report)."""
    spec = _engine_spec()
    return json.dumps({b: b in spec["bodies"] for b in C.body_table()}, ensure_ascii=False)
