"""M4-0 scalability benchmark (design v3.9 11.8.1).

Two data families, both generated from the 2035 Earth-state template so every region is a real,
fully featured economic state (7 template buildings + 1 extra = 8 buildings, 6 pop groups):

* ``codex``  — the Alpha Test 1 baseline shape: 1 country, 1 market, no logistics edges, AI off.
* ``m4``     — a representative M4 shape: many countries, one market per country, land edges
               between neighbouring states (chain per country + links between countries), AI on.

Per configuration it records engine tick time per stage, AI time, whole weekly time, mean/P95/P99/
max, JIT/first-tick time separately, process memory, and the data size. Results go to JSON.

Usage (repository root):
    .venv/Scripts/python tools/bench_scale.py --family codex --regions 100 500 1000 --out bench.json
    .venv/Scripts/python tools/bench_scale.py --family m4 --regions 450 600 --countries 40 --ai --out m4.json
    .venv/Scripts/python tools/bench_scale.py --scenario data/scenario_2035.json --ai --weeks 205 --out s2035.json
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

TEMPLATE = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"


def _rss_mb() -> float:
    """Current process working set in MB (Windows API; falls back to resource on POSIX)."""
    if os.name == "nt":
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.WinDLL("psapi")
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.WorkingSetSize / 1e6
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e3


def make_scenario(n_regions: int, n_countries: int, with_edges: bool) -> dict:
    """Build a synthetic scenario dict with n_regions Earth states spread over n_countries."""
    tpl = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    base_country = tpl["countries"][0]
    base_region = next(r for r in tpl["regions"] if r["layer"] == "EARTH")
    land_edge = next(e for e in tpl["edges"] if e["from"].startswith("earth_") and e["to"].startswith("earth_")) \
        if any(e["from"].startswith("earth_") and e["to"].startswith("earth_") for e in tpl["edges"]) else None

    out = {k: v for k, v in tpl.items() if k not in ("countries", "corps", "markets", "regions", "edges", "initial_milestones")}
    out["scenario_id"] = f"bench_{n_regions}r_{n_countries}c"
    out["m3_politics_enabled"] = False
    out["m3_independence_enabled"] = False
    out["m3_space_race_enabled"] = False
    out["max_routes"] = max(int(tpl.get("max_routes", 128)), 4 * n_countries)
    out["max_escrows"] = max(int(tpl.get("max_escrows", 1024)), 16 * n_countries)

    countries, markets = [], []
    for c in range(n_countries):
        cc = copy.deepcopy(base_country)
        code = f"C{c:03d}"
        cc.update({"id": c, "code": code, "tag": code, "name": code})
        countries.append(cc)
        markets.append({"id": c, "code": f"market_{code.lower()}", "owner_country": code})
    out["countries"] = countries
    out["markets"] = markets
    out["corps"] = []

    regions = []
    next_bldg, next_pop = 1, 1
    for r in range(n_regions):
        c = r * n_countries // n_regions  # contiguous blocks of states per country
        reg = copy.deepcopy(base_region)
        reg["id"] = r
        reg["code"] = f"state_{r:05d}"
        reg["name"] = reg["code"]
        reg["owner_country"] = countries[c]["code"]
        reg["market"] = markets[c]["code"]
        reg["latitude"] = -50.0 + 100.0 * ((r * 37) % n_regions) / max(1, n_regions)
        bldgs = reg["buildings"]
        bldgs.append(copy.deepcopy(bldgs[0]))  # 8th building
        new_pid: dict[int, int] = {}
        for p in reg["pops"]:  # fresh world-unique ids; POP owners follow their pop (M42-012 pop_id)
            new_pid[int(p["id"])] = next_pop
            p["id"] = next_pop
            next_pop += 1
        for b in bldgs:
            b["id"] = next_bldg
            next_bldg += 1
            owner = b.get("owner")
            if isinstance(owner, dict) and owner.get("type", "").upper() == "COUNTRY":
                owner["country"] = countries[c]["code"]
            elif isinstance(owner, dict) and owner.get("type", "").upper() == "POP":
                owner["pop_id"] = new_pid[int(owner["pop_id"])]
        regions.append(reg)
    out["regions"] = regions

    edges = []
    if with_edges:
        e_id = 0
        tmpl = land_edge or {"route_type": "LAND", "delta_v": 0.0, "transit_weeks": 1, "synodic_weeks": 1,
                             "window_offset": 0, "propellant_per_unit": 0.0, "capacity_max": 2500.0}
        for r in range(1, n_regions):
            e = dict(tmpl)
            e.update({"id": e_id, "from": regions[r - 1]["code"], "to": regions[r]["code"]})
            edges.append(e)
            e_id += 1
    out["edges"] = edges
    return out


def _stats(xs: list[float]) -> dict[str, float]:
    a = np.asarray(xs, dtype=np.float64)
    if a.size == 0:
        return {"mean": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    return {"mean": float(a.mean()), "p95": float(np.percentile(a, 95)), "p99": float(np.percentile(a, 99)),
            "max": float(a.max())}


def run_case(family: str, n_regions: int, n_countries: int, weeks: int, warmup: int, ai: bool, seed: int,
             scenario: str = "", pop_model: int = 1) -> dict:
    if scenario:
        t_load = time.perf_counter()
        core = SimulationCore.load_scenario(scenario, seed=seed)
        load_s = time.perf_counter() - t_load
        family = Path(scenario).stem
    else:
        scen = make_scenario(n_regions, n_countries, with_edges=(family == "m4"))
        if pop_model != 1:  # B2: the same synthetic world on the pop model 2 code paths (stage 7 v2, hiring v2)
            scen["pop_model_version"] = pop_model
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bench.json"
            path.write_text(json.dumps(scen), encoding="utf-8")
            t_load = time.perf_counter()
            core = SimulationCore.load_scenario(path, seed=seed)
            load_s = time.perf_counter() - t_load
    st = core.state
    n_c = int(st.country_id.shape[0])
    tick, ai_ms, week_ms = [], [], []
    stage: dict[str, list[float]] = {}
    first_tick_ms = 0.0
    rss0 = _rss_mb()
    for w in range(weeks):
        t_week = time.perf_counter()
        t_ai = 0.0
        if ai:
            t0 = time.perf_counter()
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c)))
            core.enqueue_commands(cmds)
            t_ai = (time.perf_counter() - t0) * 1000.0
        core.step_week()
        total = (time.perf_counter() - t_week) * 1000.0
        if w == 0:
            first_tick_ms = core.last_tick_ms
        if w < warmup:
            continue
        tick.append(core.last_tick_ms)
        ai_ms.append(t_ai)
        week_ms.append(total)
        for k, v in getattr(core, "last_stage_ms", {}).items():  # absent before M4-0 (baseline runs)
            stage.setdefault(k, []).append(v)
    stage_mean = {k: float(np.mean(v)) for k, v in stage.items()}
    return {
        "family": family,
        "regions": int(st.region_id.shape[0]),
        "buildings": int(st.bldg_id.shape[0]),
        "pops": int(st.pop_id.shape[0]),
        "countries": n_c,
        "markets": int(st.market_id.shape[0]),
        "edges": int(st.edge_id.shape[0]),
        "ai": ai,
        "pop_model_version": int(getattr(st, "pop_model_version", 1)),
        "weeks": weeks,
        "warmup_excluded": warmup,
        "seed": seed,
        "load_s": load_s,
        "first_tick_ms": first_tick_ms,
        "tick_ms": _stats(tick),
        "ai_ms": _stats(ai_ms),
        "week_total_ms": _stats(week_ms),
        "stage_mean_ms": dict(sorted(stage_mean.items(), key=lambda kv: -kv[1])),
        "rss_mb_start": rss0,
        "rss_mb_end": _rss_mb(),
        "state_hash": st.compute_state_hash()[:16],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", choices=("codex", "m4"), default="codex")
    ap.add_argument("--regions", type=int, nargs="+", default=[100, 500, 1000])
    ap.add_argument("--countries", type=int, default=1)
    ap.add_argument("--weeks", type=int, default=35)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--ai", action="store_true", help="evaluate AI for every country each week")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--scenario", default="", help="measure a real scenario file instead of synthetic data")
    ap.add_argument("--pop-model", type=int, choices=(1, 2), default=1,
                    help="synthetic cases only: 2 runs them on the B2 pop model 2 code paths")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    # Compile every Numba kernel once on a tiny case so the first measured case is not a JIT run.
    t_jit = time.perf_counter()
    run_case(args.family, 10, min(args.countries, 2), 3, 0, args.ai, args.seed, pop_model=args.pop_model)
    jit_s = time.perf_counter() - t_jit

    env = {
        "platform": platform.platform(),
        "cpu": platform.processor(),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "numba": __import__("numba").__version__,
        "jit_warmup_s": jit_s,
        "sim_threads": getattr(__import__("game.core.engine", fromlist=["x"]), "sim_thread_count", lambda: "numba default")(),
    }
    results = []
    for n in ([0] if args.scenario else args.regions):
        res = run_case(args.family, n, args.countries, args.weeks, args.warmup, args.ai, args.seed, args.scenario,
                       pop_model=args.pop_model)
        results.append(res)
        tm = res["tick_ms"]
        top = ", ".join(f"{k} {v:.2f}" for k, v in list(res["stage_mean_ms"].items())[:4])
        print(f"{res['family']} R={res['regions']} B={res['buildings']} P={res['pops']} C={res['countries']} "
              f"M={res['markets']} E={res['edges']} AI={res['ai']}: tick mean {tm['mean']:.2f} p95 {tm['p95']:.2f} "
              f"p99 {tm['p99']:.2f} max {tm['max']:.2f} ms | AI {res['ai_ms']['mean']:.2f} | week "
              f"{res['week_total_ms']['mean']:.2f} | first {res['first_tick_ms']:.1f} | RSS {res['rss_mb_end']:.0f}MB | {top}",
              flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps({"env": env, "results": results}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
