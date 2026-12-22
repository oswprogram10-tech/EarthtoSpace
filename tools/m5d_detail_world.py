"""M5-D detail map: world regions beyond the three reviewed Joseon pilots (external builder).

    .venv/Scripts/python tools/m5d_detail_world.py fetch --cache local_data/m5d_dem [--lock]
    .venv/Scripts/python tools/m5d_detail_world.py build --cache local_data/m5d_dem [--kit DIR] [--out DIR] [--only ID ...]
    .venv/Scripts/python tools/m5d_detail_world.py report          (what each region can show per year, no data needed)

Regions: tools/m5d_detail/regions_world.json. Which model may stand where and when: the asset registry
(assets/manifest/detail_map_assets.json) through game/renderer/detail_map/selection.py; nothing here picks a
model the registry does not allow for exactly that state and year.

* "settlement" regions go through tools.m5d_detail_map.build unchanged (roads, houses with doors joined to a
  road, level sites, fields as ground, nature), once per year that has an approved dwelling style. A year
  without one gets no scene and the reason is recorded.
* "natural" regions hold the real terrain, the sea and the approved nature of the climate. No house, road,
  field, facility or river: there is no approved model or source for them in the repository.

Writes <id>.json, <id>_terrain.npz and summary_world.json next to the pilots' scenes; the pilots' files and
summary.json are never touched. Same inputs give the same layout_sha256. Never loaded by the simulation, the
saves or the globe.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from game.renderer.detail_map.selection import read_registry, scene_problems, select, state_uid  # noqa: E402
from tools import m5d_detail_map as dm  # noqa: E402
from tools import m5d_nature_preview as nat  # noqa: E402

REGIONS_FILE = dm.DETAIL / "regions_world.json"
TEAMS = ("EUR", "ASI", "AFR", "SAM", "NAO")
NATURAL_KEYS = ("houses", "roads", "fields", "facilities")
SUMMARY = "summary_world.json"


def load_regions(path: Path | None = None) -> dict:
    cfg = json.loads((path or REGIONS_FILE).read_text(encoding="utf-8"))
    if cfg.get("schema") != "ets.m5d.detail_regions/1":
        raise ValueError("regions: schema ets.m5d.detail_regions/1 expected")
    ids = [r["id"] for r in cfg["regions"]]
    if len(ids) != len(set(ids)):
        raise ValueError("regions: duplicate id")
    for r in cfg["regions"]:
        if r["kind"] not in cfg["kinds"]:
            raise ValueError(f"{r['id']}: unknown kind {r['kind']}")
        if r["kind"] == "natural" and {"mix", "main_road", "field_target_ha", "building_facilities"} & set(r):
            raise ValueError(f"{r['id']}: a natural region holds no houses, roads, fields or facilities")
    return cfg


class YearStates:
    """Which bound state or status area of a year (approved SB-05 bindings) owns the map cell under a lat/lon."""

    def __init__(self, year: int):
        from game.geo.map_data import data_dir

        self.year = year
        self.uid = np.load(data_dir("world_1836") / "world_1836_uid.npz")["uid"]
        self.h, self.w = self.uid.shape
        self.state_of_piece: dict[int, str] = {}
        self.region_uid: dict[str, int] = {}
        self.binding_sha = {}
        for t in TEAMS:
            d = json.loads((data_dir("bindings") / t / f"state_binding_{year}.json").read_text(encoding="utf-8"))
            self.binding_sha[t] = d["content_sha256"]
            for s in d["states"] + d["areas"]:
                self.region_uid[s["code"]] = int(s["region_uid"])
                for p in s["piece_uids"]:
                    self.state_of_piece[int(p)] = s["code"]

    pieces = dm.StateMap.pieces
    states = dm.StateMap.states


def scene_years(region: dict, reg: dict) -> tuple[list[int], dict[str, str]]:
    """(years with a scene, {year: why not}) by the registry."""
    ok, why = [], {}
    for y in reg["eras"]:
        code = region["states"].get(str(y), "")
        if not code:
            why[str(y)] = "이 해의 주 코드가 정해지지 않았습니다"
            continue
        sel = select(y, code, region["koppen"], reg)
        if region["kind"] == "settlement" and not sel.dwellings:
            why[str(y)] = sel.reason
        elif not sel.nature:
            why[str(y)] = f"기후 {region['koppen']}에 승인된 자연물 모델이 없습니다"
        else:
            ok.append(y)
    return ok, why


def needed_files(region: dict, reg: dict) -> list[dict]:
    """Registry slots that name one of this region's states: the exact files still missing."""
    codes = {str(y): c for y, c in region["states"].items()}
    out = []
    for r in reg["required_files"]:
        for y, pats in r["states"].items():
            c = codes.get(y, "")
            if c and any(c == p or (p.endswith("*") and c.startswith(p[:-1])) for p in pats):
                out.append({"id": r["id"], "label": r["label"], "files": r["files"], "why": r["why"]})
                break
    return out


def fetch(cache: Path, lock: bool, path: Path | None = None) -> int:
    path = path or REGIONS_FILE
    cfg = load_regions(path)
    dem = dm.load_states()["dem"]
    cache.mkdir(parents=True, exist_ok=True)
    n = 0
    for r in cfg["regions"]:
        tiles = r.setdefault("tiles_sha256", {})
        for t in nat.mosaic_tiles(r, dem["zoom"]):
            key = "/".join(map(str, t))
            p = cache / f"{key.replace('/', '_')}.png"
            if not p.is_file():
                with urllib.request.urlopen(dem["url_template"].format(z=t[0], x=t[1], y=t[2]), timeout=60) as u:
                    p.write_bytes(u.read())
            digest = dm.sha_file(p)
            if lock:
                tiles[key] = digest
            elif tiles.get(key) != digest:
                raise ValueError(f"{r['id']} tile {key}: SHA-256 {digest} differs from the lock")
            n += 1
        if lock and "placement_seed" not in r:
            r["placement_seed"] = dm.placement_seed(r)
    if lock:
        path.write_text(json.dumps(cfg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"tiles ok: {n}")
    return 0


def _catalog(region: dict, nature: tuple[str, ...]) -> dict:
    cat = json.loads((dm.DETAIL / region["nature_catalog"]).read_text(encoding="utf-8"))
    cat = dict(cat, entries=[e for e in cat["entries"] if e["lod"]["lod0"].split(":", 1)[1] in nature])
    if not cat["entries"]:
        raise ValueError(f"{region['id']}: no catalog entry is approved for {region['koppen']}")
    return cat


def _settlement(region: dict, year: int, sel, cache: Path, kit: Path, tmp: Path) -> dict:
    """One year of a settlement region through the pilots' own builder."""
    models = {m for mix in region["mix"].values() for m in mix}
    if not models <= set(sel.dwellings):
        raise ValueError(f"{region['id']} {year}: not approved for this state and year: {sorted(models - set(sel.dwellings))}")
    cfg = dm.load_states()
    drop = ("kind", "states", "nature_catalog", "climate_from", "mix_note")
    cfg["states"] = [dict({k: v for k, v in region.items() if k not in drop}, state=region["states"][str(year)])]
    sf, cf = tmp / "states.json", tmp / "catalog.json"
    sf.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    cf.write_text(json.dumps(_catalog(region, sel.nature), ensure_ascii=False), encoding="utf-8")
    dm.build(cache, kit, tmp / "out", states_file=sf, catalog_file=cf)
    return json.loads((tmp / "out" / f"{region['id']}.json").read_text(encoding="utf-8"))


def _natural(region: dict, years: list[int], maps: dict, sel, cache: Path, kit: Path, tmp: Path) -> dict:
    """Terrain, sea and nature only; the same for every year (nature has no date, the DEM is the modern one)."""
    cfg = copy.deepcopy(dm.load_states())
    if region.get("drainage") == "off":
        cfg["drainage"]["min_area_km2"] = float("inf")
    man = json.loads((kit / "kit_manifest.json").read_text(encoding="utf-8"))
    cat = _catalog(region, sel.nature)
    entries = nat.validate_catalog(cat)
    missing = [e["id"] for e in entries if e["lod"]["lod0"].split(":", 1)[1] not in man["models"]]
    if missing:
        raise ValueError(f"{region['id']}: not in the model kit: {', '.join(missing)} (rebuild it with tools/m5d_detail_kit.py)")
    for e in entries:
        e["_model"] = e["lod"]["lod0"].split(":", 1)[1]
        e["_r"] = man["models"][e["_model"]]["footprint_r_m"]
    T = dm.Terrain(region, cfg, cache)
    seed = dm.placement_seed(region)
    empty = SimpleNamespace(houses=[], roads=[], fields=[], facilities=[])
    rows, nstats = dm.nature(region, T, empty, entries, seed, T.W)
    c = T.W / 2
    lat, lon = T.latlon(np.array([c]), np.array([c]))
    first = maps[years[0]]
    code = region["states"][str(years[0])]
    scene = {
        "schema": dm.SCENE_SCHEMA, "id": region["id"], "state": code, "region_uid": first.region_uid[code],
        "name": region["name"], "koppen": region["koppen"], "setting": "natural", "settlement": "",
        "architecture": "", "blocked_assets": region["blocked_assets"], "window_m": T.W,
        "centre_latlon": [round(float(lat[0]), 6), round(float(lon[0]), 6)],
        "terrain": {"px_m": round(T.px, 4), "voids_filled": T.voids, "step_m": dm.TERRAIN_STEP_M, "file": f"{region['id']}_terrain.npz"},
        "anchor": [c, c], "roads": [], "houses": [], "fields": [], "facilities": [], "crossings": [],
        "hydrology": {"source": "none", "historical_1836": False, "why": region.get("drainage_why", "")},
        "nature": rows, "nature_models": {e["id"]: e["_model"] for e in entries},
        "stream_ok_entries": sorted(e["id"] for e in entries if e.get("stream_ok")),
        "shore_ok_entries": sorted(e["id"] for e in entries if e.get("shore_ok")),
        "crop_layer": {"status": "not_placed", "note": "no field in a natural scene"},
        "regional_assets": {"houses": "승인된 지역 주거 모델 없음 — 집·길·밭을 그리지 않음",
                            "nature": f"승인 자연물 중 기후 {region['koppen']}에 맞는 일반 형태만 (특정 종·연대 아님)",
                            "ground_only": [], "not_placed": list(region["blocked_assets"])},
        "nature_stats": nstats, "seed": seed,
        "inputs": {"placement_seed": seed, "tiles_sha256": region["tiles_sha256"],
                   "rules_semantic_sha256": dm.semantic_sha({k: v for k, v in cfg.items() if k != "states"}
                                                            | {"drainage": region.get("drainage", "")}),
                   "catalog_semantic_sha256": dm.catalog_semantic_sha(cat)}}
    if region.get("ground_base"):
        scene["ground_base"] = list(region["ground_base"])
    scene["validation"] = dm.validate(scene, T, first, man, cfg)
    for g in nstats["groups"].values():
        for k, n in g["violations"].items():
            scene["validation"][f"nature_{k}"] = scene["validation"].get(f"nature_{k}", 0) + int(n)
    body = json.dumps({k: scene[k] for k in ("roads", "houses", "fields", "facilities", "nature")}, sort_keys=True)
    scene["layout_sha256"] = hashlib.sha256(body.encode()).hexdigest()
    scene["plan_sha256"] = dm.plan_sha(scene)
    D = T.drawn
    (tmp / "out").mkdir(parents=True, exist_ok=True)
    np.savez_compressed(tmp / "out" / f"{region['id']}_terrain.npz", heights=D.heights, water=D.water, stream=D.stream,
                        step_m=np.float32(dm.TERRAIN_STEP_M), heights_natural=D.heights)  # nothing is graded here
    return scene


def _state_cells(region: dict, year: int, S: YearStates) -> dict:
    """The world-layer states under the window (a boundary record): the centre must be the region's state."""
    half = float(dm.load_states()["window_m"]) / 2
    k = nat.EARTH_M * np.cos(np.radians(region["lat"])) / 360.0
    g = np.arange(-half, half + 1, 100.0)
    gx, gy = np.meshgrid(g, g)
    lat = region["lat"] - gy.ravel() / (nat.EARTH_M / 360.0)
    lon = region["lon"] + gx.ravel() / k
    return {"centre": S.states(np.array([region["lat"]]), np.array([region["lon"]]))[0],
            "window": sorted({s or "none" for s in S.states(lat, lon)})}


def build(cache: Path, kit: Path, out: Path, only: list[str] | None = None, regions_file: Path | None = None,
          reg: dict | None = None) -> dict:
    cfg = load_regions(regions_file)
    reg = reg or read_registry()
    if not (kit / "kit_manifest.json").is_file():
        raise FileNotFoundError(f"model kit missing: {kit / 'kit_manifest.json'} (run tools/m5d_detail_kit.py with the approved ZIPs)")
    out.mkdir(parents=True, exist_ok=True)
    maps = {y: YearStates(y) for y in reg["eras"]}
    sp = out / SUMMARY
    summary = {"tool": "tools/m5d_detail_world.py", "regions": {}}
    if only and sp.is_file():
        summary = json.loads(sp.read_text(encoding="utf-8"))
    summary.update(regions_sha256=dm.sha_file(regions_file or REGIONS_FILE),
                   bindings_sha256={str(y): m.binding_sha for y, m in maps.items()})
    for r in cfg["regions"]:
        if only and r["id"] not in only:
            continue
        years, why = scene_years(r, reg)
        cells = {str(y): _state_cells(r, y, maps[y]) for y in reg["eras"]}
        for y, c in cells.items():
            if c["centre"] != r["states"].get(y):
                raise ValueError(f"{r['id']}: in {y} the window lies in {c['centre']}, not {r['states'].get(y)}")
        for old in (out / f"{r['id']}.json", out / f"{r['id']}_terrain.npz"):
            old.unlink(missing_ok=True)  # this tool's own earlier output of the same region
        by_year = {str(y): r["states"][str(y)] for y in years}
        uids = {y: maps[int(y)].region_uid[c] for y, c in by_year.items()}
        for y, c in by_year.items():
            if state_uid(int(y), c, reg) != uids[y]:
                raise ValueError(f"{r['id']} {y}: the registry's uid of {c} is not the binding's {uids[y]}")
        rec = {"kind": r["kind"], "states_by_year": by_year, "region_uid_by_year": uids,
               "unavailable": why, "world_layer_states": cells, "needed_files": needed_files(r, reg)}
        summary["regions"][r["id"]] = rec
        if not years:
            print(f"{r['id']}: no scene ({'; '.join(f'{y}: {w}' for y, w in why.items())})")
            continue
        if r["kind"] == "settlement" and len(years) > 1:
            raise ValueError(f"{r['id']}: more than one settlement year needs its own region id")
        sel = select(years[0], r["states"][str(years[0])], r["koppen"], reg)
        with tempfile.TemporaryDirectory(prefix="m5d_world_") as td:
            tmp = Path(td)
            if r["kind"] == "settlement":
                scene = _settlement(r, years[0], sel, cache, kit, tmp)
            else:
                scene = _natural(r, years, maps, sel, cache, kit, tmp)
            scene.update(region_kind=r["kind"], states_by_year=by_year, region_uid_by_year=uids,
                         selection={"style": sel.style, "match": sel.match, "registry_schema": reg["schema"],
                                    "climate": r["koppen"], "climate_confidence": r["climate_confidence"],
                                    "climate_from": r["climate_from"]})
            for y in years:
                bad = scene_problems(scene, y, r["states"][str(y)], reg)
                if bad:
                    raise ValueError(f"{r['id']} {y}: {'; '.join(bad)}")
            shutil.copyfile(tmp / "out" / f"{r['id']}_terrain.npz", out / f"{r['id']}_terrain.npz")
            (out / f"{r['id']}.json").write_text(json.dumps(scene, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        by = {}
        for n in scene["nature"]:
            by[n["e"]] = by.get(n["e"], 0) + 1
        hm = {}
        for h in scene["houses"]:
            hm[h["model"]] = hm.get(h["model"], 0) + 1
        rec.update(counts={**{k: len(scene[k]) for k in NATURAL_KEYS}, "nature": len(scene["nature"]),
                           "houses_by_model": hm, "nature_by_entry": dict(sorted(by.items()))},
                   validation=scene["validation"], layout_sha256=scene["layout_sha256"], plan_sha256=scene["plan_sha256"])
        print(f"{r['id']} {years}: houses {len(scene['houses'])} roads {len(scene['roads'])} fields {len(scene['fields'])} "
              f"nature {len(scene['nature'])} bad={sum(scene['validation'].values())}")
    sp.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return summary


def report() -> int:
    reg = read_registry()
    for r in load_regions()["regions"]:
        ok, why = scene_years(r, reg)
        print(f"{r['id']} ({r['kind']}): 장면 있음 {ok or '없음'}")
        for y, w in why.items():
            print(f"  {y}: {w}")
        for n in needed_files(r, reg):
            print(f"  필요: {n['label']} — {', '.join(n['files'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--cache", type=Path, required=True)
    f.add_argument("--lock", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--cache", type=Path, required=True)
    b.add_argument("--kit", type=Path, default=dm.DEFAULT_KIT)
    b.add_argument("--out", type=Path, default=dm.DEFAULT_OUT)
    b.add_argument("--only", nargs="*")
    sub.add_parser("report")
    a = ap.parse_args(argv)
    if a.cmd == "report":
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        return report()
    if a.cmd == "fetch":
        return fetch(a.cache, a.lock)
    s = build(a.cache, a.kit, a.out, a.only)
    return 2 if any(sum(v.get("validation", {}).values()) for v in s["regions"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
