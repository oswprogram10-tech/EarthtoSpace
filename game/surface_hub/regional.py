"""Map-only adapters for the five approved regional catalogs. No simulation IDs."""

import hashlib
import json
from contextlib import contextmanager

import numpy as np

from game.renderer.asteroids.widget import AsteroidView
from game.renderer.globe.camera import OrbitCamera


@contextmanager
def checked(folder, row, name):
    with (folder / name).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != row["files"][name]:
            raise ValueError("Invalid surface payload: " + name)
        stream.seek(0)
        with np.load(stream, allow_pickle=False) as data:
            yield data


class Region:
    def __init__(self, key, row, root):
        self.body_id = key
        self.region = row["region"]
        self.mesh = self.region == "belt"
        folder = root / row["root"]
        raw = (folder / "surface_runtime_manifest.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("Invalid regional manifest")
        self.meta = m = json.loads(raw)
        self.count = n = row["count"]
        if (m["schema_version"], m["body_id"], m["count"]) != (1, key, n):
            raise ValueError("Wrong regional data")
        self.twists = self.authalic = self.seeds = None
        with checked(folder, row, "surface_provinces.npz") as z:
            self.grid = z["province_index"]
            if self.region == "outer":
                with checked(folder, row, "surface_runtime.npz") as run:
                    self.area = run["area_km2"][1:]
            else:
                self.area = z["area_km2"]
            if self.region == "jovian":
                self.seeds = z["seed_xyz"].astype(float)
                self.seeds /= np.linalg.norm(self.seeds, axis=1)[:, None]
            if self.region == "kuiper":
                self.seeds = z["seeds"]
                if "authalic_z" in z:
                    self.authalic = z["authalic_z"]
            if self.region == "saturn":
                self.ptr, self.neighbors = (
                    z["adjacency_offset"],
                    z["adjacency_index"] - 1,
                )
            elif self.seeds is not None:
                self.ptr, self.neighbors = z["neighbor_ptr"], z["neighbor_idx"]
        if (
            self.grid.dtype != np.int32
            or self.grid.min() != 1
            or self.grid.max() != n
            or self.area.shape != (n,)
            or n > 65535
        ):
            raise ValueError("Invalid regional grid")
        if self.mesh:
            with checked(folder, row, "surface_mesh.npz") as z:
                self.vertices_km = z["vertices_km"]
                self.triangles = z["faces"]
                self.face_province_index = z["face_province_index"]
            if (
                len(self.triangles) != len(self.face_province_index)
                or self.face_province_index.min() != 1
                or self.face_province_index.max() != n
                or self.triangles.min() < 0
                or self.triangles.max() >= len(self.vertices_km)
            ):
                raise ValueError("Invalid face index")
            self.caption = "지도 전용  ·  복원 형상과 삼각형별 구획  ·  모델 기준 좌표  ·  표고 자료 없음"
        else:
            if self.region == "saturn":
                with checked(folder, row, "surface_mesh.npz") as z:
                    self.seeds, self.twists = z["seed_xyz"], z["twists"]
                axes = m["semiaxes_abc_km"]
            elif self.region == "jovian":
                axes = m["geometry_scale"]["axes_abc_km"]
            else:
                axes = m["axes_km"]
            self.axes = np.array(axes, float)[[1, 2, 0]]
            mode = "원본 ID 격자" if self.region == "outer" else "원본 연속 경계"
            self.caption = "지도 전용  ·  기준 구·타원체  ·  " + mode + "  ·  관측 지형과 표고 없음"

    def credits(self):
        src = self.meta["source"]
        if self.mesh:
            return "\n".join(src[k] for k in ("credit", "product", "url", "license", "license_url"))
        if self.region == "kuiper":
            return "\n".join((src["version"], *src["urls"], self.meta["precision"]))
        return (
            "NASA/JPL NAIF · PCK 00011 · IAU WGCCRE\n"
            "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/pck00011.tpc\n"
            "https://naif.jpl.nasa.gov/naif/rules.html\n"
            "기준 반경과 축 길이 등 수치만 사용했습니다. 커널은 포함하지 않습니다."
        )

    def cell(self, lat, lon):
        if not -90 <= lat <= 90 or not np.isfinite(lon):
            raise ValueError("coordinate")
        h, w = self.grid.shape
        return int(
            self.grid[
                min(int((90 - lat) * h / 180), h - 1),
                int(((lon + 180) % 360) * w / 360) % w,
            ]
        )

    def hit(self, sample):
        if self.mesh:
            index = int(self.face_province_index[sample])
        elif self.region == "outer":
            index = int(self.grid.flat[sample])
        else:
            index = sample + 1
        if not 1 <= index <= self.count:
            raise ValueError("Invalid regional pick")
        return dict(
            index=index,
            province_id=f"{self.body_id}:{index}",
            sample=sample,
            area_km2=float(self.area[index - 1]),
        )


class RegionView(AsteroidView):
    def __init__(self, key, row, root):
        super().__init__()
        self.surface = Region(key, row, root)
        if not self.surface.mesh:
            from .ellipsoid import EllipsoidRenderer

            self.renderer_type = EllipsoidRenderer
        self.camera = OrbitCamera(-35, 14, 2.9)

    def describe(self, hit):
        sample = hit["sample"]
        if self.surface.mesh:
            scope = f"삼각형 #{sample} (0부터)"
        elif self.surface.region == "outer":
            row, col = divmod(sample, self.surface.grid.shape[1])
            scope = f"격자 행 {row + 1}, 열 {col + 1}"
        else:
            scope = "연속 구획"
        return (
            f"{hit['province_id']}    ·    {hit['area_km2']:,.4f} km²    ·    {scope}\n"
            "지도에서만 선택됩니다. 소유권·개척·물류에는 영향을 주지 않습니다."
        )

    def zoom(self, steps):
        self.camera.distance = min(
            6,
            max(
                0.24 if self.surface.mesh else 0.12,
                self.camera.distance * 0.85 ** max(-12, min(12, steps)),
            ),
        )
        self.update()
