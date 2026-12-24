"""ETS-M5B-CIRCULATION-COMPARISON-R1: runs the circulation trial (game.economy.circulation_trial) and measures it.

    python tools/circulation_compare.py --case CASE [--case CASE ...] --seed 42 [--no-ai] --weeks 2600 --out DIR [--resume-at W]
    python tools/circulation_compare.py --table DIR [--from 0] [--week 520]

CASE: base (the game as it is), A, B, C, AB, AC, BC, ABC, and the halves of B: B1 (hiring only), B2 (wage rate only), and
C at a tenth and a hundredth of its pace (C10, C01).
One file per run. Checked every week: money of the whole system, negative balances, the income ledger and the movement ledger;
every 13th week the goods balance. ``--resume-at`` saves and loads once on the way: the end hash must not change.

Words: "target" is the full basket at the cohort's living standard, "ordered" what its cash allows, "got" what was delivered.
Jobs filled / slots and jobs / people of the trades that have jobs are two different rates. "Overflow" is stored-good output that
found the store full and was lost.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core import engine as E  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as ML  # noqa: E402
from game.population.baskets import BASKET_GOOD_IDS  # noqa: E402

CASES = {"base": None, **{c: {k: {} for k in c} for c in ("A", "B", "C", "AB", "AC", "BC", "ABC")},
         "B1": {"B": {"wage_recovery": False}}, "B2": {"B": {"hire_payable": False}},
         "C10": {"C": {"pace": 0.1}}, "C01": {"C": {"pace": 0.01}}}
CHECKPOINTS = (0, 52, 260, 520, 1040, 1560, 2600)
LOW = (K.PROF_FARMER, K.PROF_LABORER, K.PROF_MINER)
TRADES = slice(K.PROF_FARMER, K.PROF_ENGINEER + 1)
STAPLE = [g for g in np.asarray(BASKET_GOOD_IDS[0]).tolist() if g >= 0]
STORED = slice(K.STOCKPILE_OFFSET, K.MARKET_GOOD_COUNT)
LOCAL = [c[6:] for c in K.GOOD_CODE_BY_ID[K.LOCAL_GOOD_OFFSET:]]
ELECTRICITY = LOCAL.index("electricity")
Q = K.PROFESSION_COUNT


def share_of_top(cash: np.ndarray, size: np.ndarray, top: float) -> float:
    """Share of the cash held by the richest ``top`` of the people."""
    order = np.argsort(-cash / size, kind="stable")
    people, money = np.cumsum(size[order]), np.cumsum(cash[order])
    return float(np.interp(top * people[-1], np.r_[0.0, people], np.r_[0.0, money]) / max(money[-1], 1e-9))


class Watch:
    """Sums since week 0. The stages it wraps are called unchanged; it only reads what they leave behind."""

    WRAPPED = ("stage2_tiered_infrastructure", "stage5_finalize_production", "stage7_accounting_and_dividends", "stage7_public_spending")

    def __init__(self):
        self.prof = {k: np.zeros(Q) for k in ("people_weeks", "wage", "dividend", "public_pay", "transfer", "spent", "target_cost", "staple_target",
                                              "staple_ordered", "staple_got")}
        self.sums = dict.fromkeys(("output", "stored_output", "overflow", "revenue", "inputs", "wages_due", "wages_paid", "profit_tax", "dividend_out",
                                   "transfer", "laid_off", "retaken_same_week", "held_open_weeks", "moved", "shared_cash", "raised", "hired"), 0.0)
        self.space_gap: dict[str, dict[str, float]] = {}
        self.real = {}

    def __enter__(self):
        self.real = {n: getattr(E, n) for n in self.WRAPPED}

        def stage2(st, *a):
            out = self.real["stage2_tiered_infrastructure"](st, *a)
            self.power = st.region_local_goods[:, ELECTRICITY, :2].copy()  # what the facilities ask for, before stage 4 writes over it
            return out

        def stage5(st, *a):
            before = st.region_stockpile[:, : STORED.stop - STORED.start].sum()
            made0 = st.tick_goods_produced[STORED].sum()
            out = self.real["stage5_finalize_production"](st, *a)
            made = st.tick_goods_produced[STORED].sum() - made0
            self.sums["stored_output"] += made
            self.sums["overflow"] += max(0.0, made - (st.region_stockpile[:, : STORED.stop - STORED.start].sum() - before))
            return out

        def stage7(st, *a):
            jobs, cash = st.bldg_employed_by_prof.copy(), float(st.bldg_cash_reserve.sum())
            due = float((jobs.sum(axis=1) * st.bldg_wage_rate)[(st.bldg_is_bankrupt == 0) & (st.bldg_level > 0) & (st.bldg_throttle > 1e-6)].sum())
            out = self.real["stage7_accounting_and_dividends"](st, *a)
            self.cut = np.maximum(jobs - st.bldg_employed_by_prof, 0)
            self.after_cut = st.bldg_employed_by_prof.copy()
            s = self.sums
            paid, tax = float(st.bldg_wages_paid.sum()), float(st.bldg_taxes_paid.sum())
            s["wages_due"] += due
            s["wages_paid"] += paid
            s["profit_tax"] += tax
            s["revenue"] += float(st.bldg_revenue.sum())
            s["inputs"] += float(st.bldg_input_cost.sum())
            s["dividend_out"] += cash + float(st.bldg_revenue.sum()) - paid - tax - float(st.bldg_cash_reserve.sum())
            return out

        def spending(st, *a):
            out = self.real["stage7_public_spending"](st, *a)
            self.sums["transfer"] += float(np.sum(out))
            return out

        for n, f in zip(self.WRAPPED, (stage2, stage5, stage7, spending)):
            setattr(E, n, f)
        return self

    def __exit__(self, *exc):
        for n, f in self.real.items():
            setattr(E, n, f)

    def add(self, st, first_prices) -> None:
        prof = st.pop_profession.astype(int)
        by = lambda x: np.bincount(prof, weights=x, minlength=Q)  # noqa: E731
        s, p = self.sums, self.prof
        p["people_weeks"] += by(np.maximum(st.pop_size, 0).astype(np.float64))
        target = st.pop_basket_target_cost
        p["spent"] += by(st.pop_basket_spent)
        p["target_cost"] += by(target)
        p["staple_got"] += by(st.pop_alloc_good_qty[:, STAPLE].sum(axis=1))
        s["output"] += float(np.sum(st.tick_goods_produced[: K.MARKET_GOOD_COUNT] * first_prices))
        led = IL.current(st)
        if led is not None:
            a = led.arrays()
            for name, kinds in (("wage", (IL.WAGE,)), ("dividend", (IL.DIVIDEND,)), ("transfer", (IL.PUBLIC_TRANSFER,)),
                                ("public_pay", (IL.ADMIN_SALARY, IL.MILITARY_PAY, IL.EDUCATION_PAY, IL.RELIGION_PUBLIC))):
                m = np.isin(a["kind"], kinds) & (a["payee_type"] == IL.ENT_POP) & (a["payee"] >= 0)
                p[name] += np.bincount(prof[a["payee"][m]], weights=a["amount"][m], minlength=Q)
        back = np.maximum(st.bldg_employed_by_prof[: self.after_cut.shape[0]] - self.after_cut, 0)
        s["laid_off"] += float(self.cut.sum())
        s["retaken_same_week"] += float(np.minimum(back, self.cut).sum())
        s["hired"] += float(back.sum())
        w = getattr(st, "_circulation_week", None) or {}
        for name, key in (("moved", "moved"), ("shared_cash", "shared_cash"), ("raised", "raised"), ("held_open_weeks", "held_open")):
            s[name] += float(w.get(key, 0.0))
        for r in np.nonzero(st.region_has_atmosphere == 0)[0].tolist():
            if not (st.pop_size[st.pop_region_id == r] > 0).any():
                continue
            g = self.space_gap.setdefault(st.region_idx_to_code[r], {"power_ratio_min": 1e9, **{k: 0.0 for k in LOCAL}})
            have, ask = self.power[r]
            if ask > 0:
                g["power_ratio_min"] = min(g["power_ratio_min"], float(have / ask))
            for i, k in enumerate(LOCAL):
                g[k] = max(g[k], float(st.region_local_goods[r, i, 3]))


def checkpoint(st, w: Watch) -> dict:
    n = int(st.country_id.shape[0])
    alive = st.pop_size > 0
    size, prof = st.pop_size[alive].astype(np.float64), st.pop_profession[alive].astype(int)
    cash, need, sol = st.pop_cash[alive], st.pop_basket_target_cost[alive], st.pop_sol[alive].astype(np.float64)
    by = lambda x: np.bincount(prof, weights=x, minlength=Q)  # noqa: E731
    people, low, lv = by(size), np.isin(prof, LOW), st.bldg_level > 0
    jobs = st.bldg_employed_by_prof[lv].sum(axis=0).astype(np.float64)
    space = st.region_has_atmosphere == 0
    own = st.region_owner_country_id[st.pop_region_id[alive]].astype(int)
    here = np.bincount(own, weights=size, minlength=n)
    reg = np.bincount(st.pop_region_id[alive], weights=size, minlength=space.shape[0])
    cap, store = st.region_stockpile_max[~space][:, :10], st.region_stockpile[~space][:, :10]
    food = [g - K.STOCKPILE_OFFSET for g in STAPLE if g >= K.STOCKPILE_OFFSET]
    earth_open = lv & (st.bldg_is_bankrupt == 0) & (st.bldg_tier > K.TIER_LIFE_SUPPORT) & ~space[st.bldg_region_id]
    plan = st.m5b_circulation["plan"] if st.m5b_circulation else np.ones(lv.shape[0])
    row = {
        "week": int(st.current_week), "hash": st.compute_state_hash(), "money": st.total_system_money(), "people": int(size.sum()),
        "sol": float(np.sum(sol * size) / size.sum()), "sol_low": float(np.sum(sol[low] * size[low]) / size[low].sum()),
        "cash_top10": share_of_top(cash, size, 0.10), "cash_top1": share_of_top(cash, size, 0.01),
        "people_below_one_basket": float(size[cash < need].sum() / size.sum()), "household_cash": float(cash.sum()),
        "treasury": st.country_treasury[:n].tolist(), "pool": float(st.country_investment_pool.sum()),
        "building_cash": float(st.bldg_cash_reserve.sum()), "corp": float(st.corp_capital.sum()),
        "bankrupt": int(np.sum((st.bldg_is_bankrupt != 0) & lv)), "buildings": int(lv.sum()), "levels": int(st.bldg_level.sum()),
        "jobs_filled": int(jobs.sum()), "job_slots": int(st.bldg_job_slots[lv].sum()), "trade_people": float(people[TRADES].sum()),
        "wage_rate": float((st.bldg_wage_rate * st.bldg_employed_by_prof.sum(axis=1))[lv].sum() / max(1.0, jobs.sum())),
        "food_store_fill": float(store[:, food].sum() / max(1e-9, cap[:, food].sum())) if food else None,
        "store_fill": float(store.sum() / max(1e-9, cap.sum())), "plan": float(plan[earth_open].mean()) if earth_open.any() else 1.0,
        "price_staple": float(np.mean([st.market_current_price[:, g].mean() / st.market_base_price[:, g].mean() for g in STAPLE])),
        "price_clothes": float(st.market_current_price[:, K.GOOD_ID_BY_CODE["goods.clothes"]].mean() / st.market_base_price[:, K.GOOD_ID_BY_CODE["goods.clothes"]].mean()),
        "prof": {K.PROF_NAME_BY_ID[i]: {"people": people[i], "jobs": jobs[i], "cash_per_head": by(cash)[i] / people[i], "sol": by(sol * size)[i] / people[i]}
                 for i in range(Q) if people[i] > 0},
        "country_people": here.tolist(), "country_sol": (np.bincount(own, weights=sol * size, minlength=n) / np.maximum(here, 1)).tolist(),
        "region_people": reg.tolist(),
        "prof_sum": {k: v.tolist() for k, v in w.prof.items()}, "sum": dict(w.sums),
    }
    if space.any():
        row["space"] = {st.region_idx_to_code[r]: {"people": int(reg[r]), "stock": st.region_stockpile[r].round(3).tolist()}
                        for r in np.nonzero(space & (reg > 0))[0].tolist()}
        row["space_worst_since_start"] = {k: dict(v) for k, v in w.space_gap.items()}
    return row


def run(case: str, scenario: str, seed: int, ai: bool, weeks: int, resume_at: int = 0, options: dict | None = None) -> dict:
    core = SimulationCore.load_scenario(ROOT / "data" / f"scenario_{scenario}.json", seed=seed,
                                        circulation_trial=CASES[case] if options is None else options)
    core.set_player_country(0)
    with Watch() as w:
        return _run(core, w, case, scenario, seed, ai, weeks, resume_at)


def _run(core, w: Watch, case, scenario, seed, ai, weeks, resume_at) -> dict:
    st, bad, ticks = core.state, [], []
    prices = K.GOOD_BASE_PRICES[: K.MARKET_GOOD_COUNT]
    laws, tax = st.country_laws.copy(), st.country_tax_level.copy()
    rows = [checkpoint(st, w)]
    money, worst, start = st.total_system_money(), 0.0, time.perf_counter()
    real_orders = E.stage3_compute_pop_orders

    def orders(s):  # the share of its basket each cohort's cash allows, at the moment it orders
        real_orders(s)
        funded = np.where(s.pop_basket_target_cost > 0, np.minimum(1.0, s.pop_cash / np.maximum(s.pop_basket_target_cost, 1e-300)), 1.0)
        prof, qty = s.pop_profession.astype(int), s.pop_order_good_qty[:, STAPLE].sum(axis=1)
        w.prof["staple_ordered"] += np.bincount(prof, weights=qty, minlength=Q)
        w.prof["staple_target"] += np.bincount(prof, weights=qty / np.maximum(funded, 1e-6), minlength=Q)

    E.stage3_compute_pop_orders = orders
    try:
        for wk in range(1, weeks + 1):
            if ai:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(1, int(st.country_id.shape[0])))))
            goods = st.snapshot_all_goods() if wk % 13 == 0 else None
            t0 = time.perf_counter()
            core.step_week()
            ticks.append(1000 * (time.perf_counter() - t0))
            now = st.total_system_money()
            worst = max(worst, abs(now - (money + st.tick_money_minted - st.tick_money_burned)))
            money = now
            low = min(float(st.pop_cash.min()), float(st.country_treasury.min()), float(st.bldg_cash_reserve.min()), 0.0)
            if low < -1e-6:
                bad.append(f"W{wk}: balance {low}")
            if goods is not None:
                gap = float(np.max(np.abs(st.snapshot_all_goods() - (goods + st.tick_goods_produced - st.tick_goods_consumed - st.tick_goods_lost))))
                if gap > 1e-3:
                    bad.append(f"W{wk}: goods {gap}")
            if IL.current(st) is not None:
                bad += [f"W{wk}: income {e}" for e in IL.check(st)]
            led = ML.current(st)
            if led is not None:
                bad += [f"W{wk}: people {e}" for e in ML.check(st)]
            if (st.bldg_employed_by_prof > st.bldg_job_slots).any():
                bad.append(f"W{wk}: more jobs held than there are")
            w.add(st, prices)
            if wk in CHECKPOINTS or wk == weeks:
                rows.append(checkpoint(st, w))
            if wk == resume_at:
                from game.core.experiment_save import context_of
                from game.core.persistence import load_simulation, save_simulation

                with tempfile.TemporaryDirectory() as d:
                    core = load_simulation(save_simulation(core, Path(d) / "x.sav"), context_of(core))
                core.set_player_country(0)
                st = core.state
    finally:
        E.stage3_compute_pop_orders = real_orders
    t = np.asarray(ticks[5:] or ticks)
    return {"case": case, "scenario": scenario, "seed": seed, "ai": ai, "weeks": weeks, "resume_at": resume_at,
            "options": st.m5b_circulation.get("options"), "laws_and_tax_unchanged": bool(np.array_equal(laws, st.country_laws) and np.array_equal(tax, st.country_tax_level)),
            "countries": [st.country_idx_to_code[i] for i in range(int(st.country_id.shape[0]))], "worst_money_error": worst, "problem_count": len(bad),
            "problems": bad[:20], "ms_mean": float(t.mean()), "ms_p95": float(np.percentile(t, 95)), "seconds": time.perf_counter() - start, "rows": rows}


def low_rate(row: dict, name: str) -> float:
    p = row["prof_sum"]
    return 1000 * sum(p[name][i] for i in LOW) / max(1.0, sum(p["people_weeks"][i] for i in LOW))


def since(row: dict, start: dict) -> dict:
    """The checkpoint with its sums counted from the earlier checkpoint on."""
    return {**row, "sum": {k: v - start["sum"][k] for k, v in row["sum"].items()},
            "prof_sum": {k: [x - y for x, y in zip(v, start["prof_sum"][k])] for k, v in row["prof_sum"].items()}}


def table(folder: Path, week: int, start: int = 0) -> None:
    """Means over the seeds, one line per scenario, AI setting and case; sums run from week ``start``."""
    groups: dict = {}
    for r in (json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))):
        row = next((x for x in r["rows"] if x["week"] == week), None)
        first = next((x for x in r["rows"] if x["week"] == start), None)
        if row is not None and first is not None:
            row = since(row, first)
            groups.setdefault((r["scenario"], not r["ai"], r["case"] != "base", r["case"]), []).append((r, row))
    print(f"weeks {start}-{week}; staple per 1000 low-paid people and week; money in millions; low = farmers, laborers, miners")
    print("scen AI  case n  SoL  SoLlow want  order  got  top10 <1bskt slots% jobs/ppl rate  revenue wages  divid. transf output overfl plan store laid-off retaken   moved shared  bankr treas bldgcash bad")
    for key in sorted(groups):
        g = groups[key]
        m = lambda f: float(np.mean([f(x) for _, x in g]))  # noqa: E731, B023
        s = lambda k: m(lambda x: x["sum"][k]) / 1e6  # noqa: E731, B023
        print(f"{key[0]} {'off' if key[1] else 'on '} {key[3]:4} {len(g)} {m(lambda x: x['sol']):5.2f} {m(lambda x: x['sol_low']):5.2f}"
              f" {m(lambda x: low_rate(x, 'staple_target')):6.3f} {m(lambda x: low_rate(x, 'staple_ordered')):6.3f} {m(lambda x: low_rate(x, 'staple_got')):6.3f}"
              f" {m(lambda x: x['cash_top10']):6.1%} {m(lambda x: x['people_below_one_basket']):6.1%} {m(lambda x: x['jobs_filled'] / max(1, x['job_slots'])):6.1%}"
              f" {m(lambda x: x['jobs_filled'] / max(1, x['trade_people'])):6.2%} {m(lambda x: x['wage_rate']):5.2f} {s('revenue'):8,.0f} {s('wages_paid'):7,.0f} {s('dividend_out'):6,.0f}"
              f" {s('transfer'):6,.0f} {s('output'):7,.0f} {m(lambda x: x['sum']['overflow'] / max(1e-9, x['sum']['stored_output'])):6.1%} {m(lambda x: x['plan']):4.2f}"
              f" {m(lambda x: x['store_fill']):5.1%} {m(lambda x: x['sum']['laid_off']):8,.0f} {m(lambda x: x['sum']['retaken_same_week']):8,.0f} {m(lambda x: x['sum']['moved']):9,.0f}"
              f" {s('shared_cash'):6.1f} {m(lambda x: x['bankrupt']):5.1f} {m(lambda x: sum(x['treasury'])) / 1e6:6.1f} {m(lambda x: x['building_cash']) / 1e6:6.1f} {sum(r['problem_count'] for r, _ in g)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--case", action="append", choices=sorted(CASES))
    ap.add_argument("--scenario", default="1836", choices=("1836", "1957", "2035"))
    ap.add_argument("--seed", type=int, action="append")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--weeks", type=int, default=520)
    ap.add_argument("--resume-at", type=int, default=0)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--table", type=Path)
    ap.add_argument("--week", type=int, default=520)
    ap.add_argument("--from", type=int, default=0, dest="start")
    a = ap.parse_args()
    if a.table:
        table(a.table, a.week, a.start)
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    bad = 0
    for case in a.case:
        for seed in a.seed or [42]:
            r = run(case, a.scenario, seed, not a.no_ai, a.weeks, a.resume_at)
            name = f"{a.scenario}_{case}_{'on' if r['ai'] else 'off'}_{seed}" + (f"_r{a.resume_at}" if a.resume_at else "")
            (a.out / f"{name}.json").write_text(json.dumps(r), encoding="utf-8")
            bad += r["problem_count"]
            print(f"{name}: {r['ms_mean']:.1f} ms a week (p95 {r['ms_p95']:.1f}), {r['seconds']:.0f} s, hash {r['rows'][-1]['hash'][:16]}, "
                  f"money error {r['worst_money_error']:.2e}, problems {r['problem_count']} {r['problems'][:2]}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
