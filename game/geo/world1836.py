"""ETS-M4-1-WORLD-APPLY-01: the confirmed 1836 world province layer (render / hover / pick / selection).

The bundled Earth grid is shared by 1836, 1957 and 2035. Display and state tables
vary by year. See docs/sb05/earth-audit.md for the historical terrain model.

Resolution rule:
- every land province of the layer is one piece of one confirmed partition inside exactly one base
  province: its parent UID; restored-water pieces are lakes of the layer with no owner;
- the simulation, saves, the scenario's state lists and the state-split tool use base UIDs only; a layer
  province resolves to its parent, a base UID to all of its pieces. The layer never adds owners,
  population or states: a piece shows whatever its parent has in the running game (or nothing).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from game.geo.schema import KIND_CODE, GeoData, GeoDataError, parse_geo

LAYER_SCHEMA = "ets_1836_world_layer/1"
ENV_PATH = "EARTHTOSPACE_1836_WORLD_LAYER"
from game.geo.map_data import LOCAL_DIRS, data_dir  # noqa: E402

DEFAULT_DIR = data_dir("world_1836")  # what the game reads (shipped assets unless EARTHTOSPACE_MAP_DATA=local)
LOCAL_DIR = LOCAL_DIRS["world_1836"]  # where the 1836 builders write
BUILD_HINT = "python tools/check_public_maps.py"


class WorldLayerError(Exception):
    """The 1836 layer is missing, damaged or made for another base map; str(exc) says why."""


@dataclass(frozen=True)
class WorldLayer:
    geo: GeoData  # earth_geo/1 tables of the layer
    uid_map: np.ndarray  # int32 [H, W] layer uid per cell
    parent_uid: np.ndarray  # int64 [P] base uid each layer province resolves to (water pieces: their land parent)
    parent_dense: np.ndarray  # int32 [P] base dense index for land provinces, -1 for sea / lake / restored water
    meta: dict
    dense_map: np.ndarray | None = None  # dense index per cell (computed once, reused by the globe)
    folder: Path | None = None  # where the layer was read from (its read-only binding lives beside it)

    def base_uid_of_dense(self, dense: int) -> int:
        return int(self.parent_uid[dense]) if 0 <= dense < self.parent_uid.shape[0] else -1

    def children_of_base(self, base_dense: int) -> np.ndarray:
        return np.flatnonzero(self.parent_dense == int(base_dense))


def layer_disabled() -> bool:
    """Developer/test switch: EARTHTOSPACE_1836_WORLD_LAYER=off shows the base map in 1836 games."""
    return os.environ.get(ENV_PATH, "").strip().lower() == "off"


def layer_dir() -> Path:
    p = os.environ.get(ENV_PATH, "")
    return Path(p) if p else DEFAULT_DIR


def dense_grid(geo: GeoData, uid_map: np.ndarray) -> np.ndarray:
    """uid per cell -> dense index per cell (-1 unknown), through a uid lookup table (uids < 2**24):
    the same result as schema.dense_id_map, without sorting searches over every cell."""
    lut = np.full(1 << 24, -1, dtype=np.int32)
    lut[geo.province_uid.astype(np.int64)] = np.arange(geo.n_provinces, dtype=np.int32)
    u = uid_map.astype(np.int64, copy=False)
    out = np.full(u.shape, -1, dtype=np.int32)
    ok = (u >= 0) & (u < (1 << 24))
    out[ok] = lut[u[ok]]
    return out


def _grid_sha(a: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(a).astype("<i4").tobytes()).hexdigest()


def load_world_layer(base_geo: GeoData, base_uid_map: np.ndarray, folder: Path | None = None) -> WorldLayer:
    folder = layer_dir() if folder is None else Path(folder)
    mpath, gpath, upath = folder / "world_1836_meta.json", folder / "world_1836_geo.json", folder / "world_1836_uid.npz"
    for p in (mpath, gpath, upath):
        if not p.is_file():
            raise WorldLayerError(f"not built ({p.name} missing in {folder})")
    meta = json.loads(mpath.read_text(encoding="utf-8"))
    if meta.get("schema") != LAYER_SCHEMA:
        raise WorldLayerError(f"unknown layer schema {meta.get('schema')!r}")
    want = str(base_geo.raw.get("id_map", {}).get("sha256", ""))
    if not want or meta.get("base_province_image_sha256") != want:
        raise WorldLayerError("made for another base province map")
    with np.load(upath, allow_pickle=False) as z:
        uid_map = z["uid"].astype(np.int32)
    if uid_map.shape != base_uid_map.shape:
        raise WorldLayerError(f"grid {uid_map.shape} != base map {base_uid_map.shape}")
    if _grid_sha(uid_map) != meta.get("uid_grid_sha256"):
        raise WorldLayerError("uid grid hash differs from its meta (damaged or edited)")
    gbytes = gpath.read_bytes()
    if meta.get("geo_json_sha256") and hashlib.sha256(gbytes).hexdigest() != meta["geo_json_sha256"]:
        raise WorldLayerError("layer tables differ from their meta (damaged or edited)")
    raw = json.loads(gbytes.decode("utf-8"))
    try:
        geo = parse_geo(raw)
    except GeoDataError as exc:
        raise WorldLayerError(f"layer tables break the map contract: {exc}") from exc
    if uid_map.shape != (geo.height, geo.width):
        raise WorldLayerError(f"id map is {uid_map.shape}, table says {(geo.height, geo.width)}")
    # the pixel checks of schema.validate_id_map, on the dense grid kept for the globe
    ld = dense_grid(geo, uid_map)
    if np.any(uid_map == 0):
        raise WorldLayerError(f"{int(np.count_nonzero(uid_map == 0))} cells have uid 0")
    if np.any(ld < 0):
        raise WorldLayerError(f"{len(np.unique(uid_map[ld < 0]))} uids in the map are not in the table")
    if np.any(np.bincount(ld.reshape(-1), minlength=geo.n_provinces) == 0):
        raise WorldLayerError("some provinces of the table have no cell")
    rows = raw["provinces"]
    parent_uid = np.array([int(r.get("parent_uid", r["uid"])) for r in rows], dtype=np.int64)
    pd_ = base_geo.dense_of(parent_uid)
    if np.any(pd_ < 0):
        raise WorldLayerError(f"{int(np.count_nonzero(pd_ < 0))} provinces point to a parent missing from the base map")
    land = geo.province_kind == KIND_CODE["land"]
    base_land = base_geo.province_kind[pd_] == KIND_CODE["land"]
    if np.any(land & ~base_land):
        raise WorldLayerError("a land province of the layer has a sea/lake parent")
    parent_dense = np.where(land, pd_, -1).astype(np.int32)
    # every land cell of the layer lies inside its parent (pieces never cross base edges)
    bd = dense_grid(base_geo, base_uid_map)
    sel = parent_dense[ld] >= 0
    if not np.array_equal(parent_dense[ld][sel], bd[sel]):
        raise WorldLayerError("a layer province crosses the edge of its parent province")
    # every base land province is still represented by at least one piece (land or restored water)
    covered = np.zeros(base_geo.n_provinces, bool)
    covered[pd_] = True
    missing = np.flatnonzero((base_geo.province_kind == KIND_CODE["land"]) & ~covered)
    if missing.size:
        raise WorldLayerError(f"{missing.size} base provinces have no piece in the layer")
    return WorldLayer(geo, uid_map, parent_uid, parent_dense, meta, ld, folder)


def try_load_world_layer(base_geo: GeoData, base_uid_map: np.ndarray,
                         folder: Path | None = None) -> tuple[WorldLayer | None, str]:
    """Never raises: (layer, "") or (None, reason)."""
    try:
        return load_world_layer(base_geo, base_uid_map, folder), ""
    except WorldLayerError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - unreadable file etc.: reported, the base map is used
        return None, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------- write side (builder + tests)
EARTH_R_KM = 6371.0088


def compose_layer_tables(world: np.ndarray, base_raw: dict, attrs: dict[int, dict],
                         components: dict[int, int] | None = None) -> tuple[dict, list[str]]:
    """earth_geo/1 tables of a layer uid grid. attrs: layer uid -> {kind ("land"|"lake"), parent_uid,
    unchanged, role, source, group, ...} for every piece; other uids must be base sea/lake provinces.
    Returns (geo json dict, base states left without land)."""
    grid = world.shape
    base_rows = {int(p["uid"]): p for p in base_raw["provinces"]}
    all_uids, winv, wcount = np.unique(world, return_inverse=True, return_counts=True)
    ys = np.repeat(np.arange(grid[0]), grid[1])
    xs = np.tile(np.arange(grid[1]), grid[0])
    la = np.deg2rad(90.0 - (ys + 0.5) * 180.0 / grid[0])
    lo = np.deg2rad((xs + 0.5) * 360.0 / grid[1] - 180.0)
    dlon = np.deg2rad(360.0 / grid[1])
    top = np.deg2rad(90.0 - np.arange(grid[0]) * 180.0 / grid[0])
    bot = np.deg2rad(90.0 - (np.arange(grid[0]) + 1) * 180.0 / grid[0])
    cell_area = (EARTH_R_KM ** 2 * dlon * (np.sin(top) - np.sin(bot)))[ys]
    winv = winv.reshape(-1)
    area_u = np.bincount(winv, weights=cell_area)
    vx = np.bincount(winv, weights=np.cos(la) * np.sin(lo) * cell_area)
    vy = np.bincount(winv, weights=np.sin(la) * cell_area)
    vz = np.bincount(winv, weights=np.cos(la) * np.cos(lo) * cell_area)
    norm = np.sqrt(vx ** 2 + vy ** 2 + vz ** 2)
    norm[norm == 0] = 1.0
    c_lat = np.degrees(np.arcsin(np.clip(vy / norm, -1, 1)))
    c_lon = np.degrees(np.arctan2(vx / norm, vz / norm))
    a = np.concatenate([world.ravel(), world[:-1].ravel()])
    b = np.concatenate([np.roll(world, -1, axis=1).ravel(), world[1:].ravel()])
    d = a != b
    lo_ = np.minimum(a[d], b[d]).astype(np.int64)
    hi_ = np.maximum(a[d], b[d]).astype(np.int64)
    pairs = np.unique(lo_ << 32 | hi_)
    nbrs: dict[int, list[int]] = {int(u): [] for u in all_uids}
    for x_, y_ in zip((pairs >> 32).tolist(), (pairs & 0xFFFFFFFF).tolist(), strict=True):
        nbrs[x_].append(y_)
        nbrs[y_].append(x_)
    kind_of = {int(u): (attrs[int(u)]["kind"] if int(u) in attrs else base_rows[int(u)]["kind"]) for u in all_uids}
    state_of_base = {int(p["uid"]): p.get("state_code", "") for p in base_raw["provinces"]}
    provinces, members = [], {}
    for i, u in enumerate(int(v) for v in all_uids):
        k = kind_of[u]
        row = {"uid": u, "kind": k, "lat": round(float(c_lat[i]), 5), "lon": round(float(c_lon[i]), 5),
               "area_km2": round(float(area_u[i]), 3), "pixels": int(wcount[i]), "neighbors": sorted(nbrs[u])}
        if components is not None:
            row["components"] = int(components.get(u, 0))
        if u in attrs:
            at = attrs[u]
            par = int(at["parent_uid"])
            base = base_rows[par]
            same = bool(at.get("unchanged"))
            row.update({"code": base["code"] if same else f"p1836.{u:06x}",
                        "name": base.get("name", "") if same else "", "name_ko": base.get("name_ko", "") if same else "",
                        "adm0": base.get("adm0", ""), **{kk: vv for kk, vv in at.items() if kk != "kind"}})
            row["state_code"] = state_of_base[par] if k == "land" else ""
            if k == "land":
                members.setdefault(row["state_code"], []).append(u)
        else:
            base = base_rows[u]
            if base["kind"] == "land":
                raise WorldLayerError(f"base land province {u} is still in the layer without a piece record")
            row.update({"code": base["code"], "name": base.get("name", ""), "name_ko": base.get("name_ko", ""),
                        "adm0": base.get("adm0", ""), "parent_uid": u, "role": base["kind"], "unchanged": True,
                        "source": "base", "group": "", "state_code": ""})
        # same rule as the base map: a land province touching the sea (lakes do not make a coast)
        row["coastal"] = bool(k == "land" and any(kind_of[n] == "sea" for n in row["neighbors"]))
        provinces.append(row)
    states = [{**{kk: vv for kk, vv in s.items() if kk != "province_uids"}, "province_uids": sorted(members[s["code"]])}
              for s in base_raw["states"] if members.get(s["code"])]
    dropped = [s["code"] for s in base_raw["states"] if not members.get(s["code"])]
    geo_raw = {
        "schema": base_raw["schema"], "map_id": base_raw["map_id"], "width": grid[1], "height": grid[0],
        "projection": "equirectangular", "layer": LAYER_SCHEMA,
        "id_map": {"file": "world_1836_uid.npz", "sha256": ""},
        "masks": base_raw.get("masks", {}), "source": {**base_raw.get("source", {}), "layer": "1836 confirmed world provinces"},
        "provinces": provinces, "states": states,
        "canals": base_raw.get("canals", []), "sea_links": base_raw.get("sea_links", []),
    }
    parse_geo(geo_raw)  # the contract holds before anything is written
    return geo_raw, dropped


def write_layer(out: Path, world: np.ndarray, geo_raw: dict, meta: dict, registry: dict | None = None) -> None:
    """Write the layer files atomically, one by one (uid grid, tables, registry, meta last)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "world_1836_uid.tmp.npz"
    np.savez_compressed(tmp, uid=np.ascontiguousarray(world, dtype=np.int32))
    os.replace(tmp, out / "world_1836_uid.npz")
    sha = _grid_sha(world)
    geo_raw["id_map"]["sha256"] = sha
    meta["uid_grid_sha256"] = sha
    files = [("world_1836_geo.json", geo_raw)] + ([("uid_registry.json", registry)] if registry is not None else [])
    for name, obj in files:
        t = out / (name + ".tmp")
        t.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(t, out / name)
    h = hashlib.sha256((out / "world_1836_geo.json").read_bytes()).hexdigest()
    meta["geo_json_sha256"] = h
    t = out / "world_1836_meta.json.tmp"
    t.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(t, out / "world_1836_meta.json")
