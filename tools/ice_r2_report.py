"""Tables of the ICE-R2 comparison from the files of tools/ice_r2_probe.py (MODE_PLAYER_JITTER.npz). Measures only.

    .venv\\Scripts\\python tools/ice_r2_report.py FOLDER --modes 0 I5 IR I G --csv runs.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from cargo_table_report import ICE, collapses  # noqa: E402

THREE = ("mars_arcadia", "asteroid_ceres", "asteroid_psyche")
ORBIT, MOON, BENNU = ("earth_leo_hub", "earth_geo_station"), ("luna_shackleton", "luna_tranquillitatis"), ("neo_bennu",)
DRONES, FUEL = 9, 5
LEGS = {"LEO-Mars": (6, 10), "Mars-Ceres": (10, 11), "Mars-Psyche": (10, 12), "LEO-Bennu": (6, 13)}


def spells(low: np.ndarray) -> list[int]:
    """Lengths of the runs of True."""
    edge = np.flatnonzero(np.diff(np.concatenate([[0], low.astype(np.int8), [0]])))
    return (edge[1::2] - edge[::2]).tolist()


def one(path: Path) -> dict:
    z = np.load(path)
    mode, player, jitter = path.stem.rsplit("_", 2)
    names = [str(x) for x in z["regions"]]
    at = {n: names.index(n) for n in names}
    three, space = [at[n] for n in THREE], [at[n] for n in (*ORBIT, *MOON, *THREE, *BENNU)]
    stock, ask, got = z["stock"], z["ask"], z["got"]
    out: dict = {"mode": mode, "player": player, "jitter": jitter, "hash": str(z["hash"])[:16], "weeks": len(stock)}
    c = collapses(z, range(6, 14))
    exact = lambda b, w: bool(stock[max(0, w - 4):w + 2, at[b], ICE].min() <= 1e-9)  # noqa: E731
    far = [x for x in c if x[0] in THREE]
    out |= {"three_all": len(far), "three_below40": sum(x[2] for x in far), "three_exact0": sum(exact(x[0], x[1]) for x in far),
            "three_other": sum(not x[2] for x in far), "orbit": sum(x[0] in ORBIT for x in c), "moon": sum(x[0] in MOON for x in c),
            "bennu": sum(x[0] in BENNU for x in c), **{f"collapse_{n}": sum(x[0] == n for x in c) for n in THREE}}
    out["cases"] = "; ".join(f"{b} W{w}{' ice0' if exact(b, w) else ' ice<40' if i else ''}" for b, w, i, _f in c)
    for n in THREE:
        s, r = stock[:, at[n], ICE], at[n]
        short = (ask[:, r, ICE] > 1e-6) & (got[:, r, ICE] < 0.999 * ask[:, r, ICE])
        out |= {f"{n}_weeks_below40": int((s < 40).sum()), f"{n}_weeks_exact0": int((s <= 1e-9).sum()), f"{n}_short_weeks": int(short.sum()),
                f"{n}_short_times": len(spells(short)), f"{n}_short_longest": max(spells(short), default=0),
                f"{n}_ice_mean": float(s.mean()), f"{n}_people_end": float(z["people"][-1, r]), f"{n}_wages": float(z["wages"][:, r].mean()),
                f"{n}_drone_floor_weeks": int((stock[:, r, DRONES] <= 0.2 * z["cap"][:, r, DRONES] + 0.5).sum())}
    a, w, paid, lost = (z[k][:, three].sum((0, 1)).astype(float) for k in ("arrived", "wasted", "paid", "paid_for_wasted"))
    out |= {"ice_arrived": a[ICE], "ice_stored": a[ICE] - w[ICE], "ice_wasted": w[ICE], "ice_paid": paid[ICE], "ice_paid_for_wasted": lost[ICE],
            "all_arrived": a.sum(), "all_wasted": w.sum(), "all_paid": paid.sum(), "all_paid_for_wasted": lost.sum()}
    settled = z["settled"].astype(float)
    out |= {"settled_loads": settled[:, 0].sum(), "settled_money": settled[:, 1].sum(), "lost_loads": settled[:, 2].sum(),
            "escrow_money_end": float(z["escrow_money"][-1]), "in_flight_end": int(z["table"][-1]), "rows_peak": int(z["table"].max()),
            "three_ice_in_flight_end": float(z["flying"][-1, three, ICE].sum())}
    pen = lambda e: 0.5 * (1 - np.cos(2 * np.pi * (np.arange(len(stock)) - z["edge_offset"][e]) / max(1, z["edge_synodic"][e])))  # noqa: E731
    for k, (f, t) in LEGS.items():
        e = next(i for i in range(len(z["edge_cap"])) if {int(z["edge_from"][i]), int(z["edge_to"][i])} == {f, t})
        open_ = pen(e) < 0.35
        fill = z["leg_used"][open_, e] / z["edge_cap"][e]
        out |= {f"{k}_loads": float(z["leg_loads"][:, e].sum()), f"{k}_carried": float(z["leg_used"][:, e].sum()), f"{k}_fill": float(fill.mean()),
                f"{k}_full_weeks": float((fill >= 0.9).mean()), f"{k}_queue_mean": float(z["leg_queue"][:, e].mean())}
    for label, regs in (("orbit_moon_bennu", [at[n] for n in (*ORBIT, *MOON, *BENNU)]), ("earth", list(range(6)))):
        k, g = ask[300:][:, regs].sum((0, 1)).astype(float), got[300:][:, regs].sum((0, 1)).astype(float)
        out |= {f"{label}_ice_short_pct": 100 * (1 - g[ICE] / max(k[ICE], 1e-9)), f"{label}_fuel_short_pct": 100 * (1 - g[FUEL] / max(k[FUEL], 1e-9)),
                f"{label}_arrived": float(z["arrived"][:, regs].sum())}
    k, g = ask[300:][:, three].sum((0, 1)).astype(float), got[300:][:, three].sum((0, 1)).astype(float)
    out |= {"three_ice_short_pct": 100 * (1 - g[ICE] / k[ICE]), "three_fuel_short_pct": 100 * (1 - g[FUEL] / k[FUEL])}
    keys, reg = [str(x).split(".")[-1] for x in z["bldg_key"]], z["bldg_region"]
    for key in ("life_support_plant", "space_isru_plant"):
        out[f"three_{key}_levels_end"] = int(sum(z["levels"][-1, i] for i in range(len(keys)) if keys[i] == key and reg[i] in three))
    orders = json.loads(str(z["orders"]))
    out |= {"ai_orders": len(orders), "ai_orders_three": sum(o[2] in three for o in orders), "ai_orders_space": sum(o[2] in space for o in orders)}
    r = Counter(z["refused"][:, 2].tolist())
    out |= {"g_asked": len(z["refused"]), "g_gap": r[1], "g_now": r[2], "g_cash": r[3]}
    t = z["treasury_each"] if "treasury_each" in z.files else z["treasury"]  # files of before the follow-up lack countries founded later
    out |= {"treasury_end": float(np.nansum(t[-1])), "treasury_min": float(np.nanmin(t)), "broke_country_weeks": int((t <= 1.0).sum()),
            "space_people_end": float(z["people"][-1, space].sum()), "world_people_end": float(z["people"][-1].sum()),
            "space_deaths": float(z["deaths"][:, space].sum()), "space_wages": float(z["wages"][:, space].sum(1).mean()),
            "money_drift": float(z["money"][-1] / z["money"][0] - 1), "ms_week": 1000 * float(z["spent"][20:].mean()), "odd": str(z["odd"])}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--modes", nargs="+", required=True)
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--jobs", type=int, default=2)
    a = ap.parse_args()
    files = [p for m in a.modes for p in sorted(a.folder.glob("*.npz")) if p.stem.rsplit("_", 2)[0] == m]
    with ProcessPoolExecutor(a.jobs) as pool:
        rows = list(pool.map(one, files))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, rows[0])
            w.writeheader()
            w.writerows({k: f"{v:.6g}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    by = {m: [r for r in rows if r["mode"] == m] for m in a.modes}
    print("".ljust(34) + "".join(m.rjust(11) for m in a.modes))
    print("runs (different games)".ljust(34) + "".join(f"{len(by[m])} ({len({r['hash'] for r in by[m]})})".rjust(11) for m in a.modes))
    total = {k for k in rows[0] if k.startswith(("three_all", "three_below", "three_exact", "three_other", "collapse_", "orbit", "moon", "bennu"))
             and not k.startswith("orbit_moon")} | {"lost_loads", "broke_country_weeks"}
    for k, v in rows[0].items():
        if isinstance(v, str) or k == "weeks":
            continue
        vals = [np.array([float(r[k]) for r in by[m]]) for m in a.modes]
        name = f"{k} (sum/runs)" if k in total else k
        print(name.ljust(34) + "".join((f"{x.sum():.0f}/{(x > 0).sum()}" if k in total else f"{x.mean():.4g}" if abs(x.mean()) < 1e4 else f"{x.mean():,.0f}").rjust(11)
                                       for x in vals))
    first = by[a.modes[0]]
    pair = {(r["player"], r["jitter"]): r for r in first}
    print(f"\npaired difference to {a.modes[0]} per run, mean +- standard error")
    for m in a.modes[1:]:
        line = []
        for k in ("three_all", "orbit", "bennu", "space_people_end"):
            d = np.array([float(r[k]) - float(pair[r["player"], r["jitter"]][k]) for r in by[m] if (r["player"], r["jitter"]) in pair])
            line.append(f"{k} {d.mean():+.2f} +- {d.std(ddof=1) / len(d) ** .5:.2f}" if len(d) > 1 else k)
        print(f"  {m:6s}", " | ".join(line))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
