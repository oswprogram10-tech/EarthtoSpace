"""Loads that landed in a region of another country than the one it had when they left, over files of tools/ice_r2_probe.py. Reads only.

    .venv\\Scripts\\python tools/ice_r2_ownership.py runs\\*.npz [--csv rows.csv] [--before OLD=NEW ...] [--slip 40]

A table by mode, the loads themselves by --csv; the treasuries of countries founded during the game; loads that landed --slip weeks or
more after the week expected when they left (files written with --slips); and for each --before the same game in a file of the tool of
3e20e9d: is every column that file has still the same? docs/ice_r2_observation_followup_report.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

CHANGED = "region changed owner on the way"
WRONG = "region was not the buyer's when it left"
SAME = "region the buyer's throughout"


def what_became_of_it(row: dict) -> str:
    """A strategic good goes into the region's store as far as there is room, a civil good to the market of the region."""
    if row["stored"] <= 0.0 and row["wasted"] <= 0.0:
        return "market"
    return "all over the limit" if row["stored"] <= 1e-9 else "part over the limit" if row["wasted"] > 1e-9 else "stored"


def owners(z) -> list[dict]:
    names, regions = [str(n) for n in z["ownership_names"]], [str(r) for r in z["regions"]]
    out = []
    for x in z["ownership"]:
        row = dict(zip(names, x.tolist()))
        kind = SAME if row["buyer"] == row["owner_sent"] == row["owner_landed"] else CHANGED if row["buyer"] == row["owner_sent"] else WRONG
        out.append({**row, "dest": regions[int(row["dest"])], "class": kind, "became": what_became_of_it(row)})
    return out


def same_columns(old: Path, new: Path) -> tuple[int, list[str]]:
    a, b = np.load(old), np.load(new)
    # spent is wall-clock time; odd and nothing else holds the check that was wrong
    keys = [k for k in a.files if k not in ("spent", "odd")]
    return len(keys), [k for k in keys if k not in b.files or a[k].shape != b[k].shape or not np.array_equal(a[k], b[k], equal_nan=a[k].dtype.kind == "f")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--before", nargs="+", default=[])
    ap.add_argument("--slip", type=int, default=40)
    a = ap.parse_args()
    by: dict[str, Counter] = defaultdict(Counter)
    rows, late, founded = [], [], []
    for path in a.files:
        z = np.load(path)
        mode = str(z["mode"]) if "mode" in z.files else path.stem.rsplit("_", 2)[0]
        c = by[mode]
        c["files"] += 1
        c.update({f"odd: {k}": v for k, v in json.loads(str(z["odd"])).items()})
        for row in owners(z):
            rows.append({"run": path.stem, **row})
            c[row["class"]] += 1
            c[f"became: {row['became']}"] += 1
            c["settled money"] += row["money"]
        each = z["treasury_each"]
        first = int(z["treasury"].shape[1])
        for k in range(first, each.shape[1]):
            lived = np.flatnonzero(~np.isnan(each[:, k]))
            founded.append((path.stem, k, int(lived[0]) + 1, each[-1, k], np.nansum(each[-1]), z["treasury"][-1].sum()))
        if z["slips"].size:
            n = [str(x) for x in z["slips_names"]]
            s = z["slips"]
            by_weeks = s[:, n.index("landed")] - s[:, n.index("expected")]
            for i in np.flatnonzero(by_weeks >= a.slip):
                late.append((path.stem, *(s[i, n.index(k)] for k in ("cargo", "sent", "dest", "good", "qty", "expected", "landed")), by_weeks[i]))
    names = sorted({k for c in by.values() for k in c}, key=lambda k: (not k.startswith("files"), k))
    print("".ljust(52) + "".join(m.rjust(14) for m in by) + "all".rjust(14))
    for k in names:
        print(k.ljust(52) + "".join(f"{c[k]:14,.2f}" if k == "settled money" else f"{c[k]:14,d}" for c in by.values())
              + (f"{sum(c[k] for c in by.values()):14,.2f}" if k == "settled money" else f"{sum(c[k] for c in by.values()):14,d}"))
    print("\ncountries founded during the game (run, index, first week, treasury at the end; sum of all, sum of the first six)")
    for f in founded:
        print("  {} {} W{} {:,.0f}; {:,.0f}, {:,.0f}".format(*f))
    if late:
        print(f"\nloads for a store that landed {a.slip}+ weeks after the week expected when they left: {len(late)}, "
              f"{Counter(int(x[-1]) for x in late).most_common(8)} (weeks, loads)")
    if a.csv and rows:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, rows[0], lineterminator="\n")
            w.writeheader()
            w.writerows({k: f"{v:.10g}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    bad = 0
    for pair in a.before:
        old, new = map(Path, pair.split("="))
        n, differ = same_columns(old, new)
        bad += bool(differ)
        print(f"{old} -> {new}: {n} columns, " + (f"DIFFERENT: {differ}" if differ else "all the same"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
