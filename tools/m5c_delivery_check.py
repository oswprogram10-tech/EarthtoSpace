"""ETS-M5C-D04-SETTLEMENT-A: long games with supply contracts, checked every week against a count of its own.

Contracts are test input (prices, limits and budgets of the ``PLANS`` below, not approved values): every country signs for
its own space bases that are under the public guarantee law, Shackleton gets a law of its own for it, and expired
contracts are followed by new ones. Another implementation (oldest-first stock as plain numbers) says what may be paid:

  accepted since signing = what the residents received since then - what was in the tank at signing (limits apart)

    .venv\\Scripts\\python tools/m5c_delivery_check.py --weeks 400 --seeds 42 777 1000 --ai on off

Runs in parallel processes. Exit code 0 = no week differed. 1836 and 1957 have no inhabited space base at the start: there
the check is that the setting without a contract changes nothing (hash of the economy equal to the setting off).
"""

from __future__ import annotations

import argparse
import copy
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PLANS = ({"unit_price": 11.0, "qty_limit": 1e6, "budget": 200_000.0, "weeks": 40},
         {"unit_price": 4.0, "qty_limit": 30_000.0, "budget": 1e9, "weeks": 60},
         {"unit_price": 2.0, "qty_limit": 1e9, "budget": 1e9, "weeks": 25})


def _economy_hash(core) -> str:
    st = copy.copy(core.state)
    st.m5c_delivery = {}
    return st.compute_state_hash()


def play(job: tuple) -> dict:
    scenario, seed, ai, weeks, player = job
    import numpy as np

    from game.ai.controller import evaluate_all_ai_countries
    from game.core.commands import DeliveryContractCommand
    from game.core.constants import LAW_SLOT_LIFE_SUPPORT, LOCAL_GOOD_OFFSET, STOCKPILE_OFFSET
    from game.core.engine import SimulationCore
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation, save_simulation
    from game.economy import delivery_settlement as D
    from game.politics.registry import set_region_law

    def start(on):
        core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, m5c_delivery=on)
        core.set_player_country(player)
        return core

    def week(core, cmds=()):
        cmds = list(cmds)
        if ai:
            cmds += evaluate_all_ai_countries(core.create_snapshot(),
                                              [c for c in range(len(core.state.country_id)) if c != player])
        core.enqueue_commands(cmds)
        core.step_week()

    out = {"job": job, "bad": [], "paid": 0.0, "unpaid": 0.0, "prepaid": 0.0, "accepted": 0.0, "contracts": 0, "codes": {},
           "ms": []}
    core, off = start(True), start(False)
    if scenario != "scenario_2035":
        for w in range(weeks):
            week(core), week(off)
            if w % 20 == 19 or w == weeks - 1:
                if _economy_hash(core) != off.get_state_hash() or D.errors(core.state):
                    out["bad"].append(f"week {w}: the setting without a contract changed the game")
                    break
        return out
    st = core.state
    set_region_law(st, st.region_code_to_idx["luna_shackleton"], LAW_SLOT_LIFE_SUPPORT, 1, "special_zone", "statute")
    bases = np.flatnonzero(st.region_has_atmosphere == 0).tolist()
    people = lambda s, r: int(s.pop_size[s.pop_region_id == r].sum())  # noqa: E731
    begin, low, count, money = {r: people(st, r) for r in bases}, {}, {}, st.total_system_money()
    settle = D.settle
    flow = {}

    def watch(s):
        cash, income, other = s.country_treasury.copy(), s.bldg_revenue + s.bldg_cash_reserve, s.total_system_money()
        ev = settle(s)
        spent, got = cash - s.country_treasury, s.bldg_revenue + s.bldg_cash_reserve - income
        due = sum(e["paid"] for e in ev)
        if abs(spent.sum() - due) > 1e-4 or abs(got.sum() - due) > 1e-4 or spent.min() < -1e-9 or got.min() < -1e-9 \
                or s.country_treasury.min() < min(0.0, cash.min()) - 1e-9:
            flow["bad"] = f"money moved {spent.sum()} / {got.sum()}, contracts say {due}, total {other}"
        return ev

    D.settle = watch
    try:
        for w in range(weeks):
            cmds, tank = [], {}
            for r in bases:
                c = int(st.region_owner_country_id[r])
                for b in np.flatnonzero(st.bldg_region_id == r).tolist():
                    for g in D.GOODS:
                        if g in st.bldg_out_good_ids[b] and D.sign_block(st, c, int(st.region_uid[r]), int(st.bldg_uid[b]),
                                                                         g) == D.OK:
                            cmds.append(DeliveryContractCommand(c, "sign", int(st.region_uid[r]), int(st.bldg_uid[b]), g,
                                                                **PLANS[(w // 60 + r) % len(PLANS)]))
                            tank[(int(st.region_uid[r]), g)] = float(st.region_stockpile[r, g - STOCKPILE_OFFSET])
            week(core, cmds)
            out["ms"].append(core.last_tick_ms)
            if any(type(c).__name__ == "DeliveryContractCommand" for c, _ in core.last_command_rejections):
                out["bad"].append(f"week {w}: {core.last_command_rejections[:2]}")
            for x in st.m5c_delivery["contracts"]:
                if x["last"].get("week") != w:
                    continue
                r = D._row(st.region_uid, x["region_uid"])
                key = x["id"]
                if x["start"] == w:
                    count[key] = [tank[(x["region_uid"], x["good"])], 0.0]  # old stock left, accepted
                got, need = (float(v) for v in st.region_local_goods[r, x["good"] - LOCAL_GOOD_OFFSET, :2])
                old = min(count[key][0], got)
                count[key][0] -= old
                fresh = got - old if x["last"]["code"] not in (D.H_LAW, D.H_AUTHORITY, D.H_SUPPLIER) else 0.0
                count[key][1] = min(x["qty_limit"], count[key][1] + fresh)
                if abs(count[key][1] - x["accepted"]) > 0.05 or got > need + 1e-9 or x["paid"] > x["budget"] * (1 + 1e-9):
                    out["bad"].append(f"week {w} contract {key}: accepted {x['accepted']} want {count[key][1]}")
                out["codes"][x["last"]["code"]] = out["codes"].get(x["last"]["code"], 0) + 1
            bad = D.errors(st)
            if bad or flow.get("bad"):
                out["bad"].append(f"week {w}: {bad} {flow.pop('bad', '')}")
            if not ai and abs(st.total_system_money() - money) > 1e-6 * money:
                out["bad"].append(f"week {w}: total money {st.total_system_money()} started at {money}")
            for r in bases:
                low[r] = min(low.get(r, 10**9), people(st, r))
            if w == weeks // 2:  # save, resume, go on with the loaded game
                with tempfile.TemporaryDirectory() as tmp:
                    again = load_simulation(save_simulation(core, Path(tmp) / "a.sgs"), experiment=context_of(core))
                if again.get_state_hash() != core.get_state_hash():
                    out["bad"].append(f"week {w}: the resumed game differs")
                core, st = again, again.state
            if len(out["bad"]) > 5:
                break
        for _ in range(weeks):
            week(off)
    finally:
        D.settle = settle
    for c in st.m5c_delivery["contracts"]:
        for k in ("paid", "unpaid", "prepaid", "accepted"):
            out[k] += c[k]
    out["contracts"] = len(st.m5c_delivery["contracts"])
    out["bases"] = {st.region_idx_to_code[r]: (begin[r], low[r], people(st, r), people(off.state, r)) for r in bases}
    out["treasury"] = {st.country_idx_to_code[c]: (round(float(st.country_treasury[c])), round(float(off.state.country_treasury[c])))
                       for c in range(6)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", nargs="+", default=["scenario_2035"])
    ap.add_argument("--weeks", type=int, default=400)
    ap.add_argument("--seeds", type=int, nargs="+", default=[42, 777, 1000])
    ap.add_argument("--ai", nargs="+", choices=("on", "off"), default=["on", "off"])
    ap.add_argument("--player", type=int, default=2)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    a = ap.parse_args()
    os.environ.setdefault("NUMBA_NUM_THREADS", "1")
    jobs = [(s, seed, ai == "on", a.weeks, a.player) for s in a.scenario for ai in a.ai for seed in a.seeds]
    failed = 0
    with ProcessPoolExecutor(a.jobs) as pool:
        for o in pool.map(play, jobs):
            s, seed, ai, weeks, _p = o["job"]
            failed += bool(o["bad"])
            print(f"{'FAIL' if o['bad'] else 'PASS'} {s} seed {seed} AI {'on' if ai else 'off'} {weeks}w: contracts "
                  f"{o['contracts']}, accepted {o['accepted']:,.0f}, paid {o['paid']:,.0f}, unpaid {o['unpaid']:,.0f}, "
                  f"already paid by the running contract {o['prepaid']:,.0f}, weeks by result {o['codes']}")
            if "bases" in o:
                ms = sorted(o["ms"][5:])
                print("   people (start, lowest, end, end with the setting off):", o["bases"])
                print("   treasury (end, end with the setting off):", o["treasury"])
                print(f"   tick ms median {ms[len(ms) // 2]:.1f}, p95 {ms[int(len(ms) * .95)]:.1f} (parallel load)")
            for b in o["bad"][:6]:
                print("   ", b)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
