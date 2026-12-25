"""ETS-M5B-ROUTE-INTAKE-R2: does this computer give the same cosine for every launch-window angle the game can ask for?

    python tools/m5b_route_intake_r2_cos.py --out here.npz                                   write this computer's answers
    python tools/m5b_route_intake_r2_cos.py --compare docs/raw/m5b_route_intake_r2/cos_linux.npz    compare with Linux, name the angles

The freight of a route contains 0.5 * (1 - cos(2 pi (week - offset) / period)). The cosine comes from the system's mathematics library;
where the true value lies almost exactly between two numbers, two libraries may round differently. One such last bit changes the money
written on a cargo and with it the state hash. Asked here: the game's own compiled functions and Python's ``math.cos``, for every
window of 1957 and 2035 and weeks 0..3699 (1836 has no windows). Reads only."""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WEEKS = 3700


def answers() -> dict:
    from numba import njit

    from game.core.engine import SimulationCore
    from game.economy.escrow import _phase_penalty_escrow
    from game.economy.market import compute_phase_penalty

    @njit(fastmath=False)
    def compiled(week, offset, period):
        return np.cos(2.0 * np.pi * float(week - offset) / float(period))

    windows = set()
    for name in ("scenario_1957", "scenario_2035"):
        s = SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42).state
        windows |= {(int(p), int(o)) for p, o in zip(s.edge_synodic_weeks, s.edge_window_offset) if p > 1}
    rows = np.array([(p, o, w) for p, o in sorted(windows) for w in range(WEEKS)], dtype=np.int64)
    f = {"compiled_cos": compiled, "market": compute_phase_penalty, "escrow": _phase_penalty_escrow}
    out = {n: np.array([(g(int(w), int(o), int(p))) for p, o, w in rows], dtype=np.float64) for n, g in f.items()}
    out["python_cos"] = np.array([math.cos(2.0 * math.pi * float(w - o) / float(p)) for p, o, w in rows])
    return {"rows": rows, **out, "meta": json.dumps({"platform": platform.platform(), "python": platform.python_version(), "numpy": np.__version__})}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out")
    p.add_argument("--compare")
    a = p.parse_args()
    here = answers()
    if a.out:
        np.savez_compressed(a.out, **here)
    if not a.compare:
        print(here["meta"], len(here["rows"]), "angles")
        return 0
    there, bad = np.load(a.compare), 0
    print("here ", here["meta"])
    print("there", str(there["meta"]))
    if not np.array_equal(there["rows"], here["rows"]):
        raise SystemExit("not the same list of angles: compare the same checkout")
    for name in ("compiled_cos", "market", "escrow", "python_cos"):
        d = np.flatnonzero(here[name].view(np.uint64) != there[name].view(np.uint64))
        bad += d.size
        print(f"{name}: {d.size} of {len(here['rows'])} differ")
        for i in d[:40]:
            period, offset, week = here["rows"][i]
            print(f"   period {period} offset {offset} week {week}: here {float(here[name][i]).hex()} there {float(there[name][i]).hex()}")
    return int(bad > 0)


if __name__ == "__main__":
    raise SystemExit(main())
