"""Electricity, ice mines, tanks and Bennu's money over files of tools/ice_supply_probe.py, averaged by period. Reads only.

    .venv\\Scripts\\python tools/ice_supply_costs.py runs\\0_*.npz

Electricity is added up from the buildings (level x staff x MW a level) and set beside what the screen and the AI are shown.
docs/ice_long_run_report.md, section 10.
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

ICE = 49
PERIODS = ((0, 1000), (1000, 3000), (3000, 6000), (6000, 9000))
BASES = {"luna_shackleton": "shackleton", "luna_tranquillitatis": "tranquillit.", "neo_bennu": "bennu"}
MONEY = ("space_reactor", "life_support_plant", "radiator_array", "space_isru_plant", "space_hab_module", "radiation_shield_dome")


def one(path: str) -> dict[tuple, float]:
    from game.core.engine import SimulationCore

    st = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json").state
    z = np.load(path)
    names, keys, reg = [str(x) for x in z["regions"]], [str(x).split(".")[-1] for x in z["bldg_key"]], z["bldg_region"]
    n = len(keys)
    tier, levels, emp = st.bldg_tier[:n], z["levels"], z["employment_ratio"].astype(float)
    use = levels * emp * st.bldg_power_req_per_lvl[:n] * np.where(tier <= 2, 1.0, z["throttle"])
    cap = levels * emp * st.bldg_power_cap_per_lvl[:n]
    digs = (st.bldg_out_good_ids[:n] == ICE).any(1)
    space = [r for r in range(len(names)) if st.region_has_atmosphere[r] == 0]
    asked, made = z["ice_asked"][:, np.isin(reg, space)].sum(1), z["ice_made"][:, digs].sum(1)
    kept = made - z["ice_full_store"].sum(1)
    out: dict[tuple, float] = {}
    for a, b in PERIODS:
        w, p = slice(a, b), f"W{a}-{b}"
        for code, short in BASES.items():
            r = next((i for i, x in enumerate(names) if x == code), None)
            if r is None:
                raise SystemExit(f"{path}: no region {code}")
            here = reg == r
            mw = [use[w][:, here & (tier == t)].sum(1).mean() for t in (0, 2, 3)]
            mw[1] += float(st.region_base_power_load[r])
            out |= {("power", short, p, k): v for k, v in zip(
                ("people", "radiators", "life support", "industry", "needed", "reactors give", "shown need", "weeks shown short %"),
                (z["people"][w, r].mean(), *mw, sum(mw), cap[w][:, here & (tier == 1)].sum(1).mean(), z["local_goods"][w, r, 2, 1].mean(),
                 100 * (z["local_goods"][w, r, 2, 2] > 0.05).mean()))}
            for key in MONEY:
                i = [j for j in range(n) if here[j] and keys[j] == key]
                rev, wage, inp = (z[f"b_{k}"][w][:, i].sum(1) for k in ("revenue", "wages", "input_cost"))
                out |= {("money", f"{short} {key}", p, k): v for k, v in zip(
                    ("level", "revenue", "wages", "inputs", "left"), (levels[w][:, i].sum(1).mean(), rev.mean(), wage.mean(), inp.mean(), (rev - wage - inp).mean()))}
                if "b_cash" in z.files:
                    cash = z["b_cash"][w][:, i].sum(1)
                    out |= {("money", f"{short} {key}", p, "weeks cash only covers wages %"): 100 * (cash <= 1.05 * wage).mean()}
        out |= {("mines", "all bases", p, k): v for k, v in zip(
            ("ice dug", "thrown away at a full store", "ordered by all bases", "weeks more ordered than kept %"),
            (made[w].mean(), z["ice_full_store"][w].sum(1).mean(), asked[w].mean(), 100 * (asked[w] > kept[w]).mean()))}
        for j in np.flatnonzero(digs):
            out |= {("mines", names[reg[j]], p, "level"): levels[w, j].mean(), ("mines", names[reg[j]], p, "weeks at 4 or more %"): 100 * (levels[w, j] >= 4).mean(),
                    ("mines", names[reg[j]], p, "staffed %"): 100 * emp[w, j].mean()}
        out |= {("tanks", "all bases", p, "base-weeks over 32,000 people"): float((z["people"][w][:, space] > 32000).sum())}
    return out


def main() -> int:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    with ProcessPoolExecutor(3) as pool:
        runs = list(pool.map(one, sys.argv[1:]))
    print(f"{len(runs)} runs, averages")
    lines: dict[tuple, dict] = {}
    for part, who, period, name in runs[0]:
        vals = [r[part, who, period, name] for r in runs if (part, who, period, name) in r]
        lines.setdefault((part, who, name), {})[period] = float(np.nanmean(vals))
    print("".ljust(76) + "".join(f"W{a}-{b}".rjust(13) for a, b in PERIODS))
    for (part, who, name), by in lines.items():
        print(f"{part:6s} {who:34s}{name:35s}" + "".join(f"{v:13,.1f}" for v in by.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
