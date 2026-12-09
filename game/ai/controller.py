"""Top-level CQRS AI evaluation entry points (sequential and ProcessPoolExecutor compatible)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from typing import Sequence

from game.ai.determinism import should_run_layer
from game.ai.l5_hook import IL5LongTermPlanner
from game.ai.layers import (
    PRIORITY_L1,
    PRIORITY_L4,
    _select_best_tech_command,
    _select_mission_command,
    evaluate_l1_emergency,
    evaluate_l2_economy,
    evaluate_l3_policy,
    evaluate_l4_strategy,
)
from game.ai.profiles import get_country_profile
from game.core.buildings import get_construction_spec
from game.core.commands import (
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


def _resolve_country_index(snapshot: StateSnapshot, country_id: int | str) -> int:
    if isinstance(country_id, int):
        return country_id
    for idx, code in enumerate(snapshot.country_codes):
        if code == country_id:
            return idx
    raise KeyError(f"Unknown country_id: {country_id}")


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

    # L2: staggered every 4w
    if should_run_layer(week, cid, 4):
        cmds.extend(evaluate_l2_economy(snapshot, cid, profile))

    # L3: staggered every 12w
    if should_run_layer(week, cid, 12):
        cmds.extend(evaluate_l3_policy(snapshot, cid))

    # L4: staggered every 52w (macro strategy baseline)
    if should_run_layer(week, cid, 52):
        cmds.extend(evaluate_l4_strategy(snapshot, cid, profile))

    # P0-05: Symmetric (non-ID-staggered) Space Race tech & launch readiness evaluation
    if int(snapshot.country_active_tech_id[cid]) < 0:
        tech_cmd = _select_best_tech_command(snapshot, cid, profile, priority=PRIORITY_L4)
        if tech_cmd is not None:
            cmds.append(tech_cmd)
    if snapshot.m3_space_race_enabled and (week % 4 == 0):
        mission_cmd = _select_mission_command(snapshot, cid, priority=PRIORITY_L4)
        if mission_cmd is not None:
            cmds.append(mission_cmd)

    # L5: M3+ hook only
    if l5_planner is not None:
        cmds.extend(l5_planner.evaluate_megaproject_budget(snapshot, cid))

    # Deduplicate same-tick redundant commands across layers (L1 wins over lower layers)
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

    ordered = sort_commands(all_cmds)
    # Global single-tick slot & duplicate guard (P1-02): prevent multi-country races on limited global route slots
    free_global_slots = int((snapshot.route_active == 0).sum()) if snapshot.route_active.shape[0] > 0 else 0
    seen_closes: set[int] = set()
    seen_opens: set[tuple[int, int, int]] = set()
    rem_treasury = {
        c: float(snapshot.country_treasury[c])
        for c in range(snapshot.country_treasury.shape[0])
    }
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
            cost = cspec.cash_cost if cspec is not None else 0.0
            cid_b = int(cmd.country_id)
            if int(cmd.priority) > PRIORITY_L1 and rem_treasury.get(cid_b, 0.0) < cost:
                continue
            rem_treasury[cid_b] = max(0.0, rem_treasury.get(cid_b, 0.0) - cost)
        filtered.append(cmd)
    return filtered
