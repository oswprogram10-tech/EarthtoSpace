"""ETS-M5B-ROUTE-INTAKE-R2: work on Earth by industry, from the weekly files (docs/raw/m5b_route_intake_r2/weekly) or the full runs.

    python tools/m5b_route_intake_r2_jobs.py DIR --out docs/raw/m5b_route_intake_r2

earth_jobs.csv: the whole of Earth every two years (104 weeks): people, jobs, employed, vacancies (the game has no state "unemployed" for them);
wages, taxes, dividends, sales and inputs over the two years, facility cash, household cash, living standard, facilities bankrupt or being built.
earth_industries.csv: the same by kind of facility for the last two years."""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

import numpy as np

FLOWS, STOCKS = ("wages", "taxes", "dividends", "sales", "inputs"), ("levels", "jobs", "employed", "cash", "bankrupt", "building_now")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    total, kinds = [], []
    for f in sorted(a.runs.glob("*.npz")):
        k = re.fullmatch(r"(\d+)\.(\w+)\.(on|off)\.(\d+)", f.stem)
        if not k:
            continue
        z = np.load(f)
        m, w, lb = json.loads(str(z["meta"])), z["work"][:, 0].astype(float), z["labour"][:, 0].astype(float)
        W, Q = {n: i for i, n in enumerate(m["WORK"])}, {n: i for i, n in enumerate(m["LABOUR"])}
        tag = [k[1], k[3], int(k[4]), k[2]]
        for t in range(8, len(w) + 1, 8):
            x, y = w[t - 8:t], lb[t - 1]
            total.append(tag + [t * 13, *(y[Q[n]] for n in ("people", "jobs", "employed", "vacancies")), 100 * y[Q["employed"]] / y[Q["people"]],
                                *(x[:, :, W[n]].sum() for n in FLOWS), x[-1, :, W["cash"]].sum(), y[Q["hh_cash"]], y[Q["sol"]], *(x[-1, :, W[n]].sum() for n in ("bankrupt", "building_now"))])
        for i, name in enumerate(m["kinds"]):
            if w[:, i, W["levels"]].max() > 0:
                kinds.append(tag + [name.partition(".")[2], *(w[-1, i, W[n]] for n in STOCKS), *(w[-8:, i, W[n]].sum() for n in FLOWS)])
    base = ["scenario", "ai", "seed", "arm"]
    for name, head, rows in (("earth_jobs.csv", ["week", "people", "jobs", "employed", "vacancies", "employed_pct", *FLOWS, "facility_cash", "household_cash", "sol", "bankrupt", "building_now"], total),
                             ("earth_industries.csv", ["industry", *STOCKS, *FLOWS], kinds)):
        with (a.out / name).open("w", newline="", encoding="utf-8") as g:
            c = csv.writer(g, lineterminator="\n")
            c.writerow(base + head)
            c.writerows([[f"{v:.6g}" if isinstance(v, float) else v for v in r] for r in rows])


if __name__ == "__main__":
    main()
