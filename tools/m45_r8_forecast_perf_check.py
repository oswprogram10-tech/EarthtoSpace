"""M4-5 R8 forecast timing evidence (ETS-M45-R8-FORECAST-PERF, measurement only: changes nothing in the game).

The Windows review timed the 1836 Posen relief re-judgment week W11 (order 3,000 / 1,000 placed at W8): six 30-week
projections, 180 projected weeks, 1.50~1.63 s. This tool reproduces that week on a fixed start (the W11 start with
the AI orders already queued, copied for every run) and answers three questions:

1. Fixed-condition repeated timing: median / p95 / min of the W11 ``step_week`` over N runs.
2. Where the time goes (the stage shares): plain-timer totals per engine stage over the projected weeks, plus the
   week-start copies, and how many SpatialIndex builds inside one projected week repeat the previous build with
   byte-identical inputs (the only same-input, same-week duplicate the R8 profile found).
3. Whether the two exact-result savings the profile allowed actually make the week faster. Both are installed by
   THIS TOOL ONLY, as temporary patches, never in the game:
     A  reuse a SpatialIndex inside one projected week when its inputs are byte-identical to the previous build
        (the result arrays are handed out as copies, so a consumer that writes to one cannot reach the next);
     B  make the projection start copies with one pickle per re-judgment instead of one deepcopy each.
   Every run of every variant is checked against the unpatched run: final state hash, a hash of every projection's
   result arrays, and the order's last dispatch record must all be identical.

Variants run interleaved and in alternating order so that a slow stretch of the machine hits all of them alike.
Run it alone on an idle machine.

    python tools/m45_r8_forecast_perf_check.py              (N = 9)
    python tools/m45_r8_forecast_perf_check.py --repeat 25
    python tools/m45_r8_forecast_perf_check.py --repeat 5 --no-variants   (timing and shares of the game as it is)
"""
from __future__ import annotations

import argparse
import collections
import copy
import hashlib
import os
import pickle
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

import game.core.indexes as IX  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import PlaceReliefOrderCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.economy import relief_pilot as R  # noqa: E402

MODE = {"A": False, "B": False, "shares": False}
SHARES: collections.Counter = collections.Counter()
SIX = {"builds": 0, "repeat_prev": 0, "ms": 0.0}
PROJ_HASHES: list[str] = []
COPY_MS = [0.0]

_real_deepcopy = copy.deepcopy
_orig_six_init = IX.SpatialIndex.__init__
_orig_step = SimulationCore.step_week
_orig_step_metrics = SimulationCore.step_week_with_metrics
_orig_project = R._project
_real_copy_module = R.copy


def _six_keys(st):
    return (st.bldg_region_id, st.pop_region_id, st.region_market_id)


def _six_init(self, st):
    projecting = R._projecting(st)
    t = time.perf_counter()
    _six_init_inner(self, st)
    if projecting:
        SIX["ms"] += (time.perf_counter() - t) * 1000.0  # the whole section, reuse check and copies included


def _six_init_inner(self, st):
    memo = getattr(st, "_r8_six", None)
    if memo is None:
        _orig_six_init(self, st)
        return
    keys = _six_keys(st)
    n_markets = int(st.market_id.shape[0])
    prev = memo.get("v")
    same = prev is not None and prev[0] == n_markets and all(
        a.dtype == b.dtype and a.shape == b.shape and np.array_equal(a, b) for a, b in zip(keys, prev[1]))
    SIX["builds"] += 1
    SIX["repeat_prev"] += int(same)
    if same and MODE["A"]:
        for name, arr in zip(IX.SpatialIndex.__slots__, prev[2]):
            setattr(self, name, arr.copy())
        return
    _orig_six_init(self, st)
    if MODE["A"] or MODE["shares"]:
        memo["v"] = (n_markets, tuple(a.copy() for a in keys),
                     tuple(getattr(self, n).copy() for n in IX.SpatialIndex.__slots__))


def _step(self):
    track = (MODE["A"] or MODE["shares"]) and R._projecting(self.state)  # the plain game needs no memo
    if track:
        object.__setattr__(self.state, "_r8_six", {})  # one projected week only, never across weeks
    try:
        return _orig_step(self)
    finally:
        if hasattr(self.state, "_r8_six"):
            object.__delattr__(self.state, "_r8_six")


def _step_metrics(self, *a, **k):
    out = _orig_step_metrics(self, *a, **k)
    if MODE["shares"] and R._projecting(self.state):
        SHARES["(projected weeks)"] += 1
        for key, ms in self.last_stage_ms.items():
            SHARES[key] += ms
    return out


_PICKLES: dict = {}


def _proj_copy(obj, memo=None):
    if memo is not None:
        return _real_deepcopy(obj, memo)
    t = time.perf_counter()
    if MODE["B"] and type(obj).__name__ == "SimState":
        blob = _PICKLES.get(id(obj))
        if blob is None or blob[0] is not obj:
            blob = (obj, pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL))
            _PICKLES[id(obj)] = blob
        out = pickle.loads(blob[1])
    else:
        out = _real_deepcopy(obj)
    COPY_MS[0] += (time.perf_counter() - t) * 1000.0
    return out


def _project(*a, **k):
    out = _orig_project(*a, **k)
    h = hashlib.sha256()
    for x in out[:4] + (out[5],):
        h.update(np.ascontiguousarray(x).tobytes())
    h.update(repr((out[4], out[6])).encode())
    PROJ_HASHES.append(h.hexdigest()[:16])
    return out


def _install():
    IX.SpatialIndex.__init__ = _six_init
    SimulationCore.step_week = _step
    SimulationCore.step_week_with_metrics = _step_metrics
    R.copy = type("_R8Copy", (), {"deepcopy": staticmethod(_proj_copy)})
    R._project = _project


def _uninstall():
    IX.SpatialIndex.__init__ = _orig_six_init
    SimulationCore.step_week = _orig_step
    SimulationCore.step_week_with_metrics = _orig_step_metrics
    R.copy = _real_copy_module
    R._project = _orig_project


def _start(qty, rate, order_week, week):
    core = SimulationCore.load_scenario("data/scenario_1836.json", relief_pilot=True)
    st = core.state
    pru = list(st.country_idx_to_code).index("PRU")
    core.set_player_country(pru)
    posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
    others = [c for c in range(st.country_id.shape[0]) if c != pru]

    def ai():
        cmds = evaluate_all_ai_countries(core.create_snapshot(), others)
        if cmds:
            core.enqueue_commands(cmds)

    for w in range(week):
        if w == order_week:
            core.enqueue_commands([PlaceReliefOrderCommand(pru, posen, qty, rate)])
        ai()
        core.step_week()
    ai()
    return core


def _one(start, mode, shares=False):
    MODE.update(A="A" in mode, B="B" in mode, shares=shares)
    _PICKLES.clear()
    PROJ_HASHES.clear()
    COPY_MS[0] = 0.0
    SIX.update(builds=0, repeat_prev=0, ms=0.0)
    core = _real_deepcopy(start)
    t = time.perf_counter()
    core.step_week()
    ms = (time.perf_counter() - t) * 1000.0
    orders = core.state.m45_relief.get("orders") or []
    dispatch = repr(orders[0].get("last_dispatch")) if orders else "-"
    return ms, core.state.compute_state_hash(), tuple(PROJ_HASHES), dispatch, COPY_MS[0], SIX["ms"]


def _p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qty", type=float, default=3000.0)
    ap.add_argument("--rate", type=float, default=1000.0)
    ap.add_argument("--order-week", type=int, default=8)
    ap.add_argument("--week", type=int, default=11)
    ap.add_argument("--repeat", type=int, default=9)
    ap.add_argument("--no-variants", action="store_true", help="time the game as it is only (no A / B)")
    args = ap.parse_args()

    _install()
    try:
        start = _start(args.qty, args.rate, args.order_week, args.week)
        _one(start, "")  # warm-up: Numba compilation and path caches

        # --- stage shares (one extra run, unpatched computation, plain timers)
        SHARES.clear()
        ms, ref_hash, ref_proj, ref_dispatch, copy_ms, _ = _one(start, "", shares=True)
        weeks = SHARES.pop("(projected weeks)", 0)
        print(f"W{args.week} (order {args.qty:g} / {args.rate:g} at W{args.order_week}): {ms:.0f} ms, "
              f"{len(ref_proj)} projections, {weeks} projected weeks")
        print(f"  relief copies (projection starts) {copy_ms:7.1f} ms  {100 * copy_ms / ms:4.1f}%")
        for key, v in SHARES.most_common():
            print(f"  {key:32s} {v:7.1f} ms  {100 * v / ms:4.1f}%  ({v / max(weeks, 1):.2f} ms per projected week)")
        rest = ms - copy_ms - sum(SHARES.values())
        print(f"  rest (relief judgment, outside the projected ticks) {rest:7.1f} ms  {100 * rest / ms:4.1f}%")
        print(f"  SpatialIndex builds in projected weeks {SIX['builds']}, {SIX['ms']:.1f} ms; "
              f"byte-identical to the previous build in the same week: {SIX['repeat_prev']}")
        print(f"  last dispatch: {ref_dispatch[:200]}")

        modes = ["R7"] if args.no_variants else ["R7", "A", "B", "AB"]
        res = {m: [] for m in modes}
        for i in range(args.repeat):
            for m in (modes if i % 2 == 0 else modes[::-1]):
                ms, h, ph, disp, cms, sms = _one(start, "" if m == "R7" else m)
                res[m].append((ms, (h, ph, disp) == (ref_hash, ref_proj, ref_dispatch), cms, sms))
        base = statistics.median(r[0] for r in res["R7"])
        all_same = True
        print(f"fixed-condition timing, n={args.repeat} per variant (interleaved):")
        for m in modes:
            t = [r[0] for r in res[m]]
            same = all(r[1] for r in res[m])
            all_same &= same
            label = "as is" if m == "R7" else "tool patch"
            print(f"  {m:3s} ({label:10s}) median {statistics.median(t):7.1f} ms  p95 {_p95(t):7.1f} ms  "
                  f"min {min(t):7.1f}  vs as-is median {100 * (statistics.median(t) - base) / base:+5.1f}%  "
                  f"identical state/projections/decision: {same}")
        print("the two sections the patches touch (median ms per W11; the rest of the week is the same computation):")
        for m in modes:
            print(f"  {m:3s} relief copies {statistics.median(r[2] for r in res[m]):6.1f}   "
                  f"SpatialIndex in projected weeks {statistics.median(r[3] for r in res[m]):6.1f}")
        print("RESULT:", "all runs identical" if all_same else "A RUN DIFFERED")
        return 0 if all_same else 1
    finally:
        _uninstall()


if __name__ == "__main__":
    sys.exit(main())
