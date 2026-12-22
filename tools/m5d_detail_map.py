"""M5-D 1836 detail map: place real approved 3D models in representative states (external builder).

    .venv/Scripts/python -m tools.m5d_detail_map fetch --cache DIR [--lock]
    .venv/Scripts/python -m tools.m5d_detail_map build --cache DIR [--kit local_data/m5d_detail_kit]
                                                     [--out local_data/m5d_detail_scenes] [--only ID ...]
(run from the repository root; `python tools/m5d_detail_map.py ...` works too)

Never loaded by the simulation, the saves or the globe. For every state in tools/m5d_detail/states_1836.json
it reads the real terrain (AWS terrarium tiles, SHA-256 locked, local cache only) of a window_m square and
lays out, in this order and from that state's own rules:

1. a settlement anchor: the most buildable flat ground near the state's hint (sea-distance band for ports);
2. roads: the main road as a least-cost path over the terrain (slope penalised, sea impassable), lanes from
   it into the settlement, farm tracks into the fields; a landing road to the shore for a port; a market
   square beside the main road for a market town;
3. houses: lots stepped along the roads with the door (+Z of the approved model) facing the road and a door
   path to the road edge; every lot is checked (state boundary of the 1836 world layer, sea and derived
   drainage, footprint relief, slope, wall gap to every house, clearance to every road, door path length /
   slope / obstruction) before it is kept; the count follows the state's density over its buildable land;
4. fields: paddies on flat low ground and dry fields on gentle slopes, separated by bunds, never on houses,
   roads or water, and each within reach of a road or track;
5. nature: tools.m5d_nature_preview.place (same exclusion order, PCG64 streams and spacing rules) with the
   approved nature models, then every placement that would stand on a house, road or field is removed.

Each state gets local_data/m5d_detail_scenes/<id>.json (layout, validation) and <id>_terrain.npz (heights).
Same config + catalog + kit footprints + tiles give byte-identical output (layout_sha256).

Placement identity: every random stream derives from the state's fixed placement_seed (and, for nature, from the
group and entry id), never from the raw bytes of the config or catalog. Reformatting a file or editing a field
that placement does not read (e.g. lod.far, notes) moves nothing; changing a rule moves only what that rule
governs (and what is placed after it in the same priority chain). The raw file hashes are kept as provenance,
the semantic hashes (placement-relevant fields, canonical JSON) as the identity of the rules used.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import sys
import urllib.request
from pathlib import Path

import numpy as np

if __package__ in (None, ""):  # run as a script (python tools/m5d_detail_map.py): make the repo importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from game.renderer.detail_map.scene import STREAM_VISIBLE, mask_value, mesh_height  # noqa: E402
from tools import m5d_nature_preview as nat  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DETAIL = ROOT / "tools" / "m5d_detail"
STATES_FILE = DETAIL / "states_1836.json"
CATALOG_FILE = DETAIL / "nature_detail_catalog.json"
DEFAULT_KIT = ROOT / "local_data" / "m5d_detail_kit"
DEFAULT_OUT = ROOT / "local_data" / "m5d_detail_scenes"
SCENE_SCHEMA = "ets.m5d.detail_scene/1"
TERRAIN_STEP_M = 4.0
STREAM_GRID_M = 3.0  # a drawn-grid point is stream when it lies within 3 m of a derived stream cell
# R3: the drawn sea / still water is the bilinear mask of (water & ~stream) on the same 4 m grid (scene.ground_overlay).
SEA_VISIBLE = STREAM_VISIBLE  # the water tint (and its shore wash band) shows above this value
SEA_HALF = 0.5  # the drawn shoreline: half water colour, half ground
LANDING_END_SEA = 0.75  # the landing road ends a little into the drawn water, so it visibly meets it
LANDING_MAX_EXTENSION_M = 20.0  # TODO(balance): longest straight run added past the routed shore cell
# P1: honest names for ground-only features (no pier, stall or crop model in the approved kit)
LANDING_LABEL = "나루 길 끝 (지면 표현만 — 선창·접안 시설·배 모델 없음)"
MARKET_LABEL = "장터 마당 (빈 마당 지면 표현만 — 장옥·좌판 모델 없음)"
SHORE_SHIFT_MAX_M = 8.0  # TODO(balance): how far a shore plant may move inland off the drawn water before it is dropped


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_states(path: Path | None = None) -> dict:
    return json.loads((path or STATES_FILE).read_text(encoding="utf-8"))


NOTE_KEYS = ("status", "note", "notes", "label", "source", "architecture_note")
CATALOG_PROVENANCE_KEYS = ("status", "note", "notes", "label", "source", "lod")


def _strip(o, drop):
    if isinstance(o, dict):
        return {k: _strip(v, drop) for k, v in sorted(o.items()) if k not in drop and not k.endswith("_note")}
    if isinstance(o, list):
        return [_strip(v, drop) for v in o]
    return o


def semantic_sha(obj, drop=NOTE_KEYS) -> str:
    """Hash of what placement reads: canonical JSON without notes/labels (formatting never matters)."""
    return hashlib.sha256(json.dumps(_strip(obj, drop), sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def catalog_semantic_sha(cat: dict) -> str:
    """Placement-relevant catalog content: every entry rule plus the near model it is placed with (lod0, whose
    footprint is the keep-out radius); lod.far and notes are drawing/provenance only."""
    ents = [dict(_strip(e, CATALOG_PROVENANCE_KEYS), lod0=e.get("lod", {}).get("lod0")) for e in cat.get("entries", [])]
    return semantic_sha({"schema": cat.get("schema"), "entries": sorted(ents, key=lambda e: e["id"])}, ())


def plan_sha(scene: dict) -> str:
    """Identity of the plan without heights: where every house, road, field, facility and nature object is
    (x, y, yaw, scale, model). R2 re-seated heights on the drawn surface; this shows the plan itself kept."""
    def xy(pts):
        return [[p[0], p[1]] for p in pts]
    body = {"houses": [[h["id"], h["model"], h["role"], h["x"], h["y"], h["yaw_deg"], h["scale"], h["footprint"]]
                       for h in scene["houses"]],
            "roads": [[r["id"], r["class"], r["width_m"], xy(r["points"])] for r in scene["roads"]],
            "fields": [[f["id"], f["type"], f["polygon"]] for f in scene["fields"]],
            "facilities": [{k: v for k, v in f.items() if k != "z"} for f in scene["facilities"]],
            "nature": [[n["e"], n["x"], n["y"], n["s"], n["yaw"]] for n in scene["nature"]]}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def placement_seed(st: dict) -> int:
    """The state's fixed placement identity (config placement_seed); without one, from the state id and its
    locked terrain tiles only."""
    if "placement_seed" in st:
        return int(st["placement_seed"])
    return nat.seed_of("ets.m5d.detail_placement/1", st["id"], *sorted(st.get("tiles_sha256", {}).values()))


# ----------------------------------------------------------------------------- terrain
def fetch(cache: Path, lock: bool) -> int:
    cfg = load_states()
    z = cfg["dem"]["zoom"]
    cache.mkdir(parents=True, exist_ok=True)
    for st in cfg["states"]:
        hashes = st.setdefault("tiles_sha256", {})
        for t in nat.mosaic_tiles(st, z):
            key = "/".join(map(str, t))
            path = cache / f"{key.replace('/', '_')}.png"
            if not path.is_file():
                with urllib.request.urlopen(cfg["dem"]["url_template"].format(z=t[0], x=t[1], y=t[2]), timeout=60) as r:
                    path.write_bytes(r.read())
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if lock:
                hashes[key] = digest
            elif hashes.get(key) != digest:
                raise ValueError(f"{st['id']} tile {key}: SHA-256 {digest} differs from the lock")
    if lock:
        STATES_FILE.write_text(json.dumps(cfg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"tiles ok: {sum(len(s['tiles_sha256']) for s in cfg['states'])}")
    return 0


def fill_voids(dem: np.ndarray, below: float) -> tuple[np.ndarray, int]:
    """Replace void cells (< below) by the mean of their valid 8-neighbours, repeatedly."""
    d = dem.copy()
    bad = d < below
    n = int(bad.sum())
    for _ in range(64):
        if not bad.any():
            break
        v = np.where(bad, 0.0, d)
        w = (~bad).astype(np.float64)
        pv, pw = np.pad(v, 1, mode="edge"), np.pad(w, 1, mode="edge")
        s = sum(pv[1 + a:pv.shape[0] - 1 + a, 1 + b:pv.shape[1] - 1 + b] for a in (-1, 0, 1) for b in (-1, 0, 1))
        c = sum(pw[1 + a:pw.shape[0] - 1 + a, 1 + b:pw.shape[1] - 1 + b] for a in (-1, 0, 1) for b in (-1, 0, 1))
        fix = bad & (c > 0)
        d[fix] = s[fix] / c[fix]
        bad = bad & ~fix
    return d, n


def box_smooth(a: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return a.copy()
    r = k // 2
    p = np.pad(a, r, mode="edge")
    c = np.cumsum(np.cumsum(p, axis=0), axis=1)
    c = np.pad(c, ((1, 0), (1, 0)))
    h, w = a.shape
    return (c[k:k + h, k:k + w] - c[0:h, k:k + w] - c[k:k + h, 0:w] + c[0:h, 0:w]) / (k * k)


def priority_flood(dem: np.ndarray, sea: np.ndarray, eps: float = 1e-4) -> np.ndarray:
    """Pit-filled surface (Barnes et al. 2014, priority-flood + epsilon): every cell drains to the mosaic edge or
    the sea, so D8 does not stop in the small pits a smoothed DEM keeps."""
    h, w = dem.shape
    out = dem.copy()
    done = np.zeros((h, w), dtype=bool)
    pq = []
    edge = np.zeros((h, w), dtype=bool)
    edge[0, :] = edge[-1, :] = edge[:, 0] = edge[:, -1] = True
    seed = edge | sea
    for r, c in zip(*np.nonzero(seed)):
        heapq.heappush(pq, (float(out[r, c]), int(r), int(c)))
        done[r, c] = True
    nb = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    while pq:
        z, r, c = heapq.heappop(pq)
        for dr, dc in nb:
            rr, cc = r + dr, c + dc
            if 0 <= rr < h and 0 <= cc < w and not done[rr, cc]:
                done[rr, cc] = True
                if out[rr, cc] <= z:
                    out[rr, cc] = z + eps
                heapq.heappush(pq, (float(out[rr, cc]), rr, cc))
    return out


def drainage(dem: np.ndarray, sea: np.ndarray, px_m: float, min_area_km2: float) -> np.ndarray:
    """D8 flow accumulation of the pit-filled smoothed surface; True where the upstream area exceeds min_area_km2."""
    h, w = dem.shape
    flat = priority_flood(dem, sea).ravel()
    best = np.full(flat.shape, -1, dtype=np.int64)
    drop = np.zeros(flat.shape)
    ii = np.arange(flat.size).reshape(h, w)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            ys, xs = slice(max(0, -dy), h - max(0, dy)), slice(max(0, -dx), w - max(0, dx))
            yt, xt = slice(max(0, dy), h - max(0, -dy)), slice(max(0, dx), w - max(0, -dx))
            src, dst = ii[ys, xs].ravel(), ii[yt, xt].ravel()
            g = (flat[src] - flat[dst]) / (math.hypot(dx, dy))
            better = g > drop[src]
            drop[src[better]] = g[better]
            best[src[better]] = dst[better]
    order = np.argsort(-flat, kind="stable")
    acc = np.ones(flat.size)
    recv = best
    for i in order:
        j = recv[i]
        if j >= 0:
            acc[j] += acc[i]
    lines = (acc * px_m * px_m / 1e6 >= min_area_km2).reshape(h, w) & ~sea
    return lines


class Terrain:
    """Mosaic fields + window frame. Local window metres: x east, y south of the window's north-west corner."""

    def __init__(self, st: dict, cfg: dict, cache: Path):
        z = cfg["dem"]["zoom"]
        raw, px, centre = nat.zone_dem(st, z, cache)
        filled, self.voids = fill_voids(raw, cfg["dem"]["nodata_below_m"])
        self.dem = box_smooth(filled, int(cfg["dem"]["smooth_px"]))
        self.px = px
        self.centre = centre
        self.f = nat.fields(self.dem, px)
        dr = cfg["drainage"]
        self.stream = drainage(self.dem, self.f["water"], px, dr["min_area_km2"])
        self.stream_m = nat.distance_to(self.stream, px) if self.stream.any() else np.full(self.dem.shape, np.inf)
        wet = self.stream | self.f["water"]
        self.wet_m = nat.distance_to(wet, px) if wet.any() else np.full(self.dem.shape, np.inf)
        self.W = float(cfg["window_m"])
        self.x0 = centre[0] * px - self.W / 2
        self.y0 = centre[1] * px - self.W / 2
        self.z = z
        self.tile0 = nat.mosaic_tiles(st, z)[0]
        self.drawn = Drawn(self)

    # sampling --------------------------------------------------------------
    def _rc(self, x, y):
        col = (self.x0 + np.asarray(x, dtype=np.float64)) / self.px
        row = (self.y0 + np.asarray(y, dtype=np.float64)) / self.px
        return row, col

    def cell(self, x, y):
        row, col = self._rc(x, y)
        h, w = self.dem.shape
        return np.clip(row.astype(int), 0, h - 1), np.clip(col.astype(int), 0, w - 1)

    def height(self, x, y):
        row, col = self._rc(x, y)
        h, w = self.dem.shape
        r0 = np.clip(np.floor(row - 0.5).astype(int), 0, h - 2)
        c0 = np.clip(np.floor(col - 0.5).astype(int), 0, w - 2)
        fr = np.clip(row - 0.5 - r0, 0, 1)
        fc = np.clip(col - 0.5 - c0, 0, 1)
        d = self.dem
        return ((d[r0, c0] * (1 - fc) + d[r0, c0 + 1] * fc) * (1 - fr)
                + (d[r0 + 1, c0] * (1 - fc) + d[r0 + 1, c0 + 1] * fc) * fr)

    def field(self, name, x, y):
        r, c = self.cell(x, y)
        arr = {"slope": self.f["slope"], "water": self.f["water"], "sea_m": self.f["coast_m"],
               "stream": self.stream, "stream_m": self.stream_m, "wet_m": self.wet_m}[name]
        return arr[r, c]

    def latlon(self, x, y):
        row, col = self._rc(x, y)
        n = 2 ** self.z * nat.TILE
        gx = self.tile0[1] * nat.TILE + col
        gy = self.tile0[2] * nat.TILE + row
        lon = gx / n * 360.0 - 180.0
        lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * gy / n))))
        return lat, lon

    def window_grid(self, step: float):
        g = np.arange(0.0, self.W + 1e-6, step)
        gx, gy = np.meshgrid(g, g)
        return g, gx, gy


class Drawn:
    """What the detail view draws (game/renderer/detail_map): the 4 m height grid as triangles and the stream /
    sea masks of the ground overlay. Placement heights and stream checks use this, not the source DEM, so an
    object never floats or sinks against the drawn ground and nothing ordinary stands on a drawn stream.

    The streams are inferred from the modern DEM (pit-filled D8 flow, see drainage()), not historical 1836
    hydrology."""

    def __init__(self, T: "Terrain"):
        g, gx, gy = T.window_grid(TERRAIN_STEP_M)
        self.step = TERRAIN_STEP_M
        self.heights = T.height(gx, gy).astype(np.float32)
        self.water = T.field("water", gx, gy)
        self.stream = T.field("stream_m", gx, gy) < STREAM_GRID_M

    def z(self, x, y) -> np.ndarray:
        return mesh_height(self.heights, self.step, x, y)

    def z_natural(self, x, y) -> np.ndarray:
        """The drawn surface before house sites were levelled (R2-QA)."""
        return mesh_height(getattr(self, "heights_natural", self.heights), self.step, x, y)

    def slope_deg(self, x, y, natural: bool = False) -> np.ndarray:
        """Slope of the drawn triangle (a, c, b) / (b, c, d) under each point, in degrees."""
        h = (getattr(self, "heights_natural", self.heights) if natural else self.heights).astype(np.float64)
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        n = h.shape[0]
        gx = np.clip(x / self.step, 0.0, n - 1.0)
        gy = np.clip(y / self.step, 0.0, n - 1.0)
        j = np.minimum(gx.astype(int), n - 2)
        i = np.minimum(gy.astype(int), n - 2)
        lower = (gx - j) + (gy - i) <= 1.0
        a, b, c, d = h[i, j], h[i, j + 1], h[i + 1, j], h[i + 1, j + 1]
        dzdx = np.where(lower, b - a, d - c) / self.step
        dzdy = np.where(lower, c - a, d - b) / self.step
        return np.degrees(np.arctan(np.hypot(dzdx, dzdy)))

    def cells(self, poly: np.ndarray, sample: float = 0.25) -> set:
        """Grid cells (row i, col j) the polygon covers (dense samples every `sample` m and its edges)."""
        q = self.poly_points(poly, sample, sample)
        n = self.heights.shape[0]
        i = np.clip(np.floor(q[:, 1] / self.step).astype(int), 0, n - 2)
        j = np.clip(np.floor(q[:, 0] / self.step).astype(int), 0, n - 2)
        return set(zip(i.tolist(), j.tolist()))

    def stream_value(self, x, y) -> np.ndarray:
        return mask_value(self.stream, self.step, x, y)

    def on_stream(self, x, y) -> bool:
        return bool((self.stream_value(x, y) > STREAM_VISIBLE).any())

    @property
    def sea(self) -> np.ndarray:
        """What the ground overlay paints as water (sea, still water): water grid points that are not stream."""
        return self.water & ~self.stream

    def sea_value(self, x, y) -> np.ndarray:
        return mask_value(self.sea, self.step, x, y)

    def on_sea(self, x, y, thr: float = SEA_VISIBLE) -> bool:
        return bool((self.sea_value(x, y) > thr).any())

    def poly_points(self, poly: np.ndarray, edge_step: float = 0.25, grid: float = 1.0) -> np.ndarray:
        """Dense samples of a convex quad: its edges every edge_step, an interior grid, and the drawn grid's
        vertices inside it (where the drawn surface can have its lowest / highest point)."""
        poly = np.asarray(poly, dtype=np.float64)
        pts = [poly]
        for i in range(len(poly)):
            a, b = poly[i], poly[(i + 1) % len(poly)]
            n = max(2, int(np.hypot(*(b - a)) / edge_step) + 1)
            pts.append(a + (b - a) * np.linspace(0, 1, n)[:, None])
        lo, hi = poly.min(axis=0), poly.max(axis=0)
        for st in (grid, self.step):
            xs = np.arange(math.floor(lo[0] / st) * st, hi[0] + st, st)
            ys = np.arange(math.floor(lo[1] / st) * st, hi[1] + st, st)
            gx, gy = np.meshgrid(xs, ys)
            q = np.stack([gx.ravel(), gy.ravel()], axis=1)
            pts.append(q[point_in_poly(q[:, 0], q[:, 1], poly)])
        return np.vstack(pts)


def cell_vertices(cells) -> set:
    return {(i + a, j + b) for i, j in cells for a in (0, 1) for b in (0, 1)}


def steep_contacts(pad: set, H: float, nat_h: np.ndarray, protected: set, exclude: set, step: float,
                   max_deg: float) -> set:
    """R2-QA: protected grid points that share a drawn triangle with the levelled pad (pad points at H, every other
    point natural) where that triangle would be steeper than max_deg and than nature: grading may not ease a
    protected point, so the site or the field there must move."""
    n = nat_h.shape[0]
    cells = {(i + a, j + b) for i, j in pad for a in (-1, 0) for b in (-1, 0)}
    out = set()
    for i, j in sorted(cells):
        if not (0 <= i < n - 1 and 0 <= j < n - 1):
            continue
        for tri in (((i, j), (i + 1, j), (i, j + 1)), ((i, j + 1), (i + 1, j), (i + 1, j + 1))):
            if not any(v in pad for v in tri):
                continue
            prot = [v for v in tri if v in protected and v not in exclude]
            if not prot:
                continue
            z = [H if v in pad else float(nat_h[v]) for v in tri]
            zn = [float(nat_h[v]) for v in tri]
            if tri[0] == (i, j):  # (a, c, b): dz/dx = b - a, dz/dy = c - a
                g = math.degrees(math.atan(math.hypot(z[2] - z[0], z[1] - z[0]) / step))
                gn = math.degrees(math.atan(math.hypot(zn[2] - zn[0], zn[1] - zn[0]) / step))
            else:  # (b, c, d): dz/dx = d - c, dz/dy = d - b
                g = math.degrees(math.atan(math.hypot(z[2] - z[1], z[2] - z[0]) / step))
                gn = math.degrees(math.atan(math.hypot(zn[2] - zn[1], zn[2] - zn[0]) / step))
            if g > max(max_deg, gn) + 1e-3:
                out.update(prot)
    return out


def tri_slopes(h: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Slopes (degrees) of the two drawn triangles (a, c, b) and (b, c, d) of every grid cell."""
    h = h.astype(np.float64)
    a, b, c, d = h[:-1, :-1], h[:-1, 1:], h[1:, :-1], h[1:, 1:]
    s1 = np.degrees(np.arctan(np.hypot(b - a, c - a) / step))
    s2 = np.degrees(np.arctan(np.hypot(d - c, d - b) / step))
    return s1, s2


def grading_tri_slopes(graded: np.ndarray, natural: np.ndarray, step: float, max_deg: float) -> np.ndarray:
    """R2-QA: boolean per triangle (2, n-1, n-1): changed by grading and steeper than max_deg and than nature."""
    g1, g2 = tri_slopes(graded, step)
    n1, n2 = tri_slopes(natural, step)
    ch = np.abs(graded.astype(np.float64) - natural.astype(np.float64)) > 1e-6
    touch = ch[:-1, :-1] | ch[:-1, 1:] | ch[1:, :-1] | ch[1:, 1:]
    return np.stack([touch & (g1 > np.maximum(n1, max_deg) + 1e-3), touch & (g2 > np.maximum(n2, max_deg) + 1e-3)])


def grading_extent(D, pads: list, blends: list, outlines: list, sample: float = 0.5) -> dict:
    """R3: the transition contract measured on the DRAWN surface (the 4 m triangles the renderer interpolates).

    Grid points change only on a terrace's pad and within its band (blend_m of a pad grid point); a drawn triangle
    changes wherever one of its corners does, so the drawn change may reach one cell diagonal (step * sqrt 2, the
    interpolation margin) past the band. Sampled every `sample` m: the drawn change beyond band + margin must be 0
    (beyond_margin_samples), and the changed grid points outside their band are counted exactly."""
    nat = D.heights_natural.astype(np.float64)
    hts = D.heights.astype(np.float64)
    step = float(D.step)
    margin = step * math.sqrt(2.0)
    out = {"interp_margin_m": round(margin, 3), "band_m_by_terrace": [round(float(b), 1) for b in blends],
           "changed_grid_points": 0, "grid_points_outside_band": 0, "changed_drawn_samples": 0,
           "beyond_margin_samples": 0, "max_change_beyond_margin_m": 0.0, "max_reach_from_pad_m": 0.0,
           "max_reach_past_band_m": 0.0, "max_reach_from_footprint_m": 0.0}
    ch = np.abs(hts - nat) > 1e-6
    if not ch.any() or not pads:
        return out
    ci, cj = np.nonzero(ch)
    out["changed_grid_points"] = int(ch.sum())
    # exact: every changed grid point lies within the band of some terrace
    vin = np.full(ci.shape, np.inf)
    for pv, b in zip(pads, blends):
        if len(pv):
            for k in range(0, len(ci), 20000):
                d = np.sqrt(((ci[k:k + 20000, None] - pv[None, :, 0]) ** 2 + (cj[k:k + 20000, None] - pv[None, :, 1]) ** 2).min(1)) * step
                vin[k:k + 20000] = np.minimum(vin[k:k + 20000], d - b)
    out["grid_points_outside_band"] = int((vin > 1e-6).sum())
    # sampled drawn surface around every changed grid point (one cell diagonal + 1 m beyond)
    pad_r = margin + 1.0
    x0, x1 = cj.min() * step - pad_r, cj.max() * step + pad_r
    y0, y1 = ci.min() * step - pad_r, ci.max() * step + pad_r
    gx, gy = np.meshgrid(np.arange(x0, x1 + sample, sample), np.arange(y0, y1 + sample, sample))
    px, py = gx.ravel(), gy.ravel()
    lim = float(D.heights.shape[0] - 1) * step
    keep = (px >= 0) & (py >= 0) & (px <= lim) & (py <= lim)
    px, py = px[keep], py[keep]
    dz = np.abs(D.z(px, py).astype(np.float64) - D.z_natural(px, py).astype(np.float64))
    m = dz > 1e-5
    px, py, dz = px[m], py[m], dz[m]
    out["changed_drawn_samples"] = int(m.sum())
    if not px.size:
        return out
    past = np.full(px.shape, np.inf)  # distance past the nearest terrace's band
    reach = np.full(px.shape, np.inf)  # distance from the nearest pad grid point
    for pv, b in zip(pads, blends):
        if not len(pv):
            continue
        vx, vy = pv[:, 1] * step, pv[:, 0] * step
        for k in range(0, len(px), 20000):
            d = np.hypot(px[k:k + 20000, None] - vx[None], py[k:k + 20000, None] - vy[None]).min(1)
            past[k:k + 20000] = np.minimum(past[k:k + 20000], d - b)
            reach[k:k + 20000] = np.minimum(reach[k:k + 20000], d)
    beyond = past > margin + 1e-6
    out["beyond_margin_samples"] = int(beyond.sum())
    out["max_change_beyond_margin_m"] = round(float(dz[beyond].max()), 5) if beyond.any() else 0.0
    out["max_reach_from_pad_m"] = round(float(reach.max()), 2)
    out["max_reach_past_band_m"] = round(float(past.max()), 2)
    if not outlines:
        return out
    dfp = np.full(px.shape, np.inf)
    for poly in outlines:
        a, b2 = poly, np.roll(poly, -1, axis=0)
        for k in range(0, len(px), 20000):
            xx, yy = px[k:k + 20000], py[k:k + 20000]
            d = np.min(seg_dist(xx[:, None], yy[:, None], a[None, :, 0], a[None, :, 1], b2[None, :, 0], b2[None, :, 1]), axis=1)
            d = np.where(point_in_poly(xx, yy, poly), 0.0, d)
            dfp[k:k + 20000] = np.minimum(dfp[k:k + 20000], d)
    out["max_reach_from_footprint_m"] = round(float(dfp.max()), 2)
    return out


def site_polygon(fp, margin: float) -> np.ndarray:
    """A house footprint (corners (-x,-z), (+x,-z), (+x,+z), (-x,+z)) grown by margin on every side."""
    fp = np.asarray(fp, dtype=np.float64)
    r = fp[1] - fp[0]
    f = fp[3] - fp[0]
    r /= max(np.linalg.norm(r), 1e-12)
    f /= max(np.linalg.norm(f), 1e-12)
    sx, sz = np.array([-1, 1, 1, -1]), np.array([-1, -1, 1, 1])
    return fp + margin * (sx[:, None] * r + sz[:, None] * f)


def field_samples(poly: np.ndarray, step: float = 0.5) -> np.ndarray:
    """R2-QA: a field's surface every 0.5 m (interior grid + corners), as the independent review checks it."""
    poly = np.asarray(poly, dtype=np.float64)
    lo, hi = poly.min(axis=0), poly.max(axis=0)
    g = np.mgrid[lo[0]:hi[0] + 1e-9:step, lo[1]:hi[1] + 1e-9:step].reshape(2, -1).T
    g = g[point_in_poly(g[:, 0], g[:, 1], poly)]
    return np.vstack([g, poly])


def field_surface_faults(D: "Drawn", poly, kind: str, fr: dict) -> dict:
    """R2-QA: the field limits (relief, mean and peak slope) on the DRAWN triangles, sampled every 0.5 m."""
    g = field_samples(poly)
    z = D.z(g[:, 0], g[:, 1])
    sl = D.slope_deg(g[:, 0], g[:, 1])
    rel = float(np.ptp(z))
    if kind == "paddy":
        bad = (rel > fr["paddy_max_relief_m"] + 1e-6 or sl.mean() > fr["paddy_max_slope_deg"] + 1e-6
               or sl.max() > fr["paddy_max_slope_peak_deg"] + 1e-6)
    else:
        bad = rel > fr["dry_max_relief_m"] + 1e-6 or sl.max() > fr["dry_max_slope_deg"] + 1e-6
    return {"bad": bool(bad), "relief_m": round(rel, 3), "slope_mean_deg": round(float(sl.mean()), 3),
            "slope_max_deg": round(float(sl.max()), 3)}


def disc_points(x: float, y: float, r: float) -> tuple[np.ndarray, np.ndarray]:
    ang = np.linspace(0, 2 * np.pi, 9)[:-1]
    return np.r_[x, x + r * np.cos(ang)], np.r_[y, y + r * np.sin(ang)]


def stream_crossings(roads: list[dict], D: Drawn) -> list[dict]:
    """Every run of a road's centre line over the drawn stream, as a declared ford (ground only: there is no
    approved bridge model)."""
    out = []
    for r in roads:
        xy = road_xy(r)
        if len(xy) < 2:
            continue
        seg = np.hypot(*np.diff(xy, axis=0).T)
        dense = np.vstack([np.linspace(xy[i], xy[i + 1], max(2, int(seg[i] / 0.5) + 1)) for i in range(len(xy) - 1)])
        on = D.stream_value(dense[:, 0], dense[:, 1]) > STREAM_VISIBLE
        if not on.any():
            continue
        edges = np.flatnonzero(np.diff(np.r_[0, on.astype(int), 0]))
        for a, b in zip(edges[0::2], edges[1::2]):
            run = dense[a:b]
            c = run[len(run) // 2]
            out.append({"id": f"ford_{r['id']}_{len(out):02d}", "road": r["id"], "class": r["class"], "kind": "ford",
                        "status": "ground_only", "x": round(float(c[0]), 3), "y": round(float(c[1]), 3),
                        "z": round(float(D.z([c[0]], [c[1]])[0]), 3),
                        "start": [round(float(run[0, 0]), 3), round(float(run[0, 1]), 3)],
                        "end": [round(float(run[-1, 0]), 3), round(float(run[-1, 1]), 3)],
                        "length_m": round(float(np.hypot(*(run[-1] - run[0]))) + 0.5, 2)})
    return out


FORD_CLASSES = ("main", "lane", "farm", "landing")  # door paths never cross a stream


def landing_to_drawn_water(points: list, T: "Terrain") -> list:
    """R3: the landing was routed to the last dry cell of the source DEM, which can stop several metres short of
    the water the detail view draws (the bilinear sea mask of the 4 m grid). Continue it in a straight run to the
    nearest point where the drawn water reaches LANDING_END_SEA, so the road meets the visible shore; the end cap
    then lies in the shore wash. Points every ~2 m, heights from the source DEM like the rest of the road."""
    D = T.drawn
    p = np.array([q[:2] for q in points], dtype=np.float64)
    e = p[-1]
    if float(D.sea_value([e[0]], [e[1]])[0]) >= LANDING_END_SEA:
        return points
    g = np.arange(-LANDING_MAX_EXTENSION_M, LANDING_MAX_EXTENSION_M + 1e-9, 0.25)
    gx, gy = np.meshgrid(e[0] + g, e[1] + g)
    gx, gy = gx.ravel(), gy.ravel()
    d = np.hypot(gx - e[0], gy - e[1])
    ok = (d <= LANDING_MAX_EXTENSION_M) & (D.sea_value(gx, gy) >= LANDING_END_SEA)
    ok &= (gx >= 0) & (gy >= 0) & (gx <= T.W) & (gy <= T.W)
    if not ok.any():
        raise ValueError("landing: no drawn water within %.0f m of the routed shore cell" % LANDING_MAX_EXTENSION_M)
    k = np.flatnonzero(ok)
    i = int(k[np.lexsort((gy[k], gx[k], d[k]))[0]])  # nearest; ties by position (deterministic)
    q = np.array([gx[i], gy[i]])
    n = max(1, int(math.ceil(float(np.hypot(*(q - e))) / 2.0)))
    ext = e + (q - e) * np.linspace(0, 1, n + 1)[1:, None]
    z = T.height(ext[:, 0], ext[:, 1])
    return list(points) + [[round(float(x), 3), round(float(y), 3), round(float(h), 3)] for (x, y), h in zip(ext, z)]


class StateMap:
    """The 1836 world layer: which read-only (Joseon) state owns the cell under a lat/lon."""

    def __init__(self):
        from game.geo.map_data import data_dir

        d = data_dir("world_1836")
        self.uid = np.load(d / "world_1836_uid.npz")["uid"]
        b = json.loads((d / "readonly_binding_1836.json").read_text(encoding="utf-8"))
        self.state_of_piece = {int(p): s["code"] for s in b["states"] for p in s["piece_uids"]}
        self.region_uid = {s["code"]: int(s["region_uid"]) for s in b["states"]}
        self.binding_sha = b.get("content_sha256", "")
        h, w = self.uid.shape
        self.h, self.w = h, w

    def pieces(self, lat, lon) -> np.ndarray:
        r = np.clip(((90.0 - np.asarray(lat)) * self.h / 180.0).astype(int), 0, self.h - 1)
        c = np.clip(((np.asarray(lon) + 180.0) * self.w / 360.0).astype(int), 0, self.w - 1)
        return self.uid[r, c]

    def states(self, lat, lon) -> list[str | None]:
        return [self.state_of_piece.get(int(u)) for u in np.ravel(self.pieces(lat, lon))]


# ----------------------------------------------------------------------------- geometry helpers
def seg_dist(px, py, ax, ay, bx, by):
    """Distance from points (px, py) to the segment a-b (vectorised over points)."""
    ux, uy = bx - ax, by - ay
    L = ux * ux + uy * uy
    t = np.clip(((px - ax) * ux + (py - ay) * uy) / np.where(L > 0, L, 1.0), 0.0, 1.0)
    return np.hypot(px - (ax + t * ux), py - (ay + t * uy))


def poly_dist_to_polyline(poly_pts: np.ndarray, line: np.ndarray) -> float:
    """Min distance between a closed polygon's sampled boundary/interior points and a polyline."""
    best = math.inf
    for i in range(len(line) - 1):
        d = seg_dist(poly_pts[:, 0], poly_pts[:, 1], line[i, 0], line[i, 1], line[i + 1, 0], line[i + 1, 1])
        best = min(best, float(d.min()))
    return best


def obb_corners(cx, cy, yaw, hx, hz_back, hz_front):
    """Corners of a house footprint: local +Z (door side) points along (sin yaw, cos yaw) in window x/y."""
    fx, fy = math.sin(yaw), math.cos(yaw)  # door direction in window coordinates
    rx, ry = fy, -fx  # local +X
    pts = []
    for lx, lz in ((-hx, -hz_back), (hx, -hz_back), (hx, hz_front), (-hx, hz_front)):
        pts.append((cx + rx * lx + fx * lz, cy + ry * lx + fy * lz))
    return np.array(pts)


def sample_poly(corners: np.ndarray, n: int = 5) -> np.ndarray:
    a, b, c, d = corners
    u = np.linspace(0, 1, n)
    uu, vv = np.meshgrid(u, u)
    p = (a[None, None] * ((1 - uu) * (1 - vv))[..., None] + b[None, None] * (uu * (1 - vv))[..., None]
         + c[None, None] * (uu * vv)[..., None] + d[None, None] * ((1 - uu) * vv)[..., None])
    return p.reshape(-1, 2)


def polys_overlap(p: np.ndarray, q: np.ndarray, gap: float = 0.0) -> bool:
    """Separating-axis test of two convex quads, each grown by gap / 2."""
    for poly in (p, q):
        for i in range(4):
            e = poly[(i + 1) % 4] - poly[i]
            n = np.array([-e[1], e[0]])
            n /= max(np.linalg.norm(n), 1e-12)
            a, b = p @ n, q @ n
            if a.max() + gap / 2 < b.min() - gap / 2 or b.max() + gap / 2 < a.min() - gap / 2:
                return False
    return True


def point_in_poly(x, y, poly: np.ndarray) -> np.ndarray:
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    inside = np.zeros(x.shape, dtype=bool)
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        cond = ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / ((y2 - y1) if y2 != y1 else 1e-12) + x1)
        inside ^= cond
    return inside


def chaikin(pts: np.ndarray, it: int = 2, keep_ends: bool = True) -> np.ndarray:
    for _ in range(it):
        if len(pts) < 3:
            return pts
        q = 0.75 * pts[:-1] + 0.25 * pts[1:]
        r = 0.25 * pts[:-1] + 0.75 * pts[1:]
        mid = np.empty((2 * len(q), 2))
        mid[0::2], mid[1::2] = q, r
        pts = np.vstack([pts[:1], mid, pts[-1:]]) if keep_ends else mid
    return pts


def resample(pts: np.ndarray, step: float) -> np.ndarray:
    seg = np.hypot(*np.diff(pts, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    if s[-1] <= 0:
        return pts[:1]
    t = np.linspace(0.0, s[-1], max(2, int(math.ceil(s[-1] / step)) + 1))
    return np.column_stack([np.interp(t, s, pts[:, 0]), np.interp(t, s, pts[:, 1])])


# ----------------------------------------------------------------------------- roads
class CostGrid:
    def __init__(self, T: Terrain, cfg: dict):
        self.T = T
        self.step = float(cfg["roads"]["grid_m"])
        g = np.arange(self.step / 2, T.W, self.step)
        self.g = g
        gx, gy = np.meshgrid(g, g)
        self.n = len(g)
        slope = T.field("slope", gx, gy)
        water = T.field("water", gx, gy)
        stream = T.field("stream_m", gx, gy) < self.step * 0.75
        smax = float(cfg["roads"]["max_slope_deg"])
        c = 1.0 + 4.0 * (slope / 8.0) ** 2
        c = np.where(slope > smax, np.inf, c)  # never routed over slopes steeper than the road limit
        c = np.where(stream, c + 6.0, c)  # fords are allowed but avoided
        self.cost = np.where(water, np.inf, c)
        self.reuse = np.zeros_like(self.cost, dtype=bool)  # cells already on a road (cheaper: roads merge)

    def idx(self, x, y):
        i = int(np.clip(round((y - self.step / 2) / self.step), 0, self.n - 1))
        j = int(np.clip(round((x - self.step / 2) / self.step), 0, self.n - 1))
        return i, j

    def path(self, a, b, targets: np.ndarray | None = None) -> np.ndarray | None:
        """Least-cost 8-connected path from a to b (or to the nearest True cell of targets)."""
        n = self.n
        si, sj = self.idx(*a)
        goal = None if targets is not None else self.idx(*b)
        dist = np.full((n, n), np.inf)
        prev = np.full((n, n, 2), -1, dtype=np.int32)
        cost = np.where(self.reuse, np.minimum(self.cost, 0.6), self.cost)
        if not np.isfinite(cost[si, sj]):
            return None
        dist[si, sj] = 0.0
        pq = [(0.0, si, sj)]
        end = None
        nb = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
        while pq:
            d, i, j = heapq.heappop(pq)
            if d > dist[i, j]:
                continue
            if (goal is not None and (i, j) == goal) or (targets is not None and targets[i, j]):
                end = (i, j)
                break
            for di, dj in nb:
                ni, nj = i + di, j + dj
                if 0 <= ni < n and 0 <= nj < n:
                    c = cost[ni, nj]
                    if not np.isfinite(c):
                        continue
                    nd = d + 0.5 * (c + cost[i, j]) * (1.4142135623730951 if di and dj else 1.0)
                    if nd < dist[ni, nj]:
                        dist[ni, nj] = nd
                        prev[ni, nj] = (i, j)
                        heapq.heappush(pq, (nd, ni, nj))
        if end is None:
            return None
        cells = [end]
        while cells[-1] != (si, sj):
            pi, pj = prev[cells[-1]]
            cells.append((int(pi), int(pj)))
        cells.reverse()
        for i, j in cells:
            self.reuse[i, j] = True
        pts = np.array([[self.g[j], self.g[i]] for i, j in cells])
        if targets is None:
            pts[-1] = b
        pts[0] = a
        return pts


def make_road(cls: str, rid: str, pts: np.ndarray, T: Terrain, widths: dict, smooth: bool = True) -> dict:
    if smooth or len(pts) <= 2:
        p = resample(chaikin(pts, 2) if smooth and len(pts) > 2 else pts, 4.0)
    else:  # R3: an unsmoothed polyline (a door path with its bend at the front edge) keeps its corners
        p = np.vstack([resample(pts[k:k + 2], 4.0)[(1 if k else 0):] for k in range(len(pts) - 1)])
    p[:, 0] = np.clip(p[:, 0], 0.0, T.W)
    p[:, 1] = np.clip(p[:, 1], 0.0, T.W)
    z = T.height(p[:, 0], p[:, 1])
    return {"id": rid, "class": cls, "width_m": float(widths[cls]["width_m"]),
            "points": [[round(float(x), 3), round(float(y), 3), round(float(h), 3)] for (x, y), h in zip(p, z)]}


def road_xy(r: dict) -> np.ndarray:
    return np.array([[q[0], q[1]] for q in r["points"]])


# ----------------------------------------------------------------------------- layout
def weighted_choice(rng, mix: dict) -> str:
    keys = sorted(mix)
    w = np.array([mix[k] for k in keys], dtype=np.float64)
    return keys[int(rng.choice(len(keys), p=w / w.sum()))]


def house_dims(kit: dict, model: str, cfg: dict) -> dict:
    m = kit["models"][model]
    s = float(cfg["house_widths_m"][model]) / (2.0 * m["half_width_m"])
    dx = float(cfg["house_rules"].get("door_local_x_m", {}).get(model, 0.0))
    # R3: how far the plinth / lowest step front at the door lies behind the footprint front (rotation and scale
    # applied by door_point with the placed footprint)
    dz = float(cfg["house_rules"].get("door_front_local_z_m", {}).get(model, m["half_depth_front_m"]))
    return {"scale": s, "hx": m["half_width_m"] * s, "hb": m["half_depth_back_m"] * s, "hf": m["half_depth_front_m"] * s,
            "porch": m["porch_m"] * s, "approach_h": m["approach_h_m"] * s, "door_x": dx * s,
            "door_inset": max(0.0, (m["half_depth_front_m"] - dz) * s)}


def nearest_on_polyline(p: np.ndarray, xy: np.ndarray) -> np.ndarray:
    """The point of the polyline xy nearest to p."""
    a, b = xy[:-1], xy[1:]
    ab = b - a
    t = np.clip(((p - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-12), 0.0, 1.0)
    q = a + ab * t[:, None]
    return q[int(np.argmin(np.hypot(*(q - p).T)))]


def door_point(fp: np.ndarray, door_x: float, inset: float = 0.0) -> np.ndarray:
    """R2-QA: the real door of a placed model: on the front edge (corners 3 -> 2 run along local +X) at door_x.
    R3: `inset` metres back from the front edge toward the back (corners 3 -> 0), e.g. the plinth front of a straw
    house whose eaves / footprint reach beyond it."""
    fp = np.asarray(fp, dtype=np.float64)
    r = fp[2] - fp[3]
    r /= max(np.linalg.norm(r), 1e-12)
    f = fp[3] - fp[0]
    f /= max(np.linalg.norm(f), 1e-12)
    return (fp[2] + fp[3]) / 2 + r * door_x - f * inset


def facility_outline(f: dict):
    """R3: the ground a facility takes: a ground-only yard / landing `polygon` or a building's floor `footprint`."""
    if "polygon" in f:
        return np.array(f["polygon"], dtype=np.float64)
    if "footprint" in f:
        return np.array(f["footprint"], dtype=np.float64)
    return None


def entrance_landing(fp: np.ndarray, door: np.ndarray, width: float, depth: float) -> np.ndarray:
    """R3: the landing in front of a door: `width` across, `depth` out from the door point along the front normal."""
    fp = np.asarray(fp, dtype=np.float64)
    r = fp[2] - fp[3]
    r /= max(np.linalg.norm(r), 1e-12)
    f = fp[3] - fp[0]
    f /= max(np.linalg.norm(f), 1e-12)
    d = np.asarray(door, dtype=np.float64)[:2]
    w = r * width / 2
    return np.array([d - w, d + w, d + w + f * depth, d - w + f * depth])


class Layout:
    def __init__(self, st: dict, cfg: dict, T: Terrain, S: StateMap, kit: dict, seed: int):
        self.st, self.cfg, self.T, self.S, self.kit = st, cfg, T, S, kit
        self.rng = np.random.Generator(np.random.PCG64(seed))
        self.roads: list[dict] = []
        self.houses: list[dict] = []
        self.fields: list[dict] = []
        self.facilities: list[dict] = []
        self.rejects: dict[str, int] = {}
        self.code = st["state"]

    def reject(self, why: str) -> bool:
        self.rejects[why] = self.rejects.get(why, 0) + 1
        return False

    def in_state(self, pts: np.ndarray) -> bool:
        lat, lon = self.T.latlon(pts[:, 0], pts[:, 1])
        return all(s == self.code for s in self.S.states(lat, lon))

    # anchor ----------------------------------------------------------------
    def buildable(self, x, y) -> np.ndarray:
        T, hr = self.T, self.cfg["house_rules"]
        ok = (T.field("slope", x, y) <= 6.0) & ~T.field("water", x, y)
        ok &= T.field("stream_m", x, y) > self.cfg["drainage"]["house_buffer_m"]
        ok &= T.field("sea_m", x, y) >= hr["min_sea_distance_m"]
        m = hr["window_margin_m"]
        ok &= (x > m) & (y > m) & (x < T.W - m) & (y < T.W - m)
        return ok

    def anchor(self) -> tuple[float, float]:
        st, T = self.st, self.T
        hx, hy = st["anchor_hint_m"]
        g = np.arange(0, T.W, 12.0)
        gx, gy = np.meshgrid(g, g)
        near = np.hypot(gx - hx, gy - hy) <= st["anchor_search_m"]
        ok = near & self.buildable(gx, gy)
        if st.get("anchor_sea_m"):
            sm = T.field("sea_m", gx, gy)
            ok &= (sm >= st["anchor_sea_m"][0]) & (sm <= st["anchor_sea_m"][1])
        # score: buildable share within 90 m (flat ground for a village core), then closeness to the hint
        b = self.buildable(gx, gy).astype(np.float64)
        k = int(90 / 12.0)
        p = np.pad(b, k)
        c = np.cumsum(np.cumsum(p, 0), 1)
        c = np.pad(c, ((1, 0), (1, 0)))
        n = 2 * k + 1
        share = (c[n:n + b.shape[0], n:n + b.shape[1]] - c[:b.shape[0], n:n + b.shape[1]]
                 - c[n:n + b.shape[0], :b.shape[1]] + c[:b.shape[0], :b.shape[1]]) / (n * n)
        score = np.where(ok, share - 0.15 * np.hypot(gx - hx, gy - hy) / st["anchor_search_m"], -np.inf)
        i = int(np.argmax(score))
        if not np.isfinite(score.ravel()[i]):
            raise ValueError(f"{st['id']}: no buildable anchor within {st['anchor_search_m']} m of the hint")
        return float(gx.ravel()[i]), float(gy.ravel()[i])

    # roads -----------------------------------------------------------------
    def edge_candidates(self, side: str, hint: float) -> list[tuple[float, float]]:
        """Dry points on a window edge (2 m inside) within 300 m of the hint, best first (low slope, near hint)."""
        T = self.T
        s = np.arange(10.0, T.W - 10.0, 4.0)
        s = s[np.abs(s - hint) <= 300.0]
        e = 2.0 if side in ("N", "W") else T.W - 2.0
        x, y = (s, np.full_like(s, e)) if side in ("N", "S") else (np.full_like(s, e), s)
        sl = T.field("slope", x, y) + 0.03 * np.abs(s - hint)
        sl = np.where(T.field("water", x, y) | (T.field("stream_m", x, y) < 8.0), np.inf, sl)
        order = [int(i) for i in np.argsort(sl, kind="stable") if np.isfinite(sl[i])]
        if not order:
            raise ValueError(f"{self.st['id']}: no dry edge point on {side} near {hint}")
        return [(float(x[i]), float(y[i])) for i in order]

    def route_from_edge(self, cg: "CostGrid", edge, anchor, to_anchor: bool) -> np.ndarray:
        cands = self.edge_candidates(*edge)
        for p in cands[:: max(1, len(cands) // 12)][:12]:
            path = cg.path(p, anchor) if to_anchor else cg.path(anchor, p)
            if path is not None:
                return path
        raise ValueError(f"{self.st['id']}: main road could not be routed to the {edge[0]} edge")

    def build_roads(self, anchor):
        st, T, cfg = self.st, self.T, self.cfg
        widths = cfg["roads"]
        cg = CostGrid(T, cfg)
        self.cg = cg
        p1 = self.route_from_edge(cg, st["main_road"][0], anchor, True)
        p2 = self.route_from_edge(cg, st["main_road"][1], anchor, False)
        main = np.vstack([p1, p2[1:]])
        self.roads.append(make_road("main", "main", main, T, widths))
        if st.get("landing"):
            gi = np.meshgrid(cg.g, cg.g)
            sea = T.field("water", gi[0], gi[1])
            # the last dry cell before the sea: landing ends at the shore
            shore = ~sea & (T.field("sea_m", gi[0], gi[1]) <= cg.step * 1.5)
            shore &= np.hypot(gi[0] - anchor[0], gi[1] - anchor[1]) <= 450
            if not shore.any():
                raise ValueError(f"{st['id']}: no shore within 450 m of the anchor for the landing")
            lp = cg.path(anchor, None, targets=shore)
            if lp is None:
                raise ValueError(f"{st['id']}: landing road could not be routed")
            r = make_road("lane", "landing", lp, T, widths)
            self.roads.append(r)  # continued to the drawn water by extend_landing() once houses and fields stand
            end = r["points"][-1]
            self.facilities.append({"id": "landing", "type": "landing", "label": LANDING_LABEL,
                                    "road": "landing", "shore_point": end[:2], "status": "ground_only",
                                    "blocked_assets": [x for x in st["blocked_assets"] if any(k in x for k in ("선창", "어선", "객주"))]})
        # lanes: from points of the main road inside the settlement, toward buildable ground
        main_xy = road_xy(self.roads[0])
        R = st["settlement_radius_m"]
        core = main_xy[np.hypot(main_xy[:, 0] - anchor[0], main_xy[:, 1] - anchor[1]) <= R * 0.8]
        lo, hi = st["lane_length_m"]
        made = 0
        tries = 0
        while made < st["lanes"] and tries < 40 and len(core):
            tries += 1
            s = core[int(self.rng.integers(len(core)))]
            k = int(np.argmin(np.hypot(main_xy[:, 0] - s[0], main_xy[:, 1] - s[1])))
            t = main_xy[min(k + 1, len(main_xy) - 1)] - main_xy[max(k - 1, 0)]
            t /= max(np.linalg.norm(t), 1e-9)
            nrm = np.array([-t[1], t[0]]) * (1 if self.rng.uniform() < 0.5 else -1)
            L = self.rng.uniform(lo, hi)
            tgt = s + nrm * L + t * self.rng.uniform(-0.3, 0.3) * L
            if not (30 < tgt[0] < T.W - 30 and 30 < tgt[1] < T.W - 30):
                continue
            if not self.buildable(np.array([tgt[0]]), np.array([tgt[1]]))[0]:
                continue
            p = cg.path(tuple(s), tuple(tgt))
            if p is None or len(p) < 4:
                continue
            self.roads.append(make_road("lane", f"lane_{made}", p, T, widths))
            made += 1

    def farm_tracks(self, anchor):
        st, T, cfg = self.st, self.T, self.cfg
        R = st["settlement_radius_m"]
        g = np.arange(30.0, T.W - 30, 18.0)
        gx, gy = np.meshgrid(g, g)
        fr = cfg["field_rules"]
        okf = ~T.field("water", gx, gy) & (T.field("slope", gx, gy) <= fr["dry_max_slope_deg"])
        okf &= np.hypot(gx - anchor[0], gy - anchor[1]) > R * 0.7
        cand = np.column_stack([gx[okf], gy[okf]])
        made = 0
        for _ in range(60):
            if made >= st["farm_tracks"] or not len(cand):
                break
            tgt = cand[int(self.rng.integers(len(cand)))]
            allr = np.vstack([road_xy(r) for r in self.roads])
            k = int(np.argmin(np.hypot(allr[:, 0] - tgt[0], allr[:, 1] - tgt[1])))
            d = float(np.hypot(*(allr[k] - tgt)))
            if d < 80 or d > 320:
                continue
            p = self.cg.path(tuple(allr[k]), tuple(tgt))
            if p is None or len(p) < 4:
                continue
            self.roads.append(make_road("farm", f"farm_{made}", p, T, cfg["roads"]))
            made += 1

    # market ----------------------------------------------------------------
    def extend_landing(self) -> None:
        """R3: continue the landing road to the water the detail view draws (landing_to_drawn_water). Done after
        houses and fields, which were laid out along the routed road: their plan does not move; the validator
        re-checks the longer road against them."""
        r = next((x for x in self.roads if x["id"] == "landing"), None)
        if r is None:
            return
        r["points"] = landing_to_drawn_water(r["points"], self.T)
        for f in self.facilities:
            if f.get("road") == "landing":
                f["shore_point"] = r["points"][-1][:2]

    def market(self, anchor):
        st, T = self.st, self.T
        if not st.get("market"):
            return None
        main = road_xy(self.roads[0])
        order = np.argsort(np.hypot(main[:, 0] - anchor[0], main[:, 1] - anchor[1]))
        hw = self.roads[0]["width_m"] / 2
        for k in order[:40]:
            k = int(np.clip(k, 1, len(main) - 2))
            t = main[k + 1] - main[k - 1]
            t /= max(np.linalg.norm(t), 1e-9)
            n = np.array([-t[1], t[0]])
            for side in (1, -1):
                c = main[k] + n * side * (hw + 1.5 + 15.0)
                yaw = math.atan2(-n[0] * side, -n[1] * side)  # +Z toward the road
                corners = obb_corners(c[0], c[1], yaw, 22.0, 15.0, 15.0)
                pts = sample_poly(corners, 7)
                h = T.height(pts[:, 0], pts[:, 1])
                if np.ptp(h) > 1.2 or T.field("water", pts[:, 0], pts[:, 1]).any():
                    continue
                if (T.field("stream_m", pts[:, 0], pts[:, 1]) < 6).any() or not self.in_state(pts):
                    continue
                dp = T.drawn.poly_points(corners, 1.0, 2.0)
                if T.drawn.on_stream(dp[:, 0], dp[:, 1]):
                    continue
                if any(poly_dist_to_polyline(pts, road_xy(r)) < r["width_m"] / 2 + 0.5 for r in self.roads[1:]):
                    continue
                if poly_dist_to_polyline(pts, main) < hw + 0.5:
                    continue
                fac = {"id": "market_square", "type": "market_square", "label": MARKET_LABEL,
                       "polygon": [[round(float(a), 3), round(float(b), 3)] for a, b in corners],
                       "z": round(float(h.mean()), 3), "status": "ground_only",
                       "blocked_assets": [x for x in st["blocked_assets"] if "장옥" in x]}
                self.facilities.append(fac)
                return corners
        self.reject("market_no_site")
        return None

    # houses ----------------------------------------------------------------
    def try_house(self, model: str, role: str, road: dict, k: int, side: int, door_len: float) -> bool:
        T, cfg = self.T, self.cfg
        hr = cfg["house_rules"]
        xy = road_xy(road)
        k = int(np.clip(k, 1, len(xy) - 2))
        t = xy[k + 1] - xy[k - 1]
        t /= max(np.linalg.norm(t), 1e-9)
        n = np.array([-t[1], t[0]]) * side
        dm = house_dims(self.kit, model, cfg)
        hw = road["width_m"] / 2
        front = xy[k] + n * (hw + door_len)  # middle of the front edge (front wall + steps)
        c = front + n * dm["hf"]
        yaw = math.atan2(-n[0], -n[1])  # local +Z faces the road
        corners = obb_corners(c[0], c[1], yaw, dm["hx"], dm["hb"], dm["hf"])
        pts = sample_poly(corners, 5)
        m = hr["window_margin_m"]
        if not ((pts > m).all() and (pts < T.W - m).all()):
            return self.reject("house_window_margin")
        if T.field("water", pts[:, 0], pts[:, 1]).any() or (T.field("sea_m", pts[:, 0], pts[:, 1]) < hr["min_sea_distance_m"]).any():
            return self.reject("house_sea")
        if (T.field("stream_m", pts[:, 0], pts[:, 1]) < cfg["drainage"]["house_buffer_m"]).any():
            return self.reject("house_drainage")
        dense = T.drawn.poly_points(corners)
        if T.drawn.on_stream(dense[:, 0], dense[:, 1]):
            return self.reject("house_on_drawn_stream")
        h = T.height(pts[:, 0], pts[:, 1])
        if np.ptp(h) > hr["max_relief_m"]:
            return self.reject("house_relief")
        if float(T.field("slope", np.array([c[0]]), np.array([c[1]]))[0]) > hr["max_slope_deg"]:
            return self.reject("house_slope")
        for o in self.houses:
            if polys_overlap(corners, np.array(o["footprint"]), hr["min_wall_gap_m"]):
                return self.reject("house_overlap")
        for f in self.facilities:
            fo = facility_outline(f)
            if fo is not None and polys_overlap(corners, fo, 1.0):
                return self.reject("house_on_facility")
        for r in self.roads:
            if poly_dist_to_polyline(pts, road_xy(r)) < r["width_m"] / 2 + hr["road_clearance_m"]:
                return self.reject("house_on_road")
        # R2-QA: the path starts at the model's real door (local X door_x on the front edge) and runs straight to the
        # nearest point of the road's centre line; road_point is where it crosses the road edge
        # R3: the path is checked from the front edge out to the road (the yard part, unchanged rules) and drawn on
        # from the plinth / step front at the door (door_inset back, on the levelled site under the eaves)
        door = door_point(corners, dm["door_x"])
        plinth = door_point(corners, dm["door_x"], dm["door_inset"])
        join = nearest_on_polyline(door, xy)
        to_door = door - join
        lane_pt = join + to_door / max(np.linalg.norm(to_door), 1e-9) * hw
        dp = np.linspace(door, lane_pt, 6)
        if np.hypot(*(door - lane_pt)) > hr["door_path_m"][1] + 1e-6:
            return self.reject("door_path_long")
        dz = T.height(dp[:, 0], dp[:, 1])
        run = np.hypot(*np.diff(dp, axis=0).T)
        if run.sum() > 0 and math.degrees(math.atan(np.abs(np.diff(dz)).max() / max(run.max(), 1e-6))) > hr["max_door_path_slope_deg"]:
            return self.reject("door_path_steep")
        for q in [np.array(o["footprint"]) for o in self.houses] + [np.array(f["footprint"]) for f in self.facilities if "footprint" in f]:
            if point_in_poly(dp[:, 0], dp[:, 1], q).any():
                return self.reject("door_path_blocked")
        if not self.in_state(np.vstack([pts, dp])):
            return self.reject("house_outside_state")
        zc = float(T.drawn.z([c[0]], [c[1]])[0])
        base = float(T.drawn.z(dense[:, 0], dense[:, 1]).min())  # lowest point of the DRAWN ground under it: never floats
        self.houses.append({
            "id": f"h{len(self.houses):03d}", "model": model, "role": role,
            "x": round(float(c[0]), 3), "y": round(float(c[1]), 3), "z": math.floor(base * 1000.0) / 1000.0, "z_centre": round(zc, 3),
            "yaw_deg": round(math.degrees(yaw) % 360.0, 3), "scale": round(dm["scale"], 5),
            "footprint": [[round(float(a), 3), round(float(b), 3)] for a, b in corners],
            "door": [round(float(plinth[0]), 3), round(float(plinth[1]), 3), round(float(T.drawn.z([plinth[0]], [plinth[1]])[0]), 3)],
            "door_edge": [round(float(door[0]), 3), round(float(door[1]), 3)],
            "road": road["id"], "road_point": [round(float(lane_pt[0]), 3), round(float(lane_pt[1]), 3)],
            "door_path_m": round(float(np.hypot(*(door - lane_pt))), 3),
            "door_path_eaves_m": round(float(dm["door_inset"]), 3),
            "road_join": [round(float(join[0]), 3), round(float(join[1]), 3)],
            "relief_m": round(float(np.ptp(h)), 3)})
        # P1: the door path runs on to the road's centre line (through the road edge point), so it joins the road
        # in the drawn ground and in the road graph, on any curve; the road is drawn over its last part
        pts_door = np.vstack([plinth, door, join]) if dm["door_inset"] > 1e-6 else np.vstack([door, join])
        self.roads.append(make_road("door", f"door_{self.houses[-1]['id']}", pts_door, T, cfg["roads"], smooth=False))
        return True

    def place_houses(self, anchor):
        st, T, cfg = self.st, self.T, self.cfg
        R = st["settlement_radius_m"]
        g = np.arange(0, T.W, 10.0)
        gx, gy = np.meshgrid(g, g)
        inside = np.hypot(gx - anchor[0], gy - anchor[1]) <= R
        buildable_ha = float((inside & self.buildable(gx, gy)).sum()) * 100.0 / 1e4
        target = int(min(st["house_cap"], math.floor(st["house_density_per_ha"] * buildable_ha + 1e-9)))
        self.house_target = {"buildable_ha": round(buildable_ha, 2), "density_per_ha": st["house_density_per_ha"],
                             "cap": st["house_cap"], "target": target}
        lo, hi = cfg["house_rules"]["door_path_m"]
        manor = st.get("manor")
        if manor:  # the yangban compound first: a tile hall with attached tile houses on a lane
            lanes = [r for r in self.roads if r["class"] == "lane"]
            done = False
            for r in lanes:
                xy = road_xy(r)
                for k in range(len(xy) - 2, 1, -1):
                    for side in (1, -1):
                        if self.try_house(manor["model"], "manor", r, k, side, self.rng.uniform(lo + 2, hi)):
                            done = True
                            break
                    if done:
                        break
                if done:
                    for m, cnt in manor.get("attached", {}).items():
                        placed = 0
                        for kk in range(len(xy) - 2, 1, -1):
                            if placed >= cnt:
                                break
                            for side in (1, -1):
                                if self.try_house(m, "manor_wing", r, kk, side, self.rng.uniform(lo, hi)):
                                    placed += 1
                                    break
                    break
        # shop rows: along the main road next to the market / landing (shop-houses facing the road)
        shop_len = st.get("shop_rows_m", 0)
        if shop_len and "shop" in st["mix"]:
            focus = anchor
            for f in self.facilities:
                if f["type"] == "market_square":
                    focus = tuple(np.array(f["polygon"]).mean(axis=0))
                elif f["type"] == "landing":
                    lr = road_xy(next(r for r in self.roads if r["id"] == "landing"))
                    focus = tuple(lr[len(lr) * 2 // 3])
            for r in [x for x in self.roads if x["class"] in ("main", "lane") and x["id"] in ("main", "landing")]:
                xy = road_xy(r)
                d = np.hypot(xy[:, 0] - focus[0], xy[:, 1] - focus[1])
                shop_cap = int(math.floor(target * st.get("shop_share_max", 1.0) + 1e-9))
                for k in np.flatnonzero(d <= shop_len):
                    if len(self.houses) >= target or sum(h["role"] == "shop" for h in self.houses) >= shop_cap:
                        break
                    if k % 3:
                        continue
                    for side in (1, -1):
                        if sum(h["role"] == "shop" for h in self.houses) < shop_cap:
                            self.try_house(weighted_choice(self.rng, st["mix"]["shop"]), "shop", r, int(k), side, lo)
        # dwellings: stepped along every road through the settlement
        roads = [r for r in self.roads if r["class"] in ("main", "lane", "farm")]
        cand = []
        for r in roads:
            xy = road_xy(r)
            for k in range(1, len(xy) - 1):
                if np.hypot(xy[k, 0] - anchor[0], xy[k, 1] - anchor[1]) <= R:
                    cand.append((r, k))
        order = self.rng.permutation(len(cand))
        for i in order:
            if len(self.houses) >= target:
                break
            r, k = cand[int(i)]
            side = 1 if self.rng.uniform() < 0.5 else -1
            model = weighted_choice(self.rng, st["mix"]["dwelling"])
            if not self.try_house(model, "dwelling", r, k, side, self.rng.uniform(lo, hi)):
                self.try_house(model, "dwelling", r, k, -side, self.rng.uniform(lo, hi))

    # fields ----------------------------------------------------------------
    def _field_reject(self, why: str):
        self.reject(why)
        return None

    def _field_check(self, corners: np.ndarray, want_paddy: bool, fr: dict):
        """(kind, heights, access distance) if the plot fits, else None. Kind: paddy where asked and the plot is
        flat enough, else dry where the dry-field limits hold."""
        T, cfg = self.T, self.cfg
        pts = sample_poly(corners, 6)
        if not ((pts > 5).all() and (pts < T.W - 5).all()):
            return self._field_reject("field_window")
        if T.field("water", pts[:, 0], pts[:, 1]).any() or (T.field("sea_m", pts[:, 0], pts[:, 1]) < fr["min_sea_distance_m"]).any():
            return self._field_reject("field_sea")
        if (T.field("stream_m", pts[:, 0], pts[:, 1]) < cfg["drainage"]["field_buffer_m"]).any():
            return self._field_reject("field_drainage")
        h = T.height(pts[:, 0], pts[:, 1])
        sl = T.field("slope", pts[:, 0], pts[:, 1])
        if (want_paddy and sl.mean() <= fr["paddy_max_slope_deg"] and sl.max() <= fr["paddy_max_slope_peak_deg"]
                and np.ptp(h) <= fr["paddy_max_relief_m"]):
            kind = "paddy"
        elif sl.max() <= fr["dry_max_slope_deg"] and np.ptp(h) <= fr["dry_max_relief_m"]:
            kind = "dry"
        else:
            return self._field_reject("field_too_steep")
        lo, hi = pts.min(axis=0), pts.max(axis=0)

        def near(bb, m):
            return not (bb[0] > hi[0] + m or bb[2] < lo[0] - m or bb[1] > hi[1] + m or bb[3] < lo[1] - m)

        for o, bb in zip(self.houses, self._house_bb):
            if near(bb, fr["house_gap_m"] * 2) and polys_overlap(corners, np.array(o["footprint"]), fr["house_gap_m"] * 2):
                return self._field_reject("field_house_gap")
        for o, bb in zip(self.fields, self._field_bb):
            if near(bb, fr["bund_gap_m"] * 2) and polys_overlap(corners, np.array(o["polygon"]), fr["bund_gap_m"] * 2):
                return self._field_reject("field_field_gap")
        if any(facility_outline(f) is not None and polys_overlap(corners, facility_outline(f), 2.0) for f in self.facilities):
            return self._field_reject("field_facility")
        for r, bb, xy in self._road_bb:
            if near(bb, r["width_m"] / 2 + 1.0) and poly_dist_to_polyline(pts, xy) < r["width_m"] / 2 + 0.8:
                return self._field_reject("field_road")
        dmin = min(poly_dist_to_polyline(pts, xy) for r, bb, xy in self._road_bb if r["class"] in ("main", "lane", "farm"))
        if dmin > fr["access_m"]:
            return self._field_reject("field_no_access")
        dp = T.drawn.poly_points(corners, 1.0, 1.0)
        if T.drawn.on_stream(dp[:, 0], dp[:, 1]):
            return self._field_reject("field_drawn_stream")
        if not self.in_state(pts):
            return self._field_reject("field_outside_state")
        return kind, h, dmin

    def place_fields(self, anchor):
        """P1: fields in rows along both sides of every main road, lane and farm track, growing outward from the
        point of each road nearest the village. A column is up to row_tiers_max plots deep (its long side along the
        road, road_setback_m clear of the road edge); neighbours keep 2 x bund_gap_m between them, so paddies on
        flat low ground join into blocks split only by bunds. Fields are a ground layer (no crop models)."""
        st, T, cfg = self.st, self.T, self.cfg
        fr = cfg["field_rules"]
        target_m2 = st["field_target_ha"] * 1e4
        area = {"paddy": 0.0, "dry": 0.0}
        want = {"paddy": target_m2 * st["paddy_share"], "dry": target_m2 * (1 - st["paddy_share"])}
        (wlo, whi), (dlo, dhi) = st["field_size_m"]
        (plo, phi), (qlo, qhi) = fr["paddy_size_m"]
        gap = fr["bund_gap_m"] * 2
        land = ~T.field("water", *np.meshgrid(*(np.arange(0, T.W, 8.0),) * 2))
        lowland = np.quantile(T.height(*np.meshgrid(*(np.arange(0, T.W, 8.0),) * 2))[land], fr["paddy_lowland_quantile"])

        def bbox(p):
            p = np.asarray(p, dtype=np.float64)
            return (float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))

        self._house_bb = [bbox(h["footprint"]) for h in self.houses]
        self._field_bb = []
        self._road_bb = [(r, bbox(road_xy(r)), road_xy(r)) for r in self.roads]
        access = [r for r in self.roads if r["class"] in ("main", "lane", "farm")]
        walks = []
        for r in access:
            xy = road_xy(r)
            seg = np.hypot(*np.diff(xy, axis=0).T)
            s = np.concatenate([[0.0], np.cumsum(seg)])
            if s[-1] < 12.0:
                continue
            k0 = int(np.argmin(np.hypot(xy[:, 0] - anchor[0], xy[:, 1] - anchor[1])))
            for side in (1, -1):
                for dr in (1, -1):
                    t0 = float(s[k0]) + dr * gap / 2
                    t0 = max(t0, 3.0) if dr > 0 else min(t0, float(s[-1]) - 3.0)  # a road that starts at the village
                    walks.append({"r": r, "xy": xy, "s": s, "side": side, "dir": dr, "t": t0})

        def at(w, t):
            xy, s = w["xy"], w["s"]
            t = float(np.clip(t, 0.0, s[-1]))
            i = int(np.clip(np.searchsorted(s, t, side="right") - 1, 0, len(xy) - 2))
            f = (t - s[i]) / max(s[i + 1] - s[i], 1e-9)
            return xy[i] + (xy[i + 1] - xy[i]) * f

        def tangent(w, t):
            u = at(w, t + 6.0) - at(w, t - 6.0)
            return u / max(np.linalg.norm(u), 1e-9)

        def ground_wants_paddy(x, y):
            xc, yc = np.array([x]), np.array([y])
            low = float(T.height(xc, yc)[0]) <= lowland or float(T.field("wet_m", xc, yc)[0]) < fr["paddy_wet_m"]
            return low and float(T.field("slope", xc, yc)[0]) <= fr["paddy_max_slope_deg"]

        stats = {"columns": 0, "tiers": {}, "by_road_class": {}}
        tiers_max, step = int(fr["row_tiers_max"]), float(fr["row_step_m"])
        setback = float(fr["road_setback_m"])
        live = list(range(len(walks)))
        while live and not (area["paddy"] >= want["paddy"] and area["dry"] >= want["dry"]):
            nxt = []
            for wi in live:
                w = walks[wi]
                r, side, dr = w["r"], w["side"], w["dir"]
                L = float(w["s"][-1])
                hw = r["width_m"] / 2
                if not (3.0 <= w["t"] <= L - 3.0):
                    continue
                if area["paddy"] >= want["paddy"] and area["dry"] >= want["dry"]:
                    break
                placed = 0
                width = None
                off = hw + setback
                for tier in range(tiers_max):
                    if off > fr["access_m"]:
                        break
                    for attempt in range(2):
                        if width is None:
                            p0 = at(w, w["t"] + dr * 10.0)
                            u0 = tangent(w, w["t"] + dr * 10.0)
                            n0 = np.array([-u0[1], u0[0]]) * side
                            pc = p0 + n0 * (off + 10.0)
                            paddy_here = ground_wants_paddy(pc[0], pc[1]) and area["paddy"] < want["paddy"]
                            fw = self.rng.uniform(plo, phi) if paddy_here else self.rng.uniform(wlo, whi)
                            if attempt:
                                fw = max(plo if paddy_here else wlo, fw * 0.6)
                            if w["t"] + dr * fw > L - 2.0 or w["t"] + dr * fw < 2.0:
                                break
                            col_w = fw
                        else:
                            col_w = width
                        tc = w["t"] + dr * col_w / 2
                        p, u = at(w, tc), tangent(w, tc)
                        n = np.array([-u[1], u[0]]) * side
                        probe = p + n * (off + 8.0)
                        want_paddy = ground_wants_paddy(probe[0], probe[1]) and area["paddy"] < want["paddy"]
                        d = self.rng.uniform(qlo, qhi) if want_paddy else self.rng.uniform(dlo, dhi)
                        c = p + n * (off + d / 2)
                        yaw = math.atan2(u[0], u[1])
                        corners = obb_corners(c[0], c[1], yaw, d / 2, col_w / 2, col_w / 2)
                        res = self._field_check(corners, want_paddy, fr)
                        if res is not None and area[res[0]] >= want[res[0]]:
                            res = None
                        if res is not None:
                            kind, h, dmin = res
                            self.fields.append({"id": f"f{len(self.fields):03d}", "type": kind,
                                                "polygon": [[round(float(a), 3), round(float(b), 3)] for a, b in corners],
                                                "z": round(float(h.min()), 3), "area_m2": round(col_w * d, 1),
                                                "access_m": round(float(dmin), 2), "road": r["id"], "tier": tier + 1})
                            self._field_bb.append(bbox(corners))
                            area[kind] += col_w * d
                            width = col_w
                            placed += 1
                            stats["tiers"][str(tier + 1)] = stats["tiers"].get(str(tier + 1), 0) + 1
                            stats["by_road_class"][r["class"]] = stats["by_road_class"].get(r["class"], 0) + 1
                            off += d + gap + 0.02  # (a hair over the bund gap: rounding to mm never brings plots closer)
                            break
                        if width is not None or tier > 0:
                            break
                    if placed <= tier:
                        break
                if placed:
                    stats["columns"] += 1
                    w["t"] += dr * (width + gap + 0.02)
                else:
                    w["t"] += dr * step
                nxt.append(wi)
            live = nxt
        self.field_area = {k: round(v / 1e4, 3) for k, v in area.items()}
        self.field_want = {k: round(v / 1e4, 3) for k, v in want.items()}
        self.field_layout = stats

    # R2-QA site grading -----------------------------------------------------
    def site_objects(self) -> list[dict]:
        """R3: everything built on a levelled site: the houses, then the general building facilities (a facility with
        a floor `footprint` and a door). Ground-only yards (the market square, the landing) keep the old ground."""
        return self.houses + [f for f in self.facilities if f.get("footprint")]

    def _site_landing(self, h: dict) -> np.ndarray:
        sg = self.cfg["site_grading"]
        return entrance_landing(np.array(h["footprint"]), np.array(h["door"][:2]), float(sg.get("entrance_width_m", 1.2)),
                                float(sg.get("entrance_landing_m", sg["site_margin_m"])))

    def _site_cells(self, h: dict) -> set:
        """Cells levelled for a site: the floor (footprint, steps included) grown by site_margin_m, and (R3) the
        entrance landing in front of its door."""
        sg = self.cfg["site_grading"]
        key = (tuple(map(tuple, h["footprint"])), tuple(h["door"][:2]))
        cache = self.__dict__.setdefault("_site_cache", {})
        if key not in cache:
            D = self.T.drawn
            cache[key] = D.cells(site_polygon(h["footprint"], sg["site_margin_m"])) | D.cells(self._site_landing(h))
        return cache[key]

    def _protected_vertices(self, skip_fields: bool = False) -> tuple[set, set]:
        """Grid points grading never changes: (terrain) the drawn water / stream grid points and one cell around
        them (shore and banks) and the corners of facility cells; (fields) the corners of every field cell."""
        D = self.T.drawn
        wet = D.water | D.stream
        n = wet.shape[0]
        grow = wet.copy()
        grow[1:, :] |= wet[:-1, :]
        grow[:-1, :] |= wet[1:, :]
        grow[:, 1:] |= wet[:, :-1]
        grow[:, :-1] |= wet[:, 1:]
        grow[1:, 1:] |= wet[:-1, :-1]
        grow[:-1, :-1] |= wet[1:, 1:]
        grow[1:, :-1] |= wet[:-1, 1:]
        grow[:-1, 1:] |= wet[1:, :-1]
        terrain = {(int(i), int(j)) for i, j in zip(*np.nonzero(grow))}
        for f in self.facilities:
            if "polygon" in f:
                terrain |= cell_vertices(D.cells(np.array(f["polygon"])))
        fields = set()
        if not skip_fields:
            for f in self.fields:
                fields |= cell_vertices(D.cells(np.array(f["polygon"])))
        return terrain, {v for v in fields if 0 <= v[0] < n and 0 <= v[1] < n}

    def _site_groups(self) -> list[dict]:
        """Sites (site_objects: houses, then building facilities) whose cells share grid points form one terrace
        (union-find in that order). Each group: sites (indices into site_objects), pad grid points, level H = mean
        natural height of its pad points, cut / fill."""
        D = self.T.drawn
        nat_h = D.heights_natural
        pads = [cell_vertices(self._site_cells(h)) for h in self.site_objects()]
        parent = list(range(len(pads)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        owner: dict = {}
        for i, p in enumerate(pads):
            for v in sorted(p):
                if v in owner:
                    ra, rb = find(owner[v]), find(i)
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
                else:
                    owner[v] = i
        # terraces whose pads touch (8 neighbours) with a level difference steeper than max_blend_slope_deg have no
        # room for a band between them: they become one terrace
        sg = self.cfg["site_grading"]
        lim = math.tan(math.radians(sg["max_blend_slope_deg"]))
        for _ in range(len(pads)):
            roots = sorted({find(i) for i in range(len(pads))})
            vs_of = {r: set().union(*[pads[i] for i in range(len(pads)) if find(i) == r]) for r in roots}
            h_of = {}
            for r, vs in vs_of.items():
                vv = sorted(vs)
                h_of[r] = float(nat_h[[v[0] for v in vv], [v[1] for v in vv]].astype(np.float64).mean())
            merged = False
            for x in roots:
                grown = {(i + a, j + b) for i, j in vs_of[x] for a in (-1, 0, 1) for b in (-1, 0, 1)}
                for y in roots:
                    if y <= x or not (grown & vs_of[y]):
                        continue
                    if abs(h_of[x] - h_of[y]) > lim * D.step:
                        parent[y] = x
                        merged = True
                        break
                if merged:
                    break
            if not merged:
                break
        groups: dict[int, dict] = {}
        for i in range(len(pads)):
            g = groups.setdefault(find(i), {"sites": [], "verts": set()})
            g["sites"].append(i)
            g["verts"] |= pads[i]
        out = []
        for _, g in sorted(groups.items()):
            vs = sorted(g["verts"])
            ii = np.array([v[0] for v in vs])
            jj = np.array([v[1] for v in vs])
            hn = nat_h[ii, jj].astype(np.float64)
            H = float(np.float32(hn.mean()))
            out.append({"sites": g["sites"], "verts": vs, "ii": ii, "jj": jj, "H": H,
                        "cut": float((hn - H).max()), "fill": float((H - hn).max()), "pads": [pads[k] for k in g["sites"]]})
        return out

    def _site_fits(self, k_site: int, put, take, avoid: set, field_v: set, band_check: bool) -> bool:
        """With a candidate put in place (put() / take() insert and remove it; it is site k_site), the terraces are
        re-formed (shared or steeply touching pads merge): its terrace must keep within the cut / fill limit, meet no
        protected grid point too steeply and (band_check) have no graded band triangle steeper than
        max_blend_slope_deg."""
        sg = self.cfg["site_grading"]
        D = self.T.drawn
        put()
        try:
            groups = self._site_groups()
        finally:
            take()
        g = next(x for x in groups if k_site in x["sites"])
        if max(g["cut"], g["fill"]) > sg["max_cut_fill_m"] + 1e-6:
            return False
        pad_all = set().union(*[set(x["verts"]) for x in groups])
        if steep_contacts(set(g["verts"]), g["H"], D.heights_natural, avoid | field_v, pad_all, D.step,
                          sg["max_blend_slope_deg"]):
            return False
        if not band_check:
            return True
        keep = self.site_groups
        self.site_groups = groups
        try:
            prot = avoid | field_v
            pv = np.array(sorted(prot)) if prot else np.zeros((0, 2), int)
            graded, owner, _ = self._grade([float(sg["blend_m"])] * len(groups), pad_all, prot, pv)
        finally:
            self.site_groups = keep
        gi = groups.index(g)
        viol = grading_tri_slopes(graded, D.heights_natural, D.step, sg["max_blend_slope_deg"])
        for k, i, j in zip(*np.nonzero(viol)):
            tri = ((i, j), (i + 1, j), (i, j + 1)) if k == 0 else ((i, j + 1), (i + 1, j), (i + 1, j + 1))
            if any(owner[v] == gi for v in tri):
                return False
        return True

    def _relocate_house(self, idx: int, avoid: set, why: str, band_check: bool = False) -> bool:
        """R2-QA: move house idx along its own road to the first spot (nearest first, both sides, three door
        distances) whose site fits the grading limits and keeps clear of fields; else drop it. Deterministic (no
        rng); the id, model and role stay."""
        fr = self.cfg["field_rules"]
        old = self.houses[idx]
        door_id = f"door_{old['id']}"
        old_door = next(r for r in self.roads if r["id"] == door_id)
        self.houses.pop(idx)
        self.roads.remove(old_door)
        road = next(r for r in self.roads if r["id"] == old["road"])
        xy = road_xy(road)
        k0 = int(np.argmin(np.hypot(xy[:, 0] - old["x"], xy[:, 1] - old["y"])))
        lo, hi = self.cfg["house_rules"]["door_path_m"]
        saved = dict(self.rejects)
        placed = None
        _, field_v = self._protected_vertices()
        for dk in range(1, 13):
            for k in (k0 - dk, k0 + dk):
                if not 1 <= k <= len(xy) - 2:
                    continue
                for side in (1, -1):
                    for dl in (lo, (lo + hi) / 2, hi):
                        if not self.try_house(old["model"], old["role"], road, k, side, dl):
                            continue
                        h = self.houses.pop()
                        door = self.roads.pop()
                        fp = np.array(h["footprint"])
                        clear = all(not polys_overlap(fp, np.array(f["polygon"]), fr["house_gap_m"] * 2) for f in self.fields)
                        pad = cell_vertices(self._site_cells(h))
                        same = math.hypot(h["x"] - old["x"], h["y"] - old["y"]) < 0.5
                        if clear and not same and not (pad & avoid) and not (pad & field_v) and \
                                self._site_fits(idx, lambda: self.houses.insert(idx, h), lambda: self.houses.pop(idx),
                                                avoid, field_v, band_check):
                            placed = (h, door)
                            break
                    if placed:
                        break
                if placed:
                    break
            if placed:
                break
        self.rejects = saved
        rec = {"id": old["id"], "reason": why, "from": [old["x"], old["y"]]}
        if placed:
            h, door = placed
            h["id"] = old["id"]
            door["id"] = door_id
            self.houses.insert(idx, h)
            self.roads.append(door)
            rec.update({"action": "moved", "to": [h["x"], h["y"]]})
        else:
            rec["action"] = "dropped"
            self.reject("house_site_grading_dropped")
        self.site_moves.append(rec)
        return placed is not None

    # R3: general building facilities ------------------------------------------
    def building_facility(self, spec: dict, x: float, y: float) -> dict | None:
        """R3: a general building facility at (x, y): spec has id, type, label, yaw_deg, width_m, depth_m and
        optionally door_local_x_m (door on the front edge, local +X; default the middle) and model. Returns the
        facility (floor footprint, door, natural z) or None (with a reject reason) where it cannot stand: window
        margin, water or the shore, a stream (DEM or drawn), a house, a road, another facility or a field, the
        state border."""
        T, hr, fr = self.T, self.cfg["house_rules"], self.cfg["field_rules"]
        yaw = math.radians(float(spec["yaw_deg"]))
        hx, hz = float(spec["width_m"]) / 2, float(spec["depth_m"]) / 2
        corners = obb_corners(x, y, yaw, hx, hz, hz)
        door = door_point(corners, float(spec.get("door_local_x_m", 0.0)))
        land = entrance_landing(corners, door, float(self.cfg["site_grading"].get("entrance_width_m", 1.2)),
                                float(self.cfg["site_grading"].get("entrance_landing_m", self.cfg["site_grading"]["site_margin_m"])))
        pts = np.vstack([sample_poly(corners, 5), sample_poly(land, 3)])
        m = hr["window_margin_m"]
        if not ((pts > m).all() and (pts < T.W - m).all()):
            return self._no_facility("facility_window_margin")
        if T.field("water", pts[:, 0], pts[:, 1]).any() or (T.field("sea_m", pts[:, 0], pts[:, 1]) < hr["min_sea_distance_m"]).any():
            return self._no_facility("facility_sea")
        if (T.field("stream_m", pts[:, 0], pts[:, 1]) < self.cfg["drainage"]["house_buffer_m"]).any():
            return self._no_facility("facility_drainage")
        dense = np.vstack([T.drawn.poly_points(corners), T.drawn.poly_points(land)])
        if T.drawn.on_stream(dense[:, 0], dense[:, 1]) or T.drawn.on_sea(dense[:, 0], dense[:, 1]):
            return self._no_facility("facility_on_drawn_water")
        for o in self.houses:
            if polys_overlap(corners, np.array(o["footprint"]), hr["min_wall_gap_m"]) or polys_overlap(land, np.array(o["footprint"]), 0.5):
                return self._no_facility("facility_on_house")
        for f in self.facilities:
            fo = facility_outline(f)
            if f.get("id") != spec["id"] and fo is not None and polys_overlap(corners, fo, 1.0):
                return self._no_facility("facility_on_facility")
        for f in self.fields:
            if polys_overlap(corners, np.array(f["polygon"]), fr["house_gap_m"] * 2) or polys_overlap(land, np.array(f["polygon"]), 0.5):
                return self._no_facility("facility_on_field")
        for r in self.roads:
            if poly_dist_to_polyline(sample_poly(corners, 5), road_xy(r)) < r["width_m"] / 2 + hr["road_clearance_m"]:
                return self._no_facility("facility_on_road")
        if not self.in_state(pts):
            return self._no_facility("facility_outside_state")
        base = float(T.drawn.z(dense[:, 0], dense[:, 1]).min())
        fac = {"id": spec["id"], "type": spec["type"], "label": spec.get("label", spec["type"]), "kind": "building",
               "x": round(float(x), 3), "y": round(float(y), 3), "z": math.floor(base * 1000.0) / 1000.0,
               "yaw_deg": round(float(spec["yaw_deg"]) % 360.0, 3), "width_m": float(spec["width_m"]),
               "depth_m": float(spec["depth_m"]), "door_local_x_m": float(spec.get("door_local_x_m", 0.0)),
               "footprint": [[round(float(a), 3), round(float(b), 3)] for a, b in corners],
               "door": [round(float(door[0]), 3), round(float(door[1]), 3), round(float(T.drawn.z([door[0]], [door[1]])[0]), 3)]}
        if spec.get("model"):
            fac["model"] = spec["model"]
        return fac

    def _no_facility(self, why: str) -> None:
        self.reject(why)
        return None

    def add_building_facility(self, spec: dict) -> bool:
        fac = self.building_facility(spec, float(spec["x"]), float(spec["y"]))
        if fac is None:
            return False
        self.facilities.append(fac)
        return True

    def _relocate_facility(self, k_site: int, avoid: set, why: str, band_check: bool = False) -> bool:
        """R3: move building facility (site index k_site) to the nearest spot around it (2 m rings out to 16 m, eight
        directions in its own frame, no rng, the same yaw) whose site fits the grading limits; else drop it."""
        p = self.facilities.index(self.site_objects()[k_site])
        old = self.facilities.pop(p)
        _, field_v = self._protected_vertices()
        saved = dict(self.rejects)
        yaw = math.radians(old["yaw_deg"])
        fx, fy = math.sin(yaw), math.cos(yaw)
        rx, ry = fy, -fx
        placed = None
        for dist in range(2, 17, 2):
            for a, b in ((1, 0), (-1, 0), (0, -1), (1, -1), (-1, -1), (0, 1), (1, 1), (-1, 1)):
                n = math.hypot(a, b)
                x = old["x"] + (rx * a + fx * b) / n * dist
                y = old["y"] + (ry * a + fy * b) / n * dist
                cand = self.building_facility(old, x, y)
                if cand is None:
                    continue
                pad = cell_vertices(self._site_cells(cand))
                if pad & avoid or pad & field_v:
                    continue
                if self._site_fits(k_site, lambda: self.facilities.insert(p, cand), lambda: self.facilities.pop(p),
                                   avoid, field_v, band_check):
                    placed = cand
                    break
            if placed:
                break
        self.rejects = saved
        rec = {"id": old["id"], "kind": "facility", "reason": why, "from": [old["x"], old["y"]]}
        if placed:
            self.facilities.insert(p, placed)
            rec.update({"action": "moved", "to": [placed["x"], placed["y"]]})
        else:
            rec["action"] = "dropped"
            self.reject("facility_site_grading_dropped")
        self.site_moves.append(rec)
        return placed is not None

    def _relocate_site(self, k_site: int, avoid: set, why: str, band_check: bool = False) -> bool:
        if k_site < len(self.houses):
            return self._relocate_house(k_site, avoid, why, band_check)
        return self._relocate_facility(k_site, avoid, why, band_check)

    def _drop_site(self, k_site: int, why: str) -> None:
        if k_site < len(self.houses):
            old = self.houses.pop(k_site)
            self.roads = [r for r in self.roads if r["id"] != f"door_{old['id']}"]
            self.reject("house_site_grading_dropped")
            rec = {"id": old["id"]}
        else:
            old = self.site_objects()[k_site]
            self.facilities.remove(old)
            self.reject("facility_site_grading_dropped")
            rec = {"id": old["id"], "kind": "facility"}
        rec.update({"reason": why, "from": [old["x"], old["y"]], "action": "dropped"})
        self.site_moves.append(rec)

    def _farthest_site(self, g: dict) -> int:
        """The site of terrace g whose own pad lies farthest from the terrace level."""
        D = self.T.drawn
        dev = []
        for k in range(len(g["sites"])):
            vs = sorted(g["pads"][k])
            hn = D.heights_natural[[v[0] for v in vs], [v[1] for v in vs]]
            dev.append(float(np.abs(hn - g["H"]).max()))
        return g["sites"][int(np.argmax(dev))]

    def grade_sites(self) -> None:
        """R2-QA: plan the pads, fit the fields, grade; a field the graded band still meets too steeply (a drawn
        triangle over max_blend_slope_deg touching it) is fitted again away from that grid point (up to 3 rounds).
        R3: the sites are the houses and the general building facilities (site_objects)."""
        D = self.T.drawn
        sg = self.cfg["site_grading"]
        extra: set = set()
        self.site_moves = []
        tried: set = set()
        for _ in range(8):
            if hasattr(D, "heights_natural"):
                D.heights = D.heights_natural.copy()
            self.plan_sites()
            self.repair_fields(extra)
            self.apply_grading()
            terrain, fields = self._protected_vertices()
            viol = grading_tri_slopes(D.heights, D.heights_natural, D.step, sg["max_blend_slope_deg"])
            new, steep_groups = set(), set()
            for k, i, j in zip(*np.nonzero(viol)):
                tri = ((i, j), (i + 1, j), (i, j + 1)) if k == 0 else ((i, j + 1), (i + 1, j), (i + 1, j + 1))
                fv = {(int(a), int(b)) for a, b in tri if (int(a), int(b)) in fields}
                new |= fv
                if not fv:
                    steep_groups |= {int(self.site_owner[v]) for v in tri if self.site_owner[v] >= 0}
            if new - extra:
                extra |= new
                continue
            # a band still too steep away from fields: the site cuts / fills too much for its slope there; the
            # site of that terrace farthest from its level moves (with the band checked), once per site
            moved = False
            for gi in sorted(steep_groups):
                hi_ = self._farthest_site(self.site_groups[gi])
                hid = self.site_objects()[hi_]["id"]
                if hid in tried:
                    continue
                tried.add(hid)
                D.heights = D.heights_natural.copy()
                self._relocate_site(hi_, terrain, "site_band_too_steep", band_check=True)
                moved = True  # moved or dropped: grade again
                break
            if not moved:
                break
        else:
            raise RuntimeError(f"{self.st['id']}: site grading did not settle")

    def plan_sites(self) -> None:
        """R2-QA: pad grid points per terrace; sites that need too much cut / fill or would level the shore,
        a stream bank or a facility yard move (houses along their road, R3 building facilities around their spot)
        or are dropped."""
        D = self.T.drawn
        sg = self.cfg["site_grading"]
        if not hasattr(D, "heights_natural"):
            D.heights_natural = D.heights.copy()
        self.__dict__.setdefault("site_moves", [])
        terrain, _ = self._protected_vertices(skip_fields=True)
        for _ in range(4 * max(1, len(self.site_objects()))):
            groups = self._site_groups()
            bad = None
            for g in groups:
                pad_all = set().union(*[set(x["verts"]) for x in groups])
                for k, hi_ in enumerate(g["sites"]):
                    if g["pads"][k] & terrain or steep_contacts(g["pads"][k], g["H"], D.heights_natural, terrain, pad_all,
                                                                 D.step, sg["max_blend_slope_deg"]):
                        bad = (hi_, "site_on_shore_stream_or_facility")
                        break
                if bad:
                    break
                if max(g["cut"], g["fill"]) > sg["max_cut_fill_m"] + 1e-6:
                    bad = (self._farthest_site(g), "site_cut_fill_over_limit")
                    break
            if bad is None:
                break
            hid = self.site_objects()[bad[0]]["id"]
            if sum(m["id"] == hid for m in self.site_moves) >= 2:  # no endless shuffling: a third time it is dropped
                self._drop_site(bad[0], bad[1])
            else:
                self._relocate_site(bad[0], terrain, bad[1])
        self.site_groups = self._site_groups()

    def _grade(self, blends: list, pad_all: set, protected: set, pv: np.ndarray):
        """The graded grid for per-terrace band widths: (heights, owner terrace per grid point or -1, band mask).

        The band is every grid point within its terrace's width of the pad that is neither pad nor protected. The
        height change over it is harmonic (each band point the mean of its 4 neighbours): fixed at H - natural on
        the pads and 0 on everything outside the band (protected points included), so the change fades evenly
        from the pad to the natural ground with no fold at the band's edge, and bands of neighbouring terraces
        join smoothly."""
        D = self.T.drawn
        nat = D.heights_natural.astype(np.float64)
        n = nat.shape[0]
        off = np.zeros_like(nat)
        owner = np.full(nat.shape, -1, dtype=np.int64)
        best_d = np.full(nat.shape, np.inf)
        is_pad = np.zeros(nat.shape, dtype=bool)
        for gi, g in enumerate(self.site_groups):
            off[g["ii"], g["jj"]] = g["H"] - nat[g["ii"], g["jj"]]
            owner[g["ii"], g["jj"]] = gi
            is_pad[g["ii"], g["jj"]] = True
        band = np.zeros(nat.shape, dtype=bool)
        prot = np.zeros(nat.shape, dtype=bool)
        if len(pv):
            prot[pv[:, 0], pv[:, 1]] = True
        for gi, g in enumerate(self.site_groups):
            r = int(math.ceil(blends[gi] / D.step))
            i0, i1 = max(1, g["ii"].min() - r), min(n - 2, g["ii"].max() + r)
            j0, j1 = max(1, g["jj"].min() - r), min(n - 2, g["jj"].max() + r)
            bi, bj = np.mgrid[i0:i1 + 1, j0:j1 + 1]
            d = np.sqrt(((bi.ravel()[:, None] - g["ii"][None, :]) ** 2
                         + (bj.ravel()[:, None] - g["jj"][None, :]) ** 2).min(axis=1)).reshape(bi.shape) * D.step
            inside = (d <= blends[gi] + 1e-9) & ~is_pad[i0:i1 + 1, j0:j1 + 1] & ~prot[i0:i1 + 1, j0:j1 + 1]
            band[i0:i1 + 1, j0:j1 + 1] |= inside
            nearer = inside & (d < best_d[i0:i1 + 1, j0:j1 + 1])
            best_d[i0:i1 + 1, j0:j1 + 1][nearer] = d[nearer]
            owner[i0:i1 + 1, j0:j1 + 1][nearer] = gi
        if band.any():
            ii, jj = np.nonzero(band)
            for _ in range(4000):
                nb = 0.25 * (off[ii - 1, jj] + off[ii + 1, jj] + off[ii, jj - 1] + off[ii, jj + 1])
                # over-relaxed Jacobi (still a fixed point of the harmonic mean)
                delta = nb - off[ii, jj]
                off[ii, jj] += 0.9 * delta
                if float(np.abs(delta).max()) < 1e-6:
                    break
        graded = nat + off
        return graded, owner, band

    def apply_grading(self) -> None:
        """R2-QA: level every terrace to its H, ease the grid points within its blend width back to the natural
        ground (weight 1 - d / blend, shared out by distance where a protected grid point is nearer; the strongest
        terrace wins), never touching protected grid points, then seat houses and their doors on the graded
        drawn surface."""
        D = self.T.drawn
        sg = self.cfg["site_grading"]
        nat_h = D.heights_natural
        terrain, fields = self._protected_vertices()
        protected = terrain | fields
        pad_all: set = set()
        for g in self.site_groups:
            pad_all |= set(g["verts"])
        pv = np.array(sorted(protected)) if protected else np.zeros((0, 2), int)
        blends = [float(sg["blend_m"])] * len(self.site_groups)
        for _ in range(16):
            graded, owner, ring = self._grade(blends, pad_all, protected, pv)
            # a terrace whose blend band is steeper than max_blend_slope_deg (and than nature) widens it in 4 m
            # steps up to blend_max_m; bands pinned by a protected grid point were dealt with in plan / repair
            viol = grading_tri_slopes(graded, nat_h, D.step, sg["max_blend_slope_deg"])
            grow = set()
            for k, i, j in zip(*np.nonzero(viol)):
                tri = ((i, j), (i + 1, j), (i, j + 1)) if k == 0 else ((i, j + 1), (i + 1, j), (i + 1, j + 1))
                for v in tri:
                    if owner[v] >= 0 and blends[owner[v]] + D.step <= sg["blend_max_m"] + 1e-9:
                        grow.add(int(owner[v]))
            if not grow:
                break
            # keep a wider band only where it lowers the number of steep triangles (a band that reaches a field
            # or the shore can make it worse)
            base, kept = int(viol.sum()), False
            for gi in sorted(grow):
                blends[gi] += D.step
                trial = int(grading_tri_slopes(self._grade(blends, pad_all, protected, pv)[0], nat_h, D.step,
                                               sg["max_blend_slope_deg"]).sum())
                if trial < base:
                    base, kept = trial, True
                else:
                    blends[gi] -= D.step
            if not kept:
                break
        graded, owner, ring = self._grade(blends, pad_all, protected, pv)
        self.site_blends = blends
        self.site_owner = owner
        D.heights = graded.astype(np.float32)
        self.grading_ring = int(ring.sum())
        # houses and building facilities stand on their levelled pad; doors on the graded ground
        site_of = {}
        for gi, g in enumerate(self.site_groups):
            for k, hi_ in enumerate(g["sites"]):
                site_of[hi_] = (gi, g, g["pads"][k])
        for i, h in enumerate(self.site_objects()):
            gi, g, pad = site_of[i]
            H = float(D.heights[g["ii"][0], g["jj"][0]])
            vs = sorted(pad)
            hn = nat_h[[v[0] for v in vs], [v[1] for v in vs]].astype(np.float64)
            h["z"] = math.floor(H * 1000.0) / 1000.0
            h["z_centre"] = round(float(D.z([h["x"]], [h["y"]])[0]), 3)
            h["door"][2] = round(float(D.z([h["door"][0]], [h["door"][1]])[0]), 3)
            h["site"] = {"pad_z": round(H, 3), "group": gi, "houses_in_group": len(g["sites"]),
                         "pad_points": len(vs), "cut_max_m": round(max(0.0, float((hn - H).max())), 3),
                         "fill_max_m": round(max(0.0, float((H - hn).max())), 3)}
        changed = np.abs(D.heights.astype(np.float64) - nat_h.astype(np.float64)) > 1e-6
        cuts = [max(g["cut"], 0.0) for g in self.site_groups] or [0.0]
        fills = [max(g["fill"], 0.0) for g in self.site_groups] or [0.0]
        n_fac = len(self.site_objects()) - len(self.houses)
        self.grading = {"sites": len(self.site_objects()), "house_sites": len(self.houses), "facility_sites": n_fac,
                        "terraces": len(self.site_groups),
                        "pad_points": len(pad_all), "ring_points": self.grading_ring,
                        "changed_points": int(changed.sum()),
                        "cut_max_m": round(max(cuts), 3), "fill_max_m": round(max(fills), 3),
                        "moved": [m for m in self.site_moves if m["action"] == "moved"],
                        "dropped": [m for m in self.site_moves if m["action"] == "dropped"],
                        "blend_m_by_terrace": [round(b, 1) for b in self.site_blends],
                        "rule": {k: v for k, v in sg.items() if k != "note"},
                        # R3: the transition contract on the drawn (interpolated) triangles
                        "extent": grading_extent(D, [np.array(g["verts"]) for g in self.site_groups], self.site_blends,
                                                 [np.array(h["footprint"]) for h in self.site_objects()])}

    # R2-QA field repair -----------------------------------------------------
    def _field_frame(self, f: dict):
        """(centre, u along the road, n away from the road, half width along u, depth) of a placed field."""
        p = np.array(f["polygon"], dtype=np.float64)
        c = p.mean(axis=0)
        e1, e2 = p[1] - p[0], p[3] - p[0]
        xy = road_xy(next(r for r in self.roads if r["id"] == f["road"]))
        q = nearest_on_polyline(c, xy)
        k = int(np.argmin(np.hypot(*(xy - q).T)))
        t = xy[min(k + 1, len(xy) - 1)] - xy[max(k - 1, 0)]
        t /= max(np.linalg.norm(t), 1e-9)
        a1, a2 = e1 / np.linalg.norm(e1), e2 / np.linalg.norm(e2)
        if abs(a1 @ t) >= abs(a2 @ t):
            u, nn, half, depth = a1, a2, np.linalg.norm(e1) / 2, np.linalg.norm(e2)
        else:
            u, nn, half, depth = a2, a1, np.linalg.norm(e2) / 2, np.linalg.norm(e1)
        if (c - q) @ nn < 0:
            nn = -nn
        return c, u, nn, half, depth

    def repair_fields(self, extra: set | None = None) -> None:
        """R2-QA: a field whose DRAWN surface (every 0.5 m) breaks its kind's limits, or whose cells would share a
        grid point with a house pad, is narrowed / made shallower (keeping its road-side edge) or shifted a few
        metres along its road, largest fitting plot first; it keeps its id and kind, or is dropped."""
        fr = self.cfg["field_rules"]
        D = self.T.drawn
        pad_all: set = set()
        for g in self.site_groups:
            pad_all |= set(g["verts"])
        # field grid points a levelled pad would meet too steeply (the blend may not ease a field) count as pad
        _, field_v = self._protected_vertices()
        steep: set = set()
        for g in self.site_groups:
            steep |= steep_contacts(set(g["verts"]), g["H"], D.heights_natural, field_v, pad_all, D.step,
                                    self.cfg["site_grading"]["max_blend_slope_deg"])
        pad_all = pad_all | steep | (extra or set())

        def bbox(p):
            p = np.asarray(p, dtype=np.float64)
            return (float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max()))

        self.__dict__.setdefault("qa_repairs", [])
        i = 0
        while i < len(self.fields):
            f = self.fields[i]
            poly = np.array(f["polygon"])
            before = field_surface_faults(D, poly, f["type"], fr)
            conflict = bool(cell_vertices(D.cells(poly)) & pad_all)
            if not before["bad"] and not conflict:
                i += 1
                continue
            c, u, nn, half, depth = self._field_frame(f)
            near = c - nn * depth / 2
            cands = []
            ds = [1.0, 0.85, 0.7, 0.55, 0.4]
            ws = [1.0, 0.85, 0.7, 0.55]
            for sd in ds:
                for sw in ws:
                    for keep in (0.0, -1.0, 1.0):
                        for shift in (0.0, -1.0, 1.0, -2.0, 2.0, -3.0, 3.0):
                            d, hw = depth * sd, half * sw
                            if d < 6.0 - 1e-9 or 2 * hw < 6.0 - 1e-9 or (sd == 1.0 and sw == 1.0 and shift == 0.0):
                                continue
                            if sw == 1.0 and keep != 0.0:
                                continue
                            cu = keep * (half - hw) + shift
                            cc = near + nn * d / 2 + u * cu
                            q = np.array([cc - u * hw - nn * d / 2, cc - u * hw + nn * d / 2,
                                          cc + u * hw + nn * d / 2, cc + u * hw - nn * d / 2])
                            cands.append((-(2 * hw * d), len(cands), q, sd, sw, keep, shift))
            cands.sort(key=lambda z: (z[0], z[1]))
            others_f, others_bb = self.fields[:i] + self.fields[i + 1:], self._field_bb[:i] + self._field_bb[i + 1:]
            all_f, all_bb = self.fields, self._field_bb
            self.fields, self._field_bb = others_f, others_bb
            self._house_bb = [bbox(h["footprint"]) for h in self.houses]
            self._road_bb = [(r, bbox(road_xy(r)), road_xy(r)) for r in self.roads]
            saved = dict(self.rejects)
            got = None
            for area, _, q, sd, sw, keep, shift in cands:
                # same corner order as obb_corners (a convex quad); the checks are order-free
                res = self._field_check(q, f["type"] == "paddy", fr)
                if res is None or res[0] != f["type"]:
                    continue
                if field_surface_faults(D, q, f["type"], fr)["bad"] or (cell_vertices(D.cells(q)) & pad_all):
                    continue
                got = (q, res, -area, sd, sw, keep, shift)
                break
            self.rejects = saved
            self.fields, self._field_bb = all_f, all_bb
            rec = {"id": f["id"], "type": f["type"], "reason": "drawn_surface" if before["bad"] else "house_pad",
                   "before": dict(before, area_m2=f["area_m2"], polygon=f["polygon"])}
            if got is None:
                self.fields.pop(i)
                self._field_bb.pop(i)
                rec["action"] = "dropped"
                self.qa_repairs.append(rec)
                continue
            q, (kind, h, dmin), area, sd, sw, keep, shift = got
            f["polygon"] = [[round(float(a), 3), round(float(b), 3)] for a, b in q]
            f["z"] = round(float(h.min()), 3)
            f["area_m2"] = round(float(area), 1)
            f["access_m"] = round(float(dmin), 2)
            self._field_bb[i] = bbox(q)
            after = field_surface_faults(D, np.array(f["polygon"]), f["type"], fr)
            rec.update({"action": "adjusted", "depth_scale": sd, "width_scale": sw, "keep_side": keep,
                        "shift_along_road_m": shift, "after": dict(after, area_m2=f["area_m2"], polygon=f["polygon"])})
            self.qa_repairs.append(rec)
            i += 1
        area = {"paddy": 0.0, "dry": 0.0}
        for f in self.fields:
            area[f["type"]] += f["area_m2"]
        self.field_area = {k: round(v / 1e4, 3) for k, v in area.items()}

    def hold_berthing(self, kit: dict) -> None:
        """R2-QA: the landing meets the drawn water, but cargo berthing needs a quay / pier, a boat and a land
        unloading place. Placed only if the approved kit holds such models; it holds none, so the berth is held and
        the reasons are recorded (no grading on the water side either)."""
        for f in self.facilities:
            if f["type"] != "landing":
                continue
            need = {"pier_or_quay": ("pier", "quay", "dock", "wharf", "jetty"), "boat": ("boat", "ship", "barge"),
                    "cargo_or_store": ("crate", "cargo", "barrel", "warehouse", "store")}
            have = {k: sorted(m for m in kit["models"] if any(t in m for t in v)) for k, v in need.items()}
            missing = [k for k, v in have.items() if not v]
            f["berthing"] = {
                "status": "not_placed" if missing else "possible",
                "missing_kit_models": missing,
                "reason": ("승인 키트에 선창·잔교(접안 시설), 배, 하역 화물·창고 모델이 없어 실제 접안과 육상 하역 동선을 "
                           "모델로 표현할 수 없음. 나루 길이 물에 닿는 지면 표현만 유지 (새 자산·외부 다운로드 없음)"),
                "land_site_grading": "not_applied (부두 모델 없음: 육상 부지 평탄화 대상 없음)",
                "follow_up": "남은 일로 분리: 승인된 나루 자산(선창·배·화물) 검수 후 실제 접안·육상 하역 동선·경제 연결을 별도 작업으로"}


# ----------------------------------------------------------------------------- nature
def nature(st: dict, T: Terrain, L: Layout, entries: list[dict], seed: int, window: float):
    """tools.m5d_nature_preview.place per group, then removal of anything on houses, roads, fields, facilities."""
    zone = {"id": st["id"], "koppen": st["koppen"]}
    f_sea = T.f
    f_stream = dict(T.f, coast_m=T.wet_m)
    out = []
    stats = {}
    removed = {}
    for grp, f in (("sea", f_sea), ("stream", f_stream), ("land", f_sea)):
        es = [e for e in entries if e["group"] == grp]
        if not es:
            continue
        pl, s = nat.place(zone, es, f, T.px, T.centre, window, nat.seed_of(str(seed), grp))
        v = nat.violations(pl, es, f, T.px, T.centre, window, zone)
        stats[grp] = {"violations": v, "entries": {k: x["placed"] for k, x in s.items()}}
        for row in pl:
            out.append((es[int(row["entry"])]["id"], float(row["x_m"]), float(row["y_m"]), float(row["scale"]), float(row["yaw"])))
    # keep-out: houses (+1 m), road corridors (+0.4 m), fields, facilities, other nature (earlier first)
    keep = []
    house_polys = [np.array(h["footprint"]) for h in L.houses]
    field_polys = [np.array(f["polygon"]) for f in L.fields]
    fac_polys = [facility_outline(f) for f in L.facilities if facility_outline(f) is not None]
    segs = []
    for r in L.roads:
        xy = road_xy(r)
        for i in range(len(xy) - 1):
            segs.append((xy[i, 0], xy[i, 1], xy[i + 1, 0], xy[i + 1, 1], r["width_m"] / 2))
    segs = np.array(segs) if segs else np.zeros((0, 5))
    radius = {e["id"]: e["_r"] for e in entries}
    xs = np.array([o[1] for o in out])
    ys = np.array([o[2] for o in out])
    rad = np.array([radius[o[0]] * o[3] for o in out])
    bad = np.zeros(len(out), dtype=bool)
    why = np.array([""] * len(out), dtype=object)
    # R3: the drawn water (sea mask of the 4 m grid). Only catalog shore_ok entries (salt-marsh / brackish
    # plants, tide-line driftwood) may stand in its shore wash, with their centre on the shore side (mask <=
    # SEA_HALF); everything else keeps its whole disc off the visible water. An object over it moves straight
    # inland (down the mask gradient) to the first spot that satisfies its rule, or is dropped.
    shore_ok = {e["id"]: bool(e.get("shore_ok")) for e in entries}
    shifted = 0
    D = T.drawn
    for i in range(len(out)):
        okf = shore_ok[out[i][0]]
        r6 = rad[i] * 0.6

        def fits(x, y):
            if okf:
                return float(D.sea_value([x], [y])[0]) <= SEA_HALF
            return not D.on_sea(*disc_points(x, y, r6))

        if fits(xs[i], ys[i]):
            continue
        h = 0.75
        gxv = float(D.sea_value([xs[i] + h], [ys[i]])[0] - D.sea_value([xs[i] - h], [ys[i]])[0])
        gyv = float(D.sea_value([xs[i]], [ys[i] + h])[0] - D.sea_value([xs[i]], [ys[i] - h])[0])
        gn = math.hypot(gxv, gyv)
        moved = False
        if gn > 1e-9:
            ux, uy = -gxv / gn, -gyv / gn  # inland
            for t in np.arange(0.25, SHORE_SHIFT_MAX_M + 1e-9, 0.25):
                x2, y2 = xs[i] + ux * t, ys[i] + uy * t
                if 0 <= x2 <= T.W and 0 <= y2 <= T.W and fits(x2, y2):
                    xs[i], ys[i] = round(float(x2), 3), round(float(y2), 3)
                    moved = True
                    shifted += 1
                    break
        if not moved:
            bad[i] = True
            why[i] = "drawn_water"
    for poly in house_polys:
        c = poly.mean(axis=0)
        near = np.hypot(xs - c[0], ys - c[1]) < 25
        if near.any():
            idx = np.flatnonzero(near)
            # grown polygon test: inside, or closer than the object's radius + 1 m to an edge
            inside = point_in_poly(xs[idx], ys[idx], poly)
            d = np.min([seg_dist(xs[idx], ys[idx], *poly[i], *poly[(i + 1) % 4]) for i in range(4)], axis=0)
            hit = inside | (d < rad[idx] + 1.0)
            bad[idx[hit]] = True
            why[idx[hit]] = "house"
    for polys, tag in ((field_polys, "field"), (fac_polys, "facility")):
        for poly in polys:
            c = poly.mean(axis=0)
            near = np.hypot(xs - c[0], ys - c[1]) < 45
            if near.any():
                idx = np.flatnonzero(near & ~bad)
                inside = point_in_poly(xs[idx], ys[idx], poly)
                d = np.min([seg_dist(xs[idx], ys[idx], *poly[i], *poly[(i + 1) % 4]) for i in range(4)], axis=0)
                hit = inside | (d < rad[idx] * 0.6)
                bad[idx[hit]] = True
                why[idx[hit]] = tag
    for s in segs:
        idx = np.flatnonzero(~bad & (np.abs(xs - s[0]) < 30) & (np.abs(ys - s[1]) < 30))
        if idx.size:
            d = seg_dist(xs[idx], ys[idx], s[0], s[1], s[2], s[3])
            hit = d < s[4] + 0.4 + rad[idx] * 0.5
            bad[idx[hit]] = True
            why[idx[hit]] = "road"
    # the drawn stream: only declared emergent wetland plants (catalog stream_ok) may stand in it
    stream_ok = {e["id"]: bool(e.get("stream_ok")) for e in entries}
    for i in range(len(out)):
        if bad[i] or stream_ok[out[i][0]]:
            continue
        px_, py_ = disc_points(xs[i], ys[i], rad[i] * 0.6)
        if D.on_stream(px_, py_):
            bad[i] = True
            why[i] = "drawn_stream"
    # nature vs nature across groups (same group: the nature tool's own occupancy already separated them)
    grp_of = {e["id"]: e["group"] for e in entries}
    order = [i for i in range(len(out)) if not bad[i]]
    cell = {}
    for i in order:
        key = (int(xs[i] // 8), int(ys[i] // 8))
        clash = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cell.get((key[0] + dx, key[1] + dy), ()):
                    if grp_of[out[j][0]] != grp_of[out[i][0]] and math.hypot(xs[i] - xs[j], ys[i] - ys[j]) < 0.6 * (rad[i] + rad[j]):
                        clash = True
                        break
                if clash:
                    break
            if clash:
                break
        if clash:
            bad[i] = True
            why[i] = "nature_overlap"
            continue
        cell.setdefault(key, []).append(i)
    for i in range(len(out)):
        if bad[i]:
            removed[why[i]] = removed.get(why[i], 0) + 1
        else:
            keep.append(i)
    z = T.drawn.z(xs, ys) if len(out) else np.zeros(0)  # instance origin on the drawn surface
    nat_rows = [{"e": out[i][0], "x": round(xs[i], 3), "y": round(ys[i], 3), "z": round(float(z[i]), 3),
                 "s": round(out[i][3], 4), "yaw": round(out[i][4], 3)} for i in keep]
    return nat_rows, {"groups": stats, "removed_for_layout": removed, "kept": len(nat_rows), "proposed": len(out),
                      "moved_inland_off_drawn_water": shifted}


# ----------------------------------------------------------------------------- road graph
def road_graph(roads: list[dict]) -> dict:
    """P1: which roads reach the main road. Two roads are joined when an end point of one lies on the other
    (within half the sum of their widths of its centre line). Returns the joins and the roads not reached."""
    xy = {r["id"]: road_xy(r) for r in roads}
    w = {r["id"]: float(r["width_m"]) for r in roads}
    ids = [r["id"] for r in roads]
    adj: dict[str, set] = {i: set() for i in ids}
    for a in ids:
        for end in (xy[a][0], xy[a][-1]):
            for b in ids:
                if b == a or len(xy[b]) < 2:
                    continue
                q = xy[b]
                d = float(np.min(seg_dist(np.array([end[0]]), np.array([end[1]]), q[:-1, 0], q[:-1, 1], q[1:, 0], q[1:, 1])))
                if d <= (w[a] + w[b]) / 2 + 0.05:
                    adj[a].add(b)
                    adj[b].add(a)
    seen = {"main"} if "main" in adj else set()
    todo = list(seen)
    while todo:
        for b in sorted(adj[todo.pop()]):
            if b not in seen:
                seen.add(b)
                todo.append(b)
    return {"joins": sum(len(v) for v in adj.values()) // 2, "disconnected": sorted(set(ids) - seen)}


# ----------------------------------------------------------------------------- validation
def validate(scene: dict, T: Terrain, S: StateMap, kit: dict, cfg: dict) -> dict:
    """Independent re-check of the finished layout (every count must be 0)."""
    hr, fr = cfg["house_rules"], cfg["field_rules"]
    code = scene["state"]
    bad = {k: 0 for k in ("houses_outside_state", "houses_in_sea", "houses_on_drainage", "houses_relief", "houses_slope",
                          "house_overlaps", "house_road_overlaps", "house_floating", "door_missing_road", "door_path_long",
                          "door_path_blocked", "door_not_on_front", "fields_outside_state", "fields_in_water",
                          "field_overlaps", "field_house_overlaps", "field_road_overlaps", "fields_without_access",
                          "roads_in_sea", "main_road_steep_segments", "nature_on_house", "nature_on_road",
                          "nature_on_field", "unknown_models", "duplicate_objects",
                          # R2: against what the detail view draws
                          "houses_on_drawn_stream", "house_buried_over_relief",
                          "fields_on_drawn_stream", "facilities_on_drawn_stream", "nature_on_drawn_stream",
                          "nature_off_drawn_surface", "undeclared_stream_crossings", "door_paths_on_drawn_stream",
                          "ford_on_wrong_road_class",
                          # R3: against the drawn water (sea / still water mask) and its shore
                          "houses_on_drawn_water", "fields_on_drawn_water", "facilities_on_drawn_water",
                          "nature_on_drawn_water", "nature_centre_over_drawn_shoreline",
                          "landing_short_of_drawn_water", "landing_run_into_water_long", "roads_on_drawn_water",
                          # P1: road network, door joins, gradients, field kinds
                          "roads_disconnected", "door_path_not_joined", "door_paths_steep", "lane_farm_steep_segments",
                          "fields_too_steep", "field_facility_overlaps", "fields_on_door_paths",
                          # R2-QA: graded house sites, real doors, fields on the drawn surface
                          "house_site_not_level", "house_steps_buried", "door_not_on_site",
                          "grading_cut_fill_over_limit", "grading_outside_sites", "grading_on_protected",
                          "roads_steepened_by_grading", "fields_drawn_surface_over_limit", "grading_blend_too_steep",
                          # R3: plinth-front doors, entrance landings, general building facilities, the transition
                          # contract on the drawn triangles
                          "door_path_gap_to_plinth", "entrance_landing_not_level", "facility_site_not_level",
                          "facility_floating", "facility_buried", "facility_door_not_on_site", "facility_on_field",
                          "facility_on_road", "grading_drawn_beyond_margin")}
    D = T.drawn
    sg = cfg.get("site_grading", {"site_margin_m": 0.5, "blend_m": 8.0, "max_cut_fill_m": 1.0, "level_tol_m": 0.01,
                                  "max_blend_slope_deg": 10.0})
    nat_h = getattr(D, "heights_natural", D.heights)
    door_x = hr.get("door_local_x_m", {})
    door_z = hr.get("door_front_local_z_m", {})
    pad_all: set = set()
    pads_by_group: dict = {}
    roads = {r["id"]: r for r in scene["roads"]}
    for h in scene["houses"]:
        fp = np.array(h["footprint"])
        pts = sample_poly(fp, 5)
        lat, lon = T.latlon(pts[:, 0], pts[:, 1])
        bad["houses_outside_state"] += int(any(s != code for s in S.states(lat, lon)))
        bad["houses_in_sea"] += int(T.field("water", pts[:, 0], pts[:, 1]).any())
        bad["houses_on_drainage"] += int((T.field("stream_m", pts[:, 0], pts[:, 1]) < cfg["drainage"]["house_buffer_m"]).any())
        hh = T.height(pts[:, 0], pts[:, 1])
        bad["houses_relief"] += int(np.ptp(hh) > hr["max_relief_m"] + 1e-6)
        bad["houses_slope"] += int(T.field("slope", np.array([h["x"]]), np.array([h["y"]]))[0] > hr["max_slope_deg"])
        dense = D.poly_points(fp)
        zd = D.z(dense[:, 0], dense[:, 1])
        bad["houses_on_drawn_stream"] += int(D.on_stream(dense[:, 0], dense[:, 1]))
        bad["houses_on_drawn_water"] += int(D.on_sea(dense[:, 0], dense[:, 1]))
        bad["house_floating"] += int(h["z"] > zd.min() + 1e-4)  # against the drawn surface (R1: the DEM)
        bad["house_buried_over_relief"] += int(zd.max() - h["z"] > hr["max_relief_m"] + 0.25)
        if h["model"] not in kit["models"]:
            bad["unknown_models"] += 1
        door_road = roads.get(f"door_{h['id']}")
        target = roads.get(h["road"])
        if door_road is None or target is None:
            bad["door_missing_road"] += 1
        else:
            txy = road_xy(target)
            dd = float(np.min(seg_dist(np.array([h["road_point"][0]]), np.array([h["road_point"][1]]),
                                       txy[:-1, 0], txy[:-1, 1], txy[1:, 0], txy[1:, 1])))
            bad["door_missing_road"] += int(dd > target["width_m"] / 2 + 0.05)
            # P1: the door path ends on the centre line of its road (joined in the road graph and the drawing)
            end = road_xy(door_road)[-1]
            dj = float(np.min(seg_dist(np.array([end[0]]), np.array([end[1]]), txy[:-1, 0], txy[:-1, 1], txy[1:, 0], txy[1:, 1])))
            bad["door_path_not_joined"] += int(dj > 0.05)
            # R2-QA: on the graded DRAWN surface (the ground the path is painted on), every 0.5 m; R3: from the plinth
            # front through the front edge (door_edge) to the road edge
            legs = [np.array(h["door"][:2])] + ([np.array(h["door_edge"])] if "door_edge" in h else []) + [np.array(h["road_point"])]
            for a0, b0 in zip(legs[:-1], legs[1:]):
                nseg = max(2, int(math.ceil(float(np.hypot(*(b0 - a0))) / 0.5)) + 1)
                dpp = np.linspace(a0, b0, nseg)
                dz = D.z(dpp[:, 0], dpp[:, 1])
                runm = float(np.hypot(*(dpp[1] - dpp[0])))
                if runm > 1e-6 and math.degrees(math.atan(np.abs(np.diff(dz)).max() / runm)) > hr["max_door_path_slope_deg"] + 1e-6:
                    bad["door_paths_steep"] += 1
                    break
            # R3: the drawn path starts at the plinth / step front (no gap between the model and its path)
            st0 = road_xy(door_road)[0]
            bad["door_path_gap_to_plinth"] += int(math.hypot(st0[0] - h["door"][0], st0[1] - h["door"][1]) > 0.02)
        bad["door_path_long"] += int(h["door_path_m"] > hr["door_path_m"][1] + 1e-6)
        # the door lies at the model's real door (R2-QA: local X door_x) on the front of its plinth / lowest step
        # (R3: door_front_local_z, rotated and scaled with the house; the front edge for the tile houses)
        km = kit["models"].get(h["model"], {})
        inset = max(0.0, (float(km.get("half_depth_front_m", 0.0))
                          - float(door_z.get(h["model"], km.get("half_depth_front_m", 0.0)))) * float(h["scale"]))
        want = door_point(fp, float(door_x.get(h["model"], 0.0)) * float(h["scale"]), inset)
        bad["door_not_on_front"] += int(math.hypot(want[0] - h["door"][0], want[1] - h["door"][1]) > 0.05)
        # R2-QA: the model stands on a level site: the drawn ground under the whole footprint (steps included) is
        # flat at the model's base, nothing of it above the base (no buried steps), the door on the same level
        bad["house_site_not_level"] += int(float(np.ptp(zd)) > sg["level_tol_m"] + 1e-6)
        bad["house_steps_buried"] += int(float(zd.max()) - h["z"] > 0.02)
        bad["door_not_on_site"] += int(abs(float(D.z([h["door"][0]], [h["door"][1]])[0]) - h["z"]) > 0.02)
        land = entrance_landing(fp, np.array(h["door"][:2]), float(sg.get("entrance_width_m", 1.2)),
                                float(sg.get("entrance_landing_m", sg["site_margin_m"])))
        zl = D.z(*D.poly_points(land, 0.25, 0.25).T)
        bad["entrance_landing_not_level"] += int(float(np.abs(zl - h["z"]).max()) > 0.02 or float(np.ptp(zl)) > sg["level_tol_m"] + 1e-6)
        pad = cell_vertices(D.cells(site_polygon(fp, sg["site_margin_m"])) | D.cells(land))
        pad_all |= pad
        pads_by_group.setdefault(int(h.get("site", {}).get("group", -1)), set()).update(pad)
        vs = sorted(pad)
        hn = nat_h[[v[0] for v in vs], [v[1] for v in vs]].astype(np.float64)
        bad["grading_cut_fill_over_limit"] += int(float(np.abs(hn - h["z"]).max()) > sg["max_cut_fill_m"] + 0.002)
        for r in scene["roads"]:
            if r["id"] == f"door_{h['id']}":
                continue
            if poly_dist_to_polyline(pts, road_xy(r)) < r["width_m"] / 2 + hr["road_clearance_m"] - 1e-6:
                bad["house_road_overlaps"] += 1
                break
    hs = scene["houses"]
    for i in range(len(hs)):
        for j in range(i + 1, len(hs)):
            if math.hypot(hs[i]["x"] - hs[j]["x"], hs[i]["y"] - hs[j]["y"]) < 40 and \
                    polys_overlap(np.array(hs[i]["footprint"]), np.array(hs[j]["footprint"]), hr["min_wall_gap_m"] - 1e-6):
                bad["house_overlaps"] += 1
        door = roads.get(f"door_{hs[i]['id']}")
        if door is not None:
            dp = road_xy(door)
            dp = np.vstack([np.linspace(dp[k], dp[k + 1], 6) for k in range(len(dp) - 1)])
            for j in range(len(hs)):
                if j != i and point_in_poly(dp[:, 0], dp[:, 1], np.array(hs[j]["footprint"])).any():
                    bad["door_path_blocked"] += 1
                    break
    fs = scene["fields"]
    access = [r for r in scene["roads"] if r["class"] in ("main", "lane", "farm")]
    door_roads = [r for r in scene["roads"] if r["class"] == "door"]
    for i, f in enumerate(fs):
        poly = np.array(f["polygon"])
        pts = sample_poly(poly, 6)
        sl = T.field("slope", pts[:, 0], pts[:, 1])
        hh = T.height(pts[:, 0], pts[:, 1])
        if f["type"] == "paddy":
            steep = (sl.mean() > fr["paddy_max_slope_deg"] + 1e-6 or sl.max() > fr["paddy_max_slope_peak_deg"] + 1e-6
                     or np.ptp(hh) > fr["paddy_max_relief_m"] + 1e-6)
        else:
            steep = sl.max() > fr["dry_max_slope_deg"] + 1e-6 or np.ptp(hh) > fr["dry_max_relief_m"] + 1e-6
        bad["fields_too_steep"] += int(steep)
        bad["field_facility_overlaps"] += sum(polys_overlap(poly, np.array(fac["polygon"]), 0.0)
                                              for fac in scene.get("facilities", []) if "polygon" in fac)
        bad["fields_on_door_paths"] += int(any(poly_dist_to_polyline(pts, road_xy(r)) < r["width_m"] / 2 + 0.3 for r in door_roads))
        lat, lon = T.latlon(pts[:, 0], pts[:, 1])
        bad["fields_outside_state"] += int(any(s != code for s in S.states(lat, lon)))
        bad["fields_in_water"] += int(T.field("water", pts[:, 0], pts[:, 1]).any())
        for j in range(i + 1, len(fs)):
            if polys_overlap(poly, np.array(fs[j]["polygon"]), fr["bund_gap_m"] * 2 - 1e-6):
                bad["field_overlaps"] += 1
        bad["field_house_overlaps"] += sum(polys_overlap(poly, np.array(h["footprint"]), 0.0) for h in hs)
        bad["field_road_overlaps"] += int(any(poly_dist_to_polyline(pts, road_xy(r)) < r["width_m"] / 2 for r in scene["roads"]))
        bad["fields_without_access"] += int(min(poly_dist_to_polyline(pts, road_xy(r)) for r in access) > fr["access_m"] + 1e-6)
        dp = D.poly_points(poly, 1.0, 1.0)
        bad["fields_on_drawn_stream"] += int(D.on_stream(dp[:, 0], dp[:, 1]))
        bad["fields_on_drawn_water"] += int(D.on_sea(dp[:, 0], dp[:, 1]))
    for fac in scene.get("facilities", []):
        if "polygon" in fac:
            dp = D.poly_points(np.array(fac["polygon"]), 1.0, 2.0)
            bad["facilities_on_drawn_stream"] += int(D.on_stream(dp[:, 0], dp[:, 1]))
            bad["facilities_on_drawn_water"] += int(D.on_sea(dp[:, 0], dp[:, 1]))
        if "footprint" in fac:
            # R3: a general building facility: the same level-site contract as a house (floor, door, landing)
            fp = np.array(fac["footprint"])
            land = entrance_landing(fp, np.array(fac["door"][:2]), float(sg.get("entrance_width_m", 1.2)),
                                    float(sg.get("entrance_landing_m", sg["site_margin_m"])))
            dp = np.vstack([D.poly_points(fp, 0.25, 0.25), D.poly_points(land, 0.25, 0.25)])
            zd = D.z(dp[:, 0], dp[:, 1])
            bad["facilities_on_drawn_stream"] += int(D.on_stream(dp[:, 0], dp[:, 1]))
            bad["facilities_on_drawn_water"] += int(D.on_sea(dp[:, 0], dp[:, 1]))
            bad["facility_site_not_level"] += int(float(np.ptp(zd)) > sg["level_tol_m"] + 1e-6)
            bad["facility_floating"] += int(fac["z"] > float(zd.min()) + 1e-4)
            bad["facility_buried"] += int(float(zd.max()) - fac["z"] > 0.02)
            bad["facility_door_not_on_site"] += int(abs(float(D.z([fac["door"][0]], [fac["door"][1]])[0]) - fac["z"]) > 0.02)
            bad["facility_on_field"] += sum(polys_overlap(fp, np.array(f["polygon"]), 0.0) for f in scene["fields"])
            bad["facility_on_road"] += int(any(poly_dist_to_polyline(sample_poly(fp, 5), road_xy(r)) < r["width_m"] / 2
                                               for r in scene["roads"]))
            pad = cell_vertices(D.cells(site_polygon(fp, sg["site_margin_m"])) | D.cells(land))
            vs = sorted(pad)
            hn = nat_h[[v[0] for v in vs], [v[1] for v in vs]].astype(np.float64)
            bad["grading_cut_fill_over_limit"] += int(float(np.abs(hn - fac["z"]).max()) > sg["max_cut_fill_m"] + 0.002)
            pad_all |= pad
            pads_by_group.setdefault(int(fac.get("site", {}).get("group", -1)), set()).update(pad)
    for r in scene["roads"]:
        xy = road_xy(r)
        wet = T.field("water", xy[:, 0], xy[:, 1]).astype(bool)
        if r["id"] == "landing":  # only its last run may go into the water (the slipway end), nothing before it
            tail = len(wet) - (np.flatnonzero(~wet)[-1] + 1 if (~wet).any() else 0)
            wet = wet[:len(wet) - tail]
        bad["roads_in_sea"] += int(wet.any())
        # the drawn water: every road stays off it, except the landing's end run (dense samples every 0.5 m)
        seg = np.hypot(*np.diff(xy, axis=0).T) if len(xy) > 1 else np.zeros(0)
        dense = (np.vstack([np.linspace(xy[i], xy[i + 1], max(2, int(seg[i] / 0.5) + 1)) for i in range(len(xy) - 1)])
                 if len(xy) > 1 else xy)
        sv = D.sea_value(dense[:, 0], dense[:, 1])
        if r["id"] == "landing":
            dry = np.flatnonzero(sv <= SEA_VISIBLE)
            run = dense[(dry[-1] + 1 if dry.size else 0):]
            bad["landing_short_of_drawn_water"] += int(sv[-1] < SEA_HALF)
            run_m = float(np.hypot(*np.diff(run, axis=0).T).sum()) if len(run) > 1 else 0.0
            bad["landing_run_into_water_long"] += int(run_m > LANDING_MAX_EXTENSION_M)
            sv = sv[:(dry[-1] + 1 if dry.size else 0)]
        bad["roads_on_drawn_water"] += int((sv > SEA_HALF).any())
    if "main" in roads or scene["houses"]:  # only a scene without any house (natural terrain) may have no main road
        main = np.array(roads["main"]["points"])
        run = np.hypot(*np.diff(main[:, :2], axis=0).T)
        grade = np.degrees(np.arctan(np.abs(np.diff(main[:, 2])) / np.maximum(run, 1e-6)))
        bad["main_road_steep_segments"] = int((grade > cfg["roads"]["max_slope_deg"]).sum())
    for r in scene["roads"]:
        if r["class"] in ("lane", "farm") and len(r["points"]) > 1:
            q = np.array(r["points"])
            run = np.hypot(*np.diff(q[:, :2], axis=0).T)
            grade = np.degrees(np.arctan(np.abs(np.diff(q[:, 2])) / np.maximum(run, 1e-6)))
            bad["lane_farm_steep_segments"] += int((grade > cfg["roads"]["max_slope_deg"]).sum())
    bad["roads_disconnected"] = len(road_graph(scene["roads"])["disconnected"])
    # R2-QA: grading only inside house sites and their blend band, never on fields, water, streams, shore, facilities
    changed = np.abs(D.heights.astype(np.float64) - nat_h.astype(np.float64)) > 1e-6
    if changed.any():
        ci, cj = np.nonzero(changed)
        if pad_all:
            # R3: per terrace, its own band width (scene grading.blend_m_by_terrace), exact on the grid points, and
            # on the drawn triangles (sampled every 0.5 m) no change past band + one cell diagonal
            blends = scene.get("grading", {}).get("blend_m_by_terrace") or []
            groups = sorted(pads_by_group)
            bl = [float(blends[g]) if 0 <= g < len(blends) else float(sg.get("blend_max_m", sg["blend_m"])) for g in groups]
            ext = grading_extent(D, [np.array(sorted(pads_by_group[g])) for g in groups], bl, [])
            bad["grading_outside_sites"] = ext["grid_points_outside_band"]
            bad["grading_drawn_beyond_margin"] = ext["beyond_margin_samples"]
        else:
            bad["grading_outside_sites"] = int(changed.sum())
        wet = D.water | D.stream
        grow = wet.copy()
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                grow |= np.roll(np.roll(wet, di, 0), dj, 1)
        prot = set(zip(*[a.tolist() for a in np.nonzero(grow)]))
        for f in fs:
            prot |= cell_vertices(D.cells(np.array(f["polygon"])))
        for fac in scene.get("facilities", []):
            if "polygon" in fac:
                prot |= cell_vertices(D.cells(np.array(fac["polygon"])))
        bad["grading_on_protected"] = sum((a, b) in prot for a, b in zip(ci.tolist(), cj.tolist()))
        # the blend band: no graded triangle steeper than max_blend_slope_deg unless the natural one already was
        bad["grading_blend_too_steep"] = int((grading_tri_slopes(D.heights, nat_h, D.step, sg["max_blend_slope_deg"])
                                              ).sum())
        lim = cfg["roads"]["max_slope_deg"]
        for r in scene["roads"]:
            if r["class"] == "door" or len(r["points"]) < 2:
                continue
            xy = road_xy(r)
            seg = np.hypot(*np.diff(xy, axis=0).T)
            q = np.vstack([np.linspace(xy[i], xy[i + 1], max(2, int(seg[i] / 1.0) + 1)) for i in range(len(xy) - 1)])
            s_ = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(q, axis=0).T))])
            if s_[-1] < 4.0:
                continue
            k = np.searchsorted(s_, s_ + 4.0)
            ok = k < len(s_)
            i0, i1 = np.flatnonzero(ok), k[ok]
            run = np.maximum(s_[i1] - s_[i0], 1e-6)

            def grade(zz):
                return float(np.degrees(np.arctan(np.abs(zz[i1] - zz[i0]) / run)).max()) if i0.size else 0.0

            g_new, g_nat = grade(D.z(q[:, 0], q[:, 1])), grade(D.z_natural(q[:, 0], q[:, 1]))
            bad["roads_steepened_by_grading"] += int(g_new > max(g_nat, lim) + 1e-3)
    for f in fs:
        bad["fields_drawn_surface_over_limit"] += int(field_surface_faults(D, np.array(f["polygon"]), f["type"], fr)["bad"])
    # nature against the layout
    nx = np.array([n["x"] for n in scene["nature"]])
    ny = np.array([n["y"] for n in scene["nature"]])
    if nx.size:
        for h in hs:
            bad["nature_on_house"] += int(point_in_poly(nx, ny, np.array(h["footprint"])).sum())
        for f in fs:
            bad["nature_on_field"] += int(point_in_poly(nx, ny, np.array(f["polygon"])).sum())
        for r in scene["roads"]:
            xy = road_xy(r)
            for i in range(len(xy) - 1):
                sel = (np.abs(nx - xy[i, 0]) < 10) & (np.abs(ny - xy[i, 1]) < 10)
                if sel.any():
                    bad["nature_on_road"] += int((seg_dist(nx[sel], ny[sel], *xy[i], *xy[i + 1]) < r["width_m"] / 2).sum())
        ids = [n["e"] for n in scene["nature"]]
        bad["unknown_models"] += sum(1 for e in set(ids) if scene["nature_models"].get(e) not in kit["models"])
    # nature against the drawn stream and surface
    ok_ids = set(scene.get("stream_ok_entries", ()))
    rad = {e: kit["models"][m].get("footprint_r_m", 1.0) for e, m in scene["nature_models"].items() if m in kit["models"]}
    shore_ids = set(scene.get("shore_ok_entries", ()))
    for n in scene["nature"]:
        px_, py_ = disc_points(n["x"], n["y"], rad.get(n["e"], 1.0) * n["s"] * 0.6)
        if n["e"] not in ok_ids:
            bad["nature_on_drawn_stream"] += int(D.on_stream(px_, py_))
        if n["e"] not in shore_ids:
            bad["nature_on_drawn_water"] += int(D.on_sea(px_, py_))
    if nx.size:
        bad["nature_centre_over_drawn_shoreline"] = int((D.sea_value(nx, ny) > SEA_HALF).sum())
    if nx.size:
        zs = D.z(nx, ny)
        bad["nature_off_drawn_surface"] = int((np.abs(np.array([n["z"] for n in scene["nature"]]) - zs) > 2e-3).sum())
    # every run of a road over the drawn stream is a declared ford on a road that may ford
    found = stream_crossings(scene["roads"], D)
    declared = {(c["road"], round(c["x"], 1), round(c["y"], 1)) for c in scene.get("crossings", [])}
    for c in found:
        bad["undeclared_stream_crossings"] += int((c["road"], round(c["x"], 1), round(c["y"], 1)) not in declared)
        bad["door_paths_on_drawn_stream"] += int(c["class"] == "door")
        bad["ford_on_wrong_road_class"] += int(c["class"] not in FORD_CLASSES)
    keys = [(h["model"], h["x"], h["y"]) for h in hs] + [(n["e"], n["x"], n["y"]) for n in scene["nature"]]
    bad["duplicate_objects"] = len(keys) - len(set(keys))
    return bad


# ----------------------------------------------------------------------------- build
def build(cache: Path, kit_dir: Path, out: Path, only: list[str] | None = None,
          states_file: Path | None = None, catalog_file: Path | None = None) -> dict:
    states_file, catalog_file = states_file or STATES_FILE, catalog_file or CATALOG_FILE
    cfg = load_states(states_file)
    kit_path = kit_dir / "kit_manifest.json"
    if not kit_path.is_file():
        raise FileNotFoundError(f"model kit missing: {kit_path} (run tools/m5d_detail_kit.py with the approved ZIPs)")
    kit = json.loads(kit_path.read_text(encoding="utf-8"))
    cat = json.loads(catalog_file.read_text(encoding="utf-8"))
    entries_all = nat.validate_catalog(cat)
    for e in entries_all:
        mid = e["lod"]["lod0"].split(":", 1)[1]
        e["_model"] = mid
        e["_r"] = kit["models"][mid]["footprint_r_m"] if mid in kit["models"] else 1.0
    entries = [e for e in entries_all if e["_model"] in kit["models"]]
    missing_nature = sorted(e["id"] for e in entries_all if e["_model"] not in kit["models"])
    S = StateMap()
    out.mkdir(parents=True, exist_ok=True)
    cfg_sha, cat_sha = sha_file(states_file), sha_file(catalog_file)  # provenance only (raw bytes)
    cfg_sem = semantic_sha({k: v for k, v in cfg.items() if k != "states"})
    house_fp = {k: [v.get("half_width_m"), v.get("half_depth_back_m"), v.get("half_depth_front_m"), v.get("porch_m")]
                for k, v in sorted(kit["models"].items()) if v["kind"] == "house"}
    fp_sha = hashlib.sha256(json.dumps(house_fp, sort_keys=True).encode()).hexdigest()
    nat_fp_sha = hashlib.sha256(json.dumps({e["id"]: e["_r"] for e in entries}, sort_keys=True).encode()).hexdigest()
    summary = {"tool": "tools/m5d_detail_map.py", "states_sha256": cfg_sha, "catalog_sha256": cat_sha,
               "rules_semantic_sha256": cfg_sem, "catalog_semantic_sha256": catalog_semantic_sha(cat),
               "kit_house_footprints_sha256": fp_sha, "kit_nature_radii_sha256": nat_fp_sha,
               "binding_sha256": S.binding_sha, "states": {}}
    for st in cfg["states"]:
        if only and st["id"] not in only:
            continue
        T = Terrain(st, cfg, cache)
        seed = placement_seed(st)
        L = Layout(st, cfg, T, S, kit, seed)
        anchor = L.anchor()
        L.build_roads(anchor)
        L.market(anchor)
        L.farm_tracks(anchor)
        L.place_houses(anchor)
        # R3: general building facilities (none of the three windows has an approved facility model yet; the level
        # site contract applies to any given here as it does to the houses)
        for spec in st.get("building_facilities", []):
            L.add_building_facility(spec)
        L.place_fields(anchor)
        L.extend_landing()
        # R2-QA: level house sites on the drawn grid (moving a site that needs too much cut / fill), fit fields to
        # the drawn surface, then grade; nature and every check after this stand on the graded surface
        L.grade_sites()
        L.hold_berthing(kit)
        rows, nstats = nature(st, T, L, entries, seed, T.W)
        # window cells of the world layer under the window (boundary record)
        g, gx, gy = T.window_grid(100.0)
        lat, lon = T.latlon(gx.ravel(), gy.ravel())
        pieces = sorted({int(u) for u in S.pieces(lat, lon)})
        states_in = sorted({s or "none" for s in S.states(lat, lon)})
        lat_c, lon_c = T.latlon(np.array([T.W / 2]), np.array([T.W / 2]))
        scene = {
            "schema": SCENE_SCHEMA, "id": st["id"], "state": st["state"], "region_uid": S.region_uid[st["state"]],
            "name": st["name"], "koppen": st["koppen"], "setting": st["setting"], "settlement": st["settlement"],
            "architecture": st["architecture"], "blocked_assets": st["blocked_assets"],
            "window_m": T.W, "centre_latlon": [round(float(lat_c[0]), 6), round(float(lon_c[0]), 6)],
            "terrain": {"px_m": round(T.px, 4), "voids_filled": T.voids, "step_m": TERRAIN_STEP_M,
                        "file": f"{st['id']}_terrain.npz"},
            "world_layer_pieces": pieces, "world_layer_states_in_window": states_in,
            "anchor": [round(anchor[0], 3), round(anchor[1], 3)],
            "roads": L.roads, "houses": L.houses, "fields": L.fields, "facilities": L.facilities,
            "crossings": stream_crossings(L.roads, T.drawn),
            "hydrology": {"source": "inferred from the modern DEM: pit-filled D8 flow, upstream area >= "
                                    f"{cfg['drainage']['min_area_km2']} km2", "historical_1836": False,
                          "drawn_mask": f"grid points within {STREAM_GRID_M} m of a derived stream cell, "
                                        f"{TERRAIN_STEP_M} m grid, drawn where the bilinear mask > {STREAM_VISIBLE}",
                          "crossings": "declared fords, ground only (no approved bridge model)"},
            "nature": rows, "nature_models": {e["id"]: e["_model"] for e in entries},
            "stream_ok_entries": sorted(e["id"] for e in entries if e.get("stream_ok")),
            "shore_ok_entries": sorted(e["id"] for e in entries if e.get("shore_ok")),
            "shore": {"drawn_water": f"bilinear mask of (water & ~stream) on the {TERRAIN_STEP_M} m grid; visible above "
                                     f"{SEA_VISIBLE}, shoreline at {SEA_HALF}",
                      "rule": "only shore_ok entries (salt-marsh / brackish plants, tide-line driftwood) in the shore "
                              "wash with their centre on the land side of the drawn shoreline; every other object keeps "
                              "its whole disc off the visible water",
                      "landing_end_sea": LANDING_END_SEA},
            "house_target": L.house_target, "field_area_ha": L.field_area, "field_target_ha": L.field_want,
            "field_layout": L.field_layout, "crop_layer": cfg.get("crop_layer"),
            "grading": L.grading, "qa_repairs": L.qa_repairs,
            "regional_assets": {
                "houses": st.get("house_models_note", ""),
                "nature": "승인 자연물 팩(해안·습지·초지·암석) 중 이 기후·서식지 규칙에 맞는 것만",
                "ground_only": [f["label"] for f in L.facilities] + ["논(물 댄 논 색·논둑)과 밭(고랑) 지면 표현",
                                                                     "길이 물길을 지나는 곳: 지면 표현의 여울"],
                "not_placed": list(st["blocked_assets"]) + list(cfg.get("common_unplaced_assets", []))},
            "rejects": dict(sorted(L.rejects.items())), "nature_stats": nstats, "seed": seed,
            "inputs": {"placement_seed": seed, "rules_semantic_sha256": cfg_sem,
                       "state_semantic_sha256": semantic_sha(st),
                       "catalog_semantic_sha256": summary["catalog_semantic_sha256"],
                       "provenance": {"states_file_sha256": cfg_sha, "catalog_file_sha256": cat_sha},
                       "states_sha256": cfg_sha, "catalog_sha256": cat_sha, "kit_house_footprints_sha256": fp_sha,
                       "tiles_sha256": st["tiles_sha256"], "missing_nature_models": missing_nature},
        }
        scene["validation"] = validate(scene, T, S, kit, cfg)
        body = json.dumps({k: scene[k] for k in ("roads", "houses", "fields", "facilities", "nature")}, sort_keys=True)
        # (crossings follow from the roads and are not part of the layout hash)
        scene["layout_sha256"] = hashlib.sha256(body.encode()).hexdigest()
        scene["plan_sha256"] = plan_sha(scene)
        D = T.drawn  # exactly the arrays placement and validation used
        np.savez_compressed(out / f"{st['id']}_terrain.npz", heights=D.heights, water=D.water, stream=D.stream,
                            step_m=np.float32(TERRAIN_STEP_M), heights_natural=D.heights_natural)
        (out / f"{st['id']}.json").write_text(json.dumps(scene, ensure_ascii=False, indent=None, separators=(",", ":")),
                                              encoding="utf-8")
        counts = {"houses": len(L.houses), "houses_by_model": {}, "houses_by_role": {}, "roads": {},
                  "fields": {"paddy": sum(f["type"] == "paddy" for f in L.fields), "dry": sum(f["type"] == "dry" for f in L.fields)},
                  "facilities": [f["type"] for f in L.facilities], "nature": len(rows), "nature_by_entry": {}}
        for h in L.houses:
            counts["houses_by_model"][h["model"]] = counts["houses_by_model"].get(h["model"], 0) + 1
            counts["houses_by_role"][h["role"]] = counts["houses_by_role"].get(h["role"], 0) + 1
        for r in L.roads:
            counts["roads"][r["class"]] = counts["roads"].get(r["class"], 0) + 1
        for n in rows:
            counts["nature_by_entry"][n["e"]] = counts["nature_by_entry"].get(n["e"], 0) + 1
        summary["states"][st["id"]] = {"state": st["state"], "counts": counts, "house_target": L.house_target,
                                       "field_area_ha": L.field_area, "validation": scene["validation"],
                                       "nature_tool_violations": {g: v["violations"] for g, v in nstats["groups"].items()},
                                       "layout_sha256": scene["layout_sha256"], "plan_sha256": scene["plan_sha256"],
                                       "crossings": len(scene["crossings"]),
                                       "grading": {k: v for k, v in L.grading.items() if k != "rule"},
                                       "qa_repairs": [(r["id"], r["action"]) for r in L.qa_repairs],
                                       "world_layer_states_in_window": states_in}
        print(f"{st['id']}: houses {len(L.houses)}/{L.house_target['target']} fields {len(L.fields)} nature {len(rows)} "
              f"bad={sum(scene['validation'].values())}")
    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--cache", type=Path, required=True)
    f.add_argument("--lock", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--cache", type=Path, required=True)
    b.add_argument("--kit", type=Path, default=DEFAULT_KIT)
    b.add_argument("--out", type=Path, default=DEFAULT_OUT)
    b.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        return fetch(a.cache, a.lock)
    s = build(a.cache, a.kit, a.out, a.only)
    bad = sum(sum(v["validation"].values()) for v in s["states"].values())
    return 0 if bad == 0 else 2


if __name__ == "__main__":
    sys.exit(main())


# ----------------------------------------------------------------------------- plan image (review)
def plan_image(T: Terrain, scene: dict | None, size: int = 1200):
    """Top-down review plan: hillshade, sea, derived drainage, then fields, roads, houses (door dot), nature."""
    from PIL import Image, ImageDraw

    g = np.linspace(0, T.W, size)
    gx, gy = np.meshgrid(g, g)
    h = T.height(gx, gy)
    gyy, gxx = np.gradient(h, T.W / size)
    shade = np.clip(0.62 + 2.2 * (-gxx * 0.6 - gyy * 0.6) / np.sqrt(1 + gxx ** 2 + gyy ** 2), 0, 1)
    rgb = np.stack([0.55 * shade + 0.25, 0.62 * shade + 0.22, 0.45 * shade + 0.18], -1)
    sl = T.field("slope", gx, gy)
    rgb[sl > 25] *= 0.85
    rgb[T.field("water", gx, gy)] = [0.22, 0.36, 0.55]
    rgb[T.field("stream_m", gx, gy) < 3.0] = [0.30, 0.48, 0.70]
    im = Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    k = size / T.W
    for m in range(0, int(T.W) + 1, 100):
        d.line([(m * k, 0), (m * k, size)], fill=(255, 255, 255, 40))
        d.line([(0, m * k), (size, m * k)], fill=(255, 255, 255, 40))
    if scene is None:
        return im
    for f in scene["fields"]:
        d.polygon([(x * k, y * k) for x, y in f["polygon"]], fill=(120, 150, 70) if f["type"] == "paddy" else (170, 140, 80),
                  outline=(80, 70, 40))
    for f in scene["facilities"]:
        if "polygon" in f:
            d.polygon([(x * k, y * k) for x, y in f["polygon"]], fill=(190, 170, 130), outline=(120, 90, 50))
    col = {"main": (240, 220, 160), "lane": (220, 200, 150), "farm": (200, 180, 130), "door": (255, 245, 220)}
    for r in scene["roads"]:
        pts = [(q[0] * k, q[1] * k) for q in r["points"]]
        d.line(pts, fill=col[r["class"]], width=max(1, int(round(r["width_m"] * k))))
    for n in scene["nature"]:
        x, y = n["x"] * k, n["y"] * k
        d.point((x, y), fill=(30, 70, 30))
    hc = {"house_straw_small": (210, 190, 120), "house_straw_long": (190, 160, 90), "house_tile": (90, 90, 100),
          "house_tile_hall": (60, 60, 75)}
    for hs in scene["houses"]:
        d.polygon([(x * k, y * k) for x, y in hs["footprint"]], fill=hc.get(hs["model"], (200, 0, 0)), outline=(20, 20, 20))
        dx, dy = hs["door"][0] * k, hs["door"][1] * k
        d.ellipse([dx - 2, dy - 2, dx + 2, dy + 2], fill=(220, 40, 40))
    ax, ay = scene["anchor"]
    d.ellipse([ax * k - 4, ay * k - 4, ax * k + 4, ay * k + 4], outline=(255, 0, 255), width=2)
    return im
