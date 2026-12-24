"""Tables of docs/ice_long_run_report.md from the runs of tools/ice_supply_probe.py. Reads only.

    .venv\\Scripts\\python tools/ice_supply_report.py run1.npz run2.npz ... [--csv out.csv]
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cargo_table_report import collapses  # noqa: E402

ICE, SPACE, SHACKLETON, TRANQ = 2, range(6, 14), 8, 9
PERIODS = ((0, 1000), (1000, 2000), (2000, 3000), (3000, 4000), (4000, 5000), (5000, 6000), (6000, 7500), (7500, 9000))


def of_kind(z, r: int, kind: str) -> list[int]:
    return [b for b in np.flatnonzero(z["bldg_region"] == r) if kind in str(z["bldg_key"][b])]


def need_mw(z, s: slice, r: int) -> float:
    """What the base's plants ask for in stage 2: MW a level (data/scenario_2035.json) x levels x staffing, x throttle for industry."""
    total = 0.0
    for kind, mw in (("radiator", 5.0), ("hab_module", 15.0), ("life_support", 20.0), ("shield_dome", 10.0), ("isru", 25.0)):
        for b in of_kind(z, r, kind):
            run = z["levels"][s, b] * z["employment_ratio"][s, b]
            total += float((mw * run * (z["throttle"][s, b] if kind == "isru" else 1.0)).mean())
    return total


def rows(path: Path) -> list[dict]:
    z = np.load(path)
    hits, out = collapses(z, list(SPACE)), []
    for a, b in PERIODS:
        s = slice(a, b)
        row = {"run": path.stem, "weeks": f"{a}-{b}"}
        for name in ("mars_arcadia", "asteroid_ceres", "asteroid_psyche", "neo_bennu", "earth_leo_hub", "earth_geo_station",
                     "luna_shackleton", "luna_tranquillitatis"):
            row[f"fall_{name}"] = " ".join(str(h[1]) for h in hits if h[0] == name and a <= h[1] < b)
        row["ice_made"] = z["ice_made"][s].sum(1).mean()
        row["ice_no_room_at_the_mine"] = z["ice_full_store"][s].sum(1).mean()
        row["ice_asked"], row["ice_got"] = z["ask"][s][:, :, ICE].sum(1).mean(), z["got"][s][:, :, ICE].sum(1).mean()
        row["earth_ports_ice_at_floor_pct"] = 100 * float((z["stock"][s][:, :6, ICE] <= 401).mean())
        for r, tag in ((SHACKLETON, "shackleton"), (TRANQ, "tranquillitatis")):
            mine, reactor = of_kind(z, r, "isru")[0], of_kind(z, r, "reactor")[0]
            row |= {f"{tag}_people": z["people"][s, r].mean(), f"{tag}_reactor_level": z["levels"][s, reactor].mean(),
                    f"{tag}_mine_level": z["levels"][s, mine].mean(), f"{tag}_mine_efficiency": z["efficiency"][s, mine].mean(),
                    f"{tag}_ice_made": z["ice_made"][s, mine].mean(), f"{tag}_mw_made": z["local_goods"][s, r, 2, 0].mean(),
                    f"{tag}_mw_needed": need_mw(z, s, r), f"{tag}_mw_demand_shown": z["local_goods"][s, r, 2, 1].mean(),
                    f"{tag}_shortfall_shown_pct": 100 * z["local_goods"][s, r, 2, 2].mean()}
        row["people_in_space"] = z["people"][s][:, 6:].sum(1).mean()
        row["people_in_space_end"] = z["people"][min(b, len(z["people"])) - 1, 6:].sum()
        row["life_support_levels"] = sum(z["levels"][s, b].mean() for r in SPACE for b in of_kind(z, r, "life_support"))
        out.append(row)
    return out


def main() -> int:
    args = sys.argv[1:]
    out = Path(args.pop(args.index("--csv") + 1)) if "--csv" in args else None
    table = [row for p in args if p != "--csv" for row in rows(Path(p))]
    if out:
        with open(out, "w", newline="\n", encoding="utf-8") as f:
            w = csv.DictWriter(f, list(table[0]), lineterminator="\n")
            w.writeheader()
            w.writerows({k: round(float(v), 3) if isinstance(v, (float, np.floating)) else v for k, v in r.items()} for r in table)
    groups: dict[str, list[dict]] = {}
    for r in table:
        groups.setdefault(r["run"].rsplit("_", 2)[0], []).append(r)
    for g, rs in groups.items():
        runs = sorted({r["run"] for r in rs})
        falls = {n: [w for r in rs for w in r[f"fall_{n}"].split()] for n in (k[5:] for k in rs[0] if k.startswith("fall_"))}
        three = [f for n in ("mars_arcadia", "asteroid_ceres", "asteroid_psyche") for f in falls[n]]
        print(f"\n=== {g}: {len(runs)} runs | Mars, Ceres, Psyche {len(three)} falls | " + ", ".join(f"{n} {' '.join(v) or '-'}" for n, v in falls.items()))
        for r in runs:
            f = [int(w) for x in rs if x["run"] == r for n in ("mars_arcadia", "asteroid_ceres", "asteroid_psyche") for w in x[f"fall_{n}"].split()]
            print(f"  {r}: first of the three {min(f) if f else 'never'}, falls {len(f)}, people in space at the end {[x for x in rs if x['run'] == r][-1]['people_in_space_end']:.0f}")
        for a, b in PERIODS:
            m = lambda k: np.mean([r[k] for r in rs if r["weeks"] == f"{a}-{b}"])  # noqa: E731
            print(f"  W{a}-{b}: ice made {m('ice_made'):.0f} (no room at the mine {m('ice_no_room_at_the_mine'):.0f}) asked {m('ice_asked'):.0f} got {m('ice_got'):.0f}, "
                  f"Earth ports at the floor {m('earth_ports_ice_at_floor_pct'):.0f}%, people {m('people_in_space'):.0f}, life support {m('life_support_levels'):.0f} | "
                  + " | ".join(f"{t[:6]}: people {m(t + '_people'):.0f} reactor {m(t + '_reactor_level'):.1f} mine eff {m(t + '_mine_efficiency'):.2f} ice {m(t + '_ice_made'):.0f} "
                               f"MW made/needed/shown {m(t + '_mw_made'):.0f}/{m(t + '_mw_needed'):.0f}/{m(t + '_mw_demand_shown'):.0f} shown short {m(t + '_shortfall_shown_pct'):.1f}%"
                               for t in ("shackleton", "tranquillitatis")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
