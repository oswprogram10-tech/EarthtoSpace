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
from game.core.commands import LaunchMissionCommand
from game.core.constants import (
    GOOD_BASE_PRICES,
    GOOD_CODE_BY_ID,
    MARKET_GOOD_COUNT,
)
from game.core.engine import SimulationCore

M3_PREREQ_MAP = {
    "mission.first_crewed_orbit": ("milestone.first_satellite",),
    "mission.first_deep_space_probe": ("milestone.first_satellite",),
    "mission.first_orbital_station": ("milestone.first_crewed_orbit",),
    "mission.first_lunar_landing": ("milestone.first_crewed_orbit",),
    "mission.lunar_crewed_landing": ("milestone.first_crewed_orbit",),
    "mission.mars_crewed_outpost": ("milestone.first_crewed_orbit",),
}


def run_headless(
    scenario: str,
    weeks: int = 156,
    seed: int | None = None,
    enable_m3: bool | None = None,
    all_ai: bool = True,
) -> dict:
    core = SimulationCore.load_scenario(scenario, seed=seed)
    st = core.state
    if enable_m3 is not None:
        st.m3_space_race_enabled = bool(enable_m3)
        st.m3_politics_enabled = bool(enable_m3)
        st.m3_independence_enabled = bool(enable_m3)

    n_countries = int(st.country_id.shape[0])
    initial_bldg_sum = int(np.sum(st.bldg_level))
    initial_pops = [
        int(np.sum(st.pop_size[st.region_owner_country_id[st.pop_region_id] == cid]))
        for cid in range(n_countries)
    ]
    initial_treasuries = [float(st.country_treasury[cid]) for cid in range(n_countries)]

    cmd_counts: Counter[str] = Counter()
    mission_attempts: Counter[str] = Counter()
    mission_successes: Counter[str] = Counter()
    mission_failures: Counter[str] = Counter()
    prereq_violations: list[str] = []
    construction_started = 0
    construction_completed = 0
    prev_queue_ids: set[int] = set()

    tick_times_ms: list[float] = []
    t_wall0 = time.perf_counter()

    for _w in range(weeks):
        if all_ai:
            cids = list(range(int(st.country_id.shape[0])))
            snap = core.create_snapshot()
            cmds = evaluate_all_ai_countries(snap, cids)
            for cmd in cmds:
                cmd_counts[type(cmd).__name__] += 1
                if isinstance(cmd, LaunchMissionCommand):
                    mission_attempts[cmd.mission_id] += 1
                    if st.m3_space_race_enabled:
                        for req in M3_PREREQ_MAP.get(cmd.mission_id, ()):
                            if req not in st.global_milestones:
                                prereq_violations.append(
                                    f"w={int(st.current_week)} cid={cmd.country_id} {cmd.mission_id} missing {req}"
                                )
            core.enqueue_commands(cmds)

        # Snapshot active queue ids before step
        before_q = {int(item.get("queue_id", idx)) for idx, item in enumerate(st.construction_queue) if not item.get("completed")}
        core.step_week()
        tick_times_ms.append(float(core.last_tick_ms))

        after_q = {int(item.get("queue_id", idx)) for idx, item in enumerate(st.construction_queue) if not item.get("completed")}
        newly_added = after_q - before_q
        construction_started += len(newly_added)

        for ev in core.last_week_events:
            etype = str(ev.get("type", ""))
            if etype == "MISSION":
                mid = str(ev.get("mission_id", ""))
                if ev.get("success"):
                    mission_successes[mid] += 1
                else:
                    mission_failures[mid] += 1
            elif etype in ("CONSTRUCTION_COMPLETE", "BUILD_COMPLETE"):
                construction_completed += 1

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

    active_mask = st.route_active == 1
    active_route_count = int(np.sum(active_mask))
    traded_good_ids = sorted({int(gid) for gid in st.route_good_id[active_mask]})
    traded_good_codes = [GOOD_CODE_BY_ID[gid] for gid in traded_good_ids if 0 <= gid < len(GOOD_CODE_BY_ID)]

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

    return {
        "scenario": scenario,
        "weeks": weeks,
        "seed": int(st.seed),
        "m3_enabled": bool(st.m3_space_race_enabled or st.m3_politics_enabled or st.m3_independence_enabled),
        "initial_bldg_sum": initial_bldg_sum,
        "final_bldg_sum": final_bldg_sum,
        "construction_started": construction_started,
        "construction_completed": construction_completed,
        "construction_queue_len": len(st.construction_queue),
        "countries": [
            {
                "id": cid,
                "code": st.country_idx_to_code[cid],
                "treasury_start": initial_treasuries[cid] if cid < len(initial_treasuries) else 0.0,
                "treasury_end": final_treasuries[cid],
                "pop_start": initial_pops[cid] if cid < len(initial_pops) else 0,
                "pop_end": final_pops[cid],
            }
            for cid in range(n_final_countries)
        ],
        "cmd_counts": dict(cmd_counts),
        "mission_attempts": dict(mission_attempts),
        "mission_successes": dict(mission_successes),
        "mission_failures": dict(mission_failures),
        "prereq_violations": prereq_violations,
        "global_milestones": dict(st.global_milestones),
        "lease_count": len(st.lease_treaties),
        "leases": list(st.lease_treaties),
        "independence_crisis_count": len(st.independence_crises),
        "active_route_count": active_route_count,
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
    }


def _check_smoke_assertions(res: dict) -> list[str]:
    failures: list[str] = []
    scen = Path(res["scenario"]).name
    if res["final_bldg_sum"] <= res["initial_bldg_sum"]:
        failures.append(
            f"Building level sum did not grow: {res['initial_bldg_sum']} -> {res['final_bldg_sum']}"
        )
    if res["prereq_violations"]:
        failures.append(f"Prerequisite violations: {res['prereq_violations'][:5]}")

    n_base_countries = min(6, len(res["countries"]))
    if "1957" in scen:
        first_ms = [k for k in res["global_milestones"] if "first_" in k]
        if len(first_ms) < 3:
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
    print("Countries:")
    for c in res["countries"]:
        print(
            f"  [{c['id']}] {c['code']:4s} | treasury {c['treasury_start']:10.1f} -> {c['treasury_end']:10.1f} "
            f"| pop {c['pop_start']:8d} -> {c['pop_end']:8d}"
        )
    print(f"Commands: {res['cmd_counts']}")
    print(f"Mission attempts: {res['mission_attempts']}")
    print(f"Mission successes: {res['mission_successes']} | failures: {res['mission_failures']}")
    print(f"Prereq violations: {len(res['prereq_violations'])}")
    print(f"Milestones ({len(res['global_milestones'])}): {res['global_milestones']}")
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
    args = parser.parse_args()

    res = run_headless(
        scenario=args.scenario,
        weeks=args.weeks,
        seed=args.seed,
        enable_m3=args.m3,
        all_ai=args.all_ai,
    )
    print_report(res)

    if args.run_assert:
        errs = _check_smoke_assertions(res)
        if errs:
            print("ASSERTIONS FAILED:")
            for e in errs:
                print(f"  - {e}")
            return 1
        print("ALL SMOKE ASSERTIONS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
