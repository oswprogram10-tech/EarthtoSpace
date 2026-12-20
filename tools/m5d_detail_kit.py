"""M5-D detail map: build the local model kit from the user's approved original ZIPs (external review tool).

    .venv/Scripts/python -m tools.m5d_detail_kit --zips DIR [--out local_data/m5d_detail_kit]

Reads only the ZIPs listed in tools/m5d_detail/kit_sources.json, and only when their size and SHA-256 match.
Nothing is downloaded, uploaded or committed: the kit is written to the git-ignored local_data folder.

* GLB models (nature packs): parsed as data (JSON chunk + BIN chunk), node transforms applied, primitives
  merged; colour = COLOR_0 x baseColorFactor (or the factor alone). No textures are used by these packs.
* South-coast houses (Tongyeong v6): the ``exactHouses`` JSON object embedded in Tongyeong-1836.html is
  decoded as data (base64 float32 x 9 per vertex: position, normal, colour; uint16 index). No script runs.

Each model is written as models/<id>.npz (near_* and far_* arrays: pos, nrm, col float32, idx uint32) and
listed in kit_manifest.json with its triangle counts, bounds, footprint radius and SHA-256 of source and output.
A ZIP that is missing or does not match is reported per model as blocked; nothing is replaced by a stand-in.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import struct
import sys
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "tools" / "m5d_detail" / "kit_sources.json"
DEFAULT_OUT = ROOT / "local_data" / "m5d_detail_kit"
KIT_SCHEMA = "ets.m5d.detail_kit/1"

_COMP = {5120: (np.int8, 127.0), 5121: (np.uint8, 255.0), 5122: (np.int16, 32767.0), 5123: (np.uint16, 65535.0),
         5125: (np.uint32, None), 5126: (np.float32, None)}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ----------------------------------------------------------------------------- GLB
def _accessor(j: dict, binb: bytes, idx: int) -> np.ndarray:
    a = j["accessors"][idx]
    dt, norm = _COMP[a["componentType"]]
    n = _NCOMP[a["type"]]
    bv = j["bufferViews"][a["bufferView"]]
    off = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    item = np.dtype(dt).itemsize * n
    stride = bv.get("byteStride", item)
    count = a["count"]
    if stride == item:
        arr = np.frombuffer(binb, dtype=dt, count=count * n, offset=off).reshape(count, n)
    else:
        raw = np.frombuffer(binb, dtype=np.uint8, count=stride * (count - 1) + item, offset=off)
        rows = np.lib.stride_tricks.as_strided(raw, shape=(count, item), strides=(stride, 1))
        arr = np.ascontiguousarray(rows).view(dt).reshape(count, n)
    arr = arr.astype(np.float64) if dt != np.uint32 else arr.astype(np.int64)
    if norm is not None and a.get("normalized", a["componentType"] != 5126 and a["type"] != "SCALAR"):
        arr = np.maximum(arr / norm, -1.0)
    return arr


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(node.get("translation", [0, 0, 0]), dtype=np.float64)
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    s = np.array(node.get("scale", [1, 1, 1]), dtype=np.float64)
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * s[None, :]
    m[:3, 3] = t
    return m


def read_glb(data: bytes) -> dict[str, np.ndarray]:
    """Merged triangle mesh of a GLB: pos/nrm/col float32 [V,3], idx uint32 [T*3]. Y up, metres."""
    magic, version, _length = struct.unpack("<4sII", data[:12])
    if magic != b"glTF" or version != 2:
        raise ValueError("not a glTF 2.0 binary")
    jl, jt = struct.unpack("<I4s", data[12:20])
    j = json.loads(data[20:20 + jl])
    bl, bt = struct.unpack("<I4s", data[20 + jl:28 + jl])
    binb = data[28 + jl:28 + jl + bl]
    pos, nrm, col, idx = [], [], [], []
    base = 0

    def walk(ni: int, parent: np.ndarray) -> None:
        nonlocal base
        node = j["nodes"][ni]
        m = parent @ _node_matrix(node)
        if "mesh" in node:
            nm = np.linalg.inv(m[:3, :3]).T
            for p in j["meshes"][node["mesh"]]["primitives"]:
                if p.get("mode", 4) != 4:
                    raise ValueError("only triangle lists are supported")
                at = p["attributes"]
                v = _accessor(j, binb, at["POSITION"])
                n = _accessor(j, binb, at["NORMAL"]) if "NORMAL" in at else np.tile([0.0, 1.0, 0.0], (v.shape[0], 1))
                mat = j.get("materials", [{}])[p["material"]] if "material" in p else {}
                factor = np.array(mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1]))[:3]
                c = _accessor(j, binb, at["COLOR_0"])[:, :3] if "COLOR_0" in at else np.ones((v.shape[0], 3))
                i = _accessor(j, binb, p["indices"])[:, 0] if "indices" in p else np.arange(v.shape[0])
                vw = v @ m[:3, :3].T + m[:3, 3]
                nw = n @ nm.T
                nw /= np.maximum(np.linalg.norm(nw, axis=1, keepdims=True), 1e-12)
                if np.linalg.det(m[:3, :3]) < 0:
                    i = i.reshape(-1, 3)[:, ::-1].ravel()
                pos.append(vw)
                nrm.append(nw)
                col.append(c * factor[None, :])
                idx.append(i + base)
                base += v.shape[0]
        for ch in node.get("children", []):
            walk(ch, m)

    scene = j.get("scenes", [{"nodes": list(range(len(j["nodes"])))}])[j.get("scene", 0)]
    for ni in scene["nodes"]:
        walk(ni, np.eye(4))
    return {"pos": np.vstack(pos).astype(np.float32), "nrm": np.vstack(nrm).astype(np.float32),
            "col": np.clip(np.vstack(col), 0, 1).astype(np.float32), "idx": np.concatenate(idx).astype(np.uint32)}


# ----------------------------------------------------------------------------- Tongyeong houses
def read_exact_houses(html: str) -> dict[str, dict]:
    """The exactHouses object of Tongyeong-1836.html, parsed as JSON (no script is run)."""
    key = "const exactHouses="
    i = html.index(key)
    obj, _end = json.JSONDecoder().raw_decode(html, html.index("{", i))
    return obj


def house_mesh(entry: dict) -> dict[str, np.ndarray]:
    v = np.frombuffer(base64.b64decode(entry["data"]), dtype="<f4").reshape(-1, 9)
    i = np.frombuffer(base64.b64decode(entry["index"]), dtype="<u2").astype(np.uint32)
    if i.size != 3 * entry["triangles"]:
        raise ValueError("triangle count differs from the embedded record")
    return {"pos": v[:, 0:3].astype(np.float32), "nrm": v[:, 3:6].astype(np.float32),
            "col": np.clip(v[:, 6:9], 0, 1).astype(np.float32), "idx": i}


# ----------------------------------------------------------------------------- kit
def mesh_info(m: dict[str, np.ndarray]) -> dict:
    lo, hi = m["pos"].min(axis=0), m["pos"].max(axis=0)
    r = float(np.hypot(m["pos"][:, 0], m["pos"][:, 2]).max())
    return {"triangles": int(m["idx"].size // 3), "vertices": int(m["pos"].shape[0]),
            "bounds_min": [round(float(x), 4) for x in lo], "bounds_max": [round(float(x), 4) for x in hi],
            "radius_xz_m": round(r, 4), "height_m": round(float(hi[1] - max(lo[1], 0.0)), 4)}


def arrays_sha(near: dict, far: dict) -> str:
    h = hashlib.sha256()
    for m in (near, far):
        for k in ("pos", "nrm", "col", "idx"):
            h.update(np.ascontiguousarray(m[k]).tobytes())
    return h.hexdigest()


def build(zips: Path, out: Path) -> dict:
    src = json.loads(SOURCES.read_text(encoding="utf-8"))
    (out / "models").mkdir(parents=True, exist_ok=True)
    opened: dict[str, zipfile.ZipFile | str] = {}
    for key, s in src["sources"].items():
        p = zips / s["file"]
        if not p.is_file():
            opened[key] = f"missing: {s['file']}"
            continue
        data = p.read_bytes()
        if len(data) != s["bytes"] or sha256(data) != s["sha256"]:
            opened[key] = f"SHA-256 / size differs from the lock: {s['file']}"
            continue
        import io

        opened[key] = zipfile.ZipFile(io.BytesIO(data))
    houses = {}
    models, blocked = {}, {}
    for m in src["models"]:
        z = opened[m["source"]]
        if isinstance(z, str):
            blocked[m["id"]] = z
            continue
        try:
            if m["kind"] == "house":
                if m["member"] not in houses:
                    raw = z.read(m["member"])
                    houses[m["member"]] = (read_exact_houses(raw.decode("utf-8")), sha256(raw))
                table, member_sha = houses[m["member"]]
                near, far = house_mesh(table[m["near"]]), house_mesh(table[m["far"]])
                origin = {"near_record_sha256": table[m["near"]]["sha256"], "far_record_sha256": table[m["far"]]["sha256"],
                          "member": m["member"], "member_sha256": member_sha}
            else:
                bn, bf = z.read(m["near"]), z.read(m["far"])
                near, far = read_glb(bn), read_glb(bf)
                origin = {"near_member": m["near"], "near_sha256": sha256(bn), "far_member": m["far"], "far_sha256": sha256(bf)}
        except (KeyError, ValueError) as exc:
            blocked[m["id"]] = f"{type(exc).__name__}: {exc}"
            continue
        np.savez(out / "models" / f"{m['id']}.npz", **{f"near_{k}": v for k, v in near.items()},
                 **{f"far_{k}": v for k, v in far.items()})
        ni, fi = mesh_info(near), mesh_info(far)
        rec = {"kind": m["kind"], "label": m.get("label", m["id"]), "near": ni, "far": fi,
               "footprint_r_m": ni["radius_xz_m"], "height_m": ni["height_m"],
               "arrays_sha256": arrays_sha(near, far), "source_file": src["sources"][m["source"]]["file"],
               "source_sha256": src["sources"][m["source"]]["sha256"], **origin}
        for k in ("porch_m", "approach_h_m"):
            if k in m:
                rec[k] = m[k]
        if m["kind"] == "house":  # door side +Z: half depth to the front wall, half width along X
            rec["half_width_m"] = round(max(-ni["bounds_min"][0], ni["bounds_max"][0]), 4)
            rec["half_depth_back_m"] = round(-ni["bounds_min"][2], 4)
            rec["half_depth_front_m"] = round(ni["bounds_max"][2], 4)
        models[m["id"]] = rec
    manifest = {"schema": KIT_SCHEMA, "sources_sha256": sha256(SOURCES.read_bytes()), "models": models,
                "blocked": blocked, "blocked_sources": src["blocked_sources"]}
    (out / "kit_manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zips", type=Path, required=True, help="folder holding the approved original ZIPs")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    man = build(a.zips, a.out)
    print(f"kit: {len(man['models'])} models, {len(man['blocked'])} blocked -> {a.out}")
    for k, why in man["blocked"].items():
        print(f"  blocked {k}: {why}")
    return 0 if man["models"] else 1


if __name__ == "__main__":
    sys.exit(main())
