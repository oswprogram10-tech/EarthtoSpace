"""M4-5 relief re-judgment timing (ETS-M45-CIVIL-CLOSEOUT-R2, measurement only: changes nothing in the game).

Plays the 1836 scenario with the relief pilot on, Prussia as the player and every other country run by the AI,
places one relief order for Posen, then times one chosen week's ``step_week`` (engine only, no window) with and
without the order. It also counts the 30-week projections the supply check ran that week (``_project`` calls and
projected weeks), and with ``--profile`` prints the cumulative time per engine stage inside them.

Default case = the Windows review's: order 3,000 / 1,000 at week 8, week 11 timed (the order is waiting).

    python tools/m45_rejudge_timing.py
    python tools/m45_rejudge_timing.py --repeat 3 --profile
    python tools/m45_rejudge_timing.py --repeat 1 --breakdown   (R5: plain timers, see below)

``--breakdown`` (ETS-M45-CIVIL-CLOSEOUT-R5-PERF) splits the timed week with plain timers (no profiler, whose own cost
inflates Python-heavy steps such as copying): the copies of the week-start state the projections start from, the
projected weekly ticks, and the rest; and it lists every projection with the quantity under test, where it stopped
and a hash of its result arrays, counting the projections whose results are exactly identical (a repeated
computation that could be shared).

Run it alone on an idle machine: other processes sharing the CPU inflate every number.
"""
from __future__ import annotations

import argparse
import cProfile
import io
import os
import pstats
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import PlaceReliefOrderCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.economy import relief_pilot as R  # noqa: E402

COUNT = {"project": 0, "weeks": 0}
_ORIG_PROJECT = R._project
BREAK = {"on": False, "copy": 0.0, "step": 0.0, "trials": []}


def _counting_project(*a, **k):
    t = time.perf_counter()
    run = _ORIG_PROJECT(*a, **k)
    ms = (time.perf_counter() - t) * 1000.0
    COUNT["project"] += 1
    stop = int(run[6])
    COUNT["weeks"] += R.PROTECT_HORIZON_WEEKS if stop < 0 else stop + 1
    if BREAK["on"]:
        import hashlib

        import numpy as np

        h = hashlib.sha256(b"".join(np.ascontiguousarray(x).tobytes() for x in run[:4])
                           + np.ascontiguousarray(run[5]).tobytes() + repr((run[4], stop)).encode()).hexdigest()[:12]
        BREAK["trials"].append((float(a[2]), stop, h, ms))
    return run


def _install_breakdown() -> None:
    """Plain timers around the two parts of a projection that the decision does not need to repeat for nothing:
    the copy of the week-start state and the projected weekly ticks."""
    import copy as _copy

    import game.core.engine as _engine

    orig_deepcopy = R.copy.deepcopy

    class _Copy:
        def __getattr__(self, name):
            return getattr(_copy, name)

        @staticmethod
        def deepcopy(x, memo=None):
            if memo is None and type(x).__name__ == "SimState":
                t = time.perf_counter()
                out = orig_deepcopy(x)
                BREAK["copy"] += time.perf_counter() - t
                return out
            return orig_deepcopy(x, memo)

    R.copy = _Copy()
    orig_step = _engine.SimulationCore.step_week

    def step_week(self, *a, **k):
        if not R._projecting(self.state):
            return orig_step(self, *a, **k)
        t = time.perf_counter()
        out = orig_step(self, *a, **k)
        BREAK["step"] += time.perf_counter() - t
        return out

    _engine.SimulationCore.step_week = step_week


def one(qty: float, rate: float, order_week: int, timed_week: int, with_order: bool, profile: bool) -> None:
    core = SimulationCore.load_scenario("data/scenario_1836.json", relief_pilot=True)
    st = core.state
    pru = list(st.country_idx_to_code).index("PRU")
    core.set_player_country(pru)
    posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
    others = [c for c in range(st.country_id.shape[0]) if c != pru]

    def ai() -> None:
        cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
        if cmds:
            core.enqueue_commands(cmds)

    for w in range(timed_week):
        if with_order and w == order_week:
            core.enqueue_commands([PlaceReliefOrderCommand(pru, posen, qty, rate)])
        ai()
        core.step_week()
    ai()
    COUNT.update(project=0, weeks=0)
    BREAK.update(copy=0.0, step=0.0, trials=[])
    prof = cProfile.Profile() if profile else None
    t = time.perf_counter()
    if prof:
        prof.enable()
    core.step_week()
    if prof:
        prof.disable()
    ms = (time.perf_counter() - t) * 1000.0
    why = "-"
    if with_order and st.m45_relief.get("orders"):
        why = st.m45_relief["orders"][0]["last_dispatch"].get("why", "-")
    label = f"order {qty:g}/{rate:g}@W{order_week}" if with_order else "no order"
    print(f"{label:24s} W{timed_week} step_week {ms:8.0f} ms  projections {COUNT['project']}"
          f"  projected weeks {COUNT['weeks']}  dispatch {why}")
    if BREAK["on"] and with_order:
        rest = ms - BREAK["copy"] * 1000.0 - BREAK["step"] * 1000.0
        print(f"    breakdown: state copies (week start + one per projection) {BREAK['copy'] * 1000:.0f} ms,"
              f" projected weekly ticks {BREAK['step'] * 1000:.0f} ms, rest {rest:.0f} ms")
        hs = [t[2] for t in BREAK["trials"]]
        for q, stop, h, t_ms in BREAK["trials"]:
            print(f"      projection qty {q:8.0f}  stop {'-' if stop < 0 else stop:>3}  result {h}  {t_ms:6.0f} ms")
        print(f"    projections with exactly identical results: {len(hs) - len(set(hs))}")
    if prof:
        s = io.StringIO()
        stats = pstats.Stats(prof, stream=s)
        stats.sort_stats("cumulative").print_stats(r"stage\d|_project|deepcopy|protect_allowance")
        print(s.getvalue())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--qty", type=float, default=3000.0)
    ap.add_argument("--rate", type=float, default=1000.0)
    ap.add_argument("--order-week", type=int, default=8)
    ap.add_argument("--week", type=int, default=11, help="week whose step_week is timed")
    ap.add_argument("--repeat", type=int, default=2, help="timed games with the order (a new game each)")
    ap.add_argument("--profile", action="store_true", help="per-stage cumulative time of the last ordered game")
    ap.add_argument("--breakdown", action="store_true",
                    help="plain-timer split (state copies, projected ticks, rest) and identical-result check")
    a = ap.parse_args()
    R._project = _counting_project
    if a.breakdown:
        BREAK["on"] = True
        _install_breakdown()
    one(a.qty, a.rate, a.order_week, a.week, False, False)
    for i in range(a.repeat):
        one(a.qty, a.rate, a.order_week, a.week, True, a.profile and i == a.repeat - 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
