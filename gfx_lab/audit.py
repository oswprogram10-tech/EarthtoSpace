"""Verify the 41-source ledger, geometry and orthographic silhouette drift offline."""

import argparse, csv, hashlib, json, os, sys
from pathlib import Path
import numpy as np
import moderngl
from .models_convert import load_npz, silhouettes, simplify
from .models import sha
from .orbits import BODIES
from .celestial import PROFILES, POLES
from .scene import Scene, View


def write(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def describe(mesh, ref):
    v, i = mesh
    xyz = v[:, :3]
    a, b, c = xyz[i].transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    dots = (normal * v[i, 3:6].mean(axis=1)).sum(axis=1)
    axes = np.ptp(xyz, axis=0)
    return dict(
        vertices=len(v),
        triangles=len(i),
        min_iou=round(overlap(silhouettes(mesh), ref), 6),
        axes_xyz="/".join(f"{x:.5f}" for x in axes),
        aabb_center_norm=float(np.linalg.norm((xyz.max(0) + xyz.min(0)) * 0.5)),
        normal_error=float(abs(np.linalg.norm(v[:, 3:6], axis=1) - 1).max()),
        opposing=int((dots < -1e-10).sum()),
        zero_area=int((np.linalg.norm(normal, axis=1) < 1e-12).sum()),
        duplicate_faces=len(i) - len(np.unique(np.sort(i, axis=1), axis=0)),
        seam_or_coincident_vertices=len(v) - len(np.unique(xyz, axis=0)),
        nonfinite=int((~np.isfinite(v)).sum()),
        uv_min=v[:, 6:].min(),
        uv_max=v[:, 6:].max(),
    )


def overlap(a, b):
    return float(
        np.min((a & b).sum(axis=(1, 2)) / np.maximum(1, (a | b).sum(axis=(1, 2))))
    )


def clean_faces(mesh):
    """Drop collapsed faces and repeated same-index triples in single-sided trials."""
    v, f = mesh
    a, b, c = v[f, :3].transpose(1, 0, 2)
    keep = np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-12
    f = f[keep]
    _, first = np.unique(np.sort(f, axis=1), axis=0, return_index=True)
    f = f[np.sort(first)]
    used, indices = np.unique(f.ravel(), return_inverse=True)
    return v[used], indices.reshape(-1, 3).astype("u4")


def guarded(mesh, target, threshold=0.995):
    """Spend more faces when the original requested index budget erases limb detail."""
    ref = silhouettes(mesh)
    while target < len(mesh[1]):
        candidate = clean_faces(simplify(mesh, target))
        if overlap(silhouettes(candidate), ref) >= threshold:
            return candidate
        target *= 2
    return mesh


def gltf(path):
    with path.open("rb") as f:
        if f.read(4) != b"glTF":
            raise ValueError(path)
        f.seek(12)
        size = int.from_bytes(f.read(4), "little")
        if f.read(4) != b"JSON":
            raise ValueError("not JSON")
        doc = json.loads(f.read(size))
    return dict(
        primitives=sum(len(m["primitives"]) for m in doc["meshes"]),
        extensions=doc.get("extensionsUsed", []),
        materials=[
            dict(
                keys=list(m.keys()),
                alpha=m.get("alphaMode", "OPAQUE"),
                doubleSided=m.get("doubleSided", False),
                pbr=list(m.get("pbrMetallicRoughness", {})),
            )
            for m in doc.get("materials", [])
        ],
    )


def run(raw, private, assets, old, out):
    out.mkdir(exist_ok=True, parents=True)
    ledger = list(
        csv.DictReader(
            (old / "CELESTIAL_ASSET_COVERAGE.csv").open(encoding="utf-8-sig")
        )
    )
    assert len(set(x["body_id"] for x in ledger)) == len(ledger) == 41
    info = json.loads((old / "converted.json").read_text())
    rows = []
    materials = {}
    checks = []
    for row in ledger:
        name = row["body_id"]
        source = row["original_file"]
        if source:
            path = raw / source
            assert (
                sha(path) == row["original_sha256"] == info[source]["original_sha256"]
            )
            if source.endswith(".glb"):
                materials[name] = gltf(path)
            for lod in info[source]["lods"]:
                assert (
                    sha(private / (source + "_" + str(lod["lod"]) + ".npz"))
                    == lod["output_sha256"]
                )
        if row["texture"]:
            assert (assets / row["texture"]).is_file()
        covered = name in BODIES
        mesh = dict(
            earth="globe + DEM",
            bennu="procedural proxy",
            phobos="procedural proxy",
            haumea="triaxial",
            saturn="sphere + ring",
        ).get(name, "shared sphere" if covered else "none")
        rows.append(
            dict(
                body_id=name,
                ko=row["ko"],
                kind=row["kind"],
                source=source or "MISSING",
                rechecked_sha="yes" if source else "n/a",
                source_class="observation derived shape"
                if name in ("ryugu", "phobos", "deimos", "psyche")
                else "inverse shape"
                if name in ("apophis", "pallas", "hygiea")
                else "visualization"
                if source
                else "generated template",
                units=info.get(source, {}).get("units", "see dwarfs.json"),
                frame=info.get(source, {}).get("frame", "display +Y north"),
                license=row["license"] or "own template",
                source_distribution="HELD" if source else "none",
                viewer_geometry=mesh,
                viewer_color=row["texture"]
                or (
                    "Earth raster"
                    if name == "earth"
                    else "inferred tint"
                    if covered
                    else "none"
                ),
                render="viewer" if covered else "NOT_RUN",
                research_shape_run="yes"
                if name in ("ryugu", "phobos")
                else "not tested here",
                game_ready="UNAPPROVED",
                notes=row["notes"],
            )
        )
    registry = []
    for name, record in POLES.items():
        model = next((r for r in ledger if r["body_id"] == name), {})
        texture = "textures/sun.jpg" if name == "sun" else model.get("texture", "")
        params = PROFILES.get(name, ("", "", "", ""))
        rec = record or {}
        registry.append(
            dict(
                body=name,
                frame="IAU_" + name.upper() if rec else "UNRESOLVED",
                naif=rec.get("naif", ""),
                ra_deg=rec.get("pole_ra_deg"),
                dec_deg=rec.get("pole_dec_deg"),
                pm_deg_day=rec.get("pm_rate_deg_per_day"),
                mode="geographic"
                if name == "earth"
                else ("optional_J2000" if rec else "local")
                if name in BODIES
                else "ledger_only",
                image=texture or ("Earth composite" if name == "earth" else "none"),
                texture_sha=sha(assets / texture) if texture else "",
                attribution="Solar System Scope / CC BY 4.0"
                if texture
                else "Natural Earth / NOAA"
                if name == "earth"
                else "n/a",
                terms="https://creativecommons.org/licenses/by/4.0/"
                if texture
                else "THIRD_PARTY_ASSETS.md",
                phase="geographic"
                if name == "earth"
                else "UV meridian unverified"
                if texture
                else "n/a",
                original=model.get("original_file", ""),
                license=model.get("license", ""),
                credit=model.get("credit", ""),
                source=model.get("source_page_url", ""),
                external_mesh="HELD" if model.get("original_file") else "none",
                air_rgb=params[0],
                sheen=params[1],
                exponent=params[2],
                lod_radius_scale=params[3],
            )
        )
    write(out / "AXES_MATERIALS_RIGHTS.csv", registry)
    for item in (
        "sphere",
        "haumea",
        "phobos",
        "bennu",
        "moon.glb",
        "venus.glb",
        "mars.glb",
        "saturn.glb",
        "bennu.glb",
        "phobos.bds",
        "ryugu.obj",
    ):
        folder = private if "." in item else assets / "models"

        def load(j):
            return load_npz(folder / f"{item}_{j}.npz")

        high = load(0)
        ref = silhouettes(high)
        for j in range(3):
            checks.append(dict(asset=item, lod=j, **describe(load(j), ref)))
        if "." in item:
            checks.append(
                dict(
                    asset=item,
                    lod="adaptive_1520",
                    **describe(guarded(high, 1520), ref),
                )
            )
    write(out / "CELESTIAL_ASSET_AUDIT.csv", rows)
    write(out / "LOD_QUALITY_COMPARISON.csv", checks)
    (out / "materials.json").write_text(json.dumps(materials, indent=2))
    os.environ["GFX_RESEARCH_MODELS"] = str(private)
    ctx = moderngl.create_standalone_context(
        require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
    )
    s = Scene(ctx, assets)
    evidence = []
    for name in ("phobos", "ryugu"):
        for lod in range(3):
            v = View(body=name, lod=lod)
            f = s.settle(v, (512, 384))
            assert not s.issues and s.shape.startswith("research_")
            evidence.append(
                dict(
                    name=name,
                    lod=lod,
                    shape=s.shape,
                    scene_triangles=s.triangles,
                    model_triangles=s.mesh(s.shape, lod)[1],
                    pixel_sha256=hashlib.sha256(f.read()).hexdigest(),
                    pick=s.sample(256, 192),
                )
            )
    write(out / "research_frames.csv", evidence)
    s.release()
    del os.environ["GFX_RESEARCH_MODELS"]
    s = Scene(ctx, assets)
    runtime = []
    for name in BODIES:
        for lod in (0, 1, 2):
            v = View(
                body=name,
                lod=lod,
                quality=2,
                j2000=True,
                distance=3.95 if name == "saturn" else 2.08,
            )
            f = s.settle(v, (541, 401))
            assert not s.issues and s.ready and s.lod == lod
            runtime.append(
                dict(
                    body=name,
                    lod=lod,
                    shape=s.shape,
                    triangles=s.mesh(s.shape, lod)[1],
                    pixel_sha256=hashlib.sha256(f.read()).hexdigest(),
                    pick=s.sample(270, 200),
                    frame="J2000" if name != "earth" and POLES[name] else "local",
                )
            )
    write(out / "SHIPPED_LOD_FRAMES.csv", runtime)
    s.release()
    assert ctx.error == "GL_NO_ERROR"
    ctx.release()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for arg in ("raw", "private", "assets", "old", "out"):
        p.add_argument("--" + arg, required=True, type=Path)
    run(**vars(p.parse_args()))
