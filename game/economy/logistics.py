"""M3 multi-hop orbital logistics, bottleneck analysis, propulsion tech tiers & synodic windows."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np

from game.core.constants import MAX_ROUTE_HOPS
from game.core.state import SimState

_REGION_PATH_CACHE: dict[tuple, tuple[np.ndarray, np.ndarray]] = {}
_MARKET_PATH_CACHE: dict[tuple, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
_SUPPLY_LEAD_CACHE: dict[tuple, np.ndarray] = {}

# (tier_name, tech_base_mult, tech_swing_amp) per Master Plan §9.5.3
PROPULSION_TIERS: tuple[tuple[str, float, float], ...] = (
    ("화학 로켓 (Era 4)", 1.00, 3.00),
    ("핵열 추진 NTP (Era 5)", 0.60, 1.80),
    ("핵전기·MPD (Era 6)", 0.35, 1.00),
    ("D-He3 핵융합 토치 (Era 6+)", 0.15, 0.40),
)


@dataclass(frozen=True, slots=True)
class MultiHopPath:
    from_region: int
    to_region: int
    hop_regions: tuple[int, ...]
    hop_edges: tuple[int, ...]
    total_delta_v: float
    total_transit_weeks: int
    bottleneck_capacity: float
    max_phase_penalty: float
    effective_surcharge: float
    window_open: bool
    next_window_weeks: int


def get_country_propulsion_tier(state: SimState, country_idx: int) -> tuple[str, float, float]:
    """Return active propulsion tier (name, base_mult, swing_amp) from country techs."""
    if not (0 <= country_idx < state.country_tech_owned.shape[0]):
        return PROPULSION_TIERS[0]
    if int(state.country_tech_owned[country_idx, 16]) != 0:  # dt_fusion_breakthrough
        return PROPULSION_TIERS[3]
    if int(state.country_tech_owned[country_idx, 13]) != 0:  # advanced orbital ops proxy for MPD
        return PROPULSION_TIERS[2]
    if int(state.country_tech_owned[country_idx, 9]) != 0:  # nuclear_thermal_propulsion
        return PROPULSION_TIERS[1]
    return PROPULSION_TIERS[0]


def compute_edge_phase_penalty(current_week: int, window_offset: int, synodic_weeks: int) -> float:
    """Compute orbital phase penalty in [0.0, 1.0] (Master Plan §9.5.3)."""
    if synodic_weeks <= 1:
        return 0.0
    return float(0.5 * (1.0 - math.cos(2.0 * math.pi * float(current_week - window_offset) / float(synodic_weeks))))


def compute_next_window_weeks(
    current_week: int,
    window_offset: int,
    synodic_weeks: int,
    threshold: float = 0.35,
) -> tuple[bool, int]:
    """Return (window_open_now, weeks_until_next_open_window)."""
    if synodic_weeks <= 1:
        return True, 0
    cur_pen = compute_edge_phase_penalty(current_week, window_offset, synodic_weeks)
    if cur_pen < threshold:
        return True, 0
    for dw in range(1, synodic_weeks + 2):
        pen = compute_edge_phase_penalty(current_week + dw, window_offset, synodic_weeks)
        if pen < threshold:
            return False, dw
    return False, synodic_weeks


def compute_multihop_path(
    state: SimState,
    from_region: int,
    to_region: int,
    country_idx: int = 0,
) -> MultiHopPath | None:
    """Deterministic Dijkstra pathfinder over LogisticsEdge minimizing delta-V & transit hops."""
    n_r = int(state.region_id.shape[0])
    n_e = int(state.edge_id.shape[0])
    if not (0 <= from_region < n_r and 0 <= to_region < n_r):
        return None
    if from_region == to_region:
        return MultiHopPath(from_region, to_region, (from_region,), (), 0.0, 0, 10000.0, 0.0, 0.0, True, 0)

    # Undirected adjacency sorted deterministically by (neighbor, edge_id)
    adj: list[list[tuple[int, int]]] = [[] for _ in range(n_r)]
    for e in range(n_e):
        if float(state.edge_capacity_max[e]) <= 0.0:
            continue
        rf = int(state.edge_from_region[e])
        rt = int(state.edge_to_region[e])
        adj[rf].append((rt, e))
        adj[rt].append((rf, e))
    for r in range(n_r):
        adj[r].sort(key=lambda x: (x[0], int(state.edge_id[x[1]])))

    dist: dict[int, tuple[float, int]] = {from_region: (0.0, 0)}
    parent: dict[int, tuple[int, int]] = {}
    heap: list[tuple[float, int, int]] = [(0.0, 0, from_region)]

    while heap:
        cur_dv, cur_hops, u = heapq.heappop(heap)
        if u == to_region:
            break
        best = dist.get(u)
        if best is not None and (cur_dv, cur_hops) > best:
            continue
        for v, e in adj[u]:
            w_dv = max(0.05, float(state.edge_delta_v[e]))
            cand = (cur_dv + w_dv, cur_hops + 1)
            prev = dist.get(v)
            if prev is None or cand < prev:
                dist[v] = cand
                parent[v] = (u, e)
                heapq.heappush(heap, (cand[0], cand[1], v))

    if to_region not in parent:
        return None

    hop_edges_rev: list[int] = []
    hop_regions_rev: list[int] = [to_region]
    cur = to_region
    while cur != from_region:
        prev_u, e = parent[cur]
        hop_edges_rev.append(e)
        hop_regions_rev.append(prev_u)
        cur = prev_u

    hop_edges = tuple(reversed(hop_edges_rev))
    hop_regions = tuple(reversed(hop_regions_rev))

    _, tech_base_mult, tech_swing_amp = get_country_propulsion_tier(state, country_idx)
    p_market = 0
    if 0 <= int(state.region_market_id[from_region]) < state.market_current_price.shape[0]:
        p_market = int(state.region_market_id[from_region])
    prop_price = float(state.market_current_price[p_market, 50]) / 100.0

    total_dv = 0.0
    total_weeks = 0
    bottleneck_cap = float("inf")
    max_phase = 0.0
    worst_next_win = 0
    total_surcharge = 0.0

    for e in hop_edges:
        dv = float(state.edge_delta_v[e])
        tw = int(state.edge_transit_weeks[e])
        syn = int(state.edge_synodic_weeks[e])
        off = int(state.edge_window_offset[e])
        rem_cap = max(0.0, float(state.edge_capacity_max[e]) - float(state.edge_capacity_used[e]))
        phase = compute_edge_phase_penalty(int(state.current_week), off, syn)
        _, next_w = compute_next_window_weeks(int(state.current_week), off, syn)

        total_dv += dv
        total_weeks += tw
        bottleneck_cap = min(bottleneck_cap, rem_cap)
        max_phase = max(max_phase, phase)
        worst_next_win = max(worst_next_win, next_w)
        total_surcharge += dv * prop_price * tech_base_mult * (1.0 + tech_swing_amp * phase)

    if bottleneck_cap == float("inf"):
        bottleneck_cap = 0.0

    return MultiHopPath(
        from_region=from_region,
        to_region=to_region,
        hop_regions=hop_regions,
        hop_edges=hop_edges,
        total_delta_v=total_dv,
        total_transit_weeks=total_weeks,
        bottleneck_capacity=bottleneck_cap,
        max_phase_penalty=max_phase,
        effective_surcharge=total_surcharge,
        window_open=(max_phase < 0.35),
        next_window_weeks=worst_next_win,
    )


def _arr_key(arr: np.ndarray, dtype) -> bytes:
    """Exact byte image of an array in a fixed dtype (equal bytes <=> equal values, length included)."""
    return np.ascontiguousarray(np.asarray(arr, dtype=dtype)).tobytes()


def _region_graph_key(state: SimState) -> tuple:
    """Cache key holding everything the region shortest-path tables read (I01).

    The tables depend on: the region count, every edge's endpoints (from/to), which edges are usable
    (capacity > 0), the exact delta-v used as the tie-break cost, and the edge id used to order the
    adjacency lists. The old key had counts, capacity mask and rounded delta-v but no endpoints, so a
    different graph with the same region/edge counts (e.g. 0-1-2 rewired to 0-2-1) got the old paths.
    The key is the canonical data itself, not a version counter, so a scenario swap or a save restore
    can never collide with a stale entry, and any future change to the graph (region split/merge,
    liberation, canal opening, new or removed edges) invalidates it without extra bookkeeping.
    """
    return (
        "region-graph-v2",
        int(state.region_id.shape[0]),
        int(state.edge_id.shape[0]),
        _arr_key(state.edge_id, np.int64),
        _arr_key(state.edge_from_region, np.int64),
        _arr_key(state.edge_to_region, np.int64),
        (np.asarray(state.edge_capacity_max, dtype=np.float64) > 0.0).tobytes(),
        _arr_key(state.edge_delta_v, np.float64),
    )


def _topology_key(state: SimState) -> tuple:
    """Region graph key plus the market membership the market path tables read (I01)."""
    return (
        _region_graph_key(state),
        int(state.market_id.shape[0]),
        _arr_key(state.region_market_id, np.int64),
    )


def clear_logistics_caches() -> None:
    """Drop every cached path/lead table (keys are exact, so this is only for memory or tests)."""
    _REGION_PATH_CACHE.clear()
    _MARKET_PATH_CACHE.clear()
    _SUPPLY_LEAD_CACHE.clear()


def build_region_path_tables(state: SimState) -> tuple[np.ndarray, np.ndarray]:
    """Return cached (reg_hops[R, R, MAX_ROUTE_HOPS], reg_len[R, R]) shortest edge paths."""
    key = _region_graph_key(state)
    cached = _REGION_PATH_CACHE.get(key)
    if cached is not None:
        return cached

    n_r = int(state.region_id.shape[0])
    n_e = int(state.edge_id.shape[0])
    reg_hops = np.full((n_r, n_r, MAX_ROUTE_HOPS), -1, dtype=np.int32)
    reg_len = np.zeros((n_r, n_r), dtype=np.int8)

    adj: list[list[tuple[int, int]]] = [[] for _ in range(n_r)]
    for e in range(n_e):
        if float(state.edge_capacity_max[e]) <= 0.0:
            continue
        rf = int(state.edge_from_region[e])
        rt = int(state.edge_to_region[e])
        adj[rf].append((rt, e))
        adj[rt].append((rf, e))
    for r in range(n_r):
        adj[r].sort(key=lambda x: (x[0], int(state.edge_id[x[1]])))

    for src in range(n_r):
        dist: dict[int, tuple[int, float]] = {src: (0, 0.0)}
        parent: dict[int, tuple[int, int]] = {}
        heap: list[tuple[int, float, int]] = [(0, 0.0, src)]
        while heap:
            chops, cdv, u = heapq.heappop(heap)
            best = dist.get(u)
            if best is not None and (chops, cdv) > best:
                continue
            if chops >= MAX_ROUTE_HOPS:
                continue
            for v, e in adj[u]:
                cand = (chops + 1, cdv + max(0.05, float(state.edge_delta_v[e])))
                prev = dist.get(v)
                if prev is None or cand < prev:
                    dist[v] = cand
                    parent[v] = (u, e)
                    heapq.heappush(heap, (cand[0], cand[1], v))
        for dst in range(n_r):
            if dst == src or dst not in parent:
                continue
            edges_rev: list[int] = []
            cur = dst
            while cur != src:
                pu, pe = parent[cur]
                edges_rev.append(pe)
                cur = pu
            hops = tuple(reversed(edges_rev))
            hlen = min(MAX_ROUTE_HOPS, len(hops))
            reg_len[src, dst] = np.int8(hlen)
            for idx in range(hlen):
                reg_hops[src, dst, idx] = np.int32(hops[idx])

    if len(_REGION_PATH_CACHE) > 64:
        _REGION_PATH_CACHE.clear()
    _REGION_PATH_CACHE[key] = (reg_hops, reg_len)
    return reg_hops, reg_len


def build_region_supply_lead_weeks(state: SimState) -> np.ndarray:
    """Worst-case resupply lead time (weeks) for every space region from its Earth supply port.

    Strategic auto-reorder (market.py stage 4 §4) ships from regions of the same owner or market,
    and every chain ultimately starts at an Earth (atmosphere) region. Cargo then waits for the
    transfer window at EACH windowed hop, so the lead time is the sum over the whole path of
    transit weeks plus one full synodic period per windowed hop (worst case), not just the gap of
    the edge adjacent to the destination. Regions with no such Earth source get 0.0 (caller falls
    back to the adjacent-edge gap). Pure function of topology; no new SimState array.
    """
    n_r = int(state.region_id.shape[0])
    key = (
        _topology_key(state),
        _arr_key(state.region_owner_country_id, np.int64),
        _arr_key(state.region_has_atmosphere, np.int64),
        _arr_key(state.edge_synodic_weeks, np.int64),
        _arr_key(state.edge_transit_weeks, np.int64),
    )
    cached = _SUPPLY_LEAD_CACHE.get(key)
    if cached is not None:
        return cached.copy()
    lead = np.zeros(n_r, dtype=np.float64)
    if n_r == 0:
        return lead
    reg_hops, reg_len = build_region_path_tables(state)
    for dst in range(n_r):
        if int(state.region_has_atmosphere[dst]) == 1:
            continue
        best = -1.0
        for src in range(n_r):
            if src == dst or int(state.region_has_atmosphere[src]) != 1:
                continue
            if (
                int(state.region_owner_country_id[src]) != int(state.region_owner_country_id[dst])
                and int(state.region_market_id[src]) != int(state.region_market_id[dst])
            ):
                continue
            hlen = int(reg_len[src, dst])
            if hlen <= 0:
                continue
            total = 0.0
            for hk in range(hlen):
                e = int(reg_hops[src, dst, hk])
                if e < 0:
                    total = -1.0
                    break
                tw = max(1, int(state.edge_transit_weeks[e]))
                syn = int(state.edge_synodic_weeks[e])
                total += float(tw) + (float(syn) if syn > 1 else 0.0)
            if total > 0.0 and (best < 0.0 or total < best):
                best = total
        lead[dst] = best if best > 0.0 else 0.0
    if len(_SUPPLY_LEAD_CACHE) > 64:
        _SUPPLY_LEAD_CACHE.clear()
    _SUPPLY_LEAD_CACHE[key] = lead
    return lead.copy()


def reorder_only_regions(state: SimState) -> np.ndarray:
    """int8 [region], 1 = a base founded in play (ETS-M5B worlds): supplied by its own stores' reorder and by nothing else.

    A trade route picks the emptiest store of the importing market and does not count what is already flying to it. On a
    leg of hundreds of weeks it would send the same missing goods again every week. These bases therefore get cargo only by
    their own stores' reorder, which does count it, from their market's other regions, where the imports arrive.
    Nor do they send anything out: with nothing built yet they would count as a depot and their supplies would fly back."""
    out = np.zeros(int(state.region_id.shape[0]), dtype=np.int8)
    if state.m5b_frontier:
        from game.space.frontier import site_regions  # lazy: game.space imports this package

        out[sorted(site_regions(state))] = 1
    return out


def build_market_path_tables(state: SimState) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return cached (mkt_orig[M,M], mkt_dest[M,M], mkt_hops[M,M,6], mkt_len[M,M]) tables."""
    closed = np.flatnonzero(reorder_only_regions(state)).tolist()
    key = _topology_key(state) if not closed else (_topology_key(state), tuple(closed))
    cached = _MARKET_PATH_CACHE.get(key)
    if cached is not None:
        return cached

    n_m = int(state.market_id.shape[0])
    n_r = int(state.region_id.shape[0])
    n_e = int(state.edge_id.shape[0])
    reg_hops, reg_len = build_region_path_tables(state)

    mkt_orig = np.full((n_m, n_m), -1, dtype=np.int32)
    mkt_dest = np.full((n_m, n_m), -1, dtype=np.int32)
    mkt_hops = np.full((n_m, n_m, MAX_ROUTE_HOPS), -1, dtype=np.int32)
    mkt_len = np.zeros((n_m, n_m), dtype=np.int8)

    regs_by_m: list[list[int]] = [[] for _ in range(n_m)]
    for r in range(n_r):
        rm = int(state.region_market_id[r])
        if 0 <= rm < n_m and r not in closed:
            regs_by_m[rm].append(r)

    for exp_m in range(n_m):
        for imp_m in range(n_m):
            if exp_m == imp_m:
                continue
            best_score: tuple[int, float, int, int] | None = None
            best_tuple: tuple[int, int, tuple[int, ...]] | None = None
            for ra in regs_by_m[exp_m]:
                for rb in regs_by_m[imp_m]:
                    hlen = int(reg_len[ra, rb])
                    if hlen <= 0:
                        continue
                    edges = tuple(int(reg_hops[ra, rb, k]) for k in range(hlen))
                    dv_sum = sum(float(state.edge_delta_v[e]) for e in edges)
                    score = (hlen, dv_sum, ra, rb)
                    if best_score is None or score < best_score:
                        best_score = score
                        best_tuple = (ra, rb, edges)
            if best_tuple is not None:
                ra, rb, edges = best_tuple
                mkt_orig[exp_m, imp_m] = ra
                mkt_dest[exp_m, imp_m] = rb
                mkt_len[exp_m, imp_m] = np.int8(len(edges))
                for k, e in enumerate(edges):
                    mkt_hops[exp_m, imp_m, k] = np.int32(e)

    if len(_MARKET_PATH_CACHE) > 64:
        _MARKET_PATH_CACHE.clear()
    _MARKET_PATH_CACHE[key] = (mkt_orig, mkt_dest, mkt_hops, mkt_len)
    return mkt_orig, mkt_dest, mkt_hops, mkt_len


def find_market_connecting_path(state: SimState, m_exp: int, m_imp: int) -> tuple[int, int, tuple[int, ...]] | None:
    """Return (origin_region_in_exp_m, dest_region_in_imp_m, hop_edge_tuple) or None."""
    n_m = int(state.market_id.shape[0])
    if not (0 <= m_exp < n_m and 0 <= m_imp < n_m) or m_exp == m_imp:
        return None
    mkt_orig, mkt_dest, mkt_hops, mkt_len = build_market_path_tables(state)
    hlen = int(mkt_len[m_exp, m_imp])
    if hlen <= 0:
        return None
    orig_r = int(mkt_orig[m_exp, m_imp])
    dest_r = int(mkt_dest[m_exp, m_imp])
    edges = tuple(int(mkt_hops[m_exp, m_imp, k]) for k in range(hlen))
    return orig_r, dest_r, edges


def find_market_connecting_edge_or_multihop(state: SimState, m_a: int, m_b: int) -> int:
    """Return direct connecting edge between two markets, or bottleneck edge on shortest multi-hop route."""
    path_info = find_market_connecting_path(state, m_a, m_b)
    if path_info is None:
        return -1
    _, _, hop_edges = path_info
    return min(hop_edges, key=lambda e: (float(state.edge_capacity_max[e]) - float(state.edge_capacity_used[e]), e))
