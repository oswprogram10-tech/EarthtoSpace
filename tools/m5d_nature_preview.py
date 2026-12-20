"""M5-D nature placement preview: reproducible samples in a few representative zones (external tool).

    .venv/Scripts/python -m tools.m5d_nature_preview fetch --cache DIR [--lock]
    .venv/Scripts/python -m tools.m5d_nature_preview run --cache DIR --out DIR [--catalog FILE]

Never loaded by the game. It places catalog entries in a 1.5 km window of each zone in
tools/m5d_preview/nature_zones.json from real elevation (AWS Terrain Tiles, SHA-256 locked, local cache only),
the slope and the coast distance derived from it, and the zone's climate class:

* exclusions: climate group / moisture (arid vs humid), water and a water buffer, elevation band, slope limit,
  coast-distance band
* near view (``near_window_m`` square at the zone centre): every placement, drawn with the entry's own
  LOD0 model; the tool never simplifies a model or invents a silhouette
* far view (whole window): instanced, one draw call per entry, thinned deterministically to the entry's
  ``far_cap_per_km2``
* entries marked ``dense_use: "hold"`` (the heaviest model, the fir, until it is verified) are capped at
  HOLD_MAX_PER_HA (an integer count, 56 per 225 ha) and HOLD_FAR_CAP whatever the catalog asks, keep a true
  distance of HOLD_MIN_SPACING_M between their own copies, and keep later entries out of crown_radius_m

The default catalog (tools/m5d_preview/nature_probe_catalog.json) holds rule probes only: no species, no
models. The real 56-entry catalog must follow tools/m5d_preview/nature_catalog.schema.json.
Same zones + same catalog + same tiles give byte-identical placements (``placements_sha256``).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import sys
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PREVIEW = ROOT / "tools" / "m5d_preview"
ZONES_FILE = PREVIEW / "nature_zones.json"
PROBES_FILE = PREVIEW / "nature_probe_catalog.json"
EARTH_M = 40_075_016.686
TILE = 256
MOSAIC = 3  # 3 x 3 tiles centred on the zone's tile
HOLD_MAX_PER_HA = 0.25  # TODO(balance): sparse ceiling for a held (unverified heavy) model
HOLD_FAR_CAP = 25.0  # TODO(balance): instances per km2 in far views for a held model
HOLD_MIN_SPACING_M = 60.0
MOISTURE = {"A": "humid", "C": "humid", "D": "humid", "E": "polar", "BS": "semi_arid", "BW": "arid"}


# ----------------------------------------------------------------------------- data
def load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def moisture_of(koppen: str) -> str:
    return MOISTURE[koppen[:2]] if koppen.startswith("B") else MOISTURE[koppen[0]]


def validate_catalog(cat: dict) -> list[dict]:
    """Minimal checks of the schema's required fields (the JSON schema file documents them in full)."""
    entries = cat.get("entries")
    if cat.get("schema") != "ets.m5d.nature_catalog/1" or not isinstance(entries, list) or not entries:
        raise ValueError("catalog: schema ets.m5d.nature_catalog/1 with a non-empty entries list expected")
    seen = set()
    for e in entries:
        for k in ("id", "kind", "climates", "moisture", "elevation_m", "slope_max_deg", "spacing_m",
                  "density_per_ha", "far_cap_per_km2", "priority", "dense_use", "lod"):
            if k not in e:
                raise ValueError(f"catalog entry {e.get('id')!r}: missing {k}")
        if e["id"] in seen:
            raise ValueError(f"catalog: duplicate id {e['id']}")
        seen.add(e["id"])
        if e["kind"] not in ("probe", "model"):
            raise ValueError(f"{e['id']}: kind must be probe or model")
        if e["kind"] == "model" and not all(e["lod"].get(k) for k in ("lod0", "far")):
            raise ValueError(f"{e['id']}: a model entry needs its own lod0 and far files")
        if e["kind"] == "probe" and any(e["lod"].get(k) for k in ("lod0", "lod1", "far")):
            raise ValueError(f"{e['id']}: a probe has no model files")
        if e["dense_use"] not in ("allowed", "hold"):
            raise ValueError(f"{e['id']}: dense_use must be allowed or hold")
    if cat.get("expected_entries") and cat["expected_entries"] != len(entries):
        raise ValueError(f"catalog: {len(entries)} entries, expected {cat['expected_entries']}")
    return sorted(entries, key=lambda e: (e["priority"], e["id"]))


def effective(e: dict) -> dict:
    """The density limits actually used: a held entry stays sparse whatever the catalog asks.

    spacing_m is the grid step, and for a held entry the minimum true distance between its own copies;
    footprint_m is the ground the object itself covers, which later entries avoid. Keeping the footprint at
    the catalog value stops a held tree from punching a 60 m clearing into everything placed after it (the
    crown keep-out is crown_radius_m, see place)."""
    if e["dense_use"] != "hold":
        return {"density_per_ha": e["density_per_ha"], "far_cap_per_km2": e["far_cap_per_km2"],
                "spacing_m": e["spacing_m"], "footprint_m": e["spacing_m"]}
    return {"density_per_ha": min(e["density_per_ha"], HOLD_MAX_PER_HA),
            "far_cap_per_km2": min(e["far_cap_per_km2"], HOLD_FAR_CAP),
            "spacing_m": max(e["spacing_m"], HOLD_MIN_SPACING_M), "footprint_m": e["spacing_m"]}


# ----------------------------------------------------------------------------- tiles
def tile_of(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    return int((lon + 180.0) / 360.0 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def mosaic_tiles(zone: dict, z: int) -> list[tuple[int, int, int]]:
    cx, cy = tile_of(zone["lat"], zone["lon"], z)
    return [(z, cx + dx, cy + dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1)]


def fetch(cache: Path, lock: bool) -> int:
    zones = load_json(ZONES_FILE)
    cache.mkdir(parents=True, exist_ok=True)
    z = zones["dem"]["zoom"]
    for zone in zones["zones"]:
        hashes = zone.setdefault("tiles_sha256", {})
        for t in mosaic_tiles(zone, z):
            key = "/".join(map(str, t))
            path = cache / f"{key.replace('/', '_')}.png"
            if not path.is_file():
                url = zones["dem"]["url_template"].format(z=t[0], x=t[1], y=t[2])
                with urllib.request.urlopen(url, timeout=60) as r:
                    path.write_bytes(r.read())
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if lock:
                hashes[key] = digest
            elif hashes.get(key) != digest:
                raise ValueError(f"{zone['id']} tile {key}: SHA-256 {digest} differs from the lock")
    if lock:
        ZONES_FILE.write_text(json.dumps(zones, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"tiles ok: {sum(len(zn['tiles_sha256']) for zn in zones['zones'])}")
    return 0


def decode(png: bytes) -> np.ndarray:
    from PIL import Image

    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(np.float64)
    return a[..., 0] * 256.0 + a[..., 1] + a[..., 2] / 256.0 - 32768.0


def zone_dem(zone: dict, z: int, cache: Path) -> tuple[np.ndarray, float, tuple[float, float]]:
    """Elevation mosaic [768, 768] (north up), metres per pixel, and the zone centre in mosaic pixels."""
    rows = []
    tiles = mosaic_tiles(zone, z)
    for r in range(MOSAIC):
        row = []
        for c in range(MOSAIC):
            t = tiles[r * MOSAIC + c]
            key = "/".join(map(str, t))
            data = (cache / f"{key.replace('/', '_')}.png").read_bytes()
            if hashlib.sha256(data).hexdigest() != zone["tiles_sha256"][key]:
                raise ValueError(f"{zone['id']} tile {key}: SHA-256 differs from the lock")
            row.append(decode(data))
        rows.append(np.hstack(row))
    dem = np.vstack(rows)
    n = 2 ** z
    px_m = EARTH_M * math.cos(math.radians(zone["lat"])) / (n * TILE)
    x0, y0 = tiles[0][1], tiles[0][2]
    fx = ((zone["lon"] + 180.0) / 360.0 * n - x0) * TILE
    fy = ((1 - math.asinh(math.tan(math.radians(zone["lat"]))) / math.pi) / 2 * n - y0) * TILE
    return dem, px_m, (fx, fy)


# ----------------------------------------------------------------------------- terrain fields
def slope_deg(dem: np.ndarray, px_m: float) -> np.ndarray:
    gy, gx = np.gradient(dem, px_m)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def distance_to(mask: np.ndarray, px_m: float) -> np.ndarray:
    """Chamfer (3-4) distance in metres from each cell to the nearest True cell (inf if none)."""
    big = 1e12
    d = np.where(mask, 0.0, big)
    a, b = 1.0, math.sqrt(2.0)
    h, w = d.shape
    for _ in range(2):
        for y in range(h):  # forward
            row = d[y]
            if y:
                up = d[y - 1]
                row = np.minimum(row, up + a)
                row[1:] = np.minimum(row[1:], up[:-1] + b)
                row[:-1] = np.minimum(row[:-1], up[1:] + b)
            for x in range(1, w):  # left neighbour (sequential)
                if row[x - 1] + a < row[x]:
                    row[x] = row[x - 1] + a
            d[y] = row
        for y in range(h - 1, -1, -1):  # backward
            row = d[y]
            if y < h - 1:
                dn = d[y + 1]
                row = np.minimum(row, dn + a)
                row[1:] = np.minimum(row[1:], dn[:-1] + b)
                row[:-1] = np.minimum(row[:-1], dn[1:] + b)
            for x in range(w - 2, -1, -1):
                if row[x + 1] + a < row[x]:
                    row[x] = row[x + 1] + a
            d[y] = row
    return np.where(d >= big / 2, np.inf, d * px_m)


SEA_LEVEL_M = 0.5  # TODO(balance): terrarium fills shallow sea with 0..0.2 m; below this is sea


def sea_mask(dem: np.ndarray) -> np.ndarray:
    """Sea from the DEM: below SEA_LEVEL_M, then a 3 x 3 majority so the checkered 0 / 0.1 m fill of shallow
    sea reads as one water body. Inland lakes and rivers are not in the DEM (see report)."""
    raw = (dem < SEA_LEVEL_M).astype(np.int32)
    p = np.pad(raw, 1, mode="edge")
    votes = sum(p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1))
    return votes >= 5


def fields(dem: np.ndarray, px_m: float) -> dict[str, np.ndarray]:
    water = sea_mask(dem)
    return {"elevation": dem, "slope": slope_deg(dem, px_m), "water": water,
            "coast_m": distance_to(water, px_m) if water.any() else np.full(dem.shape, np.inf)}


def suitability(e: dict, zone: dict, f: dict[str, np.ndarray], px_m: float) -> tuple[np.ndarray, dict]:
    """Boolean mask of allowed cells and the share of cells each rule removed (rules applied in order)."""
    ok = np.ones(f["elevation"].shape, dtype=bool)
    removed = {}

    def apply(name: str, keep: np.ndarray | bool) -> None:
        nonlocal ok
        before = int(ok.sum())
        ok = ok & keep
        removed[name] = before - int(ok.sum())

    climate_ok = any(zone["koppen"].startswith(c) for c in e["climates"]) and moisture_of(zone["koppen"]) in e["moisture"]
    apply("climate", climate_ok)
    buf = e.get("water_buffer_m", 0.0)
    apply("water", ~f["water"] & (f["coast_m"] > buf if buf else True))
    lo, hi = e["elevation_m"]
    apply("elevation", (f["elevation"] >= lo) & (f["elevation"] <= hi))
    apply("slope", f["slope"] <= e["slope_max_deg"])
    if e.get("coast_m"):
        c0, c1 = e["coast_m"]
        apply("coast_distance", (f["coast_m"] >= c0) & (f["coast_m"] <= c1))
    return ok, removed


# ----------------------------------------------------------------------------- placement
def seed_of(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "little")


def hold_cap(window_m: float) -> int:
    """Integer ceiling for a held entry in the whole window: floor(HOLD_MAX_PER_HA * area), 56 for 225 ha."""
    return int(math.floor(HOLD_MAX_PER_HA * (window_m / 100.0) ** 2 + 1e-9))


def _window_cells(ok: np.ndarray, px_m: float, x0: float, y0: float, window_m: float) -> int:
    h, w = ok.shape
    r0, c0 = int(np.clip(y0 / px_m, 0, h - 1)), int(np.clip(x0 / px_m, 0, w - 1))
    return int(np.count_nonzero(ok[r0:int((y0 + window_m) / px_m) + 1, c0:int((x0 + window_m) / px_m) + 1]))


def place(zone: dict, entries: list[dict], f: dict[str, np.ndarray], px_m: float, centre: tuple[float, float],
          window_m: float, seed: int) -> tuple[np.ndarray, dict]:
    """Placements in the window around the zone centre: structured array (entry, x_m, y_m, elevation, slope,
    scale, yaw), x east and y south of the window's north-west corner.

    Entries go in priority order, each from its own random stream (seed, entry id), so adding or removing an
    entry never shifts the others. A later entry never lands inside an earlier placement's footprint, nor
    closer than crown_radius_m (true distance) to an earlier entry that declares a crown.

    A held entry (dense_use "hold") is placed by dart throwing instead of the jittered grid: true
    centre-to-centre distance >= its spacing (at least HOLD_MIN_SPACING_M) between its own copies, and an
    integer count of at most floor(min(density, HOLD_MAX_PER_HA) * allowed hectares) and hold_cap(window).
    """
    h, w = f["elevation"].shape
    occ_res = 2.0
    n_occ = int(window_m / occ_res)
    occ = np.zeros((n_occ, n_occ), dtype=bool)
    out, stats = [], {}
    crowns = np.zeros((0, 3))  # x, y, radius of earlier entries that declare a crown
    cx_m, cy_m = centre[0] * px_m, centre[1] * px_m
    x0, y0 = cx_m - window_m / 2, cy_m - window_m / 2

    def cells_of(xs, ys):
        col = np.clip(((x0 + xs) / px_m).astype(int), 0, w - 1)
        row = np.clip(((y0 + ys) / px_m).astype(int), 0, h - 1)
        return row, col

    def clear_of_crowns(xs, ys):
        if not crowns.shape[0]:
            return np.ones(xs.shape, dtype=bool)
        d = np.hypot(xs[:, None] - crowns[None, :, 0], ys[:, None] - crowns[None, :, 1])
        return (d >= crowns[None, :, 2]).all(axis=1)

    def mark(x, y, r_cells):
        ox, oy = int(x / occ_res), int(y / occ_res)
        occ[max(0, oy - r_cells):oy + r_cells + 1, max(0, ox - r_cells):ox + r_cells + 1] = True

    for k, e in enumerate(entries):
        lim = effective(e)
        ok, removed = suitability(e, zone, f, px_m)
        rng = np.random.Generator(np.random.PCG64(seed_of(str(seed), e["id"])))
        r_cells = max(1, int(round(lim["footprint_m"] * 0.5 / occ_res)))
        allowed = _window_cells(ok, px_m, x0, y0, window_m)
        placed_xy = []
        if e["dense_use"] == "hold":
            spacing = lim["spacing_m"]
            target = min(hold_cap(window_m),
                         int(math.floor(lim["density_per_ha"] * allowed * px_m * px_m / 1e4 + 1e-9)))
            n_try = 64 * max(target, 1) + 256
            xs, ys = rng.uniform(0.0, window_m, size=(2, n_try))
            scale, yaw = rng.uniform(0.85, 1.15, size=n_try), rng.uniform(0.0, 360.0, size=n_try)
            row, col = cells_of(xs, ys)
            cand = ok[row, col] & clear_of_crowns(xs, ys)
            mine = np.zeros((0, 2))
            for i in np.flatnonzero(cand):
                if len(placed_xy) >= target:
                    break
                if occ[int(ys[i] / occ_res), int(xs[i] / occ_res)]:
                    continue
                if mine.shape[0] and np.hypot(mine[:, 0] - xs[i], mine[:, 1] - ys[i]).min() < spacing:
                    continue
                mine = np.vstack([mine, [xs[i], ys[i]]])
                placed_xy.append(i)
        else:
            spacing = lim["spacing_m"]
            grid = np.arange(spacing / 2, window_m, spacing)
            gx, gy = np.meshgrid(grid, grid)
            jitter = rng.uniform(-0.45, 0.45, size=(2, *gx.shape)) * spacing
            xs, ys = (gx + jitter[0]).ravel(), (gy + jitter[1]).ravel()
            keep_p = min(1.0, lim["density_per_ha"] * spacing * spacing / 1e4)
            draw = rng.uniform(size=xs.shape)
            scale = rng.uniform(0.85, 1.15, size=xs.shape)
            yaw = rng.uniform(0.0, 360.0, size=xs.shape)
            inside = (xs >= 0) & (ys >= 0) & (xs < window_m) & (ys < window_m)
            xs, ys = np.clip(xs, 0, window_m - 1e-6), np.clip(ys, 0, window_m - 1e-6)
            row, col = cells_of(xs, ys)
            cand = (draw < keep_p) & inside & ok[row, col] & clear_of_crowns(xs, ys)
            for i in np.flatnonzero(cand):
                if occ[int(ys[i] / occ_res), int(xs[i] / occ_res)]:
                    continue
                mark(xs[i], ys[i], r_cells)
                placed_xy.append(i)
        for i in placed_xy:
            if e["dense_use"] == "hold":
                mark(xs[i], ys[i], r_cells)
            out.append((k, xs[i], ys[i], f["elevation"][row[i], col[i]], f["slope"][row[i], col[i]], scale[i], yaw[i]))
        if e.get("crown_radius_m") and placed_xy:
            idx = np.array(placed_xy)
            crowns = np.vstack([crowns, np.column_stack([xs[idx], ys[idx], np.full(idx.size, float(e["crown_radius_m"]))])])
        stats[e["id"]] = {"placed": len(placed_xy), "removed_cells_mosaic": removed, "allowed_cells_window": allowed,
                          "effective": lim, "held": e["dense_use"] == "hold"}
        if e["dense_use"] == "hold":
            stats[e["id"]].update(cap=hold_cap(window_m), target=target, min_spacing_m=spacing)
    dt = np.dtype([("entry", "i4"), ("x_m", "f8"), ("y_m", "f8"), ("elevation", "f8"), ("slope", "f8"),
                   ("scale", "f8"), ("yaw", "f8")])
    return np.array(out, dtype=dt), stats


def far_view(pl: np.ndarray, entries: list[dict], window_m: float) -> tuple[np.ndarray, list[dict]]:
    """Instanced far view: per entry keep at most far_cap_per_km2 * area, chosen by a fixed hash rank."""
    area_km2 = (window_m / 1000.0) ** 2
    keep = np.zeros(pl.shape[0], dtype=bool)
    calls = []
    for k, e in enumerate(entries):
        idx = np.flatnonzero(pl["entry"] == k)
        cap = int(effective(e)["far_cap_per_km2"] * area_km2)
        if idx.size == 0:
            continue
        rank = np.array([hashlib.sha256(f"{e['id']}|{pl['x_m'][i]:.3f}|{pl['y_m'][i]:.3f}".encode()).digest()[:8]
                         for i in idx], dtype="S8")
        chosen = idx[np.argsort(rank, kind="stable")[:cap]]
        keep[chosen] = True
        calls.append({"entry": e["id"], "instances": int(chosen.size), "of": int(idx.size), "cap": cap,
                      "mesh": e["lod"].get("far") or "(probe: no far mesh)"})
    return keep, calls


def near_view(pl: np.ndarray, entries: list[dict], window_m: float, near_m: float) -> tuple[np.ndarray, list[dict]]:
    lo, hi = (window_m - near_m) / 2, (window_m + near_m) / 2
    inside = (pl["x_m"] >= lo) & (pl["x_m"] < hi) & (pl["y_m"] >= lo) & (pl["y_m"] < hi)
    rows = []
    for k, e in enumerate(entries):
        n = int(np.count_nonzero(inside & (pl["entry"] == k)))
        if n:
            rows.append({"entry": e["id"], "instances": n,
                         "mesh": e["lod"].get("lod0") or "(probe: no model, silhouette not verifiable)"})
    return inside, rows


# ----------------------------------------------------------------------------- images
def hillshade(dem: np.ndarray, px_m: float) -> np.ndarray:
    gy, gx = np.gradient(dem, px_m)
    az, alt = math.radians(315), math.radians(45)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    v = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return np.clip(v, 0, 1)


def panel(zone: dict, entries: list[dict], f: dict, px_m: float, centre, window_m: float, near_m: float,
          pl: np.ndarray, far_keep: np.ndarray, near_in: np.ndarray, size: int = 420):
    from PIL import Image, ImageDraw

    h, w = f["elevation"].shape
    c0 = int(centre[0] - window_m / 2 / px_m)
    r0 = int(centre[1] - window_m / 2 / px_m)
    n = int(window_m / px_m)
    rs, cs = slice(max(0, r0), min(h, r0 + n)), slice(max(0, c0), min(w, c0 + n))
    shade = hillshade(f["elevation"], px_m)[rs, cs]
    water = f["water"][rs, cs]
    steep = f["slope"][rs, cs] > 35.0
    base = np.stack([0.55 + 0.4 * shade] * 3, axis=-1)
    base[water] = (0.36, 0.55, 0.72)
    base[steep & ~water] = base[steep & ~water] * (1.0, 0.72, 0.72)
    img = Image.fromarray((base * 255).astype(np.uint8)).resize((size, size), Image.Resampling.NEAREST)
    far = img.copy()
    d = ImageDraw.Draw(far)
    s = size / window_m
    for p in pl[far_keep]:
        col = tuple(entries[p["entry"]]["preview_rgb"])
        x, y = p["x_m"] * s, p["y_m"] * s
        d.point((x, y), fill=col) if entries[p["entry"]]["kind"] == "model" else d.rectangle((x - 1, y - 1, x + 1, y + 1), fill=col)
    lo = (window_m - near_m) / 2
    d.rectangle((lo * s, lo * s, (lo + near_m) * s, (lo + near_m) * s), outline=(255, 255, 255))
    near = Image.new("RGB", (size, size))
    zoom = size / near_m
    sub = img.crop((int(lo * s), int(lo * s), int((lo + near_m) * s), int((lo + near_m) * s))).resize((size, size))
    near.paste(sub)
    dn = ImageDraw.Draw(near)
    for p in pl[near_in]:
        e = entries[p["entry"]]
        x, y = (p["x_m"] - lo) * zoom, (p["y_m"] - lo) * zoom
        r = max(2.0, effective(e)["spacing_m"] * 0.25 * zoom * p["scale"])
        dn.ellipse((x - r, y - r, x + r, y + r), outline=tuple(e["preview_rgb"]), width=2)
        if e["kind"] == "probe":  # an outline only: never a stand-in model
            dn.line((x - r * 0.6, y - r * 0.6, x + r * 0.6, y + r * 0.6), fill=tuple(e["preview_rgb"]))
    for im, title in ((img, "terrain: water blue, slope>35 red"), (far, f"far: instanced, capped ({int(far_keep.sum())})"),
                      (near, f"near {int(near_m)} m: all ({int(near_in.sum())}) PROBE = no model")):
        dd = ImageDraw.Draw(im)
        dd.rectangle((0, 0, size, 14), fill=(0, 0, 0))
        dd.text((3, 2), title, fill=(255, 235, 140))
    sheet = Image.new("RGB", (size * 3 + 8, size + 22), (18, 18, 22))
    ImageDraw.Draw(sheet).text((4, 4), f"{zone['id']}  {zone['koppen']} ({moisture_of(zone['koppen'])})  window {int(window_m)} m  PREVIEW ONLY",
                               fill=(235, 235, 235))
    for i, im in enumerate((img, far, near)):
        sheet.paste(im, (i * (size + 4), 22))
    return sheet


def legend(entries: list[dict]):
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (1268, 18 + 16 * ((len(entries) + 2) // 3)), (18, 18, 22))
    d = ImageDraw.Draw(im)
    for i, e in enumerate(entries):
        x, y = 6 + (i % 3) * 420, 6 + (i // 3) * 16
        d.rectangle((x, y + 2, x + 10, y + 12), fill=tuple(e["preview_rgb"]))
        d.text((x + 16, y), f"{e['id']}{'  [HOLD]' if e['dense_use'] == 'hold' else ''}", fill=(230, 230, 230))
    return im


# ----------------------------------------------------------------------------- run
def run(cache: Path, out: Path, catalog_path: Path) -> dict:
    zones = load_json(ZONES_FILE)
    cat = load_json(catalog_path)
    entries = validate_catalog(cat)
    cat_sha = hashlib.sha256(Path(catalog_path).read_bytes()).hexdigest()
    out.mkdir(parents=True, exist_ok=True)
    window, near_m, z = zones["window_m"], zones["near_window_m"], zones["dem"]["zoom"]
    report = {"tool": "tools/m5d_nature_preview.py", "catalog": str(Path(catalog_path).name), "catalog_sha256": cat_sha,
              "catalog_kind": sorted({e["kind"] for e in entries}), "zones": {}}
    sheets = []
    for zone in zones["zones"]:
        dem, px_m, centre = zone_dem(zone, z, cache)
        f = fields(dem, px_m)
        seed = seed_of(zone["id"], cat_sha, *sorted(zone["tiles_sha256"].values()))
        pl, stats = place(zone, entries, f, px_m, centre, window, seed)
        far_keep, calls = far_view(pl, entries, window)
        near_in, near_rows = near_view(pl, entries, window, near_m)
        n_win = int(window / px_m)
        r0, c0 = int(centre[1] - n_win / 2), int(centre[0] - n_win / 2)
        win = (slice(r0, r0 + n_win), slice(c0, c0 + n_win))
        report["zones"][zone["id"]] = {
            "koppen": zone["koppen"], "moisture": moisture_of(zone["koppen"]), "px_m": round(px_m, 3),
            "window": {"water_pct": round(100 * float(f["water"][win].mean()), 2),
                       "slope_gt35_pct": round(100 * float((f["slope"][win] > 35).mean()), 2),
                       "elevation_m": [round(float(dem[win].min()), 1), round(float(dem[win].max()), 1)]},
            "seed": seed, "placements": int(pl.shape[0]),
            "placements_sha256": hashlib.sha256(pl.tobytes()).hexdigest(),
            "far": {"draw_calls": len(calls), "instances": int(far_keep.sum()), "calls": calls},
            "near": {"instances": int(near_in.sum()), "rows": near_rows},
            "entries": stats,
            "violations": violations(pl, entries, f, px_m, centre, window, zone),
        }
        np.savez_compressed(out / f"{zone['id']}_placements.npz", placements=pl)
        sheet = panel(zone, entries, f, px_m, centre, window, near_m, pl, far_keep, near_in)
        sheet.save(out / f"{zone['id']}.png", optimize=True)
        sheets.append(sheet)
    from PIL import Image

    lg = legend(entries)
    all_ = Image.new("RGB", (sheets[0].width, sum(s.height for s in sheets) + lg.height), (18, 18, 22))
    y = 0
    for s in sheets:
        all_.paste(s, (0, y))
        y += s.height
    all_.paste(lg, (0, y))
    all_.save(out / "zones_contact.png", optimize=True)
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def min_pair_distance(xy: np.ndarray) -> float:
    if xy.shape[0] < 2:
        return math.inf
    d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
    np.fill_diagonal(d, np.inf)
    return float(d.min())


def violations(pl, entries, f, px_m, centre, window, zone) -> dict:
    """Re-check every placement against its own rules with true distances (must all be 0)."""
    h, w = f["elevation"].shape
    x0 = centre[0] * px_m - window / 2
    y0 = centre[1] * px_m - window / 2
    col = np.clip(((x0 + pl["x_m"]) / px_m).astype(int), 0, w - 1)
    row = np.clip(((y0 + pl["y_m"]) / px_m).astype(int), 0, h - 1)
    bad = {"water": 0, "slope": 0, "elevation": 0, "climate": 0, "coast_distance": 0,
           "hold_count": 0, "hold_spacing_pairs": 0, "crown_intrusions": 0}
    xy_all = np.column_stack([pl["x_m"], pl["y_m"]])
    for k, e in enumerate(entries):
        m = pl["entry"] == k
        if not m.any():
            continue
        r, c = row[m], col[m]
        bad["water"] += int(np.count_nonzero(f["water"][r, c] | (f["coast_m"][r, c] <= e.get("water_buffer_m", 0.0))))
        bad["slope"] += int(np.count_nonzero(f["slope"][r, c] > e["slope_max_deg"]))
        lo, hi = e["elevation_m"]
        bad["elevation"] += int(np.count_nonzero((f["elevation"][r, c] < lo) | (f["elevation"][r, c] > hi)))
        if not (any(zone["koppen"].startswith(cl) for cl in e["climates"]) and moisture_of(zone["koppen"]) in e["moisture"]):
            bad["climate"] += int(m.sum())
        if e.get("coast_m"):
            cm = f["coast_m"][r, c]
            bad["coast_distance"] += int(np.count_nonzero((cm < e["coast_m"][0]) | (cm > e["coast_m"][1])))
        xy = xy_all[m]
        if e["dense_use"] == "hold":
            bad["hold_count"] += max(0, int(m.sum()) - hold_cap(window))
            sp = effective(e)["spacing_m"]
            d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
            bad["hold_spacing_pairs"] += int(np.count_nonzero(np.triu(d < sp, 1)))
        if e.get("crown_radius_m"):
            later = pl["entry"] > k
            if later.any():
                d = np.hypot(xy_all[later, None, 0] - xy[None, :, 0], xy_all[later, None, 1] - xy[None, :, 1])
                bad["crown_intrusions"] += int(np.count_nonzero((d < float(e["crown_radius_m"])).any(axis=1)))
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("fetch")
    a.add_argument("--cache", required=True, type=Path)
    a.add_argument("--lock", action="store_true", help="write the tile hashes into nature_zones.json")
    b = sub.add_parser("run")
    b.add_argument("--cache", required=True, type=Path)
    b.add_argument("--out", required=True, type=Path)
    b.add_argument("--catalog", type=Path, default=PROBES_FILE)
    ns = ap.parse_args(argv)
    if ns.cmd == "fetch":
        return fetch(ns.cache, ns.lock)
    rep = run(ns.cache, ns.out, ns.catalog)
    print(json.dumps({z: {"placements": v["placements"], "far_instances": v["far"]["instances"],
                          "far_draw_calls": v["far"]["draw_calls"], "near": v["near"]["instances"],
                          "violations": sum(v["violations"].values()), "sha": v["placements_sha256"][:16]}
                      for z, v in rep["zones"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
