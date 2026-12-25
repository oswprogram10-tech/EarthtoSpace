"""ETS-M5B-BENNU-CASH-STAFFING-COMPARE-R1: tables and compact raw data from the runs of tools/m5b_staffing_cash_compare.py.

    python tools/m5b_staffing_cash_summary.py RUN_DIR --out docs/raw/m5b_staffing_cash_compare_r1

Reads ``<scenario>.<arm>.<ai>.<seed>.npz``; writes ``settlements.csv`` (2035: every settlement of every run: largest fall up to
1300 / 2000 / 2600 / 3432 weeks, week it died out, living standard), ``flows.csv`` (money per period), ``shortage.csv`` (life-support
plants: missing inputs for lack of money and for lack of goods), ``events.csv`` (every fall over 10 %: what the life-support plant
lacked around its steepest 13 weeks), ``households.csv`` (what people could not buy: for lack of money or of goods), ``world.csv``
(1836 / 1957), ``quarter_regions.csv.gz`` /
``quarter_facilities.csv.gz`` (13-week rows of the 2035 runs) and ``runs.csv`` (hashes and the largest error of every balance)."""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import re
from pathlib import Path

import numpy as np

ARMS, HORIZONS, Q = ("base", "staffing", "cash", "both"), (1300, 2000, 2600, 3432), 13


def load(d: Path) -> dict:
    out = {}
    for p in sorted(d.glob("*.npz")):
        m = re.fullmatch(r"(\d+)\.(\w+)\.(on|off)\.(\d+)", p.stem)
        if m:
            z = np.load(p)
            out[m[1], m[3], int(m[4]), m[2]] = (json.loads(str(z["meta"])), z["reg"], z["fac"], z["cty"])
    return out


def fall(pop: np.ndarray, start: float, weeks: int) -> tuple[float, int]:
    """(largest share lost from the settlement's own earlier peak, week it was largest) up to ``weeks``."""
    x = np.concatenate([[start], pop[:weeks]])
    d = 1.0 - x / np.maximum(1.0, np.maximum.accumulate(x))
    return float(d.max()), int(d.argmax())


def split(f: np.ndarray, fx: dict) -> tuple[float, float, float]:
    """Missing inputs of these facility weeks: (never ordered, the cash above the week's wages did not reach; ordered, but the money set
    aside at last week's price ran out at this week's price although the facility has more; ordered and paid for, but not there)."""
    never = np.maximum(0.0, f[:, fx["need"]] - f[:, fx["ordered"]]).sum()
    return float(never), float(max(0.0, f[:, fx["units_no_cash"]].sum() - never)), float(f[:, fx["units_no_stock"]].sum())


def event(meta: dict, ix: dict, fx: dict, reg: np.ndarray, fac: np.ndarray, r: int) -> list | None:
    """The settlement's steepest 13 weeks and its life-support plants from 26 weeks before to the end of them; None = no fall over 10 %."""
    pop = np.concatenate([[meta["pop_start"][r]], reg[:, r, ix["pop"]].astype(np.float64)])
    worst = fall(pop[1:], pop[0], len(pop))[0]
    if worst <= 0.10:
        return None
    lost = np.convolve(np.maximum(0.0, -np.diff(pop)), np.ones(Q), "valid")
    t = int(np.argmax(lost))
    lo, hi = max(0, t - 26), t + Q
    f = fac[(fac[:, fx["region"]] == r) & (fac[:, 0] > lo) & (fac[:, 0] <= hi)].astype(np.float64)
    f = f[[meta["facility_names"][str(int(d))] == "building.life_support_plant" for d in f[:, fx["def"]]]] if len(f) else f
    g = reg[lo:hi, r].astype(np.float64)
    need = max(1e-9, f[:, fx["need"]].sum())
    cash, price, stock = (100 * x / need for x in split(f, fx))
    top = max(cash, price, stock)
    kind = "capacity" if top < 10 else "money" if top == cash else "goods" if top == stock else "price"
    return [100 * worst, t + 1, int(lost[t]), "died out" if (pop[1:] <= 0).any() else "", kind, cash, price, stock, g[:, ix["ice"]].min(), g[:, ix["o2"]].min(),
            g[-1, ix["ice_in_transit"]], f[:, fx["cash"]].min() if len(f) else "", f[:, fx["wages_due"]].max() if len(f) else "",
            100 * f[:, fx["employed"]].sum() / max(1.0, f[:, fx["jobs"]].sum())]


def write(path: Path, head: list[str], rows: list, gz: bool = False) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(head)
    w.writerows([[f"{v:.6g}" if isinstance(v, (float, np.floating)) else v for v in r] for r in rows])
    data = buf.getvalue().encode("utf-8")
    path.write_bytes(gzip.compress(data, 9, mtime=0) if gz else data)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("runs")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    data = load(Path(a.runs))
    order = sorted(data, key=lambda k: (k[0], k[1], k[2], ARMS.index(k[3])))
    write(out / "runs.csv", ["scenario", "ai", "seed", "arm", "weeks", "hash", "money_start", "money_end", "err_money", "err_goods",
                             "err_facility_books", "err_household", "min_stock", "min_cash"],
          [[k[0], k[1], k[2], k[3], m["weeks"], m["hash"][str(m["weeks"])], repr(m["money_start"]), repr(m["money_end"]),
            *(m["errors"][e] for e in ("money", "goods", "facility_books", "household", "negative_stock", "negative_cash"))]
           for k in order for m in [data[k][0]]])
    settle, flows, short, world, qr, qf, events, homes = [], [], [], [], [], [], [], []
    for k in order:
        meta, reg, fac, cty = data[k]
        ix = {n: i for i, n in enumerate(meta["REG"])}
        fx = {n: i for i, n in enumerate(meta["FAC"])}
        space = np.flatnonzero(meta["space"])
        names = meta["regions"]
        tag = list(k)
        if k[0] != "2035":
            edges = [0, reg.shape[0] // 5, 2 * reg.shape[0] // 5, 3 * reg.shape[0] // 5, 4 * reg.shape[0] // 5, reg.shape[0]]
            for lo, hi in zip(edges, edges[1:]):
                s, e = reg[lo:hi].astype(np.float64), reg[hi - 1].astype(np.float64)
                pop = e[:, ix["pop"]]
                world.append(tag + [hi * meta["window"], pop.sum(), (e[:, ix["sol"]] * pop).sum() / max(1.0, pop.sum()),
                                    *(s[:, :, ix[n]].sum() for n in ("f_wages_paid", "f_dividend", "f_tax", "hh_spent", "hh_transfer",
                                                                     "f_hold_weeks", "f_hold_dividend", "f_hold_raise")),
                                    e[:, ix["f_cash"]].sum(), e[:, ix["hh_cash"]].sum(), e[:, ix["f_low_cash"]].sum(),
                                    e[:, ix["f_bankrupt"]].sum(), e[:, ix["employed"]].sum(), cty[hi - 1, :, 0].sum(),
                                    cty[hi - 1, :, 1].sum(), cty[lo:hi, :, 3].sum()])
            continue
        g = reg[:, space].astype(np.float64)
        filled, spent, cash = g[:, :, ix["basket_fulfillment"]], g[:, :, ix["hh_spent"]], g[:, :, ix["hh_cash"]]
        missing = np.maximum(0.0, np.where(filled > 1e-6, spent / np.maximum(filled, 1e-6), 0.0) - spent)
        by_money = np.minimum(missing, np.maximum(0.0, missing + spent - np.vstack([cash[:1], cash[:-1]])))
        for lo, hi in ((0, 1300), (1300, 2000), (2000, 2600), (2600, 3432)):
            for i, r in enumerate(space):
                people = max(1.0, g[lo:hi, i, ix["pop"]].sum())
                homes.append(tag + [names[r], f"{lo + 1}-{hi}", (filled[lo:hi, i] * g[lo:hi, i, ix["pop"]]).sum() / people, missing[lo:hi, i].sum(),
                                    by_money[lo:hi, i].sum(), cash[lo:hi, i].sum() / people, g[lo:hi, i, ix["employed"]].sum() / people])
        for r in space:
            if len(fac) and (e := event(meta, ix, fx, reg, fac, r)):
                events.append(tag + [names[r], *e])
            pop, start = reg[:, r, ix["pop"]].astype(np.float64), meta["pop_start"][r]
            dead = np.flatnonzero(pop <= 0)
            row = tag + [names[r], int(start)]
            for h in HORIZONS:
                row += [*fall(pop, start, h), int(pop[h - 1])]
            alive = pop > 0
            sol = reg[:, r, ix["sol"]].astype(np.float64)
            row += [int(dead[0]) + 1 if dead.size else "", float((sol * pop).sum() / max(1.0, pop.sum())), float(sol[-1]) if alive[-1] else ""]
            row += [float((sol[a:b] * pop[a:b]).sum() / max(1.0, pop[a:b].sum())) for a, b in ((0, 1300), (1300, 2000), (2000, 2600), (2600, 3432))]
            settle.append(row)
            for lo, hi in ((0, 1300), (1300, 2000), (2000, 2600), (2600, 3432)):
                s = reg[lo:hi, r].astype(np.float64).sum(axis=0)
                people = max(1.0, reg[lo:hi, r, ix["pop"]].astype(np.float64).sum())
                flows.append(tag + [names[r], f"{lo + 1}-{hi}", *(s[ix[n]] for n in (
                    "f_sales", "f_inputs", "f_wages_due", "f_wages_paid", "f_tax", "f_dividend", "f_hold_weeks", "f_hold_dividend", "f_hold_raise",
                    "hh_wages", "hh_dividends", "hh_transfer", "hh_levy", "hh_spent", "ice_arrived", "units_no_cash", "units_no_stock")),
                    float(reg[hi - 1, r, ix["f_cash"]]), float(reg[hi - 1, r, ix["hh_cash"]]), s[ix["hh_wages"]] / people, s[ix["hh_spent"]] / people])
            f = fac[(fac[:, fx["region"]] == r) & (fac[:, fx["def"]] == next(int(d) for d, n in meta["facility_names"].items()
                                                                              if n == "building.life_support_plant"))].astype(np.float64)
            for lo, hi in ((0, 1300), (1300, 2000), (2000, 2600), (2600, 3432)):
                g = f[(f[:, 0] > lo) & (f[:, 0] <= hi)]
                need = g[:, fx["need"]].sum()
                none = (g[:, fx["ordered"]] <= 0) & (g[:, fx["need"]] > 0)
                short.append(tag + [names[r], f"{lo + 1}-{hi}", need, g[:, fx["ordered"]].sum(), g[:, fx["received"]].sum(),
                                    *split(g, fx), int(none.sum()),
                                    int((none & (g[:, fx["store_before"]] > 0)).sum()),
                                    int(((g[:, fx["units_no_stock"]] > 0.5 * g[:, fx["ordered"]]) & (g[:, fx["ordered"]] > 0)).sum()),
                                    float(g[:, fx["cash"]].min()) if len(g) else ""])
        if not len(fac):
            continue
        flow = np.zeros(len(meta["REG"]), dtype=bool)
        flow[[ix[n] for n in meta["REG"] if n in FLOWS]] = True
        T = reg.shape[0] // Q
        for t in range(T):
            blk = reg[t * Q:(t + 1) * Q, space].astype(np.float64)
            v = np.where(flow, blk.sum(axis=0), blk[-1])
            v[:, ix["life_support_min"]] = blk[:, :, ix["life_support_min"]].min(axis=0)
            qr += [[*tag, (t + 1) * Q, names[r], *v[i]] for i, r in enumerate(space)]
        f = fac.astype(np.float64)
        qk = np.ceil(f[:, 0] / Q) * Q
        key = np.stack([qk, f[:, fx["uid"]]], axis=1)
        uniq, inv = np.unique(key, axis=0, return_inverse=True)
        inv = inv.reshape(-1)
        last = np.zeros(len(uniq), dtype=np.int64)
        last[inv] = np.arange(len(f))  # rows are in week order
        v = f[last].copy()
        for i, n in enumerate(meta["FAC"]):
            if n in FLOWS:
                v[:, i] = np.bincount(inv, weights=f[:, i], minlength=len(uniq))
        keep = [i for i, n in enumerate(meta["FAC"]) if n not in ("week", "region", "def")]
        qf += [[*tag, int(uniq[i, 0]), names[int(v[i, fx["region"]])], meta["facility_names"][str(int(v[i, fx["def"]]))].split(".")[1],
                *v[i, keep]] for i in range(len(uniq))]
        FHEAD = [meta["FAC"][i] for i in keep]
        RHEAD = meta["REG"]
    base = ["scenario", "ai", "seed", "arm"]
    write(out / "settlements.csv", base + ["settlement", "start"] + [f"{n}_{h}" for h in HORIZONS for n in ("fall", "fall_week", "pop")]
          + ["died_out_week", "sol_mean", "sol_end", "sol_1_1300", "sol_1301_2000", "sol_2001_2600", "sol_2601_3432"], settle)
    write(out / "flows.csv", base + ["settlement", "weeks", "sales", "inputs", "wages_due", "wages_paid", "tax", "dividend", "hold_facility_weeks",
                                     "dividend_kept_back", "raise_kept_back_weekly", "hh_wages", "hh_dividends", "hh_transfer", "hh_levy",
                                     "hh_spent", "ice_arrived", "units_no_cash", "units_no_stock", "facility_cash_end", "hh_cash_end",
                                     "wage_per_person_week", "spent_per_person_week"], flows)
    write(out / "shortage.csv", base + ["settlement", "weeks", "need", "ordered", "received", "never_ordered_no_money", "set_aside_outrun_by_price", "goods_not_there",
                                        "weeks_no_order", "weeks_no_order_but_ice_in_store", "weeks_ordered_but_store_empty", "lowest_cash"], short)
    write(out / "events.csv", base + ["settlement", "fall_pct", "steepest_week", "lost_13_weeks", "end", "kind", "never_ordered_no_money_pct",
                                      "set_aside_outrun_by_price_pct", "goods_not_there_pct", "ice_low", "oxygen_low", "ice_in_transit", "plant_cash_low", "plant_wages_high",
                                      "plant_staff_pct"], events)
    write(out / "households.csv", base + ["settlement", "weeks", "basket_filled", "not_bought", "not_bought_for_money", "cash_per_person",
                                          "jobs_per_person"], homes)
    write(out / "world.csv", base + ["week", "people", "sol", "wages_paid", "dividend", "tax", "hh_spent", "hh_transfer", "hold_facility_weeks",
                                     "dividend_kept_back", "raise_kept_back_weekly", "facility_cash", "hh_cash", "facilities_low_cash",
                                     "facilities_bankrupt", "employed", "treasury", "investment_pool", "gdp_5th"], world)
    if qr:
        write(out / "quarter_regions.csv.gz", base + ["week", "settlement", *RHEAD], qr, True)
        write(out / "quarter_facilities.csv.gz", base + ["week", "settlement", "facility", *FHEAD], qf, True)


FLOWS = {"births", "deaths", "hh_spent", "hh_wages", "hh_dividends", "hh_public_pay", "hh_levy", "hh_transfer", "hh_moved", "f_sales", "f_inputs",
         "f_wages_due", "f_wages_paid", "f_tax", "f_dividend", "f_hold_weeks", "f_hold_dividend", "f_hold_raise", "units_no_cash", "units_no_stock",
         "ice_reorder", "ice_arrived", "strategic_arrived", "wages_due", "wages_paid", "sales", "inputs", "tax", "dividend", "hold_weeks",
         "hold_dividend", "hold_raise", "need", "ordered", "received"}

if __name__ == "__main__":
    main()
