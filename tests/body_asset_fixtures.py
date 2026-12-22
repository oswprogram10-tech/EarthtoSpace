"""126 tiny synthetic GLBs with a complete manifest, written to a temp folder. No real model is used or copied."""

import hashlib
import json
import struct

from game.body_assets import contract as C

SEGMENTS = {0: 24, 1: 12, 2: 8}  # finest first, like the real files


def pack_of(ref):
    """Test data only: which real pack holds a body outside P is not known yet."""
    if ref.pack:
        return ref.pack
    return "S" if ref.radius_kind == "area_equivalent" else "M"


def glb(doc, blob=b""):
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    out = struct.pack("<I4s", len(js), b"JSON") + js
    if blob:
        out += struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(out)) + out


def model(half, segments, extras=None, node=None, **root):
    """An ellipsoid's declared box and triangle count; the buffer stays empty because nothing is drawn."""
    tri = segments * segments
    return glb({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
                "nodes": [{"name": "root", "children": [1], "extras": extras or {}},
                          {"name": "Surface", "mesh": 0, **(node or {})}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
                "accessors": [{"count": tri, "min": [-half] * 3, "max": [half] * 3}, {"count": tri * 3}],
                "buffers": [{"byteLength": 0}], **root})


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
