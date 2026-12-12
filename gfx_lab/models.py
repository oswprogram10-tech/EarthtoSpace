"""Build the lab's redistributable geometry. Offline tool, separate from simulation.

NPZ vertices [x,y,z,nx,ny,nz,u,v], triangles CCW. +Y north, +Z at 0 E,
+X at 90 E. Geographic UV starts in the northwest. One radius = 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image

# Columns in the equirectangular grid. First and last columns coincide.
SEGMENTS = (256, 112, 40)
AXES = {
    "sphere": (1, 1, 1),
    "phobos": (1, 0.69, 0.81),
    "bennu": (1, 0.92, 0.98),
    "haumea": (1, 513 / 1161, 852 / 1161),
}


# Dwarf geometry templates, in the renderer's X, Y (pole), Z order.
# Colours are design choices, not measured spectral reflectances.
DWARFS = {
    "haumea": dict(
        mesh="haumea",
        axes_km=[1161, 513, 852],
        tint=[0.91, 0.91, 0.92],
        ring_radius_km=2287,
        ring_width_km=70,
        reference="https://doi.org/10.1038/nature24051",
    ),
    "makemake": dict(
        mesh="sphere",
        axes_km=[715] * 3,
        tint=[0.82, 0.56, 0.39],
        reference="https://science.nasa.gov/dwarf-planets/makemake/",
    ),
    "eris": dict(
        mesh="sphere",
        axes_km=[1163] * 3,
        tint=[0.97, 0.97, 1.0],
        reference="https://doi.org/10.1038/nature10550",
    ),
}


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def geographic(u, v):
    lon, lat = (u - 0.5) * (2 * np.pi), (0.5 - v) * np.pi
    return np.stack(
        (np.cos(lat) * np.sin(lon), np.sin(lat), np.cos(lat) * np.cos(lon)), axis=-1
    )


def grid_faces(rows, cols, poles=False):
    """Row index increases southward, column index eastward."""
    a = np.arange((rows - 1) * cols).reshape(rows - 1, cols)[:, :-1]
    north = np.stack((a, a + cols, a + 1), axis=-1)
    south = np.stack((a + 1, a + cols, a + cols + 1), axis=-1)
    if poles:
        north, south = north[1:], south[:-1]  # remove zero-area pole triangles
    return np.concatenate((north, south)).reshape(-1, 3).astype("u4")


def pack(p, n, u, v, faces):
    vertices = np.concatenate((p, unit(n), u[..., None], v[..., None]), axis=-1)
    return vertices.reshape(-1, 8).astype("f4"), np.asarray(faces, dtype="u4")


def ellipsoid(lod, axes=(1, 1, 1), shape="sphere"):
    """Shape perturbations are invented broadly representative proxies."""
    count = SEGMENTS[lod]
    u, v = np.meshgrid(np.linspace(0, 1, count + 1), np.linspace(0, 1, count // 2 + 1))

    def surface(q):
        x, y, z = q.transpose(2, 0, 1)
        factor = np.ones_like(y)
        if shape in ("phobos", "bennu"):
            factor += 0.048 * np.sin(3 * x + y) * np.cos(
                5 * z - 2 * y
            ) + 0.017 * np.cos(9 * y + 8 * x * z)
            if shape == "bennu":
                factor += 0.10 * np.exp(-24 * y * y) - 0.09 * (1 - y * y)
        return q * axes * factor[..., None]

    q = geographic(u, v)
    q[:, -1] = q[:, 0]
    q[0], q[-1] = (0, 1, 0), (0, -1, 0)
    p = surface(q)
    # Cartesian tangent differences stay well-defined even at the poles.
    east = unit(np.cross(np.where(abs(q[..., 1:2]) > 0.9, (0, 0, 1), (0, 1, 0)), q))
    north = np.cross(q, east)

    def tangent(t):
        return surface(unit(q + 0.0001 * t)) - surface(unit(q - 0.0001 * t))

    normals = np.cross(tangent(east), tangent(north))
    p /= np.linalg.norm(p, axis=-1).max()
    return pack(p, normals, u, v, grid_faces(*u.shape, poles=True))


def ring(inner=1.18, outer=2.25, segments=256):
    u, v = np.meshgrid(np.linspace(0, 1, segments + 1), (0.0, 1.0))
    r = inner + v * (outer - inner)
    p = np.stack(
        (r * np.sin(u * 2 * np.pi), np.zeros_like(r), r * np.cos(u * 2 * np.pi)),
        axis=-1,
    )
    return pack(
        p, np.broadcast_to((0.0, 1.0, 0.0), p.shape), u, v, grid_faces(*u.shape)
    )


def station():
    """One hub, a truss, two end caps and eight panels. No game facilities."""
    import trimesh

    parts = [
        trimesh.creation.cylinder(radius=0.15, height=0.94, sections=24),
        trimesh.creation.box((1.9, 0.065, 0.065)),
    ]
    for side in (-1, 1):
        cap = trimesh.creation.cylinder(radius=0.19, height=0.1, sections=24)
        parts.append(cap.apply_translation((0, 0, side * 0.37)))
        for x in (0.44, 0.79):
            for y in (-0.18, 0.18):
                panel = trimesh.creation.box((0.30, 0.30, 0.025))
                parts.append(panel.apply_translation((x * side, y, 0)))
    scene = trimesh.util.concatenate(parts)
    # Independent face vertices for sharp transitions at panel edges.
    p = scene.triangles.reshape(-1, 3).copy()
    p /= np.linalg.norm(p, axis=1).max()
    return pack(
        p,
        scene.face_normals.repeat(3, axis=0),
        0.5 + p[:, 0] * 0.5,
        0.5 - p[:, 1] * 0.5,
        np.arange(len(p)).reshape(-1, 3),
    )


def dem_tile(height, lod, lon=86.9, lat=27.98, cells=128):
    """Sample adjacent global pixel centers. No vertical exaggeration."""
    h, w = height.shape
    if w != 2 * h or cells % 4:
        raise ValueError("expected a 2:1 DEM and cells divisible by four")
    x = int((lon + 180) / 360 * w)
    y = int((90 - lat) / 180 * h)
    if y < cells // 2 or y + cells // 2 >= h:
        raise ValueError("tile would cross a pole")
    d = np.arange(-cells // 2, cells // 2 + 1, 2**lod)
    xx, yy = np.meshgrid((x + d) % w, y + d)
    u, v = (xx + 0.5) / w, (yy + 0.5) / h
    # A wrapped tile keeps U continuous across the dateline.
    u = np.unwrap(u, period=1.0)
    p = geographic(u, v) * (1.0 + height[yy, xx, None] / 6_371_000.0)
    n = np.cross(np.gradient(p, axis=0), np.gradient(p, axis=1))
    return pack(p, n, u, v, grid_faces(*u.shape))


def validate(mesh):
    vertices, faces = mesh
    if vertices.ndim != 2 or vertices.shape[1] != 8 or not np.isfinite(vertices).all():
        raise ValueError("invalid vertex stream")
    if (
        faces.ndim != 2
        or faces.shape[1] != 3
        or not len(faces)
        or faces.min() < 0
        or faces.max() >= len(vertices)
    ):
        raise ValueError("invalid triangle indices")
    if not np.allclose(np.linalg.norm(vertices[:, 3:6], axis=1), 1, atol=2e-5):
        raise ValueError("non-unit normal")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(assets, report):
    folder = assets / "models"
    folder.mkdir(exist_ok=True, parents=True)
    report.mkdir(exist_ok=True, parents=True)
    records = []
    dem = assets / "earth/height.png"

    def save(name, lod, mesh):
        validate(mesh)
        path = folder / f"{name}_{lod}.npz"
        np.savez_compressed(path, vertices=mesh[0], indices=mesh[1])
        terrain = name == "himalaya"
        records.append(
            dict(
                body_id={
                    "himalaya": "earth",
                    "ring": "saturn",
                    "station": None,
                    "sphere": None,
                }.get(name, name),
                path=path.relative_to(assets).as_posix(),
                asset_id=path.stem,
                source_page_url=None,
                download_url=None,
                provider="EarthtoSpace GFX Lab",
                author="EarthtoSpace GFX Lab",
                credit="gfx_lab/models.py"
                + (" + earth/height.png (see terrain credit)" if terrain else ""),
                license="see earth/height.png" if terrain else "CC0-1.0",
                redistribution_status="derived from distributed DEM"
                if terrain
                else "generated",
                original_sha256=sha(dem) if terrain else None,
                output_sha256=sha(path),
                original_units="metres" if terrain else "unitless",
                coordinate_system="+Y north, +Z lon0, +X east, radius 1",
                provenance="DEM-derived" if terrain else "GENERATED illustration",
                conversion_tool=f"gfx_lab.models v1 / numpy {np.__version__}",
                lod=lod,
                triangles=len(mesh[1]),
                texture_resolution=None,
                size_bytes=path.stat().st_size,
                validation="finite, index range, unit normals",
            )
        )

    for name, axes in AXES.items():
        for lod in range(3):
            save(name, lod, ellipsoid(lod, axes, name))
    save("ring", 1, ring())
    save("station", 2, station())
    if dem.exists():
        height = np.asarray(Image.open(dem), dtype=np.int32) - 32768
        for lod in range(3):
            save("himalaya", lod, dem_tile(height, lod))
    definitions = folder / "dwarfs.json"
    definitions.write_text(json.dumps(DWARFS, indent=2), encoding="utf8")
    for body, data in DWARFS.items():
        records.append(
            dict(
                body_id=body,
                path="models/dwarfs.json",
                asset_id=f"{body}_prototype",
                source_page_url=data["reference"],
                download_url=None,
                provider="EarthtoSpace GFX Lab",
                author="EarthtoSpace GFX Lab",
                credit="gfx_lab/models.py | geometry and tint parameters",
                license="CC0-1.0",
                redistribution_status="generated",
                original_sha256=None,
                output_sha256=sha(definitions),
                original_units="km",
                coordinate_system="X, Y (pole), Z",
                provenance="GENERATED illustration",
                conversion_tool="gfx_lab.models v1",
                triangles=None,
                texture_resolution=None,
                size_bytes=definitions.stat().st_size,
                validation="shared geometry and material definition",
            )
        )
    (report / "models.json").write_text(json.dumps(records, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, default=Path("../assets"))
    parser.add_argument("--report", type=Path, default=Path("../review"))
    args = parser.parse_args()
    build(args.assets, args.report)
