"""Moon-specific data bridge. No simulation IDs or ownership are inferred."""

import hashlib
import json
import math
from pathlib import Path

import numpy as np
from game.geo.schema import KIND_CODE, GeoData
from game.renderer.globe.picking import dense_at_latlon, pick

ROOT = Path(__file__).resolve().parents[2] / "assets/maps/moon"


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def interpolate(grid, x, y, wrap=False):
    h, w = grid.shape
    i, j = math.floor(x), math.floor(y)
    ax, ay = x - i, y - j
    u = (i + 1) % w if wrap else min(i + 1, w - 1)
    v = min(j + 1, h - 1)
    return (1 - ay) * ((1 - ax) * float(grid[j, i]) + ax * float(grid[j, u])) + ay * (
        (1 - ax) * float(grid[v, i]) + ax * float(grid[v, u])
    )


class MoonSurface:
    radius_km = 1737.4

    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.manifest = json.loads((self.root / "surface_runtime_manifest.json").read_text("utf8"))
        m = self.manifest
        if (m["schema_version"], m["body_id"], m["count"]) != (1, "moon", 20349):
            raise ValueError("Moon version or count mismatch")
        for path in ("surface_provinces.npz", "manifest.json", "data/lola8.i16le"):
            self.check(path)
        self.terrain = json.loads((self.root / "manifest.json").read_text("utf8"))
        self.marker = self.terrain["marker"]
        self.lola = np.memmap(self.root / "data/lola8.i16le", mode="r", dtype="<i2", shape=(1440, 2880))
        self._nac = None
        with np.load(self.root / "surface_provinces.npz", allow_pickle=False) as f:
            ids = f["province_index"]
            if (
                ids.dtype != np.dtype("<i4")
                or ids.shape != (2048, 4096)
                or ids.min() != 1
                or ids.max() != m["count"]
            ):
                raise ValueError("Moon index grid invalid")
            self.dense_map = ids.astype(np.int16)
            self.dense_map -= 1
            del ids
            n = m["count"]
            codes = tuple("moon:" + str(i) for i in range(1, n + 1))
            self.geo = GeoData(
                map_id="moon",
                width=4096,
                height=2048,
                province_uid=np.arange(1, n + 1, dtype=np.int32),
                province_kind=np.full(n, KIND_CODE["land"], np.int8),
                province_state_idx=np.full(n, -1, np.int32),
                province_latlon=f["center_latlon"],
                province_area_km2=f["area_km2"],
                province_coastal=np.zeros(n, np.int8),
                neighbor_ptr=f["adjacency_offset"],
                neighbor_idx=f["adjacency_index"] - 1,
                province_codes=codes,
                province_names=codes,
                state_codes=(),
                state_names=(),
                canals=(),
                raw={},
            )
        self.dense_map.flags.writeable = False

    def check(self, name):
        if digest(self.root / name) != self.manifest["sha256"][name]:
            raise ValueError("Moon payload checksum mismatch: " + name)

    @property
    def nac(self):
        if self._nac is None:
            self.check("data/apollo11.i16le")
            self._nac = np.memmap(
                self.root / "data/apollo11.i16le", mode="r", dtype="<i2", shape=(801, 801)
            )
        return self._nac

    def uid(self, dense):
        return self.geo.province_codes[dense] if 0 <= dense < self.geo.n_provinces else None

    def neighbors(self, dense):
        if self.uid(dense) is None:
            raise IndexError(dense)
        a, b = self.geo.neighbor_ptr[dense : dense + 2]
        return self.geo.neighbor_idx[a:b]

    def locate(self, lat, lon):
        if not -90 <= lat <= 90 or not math.isfinite(lon):
            raise ValueError("Invalid ME coordinate")
        return dense_at_latlon(lat, lon, self.dense_map)

    def select_ray(self, snapshot, ndc_x, ndc_y, aspect):
        return self.uid(pick(snapshot, ndc_x, ndc_y, aspect, self.dense_map))

    def elevation(self, lat, lon):
        if not -90 <= lat <= 90 or not math.isfinite(lon):
            raise ValueError("Invalid ME coordinate")
        lon = (lon + 180) % 360 - 180
        p = self.terrain["patch"]
        x0, y0 = p["firstCenterLonLat_deg"]
        dx, dy = p["stepLonLat_deg"]
        x, y = (lon - x0) / dx, (lat - y0) / dy
        if -1e-7 <= min(x, y) and max(x, y) <= 800.0000001:
            return interpolate(self.nac, min(800, max(0, x)), min(800, max(0, y))) * 0.01 - 1900, "NAC"
        x, y = ((lon + 180) * 8 - 0.5) % 2880, (90 - lat) * 8 - 0.5
        z = interpolate(self.lola, x, min(1439, max(0, y)), True)
        if y < 0 or y > 1439:
            a = 2 * max(-y, y - 1439)
            z = (1 - a) * z + a * float(self.lola[0 if lat > 0 else -1].mean())
        return z * 0.5, "LOLA"

    def mesh_ring(self, dense, segments=8):
        """Optional continuous unit vectors on the analytic boundary, not needed for GPU picks."""
        if self.uid(dense) is None or segments < 1:
            raise ValueError("Invalid ring")
        self.check("moon_mesh.npz")
        with np.load(self.root / "moon_mesh.npz", allow_pickle=False) as m:
            a, b = m["ring_offset"][dense : dense + 2]
            v = m["vertex_xyz"][m["ring_vertex"][a:b]]
            t = np.arange(segments)[None, :, None] / segments
            q = ((1 - t) * v[:, None, :] + t * np.roll(v, -1, axis=0)[:, None, :]).reshape(-1, 3)
            q /= np.linalg.norm(q, axis=1, keepdims=True)
            for axis, amp, freq in m["twists"]:
                axis = int(axis)
                i, j = (axis + 1) % 3, (axis + 2) % 3
                angle = amp * np.sin(q[:, axis] * freq)
                c, s = np.cos(angle), np.sin(angle)
                q[:, i], q[:, j] = c * q[:, i] - s * q[:, j], s * q[:, i] + c * q[:, j]
            return q
