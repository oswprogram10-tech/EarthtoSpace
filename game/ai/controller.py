"""Top-level CQRS AI evaluation entry points (sequential and ProcessPoolExecutor compatible)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from typing import Sequence

import zlib

from game.ai.determinism import _mix64, should_run_layer
from game.ai.l5_hook import IL5LongTermPlanner
from game.ai.layers import (
    PRIORITY_L1,
    PRIORITY_L4,
    _estimate_essential_supply_budget,
    _select_best_tech_command,
    _select_lease_command,
    _select_mission_command,
    evaluate_l1_emergency,
    evaluate_l2_economy,
    evaluate_l3_policy,
)
from game.ai.profiles import get_country_profile
from game.core.buildings import estimate_construction_deposit, get_construction_spec
from game.core.commands import (
    country_order_ranks,
    BuildModuleCommand,
    CloseTradeRouteCommand,
    Command,
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    SelectTechCommand,
    sort_commands,
)
from game.core.snapshot import StateSnapshot
from game.space.missions import ALL_MISSION_SPECS


def _resolve_country_index(snapshot: StateSnapshot, country_id: int | str) -> int:
    if isinstance(country_id, int):
        return country_id
    for idx, code in enumerate(snapshot.country_codes):
        if code == country_id:
            return idx
    raise KeyError(f"Unknown country_id: {country_id}")


def _stagger_key_uncached(code: str) -> int:
    return _mix64(zlib.crc32(code.encode("utf-8"))) & 0xFFFF


_STAGGER_MEMO: dict[str, int] = {}


def _stagger_key(code: str) -> int:
    """Stable per-country stagger offset from its tag (zlib.crc32 is identical across processes; the
    SplitMix finaliser spreads the 2035 tags over all four L2 weeks).

    B2-PERF-07 FIX01: the value depends on the tag string only, so it is computed once per tag (str only; any
    other type is computed every time, as before). Same value, same errors."""
    if type(code) is str:
        v = _STAGGER_MEMO.get(code)
        if v is None:
            v = _STAGGER_MEMO[code] = _stagger_key_uncached(code)
        return v
    return _stagger_key_uncached(code)


def evaluate_country_ai(
    snapshot: StateSnapshot,
    country_id: int | str,
    l5_planner: IL5LongTermPlanner | None = None,
) -> list[Command]:
    """Pure functional AI evaluation for a single country (P0 Spec 3 §1.3)."""
    cid = _resolve_country_index(snapshot, country_id)
    if not (0 <= cid < snapshot.country_ids.shape[0]):
        return []

    code = snapshot.country_codes[cid] if cid < len(snapshot.country_codes) else f"C{cid}"
    profile = get_country_profile(code)
    week = snapshot.current_week

    cmds: list[Command] = []
    # L1: every week (1w)
    cmds.extend(evaluate_l1_emergency(snapshot, cid))

    # L2/L3 stagger offset comes from the country tag, not its array index, so reordering the countries
    # in a scenario does not change which week each nation reviews its economy and taxes (BUG-03).
    stagger = _stagger_key(code)

    # L2: staggered every 4w
    if should_run_layer(week, stagger, 4):
        cmds.extend(evaluate_l2_economy(snapshot, cid, profile))

    # L3: staggered every 12w
    if should_run_layer(week, stagger, 12):
        cmds.extend(evaluate_l3_policy(snapshot, cid))

    # L4: Space operations. The mission review week comes from the country's profile, never its array
    # index, so scenario order cannot bias who launches first (BUG-03).
    if (week % 52) == 0:
        lease_cmd = _select_lease_command(snapshot, cid, priority=PRIORITY_L4)
        if lease_cmd is not None:
            cmds.append(lease_cmd)
    if int(snapshot.country_active_tech_id[cid]) < 0:
        tech_cmd = _select_best_tech_command(snapshot, cid, profile, priority=PRIORITY_L4)
        if tech_cmd is not None:
            cmds.append(tech_cmd)
    if ((week + profile.mission_cadence_offset) % 4 == 0) and (snapshot.m3_space_race_enabled or snapshot.era >= 4):
        mission_cmd = _select_mission_command(snapshot, cid, priority=PRIORITY_L4)
        if mission_cmd is not None:
            cmds.append(mission_cmd)

    # L5: M3+ hook only
    if l5_planner is not None:
        cmds.extend(l5_planner.evaluate_megaproject_budget(snapshot, cid))

    # Deduplicate same-tick redundant commands across layers (L1 wins over lower layers)
    if len(cmds) < 2:
        return cmds
    ordered = sort_commands(cmds)
    deduped: list[Command] = []
    seen_routes: set[tuple[int, int, int]] = set()
    seen_closes: set[int] = set()
    seen_builds: set[tuple[int, str]] = set()
    seen_launch = False
    seen_lease = False
    seen_tech = False
    for cmd in ordered:
        if isinstance(cmd, CloseTradeRouteCommand):
            if cmd.route_id in seen_closes:
                continue
            seen_closes.add(cmd.route_id)
        elif isinstance(cmd, OpenTradeRouteCommand):
            key = (cmd.source_market, cmd.target_market, cmd.good_id)
            rev = (cmd.target_market, cmd.source_market, cmd.good_id)
            if key in seen_routes or rev in seen_routes:
                continue
            seen_routes.add(key)
        elif isinstance(cmd, BuildModuleCommand):
            bkey = (cmd.site_id, cmd.module_type_id)
            if bkey in seen_builds:
                continue
            seen_builds.add(bkey)
        elif isinstance(cmd, LaunchMissionCommand):
            if seen_launch:
                continue
            seen_launch = True
        elif isinstance(cmd, NegotiateLeaseCommand):
            if seen_lease:
                continue
            seen_lease = True
        elif isinstance(cmd, SelectTechCommand):
            if seen_tech:
                continue
            seen_tech = True
        deduped.append(cmd)
    return deduped


def _eval_worker(args: tuple[StateSnapshot, int]) -> list[Command]:
    snap, cid = args
    return evaluate_country_ai(snap, cid, None)


def evaluate_all_ai_countries(
    snapshot: StateSnapshot,
    country_ids: Sequence[int | str],
    max_workers: int = 1,
    l5_planner: IL5LongTermPlanner | None = None,
) -> list[Command]:
    """Evaluate all AI countries and return globally sorted deterministic commands."""
    if not country_ids:
        return []

    resolved = [_resolve_country_index(snapshot, c) for c in country_ids]
    all_cmds: list[Command] = []

    if max_workers > 1 and l5_planner is None and len(resolved) > 1:
        with ProcessPoolExecutor(max_workers=max_workers) as pool:
            for batch in pool.map(_eval_worker, [(snapshot, cid) for cid in resolved]):
                all_cmds.extend(batch)
    else:
        for cid in resolved:
            all_cmds.extend(evaluate_country_ai(snapshot, cid, l5_planner=l5_planner))

    if not all_cmds:
        return []
    ranks = country_order_ranks(snapshot.country_codes) if len(snapshot.country_codes) == snapshot.country_ids.shape[0] else None
    ordered = sort_commands(all_cmds, ranks)
    # Global single-tick slot, duplicate, & essential colony supply budget guard (BUG-01, P1-02)
    free_global_slots = int((snapshot.route_active == 0).sum()) if snapshot.route_active.shape[0] > 0 else 0
    seen_closes: set[int] = set()
    seen_opens: set[tuple[int, int, int]] = set()
    rem_treasury = {
        c: float(snapshot.country_treasury[c])
        for c in range(snapshot.country_treasury.shape[0])
    }
    essential_reserve_cache: dict[int, float] = {}
    filtered: list[Command] = []
    for cmd in ordered:
        if isinstance(cmd, CloseTradeRouteCommand):
            if cmd.route_id in seen_closes:
                continue
            if not (0 <= cmd.route_id < snapshot.route_active.shape[0] and snapshot.route_active[cmd.route_id] == 1):
                continue
            seen_closes.add(cmd.route_id)
            free_global_slots += 1
        elif isinstance(cmd, OpenTradeRouteCommand):
            key = (cmd.source_market, cmd.target_market, cmd.good_id)
            if key in seen_opens or free_global_slots <= 0:
                continue
            seen_opens.add(key)
            free_global_slots -= 1
        elif isinstance(cmd, BuildModuleCommand):
            cspec = get_construction_spec(cmd.module_type_id)
            if cspec is not None:
                sm = int(snapshot.region_market_id[cmd.site_id]) if 0 <= cmd.site_id < snapshot.region_market_id.shape[0] else -1
                mp = snapshot.market_current_price[sm] if 0 <= sm < snapshot.market_current_price.shape[0] else None
                cost = estimate_construction_deposit(cspec, mp)
            else:
                cost = 0.0
            cid_b = int(cmd.country_id)
            if int(cmd.priority) > PRIORITY_L1:
                if cid_b not in essential_reserve_cache:
                    essential_reserve_cache[cid_b] = _estimate_essential_supply_budget(snapshot, cid_b)
                floor_keep = essential_reserve_cache[cid_b]
                if (rem_treasury.get(cid_b, 0.0) - cost) < floor_keep:
                    continue
            rem_treasury[cid_b] = max(0.0, rem_treasury.get(cid_b, 0.0) - cost)
        elif isinstance(cmd, LaunchMissionCommand):
            cid_m = int(cmd.country_id)
            mspec = ALL_MISSION_SPECS.get(cmd.mission_id)
            mcost = mspec.base_cost if mspec is not None else 2000.0
            if cid_m not in essential_reserve_cache:
                essential_reserve_cache[cid_m] = _estimate_essential_supply_budget(snapshot, cid_m)
            if (rem_treasury.get(cid_m, 0.0) - mcost) < essential_reserve_cache[cid_m]:
                continue
            rem_treasury[cid_m] = max(0.0, rem_treasury.get(cid_m, 0.0) - mcost)
        filtered.append(cmd)
    return filtered
