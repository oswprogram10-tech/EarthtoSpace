"""M3 multi-hop orbital logistics, bottleneck analysis, propulsion tech tiers & synodic windows."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

from game.core.state import SimState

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


def find_market_connecting_edge_or_multihop(state: SimState, m_a: int, m_b: int) -> int:
    """Return direct connecting edge between two markets, or bottleneck edge on shortest multi-hop route."""
    n_e = int(state.edge_id.shape[0])
    for e in range(n_e):
        if float(state.edge_capacity_max[e]) <= 0.0:
            continue
        ma = int(state.region_market_id[int(state.edge_from_region[e])])
        mb = int(state.region_market_id[int(state.edge_to_region[e])])
        if (ma == m_a and mb == m_b) or (ma == m_b and mb == m_a):
            return e

    # Multi-hop fallback across member regions
    n_r = int(state.region_id.shape[0])
    regs_a = [r for r in range(n_r) if int(state.region_market_id[r]) == m_a]
    regs_b = [r for r in range(n_r) if int(state.region_market_id[r]) == m_b]
    best_path: MultiHopPath | None = None
    for ra in regs_a:
        for rb in regs_b:
            p = compute_multihop_path(state, ra, rb)
            if p is not None and p.hop_edges:
                if best_path is None or (len(p.hop_edges), p.total_delta_v) < (len(best_path.hop_edges), best_path.total_delta_v):
                    best_path = p
    if best_path is None:
        return -1
    # Return bottleneck edge along the multi-hop path
    return min(best_path.hop_edges, key=lambda e: (float(state.edge_capacity_max[e]) - float(state.edge_capacity_used[e]), e))
