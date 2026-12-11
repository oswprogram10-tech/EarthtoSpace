"""B2-DET-01: count the real calls and inputs of the platform-dependent trig functions in the tick.

Runs with NUMBA_DISABLE_JIT=1 (set by this script before numba is imported) so the stage kernels run as Python and
the module-level trig helpers can be wrapped with counters. The numbers are call counts and input sets, not
timings. The results (state) are not used: with JIT disabled the trig values come from NumPy, which on the
measuring machine gives the same bits as the compiled path (B2-FIX-04 probe), but this run is not a hash check.

    python -I experiments/b2_det01/measure_trig_calls.py --weeks 6 --out OUT.json
"""
from __future__ import annotations

import os

os.environ["NUMBA_DISABLE_JIT"] = "1"

import argparse  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import game.core  # noqa: E402,F401
import game.core.constants as K  # noqa: E402
import game.economy.escrow as ESC  # noqa: E402
import game.economy.market as MK  # noqa: E402
import game.economy.orders as ORD  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

TARGETS = {
    "market.compute_phase_penalty": (MK, "compute_phase_penalty"),
    "market.compute_latitude_multiplier": (MK, "compute_latitude_multiplier"),
    "escrow._phase_penalty_escrow": (ESC, "_phase_penalty_escrow"),
    "orders._phase_penalty_numba": (ORD, "_phase_penalty_numba"),
    "constants.compute_latitude_multiplier_rad": (K, "compute_latitude_multiplier_rad"),
}
COUNTS: Counter = Counter()
INPUTS: dict[str, set] = defaultdict(set)
STAGE = {"name": "?"}


def wrap(label, fn):
    def w(*a):
        COUNTS[(label, STAGE["name"])] += 1
        if len(a) == 3:
            wk, off, syn = int(a[0]), int(a[1]), int(a[2])
            if syn > 1:
                INPUTS[label].add((wk, off, syn))
        else:
            INPUTS[label].add(float(a[0]))
        return fn(*a)
    return w


def install():
    originals = {}
    for label, (mod, name) in TARGETS.items():
        f = getattr(mod, name)
        f = getattr(f, "py_func", f)
        originals[label] = f
        wf = wrap(label, f)
        for m in list(sys.modules.values()):
            if getattr(m, "__name__", "").startswith("game.") and getattr(m, name, None) is getattr(mod, name):
                setattr(m, name, wf)
    import game.core.engine as eng
    for sname in [n for n in dir(eng) if n.startswith("stage")]:
        f = getattr(eng, sname)
        if callable(f):
            def mk(f=f, sname=sname):
                def g(*a, **k):
                    prev = STAGE["name"]
                    STAGE["name"] = sname
                    try:
                        return f(*a, **k)
                    finally:
                        STAGE["name"] = prev
                return g
            setattr(eng, sname, mk())
    return originals


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=6)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    install()
    out = {}
    for scen, ai in (("m1_scenario", False), ("scenario_2035", False), ("scenario_2035", True), ("scenario_1957", True)):
        COUNTS.clear()
        INPUTS.clear()
        core = SimulationCore.load_scenario(ROOT / "data" / f"{scen}.json", seed=42)
        st = core.state
        for _ in range(a.weeks):
            if ai:
                from game.ai.controller import evaluate_all_ai_countries
                STAGE["name"] = "ai"
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
            STAGE["name"] = "tick"
            core.step_week()
        per = defaultdict(dict)
        for (label, stage), n in sorted(COUNTS.items()):
            per[label][stage] = n / a.weeks
        out[f"{scen}-{'on' if ai else 'off'}"] = {
            "weeks": a.weeks, "calls_per_week_by_stage": per,
            "distinct_inputs": {k: len(v) for k, v in INPUTS.items()},
            "phase_inputs_sample": {k: sorted(v)[:12] for k, v in INPUTS.items() if v and isinstance(next(iter(v)), tuple)},
            "latitude_inputs": {k: sorted(v) for k, v in INPUTS.items() if v and not isinstance(next(iter(v)), tuple)},
        }
        print(scen, ai, json.dumps(per))
    a.out.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
