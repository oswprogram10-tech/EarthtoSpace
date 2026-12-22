"""Draw-ready geometry from a registered body GLB (NumPy only, no GL, no file access).

Input: the bytes the body-asset registry handed out (size, SHA-256 and rights checked at that moment). They are
checked once more with ``game.body_assets.glb.read_info`` before anything is read, so every index and byte range
used below is known to be inside the file. Output: one ``BodyMesh`` per file, in MODEL UNITS and in the body-fixed
frame of the registration contract (+Y north pole, +Z longitude 0, +X longitude 90 E: the engine's own frame), with
node transforms baked in. Nothing here knows the unit or the display size: the renderer scales by
``metres_per_unit`` (P/M 1e6, S 1) and by the display factor of the space it draws in.

Parts: every triangle primitive becomes one ``Part`` with its material (base colour factor and texture, emission
factor and texture with ``KHR_materials_emissive_strength``, alpha mode, double-sidedness). Parts are also sorted by shape for the checks: ``ring`` (flat annulus in the equatorial plane,
away from the centre), ``shell`` (closed surface clearly larger than the body: an atmosphere or cloud layer) and
``body``.
"""

from __future__ import annotations

import base64
import io
import json
import math
import struct
from dataclasses import dataclass, field

import numpy as np

from game.body_assets.glb import COMPONENTS, WIDTH, read_info

OPAQUE, MASK, BLEND = 0, 1, 2
ALPHA_MODES = {"OPAQUE": OPAQUE, "MASK": MASK, "BLEND": BLEND}
REPEAT, CLAMP, MIRROR = 10497, 33071, 33648
RING_FLAT = 0.02  # ring: thickness / outer radius below this. TODO(balance): presentation check
RING_HOLE = 1.05  # ring: inner radius above this many body radii
SHELL_MIN = 1.002  # shell: smallest radius above this many body radii (atmosphere, clouds)


class MeshError(ValueError):
    pass


@dataclass
class Image:
    rgba: np.ndarray  # (H, W, 4) uint8, row 0 = first row of the file (glTF uv (0, 0) = top left)
    srgb: bool = True  # base colour textures are sRGB-encoded (glTF); the renderer samples them as linear


@dataclass
class Part:
    vertices: np.ndarray  # (N, 8) float32: position (model units, body-fixed), normal, uv
    indices: np.ndarray  # (M,) uint32, triangles
    base_color: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)  # linear
    image: int | None = None  # index into BodyMesh.images
    wrap: tuple[int, int] = (REPEAT, REPEAT)
    alpha_mode: int = OPAQUE
    alpha_cutoff: float = 0.5
    double_sided: bool = False
    kind: str = "body"  # "body" | "ring" | "shell"
    name: str = ""
    has_uv: bool = True
    emissive: tuple[float, float, float] = (0.0, 0.0, 0.0)  # linear: emissiveFactor x emissive_strength
    emissive_image: int | None = None  # index into BodyMesh.images (sRGB, like the base colour)
    emissive_wrap: tuple[int, int] = (REPEAT, REPEAT)

    @property
    def triangles(self) -> int:
        return len(self.indices) // 3

    @property
    def emits(self) -> bool:
        """glTF: emission = emissiveFactor x emissiveTexture; a factor of 0 (the default) emits nothing."""
        return max(self.emissive) > 0.0


@dataclass
class BodyMesh:
    parts: list[Part]
    images: list[Image]
    extras: dict = field(default_factory=dict)
    body_radius: float = 0.0  # model units: mean distance of the "body" parts' vertices from the centre
    ring: tuple[float, float] | None = None  # (inner, outer) model units, when a ring part exists

    @property
    def triangles(self) -> int:
        return sum(p.triangles for p in self.parts)

    @property
    def vertices(self) -> int:
        return sum(len(p.vertices) for p in self.parts)

    @property
    def emits(self) -> bool:
        return any(p.emits for p in self.parts)

    def extent(self, kind: str | None = None) -> np.ndarray:
        """(3,) largest |coordinate| per axis (model units) over the parts of ``kind`` (all when None)."""
        vs = [p.vertices[:, :3] for p in self.parts if kind is None or p.kind == kind]
        if not vs:
            return np.zeros(3)
        return np.abs(np.concatenate(vs)).max(axis=0).astype(np.float64)

    def bytes_gpu(self) -> int:
        return sum(p.vertices.nbytes + p.indices.nbytes for p in self.parts) + sum(i.rgba.nbytes for i in self.images)


# ---------------------------------------------------------------------------------------------- reading
def _chunks(data: bytes) -> tuple[dict, bytes | None]:
    pos, doc, bin_chunk = 12, None, None
    while pos < len(data):
        size, kind = struct.unpack_from("<I4s", data, pos)
        body = data[pos + 8:pos + 8 + size]
        if kind == b"JSON":
            doc = json.loads(body.decode("utf-8"))
        elif kind == b"BIN\0":
            bin_chunk = body
        pos += 8 + size
    return doc, bin_chunk


def _data(uri: str) -> bytes:
    return base64.b64decode(uri.partition(",")[2], validate=True)


class _Doc:
    def __init__(self, data: bytes):
        self.doc, bin_chunk = _chunks(data)
        self.buffers = [(_data(b["uri"]) if "uri" in b else bin_chunk)[:b["byteLength"]] for b in self.doc.get("buffers", [])]

    def view(self, i: int) -> tuple[bytes, int | None]:
        v = self.doc["bufferViews"][i]
        off = v.get("byteOffset", 0)
        return self.buffers[v["buffer"]][off:off + v["byteLength"]], v.get("byteStride")

    def accessor(self, i: int) -> np.ndarray:
        a = self.doc["accessors"][i]
        dt = np.dtype(COMPONENTS[a["componentType"]])
        n, count = WIDTH[a["type"]], a["count"]
        if "bufferView" not in a:
            out = np.zeros((count, n), dt)
        else:
            raw, stride = self.view(a["bufferView"])
            out = np.ndarray((count, n), dt, buffer=raw, offset=a.get("byteOffset", 0),
                             strides=(stride or dt.itemsize * n, dt.itemsize)).copy()
        if a.get("normalized") and dt.kind in "iu":
            out = np.maximum(out.astype(np.float64) / np.iinfo(dt).max, -1.0)
        return out.astype(np.float64)


def _local(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * np.array(node.get("scale", (1, 1, 1)), float)
    m[:3, 3] = node.get("translation", (0, 0, 0))
    return m


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _decode_image(raw: bytes) -> np.ndarray:
    from PIL import Image as PILImage

    with PILImage.open(io.BytesIO(raw)) as im:
        return np.asarray(im.convert("RGBA"), dtype=np.uint8).copy()


def _texture(tex_info, textures, samplers, image_index) -> tuple[int | None, tuple[int, int]]:
    image, wrap = None, (REPEAT, REPEAT)
    if tex_info is not None:
        t = textures[tex_info["index"]]
        if "source" in t:
            image = image_index[t["source"]]
        if "sampler" in t:
            s = samplers[t["sampler"]]
            wrap = (int(s.get("wrapS", REPEAT)), int(s.get("wrapT", REPEAT)))
    return image, wrap


def _smooth_normals(pos: np.ndarray, faces: np.ndarray) -> np.ndarray:
    a, b, c = pos[faces[:, 0]], pos[faces[:, 1]], pos[faces[:, 2]]
    fn = np.cross(b - a, c - a)  # area weighted
    n = np.zeros_like(pos)
    for k in range(3):
        np.add.at(n, faces[:, k], fn)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    fallback = pos / np.maximum(np.linalg.norm(pos, axis=1, keepdims=True), 1e-300)  # lone vertices: radial
    return np.where(ln > 0, n / np.maximum(ln, 1e-300), fallback)


def load_mesh(data: bytes) -> BodyMesh:
    """Raises MeshError for anything that is not a valid, drawable GLB (it is checked again here)."""
    try:
        info = read_info(data)
    except ValueError as exc:
        raise MeshError(str(exc)) from exc
    try:
        with np.errstate(all="ignore"):
            return _build(_Doc(bytes(data)), info.extras)
    except MeshError:
        raise
    except Exception as exc:  # noqa: BLE001 - one broken file is one fallback, never a crash
        raise MeshError(f"{type(exc).__name__}: {exc}") from exc


def _build(d: _Doc, extras: dict) -> BodyMesh:
    doc = d.doc
    images = []
    image_index = {}
    for i, im in enumerate(doc.get("images", [])):
        raw = d.view(im["bufferView"])[0] if "bufferView" in im else _data(im["uri"])
        image_index[i] = len(images)
        images.append(Image(_decode_image(bytes(raw))))
    textures, samplers, materials = doc.get("textures", []), doc.get("samplers", []), doc.get("materials", [])
    parts: list[Part] = []
    scene = doc["scenes"][doc.get("scene", 0)]
    stack = [(r, np.eye(4)) for r in reversed(scene["nodes"])]
    while stack:
        ni, parent = stack.pop()
        node = doc["nodes"][ni]
        world = parent @ _local(node)
        stack.extend((c, world) for c in reversed(node.get("children", [])))
        if "mesh" not in node:
            continue
        m3 = world[:3, :3]
        nrm_m = np.linalg.inv(m3).T
        flip = np.linalg.det(m3) < 0
        for pi, prim in enumerate(doc["meshes"][node["mesh"]]["primitives"]):
            if prim.get("mode", 4) != 4:
                continue  # points and lines are not drawn
            attrs = prim["attributes"]
            pos = d.accessor(attrs["POSITION"])
            if "indices" in prim:
                faces = d.accessor(prim["indices"]).reshape(-1).astype(np.int64).reshape(-1, 3)
            else:
                faces = np.arange(len(pos), dtype=np.int64).reshape(-1, 3)
            if not len(faces):
                continue
            p_world = pos @ m3.T + world[:3, 3]
            if "NORMAL" in attrs:
                n = d.accessor(attrs["NORMAL"]) @ nrm_m.T
                n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)
            else:
                n = _smooth_normals(p_world, faces[:, ::-1] if flip else faces)
            mat = materials[prim["material"]] if "material" in prim else {}
            pbr = mat.get("pbrMetallicRoughness") or {}
            tex_info = pbr.get("baseColorTexture")
            emis_info = mat.get("emissiveTexture")
            sets = {int(t.get("texCoord", 0)) for t in (tex_info, emis_info) if t is not None}
            if len(sets) > 1:  # one UV per vertex here: refuse rather than map one of them wrongly
                raise MeshError(f"node {node.get('name', ni)}: base colour and emission use different UV sets")
            uv_key = f"TEXCOORD_{sets.pop() if sets else 0}"
            uv = d.accessor(attrs[uv_key])[:, :2] if uv_key in attrs else np.zeros((len(pos), 2))
            image, wrap = _texture(tex_info, textures, samplers, image_index)
            e_image, e_wrap = _texture(emis_info, textures, samplers, image_index)
            strength = float(((mat.get("extensions") or {}).get("KHR_materials_emissive_strength") or {})
                             .get("emissiveStrength", 1.0))
            emissive = tuple(float(x) * strength for x in mat.get("emissiveFactor", (0.0, 0.0, 0.0)))
            if len(emissive) != 3 or not all(math.isfinite(x) and x >= 0.0 for x in emissive):
                raise MeshError(f"node {node.get('name', ni)}: emissiveFactor is not 3 finite values >= 0")
            bc = tuple(float(x) for x in pbr.get("baseColorFactor", (1.0, 1.0, 1.0, 1.0)))
            verts = np.concatenate([p_world, n, uv], 1).astype(np.float32)
            if not np.isfinite(verts).all():
                raise MeshError(f"node {node.get('name', ni)}: a transformed value is not finite")
            idx = (faces[:, ::-1] if flip else faces).reshape(-1).astype(np.uint32)
            parts.append(Part(verts, idx, bc, image, wrap, ALPHA_MODES.get(mat.get("alphaMode", "OPAQUE"), OPAQUE),
                              float(mat.get("alphaCutoff", 0.5)), bool(mat.get("doubleSided", False)),
                              name=str(node.get("name", f"node{ni}")) + (f"#{pi}" if pi else ""), has_uv=uv_key in attrs,
                              emissive=emissive, emissive_image=e_image, emissive_wrap=e_wrap))
    if not parts:
        raise MeshError("no triangles to draw")
    mesh = BodyMesh(parts, images, dict(extras))
    _classify(mesh)
    return mesh


def _classify(mesh: BodyMesh) -> None:
    """Ring / shell / body by shape (names are not trusted)."""
    stats = []
    for p in mesh.parts:
        v = p.vertices[:, :3].astype(np.float64)
        r = np.linalg.norm(v, axis=1)
        rxz = np.hypot(v[:, 0], v[:, 2])
        stats.append((r, rxz, float(np.abs(v[:, 1]).max())))
    # the body: the part(s) whose mean radius is the smallest of the closed shapes
    flat = [rxz.max() > 0 and thick / rxz.max() < RING_FLAT for _, rxz, thick in stats]
    solid = [i for i, f in enumerate(flat) if not f] or list(range(len(mesh.parts)))
    core = min(float(stats[i][0].mean()) for i in solid)
    mesh.body_radius = float(np.mean(np.concatenate([stats[i][0] for i in solid
                                                      if float(stats[i][0].mean()) <= core * SHELL_MIN])))
    ring_lo, ring_hi = [], []
    for p, f, (r, rxz, _) in zip(mesh.parts, flat, stats):
        if f and rxz.min() > mesh.body_radius * RING_HOLE:
            p.kind = "ring"
            ring_lo.append(float(rxz.min()))
            ring_hi.append(float(rxz.max()))
        elif not f and float(r.min()) > mesh.body_radius * SHELL_MIN:
            p.kind = "shell"
    if ring_lo:
        mesh.ring = (min(ring_lo), max(ring_hi))


def fit_image(rgba: np.ndarray, max_size: int) -> np.ndarray:
    """The image itself, or a smaller copy whose sides fit ``max_size`` (the GPU's limit). Presentation only."""
    h, w = rgba.shape[:2]
    if max(h, w) <= max_size:
        return rgba
    from PIL import Image as PILImage

    k = max_size / max(h, w)
    small = PILImage.fromarray(rgba).resize((max(1, int(w * k)), max(1, int(h * k))), PILImage.LANCZOS)
    return np.asarray(small, dtype=np.uint8).copy()


def linear_color(c) -> tuple[float, float, float, float]:
    """glTF baseColorFactor is linear already; kept for clarity and for tests."""
    return tuple(float(x) for x in c)


# ---------------------------------------------------------------------------------------------- CPU sampling
def sample_surface(mesh: BodyMesh, lat_deg: np.ndarray, lon_deg: np.ndarray, kind: str = "body",
                   channel: str = "base") -> np.ndarray:
    """(N, 4) linear RGBA of the outermost ``kind`` surface along body-fixed directions (lat, lon), by casting a ray
    from outside toward the centre and reading the material colour (texture x factor) at the hit. NaN where no
    surface is hit. For the orientation checks (prime meridian, poles, handedness); CPU, use a coarse level.
    ``channel="emissive"``: the emission instead (emissiveFactor x emissiveTexture; alpha 1)."""
    la, lo = np.radians(np.asarray(lat_deg, np.float64)), np.radians(np.asarray(lon_deg, np.float64))
    dirs = np.stack([np.cos(la) * np.sin(lo), np.sin(la), np.cos(la) * np.cos(lo)], -1).reshape(-1, 3)
    out = np.full((len(dirs), 4), np.nan)
    best = np.full(len(dirs), -np.inf)
    for p in mesh.parts:
        if p.kind != kind:
            continue
        v = p.vertices.astype(np.float64)
        f = p.indices.astype(np.int64).reshape(-1, 3)
        a, b, c = v[f[:, 0], :3], v[f[:, 1], :3], v[f[:, 2], :3]
        far = float(np.abs(v[:, :3]).max()) * 4.0 + 1.0
        for i0 in range(0, len(dirs), 256):
            d = dirs[i0:i0 + 256]
            o = d * far  # outside, looking in: the hit closest to o is the outermost surface
            t, u, w = _ray_tris(o, -d, a, b, c)
            hit = np.isfinite(t)
            if not hit.any():
                continue
            t = np.where(hit, t, np.inf)
            j = np.argmin(t, axis=1)
            tj = t[np.arange(len(d)), j]
            ok = np.isfinite(tj)
            rr = far - tj  # distance of the hit from the centre along the ray
            better = ok & (rr > best[i0:i0 + 256])
            if not better.any():
                continue
            uu, ww = u[np.arange(len(d)), j], w[np.arange(len(d)), j]
            fj = f[j]
            uv = (v[fj[:, 0], 6:8] * (1 - uu - ww)[:, None] + v[fj[:, 1], 6:8] * uu[:, None]
                  + v[fj[:, 2], 6:8] * ww[:, None])
            if channel == "emissive":
                col = np.tile(np.asarray((*p.emissive, 1.0), np.float64), (len(d), 1))
                if p.emissive_image is not None and p.has_uv:
                    col[:, :3] *= _sample(mesh.images[p.emissive_image], uv, p.emissive_wrap)[:, :3]
            else:
                col = np.tile(np.asarray(p.base_color, np.float64), (len(d), 1))
                if p.image is not None and p.has_uv:
                    col = col * _sample(mesh.images[p.image], uv, p.wrap)
            idx = np.arange(i0, i0 + len(d))[better]
            out[idx] = col[better]
            best[idx] = rr[better]
    return out


def _ray_tris(o, d, a, b, c):
    """Moller-Trumbore for R rays x T triangles -> (t, u, v), t = inf where missed."""
    e1, e2 = b - a, c - a
    pv = np.cross(d[:, None, :], e2[None, :, :])
    det = np.einsum("tk,rtk->rt", e1, pv)
    good = np.abs(det) > 1e-30
    inv = np.where(good, 1.0 / np.where(good, det, 1.0), 0.0)
    tv = o[:, None, :] - a[None, :, :]
    u = np.einsum("rtk,rtk->rt", tv, pv) * inv
    qv = np.cross(tv, e1[None, :, :])
    v = np.einsum("rk,rtk->rt", d, qv) * inv
    t = np.einsum("tk,rtk->rt", e2, qv) * inv
    ok = good & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > 0)
    return np.where(ok, t, np.inf), u, v


def _sample(img: Image, uv: np.ndarray, wrap) -> np.ndarray:
    h, w = img.rgba.shape[:2]

    def coord(x, n, mode):
        if mode == CLAMP:
            x = np.clip(x, 0.0, 1.0)
        elif mode == MIRROR:
            x = 1.0 - np.abs((x % 2.0) - 1.0)
        else:
            x = x % 1.0
        return np.clip((x * n).astype(np.int64), 0, n - 1)

    px = img.rgba[coord(uv[:, 1], h, wrap[1]), coord(uv[:, 0], w, wrap[0])].astype(np.float64) / 255.0
    if img.srgb:
        px[:, :3] = np.where(px[:, :3] <= 0.04045, px[:, :3] / 12.92, ((px[:, :3] + 0.055) / 1.055) ** 2.4)
    return px


def degrees_between(a, b) -> float:
    a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))))))
