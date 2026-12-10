r"""Build data/scenario_1836.json (M4-2, m4_earth_subset) from the history tables and the earth map.

Inputs:
  data/history/1836/owners.json     who held which admin-1 provinces, grouped into historical states
  data/history/1836/countries.json  population per state (thousands) and country figures (TODO(balance))
  data/scenario_1957.json           economic template (the tuned per-region structure of an Earth state)
  assets/maps/earth/                the province map

Economy v1 (TODO(balance)): every state copies the 1957 Earth-state structure scaled by its population.
One 1836 building level is a tenth of a template level, so levels stay whole numbers; anachronistic
goods are swapped for 19th-century ones (no spaceports, no power grid, no electronics). Transport edges
come from game.geo.transport (internal / border / port-to-port sea, Arctic iced, no canals in 1836).

Usage: .venv\\Scripts\\python tools/build_scenario_1836.py [--out data/scenario_1836.json] [--check]
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.geo.history import resolve_ownership  # noqa: E402
from game.geo.schema import latlon_of_pixel, load_geo  # noqa: E402
from game.geo.transport import plan_transport  # noqa: E402

ICE_1836 = ["sea.arctic", "sea.barents", "sea.kara", "sea.east_siberian", "sea.beaufort"]
LEVEL_FRACTION = 10  # one 1836 level = 1/10 of a 1957 template level
PROFESSION_SHARE = {"FARMER": 0.62, "LABORER": 0.20, "MINER": 0.05, "MACHINIST": 0.07, "ENGINEER": 0.02, "CLERK": 0.04}

# template building key -> 1836 replacement (name, tier, inputs, outputs); quantities are per template level
BUILDINGS_1836 = {
    "building.earth_farm": ("농장", "INDUSTRY", None, None),
    "building.earth_mine": ("탄광·철광산", "INDUSTRY", None,
                            {"goods.iron": 35.0, "goods.coal": 25.0}),
    "building.earth_steel_mill": ("제철소", "INDUSTRY", {"goods.iron": 25.0, "goods.coal": 5.0},
                                  {"goods.steel": 55.0, "goods.tools": 22.0, "goods.furniture": 450.0}),
    "building.earth_hitech_fab": ("매뉴팩처(직물·잡화)", "INDUSTRY", {"goods.coal": 6.0, "goods.iron": 10.0},
                                  {"goods.clothes": 260.0, "goods.pharmaceuticals": 250.0}),
    "building.earth_power_plant": ("도시 서비스(가스등·상수)", "INDUSTRY", {"goods.coal": 2.0},
                                   {"local.services": 600.0, "local.transportation": 400.0}),
    "building.construction_sector": ("건설 부문", "INDUSTRY", {"goods.steel": 20.0, "goods.tools": 6.0}, None),
}
# B2 pop v2 (design 8.3.38): the class that owns each kind of POP-owned building, and the salaried
# classes carved out of the producers. Shares and their basis: data/history/1836/pop_v2.json.
POP_V2_OWNER_CLASS = {"building.earth_farm": "ARISTOCRAT", "building.earth_mine": "CAPITALIST",
                      "building.earth_steel_mill": "CAPITALIST"}
POP_V2_SALARIED = ("BUREAUCRAT", "OFFICER_SOLDIER", "ACADEMIC", "CLERGYMAN")
PRICE_OVERRIDES_1836 = {"grain": 20.0, "iron": 40.0, "steel": 90.0, "packaged_food": 50.0}


def _template_pop_owner_profession(tpl: dict, tpl_region: dict) -> dict[int, str]:
    """1957 POP owner {"pop_id": id} (M42-012; was a legacy "index") -> the profession of that pop, for
    the owners used by the template region. They must be the template region's own pops."""
    where = {int(p["id"]): (r["code"], p["profession"]) for r in tpl["regions"] for p in r.get("pops", [])}
    out: dict[int, str] = {}
    for b in tpl_region["buildings"]:
        o = b["owner"]
        if o.get("type") == "POP":
            pid = int(o["pop_id"])
            code, prof = where[pid]
            if code != tpl_region["code"]:
                raise ValueError(f"template owner pop_id {pid} belongs to {code}, not {tpl_region['code']}")
            out[pid] = prof
    return out


def _scaled_template(tpl_region: dict, units: int, tpl_units: int, literacy: float, owner: str,
                     next_ids: list[int], owner_prof: dict[int, str], anchor_uid: int) -> tuple[list, list, dict]:
    """One 1836 state from the template. next_ids = [next pop id, next building id], world-unique and
    advanced here. A template POP owner becomes the same-profession pop of this state ({"type": "POP",
    "pop_id": ...}, a stable id the loader resolves after flattening; M42-002)."""
    k = units / tpl_units
    pops = []
    tpl_cash_per_unit = sum(p["cash"] for p in tpl_region["pops"]) / tpl_units
    pop_of_prof: dict[str, int] = {}
    for prof, share in PROFESSION_SHARE.items():
        size = max(1, int(round(units * share)))
        pid = next_ids[0]
        next_ids[0] += 1
        pop_of_prof[prof] = pid
        pops.append({"id": pid, "profession": prof, "size": size, "wealth": 10.0, "sol": 10.0,
                     "cash": round(size * tpl_cash_per_unit, 2), "literacy": literacy})
    blds = []
    for b in tpl_region["buildings"]:
        if b["key"] not in BUILDINGS_1836:
            continue
        name, tier, inputs, outputs = BUILDINGS_1836[b["key"]]
        lvl = int(round(b["level"] * k * LEVEL_FRACTION))
        if lvl < 1:
            if b["key"] != "building.earth_farm":
                continue
            lvl = 1
        per = 1.0 / LEVEL_FRACTION
        if b["owner"].get("type") == "POP":
            own = {"type": "POP", "pop_id": pop_of_prof[owner_prof[int(b["owner"]["pop_id"])]]}
        else:
            own = {"type": "COUNTRY", "country": owner}
        nb = {"id": next_ids[1], "def_id": b["def_id"], "key": b["key"], "name": name, "tier": tier, "level": lvl,
              "owner": own,
              # M42-005: no site data yet, so every building sits on the state's central province (9.8.2);
              # pop cohorts stay unanchored (a split divides them by area share, recorded as the fallback)
              "anchor": {"province_uid": anchor_uid, "kind": "state_centroid"},
              "cash_reserve": round(b["cash_reserve"] / b["level"] * per * lvl, 2),
              "max_reserve": round(b["max_reserve"] / b["level"] * per * lvl, 2),
              "wage_rate": b["wage_rate"], "power_req_per_lvl": 0.0,
              "inputs": {g: round(q * per, 4) for g, q in (inputs if inputs is not None else b.get("inputs", {})).items()},
              "outputs": {g: round(q * per, 4) for g, q in (outputs if outputs is not None else b.get("outputs", {})).items()},
              "jobs": {p: max(1, int(round(c * per))) for p, c in b["jobs"].items()}}
        if not nb["inputs"]:
            del nb["inputs"]
        next_ids[1] += 1
        blds.append(nb)
    stock = {}
    for g in ("goods.grain", "goods.packaged_food"):
        s = tpl_region["stockpiles"][g]
        stock[g] = {"amount": round(s["amount"] * k, 1), "max_capacity": round(max(s["max_capacity"] * k, 1000.0), 1)}
    return pops, blds, stock


def _want(units: int, share: float) -> int:
    return max(1, int(round(units * share))) if share > 0 else 0


def _largest_remainder(n: int, sizes: list[int]) -> list[int]:
    """n split in proportion to sizes (each at most its size); ties -> earlier entry."""
    tot = sum(sizes)
    if tot <= 0 or n <= 0:
        return [0] * len(sizes)
    n = min(n, tot)
    exact = [n * s / tot for s in sizes]
    out = [min(int(e), s) for e, s in zip(exact, sizes)]
    order = sorted(range(len(sizes)), key=lambda i: (-(exact[i] - int(exact[i])), i))
    k = 0
    while sum(out) < n:
        i = order[k % len(order)]
        if out[i] < sizes[i]:
            out[i] += 1
        k += 1
    return out


def _pop_v2_region(row: dict, shares: dict, next_pop_id: list[int]) -> dict:
    """Reclassify one region's people into the 13 professions in place (B2, 8.3.38). Returns a summary.

    Owners: the cohort that owns a farm becomes ARISTOCRAT and one that owns a mine or steel mill
    CAPITALIST, keeping its id, so every building keeps its owner reference; the rest of its people go to
    a new cohort of the old profession with their share of the cash. Salaried classes are carved out of
    the producer cohorts by size (largest remainder) with their share of the cash. Totals of people and
    cash, culture and religion are unchanged; nobody gets a job slot.
    """
    pops = row["pops"]
    units = sum(p["size"] for p in pops)
    by_id = {p["id"]: p for p in pops}
    owner_class: dict[int, str] = {}
    for b in row["buildings"]:
        o = b["owner"]
        if o.get("type") != "POP":
            continue
        cls = POP_V2_OWNER_CLASS[b["key"]]
        if owner_class.setdefault(int(o["pop_id"]), cls) != cls:
            raise SystemExit(f"{row['code']}: pop {o['pop_id']} owns both land and industry")
    added: list[dict] = []

    def split_off(src: dict, n: int, profession: str) -> dict:
        new = copy.deepcopy(src)
        new.update({"id": next_pop_id[0], "profession": profession, "size": n,
                    "cash": src["cash"] * n / src["size"] if src["size"] else 0.0})
        next_pop_id[0] += 1
        src["cash"] = src["cash"] - new["cash"]
        src["size"] -= n
        return new

    summary: dict[str, int] = {}
    for cls in ("ARISTOCRAT", "CAPITALIST"):
        owners = sorted(pid for pid, c in owner_class.items() if c == cls)
        want = _want(units, float(shares.get(cls, 0.0)))
        if not owners or want <= 0:
            continue
        per = [want // len(owners) + (1 if i < want % len(owners) else 0) for i in range(len(owners))]
        for pid, k in zip(owners, per):
            p = by_id[pid]
            k = max(1, min(k, p["size"]))
            old_prof = p["profession"]
            if p["size"] > k:
                rest = split_off(p, p["size"] - k, old_prof)
                added.append(rest)
            p["profession"] = cls
            summary[cls] = summary.get(cls, 0) + p["size"]
    producers = [p for p in pops + added if p["profession"] not in ("ARISTOCRAT", "CAPITALIST")]
    for cls in POP_V2_SALARIED:
        want = _want(units, float(shares.get(cls, 0.0)))
        if want <= 0:
            continue
        take = _largest_remainder(want, [p["size"] for p in producers])
        parts = [split_off(p, k, cls) for p, k in zip(producers, take) if k > 0]
        if not parts:
            continue
        head = max(parts, key=lambda q: q["size"])
        merged = {**head, "size": sum(q["size"] for q in parts), "cash": sum(q["cash"] for q in parts)}
        added.append(merged)
        summary[cls] = merged["size"]
    pops.extend(added)
    return summary


def pop_v2_reclassify(rows: list[dict], figures: dict, estimates: dict) -> dict[str, dict[str, int]]:
    """B2 pass over every region; new cohort ids continue after the largest id, so existing ids stay."""
    next_pop_id = [max(p["id"] for r in rows for p in r["pops"]) + 1]
    out: dict[str, dict[str, int]] = {}
    for row in rows:
        shares = estimates["countries"][row["owner_country"]]
        out[row["code"]] = _pop_v2_region(row, shares, next_pop_id)
    return out


def _nearest(lat: np.ndarray, lon: np.ndarray, cands: np.ndarray, plat: float, plon: float) -> int:
    """Dense index among cands closest (great circle) to (plat, plon) in radians; ties -> lowest index."""
    c = np.sin(lat[cands]) * math.sin(plat) + np.cos(lat[cands]) * math.cos(plat) * np.cos(lon[cands] - plon)
    return int(cands[int(np.argmax(c))])


def _inner_point(uid_map: np.ndarray, uid: int, plat: float, plon: float) -> tuple[float, float]:
    """Lat/lon (degrees) of a pixel centre inside province ``uid``, nearest to (plat, plon) in degrees.

    M42-009: a province's mean centre is not always inside it (8 of 73 markers fell outside, 5 ports in
    the sea). Pixels whose four neighbours are the same province are preferred, so the point is not on
    an edge; a province with no such pixel uses any of its pixels. Ties -> first pixel in row order.
    """
    h, w = uid_map.shape
    ys, xs = np.nonzero(uid_map == uid)
    if ys.size == 0:
        raise SystemExit(f"province {uid} has no pixel in the ID map")
    same = ((uid_map[np.maximum(ys - 1, 0), xs] == uid) & (uid_map[np.minimum(ys + 1, h - 1), xs] == uid)
            & (uid_map[ys, (xs - 1) % w] == uid) & (uid_map[ys, (xs + 1) % w] == uid))
    if same.any():
        ys, xs = ys[same], xs[same]
    la, lo = latlon_of_pixel(xs, ys, w, h)
    la_r, lo_r, pa, po = np.radians(la), np.radians(lo), math.radians(plat), math.radians(plon)
    c = np.sin(la_r) * math.sin(pa) + np.cos(la_r) * math.cos(pa) * np.cos(lo_r - po)
    k = int(np.argmax(c))
    return float(la[k]), float(lo[k])


def _map_markers(geo, regions, plan, centroid_of, lat, lon, uid_map) -> list[dict]:
    """Design 9.8.4 M4-2 map markers: capitals (country hub state) and ports (transport plan).

    Anchors follow the 9.8.2 contract: without a city position a capital sits on the state's central
    province (anchor_kind "state_centroid"); a port sits on the port state's coastal province nearest
    to the sea it serves (anchor_kind "coastal_province"). The drawn point is a pixel inside that
    province (_inner_point), so the marker's lat/lon maps back to its province_uid.
    """
    out: list[dict] = []

    def add(kind: str, code: str, dense: int, anchor: str, extra: dict) -> None:
        uid = int(geo.province_uid[dense])
        mlat, mlon = _inner_point(uid_map, uid, float(geo.province_latlon[dense, 0]), float(geo.province_latlon[dense, 1]))
        out.append({"kind": kind, "region": code, "province_uid": uid,
                    "lat": round(mlat, 3), "lon": round(mlon, 3), "anchor_kind": anchor, **extra})

    for r in regions:
        if r.hub:
            clat, clon, d = centroid_of[r.code]
            add("capital", r.code, _nearest(lat, lon, np.asarray(d), math.radians(clat), math.radians(clon)), "state_centroid",
                {"owner": r.owner})
    sea_dense = {c: i for i, c in enumerate(geo.province_codes) if c.startswith("sea.")}
    port_seas: dict[str, list[str]] = {}
    for _terr, by_sea in plan.ports.items():
        for sea, code in by_sea.items():
            port_seas.setdefault(code, []).append(sea)
    owner_of = {r.code: r.owner for r in regions}
    for code in sorted(port_seas):
        seas = sorted(set(port_seas[code]))
        d = np.asarray(centroid_of[code][2])
        coastal = d[geo.province_coastal[d] == 1]
        cands = coastal if coastal.size else d
        sd = sea_dense[seas[0]]
        add("port", code, _nearest(lat, lon, cands, float(lat[sd]), float(lon[sd])),
            "coastal_province" if coastal.size else "state_centroid", {"owner": owner_of[code], "seas": seas})
    return out


def build(root: Path = ROOT, pop_v2: bool = True) -> dict:
    geo, uid_map = load_geo(root / "assets" / "maps" / "earth", check_pixels=True)
    owners = json.loads((root / "data" / "history" / "1836" / "owners.json").read_text(encoding="utf-8"))
    figures = json.loads((root / "data" / "history" / "1836" / "countries.json").read_text(encoding="utf-8"))
    tpl = json.loads((root / "data" / "scenario_1957.json").read_text(encoding="utf-8"))
    politics = json.loads((root / "data" / "history" / "1836" / "politics.json").read_text(encoding="utf-8"))
    regions = resolve_ownership(geo, owners)
    plan = plan_transport(geo, [r.spec() for r in regions], ice=ICE_1836)

    tpl_region = next(r for r in tpl["regions"] if r["code"] == "earth_usa_ksc")
    tpl_country = next(c for c in tpl["countries"] if c["code"] == "USA")
    tpl_units = sum(p["size"] for p in tpl_region["pops"])
    owner_prof = _template_pop_owner_profession(tpl, tpl_region)
    next_ids = [1, 1]  # world-unique pop / building ids (the loader sorts by id)
    ppu, min_units = int(figures["people_per_unit"]), int(figures["min_units"])

    units_of: dict[str, int] = {}
    for r in regions:
        pk = figures["countries"][r.owner]["population_k"]
        short = r.code.split(".", 1)[1].split("_", 1)[1]
        if short not in pk:
            raise SystemExit(f"countries.json: no population for {r.code}")
        units_of[r.code] = max(min_units, int(round(pk[short] * 1000 / ppu)))
    for owner, cdef in figures["countries"].items():
        known = {r.code.split(".", 1)[1].split("_", 1)[1] for r in regions if r.owner == owner}
        extra = sorted(set(cdef["population_k"]) - known)
        if extra:
            raise SystemExit(f"countries.json {owner}: population for unknown regions {extra}")

    owner_codes = sorted(figures["countries"])
    countries, markets = [], []
    for i, code in enumerate(owner_codes):
        f = figures["countries"][code]
        cu = sum(units_of[r.code] for r in regions if r.owner == code)
        kc = cu / tpl_units
        c = copy.deepcopy(tpl_country)
        c.update({"id": i, "code": code, "tag": code, "name": owners["countries"][code]["name_ko"],
                  "short_name": f.get("name_ko", owners["countries"][code]["name_ko"]), "color_hex": f["color_hex"],
                  "launchpad_name": "", "launchpad_latitude": 0.0, "latitude_mult": 1.0, "launchpad_slots": 0, "rocket_reliability": 0.0,
                  "treasury": round(tpl_country["treasury"] * kc, 2), "investment_pool": round(tpl_country["investment_pool"] * kc, 2),
                  "innovation_per_week": round(tpl_country["innovation_per_week"] * min(kc, 3.0) / 3.0, 2),
                  "prestige": f["prestige"], "unlocked_techs": []})
        prof = politics["countries"][code]["laws"]
        c["laws"] = {**c["laws"], "trade_law": prof["B06"]}
        c["law_categories"] = {cat: f"law.{cat.lower()}_{suffix}" for cat, suffix in sorted(prof.items()) if cat != "B06"}
        countries.append(c)
        markets.append({"id": i, "code": f"market_{code.lower()}", "owner_country": code})

    rows = []
    centroid_of: dict[str, tuple[float, float, np.ndarray]] = {}
    lat = np.deg2rad(geo.province_latlon[:, 0].astype(np.float64))
    lon = np.deg2rad(geo.province_latlon[:, 1].astype(np.float64))
    for i, r in enumerate(regions):
        d = geo.dense_of(list(r.province_uids))
        w = geo.province_area_km2[d].astype(np.float64)
        v = np.array([(np.cos(lat[d]) * np.cos(lon[d]) * w).sum(), (np.cos(lat[d]) * np.sin(lon[d]) * w).sum(), (np.sin(lat[d]) * w).sum()])
        clat = math.degrees(math.atan2(v[2], math.hypot(v[0], v[1])))
        clon = math.degrees(math.atan2(v[1], v[0]))
        centre = _nearest(lat, lon, np.asarray(d), math.radians(clat), math.radians(clon))
        pops, blds, stock = _scaled_template(tpl_region, units_of[r.code], tpl_units, figures["countries"][r.owner]["literacy"],
                                             r.owner, next_ids, owner_prof, int(geo.province_uid[centre]))
        row = copy.deepcopy({k: v for k, v in tpl_region.items() if k not in ("buildings", "pops", "stockpiles")})
        row.update({"id": i, "code": r.code, "name": r.name_ko, "owner_country": r.owner, "market": f"market_{r.owner.lower()}",
                    "latitude": round(clat, 3), "prev_residual_power": 0.0,
                    "visual": {"earth_xy": [round(clon / 180.0, 4), round(-clat / 90.0, 4)], "orbit_radius": 0.0,
                               "orbit_angle_deg": 0.0, "angular_speed_deg_wk": 0.0, "parent_code": ""},
                    "stockpiles": stock, "buildings": blds, "pops": pops})
        rows.append(row)
        centroid_of[r.code] = (clat, clon, d)

    if pop_v2:
        estimates = json.loads((root / "data" / "history" / "1836" / "pop_v2.json").read_text(encoding="utf-8"))
        pop_v2_reclassify(rows, figures, estimates)

    markers = _map_markers(geo, regions, plan, centroid_of, lat, lon, uid_map)
    edges = []
    for k, e in enumerate(plan.edges):
        edges.append({"id": k + 1, "from": e["from"], "to": e["to"], "route_type": e["route_type"], "delta_v": 0.0,
                      "transit_weeks": e["transit_weeks"], "synodic_weeks": 1, "window_offset": 0, "propellant_per_unit": 0.0,
                      "capacity_max": e["capacity_max"], "transport_kind": e["transport_kind"], "km": e["km"],
                      **({"sea_path": e["sea_path"], "lanes": e["lanes"]} if e["transport_kind"] == "sea" else {})})

    return {
        "scenario_id": "scenario_1836", "start_year": 1836, "m2_mode": True, "m3_mode": True, "seed": 183601, "era": 1,
        "max_routes": 256, "max_escrows": 2048, "market_base_price_overrides": PRICE_OVERRIDES_1836,
        **({"pop_model_version": 2} if pop_v2 else {}),
        "m3_politics_enabled": True, "m3_independence_enabled": False, "m3_space_race_enabled": False,
        "_comment": ("M4-2 m4_earth_subset (GBR FRA PRU USA BRZ DEI). Built by tools/build_scenario_1836.py from data/history/1836; "
                     "economy v1 is the 1957 Earth-state structure scaled by population (TODO(balance))."),
        "countries": countries, "markets": markets, "regions": rows, "edges": edges,
        "map_markers": markers,
        "law_overrides": [{**o, "option": f"law.{o['category'].lower()}_{o['option']}"} for o in politics["region_overrides"]],
        "transport": {"ice_closed_seas": ICE_1836, "open_canals": [], "max_hops": plan.max_hops,
                      "territories": plan.territories, "hubs": plan.hubs},
        "geography": {"map_id": geo.map_id, "geo_dir": "assets/maps/earth",
                      "region_provinces": {r.code: list(r.province_uids) for r in regions}},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "scenario_1836.json")
    ap.add_argument("--check", action="store_true", help="fail if the file on disk differs from a fresh build")
    args = ap.parse_args()
    text = json.dumps(build(), ensure_ascii=False, indent=1) + "\n"
    if args.check:
        same = args.out.is_file() and args.out.read_text(encoding="utf-8") == text
        print("up to date" if same else f"{args.out} is stale: rebuild it")
        return 0 if same else 1
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out} ({len(text):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
