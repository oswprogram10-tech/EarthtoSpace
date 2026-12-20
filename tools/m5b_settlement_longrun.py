"""ETS-M5B-FIRST-SETTLEMENT-R2: the 1,000-week run of the Shackleton test start the way the window plays it.

Same loop as the app's worker (game.ui.worker.SimWorker._execute_one_week): the player (USA, owner of the base) runs
no AI; with ``--ai on`` every other country gets ``evaluate_all_ai_countries`` on a snapshot each week, with
``--ai off`` nobody does. The habitation module is ordered at week 0 (existing BuildModuleCommand, real cargo); when it
is built, 200 machinists and 20 engineers are sent from Kennedy (R1's long-run group).

Each checkpoint row and the first-week markers (life-support staff 0, oxygen/water shortage, residents below 90% of
their peak, residents 0; R3: habitation staff 0, habitation shortage, shortage over 25% (births stop), shielding
shortage, living standard below 2) are written to ``--json``. Money and the movement ledger are checked every week.

    .venv\\Scripts\\python tools/m5b_settlement_longrun.py --weeks 1000 --seed 1000 --ai off --json OUT.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.constants import LOCAL_HABITATION, LOCAL_OXYGEN, LOCAL_SHIELDING, LOCAL_WATER  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.population import movement_ledger as moves  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
CHECKPOINTS = (14, 20, 52, 104, 200, 300, 400, 500, 600, 641, 700, 767, 800, 832, 858, 879, 900, 921, 1000)


def _site_row(st, site: int, rx: int, ls: list[int], hab: int, shield: int) -> dict:
    bs = np.flatnonzero(st.bldg_region_id == site)
    plan = S.life_support_plan(st) if hasattr(S, "life_support_plan") else None  # (R1 has no priority)
    hplan = S.habitation_plan(st) if hasattr(S, "habitation_plan") else None  # (R1/R2 have no habitation priority)
    return {
        "week": int(st.current_week),
        "residents": S.residents(st, site),
        "in_transit": S.people_in_transit(st),
        "employed": int(st.bldg_employed_by_prof[bs].sum()),
        "ls_staff": int(sum(int(st.bldg_employed_by_prof[b].sum()) for b in ls)),
        "reactor_staff": int(st.bldg_employed_by_prof[rx].sum()),
        "ls_eff": round(float(min(st.bldg_efficiency[b] for b in ls)), 4),
        "ls_input_ratio": round(float(min(st.bldg_min_input_ratio[b] for b in ls)), 4),
        "o2": round(S._stock(st, site, S.GID_O2), 1),
        "h2o": round(S._stock(st, site, S.GID_H2O), 1),
        "o2_deficit": round(float(st.region_local_goods[site, LOCAL_OXYGEN, 3]), 4),
        "h2o_deficit": round(float(st.region_local_goods[site, LOCAL_WATER, 3]), 4),
        "ls_make_next": None if plan is None else round(plan.make_after, 1),
        "ls_need": None if plan is None else round(plan.need, 1),
        "ls_plan_ok": None if plan is None else plan.ok,
        "ls_plan_reasons": [] if plan is None else list(plan.reasons),
        "hab_staff": int(st.bldg_employed_by_prof[hab].sum()),
        "hab_deficit": round(float(st.region_local_goods[site, LOCAL_HABITATION, 3]), 4),
        "hab_plan_ok": None if hplan is None else hplan.ok,
        "hab_plan_reasons": [] if hplan is None else list(hplan.reasons),
        "shield_staff": int(st.bldg_employed_by_prof[shield].sum()),
        "shield_deficit": round(float(st.region_local_goods[site, LOCAL_SHIELDING, 3]), 4),
        "wages": round(float(st.bldg_wages_paid[bs].sum()), 3),
        "max_wage_rate": round(float(st.bldg_wage_rate[bs].max()), 3),
        "jobs_over_people": int(np.maximum(0, _emp_by_prof(st, site) - _people_by_prof(st, site)).sum()),
        "jobs_over_residents": max(0, int(st.bldg_employed_by_prof[bs].sum()) - S.residents(st, site)),
        "births_week": int(st.pop_weekly_births[st.pop_region_id == site].sum()),
        "deaths_week": int(st.pop_weekly_deaths[st.pop_region_id == site].sum()),
        "sol": round(float(np.average(st.pop_sol[st.pop_region_id == site], weights=np.maximum(1, st.pop_size[st.pop_region_id == site]))), 2),
        "bankrupt": int(st.bldg_is_bankrupt[bs].sum()),
        "warnings": list(S.staffing_warnings(st)),
    }


def _emp_by_prof(st, r):
    return st.bldg_employed_by_prof[np.flatnonzero(st.bldg_region_id == r)].sum(axis=0).astype(np.int64)


def _people_by_prof(st, r):
    out = np.zeros(st.bldg_employed_by_prof.shape[1], dtype=np.int64)
    for p in np.flatnonzero(st.pop_region_id == r):
        out[int(st.pop_profession[p])] += int(st.pop_size[p])
    return out


def run(weeks: int, seed: int, ai: bool) -> dict:
    t0 = time.perf_counter()
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_settlement=True)
    st = core.state
    site = S.site_region(st)
    owner = int(st.region_owner_country_id[site])
    core.set_player_country(owner)
    ksc = int(st.region_code_to_idx["earth_usa_ksc"])
    bs = [int(b) for b in np.flatnonzero(st.bldg_region_id == site)]
    hab = next(b for b in bs if st.bldg_idx_to_key[b] == S.HAB_KEY)
    rx = next(b for b in bs if st.bldg_idx_to_key[b] == "building.space_reactor")
    shield = next(b for b in bs if st.bldg_idx_to_key[b] == "building.radiation_shield_dome")
    ls = [b for b in bs if S._outputs(st, b, S.GID_O2) > 0.0 or S._outputs(st, b, S.GID_H2O) > 0.0]
    core.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=site, module_type_id=S.HAB_KEY)])
    sent = False
    rows, marks, bad_weeks, staffed, over_weeks, hab_staffed = [], {}, [], [], [], []
    hab_short, shield_short = [], []  # weeks with a shortage after the first hiring week (landing week + 1)
    births = deaths = 0
    peak = 0
    for _ in range(weeks):
        if not sent and int(st.bldg_level[hab]) > 0:
            sent = True
            marks["dispatch_week"] = int(st.current_week)
            core.enqueue_commands([SettlementCommand(country_id=owner, action="dispatch", region_id=ksc, profession=q,
                                                     count=n, request_id=f"long:{q}") for q, n in ((4, 200), (6, 20))])
        core.set_player_country(owner)
        if ai:
            n_c = int(st.country_id.shape[0])
            ids = [c for c in range(n_c) if c != owner]
            cmds = evaluate_all_ai_countries(core.create_snapshot(), ids)
            if cmds:
                core.enqueue_commands(cmds)
        m0 = float(st.total_system_money())
        core.step_week()
        w = int(st.current_week)
        dm = float(st.total_system_money()) - m0
        if abs(dm - (float(st.tick_money_minted) - float(st.tick_money_burned))) > 1e-4 * max(1.0, abs(m0)) \
                or moves.check(st):
            bad_weeks.append(w)
        staffed += [(w, e["moved"]) for e in core.last_week_events if e.get("type") == "M5B_LIFE_SUPPORT_STAFFED"]
        hab_staffed += [(w, e["moved"]) for e in core.last_week_events if e.get("type") == "M5B_HABITATION_STAFFED"]
        res = S.residents(st, site)
        if "arrival_week" not in marks and st.m5b_settlement["totals"]["arrived"] > 0:
            marks["arrival_week"] = w
        peak = max(peak, res)
        lsn = int(sum(int(st.bldg_employed_by_prof[b].sum()) for b in ls))
        if "arrival_week" in marks and w > marks["arrival_week"]:  # (the landing tick itself: hiring is next week)
            if lsn == 0:
                marks.setdefault("first_ls_staff_zero", w)
            if float(st.region_local_goods[site, LOCAL_OXYGEN, 3]) > 0.05 or \
                    float(st.region_local_goods[site, LOCAL_WATER, 3]) > 0.05:
                marks.setdefault("first_o2_h2o_shortage", w)
            if res < 0.9 * peak:
                marks.setdefault("first_below_90pct_peak", w)
            if res == 0:
                marks.setdefault("first_zero_residents", w)
            if res > 0 and int(st.bldg_employed_by_prof[hab].sum()) == 0:
                marks.setdefault("first_hab_staff_zero", w)
            hd = float(st.region_local_goods[site, LOCAL_HABITATION, 3])
            if hd > 0.0:
                marks.setdefault("first_hab_shortage", w)
            if hd > 0.25:  # (births stop above this in the stage-8 rule)
                marks.setdefault("first_hab_shortage_over_25pct", w)
            if float(st.region_local_goods[site, LOCAL_SHIELDING, 3]) > 0.0:
                marks.setdefault("first_shield_shortage", w)
            if w > marks["arrival_week"] + 1:
                if hd > 0.0:
                    hab_short.append(w)
                if float(st.region_local_goods[site, LOCAL_SHIELDING, 3]) > 0.0:
                    shield_short.append(w)
            sol = float(np.average(st.pop_sol[st.pop_region_id == site], weights=np.maximum(1, st.pop_size[st.pop_region_id == site]))) if res else 0.0
            if res and sol < 2.0:
                marks.setdefault("first_sol_below_2", w)
            ex = int(np.maximum(0, _emp_by_prof(st, site) - _people_by_prof(st, site)).sum())
            if ex > 0:
                marks.setdefault("first_jobs_over_people", w)
                over_weeks.append((w, ex))
            if int(st.bldg_employed_by_prof[bs].sum()) > res:
                marks.setdefault("first_jobs_over_residents", w)
            births += int(st.pop_weekly_births[st.pop_region_id == site].sum())
            deaths += int(st.pop_weekly_deaths[st.pop_region_id == site].sum())
        if w in CHECKPOINTS or w == weeks:
            rows.append(_site_row(st, site, rx, ls, hab, shield))
    return {"weeks": weeks, "seed": seed, "ai": "on" if ai else "off", "marks": marks, "peak_residents": peak,
            "money_or_ledger_bad_weeks": bad_weeks, "life_support_staffing_events": len(staffed),
            "first_staffing_events": staffed[:10], "habitation_staffing_events": len(hab_staffed),
            "hab_shortage_weeks_after_hiring": len(hab_short), "hab_shortage_first_after_hiring": hab_short[:1],
            "shield_shortage_weeks_after_hiring": len(shield_short),
            "shield_shortage_first_after_hiring": shield_short[:1],
            "first_habitation_staffing_events": hab_staffed[:10], "births_after_arrival": births, "deaths_after_arrival": deaths,
            "jobs_over_people_weeks": len(over_weeks), "jobs_over_people_max": max([x for _w, x in over_weeks] or [0]),
            "jobs_over_people_first": over_weeks[:8], "rows": rows, "final_hash": core.get_state_hash(),
            "total_money": round(float(st.total_system_money()), 2), "seconds": round(time.perf_counter() - t0, 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--ai", choices=("on", "off"), default="off")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    out = run(a.weeks, a.seed, a.ai == "on")
    for r in out["rows"]:
        print({k: r[k] for k in ("week", "residents", "ls_staff", "reactor_staff", "o2", "ls_make_next", "ls_need",
                                 "ls_plan_ok", "hab_staff", "hab_deficit", "shield_staff", "shield_deficit", "sol",
                                 "jobs_over_people")})
    print({k: v for k, v in out.items() if k != "rows"})
    if a.json:
        a.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if out["money_or_ledger_bad_weeks"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
