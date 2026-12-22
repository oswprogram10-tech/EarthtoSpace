"""ETS-M45-R14-THREAD-ORIGIN: which action starts a system thread that stays, and keeps a Thread / Event handle -
OBSERVATION ONLY (never a verdict, never an exception: nothing here is read by a gate, and nothing is allowed away).

The independent Windows 11 review (build 26300, CPython 3.12.9) saw R11 ``--count 6`` leave 14 new Event / Thread
handles (threads starting in ``combase.dll`` / ``ntdll.dll``), the same objects 60 s later, on the review base and on
the candidate alike; ``--count 1`` / ``--count 3`` passed. This tool runs each candidate action in a FRESH process (so
a once-per-process start is seen once), measures against an identity baseline taken just before it, runs it again,
and measures once more after a wait:

* new threads of the process (thread id, creation time, start ``module+offset``, state and wait reason; no handle is
  opened to list them) after the 1st run, after the 2nd run and after the wait: a fixed set held for the process
  lifetime appears once and stays; a leak grows with every run;
* new handles by kind (by kernel object), and each new Thread / Event handle described (its thread, its start, its
  place between the marks around the action).

Usage (repository root):
    python tools/m45_thread_origin_observe.py --matrix [--repeat 2] [--linger 5]
    python tools/m45_thread_origin_observe.py --trigger com_mta     (one trigger, in this process)

Not Windows: it runs as a dry run (thread ids only, no start addresses; COM / WMI / thread-pool triggers are reported 미검증, not run).
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN = sys.platform == "win32"


def _r10():
    spec = importlib.util.spec_from_file_location("m45_r10_worker_check",
                                                  os.path.join(ROOT, "tools", "m45_r10_worker_check.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------ triggers
class NotRun(Exception):
    """The action did not run (not this platform, refused, not completed): that run is 미검증, never "nothing new"."""
def _sleep_thread(state):
    """Positive control: a thread started here at a known address (kernel32 Sleep, 200 ms) and its handle closed after
    it ended: nothing may stay."""
    if not WIN:
        raise NotRun("not Windows")
    import ctypes
    from ctypes import wintypes as wt

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k.GetModuleHandleW.restype = wt.HMODULE
    k.GetProcAddress.argtypes = [wt.HMODULE, ctypes.c_char_p]
    k.GetProcAddress.restype = ctypes.c_void_p
    k.CreateThread.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                               ctypes.POINTER(wt.DWORD)]
    k.CreateThread.restype = wt.HANDLE
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k.CloseHandle.argtypes = [wt.HANDLE]
    tid = wt.DWORD()
    h = k.CreateThread(None, 0, k.GetProcAddress(k.GetModuleHandleW("kernel32"), b"Sleep"), ctypes.c_void_p(200), 0,
                       ctypes.byref(tid))
    k.WaitForSingleObject(h, 10000)
    k.CloseHandle(h)
    return f"thread {tid.value} ran and ended, handle closed"


def _com(state, mode):
    if not WIN:
        raise NotRun("not Windows")
    import ctypes

    ole = ctypes.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    ole.CoInitializeEx.restype = ctypes.c_long
    hr = ole.CoInitializeEx(None, mode)
    if hr < 0:  # e.g. RPC_E_CHANGED_MODE: this thread is already in another apartment; nothing to uninitialize
        raise NotRun(f"CoInitializeEx({mode}) refused, HRESULT 0x{hr & 0xFFFFFFFF:08x}")
    ole.CoUninitialize()  # S_OK or S_FALSE: one uninitialize for each successful initialize
    return f"CoInitializeEx({mode}) HRESULT 0x{hr & 0xFFFFFFFF:08x} / CoUninitialize"


def _wmi(state):
    if not WIN:
        raise NotRun("not Windows")
    import _wmi

    return _wmi.exec_query("SELECT Version FROM Win32_OperatingSystem")[:60]


def _platform_fresh(state):
    import platform

    platform._uname_cache = None
    return f"{platform.uname().release} {platform.win32_ver()[1] if WIN else ''}"


def _thread_pool(state):
    """``QueueUserWorkItem`` on the system thread pool. Exact per run: one callback object kept alive for the whole
    process (a queued item may still run after a wait gives up), each run queues its own number as the context and
    waits for exactly that number to be reported by the callback; queued False or that number not reported = not
    run (미검증)."""
    if not WIN:
        raise NotRun("not Windows")
    import ctypes
    import threading

    if "tp_cb" not in state:
        raise NotRun("callback not prepared before the baseline")
    state["tp_next"] += 1
    run = state["tp_next"]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.QueueUserWorkItem.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    k.QueueUserWorkItem.restype = ctypes.c_int
    queued = bool(k.QueueUserWorkItem(ctypes.cast(state["tp_cb"], ctypes.c_void_p), ctypes.c_void_p(run), 0))
    if not queued:
        raise NotRun(f"QueueUserWorkItem returned False, error {ctypes.get_last_error()}")
    t0 = time.time()
    while time.time() - t0 < 10:
        with state["tp_lock"]:
            tid = state["tp_ran"].get(run)
        if tid is not None:
            return f"QueueUserWorkItem True, item {run} ran on thread {tid}"
        time.sleep(0.01)
    raise NotRun(f"QueueUserWorkItem True but item {run} not run within 10 s")


def _thread_pool_prepare(state) -> None:
    """Before the baseline (its lock is a Semaphore handle on Windows, not the action's): the callback and its record."""
    import ctypes
    import threading

    state.update(tp_ran={}, tp_lock=threading.Lock(), tp_next=0)

    def callback(context):
        with state["tp_lock"]:
            state["tp_ran"][int(context or 0)] = threading.get_native_id()
        return 0

    state["tp_cb"] = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(callback)


def _mp(state, kill):
    import multiprocessing as mp

    p = mp.get_context("spawn").Process(target=time.sleep, args=(5 if kill else 0.1,), daemon=True)
    p.start()
    if kill:
        time.sleep(0.5)
        p.kill()
    p.join(30)
    code = p.exitcode
    p.close()
    return f"spawned, {'killed' if kill else 'ended'}, exit {code}"


def _mp_wait(state):
    import multiprocessing.connection as mpc
    from multiprocessing import Pipe

    r, w = Pipe(duplex=False)
    w.send_bytes(b"x")
    ready = mpc.wait([r], 5)
    data = r.recv_bytes()
    r.close()
    w.close()
    return f"wait() ready {bool(ready)}, received {data!r}"


def _game(state):
    if "T" not in state:
        T = _r10()
        T._setup_game_imports()
        tmp = tempfile.mkdtemp(prefix="ets_m45_r14_")
        save = os.path.join(tmp, "W11.sgs")
        T._make_save(save)
        state.update(T=T, template=T._Loader().load(save))
    return state["T"], state["template"]


def _game_week_off(state):
    import copy

    T, template = _game(state)
    from game.economy import forecast_pair as FP

    FP.set_enabled(False)
    r = T._step(copy.deepcopy(template), None)
    return f"W11 week with the pair OFF, hash {r['hash'][:12]}"


def _pair_cycle(state):
    import copy

    T, template = _game(state)
    from game.economy import forecast_pair as FP

    FP.set_enabled(True, check_pool=False)
    s = FP.session()
    ready = s.wait_ready(300)
    r = T._step(copy.deepcopy(template), s)
    used = s.stats.get("used", 0)
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    s = None
    for _ in range(100):
        FP.reclaim(0.0)
        if not any(FP.live_objects().values()):
            break
        time.sleep(0.05)
    return f"pair session ready {ready}, W11 hash {r['hash'][:12]}, answers used {used}, shut down"


TRIGGERS = {
    "none": lambda s: "nothing done",
    "create_thread_sleep": _sleep_thread,
    "com_mta": lambda s: _com(s, 0),
    "com_sta": lambda s: _com(s, 2),
    "wmi_query": _wmi,
    "platform_fresh": _platform_fresh,
    "thread_pool_work": _thread_pool,
    "mp_spawn_join": lambda s: _mp(s, False),
    "mp_spawn_kill": lambda s: _mp(s, True),
    "mp_pipe_wait": _mp_wait,
    "game_week_off": _game_week_off,
    "pair_cycle": _pair_cycle,
}
_GAME = ("game_week_off", "pair_cycle")


# ------------------------------------------------------------------------------------------------ one trigger
def _utf8_output() -> None:
    """Korean words (미검증): a Windows console code page (cp1252 on the runner) cannot print them; every mode,
    the matrix's own process included (6a6ac2a: the matrix stopped at the first 미검증 line it relayed)."""
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def run_trigger(name: str, repeat: int, linger: float) -> int:
    sys.path.insert(0, ROOT)
    os.environ.pop("ETS_M45_FORECAST_PAIR", None)
    os.environ["ETS_M45_RELIEF_PILOT"] = "1"
    import game.core.engine  # noqa: F401 - import order (game.core before game.economy)
    from game.economy import handle_identity as HI
    from game.economy import thread_origin as TO

    state: dict = {}
    if name in _GAME:
        _game(state)  # the game loaded before the baseline: its own threads are not the action's
    if name == "thread_pool_work" and WIN:
        _thread_pool_prepare(state)
    import gc

    gc.collect()
    b = HI.Baseline()
    threads0, why0 = TO.threads()
    print(f"{name}: baseline problems {b.problems or 'none'}; threads {len(threads0) if threads0 else why0}",
          flush=True)
    done = 0
    try:
        prev = threads0
        for i in range(repeat):
            TO.mark(f"{name} run {i + 1} start")
            try:
                res = TRIGGERS[name](state)
                done += 1
            except NotRun as e:
                res = f"미검증: not run ({e})"
            except Exception as e:  # noqa: BLE001
                res = f"미검증: not run (raised {type(e).__name__}: {e})"
            TO.mark(f"{name} run {i + 1} end")
            time.sleep(0.5)
            gc.collect()
            _report(name, f"after run {i + 1} ({res})", b, threads0, prev, TO)
            prev = TO.threads()[0]
        if linger > 0:
            time.sleep(linger)
            gc.collect()
            _report(name, f"after {linger:.0f} s more", b, threads0, prev, TO)
    finally:
        rel = b.close()
    print(f"{name}: diagnostic references released {rel['released']}/{rel['held']}, errors {rel['errors'] or 'none'}",
          flush=True)
    measured = not b.problems and threads0 is not None
    # one line the matrix reads: how many runs actually ran, and whether the baseline was measured
    print(f"TRIGGER-RESULT {name} ran {done}/{repeat} measured {measured}", flush=True)
    return 0


def _report(name, when, b, threads0, prev, TO) -> None:
    c = b.census()
    rows = b.new(c) if c is not None else None
    kinds: dict = {}
    for _slot, kind, _d in rows or []:
        kinds[kind] = kinds.get(kind, 0) + 1
    now, why = TO.threads()
    new_all = TO.new_threads(threads0, now)
    new_here = TO.new_threads(prev, now)
    mods: dict = {}
    for t in new_all:
        m = TO.module_of(t.get("win32_start")).split("+")[0]
        mods[m] = mods.get(m, 0) + 1
    print(f"  {name} {when}: new handles since the baseline {kinds if rows is not None else '미검증'}; new threads "
          f"since the baseline {len(new_all) if now is not None else '미검증 ' + why} by start module {mods}, of "
          f"them new in this step {len(new_here)}", flush=True)
    for t in new_here:
        p = TO.place(t.get("create"))
        print(f"    new {TO.thread_text(t)}; after {p.get('after_mark')!r} (+{p.get('ms_after_it', 0):.1f} ms)",
              flush=True)
    for r in b.describe_new(c) if c is not None else []:
        if r[1] in ("Thread", "Event"):
            print(f"    handle {r[0]} {r[1]} {r[2]}: {r[3]}", flush=True)


def matrix(repeat: int, linger: float) -> int:
    """Every trigger in its own process. "complete" (every process ran to its end) is reported apart from "ran" (every
    run of the action actually ran, on a measured baseline): a trigger that did not run is 미검증, never "nothing"."""
    ran_all, unverified, failed = [], [], []
    for name in TRIGGERS:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--trigger", name, "--repeat", str(repeat),
                            "--linger", str(linger)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=1200, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        out = (r.stdout or "").rstrip()
        print(out if out else f"{name}: no output", flush=True)
        res = [x.split() for x in out.splitlines() if x.startswith("TRIGGER-RESULT ")]
        if r.returncode or not res:
            failed.append(name)
            print(f"{name}: exit {r.returncode} {(r.stderr or '')[-600:]}", flush=True)
            continue
        # TRIGGER-RESULT name ran k/n measured True
        k, n = res[-1][3].split("/")
        (ran_all if k == n and res[-1][5] == "True" else unverified).append(f"{name} {k}/{n}")
    print(f"matrix complete: {len(TRIGGERS) - len(failed)} of {len(TRIGGERS)} processes ran to their end"
          f"{' (did not: ' + ', '.join(failed) + ')' if failed else ''}", flush=True)
    print(f"triggers that ran every time on a measured baseline: {', '.join(ran_all) or 'none'}", flush=True)
    print(f"미검증 (an action did not run every time, or the baseline was not measured): "
          f"{', '.join(unverified) or 'none'}", flush=True)
    print("observation (not a verdict)", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--matrix", action="store_true")
    ap.add_argument("--trigger", choices=sorted(TRIGGERS))
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--linger", type=float, default=5.0)
    a = ap.parse_args()
    _utf8_output()
    if a.trigger:
        return run_trigger(a.trigger, a.repeat, a.linger)
    return matrix(a.repeat, a.linger)


if __name__ == "__main__":
    sys.exit(main())
