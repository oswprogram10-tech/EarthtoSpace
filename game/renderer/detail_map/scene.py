"""M5-D detail map: load one placed scene (scene JSON + terrain grid) and the approved model kit.

CPU only (NumPy + Pillow). Nothing here is reached from the globe: the module is imported the first time the
player presses "상세 지도(시험)" and the counters below let tests prove that zooming the globe never loads or
draws a detail object.

Coordinates (as written by tools/m5d_detail_map.py): x east and y south in metres from the window's NW corner,
z = elevation in metres. The GPU world is X = x, Y = z (up), Z = y (a right-handed frame). A model's local
frame is Y up with the door / front on +Z; yaw_deg turns +Z to (sin yaw, cos yaw) in (x, y).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SCENE_SCHEMA = "ets.m5d.detail_scene/1"
# Same value as near_radius_m in tools/m5d_detail/states_1836.json (a test keeps them equal).
NEAR_RADIUS_M = 160.0
GROUND_TEX = 2048  # 1200 m window -> about 0.59 m per texel for fields, roads and water

# Load/draw counters. Tests read them to prove the globe never creates, loads or draws detail objects.
COUNTERS = {"scene_loads": 0, "model_files_loaded": 0, "renderers_created": 0, "renderers_released": 0,
            "frames_drawn": 0, "draw_calls": 0, "instances_drawn": 0}


def reset_counters() -> None:
    for k in COUNTERS:
        COUNTERS[k] = 0


class SceneUnavailable(Exception):
    """The scene or a model it needs is missing or does not match its lock. Shown to the player as-is:
    the view never draws a stand-in for a missing model."""


@dataclass
class ModelMesh:
    id: str
    kind: str
    near: dict[str, np.ndarray]
    far: dict[str, np.ndarray]
    radius_m: float
    height_m: float


@dataclass
class InstanceSet:
    model: str
    # (n, 5) float32: x, z(up), y, scale, yaw_rad
    data: np.ndarray


@dataclass
class DetailScene:
    id: str
    name: str
    state: str
    region_uid: int
    window_m: float
    step_m: float
    heights: np.ndarray  # (n, n) float32, rows = y (south), cols = x (east)
    water: np.ndarray
    stream: np.ndarray
    ground_rgba: np.ndarray  # (GROUND_TEX, GROUND_TEX, 4) uint8 overlay: fields, roads, water
    models: dict[str, ModelMesh]
    instances: list[InstanceSet]
    anchor: tuple[float, float]
    raw: dict = field(repr=False, default_factory=dict)

    def height_at(self, x: float, y: float) -> float:
        """Height of the drawn terrain surface (the triangulated grid), not of the source DEM."""
        return float(mesh_height(self.heights, self.step_m, np.array([x]), np.array([y]))[0])

    def counts(self) -> dict:
        houses = sum(int(s.data.shape[0]) for s in self.instances if self.models[s.model].kind == "house")
        total = sum(int(s.data.shape[0]) for s in self.instances)
        return {"houses": houses, "nature": total - houses, "fields": len(self.raw.get("fields", [])),
                "roads": len(self.raw.get("roads", [])), "facilities": len(self.raw.get("facilities", []))}


def _sha256_arrays(z, prefix_order=("near", "far")) -> str:
    h = hashlib.sha256()
    for p in prefix_order:
        for k in ("pos", "nrm", "col", "idx"):
            h.update(np.ascontiguousarray(z[f"{p}_{k}"]).tobytes())
    return h.hexdigest()


def load_kit_models(kit: Path, ids: list[str]) -> dict[str, ModelMesh]:
    man_p = kit / "kit_manifest.json"
    if not man_p.is_file():
        raise SceneUnavailable(f"모델 키트가 없습니다: {man_p} (tools/m5d_detail_kit.py로 승인 원본 ZIP에서 만듭니다)")
    man = json.loads(man_p.read_text(encoding="utf-8"))
    out: dict[str, ModelMesh] = {}
    problems: list[str] = []
    for mid in sorted(set(ids)):
        info = man.get("models", {}).get(mid)
        f = kit / "models" / f"{mid}.npz"
        if info is None or not f.is_file():
            problems.append(f"{mid}: 키트에 없음")
            continue
        with np.load(f) as z:
            if _sha256_arrays(z) != info["arrays_sha256"]:
                problems.append(f"{mid}: 배열 SHA-256이 키트 목록과 다름")
                continue
            near = {k: np.ascontiguousarray(z[f"near_{k}"]) for k in ("pos", "nrm", "col", "idx")}
            far = {k: np.ascontiguousarray(z[f"far_{k}"]) for k in ("pos", "nrm", "col", "idx")}
        COUNTERS["model_files_loaded"] += 1
        out[mid] = ModelMesh(mid, str(info["kind"]), near, far, float(info["footprint_r_m"]), float(info["height_m"]))
    if problems:
        raise SceneUnavailable("모델을 쓸 수 없습니다 — " + "; ".join(problems))
    return out


# ----------------------------------------------------------------------------- drawn surface
# The builder (tools/m5d_detail_map.py) imports these so that placement and validation use exactly what the
# detail view draws: the triangulated height grid and the bilinear stream/sea masks of the ground overlay.
STREAM_VISIBLE = 0.1  # mask value above which the stream tint is drawn (>= ~9 % of the stream colour)


def mesh_height(heights: np.ndarray, step: float, x, y) -> np.ndarray:
    """Height of the drawn terrain at (x, y): the grid is drawn as triangles (a, c, b) and (b, c, d) per cell,
    a = (row i, col j), b = (i, j+1), c = (i+1, j), d = (i+1, j+1), x east = col, y south = row."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    n = heights.shape[0]
    gx = np.clip(x / step, 0.0, n - 1.0)
    gy = np.clip(y / step, 0.0, n - 1.0)
    j = np.minimum(gx.astype(int), n - 2)
    i = np.minimum(gy.astype(int), n - 2)
    fx, fy = gx - j, gy - i
    h = heights.astype(np.float64)
    a, b, c, d = h[i, j], h[i, j + 1], h[i + 1, j], h[i + 1, j + 1]
    lower = fx + fy <= 1.0
    return np.where(lower, a + (b - a) * fx + (c - a) * fy, d + (c - d) * (1.0 - fx) + (b - d) * (1.0 - fy))


def mask_value(mask: np.ndarray, step: float, x, y) -> np.ndarray:
    """Bilinear value (0..1) of a grid mask at (x, y), grid point (i, j) at x = j*step, y = i*step: the same
    mapping the ground overlay uses for its texels."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    n = mask.shape[0]
    gx = np.clip(x / step, 0.0, n - 1.0)
    gy = np.clip(y / step, 0.0, n - 1.0)
    j = np.minimum(gx.astype(int), n - 2)
    i = np.minimum(gy.astype(int), n - 2)
    fx, fy = gx - j, gy - i
    m = mask.astype(np.float64)
    return (m[i, j] * (1 - fx) + m[i, j + 1] * fx) * (1 - fy) + (m[i + 1, j] * (1 - fx) + m[i + 1, j + 1] * fx) * fy


def mask_texture(mask: np.ndarray, step: float, window_m: float, size: int) -> np.ndarray:
    """mask_value at every texel centre ((k + 0.5) * window / size): float32 (size, size)."""
    t = (np.arange(size, dtype=np.float64) + 0.5) * window_m / size
    n = mask.shape[0]
    g = np.clip(t / step, 0.0, n - 1.0)
    j = np.minimum(g.astype(int), n - 2)
    f = g - j
    m = mask.astype(np.float32)
    rows = m[j] * (1 - f)[:, None].astype(np.float32) + m[j + 1] * f[:, None].astype(np.float32)  # along y
    return (rows[:, j] * (1 - f)[None, :].astype(np.float32) + rows[:, j + 1] * f[None, :].astype(np.float32))


# ----------------------------------------------------------------------------- ground overlay
PADDY = (92, 128, 74, 235)
PADDY_BUND = (150, 140, 96, 255)
DRY = (146, 118, 78, 230)
DRY_EDGE = (112, 90, 60, 255)
ROAD = {"main": (176, 152, 112, 255), "lane": (168, 146, 108, 250), "farm": (150, 132, 98, 235),
        "landing": (172, 150, 112, 255), "door": (160, 140, 104, 240)}
SQUARE = (184, 164, 126, 255)
SEA = (54, 86, 104, 255)
STREAM = (70, 104, 112, 220)


def clip_segment_to_convex(q0, q1, poly) -> tuple | None:
    """The part of segment q0-q1 inside the convex polygon poly (Cyrus-Beck), or None."""
    q0, q1, poly = np.asarray(q0, float), np.asarray(q1, float), np.asarray(poly, float)
    n = len(poly)
    c = poly.mean(axis=0)
    dq = q1 - q0
    t0, t1 = 0.0, 1.0
    for i in range(n):
        e = poly[(i + 1) % n] - poly[i]
        nrm = np.array([e[1], -e[0]])
        if np.dot(nrm, c - poly[i]) > 0:
            nrm = -nrm  # outward normal
        num = -np.dot(nrm, q0 - poly[i])  # >= 0 inside the edge's half plane at t = 0
        den = np.dot(nrm, dq)
        if abs(den) < 1e-12:
            if num < 0:
                return None
            continue
        t = num / den
        if den > 0:
            t1 = min(t1, t)
        else:
            t0 = max(t0, t)
        if t0 > t1:
            return None
    return tuple(q0 + dq * t0), tuple(q0 + dq * t1)


def ground_overlay(raw: dict, water: np.ndarray, stream: np.ndarray, window_m: float, size: int = GROUND_TEX) -> np.ndarray:
    from PIL import Image, ImageDraw

    k = size / window_m
    step = window_m / (water.shape[0] - 1)
    sea = mask_texture(water & ~stream, step, window_m, size)
    stm = mask_texture(stream, step, window_m, size)
    # a world scene may name its bare-ground colour (e.g. semi-arid); without one the terrain colour shows as before
    base = tuple(int(c) for c in raw.get("ground_base") or (0, 0, 0, 0))
    img = Image.new("RGBA", (size, size), base)
    d = ImageDraw.Draw(img)
    for f in raw.get("fields", []):
        poly = [(float(a) * k, float(b) * k) for a, b in f["polygon"]]
        if f["type"] == "paddy":
            d.polygon(poly, fill=PADDY, outline=PADDY_BUND, width=max(1, int(round(1.0 * k))))
        else:
            d.polygon(poly, fill=DRY, outline=DRY_EDGE, width=max(1, int(round(0.6 * k))))
            # furrows along the long side (thin darker lines every 1.2 m), clipped to the field (P1: they used to
            # start from the wrong corner when the second edge was the long one and ran outside the plot)
            p = np.array(f["polygon"], dtype=np.float64)
            e0, e1 = p[1] - p[0], p[2] - p[1]
            a, b = (e0, e1) if np.hypot(*e0) >= np.hypot(*e1) else (e1, e0)
            nb = np.hypot(*b)
            # a parallelogram (every builder plot) holds p0 + s*a + t*b exactly: no clipping needed
            para = len(p) == 4 and float(np.abs(p[0] + p[2] - p[1] - p[3]).max()) < 5e-3  # (mm rounding)
            for t in np.arange(0.6, nb, 1.2):
                q0 = p[0] + b / nb * t
                seg = (tuple(q0), tuple(q0 + a)) if para else clip_segment_to_convex(q0, q0 + a, p)
                if seg is not None:
                    (x0, y0), (x1, y1) = seg
                    d.line([(x0 * k, y0 * k), (x1 * k, y1 * k)], fill=DRY_EDGE, width=1)
    for fac in raw.get("facilities", []):
        if "polygon" in fac:
            d.polygon([(float(a) * k, float(b) * k) for a, b in fac["polygon"]], fill=SQUARE)
    order = {"door": -1, "farm": 0, "lane": 2, "landing": 3, "main": 4}  # P1: door paths first (their road covers the joint)
    for r in sorted(raw.get("roads", []), key=lambda r: (order.get(r["class"], 0), r["id"])):
        pts = [(float(p[0]) * k, float(p[1]) * k) for p in r["points"]]
        w = max(1, int(round(float(r["width_m"]) * k)))
        if len(pts) >= 2:
            d.line(pts, fill=ROAD.get(r["class"], ROAD["lane"]), width=w, joint="curve")
            rad = w / 2.0
            for x, y in (pts[0], pts[-1]):
                d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=ROAD.get(r["class"], ROAD["lane"]))
    out = np.array(img)
    for m, col in ((stm, STREAM), (sea, SEA)):
        a = np.clip(m, 0.0, 1.0)[..., None]
        out[..., :3] = (out[..., :3] * (1 - a) + np.array(col[:3], np.float32) * a).astype(np.uint8)
        out[..., 3] = np.maximum(out[..., 3], (a[..., 0] * col[3]).astype(np.uint8))
    return out


# ----------------------------------------------------------------------------- loading
def load_scene(scenes: Path, kit: Path, scene_id: str) -> DetailScene:
    p = scenes / f"{scene_id}.json"
    if not p.is_file():
        raise SceneUnavailable(f"배치 장면이 없습니다: {p} (tools/m5d_detail_map.py build로 만듭니다)")
    return _load(scenes, kit, json.loads(p.read_text(encoding="utf-8")))


def _load(scenes: Path, kit: Path, raw: dict) -> DetailScene:
    if raw.get("schema") != SCENE_SCHEMA:
        raise SceneUnavailable(f"장면 형식이 다릅니다: {raw.get('schema')!r}")
    bad = {k: v for k, v in raw.get("validation", {}).items() if v}
    if bad:
        raise SceneUnavailable(f"배치 검사에 실패한 장면입니다: {bad}")
    tp = scenes / raw["terrain"]["file"]
    if not tp.is_file():
        raise SceneUnavailable(f"지형 격자가 없습니다: {tp}")
    with np.load(tp) as t:
        heights = np.ascontiguousarray(t["heights"], dtype=np.float32)
        water = np.ascontiguousarray(t["water"], dtype=bool)
        stream = np.ascontiguousarray(t["stream"], dtype=bool)
        step = float(t["step_m"])
    ids = sorted({h["model"] for h in raw["houses"]} | {raw["nature_models"][n["e"]] for n in raw["nature"]})
    models = load_kit_models(kit, ids)
    rows: dict[str, list] = {}
    for h in raw["houses"]:
        rows.setdefault(h["model"], []).append((h["x"], h["z"], h["y"], h["scale"], np.radians(h["yaw_deg"])))
    for n in raw["nature"]:
        rows.setdefault(raw["nature_models"][n["e"]], []).append((n["x"], n["z"], n["y"], n["s"], np.radians(n["yaw"])))
    inst = [InstanceSet(m, np.array(rows[m], dtype=np.float32)) for m in sorted(rows)]
    ground = ground_overlay(raw, water, stream, float(raw["window_m"]))
    COUNTERS["scene_loads"] += 1
    a = raw.get("anchor") or [raw["window_m"] / 2, raw["window_m"] / 2]
    return DetailScene(raw["id"], raw.get("name", raw["id"]), raw["state"], int(raw["region_uid"]), float(raw["window_m"]),
                       step, heights, water, stream, ground, models, inst, (float(a[0]), float(a[1])), raw)


def load_scene_for(scenes: Path, kit: Path, scene_id: str, year: int, state: str) -> DetailScene:
    """load_scene, after checking the scene against the asset registry for this scenario year and state. The
    returned scene (and its raw record) carries that year's state and region uid, not the first year's."""
    from .selection import YEAR_FIELDS, RegistryError, scene_problems, state_uid

    p = scenes / f"{scene_id}.json"
    if not p.is_file():
        return load_scene(scenes, kit, scene_id)  # says that the scene is missing
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        bad = scene_problems(raw, year, state)
        if not bad and raw["id"] != scene_id:
            bad = [f"장면 이름이 파일과 다릅니다: {raw['id']}"]
    except RegistryError as exc:
        raise SceneUnavailable(str(exc)) from exc
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise SceneUnavailable(f"장면 내용을 확인할 수 없습니다 ({type(exc).__name__})") from exc
    if bad:
        raise SceneUnavailable("; ".join(bad))
    # only now are terrain and models read, for the very record that was checked (the file is not read again)
    if not any(k in raw for k in YEAR_FIELDS):
        return _load(scenes, kit, raw)  # a reviewed pilot: its own state and uid, just checked
    return _load(scenes, kit, {**raw, "state": state, "region_uid": state_uid(year, state)})
