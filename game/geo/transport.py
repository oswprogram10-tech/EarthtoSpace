"""M4-2 transport structure (b): simulation edges built from geography, never from raw sea nodes.

Why: path tables keep MAX_ROUTE_HOPS=6 hops per route (array shape, hashes, saves). Linking every
neighbouring state, or every sea node, as a simulation edge makes real routes longer than that (A05:
21-29 % of sea-node pairs need more than 6 hops). So the scenario gets three kinds of edges:

internal  LAND_RAIL   every state of a territory <-> the territory's hub (its capital or main state);
                      territories of one country on the same landmass are joined hub <-> hub.
border    LAND_RAIL   one edge per pair of touching territories of different countries.
sea       SEA_CONVOY  one port <-> port edge per pair of coastal territories, priced by the real sea
                      route (game.geo.sea_lanes: open sea, natural straits, open canals, ice avoided).

A territory is a set of one country's states connected over land. Any state then reaches any other in
at most 5 hops (state -> hub -> port -> port -> hub -> state); ``plan_transport`` checks every pair and
refuses a plan that needs more than MAX_ROUTE_HOPS.

Everything is deterministic: inputs are sorted by code, ties are broken by code.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np

from game.core.constants import MAX_ROUTE_HOPS
from game.geo.schema import KIND_CODE, KIND_LAND, KIND_SEA, GeoData
from game.geo.sea_lanes import EARTH_RADIUS_KM, SeaTable, sea_table

# TODO(balance): 1836 speeds and capacities (M4-2). Sea: sailing/early steam ~2,500 km a week.
SEA_KM_PER_WEEK = 2500.0
LAND_KM_PER_WEEK = 600.0
INTERNAL_CAPACITY = 1_000_000.0
BORDER_CAPACITY = 200_000.0
SEA_CAPACITY = 200_000.0


class TransportError(ValueError):
    """The regions cannot be linked within the contract (bad input or a route longer than allowed)."""


@dataclass(frozen=True, slots=True)
class RegionSpec:
    code: str
    owner: str
    province_uids: tuple[int, ...]
    hub: bool = False  # the country's capital state (at most one per territory)


@dataclass(slots=True)
class TransportPlan:
    edges: list[dict]  # scenario-JSON edge rows (no "id"), sorted
    territories: dict[str, list[str]]  # "<owner>#<k>" -> region codes
    hubs: dict[str, str]  # territory -> hub region code
    ports: dict[str, dict[str, str]]  # territory -> sea-node code -> port region code
    max_hops: int
    unreachable_pairs: int
    notes: list[str] = field(default_factory=list)


def _unit(latlon: np.ndarray) -> np.ndarray:
    la, lo = np.deg2rad(latlon[:, 0].astype(np.float64)), np.deg2rad(latlon[:, 1].astype(np.float64))
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=1)


def _gc_km(a: np.ndarray, b: np.ndarray) -> float:
    return float(EARTH_RADIUS_KM * math.acos(max(-1.0, min(1.0, float(np.dot(a, b))))))


def _ll_unit(lat: float, lon: float) -> np.ndarray:
    return _unit(np.array([[lat, lon]], dtype=np.float64))[0]


def landmasses(geo: GeoData) -> np.ndarray:
    """Component id per dense province over land-land contacts (-1 for water)."""
    land = geo.province_kind == KIND_CODE[KIND_LAND]
    comp = np.full(geo.n_provinces, -1, dtype=np.int32)
    k = 0
    for start in range(geo.n_provinces):
        if not land[start] or comp[start] >= 0:
            continue
        comp[start] = k
        todo = [start]
        while todo:
            u = todo.pop()
            for v in geo.neighbor_idx[geo.neighbor_ptr[u]: geo.neighbor_ptr[u + 1]].tolist():
                if land[v] and comp[v] < 0:
                    comp[v] = k
                    todo.append(v)
        k += 1
    return comp


def plan_transport(
    geo: GeoData,
    regions: Sequence[RegionSpec],
    *,
    open_canals: Iterable[str] = (),
    ice: Iterable[str] = (),
    sea_km_per_week: float = SEA_KM_PER_WEEK,
    land_km_per_week: float = LAND_KM_PER_WEEK,
) -> TransportPlan:
    regs = sorted(regions, key=lambda r: r.code)
    codes = [r.code for r in regs]
    if len(set(codes)) != len(codes):
        raise TransportError("region codes must be unique")
    n = len(regs)
    land_k, sea_k = KIND_CODE[KIND_LAND], KIND_CODE[KIND_SEA]
    reg_of_dense = np.full(geo.n_provinces, -1, dtype=np.int32)
    for i, r in enumerate(regs):
        dense = geo.dense_of(list(r.province_uids))
        if not r.province_uids or np.any(dense < 0):
            raise TransportError(f"{r.code}: unknown or missing province uids")
        if np.any(geo.province_kind[dense] != land_k):
            raise TransportError(f"{r.code}: only land provinces can form a state region")
        if np.any(reg_of_dense[dense] >= 0):
            raise TransportError(f"{r.code}: a province already belongs to another region")
        reg_of_dense[dense] = i

    unit = _unit(geo.province_latlon)
    area = geo.province_area_km2.astype(np.float64)
    centre = np.zeros((n, 3))
    for i, r in enumerate(regs):
        d = geo.dense_of(list(r.province_uids))
        v = (unit[d] * area[d, None]).sum(axis=0)
        centre[i] = v / max(float(np.linalg.norm(v)), 1e-12)

    ice_set = set(ice)
    sea_code = geo.province_codes
    nbr_land: list[set[int]] = [set() for _ in range(n)]
    nbr_sea: list[set[int]] = [set() for _ in range(n)]
    for d in np.flatnonzero(reg_of_dense >= 0).tolist():
        i = int(reg_of_dense[d])
        for v in geo.neighbor_idx[geo.neighbor_ptr[d]: geo.neighbor_ptr[d + 1]].tolist():
            if reg_of_dense[v] >= 0 and reg_of_dense[v] != i:
                nbr_land[i].add(int(reg_of_dense[v]))
            elif int(geo.province_kind[v]) == sea_k and sea_code[v] not in ice_set:
                nbr_sea[i].add(int(v))

    # territories: one owner's regions connected over land
    terr_of = [-1] * n
    terr_members: list[list[int]] = []
    for i in range(n):
        if terr_of[i] >= 0:
            continue
        t = len(terr_members)
        terr_of[i] = t
        comp, todo = [i], [i]
        while todo:
            u = todo.pop()
            for v in sorted(nbr_land[u]):
                if terr_of[v] < 0 and regs[v].owner == regs[i].owner:
                    terr_of[v] = t
                    comp.append(v)
                    todo.append(v)
        terr_members.append(sorted(comp))
    by_owner: dict[str, list[int]] = {}
    for t, mem in enumerate(terr_members):
        by_owner.setdefault(regs[mem[0]].owner, []).append(t)
    terr_name: list[str] = [""] * len(terr_members)
    for owner, ts in sorted(by_owner.items()):
        ts.sort(key=lambda t: (-sum(area[geo.dense_of(list(regs[m].province_uids))].sum() for m in terr_members[t]),
                               codes[terr_members[t][0]]))
        for k, t in enumerate(ts):
            terr_name[t] = f"{owner}#{k}"

    def reg_area(i: int) -> float:
        return float(area[geo.dense_of(list(regs[i].province_uids))].sum())

    hub_of: list[int] = []
    for t, mem in enumerate(terr_members):
        flagged = [m for m in mem if regs[m].hub]
        if len(flagged) > 1:
            raise TransportError(f"{terr_name[t]}: more than one hub ({[codes[m] for m in flagged]})")
        if flagged:
            hub_of.append(flagged[0])
        else:  # largest coastal state, else largest state
            hub_of.append(min(mem, key=lambda m: (0 if nbr_sea[m] else 1, -reg_area(m), codes[m])))

    edges: list[dict] = []

    def add(a: int, b: int, kind: str, route_type: str, km: float, speed: float, cap: float, **meta) -> None:
        if codes[a] > codes[b]:  # rows run from the lower code; sea paths and lanes follow that direction
            a, b = b, a
            meta = {k: list(reversed(v)) for k, v in meta.items()}
        edges.append({"from": codes[a], "to": codes[b], "route_type": route_type, "delta_v": 0.0,
                      "transit_weeks": max(1, math.ceil(km / speed)), "capacity_max": cap,
                      "transport_kind": kind, "km": round(km, 1), **meta})

    for t, mem in enumerate(terr_members):
        h = hub_of[t]
        for m in mem:
            if m != h:
                add(m, h, "internal", "LAND_RAIL", _gc_km(centre[m], centre[h]), land_km_per_week, INTERNAL_CAPACITY)

    # same-owner territories on one landmass: hub <-> hub (overland through foreign land, e.g. exclaves)
    lm = landmasses(geo)

    def terr_landmasses(t: int) -> set[int]:
        out: set[int] = set()
        for m in terr_members[t]:
            out |= set(lm[geo.dense_of(list(regs[m].province_uids))].tolist())
        return out

    tl = [terr_landmasses(t) for t in range(len(terr_members))]
    for _owner, ts in sorted(by_owner.items()):
        ts_sorted = sorted(ts, key=lambda t: terr_name[t])
        for x in range(len(ts_sorted)):
            for y in range(x + 1, len(ts_sorted)):
                a, b = ts_sorted[x], ts_sorted[y]
                if tl[a] & tl[b]:
                    ha, hb = hub_of[a], hub_of[b]
                    add(ha, hb, "internal", "LAND_RAIL", _gc_km(centre[ha], centre[hb]), land_km_per_week,
                        INTERNAL_CAPACITY)

    # border: one edge per touching territory pair; the touching pair closest to both hubs
    best_border: dict[tuple[int, int], tuple[float, str, str, int, int]] = {}
    for i in range(n):
        for j in sorted(nbr_land[i]):
            ti, tj = terr_of[i], terr_of[j]
            if ti == tj or regs[i].owner == regs[j].owner:
                continue
            key = (min(ti, tj), max(ti, tj))
            a, b = (i, j) if ti < tj else (j, i)
            score = _gc_km(centre[a], centre[hub_of[key[0]]]) + _gc_km(centre[b], centre[hub_of[key[1]]])
            cand = (round(score, 6), codes[a], codes[b], a, b)
            if key not in best_border or cand < best_border[key]:
                best_border[key] = cand
    for key in sorted(best_border, key=lambda k: (terr_name[k[0]], terr_name[k[1]])):
        _, _, _, a, b = best_border[key]
        add(a, b, "border", "LAND_RAIL", _gc_km(centre[a], centre[b]), land_km_per_week, BORDER_CAPACITY)

    # ports: per territory and reachable sea node, the coastal state closest to the hub
    table: SeaTable = sea_table(geo, open_canals, ice_set)
    reachable_nodes = set(table.nodes)
    ports: list[dict[int, int]] = []
    for t, mem in enumerate(terr_members):
        pt: dict[int, int] = {}
        for m in mem:
            for s in nbr_sea[m]:
                if s not in reachable_nodes:
                    continue
                if s not in pt or (_gc_km(centre[m], centre[hub_of[t]]), codes[m]) < (
                        _gc_km(centre[pt[s]], centre[hub_of[t]]), codes[pt[s]]):
                    pt[s] = m
        ports.append(pt)

    lane_pos: dict[str, np.ndarray] = {}
    for ln in geo.sea_links:
        if ln.get("kind") == "strait":
            lane_pos[str(ln["code"])] = _ll_unit(float(ln["lat"]), float(ln["lon"]))
    for c in geo.canals:
        lane_pos[str(c["code"])] = _ll_unit(float(c["lat"]), float(c["lon"]))
    sea_unit = unit  # sea-node centre = its province centroid

    def voyage(ra: int, sa: int, sb: int, rb: int) -> tuple[float, list[str], list[str]] | None:
        if (sa, sb) not in table.km:
            return None
        path = table.path_between(sa, sb)
        lanes = table.lanes_between(sa, sb)
        pts = [centre[ra]]
        prev = table.prev[sa]
        for k in range(1, len(path)):
            ln = prev[path[k]][1]
            if ln.code and ln.code in lane_pos:
                pts.append(lane_pos[ln.code])
            if k < len(path) - 1:
                pts.append(sea_unit[path[k]])
        pts.append(centre[rb])
        km = sum(_gc_km(pts[k], pts[k + 1]) for k in range(len(pts) - 1))
        return km, [sea_code[s] for s in path], lanes

    order = sorted(range(len(terr_members)), key=lambda t: terr_name[t])
    for x in range(len(order)):
        for y in range(x + 1, len(order)):
            a, b = order[x], order[y]
            best = None
            for sa, pa in sorted(ports[a].items()):
                for sb, pb in sorted(ports[b].items()):
                    v = voyage(pa, sa, sb, pb)
                    if v is None:
                        continue
                    cand = (round(v[0], 6), codes[pa], codes[pb], pa, pb, v)
                    if best is None or cand[:3] < best[:3]:
                        best = cand
            if best is None:
                continue
            _, _, _, pa, pb, (km, path, lanes) = best
            if pa == pb:
                continue
            add(pa, pb, "sea", "SEA_CONVOY", km, sea_km_per_week, SEA_CAPACITY, sea_path=path, lanes=lanes)

    # one edge per region pair, whatever its route type: keep the first by kind order internal < border
    # < sea (M42-008: the key held the route type, so 92 pairs kept both a LAND_RAIL and a SEA_CONVOY
    # edge). add() writes every pair with the lower code first, so (from, to) is the unordered pair.
    rank = {"internal": 0, "border": 1, "sea": 2}
    edges.sort(key=lambda e: (e["from"], e["to"], rank[e["transport_kind"]], e["route_type"]))
    dedup: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for e in edges:
        k = (e["from"], e["to"])
        if k not in seen:
            seen.add(k)
            dedup.append(e)

    max_hops, unreachable = _hop_check(codes, dedup)
    if max_hops > MAX_ROUTE_HOPS:
        raise TransportError(f"a route needs {max_hops} hops (limit {MAX_ROUTE_HOPS})")
    return TransportPlan(
        edges=dedup,
        territories={terr_name[t]: [codes[m] for m in terr_members[t]] for t in order},
        hubs={terr_name[t]: codes[hub_of[t]] for t in order},
        ports={terr_name[t]: {sea_code[s]: codes[m] for s, m in sorted(ports[t].items())} for t in order},
        max_hops=max_hops,
        unreachable_pairs=unreachable,
    )


def _hop_check(codes: list[str], edges: list[dict]) -> tuple[int, int]:
    idx = {c: i for i, c in enumerate(codes)}
    adj: list[list[int]] = [[] for _ in codes]
    for e in edges:
        a, b = idx[e["from"]], idx[e["to"]]
        adj[a].append(b)
        adj[b].append(a)
    worst, unreachable = 0, 0
    for s in range(len(codes)):
        dist = {s: 0}
        q = deque([s])
        while q:
            u = q.popleft()
            for v in adj[u]:
                if v not in dist:
                    dist[v] = dist[u] + 1
                    q.append(v)
        worst = max(worst, max(dist.values()))
        unreachable += len(codes) - len(dist)
    return worst, unreachable // 2


__all__ = ["RegionSpec", "TransportError", "TransportPlan", "landmasses", "plan_transport"]
