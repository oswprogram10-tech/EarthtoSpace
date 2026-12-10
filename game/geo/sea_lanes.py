"""A05: the navigable sea-node network of a map (open sea, natural straits, canals) and sea routes.

Navigation never comes from touching pixels alone: the map build (tools/build_earth_map.py) writes
``sea_links`` (wide open-sea boundaries and the natural straits listed in data/geo/sea_nodes.json), and
canals are separate links that exist only while open. Natural straits are always there; like any lane
they can be blockaded through the capacity of their simulation edge (game.geo.graph).

Routes are shortest by great-circle distance between sea-node centres (ties: lower dense index), so
the result is deterministic.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterable
from dataclasses import dataclass

from game.geo.schema import KIND_CODE, KIND_SEA, GeoData

EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True, slots=True)
class SeaLane:
    a: int  # dense province index
    b: int
    kind: str  # "open_sea" | "strait" | "canal"
    code: str  # strait./canal. code, "" for open sea
    km: float  # great-circle distance between the two sea-node centres


def _km(geo: GeoData, a: int, b: int) -> float:
    la1, lo1 = (math.radians(float(v)) for v in geo.province_latlon[a])
    la2, lo2 = (math.radians(float(v)) for v in geo.province_latlon[b])
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def sea_lanes(geo: GeoData, open_canals: Iterable[str] = ()) -> list[SeaLane]:
    """Every navigable lane: the map's sea links plus the canals in ``open_canals`` (by code)."""
    want = set(open_canals)
    unknown = want - {str(c["code"]) for c in geo.canals}
    if unknown:
        raise KeyError(f"unknown canal(s): {sorted(unknown)}")
    out: list[SeaLane] = []
    for ln in geo.sea_links:
        a, b = (int(v) for v in geo.dense_of([ln["a"], ln["b"]]))
        out.append(SeaLane(a, b, str(ln["kind"]), str(ln.get("code", "")), _km(geo, a, b)))
    for c in geo.canals:
        if str(c["code"]) in want:
            a, b = (int(v) for v in geo.dense_of([c["sea_a"], c["sea_b"]]))
            out.append(SeaLane(min(a, b), max(a, b), "canal", str(c["code"]), _km(geo, a, b)))
    return out


def sea_route(geo: GeoData, from_code: str, to_code: str, open_canals: Iterable[str] = (),
              avoid: Iterable[str] = ()) -> tuple[list[str], list[str], float] | None:
    """(sea-node codes along the route, lane codes used (straits/canals), km) or None if unreachable.

    ``avoid``: sea-node codes the route must not enter (blockaded or ice-bound waters)."""
    idx = {c: i for i, c in enumerate(geo.province_codes)}
    s, t = idx[from_code], idx[to_code]
    banned = {idx[c] for c in avoid} - {s, t}
    for d in (s, t):
        if int(geo.province_kind[d]) != KIND_CODE[KIND_SEA]:
            raise ValueError(f"{geo.province_codes[d]} is not a sea node")
    adj: dict[int, list[tuple[int, SeaLane]]] = {}
    for ln in sea_lanes(geo, open_canals):
        adj.setdefault(ln.a, []).append((ln.b, ln))
        adj.setdefault(ln.b, []).append((ln.a, ln))
    dist = {s: 0.0}
    prev: dict[int, tuple[int, SeaLane]] = {}
    heap = [(0.0, s)]
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist.get(u, math.inf):
            continue
        if u == t:
            break
        for v, ln in sorted(adj.get(u, []), key=lambda e: e[0]):
            if v in banned:
                continue
            nd = d + ln.km
            if nd < dist.get(v, math.inf) - 1e-9:
                dist[v] = nd
                prev[v] = (u, ln)
                heapq.heappush(heap, (nd, v))
    if t not in dist:
        return None
    nodes, lanes, u = [t], [], t
    while u != s:
        p, ln = prev[u]
        if ln.code:
            lanes.append(ln.code)
        nodes.append(p)
        u = p
    return [geo.province_codes[i] for i in reversed(nodes)], list(reversed(lanes)), dist[t]


def reachable_seas(geo: GeoData, from_code: str, open_canals: Iterable[str] = ()) -> set[str]:
    idx = {c: i for i, c in enumerate(geo.province_codes)}
    adj: dict[int, set[int]] = {}
    for ln in sea_lanes(geo, open_canals):
        adj.setdefault(ln.a, set()).add(ln.b)
        adj.setdefault(ln.b, set()).add(ln.a)
    seen, todo = {idx[from_code]}, [idx[from_code]]
    while todo:
        u = todo.pop()
        for v in adj.get(u, ()):
            if v not in seen:
                seen.add(v)
                todo.append(v)
    return {geo.province_codes[i] for i in seen}


__all__ = ["SeaLane", "reachable_seas", "sea_lanes", "sea_route"]
