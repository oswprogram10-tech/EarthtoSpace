"""Loads that landed in a region of another country than the one it had when they left, over files of tools/ice_r2_probe.py. Reads only.

    .venv\\Scripts\\python tools/ice_r2_ownership.py runs\\*.npz [--csv rows.csv] [--ids-csv ids.csv] [--before OLD=NEW ...] [--slip 40]

A table by mode, the loads themselves by --csv (named by the five names of ``whose_region``, the same ones the probe counts by);
the treasuries of countries founded during the game; loads that landed --slip weeks or
more after the week expected when they left (files written with --slips); and for each --before the same game in a file of the tool of
3e20e9d: is every column that file has still the same? docs/ice_r2_observation_followup_report.md, and for the names and the two
numberings of goods docs/ice_r2_observation_r2_report.md.

``good`` is not the same number in the two lists of a file. In ``ownership`` (and in --csv) it is the game's good id, 47 to 56 for a
strategic good: ice is 49. In ``slips`` it is the row of the store, the good id - 47: ice is 2. --ids-csv lays the two next to each other
under names of their own, load by load, and says whether they mean the same good.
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

from game.core.constants import GOOD_CODE_BY_ID, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START  # noqa: E402

CHANGED = "region changed owner on the way"
WRONG = "region was not the buyer's when it left"
SAME = "region the buyer's throughout"
UNKNOWN = "owner when it left unknown"
NO_COUNTRY = "buyer is no country"
KINDS = (SAME, CHANGED, WRONG, UNKNOWN, NO_COUNTRY)

# what the numbers in the lists of tools/ice_r2_probe.py are; written into every file it makes (``ids``)
REGION, GAME_GOOD = "region index (see regions)", f"game good id ({STRATEGIC_MARKET_START}..{STRATEGIC_MARKET_END - 1} strategic, others civil)"
IDS = {
    "ownership": {"cargo": "cargo number of the game", "dest": REGION, "good": GAME_GOOD, "buyer": "country index, -1 the buyer is no country",
                  "sent": "week, -1 the load left before it was watched",
                  "owner_sent": "country index, -1 nobody's region; with sent = -1 it is unknown", "owner_landed": "country index, -1 nobody's region"},
    "slips": {"cargo": "cargo number of the game", "dest": REGION, "good": f"store index (game good id - {STRATEGIC_MARKET_START})"},
    "dep": {"orig": REGION, "dest": REGION, "good": GAME_GOOD, "buyer": "index of the buying entity, without its type"},
}


def whose_region(buyer: int, owner_sent: int | None, owner_landed: int) -> str:
    """Names what the two owners say about one landed load. None: the load left before it was watched."""
    if buyer < 0:
        return NO_COUNTRY
    if owner_sent is None:
        return UNKNOWN
    if owner_sent != buyer:
        return WRONG
    return SAME if owner_landed == buyer else CHANGED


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
        # only the week tells a load nobody saw leave: owner_sent is -1 for it, but also for a region that was nobody's
        kind = whose_region(int(row["buyer"]), None if row["sent"] < 0 else int(row["owner_sent"]), int(row["owner_landed"]))
        out.append({**row, "dest": regions[int(row["dest"])], "class": kind, "became": what_became_of_it(row)})
    return out


def not_as_counted(rows: list[dict], odd: dict) -> list[str]:
    """The probe counted the same loads when they landed: every name but SAME must have as many rows."""
    have = Counter(r["class"] for r in rows)
    return [f"{k}: {have[k]} rows, {odd.get(k, 0)} counted" for k in KINDS if k != SAME and have[k] != odd.get(k, 0)]


def goods_side_by_side(z, rows: list[dict]) -> list[dict]:
    """Each load of ``ownership`` with its line of ``slips``, both numberings under names that say which one it is."""
    n = [str(x) for x in z["slips_names"]]
    slips = {int(s[n.index("cargo")]): dict(zip(n, s.tolist())) for s in z["slips"]}
    regions, out = [str(r) for r in z["regions"]], []
    for r in rows:
        good, s = int(r["good"]), slips.get(int(r["cargo"]))
        line = {"cargo": int(r["cargo"]), "dest": r["dest"], "good_name": GOOD_CODE_BY_ID[good], "ownership_game_good_id": good,
                "slips_store_index": "", "slips_as_game_good_id": "", "sent": int(r["sent"]), "expected": "", "landed": int(r["landed"])}
        if s is not None:
            store = int(s["good"])
            same = store + STRATEGIC_MARKET_START == good and regions[int(s["dest"])] == r["dest"] and all(s[k] == r[k] for k in ("sent", "landed", "qty"))
            line |= {"slips_store_index": store, "slips_as_game_good_id": store + STRATEGIC_MARKET_START, "expected": int(s["expected"])}
            line["compared"] = "same load, same good" if same else "DIFFERENT"
        elif not STRATEGIC_MARKET_START <= good < STRATEGIC_MARKET_END:
            line["compared"] = "not in slips: civil good, no store"
        elif r["sent"] < 0:
            line["compared"] = "not in slips: left before it was watched"
        else:
            line["compared"] = "not in slips: landing not asked"
        out.append(line)
    return out


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows({k: f"{v:.10g}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)


def same_columns(old: Path, new: Path) -> tuple[int, list[str]]:
    a, b = np.load(old), np.load(new)
    # spent is wall-clock time; odd and nothing else holds the check that was wrong
    keys = [k for k in a.files if k not in ("spent", "odd")]
    return len(keys), [k for k in keys if k not in b.files or a[k].shape != b[k].shape or not np.array_equal(a[k], b[k], equal_nan=a[k].dtype.kind == "f")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--ids-csv", type=Path)
    ap.add_argument("--before", nargs="+", default=[])
    ap.add_argument("--slip", type=int, default=40)
    a = ap.parse_args()
    by: dict[str, Counter] = defaultdict(Counter)
    rows, late, founded, goods, bad = [], [], [], [], 0
    for path in a.files:
        z = np.load(path)
        mode = str(z["mode"]) if "mode" in z.files else path.stem.rsplit("_", 2)[0]
        c = by[mode]
        c["files"] += 1
        odd, mine = json.loads(str(z["odd"])), owners(z)
        c.update({f"odd: {k}": v for k, v in odd.items()})
        for wrong in not_as_counted(mine, odd):
            print(f"{path}: NOT AS COUNTED: {wrong}")
            bad += 1
        goods += [{"run": path.stem, **g} for g in goods_side_by_side(z, mine)]
        for row in mine:
            rows.append({"run": path.stem, **row})
            c[row["class"]] += 1
            c[f"became: {row['became']}"] += 1
            c["settled money"] += row["money"]
        each = z["treasury_each"]
        first = int(z["treasury"].shape[1])
        for k in range(first, each.shape[1]):
            lived = np.flatnonzero(~np.isnan(each[:, k]))
            founded.append((path.stem, k, int(z["begin"]) + int(lived[0]) + 1, each[-1, k], np.nansum(each[-1]), z["treasury"][-1].sum()))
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
    if goods:
        print(f"\nthe good of a load in ownership (game good id) and in slips (store index): {dict(Counter(g['compared'] for g in goods))}")
        bad += sum(g["compared"] == "DIFFERENT" for g in goods)
    if a.csv and rows:
        write_csv(a.csv, rows)
    if a.ids_csv and goods:
        write_csv(a.ids_csv, goods)
    for pair in a.before:
        old, new = map(Path, pair.split("="))
        n, differ = same_columns(old, new)
        bad += bool(differ)
        print(f"{old} -> {new}: {n} columns, " + (f"DIFFERENT: {differ}" if differ else "all the same"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
