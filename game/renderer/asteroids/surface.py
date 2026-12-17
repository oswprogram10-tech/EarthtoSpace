"""Lazy, body-scoped loader. No game state or Earth province IDs are accessed."""

from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import numpy as np

BODIES = ("bennu", "ryugu", "vesta", "psyche", "apophis")
ALIASES = {"neo_bennu": "bennu", "asteroid_psyche": "psyche"}


def pack_root():
    from build.numba_cache import resolve_resource

    return resolve_resource("assets/maps/asteroids")


def available(root=None):
    try:
        base = Path(root) if root is not None else pack_root()
    except FileNotFoundError:
        return ()
    return tuple(
        k
        for k in BODIES
        if (base / k / "surface_runtime_manifest.json").is_file()
        and (base / k / "surface_provinces.npz").is_file()
    )


@dataclass(slots=True)
class Surface:
    meta: dict
    vertices_km: np.ndarray
    triangles: np.ndarray
    plate_id: np.ndarray
    face_province_index: np.ndarray
    province_area_km2: np.ndarray
    adjacency: np.ndarray
    province_index: np.ndarray

    @property
    def body_id(self):
        return self.meta["body_id"]

    @property
    def array_bytes(self):
        return sum(getattr(self, key).nbytes for key in self.__slots__ if key != "meta")

    def uid(self, index):
        if not 1 <= index <= self.meta["count"]:
            raise IndexError(index)
        return f"{self.body_id}:{index}"

    def neighbors(self, index):
        self.uid(index)
        a, b = self.adjacency.T
        return tuple(self.uid(i) for i in sorted([*b[a == index], *a[b == index]]))

    def lookup_cell(self, lat, lon):
        """Coarse exchange grid only. Use render.pick for precise screen selection."""
        if not -90 <= lat <= 90 or not np.isfinite(lon):
            raise ValueError("invalid surface coordinates")
        h, w = self.province_index.shape
        row = min(h - 1, int((90 - lat) * h / 180))
        col = int((lon + 180) % 360 * w / 360) % w
        return self.uid(self.province_index[row, col])

    def hit(self, face):
        """Zero-based triangle to stable province and native DSK plate."""
        if not 0 <= face < len(self.triangles):
            raise IndexError(face)
        i = int(self.face_province_index[face])
        pos = self.vertices_km[self.triangles[face]].mean(0, dtype=np.float64)
        x, y, z = pos
        return dict(
            body_id=self.body_id,
            index=i,
            province_id=self.uid(i),
            face=face,
            plate_id=int(self.plate_id[face]),
            xyz_km=pos.tolist(),
            latitude=float(np.degrees(np.arctan2(z, np.hypot(x, y)))),
            longitude=float((np.degrees(np.arctan2(y, x)) + 180) % 360 - 180),
            delta_km=float(np.linalg.norm(pos) - self.meta["radius_km"]),
            area_km2=float(self.province_area_km2[i - 1]),
        )


def load(key, root=None):
    key = ALIASES.get(key, key)
    if key not in BODIES:
        raise KeyError(key)
    folder = (Path(root) if root is not None else pack_root()) / key
    meta = json.loads((folder / "surface_runtime_manifest.json").read_text(encoding="utf8"))
    if meta["body_id"] != key or meta["schema_version"] != 1:
        raise ValueError("incompatible surface")
    with (folder / "surface_provinces.npz").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != meta["payload_sha256"]:
            raise ValueError("surface checksum mismatch")
        stream.seek(0)
        with np.load(stream, allow_pickle=False) as z:
            obj = Surface(meta, **{k: z[k] for k in Surface.__slots__ if k != "meta"})
    ids = obj.face_province_index
    if (
        len(ids) != len(obj.triangles)
        or len(ids) >= 2**22
        or ids.min() != 1
        or ids.max() != meta["count"]
        or meta["count"] >= 1024
        or obj.triangles.min() < 0
        or obj.triangles.max() >= len(obj.vertices_km)
    ):
        raise ValueError("invalid face map")
    return obj


class MeshModel:
    """EarthtoSpace SurfaceModel protocol. Exact mesh ray, for occasional CPU queries.
    Returns normalized game-world coordinates, or the authoritative hit plus distance.
    Dense-map API treats -1 as empty. Never pass these IDs to an Earth region editor.
    """

    def __init__(self, surface):
        self.surface = surface
        self.scale = float(np.max(np.linalg.norm(surface.vertices_km, axis=1)))

    def trace(self, origin, direction):
        o = np.asarray(origin, dtype=np.float64)[[2, 0, 1]] * self.scale
        d = np.asarray(direction, dtype=np.float64)[[2, 0, 1]]
        d = d / np.linalg.norm(d)
        s = self.surface
        best, face = np.inf, None
        dot = lambda a, b: np.einsum("ij,ij->i", a, b)
        for start in range(0, len(s.triangles), 16384):
            a, b, c = s.vertices_km[s.triangles[start : start + 16384]].astype(float).transpose(1, 0, 2)
            e1, e2 = b - a, c - a
            p = np.cross(d, e2)
            det = dot(e1, p)
            tvec = o - a
            q = np.cross(tvec, e1)
            with np.errstate(divide="ignore", invalid="ignore"):
                u = dot(tvec, p) / det
                v = np.einsum("ij,j->i", q, d) / det
                t = dot(e2, q) / det
            ok = (u >= -1.0e-9) & (v >= -1.0e-9) & (u + v <= 1 + 1.0e-9) & (t > 0) & (t < best)
            if ok.any():
                local = np.argmin(np.where(ok, t, np.inf))
                best = t[local]
                face = start + int(local)
        if face is None:
            return None
        return (o + best * d)[[1, 2, 0]] / self.scale, s.hit(face)

    def intersect(self, origin, direction):
        from game.renderer.globe.picking import SurfaceHit
        from game.renderer.globe.camera import latlon_of_unit

        result = self.trace(origin, direction)
        if result is None:
            return None
        p, _ = result
        return SurfaceHit(tuple(p), *latlon_of_unit(p))

    def dense_map(self):
        return self.surface.province_index - 1
