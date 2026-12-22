"""Synthetic but complete body GLBs for the render hook tests (no real model is used or copied).

Every file has real vertices, normals, UVs, triangle indices and a decodable PNG made here with Pillow, in the
contract's body frame (+Y north, +Z longitude 0, +X longitude 90 E) and equirectangular UVs (u = 0.5 at longitude 0,
v = 0 at the north pole). Options make the wrong cases: a texture turned or mirrored, a ring tilted out of the
equatorial plane, a ring missing, the wrong unit.

``registered(root, bodies)`` writes the 126-file folder of tests/body_asset_fixtures.py and then replaces the files
of ``bodies`` with these richer ones (manifest sizes and hashes updated), so the registry checks them as usual.
"""

from __future__ import annotations

import hashlib
import io
import json
import math

import numpy as np

import body_asset_fixtures as F
from game.body_assets import contract as C


def png(rgba: np.ndarray) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(rgba, np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def globe(radius: float, seg: int, flattening: float = 0.0):
    """(positions, normals, uv, faces) of an ellipsoid, longitude -180..180 (u 0..1), latitude 90..-90 (v 0..1);
    exactly seg * seg triangles like the registry fixtures (the pole rows are degenerate)."""
    nlat, nlon = seg // 2, seg
    lat = np.radians(np.linspace(90.0, -90.0, nlat + 1))[:, None]
    lon = np.radians(np.linspace(-180.0, 180.0, nlon + 1))[None, :]
    c = 1.0 - flattening
    x = np.cos(lat) * np.sin(lon)
    y = np.sin(lat) * np.ones_like(lon)
    z = np.cos(lat) * np.cos(lon)
    pos = np.stack([x, y * c, z], -1) * radius
    pos = np.where(np.abs(pos) < 1e-9 * radius, 0.0, pos)
    nrm = np.stack([x, y / c, z], -1)
    nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True)
    u, v = np.meshgrid(np.linspace(0.0, 1.0, nlon + 1), np.linspace(0.0, 1.0, nlat + 1))
    a = (np.arange(nlat)[:, None] * (nlon + 1) + np.arange(nlon)[None, :]).reshape(-1)
    b, cc = a + 1, a + nlon + 1
    faces = np.stack([np.stack([a, cc, b], 1), np.stack([b, cc, cc + 1], 1)], 1).reshape(-1, 3)
    return pos.reshape(-1, 3), nrm.reshape(-1, 3), np.stack([u, v], -1).reshape(-1, 2), faces


def annulus(inner: float, outer: float, n: int = 64, tilt_deg: float = 0.0):
    ang = np.linspace(0.0, 2 * math.pi, n + 1)
    pos, uv = [], []
    for r, t in ((inner, 0.0), (outer, 1.0)):
        pos.append(np.stack([np.sin(ang) * r, np.zeros_like(ang), np.cos(ang) * r], -1))
        uv.append(np.stack([np.full_like(ang, t), ang / (2 * math.pi)], -1))
    pos, uv = np.concatenate(pos), np.concatenate(uv)
    if tilt_deg:
        c, s = math.cos(math.radians(tilt_deg)), math.sin(math.radians(tilt_deg))
        pos = pos @ np.array([[1, 0, 0], [0, c, -s], [0, s, c]]).T
    i = np.arange(n)
    faces = np.concatenate([np.stack([i, i + n + 1, i + 1], 1), np.stack([i + 1, i + n + 1, i + n + 2], 1)])
    nrm = np.tile(np.array([0.0, 1.0, 0.0]), (len(pos), 1))
    return pos, nrm, uv, faces


def earth_texture(w: int = 128, h: int = 64, roll: int = 0, mirror: bool = False) -> np.ndarray:
    """RGBA from the game's own land/sea map (green land, blue sea); ``roll`` columns and ``mirror`` make it wrong."""
    from game.engine1.adapters import earthtospace as A

    lat = np.linspace(90, -90, h)[:, None] * np.ones((1, w))
    lon = np.linspace(-180, 180, w, endpoint=False)[None, :] + 180.0 / w
    lon = lon * np.ones((h, 1))
    water = A.sample_equirect(A.earth_water(), lat, lon) > 0.5
    rgb = np.where(water[..., None], np.array([20, 50, 140]), np.array([70, 120, 40]))
    if mirror:
        rgb = rgb[:, ::-1]
    rgb = np.roll(rgb, roll, axis=1)
    return np.concatenate([rgb, np.full((h, w, 1), 255)], -1).astype(np.uint8)


def marked_texture(w: int = 64, h: int = 32, near_dark: bool = False) -> np.ndarray:
    """Grey globe, the northern half lighter; with ``near_dark`` the hemisphere around longitude 0 is darker (maria)."""
    rgb = np.full((h, w, 3), 150.0)
    rgb[: h // 2] = 190.0
    if near_dark:
        lon = np.linspace(-180, 180, w, endpoint=False) + 180.0 / w
        rgb[:, np.abs(lon) <= 90.0] *= 0.6
    return np.concatenate([rgb, np.full((h, w, 1), 255.0)], -1).astype(np.uint8)


def ring_texture() -> np.ndarray:
    a = np.zeros((4, 32, 4), np.uint8)
    a[..., :3] = (230, 205, 160)
    a[..., 3] = (np.linspace(120, 230, 32)).astype(np.uint8)[None, :]
    return a


def sun_texture(w: int = 64, h: int = 32) -> np.ndarray:
    """An emission map with a pattern of its own (yellow, a green band around longitude 0): its pixels can be told
    apart from the existing disc's flat colour."""
    rgb = np.zeros((h, w, 3), np.float64)
    rgb[...] = (255, 200, 60)
    lon = np.linspace(-180, 180, w, endpoint=False) + 180.0 / w
    rgb[:, np.abs(lon) <= 30.0] = (40, 255, 40)
    return np.concatenate([rgb, np.full((h, w, 1), 255.0)], -1).astype(np.uint8)


# the material of the real Sun file (Windows review of R1): black base colour, light only from the emission
SUN_LIKE = {"base_factor": (0.0, 0.0, 0.0, 1.0), "base_texture": False, "emissive": (1.0, 1.0, 1.0)}


def build_glb(parts, extras: dict) -> bytes:
    """parts: list of dicts {pos, nrm, uv, faces, image (RGBA array), alpha ("OPAQUE"/"BLEND"), double, name,
    and optionally base_factor (RGBA), base_texture (False: none), emissive (factor), emissive_image (RGBA array),
    emissive_strength (KHR_materials_emissive_strength), emissive_uv (texCoord of the emission texture)}."""
    blob = b""
    views, accs, meshes, nodes, images, textures, materials = [], [], [], [], [], [], []
    extensions_used = set()

    def add(data: bytes, target=None) -> int:
        nonlocal blob
        blob += b"\0" * (-len(blob) % 4)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), **({"target": target} if target else {})})
        blob += data
        return len(views) - 1

    for k, p in enumerate(parts):
        pos = np.asarray(p["pos"], "<f4")
        idx_dt, idx_ct = ("<u2", 5123) if len(pos) < 65536 else ("<u4", 5125)
        a_pos = len(accs)
        accs.append({"bufferView": add(pos.tobytes(), 34962), "componentType": 5126, "count": len(pos), "type": "VEC3",
                     "min": pos.min(axis=0).astype(float).tolist(), "max": pos.max(axis=0).astype(float).tolist()})
        accs.append({"bufferView": add(np.asarray(p["nrm"], "<f4").tobytes(), 34962), "componentType": 5126,
                     "count": len(pos), "type": "VEC3"})
        accs.append({"bufferView": add(np.asarray(p["uv"], "<f4").tobytes(), 34962), "componentType": 5126,
                     "count": len(pos), "type": "VEC2"})
        if p.get("uv1"):  # a second UV set (a copy), to test a material that names it
            accs.append({"bufferView": add(np.asarray(p["uv"], "<f4").tobytes(), 34962), "componentType": 5126,
                         "count": len(pos), "type": "VEC2"})
        faces = np.asarray(p["faces"]).reshape(-1).astype(idx_dt)
        a_idx = len(accs)
        accs.append({"bufferView": add(faces.tobytes(), 34963), "componentType": idx_ct, "count": len(faces), "type": "SCALAR"})
        pbr = {"metallicFactor": 0.0}
        if p.get("base_texture", True):
            images.append({"bufferView": add(png(p["image"])), "mimeType": "image/png"})
            textures.append({"source": len(images) - 1, "sampler": 0})
            pbr["baseColorTexture"] = {"index": len(textures) - 1}
        if "base_factor" in p:
            pbr["baseColorFactor"] = list(p["base_factor"])
        mat = {"pbrMetallicRoughness": pbr, "alphaMode": p.get("alpha", "OPAQUE"), "doubleSided": bool(p.get("double", False))}
        if "emissive" in p:
            mat["emissiveFactor"] = list(p["emissive"])
        if p.get("emissive_image") is not None:
            images.append({"bufferView": add(png(p["emissive_image"])), "mimeType": "image/png"})
            textures.append({"source": len(images) - 1, "sampler": 0})
            mat["emissiveTexture"] = {"index": len(textures) - 1, **({"texCoord": p["emissive_uv"]} if "emissive_uv" in p else {})}
        if "emissive_strength" in p:
            mat["extensions"] = {"KHR_materials_emissive_strength": {"emissiveStrength": p["emissive_strength"]}}
            extensions_used.add("KHR_materials_emissive_strength")
        materials.append(mat)
        attrs = {"POSITION": a_pos, "NORMAL": a_pos + 1, "TEXCOORD_0": a_pos + 2, **({"TEXCOORD_1": a_pos + 3} if p.get("uv1") else {})}
        meshes.append({"primitives": [{"attributes": attrs, "indices": a_idx, "material": len(materials) - 1, "mode": 4}]})
        nodes.append({"name": p.get("name", f"part{k}"), "mesh": len(meshes) - 1})
    root = {"name": "root", "children": list(range(1, len(nodes) + 1)), "extras": extras}
    doc = {"asset": {"version": "2.0", "generator": "EarthtoSpace render test fixture"}, "scene": 0,
           "scenes": [{"nodes": [0]}], "nodes": [root] + nodes,
           "meshes": meshes, "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(blob)}],
           "images": images, "samplers": [{"wrapS": 10497, "wrapT": 33071}], "textures": textures, "materials": materials}
    if extensions_used:
        doc["extensionsUsed"] = sorted(extensions_used)
    return F.glb(doc, blob)


def body_glb(body_id: str, lod: int, unit: float, *, texture=None, ring=None, ring_tilt=0.0, flattening=None,
             scale_error: float = 1.0, material: dict | None = None, axes_km=None, split: bool = False) -> bytes:
    """``material``: extra material keys of build_glb for the surface (the Sun gets SUN_LIKE with an emission map
    unless given); ``axes_km``: (x, y, z) semi-axes of a tri-axial body instead of main's radius; ``split``: the
    surface as two primitives (north and south halves), so that the body has a second VAO like many real files."""
    ref = C.body_table()[body_id]
    eq = ref.radius_m if ref.radius_kind == "equatorial" else None
    big = (eq or ref.mean_radius_m) / unit * scale_error
    seg = F.SEGMENTS[lod]
    pos, nrm, uv, faces = globe(big, seg, ref.flattening if flattening is None else flattening)
    if axes_km is not None:  # scale the unit sphere per axis; normals of an ellipsoid: divide by the axes
        ax = np.asarray(axes_km, np.float64) * 1000.0 / unit * scale_error
        pos, nrm = pos / big * ax, nrm / ax
        nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)
    tex = marked_texture() if texture is None else texture
    if material is None and body_id == "sun":
        material = {**SUN_LIKE, "emissive_image": sun_texture()}
    parts = [{"pos": pos, "nrm": nrm, "uv": uv, "faces": faces, "image": tex, "name": "Surface", **(material or {})}]
    if split:
        rows = np.asarray(faces).reshape(-1, 3)
        half = len(rows) // 2
        parts = [{**parts[0], "faces": rows[:half], "name": "SurfaceNorth"},
                 {**parts[0], "faces": rows[half:], "name": "SurfaceSouth"}]
    if ring is not None:
        rp, rn, ruv, rf = annulus(ring[0] * big, ring[1] * big, 48, ring_tilt)
        parts.append({"pos": rp, "nrm": rn, "uv": ruv, "faces": rf, "image": ring_texture(), "alpha": "BLEND",
                      "double": True, "name": "Rings"})
    e = {"body": body_id.capitalize(), "body_id": None, "lod": lod, "km_per_unit": unit / 1000.0}
    return build_glb(parts, e)


def registered(root, bodies: dict, everyone: bool = True) -> dict:
    """The full registered folder; every body (or, with everyone=False, only ``bodies``) rebuilt by body_glb with
    the kwargs in ``bodies`` = {body_id: kwargs}; -> manifest dict
    (also written to root / body_assets_manifest.json)."""
    doc = F.build(root)
    for row in doc["models"]:
        kw = bodies.get(row["body_id"], {} if everyone else None)
        if kw is None:
            continue
        for x in row["lods"]:
            data = body_glb(row["body_id"], x["lod"], row["metres_per_unit"], **kw)
            (root / x["file"]).write_bytes(data)
            x["bytes"], x["sha256"] = len(data), hashlib.sha256(data).hexdigest()
    (root / C.MANIFEST_NAME).write_text(json.dumps(doc), encoding="utf-8")
    return doc


def env(root, render: bool = True) -> dict:
    out = {C.ENV_SWITCH: "1", C.ENV_DIR: str(root)}
    if render:
        out["ETS_M5D_BODY_RENDER"] = "1"
    return out
