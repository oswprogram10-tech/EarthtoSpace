"""What stood behind every ice collapse of Mars, Ceres and Psyche in files of tools/ice_r2_probe.py. Measures only.

    .venv\\Scripts\\python tools/ice_r2_cases.py FOLDER/0_*.npz

One line per collapse: the ice in store at its lowest around the fall and on its way, the longest wait without a landing around it, how
full the store was when that wait began, the use a week and what a full store would last; the ice landed, stored and thrown away in the
whole run; for Ceres and Psyche the drones: weeks at the protected floor in the 104 weeks before, asked for and handed out in them; the
owner's treasury (lowest in those 104 weeks); the levels of the life support plant then and at the start.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from cargo_table_report import ICE, collapses  # noqa: E402

DRONES = 9


def cases(path: Path) -> list[dict]:
    z = np.load(path)
    treasury = z["treasury_each"] if "treasury_each" in z.files else z["treasury"]
    names, keys = [str(x) for x in z["regions"]], [str(x) for x in z["bldg_key"]]
    out = []
    for base, w, by_ice, _f in collapses(z, range(6, 14)):
        if base not in ("mars_arcadia", "asteroid_ceres", "asteroid_psyche") or not by_ice:
            continue
        r = names.index(base)
        ice, land = z["stock"][:, r, ICE], z["arrived"][:, r, ICE] > 0
        at = max(0, w - 6) + int(np.argmin(ice[max(0, w - 6):w + 2]))
        before = np.flatnonzero(land[:at + 1])
        after = np.flatnonzero(land[at + 1:])
        start = int(before[-1]) if before.size else 0
        end = at + 1 + int(after[0]) if after.size else len(ice)
        span = slice(max(0, w - 104), w)
        use = float(z["ask"][max(0, start - 10):start + 1, r, ICE].mean())
        cap = float(z["cap"][at, r, ICE])
        plant = [i for i, k in enumerate(keys) if k == "building.life_support_plant" and int(z["bldg_region"][i]) == r]
        floor = 0.2 * float(z["cap"][at, r, DRONES]) + 0.5
        whole = {k: float(z[k][:, r, ICE].sum()) for k in ("arrived", "wasted", "paid", "paid_for_wasted")}
        out.append({
            "run": path.stem, "base": base, "week": w, "ice_low": float(ice[at]), "exact0": bool(ice[at] <= 1e-9), "low_week": at,
            "on_way": float(z["flying"][at, r, ICE]), "wait_from": start, "wait_to": end, "at_wait_start": float(ice[start]),
            "use": use, "full_lasts": cap / max(use, 1e-9), "arrived": whole["arrived"], "stored": whole["arrived"] - whole["wasted"],
            "wasted": whole["wasted"], "paid": whole["paid"], "paid_for_wasted": whole["paid_for_wasted"],
            "drone_floor_weeks": int((z["stock"][span, r, DRONES] <= floor).sum()), "drone_asked": float(z["ask"][span, r, DRONES].sum()),
            "drone_got": float(z["got"][span, r, DRONES].sum()), "drones_on_way": float(z["flying"][at, r, DRONES]),
            "treasury_low": float(np.nanmin(treasury[span, int(z["owner"][at, r])])), "levels": int(z["levels"][at, plant].sum()),
            "levels_start": int(z["levels"][0, plant].sum()),
        })
    return out


if __name__ == "__main__":
    rows = [c for p in sys.argv[1:] for c in cases(Path(p))]
    if rows:
        print(",".join(rows[0]))
    for c in rows:
        print(",".join(f"{v:.2f}" if isinstance(v, float) else str(v) for v in c.values()))
