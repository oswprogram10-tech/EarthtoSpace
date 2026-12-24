"""ETS-M5B-B05-C08-R1: runs the tax / social security comparison trial (game.economy.fiscal_trial) and measures it.

    python tools/tax_welfare_compare.py --case CASE [--case CASE ...] --seed 42 [--no-ai] --weeks 2600 --out DIR [--resume-at W]
    python tools/tax_welfare_compare.py --table DIR [--week 520]

CASE is <tax>+<security>: base, poll, land, prop, prog + base, none, relief, ins, floor, ubi; "base+base" is the game as it is.
The laws set here are a fixture of this experiment, recorded in the output; the game's own laws, defaults and saves are not
touched. One file per run. Every week the money of the whole system, negative balances and (1836) the income ledger are checked;
the goods balance every 13th week. ``--resume-at`` saves and loads once on the way: the end hash must not change.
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
from game.economy import fiscal_trial as F  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population.baskets import BASKET_GOOD_IDS  # noqa: E402

TAX = {"base": None, "poll": F.POLL, "land": F.LAND, "prop": F.PROPORTIONAL, "prog": F.PROGRESSIVE}
SECURITY = {"base": None, "none": F.NONE, "relief": F.RELIEF, "ins": F.INSURANCE, "floor": F.UNIVERSAL, "ubi": F.UBI}
CHECKPOINTS = (0, 52, 260, 520, 1040, 1560, 2600)
LOW = (K.PROF_FARMER, K.PROF_LABORER, K.PROF_MINER)
STAPLE = [g for g in np.asarray(BASKET_GOOD_IDS[0]).tolist() if g >= 0]


def fixture(case: str, scenario: str) -> dict | None:
    tax, sec = case.split("+")
    if tax == sec == "base":
        return None
    rule = {"b05": TAX[tax], "c08": SECURITY[sec]}
    if scenario == "2035":  # neither exists in the 2035 data: named assumptions of this experiment
        rule["officials"] = "not_checked"
        if tax in ("prop", "prog"):
            rule["b01_assumed"] = 1
    return {"all": rule}


def share_of_top(cash: np.ndarray, size: np.ndarray, top: float) -> float:
    """Share of the cash held by the richest ``top`` of the people."""
    order = np.argsort(-cash / size, kind="stable")
    people, money = np.cumsum(size[order]), np.cumsum(cash[order])
    return float(np.interp(top * people[-1], np.r_[0.0, people], np.r_[0.0, money]) / max(money[-1], 1e-9))


class Totals:
    """Sums since week 0, by profession where people pay or receive."""

    def __init__(self):
        self.by_prof = {k: np.zeros(K.PROFESSION_COUNT) for k in ("wage", "tax", "premium", "benefit", "auto_transfer", "staple")}
        self.people = np.zeros(K.PROFESSION_COUNT)
        self.country = {k: np.zeros(32) for k in ("profit_tax", "personal_tax", "benefit_by_country")}
        self.unpaid = {k: 0.0 for k in ("tax_no_cash", "tax_no_officials", "benefit_no_money", "benefit_no_officials")}
        self.output, self.weeks_hold = 0.0, 0
        self.auto = 0.0  # the automatic transfer, also where the game keeps no ledger (2035)

    def add(self, st, first_prices, prof, own, size, alloc) -> None:
        q = K.PROFESSION_COUNT
        w = getattr(st, "_fiscal_week", None)
        self.people += np.bincount(prof, weights=size, minlength=q)
        self.by_prof["staple"] += np.bincount(prof, weights=alloc, minlength=q)
        self.output += float(np.sum(st.tick_goods_produced[: K.MARKET_GOOD_COUNT] * first_prices))
        led = IL.current(st)
        if led is not None:
            a = led.arrays()
            for name, kind, side in (("wage", IL.WAGE, "payee"), ("tax", IL.PERSONAL_TAX, "payer"), ("premium", IL.INSURANCE_PREMIUM, "payer"),
                                     ("benefit", IL.SOCIAL_BENEFIT, "payee"), ("auto_transfer", IL.PUBLIC_TRANSFER, "payee")):
                m = (a["kind"] == kind) & (a[side] >= 0)
                self.by_prof[name] += np.bincount(prof[a[side][m]], weights=a["amount"][m], minlength=q)
        elif w is not None:
            for name, x in (("wage", w.wage), ("tax", w.tax), ("premium", w.premium), ("benefit", w.benefit)):
                self.by_prof[name] += np.bincount(prof[: x.shape[0]], weights=x, minlength=q)
        c = st.region_owner_country_id[st.bldg_region_id]
        self.country["profit_tax"] += np.bincount(c, weights=st.bldg_taxes_paid, minlength=32)
        if w is not None:
            n = w.tax.shape[0]
            self.country["personal_tax"] += np.bincount(own[:n], weights=w.tax, minlength=32)
            self.country["benefit_by_country"] += np.bincount(own[:n], weights=w.benefit, minlength=32)
            for k in self.unpaid:
                self.unpaid[k] += float(np.sum(w.unpaid[k]))
            self.weeks_hold += any(w.hold)


def checkpoint(st, t: Totals) -> dict:
    n = int(st.country_id.shape[0])
    alive = st.pop_size > 0
    size, prof = st.pop_size[alive].astype(np.float64), st.pop_profession[alive].astype(int)
    cash, need, sol = st.pop_cash[alive], st.pop_basket_target_cost[alive], st.pop_sol[alive].astype(np.float64)
    q = K.PROFESSION_COUNT
    by = lambda x: np.bincount(prof, weights=x, minlength=q)  # noqa: E731
    people = by(size)
    low = np.isin(prof, LOW)
    lv = st.bldg_level > 0
    space = st.region_has_atmosphere == 0
    row = {
        "week": int(st.current_week), "hash": st.compute_state_hash(), "money": st.total_system_money(), "people": int(size.sum()),
        "sol": float(np.sum(sol * size) / size.sum()), "sol_low": float(np.sum(sol[low] * size[low]) / size[low].sum()),
        "cash_top10": share_of_top(cash, size, 0.10), "cash_top1": share_of_top(cash, size, 0.01),
        "people_below_one_basket": float(size[cash < need].sum() / size.sum()),
        "treasury": st.country_treasury[:n].tolist(), "pool": float(st.country_investment_pool.sum()),
        "building_cash": float(st.bldg_cash_reserve.sum()), "corp": float(st.corp_capital.sum()),
        "fund": F.fund_money(st) if st.m5b_fiscal else 0.0,
        "bankrupt": int(np.sum((st.bldg_is_bankrupt != 0) & lv)), "buildings": int(lv.sum()), "levels": int(st.bldg_level.sum()),
        "jobs_filled": int(st.bldg_employed_by_prof[lv].sum()), "job_slots": int(st.bldg_job_slots[lv].sum()),
        "prof": {K.PROF_NAME_BY_ID[i]: {"people": people[i], "cash_per_head": by(cash)[i] / people[i], "sol": by(sol * size)[i] / people[i]}
                 for i in range(q) if people[i] > 0},
        "sum": {"people_weeks": t.people.tolist(), **{k: v.tolist() for k, v in t.by_prof.items()},
                **{k: v[:n].tolist() for k, v in t.country.items()}, "unpaid": dict(t.unpaid), "output": t.output, "auto_all": t.auto, "weeks_hold": t.weeks_hold},
    }
    own = st.region_owner_country_id[st.pop_region_id[alive]].astype(int)
    here = np.bincount(own, weights=size, minlength=n)
    row["country_people"], row["country_sol"] = here.tolist(), (np.bincount(own, weights=sol * size, minlength=n) / np.maximum(here, 1)).tolist()
    reg = np.bincount(st.pop_region_id[alive], weights=size, minlength=space.shape[0])
    row["region_people"] = reg.tolist()
    if space.any():
        row["space"] = {st.region_idx_to_code[r]: {"people": int(reg[r]), "stock": st.region_stockpile[r].round(3).tolist(),
                                                   "unmet": {g[6:]: float(st.region_local_goods[r, i, 3]) for i, g in enumerate(K.GOOD_CODE_BY_ID[K.LOCAL_GOOD_OFFSET:])}}
                        for r in np.nonzero(space & (reg > 0))[0].tolist()}
    return row


def run(case: str, scenario: str, seed: int, ai: bool, weeks: int, resume_at: int = 0, fix: dict | None = None) -> dict:
    fix = fixture(case, scenario) if fix is None else fix
    core = SimulationCore.load_scenario(ROOT / "data" / f"scenario_{scenario}.json", seed=seed, fiscal_trial=fix)
    core.set_player_country(0)
    st = core.state
    others = list(range(1, int(st.country_id.shape[0])))
    prices = K.GOOD_BASE_PRICES[: K.MARKET_GOOD_COUNT]
    t, rows, bad = Totals(), [], []
    laws = st.country_laws.copy()
    real = E.stage7_public_spending

    def spending(*args):  # called unchanged; only what it returns is added up
        out = real(*args)
        t.auto += float(np.sum(out))
        return out

    E.stage7_public_spending = spending
    try:
        return _run(core, t, rows, bad, laws, others, prices, case, scenario, seed, ai, weeks, resume_at, fix)
    finally:
        E.stage7_public_spending = real


def _run(core, t, rows, bad, laws, others, prices, case, scenario, seed, ai, weeks, resume_at, fix) -> dict:
    st = core.state
    rows.append(checkpoint(st, t))
    money, spent, worst, start = st.total_system_money(), 0.0, 0.0, time.perf_counter()
    for wk in range(1, weeks + 1):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), others))
        goods = st.snapshot_all_goods() if wk % 13 == 0 else None
        t0 = time.perf_counter()
        core.step_week()
        spent += time.perf_counter() - t0
        now = st.total_system_money()
        worst = max(worst, abs(now - (money + st.tick_money_minted - st.tick_money_burned)))
        money = now
        low = min(float(st.pop_cash.min()), float(st.country_treasury.min()), *(st.m5b_fiscal or {"fund": {}})["fund"].values(), 0.0)
        if low < -1e-6 and len(bad) < 20:
            bad.append(f"W{wk}: balance {low}")
        if goods is not None:
            gap = float(np.max(np.abs(st.snapshot_all_goods() - (goods + st.tick_goods_produced - st.tick_goods_consumed - st.tick_goods_lost))))
            if gap > 1e-3 and len(bad) < 20:
                bad.append(f"W{wk}: goods {gap}")
        if IL.current(st) is not None and len(bad) < 20:
            bad += [f"W{wk}: {e}" for e in IL.check(st)]
        prof, own = st.pop_profession.astype(int), st.region_owner_country_id[st.pop_region_id].astype(int)
        t.add(st, prices, prof, own, np.maximum(st.pop_size, 0).astype(np.float64), st.pop_alloc_good_qty[:, STAPLE].sum(axis=1))
        if wk in CHECKPOINTS or wk == weeks:
            rows.append(checkpoint(st, t))
        if wk == resume_at:
            from game.core.experiment_save import context_of
            from game.core.persistence import load_simulation, save_simulation

            with tempfile.TemporaryDirectory() as d:
                core = load_simulation(save_simulation(core, Path(d) / "x.sav"), context_of(core))
            core.set_player_country(0)
            st = core.state
    return {"case": case, "scenario": scenario, "seed": seed, "ai": ai, "weeks": weeks, "resume_at": resume_at, "fixture": fix,
            "rules": st.m5b_fiscal.get("rules"), "laws_unchanged": bool(np.array_equal(laws, st.country_laws)),
            "countries": [st.country_idx_to_code[i] for i in range(len(others) + 1)], "worst_money_error": worst, "problems": bad,
            "ms_per_week": 1000 * spent / weeks, "seconds": time.perf_counter() - start, "rows": rows}


def table(folder: Path, week: int) -> None:
    """Means over the seeds, one line per scenario, AI setting and case; "vs base" is the same seeds of base+base."""
    runs = [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]
    groups: dict = {}
    for r in runs:
        row = next((x for x in r["rows"] if x["week"] == week), None)
        if row is not None:
            groups.setdefault((r["scenario"], r["ai"], r["case"]), []).append((r, row))
    print(f"week {week}: money in thousands; staple = basic food delivered per person and week since week 0, low = farmers, laborers, miners")
    print("scenario ai   case          n  people(k)  SoL  SoLlow  staple_low top10%cash <1basket  treasury fund  jobs%  output(M) tax   prem  benefit auto  unpaid_ben unpaid_tax profit_tax farmerCash engCash bad")
    lows = list(LOW)
    for key in sorted(groups, key=lambda k: (k[0], not k[1], k[2] != "base+base", k[2])):
        g = groups[key]
        m = lambda f: float(np.mean([f(r, x) for r, x in g]))  # noqa: E731
        s = lambda name: m(lambda r, x: sum(x["sum"][name])) / 1e3  # noqa: E731, B023
        head = lambda who: m(lambda r, x: x["prof"][who]["cash_per_head"])  # noqa: E731, B023
        print(f"{key[0]:8} {'on ' if key[1] else 'off'} {key[2]:12} {len(g):2} {m(lambda r, x: x['people'])/1e3:10,.0f} {m(lambda r, x: x['sol']):5.2f} {m(lambda r, x: x['sol_low']):6.2f}"
              f" {m(lambda r, x: sum(x['sum']['staple'][i] for i in lows) / max(1, sum(x['sum']['people_weeks'][i] for i in lows)))*1e3:10.3f}"
              f" {m(lambda r, x: x['cash_top10']):9.1%} {m(lambda r, x: x['people_below_one_basket']):8.1%} {m(lambda r, x: sum(x['treasury']))/1e3:9,.0f} {m(lambda r, x: x['fund'])/1e3:5,.0f}"
              f" {m(lambda r, x: x['jobs_filled']/x['job_slots']):6.1%} {m(lambda r, x: x['sum']['output'])/1e6:8,.1f} {s('tax'):8,.0f} {s('premium'):6,.0f} {s('benefit'):8,.0f} {m(lambda r, x: x['sum'].get('auto_all', sum(x['sum']['auto_transfer'])))/1e3:8,.0f}"
              f" {m(lambda r, x: x['sum']['unpaid']['benefit_no_money'])/1e3:9,.0f} {m(lambda r, x: x['sum']['unpaid']['tax_no_cash'] + x['sum']['unpaid']['tax_no_officials'])/1e3:8,.0f} {s('profit_tax'):8,.0f}"
              f" {head('FARMER'):8.2f} {head('ENGINEER'):8.1f} {sum(len(r['problems']) for r, _ in g)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--case", action="append")
    ap.add_argument("--scenario", default="1836", choices=("1836", "2035"))
    ap.add_argument("--seed", type=int, action="append")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--weeks", type=int, default=520)
    ap.add_argument("--resume-at", type=int, default=0)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--table", type=Path)
    ap.add_argument("--week", type=int, default=520)
    a = ap.parse_args()
    if a.table:
        table(a.table, a.week)
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    bad = 0
    for case in a.case:
        for seed in a.seed or [42]:
            r = run(case, a.scenario, seed, not a.no_ai, a.weeks, a.resume_at)
            name = f"{a.scenario}_{case}_{'on' if r['ai'] else 'off'}_{seed}" + (f"_r{a.resume_at}" if a.resume_at else "")
            (a.out / f"{name}.json").write_text(json.dumps(r), encoding="utf-8")
            bad += len(r["problems"])
            print(f"{name}: {r['ms_per_week']:.1f} ms a week, {r['seconds']:.0f} s, hash {r['rows'][-1]['hash'][:16]}, money error {r['worst_money_error']:.2e}, "
                  f"problems {len(r['problems'])} {r['problems'][:2]}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
