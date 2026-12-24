"""Write the TEST-ONLY synthetic body slice (build/body_slice_selftest.py): five files, the same bytes everywhere.

Wholly original and disposable: a sphere made here by subdividing an octahedron (only +, -, *, / and sqrt in Python
floats, so every platform gets the same float32 values), one plain colour per level in an uncompressed PNG written here
(stored deflate blocks: no zlib build can change it), the slice's own runtime manifest and its synthetic rights note.
It is not a model of the real body, contains no real or third-party data and is never part of a release.
R2: the three GLBs are written at ceres/lod0|1|2.glb (the canonical installed paths under assets/bodies/glb), the manifest
and the notice in ets-synthetic-slice/; the rights record has a validity date (so a test can expire it) and says no more
than that this geometry was generated here.

  python tools/body_slice_fixture.py --out <an empty folder>     # writes the five files (the folder is assets/bodies/glb)
  python tools/body_slice_fixture.py --print-sha                  # bytes and SHA-256 the slice pins
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.body_assets import contract as C  # noqa: E402
from build import body_slice_selftest as S  # noqa: E402

SUBDIVISIONS = {0: 4, 1: 3, 2: 2}  # 2048 / 512 / 128 triangles: LOD0 is the finest
TEX = 4  # texture side in pixels


def octa_sphere(n: int):
    """(vertices as unit-length Python float triples, triangles) of an octahedron subdivided ``n`` times, outward."""
    verts = [(1.0, 0.0, 0.0), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)]
    faces = [(4, 0, 2), (0, 5, 2), (5, 1, 2), (1, 4, 2), (0, 4, 3), (5, 0, 3), (1, 5, 3), (4, 1, 3)]
    for _ in range(n):
        cache: dict[tuple[int, int], int] = {}

        def mid(a: int, b: int) -> int:
            k = (a, b) if a < b else (b, a)
            if k not in cache:
                x, y, z = ((verts[a][i] + verts[b][i]) / 2.0 for i in range(3))
                r = math.sqrt(x * x + y * y + z * z)
                verts.append((x / r, y / r, z / r))
                cache[k] = len(verts) - 1
            return cache[k]

        nxt = []
        for a, b, c in faces:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nxt += [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
        faces = nxt
    return verts, faces


def png(rgb: tuple[int, int, int], side: int = TEX) -> bytes:
    """A plain-colour RGBA PNG with stored (uncompressed) deflate blocks."""
    raw = b"".join(b"\0" + bytes((*rgb, 255)) * side for _ in range(side))
    stream = b"\x78\x01" + b"\x01" + struct.pack("<HH", len(raw), len(raw) ^ 0xFFFF) + raw + struct.pack(">I", zlib.adler32(raw))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", stream) + chunk(b"IEND", b""))


def f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", v))[0]


def glb(lod: int) -> bytes:
    ref = C.body_table()[S.BODY]
    radius = ref.mean_radius_m / C.PACK_METRES_PER_UNIT[S.PACK]  # model units
    verts, faces = octa_sphere(SUBDIVISIONS[lod])
    pos = [tuple(f32(c * radius) for c in v) for v in verts]
    nrm = [tuple(f32(c) for c in v) for v in verts]
    uv = [(f32((v[0] + 1.0) / 2.0), f32((1.0 - v[1]) / 2.0)) for v in verts]
    blob = b""
    views = []

    def add(data: bytes, target=None) -> int:
        nonlocal blob
        blob += b"\0" * (-len(blob) % 4)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), **({"target": target} if target else {})})
        blob += data
        return len(views) - 1

    v_pos = add(b"".join(struct.pack("<3f", *p) for p in pos), 34962)
    v_nrm = add(b"".join(struct.pack("<3f", *p) for p in nrm), 34962)
    v_uv = add(b"".join(struct.pack("<2f", *p) for p in uv), 34962)
    v_idx = add(b"".join(struct.pack("<3H", *f) for f in faces), 34963)
    v_img = add(png(S.LOD_RGB[lod]))
    lo = [min(p[i] for p in pos) for i in range(3)]
    hi = [max(p[i] for p in pos) for i in range(3)]
    extras = {"body": S.BODY.capitalize(), "body_id": S.BODY, "lod": lod, "km_per_unit": C.PACK_METRES_PER_UNIT[S.PACK] / 1000.0,
              "ets_slice": S.SLICE_ID, "synthetic_test_only": True}
    doc = {"asset": {"version": "2.0", "generator": "EarthtoSpace synthetic body slice (test only)"}, "scene": 0,
           "scenes": [{"nodes": [0]}],
           "nodes": [{"name": "root", "children": [1], "extras": extras}, {"name": "Surface", "mesh": 0}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3,
                                       "material": 0, "mode": 4}]}],
           "accessors": [{"bufferView": v_pos, "componentType": 5126, "count": len(pos), "type": "VEC3", "min": lo, "max": hi},
                         {"bufferView": v_nrm, "componentType": 5126, "count": len(pos), "type": "VEC3"},
                         {"bufferView": v_uv, "componentType": 5126, "count": len(pos), "type": "VEC2"},
                         {"bufferView": v_idx, "componentType": 5123, "count": 3 * len(faces), "type": "SCALAR"}],
           "bufferViews": views, "buffers": [{"byteLength": len(blob)}],
           "images": [{"bufferView": v_img, "mimeType": "image/png"}],
           "samplers": [{"wrapS": 33071, "wrapT": 33071}], "textures": [{"source": 0, "sampler": 0}],
           "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0.0},
                          "alphaMode": "OPAQUE", "doubleSided": False}]}
    js = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    js += b" " * (-len(js) % 4)
    blob += b"\0" * (-len(blob) % 4)
    body = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def rights_doc() -> bytes:
    return ("# Synthetic test slice: notice\n\n"
            f"Slice {S.SLICE_ID}. The three files {', '.join(S.LOD_REL.values())} are spheres generated by\n"
            "tools/body_slice_fixture.py in the EarthtoSpace repository: no real model, texture, scan or third-party\n"
            "data is in them. They exist only to test the installed render path, live only in a disposable test copy\n"
            "and are never released. This note decides no rights for any real model of this body.\n\n"
            f"License id: {S.LICENSE_ID}. Redistribution: {S.REDISTRIBUTION}.\n"
            f"Approval: {S.APPROVAL}.\n").encode("ascii")


def files() -> dict[str, bytes]:
    """path under assets/bodies/glb -> bytes of the five slice files."""
    out = {S.LOD_REL[k]: glb(k) for k in C.GLB_LODS}
    doc_bytes = out[S.NOTICE_REL] = rights_doc()
    ref = C.body_table()[S.BODY]
    unit = C.PACK_METRES_PER_UNIT[S.PACK]
    manifest = {
        "schema": C.SCHEMA, "assembly_id": C.ASSEMBLY_ID, "glb_lod_order": C.LOD_ORDER,
        "slice_id": S.SLICE_ID, "test_only": True,
        "rights": {S.PACK: {"status": C.CONFIRMED, "license_id": S.LICENSE_ID, "credit": S.CREDIT,
                            "redistribution": S.REDISTRIBUTION, "approval": S.APPROVAL, "valid_until": S.VALID_UNTIL,
                            "third_party_doc": {"file": S.NOTICE_REL, "sha256": hashlib.sha256(doc_bytes).hexdigest()}}},
        "models": [{"body_id": S.BODY, "id_status": C.CONFIRMED, "source_key": f"slice.{S.SLICE_ID}.{S.BODY}",
                    "revision_status": "CURRENT", "pack": S.PACK, "metres_per_unit": unit, "axes": C.AXES,
                    "equatorial_radius_m": None, "representative_radius_m": ref.mean_radius_m, "framing_radius_m": None,
                    "rights_id": S.PACK,
                    "lods": [{"lod": k, "file": S.LOD_REL[k], "bytes": len(out[S.LOD_REL[k]]),
                              "sha256": hashlib.sha256(out[S.LOD_REL[k]]).hexdigest()} for k in C.GLB_LODS]}],
    }
    out[S.MANIFEST_REL] = (json.dumps(manifest, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
    return {k: out[k] for k in S.FILES}


def write(folder: Path) -> dict[str, str]:
    """Write the five files under ``folder`` (assets/bodies/glb of a copy); none of them may exist; -> path: SHA-256."""
    folder = Path(folder)
    data = files()
    there = [k for k in data if (folder / k).exists() or (folder / k).parent.exists() and (folder / k).parent.is_symlink()]
    if there:
        raise SystemExit(f"refusing: {there} already exist under {folder}")
    out = {}
    for name, b in data.items():
        p = folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
        out[name] = hashlib.sha256(b).hexdigest()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--print-sha", action="store_true")
    a = ap.parse_args(argv)
    if a.out is None and not a.print_sha:
        ap.error("give --out or --print-sha")
    data = files()
    shas = write(a.out) if a.out else {k: hashlib.sha256(v).hexdigest() for k, v in data.items()}
    for k, v in shas.items():
        print(f"{len(data[k]):8d} {v}  {k}")
    bad = [k for k, v in shas.items() if S.FILES[k] != (len(data[k]), v)]
    print("PINNED: " + ("same" if not bad else f"DIFFERENT for {bad}"))
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
