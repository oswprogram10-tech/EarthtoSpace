"""Summary of docs/ice_long_run_report.md: one line per run of tools/ice_supply_probe.py and one per variant. Reads only.

    .venv\\Scripts\\python tools/ice_supply_causes.py out.csv run1.npz run2.npz ...

A fall is that of tools/cargo_table_report.py (collapses). For each it looks at the weeks from the first oxygen shortage on:
  no ice             the life-support plant went without ice and the store was empty
  could not buy      it went without although the store had ice: the plant had no money left after setting its wages aside
  power or heat      it had ice and stood still
"over 32,000" counts bases whose people drink more than 80% of the 40,000 tank a week: for the AI they are in crisis for good.
"""

from __future__ import annotations

import csv
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cargo_table_report import collapses  # noqa: E402

ICE, NUCLEAR_FUEL, OXYGEN = 2, 5, 0
GROUPS = {"three": (10, 11, 12), "moon": (8, 9), "orbit": (6, 7), "bennu": (13,)}


def cause(z, b: int, r: int, w: int) -> str:
    a = max(0, w - 60)
    short = np.flatnonzero(z["local_goods"][a:w + 1, r, OXYGEN, 2] > 0.02)
    q = slice(max(0, a + int(short[0]) - 2), w + 1) if short.size else slice(max(0, w - 2), w + 1)
    starved = z["min_input_ratio"][q, b] < 0.5
    if starved.any():
        return "no ice" if (z["stock"][q, r, ICE][starved] <= 1).mean() >= 0.5 else "could not buy"
    return "power or heat" if z["efficiency"][q, b].min() < 0.5 else "other"


def broke_after_wages(z, r: int, w: int) -> bool:
    """Within 14 weeks before the fall the reactor or life support went without fuel or ice that lay in the store, its cash no more than its wages."""
    q = slice(max(0, w - 14), w + 1)
    for b in np.flatnonzero(z["bldg_region"] == r):
        for kind, good in (("reactor", NUCLEAR_FUEL), ("life_support", ICE)):
            if kind in str(z["bldg_key"][b]) and (
                    (z["min_input_ratio"][q, b] < 0.5) & (z["stock"][q, r, good] > 20) & (z["b_cash"][q, b] <= 1.15 * z["b_wages"][q, b])
                    & (z["b_wages"][q, b] > 0) & (z["throttle"][q, b] > 0) & (z["is_bankrupt"][q, b] == 0)).any():
                return True
    return False


def main() -> int:
    rows = []
    for path in map(Path, sys.argv[2:]):
        f = np.load(path)
        z = {k: f[k] for k in f.files if k not in ("dep", "arr", "professions", "b_revenue", "b_input_cost")}
        names = [str(x) for x in z["regions"]]
        plant = {int(z["bldg_region"][b]): b for b, k in enumerate(z["bldg_key"]) if "life_support" in str(k)}
        falls = [(names.index(n), w) for n, w, _, _ in collapses(z, range(6, 14))]
        why = Counter(cause(z, plant[r], r, w) for r, w in falls)
        variant, player, jitter = path.stem.rsplit("_", 2)
        row = {"variant": variant, "player": player, "jitter": jitter}
        for g, rs in GROUPS.items():
            row[g] = sum(r in rs for r, _ in falls)
        row["before_w6000"] = sum(r != 13 and w < 6000 for r, w in falls)
        row["first_of_three"] = min((w for r, w in falls if r in GROUPS["three"]), default="")
        row |= {k: why[k] for k in ("no ice", "could not buy", "power or heat", "other")}
        row["bennu_broke_after_wages"] = sum(broke_after_wages(z, r, w) for r, w in falls if r == 13) if "b_cash" in z else ""  # older runs lack it
        row["over_32000"] = int((z["people"][:, 6:14].max(0) > 32000).sum())
        for w in (3000, 6000, 9000):
            row[f"people_w{w}"] = int(z["people"][w - 1, 6:].sum())
        row["bases_alive_w9000"] = int((z["people"][8999, 6:14] >= 1000).sum())
        row["cargo_rows_last_1000w"], row["ms_a_week_last_1000w"] = int(z["table"][-1000:].mean()), round(1000 * float(z["spent"][-1000:].mean()), 1)
        rows.append(row)
    rows.sort(key=lambda r: (r["variant"], r["player"], r["jitter"]))
    with open(sys.argv[1], "w", newline="\n", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    add = ("three", "moon", "orbit", "bennu", "before_w6000", "no ice", "could not buy", "power or heat", "other", "over_32000")
    mean = ("people_w3000", "people_w6000", "people_w9000", "bases_alive_w9000")
    for v in dict.fromkeys(r["variant"] for r in rows):
        rs = [r for r in rows if r["variant"] == v]
        print(f"{v} ({len(rs)} runs): " + ", ".join(f"{k} {sum(r[k] for r in rs)}" for k in add) + " | mean "
              + ", ".join(f"{k} {np.mean([r[k] for r in rs]):.1f}" for k in mean) + f" | runs with a fall of the three {sum(r['three'] > 0 for r in rs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
