"""Why did the ice run out at Mars, Ceres and Psyche? Reads files written by tools/cargo_table_probe.py; changes nothing.

    .venv\\Scripts\\python tools/ice_collapse_report.py FOLDER/now_*.npz

For every collapse with the ice gone: who leads the owner (the file name ends in _PLAYER_NUMBER.npz), the wait in which no cargo
from Earth can land, the store at its start, the ice already on its way when the store was empty and, for Ceres, how long its ice
plant had been without drones (the last 20% of a store is kept for life support, so the plant stops at 100 of 500).
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from cargo_table_report import ICE, collapses  # noqa: E402

DRONES, PROPELLANTS = 9, 3
# legs from Earth as (transit weeks, window period, window offset): data/scenario_2035.json
UP, MARS = (1, 1, 0), (8, 112, 12)
LEGS = {"mars_arcadia": (UP, MARS), "asteroid_ceres": (UP, MARS, (6, 67, 8)), "asteroid_psyche": (UP, MARS, (6, 72, 20))}


def lands(week: int, legs) -> int:
    for transit, period, offset in legs:
        while period > 1 and 0.5 * (1.0 - np.cos(2.0 * np.pi * (week - offset) / period)) >= 0.35:
            week += 1
        week += transit
    return week


def main() -> int:
    weeks = {k: np.array(sorted({lands(w, legs) for w in range(4000)})) for k, legs in LEGS.items()}
    n, base_runs, deep, lines, thrown = Counter(), Counter(), Counter(), [], []
    for path in map(Path, sys.argv[1:]):
        z, player = np.load(path), int(path.stem.split("_")[-2])
        names = [str(x) for x in z["regions"]]
        far = [names.index(k) for k in LEGS]
        a, w = z["arrived"][:, far].sum((0, 1)), z["wasted"][:, far].sum((0, 1))
        thrown.append([w.sum() / a.sum(), w[ICE] / a[ICE], w[PROPELLANTS] / a[PROPELLANTS]])
        for k in LEGS:
            base_runs["player" if int(z["owner"][0, names.index(k)]) == player else "AI"] += 1
        for base, week, ice_gone, _full in collapses(z, range(6, 14)):
            deep[(base, "ice" if ice_gone else "other")] += 1
            if base not in LEGS or not ice_gone:
                continue
            r = names.index(base)
            stock, first = z["stock"][:, r, ICE], max(0, week - 5)
            e = first + int(np.argmax(stock[first:week + 3] < 40))
            before, after = weeks[base][weeks[base] < e][-1], weeks[base][weeks[base] >= e][0]
            use, cap = z["ask"][max(0, e - 30):e, r, ICE].mean(), z["cap"][e, r, ICE]
            leader = "player" if int(z["owner"][week, r]) == player else "AI"
            n["collapses with the ice gone"] += 1
            n[f"owner led by {leader}"] += 1
            n["inside a wait of 5+ weeks"] += after - before >= 5
            n["even a full store was too small"] += cap < use * (after - before)
            n["2+ stores of ice on the way"] += z["flying"][e, r, ICE] >= 2 * cap
            note = ""
            if base == "asteroid_ceres":
                dry = int((z["stock"][e - 104:e, r, DRONES] <= 0.2 * z["cap"][e, r, DRONES] + 0.5).sum())
                n["Ceres"] += 1
                n["Ceres, plant without drones 30+ of the last 104 weeks"] += dry >= 30
                note = f", plant without drones {dry} of 104 weeks"
            lines.append(f"{path.stem} {base} W{e}: use {use:.0f}, store {cap:.0f}, no landing W{before}-{after}, "
                         f"store at its start {stock[before]:.0f}, on the way {z['flying'][e, r, ICE]:.0f}{note}")
    print(*lines, sep="\n")
    print("runs of Mars, Ceres and Psyche by leader of the owner:", dict(base_runs))
    print("all collapses:", {f"{b} {k}": v for (b, k), v in sorted(deep.items())})
    print("ice:", {k: int(v) for k, v in n.items()})
    print("thrown away on arrival at the three (all goods, ice, propellants):", np.round(np.mean(thrown, 0), 2).tolist())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
