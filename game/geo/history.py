"""M4-2: historical ownership tables -> scenario regions on the earth map.

A table (data/history/<year>/owners.json) lists, per country, parts of the map selected by modern
admin-1 province names and how those provinces are grouped into historical states:

    {"adm0": [...], "select": "all" | {"include": [names]} | {"exclude": [names]},
     "groups": [{"code", "name", "name_ko", "provinces": [names]}],      # optional, taken first
     "regions": "each" | {"group": {...}} | {"seeds": [{"code", "name", "name_ko", "lat", "lon"}]}}

Rules (all deterministic):
- every name must exist among the part's adm0 provinces (a name used twice there selects both);
- a province belongs to at most one region of one country;
- "seeds": each province joins the nearest seed on its own landmass, or the nearest seed if its
  landmass has none (small islands). A seed's landmass is that of the selected province closest to it.
- region code = hist<year>.<OWNER>_<CODE>; the country's "hub" names its capital region.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

import numpy as np

from game.geo.schema import KIND_CODE, KIND_LAND, GeoData
from game.geo.transport import RegionSpec, landmasses


class HistoryDataError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class HistRegion:
    code: str
    name: str
    name_ko: str
    owner: str
    province_uids: tuple[int, ...]
    hub: bool

    def spec(self) -> RegionSpec:
        return RegionSpec(self.code, self.owner, self.province_uids, self.hub)


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_").upper()


def _unit(lat: float, lon: float) -> np.ndarray:
    la, lo = math.radians(lat), math.radians(lon)
    return np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])


def resolve_ownership(geo: GeoData, table: dict) -> list[HistRegion]:
    year = int(table["year"])
    if table.get("map_id") and table["map_id"] != geo.map_id:
        raise HistoryDataError(f"table is for map {table['map_id']}, the map is {geo.map_id}")
    raw = geo.raw["provinces"]
    land = KIND_CODE[KIND_LAND]
    by_adm0: dict[str, list[int]] = {}
    for d, p in enumerate(raw):
        if int(geo.province_kind[d]) == land:
            by_adm0.setdefault(str(p["adm0"]), []).append(d)
    lm = landmasses(geo)
    la = np.deg2rad(geo.province_latlon[:, 0].astype(np.float64))
    lo = np.deg2rad(geo.province_latlon[:, 1].astype(np.float64))
    unit = np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=1)

    taken: dict[int, str] = {}
    out: list[HistRegion] = []
    for owner in sorted(table["countries"]):
        cdef = table["countries"][owner]
        hub_code = f"hist{year}.{owner}_{cdef['hub']}"
        regions: dict[str, dict] = {}

        def put(code: str, name: str, name_ko: str, dense: list[int], where: str) -> None:
            full = f"hist{year}.{owner}_{code}"
            r = regions.setdefault(full, {"name": name, "name_ko": name_ko, "dense": []})
            for d in dense:
                if d in taken:
                    raise HistoryDataError(f"{where}: province {raw[d]['code']} ({raw[d]['name']}) already in {taken[d]}")
                taken[d] = full
                r["dense"].append(d)

        for k, part in enumerate(cdef["parts"]):
            where = f"{owner} part {k}"
            pool = sorted(d for a in part["adm0"] for d in by_adm0.get(a, []))
            if not pool:
                raise HistoryDataError(f"{where}: no provinces for {part['adm0']}")
            by_name: dict[str, list[int]] = {}
            for d in pool:
                by_name.setdefault(str(raw[d]["name"]), []).append(d)

            def names(lst: list[str], where2: str) -> list[int]:
                miss = [n for n in lst if n not in by_name]
                if miss:
                    raise HistoryDataError(f"{where2}: unknown province names {miss}")
                return sorted(d for n in lst for d in by_name[n])

            sel = part["select"]
            if sel == "all":
                chosen = pool
            elif "include" in sel:
                chosen = names(sel["include"], where)
            else:
                drop = set(names(sel["exclude"], where))
                chosen = [d for d in pool if d not in drop]
            left = list(chosen)
            for grp in part.get("groups", []):
                ds = names(grp["provinces"], f"{where} group {grp['code']}")
                stray = [raw[d]["name"] for d in ds if d not in set(chosen)]
                if stray:
                    raise HistoryDataError(f"{where} group {grp['code']}: {stray} are not selected")
                put(grp["code"], grp["name"], grp["name_ko"], ds, where)
                left = [d for d in left if d not in set(ds)]
            mode = part.get("regions", "each")
            if not left:
                continue
            if mode == "each":
                for d in left:
                    nm = str(raw[d]["name"])
                    put(slug(nm), nm, str(raw[d].get("name_ko") or nm), [d], where)
            elif "group" in mode:
                gdef = mode["group"]
                put(gdef["code"], gdef["name"], gdef["name_ko"], left, where)
            elif "seeds" in mode:
                seeds = mode["seeds"]
                su = [_unit(float(s["lat"]), float(s["lon"])) for s in seeds]
                seed_lm = [int(lm[left[int(np.argmax(unit[left] @ v))]]) for v in su]
                bucket: dict[int, list[int]] = {}
                for d in left:
                    same = [i for i in range(len(seeds)) if seed_lm[i] == int(lm[d])]
                    cand = same or list(range(len(seeds)))
                    best = max(cand, key=lambda i: (float(unit[d] @ su[i]), -i))
                    bucket.setdefault(best, []).append(d)
                for i, s in enumerate(seeds):
                    if i not in bucket:
                        raise HistoryDataError(f"{where}: seed {s['code']} got no province")
                    put(s["code"], s["name"], s["name_ko"], bucket[i], where)
            else:
                raise HistoryDataError(f"{where}: unknown regions mode {mode!r}")
        if hub_code not in regions:
            raise HistoryDataError(f"{owner}: hub {hub_code} is not one of its regions")
        for code in sorted(regions):
            r = regions[code]
            out.append(HistRegion(code, r["name"], r["name_ko"], owner,
                                  tuple(sorted(int(geo.province_uid[d]) for d in r["dense"])), code == hub_code))
    return out


__all__ = ["HistRegion", "HistoryDataError", "resolve_ownership", "slug"]
