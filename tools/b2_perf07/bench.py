"""B2-PERF-07 copy of tools/b2_perf02/bench.py (PERF-04 tools commit dc05a08). Only change: the generated case
file is written atomically (B2-PERF-06 P06-OI-02: a parallel job read a half-written case file and failed). Each
writer writes a uniquely named temporary file in the same directory and renames it to the target name, so a
reader sees either no file or a complete one; two writers write identical content (the case generator is
deterministic), and on Windows, where a rename over an existing file is refused, the later writer drops its copy. ``--prepare-cases`` writes the case files and exits (inv_run.py calls it once,
before any parallel job). Measurement code is unchanged.

B2-PERF-02: paired benchmark of one code variant (derived from tools/b2_perf01/profile_run.py, same cases).

  --root DIR   the checkout whose code runs (base / P01 / P03 / P02 / combination worktree); read only
Cases (B2-PERF-01 / Codex B2-AUDIT-03): 1836 real AI on; codex-500-1 AI off; m4-600-40 AI on; codex-1000-1 AI off.
Modes
  timing    no profiler. Per measured week: engine tick and stages, snapshot, AI, whole week, CPU; RSS. After the
            timed part of each week (not inside it): AI command canonical SHA-256 and count, state hash. Cache
            hit/miss/bypass counters and the cache's size (if the variant has game.ai.snapshot_cache).
  cprofile  call counts and times of the AI functions (ranking only; never mixed with timing numbers).
"""
from __future__ import annotations

import argparse
import cProfile
import gc
import json
import os
import pstats
import sys
from types import MappingProxyType
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if "--root" in sys.argv:
    ROOT = Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
sys.path.insert(0, str(ROOT))
import dataclasses  # noqa: E402
import hashlib  # noqa: E402

import numpy as np  # noqa: E402

import game.core  # noqa: E402,F401

if Path(game.core.__file__).resolve().parents[2] != ROOT:  # an editable install elsewhere must not stand in silently
    raise SystemExit(f"game imported from {Path(game.core.__file__).resolve().parents[2]}, expected --root {ROOT}")
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from tools.bench_scale import _rss_mb, make_scenario  # noqa: E402

CASES = {"1836": (None, None, True, 105), "codex-500-1": (500, 1, False, 65), "codex-1000-1": (1000, 1, False, 65),
         "m4-600-40": (600, 40, True, 65),
         # invariance-only cases (AI command / state hash comparison, --warmup 0)
         "2035": ("data/scenario_2035.json", None, True, 400), "1957": ("data/scenario_1957.json", None, True, 260),
         "m1": ("data/m1_scenario.json", None, True, 400)}
WARMUP = 5


def load_case(case: str, cases_dir: Path, seed: int = 42) -> tuple[SimulationCore, bool, int]:
    n, nc, ai, weeks = CASES[case]
    if isinstance(n, str):
        return SimulationCore.load_scenario(str(ROOT / n), seed=seed), ai, weeks
    if n is None:
        path = ROOT / "data" / "scenario_1836.json"
    else:
        cases_dir.mkdir(parents=True, exist_ok=True)
        path = cases_dir / f"{case}-v2.json"
        if not path.exists():
            raw = make_scenario(n, nc, ai)
            raw["pop_model_version"] = 2
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
            tmp.write_text(json.dumps(raw), encoding="utf-8")
            # The complete file appears under its name in one rename, so a reader never sees a partial file.
            # Windows refuses to rename over an existing file (and over one another process has open): then an
            # identical file is already complete there, and this writer's copy is dropped.
            try:
                if os.name == "nt":
                    os.rename(tmp, path)
                else:
                    os.replace(tmp, path)
            except (FileExistsError, PermissionError):
                if not path.exists():
                    raise
                tmp.unlink()
    return SimulationCore.load_scenario(str(path), seed=seed), ai, weeks


def stats(x: list[float]) -> dict[str, float]:
    a = np.asarray(x, dtype=np.float64)
    return {"n": int(a.size), "mean": float(a.mean()), "median": float(np.median(a)), "p95": float(np.percentile(a, 95)),
            "p99": float(np.percentile(a, 99)), "max": float(a.max())}


def _plain(v):
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, (tuple, list)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    return v


def cmd_sha(cmds) -> str:
    canon = [{"type": type(c).__name__, **{f.name: _plain(getattr(c, f.name)) for f in dataclasses.fields(c)}} for c in cmds]
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _deep_size(o, seen=None) -> int:
    seen = set() if seen is None else seen
    if id(o) in seen:
        return 0
    seen.add(id(o))
    n = sys.getsizeof(o)
    if isinstance(o, (tuple, list, set, frozenset)):
        n += sum(_deep_size(x, seen) for x in o)
    elif isinstance(o, (dict, MappingProxyType)):  # B2-PERF-04: current_store() is a read-only copy
        n += sum(_deep_size(k, seen) + _deep_size(v, seen) for k, v in o.items())
    return n


UNTRUSTED = False  # B2-PERF-03 --snapshot untrusted: the AI gets a dataclasses.replace() copy (never cache-eligible)


def week(core: SimulationCore, ai: bool, prof_engine=None, prof_ai=None) -> dict:
    st = core.state
    t0 = time.perf_counter()
    c0 = time.process_time()
    snap = core.create_snapshot() if ai else None
    if ai and UNTRUSTED:
        import dataclasses
        snap = dataclasses.replace(snap)  # same arrays, a new object that from_state did not issue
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
    out = {"tick": core.last_tick_ms, "snapshot": (t1 - t0) * 1e3, "ai": (t2 - t1) * 1e3, "whole": (t3 - t0) * 1e3,
           "cpu_whole": (c3 - c0) * 1e3, "n_commands": len(cmds), **{k: float(v) for k, v in core.last_stage_ms.items()}}
    # outside the timed interval: identity of what the AI decided and of the resulting state
    out["_cmd_sha"] = cmd_sha(cmds) if ai else ""
    out["_state_hash"] = st.compute_state_hash()
    return out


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
    ap.add_argument("--case", choices=sorted(CASES))
    ap.add_argument("--mode", choices=("timing", "cprofile", "alloc"))
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--weeks", type=int, default=0, help="override the case's week count")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--root", default=None)
    ap.add_argument("--variant", default="")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--warmup", type=int, default=WARMUP)
    ap.add_argument("--cache", choices=("on", "off"), default="on", help="B2-PERF-03: snapshot_cache.set_enabled")
    ap.add_argument("--snapshot", choices=("issued", "untrusted"), default="issued", help="B2-PERF-03")
    ap.add_argument("--prepare-cases", action="store_true", help="B2-PERF-07: write the synthetic case files and exit")
    a = ap.parse_args(argv)
    if a.prepare_cases:
        cdir = Path(os.environ.get("B2PERF02_CASES", str(a.out.parent / "cases")))
        for c, spec in CASES.items():
            if spec[0] is not None and not isinstance(spec[0], str):
                load_case(c, cdir, a.seed)
        print("cases prepared", sorted(p.name for p in cdir.glob("*.json")), flush=True)
        return 0
    if a.case is None or a.mode is None:
        ap.error("--case and --mode are required")
    global UNTRUSTED
    UNTRUSTED = a.snapshot == "untrusted"
    import numba
    numba.set_num_threads(a.threads)
    a.out.mkdir(parents=True, exist_ok=True)
    t_load = time.perf_counter()
    core, ai, weeks = load_case(a.case, Path(os.environ.get("B2PERF02_CASES", str(a.out.parent / "cases"))), a.seed)
    warmup = a.warmup
    weeks = a.weeks or weeks
    load_s = time.perf_counter() - t_load
    st = core.state
    first_ms = None
    rows = []
    rss = []
    if a.cache == "off":
        try:
            import game.ai.snapshot_cache as _sc
            _sc.set_enabled(False)
        except ImportError:
            pass
    for w in range(warmup):
        r = week(core, ai)
        if w == 0:
            first_ms = r["whole"]
    gc.collect()
    try:
        import game.ai.snapshot_cache as SC
        SC.set_enabled(a.cache == "on")
        SC.reset_stats()
    except ImportError:
        SC = None
    res = {"cache": a.cache, "snapshot_kind": a.snapshot, "snapshots_created_measured": (weeks - warmup) if ai else 0,
           "case": a.case, "variant": a.variant, "mode": a.mode, "rep": a.rep, "threads": numba.get_num_threads(), "threading_layer": None,
           "load_import_s": load_s, "first_week_ms": first_ms, "warmup_excluded": warmup, "seed": a.seed, "measured_weeks": weeks - warmup,
           "size": {g: int(len(getattr(st, g + "_id"))) for g in ("country", "region", "pop", "bldg", "edge")}}
    try:
        res["threading_layer"] = numba.threading_layer()
    except Exception:
        pass
    if a.mode == "timing":
        for _ in range(weeks - warmup):
            rows.append(week(core, ai))
            rss.append(_rss_mb())
        res["stats"] = {k: stats([r[k] for r in rows]) for k in rows[0] if not k.startswith("_")}
        res["rss_mb_max"] = max(rss)
        res["weekly_cmd_sha"] = [r.pop("_cmd_sha") for r in rows]
        res["weekly_state_hash"] = [r.pop("_state_hash") for r in rows]
        res["samples"] = rows
        if SC is not None:
            res["cache_stats"] = {k: {"hits": v[0], "misses": v[1], "bypass": v[2]} for k, v in sorted(SC.STATS.items())}
            res["cache_bypass_reasons"] = dict(getattr(SC, "BYPASS_REASONS", {}))
            res["cache_entries_last"] = SC.current_entries()
            res["cache_bytes_last_deep"] = _deep_size(SC.current_store())
    elif a.mode == "cprofile":
        res.update(wrap_dispatchers())
        pe, pa = cProfile.Profile(), cProfile.Profile()
        for _ in range(weeks - warmup):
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
        for _ in range(weeks - warmup):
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
    res["state_hash"] = st.compute_state_hash()
    res["root_commit"] = __import__("subprocess").run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    (a.out / f"{a.mode}-{a.case}-s{a.seed}-{a.variant}-r{a.rep}.json").write_text(json.dumps(res), encoding="utf-8")
    print(a.case, a.mode, a.rep, json.dumps({k: res[k] for k in ("first_week_ms", "measured_weeks", "size")}),
          round(res["stats"]["tick"]["mean"], 3) if "stats" in res else "", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
