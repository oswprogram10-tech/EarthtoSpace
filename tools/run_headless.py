"""Headless smoke runner & diagnostic benchmark for EarthtoSpace M1/M2/M3 scenarios."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys
import time

import numpy as np

# Ensure workspace root is importable when invoked as `python tools/run_headless.py`
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from game.ai import evaluate_all_ai_countries
from game.core.commands import BuildModuleCommand, LaunchMissionCommand, OpenTradeRouteCommand
from game.core.constants import (
    GENERAL_GOOD_END,
    GOOD_BASE_PRICES,
    GOOD_CODE_BY_ID,
    GOOD_ID_BY_CODE,
    LOCAL_ELECTRICITY,
    LOCAL_OXYGEN,
    LOCAL_THERMAL,
    LOCAL_WATER,
    MARKET_GOOD_COUNT,
    STOCKPILE_OFFSET,
)
from game.core.engine import SimulationCore
from game.space.missions import ALL_MISSION_SPECS, can_country_launch_mission

# Configurable thresholds for individual space colony collapse detection (BUG-02)
COLONY_SEVERE_COLLAPSE_DROP_PCT = 50.0
COLONY_SEVERE_LS_DEATH_SHARE = 0.25


def validate_launch_command_against_canonical(state, cmd: LaunchMissionCommand) -> tuple[bool, str, list[str]]:
    """Validate a mission launch strictly via canonical ALL_MISSION_SPECS / can_country_launch_mission (BUG-06)."""
    ok, reason = can_country_launch_mission(state, int(cmd.country_id), cmd.mission_id)
    missing_global: list[str] = []
    if not ok:
        spec = ALL_MISSION_SPECS.get(cmd.mission_id)
        if spec is not None:
            for req in spec.required_milestones:
                if req not in state.global_milestones:
                    missing_global.append(req)
    return ok, reason, missing_global


def _window_max_drop_pct(pop_hist: list[int], window: int) -> float:
    if len(pop_hist) < 2 or window <= 0:
        return 0.0
    max_drop = 0.0
    for idx in range(len(pop_hist)):
        p_end = pop_hist[idx]
        p_ref = pop_hist[max(0, idx - window)]
        if p_ref > 0 and p_end < p_ref:
            drop = ((p_ref - p_end) / float(p_ref)) * 100.0
            if drop > max_drop:
                max_drop = drop
    return max_drop


def classify_colony_health(
    pop_history: list[int],
    births_total: int,
    deaths_total: int,
    ls_deficit_deaths: int,
    drop_threshold_pct: float = COLONY_SEVERE_COLLAPSE_DROP_PCT,
    ls_death_share_threshold: float = COLONY_SEVERE_LS_DEATH_SHARE,
) -> dict[str, float | int | bool]:
    """Compute individual colony demographic trajectory and separate LS collapse from peaceful migration."""
    pop_start = int(pop_history[0]) if pop_history else 0
    pop_end = int(pop_history[-1]) if pop_history else 0
    pop_max = max(pop_history) if pop_history else 0
    pop_min = min(pop_history) if pop_history else 0
    drop_from_start_pct = max(0.0, ((pop_start - pop_end) / float(pop_start)) * 100.0) if pop_start > 0 else 0.0
    drop_from_peak_pct = max(0.0, ((pop_max - pop_min) / float(pop_max)) * 100.0) if pop_max > 0 else 0.0
    drop_end_from_peak_pct = max(0.0, ((pop_max - pop_end) / float(pop_max)) * 100.0) if pop_max > 0 else 0.0
    max_drop_4w = _window_max_drop_pct(pop_history, 4)
    max_drop_13w = _window_max_drop_pct(pop_history, 13)
    max_drop_26w = _window_max_drop_pct(pop_history, 26)
    net_migration = (pop_end - pop_start) - int(births_total) + int(deaths_total)
    ref_base = float(max(1, pop_start, pop_max))
    severe_collapse = bool(
        pop_start > 0
        and max(drop_from_start_pct, drop_from_peak_pct) >= drop_threshold_pct
        and float(ls_deficit_deaths) >= ls_death_share_threshold * ref_base
    )
    return {
        "pop_max": pop_max,
        "pop_min": pop_min,
        "drop_from_start_pct": round(drop_from_start_pct, 2),
        "drop_from_peak_pct": round(drop_from_peak_pct, 2),
        "drop_end_from_peak_pct": round(drop_end_from_peak_pct, 2),
        "max_drop_4w_pct": round(max_drop_4w, 2),
        "max_drop_13w_pct": round(max_drop_13w, 2),
        "max_drop_26w_pct": round(max_drop_26w, 2),
        "ls_deficit_deaths": int(ls_deficit_deaths),
        "net_migration": int(net_migration),
        "severe_collapse": severe_collapse,
    }


def run_headless(
    scenario: str,
    weeks: int = 156,
    seed: int | None = None,
    enable_m3: bool | None = None,
    all_ai: bool = True,
    pol21: bool | None = None,
    pol21_profile: str | None = None,
) -> dict:
    core = SimulationCore.load_scenario(scenario, seed=seed, pol21=pol21, pol21_profile=pol21_profile)
    st = core.state
    pol21_errors: list[str] = []
    pol21_ms: list[float] = []
    if enable_m3 is not None:
        st.m3_space_race_enabled = bool(enable_m3)
        st.m3_politics_enabled = bool(enable_m3)
        st.m3_independence_enabled = bool(enable_m3)

    n_countries = int(st.country_id.shape[0])
    n_regions = int(st.region_id.shape[0])
    initial_bldg_sum = int(np.sum(st.bldg_level))
    initial_pops = [
        int(np.sum(st.pop_size[st.region_owner_country_id[st.pop_region_id] == cid]))
        for cid in range(n_countries)
    ]
    money_start = float(core.get_total_system_money())
    initial_treasuries = [float(st.country_treasury[cid]) for cid in range(n_countries)]

    earth_mask_init = st.region_has_atmosphere == 1
    space_mask_init = st.region_has_atmosphere == 0
    earth_pop_start = int(np.sum(st.pop_size[earth_mask_init[st.pop_region_id]])) if st.pop_size.shape[0] > 0 else 0
    space_pop_start = int(np.sum(st.pop_size[space_mask_init[st.pop_region_id]])) if st.pop_size.shape[0] > 0 else 0
    initial_region_pops = [
        int(np.sum(st.pop_size[st.pop_region_id == r])) if st.pop_size.shape[0] > 0 else 0
        for r in range(n_regions)
    ]

    ice_sp = GOOD_ID_BY_CODE["goods.water_ice"] - STOCKPILE_OFFSET
    o2_sp = GOOD_ID_BY_CODE["local.oxygen"] - STOCKPILE_OFFSET
    h2o_sp = GOOD_ID_BY_CODE["local.water"] - STOCKPILE_OFFSET
    prop_sp = GOOD_ID_BY_CODE["goods.propellants"] - STOCKPILE_OFFSET
    steel_id = GOOD_ID_BY_CODE["goods.steel"]
    alloys_id = GOOD_ID_BY_CODE["goods.alloys"]
    prop_id = GOOD_ID_BY_CODE["goods.propellants"]
    mod_id = GOOD_ID_BY_CODE["goods.spacecraft_modules"]
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]

    region_deaths = np.zeros(n_regions, dtype=np.int64)
    ls_deficit_deaths = np.zeros(n_regions, dtype=np.int64)
    region_births = np.zeros(n_regions, dtype=np.int64)
    ice_stockout_weeks = np.zeros(n_regions, dtype=np.int32)
    o2_stockout_weeks = np.zeros(n_regions, dtype=np.int32)
    pwr_deficit_weeks = np.zeros(n_regions, dtype=np.int32)
    ls_deficit_weeks = np.zeros(n_regions, dtype=np.int32)
    ls_fulfillment_sum = np.zeros(n_regions, dtype=np.float64)
    pwr_fulfillment_sum = np.zeros(n_regions, dtype=np.float64)
    ls_active_weeks = np.zeros(n_regions, dtype=np.int32)
    region_pop_history: list[list[int]] = [[p] for p in initial_region_pops]
    prev_region_ls_deficit = [False] * n_regions

    cmd_counts: Counter[str] = Counter()
    rejection_counts: Counter[str] = Counter()
    total_commands = 0
    rejected_commands = 0
    duplicate_trade_requests = 0
    bankrupt_build_requests = 0

    mission_attempts: Counter[str] = Counter()
    mission_successes: Counter[str] = Counter()
    mission_failures: Counter[str] = Counter()
    prereq_violations: list[str] = []
    country_prereq_violations: list[str] = []
    country_completed_missions: dict[int, set[str]] = {}
    milestone_weeks: dict[str, int] = {k: 0 for k in st.global_milestones}
    tech_unlocks: dict[int, list[tuple[int, int]]] = {}
    construction_started = 0
    construction_completed = 0

    consumed_totals = {
        "steel": 0.0,
        "alloys": 0.0,
        "propellants": 0.0,
        "spacecraft_modules": 0.0,
        "water_ice": 0.0,
    }
    checkpoints: dict[int, dict] = {}
    checkpoint_weeks = {156, 260, 400, 1000}

    tick_times_ms: list[float] = []
    t_wall0 = time.perf_counter()

    for _w in range(weeks):
        if all_ai:
            cids = list(range(int(st.country_id.shape[0])))
            snap = core.create_snapshot()
            cmds = evaluate_all_ai_countries(snap, cids)
            for cmd in cmds:
                total_commands += 1
                cmd_counts[type(cmd).__name__] += 1
                if isinstance(cmd, LaunchMissionCommand):
                    mission_attempts[cmd.mission_id] += 1
                    ok, reason, missing_global = validate_launch_command_against_canonical(st, cmd)
                    if not ok:
                        country_prereq_violations.append(
                            f"w={int(st.current_week)} cid={cmd.country_id} {cmd.mission_id} -> {reason}"
                        )
                        for req in missing_global:
                            prereq_violations.append(
                                f"w={int(st.current_week)} cid={cmd.country_id} {cmd.mission_id} missing {req}"
                            )
            core.enqueue_commands(cmds)

        # Snapshot active queue ids before step
        before_q = {int(item.get("queue_id", idx)) for idx, item in enumerate(st.construction_queue) if not item.get("completed")}
        core.step_week()
        tick_times_ms.append(float(core.last_tick_ms))
        if st.pol21:  # M4-2.1B experimental runtime (OFF unless --pol21)
            from game.politics.pol21 import diagnostics as _pol21_diag

            pol21_errors.extend(f"w={int(st.current_week) - 1} {e}" for e in _pol21_diag(st).get("errors", ()))
            pol21_ms.append(float(core.last_stage_ms.get("pol21", 0.0)))

        for item in core.last_command_rejections:
            rejected_commands += 1
            if isinstance(item, tuple):
                rcmd, reason = item
                key = f"{type(rcmd).__name__}:{reason}"
                rejection_counts[key] += 1
                if isinstance(rcmd, OpenTradeRouteCommand) and reason == "DUPLICATE_TRADE_ROUTE":
                    duplicate_trade_requests += 1
                if isinstance(rcmd, BuildModuleCommand) and reason == "BUILDING_BANKRUPT":
                    bankrupt_build_requests += 1

        after_q = {int(item.get("queue_id", idx)) for idx, item in enumerate(st.construction_queue) if not item.get("completed")}
        newly_added = after_q - before_q
        construction_started += len(newly_added)

        consumed_totals["steel"] += float(st.tick_goods_consumed[steel_id])
        consumed_totals["alloys"] += float(st.tick_goods_consumed[alloys_id])
        consumed_totals["propellants"] += float(st.tick_goods_consumed[prop_id])
        consumed_totals["spacecraft_modules"] += float(st.tick_goods_consumed[mod_id])
        consumed_totals["water_ice"] += float(st.tick_goods_consumed[ice_id])

        cur_n_reg = min(n_regions, int(st.region_id.shape[0]))
        for r in range(cur_n_reg):
            deaths_r = int(st.region_weekly_deaths[r])
            region_deaths[r] += deaths_r
            pop_r = int(np.sum(st.pop_size[st.pop_region_id == r])) if st.pop_size.shape[0] > 0 else 0
            region_pop_history[r].append(pop_r)
            if st.region_has_atmosphere[r] == 0:
                max_ls_def = max(
                    float(st.region_local_goods[r, LOCAL_OXYGEN, 3]),
                    float(st.region_local_goods[r, LOCAL_WATER, 3]),
                    float(st.region_local_goods[r, LOCAL_THERMAL, 3]),
                )
                elec_def = float(st.region_local_goods[r, LOCAL_ELECTRICITY, 3])
                ice_zero = float(st.region_stockpile[r, ice_sp]) <= 1e-6
                o2_zero = float(st.region_stockpile[r, o2_sp]) <= 1e-6 and float(st.region_local_goods[r, LOCAL_OXYGEN, 3]) > 0.05
                in_ls_crisis_now = max_ls_def > 0.05 or elec_def > 0.05 or ice_zero or o2_zero
                if deaths_r > 0 and (in_ls_crisis_now or prev_region_ls_deficit[r]):
                    ls_deficit_deaths[r] += deaths_r
                prev_region_ls_deficit[r] = in_ls_crisis_now
                if pop_r > 0:
                    ls_active_weeks[r] += 1
                    if ice_zero:
                        ice_stockout_weeks[r] += 1
                    if o2_zero:
                        o2_stockout_weeks[r] += 1
                    if elec_def > 0.05:
                        pwr_deficit_weeks[r] += 1
                    if max_ls_def > 0.05:
                        ls_deficit_weeks[r] += 1
                    ls_fulfillment_sum[r] += max(0.0, 1.0 - max_ls_def)
                    pwr_fulfillment_sum[r] += max(0.0, 1.0 - elec_def)
        if st.pop_size.shape[0] > 0:
            for p_idx in range(st.pop_size.shape[0]):
                pr = int(st.pop_region_id[p_idx])
                if 0 <= pr < cur_n_reg:
                    region_births[pr] += int(st.pop_weekly_births[p_idx])

        for ev in core.last_week_events:
            etype = str(ev.get("type", ""))
            if etype == "MISSION":
                mid = str(ev.get("mission_id", ""))
                if ev.get("success"):
                    mission_successes[mid] += 1
                    country_completed_missions.setdefault(int(ev.get("country_id", -1)), set()).add(mid)
                else:
                    mission_failures[mid] += 1
            elif etype == "TECH":
                c_id = int(ev.get("country_id", -1))
                t_id = str(ev.get("tech_id", ""))
                tech_unlocks.setdefault(c_id, []).append((t_id, int(st.current_week)))
            elif etype in ("CONSTRUCTION_COMPLETE", "BUILD_COMPLETE"):
                construction_completed += 1

        for ms_k in st.global_milestones:
            if ms_k not in milestone_weeks:
                milestone_weeks[ms_k] = int(st.current_week)

        w_num = _w + 1
        if w_num in checkpoint_weeks:
            e_m = st.region_has_atmosphere == 1
            s_m = st.region_has_atmosphere == 0
            e_p = int(np.sum(st.pop_size[e_m[st.pop_region_id]])) if st.pop_size.shape[0] > 0 else 0
            s_p = int(np.sum(st.pop_size[s_m[st.pop_region_id]])) if st.pop_size.shape[0] > 0 else 0
            sp_alive = 0
            sp_total = 0
            for rr in range(int(st.region_id.shape[0])):
                if s_m[rr] and (initial_region_pops[rr] > 0 if rr < len(initial_region_pops) else False):
                    sp_total += 1
                    if int(np.sum(st.pop_size[st.pop_region_id == rr])) > 0:
                        sp_alive += 1
            checkpoints[w_num] = {
                "earth_pop": e_p,
                "space_pop": s_p,
                "space_colonies_alive": sp_alive,
                "space_colonies_total": sp_total,
            }

    wall_total_s = time.perf_counter() - t_wall0
    final_bldg_sum = int(np.sum(st.bldg_level))
    if construction_completed == 0 and final_bldg_sum > initial_bldg_sum and not st.construction_queue:
        construction_completed = final_bldg_sum - initial_bldg_sum

    n_final_countries = int(st.country_id.shape[0])
    final_pops = [
        int(np.sum(st.pop_size[st.region_owner_country_id[st.pop_region_id] == cid]))
        for cid in range(n_final_countries)
    ]
    final_treasuries = [float(st.country_treasury[cid]) for cid in range(n_final_countries)]

    earth_mask_end = st.region_has_atmosphere == 1
    space_mask_end = st.region_has_atmosphere == 0
    earth_pop_end = int(np.sum(st.pop_size[earth_mask_end[st.pop_region_id]])) if st.pop_size.shape[0] > 0 else 0
    space_pop_end = int(np.sum(st.pop_size[space_mask_end[st.pop_region_id]])) if st.pop_size.shape[0] > 0 else 0

    space_colonies: list[dict] = []
    severe_colony_collapses: list[dict] = []
    space_colonies_alive = 0
    space_colonies_extinct = 0
    for r in range(min(n_regions, int(st.region_id.shape[0]))):
        if st.region_has_atmosphere[r] == 0:
            p_end = int(np.sum(st.pop_size[st.pop_region_id == r])) if st.pop_size.shape[0] > 0 else 0
            p_start = initial_region_pops[r]
            if p_start > 0:
                if p_end > 0:
                    space_colonies_alive += 1
                else:
                    space_colonies_extinct += 1
            health = classify_colony_health(
                region_pop_history[r],
                births_total=int(region_births[r]),
                deaths_total=int(region_deaths[r]),
                ls_deficit_deaths=int(ls_deficit_deaths[r]),
            )
            act_w = max(1, int(ls_active_weeks[r]))
            entry = {
                "region_id": r,
                "code": st.region_idx_to_code[r],
                "pop_start": p_start,
                "pop_max": int(health["pop_max"]),
                "pop_min": int(health["pop_min"]),
                "pop_end": p_end,
                "drop_from_start_pct": float(health["drop_from_start_pct"]),
                "drop_from_peak_pct": float(health["drop_from_peak_pct"]),
                "drop_end_from_peak_pct": float(health["drop_end_from_peak_pct"]),
                "max_drop_4w_pct": float(health["max_drop_4w_pct"]),
                "max_drop_13w_pct": float(health["max_drop_13w_pct"]),
                "max_drop_26w_pct": float(health["max_drop_26w_pct"]),
                "deaths_total": int(region_deaths[r]),
                "ls_deficit_deaths": int(health["ls_deficit_deaths"]),
                "births_total": int(region_births[r]),
                "net_migration": int(health["net_migration"]),
                "avg_ls_fulfillment": round(float(ls_fulfillment_sum[r]) / act_w, 4),
                "avg_power_fulfillment": round(float(pwr_fulfillment_sum[r]) / act_w, 4),
                "ice_end": float(st.region_stockpile[r, ice_sp]),
                "o2_end": float(st.region_stockpile[r, o2_sp]),
                "h2o_end": float(st.region_stockpile[r, h2o_sp]),
                "propellants_end": float(st.region_stockpile[r, prop_sp]),
                "ice_stockout_weeks": int(ice_stockout_weeks[r]),
                "o2_stockout_weeks": int(o2_stockout_weeks[r]),
                "power_deficit_weeks": int(pwr_deficit_weeks[r]),
                "ls_deficit_weeks": int(ls_deficit_weeks[r]),
                "severe_collapse": bool(health["severe_collapse"]),
            }
            space_colonies.append(entry)
            if entry["severe_collapse"]:
                severe_colony_collapses.append(entry)

    active_mask = st.route_active == 1
    active_route_count = int(np.sum(active_mask))
    traded_good_ids = sorted({int(gid) for gid in st.route_good_id[active_mask]})
    traded_good_codes = [GOOD_CODE_BY_ID[gid] for gid in traded_good_ids if 0 <= gid < len(GOOD_CODE_BY_ID)]
    route_volume_sum = float(np.sum(st.route_volume[active_mask])) if active_route_count > 0 else 0.0

    floor_by_market: dict[int, list[str]] = {}
    ceil_by_market: dict[int, list[str]] = {}
    for m in range(int(st.market_id.shape[0])):
        fl: list[str] = []
        cl: list[str] = []
        for g in range(MARKET_GOOD_COUNT):
            bp = float(st.market_base_price[m, g]) if m < st.market_base_price.shape[0] else float(GOOD_BASE_PRICES[g])
            cp = float(st.market_current_price[m, g])
            if cp <= bp * 0.2505:
                fl.append(GOOD_CODE_BY_ID[g])
            elif cp >= bp * 4.999:
                cl.append(GOOD_CODE_BY_ID[g])
        floor_by_market[m] = fl
        ceil_by_market[m] = cl

    laws_by_country = {
        st.country_idx_to_code[c]: [int(x) for x in st.country_laws[c]]
        for c in range(n_final_countries)
    }
    ig_clouts_by_country = {
        st.country_idx_to_code[c]: [round(float(x), 3) for x in st.country_ig_clout[c]]
        for c in range(n_final_countries)
    }

    pol21_report = None
    if st.pol21:
        from game.politics.pol21 import view as _pol21_view

        _v = _pol21_view(st)
        pol21_report = {
            "errors": pol21_errors[:20],
            "error_count": len(pol21_errors),
            "initial_source": _v.initial_source,
            "available_ideologies": int(_v.available.sum()),
            "neutral_share_by_country": {st.country_idx_to_code[c]: round(float(_v.country_share[c, 36]), 6)
                                         for c in range(int(st.country_id.shape[0]))},
            "ms_mean": round(float(np.mean(pol21_ms)), 3) if pol21_ms else 0.0,
            "ms_p95": round(float(np.percentile(pol21_ms, 95)), 3) if pol21_ms else 0.0,
        }

    return {
        "pol21": pol21_report,
        "scenario": scenario,
        "weeks": weeks,
        "seed": int(st.seed),
        "m3_enabled": bool(st.m3_space_race_enabled or st.m3_politics_enabled or st.m3_independence_enabled),
        "initial_bldg_sum": initial_bldg_sum,
        "final_bldg_sum": final_bldg_sum,
        "construction_started": construction_started,
        "construction_completed": construction_completed,
        "construction_queue_len": len(st.construction_queue),
        "earth_pop_start": earth_pop_start,
        "earth_pop_end": earth_pop_end,
        "space_pop_start": space_pop_start,
        "space_pop_end": space_pop_end,
        "space_colonies_alive": space_colonies_alive,
        "space_colonies_extinct": space_colonies_extinct,
        "space_colonies": space_colonies,
        "severe_colony_collapses": severe_colony_collapses,
        "checkpoints": checkpoints,
        "consumed_totals": consumed_totals,
        "pop_cash_end": float(np.sum(st.pop_cash)),
        "bldg_cash_end": float(np.sum(st.bldg_cash_reserve) + np.sum(st.bldg_reserved_cash)),
        "countries": [
            {
                "id": cid,
                "code": st.country_idx_to_code[cid],
                "treasury_start": initial_treasuries[cid] if cid < len(initial_treasuries) else 0.0,
                "treasury_end": final_treasuries[cid],
                "pop_start": initial_pops[cid] if cid < len(initial_pops) else 0,
                "pop_end": final_pops[cid],
                "construction_capacity": float(st.country_construction_capacity[cid]),
            }
            for cid in range(n_final_countries)
        ],
        "cmd_counts": dict(cmd_counts),
        "total_commands": total_commands,
        "accepted_commands": total_commands - rejected_commands,
        "rejected_commands": rejected_commands,
        "rejection_counts": dict(rejection_counts),
        "duplicate_trade_requests": duplicate_trade_requests,
        "bankrupt_build_requests": bankrupt_build_requests,
        "mission_attempts": dict(mission_attempts),
        "mission_successes": dict(mission_successes),
        "mission_failures": dict(mission_failures),
        "prereq_violations": prereq_violations,
        "country_prereq_violations": country_prereq_violations,
        "milestone_weeks": milestone_weeks,
        "tech_unlocks": tech_unlocks,
        "global_milestones": dict(st.global_milestones),
        "lease_count": len(st.lease_treaties),
        "leases": list(st.lease_treaties),
        "independence_crisis_count": len(st.independence_crises),
        "active_route_count": active_route_count,
        "route_volume_sum": route_volume_sum,
        "traded_good_codes": traded_good_codes,
        "floor_by_market": floor_by_market,
        "ceil_by_market": ceil_by_market,
        "laws_by_country": laws_by_country,
        "ig_clouts_by_country": ig_clouts_by_country,
        "bankrupt_buildings": int(np.sum(st.bldg_is_bankrupt)),
        "mean_tick_ms": float(np.mean(tick_times_ms)) if tick_times_ms else 0.0,
        "p95_tick_ms": float(np.percentile(tick_times_ms, 95)) if tick_times_ms else 0.0,
        "max_tick_ms": float(np.max(tick_times_ms)) if tick_times_ms else 0.0,
        "wall_total_s": wall_total_s,
        "state_hash": core.get_state_hash(),
        "total_system_money": float(core.get_total_system_money()),
        "total_system_money_start": money_start,
        "all_ai": bool(all_ai),
    }


# A colony fails the smoke check if it ends below this share of its starting population...
COLONY_MIN_END_SHARE_OF_START = 0.7
# ...or more than this far below its own peak.
COLONY_MAX_END_DROP_FROM_PEAK_PCT = 40.0


def _check_smoke_assertions(res: dict) -> list[str]:
    failures: list[str] = []
    scen = Path(res["scenario"]).name
    # Money is a closed account: nothing may create it, and without AI commands (missions, research) nothing
    # may destroy it either.
    m0 = float(res.get("total_system_money_start", res["total_system_money"]))
    m1 = float(res["total_system_money"])
    tol = 1e-6 * max(1.0, abs(m0))
    if m1 > m0 + tol:
        failures.append(f"Money created from nothing: {m0:.2f} -> {m1:.2f}")
    if not res.get("all_ai", True) and abs(m1 - m0) > tol:
        failures.append(f"Money not conserved without AI: {m0:.2f} -> {m1:.2f}")
    # Building growth comes from AI construction; a no-AI run legitimately keeps its levels.
    if res.get("all_ai", True) and res["final_bldg_sum"] <= res["initial_bldg_sum"]:
        failures.append(
            f"Building level sum did not grow: {res['initial_bldg_sum']} -> {res['final_bldg_sum']}"
        )
    if res["prereq_violations"]:
        failures.append(f"Prerequisite violations: {res['prereq_violations'][:5]}")
    if res["country_prereq_violations"]:
        failures.append(f"Country prerequisite violations: {res['country_prereq_violations'][:5]}")

    n_base_countries = min(6, len(res["countries"]))
    if "1957" in scen:
        # FX-N03: milestones come only from AI launches (the player country is never AI-driven), so the
        # milestone gate applies to --all-ai runs. Money, population, routes and prerequisites are checked
        # either way. Before: every 1957 AI-off run failed only this gate (6 of 36 in the M42-012 matrix).
        first_ms = [k for k in res["global_milestones"] if "first_" in k]
        if res.get("all_ai", True) and len(first_ms) < 3:
            failures.append(f"Expected >= 3 M3 first_* milestones, got {len(first_ms)}: {first_ms}")
        if res["active_route_count"] < n_base_countries:
            failures.append(
                f"Expected active routes >= {n_base_countries}, got {res['active_route_count']}"
            )
    elif "2035" in scen:
        if len(res["traded_good_codes"]) < 3:
            failures.append(
                f"Expected >= 3 distinct traded goods, got {len(res['traded_good_codes'])}: {res['traded_good_codes']}"
            )
        if res["space_pop_end"] <= 0:
            failures.append(f"Space population collapsed to {res['space_pop_end']}")
        if res["space_colonies_extinct"] > 0:
            failures.append(
                f"Extinct space colonies ({res['space_colonies_extinct']}), alive={res['space_colonies_alive']}"
            )
        # Each colony on its own: a colony that shrank a lot fails even when the total still grows
        # (CLAUDE.md: "survival" is not "at least one pop").
        shrunk = [
            f"{c['code']}({c['pop_start']}->{c['pop_end']}, peak={c['pop_max']})"
            for c in res.get("space_colonies", [])
            if c["pop_start"] > 0
            and (c["pop_end"] < COLONY_MIN_END_SHARE_OF_START * c["pop_start"]
                 or c["drop_end_from_peak_pct"] > COLONY_MAX_END_DROP_FROM_PEAK_PCT)
        ]
        if shrunk:
            failures.append(f"Colonies shrank: {shrunk}")
        if res.get("severe_colony_collapses"):
            bad = [
                f"{c['code']}({c['pop_start']}->{c['pop_end']}, peak={c['pop_max']}, ls_deaths={c['ls_deficit_deaths']})"
                for c in res["severe_colony_collapses"]
            ]
            failures.append(f"Severe individual colony life-support collapse detected: {bad}")
        watch_goods = ["goods.propellants", "goods.spacecraft_modules", "goods.semiconductors", "goods.uranium"]
        pinned_all = [
            g for g in watch_goods
            if all(g in fl for fl in res["floor_by_market"].values())
        ]
        if len(pinned_all) == len(watch_goods):
            failures.append(f"All 4 key goods pinned at floor in every market: {pinned_all}")
        total_pop_start = sum(c["pop_start"] for c in res["countries"])
        total_pop_end = sum(c["pop_end"] for c in res["countries"])
        if total_pop_start == total_pop_end:
            failures.append(f"Total population static ({total_pop_start} -> {total_pop_end})")
    return failures


def print_report(res: dict) -> None:
    print(f"=== Headless Smoke: {res['scenario']} | weeks={res['weeks']} seed={res['seed']} m3={res['m3_enabled']} ===")
    print(
        f"Buildings: sum {res['initial_bldg_sum']} -> {res['final_bldg_sum']} "
        f"(started={res['construction_started']}, completed={res['construction_completed']}, "
        f"queue_left={res['construction_queue_len']}, bankrupt={res['bankrupt_buildings']})"
    )
    print(
        f"Population: Earth {res['earth_pop_start']} -> {res['earth_pop_end']} | "
        f"Space {res['space_pop_start']} -> {res['space_pop_end']} "
        f"(colonies alive={res['space_colonies_alive']}/{res['space_colonies_alive'] + res['space_colonies_extinct']})"
    )
    if res["space_colonies"]:
        print("Space Colonies:")
        for sc in res["space_colonies"]:
            print(
                f"  [{sc['region_id']:2d}] {sc['code']:20s} | pop {sc['pop_start']:5d} -> {sc['pop_end']:5d} "
                f"(+{sc['births_total']}/-{sc['deaths_total']}) | ice={sc['ice_end']:6.1f} (out={sc['ice_stockout_weeks']}w) "
                f"o2={sc['o2_end']:6.0f} (out={sc['o2_stockout_weeks']}w) ls_def={sc['ls_deficit_weeks']}w"
            )
    if res["checkpoints"]:
        print(f"Checkpoints: {res['checkpoints']}")
    print(f"Consumed Totals: {res['consumed_totals']}")
    print("Countries:")
    for c in res["countries"]:
        print(
            f"  [{c['id']}] {c['code']:4s} | treasury {c['treasury_start']:10.1f} -> {c['treasury_end']:10.1f} "
            f"| pop {c['pop_start']:8d} -> {c['pop_end']:8d} | ccap={c['construction_capacity']:.1f}"
        )
    print(
        f"Commands (tot={res['total_commands']} acc={res['accepted_commands']} rej={res['rejected_commands']}): {res['cmd_counts']}"
    )
    if res["rejection_counts"]:
        print(f"Rejections: {res['rejection_counts']}")
    print(f"Mission attempts: {res['mission_attempts']}")
    print(f"Mission successes: {res['mission_successes']} | failures: {res['mission_failures']}")
    print(
        f"Prereq violations: global={len(res['prereq_violations'])}, "
        f"country={len(res['country_prereq_violations'])}"
    )
    print(f"Milestones ({len(res['global_milestones'])}) weeks={res['milestone_weeks']}: {res['global_milestones']}")
    print(f"Leases: {res['lease_count']} | Independence crises: {res['independence_crisis_count']}")
    print(f"Trade routes: {res['active_route_count']} | Traded goods ({len(res['traded_good_codes'])}): {res['traded_good_codes']}")
    for m, fl in res["floor_by_market"].items():
        cl = res["ceil_by_market"][m]
        print(f"  Market {m}: floor({len(fl)})={fl[:10]}{'...' if len(fl) > 10 else ''} | ceil({len(cl)})={cl[:6]}")
    print(f"Laws: {res['laws_by_country']}")
    print(f"IG clouts: {res['ig_clouts_by_country']}")
    print(
        f"Timing: mean={res['mean_tick_ms']:.3f}ms p95={res['p95_tick_ms']:.3f}ms "
        f"max={res['max_tick_ms']:.3f}ms wall={res['wall_total_s']:.2f}s"
    )
    print(f"State hash: {res['state_hash']} | Total money: {res['total_system_money']:.2f}")


def main() -> int:
    parser = argparse.ArgumentParser(description="EarthtoSpace headless smoke runner")
    parser.add_argument("--scenario", required=True, help="Path to scenario JSON")
    parser.add_argument("--weeks", type=int, default=156, help="Number of weeks to simulate")
    parser.add_argument("--seed", type=int, default=None, help="RNG seed override")
    parser.add_argument("--m3", action="store_true", default=None, help="Force enable M3 flags")
    parser.add_argument("--no-m3", dest="m3", action="store_false", help="Force disable M3 flags")
    parser.add_argument("--all-ai", action="store_true", default=False, help="Enable AI for all countries")
    parser.add_argument("--assert", dest="run_assert", action="store_true", help="Assert M3 completion gates")
    parser.add_argument("--pol21", action="store_true", default=None,
                        help="Isolated run: switch the experimental M4-2.1B/C political runtime on (1836 only)")
    parser.add_argument("--pol21-profile", default=None, help="Synthetic isolated test profile (JSON) for --pol21")
    args = parser.parse_args()

    res = run_headless(
        scenario=args.scenario,
        weeks=args.weeks,
        seed=args.seed,
        enable_m3=args.m3,
        all_ai=args.all_ai,
        pol21=args.pol21,
        pol21_profile=args.pol21_profile,
    )
    print_report(res)
    if res.get("pol21") is not None:
        p = res["pol21"]
        print(f"Pol21 (experimental): ledger errors={p['error_count']} source={p['initial_source']} "
              f"available={p['available_ideologies']} ms mean={p['ms_mean']} p95={p['ms_p95']}")
        print(f"  neutral share by country: {p['neutral_share_by_country']}")
        for e in p["errors"]:
            print(f"  - {e}")

    if args.run_assert:
        errs = _check_smoke_assertions(res)
        if res.get("pol21") is not None and res["pol21"]["error_count"]:
            errs.append(f"pol21 ledger/bucket mismatches: {res['pol21']['error_count']}")
        if errs:
            print("ASSERTIONS FAILED:")
            for e in errs:
                print(f"  - {e}")
            return 1
        print("ALL SMOKE ASSERTIONS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
