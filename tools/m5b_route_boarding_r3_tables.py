"""ETS-M5B-ROUTE-BOARDING-R3: every candidate beside B, game by game, from the runs of tools/m5b_route_intake_r2_run.py --trace --work.

    python tools/m5b_route_boarding_r3_tables.py RUN_DIR --out docs/raw/m5b_route_boarding_r3

RUN_DIR holds ``<scenario>.<arm>.<on|off>.<seed>.npz``. Horizons: 520, 1560, 2600 weeks (10, 30, 50 years) and 3432 (2100; 2035 only).
hubs.csv     every settlement in space at every horizon: people, largest fall and died out until then, living standard, weeks of a plant without
             enough power or life support, food to fuel needed and received by power, cooling and life support, landed, stored, thrown away,
             waiting weeks, cargo later than foreseen when sent, store and facility cash at that time, money paid for cargo and its freight part
earth.csv    Earth (and all countries) at every horizon: people, employed, living standard, GDP, treasury, investment pool, facility and household
             cash, and up to then sales, inputs, wages, taxes, dividends; facilities bankrupt
pairs.csv    candidate minus B of the same scenario, AI and seed, one row per number of the two tables
less.csv     every settlement and good whose plants went short of MORE of what they needed than under B (nothing left out)
falls.csv    every settlement that lost over half its people: the good its plants missed most in the year before the steepest 13 weeks, and why:
             "store too small": it was filled to 95 % and more, and a full store does not last until the next larger landing;
             "late after waiting for room": a load on its way had waited for room on a leg and lands 4 weeks or more after the week foreseen when it was
             sent; "in the store, not bought": half and more of what was missed lay in the store; "on its way or never sent": none of these
psyche.csv   2035: ice on Psyche in every game: the most its plants needed a week (mean of 20 weeks), the pauses between two windows in which they
             needed more than a full store holds, and whether over half its people were lost
histories.csv  2035, AI on: how many of the seeds are different games at all (people of every settlement in every week so far), per rule
totals.csv   mean of the pairs, how many were better and worse, smallest and largest"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

HORIZONS, CANDIDATES = (520, 1560, 2600, 3432), ("BS", "BR")
GOODS = {47: "grain", 48: "food", 49: "ice", 50: "propellants", 51: "modules", 52: "fuel", 53: "dt_fuel", 54: "fusion_cells", 55: "helium3", 56: "drones"}
KEY = ("scenario", "ai", "seed", "arm", "weeks")
MORE_IS_WORSE = ("fall_pct", "died_out", "fell_over_25", "fell_over_50", "missing", "short_weeks", "empty_weeks", "thrown_away", "low_", "waited", "late", "bankrupt", "freight", "lost")


def runs(d: Path):
    for p in sorted(d.glob("*.npz")):
        k = re.fullmatch(r"(\d+)\.(\w+)\.(on|off)\.(\d+)", p.stem)
        if k:
            yield (k[1], k[3], int(k[4]), k[2]), np.load(p)


def write(path: Path, rows: list[dict]) -> None:
    head = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, head, lineterminator="\n")
        w.writeheader()
        w.writerows([{k: f"{v:.7g}" if isinstance(v, (float, np.floating)) else v for k, v in r.items()} for r in rows])


def fall_of(m, reg, sup, c, r, R, S, C) -> dict:
    """The steepest 13 weeks of settlement r and what its plants missed in the 52 weeks up to their end."""
    line = np.concatenate([[m["pop_start"][r]], reg[:, r, R["pop"]]])
    t = int(np.convolve(np.maximum(0.0, -np.diff(line)), np.ones(13), "valid").argmax())
    lo, hi = max(0, t - 39), t + 13
    x = sup[lo:hi, r, :10]
    miss = np.maximum(0, x[:, :, S["need"]] - x[:, :, S["got"]]).sum(axis=0)
    g = int(miss.argmax())
    out = {"steepest_week": t + 1, "people_before": int(line[t]), "people_after": int(line[t + 13]), "good": GOODS[g + 47] if miss[g] > 0 else "", "missed": miss[g],
           "missed_pct": 100 * miss[g] / max(1e-9, x[:, g, S["need"]].sum()), "missed_beside_stock_pct": 100 * x[:, g, S["missing_beside_stock"]].sum() / max(1e-9, miss[g])}
    if miss[g] <= 0:
        return out | {"why": "no plant missed anything"}
    s, cap = sup[:, r, g], float(m["stock_max"][r][g])
    short = lo + int(np.flatnonzero(x[:, g, S["need"]] - x[:, g, S["got"]] > 1e-6)[0])
    back = s[max(0, short - 104):short + 1, S["stock"]]
    top = max(0, short - 104) + int(np.flatnonzero(back >= back.max() - 1e-6)[-1])  # the last week it was that full
    use = float(s[top:short + 1, S["need"]].mean())
    big = np.flatnonzero(s[short:, S["stored"]] > 0.1 * cap)
    gap = int(big[0]) + short - top if big.size else 0
    q = c[(c[:, C["dest"]] == r) & (c[:, C["good"]] == g + 47) & (c[:, C["sent"]] <= short) & ((c[:, C["landed"]] > short) | (c[:, C["landed"]] < 0))]
    late = q[(q[:, C["wait_room"]] > 0) & (q[:, C["expected"]] >= 0) & (q[:, C["landed"]] - q[:, C["expected"]] >= 4)]
    lasts = cap / use if use > 0 else 0.0
    why = ("in the store, not bought" if out["missed_beside_stock_pct"] >= 50 else "late after waiting for room" if late[:, C["qty"]].sum() > 0.1 * cap
           else "store too small" if cap > 0 and s[top, S["stock"]] >= 0.95 * cap and (gap == 0 or lasts < gap) else "on its way or never sent")
    return out | {"first_short_week": short + 1, "fullest_week": top + 1, "fullest": s[top, S["stock"]], "store_limit": cap, "need_a_week": use, "full_store_lasts_weeks": lasts,
                  "weeks_from_fullest_to_next_larger_landing": gap or "none", "on_the_way_then": q[:, C["qty"]].sum(), "of_it_late_after_waiting_for_room": late[:, C["qty"]].sum(), "why": why}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    hubs, earth, short, falls, psyche, seen = [], [], {}, [], [], defaultdict(dict)
    for (scenario, ai, seed, arm), z in runs(a.runs):
        m = json.loads(str(z["meta"]))
        W, reg, sup, cty, c = m["window"], z["reg"].astype(np.float64), z["sup"].astype(np.float64), z["cty"].astype(np.float64), z["cargo"].astype(np.float64)
        R, S, C = ({n: i for i, n in enumerate(m[x])} for x in ("REG", "SUP", "CARGO"))
        space, T = np.array(m["space"], bool), reg.shape[0]
        if scenario == "2035":
            r = m["regions"].index("asteroid_psyche")
            line, x = np.concatenate([[m["pop_start"][r]], reg[:, r, R["pop"]]]), sup[:, r, 2]
            big = np.flatnonzero(x[:, S["stored"]] > 100)
            pauses = [(int(i), int(j)) for i, j in zip(big, big[1:]) if j - i > 40]
            use, cap = [float(x[i:j, S["need"]].sum()) for i, j in pauses], float(m["stock_max"][r][2])
            psyche.append(dict(zip(KEY, (scenario, ai, seed, arm, T))) | {
                "most_people": int(line.max()), "people_at_the_end": int(line[-1]), "most_needed_a_week": float(np.convolve(x[:, S["need"]], np.ones(20) / 20, "valid").max()),
                "first_week_need_40": int(np.flatnonzero(x[:, S["need"]] >= 40)[0]) + 1 if (x[:, S["need"]] >= 40).any() else "", "store_limit": cap, "pauses": len(pauses),
                "middle_pause_weeks": float(np.median([j - i for i, j in pauses])) if pauses else "", "pauses_needing_more_than_a_full_store": sum(u > cap for u in use),
                "most_needed_in_a_pause": max(use, default=0.0), "fell_over_50": int((1 - line / np.maximum(1, np.maximum.accumulate(line))).max() > 0.5)})
            if ai == "on":
                seen[arm][seed] = z["reg"][:, space, R["pop"]]
        for r in np.flatnonzero(space) if W == 1 else ():
            line = np.concatenate([[m["pop_start"][r]], reg[:, r, R["pop"]]])
            if line.max() > 0 and (1 - line / np.maximum(1, np.maximum.accumulate(line))).max() > 0.5:
                falls.append(dict(zip(KEY, (scenario, ai, seed, arm, T))) | {"settlement": m["regions"][r]} | fall_of(m, reg, sup, c, r, R, S, C))
        for h in HORIZONS:
            t = h // W
            if t > T:
                continue
            tag = dict(zip(KEY, (scenario, ai, seed, arm, h)))
            for r in np.flatnonzero(space):
                pop, start = reg[:t, r, R["pop"]], float(m["pop_start"][r])
                line = np.concatenate([[start], pop])
                if line.max() <= 0:
                    continue
                fall = 100 * float((1 - line / np.maximum(1, np.maximum.accumulate(line))).max())
                lived = pop > 0
                need, got = sup[:t, r, :10, S["need"]].sum(axis=0), sup[:t, r, :10, S["got"]].sum(axis=0)
                row = tag | {"settlement": m["regions"][r], "people_start": int(start), "people": int(pop[-1]), "fall_pct": fall, "died_out": int(not lived.all() and start > 0),
                             "fell_over_25": int(fall > 25), "fell_over_50": int(fall > 50), "sol": float((reg[:t, r, R["sol"]] * pop).sum() / max(1, pop.sum())),
                             "low_life_support_weeks": W * int((lived & (reg[:t, r, R["life_support"]] < 0.999)).sum()),
                             "low_plant_weeks": W * int((lived & (reg[:t, r, R["plant_efficiency"]] < 0.999)).sum()),
                             "missing_all_pct": 100 * float(1 - got.sum() / need.sum()) if need.sum() > 0 else 0.0,
                             "facility_cash": reg[t - 1, r, R["f_cash"]], "employed": reg[t - 1, r, R["employed"]]}
                q = c[(c[:, C["dest"]] == r) & (c[:, C["sent"]] < h) & (c[:, C["good"]] <= 56)]
                done = q[(q[:, C["landed"]] >= 0) & (q[:, C["landed"]] < h)]
                late = np.where(done[:, C["expected"]] >= 0, done[:, C["landed"]] - done[:, C["expected"]], 0.0)
                kg = max(1e-9, done[:, C["qty"]].sum())
                row |= {"landed": done[:, C["qty"]].sum(), "stored": done[:, C["stored"]].sum(), "thrown_away": done[:, C["overflow"]].sum(), "paid": q[:, C["money"]].sum(),
                        "freight": q[:, C["money"]].sum() - q[:, C["goods_value"]].sum(), "loads_lost": int(done[:, C["lost"]].sum()),
                        "weeks_waited_for_room": float((done[:, C["wait_room"]] * done[:, C["qty"]]).sum() / kg),
                        "weeks_waited_for_window": float((done[:, C["wait_window"]] * done[:, C["qty"]]).sum() / kg),
                        "loads_late_4_weeks": int((late >= 4).sum()), "amount_late_4_weeks": done[late >= 4, C["qty"]].sum(), "latest_weeks_late": float(late.max(initial=0))}
                for g in range(10):
                    if need[g] <= 0 and sup[:t, r, g, S["arrived"]].sum() <= 0:
                        continue
                    n = GOODS[g + 47]
                    row |= {f"{n}_needed": need[g], f"{n}_missing": need[g] - got[g], f"{n}_store": sup[t - 1, r, g, S["stock"]], f"{n}_empty_weeks": int(sup[:t, r, g, S["empty_weeks"]].sum())}
                    short[scenario, ai, seed, arm, h, m["regions"][r], n] = (need[g], got[g], int(sup[:t, r, g, S["short_weeks"]].sum()), int(pop[-1]))
                hubs.append(row)
            g = reg[:t][:, ~space]
            pop = g[:, :, R["pop"]]
            earth.append(tag | {"people": pop[-1].sum(), "employed": g[-1, :, R["employed"]].sum(), "jobs": g[-1, :, R["jobs"]].sum(),
                                "employed_mean": g[:, :, R["employed"]].sum(axis=1).mean(), "sol": float((g[:, :, R["sol"]] * pop).sum() / max(1, pop.sum())),
                                "sol_now": float((g[-1, :, R["sol"]] * pop[-1]).sum() / max(1, pop[-1].sum())), "gdp_all": cty[max(0, t - 52 // W):t, :, 2].mean(axis=0).sum(),
                                "gdp_all_mean": cty[:t, :, 2].sum(axis=1).mean(), "treasury_all": cty[t - 1, :, 0].sum(), "investment_pool_all": cty[t - 1, :, 1].sum(),
                                "facility_cash": g[-1, :, R["f_cash"]].sum(), "household_cash": g[-1, :, R["hh_cash"]].sum(), "bankrupt_now": g[-1, :, R["f_bankrupt"]].sum(),
                                **{n: g[:, :, R[f"f_{k}"]].sum() for n, k in (("sales", "sales"), ("inputs", "inputs"), ("wages", "wages"), ("taxes", "tax"), ("dividends", "dividend"))}})
    histories = [{"arm": arm, "seeds": len(v), **{f"different_until_{w}": len({x[:w].tobytes() for x in v.values()}) for w in (520, 1040, 1560, 2080, 2600, 3432)}} for arm, v in seen.items()]
    pairs = []
    for name, rows in (("hub", hubs), ("earth", earth)):
        base = {(r["scenario"], r["ai"], r["seed"], r["weeks"], r.get("settlement", "earth")): r for r in rows if r["arm"] == "B"}
        for r in rows:
            b = base.get((r["scenario"], r["ai"], r["seed"], r["weeks"], r.get("settlement", "earth")))
            if r["arm"] not in CANDIDATES or b is None:
                continue
            for k in dict.fromkeys([*b, *r]):
                if k in (*KEY, "settlement", "people_start"):
                    continue
                x, y = float(b.get(k, 0) or 0), float(r.get(k, 0) or 0)
                pairs.append({n: r[n] for n in KEY} | {"where": r.get("settlement", "earth"), "number": k, "B": x, "candidate": y, "difference": y - x})
    less = []
    for k, (need, got, weeks, people) in sorted(short.items()):
        b = short.get((*k[:3], "B", *k[4:]), (0.0, 0.0, 0, 0))
        if k[3] in CANDIDATES and (need - got) - (b[0] - b[1]) > 1e-6 * max(1.0, need):
            less.append(dict(zip((*KEY, "settlement", "good"), k)) | {"needed_B": b[0], "needed": need, "missing_B": b[0] - b[1], "missing": need - got,
                                                                     "missing_pct_B": 100 * (1 - b[1] / b[0]) if b[0] else 0.0, "missing_pct": 100 * (1 - got / need) if need else 0.0,
                                                                     "short_weeks_B": b[2], "short_weeks": weeks, "people_B": b[3], "people": people})
    group = defaultdict(list)
    for r in pairs:
        for where in (r["where"], *(("space",) if r["where"] != "earth" else ())):
            group[r["scenario"], r["ai"], r["arm"], r["weeks"], where, r["number"]].append((r["B"], r["candidate"]))
    totals = []
    for k, v in sorted(group.items()):
        b, x = np.array(v).T
        d, bad = x - b, any(w in k[5] for w in MORE_IS_WORSE)
        eps = 1e-9 * np.maximum(1, np.abs(b))
        totals.append(dict(zip(("scenario", "ai", "arm", "weeks", "where", "number"), k)) | {
            "pairs": len(d), "B": b.mean(), "candidate": x.mean(), "difference": d.mean(), "more_is": "worse" if bad else "not judged",
            "pairs_more": int((d > eps).sum()), "pairs_less": int((d < -eps).sum()), "pairs_equal": int((np.abs(d) <= eps).sum()), "smallest": d.min(), "largest": d.max()})
    for n, rows in (("hubs", hubs), ("earth", earth), ("pairs", pairs), ("less", less), ("falls", falls), ("psyche", psyche), ("histories", histories), ("totals", totals)):
        write(a.out / f"{n}.csv", rows)
        print(n, len(rows))


if __name__ == "__main__":
    main()
