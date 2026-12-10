"""Build the M4-1 earth map (ID map + tables + masks + asset ledger) from Natural Earth shapefiles.

Contract: docs/m4_1_plan.md section 2 and game/geo/schema.py. Deterministic: the same inputs give
byte-identical outputs. The tool never downloads; point --source-dir at the unpacked Natural Earth
folders (see data/geo/earth_sources.json for the exact files and their SHA-256).

    .venv/Scripts/python tools/build_earth_map.py --source-dir .cache/naturalearth

Rules (all documented in docs/m4_1_plan.md / the work card):
- one admin-1 feature = one land province (code = adm1_code); outer rings drawn largest first so
  enclaves drawn later win; holes are ignored for land.
- lakes with >= --lake-min-px pixels become lake provinces (holes kept, so islands stay land).
- every remaining water pixel is grown from the named sea seeds (multi-source BFS, 4-neighbour,
  longitude wraps); unreached water becomes an inland-water lake when large enough, else joins the
  land province it touches most. Inland water is named by its first pixel's position (stable codes).
- sea lanes (A05): two sea nodes are linked as open sea when their shared water boundary has at least
  open_sea_min_contact_px pixels; narrow natural passages are linked only when listed in "straits"
  (each must lie within strait_max_distance_px of both seas); canals stay separate and openable.
  Pixel contact alone never decides navigation.
- provinces with no pixel get the pixel at their label point (or the nearest pixel whose province can
  spare one).
- states: admin-1 grouped by (country, region) where Natural Earth gives a region, then the smallest
  state is merged into its smallest neighbouring state of the same country until --target-states.
  This modern grouping is a placeholder; the 1836 historical mapping is M4-2.
- permanent uids come from the registry (data/geo/province_uid_registry.json): existing codes keep
  their uid, new codes get the next free one, removed codes are never reused.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from numba import njit  # noqa: E402

from game.geo.schema import (  # noqa: E402
    GEO_JSON_NAME,
    SCHEMA_ID,
    UID_LAKE_MIN,
    UID_LAND_MIN,
    UID_SEA_MIN,
    encode_uid_rgb,
    latlon_of_pixel,
    load_geo,
    pixel_of_latlon,
    sha256_file,
)

# 1.1 (A05): Marmara/Azov/Iberian Atlantic sea nodes, sea_links (open sea + natural straits), inland water
#     codes from their position instead of their size rank.
TOOL_VERSION = "build_earth_map 1.1"
MAP_ID = "earth_ne10m_v2"
EARTH_RADIUS_KM = 6371.0088
ADMIN1 = "ne_10m_admin_1_states_provinces"
LAKES = "ne_10m_lakes"
RIVERS = "ne_10m_rivers_lake_centerlines"


# ----------------------------------------------------------------------------- input

@dataclass
class Feature:
    code: str
    name: str
    name_ko: str
    adm0: str
    region: str
    label_lat: float
    label_lon: float
    rings: list[np.ndarray] = field(default_factory=list)  # lon/lat arrays [n, 2]
    outer: list[bool] = field(default_factory=list)


def _signed_area(xy: np.ndarray) -> float:
    x, y = xy[:, 0], xy[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def _read_polygons(shp: Path, key) -> list[Feature]:
    import shapefile

    out: list[Feature] = []
    with shapefile.Reader(str(shp), encoding="utf-8") as r:
        for sr in r.iterShapeRecords():
            rec, shape = sr.record, sr.shape
            pts = np.asarray(shape.points, dtype=np.float64).reshape(-1, 2)
            parts = list(shape.parts) + [len(pts)]
            f = key(rec)
            for a, b in zip(parts[:-1], parts[1:], strict=True):
                ring = pts[a:b]
                if ring.shape[0] < 3:
                    continue
                f.rings.append(ring)
                f.outer.append(_signed_area(ring) < 0.0)  # shapefile outer rings are clockwise
            out.append(f)
    return out


def read_admin1(src: Path) -> list[Feature]:
    def key(rec) -> Feature:
        return Feature(
            code=str(rec["adm1_code"]),
            name=str(rec["name"] or rec["adm1_code"]),
            name_ko=str(rec["name_ko"] or rec["name"] or rec["adm1_code"]),
            adm0=str(rec["adm0_a3"]),
            region=str(rec["region"] or "").strip(),
            label_lat=float(rec["latitude"]),
            label_lon=float(rec["longitude"]),
        )

    feats = _read_polygons(src / ADMIN1 / f"{ADMIN1}.shp", key)
    return sorted(feats, key=lambda f: f.code)


def read_lakes(src: Path) -> list[Feature]:
    def key(rec) -> Feature:
        nm = str(rec["name"] or "")
        return Feature(
            code=f"lake.ne{int(rec['ne_id'])}", name=nm or "Lake", name_ko=str(rec["name_ko"] or nm or "호수"),
            adm0="", region="", label_lat=0.0, label_lon=0.0,
        )

    return sorted(_read_polygons(src / LAKES / f"{LAKES}.shp", key), key=lambda f: f.code)


def read_rivers(src: Path, max_scalerank: int) -> list[np.ndarray]:
    import shapefile

    lines: list[tuple[str, np.ndarray]] = []
    with shapefile.Reader(str(src / RIVERS / f"{RIVERS}.shp"), encoding="utf-8") as r:
        for sr in r.iterShapeRecords():
            if int(sr.record["scalerank"]) > max_scalerank:
                continue
            pts = np.asarray(sr.shape.points, dtype=np.float64).reshape(-1, 2)
            parts = list(sr.shape.parts) + [len(pts)]
            for a, b in zip(parts[:-1], parts[1:], strict=True):
                if b - a >= 2:
                    lines.append((f"{int(sr.record['ne_id']):012d}_{a:08d}", pts[a:b]))
    return [ln for _, ln in sorted(lines, key=lambda t: t[0])]


# ----------------------------------------------------------------------------- raster

def _to_px(ring: np.ndarray, w: int, h: int) -> list[tuple[float, float]]:
    x = (ring[:, 0] + 180.0) / 360.0 * w
    y = (90.0 - ring[:, 1]) / 180.0 * h
    return list(zip(x.tolist(), y.tolist(), strict=True))


def _px_area(f: Feature, w: int, h: int) -> float:
    total = 0.0
    for ring, is_outer in zip(f.rings, f.outer, strict=True):
        if is_outer:
            px = np.asarray(_to_px(ring, w, h))
            total += abs(_signed_area(px))
    return total


def rasterize(features: list[Feature], w: int, h: int, keep_holes: bool) -> np.ndarray:
    """int32 [h, w]: feature index + 1 (0 = none). Largest features first; later (smaller) ones win."""
    from PIL import Image, ImageDraw

    img = Image.new("I", (w, h), 0)
    draw = ImageDraw.Draw(img)
    order = sorted(range(len(features)), key=lambda i: (-_px_area(features[i], w, h), features[i].code))
    for i in order:
        f = features[i]
        for ring, is_outer in zip(f.rings, f.outer, strict=True):
            if is_outer:
                draw.polygon(_to_px(ring, w, h), fill=i + 1)
        if keep_holes:
            for ring, is_outer in zip(f.rings, f.outer, strict=True):
                if not is_outer:
                    draw.polygon(_to_px(ring, w, h), fill=0)
    return np.asarray(img, dtype=np.int32).copy()


@njit(cache=True)
def _bfs_grow(free: np.ndarray, label: np.ndarray, seed_y: np.ndarray, seed_x: np.ndarray, seed_label: np.ndarray) -> None:
    """Multi-source BFS over free (uint8) pixels; writes label (int32, -1 = unreached). FIFO = deterministic."""
    h, w = free.shape
    qy = np.empty(h * w, dtype=np.int32)
    qx = np.empty(h * w, dtype=np.int32)
    head = 0
    tail = 0
    for k in range(seed_y.shape[0]):
        y = seed_y[k]
        x = seed_x[k]
        if free[y, x] == 1 and label[y, x] < 0:
            label[y, x] = seed_label[k]
            qy[tail] = y
            qx[tail] = x
            tail += 1
    while head < tail:
        y = qy[head]
        x = qx[head]
        head += 1
        lab = label[y, x]
        for d in range(4):
            ny = y
            nx = x
            if d == 0:
                nx = x + 1 if x + 1 < w else 0
            elif d == 1:
                nx = x - 1 if x > 0 else w - 1
            elif d == 2:
                ny = y + 1
            else:
                ny = y - 1
            if ny < 0 or ny >= h:
                continue
            if free[ny, nx] == 1 and label[ny, nx] < 0:
                label[ny, nx] = lab
                qy[tail] = ny
                qx[tail] = nx
                tail += 1


def connected_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """4-neighbour components of a bool mask (longitude wraps), numbered in row-major first-pixel order."""
    label = np.full(mask.shape, -1, dtype=np.int32)
    free = mask.astype(np.uint8)
    n = 0
    flat = np.flatnonzero(mask)
    w = mask.shape[1]
    for idx in flat.tolist():
        y, x = divmod(idx, w)
        if label[y, x] >= 0:
            continue
        _bfs_grow(free, label, np.array([y], np.int32), np.array([x], np.int32), np.array([n], np.int32))
        n += 1
    return label, n


def adjacency_pairs(dense: np.ndarray) -> np.ndarray:
    """Unique unordered pairs (a, b), a < b, of 4-adjacent different labels (longitude wraps)."""
    pairs = []
    for a, b in ((dense[:, :-1], dense[:, 1:]), (dense[:, -1:], dense[:, :1]), (dense[:-1, :], dense[1:, :])):
        m = a != b
        lo = np.minimum(a[m], b[m]).astype(np.int64)
        hi = np.maximum(a[m], b[m]).astype(np.int64)
        pairs.append(lo << 32 | hi)
    keys = np.unique(np.concatenate(pairs)) if pairs else np.zeros(0, np.int64)
    return np.stack([keys >> 32, keys & 0xFFFFFFFF], axis=1)


# ----------------------------------------------------------------------------- registry / states

def load_registry(path: Path) -> dict:
    if path.is_file():
        reg = json.loads(path.read_text(encoding="utf-8"))
        if reg.get("version") != 1:
            raise SystemExit(f"{path}: unsupported registry version")
        return reg
    return {"version": 1, "next": {"land": UID_LAND_MIN, "sea": UID_SEA_MIN, "lake": UID_LAKE_MIN}, "codes": {}}


def assign_uids(reg: dict, codes_by_kind: dict[str, list[str]]) -> dict[str, int]:
    """Existing codes keep their uid; new codes (sorted) get the next uid of their kind."""
    codes = reg["codes"]
    for kind in ("land", "sea", "lake"):
        for code in sorted(c for c in codes_by_kind.get(kind, []) if c not in codes):
            codes[code] = int(reg["next"][kind])
            reg["next"][kind] = int(reg["next"][kind]) + 1
    return {c: int(codes[c]) for kind in codes_by_kind for c in codes_by_kind[kind]}


def slug(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()


def _link_components(nbr: list[set[int]], country: list[str], cen: np.ndarray) -> None:
    """Make each country's unit graph connected: link every island group to the nearest unit (by
    great-circle distance between centroids) of the same country outside it. Deterministic."""
    by_c: dict[str, list[int]] = {}
    for s, c in enumerate(country):
        by_c.setdefault(c, []).append(s)
    xyz = np.stack([np.cos(cen[:, 0]) * np.cos(cen[:, 1]), np.cos(cen[:, 0]) * np.sin(cen[:, 1]), np.sin(cen[:, 0])], axis=1)
    for c in sorted(by_c):
        units = by_c[c]
        while True:
            comp = {}
            for s in units:
                if s in comp:
                    continue
                stack = [s]
                comp[s] = s
                while stack:
                    u = stack.pop()
                    for v in nbr[u]:
                        if v not in comp:
                            comp[v] = s
                            stack.append(v)
            roots = sorted(set(comp.values()))
            if len(roots) <= 1:
                break
            # link the component of the first root to its nearest outside unit
            inside = [s for s in units if comp[s] == roots[0]]
            outside = [s for s in units if comp[s] != roots[0]]
            d = xyz[inside] @ xyz[outside].T
            i, o = np.unravel_index(int(np.argmax(d)), d.shape)
            a, b = inside[int(i)], outside[int(o)]
            nbr[a].add(b)
            nbr[b].add(a)


# TODO(balance): state budget weight. area^0.35 * admin1_count^0.35 balances large countries against
# densely subdivided ones (compared with sqrt(area) and others in docs/m4_1_report.md). Placeholder until
# the 1836 historical state mapping (M4-2).
BUDGET_AREA_EXP = 0.35
BUDGET_UNITS_EXP = 0.35


def state_budgets(country_area: dict[str, float], units: dict[str, int], target: int) -> dict[str, int]:
    """States per country: k * area^a * units^b, at least 1, at most the country's admin-1 count; k chosen so
    the total is as close to target as possible (bisection, deterministic)."""
    def total(k: float) -> tuple[int, dict[str, int]]:
        b = {c: min(units[c], max(1, int(round(k * a ** BUDGET_AREA_EXP * units[c] ** BUDGET_UNITS_EXP))))
             for c, a in country_area.items()}
        return sum(b.values()), b

    lo, hi = 0.0, 10.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if total(mid)[0] < target:
            lo = mid
        else:
            hi = mid
    n_hi, b_hi = total(hi)
    n_lo, b_lo = total(lo)
    return b_hi if abs(n_hi - target) <= abs(n_lo - target) else b_lo


def group_states(
    feats: list[Feature], size_km2: np.ndarray, pairs_land: list[tuple[int, int]], target: int, cen_rad: np.ndarray
) -> list[list[int]]:
    """Feature indexes per state. Each country gets a budget (state_budgets); inside a country the
    smallest state merges into its smallest neighbour (same Natural Earth region preferred) until the
    budget is met. Island groups are linked to the nearest same-country unit first, so every unit can
    merge. size_km2[i] = area of feature i, cen_rad[i] = (lat, lon) in radians."""
    n = len(feats)
    members: list[list[int]] = [[i] for i in range(n)]
    size = [float(size_km2[i]) for i in range(n)]
    country = [f.adm0 for f in feats]
    region = [f.region for f in feats]
    code_key = [f.code for f in feats]
    nbr: list[set[int]] = [set() for _ in range(n)]
    for a, b in pairs_land:
        if country[a] == country[b]:
            nbr[a].add(b)
            nbr[b].add(a)
    _link_components(nbr, country, cen_rad)
    c_area: dict[str, float] = {}
    c_units: dict[str, int] = {}
    for i in range(n):
        c_area[country[i]] = c_area.get(country[i], 0.0) + size[i]
        c_units[country[i]] = c_units.get(country[i], 0) + 1
    budget = state_budgets(c_area, c_units, target)
    alive = [True] * n
    count = dict(c_units)
    heap = [(size[s], code_key[s], s) for s in range(n)]
    heapq.heapify(heap)
    while heap:
        sz, _, s = heapq.heappop(heap)
        c = country[s]
        if not alive[s] or sz != size[s] or count[c] <= budget[c] or not nbr[s]:
            continue
        t = min(nbr[s], key=lambda q: (0 if region[q] and region[q] == region[s] else 1, size[q], code_key[q]))
        members[t].extend(members[s])
        size[t] += size[s]
        if region[t] != region[s]:
            region[t] = ""  # mixed regions: no longer a region-named state
        for q in nbr[s]:
            nbr[q].discard(s)
            if q != t:
                nbr[q].add(t)
                nbr[t].add(q)
        nbr[t].discard(t)
        nbr[s] = set()
        alive[s] = False
        count[c] -= 1
        heapq.heappush(heap, (size[t], code_key[t], t))
    return [sorted(members[s]) for s in range(n) if alive[s]]


# ----------------------------------------------------------------------------- build

def build(
    source_dir: Path,
    out_dir: Path,
    registry_path: Path,
    seas_path: Path,
    sources_path: Path | None,
    width: int = 4096,
    height: int = 2048,
    target_states: int = 600,
    lake_min_px: int = 64,
    river_max_scalerank: int = 6,
    map_id: str = MAP_ID,
) -> dict:
    t0 = time.perf_counter()
    w, h = width, height
    feats = read_admin1(source_dir)
    lakes = read_lakes(source_dir)
    seas = json.loads(seas_path.read_text(encoding="utf-8"))
    seeds = seas["seeds"]

    land = rasterize(feats, w, h, keep_holes=False)  # feature idx + 1
    lake_raw = rasterize(lakes, w, h, keep_holes=True)
    lake_px = np.bincount(lake_raw.ravel(), minlength=len(lakes) + 1)
    kept_lakes = [i for i in range(len(lakes)) if lake_px[i + 1] >= lake_min_px]
    is_lake = np.isin(lake_raw, np.asarray([i + 1 for i in kept_lakes], dtype=np.int32))

    # Working label space: 0..F-1 land features, F..F+S-1 seas, F+S.. lakes (kept lakes, then inland water)
    F, S = len(feats), len(seeds)
    lab = np.where(land > 0, land - 1, -1).astype(np.int32)
    lake_index = {li: F + S + k for k, li in enumerate(kept_lakes)}
    lake_names = [(lakes[li].code, lakes[li].name, lakes[li].name_ko) for li in kept_lakes]
    for li, L in lake_index.items():
        lab[lake_raw == li + 1] = L

    water = lab < 0
    sy, sx = [], []
    for s in seeds:
        x, y = pixel_of_latlon(np.array([s["lat"]]), np.array([s["lon"]]), w, h)
        if not water[int(y[0]), int(x[0])]:
            raise SystemExit(f"sea seed {s['code']} ({s['lat']}, {s['lon']}) is not on open water")
        sy.append(int(y[0]))
        sx.append(int(x[0]))
    sea_lab = np.full((h, w), -1, dtype=np.int32)
    _bfs_grow(water.astype(np.uint8), sea_lab, np.asarray(sy, np.int32), np.asarray(sx, np.int32),
              np.arange(F, F + S, dtype=np.int32))
    lab[sea_lab >= 0] = sea_lab[sea_lab >= 0]

    # Unreached water
    rest = lab < 0
    comp, n_comp = connected_components(rest)
    comp_size = np.bincount(comp[comp >= 0].ravel(), minlength=n_comp)
    order = sorted(range(n_comp), key=lambda c: (-int(comp_size[c]), int(np.flatnonzero((comp == c).ravel())[0])))
    inland_names = []
    absorbed = 0

    def _inland_name(mask: np.ndarray) -> tuple[str, str, str]:
        y0, x0 = (int(v[0]) for v in np.nonzero(mask))  # first pixel in row order: stable, size-independent
        la, lo = latlon_of_pixel(np.array([x0]), np.array([y0]), w, h)
        la, lo = float(la[0]), float(lo[0])
        pos = f"{'n' if la >= 0 else 's'}{abs(la):.1f}_{'e' if lo >= 0 else 'w'}{abs(lo):.1f}"
        txt = f"{abs(la):.1f}{'N' if la >= 0 else 'S'} {abs(lo):.1f}{'E' if lo >= 0 else 'W'}"
        return f"inland_water.{pos}", f"Inland water ({txt})", f"내륙 수역 ({txt})"

    for c in order:
        m = comp == c
        if comp_size[c] >= lake_min_px:
            L = F + S + len(lake_names)
            lake_names.append(_inland_name(m))
            inland_names.append(c)
            lab[m] = L
            continue
        # touches: most frequent neighbour label (land preferred)
        ys, xs = np.nonzero(m)
        nb = np.concatenate([
            lab[ys, (xs + 1) % w], lab[ys, (xs - 1) % w],
            lab[np.minimum(ys + 1, h - 1), xs], lab[np.maximum(ys - 1, 0), xs],
        ])
        nb = nb[nb >= 0]
        land_nb = nb[nb < F]
        pick = land_nb if land_nb.size else nb
        if pick.size == 0:
            L = F + S + len(lake_names)
            lake_names.append(_inland_name(m))
            inland_names.append(c)
            lab[m] = L
            continue
        vals, cnt = np.unique(pick, return_counts=True)
        lab[m] = int(vals[np.argmax(cnt)])  # argmax returns the lowest label among ties
        absorbed += 1

    n_lab = F + S + len(lake_names)
    # Permanent uids
    reg = load_registry(registry_path)
    uid_of_code = assign_uids(reg, {
        "land": [f.code for f in feats],
        "sea": [s["code"] for s in seeds],
        "lake": [c for c, _, _ in lake_names],
    })
    lab_code = [f.code for f in feats] + [s["code"] for s in seeds] + [c for c, _, _ in lake_names]
    lab_uid = np.asarray([uid_of_code[c] for c in lab_code], dtype=np.int64)

    # Zero-pixel provinces get their label point (or the nearest pixel whose owner can spare one)
    counts = np.bincount(lab.ravel(), minlength=n_lab)
    missing = sorted((int(lab_uid[i]), i) for i in range(F) if counts[i] == 0)
    for _, i in missing:
        x0, y0 = pixel_of_latlon(np.array([feats[i].label_lat]), np.array([feats[i].label_lon]), w, h)
        x0, y0 = int(x0[0]), int(y0[0])
        found = None
        for rad in range(0, max(w, h)):
            cands = []
            for dy in range(-rad, rad + 1):
                for dx in range(-rad, rad + 1):
                    if max(abs(dy), abs(dx)) != rad:
                        continue
                    y, x = y0 + dy, (x0 + dx) % w
                    if 0 <= y < h and counts[lab[y, x]] > 1:
                        cands.append((dy * dy + dx * dx, y, x))
            if cands:
                found = min(cands)
                break
        _, y, x = found
        counts[lab[y, x]] -= 1
        lab[y, x] = i
        counts[i] += 1

    # Dense order = uid ascending
    order_uid = np.argsort(lab_uid, kind="stable")
    dense_of_lab = np.empty(n_lab, dtype=np.int32)
    dense_of_lab[order_uid] = np.arange(n_lab, dtype=np.int32)
    dense = dense_of_lab[lab]
    uid_map = lab_uid[lab].astype(np.int32)
    kind_of_lab = np.asarray([0] * F + [1] * S + [2] * len(lake_names), dtype=np.int8)

    # Per-province numbers
    ys = np.arange(h, dtype=np.float64)
    lat_row = 90.0 - (ys + 0.5) / h * 180.0
    lon_col = (np.arange(w, dtype=np.float64) + 0.5) / w * 360.0 - 180.0
    top = np.deg2rad(90.0 - ys / h * 180.0)
    bot = np.deg2rad(90.0 - (ys + 1.0) / h * 180.0)
    row_area = EARTH_RADIUS_KM ** 2 * (2.0 * math.pi / w) * (np.sin(top) - np.sin(bot))
    flat = lab.ravel()
    yy = np.repeat(np.arange(h), w)
    xx = np.tile(np.arange(w), h)
    npx = np.bincount(flat, minlength=n_lab).astype(np.float64)
    area = np.bincount(flat, weights=row_area[yy], minlength=n_lab)
    mlat = np.bincount(flat, weights=lat_row[yy], minlength=n_lab) / np.maximum(npx, 1)
    rad_lon = np.deg2rad(lon_col[xx])
    mlon = np.rad2deg(np.arctan2(np.bincount(flat, weights=np.sin(rad_lon), minlength=n_lab),
                                 np.bincount(flat, weights=np.cos(rad_lon), minlength=n_lab)))

    pairs = adjacency_pairs(lab)
    nbrs: list[set[int]] = [set() for _ in range(n_lab)]
    for a, b in pairs.tolist():
        nbrs[a].add(b)
        nbrs[b].add(a)
    coastal = [any(kind_of_lab[q] == 1 for q in nbrs[i]) if i < F else False for i in range(n_lab)]

    pairs_land = [(a, b) for a, b in pairs.tolist() if a < F and b < F]
    cen = np.deg2rad(np.stack([mlat[:F], mlon[:F]], axis=1))
    states = group_states(feats, area[:F], pairs_land, target_states, cen)
    state_rows = []
    state_of_feat: dict[int, str] = {}
    used_codes: dict[str, int] = {}
    for mem in sorted(states, key=lambda m: feats[m[0]].code):
        # representative = largest unit by pixels (ties: code); region name when the unit has one
        lead = max(mem, key=lambda i: (npx[i], [-ord(c) for c in feats[i].code]))
        f = feats[lead]
        nm, nm_ko = (f.region, f.region) if f.region and all(feats[i].region == f.region for i in mem) else (f.name, f.name_ko)
        base = f"{f.adm0}_{slug(nm) or slug(f.code)}"
        k = used_codes.get(base, 0) + 1
        used_codes[base] = k
        code = base if k == 1 else f"{base}_{k}"
        for i in mem:
            state_of_feat[i] = code
        state_rows.append({"code": code, "name": nm, "name_ko": nm_ko, "adm0": f.adm0,
                           "province_uids": sorted(int(lab_uid[i]) for i in mem)})
    state_rows.sort(key=lambda s: s["code"])

    provinces = []
    for d in range(n_lab):
        i = int(order_uid[d])
        if i < F:
            f = feats[i]
            kind, name, name_ko, adm0, sc = "land", f.name, f.name_ko, f.adm0, state_of_feat[i]
        elif i < F + S:
            s = seeds[i - F]
            kind, name, name_ko, adm0, sc = "sea", s["name"], s.get("name_ko", s["name"]), "", ""
        else:
            _, name, name_ko = lake_names[i - F - S]
            kind, adm0, sc = "lake", "", ""
        provinces.append({
            "uid": int(lab_uid[i]), "code": lab_code[i], "kind": kind, "state_code": sc,
            "name": name, "name_ko": name_ko, "adm0": adm0,
            "lat": round(float(mlat[i]), 4), "lon": round(float(mlon[i]), 4),
            "area_km2": round(float(area[i]), 1), "pixels": int(npx[i]), "coastal": bool(coastal[i]),
            "neighbors": sorted(int(lab_uid[q]) for q in nbrs[i]),
        })

    sea_uid = {s["code"]: uid_of_code[s["code"]] for s in seeds}
    canals = []
    for c in seas.get("canals", []):
        x0, y0 = pixel_of_latlon(np.array([c["lat"]]), np.array([c["lon"]]), w, h)
        win = lab[max(0, int(y0[0]) - 2): int(y0[0]) + 3, :][:, [(int(x0[0]) + d) % w for d in range(-2, 3)]]
        land_uids = sorted({int(lab_uid[v]) for v in np.unique(win).tolist() if v < F})
        canals.append({"code": c["code"], "name": c["name"], "name_ko": c.get("name_ko", c["name"]),
                       "sea_a": sea_uid[c["sea_a"]], "sea_b": sea_uid[c["sea_b"]],
                       "land_province_uids": land_uids, "lat": c["lat"], "lon": c["lon"]})
    sea_links = build_sea_links(lab, kind_of_lab, lab_uid, F, seeds, seas, w, h)
    linked = {(ln["a"], ln["b"]) for ln in sea_links}
    for c in canals:
        if (min(c["sea_a"], c["sea_b"]), max(c["sea_a"], c["sea_b"])) in linked:
            raise SystemExit(f"canal {c['code']}: its two seas are already linked by sea, the canal would change nothing")

    # Masks
    from PIL import Image, ImageDraw

    is_land = (lab < F)
    coast = np.zeros((h, w), dtype=np.uint8)
    for a, b in ((is_land, np.roll(is_land, 1, axis=1)), (is_land, np.roll(is_land, -1, axis=1))):
        coast[a & ~b] = 255
    coast[:-1][is_land[:-1] & ~is_land[1:]] = 255
    coast[1:][is_land[1:] & ~is_land[:-1]] = 255
    rivers_img = Image.new("L", (w, h), 0)
    rdraw = ImageDraw.Draw(rivers_img)
    rivers = read_rivers(source_dir, river_max_scalerank)
    for ln in rivers:
        rdraw.line(_to_px(ln, w, h), fill=255, width=1)

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "id_map": ("earth_provinces.png", Image.fromarray(encode_uid_rgb(uid_map), mode="RGB")),
        "coast": ("earth_coast_mask.png", Image.fromarray(coast, mode="L")),
        "rivers": ("earth_rivers_mask.png", rivers_img),
    }
    shas = {}
    for key, (name, im) in files.items():
        im.save(out_dir / name, format="PNG", compress_level=9, optimize=False)
        shas[key] = sha256_file(out_dir / name)

    geo = {
        "schema": SCHEMA_ID, "map_id": map_id, "width": w, "height": h, "projection": "equirectangular",
        "id_map": {"file": "earth_provinces.png", "sha256": shas["id_map"]},
        "masks": {"coast": {"file": "earth_coast_mask.png", "sha256": shas["coast"]},
                  "rivers": {"file": "earth_rivers_mask.png", "sha256": shas["rivers"]}},
        "source": {"dataset": "Natural Earth 10m admin-1 / lakes / rivers", "admin1_version": "5.1.1",
                   "tool": TOOL_VERSION, "state_grouping": "auto_modern_admin1_v1",
                   "target_states": target_states, "lake_min_px": lake_min_px,
                   "river_max_scalerank": river_max_scalerank,
                   "credit": "Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com."},
        "provinces": provinces, "states": state_rows, "canals": canals, "sea_links": sea_links,
    }
    (out_dir / GEO_JSON_NAME).write_text(json.dumps(geo, ensure_ascii=False, indent=1), encoding="utf-8")
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    reg["codes"] = dict(sorted(reg["codes"].items(), key=lambda kv: kv[1]))
    registry_path.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")

    if sources_path is not None:
        write_ledger(source_dir, out_dir, sources_path, [GEO_JSON_NAME] + [n for n, _ in files.values()])

    load_geo(out_dir)  # the contract check; raises on any problem
    stats = {
        "land": F, "sea": S, "lake": len(kept_lakes), "inland_water": len(inland_names),
        "sea_links": len(sea_links), "straits": sum(1 for ln in sea_links if ln["kind"] == "strait"),
        "states": len(state_rows), "zero_pixel_fixed": len(missing), "small_water_absorbed": absorbed,
        "rivers": len(rivers), "seconds": round(time.perf_counter() - t0, 1),
        "bytes": {n: (out_dir / n).stat().st_size for n in [GEO_JSON_NAME] + [n for n, _ in files.values()]},
    }
    return stats


def build_sea_links(lab: np.ndarray, kind_of_lab: np.ndarray, lab_uid: np.ndarray, F: int, seeds: list[dict],
                    seas: dict, w: int, h: int) -> list[dict]:
    """A05: navigable links between sea nodes (sorted by uid pair).

    open_sea: the two nodes share at least open_sea_min_contact_px pixels of water boundary.
    strait:   a natural passage listed in sea_nodes.json "straits"; its location must be within
              strait_max_distance_px of water of both seas (checked here, so the list follows the map).
    Narrower pixel contacts are not navigable on their own."""
    min_contact = int(seas.get("open_sea_min_contact_px", 16))
    max_dist = int(seas.get("strait_max_distance_px", 12))
    is_sea = kind_of_lab == 1
    contact: dict[tuple[int, int], int] = {}
    for a, b in ((lab[:, :-1], lab[:, 1:]), (lab[:-1, :], lab[1:, :]), (lab[:, -1:], lab[:, :1])):
        m = (a != b) & is_sea[a] & is_sea[b]
        lo, hi = np.minimum(a[m], b[m]).astype(np.int64), np.maximum(a[m], b[m]).astype(np.int64)
        keys, cnt = np.unique(lo * (len(kind_of_lab) + 1) + hi, return_counts=True)
        for k, n in zip(keys.tolist(), cnt.tolist(), strict=True):
            pair = divmod(k, len(kind_of_lab) + 1)
            contact[pair] = contact.get(pair, 0) + int(n)
    links: dict[tuple[int, int], dict] = {}
    for (la, lb), n in contact.items():
        if n >= min_contact:
            ua, ub = sorted((int(lab_uid[la]), int(lab_uid[lb])))
            links[(ua, ub)] = {"a": ua, "b": ub, "kind": "open_sea", "contact_px": n}
    lab_of_code = {s["code"]: F + i for i, s in enumerate(seeds)}
    for st in seas.get("straits", []):
        for key in ("sea_a", "sea_b"):
            if st[key] not in lab_of_code:
                raise SystemExit(f"strait {st['code']}: unknown sea {st[key]}")
        la, lb = lab_of_code[st["sea_a"]], lab_of_code[st["sea_b"]]
        x0, y0 = pixel_of_latlon(np.array([st["lat"]]), np.array([st["lon"]]), w, h)
        x0, y0 = int(x0[0]), int(y0[0])
        ys = slice(max(0, y0 - max_dist), min(h, y0 + max_dist + 1))
        win = lab[ys][:, [(x0 + d) % w for d in range(-max_dist, max_dist + 1)]]
        missing = [st[k] for k, lv in (("sea_a", la), ("sea_b", lb)) if not np.any(win == lv)]
        if missing:
            raise SystemExit(f"strait {st['code']} ({st['lat']}, {st['lon']}): no water of {missing} within {max_dist} px")
        ua, ub = sorted((int(lab_uid[la]), int(lab_uid[lb])))
        links[(ua, ub)] = {"a": ua, "b": ub, "kind": "strait", "contact_px": contact.get((min(la, lb), max(la, lb)), 0),
                           "code": st["code"], "name": st["name"], "name_ko": st.get("name_ko", st["name"]),
                           "lat": st["lat"], "lon": st["lon"], "width_km": st.get("width_km")}
    return [links[k] for k in sorted(links)]


def write_ledger(source_dir: Path, out_dir: Path, sources_path: Path, outputs: list[str]) -> None:
    """assets/manifest/earth_assets.json + assets/THIRD_PARTY_ASSETS.md (design v4.1 9.9.5 ledger)."""
    src = json.loads(sources_path.read_text(encoding="utf-8"))
    assets_root = out_dir.parents[1] if len(out_dir.parents) >= 2 else out_dir
    rows = []
    for s in src["sources"]:
        z = source_dir / f"{s['asset_id']}.zip"
        actual = hashlib.sha256(z.read_bytes()).hexdigest() if z.is_file() else ""
        if actual and actual != s["original_sha256"]:
            raise SystemExit(f"{z.name}: SHA-256 {actual} does not match {sources_path.name}")
        used = s["asset_id"] in (ADMIN1, LAKES, RIVERS)
        rows.append({
            **s, "provider": src["provider"], "author_credit": src["credit"], "license_id": src["license_id"],
            "license_url": src["license_url"], "redistribution_status": "allowed (public domain)",
            "retrieval_date": src["retrieval_date"], "original_sha256_checked": bool(actual),
            "used_by_build": used,
            "note": "" if used else "downloaded for reference; v1 derives the coastline from the ID map",
            "observed_or_inferred": "observed (cartographic data)",
            "source_coordinate_system": "WGS84 lon/lat degrees",
        })
    outs = []
    for name in outputs:
        p = out_dir / name
        outs.append({"file": f"{out_dir.name}/{name}", "output_sha256": sha256_file(p), "bytes": p.stat().st_size,
                     "conversion_tool": TOOL_VERSION, "derived_from": [ADMIN1, LAKES] + ([RIVERS] if "rivers" in name else []),
                     "license_id": "public-domain (derived from Natural Earth)"})
    manifest = {"version": 1, "map_id": MAP_ID, "sources": rows, "outputs": outs}
    mdir = assets_root / "manifest"
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "earth_assets.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [
        "# Third-party assets",
        "",
        "Map data: **Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.**",
        "Natural Earth data is in the public domain (https://www.naturalearthdata.com/about/terms-of-use/).",
        "Machine-readable ledger: `assets/manifest/earth_assets.json`. Build: `tools/build_earth_map.py`.",
        "",
        "| Source | Version | Download | SHA-256 (zip) | Used |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['asset_id']} | {r['version']} | {r['download_url']} | `{r['original_sha256']}` | {'yes' if r['used_by_build'] else 'reference only'} |")
    lines += ["", "| Output | SHA-256 | Bytes |", "|---|---|---|"]
    for o in outs:
        lines.append(f"| `assets/maps/{o['file']}` | `{o['output_sha256']}` | {o['bytes']:,} |")
    lines += ["", "Changes: rasterized to a 4096x2048 equirectangular province ID map, admin-1 regions grouped into",
              "states by a modern automatic rule, oceans split into named sea nodes, small lakes merged (see the tool).", ""]
    (assets_root / "THIRD_PARTY_ASSETS.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source-dir", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=ROOT / "assets" / "maps" / "earth")
    ap.add_argument("--registry", type=Path, default=ROOT / "data" / "geo" / "province_uid_registry.json")
    ap.add_argument("--seas", type=Path, default=ROOT / "data" / "geo" / "sea_nodes.json")
    ap.add_argument("--sources", type=Path, default=ROOT / "data" / "geo" / "earth_sources.json")
    ap.add_argument("--width", type=int, default=4096)
    ap.add_argument("--height", type=int, default=2048)
    ap.add_argument("--target-states", type=int, default=600)
    ap.add_argument("--lake-min-px", type=int, default=64)
    a = ap.parse_args()
    stats = build(a.source_dir, a.out, a.registry, a.seas, a.sources, a.width, a.height, a.target_states, a.lake_min_px)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
