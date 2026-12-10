"""M4-1 logistics graph changes: add edges, change capacity (blockade), open canals.

Path caches need no bookkeeping here: their keys are the exact edge/region arrays (I01), so every
change below is seen by the next path lookup. Edges are only appended (indexes never move), so route
and escrow slots that hold edge indexes stay valid.
"""

from __future__ import annotations

from dataclasses import fields

import numpy as np

from game.core.constants import ROUTE_TYPE_LAND_RAIL, ROUTE_TYPE_SEA_CONVOY
from game.core.state import SimState


class GraphChangeError(ValueError):
    """The requested graph change is not valid for this state."""


def _edge_fields() -> list[str]:
    return [f.name for f in fields(SimState) if f.name.startswith("edge_")]


def add_edge(
    state: SimState,
    from_region: int,
    to_region: int,
    route_type: int,
    *,
    delta_v: float,
    capacity_max: float,
    transit_weeks: int = 1,
    synodic_weeks: int = 1,
    window_offset: int = 0,
    propellant_per_unit: float = 0.0,
) -> int:
    """Append one edge and return its index. edge_id = max existing id + 1 (permanent, never reused)."""
    n_r = int(state.region_id.shape[0])
    if not (0 <= from_region < n_r and 0 <= to_region < n_r) or from_region == to_region:
        raise GraphChangeError(f"bad edge endpoints {from_region}->{to_region} (regions: {n_r})")
    if not (np.isfinite(capacity_max) and capacity_max >= 0.0 and np.isfinite(delta_v) and delta_v >= 0.0):
        raise GraphChangeError("capacity and delta-v must be finite and >= 0")
    n_e = int(state.edge_id.shape[0])
    row = {
        "edge_id": int(state.edge_id.max()) + 1 if n_e else 0,
        "edge_from_region": from_region,
        "edge_to_region": to_region,
        "edge_route_type": route_type,
        "edge_delta_v": delta_v,
        "edge_transit_weeks": max(1, int(transit_weeks)),
        "edge_synodic_weeks": max(1, int(synodic_weeks)),
        "edge_window_offset": int(window_offset),
        "edge_propellant_per_unit": propellant_per_unit,
        "edge_capacity_max": capacity_max,
        "edge_capacity_used": 0.0,
    }
    names = _edge_fields()
    missing = sorted(set(names) - set(row))
    if missing:  # a new edge_* array was added without deciding its value for new edges
        raise GraphChangeError(f"add_edge does not know how to fill {missing}")
    for name in names:
        arr = getattr(state, name)
        out = np.empty((n_e + 1, *arr.shape[1:]), dtype=arr.dtype)
        out[:n_e] = arr
        out[n_e] = row[name]
        setattr(state, name, out)
    return n_e


def set_edge_capacity(state: SimState, edge_idx: int, capacity_max: float) -> None:
    """Blockade (0), damage or restore an edge. Usage above the new maximum is clipped."""
    if not 0 <= edge_idx < int(state.edge_id.shape[0]):
        raise GraphChangeError(f"no edge {edge_idx}")
    if not (np.isfinite(capacity_max) and capacity_max >= 0.0):
        raise GraphChangeError("capacity must be finite and >= 0")
    state.edge_capacity_max[edge_idx] = np.float32(capacity_max)
    if float(state.edge_capacity_used[edge_idx]) > capacity_max:
        state.edge_capacity_used[edge_idx] = np.float32(capacity_max)


def find_edge(state: SimState, a: int, b: int, route_type: int | None = None) -> int:
    """Lowest-index edge joining regions a and b (either direction), or -1."""
    hit = np.flatnonzero(
        ((state.edge_from_region == a) & (state.edge_to_region == b))
        | ((state.edge_from_region == b) & (state.edge_to_region == a))
    )
    if route_type is not None:
        hit = hit[state.edge_route_type[hit] == route_type]
    return int(hit[0]) if hit.size else -1


def region_of_province_uid(state: SimState, uid: int) -> int:
    pos = int(np.searchsorted(state.province_uid, uid))
    if pos >= state.province_uid.shape[0] or int(state.province_uid[pos]) != uid:
        raise GraphChangeError(f"province uid {uid} is not on this map")
    return int(state.province_region_id[pos])


# TODO(balance): canal convoy cost and capacity (design 9.2: a large permanent shortcut).
CANAL_DELTA_V = 0.05
CANAL_CAPACITY = 50_000.0


def open_canal(state: SimState, canal: dict, *, capacity_max: float = CANAL_CAPACITY) -> int:
    """Open (or re-open) the SEA_CONVOY shortcut between the canal's two sea nodes; return the edge."""
    ra = region_of_province_uid(state, int(canal["sea_a"]))
    rb = region_of_province_uid(state, int(canal["sea_b"]))
    if ra < 0 or rb < 0:
        raise GraphChangeError(f"canal {canal.get('code')}: both seas must be sea-node regions on this map")
    e = find_edge(state, ra, rb, ROUTE_TYPE_SEA_CONVOY)
    if e >= 0:
        set_edge_capacity(state, e, capacity_max)
        return e
    return add_edge(state, ra, rb, ROUTE_TYPE_SEA_CONVOY, delta_v=CANAL_DELTA_V, capacity_max=capacity_max)


def close_canal(state: SimState, canal: dict) -> int:
    """Close the canal shortcut (capacity 0, e.g. denied passage in war); return the edge or -1."""
    ra = region_of_province_uid(state, int(canal["sea_a"]))
    rb = region_of_province_uid(state, int(canal["sea_b"]))
    e = find_edge(state, ra, rb, ROUTE_TYPE_SEA_CONVOY) if ra >= 0 and rb >= 0 else -1
    if e >= 0:
        set_edge_capacity(state, e, 0.0)
    return e


# TODO(balance): capacity of natural sea lanes once M4-2 binds the sea nodes (straits are chokepoints).
OPEN_SEA_CAPACITY = 1_000_000.0
STRAIT_CAPACITY = 200_000.0


def add_sea_lane_edges(state: SimState, geo) -> list[int]:
    """A05: one SEA_CONVOY edge per natural sea link (open sea or strait) of ``geo`` whose two sea
    provinces belong to two different sea-node regions that are not joined yet. Returns the new edge
    indexes in sea_links order. Canals are not included: open_canal/close_canal handle them.

    A strait edge is an ordinary edge, so blockade, damage and the I01 path caches work as for any
    other (set_edge_capacity)."""
    if state.geo_map_id != geo.map_id:
        raise GraphChangeError(f"state map '{state.geo_map_id}' is not '{geo.map_id}'")
    added: list[int] = []
    for ln in geo.sea_links:
        ra = region_of_province_uid(state, int(ln["a"]))
        rb = region_of_province_uid(state, int(ln["b"]))
        if ra < 0 or rb < 0 or ra == rb or find_edge(state, ra, rb, ROUTE_TYPE_SEA_CONVOY) >= 0:
            continue
        cap = STRAIT_CAPACITY if ln["kind"] == "strait" else OPEN_SEA_CAPACITY
        added.append(add_edge(state, ra, rb, ROUTE_TYPE_SEA_CONVOY, delta_v=0.0, capacity_max=cap))
    return added


__all__ = [
    "GraphChangeError",
    "ROUTE_TYPE_LAND_RAIL",
    "add_edge",
    "add_sea_lane_edges",
    "close_canal",
    "find_edge",
    "open_canal",
    "region_of_province_uid",
    "set_edge_capacity",
]
