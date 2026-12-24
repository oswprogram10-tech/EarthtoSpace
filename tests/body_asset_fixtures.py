"""126 small synthetic GLBs with a complete manifest, written to a temp folder. No real model is used or copied.

R2: every file is a real triangle mesh (vertices, indices and an embedded PNG in the BIN chunk), so a file passes only
if its binary content is right; ``corrupt(kind)`` makes the six damaged files R1 accepted.
"""

import hashlib
import json
import struct

from game.body_assets import contract as C

SEGMENTS = {0: 24, 1: 12, 2: 8}  # finest first, like the real files


def pack_of(ref):
    """Test data only: which real pack holds a body outside P is not known yet."""
    if ref.pack:
        return ref.pack
    return "S" if _shape_model(ref) else "M"


def _shape_model(ref):
    """Test data only: the bodies whose radius comes from a shape model (area-equivalent catalogue rows and the asteroid
    index). P0 relabelled the asteroid rows volume_equivalent (that is what their meshes give); the S/M split of the
    synthetic packs stays exactly what it was."""
    return ref.radius_kind == "area_equivalent" or ref.source == C.SHAPE_MODEL_SOURCE


def glb(doc, blob=b""):
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    out = struct.pack("<I4s", len(js), b"JSON") + js
    if blob:
        blob += b"\0" * (-len(blob) % 4)  # chunks are 4-byte aligned; the buffer keeps its own byteLength
        out += struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(out)) + out


# A 1x1 PNG, embedded in every model like the real files' textures (test data, made here)
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a4c60000000049454e44ae426082")


def sphere(half, segments):
    """Vertices (float32) and triangle indices of a UV sphere of radius ``half``: segments x segments triangles
    (the pole rows are degenerate, as in many real UV spheres); its box is exactly +-half on every axis."""
    import numpy as np

    nlat, nlon = segments // 2, segments
    lat = np.linspace(-np.pi / 2, np.pi / 2, nlat + 1)[:, None]
    lon = np.linspace(0.0, 2 * np.pi, nlon + 1)[None, :]
    with np.errstate(invalid="ignore", over="ignore"):
        xyz = np.stack([np.cos(lat) * np.sin(lon), np.sin(lat) + 0 * lon, np.cos(lat) * np.cos(lon)], -1) * half
    xyz = np.where(np.abs(xyz) < 1e-12 * abs(half) if np.isfinite(half) else False, 0.0, xyz)
    v = xyz.reshape(-1, 3).astype("<f4")
    a = (np.arange(nlat)[:, None] * (nlon + 1) + np.arange(nlon)[None, :]).reshape(-1)
    b, c = a + 1, a + nlon + 1
    faces = np.stack([np.stack([a, c, b], 1), np.stack([b, c, c + 1], 1)], 1).reshape(-1, 3)
    return v, faces


def parts(half, segments, extras=None, node=None, image=True):
    """(document, BIN bytes) of a real triangle mesh with an embedded PNG texture."""
    import numpy as np

    v, faces = sphere(half, segments)
    kind, dt = (5123, "<u2") if len(v) < 65536 else (5125, "<u4")
    nlat, nlon = segments // 2, segments
    uv = np.stack(np.meshgrid(np.linspace(0, 1, nlon + 1), np.linspace(1, 0, nlat + 1)), -1).reshape(-1, 2)
    pos, idx, tex = v.tobytes(), faces.astype(dt).tobytes(), uv.astype("<f4").tobytes()
    idx += b"\0" * (-len(idx) % 4)
    blob = pos + idx + tex + (PNG if image else b"")
    with np.errstate(invalid="ignore"):
        lo, hi = v.min(axis=0).astype(float).tolist(), v.max(axis=0).astype(float).tolist()
    views = [{"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
             {"buffer": 0, "byteOffset": len(pos), "byteLength": len(faces) * 3 * np.dtype(dt).itemsize,
              "target": 34963}]
    views.append({"buffer": 0, "byteOffset": len(pos) + len(idx), "byteLength": len(tex), "target": 34962})
    prim = {"attributes": {"POSITION": 0, "TEXCOORD_0": 2}, "indices": 1, "mode": 4}
    doc = {"asset": {"version": "2.0", "generator": "EarthtoSpace test fixture"}, "scene": 0,
           "scenes": [{"nodes": [0]}],
           "nodes": [{"name": "root", "children": [1], "extras": extras or {}},
                     {"name": "Surface", "mesh": 0, **(node or {})}],
           "meshes": [{"primitives": [prim]}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3", "min": lo,
                          "max": hi},
                         {"bufferView": 1, "componentType": kind, "count": len(faces) * 3, "type": "SCALAR"},
                         {"bufferView": 2, "componentType": 5126, "count": len(v), "type": "VEC2"}],
           "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    if image:
        views.append({"buffer": 0, "byteOffset": len(pos) + len(idx) + len(tex), "byteLength": len(PNG)})
        doc.update(images=[{"bufferView": 3, "mimeType": "image/png"}], samplers=[{}],
                   textures=[{"source": 0, "sampler": 0}],
                   materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}])
        prim["material"] = 0
    return doc, blob


def model(half, segments, extras=None, node=None, **root):
    """A real ellipsoid mesh: vertices, triangle indices and an embedded image in the BIN chunk. ``root`` replaces
    top-level glTF keys (for broken cases)."""
    doc, blob = parts(half, segments, extras, node)
    doc.update(root)
    return glb(doc, blob)


def _corrupt(kind):
    doc, blob = parts(1.0, 8)
    if kind == "buffer_overflow":  # a buffer view reaching past the bytes the file has
        doc["bufferViews"][0]["byteLength"] = len(blob) + 64
    elif kind == "negative_mesh":  # Python would quietly take the last mesh
        doc["nodes"][1]["mesh"] = -1
    elif kind == "index_past_vertices":  # a triangle corner after the last vertex
        n = doc["accessors"][0]["count"]
        at = doc["bufferViews"][1]["byteOffset"]
        blob = blob[:at] + struct.pack("<H", n) + blob[at + 2:]
    elif kind == "truncated_bin":  # the file was cut: the BIN chunk ends before its declared length
        data = glb(doc, blob)[:-16]
        return data[:8] + struct.pack("<I", len(data)) + data[12:]
    elif kind == "bad_image_reference":  # a texture naming an image that does not exist
        doc["textures"][0]["source"] = 5
    elif kind == "min_above_max":  # declared box upside down
        a = doc["accessors"][0]
        a["min"], a["max"] = a["max"], a["min"]
    else:
        raise ValueError(kind)
    return glb(doc, blob)


CORRUPT = ("buffer_overflow", "negative_mesh", "index_past_vertices", "truncated_bin", "bad_image_reference",
           "min_above_max")


def corrupt(kind):
    """One of the six damaged GLBs R1 accepted (``CORRUPT``)."""
    return _corrupt(kind)


def write(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return {"file": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def build(root):
    """-> manifest dict; every file, right and ID is in order."""
    rights = {}
    for p in C.PACK_METRES_PER_UNIT:
        d = write(root, f"{p}/THIRD_PARTY_ASSETS.md", f"synthetic {p}".encode())
        rights[p] = {"status": C.CONFIRMED, "license_id": "TEST", "credit": f"test {p}",
                     "redistribution": "NOT_APPROVED",
                     "third_party_doc": {"file": d["file"], "sha256": d["sha256"]}}
    rows = []
    for b, ref in C.body_table().items():
        pack = pack_of(ref)
        unit = C.PACK_METRES_PER_UNIT[pack]
        eq = ref.radius_m if ref.radius_kind == "equatorial" else None
        big = eq or ref.mean_radius_m
        lods = []
        for k in C.GLB_LODS:
            e = {"body": b.capitalize(), "body_id": None, "lod": k, "km_per_unit": unit / 1000.0}
            lods.append({"lod": k, **write(root, f"{pack}/glb/{b}-LOD{k}.glb", model(big / unit, SEGMENTS[k], e))})
        rows.append({"body_id": b, "id_status": C.CONFIRMED, "source_key": f"{pack}.preview.{b}",
                     "revision_status": "CURRENT", "pack": pack, "metres_per_unit": unit, "axes": C.AXES,
                     "equatorial_radius_m": eq, "representative_radius_m": ref.mean_radius_m, "framing_radius_m": None,
                     "rights_id": pack, "lods": lods})
    return {"schema": C.SCHEMA, "assembly_id": C.ASSEMBLY_ID, "glb_lod_order": C.LOD_ORDER, "rights": rights,
            "models": rows}


def synthetic_table():
    """The main table without the recorded real files, so that synthetic files may stand in for them."""
    import dataclasses

    return {k: dataclasses.replace(v, known={}) for k, v in C.body_table().items()}


# ---------------------------------------------------------------------- a draft-like folder (structure only)
# The real pack folders were not readable here. This layout copies only what the user's draft report says about
# them: P files name their body, M files give physical_radius_km instead of mean_km, S files name nothing inside (the
# body is only in the file name, each level with its own temporary key) and S has its rights document in two places.
# Which bodies are in M and which in S is not known: the 20/12 split below matches the counts only.
S_EXTRA = ("haumea", "makemake")  # arbitrary, to reach 12 S bodies


def draft_pack_of(b, ref):
    if ref.pack:
        return ref.pack
    return "S" if _shape_model(ref) or b in S_EXTRA else "M"


def draft_layout(root):
    """Write the folder; -> {body: pack}."""
    packs = {}
    for b, ref in C.body_table().items():
        pack = packs[b] = draft_pack_of(b, ref)
        unit = C.PACK_METRES_PER_UNIT[pack]
        eq = ref.radius_m if ref.radius_kind == "equatorial" else None
        big = eq or ref.mean_radius_m
        for k in C.GLB_LODS:
            if pack == "P":
                e = {"body": b.capitalize(), "body_id": None, "lod": k, "km_per_unit": 1000.0,
                     "temporary_key": f"P.preview.{b}", "equatorial_km": big / 1000.0}
                rel = f"P/glb/{b.capitalize()}_LOD{k}.glb"
            elif pack == "M":
                e = {"body": b.capitalize(), "lod": k, "km_per_unit": 1000.0, "physical_radius_km": big / 1000.0}
                rel = f"M/glb/{b}_lod{k}.glb"
            else:
                e = {"temporary_key": f"S.preview.{b}.lod{k}", "m_per_unit": 1.0}
                rel = f"S/models/{b}-LOD{k}.glb"
            write(root, rel, model(big / unit, SEGMENTS[k], e))
    write(root, "P/THIRD_PARTY_ASSETS.md", b"synthetic P rights")
    write(root, "P/provenance/THIRD_PARTY_ASSETS.md", b"synthetic P rights, provenance copy")
    write(root, "M/THIRD_PARTY_ASSETS.md", b"synthetic M rights")
    write(root, "S/THIRD_PARTY_ASSETS.md", b"synthetic S rights")
    write(root, "S/docs/THIRD_PARTY_ASSETS.md", b"synthetic S rights")
    return packs
