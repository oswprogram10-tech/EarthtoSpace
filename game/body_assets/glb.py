"""Read and check what the validator needs from a GLB: chunks, references, binary ranges, geometry, images, extras.

No drawing and no third-party reader. R2: the JSON is no longer trusted on its own. Every index must point at
something that exists (no negative or out-of-range mesh, node, accessor, buffer view, image, texture, sampler or
material), every buffer view and accessor must lie inside the bytes the GLB really has (BIN chunk or a data URI),
triangle indices must stay below the vertex count, POSITION must be finite and match its declared min/max
(min <= max), and at least one triangle must have an area. Sizes come from the vertex data itself. Any problem,
including numbers too large for a float or a required extension (Draco, meshopt, KTX2 ...) it cannot read, is a
``GlbError``; nothing else escapes ``read_info``.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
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
    vertices: int = 0  # POSITION entries of the counted triangle primitives
    images: int = 0  # embedded images whose bytes were checked


COMPONENTS = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
INDEX_TYPES = (5121, 5123, 5125)
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
IMAGE_MAGIC = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
TRIANGLES = 4
BOUND_TOL = 1e-5  # declared POSITION min/max against the data (relative; float32 data written as JSON doubles)


def _local(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(_floats(node["matrix"], 16, "node matrix"), float).reshape(4, 4).T
    x, y, z, w = _floats(node.get("rotation", (0, 0, 0, 1)), 4, "node rotation")
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * np.array(_floats(node.get("scale", (1, 1, 1)), 3, "node scale"), float)
    m[:3, 3] = _floats(node.get("translation", (0, 0, 0)), 3, "node translation")
    return m


def read_info(data: bytes) -> GlbInfo:
    """Raises GlbError for anything that is not a self-contained, consistent glTF 2.0 binary with a drawable mesh."""
    try:
        with np.errstate(all="ignore"):  # overflow shows as inf/nan and is refused below, without a warning
            return _Reader(data).info()
    except GlbError:
        raise
    except RecursionError as exc:
        raise GlbError("broken glTF structure (nested too deeply)") from exc
    except Exception as exc:  # noqa: BLE001 - a public check answers with a structured rejection, never a crash
        raise GlbError(f"broken glTF structure ({type(exc).__name__}: {str(exc)[:160]})") from exc


# ---------------------------------------------------------------------- small checks
def _int(v, what: str, lo: int = 0, hi: int | None = None) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < lo or (hi is not None and v > hi):
        raise GlbError(f"{what} is {_short(v)}")
    return v


def _floats(v, n: int, what: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise GlbError(f"{what} must be {n} numbers")
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise GlbError(f"{what} holds {_short(x)}")
        try:
            f = float(x)
        except OverflowError:
            raise GlbError(f"{what} holds a number too large for a float") from None
        if not math.isfinite(f):
            raise GlbError(f"{what} is not finite")
        out.append(f)
    return out


def _short(v) -> str:
    s = repr(v)
    return s if len(s) <= 40 else s[:37] + "..."


def _list(doc: dict, key: str) -> list:
    v = doc.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
        raise GlbError(f"{key} is not a list of objects")
    return v


def _ref(items: list, i, what: str) -> dict:
    """``items[i]`` for a real, non-negative index; Python's negative indexing is never used."""
    if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(items):
        raise GlbError(f"{what} points at {_short(i)}, which does not exist ({len(items)} present)")
    return items[i]


def _data_uri(uri: str, what: str) -> bytes:
    head, sep, body = uri.partition(",")
    if not head.startswith("data:") or not head.endswith(";base64") or not sep:
        raise GlbError(f"{what} points to a file outside the GLB")
    try:
        return base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError):
        raise GlbError(f"{what}: broken base64 data") from None


def _texcoords(material: dict) -> set[int]:
    """UV sets the material's textures read (``texCoord``, 0 when absent)."""
    pbr = material.get("pbrMetallicRoughness") or {}
    infos = [pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"), material.get("normalTexture"),
             material.get("occlusionTexture"), material.get("emissiveTexture")]
    return {_int(t.get("texCoord", 0), "texCoord", 0, 7) for t in infos if isinstance(t, dict)}


# ---------------------------------------------------------------------- reader
class _Reader:
    def __init__(self, data: bytes):
        self.data = bytes(data)

    # chunks ------------------------------------------------------------
    def _chunks(self) -> tuple[dict, bytes | None]:
        d = self.data
        if len(d) < 20:
            raise GlbError("too short for a GLB")
        magic, version, length = struct.unpack_from("<4sII", d)
        if magic != b"glTF" or version != 2:
            raise GlbError("not a glTF 2.0 binary")
        if length != len(d):
            raise GlbError("length in the header does not match the file")
        pos, chunks = 12, []
        while pos < len(d):
            if pos + 8 > len(d):
                raise GlbError("chunk header cut off (truncated file)")
            size, kind = struct.unpack_from("<I4s", d, pos)
            if size % 4:
                raise GlbError(f"chunk {kind!r} length is not a multiple of 4")
            end = pos + 8 + size
            if end > len(d):
                raise GlbError(f"chunk {kind!r} runs past the end of the file (truncated)")
            chunks.append((kind, d[pos + 8:end]))
            pos = end
        if not chunks or chunks[0][0] != b"JSON":
            raise GlbError("no JSON chunk")
        bins = [i for i, (k, _) in enumerate(chunks) if k == b"BIN\0"]
        if bins and bins != [1]:
            raise GlbError("the BIN chunk must be the second and only one")
        doc = json.loads(chunks[0][1].decode("utf-8"))
        if not isinstance(doc, dict):
            raise GlbError("the JSON chunk is not an object")
        return doc, (chunks[1][1] if bins else None)

    # binary ------------------------------------------------------------
    def _buffers(self, doc: dict, bin_chunk: bytes | None) -> list[bytes]:
        out = []
        for i, b in enumerate(_list(doc, "buffers")):
            n = _int(b.get("byteLength"), f"buffers[{i}].byteLength", 1)
            if "uri" in b:
                if not isinstance(b["uri"], str):
                    raise GlbError(f"buffers[{i}].uri is not text")
                raw = _data_uri(b["uri"], f"buffers[{i}]")
                if len(raw) < n:
                    raise GlbError(f"buffers[{i}] holds {len(raw)} bytes, byteLength says {n}")
            else:
                if i != 0 or bin_chunk is None:
                    raise GlbError(f"buffers[{i}] has no data: no BIN chunk for it")
                if n > len(bin_chunk) or len(bin_chunk) - n > 3:
                    raise GlbError(f"buffers[{i}].byteLength {n} does not fit the BIN chunk of {len(bin_chunk)} bytes")
                raw = bin_chunk
            out.append(raw[:n])
        return out

    def _views(self, doc: dict, buffers: list[bytes]) -> list[tuple[bytes, int | None]]:
        out = []
        for i, v in enumerate(_list(doc, "bufferViews")):
            buf = buffers[self._index(v.get("buffer"), len(buffers), f"bufferViews[{i}].buffer")]
            off = _int(v.get("byteOffset", 0), f"bufferViews[{i}].byteOffset")
            n = _int(v.get("byteLength"), f"bufferViews[{i}].byteLength", 1)
            if off + n > len(buf):
                raise GlbError(f"bufferViews[{i}] ends at byte {off + n}, past its buffer of {len(buf)} bytes")
            stride = v.get("byteStride")
            if stride is not None:
                _int(stride, f"bufferViews[{i}].byteStride", 4, 252)
                if stride % 4:
                    raise GlbError(f"bufferViews[{i}].byteStride is not a multiple of 4")
            out.append((buf[off:off + n], stride))
        return out

    @staticmethod
    def _index(i, n: int, what: str) -> int:
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n:
            raise GlbError(f"{what} points at {_short(i)}, which does not exist ({n} present)")
        return i

    def _accessors(self, doc: dict, views) -> list[dict]:
        """Check every accessor's type and byte range (no data read yet)."""
        out = []
        for i, a in enumerate(_list(doc, "accessors")):
            what = f"accessors[{i}]"
            ct = a.get("componentType")
            if isinstance(ct, bool) or ct not in COMPONENTS:
                raise GlbError(f"{what}.componentType is {_short(ct)}")
            if a.get("type") not in WIDTH:
                raise GlbError(f"{what}.type is {_short(a.get('type'))}")
            n = WIDTH[a["type"]]
            count = _int(a.get("count"), f"{what}.count", 1)
            if "sparse" in a:
                raise GlbError(f"{what}: sparse accessors are not accepted")
            size = np.dtype(COMPONENTS[ct]).itemsize
            ok = {"ct": ct, "n": n, "count": count, "view": None}
            if "bufferView" in a:
                vi = self._index(a["bufferView"], len(views), f"{what}.bufferView")
                raw, stride = views[vi]
                off = _int(a.get("byteOffset", 0), f"{what}.byteOffset")
                if off % size:
                    raise GlbError(f"{what}.byteOffset is not aligned to its component size")
                elem = size * n
                step = stride or elem
                if step < elem:
                    raise GlbError(f"{what}: byteStride {step} is shorter than one element ({elem})")
                end = off + step * (count - 1) + elem
                if end > len(raw):
                    raise GlbError(f"{what} reads to byte {end} of a buffer view of {len(raw)} bytes (overflow)")
                ok.update(view=(raw, off, step), size=size)
            elif "byteOffset" in a:
                raise GlbError(f"{what}.byteOffset without a bufferView")
            for key in ("min", "max"):
                if key in a:
                    ok[key] = _floats(a[key], n, f"{what}.{key}")
            if "min" in ok and "max" in ok and any(lo > hi for lo, hi in zip(ok["min"], ok["max"])):
                raise GlbError(f"{what}: min is larger than max")
            out.append(ok)
        return out

    @staticmethod
    def _values(acc: dict) -> np.ndarray:
        """(count, n) array of one accessor (zeros without a buffer view, as glTF says)."""
        dt = np.dtype(COMPONENTS[acc["ct"]])
        if acc["view"] is None:
            return np.zeros((acc["count"], acc["n"]), dt)
        raw, off, step = acc["view"]
        return np.ndarray((acc["count"], acc["n"]), dt, buffer=raw, offset=off, strides=(step, dt.itemsize)).copy()

    def _images(self, doc: dict, views) -> int:
        images = _list(doc, "images")
        for i, im in enumerate(images):
            what = f"images[{i}]"
            mime = im.get("mimeType")
            if "bufferView" in im:
                raw = views[self._index(im["bufferView"], len(views), f"{what}.bufferView")][0]
                if mime not in IMAGE_MAGIC:
                    raise GlbError(f"{what}.mimeType is {_short(mime)}")
            elif "uri" in im:
                if not isinstance(im["uri"], str):
                    raise GlbError(f"{what}.uri is not text")
                raw = _data_uri(im["uri"], what)
                mime = im["uri"][5:].split(";", 1)[0] if mime is None else mime
                if mime not in IMAGE_MAGIC:
                    raise GlbError(f"{what} is {_short(mime)}, not PNG or JPEG")
            else:
                raise GlbError(f"{what} has neither a buffer view nor data")
            if not bytes(raw[:8]).startswith(IMAGE_MAGIC[mime]):
                raise GlbError(f"{what}: the bytes are not a {mime} image")
        samplers = _list(doc, "samplers")
        textures = _list(doc, "textures")
        for i, t in enumerate(textures):
            if "source" in t:
                _ref(images, t["source"], f"textures[{i}].source")
            if "sampler" in t:
                _ref(samplers, t["sampler"], f"textures[{i}].sampler")
        for i, m in enumerate(_list(doc, "materials")):
            pbr = m.get("pbrMetallicRoughness") or {}
            if not isinstance(pbr, dict):
                raise GlbError(f"materials[{i}].pbrMetallicRoughness is not an object")
            infos = [pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"), m.get("normalTexture"),
                     m.get("occlusionTexture"), m.get("emissiveTexture")]
            for t in infos:
                if t is None:
                    continue
                if not isinstance(t, dict):
                    raise GlbError(f"materials[{i}] has a texture reference that is not an object")
                _ref(textures, t.get("index"), f"materials[{i}] texture")
        return len(images)

    # geometry ----------------------------------------------------------
    def _primitive(self, doc, accs, meshes_done: dict, mi: int):
        """(triangles, vertices, lo, hi) of one mesh's triangle primitives, checked once per mesh."""
        if mi in meshes_done:
            return meshes_done[mi]
        mesh = _ref(_list(doc, "meshes"), mi, "node.mesh")
        prims = mesh.get("primitives")
        if not isinstance(prims, list) or not prims or not all(isinstance(p, dict) for p in prims):
            raise GlbError(f"meshes[{mi}] has no primitives")
        materials = _list(doc, "materials")
        tri = verts = 0
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        area = False
        for pi, p in enumerate(prims):
            what = f"meshes[{mi}].primitives[{pi}]"
            mode = _int(p.get("mode", TRIANGLES), f"{what}.mode", 0, 6)
            attrs = p.get("attributes")
            if not isinstance(attrs, dict) or "POSITION" not in attrs:
                raise GlbError(f"{what} has no POSITION")
            if "material" in p:
                for uv in _texcoords(_ref(materials, p["material"], f"{what}.material")):
                    if f"TEXCOORD_{uv}" not in attrs:
                        raise GlbError(f"{what}: its material uses TEXCOORD_{uv}, which the primitive lacks")
            pos_acc = _ref(accs, attrs["POSITION"], f"{what}.POSITION")
            if pos_acc["ct"] != 5126 or pos_acc["n"] != 3:
                raise GlbError(f"{what}.POSITION must be float VEC3")
            if "min" not in pos_acc or "max" not in pos_acc:
                raise GlbError(f"{what}.POSITION has no min/max")
            for name, ai in attrs.items():
                acc = _ref(accs, ai, f"{what}.{name}")
                if acc["count"] != pos_acc["count"]:
                    raise GlbError(f"{what}.{name} has {acc['count']} entries, POSITION has {pos_acc['count']}")
                if acc["ct"] == 5126 and name != "POSITION" and not np.isfinite(self._values(acc)).all():
                    raise GlbError(f"{what}.{name} holds a value that is not finite")
            pos = self._values(pos_acc).astype(float)
            if not np.isfinite(pos).all():
                raise GlbError(f"{what}.POSITION holds a value that is not finite")
            dlo, dhi = pos.min(axis=0), pos.max(axis=0)
            scale = max(1.0, float(np.abs(np.concatenate([dlo, dhi])).max()))
            if (np.abs(dlo - pos_acc["min"]) > BOUND_TOL * scale).any() or \
                    (np.abs(dhi - pos_acc["max"]) > BOUND_TOL * scale).any():
                raise GlbError(f"{what}.POSITION min/max do not match its vertices")
            if mode != TRIANGLES:
                continue
            if "indices" in p:
                ia = _ref(accs, p["indices"], f"{what}.indices")
                if ia["ct"] not in INDEX_TYPES or ia["n"] != 1:
                    raise GlbError(f"{what}.indices must be unsigned integer scalars")
                if ia["count"] % 3:
                    raise GlbError(f"{what}: {ia['count']} indices are not whole triangles")
                idx = self._values(ia).reshape(-1).astype(np.int64)
                if idx.size and int(idx.max()) >= pos_acc["count"]:
                    raise GlbError(f"{what}: index {int(idx.max())} is past the {pos_acc['count']} vertices")
                faces = idx.reshape(-1, 3)
            else:
                if pos_acc["count"] % 3:
                    raise GlbError(f"{what}: {pos_acc['count']} vertices are not whole triangles")
                faces = np.arange(pos_acc["count"], dtype=np.int64).reshape(-1, 3)
            if len(faces):
                a, b, c = pos[faces[:, 0]], pos[faces[:, 1]], pos[faces[:, 2]]
                area = area or bool((np.linalg.norm(np.cross(b - a, c - a), axis=1) > 0).any())
                used = pos[np.unique(faces)]
                lo, hi = np.minimum(lo, used.min(axis=0)), np.maximum(hi, used.max(axis=0))
            tri += len(faces)
            verts += pos_acc["count"]
        if tri and not area:
            raise GlbError(f"meshes[{mi}]: every triangle has zero area")
        meshes_done[mi] = (tri, verts, lo, hi)
        return meshes_done[mi]

    def info(self) -> GlbInfo:
        doc, bin_chunk = self._chunks()
        asset = doc.get("asset")
        if not isinstance(asset, dict) or str(asset.get("version")) != "2.0":
            raise GlbError("not glTF 2.0")
        required = doc.get("extensionsRequired", [])
        if not isinstance(required, list) or required:
            # e.g. Draco or meshopt compression, KTX2 textures: this check cannot read them, so it does not guess
            raise GlbError(f"needs glTF extensions this check cannot read: {_short(required)}")
        views = self._views(doc, self._buffers(doc, bin_chunk))
        accs = self._accessors(doc, views)
        images = self._images(doc, views)
        nodes = _list(doc, "nodes")
        scenes = _list(doc, "scenes")
        scene = _ref(scenes, doc.get("scene", 0), "scene")
        roots = scene.get("nodes")
        if not isinstance(roots, list) or not roots:
            raise GlbError("the scene has no nodes")
        extras: dict = {}
        for r in roots:
            e = _ref(nodes, r, "scene node").get("extras") or {}
            if not isinstance(e, dict):
                raise GlbError("root node extras is not an object")
            extras.update(e)
        triangles = vertices = 0
        boxes, seen, done = [], set(), {}
        stack = [(r, np.eye(4)) for r in reversed(roots)]
        while stack:
            i, parent = stack.pop()
            if i in seen:
                raise GlbError("a node is used twice")
            seen.add(i)
            node = _ref(nodes, i, "node")
            world = parent @ _local(node)
            if not np.isfinite(world).all():
                raise GlbError(f"nodes[{i}]: the transform overflows")
            children = node.get("children", [])
            if not isinstance(children, list):
                raise GlbError(f"nodes[{i}].children is not a list")
            for c in children:
                _ref(nodes, c, f"nodes[{i}].children")
            stack.extend((c, world) for c in reversed(children))
            if "mesh" not in node:
                continue
            tri, verts, lo, hi = self._primitive(doc, accs, done, node["mesh"])
            triangles += tri
            vertices += verts
            if np.isfinite(lo).all():
                # Box in the mesh's own axes times the node scale, so a tilted node does not change the size
                half = float(((hi - lo) * 0.5 * np.linalg.norm(world[:3, :3], axis=0)).max())
                if not math.isfinite(half):
                    raise GlbError(f"nodes[{i}]: the size overflows")
                boxes.append((str(node.get("name", i)), half))
        if not triangles or not boxes:
            raise GlbError("no triangles")
        return GlbInfo(triangles, tuple(boxes), extras, str(asset.get("copyright", "")), vertices, images)
