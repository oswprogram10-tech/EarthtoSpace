"""Offline geometry comparison for trusted local sources. Never adds imports to assets.

The compact vertex stream retains the input atlas, so an unrelated geographic
texture must not be applied to a glTF import. Only the first type-2 DSK
segment is supported. OBJ/STL are assumed +Y up, physical units unknown.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

import meshoptimizer
import numpy as np
import trimesh
from PIL import Image, ImageDraw

from .models import sha, unit, validate

FORMATS = {".glb", ".gltf", ".obj", ".stl", ".bds", ".dsk", ".txt"}
BUDGET = (65024, 12320, 1520)


def load_dsk(path):
    import spiceypy as sp

    handle = sp.dasopr(str(path))
    try:
        segment = sp.dlabfs(handle)
        descriptor = sp.dskgd(handle, segment)
        if descriptor.dtype != 2:
            raise ValueError("DSK type 2 required")
        count, nfaces = sp.dskz02(handle, segment)
        # Body-fixed right-handed x,y,z -> +Z prime, +X east, +Y north.
        positions = sp.dskv02(handle, segment, 1, count)[:, [1, 2, 0]]
        faces = sp.dskp02(handle, segment, 1, nfaces) - 1
        meta = dict(
            frame=sp.frmnam(descriptor.frmcde),
            target=int(descriptor.center),
            units="km",
            segment=1,
            spiceypy=sp.__version__,
        )
    finally:
        sp.dascls(handle)
    return [trimesh.Trimesh(positions, faces, process=False)], meta


def map_spherical(p, n, f):
    """Add geographic UV to untextured geometry, duplicating vertices at wrap."""
    q = unit(p)
    u = 0.5 + np.arctan2(q[:, 0], q[:, 2]) / (2 * np.pi)
    v = 0.5 - np.arcsin(np.clip(q[:, 1], -1, 1)) / np.pi
    vertices = np.column_stack((p, n, u, v))
    crossing = np.ptp(u[f], axis=1) > 0.5
    wrap = crossing[:, None] & (u[f] < 0.5)
    orig, remap = np.unique(f[wrap], return_inverse=True)
    extra = vertices[orig].copy()
    extra[:, 6] += 1
    f = f.copy()
    f[wrap] = len(vertices) + remap
    return np.vstack((vertices, extra)), f


def load_source(path):
    ext = path.suffix.lower()
    if ext not in FORMATS:
        raise ValueError(f"unsupported format {ext}")
    if ext in {".dsk", ".bds"}:
        parts, info = load_dsk(path)
        center = np.zeros(3)
    elif ext == ".txt" or (
        ext == ".obj" and path.stem in {"deimos", "pallas", "psyche", "ryugu"}
    ):
        if ext == ".txt":
            with path.open(encoding="ascii") as stream:
                count, nfaces = map(int, stream.readline().split())
                points = np.loadtxt(stream, max_rows=count)
                faces = np.loadtxt(stream, dtype=np.int64) - 1
            if (
                points.shape != (count, 3)
                or faces.shape != (nfaces, 3)
                or not (0 <= faces.min() <= faces.max() < count)
            ):
                raise ValueError("expected DAMIT vertex and one-based triangle tables")
            obj = trimesh.Trimesh(points, faces, process=False)
        else:
            cleaned = "\n".join(line.lstrip() for line in path.read_text().splitlines())
            obj = trimesh.load_mesh(
                io.StringIO(cleaned), file_type="obj", process=False
            )
        obj.vertices = obj.vertices[:, [1, 2, 0]]
        parts, center = [obj], np.zeros(3)
        units = {"deimos": "km", "ryugu": "km", "apophis": "relative"}
        info = dict(
            frame="assumed +Z pole -> +Y, phase unverified",
            units=units.get(path.stem, "km inferred"),
        )
    else:
        parts = [
            part
            for part in trimesh.load_scene(path, process=(ext == ".stl")).dump()
            if isinstance(part, trimesh.Trimesh) and len(part.faces) > 0
        ]
        if not parts:
            raise ValueError("no triangle meshes")
        info = dict(
            frame="+Y up (orientation to geographic north unverified)",
            units="model metres, not physical"
            if ext in {".glb", ".gltf"}
            else "unknown",
        )
        bounds = np.stack([m.bounds for m in parts])
        center = 0.5 * (bounds[:, 0].min(axis=0) + bounds[:, 1].max(axis=0))
    radius = max(np.linalg.norm(m.vertices - center, axis=1).max() for m in parts)
    if not np.isfinite(radius) or radius <= 0:
        raise ValueError("non-finite or zero radius")
    info.update(center=center.tolist(), original_radius=float(radius), primitives=[])
    vertices, indices, offset = [], [], 0
    for mesh in parts:
        p = (mesh.vertices - center) / radius
        n = unit(np.asarray(mesh.vertex_normals))
        # Some cylindrical atlases have collapsed pole triangles and null
        # normals. Remove only zero-area faces and use radial pole normals.
        missing = np.linalg.norm(n, axis=1) < 0.99
        n[missing] = unit(p[missing])
        f = np.asarray(mesh.faces[mesh.area_faces > 1e-14 * radius**2])
        uv = getattr(mesh.visual, "uv", None)
        material = getattr(mesh.visual, "material", None)
        image = getattr(material, "baseColorTexture", None)
        if uv is None:
            v, f = map_spherical(p, n, f)
        else:
            # Trimesh uses a bottom-left texture convention.
            v = np.column_stack((p, n, uv[:, 0], 1.0 - uv[:, 1]))
        ids, compact = np.unique(f.ravel(), return_inverse=True)
        indices.append(compact.reshape(-1, 3) + offset)
        vertices.append(v[ids])
        offset += len(ids)
        info["primitives"].append(
            dict(
                name=mesh.metadata.get("name"),
                faces=len(f),
                discarded_faces=len(mesh.faces) - len(f),
                radial_replacements=int(missing.sum()),
                uv="source" if uv is not None else "generated",
                base_color_size=image.size if image else None,
            )
        )
    # Exact duplicates may be shared only when their attributes also match.
    data, remap = np.unique(
        np.vstack(vertices).astype("f4"), axis=0, return_inverse=True
    )
    elements = remap[np.vstack(indices)].astype("u4")
    validate((data, elements))
    return (data, elements), info


def smooth_moon(mesh):
    """Weld the LRO cube's flat-shaded quads, retaining separate UV seams."""
    v, f = mesh
    _, first, remap = np.unique(
        v[:, [0, 1, 2, 6, 7]], axis=0, return_index=True, return_inverse=True
    )
    result = v[first].copy()
    totals = np.zeros((len(first), 3))
    np.add.at(totals, remap, v[:, 3:6])
    result[:, 3:6] = unit(totals)
    delta = np.linalg.norm(result[remap, 3:6] - v[:, 3:6], axis=1).max()
    angle = float(np.degrees(2 * np.arcsin(delta / 2)))
    if angle > 5:
        raise ValueError("unexpected sharp edges in the LRO model")
    return (result, remap[f].astype("u4")), angle


def simplify(mesh, target):
    vertices, faces = mesh
    if target >= len(faces):
        return mesh
    src = np.ascontiguousarray(faces.ravel(), dtype="u4")
    dst = np.empty_like(src)
    length = meshoptimizer.simplify(
        dst,
        src,
        np.ascontiguousarray(vertices[:, :3]),
        target_index_count=target * 3,
        target_error=0.035,
    )
    if length < 3:
        raise ValueError("empty simplification")
    # Index-only simplification retains original normal and UV on every survivor.
    keep, new = np.unique(dst[:length], return_inverse=True)
    result = vertices[keep], new.reshape(-1, 3).astype("u4")
    validate(result)
    return result


def silhouettes(mesh, size=384):
    """Three orthographic binary silhouettes. Both windings are included."""
    verts, triangles = mesh
    pixels = np.rint((0.5 + verts[:, :3] * 0.49) * (size - 1)).astype("i4")
    masks = []
    for plane in ([0, 1], [0, 2], [2, 1]):
        canvas = Image.new("L", (size, size))
        draw = ImageDraw.Draw(canvas)
        for face in pixels[:, plane][triangles].reshape(-1, 6).tolist():
            draw.polygon(face, fill=1)
        masks.append(np.asarray(canvas, dtype=bool))
    return np.stack(masks)


def load_npz(path):
    with np.load(path, allow_pickle=False) as data:
        return data["vertices"], data["indices"]


def measure(name, path, lod, ref, masks, source, input_ms, conversion_ms, shipped):
    costs = []
    for _ in range(3):
        begin = perf_counter()
        mesh = load_npz(path)
        costs.append((perf_counter() - begin) * 1000)
    validate(mesh)
    verts, faces = mesh
    iou, drift = None, None
    if masks is not None:
        other = silhouettes(mesh)
        iou = np.min((other & masks).sum((1, 2)) / (other | masks).sum((1, 2)))
        drift = abs(np.ptp(verts[:, :3], axis=0) - np.ptp(ref[0][:, :3], axis=0)).max()
    return dict(
        item=name,
        source=source,
        shipped=shipped,
        lod=lod,
        original_triangles=len(ref[1]),
        triangles=len(faces),
        vertex_count=len(verts),
        file_bytes=path.stat().st_size,
        vbo_ibo_bytes=verts.nbytes + faces.nbytes,
        input_ms=round(input_ms, 3),
        simplify_pack_ms=round(conversion_ms, 3),
        warm_read_median_ms=round(float(np.median(costs)), 3),
        min_silhouette_iou_384=round(float(iou), 6) if iou is not None else None,
        max_axis_extent_delta=round(float(drift), 7) if drift is not None else None,
        max_normal_error=float(np.max(abs(np.linalg.norm(verts[:, 3:6], axis=1) - 1))),
        output_sha256=sha(path),
    )


def convert(path, private):
    begin = perf_counter()
    ref, info = load_source(path)
    input_ms = (perf_counter() - begin) * 1000
    info.update(
        original_sha256=sha(path),
        original_file=path.name,
        original_triangles=len(ref[1]),
        conversion_tool=f"trimesh {trimesh.__version__}, meshoptimizer {version('meshoptimizer')}",
        status="local analysis only",
        lods=[],
    )
    masks = silhouettes(ref)
    for lod, budget in enumerate(BUDGET):
        target = private / f"{path.name}_{lod}.npz"
        begin = perf_counter()
        candidate = ref
        if path.name == "moon.glb" and lod:
            candidate, info["max_smoothing_deg_lod12"] = smooth_moon(ref)
        v, f = simplify(candidate, budget)
        np.savez_compressed(target, vertices=v, indices=f)
        elapsed = (perf_counter() - begin) * 1000
        row = measure(
            path.stem, target, lod, ref, masks, path.name, input_ms, elapsed, False
        )
        info["lods"].append(row)
    return info


def compare(assets, report, raw, private):
    if private.resolve().is_relative_to(assets.resolve()):
        raise ValueError("keep third-party conversions outside the distribution root")
    private.mkdir(exist_ok=True, parents=True)
    report.mkdir(exist_ok=True, parents=True)
    rows, sources = [], {}
    for path in sorted((assets / "models").glob("*.npz")):
        item, lod = path.stem.rsplit("_", 1)
        base = path.with_name(item + "_0.npz")
        ref = load_npz(base if base.exists() else path)
        masks = None if item in {"ring", "station", "himalaya"} else silhouettes(ref)
        row = measure(item, path, int(lod), ref, masks, "lab", 0, 0, True)
        row["input_ms"] = row["simplify_pack_ms"] = None
        rows.append(row)
    for path in sorted(raw.iterdir()):
        if path.suffix.lower() not in FORMATS:
            continue
        try:
            sources[path.name] = convert(path, private)
            rows.extend(sources[path.name]["lods"])
            print(
                path.name,
                [r["triangles"] for r in sources[path.name]["lods"]],
                flush=True,
            )
        except Exception as error:
            sources[path.name] = dict(
                status="failed", error=repr(error), original_sha256=sha(path)
            )
            print(path.name, error, flush=True)
    (report / "converted.json").write_text(
        json.dumps(sources, indent=2), encoding="utf8"
    )
    if rows:
        with (report / "LOD_COMPARISON.csv").open(
            "w", encoding="utf8", newline=""
        ) as out:
            writer = csv.DictWriter(out, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    if any(item["status"] == "failed" for item in sources.values()):
        raise SystemExit("check conversion failures in converted.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("assets", "report", "raw", "private"):
        folder = {"private": "private_models", "report": "review"}.get(name, name)
        parser.add_argument("--" + name, type=Path, default=Path("..") / folder)
    compare(**vars(parser.parse_args()))
