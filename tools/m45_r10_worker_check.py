"""M4-5 R10 forecast pair worker lifecycle: timing at start / after a load / after a save, and leftovers after
repeated worker failures (ETS-M45-R10-WORKER-RECOVERY, verification only; the game is not changed by it).

All saves are test saves written to a fresh temporary folder; the player's own saves are never read or written.

  python tools/m45_r10_worker_check.py timing   [--repeat 25] [--fresh-repeat 10] [--json out.json]
      The Windows review's case (1836, Prussia, order 3,000 / 1,000 at W8), the W11 re-judgment week, from one W11
      test save. OFF = the default game; ON = ETS_M45_FORECAST_PAIR=1 with the entry point's thread budget.
      * warm        long-lived OFF and ON processes take turns (alternating order): a copy of the loaded W11 game
                    steps one week (the ON worker is ready)
      * after load  the same processes: the W11 save is loaded from disk, then the week is stepped at once
      * after save  the same processes: the loaded game is saved (test folder), then the week is stepped at once
      * first start a NEW process each run (OFF and ON alternating): load the W11 save and step at once; the ON
                    worker has just started and is not ready, so the week must run serially with no wait
      Reported: median / p95 / min, pair counters. Every run of every kind must give the same state hash.
      Expected (Linux, 4 cores, this candidate): warm and after-load/after-save ON ~15% below OFF with the pair used
      in every ON run; first start ON = OFF within noise (not_ready 1, used 0, no wait).

  python tools/m45_r10_worker_check.py failures [--count 6]
      One game process with the pair ON: a ready worker is killed while a whole start state is being written to it,
      ``--count`` times; then a worker that stops reading (POSIX: SIGSTOP; Windows: NtSuspendProcess) is waited for
      and killed; then the pair is shut down while a worker is still starting, three times. After each: this
      process's threads, open handles (Windows GetProcessHandleCount / Linux fds), memory, live worker processes.
      Expected: threads and handles back to the baseline after every failure (R9 on Windows: +1 thread and ~+11
      handles per error, 66 handles after six), memory flat, no worker left, failed_generations = count + 1,
      threads_not_ended 0, the stuck worker given up after the wait limit (2 s) and killed at once.

  Real app exit: python tools/m45_r9_app_pair_check.py (worker gone after the window closes).

Exit code 0 = every check passed.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIO = os.path.join(ROOT, "data", "scenario_1836.json")
KEYS = ("used", "submitted", "not_ready", "fallback_wait", "fallback_error", "fallback_stuck", "discarded")


def _p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]


def _rss_mb() -> float:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                            ("d", ctypes.c_size_t), ("e", ctypes.c_size_t), ("f", ctypes.c_size_t)]
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            k32 = ctypes.WinDLL("kernel32")
            psapi = ctypes.WinDLL("psapi")
            k32.GetCurrentProcess.argtypes = []
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
            psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
            return pmc.WorkingSetSize / 2 ** 20
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:  # noqa: BLE001
        pass
    return -1.0


# --------------------------------------------------------------------------------------------- game helpers
def _setup_game_imports():
    sys.path.insert(0, ROOT)
    from build.numba_cache import apply_forecast_pair_thread_budget

    apply_forecast_pair_thread_budget()  # exactly as build/m2_app.py, before Numba loads (no effect when OFF)
    import game.core.engine  # noqa: F401 - import order (game.economy alone first is circular)


def _prepare_host() -> bool:
    """ETS-M45 (user-approved, report 22.12): the host's one-time resource (kernel32.dll.mui, opened by the first
    sys.getwindowsversion() that multiprocessing's wait() makes at a rare moment) prepared and verified BEFORE any
    handle baseline of this check. Not prepared = 미검증 (the check fails). No gate or allowance changes."""
    from game.economy import handle_identity as HI

    r = HI.prepare_host_once()
    print(f"{'PASS' if r['ok'] else 'FAIL'} host one-time resource prepared before any baseline: {r['detail']}",
          flush=True)
    return r["ok"]


def _ai(core):
    from game.ai import evaluate_all_ai_countries

    pc = int(core.player_country_id)
    cmds = evaluate_all_ai_countries(core.create_snapshot(),
                                     [c for c in range(int(core.state.country_id.shape[0])) if c != pc])
    if cmds:
        core.enqueue_commands(cmds)


def _make_save(path: str) -> None:
    """Play 1836 to W11 with the review's order (pair OFF) and write the test save."""
    _setup_game_imports()
    from game.core.commands import PlaceReliefOrderCommand
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation
    from game.economy import relief_pilot as R

    core = SimulationCore.load_scenario(SCENARIO, relief_pilot=True)
    st = core.state
    pru = list(st.country_idx_to_code).index("PRU")
    core.set_player_country(pru)
    posen = list(st.region_idx_to_code).index(R.DISASTER_REGION_CODE)
    for w in range(11):
        if w == 8:
            core.enqueue_commands([PlaceReliefOrderCommand(pru, posen, 3000.0, 1000.0)])
        _ai(core)
        core.step_week()
    save_simulation(core, path)


class _Loader:
    def __init__(self):
        import game.core.experiment_save as ES
        from game.core.engine import SimulationCore

        self.ctx = ES.context_of(SimulationCore.load_scenario(SCENARIO, relief_pilot=True))

    def load(self, path: str):
        from game.core.persistence import load_simulation

        core = load_simulation(path, experiment=self.ctx)
        core.set_player_country(int(core.player_country_id))
        return core


def _step(core, pair) -> dict:
    """AI orders (not timed), then the week (timed)."""
    _ai(core)
    s0 = dict(pair.stats) if pair is not None else {}
    t0 = time.perf_counter()
    core.step_week()
    wall = (time.perf_counter() - t0) * 1000.0
    s1 = dict(pair.stats) if pair is not None else {}
    return {"wall_ms": wall, "hash": core.state.compute_state_hash(),
            "dispatch": repr(core.state.m45_relief["orders"][0].get("last_dispatch")),
            "pair": {k: s1.get(k, 0) - s0.get(k, 0) for k in KEYS} if pair is not None else {}}


# ------------------------------------------------------------------------------------------- timing children
def _child_long(save: str, tmp: str) -> int:
    _setup_game_imports()
    import copy

    from game.core.persistence import save_simulation
    from game.economy import forecast_pair as FP

    loader = _Loader()
    template = loader.load(save)
    pair = FP.session()
    if pair is not None:
        pair.wait_ready(300)  # this tool only: "warm" means a ready worker (the game itself never waits)
    w = copy.deepcopy(template)
    _step(w, pair)  # Numba and caches warm in this process
    print(json.dumps({"ready": True, "pair_on": pair is not None}), flush=True)
    n = 0
    for line in sys.stdin:
        kind = line.strip()
        if kind == "warm":
            core = copy.deepcopy(template)
        elif kind == "load":
            core = loader.load(save)
        elif kind == "save":
            core = loader.load(save)
            n += 1
            save_simulation(core, os.path.join(tmp, f"after_save_{os.getpid()}_{n}.sgs"))
        else:
            break
        print(json.dumps(_step(core, pair)), flush=True)
    FP.shutdown()
    return 0


def _child_fresh(save: str) -> int:
    t0 = time.perf_counter()
    _setup_game_imports()
    from game.economy import forecast_pair as FP

    core = _Loader().load(save)
    pair = FP.session()
    r = _step(core, pair)
    r["process_s"] = time.perf_counter() - t0
    print("RESULT " + json.dumps(r), flush=True)
    FP.shutdown()
    return 0


def _env(on: bool) -> dict:
    env = dict(os.environ)
    env.pop("ETS_M45_FORECAST_PAIR", None)
    env["ETS_M45_RELIEF_PILOT"] = "1"
    if on:
        env["ETS_M45_FORECAST_PAIR"] = "1"
    return env


def _read(p) -> dict:
    while True:
        line = p.stdout.readline()
        if not line:
            raise RuntimeError("child ended early")
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)


def _row(rs: list[dict]) -> dict:
    wall = [r["wall_ms"] for r in rs]
    return {"median_ms": statistics.median(wall), "p95_ms": _p95(wall), "min_ms": min(wall),
            "pair": {k: sum(r["pair"].get(k, 0) for r in rs) for k in KEYS}, "wall_ms": wall}


def timing(args) -> int:
    tmp = tempfile.mkdtemp(prefix="ets_m45_r10_")
    save = os.path.join(tmp, "W11.sgs")
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "--make-save", save], env=_env(False), cwd=ROOT,
                       capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not os.path.exists(save):
        print(r.stdout[-2000:], r.stderr[-3000:])
        return 1
    print(f"test save: {save}")
    out = {"repeat": args.repeat, "fresh_repeat": args.fresh_repeat, "kinds": {}}
    hashes = set()
    procs = {m: subprocess.Popen([sys.executable, os.path.abspath(__file__), "--child-long", save, tmp],
                                 env=_env(m == "ON"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 cwd=ROOT) for m in ("OFF", "ON")}
    try:
        for m, p in procs.items():
            _read(p)
        res = {(k, m): [] for k in ("warm", "load", "save") for m in procs}
        for i in range(args.repeat):
            for k in ("warm", "load", "save"):
                for m in (("OFF", "ON") if i % 2 == 0 else ("ON", "OFF")):
                    procs[m].stdin.write(k + "\n")
                    procs[m].stdin.flush()
                    x = _read(procs[m])
                    res[(k, m)].append(x)
                    hashes.add((x["hash"], x["dispatch"]))
    finally:
        for p in procs.values():
            try:
                p.stdin.close()
                p.wait(30)
            except Exception:  # noqa: BLE001
                p.kill()
    fresh = {"OFF": [], "ON": []}
    for i in range(args.fresh_repeat):
        for m in (("OFF", "ON") if i % 2 == 0 else ("ON", "OFF")):
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "--child-fresh", save], env=_env(m == "ON"),
                               cwd=ROOT, capture_output=True, text=True, timeout=1800)
            line = [x for x in r.stdout.splitlines() if x.startswith("RESULT ")]
            if not line:
                print(r.stderr[-3000:])
                return 1
            x = json.loads(line[-1][7:])
            fresh[m].append(x)
            hashes.add((x["hash"], x["dispatch"]))
    names = {"warm": "warm (ready worker)", "load": "right after a load", "save": "right after a save",
             "fresh": "first start (new process)"}
    ok = len(hashes) == 1
    for k in ("warm", "load", "save", "fresh"):
        rows = {m: _row(fresh[m] if k == "fresh" else res[(k, m)]) for m in ("OFF", "ON")}
        out["kinds"][k] = rows
        off, on = rows["OFF"], rows["ON"]
        n = len(off["wall_ms"])
        print(f"{names[k]:28s} n={n:2d}  OFF median {off['median_ms']:7.1f} p95 {off['p95_ms']:7.1f}   "
              f"ON median {on['median_ms']:7.1f} p95 {on['p95_ms']:7.1f}   "
              f"({100 * (on['median_ms'] - off['median_ms']) / off['median_ms']:+.1f}% / "
              f"{100 * (on['p95_ms'] - off['p95_ms']) / off['p95_ms']:+.1f}%)  ON pair {on['pair']}")
        if k in ("warm", "load", "save"):
            ok = ok and on["pair"]["used"] == n
        else:
            ok = ok and on["pair"]["used"] + on["pair"]["not_ready"] == n
    print("identical state hash and relief decision in every run of every kind:", len(hashes) == 1)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


# ---------------------------------------------------------------------------------------------- failures
def _suspend(pid: int) -> None:
    if sys.platform == "win32":
        import ctypes

        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x0800, False, int(pid))  # PROCESS_SUSPEND_RESUME
        if not h:
            raise OSError("OpenProcess failed")
        try:
            ntdll.NtSuspendProcess(h)
        finally:
            k32.CloseHandle(h)
    else:
        import signal

        os.kill(pid, signal.SIGSTOP)


def failures(args) -> int:
    import multiprocessing as mp

    _setup_game_imports()
    if not _prepare_host():
        return 1
    from game.core.engine import SimulationCore
    from game.economy import forecast_pair as FP

    FP.MAX_FAILURES = args.count + 10  # this check counts real failures past the give-up limit
    FP.set_enabled(False)
    core = SimulationCore.load_scenario(SCENARIO, relief_pilot=True)
    for _ in range(2):
        core.step_week()
    st = core.state
    week = int(st.current_week)
    FP.set_enabled(True, check_pool=False)

    def workers() -> int:
        # R12: the pair's own registry (its workers are no longer on multiprocessing.active_children); both counted
        return len(FP.live_workers()) + len([p for p in mp.active_children()
                                             if p.name.startswith("ets-m45-forecast-pair")])

    census: list = []
    objects: list = []  # R13: the pair's objects still existing at each measurement (all must be 0)

    def snap(ident) -> tuple:
        census.append(ident.census())  # every handle by kernel object against the fixed baseline ``ident``
        return threading.active_count(), FP.open_handles(), _rss_mb(), workers()

    def same(x, base, ident) -> bool:
        # the same threads; census_gate by kernel object against the fixed baseline (no new handle of the pair's
        # kinds left open; own kinds and Python locks' Semaphores exact; the same pipes; no kind above the baseline)
        return x[0] == base[0] and census[-1] is not None and not FP.census_gate(ident, [census[-1]])

    def pair_objects(timeout: float) -> dict:
        # R13: the pair's generations / sender threads / Process objects / pipe ends / un-joined threads / workers,
        # waited for (bounded) until all are 0, the pair's threads reclaimed and garbage collected between tries
        import gc

        t0 = time.time()
        while True:
            FP.reclaim(0.0)
            gc.collect()
            o = FP.live_objects()
            if not any(o.values()) or time.time() - t0 >= timeout:
                return o

    # R13 (CODEX-EVIDENCE): two FIXED baselines, both measured once before any case, neither moved afterwards:
    #   base_none  no session at all (after one clean generation: Linux keeps Python's one shared resource-tracker
    #              pipe; module state is warm);
    #   base_s     the same plus ONE idle session S, created once and never replaced. The repeated errors and the
    #              stuck worker run in S, so their measurements compare against base_s with the very same session
    #              lock; the cases that close sessions compare against base_none with no session left.
    # Before (R12/R13 up to 3710476) every measurement called FP.session(), which after a shutdown makes a NEW idle
    # session: on Windows its lock is a new Semaphore handle in place of the baseline session's (same count, other
    # identity), which the identity gate rightly reported. A measurement never creates a session now.
    session_box: list = [None]

    def settle(base, ident, keep_session: bool, timeout=5.0):
        """R13: back to a fixed baseline exactly (threads, total, every handle by identity), waited for at most
        ``timeout`` with the pair's threads reclaimed and garbage collected between tries; no tolerance. With
        ``keep_session`` the session must still be S (never replaced); else the session left by the case is closed
        first, once the pair's objects of its ended generations are all gone while it is still open."""
        import gc

        t0 = time.time()
        if keep_session:
            if FP._SESSION is not session_box[0]:
                objects.append({"session_replaced": 1})
        else:
            if FP._SESSION is not None:
                objects.append(pair_objects(timeout))  # in the still-open session: all 0 (no allowance)
            FP.shutdown()
            FP.set_enabled(True, check_pool=False)
        while True:
            FP.reclaim(0.0)
            gc.collect()
            x = snap(ident)
            o = FP.live_objects()  # R13: waited for too (a thread ending between reclaim and snap is joined next try)
            if (same(x, base, ident) and not any(o.values())) or time.time() - t0 >= timeout:
                break
            time.sleep(0.05)
        objects.append(o)
        return x

    # R12: measured without this tool's own references to ended sessions / generations (their Python locks are one
    # Semaphore handle each on Windows while referenced; that is not a leak of the pair). Variables are dropped
    # before every measurement below.

    s = FP.session()
    assert s.wait_ready(300), s.stats
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    s = None
    time.sleep(0.5)
    import gc

    FP.reclaim(FP.JOIN_S)
    gc.collect()
    # ETS-M45-R13-EXACT-HEAD-IDENTITY-EVIDENCE: each baseline is one identity baseline (kernel objects, diagnostic
    # references released and verified at the end), taken once
    ident_none = FP.identity_baseline()
    base_none = snap(ident_none)
    session_box[0] = FP.session()  # S: the one idle session of base_s (held by the pair's module, as in the game)
    time.sleep(0.5)
    s_over_none = ident_none.census()
    ident_s = FP.identity_baseline()
    base = snap(ident_s)
    base_census = census[-1]
    census.clear()
    objects.clear()
    for name, b in (("no session", ident_none), ("idle S", ident_s)):
        if b.problems:
            print(f"identity baseline ({name}) unavailable: 미검증 {b.problems}")
    print(f"baseline (no session)  threads {base_none[0]}  handles {base_none[1]}  RSS {base_none[2]:.0f} MiB  "
          f"workers {base_none[3]}")
    print(f"baseline (idle S)      threads {base[0]}  handles {base[1]}  RSS {base[2]:.0f} MiB  workers {base[3]}; "
          f"S over no session (by kernel object): new {FP.census_new(ident_none, s_over_none)}, "
          f"gone {FP.census_gone(ident_none, s_over_none)}; identity by {ident_s.how}; held by slot only (the system "
          f"refuses a reference) {ident_s.slot_only_kinds() or 'none'}")
    rows, row_census = [], []
    for i in range(args.count):
        s = FP.session()
        assert s is session_box[0] and s.wait_ready(300), s.stats
        gen = s._gen
        tok = s.prepare(st, week)  # a whole start state on its way
        gen.proc_kill()  # the worker dies mid-transfer (R12: through the pair's process lock)
        s.submit(tok, 104.0, None, None, 0.0, 0.0)
        s.take(tok, 104.0, 0.05)
        s.finish(tok, False)
        t0 = time.time()
        while not gen.reaped and time.time() - t0 < 10:
            s.ready()
            time.sleep(0.05)
        stats = dict(s.stats)
        s = gen = None
        x = settle(base, ident_s, True)
        rows.append(x)
        row_census.append(census[-1])
        print(f"after error {i + 1:2d}     threads {x[0]}  handles {x[1]}  RSS {x[2]:.0f} MiB  workers {x[3]}  "
              f"(failed generations {stats['failed_generations']}, threads not ended "
              f"{stats['threads_not_ended']}, last: {stats['last_error'][:50]})")
    # a worker that stops reading
    s = FP.session()
    assert s is session_box[0] and s.wait_ready(300), s.stats
    gen = s._gen
    _suspend(s.pid())
    tok = s.prepare(st, week)
    s.submit(tok, 104.0, None, None, 0.0, 0.0)
    t0 = time.perf_counter()
    got = s.take(tok, 104.0, 0.05)
    took = time.perf_counter() - t0
    stuck_pid, stuck_reaped, got_none = gen.pid, gen.reaped, got is None
    s = gen = got = None
    stuck = settle(base, ident_s, True)
    stuck_census = census[-1]
    stuck_ok = got_none and stuck_reaped and took < FP.MIN_WAIT_S + 1.0 and not FP.pid_alive(stuck_pid)
    print(f"stuck worker       gave up after {took:.2f} s, killed: {not FP.pid_alive(stuck_pid)}; "
          f"threads {stuck[0]}  handles {stuck[1]}  workers {stuck[3]}")
    # close S (its idle state is checked at once against base_none), then shut down while a worker is still starting
    session_box[0] = None
    closed = settle(base_none, ident_none, False)
    closed_census = census[-1]
    print(f"S closed           threads {closed[0]}  handles {closed[1]}  RSS {closed[2]:.0f} MiB  workers {closed[3]}")
    left = []
    for _ in range(3):
        s = FP.session()
        s.start_background()
        g = s._gen
        FP.shutdown()
        left.append(g.pid > 0 and FP.pid_alive(g.pid))
        FP.set_enabled(True, check_pool=False)
        s = g = None
    end = settle(base_none, ident_none, False)
    end_census = census[-1]
    print(f"shutdown while starting x3: worker left {any(left)}; threads {end[0]}  handles {end[1]}  "
          f"RSS {end[2]:.0f} MiB  workers {end[3]}")
    FP.shutdown()
    fin = settle(base_none, ident_none, False)
    fin_census = census[-1]
    print(f"after shutdown     threads {fin[0]}  handles {fin[1]}  RSS {fin[2]:.0f} MiB  workers {fin[3]}")
    tol = 0  # R13: exact on every platform (R12 let Windows differ by 2: the un-joined sender thread's lock, fixed)
    in_s = [(r, base, ident_s, c) for r, c in zip(rows + [stuck], row_census + [stuck_census])]
    no_s = [(r, base_none, ident_none, c) for r, c in ((closed, closed_census), (end, end_census), (fin, fin_census))]
    # R11: a count that cannot be measured (-1) is 미검증 and fails; R10 let -1 against -1 pass
    measured = all(r[1] >= 0 and r[2] >= 0 for r in [base_none, base] + rows + [stuck, closed, end, fin])
    if not measured:
        print("handle / memory count unavailable on this platform: 미검증")
    # R13: no total above its baseline (tol 0); a total below it is only a kind the host closed (printed below)
    flat = measured and all(r[0] == b[0] and r[1] - b[1] <= tol and r[3] == 0 for r, b, _, _ in in_s + no_s)
    host = [FP.census_host_closed(bc, c) for _, _, bc, c in in_s + no_s]
    print(f"closed by the host itself (baseline handles no longer referring to their object, kinds other than the "
          f"pair's own): {[h for h in host if h] or 'none'}")
    replaced = [FP.census_host_replaced(bc, c) for _, _, bc, c in in_s + no_s]
    print(f"replaced by the host itself (new handles of kinds the pair never opens, within their baseline count; *: "
          f"the same slot, another object): {[h for h in replaced if h] or 'none'}")
    growth = max(0, rows[-1][1] - rows[0][1]) if rows else 0
    rss_growth = fin[2] - base_none[2]
    # R12/R13: per handle: none new left open, the pair's own kinds and Semaphores exact, the same pipes
    per_kind = [f"in S: {p}" for p in FP.census_gate(ident_s, row_census + [stuck_census])] + \
        [f"no session: {p}" for p in FP.census_gate(ident_none, [closed_census, end_census, fin_census])]
    print(f"handles by kernel object: baseline {ident_none.kinds}; after: "
          f"{fin_census['kinds'] if fin_census else None}; problems: {per_kind or 'none'}")
    from game.economy import handle_identity as HI

    if per_kind:  # report only (after every measurement): what each new handle left open refers to
        for name, bc, c in (("in S", ident_s, stuck_census), ("no session", ident_none, fin_census)):
            d = bc.describe_new(c)
            if d:
                print(f"new handles described ({name}, last measurement): {d}")
    rels = [ident_s.close(), ident_none.close()]
    released = all(r["ok"] for r in rels) and HI.held_references() == 0
    print(f"diagnostic references released (idle S, no session): "
          f"{[(r['held'], r['released'], r['errors'] or 'no errors', r['left'] or 'none open') for r in rels]}; "
          f"held now {HI.held_references()}")
    # R13: no generation, sender thread, worker Process, pipe end or un-joined thread of the pair still exists
    zero_objects = bool(objects) and all(not any(o.values()) for o in objects)
    print(f"pair objects still existing at each measurement (R13): "
          f"{[o for o in objects if any(o.values())] or 'none'}")
    ok = measured and flat and growth <= tol and stuck_ok and not any(left) and rss_growth < 20.0 and not per_kind \
        and zero_objects and released
    print(f"threads/handles back to baseline after every case: {flat}; handle growth error 1 -> {args.count}: "
          f"{growth}; RSS change {rss_growth:+.0f} MiB; stuck worker handled: {stuck_ok}")
    print("RESULT:", "PASS" if ok else ("FAIL (미검증)" if not measured else "FAIL"))
    return 0 if ok else 1


def main() -> int:
    for f in (sys.stdout, sys.stderr):  # Korean words (미검증): a Windows console code page cannot print them
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    if len(sys.argv) > 1 and sys.argv[1] == "--make-save":
        _make_save(sys.argv[2])
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "--child-long":
        return _child_long(sys.argv[2], sys.argv[3])
    if len(sys.argv) > 1 and sys.argv[1] == "--child-fresh":
        return _child_fresh(sys.argv[2])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("timing")
    t.add_argument("--repeat", type=int, default=25)
    t.add_argument("--fresh-repeat", type=int, default=10)
    t.add_argument("--json", default="")
    f = sub.add_parser("failures")
    f.add_argument("--count", type=int, default=6)
    args = ap.parse_args()
    return timing(args) if args.cmd == "timing" else failures(args)


if __name__ == "__main__":
    sys.exit(main())
