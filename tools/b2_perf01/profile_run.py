"""B2-PERF-01-PROFILE: read-only performance profile (no product change).

Cases follow Codex B2-AUDIT-03 perf_worker.py so the numbers can be compared with its performance-summary.csv:
  1836          data/scenario_1836.json, AI on, 105 weeks (5 warm-up weeks excluded)
  codex-500-1   bench_scale.make_scenario(500, 1, edges=False), pop model 2, AI off, 65 weeks
  codex-1000-1  bench_scale.make_scenario(1000, 1, edges=False), pop model 2, AI off, 65 weeks
  m4-600-40     bench_scale.make_scenario(600, 40, edges=True), pop model 2, AI on, 65 weeks
Numba threads 4, seed 42. Each case and mode runs in its own process.

Modes
  timing    no profiler: per-week engine stage times (engine.last_stage_ms), snapshot / AI / command times,
            process CPU time, working set. This is the real-performance measurement.
  cprofile  after the warm-up weeks every Numba dispatcher that Python calls is wrapped in a uniquely named
            Python function (so cProfile shows each kernel at the Python/Numba boundary with its call count),
            then cProfile runs separately around the engine tick and around the AI. Profiler overhead is
            reported by comparing with the timing mode; its times are for ranking, not real performance.
  alloc     tracemalloc over the measured weeks: Python-side allocation sites (NumPy reports its buffers to
            tracemalloc; arrays allocated inside Numba kernels are NOT seen).

    python -I tools/b2_perf01/profile_run.py --case 1836 --mode timing --rep 0 --out DIR
"""
from __future__ import annotations

import argparse
import cProfile
import gc
import json
import os
import pstats
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core  # noqa: E402,F401
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from tools.bench_scale import _rss_mb, make_scenario  # noqa: E402

CASES = {"1836": (None, None, True, 105), "codex-500-1": (500, 1, False, 65), "codex-1000-1": (1000, 1, False, 65),
         "m4-600-40": (600, 40, True, 65)}
WARMUP = 5


def load_case(case: str, cases_dir: Path) -> tuple[SimulationCore, bool, int]:
    n, nc, ai, weeks = CASES[case]
    if n is None:
        path = ROOT / "data" / "scenario_1836.json"
    else:
        cases_dir.mkdir(parents=True, exist_ok=True)
        path = cases_dir / f"{case}-v2.json"
        if not path.exists():
            raw = make_scenario(n, nc, ai)
            raw["pop_model_version"] = 2
            path.write_text(json.dumps(raw), encoding="utf-8")
    return SimulationCore.load_scenario(str(path), seed=42), ai, weeks


def stats(x: list[float]) -> dict[str, float]:
    a = np.asarray(x, dtype=np.float64)
    return {"n": int(a.size), "mean": float(a.mean()), "median": float(np.median(a)), "p95": float(np.percentile(a, 95)),
            "p99": float(np.percentile(a, 99)), "max": float(a.max())}


def week(core: SimulationCore, ai: bool, prof_engine=None, prof_ai=None) -> dict:
    st = core.state
    t0 = time.perf_counter()
    c0 = time.process_time()
    snap = core.create_snapshot() if ai else None
    t1 = time.perf_counter()
    if ai:
        if prof_ai:
            prof_ai.enable()
        cmds = evaluate_all_ai_countries(snap, list(range(len(st.country_id))))
        if prof_ai:
            prof_ai.disable()
    else:
        cmds = []
    t2 = time.perf_counter()
    core.enqueue_commands(cmds)
    if prof_engine:
        prof_engine.enable()
    core.step_week()
    if prof_engine:
        prof_engine.disable()
    t3 = time.perf_counter()
    c3 = time.process_time()
    return {"tick": core.last_tick_ms, "snapshot": (t1 - t0) * 1e3, "ai": (t2 - t1) * 1e3, "whole": (t3 - t0) * 1e3,
            "cpu_whole": (c3 - c0) * 1e3, "n_commands": len(cmds), **{k: float(v) for k, v in core.last_stage_ms.items()}}


def wrap_dispatchers() -> dict[str, list]:
    """Replace every module-level Numba dispatcher in game.* by a uniquely named Python wrapper (after warm-up,
    so no kernel is compiled against a wrapper)."""
    from numba.core.dispatcher import Dispatcher
    counts: dict[str, list] = {}
    seen = {}
    for mname, mod in sorted(sys.modules.items()):
        if not mname.startswith("game.") or mod is None:
            continue
        for attr, obj in list(vars(mod).items()):
            if isinstance(obj, Dispatcher):
                key = f"{obj.py_func.__module__}.{obj.py_func.__name__}"
                if key not in seen:
                    ns = {"_f": obj}
                    fname = "nb__" + key.replace(".", "__")
                    code = compile(f"def {fname}(*a, **k):\n    return _f(*a, **k)\n", f"<numba {key}>", "exec")
                    exec(code, ns)
                    seen[key] = ns[fname]
                setattr(mod, attr, seen[key])
    return {"wrapped": sorted(seen)}


def prof_rows(prof: cProfile.Profile, weeks: int, total_ms_per_week: float) -> list[dict]:
    ps = pstats.Stats(prof)
    rows = []
    for (fn, line, name), (cc, nc, tt, ct, _callers) in ps.stats.items():
        f = fn.replace("\\", "/")
        if str(ROOT).replace("\\", "/") in f:
            f = f.split(str(ROOT).replace("\\", "/") + "/")[-1]
        elif "site-packages" in f:
            f = "site-packages/" + f.split("site-packages/")[-1]
        elif "/lib/" in f.lower() or "python3" in f.lower():
            f = "stdlib/" + f.split("/")[-1]
        kind = "numba_kernel" if f.startswith("<numba") else ("builtin" if fn == "~" else "python")
        rows.append({"function": name, "file": f, "line": line, "kind": kind, "ncalls_per_week": nc / weeks,
                     "tottime_ms_per_week": tt * 1e3 / weeks, "cumtime_ms_per_week": ct * 1e3 / weeks,
                     "cum_share_of_total": ct * 1e3 / weeks / total_ms_per_week if total_ms_per_week else 0.0})
    rows.sort(key=lambda r: -r["cumtime_ms_per_week"])
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", choices=sorted(CASES), required=True)
    ap.add_argument("--mode", choices=("timing", "cprofile", "alloc"), required=True)
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--weeks", type=int, default=0, help="override the case's week count")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    import numba
    numba.set_num_threads(a.threads)
    a.out.mkdir(parents=True, exist_ok=True)
    t_load = time.perf_counter()
    core, ai, weeks = load_case(a.case, a.out.parent / "cases")
    weeks = a.weeks or weeks
    load_s = time.perf_counter() - t_load
    st = core.state
    first_ms = None
    rows = []
    rss = []
    for w in range(WARMUP):
        r = week(core, ai)
        if w == 0:
            first_ms = r["whole"]
    gc.collect()
    res = {"case": a.case, "mode": a.mode, "rep": a.rep, "threads": numba.get_num_threads(), "threading_layer": None,
           "load_import_s": load_s, "first_week_ms": first_ms, "warmup_excluded": WARMUP, "measured_weeks": weeks - WARMUP,
           "size": {g: int(len(getattr(st, g + "_id"))) for g in ("country", "region", "pop", "bldg", "edge")}}
    try:
        res["threading_layer"] = numba.threading_layer()
    except Exception:
        pass
    if a.mode == "timing":
        for _ in range(weeks - WARMUP):
            rows.append(week(core, ai))
            rss.append(_rss_mb())
        res["stats"] = {k: stats([r[k] for r in rows]) for k in rows[0]}
        res["rss_mb_max"] = max(rss)
        res["samples"] = rows
    elif a.mode == "cprofile":
        res.update(wrap_dispatchers())
        pe, pa = cProfile.Profile(), cProfile.Profile()
        for _ in range(weeks - WARMUP):
            rows.append(week(core, ai, pe, pa if ai else None))
        n = len(rows)
        tick_mean = float(np.mean([r["whole"] - r["ai"] - r["snapshot"] for r in rows]))
        ai_mean = float(np.mean([r["ai"] for r in rows]))
        res["profiled_tick_ms_mean"] = float(np.mean([r["tick"] for r in rows]))
        res["profiled_ai_ms_mean"] = ai_mean
        res["engine_profile"] = prof_rows(pe, n, tick_mean)[:400]
        res["ai_profile"] = prof_rows(pa, n, ai_mean)[:400] if ai else []
    else:
        tracemalloc.start(25)
        snap0 = tracemalloc.take_snapshot()
        peak = []
        for _ in range(weeks - WARMUP):
            tracemalloc.reset_peak()
            rows.append(week(core, ai))
            peak.append(tracemalloc.get_traced_memory()[1] / 1e6)
        snap1 = tracemalloc.take_snapshot()
        top = snap1.compare_to(snap0, "lineno")[:40]
        # allocation volume: allocate-and-free churn is not in compare_to; peak per week shows the transient size
        res["peak_traced_mb_per_week"] = stats(peak)
        res["retained_growth_top"] = [{"where": str(s.traceback[0]).replace(str(ROOT), "<repo>"), "size_diff_kb": s.size_diff / 1e3,
                                       "count_diff": s.count_diff} for s in top]
        tracemalloc.stop()
    res["state_hash"] = st.compute_state_hash()[:16]
    (a.out / f"{a.mode}-{a.case}-r{a.rep}.json").write_text(json.dumps(res), encoding="utf-8")
    print(a.case, a.mode, a.rep, json.dumps({k: res[k] for k in ("first_week_ms", "measured_weeks", "size")}),
          round(res["stats"]["tick"]["mean"], 3) if "stats" in res else "", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
