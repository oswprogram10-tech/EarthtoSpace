"""Top-level CQRS AI evaluation entry points (sequential and ProcessPoolExecutor compatible)."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from typing import Sequence

from game.ai.determinism import should_run_layer
from game.ai.l5_hook import IL5LongTermPlanner
from game.ai.layers import (
    evaluate_l1_emergency,
    evaluate_l2_economy,
    evaluate_l3_policy,
    evaluate_l4_strategy,
)
from game.ai.profiles import get_country_profile
from game.core.commands import Command, sort_commands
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

    # L4: staggered every 52w
    if should_run_layer(week, cid, 52):
        cmds.extend(evaluate_l4_strategy(snapshot, cid, profile))

    # L5: M3+ hook only
    if l5_planner is not None:
        cmds.extend(l5_planner.evaluate_megaproject_budget(snapshot, cid))

    return sort_commands(cmds)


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

    return sort_commands(all_cmds)
