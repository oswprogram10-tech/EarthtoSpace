"""Read what the validator needs from a GLB: header, JSON chunk, mesh sizes, triangles, root extras.

No drawing and no third-party reader. Only the JSON chunk is interpreted; sizes come from the POSITION min/max that
glTF 2.0 requires.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass

import numpy as np


class GlbError(ValueError):
    pass


@dataclass(frozen=True)
class GlbInfo:
    triangles: int
    half_extents: tuple[tuple[str, float], ...]  # (node name, largest half size of its box) in model units
    extras: dict  # merged extras of the scene's root nodes
    copyright: str


def _local(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    x, y, z, w = (float(v) for v in node.get("rotation", (0, 0, 0, 1)))
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * np.array(node.get("scale", (1, 1, 1)), float)
    m[:3, 3] = node.get("translation", (0, 0, 0))
    return m


def read_info(data: bytes) -> GlbInfo:
    """Raises GlbError for anything that is not a self-contained glTF 2.0 binary with a drawable mesh."""
    try:
        return _read(data)
    except GlbError:
        raise
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError, struct.error) as exc:
        raise GlbError(f"broken glTF structure ({type(exc).__name__}: {exc})") from exc


def _read(data: bytes) -> GlbInfo:
    if len(data) < 20:
        raise GlbError("too short for a GLB")
    magic, version, length = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2:
        raise GlbError("not a glTF 2.0 binary")
    if length != len(data):
        raise GlbError("length in the header does not match the file")
    size, kind = struct.unpack_from("<I4s", data, 12)
    if kind != b"JSON" or 20 + size > len(data):
        raise GlbError("no JSON chunk")
    doc = json.loads(data[20:20 + size].decode("utf-8"))
    if str(doc["asset"]["version"]) != "2.0":
        raise GlbError("not glTF 2.0")
    for group in ("buffers", "images"):
        if any("uri" in x and not str(x["uri"]).startswith("data:") for x in doc.get(group, ())):
            raise GlbError(f"{group} point to files outside the GLB")
    nodes, meshes, accessors = doc["nodes"], doc["meshes"], doc["accessors"]
    roots = doc["scenes"][doc.get("scene", 0)]["nodes"]
    extras: dict = {}
    for r in roots:
        extras.update(nodes[r].get("extras") or {})
    triangles, boxes, seen = 0, [], set()
    stack = [(i, np.eye(4)) for i in reversed(roots)]
    while stack:
        i, parent = stack.pop()
        if i in seen:
            raise GlbError("a node is used twice")
        seen.add(i)
        node = nodes[i]
        world = parent @ _local(node)
        stack.extend((c, world) for c in reversed(node.get("children", ())))
        if "mesh" not in node:
            continue
        # Box in the mesh's own axes times the node scale, so a tilted node does not change the size
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for p in meshes[node["mesh"]]["primitives"]:
            if p.get("mode", 4) != 4:
                continue
            pos = accessors[p["attributes"]["POSITION"]]
            a, b = np.array(pos["min"], float), np.array(pos["max"], float)
            if a.shape != (3,) or b.shape != (3,) or not (np.isfinite(a).all() and np.isfinite(b).all()):
                raise GlbError("POSITION has no usable min/max")
            lo, hi = np.minimum(lo, a), np.maximum(hi, b)
            triangles += int(accessors[p["indices"]]["count"] if "indices" in p else pos["count"]) // 3
        if np.isfinite(lo).all():
            half = float(((hi - lo) * 0.5 * np.linalg.norm(world[:3, :3], axis=0)).max())
            boxes.append((str(node.get("name", i)), half))
    if not triangles or not boxes:
        raise GlbError("no triangles")
    return GlbInfo(triangles, tuple(boxes), extras, str(doc["asset"].get("copyright", "")))
