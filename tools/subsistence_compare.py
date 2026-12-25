"""ETS-M5B-SUBSISTENCE-COMPARISON-R1: runs the household / self-supply trial (game.economy.subsistence_trial) and measures it.

    python tools/subsistence_compare.py --case off --case both --seed 42 [--no-ai] --weeks 2600 --out DIR [--resume-at W]
    python tools/subsistence_compare.py --table DIR --week 520 [--csv DIR]

Checked every week: money of the whole system, negative balances, the income and movement ledgers, jobs within slots, land not used twice,
and the goods balance. ``--resume-at`` saves and loads once on the way: the end hash must not change.
Words: "need" is the full staple basket at the household's living standard, "bought" what the market delivered, "own" what it grew and ate,
"unmet" the rest. Groups: J job households, L lost a job, O outside jobs (make-up unknown), E elites, A all producers in one row (no split).
"""

from __future__ import annotations

import argparse
import csv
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
from game.economy import subsistence_trial as T  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as ML  # noqa: E402

BOTH = {"split": True, "farm": True}
CASES = {"off": None, "split": {"split": True}, "farm": {"farm": True}, "both": BOTH,
         # one input changed at a time: the evidence does not settle any of them
         "h1": {**BOTH, "h": 1.0}, "h2.4": {**BOTH, "h": 2.4},  # nobody lives on another's job / two earners in a household of 4.8
         "land50": {**BOTH, "land": 0.5}, "land150": {**BOTH, "land": 1.5},
         "unknown100": {**BOTH, "unknown_land": 1.0},  # as if every region without evidence could feed its own people
         "feeds150": {**BOTH, "feeds": 1.5},  # a household can grow half as much again as it needs
         "upper": {**BOTH, "unknown_land": 1.0, "land": 1.5, "feeds": 1.5}}  # all three together: a limit, not a proposal
CHECKPOINTS = (52, 260, 520, 1040, 1560, 2600)
PEOPLE = 10  # people in one population unit of 1836
GROUPS = {T.JOB: "J", T.LOST: "L", T.OUT: "O"}
FLOWS = ("need", "bought", "own", "unmet", "wage", "transfer", "other_public", "sales", "spent", "target")


def share_of_top(cash: np.ndarray, size: np.ndarray, top: float) -> float:
    order = np.argsort(-cash / size, kind="stable")
    people, money = np.cumsum(size[order]), np.cumsum(cash[order])
    return float(np.interp(top * people[-1], np.r_[0.0, people], np.r_[0.0, money]) / max(money[-1], 1e-9))


def groups(st) -> np.ndarray:
    prof = st.pop_profession
    elite = (prof < K.PROF_FARMER) | (prof > K.PROF_ENGINEER)
    out = np.where(elite, "E", "A").astype("<U1")
    if st.m5b_subsistence and st.m5b_subsistence["options"]["split"]:
        for k, name in GROUPS.items():
            out[st.m5b_subsistence["status"] == k] = name
    return out


class Watch:
    """Sums since week 0 by (country, trade, group). Only reads; the stages it wraps are called unchanged."""

    def __init__(self):
        self.flow: dict[tuple, np.ndarray] = {}
        self.sums = dict.fromkeys(("harvest", "own", "surplus", "stored", "sold", "farm_output", "farm_overflow", "wages", "laid_off", "hired", "refused",
                                   "to_job_lost", "to_job_out", "to_lost", "to_out", "hold", "land_free", "land_market", "land"), 0.0)

    def __enter__(self):
        self.real = {n: getattr(E, n) for n in ("stage3_compute_pop_orders", "stage5_finalize_production", "stage7_accounting_and_dividends", "stage8_pops_lifecycle")}

        def orders(st, *a):
            cash = st.pop_cash.copy()
            out = self.real["stage3_compute_pop_orders"](st, *a)
            cost = st.pop_basket_target_cost
            funded = np.where(cost > cash, np.maximum(cash, 0.0) / np.maximum(cost, 1e-300), 1.0)
            self.need = st.pop_order_good_qty[:, T.STAPLES].sum(axis=1) / np.maximum(funded, 1e-9)
            week = st._subsistence_week if st.m5b_subsistence else {}
            if "staple_need" in week:
                self.need = np.where(week["harvest"] > 0, week["staple_need"], self.need)
            return out

        def output(st, *a):
            store = st.region_stockpile[:, 0:2].sum()
            made0 = st.tick_goods_produced[list(T.FARM_FOOD)].sum()
            out = self.real["stage5_finalize_production"](st, *a)
            made = st.tick_goods_produced[list(T.FARM_FOOD)].sum() - made0
            self.sums["farm_output"] += made
            self.sums["farm_overflow"] += max(0.0, made - (st.region_stockpile[:, 0:2].sum() - store))
            return out

        def books(st, *a):
            before = st.bldg_employed_by_prof.copy()
            out = self.real["stage7_accounting_and_dividends"](st, *a)
            self.sums["laid_off"] += float(np.maximum(before - st.bldg_employed_by_prof, 0).sum())
            self.sums["wages"] += float(st.bldg_wages_paid.sum())
            self.left = st.bldg_employed_by_prof.copy()
            return out

        def life(st, *a):
            """Everything of the week is on the table here and the rows are still those that were paid."""
            week = st._subsistence_week if st.m5b_subsistence else {}
            zero = np.zeros(st.pop_id.shape[0])
            own, own_value = week.get("eaten", zero), week.get("own_value", zero)
            bought = st.pop_alloc_good_qty[:, T.STAPLES].sum(axis=1)
            a7 = IL.current(st).arrays()
            pay = {}
            for name, kinds in (("wage", (IL.WAGE,)), ("transfer", (IL.PUBLIC_TRANSFER,)),
                                ("other_public", (IL.ADMIN_SALARY, IL.MILITARY_PAY, IL.EDUCATION_PAY, IL.RELIGION_PUBLIC))):
                m = np.isin(a7["kind"], kinds) & (a7["payee_type"] == IL.ENT_POP) & (a7["payee"] >= 0)
                pay[name] = np.bincount(a7["payee"][m], weights=a7["amount"][m], minlength=zero.size)
            v = np.stack([self.need, bought, own, np.maximum(0.0, self.need - bought - own), pay["wage"], pay["transfer"], pay["other_public"],
                          week.get("sales", zero), st.pop_basket_spent - own_value, st.pop_basket_target_cost, st.pop_size.astype(np.float64)], axis=1)
            self.collect(st, v)
            for k in ("harvest", "surplus", "stored", "sold", "land_free", "land_market", "land"):
                if k in week:
                    self.sums[k] += float(np.sum(week[k]))
            self.sums["own"] += float(own.sum())
            return self.real["stage8_pops_lifecycle"](st, *a)

        for n, f in zip(self.real, (orders, output, books, life)):
            setattr(E, n, f)
        return self

    def __exit__(self, *exc):
        for n, f in self.real.items():
            setattr(E, n, f)

    def collect(self, st, v: np.ndarray) -> None:
        own = st.region_owner_country_id[st.pop_region_id].astype(np.int64)
        name = groups(st)
        code = np.select([name == g for g in "AEJLO"], range(5))
        key = (own * K.PROFESSION_COUNT + st.pop_profession.astype(np.int64)) * 5 + code
        u, at = np.unique(key, return_inverse=True)
        total = np.zeros((u.size, v.shape[1]))
        np.add.at(total, at, v)
        for k, row in zip(u.tolist(), total):
            c, p, g = k // 5 // K.PROFESSION_COUNT, k // 5 % K.PROFESSION_COUNT, "AEJLO"[k % 5]
            if (c, p, g) in self.flow:
                self.flow[c, p, g] += row
            else:
                self.flow[c, p, g] = row

    def after(self, st) -> None:
        s = self.sums
        n = self.left.shape[0]
        s["hired"] += float(np.maximum(st.bldg_employed_by_prof[:n] - self.left, 0).sum())
        if not st.m5b_subsistence:
            return
        s["refused"] += st._subsistence_week.get("refused", 0)
        led = ML.current(st)
        a = led.recorded()
        m = a["kind"] == ML.HOUSEHOLD
        if m.any():
            row = {int(u): int(x) for u, x in zip(st.pop_uid, st.m5b_subsistence["status"])}
            for src, dst, k in zip(a["src_uid"][m].tolist(), a["dst_uid"][m].tolist(), a["n"][m].tolist()):
                way = (row.get(int(src)), row.get(int(dst)))
                name = {(T.LOST, T.JOB): "to_job_lost", (T.OUT, T.JOB): "to_job_out", (T.JOB, T.LOST): "to_lost", (T.JOB, T.OUT): "to_out"}[way]
                s[name] += float(k)


def checkpoint(st, w: Watch) -> dict:
    alive = st.pop_size > 0
    size, cash = st.pop_size.astype(np.float64), st.pop_cash
    own = st.region_owner_country_id[st.pop_region_id]
    prof, name = st.pop_profession, groups(st)
    lv = st.bldg_level > 0
    jobs = np.zeros((int(st.country_id.shape[0]), K.PROFESSION_COUNT))
    np.add.at(jobs, st.region_owner_country_id[st.bldg_region_id], st.bldg_employed_by_prof.astype(np.float64))
    now = {}
    for c, p, g in sorted(w.flow):
        m = alive & (own == c) & (prof == p) & (name == g)
        n = size[m].sum()
        now[f"{st.country_idx_to_code[c]}|{K.PROF_NAME_BY_ID[p]}|{g}"] = {
            "people": n, "cash": float(cash[m].sum()), "sol": float((st.pop_sol[m] * size[m]).sum() / n) if n else None,
            "below_one_basket": float(size[m & (cash < st.pop_basket_target_cost)].sum()), "sums": dict(zip((*FLOWS, "people_weeks"), w.flow[c, p, g].tolist()))}
    low = alive & (prof >= K.PROF_FARMER) & (prof <= K.PROF_MINER)
    store, cap = st.region_stockpile[:, 0:2].sum(), st.region_stockpile_max[:, 0:2].sum()
    price = {k: float(np.mean(st.market_current_price[:, g] / st.market_base_price[:, g])) for k, g in
             (("grain", T.GRAIN), ("packaged_food", T.FARM_FOOD[1]), ("fish", int(T.STAPLES[2])), ("clothes", K.GOOD_ID_BY_CODE["goods.clothes"]))}
    farm = np.isin(st.bldg_out_good_ids, T.FARM_FOOD).any(axis=1) & lv
    return {"week": int(st.current_week), "hash": st.compute_state_hash(), "money": st.total_system_money(), "people": int(size.sum()),
            "sol": float((st.pop_sol * size).sum() / size.sum()), "sol_low": float((st.pop_sol[low] * size[low]).sum() / size[low].sum()),
            "cash_top10": share_of_top(cash[alive], size[alive], 0.10), "cash_top1": share_of_top(cash[alive], size[alive], 0.01),
            "below_one_basket": float(size[alive & (cash < st.pop_basket_target_cost)].sum() / size.sum()), "household_cash": float(cash.sum()),
            "treasury": float(st.country_treasury.sum()), "building_cash": float(st.bldg_cash_reserve.sum()), "rows": int(st.pop_id.shape[0]),
            "max_rows": int(np.bincount(st.pop_region_id).max()), "jobs": int(st.bldg_employed_by_prof[lv].sum()), "slots": int(st.bldg_job_slots[lv].sum()),
            "jobs_by_country": jobs.sum(axis=1).tolist(), "farmer_jobs": float(jobs[:, K.PROF_FARMER].sum()),
            "wage_rate": float((st.bldg_wage_rate * st.bldg_employed_by_prof.sum(axis=1))[lv].sum() / max(1, st.bldg_employed_by_prof[lv].sum())),
            "farm_wage_rate": float((st.bldg_wage_rate * st.bldg_employed_by_prof.sum(axis=1))[farm].sum() / max(1, st.bldg_employed_by_prof[farm].sum())),
            "farm_levels": int(st.bldg_level[farm].sum()), "food_store_fill": float(store / cap), "price": price,
            "claim": float(st.m5b_subsistence["claim"].sum()) if st.m5b_subsistence else 0.0,
            "region_people": np.bincount(st.pop_region_id, weights=size, minlength=int(st.region_id.shape[0])).tolist(),
            "groups": now, "sums": dict(w.sums)}


def run(case: str, seed: int, ai: bool, weeks: int, resume_at: int = 0) -> dict:
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_1836.json", seed=seed, subsistence_trial=CASES[case])
    core.set_player_country(0)
    st, w, bad, rows, ticks = core.state, Watch(), [], [], []
    start_region = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=int(st.region_id.shape[0])).tolist()
    keep = {"laws": st.country_laws.copy(), "tax": st.country_tax_level.copy()}
    if ai:
        evaluate_all_ai_countries(core.create_snapshot(), [])  # the import and first call are not part of a week
    money, worst, began = st.total_system_money(), 0.0, time.perf_counter()
    with w:
        for wk in range(1, weeks + 1):
            if ai:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(1, int(st.country_id.shape[0])))))
            goods = st.snapshot_all_goods()
            t0 = time.perf_counter()
            core.step_week()
            ticks.append(1000 * (time.perf_counter() - t0))
            now = st.total_system_money()
            worst = max(worst, abs(now - (money + st.tick_money_minted - st.tick_money_burned)))
            money = now
            low = min(float(st.pop_cash.min()), float(st.country_treasury.min()), float(st.bldg_cash_reserve.min()))
            if low < -1e-6:
                bad.append(f"W{wk}: balance {low}")
            gap = float(np.max(np.abs(st.snapshot_all_goods() - (goods + st.tick_goods_produced - st.tick_goods_consumed - st.tick_goods_lost))))
            if gap > 1e-3:
                bad.append(f"W{wk}: goods {gap}")
            bad += [f"W{wk}: income {e}" for e in IL.check(st)] + [f"W{wk}: people {e}" for e in ML.check(st)]
            if (st.bldg_employed_by_prof > st.bldg_job_slots).any():
                bad.append(f"W{wk}: more jobs held than there are")
            week = st._subsistence_week if st.m5b_subsistence else {}
            if "harvest" in week:
                r = np.bincount(week["region"], weights=week["harvest"], minlength=week["land"].shape[0])
                if (r > np.maximum(0.0, week["land"] - week["land_market"]) + 1e-6).any():
                    bad.append(f"W{wk}: land used twice")
            w.after(st)
            if wk in CHECKPOINTS or wk == weeks:
                rows.append(checkpoint(st, w))
            if wk == resume_at:
                from game.core.experiment_save import context_of
                from game.core.persistence import load_simulation, save_simulation

                with tempfile.TemporaryDirectory() as d:
                    core = load_simulation(save_simulation(core, Path(d) / "x.sav"), context_of(core))
                core.set_player_country(0)
                st = core.state
    t = np.asarray(ticks[5:] or ticks)
    return {"case": case, "options": st.m5b_subsistence.get("options"), "seed": seed, "ai": ai, "weeks": weeks, "resume_at": resume_at,
            "laws_and_tax_unchanged": bool(np.array_equal(keep["laws"], st.country_laws) and np.array_equal(keep["tax"], st.country_tax_level)),
            "worst_money_error": worst, "problem_count": len(bad), "problems": bad[:20], "ms_mean": float(t.mean()), "ms_p95": float(np.percentile(t, 95)),
            "seconds": time.perf_counter() - began, "regions": [st.region_idx_to_code[i] for i in range(len(start_region))],
            "start_region_people": start_region, "rows": rows}


def add(cells, name: str) -> float:
    return sum(c["sums"][name] for c in cells)


def summary(run_: dict, row: dict, country: str = "", group: str = "") -> dict:
    """One line of numbers: the whole game, one country, one group, or a group of a country."""
    cells = [v for k, v in row["groups"].items() if (not country or k.startswith(country + "|")) and (not group or k.endswith("|" + group))]
    people, weeks_ = sum(c["people"] for c in cells), max(1.0, add(cells, "people_weeks"))
    need = max(1e-9, add(cells, "need"))
    return {"case": run_["case"], "ai": run_["ai"], "seed": run_["seed"], "week": row["week"], "country": country or "ALL", "group": group or "ALL",
            "people": people * PEOPLE, "sol": sum((c["sol"] or 0.0) * c["people"] for c in cells) / max(1.0, people),
            "intake": (add(cells, "bought") + add(cells, "own")) / need, "own_share": add(cells, "own") / need, "unmet": add(cells, "unmet") / need,
            "cash_per_person": sum(c["cash"] for c in cells) / max(1.0, people * PEOPLE),
            "below_one_basket": sum(c["below_one_basket"] for c in cells) / max(1.0, people),
            **{f"{k}_per_1000_people_week": 1000 * add(cells, k) / (weeks_ * PEOPLE) for k in ("wage", "transfer", "other_public", "sales", "spent", "target")}}


def write_csv(path: Path, lines: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, list(lines[0]), lineterminator="\n")
        wr.writeheader()
        wr.writerows([{k: f"{v:.6g}" if isinstance(v, float) else v for k, v in x.items()} for x in lines])


def table(folder: Path, week: int, out: Path | None) -> None:
    runs = [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]
    lines, means = [], {}
    for r in runs:
        for row in r["rows"]:
            countries = sorted({k.split("|")[0] for k in row["groups"]})
            found = sorted({k.split("|")[2] for k in row["groups"]})
            lines += [summary(r, row, c, g) for c in ("", *countries) for g in ("", *found)]
            if row["week"] == week:
                means.setdefault((not r["ai"], list(CASES).index(r["case"]), r["case"]), []).append((r, row))
    if out:
        write_csv(out / "households.csv", lines)
        write_csv(out / "checkpoints.csv", [
            {"case": r["case"], "ai": r["ai"], "seed": r["seed"], **{k: v for k, v in row.items() if not isinstance(v, (dict, list))}, "people": row["people"] * PEOPLE,
             **{f"price_{k}": v for k, v in row["price"].items()}, **{f"sum_{k}": v for k, v in row["sums"].items()},
             "smallest_region_against_start": min(x / y for x, y in zip(row["region_people"], r["start_region_people"]) if y),
             "problems": r["problem_count"], "worst_money_error": r["worst_money_error"]} for r in runs for row in r["rows"]])
    print("AI  case       n  mill.  SoL SoLlow intake  own  unmet top10 <1bskt  jobs   farmjobs wage  farmout over  store grain  sold  ref  J:people SoL cash wage tr | L | O   ms p95 bad")
    for key in sorted(means):
        g = means[key]
        m = lambda f: float(np.mean([f(r, x) for r, x in g]))  # noqa: E731, B023
        a = lambda k, grp="": m(lambda r, x: summary(r, x, "", grp)[k])  # noqa: E731, B023
        text = f"{'off' if key[0] else 'on '} {key[2]:10} {len(g)} {a('people') / 1e6:6.2f} {a('sol'):5.2f} {m(lambda r, x: x['sol_low']):5.2f} {a('intake'):6.1%} {a('own_share'):5.1%} {a('unmet'):6.1%}"
        text += f" {m(lambda r, x: x['cash_top10']):5.1%} {m(lambda r, x: x['below_one_basket']):6.1%} {m(lambda r, x: x['jobs']):8,.0f} {m(lambda r, x: x['farmer_jobs']):8,.0f} {m(lambda r, x: x['wage_rate']):5.2f}"
        text += f" {m(lambda r, x: x['sums']['farm_output']) / 1e6:6.1f} {m(lambda r, x: x['sums']['farm_overflow'] / max(1, x['sums']['farm_output'])):5.1%} {m(lambda r, x: x['food_store_fill']):5.1%} {m(lambda r, x: x['price']['grain']):5.3f}"
        text += f" {m(lambda r, x: x['sums']['sold']) / 1e6:5.2f} {m(lambda r, x: x['sums']['refused']):7,.0f}"
        for grp in "AJLOE":
            if any(k.endswith("|" + grp) for _, x in g for k in x["groups"]):
                text += f" | {grp} {a('people', grp) / 1e6:5.2f} {a('sol', grp):5.2f} {a('intake', grp):5.1%} {a('cash_per_person', grp):6.2f} {a('wage_per_1000_people_week', grp):5.1f} {a('transfer_per_1000_people_week', grp):5.1f}"
        print(text + f" | {m(lambda r, x: r['ms_mean']):.1f} {m(lambda r, x: r['ms_p95']):.1f} {sum(r['problem_count'] for r, _ in g)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--case", action="append", choices=list(CASES))
    ap.add_argument("--seed", type=int, action="append")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--weeks", type=int, default=520)
    ap.add_argument("--resume-at", type=int, default=0)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--table", type=Path)
    ap.add_argument("--week", type=int, default=520)
    ap.add_argument("--csv", type=Path)
    a = ap.parse_args()
    if a.table:
        table(a.table, a.week, a.csv)
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    bad = 0
    for case in a.case:
        for seed in a.seed or [42]:
            r = run(case, seed, not a.no_ai, a.weeks, a.resume_at)
            name = f"{case}_{'on' if r['ai'] else 'off'}_{seed}" + (f"_r{a.resume_at}" if a.resume_at else "")
            (a.out / f"{name}.json").write_text(json.dumps(r), encoding="utf-8")
            bad += r["problem_count"]
            print(f"{name}: {r['ms_mean']:.1f} ms a week (p95 {r['ms_p95']:.1f}), {r['seconds']:.0f} s, hash {r['rows'][-1]['hash'][:16]}, "
                  f"money error {r['worst_money_error']:.2e}, problems {r['problem_count']} {r['problems'][:2]}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
