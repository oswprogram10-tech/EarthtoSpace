"""ETS-M5B-P1-INBOUND-AWARE-COMPARISON-R2: where do two machines first play the same game differently? A new-base game of
tools/m5b_supply_compare.py, watched week by week; the game is only read, never changed.

    trace   the state hash of every week and a digest of every field, into one .json.gz
    find    plays the same game again next to such a file, stops at the first week that differs, and writes that week, value by
            value, into a second .json.gz; and compares the launch-window cosine of every leg and week, bit by bit
    values  plays it a third time (on the first machine) up to there and prints both sides of every value that differs

    python tools/m5b_week_trace.py trace umbriel --design --weeks 9000 --mode P1 --file a.json.gz
    python tools/m5b_week_trace.py find umbriel --design --weeks 9000 --mode P1 --file a.json.gz --out b.json.gz
    python tools/m5b_week_trace.py values umbriel --design --weeks 9000 --mode P1 --file b.json.gz
"""

from __future__ import annotations

import argparse
import dataclasses
import gzip
import hashlib
import json
import platform
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import m5b_supply_compare as cmp  # noqa: E402  (sets the thread count before numpy loads)

import numpy as np  # noqa: E402
from numba import njit  # noqa: E402

from game.core.engine import SimulationCore  # noqa: E402
from game.economy.escrow import _phase_penalty_escrow  # noqa: E402


def plain(v) -> str:
    if isinstance(v, dict):
        return "{" + ", ".join(sorted(f"{k!r}: {plain(x)}" for k, x in v.items())) + "}"
    if isinstance(v, (set, frozenset)):
        return "{" + ", ".join(sorted(plain(x) for x in v)) + "}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(plain(x) for x in v) + "]"
    if isinstance(v, np.ndarray):
        return plain(v.tolist())
    return repr(v.item() if isinstance(v, np.generic) else v)


def fields(st) -> dict:
    """Every field of the state in a form that does not depend on the machine: integers as 64 bits, floats as they are."""
    out = {}
    for f in dataclasses.fields(st):
        v = getattr(st, f.name)
        if isinstance(v, np.ndarray) and v.dtype.names is None and v.dtype != object:
            out[f.name] = v.astype(np.int64) if v.dtype.kind in "iub" and v.dtype != np.uint64 else v
        elif not callable(v):
            out[f.name] = plain(v)
    return out


def digest(v) -> str:
    return hashlib.sha256(v.encode() if isinstance(v, str) else np.ascontiguousarray(v).tobytes()).hexdigest()[:12]


def game(a):
    tmp = Path(tempfile.mkdtemp(prefix="m5b_trace_"))
    trial = "off" if a.mode == "control" else {"mode": a.mode, "part_share": cmp.T.PART_SHARE, "free_slot_share": cmp.T.FREE_SLOT_SHARE}
    core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=a.seed, m5b_frontier=str(cmp.policy_file(a.design, a.weeks_factor, tmp)), m5b_supply_trial=trial)
    core.set_player_country(int(core.state.country_code_to_idx[a.owner]))
    player = cmp.Player(a.body, a.stay, a.design)
    while True:
        yield core
        if int(core.state.current_week) >= a.weeks or cmp.flow.finished(core.state, a.body):
            return
        core.enqueue_commands((cmp.others(core) if a.ai else []) + player.orders(core))
        core.step_week()


@njit
def _phases(weeks, offset, synodic):
    out = np.empty((offset.size, weeks))
    for e in range(offset.size):
        for w in range(weeks):
            out[e, w] = _phase_penalty_escrow(w, int(offset[e]), int(synodic[e]))
    return out


def phases(core, weeks):
    st = core.state
    return _phases(weeks, st.edge_window_offset.astype(np.int64), st.edge_synodic_weeks.astype(np.int64))


def write(path, x):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(x, f, separators=(",", ":"))


def read(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def whole(core) -> dict:
    return {k: v if isinstance(v, str) else [str(v.dtype), list(v.shape), np.ascontiguousarray(v).tobytes().hex()] for k, v in fields(core.state).items()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("trace", "find", "values"))
    ap.add_argument("body")
    ap.add_argument("--owner", default="USA")
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--mode", default="P1")
    ap.add_argument("--weeks", type=int, default=9000)
    ap.add_argument("--stay", type=int, default=60)
    ap.add_argument("--weeks-factor", type=float, default=1.0)
    ap.add_argument("--design", action="store_true")
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--file", type=Path, required=True)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    here = f"{platform.system()} {platform.machine()} numpy {np.__version__}"
    print(a.what, a.body, a.mode, "seed", a.seed, "on", here)
    if a.what == "trace":
        names, rows = None, []
        for core in game(a):
            f = fields(core.state)
            names = names or list(f)
            rows.append([core.get_state_hash()] + [digest(f[k]) for k in names])
        write(a.file, {"on": here, "names": names, "rows": rows, "phase": phases(core, a.weeks + 1).tobytes().hex()})
        print("weeks", len(rows) - 1, "last hash", rows[-1][0])
        return 0
    if a.what == "find":
        x, week = read(a.file), 0
        for week, core in enumerate(game(a)):
            f = fields(core.state)
            mine, row = [core.get_state_hash()] + [digest(f[k]) for k in x["names"]], x["rows"][week]
            if mine != row:
                bad = [n for n, p, q in zip(["state hash"] + x["names"], mine, row) if p != q]
                print("FIRST DIFFERENT WEEK", week, bad)
                write(a.out, {"on": here, "week": week, "bad": bad, "now": whole(core)})
                break
            old = whole(core) if week % 1 == 0 else old
        else:
            print("NO DIFFERENCE in", week, "weeks; last hash", core.get_state_hash())
            write(a.out, {"on": here, "week": -1})
        # the legs both sides have by now (the new base brings its own); its launch windows are those of the whole game
        there, now = np.frombuffer(bytes.fromhex(x["phase"])).reshape(-1, a.weeks + 1), phases(core, a.weeks + 1)
        there = there[: now.shape[0]]
        e, w = np.nonzero(there != now)
        print(f"launch-window values that differ: {e.size} of {now.size}, largest difference {np.abs(there - now).max():.3g}")
        for i, j in list(zip(e.tolist(), w.tolist()))[:4000]:
            print("PHASE", i, j, float(there[i, j]).hex(), float(now[i, j]).hex())
        return 0
    x = read(a.file)
    if x["week"] < 0:
        print("nothing to compare")
        return 0
    for week, core in enumerate(game(a)):
        if week == x["week"]:
            mine = whole(core)
            for k in x["now"]:
                p, q = x["now"][k], mine[k]
                if p == q:
                    continue
                if isinstance(p, str):
                    print("VALUE", k, "text differs")
                    continue
                u, v = (np.frombuffer(bytes.fromhex(z[2]), dtype=z[0]) for z in (p, q))
                for i in np.flatnonzero(u != v)[:40].tolist():
                    at = [int(z) for z in np.unravel_index(i, p[1])]
                    print("VALUE", k, at, x["on"].split()[0], repr(float(u[i])), here.split()[0], repr(float(v[i])))
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
