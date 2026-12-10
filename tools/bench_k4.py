"""B2-FIX-02 K4: cost of adding pop cohorts, three ways, same results.

  copy      the pre-FIX-02 _append_pop_cohort (every pop array copied for every new row), reproduced here
  batch     a prototype that collects the new rows and grows every array once (one concatenate per array)
  capacity  the product _append_pop_cohort (spare-capacity buffers; arrays are views of the first n rows)

For each existing row count (500/2000/8000) x added rows (1/100/500/1000), each mode runs in its own process
(so the peak RSS is that run's), repeated --reps times. Reported: time mean / P95 / max (ms), array
(re)allocations and cumulative bytes allocated for them, peak working set (Windows) / max RSS, and a hash of
the resulting pop arrays (must be equal across modes).

    python tools/bench_k4.py --reps 7 --json docs/b2_audit/k4.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _peak_rss_mib() -> float:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi")
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        return pmc.PeakWorkingSetSize / 2**20
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _one(mode: str, base: int, add: int, reps: int) -> dict:
    import copy

    import numpy as np

    import game.core  # noqa: F401
    from game.core.engine import SimulationCore
    from game.core.uids import issue_pop_uid
    from game.population import lifecycle as L

    proto = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=1).state
    n0 = int(proto.pop_id.shape[0])
    idx = np.arange(base) % n0  # base rows: the scenario's rows, repeated / cut to the wanted count
    for name in L._POP_APPEND_FIELDS + L._POP_APPEND_FIELDS_2D:
        setattr(proto, name, np.ascontiguousarray(getattr(proto, name)[idx]))
    proto.pop_id = np.arange(base, dtype=proto.pop_id.dtype)
    proto.pop_uid = np.arange(1, base + 1, dtype=np.int64)
    proto.next_pop_uid = base + 1
    n_r = int(proto.region_id.shape[0])
    rows = [(i % n_r, 2, 1000 + i, 0, 0, 7, 10.0, 3.5, 10.0, 0.4, 0.1, 0.2) for i in range(add)]  # spread regions

    def copy_append(st, r, prof, cul, rel, gen, size, wealth, cash, sol, lit, rad, loy):
        new_pid = int(st.pop_id.shape[0])
        stats["alloc"] += 24

        def app1(arr, val):
            out = np.empty(arr.shape[0] + 1, dtype=arr.dtype)
            out[: arr.shape[0]] = arr
            out[-1] = val
            stats["bytes"] += out.nbytes
            return out

        def app2(arr):
            out = np.zeros((arr.shape[0] + 1, arr.shape[1]), dtype=arr.dtype)
            out[: arr.shape[0]] = arr
            stats["bytes"] += out.nbytes
            return out

        vals = (new_pid, issue_pop_uid(st), r, prof, cul, rel, gen, 0.0, -1, 0, size, wealth, cash, sol, lit, rad, loy,
                0, 0, 0.0, 0.0, 1.0)
        for name, v in zip(L._POP_APPEND_FIELDS, vals):
            setattr(st, name, app1(getattr(st, name), v))
        for name in L._POP_APPEND_FIELDS_2D:
            setattr(st, name, app2(getattr(st, name)))

    def batch_append(st, batch):
        n = int(st.pop_id.shape[0])
        k = len(batch)
        cols = list(zip(*batch))
        uids = [issue_pop_uid(st) for _ in range(k)]
        new = {"pop_id": np.arange(n, n + k), "pop_uid": uids, "pop_region_id": cols[0], "pop_profession": cols[1],
               "pop_culture": cols[2], "pop_religion": cols[3], "pop_generation": cols[4],
               "pop_residency_years": [0.0] * k, "pop_anchor_uid": [-1] * k, "pop_anchor_kind": [0] * k,
               "pop_size": cols[5], "pop_wealth": cols[6], "pop_cash": cols[7], "pop_sol": cols[8],
               "pop_literacy": cols[9], "pop_radical_ratio": cols[10], "pop_loyalist_ratio": cols[11],
               "pop_weekly_deaths": [0] * k, "pop_weekly_births": [0] * k, "pop_basket_target_cost": [0.0] * k,
               "pop_basket_spent": [0.0] * k, "pop_basket_fulfillment": [1.0] * k}
        for name in L._POP_APPEND_FIELDS:
            arr = getattr(st, name)
            out = np.concatenate([arr, np.asarray(new[name], dtype=arr.dtype)])
            stats["alloc"] += 1
            stats["bytes"] += out.nbytes
            setattr(st, name, out)
        for name in L._POP_APPEND_FIELDS_2D:
            arr = getattr(st, name)
            out = np.zeros((n + k, arr.shape[1]), dtype=arr.dtype)
            out[:n] = arr
            stats["alloc"] += 1
            stats["bytes"] += out.nbytes
            setattr(st, name, out)

    times, allocs, nbytes, digest = [], [], [], None
    for _ in range(reps):
        st = copy.deepcopy(proto)
        stats = {"alloc": 0, "bytes": 0}
        L.POP_BUFFER_STATS.update(reallocations=0, bytes=0)
        t0 = time.perf_counter()
        if mode == "copy":
            for r in rows:
                copy_append(st, *r)
        elif mode == "batch":
            batch_append(st, rows)
        else:
            for r in rows:
                L._append_pop_cohort(st, *r)
            stats = {"alloc": L.POP_BUFFER_STATS["reallocations"], "bytes": L.POP_BUFFER_STATS["bytes"]}
        times.append((time.perf_counter() - t0) * 1000.0)
        allocs.append(stats["alloc"])
        nbytes.append(stats["bytes"])
        h = hashlib.sha256()
        for name in L._POP_APPEND_FIELDS + L._POP_APPEND_FIELDS_2D:
            a = np.ascontiguousarray(getattr(st, name))
            h.update(name.encode() + str(a.dtype).encode() + str(a.shape).encode() + a.tobytes())
        h.update(str(st.next_pop_uid).encode())
        d = h.hexdigest()[:16]
        assert digest in (None, d)
        digest = d
    ts = sorted(times)
    p95 = ts[min(len(ts) - 1, int(round(0.95 * (len(ts) - 1))))]
    return {"mode": mode, "base": base, "add": add, "reps": reps, "mean_ms": sum(times) / len(times), "p95_ms": p95,
            "max_ms": max(times), "allocations": allocs[0], "alloc_mib": nbytes[0] / 2**20,
            "peak_rss_mib": _peak_rss_mib(), "result_hash": digest}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=7)
    ap.add_argument("--bases", default="500,2000,8000")
    ap.add_argument("--adds", default="1,100,500,1000")
    ap.add_argument("--modes", default="copy,batch,capacity")
    ap.add_argument("--json", default=None)
    ap.add_argument("--one", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.one:
        mode, base, add = args.one.split(":")
        print(json.dumps(_one(mode, int(base), int(add), args.reps)))
        return 0
    out = []
    for base in map(int, args.bases.split(",")):
        for add in map(int, args.adds.split(",")):
            for mode in args.modes.split(","):
                r = subprocess.run([sys.executable, __file__, "--one", f"{mode}:{base}:{add}", "--reps", str(args.reps)],
                                   capture_output=True, text=True, cwd=ROOT)
                if r.returncode != 0:
                    print(r.stderr[-3000:])
                    return 1
                res = json.loads(r.stdout.strip().splitlines()[-1])
                out.append(res)
                print(f"{base:5d} +{add:5d} {mode:9s} mean {res['mean_ms']:9.3f} p95 {res['p95_ms']:9.3f} "
                      f"max {res['max_ms']:9.3f} ms  alloc {res['allocations']:6d} {res['alloc_mib']:9.1f} MiB  "
                      f"peak {res['peak_rss_mib']:7.1f} MiB  {res['result_hash']}", flush=True)
    for base in map(int, args.bases.split(",")):
        for add in map(int, args.adds.split(",")):
            hs = {r["result_hash"] for r in out if r["base"] == base and r["add"] == add}
            if len(hs) != 1:
                print(f"RESULT MISMATCH base {base} add {add}: {hs}")
                return 1
    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("all modes give the same pop arrays")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
