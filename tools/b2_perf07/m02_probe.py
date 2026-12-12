"""B2-PERF-07 copy of the B2-PERF-06 probe (unchanged measurement; the runner gives every run its own path).

B2-PERF-06 FIX06-02: test_ai_tick_overhead's measurement (same core, seed, 3 warm-up weeks, gc.collect + gc.freeze,
100 weeks, one perf_counter span around create_snapshot + evaluate_all_ai_countries) with per-week diagnostics.

Inside the timed span only one extra perf_counter (snapshot/AI split) and the thread CPU reads at both ends are added;
every other probe runs outside it.
Per week: wall, snapshot and AI wall, thread CPU (Windows QueryThreadCycleTime cycles; Linux CLOCK_THREAD_CPUTIME_ID),
context switches of this thread (Windows NtQuerySystemInformation; Linux getrusage RUSAGE_THREAD), GC collections
inside the span (gc.callbacks), allocated-block delta, cgroup throttling delta (Linux).
Per run: system CPU busy share (Windows GetSystemTimes; Linux /proc/stat), load average (Linux), CPU clock (Windows
CallNtPowerInformation), job-object CPU rate limit (Windows) or cgroup cpu.max (Linux), priority, affinity.

    python -I m02_probe.py ROOT OUT.json [--label TEXT] [--ctx-week]
"""
import ctypes, gc, json, os, statistics as S, sys, time
from pathlib import Path

root = Path(sys.argv[1]); out = Path(sys.argv[2])
label = sys.argv[sys.argv.index("--label") + 1] if "--label" in sys.argv else ""
CTX_WEEK = "--ctx-week" in sys.argv  # per-week context switches (Windows: ~5 ms per read outside the span, so a separate sub-series)
sys.path[:0] = [str(root), str(root / "tests")]
import numpy as np
import game.core
assert Path(game.core.__file__).resolve().parents[2] == root.resolve()
from game.ai import evaluate_all_ai_countries
from test_ai_m2 import _build_m2_five_power_core

WIN = os.name == "nt"
if WIN:
    import ctypes.wintypes as wt
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    k32.GetCurrentThread.restype = wt.HANDLE
    k32.GetCurrentProcess.restype = wt.HANDLE
    k32.QueryThreadCycleTime.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_ulonglong)]
    k32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
    k32.GetPriorityClass.argtypes = [wt.HANDLE]
    k32.GetProcessAffinityMask.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
    k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    _TH = k32.GetCurrentThread()
    _TID = k32.GetCurrentThreadId()
    _PID = os.getpid()
    _cyc = ctypes.c_ulonglong()

    def cpu_now():
        k32.QueryThreadCycleTime(_TH, ctypes.byref(_cyc))
        return _cyc.value  # cycles

    _buf = ctypes.create_string_buffer(4 << 20)

    _U32, _U64 = ctypes.c_uint32, ctypes.c_uint64

    def ctx_now():
        """(context switches, kernel 100ns, user 100ns) of this thread from SystemProcessInformation (read in place)."""
        global _buf
        n = ctypes.c_ulong()
        while ntdll.NtQuerySystemInformation(5, _buf, len(_buf), ctypes.byref(n)) == 0xC0000004 - (1 << 32):
            _buf = ctypes.create_string_buffer(len(_buf) * 2)
        off = 0
        while True:
            nxt = _U32.from_buffer(_buf, off).value
            if _U64.from_buffer(_buf, off + 80).value == _PID:
                t = off + 256
                for _ in range(_U32.from_buffer(_buf, off + 4).value):
                    if _U64.from_buffer(_buf, t + 48).value == _TID:
                        return (_U32.from_buffer(_buf, t + 64).value, _U64.from_buffer(_buf, t).value,
                                _U64.from_buffer(_buf, t + 8).value)
                    t += 80
                return None
            if nxt == 0:
                return None
            off += nxt

    class FT(ctypes.Structure):
        _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]

    def sys_times():
        i, k, u = FT(), FT(), FT()
        k32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
        v = lambda f: (f.hi << 32) | f.lo
        return v(i), v(k), v(u)

    def busy_share(a, b):
        idle = b[0] - a[0]; tot = (b[1] - a[1]) + (b[2] - a[2])
        return round(1 - idle / tot, 4) if tot else None

    def throttle_now():
        return None

    def env():
        e = {}
        class PPI(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulong) for n in ("Number", "MaxMhz", "CurrentMhz", "MhzLimit", "MaxIdleState", "CurrentIdleState")]
        ncpu = os.cpu_count()
        arr = (PPI * ncpu)()
        try:
            ctypes.WinDLL("powrprof").CallNtPowerInformation(11, None, 0, arr, ctypes.sizeof(arr))
            e["cpu_mhz_current"] = [p.CurrentMhz for p in arr]; e["cpu_mhz_max"] = arr[0].MaxMhz; e["cpu_mhz_limit"] = [p.MhzLimit for p in arr]
        except Exception as x:
            e["cpu_mhz_error"] = repr(x)
        injob = wt.BOOL()
        k32.IsProcessInJob(k32.GetCurrentProcess(), None, ctypes.byref(injob))
        e["in_job_object"] = bool(injob.value)
        info = (ctypes.c_ulong * 2)()
        ok = k32.QueryInformationJobObject(None, 15, info, ctypes.sizeof(info), None) if injob.value else 0
        e["job_cpu_rate_control"] = {"flags": info[0], "rate_or_weight": info[1]} if ok else None
        e["priority_class"] = hex(k32.GetPriorityClass(k32.GetCurrentProcess()))
        pm, sm = ctypes.c_size_t(), ctypes.c_size_t()
        k32.GetProcessAffinityMask(k32.GetCurrentProcess(), ctypes.byref(pm), ctypes.byref(sm))
        e["affinity_mask"] = hex(pm.value); e["system_mask"] = hex(sm.value)
        return e
else:
    import resource

    def cpu_now():
        return time.thread_time_ns()

    def ctx_now():
        r = resource.getrusage(resource.RUSAGE_THREAD)
        return r.ru_nvcsw, r.ru_nivcsw

    def sys_times():
        f = open("/proc/stat").readline().split()[1:]
        v = list(map(int, f))
        return v[3] + v[4], sum(v), 0

    def busy_share(a, b):
        tot = b[1] - a[1]
        return round(1 - (b[0] - a[0]) / tot, 4) if tot else None

    def _cg(name):
        for p in ("/sys/fs/cgroup/" + name,):
            try:
                return open(p).read()
            except OSError:
                return None

    def throttle_now():
        t = _cg("cpu.stat")
        if not t:
            return None
        d = dict(l.split() for l in t.splitlines() if l.strip())
        return int(d.get("nr_throttled", 0)), int(d.get("throttled_usec", 0))

    def env():
        e = {"cpu_max": (_cg("cpu.max") or "").strip(), "affinity": sorted(os.sched_getaffinity(0)), "nice": os.nice(0)}
        try:
            e["loadavg"] = open("/proc/loadavg").read().split()[:3]
        except OSError:
            pass
        return e

# --- GC events -------------------------------------------------------------------------------------------------
gc_events = []
_gc_t = {}


def _gc_cb(phase, info):
    t = time.perf_counter()
    if phase == "start":
        _gc_t["s"] = t
    else:
        gc_events.append((info["generation"], _gc_t.get("s", t), t, info.get("collected", 0)))


gc.callbacks.append(_gc_cb)

env_before = env(); st0 = sys_times(); ctx_run0 = ctx_now(); thr_run0 = throttle_now(); t_run0 = time.perf_counter()
core = _build_m2_five_power_core(seed=0x5EED_2035); cids = list(range(5))
for _ in range(3):
    snap = core.create_snapshot(); core.enqueue_commands(evaluate_all_ai_countries(snap, cids)); core.step_week()
gc.collect(); gc.freeze()
weeks = []
try:
    for wk in range(100):
        ctx0 = ctx_now() if CTX_WEEK or not WIN else None; thr0 = throttle_now(); ab0 = sys.getallocatedblocks(); ng = len(gc_events)
        c0 = cpu_now()
        t0 = time.perf_counter()
        snap = core.create_snapshot()
        tm = time.perf_counter()
        cmds = evaluate_all_ai_countries(snap, cids)
        t1 = time.perf_counter()
        c1 = cpu_now()
        ab1 = sys.getallocatedblocks(); ctx1 = ctx_now() if CTX_WEEK or not WIN else None; thr1 = throttle_now()
        g = [(gen, round((b - a) * 1000, 4)) for gen, a, b, _ in gc_events[ng:] if a >= t0 and b <= t1]
        weeks.append({"week": wk, "wall_ms": (t1 - t0) * 1000, "snap_ms": (tm - t0) * 1000, "ai_ms": (t1 - tm) * 1000,
                      "cpu_raw": c1 - c0, "ctx": None if ctx0 is None or ctx1 is None else [b - a for a, b in zip(ctx0, ctx1)],
                      "gc_in_span": g, "alloc_blocks_delta": ab1 - ab0,
                      "throttle_delta": None if thr0 is None else [b - a for a, b in zip(thr0, thr1)]})
        core.enqueue_commands(cmds); core.step_week()
finally:
    gc.unfreeze()
t_run1 = time.perf_counter(); st1 = sys_times(); ctx_run1 = ctx_now(); thr_run1 = throttle_now(); env_after = env()
gc.callbacks.remove(_gc_cb)

wall = [w["wall_ms"] for w in weeks]
if WIN:  # cycles -> ms with this run's own rate (median cycles per ms over all weeks)
    rate = S.median(w["cpu_raw"] / w["wall_ms"] for w in weeks if w["wall_ms"] > 0)
    for w in weeks:
        w["cpu_ms"] = w["cpu_raw"] / rate
    cpu_unit = f"QueryThreadCycleTime cycles; cpu_ms = cycles / run median cycles-per-wall-ms ({rate:.0f})"
else:
    for w in weeks:
        w["cpu_ms"] = w["cpu_raw"] / 1e6
    cpu_unit = "CLOCK_THREAD_CPUTIME_ID ns"
res = {"label": label, "ctx_week": CTX_WEEK or not WIN, "root": root.name, "platform": sys.platform, "python": sys.version.split()[0], "numpy": np.__version__,
       "cpu_unit": cpu_unit, "env_before": env_before, "env_after": env_after,
       "system_busy_share_run": busy_share(st0, st1), "run_wall_s": t_run1 - t_run0,
       "ctx_run_delta": None if ctx_run0 is None or ctx_run1 is None else [b - a for a, b in zip(ctx_run0, ctx_run1)],
       "throttle_run_delta": None if thr_run0 is None else [b - a for a, b in zip(thr_run0, thr_run1)],
       "mean_ms": S.mean(wall), "median_ms": S.median(wall), "p95_ms": float(np.percentile(wall, 95)), "max_ms": max(wall),
       "pass_mean_lt_2": S.mean(wall) < 2.0, "pass_max_lt_8": max(wall) < 8.0,
       "gc_events_total": len(gc_events), "weeks": weeks}
out.write_text(json.dumps(res), encoding="utf-8")
print(label, root.name, round(res["mean_ms"], 3), round(res["max_ms"], 3), res["system_busy_share_run"])
