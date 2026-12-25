"""ETS-M5B-ROUTE-INTAKE-COMPARE-R1: tables from the runs of tools/m5b_route_intake_compare.py.

    python tools/m5b_route_intake_summary.py RUN_DIR --out docs/raw/m5b_route_intake_compare_r1

Reads ``<scenario>.<arm>.<ai>.<seed>.npz`` (weekly runs) and writes
* ``runs.csv``         hashes, largest error of every balance, time
* ``settlements.csv``  2035: every settlement of every run: largest fall and people up to 1300 / 2000 / 2600 / 3432 weeks, week it died
                       out, living standard (weighted by people), jobs filled
* ``supply.csv``       2035: every settlement, every good its plants need: needed, received, weeks with an empty store, longest such run,
                       arrived, went into the store, did not fit, refill orders, rule A's wishes
* ``cargo.csv``        2035: cargo per settlement, good and sending country: amount, paid, freight part, weeks on the way, weeks waited for
                       a window and for room on a leg, later than expected when sent, stored, did not fit, still on its way at the end
* ``wishes.csv``       rule A: weeks per settlement, good and reason
* ``world.csv``        all scenarios, per fifth of the run: people, living standard, basket, employment, GDP, treasury; Earth and space apart
* ``waits.csv``        2035: per run the ten ice loads to Psyche and Ceres that waited longest, leg by leg, by their permanent id
* ``events.csv``       2035: every fall over 25 %: the steepest 13 weeks and, from 26 weeks before to their end, how much of each essential
                       good the plants missed, how much of that lay in the store, empty weeks, power, living standard
* ``gaps.csv``         ice on Psyche in the two weeks the client named, W1842-1956 and W2848-2958"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from game.core.constants import GOOD_ID_BY_CODE  # noqa: E402

ARMS, HORIZONS = ("OFF", "A", "B", "AB", "P", "BP", "BS", "BR"), (1300, 2000, 2600, 3432)
PERIODS = ((0, 1300), (1300, 2000), (2000, 2600), (2600, 3432))
GOODS = {i: c.split(".")[1] for c, i in GOOD_ID_BY_CODE.items()}


def load(d: Path):
    found = {}
    for p in d.glob("*.npz"):
        m = re.fullmatch(r"(\d+)\.(\w+)\.(on|off)\.(\d+)", p.stem)
        if m:
            found[m[1], m[3], int(m[4]), m[2]] = p
    for k in sorted(found, key=lambda k: (k[0], k[1], k[2], ARMS.index(k[3]))):
        z = np.load(found[k])
        yield k, json.loads(str(z["meta"])), z


def fall(pop: np.ndarray, start: float, weeks: int) -> tuple[float, int]:
    x = np.concatenate([[start], pop[:weeks]])
    d = 1.0 - x / np.maximum(1.0, np.maximum.accumulate(x))
    return float(d.max()), int(d.argmax())


def longest(flags: np.ndarray) -> int:
    best = run = 0
    for f in flags:
        run = run + 1 if f else 0
        best = max(best, run)
    return best


def write(path: Path, head: list[str], rows: list) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(head)
        w.writerows([[f"{v:.6g}" if isinstance(v, (float, np.floating)) else v for v in r] for r in rows])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    runs, settle, supply, cargo, wishes, world, gaps, events, waits = ([] for _ in range(9))
    for k, m, z in load(a.runs):
        tag, reg, sup, cty = list(k), z["reg"], z["sup"], z["cty"]
        R, S, C = ({n: i for i, n in enumerate(m[x])} for x in ("REG", "SUP", "CARGO"))
        e, names, space = m["errors"], m["regions"], np.array(m["space"], bool)
        runs.append(tag + [m["weeks"], m["hash"][str(m["weeks"])], m["commit"][:12], repr(m["money_start"]), repr(m["money_end"]), e["money"], e["goods"],
                           e["intake"], e["negative_stock"], e["negative_cash"], e["over_limit"], e["double_uid"], m["most_cargo"], m["cargo_rows"],
                           m["seconds"]])
        T, W = reg.shape[0], m["window"]
        for n in range(5):
            lo, hi = n * T // 5, (n + 1) * T // 5
            for where, on in (("earth", ~space), ("space", space)):
                g = reg[lo:hi, on].astype(np.float64)
                pop = g[:, :, R["pop"]]
                ppl = max(1.0, pop.sum())
                s = sup[lo:hi, on].astype(np.float64)
                need, got = s[:, :, :10, S["need"]].sum(), s[:, :, :10, S["got"]].sum()
                world.append(tag + [hi * W, where, pop[-1].sum(), (g[:, :, R["sol"]] * pop).sum() / ppl, (g[:, :, R["basket_fulfillment"]] * pop).sum() / ppl,
                                    g[-1, :, R["employed"]].sum(), 100 * g[:, :, R["employed"]].sum() / ppl, g[:, :, R["f_sales"]].sum(),
                                    g[:, :, R["f_wages"]].sum(), g[-1, :, R["f_cash"]].sum(), g[-1, :, R["hh_cash"]].sum(), 100 * (1 - got / need) if need else 0.0,
                                    cty[lo:hi, :, 2].sum(), cty[hi - 1, :, 0].sum(), cty[hi - 1, :, 1].sum()])
        w = z["wish"]
        for r, g, why in np.unique(w[:, [1, 2, 4]].astype(int), axis=0) if len(w) else ():
            x = w[(w[:, 1] == r) & (w[:, 2] == g) & (w[:, 4] == why)]
            wishes.append(tag + [names[r], GOODS[g], m["REASONS"][why], len(x), x[:, 3].astype(np.float64).sum(), x[:, 0].min(), x[:, 0].max()])
        if k[0] != "2035":
            continue
        c = z["cargo"].astype(np.float64)
        for r in np.flatnonzero(space):
            pop, sol = reg[:, r, R["pop"]].astype(np.float64), reg[:, r, R["sol"]].astype(np.float64)
            dead, start = np.flatnonzero(pop <= 0), m["pop_start"][r]
            row = tag + [names[r], int(start)]
            for h in HORIZONS:
                row += [*fall(pop, start, h), int(pop[min(h, T) - 1])] if h <= T else ["", "", ""]
            row.append(int(dead[0]) + 1 if dead.size else "")
            row += [float((sol[x:y] * pop[x:y]).sum() / max(1.0, pop[x:y].sum())) for x, y in ((0, T), *PERIODS)]
            row += [float(sol[-1]) if pop[-1] > 0 else "", 100 * reg[:, r, R["employed"]].sum() / max(1.0, reg[:, r, R["jobs"]].sum())]
            settle.append(row)
            line = np.concatenate([[start], pop])
            if fall(pop, start, T)[0] > 0.25:
                lost = np.convolve(np.maximum(0.0, -np.diff(line)), np.ones(13), "valid")
                t = int(lost.argmax())
                lo, hi = max(0, t - 26), t + 13
                x = sup[lo:hi, r].astype(np.float64)
                miss = np.maximum(0.0, x[:, :, S["need"]] - x[:, :, S["got"]]).sum(axis=0)
                need = np.maximum(1e-9, x[:, :, S["need"]].sum(axis=0))
                events.append(tag + [names[r], 100 * fall(pop, start, T)[0], t + 1, int(lost[t]), "died out" if dead.size else "",
                                     *(v for g in (2, 5, 3) for v in (100 * miss[g] / need[g], 100 * x[:, g, S["missing_beside_stock"]].sum() / need[g],
                                                                      int((x[:, g, S["stock"]] <= 1e-6).sum()))),
                                     float(reg[lo:hi, r, R["plant_efficiency"]].min()), float(reg[lo:hi, r, R["life_support"]].min()),
                                     int(x[:, 10, S["stock"]].min()), float(x[-1, 2, S["on_the_way"]]), need[2] / (hi - lo), m["stock_max"][r][2] * (hi - lo) / need[2],
                                     float(sol[lo]), float(reg[lo, r, R["f_cash"]]),
                                     100 * float(reg[lo, r, R["employed"]] / max(1.0, reg[lo, r, R["jobs"]]))])
            for g in range(10):
                s = sup[:, r, g].astype(np.float64)
                if s[:, S["need"]].sum() <= 0 and s[:, S["arrived"]].sum() <= 0:
                    continue
                for x, y in PERIODS:
                    v = s[x:y].sum(axis=0)
                    supply.append(tag + [names[r], GOODS[g + 47], f"{x + 1}-{y}", *(v[S[n]] for n in ("need", "got")),
                                         100 * (1 - v[S["got"]] / v[S["need"]]) if v[S["need"]] > 0 else 0.0, int(v[S["empty_weeks"]]),
                                         longest(s[x:y, S["empty_weeks"]] > 0), int(v[S["short_weeks"]]),
                                         *(v[S[n]] for n in ("arrived", "stored", "overflow", "refill_order", "wish"))])
                mine = c[(c[:, C["dest"]] == r) & (c[:, C["good"]] == g + 47)]
                for who in np.unique(mine[:, C["seller"]]).astype(int):
                    q = mine[mine[:, C["seller"]] == who]
                    done = q[q[:, C["landed"]] >= 0]
                    kg = max(1e-9, done[:, C["qty"]].sum())
                    avg = lambda v: float((v * done[:, C["qty"]]).sum() / kg)  # noqa: E731
                    late = np.where(done[:, C["expected"]] >= 0, done[:, C["landed"]] - done[:, C["expected"]], 0.0)
                    cargo.append(tag + [names[r], GOODS[g + 47], m["countries"][who], m["countries"][int(np.bincount(q[:, C["buyer"]].astype(int)).argmax())],
                                        len(q), q[:, C["qty"]].sum(), q[:, C["money"]].sum(), q[:, C["money"]].sum() - q[:, C["goods_value"]].sum(),
                                        avg(done[:, C["landed"]] - done[:, C["sent"]]), avg(done[:, C["wait_window"]]), avg(done[:, C["wait_room"]]),
                                        avg(late), float(late.max(initial=0.0)), done[:, C["stored"]].sum(), done[:, C["overflow"]].sum(),
                                        int(done[:, C["lost"]].sum()), q[:, C["qty"]].sum() - done[:, C["qty"]].sum()])
        far = c[np.isin(c[:, C["dest"]], [names.index("asteroid_psyche"), names.index("asteroid_ceres")]) & (c[:, C["good"]] == 49) & (c[:, C["landed"]] >= 0)]
        for q in far[np.argsort(-(far[:, C["wait_window"]] + far[:, C["wait_room"]]), kind="stable")][:10]:
            waits.append(tag + [int(q[0]), names[int(q[C["origin"]])], names[int(q[C["dest"]])], m["countries"][int(q[C["seller"]])],
                                m["countries"][int(q[C["buyer"]])], q[C["qty"]], q[C["money"]], int(q[C["sent"]]),
                                *(int(q[C[f"board_{j}"]]) if q[C[f"board_{j}"]] >= 0 else "" for j in range(1, 6)), int(q[C["wait_window"]]),
                                int(q[C["wait_room"]]), int(q[C["expected"]]), int(q[C["landed"]]), q[C["stored"]], q[C["overflow"]]])
        r = names.index("asteroid_psyche")
        for lo, hi in ((1842, 1956), (2848, 2958)):
            if hi > T:
                continue
            s = sup[lo - 1:hi, r, 2].astype(np.float64)
            q = c[(c[:, C["dest"]] == r) & (c[:, C["good"]] == 49) & (c[:, C["landed"]] > hi) & (c[:, C["sent"]] <= hi)]
            gaps.append(tag + [f"{lo}-{hi}", s[0, S["stock"]], s[:, S["on_the_way"]].max(), s[:, S["arrived"]].sum(), s[:, S["stored"]].sum(),
                               s[:, S["overflow"]].sum(), s[:, S["need"]].sum(), s[:, S["got"]].sum(), int(s[:, S["empty_weeks"]].sum()),
                               longest(s[:, S["empty_weeks"]] > 0), float(reg[lo - 1, r, 0]), float(reg[hi - 1, r, 0]),
                               len(q), q[:, C["qty"]].sum(), q[:, C["wait_window"]].mean() if len(q) else "", q[:, C["wait_room"]].mean() if len(q) else ""])
    base = ["scenario", "ai", "seed", "arm"]
    write(a.out / "runs.csv", base + ["weeks", "hash", "commit", "money_start", "money_end", "err_money", "err_goods", "err_intake", "min_stock", "min_cash",
                                      "over_limit", "double_uid", "most_cargo", "cargo_rows", "seconds"], runs)
    write(a.out / "settlements.csv", base + ["settlement", "start"] + [f"{n}_{h}" for h in HORIZONS for n in ("fall", "fall_week", "pop")]
          + ["died_out_week", "sol_mean", "sol_1_1300", "sol_1301_2000", "sol_2001_2600", "sol_2601_3432", "sol_end", "jobs_filled_pct"], settle)
    write(a.out / "supply.csv", base + ["settlement", "good", "weeks", "needed", "received", "missing_pct", "empty_weeks", "longest_empty", "short_weeks",
                                        "arrived", "stored", "overflow", "refill_orders", "wishes_a"], supply)
    write(a.out / "cargo.csv", base + ["settlement", "good", "from_country", "to_country", "loads", "amount", "paid", "freight", "weeks_on_the_way",
                                       "weeks_waiting_window", "weeks_waiting_room", "weeks_late", "latest", "stored", "overflow", "lost_loads", "still_on_the_way"], cargo)
    write(a.out / "wishes.csv", base + ["settlement", "good", "reason", "weeks", "amount", "first_week", "last_week"], wishes)
    write(a.out / "world.csv", base + ["week", "where", "people", "sol", "basket", "employed", "employed_pct", "sales", "wages", "facility_cash", "hh_cash",
                                       "missing_essentials_pct", "gdp_all", "treasury_all", "investment_pool_all"], world)
    write(a.out / "waits.csv", base + ["cargo_id", "from", "to", "from_country", "to_country", "amount", "paid", "sent", "leg_2", "leg_3", "leg_4", "leg_5",
                                       "leg_6", "weeks_waiting_window", "weeks_waiting_room", "expected_landing", "landed", "stored", "overflow"], waits)
    write(a.out / "events.csv", base + ["settlement", "fall_pct", "steepest_week", "lost_13_weeks", "end"]
          + [f"{g}_{n}" for g in ("ice", "fuel", "propellants") for n in ("missing_pct", "missing_beside_stock_pct", "empty_weeks")]
          + ["power_low", "life_support_low", "oxygen_low", "ice_on_the_way", "ice_need_a_week", "full_store_lasts_weeks", "sol_before", "facility_cash_before", "jobs_filled_before_pct"], events)
    write(a.out / "gaps.csv", base + ["weeks", "ice_at_start", "peak_on_the_way", "arrived", "stored", "overflow", "needed", "received", "empty_weeks",
                                      "longest_empty", "people_start", "people_end", "loads_still_waiting", "amount_still_waiting", "their_weeks_waiting_window",
                                      "their_weeks_waiting_room"], gaps)


if __name__ == "__main__":
    main()
