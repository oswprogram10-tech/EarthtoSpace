"""Tables from the files written by tools/cargo_table_probe.py: runs side by side, and what a full table refused per base.

    .venv\\Scripts\\python tools/cargo_table_report.py run_a.npz run_b.npz
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.core.constants import GOOD_CODE_BY_ID, STRATEGIC_MARKET_START as G0  # noqa: E402

FULL, ICE, MODULES = 1024, 2, 4  # the 2035 table; columns of water_ice (49) and spacecraft_modules (51)


def collapses(z, bases) -> list[tuple]:
    """(base, week, ice gone?, full weeks in the 60 before): more than half of over 1,000 people lost within 26 weeks."""
    out, start = [], int(z["begin"])
    for r in bases:
        p, k = z["people"][:, r], 26
        while k < len(p):
            if p[k - 26] > 1000 and p[k] < 0.5 * p[k - 26]:
                j = k - 26 + int(np.argmax(-np.diff(p[k - 26:k + 1]))) + 1
                out.append((str(z["regions"][r]), start + j, bool(z["stock"][max(0, j - 4):j + 2, r, ICE].min() < 40),
                            int((z["table"][max(0, j - 60):j] >= FULL).sum())))
                k = j + 200
            k += 1
    return out


def main() -> int:
    for path in map(Path, sys.argv[1:]):
        z = np.load(path)
        names, t = [str(x) for x in z["regions"]], z["table"]
        bases = [r for r, n in enumerate(names) if not n.startswith("earth_") or n in ("earth_leo_hub", "earth_geo_station")]
        deep = [names.index(n) for n in ("mars_arcadia", "asteroid_ceres", "asteroid_psyche")]
        gone = 100 * z["wasted"][:, deep].sum((0, 1)) / np.maximum(z["arrived"][:, deep].sum((0, 1)), 1e-9)
        short = 100 * (1 - z["got"][:, deep].sum((0, 1)) / np.maximum(z["ask"][:, deep].sum((0, 1)), 1e-9))
        print(f"== {path.stem}: weeks with {FULL}+ rows {int((t >= FULL).sum())}, peak {t.max()}, mean {t.mean():.0f} | Mars+Ceres+Psyche: "
              f"thrown away on arrival ice {gone[ICE]:.0f}% modules {gone[MODULES]:.0f}%, not received ice {short[ICE]:.1f}% modules "
              f"{short[MODULES]:.1f}% | people in space at the end {int(z['people'][-1, bases].sum())}\n   collapses (base, week, ice gone, "
              f"full weeks of the 60 before): {collapses(z, bases)}")
        d = {n: z["dep"][:, i] for i, n in enumerate(z["dep_names"])}
        refused = (d["blocked"] == 1) & (d["good"] >= G0)
        lacking = refused & (d["stock"] + d["flying"] < d["cap"])
        for r in bases:
            for g in range(z["stock"].shape[2]):
                x = refused & (d["dest"] == r) & (d["good"] == G0 + g)
                if not x.any():
                    continue
                w = np.unique(d["week"][x]).astype(int) - int(z["begin"])
                y = x & lacking
                need = [d["qty"][y & (d["week"] == k)].sum() for k in np.unique(d["week"][y])]
                use, low = z["ask"][w, r, g].mean(), z["stock"][w, r, g].min()
                print(f"   {names[r]:21s}{GOOD_CODE_BY_ID[G0 + g][6:]:19s} refused {len(w):3d} weeks, {len(need):3d} of them with stock + in flight "
                      f"below the store (median {np.median(need) if need else 0:6.0f} a week); lowest stock {low:5.0f}"
                      + (f" = {low / use:.0f} weeks of use" if use > 0 else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
