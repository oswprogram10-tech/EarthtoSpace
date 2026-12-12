"""M2 Hierarchical National AI evaluation layers L1..L4 (P0 Spec 3 §3)."""

from __future__ import annotations

from collections import deque
import math

from game.ai import snapshot_cache as _SC
from game.ai.determinism import country_key, hash_uint64_prefix, hash_uint64_with_prefix
from game.ai.profiles import (
    DEFAULT_PROFILE,
    RLV_TECH_IDX,
    TECH_CATALOG,
    CountryAIProfile,
    get_country_profile,
    get_mission_order,
    get_module_spec,
    get_module_weight,
)
from game.core.buildings import canonical_building_key, estimate_construction_deposit, get_construction_spec
from game.core.commands import (
    PRIORITY_L1,
    PRIORITY_L2,
    PRIORITY_L3,
    PRIORITY_L4,
    BuildModuleCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    Command,
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    ResolveIndependenceCommand,
    SafetyMode,
    SelectTechCommand,
    SetTaxRateCommand,
    StartLawCommand,
)
from game.core.constants import (
    EXP_LAUNCH,
    ESCROW_IN_TRANSIT,
    LAW_SLOT_COLONY,
    GOOD_ID_BY_CODE,
    LAW_SLOT_LIFE_SUPPORT,
    LAW_SLOT_SPACE,
    LOCAL_ELECTRICITY,
    LOCAL_GOOD_OFFSET,
    LOCAL_HABITATION,
    LOCAL_OXYGEN,
    LOCAL_SHIELDING,
    LOCAL_THERMAL,
    LOCAL_WATER,
    MARKET_GOOD_COUNT,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
    compute_latitude_multiplier_deg,
    compute_latitude_multiplier_rad,
)
from game.core.snapshot import StateSnapshot
from game.economy.accounting import earth_grid_contract_value, space_upkeep_contract_value
from game.economy.orders import space_reorder_levels
from game.space.leases import MAX_LEASE_FEE, MIN_LEASE_FEE
from game.space.missions import ALL_MISSION_SPECS, M3_MISSION_SPECS, MISSION_SPECS

# Space life-support critical local resource -> emergency module mapping
_SPACE_RESOURCE_MODULES: tuple[tuple[int, int, str], ...] = (
    (LOCAL_OXYGEN, 10, "life_support"),
    (LOCAL_WATER, 11, "life_support"),
    (LOCAL_THERMAL, -1, "radiator"),
    (LOCAL_ELECTRICITY, -1, "solar_array"),
)

# Strategic goods checked by L1 emergency supply flag (< 15% storage)
_STRATEGIC_EMERGENCY_GOODS: tuple[int, ...] = (
    GOOD_ID_BY_CODE["goods.water_ice"],
    GOOD_ID_BY_CODE["goods.packaged_food"],
    GOOD_ID_BY_CODE["goods.grain"],
    GOOD_ID_BY_CODE["goods.nuclear_fuel"],
)


# Strategic goods essential for colony survival & energy/propellant replenishment (BUG-01)
_ESSENTIAL_SUPPLY_GOODS: tuple[int, ...] = (
    GOOD_ID_BY_CODE["goods.water_ice"],
    GOOD_ID_BY_CODE["goods.nuclear_fuel"],
    GOOD_ID_BY_CODE["goods.propellants"],
)


def _freeze(v):
    """Nested list -> nested tuple. 1-D and 2-D (every array converted here) use C-level map/tuple; a per-element
    Python call made the conversion about 7x slower than tolist() itself (B2-PERF-02 first measurement)."""
    if not v or not isinstance(v[0], list):
        return tuple(v)
    if not isinstance(v[0][0] if v[0] else None, list):
        return tuple(map(tuple, v))
    return tuple(_freeze(x) for x in v)


def _frozen_tolist(arrays, _sub):
    """Build for _snap_list: the original ``arr.tolist()``, frozen (B2-PERF-04: on exactly the checked array)."""
    return _freeze(arrays[0].tolist())


# B2-PERF-02 P01: _snap_list(snapshot, name) is ``snapshot.<name>.tolist()`` as an immutable tuple (nested for 2-D),
# converted once per snapshot and shared by every country (same Python values, same order; read-only so nobody can
# alter it). It equals _SC.cached_field(snapshot, "tolist", name, _frozen_tolist), i.e. cached(snapshot, "tolist",
# name, (name,), ...), with every check on every call; B2-PERF-07 FIX01 makes it one call (_SC.field_getter).
_snap_list = _SC.field_getter("tolist", _frozen_tolist)


def _snap_list_prefix(snapshot: StateSnapshot, name: str, n: int):
    """``snapshot.<name>[:n].tolist()`` from the shared conversion (tuple slicing has the same bounds rules)."""
    full = _snap_list(snapshot, name)
    return full if len(full) == n else full[:n]


def _estimate_essential_supply_budget(snapshot: StateSnapshot, country_id: int) -> float:
    """Compute cash budget reserve required to fund upcoming life-support & fuel imports (BUG-01)."""
    n_regions = snapshot.region_ids.shape[0]
    has_reg_pop = snapshot.region_pop.shape[0] >= n_regions
    space_regs: list[int] = []
    r_owner = _snap_list_prefix(snapshot, "region_owner_country_id", n_regions)
    r_atmo = _snap_list_prefix(snapshot, "region_has_atmosphere", n_regions)
    r_pop = _snap_list_prefix(snapshot, "region_pop", n_regions) if has_reg_pop else None
    for r in range(n_regions):
        if r_owner[r] == country_id and r_atmo[r] == 0:
            if r_pop is None or r_pop[r] > 0:
                space_regs.append(r)
    if not space_regs:
        return 0.0

    space_set = set(space_regs)
    n_bldgs = snapshot.bldg_ids.shape[0]
    n_markets = snapshot.market_owner_country_id.shape[0]
    has_emp = snapshot.bldg_employment_ratio.shape[0] >= n_bldgs
    has_bank = snapshot.bldg_is_bankrupt.shape[0] >= n_bldgs
    ice_gid = GOOD_ID_BY_CODE["goods.water_ice"]

    in_tr_qty: dict[tuple[int, int], float] = {}
    for d_reg, g_id, qty, _eta_abs in snapshot.in_transit_summary:
        dr = int(d_reg)
        if dr in space_set:
            key = (dr, int(g_id))
            in_tr_qty[key] = in_tr_qty.get(key, 0.0) + float(qty)

    cons_by_reg: dict[int, dict[int, float]] = {r: {} for r in space_regs}
    prod_by_reg: dict[int, dict[int, float]] = {r: {} for r in space_regs}
    # Python lists once: per-element NumPy indexing dominated this loop's cost (AI tick budget).
    b_reg = _snap_list_prefix(snapshot, "bldg_region_id", n_bldgs)
    b_lvl = _snap_list_prefix(snapshot, "bldg_level", n_bldgs)
    b_bank = _snap_list_prefix(snapshot, "bldg_is_bankrupt", n_bldgs) if has_bank else None
    b_emp = _snap_list_prefix(snapshot, "bldg_employment_ratio", n_bldgs) if has_emp else None
    b_in = _snap_list(snapshot, "bldg_in_good_ids")
    b_out = _snap_list(snapshot, "bldg_out_good_ids")
    for b in range(n_bldgs):
        r = b_reg[b]
        if r not in space_set:
            continue
        if b_bank is not None and b_bank[b] != 0:
            continue
        lvl = b_lvl[b]
        if lvl <= 0:
            continue
        emp = float(b_emp[b]) if b_emp is not None else 1.0
        scale = float(lvl) * max(0.1, emp)
        cr = cons_by_reg[r]
        pr = prod_by_reg[r]
        in_ids = b_in[b]
        out_ids = b_out[b]
        for slot in range(4):
            ig = in_ids[slot]
            if ig in _ESSENTIAL_SUPPLY_GOODS:
                cr[ig] = cr.get(ig, 0.0) + float(snapshot.bldg_in_qty_per_lvl[b, slot]) * scale
            og = out_ids[slot]
            if og in _ESSENTIAL_SUPPLY_GOODS:
                pr[og] = pr.get(og, 0.0) + float(snapshot.bldg_out_qty_per_lvl[b, slot]) * scale

    reserve = 0.0
    for r in space_regs:
        mkt = int(snapshot.region_market_id[r])
        cr = cons_by_reg[r]
        pr = prod_by_reg[r]
        for gid in _ESSENTIAL_SUPPLY_GOODS:
            sp_idx = gid - STOCKPILE_OFFSET
            cap = float(snapshot.region_stockpile_max[r, sp_idx])
            if cap <= 0.0:
                continue
            net_burn = max(0.0, cr.get(gid, 0.0) - pr.get(gid, 0.0))
            if net_burn <= 1e-6 and gid != ice_gid:
                continue
            cur = float(snapshot.region_stockpile[r, sp_idx])
            in_tr = in_tr_qty.get((r, gid), 0.0)
            # Same reorder rule as the engine (orders.space_reorder_levels): budget for topping the
            # inventory position up to the order-up-to level over the whole-path lead time.
            lead = (
                float(snapshot.region_supply_lead_weeks[r])
                if snapshot.region_supply_lead_weeks.shape[0] > r
                else 0.0
            )
            _reorder_pt, target = space_reorder_levels(net_burn, cap, lead)
            gap = max(0.0, target - (cur + in_tr))
            if gap > 1e-6:
                p_est = (
                    float(snapshot.market_current_price[mkt, gid])
                    if 0 <= mkt < n_markets
                    else 25.0
                )
                # Include multi-hop propellant/launch surcharge cushion (~1.6x unit market price)
                reserve += gap * max(10.0, p_est) * 1.6

    return reserve


def _active_route_pairs(snapshot: StateSnapshot) -> set[tuple[int, int, int]]:
    """Return active (exp_market, imp_market, good_id) and reverse pairs for deduplication.

    B2-PERF-05 P05-03: the pairs depend only on the four route arrays (never on the asking country), so they are
    built once per snapshot through the cache (same eligibility checks on exactly those four fields) and every
    caller gets a fresh mutable set with the same elements (evaluate_l1_emergency adds to it)."""
    return set(_SC.cached(snapshot, "route_pairs", None, _ROUTE_PAIR_INPUTS, _route_pairs_build))


# The arrays _active_route_pairs reads, in the order _route_pairs_build takes them.
_ROUTE_PAIR_INPUTS = ("route_active", "route_exporter_market", "route_importer_market", "route_good_id")


def _route_pairs_build(arrays, _sub) -> frozenset[tuple[int, int, int]]:
    """The original construction on exactly the given (checked) arrays, frozen."""
    pairs: set[tuple[int, int, int]] = set()
    act_py, em_py, im_py, gid_py = (a.tolist() for a in arrays)
    for tr, act in enumerate(act_py):
        if act == 1:
            em = int(em_py[tr])
            im = int(im_py[tr])
            gid = int(gid_py[tr])
            pairs.add((em, im, gid))
            pairs.add((im, em, gid))
    return frozenset(pairs)


def _reachable_markets(snapshot: StateSnapshot, start_market: int) -> list[int]:
    """Return reachable foreign markets deterministically sorted by hop distance, market ID.

    B2-PERF-02 P02: the market graph is built once per snapshot and each start market's result is cached per
    (snapshot, start_market), returned as a fresh list. Every input is in _REACHABLE_INPUTS, in the order
    _market_adjacency takes them: the market count (market_owner_country_id), the edges (from, to, capacity > 0)
    and region_market_id. The search never looked at the asking country, laws, diplomacy or ownership, so
    countries starting from the same market get the same list, as before.

    B2-PERF-04 (B2-A07-P02): the graph and the search both run on the arrays the cache checked for these five
    fields (one check per call, the graph memoised as an intermediate of the same check)."""
    start = int(start_market)
    found = _SC.cached(
        snapshot, "reachable", start, _REACHABLE_INPUTS,
        lambda arrays, sub: tuple(_bfs_markets(sub("market_adj", lambda: _market_adjacency(*arrays)), start)),
    )
    return list(found)


# Every array the reachable-market result depends on, in _market_adjacency's parameter order (B2-PERF-04 audit of
# real inputs: _bfs_markets reads only the graph and the start market).
_REACHABLE_INPUTS = ("market_owner_country_id", "edge_from_region", "edge_to_region", "edge_capacity_max", "region_market_id")


def _market_adjacency(market_owner_country_id, edge_from_region, edge_to_region, edge_capacity_max,
                      region_market_id) -> tuple[tuple[int, ...], ...]:
    """Undirected market graph, neighbours ascending (the original construction on the snapshot's arrays, frozen)."""
    n_markets = int(market_owner_country_id.shape[0])
    adj: list[list[int]] = [[] for _ in range(n_markets)]
    n_edges = edge_from_region.shape[0]
    for e in range(n_edges):
        if float(edge_capacity_max[e]) <= 0.0:
            continue
        ma = int(region_market_id[int(edge_from_region[e])])
        mb = int(region_market_id[int(edge_to_region[e])])
        if ma != mb and 0 <= ma < n_markets and 0 <= mb < n_markets:
            if mb not in adj[ma]:
                adj[ma].append(mb)
            if ma not in adj[mb]:
                adj[mb].append(ma)
    for m in range(n_markets):
        adj[m].sort()
    return tuple(tuple(a) for a in adj)


def _bfs_markets(adj: tuple[tuple[int, ...], ...], start_market: int) -> list[int]:
    """The original breadth-first search (same visiting order)."""
    visited = {start_market}
    q: deque[int] = deque([start_market])
    out: list[int] = []
    while q:
        cur = q.popleft()
        for nxt in adj[cur]:
            if nxt not in visited:
                visited.add(nxt)
                out.append(nxt)
                q.append(nxt)
    return out


def _find_connecting_market(snapshot: StateSnapshot, my_market: int, my_country: int) -> int:
    """Find a connected foreign market (1-hop or multi-hop) for emergency trade route proposals."""
    reachable = _reachable_markets(snapshot, my_market)
    for m in reachable:
        if int(snapshot.market_owner_country_id[m]) != my_country:
            return m
    if reachable:
        return reachable[0]
    return -1


def _has_connecting_edge(snapshot: StateSnapshot, m_a: int, m_b: int) -> bool:
    if m_a == m_b:
        return False
    return m_b in _reachable_markets(snapshot, m_a)


def _diagnose_space_colony(
    snapshot: StateSnapshot,
    r: int,
    reg_bldgs: list[int] | None = None,
    min_eta_by_gid: dict[int, float] | None = None,
) -> tuple[bool, list[str], list[int]]:
    """Diagnose root causes for a populated space region's life-support & supply risks (P0-02).

    Returns (in_crisis, modules_to_build, urgent_import_good_ids).
    """
    n_bldgs = snapshot.bldg_ids.shape[0]
    has_min_in = snapshot.bldg_min_input_ratio.shape[0] >= n_bldgs
    has_emp = snapshot.bldg_employment_ratio.shape[0] >= n_bldgs
    has_bank = snapshot.bldg_is_bankrupt.shape[0] >= n_bldgs

    pwr_def = float(snapshot.region_local_goods[r, LOCAL_ELECTRICITY, 3])
    thm_def = float(snapshot.region_local_goods[r, LOCAL_THERMAL, 3])
    o2_def = float(snapshot.region_local_goods[r, LOCAL_OXYGEN, 3])
    h2o_def = float(snapshot.region_local_goods[r, LOCAL_WATER, 3])

    o2_cap = float(snapshot.region_stockpile_max[r, 10])
    o2_low = o2_cap > 0.0 and (float(snapshot.region_stockpile[r, 10]) / o2_cap) < 0.20
    h2o_cap = float(snapshot.region_stockpile_max[r, 11])
    h2o_low = h2o_cap > 0.0 and (float(snapshot.region_stockpile[r, 11]) / h2o_cap) < 0.20

    # Fast-path when colony has zero deficits and healthy buffers without pending in-transit ETA risks
    if (
        pwr_def <= 0.05
        and thm_def <= 0.05
        and o2_def <= 0.05
        and h2o_def <= 0.05
        and not o2_low
        and not h2o_low
        and not min_eta_by_gid
    ):
        sp_r = _snap_list(snapshot, "region_stockpile")[r]
        sp_max_r = _snap_list(snapshot, "region_stockpile_max")[r]
        all_healthy = True
        for gid in _STRATEGIC_EMERGENCY_GOODS:
            sp_i = gid - STOCKPILE_OFFSET
            mc = sp_max_r[sp_i]
            if mc > 0.0 and (sp_r[sp_i] / mc) < 0.65:
                all_healthy = False
                break
        if all_healthy:
            return False, [], []

    # Aggregate strategic consumption, local production, and building status on site r
    strat_cons: dict[int, float] = {}
    strat_prod: dict[int, float] = {}
    tier_input_starved: dict[int, list[int]] = {}
    tier_understaffed: dict[int, bool] = {}

    b_iter = reg_bldgs if reg_bldgs is not None else [b for b in range(n_bldgs) if int(snapshot.bldg_region_id[b]) == r]
    # B2-PERF-07 FIX01: the slot loop's good ids from the per-snapshot lists (Python ints equal to int() of the
    # int16 elements; read 8 times per building, so one checked lookup each costs less than the element reads)
    if b_iter:
        in_ids_py = _snap_list(snapshot, "bldg_in_good_ids")
        out_ids_py = _snap_list(snapshot, "bldg_out_good_ids")
    for b in b_iter:
        if has_bank and int(snapshot.bldg_is_bankrupt[b]) != 0:
            continue
        lvl = int(snapshot.bldg_level[b])
        if lvl <= 0:
            continue
        emp = float(snapshot.bldg_employment_ratio[b]) if has_emp else 1.0
        scale = float(lvl) * max(0.1, emp)
        tier = int(snapshot.bldg_tier[b])
        min_in = float(snapshot.bldg_min_input_ratio[b]) if has_min_in else 1.0

        in_ids_b = in_ids_py[b]
        out_ids_b = out_ids_py[b]
        for slot in range(4):
            ig = in_ids_b[slot]
            if 0 <= ig < MARKET_GOOD_COUNT:
                q = float(snapshot.bldg_in_qty_per_lvl[b, slot]) * scale
                if ig >= STOCKPILE_OFFSET:
                    strat_cons[ig] = strat_cons.get(ig, 0.0) + q
                if min_in < 0.80:
                    tier_input_starved.setdefault(tier, []).append(ig)
            og = out_ids_b[slot]
            if STOCKPILE_OFFSET <= og < MARKET_GOOD_COUNT:
                strat_prod[og] = strat_prod.get(og, 0.0) + float(snapshot.bldg_out_qty_per_lvl[b, slot]) * scale

        if tier <= TIER_LIFE_SUPPORT and lvl >= 3 and emp < 0.45:
            tier_understaffed[tier] = True

    urgent_goods: list[int] = []
    # Forecast inventory depletion vs earliest in-transit cargo ETA (using pre-filtered compact summary)
    if min_eta_by_gid is None:
        min_eta_by_gid = {}
        cur_wk = int(snapshot.current_week)
        for d_reg, g_id, _qty, eta_abs in snapshot.in_transit_summary:
            if d_reg == r:
                eta_w = float(max(1, eta_abs - cur_wk))
                prev_e = min_eta_by_gid.get(g_id)
                if prev_e is None or eta_w < prev_e:
                    min_eta_by_gid[g_id] = eta_w

    for gid in _STRATEGIC_EMERGENCY_GOODS:
        sp_idx = gid - STOCKPILE_OFFSET
        max_cap = float(snapshot.region_stockpile_max[r, sp_idx])
        if max_cap <= 0.0:
            continue
        usable = float(snapshot.region_stockpile[r, sp_idx])
        cons = strat_cons.get(gid, 0.0)
        prod = strat_prod.get(gid, 0.0)
        net_def = cons - prod
        min_eta = min_eta_by_gid.get(gid)

        exhaust_soon = False
        if net_def > 1e-6:
            weeks_left = usable / net_def
            if min_eta is not None and weeks_left < min_eta:
                exhaust_soon = True
            elif weeks_left < 14.0 and min_eta is None:
                exhaust_soon = True
        if (usable / max_cap) < 0.18 or exhaust_soon:
            urgent_goods.append(gid)

    # Root-cause module expansion decision (do NOT build facility when input or upstream tier is bottleneck!)
    mods_to_build: list[str] = []

    if thm_def > 0.05:
        rad_starved = tier_input_starved.get(TIER_RADIATOR, [])
        if rad_starved:
            for g in rad_starved:
                if g not in urgent_goods:
                    urgent_goods.append(g)
        elif not tier_understaffed.get(TIER_RADIATOR, False):
            mods_to_build.append("radiator")

    if pwr_def > 0.05:
        pwr_starved = tier_input_starved.get(TIER_POWER, [])
        if pwr_starved:
            for g in pwr_starved:
                if g not in urgent_goods:
                    urgent_goods.append(g)
        elif thm_def <= 0.15 and not tier_understaffed.get(TIER_POWER, False):
            has_solar = any(
                int(snapshot.bldg_region_id[b]) == r and snapshot.bldg_keys[b] == "solar_array"
                for b in range(n_bldgs)
            )
            mods_to_build.append("solar_array" if has_solar else "space_reactor")

    if o2_def > 0.05 or h2o_def > 0.05 or o2_low or h2o_low:
        ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
        ice_stock = float(snapshot.region_stockpile[r, ice_id - STOCKPILE_OFFSET])
        ice_cons = strat_cons.get(ice_id, 0.0)
        ls_starved = tier_input_starved.get(TIER_LIFE_SUPPORT, [])
        input_bottleneck = bool(ls_starved) or (ice_cons > 0.0 and ice_stock <= max(1.0, ice_cons * 1.5))
        upstream_bottleneck = pwr_def > 0.15 or thm_def > 0.15
        if input_bottleneck:
            if ice_id not in urgent_goods:
                urgent_goods.append(ice_id)
            for g in ls_starved:
                if g not in urgent_goods:
                    urgent_goods.append(g)
        elif not upstream_bottleneck and not tier_understaffed.get(TIER_LIFE_SUPPORT, False):
            mods_to_build.append("life_support")

    in_crisis = (pwr_def > 0.05 or thm_def > 0.05 or o2_def > 0.05 or h2o_def > 0.05 or o2_low or h2o_low)
    return in_crisis, mods_to_build, urgent_goods


def _is_space_node_in_crisis(snapshot: StateSnapshot, r: int) -> bool:
    if snapshot.region_has_atmosphere[r] != 0:
        return False
    for lg_idx, sp_idx, _ in _SPACE_RESOURCE_MODULES:
        if float(snapshot.region_local_goods[r, lg_idx, 3]) > 0.05:
            return True
        if sp_idx >= 0:
            cap = float(snapshot.region_stockpile_max[r, sp_idx])
            if cap > 0.0 and (float(snapshot.region_stockpile[r, sp_idx]) / cap) < 0.20:
                return True
    return False


def evaluate_l1_emergency(snapshot: StateSnapshot, country_id: int) -> list[Command]:
    """L1 Emergency Response (1w): root-cause space life-support, forecast procurement, bankruptcy guard."""
    cmds: list[Command] = []
    n_regions = snapshot.region_ids.shape[0]
    n_bldgs = snapshot.bldg_ids.shape[0]
    has_reg_pop = snapshot.region_pop.shape[0] >= n_regions

    reg_owner_py = _snap_list(snapshot, "region_owner_country_id")
    reg_atmo_py = _snap_list(snapshot, "region_has_atmosphere")
    reg_mkt_py = _snap_list(snapshot, "region_market_id")
    reg_pop_py = _snap_list(snapshot, "region_pop") if has_reg_pop else None
    sp_py = _snap_list(snapshot, "region_stockpile")
    sp_max_py = _snap_list(snapshot, "region_stockpile_max")

    my_regs: list[int] = []
    my_space_regs: set[int] = set()
    for r in range(n_regions):
        if int(reg_owner_py[r]) != country_id:
            continue
        my_regs.append(r)
        if reg_atmo_py[r] == 0 and (reg_pop_py is None or int(reg_pop_py[r]) > 0):
            my_space_regs.add(r)

    active_pairs: set[tuple[int, int, int]] | None = None
    reachable_cache: dict[int, list[int]] = {}
    free_route_slots: int | None = None
    l1_closed_routes: set[int] = set()

    # Pre-group buildings and in-transit ETAs for this country's populated space colonies (avoids O(R*B) loop)
    reg_bldgs_map: dict[int, list[int]] = {r: [] for r in my_space_regs}
    reg_eta_map: dict[int, dict[int, float]] = {r: {} for r in my_space_regs}
    reg_transit_qty: dict[int, dict[int, float]] = {r: {} for r in my_space_regs}
    if my_space_regs:
        bldg_reg_py = _snap_list(snapshot, "bldg_region_id")  # B2-PERF-07 FIX01: only read when it is used
        for b, rb in enumerate(bldg_reg_py):
            # B2-PERF-07 FIX01: rb is already a Python number from the per-snapshot list; int() did not change the
            # dict lookup (equal numbers hash equal), so the lookup uses rb itself
            if rb in reg_bldgs_map:
                reg_bldgs_map[rb].append(b)
        cur_wk = int(snapshot.current_week)
        for d_reg, g_id, qty_t, eta_abs in snapshot.in_transit_summary:
            dr = int(d_reg)
            if dr in reg_eta_map:
                tq = reg_transit_qty[dr]
                tq[g_id] = tq.get(g_id, 0.0) + float(qty_t)
                eta_w = float(max(1, eta_abs - cur_wk))
                emap = reg_eta_map[dr]
                prev_e = emap.get(g_id)
                if prev_e is None or eta_w < prev_e:
                    emap[g_id] = eta_w

    for r in my_regs:
        reg_pop = int(reg_pop_py[r]) if reg_pop_py is not None else 1
        urgent_goods: list[int] = []

        # 1) Space node root-cause life-support diagnosis (skip dead/unpopulated sites!)
        if r in my_space_regs:
            site_bldgs = reg_bldgs_map[r]
            in_crisis, deficient_modules, urgent_goods = _diagnose_space_colony(
                snapshot, r, reg_bldgs=site_bldgs, min_eta_by_gid=reg_eta_map[r]
            )

            # Conserve strategic inputs on space colonies facing forecast/low-stock shortage: step down pm.advanced -> pm.basic
            if urgent_goods:
                urgent_set = set(urgent_goods)
                for b in site_bldgs:
                    # Never step down a survival utility (radiator / power / life support): losing its
                    # capacity cascades into a site-wide thermal or power cutoff that kills the colony.
                    if int(snapshot.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER, TIER_LIFE_SUPPORT):
                        continue
                    if int(snapshot.bldg_active_pms[b, 0]) == 1 and int(snapshot.bldg_level[b]) > 0:
                        uses_urgent = any(int(snapshot.bldg_in_good_ids[b, s]) in urgent_set for s in range(4))
                        if uses_urgent:
                            cmds.append(
                                ChangePMCommand(
                                    country_id=country_id,
                                    facility_id=b,
                                    target_pm_id="pm.basic",
                                    priority=PRIORITY_L1,
                                )
                            )

            if in_crisis:
                # Throttle Tier 3 industry on site r to save power, thermal, and water_ice
                for b in site_bldgs:
                    if int(snapshot.bldg_tier[b]) == TIER_INDUSTRY and float(snapshot.bldg_throttle[b]) > 0.55:
                        cmds.append(
                            ChangePMCommand(
                                country_id=country_id,
                                facility_id=b,
                                target_pm_id="pm.tier3_throttle_50",
                                priority=PRIORITY_L1,
                            )
                        )

            if deficient_modules:
                queued_l1 = {
                    (int(q["region_id"]), canonical_building_key(str(q.get("module_key", ""))))
                    for q in snapshot.construction_queue
                    if int(q.get("country_id", -1)) == country_id
                }
                for mod_id in deficient_modules:
                    canon_mod = canonical_building_key(mod_id)
                    if (r, canon_mod) in queued_l1:
                        continue
                    matched_key = next(
                        (
                            snapshot.bldg_keys[b]
                            for b in site_bldgs
                            if canonical_building_key(snapshot.bldg_keys[b]) == canon_mod
                            and (snapshot.bldg_is_bankrupt.shape[0] <= b or int(snapshot.bldg_is_bankrupt[b]) == 0)
                        ),
                        None,
                    )
                    if matched_key is not None:
                        queued_l1.add((r, canon_mod))
                        cmds.append(
                            BuildModuleCommand(
                                country_id=country_id,
                                site_id=r,
                                module_type_id=matched_key,
                                priority_slot=0,
                                priority=PRIORITY_L1,
                            )
                        )

        # 2) Forecast / low-reserve emergency procurement (for populated regions; avoid duplicate & slot spam)
        if reg_pop <= 0:
            continue
        my_market = int(reg_mkt_py[r])
        check_gids = list(urgent_goods)
        sp_r = sp_py[r]
        sp_max_r = sp_max_py[r]
        for gid in _STRATEGIC_EMERGENCY_GOODS:
            sp_idx = gid - STOCKPILE_OFFSET
            cap = float(sp_max_r[sp_idx])
            if cap > 0.0 and (float(sp_r[sp_idx]) / cap) < 0.15:
                if gid not in check_gids:
                    check_gids.append(gid)

        for gid in check_gids:
            # Extra import routes cannot beat the launch windows the cargo already in transit waits for:
            # only open one when on-hand plus in-transit stock is below the engine's reorder point.
            # Otherwise each forecast shortfall added more cargo to the queue and the importer's money
            # sat in escrow (Psyche had ~11,600 ice queued for a 2,500 store and IDN went broke).
            if r in my_space_regs and 0 <= gid - STOCKPILE_OFFSET < len(sp_max_r):
                cap_g = float(sp_max_r[gid - STOCKPILE_OFFSET])
                dem_g = 0.0
                for b in reg_bldgs_map[r]:
                    if int(snapshot.bldg_level[b]) <= 0:
                        continue
                    emp_g = float(snapshot.bldg_employment_ratio[b]) if snapshot.bldg_employment_ratio.shape[0] > b else 1.0
                    for s_i in range(4):
                        if int(snapshot.bldg_in_good_ids[b, s_i]) == gid:
                            dem_g += float(snapshot.bldg_in_qty_per_lvl[b, s_i]) * int(snapshot.bldg_level[b]) * max(0.1, emp_g)
                lead_g = float(snapshot.region_supply_lead_weeks[r]) if snapshot.region_supply_lead_weeks.shape[0] > r else 0.0
                reorder_g, _ = space_reorder_levels(dem_g, cap_g, lead_g)
                if float(sp_r[gid - STOCKPILE_OFFSET]) + reg_transit_qty[r].get(gid, 0.0) >= reorder_g:
                    continue
            if free_route_slots is None:
                free_route_slots = _snap_list(snapshot, "route_active").count(0) if snapshot.route_active.shape[0] > 0 else 0
            if free_route_slots <= 0:
                best_trim = -1
                best_trim_vol = 1e18
                for tr_i in range(snapshot.route_active.shape[0]):
                    if tr_i in l1_closed_routes or snapshot.route_active[tr_i] != 1:
                        continue
                    im_c = int(snapshot.market_owner_country_id[int(snapshot.route_importer_market[tr_i])])
                    if im_c != country_id:
                        continue
                    tg = int(snapshot.route_good_id[tr_i])
                    if tg in _STRATEGIC_EMERGENCY_GOODS or tg == 50:
                        continue
                    tvol = float(snapshot.route_volume[tr_i])
                    if tvol < best_trim_vol:
                        best_trim_vol = tvol
                        best_trim = tr_i
                if best_trim >= 0:
                    l1_closed_routes.add(best_trim)
                    free_route_slots += 1
                    cmds.append(CloseTradeRouteCommand(country_id=country_id, route_id=best_trim, priority=PRIORITY_L1))
                else:
                    break
            if active_pairs is None:
                active_pairs = _active_route_pairs(snapshot)
            if my_market not in reachable_cache:
                reachable_cache[my_market] = _reachable_markets(snapshot, my_market)
            reachable = reachable_cache[my_market]
            src_m = -1
            for cand_m in reachable:
                if int(snapshot.market_owner_country_id[cand_m]) != country_id and (cand_m, my_market, gid) not in active_pairs:
                    src_m = cand_m
                    break
            if src_m >= 0:
                active_pairs.add((src_m, my_market, gid))
                active_pairs.add((my_market, src_m, gid))
                free_route_slots -= 1
                cmds.append(
                    OpenTradeRouteCommand(
                        country_id=country_id,
                        source_market=src_m,
                        target_market=my_market,
                        good_id=gid,
                        is_import=True,
                        is_emergency=True,
                        priority=PRIORITY_L1,
                    )
                )
                break

    # 3) Fiscal bankruptcy guard
    treasury = float(snapshot.country_treasury[country_id])
    net_bal = float(snapshot.country_net_balance[country_id])
    if treasury < 0.0 and net_bal < 0.0:
        cur_tax = int(snapshot.country_tax_level[country_id])
        rad = float(snapshot.country_radical_ratio[country_id])
        new_tax = min(cur_tax + 1, 4) if rad < 0.35 else cur_tax
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=new_tax,
                pause_construction=True,
                priority=PRIORITY_L1,
            )
        )

    # 4) M3 Independence Crisis Resolution (P0-5 / §8.4.3)
    col_law = int(snapshot.country_laws[country_id, LAW_SLOT_COLONY]) if snapshot.country_laws.shape[1] > LAW_SLOT_COLONY else 1
    for rid, cid, _will_w, cap_k, opened_week in snapshot.independence_crises:
        if cid == country_id and (snapshot.current_week - opened_week) >= 2:
            choice = "FEDERAL_COMPACT" if (cap_k >= 75.0 and col_law != 3) else "GRANT_AUTONOMY"
            cmds.append(
                ResolveIndependenceCommand(
                    country_id=country_id,
                    region_id=rid,
                    choice=choice,
                    priority=PRIORITY_L1,
                )
            )

    return cmds


def _marginal_public_upkeep(snapshot: StateSnapshot, b: int, r: int, is_space: bool) -> float:
    """Extra weekly treasury upkeep one more level of building b adds (stage 4 §3b contracts)."""
    tier = int(snapshot.bldg_tier[b])
    eff = float(snapshot.bldg_efficiency[b]) if snapshot.bldg_efficiency.shape[0] > b else 1.0
    if eff <= 0.0:
        eff = 1.0
    lvl = int(snapshot.bldg_level[b])
    if is_space and tier in (TIER_RADIATOR, TIER_POWER, TIER_LIFE_SUPPORT):
        per_lvl = 0.0
        if lvl > 0 and snapshot.bldg_employment_ratio.shape[0] > b:
            per_lvl = space_upkeep_contract_value(
                b, r, tier, eff, snapshot.bldg_level, snapshot.bldg_employment_ratio,
                snapshot.bldg_out_good_ids, snapshot.bldg_out_qty_per_lvl, snapshot.region_local_goods,
            ) / float(lvl)
        if tier in (TIER_RADIATOR, TIER_POWER):
            per_lvl = max(per_lvl, 1200.0 * eff)
        return per_lvl
    if not is_space and tier == TIER_POWER:
        if lvl > 0 and snapshot.bldg_employment_ratio.shape[0] > b:
            return earth_grid_contract_value(b, eff, snapshot.bldg_level, snapshot.bldg_employment_ratio) / float(lvl)
        return 1200.0 * eff
    return 0.0


def _labor_availability_factor(snapshot: StateSnapshot, region_idx: int, req_jobs: dict[int, int]) -> float:
    if not req_jobs:
        return 1.0
    min_ratio = 1.0
    for prof_id, demand in req_jobs.items():
        if demand <= 0:
            continue
        avail = float(snapshot.region_qualified_labor[region_idx, prof_id])
        ratio = avail / float(demand)
        if ratio < min_ratio:
            min_ratio = ratio
    return max(0.2, min(1.0, min_ratio))


def evaluate_l2_economy(
    snapshot: StateSnapshot,
    country_id: int,
    profile: CountryAIProfile,
) -> list[Command]:
    """L2 Economic Operations (4w): build_score construction, PM switching, TradeRoute open/close."""
    cmds: list[Command] = []
    n_regions = snapshot.region_ids.shape[0]
    n_bldgs = snapshot.bldg_ids.shape[0]
    n_markets = snapshot.market_owner_country_id.shape[0]
    # This country's buildings per region, ascending id (one pass instead of a region x building scan)
    bldg_region_py = _snap_list(snapshot, "bldg_region_id")
    owner_py = _snap_list(snapshot, "region_owner_country_id")
    atmo_py = _snap_list(snapshot, "region_has_atmosphere")  # B2-PERF-07 FIX01: int8 -> Python int, same comparisons
    bldgs_by_region: dict[int, list[int]] = {}
    for b_i, r_i in enumerate(bldg_region_py):
        if 0 <= r_i < n_regions and owner_py[r_i] == country_id:
            bldgs_by_region.setdefault(r_i, []).append(b_i)
    my_bldgs = [b_i for r_i in sorted(bldgs_by_region) for b_i in bldgs_by_region[r_i]]
    my_bldgs.sort()

    # Restore throttled Tier 3 buildings when space node is healthy again
    for r in range(n_regions):
        if owner_py[r] != country_id:
            continue
        if atmo_py[r] == 0 and not _is_space_node_in_crisis(snapshot, r):
            for b in bldgs_by_region.get(r, ()):
                if (
                    int(snapshot.bldg_tier[b]) == TIER_INDUSTRY
                    and float(snapshot.bldg_throttle[b]) < 0.99
                ):
                    cmds.append(
                        ChangePMCommand(
                            country_id=country_id,
                            facility_id=b,
                            target_pm_id="pm.tier3_normal_100",
                            priority=PRIORITY_L2,
                        )
                    )

    # Protect deep-space supply stability: reserve essential life-support/fuel import budget before discretionary expansion
    treasury = float(snapshot.country_treasury[country_id])
    essential_reserve = _estimate_essential_supply_budget(snapshot, country_id)
    has_populated_space = any(
        owner_py[r] == country_id
        and atmo_py[r] == 0
        and (snapshot.region_pop.shape[0] <= r or int(snapshot.region_pop[r]) > 0)
        for r in range(n_regions)
    )
    paused = snapshot.country_construction_paused[country_id] == 1
    constr_cap = float(snapshot.country_construction_capacity[country_id])
    queued_targets = {
        (int(q["region_id"]), canonical_building_key(str(q.get("module_key", ""))))
        for q in snapshot.construction_queue
        if int(q.get("country_id", -1)) == country_id
    }

    # Fiscal discipline: recurring public upkeep only grows while the operating balance can carry it
    fiscal_avg = (
        float(snapshot.country_fiscal_balance_avg[country_id])
        if snapshot.country_fiscal_balance_avg.shape[0] > country_id
        else float("inf")
    )

    if not paused and constr_cap > 0.0:
        best_score = 0.0
        best_tie = 0
        c_key = country_key(snapshot.country_codes[country_id]) if country_id < len(snapshot.country_codes) else country_id
        tie_prefix = hash_uint64_prefix(snapshot.world_seed, c_key)  # P03: same first two rounds for every building
        best_candidate: tuple[int, str] | None = None
        ice_id_l2 = GOOD_ID_BY_CODE["goods.water_ice"]
        ice_sp_l2 = ice_id_l2 - STOCKPILE_OFFSET
        nf_id_l2 = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
        nf_sp_l2 = nf_id_l2 - STOCKPILE_OFFSET

        for r in range(n_regions):
            if owner_py[r] != country_id:
                continue
            m = int(snapshot.region_market_id[r])
            is_space = snapshot.region_has_atmosphere[r] == 0
            if is_space and snapshot.region_pop.shape[0] > r and int(snapshot.region_pop[r]) <= 0:
                continue
            space_ice_cap = float(snapshot.region_stockpile_max[r, ice_sp_l2]) if is_space else 0.0
            space_ice_ratio = (float(snapshot.region_stockpile[r, ice_sp_l2]) / space_ice_cap) if space_ice_cap > 0.0 else 1.0
            space_nf_cap = float(snapshot.region_stockpile_max[r, nf_sp_l2]) if is_space else 0.0
            space_nf_ratio = (float(snapshot.region_stockpile[r, nf_sp_l2]) / space_nf_cap) if space_nf_cap > 0.0 else 1.0
            space_pwr_def = float(snapshot.region_local_goods[r, LOCAL_ELECTRICITY, 3]) if is_space else 0.0
            space_o2_def = float(snapshot.region_local_goods[r, LOCAL_OXYGEN, 3]) if is_space else 0.0
            space_h2o_def = float(snapshot.region_local_goods[r, LOCAL_WATER, 3]) if is_space else 0.0
            space_heat_def = float(snapshot.region_local_goods[r, LOCAL_THERMAL, 3]) if is_space else 0.0
            space_hab_def = float(snapshot.region_local_goods[r, LOCAL_HABITATION, 3]) if is_space else 0.0
            space_shield_def = float(snapshot.region_local_goods[r, LOCAL_SHIELDING, 3]) if is_space else 0.0

            for b in bldgs_by_region.get(r, ()):
                if snapshot.bldg_is_bankrupt.shape[0] > b and int(snapshot.bldg_is_bankrupt[b]) != 0:
                    continue
                mod_key = snapshot.bldg_keys[b]
                canon_key = canonical_building_key(mod_key)
                if (r, canon_key) in queued_targets:
                    continue
                # Avoid prematurely doubling life-support or fission burn on space colonies without buffer or deficit
                if is_space and canon_key == "building.life_support_plant" and (space_ice_ratio < 0.55 or (space_o2_def <= 0.05 and space_h2o_def <= 0.05)):
                    continue
                if is_space and canon_key == "building.space_reactor" and (space_nf_ratio < 0.70 or space_pwr_def <= 0.05):
                    continue
                if is_space and canon_key in ("building.space_hab_module", "building.radiation_shield_dome") and (space_ice_ratio < 0.35 or space_nf_ratio < 0.35):
                    continue
                # Do not add levels nobody staffs: an added level only takes idle workers of the same
                # profession, so a building that is already understaffed stays empty while its wage rate
                # climbs 2% a week (Biak's nuclear-fuel plant went from level 15 to 43 at 5% staffing
                # because the fuel price stayed high, and Psyche's reactor then ran out of fuel). Space capacity is also only added against an
                # actual local shortfall because the treasury pays its contract.
                if int(snapshot.bldg_level[b]) > 0 and snapshot.bldg_employment_ratio.shape[0] > b:
                    if float(snapshot.bldg_employment_ratio[b]) < AI_EXPAND_MIN_EMPLOYMENT:
                        continue
                if is_space and canon_key == "building.radiator_array" and space_heat_def <= 0.05:
                    continue
                if is_space and canon_key == "building.space_hab_module" and space_hab_def <= 0.05:
                    continue
                if is_space and canon_key == "building.radiation_shield_dome" and space_shield_def <= 0.05:
                    continue
                if is_space and canon_key == "building.space_isru_plant" and (space_nf_ratio < 0.45 or int(snapshot.bldg_level[b]) >= 4):
                    continue
                spec = get_module_spec(mod_key)
                cspec = get_construction_spec(canon_key)
                if spec is None or cspec is None or not cspec.ai_buildable:
                    continue
                if spec.space_only and not is_space:
                    continue
                if spec.earth_only and is_space:
                    continue
                if canon_key == "building.construction_sector" and int(snapshot.bldg_level[b]) >= 8:
                    continue
                # Respect essential colony supply reserve for ALL L2 discretionary builds
                est_deposit = estimate_construction_deposit(
                    cspec, snapshot.market_current_price[m] if 0 <= m < n_markets else None
                )
                req_treas_floor = essential_reserve + max(est_deposit, 4.0 * spec.weekly_construction_cost)
                if treasury < req_treas_floor:
                    continue
                if snapshot.space_tech_gating and cspec.required_tech_idx >= 0:
                    if int(snapshot.country_tech_owned[country_id, cspec.required_tech_idx]) == 0:
                        continue
                # Space expansion and grid plants add weekly treasury upkeep: skip unless the smoothed
                # operating balance covers it (L1 emergency builds for failing colonies are not gated).
                if is_space or int(snapshot.bldg_tier[b]) == TIER_POWER:
                    if fiscal_avg < AI_FISCAL_MARGIN + _marginal_public_upkeep(snapshot, b, r, is_space):
                        continue

                gid = spec.primary_good_id
                if gid < MARKET_GOOD_COUNT:
                    p_base = float(snapshot.market_base_price[m, gid])
                    p_curr = float(snapshot.market_current_price[m, gid])
                else:
                    lg = gid - 57
                    p_base = float(snapshot.market_base_price[m, gid])
                    p_curr = float(snapshot.region_local_goods[r, lg, 2])
                price_ratio = (p_curr / p_base) if p_base > 0.0 else 1.0

                cur_profit = float(snapshot.bldg_revenue[b] - snapshot.bldg_input_cost[b] - snapshot.bldg_wages_paid[b])
                expected_profit = max(spec.base_expected_profit, cur_profit)
                strat_w = get_module_weight(profile, mod_key)
                labor_f = _labor_availability_factor(snapshot, r, spec.required_jobs)
                # Favor goods priced above base (a shortage) or buildings that still earn a real margin.
                # A thin margin or a below-base price means the market is already supplied: building more
                # there only lowered prices and wages-driven profit until no dividends were left
                # (CHI grew Earth industry 29 -> 202 levels while revenue stayed flat).
                rev_b = float(snapshot.bldg_revenue[b])
                margin_ok = cur_profit > 0.0 and cur_profit >= AI_EXPAND_MIN_MARGIN * rev_b
                demand_signal = max(0.05 if margin_ok else 0.0, price_ratio - AI_EXPAND_PRICE_RATIO)
                score = demand_signal * max(1.0, expected_profit) * strat_w * labor_f

                tie = hash_uint64_with_prefix(tie_prefix, snapshot.current_week + b, 2)
                if score > best_score or (score > 0.0 and score == best_score and tie > best_tie):
                    best_score = score
                    best_tie = tie
                    best_candidate = (r, mod_key)

        if best_candidate is not None:
            cmds.append(
                BuildModuleCommand(
                    country_id=country_id,
                    site_id=best_candidate[0],
                    module_type_id=best_candidate[1],
                    priority_slot=1,
                    priority=PRIORITY_L2,
                )
            )

    # 2) PM Upgrade / Downgrade evaluation
    space_local_outputs: set[tuple[int, int]] | None = None
    for b in my_bldgs:
        r = bldg_region_py[b]
        if int(snapshot.bldg_level[b]) <= 0:
            continue

        m = int(snapshot.region_market_id[r])
        cur_pm = int(snapshot.bldg_active_pms[b, 0])
        rev = float(snapshot.bldg_revenue[b])
        in_cost = float(snapshot.bldg_input_cost[b])
        wages = float(snapshot.bldg_wages_paid[b])
        cur_profit = rev - in_cost - wages
        streak = int(snapshot.bldg_deficit_streak[b])
        # Price of the main market output vs base: pm.advanced adds 35% output, which only pays while
        # the good is short. With the market already supplied the extra output just lowered the price
        # (IDN Earth plants earned 20-50% less on pm.advanced than on pm.basic).
        out_ratio = -1.0
        og_p = int(snapshot.bldg_out_good_ids[b, 0])
        if 0 <= og_p < MARKET_GOOD_COUNT:
            pb_o = float(snapshot.market_base_price[m, og_p])
            if pb_o > 0.0:
                out_ratio = float(snapshot.market_current_price[m, og_p]) / pb_o
        cooled_pm = (snapshot.current_week - int(snapshot.bldg_pm_last_changed_week[b])) >= 12

        # Downgrade rollback ignores 12w cooldown after 8 consecutive deficit weeks; after the cooldown
        # also when the output sells below base price at a thin margin.
        glut_rollback = (
            cooled_pm
            and 0.0 <= out_ratio < AI_PM_PRICE_RATIO
            and cur_profit < AI_EXPAND_MIN_MARGIN * rev
        )
        # Construction capacity is 30 points per staffed level whatever the PM, so pm.advanced on the
        # construction sector only burns 60% more inputs: never pick it, and roll it back after the cooldown.
        is_constr = canonical_building_key(snapshot.bldg_keys[b]) == "building.construction_sector"
        if is_constr and cooled_pm:
            glut_rollback = True
        if cur_pm == 1 and (streak >= 8 or glut_rollback):
            exp_basic_profit = (rev / 1.35) - (in_cost / 1.60) - wages
            if glut_rollback or (exp_basic_profit > 0.0 and exp_basic_profit > cur_profit):
                cmds.append(
                    ChangePMCommand(
                        country_id=country_id,
                        facility_id=b,
                        target_pm_id="pm.basic",
                        priority=PRIORITY_L2,
                    )
                )
                continue

        # Upgrade requires +15% expected profit, all inputs < 1.35 price ratio, 12w cooldown, and tech unlock
        can_adv = (not snapshot.space_tech_gating) or int(snapshot.country_tech_owned[country_id, 1]) == 1
        # A space utility's revenue is the treasury contract, so its "profit" is the country paying itself
        # while the advanced PM burns 60% more fuel, ice and alloys. Upgrade it only when its own local
        # output is actually short at the site.
        utility_ok = True
        if atmo_py[r] == 0 and int(snapshot.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER, TIER_LIFE_SUPPORT):
            utility_ok = False
            for slot in range(4):
                og_u = int(snapshot.bldg_out_good_ids[b, slot])
                if og_u >= LOCAL_GOOD_OFFSET and float(snapshot.region_local_goods[r, og_u - LOCAL_GOOD_OFFSET, 3]) > 0.05:
                    utility_ok = True
                    break
        if utility_ok and out_ratio >= 0.0 and out_ratio < AI_PM_PRICE_RATIO:
            utility_ok = False
        if is_constr:
            utility_ok = False
        if utility_ok and can_adv and cur_pm == 0 and cooled_pm:
            if cur_profit > 0.0:
                exp_new_profit = (rev * 1.35) - (in_cost * 1.60) - wages
                if exp_new_profit >= cur_profit * 1.15:
                    inputs_cheap = True
                    is_space_bldg = snapshot.region_has_atmosphere[r] == 0
                    for slot in range(4):
                        gid = int(snapshot.bldg_in_good_ids[b, slot])
                        if 0 <= gid < MARKET_GOOD_COUNT:
                            pb = float(snapshot.market_base_price[m, gid])
                            pc = float(snapshot.market_current_price[m, gid])
                            if pb > 0.0 and (pc / pb) >= 1.35:
                                inputs_cheap = False
                                break
                            # Guard space colonies against +60% strategic burn (nuclear_fuel/water_ice/propellants) without strong buffer
                            if is_space_bldg and gid >= STOCKPILE_OFFSET:
                                sp_i = gid - STOCKPILE_OFFSET
                                sp_cap = float(snapshot.region_stockpile_max[r, sp_i])
                                sp_cur = float(snapshot.region_stockpile[r, sp_i])
                                if sp_cap > 0.0 and (sp_cur / sp_cap) < 0.80:
                                    if space_local_outputs is None:
                                        space_local_outputs = set()
                                        for ob in range(n_bldgs):
                                            if int(snapshot.bldg_level[ob]) > 0:
                                                orr = int(snapshot.bldg_region_id[ob])
                                                for os in range(4):
                                                    og_v = int(snapshot.bldg_out_good_ids[ob, os])
                                                    if og_v >= STOCKPILE_OFFSET:
                                                        space_local_outputs.add((orr, og_v))
                                    if (r, gid) not in space_local_outputs:
                                        inputs_cheap = False
                                        break
                    if inputs_cheap:
                        cmds.append(
                            ChangePMCommand(
                                country_id=country_id,
                                facility_id=b,
                                target_pm_id="pm.advanced",
                                priority=PRIORITY_L2,
                            )
                        )

    # 3) TradeRoute Close & Open evaluation (protect essential colony supply routes & avoid churn BUG-01/BUG-07)
    my_markets = [m for m in range(n_markets) if int(snapshot.market_owner_country_id[m]) == country_id]
    my_market_set = set(my_markets)
    active_routes_count = 0
    closed_l2_routes: set[int] = set()
    trimmable_route_id = -1
    trimmable_vol = 1e18

    has_order_arrays = (
        snapshot.market_buy_orders.shape[0] >= n_markets
        and snapshot.market_sell_orders.shape[0] >= n_markets
    )
    sell_orders_py = _snap_list(snapshot, "market_sell_orders") if has_order_arrays else []

    # B2-PERF-07 FIX01: route tables as per-snapshot lists (Python ints / floats equal to int() / float() of the
    # elements; route_active is int8, compared with 1 exactly as before). Indexed by the same tr.
    r_active_py = _snap_list(snapshot, "route_active")
    r_imp_py = _snap_list(snapshot, "route_importer_market")
    r_good_py = _snap_list(snapshot, "route_good_id")

    # Count healthy routes per (imp_m, gid) so last essential route isn't closed blindly
    import_route_counts: dict[tuple[int, int], int] = {}
    for tr in range(snapshot.route_active.shape[0]):
        if r_active_py[tr] == 1:
            im = r_imp_py[tr]
            if im in my_market_set:
                k = (im, r_good_py[tr])
                import_route_counts[k] = import_route_counts.get(k, 0) + 1

    r_exp_py = _snap_list(snapshot, "route_exporter_market")
    for tr in range(snapshot.route_active.shape[0]):
        if r_active_py[tr] != 1:
            continue
        imp_m = r_imp_py[tr]
        exp_m = r_exp_py[tr]
        if imp_m in my_market_set:
            active_routes_count += 1
            tvol = float(snapshot.route_volume[tr])
            tgid = r_good_py[tr]
            streak = int(snapshot.route_deficit_streak[tr])
            is_essential_r = has_populated_space and tgid in _ESSENTIAL_SUPPLY_GOODS
            exp_has_supply = (not has_order_arrays) or (sell_orders_py[exp_m][tgid] > 0.5)
            same_good_routes = import_route_counts.get((imp_m, tgid), 1)
            if is_essential_r:
                # Close essential colony import route ONLY if exporter is empty AND alternative exists (or volume collapsed)
                can_close_ess = (not exp_has_supply and same_good_routes > 1) or (tvol < 0.25 and same_good_routes > 1)
                if can_close_ess:
                    closed_l2_routes.add(tr)
                    import_route_counts[(imp_m, tgid)] = max(0, same_good_routes - 1)
                    cmds.append(CloseTradeRouteCommand(country_id=country_id, route_id=tr, priority=PRIORITY_L2))
                continue

            if streak >= 14 or tvol < 0.5:
                closed_l2_routes.add(tr)
                cmds.append(
                    CloseTradeRouteCommand(
                        country_id=country_id,
                        route_id=tr,
                        priority=PRIORITY_L2,
                    )
                )
            elif tgid < 47 and tvol < 3.0 and tvol < trimmable_vol:
                trimmable_vol = tvol
                trimmable_route_id = tr

    free_global_slots = (int((snapshot.route_active == 0).sum()) if snapshot.route_active.shape[0] > 0 else 0) + len(closed_l2_routes)
    max_routes = 5 + int(max(0.0, float(snapshot.country_bureaucracy[country_id])) // 20.0)
    effective_active = max(0, active_routes_count - len(closed_l2_routes))
    if effective_active < max_routes and my_markets and (free_global_slots > 4 or trimmable_route_id >= 0):
        active_pairs = _active_route_pairs(snapshot)
        good_route_counts: dict[int, int] = {}
        for tr in range(snapshot.route_active.shape[0]):
            if r_active_py[tr] == 1:
                g = r_good_py[tr]
                good_route_counts[g] = good_route_counts.get(g, 0) + 1

        base_prices_py = _snap_list(snapshot, "market_base_price")
        curr_prices_py = _snap_list(snapshot, "market_current_price")
        buy_orders_py = _snap_list(snapshot, "market_buy_orders") if has_order_arrays else []
        best_margin = 0.0
        best_trade: tuple[int, int, int, bool] | None = None

        for my_m in my_markets:
            reachable = _reachable_markets(snapshot, my_m)
            base_row_my = base_prices_py[my_m]
            curr_row_my = curr_prices_py[my_m]
            buy_row_my = buy_orders_py[my_m] if has_order_arrays else ()
            sell_row_my = sell_orders_py[my_m] if has_order_arrays else ()
            # B2-PERF-07 FIX01: the price-band test depends on my_m and gid only, so it runs once per my_m instead
            # of once per (other_m, gid). The goods outside the band keep ascending gid order and the same
            # p_base / p_my / ratio values; the loops below visit exactly the (other_m, gid) pairs they visited.
            out_of_band: list[tuple[int, float, float, float]] = []
            if reachable:
                for gid in range(MARKET_GOOD_COUNT):
                    p_base = base_row_my[gid]
                    if p_base <= 0.0:
                        continue
                    p_my = curr_row_my[gid]
                    ratio = p_my / p_base
                    # Cheap price-band test first: most goods sit inside it and need no further work
                    if 0.85 <= ratio <= 1.15:
                        continue
                    out_of_band.append((gid, p_base, p_my, ratio))
            for other_m in reachable:
                curr_row_oth = curr_prices_py[other_m]
                buy_row_oth = buy_orders_py[other_m] if has_order_arrays else ()
                sell_row_oth = sell_orders_py[other_m] if has_order_arrays else ()
                for gid, p_base, p_my, ratio in out_of_band:
                    if (my_m, other_m, gid) in active_pairs:
                        continue
                    p_oth = curr_row_oth[gid]
                    div_weight = 1.0 / (1.0 + 0.35 * float(good_route_counts.get(gid, 0)))

                    # A general-good route only carries what the importer's market cannot supply itself
                    # (the engine sizes it to that unmet demand), so skip pairs where the importer already
                    # has as much supply as demand: such routes shrank to nothing and were closed and
                    # reopened over and over (2035 400w: 448 opens / 532 closes).
                    if ratio > 1.15:
                        if gid < 47 and has_order_arrays:
                            if sell_row_oth[gid] <= 1.0 or buy_row_my[gid] <= 1.0:
                                continue
                            if buy_row_my[gid] <= sell_row_my[gid] or sell_row_oth[gid] <= buy_row_oth[gid]:
                                continue
                        margin = (p_my - p_oth) * div_weight
                        if (p_my - p_oth) > 0.08 * p_base and margin > best_margin:
                            best_margin = margin
                            best_trade = (other_m, my_m, gid, True)
                    elif ratio < 0.85:
                        if gid < 47 and has_order_arrays:
                            if sell_row_my[gid] <= 1.0 or buy_row_oth[gid] <= 1.0:
                                continue
                            if buy_row_oth[gid] <= sell_row_oth[gid] or sell_row_my[gid] <= buy_row_my[gid]:
                                continue
                        margin = (p_oth - p_my) * div_weight
                        if (p_oth - p_my) > 0.08 * p_base and margin > best_margin:
                            best_margin = margin
                            best_trade = (my_m, other_m, gid, False)

        if best_trade is not None:
            if free_global_slots <= 4 and trimmable_route_id >= 0:
                cmds.append(CloseTradeRouteCommand(country_id=country_id, route_id=trimmable_route_id, priority=PRIORITY_L2))
            cmds.append(
                OpenTradeRouteCommand(
                    country_id=country_id,
                    source_market=best_trade[0],
                    target_market=best_trade[1],
                    good_id=best_trade[2],
                    is_import=best_trade[3],
                    is_emergency=(snapshot.country_emergency_supply_flag[country_id] == 1),
                    priority=PRIORITY_L2,
                )
            )

    return cmds


def _select_best_tech_command(
    snapshot: StateSnapshot,
    country_id: int,
    profile: CountryAIProfile,
    priority: int,
) -> SelectTechCommand | None:
    if int(snapshot.country_active_tech_id[country_id]) >= 0:
        return None
    innov = max(1.0, float(snapshot.country_innovation_per_week[country_id]))
    best_tech_score = -1.0
    best_tech_id: str | None = None

    owned_row = _snap_list(snapshot, "country_tech_owned")[country_id]  # B2-PERF-07 FIX01: same values as int(...)
    for tech in TECH_CATALOG:
        if owned_row[tech.idx] == 1:
            continue
        if tech.era > snapshot.era:
            continue
        if not all(owned_row[pre] == 1 for pre in tech.prerequisites):
            continue
        cost_ratio = tech.cost / innov
        era_urgency = 1.25 if tech.era <= snapshot.era else 0.8
        track_w = profile.track_weights.get(tech.track, 1.0)
        bottleneck_bonus = 1.5 if tech.unblocks_pm else 1.0
        if snapshot.m3_space_race_enabled and tech.idx in (0, 1, 2, 3, 4, 5):
            bottleneck_bonus *= 1.35
        score = (1.0 / max(1e-6, cost_ratio)) * era_urgency * track_w * bottleneck_bonus
        if score > best_tech_score:
            best_tech_score = score
            best_tech_id = tech.tech_id

    if best_tech_id is not None:
        return SelectTechCommand(country_id=country_id, tech_id=best_tech_id, priority=priority)
    return None


def _select_lease_command(snapshot: StateSnapshot, country_id: int, priority: int) -> NegotiateLeaseCommand | None:
    if not (snapshot.m3_space_race_enabled or snapshot.m3_politics_enabled):
        return None
    if snapshot.country_launchpad_lat_deg.shape[0] <= country_id or snapshot.region_latitude.shape[0] == 0:
        return None
    own_lat = float(snapshot.country_launchpad_lat_deg[country_id])
    if abs(own_lat) <= 22.0:
        return None
    if any(tr[0] == country_id for tr in snapshot.active_leases):
        return None

    treasury = float(snapshot.country_treasury[country_id])
    lessee_mult = (
        float(snapshot.country_launchpad_mult[country_id])
        if snapshot.country_launchpad_mult.shape[0] > country_id and float(snapshot.country_launchpad_mult[country_id]) > 0.0
        else compute_latitude_multiplier_deg(own_lat)
    )
    best_fee = 0.0
    best_host = (-1, -1, 999.0)  # (host_cid, host_rid, mult)

    for r in range(snapshot.region_ids.shape[0]):
        if snapshot.region_has_atmosphere[r] != 1:
            continue
        hc = int(snapshot.region_owner_country_id[r])
        if hc == country_id or not (0 <= hc < snapshot.country_ids.shape[0]):
            continue
        if snapshot.region_turmoil.shape[0] > r and float(snapshot.region_turmoil[r]) > 0.45:
            continue
        h_lat = float(math.degrees(float(snapshot.region_latitude[r])))
        if abs(h_lat) >= 12.0:
            continue
        h_mult = compute_latitude_multiplier_deg(h_lat)
        if h_mult >= lessee_mult - 0.05:
            continue
        min_fee = max(MIN_LEASE_FEE, round(2000.0 * max(0.02, lessee_mult - h_mult), 1))
        host_mono = int(snapshot.country_laws[hc, LAW_SLOT_SPACE]) == 0
        fee = round(min_fee * (1.65 if host_mono else 1.15), 1)
        if fee > MAX_LEASE_FEE or treasury < max(12000.0, fee * 16.0):
            continue
        if h_mult < best_host[2]:
            best_host = (hc, r, h_mult)
            best_fee = fee

    if best_host[1] >= 0:
        return NegotiateLeaseCommand(
            country_id=country_id,
            host_country_id=best_host[0],
            host_region_id=best_host[1],
            action="PROPOSE",
            weekly_fee=best_fee,
            priority=priority,
        )
    return None


def _best_authorized_launch_site(snapshot: StateSnapshot, country_id: int) -> tuple[int, float]:
    authorized_sites: list[int] = []
    for r in range(snapshot.region_ids.shape[0]):
        if snapshot.region_has_atmosphere[r] == 1 and int(snapshot.region_owner_country_id[r]) == country_id:
            authorized_sites.append(r)
    for lessee_cid, _hc, host_rid, _fee in snapshot.active_leases:
        if lessee_cid == country_id and host_rid not in authorized_sites:
            authorized_sites.append(host_rid)
    if not authorized_sites:
        return -1, compute_latitude_multiplier_deg(
            float(snapshot.country_launchpad_lat_deg[country_id])
            if snapshot.country_launchpad_lat_deg.shape[0] > country_id
            else 28.5
        )
    best_r = authorized_sites[0]
    best_m = 99.0
    has_lat = snapshot.region_latitude.shape[0] == snapshot.region_ids.shape[0]
    for r in authorized_sites:
        m = compute_latitude_multiplier_rad(float(snapshot.region_latitude[r])) if has_lat else 1.0
        if m < best_m:
            best_m = m
            best_r = r
    return best_r, best_m


# TODO(balance): weekly operating surplus the AI keeps on top of new upkeep before L2 expansion.
AI_FISCAL_MARGIN = 0.0
# TODO(balance): minimum profit / revenue of an existing building before the AI expands it for profit.
AI_EXPAND_MIN_MARGIN = 0.15
# TODO(balance): price / base price above which a good counts as short and worth building for.
AI_EXPAND_PRICE_RATIO = 0.9
# TODO(balance): minimum staffing of a building before the AI adds another level.
AI_EXPAND_MIN_EMPLOYMENT = 0.90
# TODO(balance): output price / base price below which the AI keeps (or rolls back to) pm.basic.
AI_PM_PRICE_RATIO = 1.0

# TODO(balance): launch experience at which the 1%/launch reliability bonus caps (missions.preview_launch).
AI_LAUNCH_EXP_TARGET = 10


def _select_mission_command(
    snapshot: StateSnapshot,
    country_id: int,
    priority: int,
) -> LaunchMissionCommand | None:
    if country_id in snapshot.active_mission_countries:
        return None
    if int(snapshot.country_launchpad_free_slots[country_id]) <= 0:
        return None
    if snapshot.country_budget_cut_weeks.shape[0] > country_id and int(snapshot.country_budget_cut_weeks[country_id]) > 0:
        return None

    treasury = float(snapshot.country_treasury[country_id])
    reliability = float(snapshot.country_rocket_reliability[country_id])
    ms_holders: dict[str, tuple[str, ...]] = {ms: holders for ms, holders in snapshot.global_milestones}
    c_tag = snapshot.country_codes[country_id] if country_id < len(snapshot.country_codes) else f"C{country_id}"
    own_milestones: set[str] = set()
    for tag, ms_tup in snapshot.country_milestones:
        if tag == c_tag:
            own_milestones = set(ms_tup)
            break
    own_completed: set[str] = set()
    for tag, done_tup in snapshot.country_completed_missions:
        if tag == c_tag:
            own_completed = set(done_tup)
            break

    best_site, lat_mult = _best_authorized_launch_site(snapshot, country_id)
    check_stocks = (
        best_site >= 0
        and float(snapshot.region_stockpile_max[best_site, 3]) > 0.0
    )
    site_prop = float(snapshot.region_stockpile[best_site, 3]) if best_site >= 0 else 9999.0
    site_mod = float(snapshot.region_stockpile[best_site, 4]) if best_site >= 0 else 9999.0
    # A launch also empties the propellant/module stockpile, which the treasury buys back at market
    # price, and must leave the colony resupply reserve intact (poor countries flew their whole
    # treasury away and then could not buy ice for their colony).
    if best_site >= 0:
        m_site = int(snapshot.region_market_id[best_site])
        prop_price = float(snapshot.market_current_price[m_site, 50])
        mod_price = float(snapshot.market_current_price[m_site, 51])
    else:
        prop_price = mod_price = 0.0
    supply_reserve = _estimate_essential_supply_budget(snapshot, country_id)

    def _eligible(mid: str) -> bool:
        spec = ALL_MISSION_SPECS.get(mid)
        if spec is None or snapshot.era < spec.min_era:
            return False
        for tid in spec.required_techs:
            if snapshot.country_tech_owned.shape[1] > tid and int(snapshot.country_tech_owned[country_id, tid]) == 0:
                return False
        if snapshot.m3_space_race_enabled and mid != "mission.sounding_rocket" and mid not in M3_MISSION_SPECS:
            if "milestone.first_satellite" not in own_milestones:
                return False
            if mid in ("mission.lunar_crewed_landing", "mission.mars_crewed_outpost"):
                if "milestone.first_crewed_orbit" not in own_milestones:
                    return False
        if any(req not in own_milestones for req in spec.required_milestones):
            return False
        if snapshot.country_mission_exp.shape[0] > country_id:
            for exp_cat, min_cnt in spec.min_domain_exp:
                if int(snapshot.country_mission_exp[country_id, exp_cat]) < min_cnt:
                    return False
        restock = spec.base_propellants * lat_mult * prop_price + spec.base_modules * mod_price
        if treasury <= spec.base_cost * lat_mult * 0.9 + restock + supply_reserve:
            return False
        if check_stocks:
            if site_prop < spec.base_propellants * lat_mult or site_mod < spec.base_modules:
                return False
        return True

    chosen_mid: str | None = None
    if snapshot.m3_space_race_enabled:
        m3_priority_order = (
            "mission.first_satellite",
            "mission.first_crewed_orbit",
            "mission.first_deep_space_probe",
            "mission.first_orbital_station",
            "mission.first_lunar_landing",
        )
        # First prefer M3 historic milestones this country has not yet achieved itself
        for mid in m3_priority_order:
            spec = M3_MISSION_SPECS[mid]
            holders = ms_holders.get(spec.milestone_id or "", ())
            if (spec.milestone_id not in own_milestones or (c_tag not in holders and len(holders) < 3)) and _eligible(mid):
                chosen_mid = mid
                break
        # Fallback: a mission already flown successfully is repeated only when the repeat earns
        # domain experience still missing for an unfinished M3 goal (e.g. EXP_CREWED >= 2 for the
        # lunar landing), or launch experience below the reliability-bonus cap. Otherwise the AI
        # keeps its treasury instead of farming prestige every launch window.
        if chosen_mid is None:
            unfinished_goals = [mid for mid in M3_MISSION_SPECS if mid not in own_completed]
            exp_deficit: set[int] = set()
            if snapshot.country_mission_exp.shape[0] > country_id:
                for goal_mid in unfinished_goals:
                    for exp_cat, min_cnt in M3_MISSION_SPECS[goal_mid].min_domain_exp:
                        if int(snapshot.country_mission_exp[country_id, exp_cat]) < min_cnt:
                            exp_deficit.add(int(exp_cat))
                launch_exp = int(snapshot.country_mission_exp[country_id, EXP_LAUNCH])
            else:
                launch_exp = 0
            for mid in (
                "mission.first_crewed_orbit",
                "mission.first_orbital_station",
                "mission.first_deep_space_probe",
                "mission.first_satellite",
                "mission.geo_comms_sat",
                "mission.sounding_rocket",
            ):
                spec = ALL_MISSION_SPECS[mid]
                if mid in own_completed:
                    if mid == "mission.sounding_rocket":
                        useful = bool(unfinished_goals) and launch_exp < AI_LAUNCH_EXP_TARGET
                    else:
                        useful = int(spec.exp_category) in exp_deficit
                    if not useful:
                        continue
                if _eligible(mid):
                    chosen_mid = mid
                    break
    else:
        # 2035 catalog: fly each mission until it succeeds once, never re-fly a completed one, in the
        # country's own preferred order (the next unfinished one it can afford).
        for mid_o in get_mission_order(c_tag):
            if mid_o not in own_completed and _eligible(mid_o):
                chosen_mid = mid_o
                break

    if chosen_mid is None:
        return None
    spec = ALL_MISSION_SPECS[chosen_mid]
    if spec.is_manned:
        safety_mode = SafetyMode.SAFETY_FIRST
    else:
        rival_close = any(
            rc != country_id and rm == chosen_mid and reta <= 12
            for rc, rm, reta in snapshot.rival_milestones
        )
        if rival_close and reliability >= 0.75:
            safety_mode = SafetyMode.RUSH
        elif snapshot.m3_space_race_enabled and reliability >= 0.62 and "milestone." in (spec.milestone_id or ""):
            safety_mode = SafetyMode.STANDARD
        else:
            safety_mode = SafetyMode.STANDARD

    return LaunchMissionCommand(
        country_id=country_id,
        mission_id=chosen_mid,
        safety_mode=safety_mode,
        launch_site_id=best_site if best_site >= 0 else 0,
        priority=priority,
    )


def evaluate_l3_policy(snapshot: StateSnapshot, country_id: int) -> list[Command]:
    """L3 National Policy (12w): tax rate bands, law enactment, and M3 race pacing."""
    cmds: list[Command] = []
    treasury = float(snapshot.country_treasury[country_id])
    expense = float(snapshot.country_weekly_expense[country_id])
    net_bal = float(snapshot.country_net_balance[country_id])
    cur_tax = int(snapshot.country_tax_level[country_id])
    rad = float(snapshot.country_radical_ratio[country_id])
    paused = snapshot.country_construction_paused[country_id] == 1

    # 1) Tax level adjustment
    if expense > 0.0 and treasury > 26.0 * expense and rad > 0.20 and cur_tax > 1:
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=max(1, cur_tax - 1),
                pause_construction=False if paused else None,
                priority=PRIORITY_L3,
            )
        )
    # Raise taxes when running a deficit, or when the treasury cannot fund the colonies' resupply budget
    # (a poor country hovering at break-even otherwise never raised taxes while its colony starved of ice).
    elif cur_tax < 4 and (
        (expense > 0.0 and treasury < 8.0 * expense and net_bal < 0.0)
        or treasury < _estimate_essential_supply_budget(snapshot, country_id)
    ):
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=min(4, cur_tax + 1),
                priority=PRIORITY_L3,
            )
        )
    elif paused and treasury > 0.0 and net_bal >= 0.0:
        cmds.append(
            SetTaxRateCommand(
                country_id=country_id,
                new_tax_level=cur_tax,
                pause_construction=False,
                priority=PRIORITY_L3,
            )
        )

    # 2) Law enactment (clout >= 40% & revolution_risk < 50%)
    clout = float(snapshot.country_ruling_ig_clout[country_id])
    rev_risk = float(snapshot.country_revolution_risk[country_id])
    enacting = int(snapshot.country_enacting_law_id[country_id])
    if enacting < 0 and clout >= 0.40 and rev_risk < 0.50:
        space_rad = float(snapshot.country_space_radical_ratio[country_id])
        space_nodes = sum(
            1
            for r in range(snapshot.region_ids.shape[0])
            if int(snapshot.region_owner_country_id[r]) == country_id and snapshot.region_has_atmosphere[r] == 0
        )
        rlv_owned = int(snapshot.country_tech_owned[country_id, RLV_TECH_IDX]) == 1

        if space_rad > 0.25 and int(snapshot.country_laws[country_id, LAW_SLOT_LIFE_SUPPORT]) != 1:
            cmds.append(StartLawCommand(country_id=country_id, law_id="law.public_life_support", priority=PRIORITY_L3))
        elif space_nodes >= 2 and rlv_owned and int(snapshot.country_laws[country_id, LAW_SLOT_SPACE]) != 1:
            cmds.append(StartLawCommand(country_id=country_id, law_id="law.ppp_space_consortium", priority=PRIORITY_L3))

    # 3) Active M3 Equatorial Lease engagement on 12w cadence (space race missions/tech run symmetrically in controller)
    if snapshot.m3_space_race_enabled or snapshot.m3_politics_enabled:
        lease_cmd = _select_lease_command(snapshot, country_id, priority=PRIORITY_L3)
        if lease_cmd is not None:
            cmds.append(lease_cmd)

    return cmds


def evaluate_l4_strategy(
    snapshot: StateSnapshot,
    country_id: int,
    profile: CountryAIProfile,
) -> list[Command]:
    """L4 National Strategy (52w): tech_score research selection, leases, and mission launch control."""
    cmds: list[Command] = []

    tech_cmd = _select_best_tech_command(snapshot, country_id, profile, priority=PRIORITY_L4)
    if tech_cmd is not None:
        cmds.append(tech_cmd)

    lease_cmd = _select_lease_command(snapshot, country_id, priority=PRIORITY_L4)
    if lease_cmd is not None:
        cmds.append(lease_cmd)

    mission_cmd = _select_mission_command(snapshot, country_id, priority=PRIORITY_L4)
    if mission_cmd is not None:
        cmds.append(mission_cmd)

    return cmds
