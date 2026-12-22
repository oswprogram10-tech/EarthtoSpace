"""M4-5 R12 forecast pair: process-isolated stress of worker ends before and after ready, timeouts and reuse
(ETS-M45-R12-WINDOWS-WORKER-CLOSE, verification only; the game is not changed by it).

Every case runs in a fresh Python process of its own (a crash in one case cannot hide in, or be caused by, another
case's leftovers). In it: one clean worker generation, then the baseline (threads, handles by kind, memory); then the
case N times; after every iteration the process must come back to the baseline:

* no worker left (the pair's registry ``live_workers`` and multiprocessing's children), no pair thread left, the
  same number of threads;
* handles by KERNEL OBJECT (``forecast_pair.identity_baseline``: Windows NtCompareObjects / CompareObjectHandles,
  Linux kcmp, against a diagnostic reference to each baseline handle; a slot number, type and access is not an
  identity): no new handle of the pair's kinds, the pair's own kinds exactly back, no kind above the baseline (no
  allowance; a handle the host opens and closes by itself is only waited for, a bounded time); a host-side
  replacement of a kind the pair never opens is listed, never counted away; the diagnostic references are all
  released and verified at the end;
* (R13) no generation, sender thread, worker Process object, pipe end or un-joined thread of the pair still exists
  (``forecast_pair.live_objects``) once this tool dropped its own references;
* the counters of the case exactly as expected (a death or an error counted once, the warm-up never an error);
* no exception in any thread (``threading.excepthook``), faulthandler on; a crash of the case process (for example
  Windows 0xC0000008) fails it with its exit code;
* memory growth under 20 MiB.

Cases:
  off             (R13) OFF control: no pair, no worker at all; the same 104-week projection the pair cases send (1836
                  at W2, the start state of every case here; the real W11 week OFF is in m45_r11_pre_ready_check.py)
                  and the same kind of waits: which baseline handles the host closes or replaces by itself
  pre_close       shutdown before ready (the worker starting or warming)
  pre_death       worker killed before ready: one death, no fallback_error
  post_death      ready worker killed right after an answer was asked: fallback_error +1, one death
  post_close      ready worker shut down politely: no failure
  post_timeout    wait limit 0 while the worker computes: fallback_wait +1, one timeout
  frozen          ready worker suspended (Windows NtSuspendProcess, POSIX SIGSTOP): given up after the wait limit
  warm_reuse      one warm worker serves N calls in a row: every answer used, byte for byte the serial projection;
                  (R13) after every call threads and every kind of handle exactly as before the first call
  concurrent      three threads waiting on / polling the worker and one starting other processes and listing
                  children while it is killed and ended (the shape of the Windows R11 0xC0000008 crash)

    python tools/m45_r12_isolated_stress.py [--count 6] [--cases pre_close,post_death,...] [--json out.json]
    python tools/m45_r12_isolated_stress.py --probe     # what each kind of handle is made of, measured here;
                                                         # and (R13) ended generations held 0-1-2-1-0, three times

The process is measured without this tool's own references to ended sessions / generations (their Python locks are
one Semaphore handle each on Windows while referenced, which is not a leak of the pair).

A census that cannot be measured fails as 미검증 (unverified); it never passes. Exit code 0 = every case passed.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import importlib.util
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES = ("off", "pre_close", "pre_death", "post_death", "post_close", "post_timeout", "frozen", "warm_reuse",
         "concurrent")
KEYS = ("spawned", "ready", "not_ready", "used", "submitted", "fallback_wait", "fallback_error", "fallback_stuck",
        "failed_generations", "ended_death", "ended_error", "ended_timeout", "ended_stuck", "closed_generations",
        "threads_not_ended", "processes_not_ended")


def _r10():
    spec = importlib.util.spec_from_file_location("m45_r10_worker_check",
                                                  os.path.join(ROOT, "tools", "m45_r10_worker_check.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _h(out) -> str:
    import numpy as np

    h = hashlib.sha256()
    for x in out[:4] + (out[5],):
        h.update(np.ascontiguousarray(x).tobytes())
    h.update(repr((out[4], out[6])).encode())
    return h.hexdigest()


# --------------------------------------------------------------------------------------------- one case process
def _utf8_output() -> None:
    """Korean words (미검증) in the output: a Windows console code page (cp1252) cannot print them."""
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def probe() -> int:
    """What each kind of handle in the census is made of, measured here (ETS-M45-R12, objective evidence for telling
    the pair's own handles from the runtime's): the census change while N objects of one sort are alive, and after
    they are dropped. Expected on Windows (CPython 3.12): a pipe = 2 File; a started process = 1 Process until closed;
    a threading.Lock / Event / queue.Queue = 1 / 1 / 1 Semaphore (the runtime's emulated condition variable) while
    the object lives; on Linux a pipe = 2 pipe descriptors and locks open nothing."""
    import gc
    import multiprocessing as mp
    import queue

    sys.path.insert(0, ROOT)
    import game.core.engine  # noqa: F401 - import order
    from game.economy import forecast_pair as FP
    from game.economy import handle_identity  # noqa: F401 - loaded before any baseline (its own lock is a Semaphore)

    prep = handle_identity.prepare_host_once()  # before any measurement (report 22.12); not prepared = 미검증
    print(f"{'PASS' if prep['ok'] else 'FAIL'} host one-time resource prepared before any baseline: "
          f"{prep['detail']}", flush=True)
    if not prep["ok"]:
        return 1

    def kinds():
        gc.collect()
        c = FP.handle_census()
        return None if c is None else dict(c["kinds"])

    def diff(a, b):
        return {k: b.get(k, 0) - a.get(k, 0) for k in sorted(set(a) | set(b)) if b.get(k, 0) != a.get(k, 0)}

    first = mp.get_context("spawn").Process(target=time.sleep, args=(0.0,))
    first.start()  # POSIX: the first start opens Python's one shared resource-tracker pipe for good; not measured
    first.join(60)
    first.close()
    del first
    n, ok = 20, True
    makers = {
        "threading.Lock": lambda: threading.Lock(),
        "threading.RLock": lambda: threading.RLock(),
        "threading.Event": lambda: threading.Event(),
        "queue.Queue": lambda: queue.Queue(),
        "spawn Pipe(duplex=False)": lambda: mp.get_context("spawn").Pipe(duplex=False),
    }
    win = sys.platform == "win32"
    lock_kind = {"Semaphore": n} if win else {}
    expect = {"threading.Lock": lock_kind, "threading.RLock": lock_kind, "threading.Event": lock_kind,
              "queue.Queue": lock_kind, "spawn Pipe(duplex=False)": {"File": 2 * n} if win else {"pipe": 2 * n}}
    expect_proc = {"File": 1, "Process": 1} if win else {"pipe": 2}
    base = kinds()
    if base is None:
        print("handle census unavailable: 미검증")
        return 1
    # PASS: every sort makes exactly the kinds expected while alive, and after all of them are dropped this process
    # is back to where it started (a single handle the runtime moves between steps is printed, not hidden)
    for name, make in makers.items():
        a = kinds()
        objs = [make() for _ in range(n)]
        live = diff(a, kinds())
        for o in objs:
            for c in (o if isinstance(o, tuple) else ()):
                c.close()
        del objs
        after = diff(a, kinds())
        print(f"{n} x {name:26s} alive: {live}   dropped: {after}   expected alive: {expect[name]}", flush=True)
        ok = ok and live == expect[name]
    a = kinds()
    p = mp.get_context("spawn").Process(target=time.sleep, args=(0.0,))
    p.start()
    p.join(60)
    live = diff(a, kinds())
    p.close()
    del p
    after = diff(a, kinds())
    print(f"1 x {'started Process':27s} ended, not closed: {live}   closed: {after}   expected: {expect_proc}",
          flush=True)
    ok = ok and live == expect_proc
    net = diff(base, kinds())
    print(f"net change after every object dropped: {net or 'none'}", flush=True)
    ok = ok and not net
    ok = hold_control(FP, kinds, diff) and ok
    ok = identity_controls(FP) and ok
    message_file_observation()
    print("RESULT:", "PASS" if ok else "FAIL", flush=True)
    return 0 if ok else 1


def message_file_observation() -> None:
    """ETS-M45-WAIT-IDENTITY, observation only (never part of any verdict; no exception added anywhere): run in a
    fresh process, does Windows' formatting of an OS error message open a File handle that stays open (the
    0x100001 File the pair test reported as kernel32.dll.mui)? Printed for the record; the gates are unchanged."""
    try:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--observe-message-file"], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        text = ((r.stdout or "") + (r.stderr or "")).strip()
    except subprocess.TimeoutExpired as exc:
        text = f"timed out: {exc}"
    for line in text.splitlines() or ["(no output)"]:
        print(f"observation (not a verdict): {line}", flush=True)


def observe_message_file() -> int:
    sys.path.insert(0, ROOT)
    import game.core.engine  # noqa: F401 - import order (the baseline below is taken after every import)
    from game.economy import handle_identity as HI

    if not HI.WIN:
        print("message file: not applicable on this platform (Windows only)")
        return 0
    import _winapi

    b = HI.Baseline()
    print(f"baseline problems {b.problems or 'none'}")

    def os_error() -> str:
        try:
            _winapi.CloseHandle(0x7FFF0000)  # an invalid handle: the runtime formats "[WinError 6] ..."
        except OSError as e:
            return f"{type(e).__name__}: {e}"
        return "no error raised"

    for step in (1, 2):
        msg = os_error()
        c = b.census()
        rows = b.describe_new(c)
        print(f"step {step}: {msg}; new handles since the baseline {rows or 'none'}")
    rel = b.close()
    print(f"references released {rel.get('ok')}, held after {HI.held_references()}")
    return 0


def hold_control(FP, kinds, diff) -> bool:
    """ETS-M45-R13: ended generations held by a caller, 0 -> 1 -> 2 -> 1 -> 0, three times (Codex measured Semaphore
    53 -> 58 -> 63 -> 58 -> 53 on Windows for this shape). Passes only if: the pair's own kinds (pipes / File /
    Process) never change, even while ended generations are held; the generation objects existing are exactly the
    ones held; the other kinds are exactly k times one generation's share while k are held; and with none held,
    every kind is exactly back and no pair object exists (``live_objects`` all 0)."""
    import gc

    exact_kinds = tuple(FP.EXACT_KINDS)  # R13: the pair's own kinds and (Windows) Python locks' Semaphores

    def settled(want=None, timeout=3.0):
        t_end = time.perf_counter() + timeout
        prev = None
        while True:
            FP.reclaim(FP.JOIN_S)
            gc.collect()
            c = kinds()
            e = None if c is None else {kk: c.get(kk, 0) for kk in exact_kinds}
            if c is not None and (e == want if want is not None else c == prev):
                return c
            if time.perf_counter() >= t_end:
                return c
            prev = c
            time.sleep(0.1)

    def end_one():
        s = FP.session()
        s.start_background()
        g = s._gen
        FP.shutdown()
        FP.set_enabled(True, check_pool=False)
        return g

    FP.set_enabled(True, check_pool=False)
    end_one()  # one generation first: Python's one-time start-up of process starting is not measured
    b0 = settled()
    b0c = FP.identity_baseline()  # the baseline handles by kernel object (for the check with none held)
    if b0 is None or b0c.problems:
        print(f"hold control: census unavailable: 미검증 {b0c.problems}")
        b0c.close()
        return False
    owned = set(FP.OWNED_KINDS)
    ok, share = True, None
    for cycle in range(3):
        held: list = []
        row = []
        for step in ("+", "+", "-", "-"):
            if step == "+":
                held.append(end_one())
            else:
                held.pop()
            k = len(held)
            want = None if share is None else {kk: b0.get(kk, 0) + k * share.get(kk, 0) for kk in exact_kinds}
            c = settled(want)
            d = {kk: v for kk, v in diff(b0, c).items() if kk in exact_kinds}  # R13: the exact kinds
            above = {kk: v for kk, v in diff(b0, c).items() if kk not in exact_kinds and v > 0}
            objs = FP.live_objects()
            if share is None and k == 1:
                share = d  # one held generation's share, measured once (stable over two readings)
            expect = {kk: k * v for kk, v in (share or {}).items() if k * v}  # none held: {} (no zero entries)
            good = d == expect and not (set(d) & owned) and not above and objs["generations"] == k and \
                objs["processes"] <= k and objs["unjoined"] == 0 and objs["workers"] == 0
            row.append(f"{k} held: {d or '{}'} (generations {objs['generations']})")
            ok = ok and good
            if not good:
                row[-1] += f"  <- expected {expect or '{}'}, owned kinds unchanged, {k} generations"
        objs = FP.live_objects()
        if any(objs.values()):
            ok = False
            row.append(f"objects left with none held: {objs}")
        gate = FP.census_gate(b0c, [FP.settled_census(b0c, 3.0)])  # none held: no new handle, by identity
        if gate:
            ok = False
            row.append(f"handles with none held: {gate[:4]}")
        print(f"hold control cycle {cycle + 1}: " + " | ".join(row), flush=True)
    FP.shutdown()
    FP.set_enabled(None)
    rel = b0c.close()
    ok = ok and rel["ok"]
    print(f"hold control: diagnostic references held {rel['held']}, released {rel['released']}, errors "
          f"{rel['errors'] or 'none'}, still open {rel['left'] or 'none'}", flush=True)
    print(f"hold control: one held ended generation keeps {share or 'nothing'} (none of the pair's own kinds "
          f"{sorted(owned)}); {'PASS' if ok else 'FAIL'}", flush=True)
    return ok


def identity_controls(FP) -> bool:
    """ETS-M45-R13-EXACT-HEAD-IDENTITY-EVIDENCE: the official controls of the kernel-object identity gate.

    1. Stable fixed comparison group: one baseline, three measurements with nothing done: every one passes (and, on
       Windows, ``CompareObjectHandles`` agrees with ``NtCompareObjects`` on every baseline handle).
    2. Same-slot replacement (negative group): a handle of object A is in the baseline, A's handle is closed and a
       handle of ANOTHER object B of the same type with the same access is opened into the very same slot (slot
       number, type and access all unchanged, as checked here). The gate must fail on it, naming the slot. Windows:
       Semaphore, Event, File, Process, Thread; Linux: the same file opened again into the same descriptor.
    3. A deliberately kept ``_Gen.outbox.mutex`` of a real generation (negative group), three times: the gate must
       fail while it is kept (Windows: one new Semaphore), and pass against the same fixed baseline once it is let go
       (Linux: a lock holds no descriptor, so the kept case is not applicable there and is printed as such).
    4. A warm worker running: across the sender's queue wait renewals (a new Python lock, one Semaphore on Windows,
       at every wait) the gate passes with that lock identified exactly by its own handle; one extra lock of anyone
       must still fail it.
    Every baseline's diagnostic references must all be released (``close``), and none held at the end."""
    import gc
    import subprocess

    from game.economy import handle_identity as HI

    ok = True
    win = sys.platform == "win32"

    def release(b, what) -> bool:
        rel = b.close()
        if not rel["ok"]:
            print(f"  {what}: diagnostic references NOT all released: {rel}", flush=True)
        return rel["ok"]

    # 1. stable fixed comparison group
    b = FP.identity_baseline()
    rows, disagree = [], 0
    for i in range(3):
        time.sleep(0.5)
        gc.collect()
        c = b.census()
        g = FP.census_gate(b, [c])
        rows.append(f"{i + 1}: {'pass' if not g else g[:3]}"
                    + (f" host replaced {FP.census_host_replaced(b, c)}" if FP.census_host_replaced(b, c) else "")
                    + (f" host closed {FP.census_host_closed(b, c)}" if FP.census_host_closed(b, c) else ""))
        ok = ok and not g
    if win and b._p is not None and b._p.compare_object_handles is not None:
        for v, (_k, _d, ref) in b.refs.items():
            native = b._p.same(ref, v) == "same"
            documented = bool(b._p.compare_object_handles(b._p.HANDLE(ref), b._p.HANDLE(v)))
            disagree += int(native != documented)
    elif win:
        disagree = -1  # the documented call is not on this system: the cross-check is 미검증
    ok = ok and disagree == 0
    # ETS-M45-ETW50-NARROW: only the measured system refusal is held by slot; any other refusal is a problem above
    from game.economy import handle_identity as HI

    narrow = set(b.slot_only_kinds()) <= {k for k, _e in HI.UNMEASURABLE_HOST_REFUSALS} and not b.problems
    ok = ok and narrow
    print(f"identity control 1 (stable fixed baseline, {len(b.refs)} handles referenced, {b.how}, held by slot only "
          f"(only {HI.UNMEASURABLE_HOST_REFUSALS}; recorded apart, never same/replaced: "
          f"{b.slot_only_changes(b.census())}; only that pair {narrow}) {b.slot_only_kinds() or 'none'}): "
          + " | ".join(rows) + (f"; CompareObjectHandles vs NtCompareObjects disagreements {disagree}" if win else ""),
          flush=True)
    ok = release(b, "control 1") and ok

    # 2. same-slot replacement
    makers = {}
    keep: list = []
    if win:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        H = wintypes.HANDLE
        k32.CreateSemaphoreW.restype = H
        k32.CreateSemaphoreW.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.c_wchar_p]
        k32.CreateEventW.restype = H
        k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, ctypes.c_wchar_p]
        k32.CreateFileW.restype = H
        k32.CreateFileW.argtypes = [ctypes.c_wchar_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, H]
        k32.OpenProcess.restype = H
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenThread.restype = H
        k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [H]
        tmpf = tempfile.mkdtemp(prefix="ets_m45_id_")
        path = os.path.join(tmpf, "same.txt")
        with open(path, "w") as f:
            f.write("x")
        kids = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"]) for _ in range(2)]
        stop = threading.Event()
        ths = [threading.Thread(target=stop.wait, name=f"ets-m45-id-{i}") for i in range(2)]
        for t in ths:
            t.start()
        keep += [kids, ths, stop]
        makers = {
            "Semaphore": (lambda: k32.CreateSemaphoreW(None, 0, 1, None),) * 2,
            "Event": (lambda: k32.CreateEventW(None, True, False, None),) * 2,
            "File": (lambda: k32.CreateFileW(path, 0x80000000, 7, None, 3, 0x80, None),) * 2,
            "Process": (lambda: k32.OpenProcess(0x101000, False, kids[0].pid),
                        lambda: k32.OpenProcess(0x101000, False, kids[1].pid)),
            "Thread": (lambda: k32.OpenThread(0x100800, False, ths[0].native_id),
                       lambda: k32.OpenThread(0x100800, False, ths[1].native_id)),
        }

        def close_h(h):
            k32.CloseHandle(H(h))
    else:
        tmpf = tempfile.mkdtemp(prefix="ets_m45_id_")
        path = os.path.join(tmpf, "same.txt")
        with open(path, "w") as f:
            f.write("x")
        makers = {"file": (lambda: os.open(path, os.O_RDONLY),) * 2}

        def close_h(h):
            os.close(h)

    def slot_row(h):
        c = FP.handle_census()  # slot number, type, access / target only: what the old check took as identity
        want = f"0x{h:x}" if win else str(h)
        return next((tuple(r) for r in (c or {}).get("handles", []) if r[0] == want), None)

    for kind, (make_a, make_b) in makers.items():
        done = False
        for attempt in range(10):
            ha = int(make_a() or 0)
            if not ha or ha == -1:
                print(f"identity control 2 {kind}: object A not created: 미검증", flush=True)
                break
            before = slot_row(ha)
            b = FP.identity_baseline()
            close_h(ha)
            hb = int(make_b() or 0)
            if hb != ha:  # another thread took the freed slot first: not this case, try again from the start
                if hb and hb != -1:
                    close_h(hb)
                release(b, f"control 2 {kind} (retry)")
                continue
            after = slot_row(hb)
            g = FP.census_gate(b, [b.census()])
            slot = f"0x{hb:x}" if win else str(hb)
            caught = any(f"new {kind} {slot} " in x and "same slot" in x for x in g)
            close_h(hb)
            rel = release(b, f"control 2 {kind}")
            print(f"identity control 2 {kind:9s}: slot {slot}, slot/type/access unchanged {before == after} "
                  f"({after[1:] if after else None}); gate {'FAILS as required' if caught else 'MISSED IT'}: "
                  f"{[x for x in g if slot in x][:2]}; attempt {attempt + 1}", flush=True)
            ok = ok and caught and before == after and rel
            done = True
            break
        if not done:
            print(f"identity control 2 {kind}: the same slot could not be reproduced in 10 attempts: 미검증", flush=True)
            ok = False
    if win:
        stop.set()
        for t in ths:
            t.join(10)
        for k in kids:
            k.kill()
            k.wait(30)
    keep.clear()

    # 3. a real generation's outbox mutex kept
    FP.set_enabled(True, check_pool=False)
    for i in range(3):
        gc.collect()
        b = FP.identity_baseline()
        s = FP.session()
        s.start_background()
        g = s._gen
        m = g.outbox.mutex
        FP.shutdown()
        FP.set_enabled(True, check_pool=False)
        g = s = None
        kept = FP.census_gate(b, [FP.settled_census(b, 3.0)])
        m = None  # noqa: F841 - let it go
        freed = FP.census_gate(b, [FP.settled_census(b, 5.0)])
        rel = release(b, f"control 3 cycle {i + 1}")
        sem = [x for x in kept if "new Semaphore" in x]
        good = (bool(sem) if win else not kept) and not freed and rel
        ok = ok and good
        print(f"identity control 3 cycle {i + 1} (_Gen.outbox.mutex kept): "
              + (f"gate {'FAILS as required' if sem else 'MISSED IT'}: {sem[:1] or kept[:2]}" if win else
                 f"not applicable on Linux (a lock holds no descriptor; gate {kept or 'pass'})")
              + f"; let go: {'pass against the same fixed baseline' if not freed else freed[:2]}", flush=True)
    # 4. a warm worker running: its sender renews its queue wait lock at every wait (once a second); that lock is
    # identified exactly by its own handle, and nothing else is: one more lock of anyone fails the gate
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    s = FP.session()
    if not s.wait_ready(300):
        print(f"identity control 4: no worker became ready: {s.stats}", flush=True)
        ok = False
    else:
        verified = HI.lock_mapping_verified() if win else True
        # ETS-M45-WAIT-IDENTITY: the baseline and every measurement taken while the queue's waits are held; the
        # sender's wait lock identified by kernel object (never by slot number)
        b = HI.baseline_with_waits()
        w1 = sorted(getattr(b, "wait_slots", set())) if not b.problems else None

        def gate_now():
            c, w = HI.measure_with_waits(b)
            return FP.census_gate(b, [c], waits=[w]), w

        renewed = []
        quiet = []
        for _ in range(3):
            time.sleep(1.2)  # the sender's wait (1 s) ends and a new one begins
            g, now = gate_now()
            quiet.append(g)
            renewed.append(list(b.renewed))
        extra = threading.Lock()
        g_extra, _now = gate_now()
        del extra
        caught = any("new Semaphore" in x for x in g_extra) if win else not g_extra
        good = verified and w1 is not None and not any(quiet) and caught and (bool(any(renewed)) if win else True)
        ok = ok and good
        print(f"identity control 4 (warm worker; build {HI.raw_lock_build()}; lock reading verified {verified}): "
              f"sender wait lock at the baseline (by kernel object) {w1 if w1 is not None else ('미검증', b.problems)}"
              f"; three measurements across its renewals "
              f"{['pass' if not q else q[:2] for q in quiet]}, identified as renewed {renewed}; one extra lock: "
              + (f"gate {'FAILS as required' if caught else 'MISSED IT'} {g_extra[:2]}" if win else
                 "not applicable on Linux (a lock holds no descriptor)"), flush=True)
        ok = release(b, "control 4") and ok
    s = None
    FP.shutdown()
    FP.set_enabled(None)
    # 5. ETS-M45-WAIT-IDENTITY, the review's case made deterministic on a queue and thread of this check's own: an
    # unrelated lock in the old wait lock's slot at the census moment (slot before and after the same) must fail;
    # the real renewal passes by object; an extra lock beside a live wait fails; all released
    for i in range(3):
        r = HI.wait_identity_controls()
        ok = ok and r["ok"]
        print(f"identity control 5 run {i + 1} (attempt {r['attempt']}, exact case U and W2 both in W1's slot: "
              f"{r['exact_case']}; tries (U slot, W1 slot, W2 slot) {r['tries']}): baseline wait lock "
              f"{r['baseline_wait_slots']} (problems "
              f"{r['baseline_problems'] or 'none'}); unrelated lock in slot {r['unrelated_lock_slot']} (the old wait "
              f"lock's slot: {r['unrelated_in_old_wait_slot']}): "
              + (f"gate {'FAILS as required' if r['unrelated'] else 'MISSED IT'} {r['unrelated'][:2]}" if win else
                 "not applicable on Linux (a lock holds no descriptor)")
              + f"; new wait lock slot {r['new_wait_slot']} (same slot before and after: "
              f"{r['slot_before_and_after_equal']}): renewal {'pass' if not r['renewal'] else r['renewal'][:2]}, "
              f"identified {r['renewed']}; extra lock: "
              + (f"gate {'FAILS as required' if r['extra'] else 'MISSED IT'}" if win else "n/a")
              + f"; thread ended {r['thread_ended']}; references released {r['release']['ok']} "
              f"({r['release']['held']}), held after {r['held_after']}; {'PASS' if r['ok'] else 'FAIL'}", flush=True)
    left = HI.held_references()
    ok = ok and left == 0
    print(f"identity controls: diagnostic references still held {left}; {'PASS' if ok else 'FAIL'}", flush=True)
    return ok


def child(case: str, count: int, out_path: str) -> int:
    import faulthandler

    faulthandler.enable()
    os.environ.pop("ETS_M45_FORECAST_PAIR", None)
    os.environ["ETS_M45_RELIEF_PILOT"] = "1"
    T = _r10()
    T._setup_game_imports()
    if not T._prepare_host():  # before any baseline (report 22.12); not prepared = 미검증: no result, FAIL
        return 1
    import multiprocessing as mp

    from game.core.engine import SimulationCore
    from game.economy import forecast_pair as FP
    from game.economy import relief_pilot as R

    thread_errors: list = []
    threading.excepthook = lambda a: thread_errors.append(f"{a.thread.name if a.thread else '?'}: "
                                                          f"{a.exc_type.__name__}: {a.exc_value}")
    FP.MAX_FAILURES = 10 * count + 10  # count real failures past the give-up limit
    FP.set_enabled(False)
    core = SimulationCore.load_scenario(os.path.join(ROOT, "data", "scenario_1836.json"), relief_pilot=True)
    for _ in range(2):
        core.step_week()
    st, week = core.state, int(core.state.current_week)
    # a real request: the base projection's week fills and overrun, as the relief check sends them (a request with
    # missing inputs would make the worker report an error of its own before it is killed)
    base_t0 = time.perf_counter()
    b0 = R._project(st, week, 0.0)
    base_s = time.perf_counter() - base_t0
    bf = R._week_fills(b0[0], b0[1])
    run_args = (None, bf, R.PROTECT_TOLERANCE, float(b0[4]))
    FP.set_enabled(True, check_pool=False)
    rnd = random.Random(12)
    seen_pids: set = set()
    problems: list = []
    rows: list = []

    def pair_threads() -> int:
        return len([t for t in threading.enumerate() if t.name.startswith("ets-m45-forecast-pair")])

    def workers() -> list:
        return FP.live_workers() + [p.pid for p in mp.active_children() if p.name.startswith("ets-m45-forecast-pair")]

    ident: list = [None]  # the identity baseline (kernel objects) of this case, once taken

    def snap(against=None) -> dict:
        a = against or ident[0]
        return {"threads": threading.active_count(), "pair_threads": pair_threads(), "workers": workers(),
                "census": a.census() if a is not None else None, "rss_mb": T._rss_mb(),
                "handles": FP.open_handles(), "py": FP.python_sync_objects()}

    def same(x, b) -> bool:
        # census_gate by kernel object against the fixed baseline of this case
        return (x["threads"] == b["threads"] and not x["workers"] and x["pair_threads"] == 0 and
                x["census"] is not None and not FP.census_gate(ident[0], [x["census"]]) and x["py"] == b["py"])

    def settle(b, timeout: float = 5.0, test=None, against=None) -> dict:
        """Exactly back to ``b`` (R13: every kind), waited for at most ``timeout`` with the pair's threads reclaimed
        and garbage collected between tries; no tolerance."""
        import gc

        test = test or same
        t0 = time.time()
        while True:
            FP.reclaim(0.0)
            gc.collect()
            if against is not None and against is warm_ident[0]:
                x, x["waits"] = consistent()
            else:
                x = snap(against)
            if test(x, b) or time.time() - t0 >= timeout:
                x["objects"] = FP.live_objects()
                return x
            time.sleep(0.05)

    warm_ident: list = [None]  # warm_reuse: a second fixed baseline, taken with the worker running
    warm_waits: list = [None]  # the sender's queue wait lock(s) at that baseline (handle_identity)
    from game.economy import handle_identity as HI

    def consistent(measure_unused=None):
        """ETS-M45-WAIT-IDENTITY: the census against the warm baseline taken while the pair's queue waits are held,
        the sender's wait lock identified by kernel object: (snapshot, waits entry or None = 미검증)."""
        c, w = HI.measure_with_waits(warm_ident[0])
        return {"threads": threading.active_count(), "pair_threads": pair_threads(), "workers": workers(),
                "census": c, "rss_mb": T._rss_mb(), "handles": FP.open_handles(),
                "py": FP.python_sync_objects()}, w

    def warm_gate(x) -> list:
        return FP.census_gate(warm_ident[0], [x["census"]], waits=[x.get("waits")])

    def same_warm(x, w) -> bool:
        """With the warm worker still running: exactly as before the first call (threads, the worker, every handle
        by kernel object against the fixed warm baseline; the sender's queue wait lock, renewed at every wait, is
        identified exactly by its own handle, never counted away)."""
        return (x["threads"] == w["threads"] and x["workers"] == w["workers"] and
                x["pair_threads"] == w["pair_threads"] and x["census"] is not None and
                not warm_gate(x) and x["py"] == w["py"])

    def wait_reaped(s, gen, timeout: float = 10.0) -> None:
        t0 = time.time()
        while not (gen.reaped and (gen.thread is None or not gen.thread.is_alive())) and time.time() - t0 < timeout:
            s.ready()
            time.sleep(0.02)

    def delta(b: dict, a: dict) -> dict:
        d = {k: int(a.get(k, 0)) - int(b.get(k, 0)) for k in KEYS}
        d["lost_or_used"] = d["fallback_error"] + d["used"]
        return d

    serial_104: list = []

    def exact(got) -> bool:
        """A used answer equals the serial projection of the same request byte for byte."""
        if not serial_104:
            serial_104.append(_h(R._project(st, week, 104.0, None, abort=functools.partial(
                R._failed_so_far, bf, R.PROTECT_TOLERANCE, float(b0[4])))))
        return _h(got) == serial_104[0]

    def expect(i, d: dict, want: dict) -> None:
        bad = {k: (d.get(k, 0), v) for k, v in want.items() if d.get(k, 0) != v}
        if bad:
            problems.append(f"iteration {i}: counters (got, want) {bad}; all changes "
                            f"{ {k: v for k, v in d.items() if v} }")

    def closed(i, gen) -> None:
        if gen.pid > 0:
            seen_pids.add(gen.pid)
        if not (gen.dead and gen.reaped and gen.req_w is None and gen.rep_r is None and
                (gen.thread is None or not gen.thread.is_alive()) and gen.proc_state() in ("closed", "none")):
            problems.append(f"iteration {i}: generation {gen.number} not fully closed (state {gen.proc_state()})")
        if gen.pid > 0 and FP.pid_alive(gen.pid):
            problems.append(f"iteration {i}: worker {gen.pid} still running")

    # baseline after one clean generation (Linux keeps Python's one shared resource-tracker pipe); the OFF control
    # starts no worker at all
    if case == "off":
        FP.set_enabled(False)
    else:
        s = FP.session()
        if not s.wait_ready(300):
            problems.append(f"no worker became ready: {s.stats}")
        FP.shutdown()
        FP.set_enabled(True, check_pool=False)
    # the measurement must not count this tool's own references: a dropped session / generation still referenced
    # here keeps its Python locks (Windows: one Semaphore handle each) alive
    s = None
    time.sleep(0.5)
    import gc

    FP.reclaim(FP.JOIN_S)
    gc.collect()
    ident[0] = FP.identity_baseline()  # fixed for the whole case; never taken again
    base = snap()
    if base["census"] is None or base["handles"] < 0 or ident[0].problems:
        problems.append(f"handle census unavailable on this platform: 미검증 {ident[0].problems}")

    host_closed: list = []  # per measurement, the baseline handles the host closed (slots)
    host_replaced: list = []  # per measurement, new handles of kinds only the host opens, within their count

    def record(i, extra: str = "") -> None:
        x = settle(base)
        rows.append(x)
        c = x["census"]
        print(f"  {case} {i}: threads {x['threads']} pair threads {x['pair_threads']} workers {x['workers']} "
              f"handles total {c['total'] if c else -1} kinds {c['kinds'] if c else None} RSS {x['rss_mb']:.0f} MiB"
              + (f"  {extra}" if extra else ""), flush=True)
        if x["workers"] or x["pair_threads"] or x["threads"] != base["threads"]:
            problems.append(f"iteration {i}: threads {x['threads']}/{base['threads']}, pair threads "
                            f"{x['pair_threads']}, workers {x['workers']}")
        problems.extend(f"iteration {i}: {b.split(': ', 1)[-1]}"
                        for b in FP.census_gate(ident[0], [c], final=False))
        if x["py"] != base["py"]:  # R13: Python Thread / Event / Queue / Process / pipe-end objects still alive
            problems.append(f"iteration {i}: Python objects {x['py']} (baseline {base['py']})")
        closed_by_host = FP.census_host_closed(ident[0], c)
        host_closed.append(closed_by_host)
        if closed_by_host:
            print(f"    closed by the host itself (baseline handles no longer referring to their object, kinds "
                  f"other than the pair's own): {closed_by_host}", flush=True)
        replaced = FP.census_host_replaced(ident[0], c)
        host_replaced.append(replaced)
        if replaced:
            print(f"    replaced by the host itself (new handles of kinds the pair never opens, within their "
                  f"baseline count; *: the same slot, another object): {replaced}", flush=True)
        if any(x["objects"].values()):  # R13: ended objects of the pair collected, threads joined
            problems.append(f"iteration {i}: pair objects still existing {x['objects']}")

    def ready_session():
        s = FP.session()
        if not s.wait_ready(300):
            raise RuntimeError(f"worker not ready: {s.stats}")
        return s

    sample = None
    if case == "off":
        # the OFF control: what the pair cases do around the pair (the same 104-week projection of the same W2 start
        # state, waits of the same length, garbage collection, measurements), with no session and no worker; the
        # projection is checked to be the serial one (it really ran)
        ran = []
        for i in range(count):
            if FP.enabled() or FP.session() is not None or FP.live_workers():
                problems.append(f"iteration {i}: the OFF control has the pair on, a session or a worker")
            got = R._project(st, week, 104.0, None,
                             abort=functools.partial(R._failed_so_far, bf, R.PROTECT_TOLERANCE, float(b0[4])))
            ran.append(exact(got))
            got = None
            time.sleep(rnd.uniform(1.0, 3.0))
            record(i)
        if not all(ran):
            problems.append(f"OFF control: projection not the serial one {ran}")
        sample = {"week": week, "projections_run": len(ran), "equal_to_serial": sum(ran)}
    elif case == "warm_reuse":
        s = ready_session()
        gen = s._gen
        seen_pids.add(gen.pid)
        b = dict(s.stats)
        equal = 0
        FP.reclaim(0.0)
        # with the worker running, before the first call; fixed, taken while the pair's queue waits are held (the
        # sender's wait lock identified by kernel object)
        warm_ident[0] = HI.baseline_with_waits()
        if warm_ident[0].problems:
            problems.append(f"warm baseline: {warm_ident[0].problems}")
        warm_waits[0] = sorted(getattr(warm_ident[0], "wait_slots", set()))
        warm = snap(warm_ident[0])
        renewed_seen = []
        warm_rows = []
        for i in range(count):
            q = float(40 + 13 * i)
            tok = s.prepare(st, week)
            ok_sub = tok >= 0 and s.submit(tok, q, None, bf, R.PROTECT_TOLERANCE, float(b0[4]))
            got = s.take(tok, q, base_s) if ok_sub else None
            s.finish(tok, False)
            serial = R._project(st, week, q, None,
                                abort=functools.partial(R._failed_so_far, bf, R.PROTECT_TOLERANCE, float(b0[4])))
            same_bytes = got is not None and _h(got) == _h(serial)
            equal += int(same_bytes)
            if not same_bytes:
                problems.append(f"iteration {i}: answer for {q} missing or not the serial result ({s.stats})")
            if s._gen is not gen:
                problems.append(f"iteration {i}: the generation was replaced")
            # R13: a normal call leaves nothing behind either (with the worker still running)
            got = serial = None
            x = settle(warm, 5.0, test=same_warm, against=warm_ident[0])
            warm_rows.append(x["census"]["total"] if x["census"] else -1)
            if not same_warm(x, warm):
                problems.append(f"iteration {i}: after the call threads {x['threads']}/{warm['threads']}, "
                                f"gate {warm_gate(x)[:4]}")
            renewed_seen.append(list(warm_ident[0].renewed))
            if x["objects"]["generations"] != 1 or x["objects"]["unjoined"] != 1 or \
                    x["objects"]["pipe_ends"] > 4 or x["objects"]["processes"] != 1:
                problems.append(f"iteration {i}: pair objects with one warm worker {x['objects']}")
        print(f"  warm_reuse: handles total with the worker running, after each call {warm_rows} "
              f"(before the first {warm['census']['total'] if warm['census'] else -1}); the sender's queue wait "
              f"lock at the baseline {sorted(warm_waits[0]) if warm_waits[0] is not None else '미검증'}, "
              f"identified as renewed after each call {renewed_seen}", flush=True)
        wrel = warm_ident[0].close()
        if not wrel["ok"]:
            problems.append(f"warm baseline: diagnostic references not all released {wrel}")
        d = delta(b, s.stats)
        expect("all", d, {"used": count, "submitted": count, "spawned": 0, "failed_generations": 0,
                          "fallback_error": 0, "fallback_wait": 0})
        FP.shutdown()
        wait_reaped(s, gen)
        closed("end", gen)
        s = gen = got = serial = None  # not counted as left behind: references of this tool only
        record("end", f"{equal}/{count} answers byte-equal to the serial projection")
        sample = {"answers_equal": equal}
    else:
        done = tries = 0
        while done < count and tries < 6 * count:
            tries += 1
            if case in ("pre_close", "pre_death"):
                s = FP.session()
                s.start_background()
                gen = s._gen
                if case == "pre_death":
                    t0 = time.time()
                    while gen.pid < 0 and time.time() - t0 < 60:
                        time.sleep(0.005)
                time.sleep(rnd.uniform(0.0, 0.3))
                if gen.ready or (case == "pre_death" and gen.pid < 0):
                    FP.shutdown()  # ready too soon: not this case (shut down cleanly, try again)
                    wait_reaped(s, gen)
                    FP.set_enabled(True, check_pool=False)
                    s = gen = None
                    settle(base)
                    continue
                b = dict(s.stats)
                if case == "pre_close":
                    tok = s.prepare(st, week)  # the warm-up period: serial at once, no error
                    if tok != -1:
                        problems.append(f"iteration {done}: a worker not ready took a request")
                    FP.shutdown()
                    wait_reaped(s, gen)
                    expect(done, delta(b, s.stats), {"failed_generations": 0, "fallback_error": 0, "not_ready": 1,
                                                     "submitted": 0})
                else:
                    gen.proc_kill()
                    wait_reaped(s, gen)
                    d = delta(b, s.stats)
                    FP.shutdown()
                    expect(done, d, {"failed_generations": 1, "ended_death": 1, "fallback_error": 0, "used": 0})
            elif case in ("post_death", "post_close", "post_timeout", "frozen"):
                s = ready_session()
                gen = s._gen
                b = dict(s.stats)
                if case == "post_close":
                    FP.shutdown()
                    wait_reaped(s, gen)
                    expect(done, delta(b, s.stats), {"failed_generations": 0, "closed_generations": 1})
                else:
                    tok = s.prepare(st, week)
                    bf_ok = tok >= 0 and s.submit(tok, 104.0, *run_args)
                    if not bf_ok:
                        problems.append(f"iteration {done}: request not sent ({s.stats})")
                    t0 = time.perf_counter()
                    if case == "post_death":
                        gen.proc_kill()
                        got = s.take(tok, 104.0, 0.05)
                        # an answer complete before the kill took effect is used (exact, once); otherwise the loss
                        # counts once: exactly one of the two, and the death once either way
                        want = {"failed_generations": 1, "ended_death": 1, "lost_or_used": 1}
                    elif case == "post_timeout":
                        w0, f0 = FP.MIN_WAIT_S, FP.WAIT_FACTOR
                        FP.MIN_WAIT_S, FP.WAIT_FACTOR = 0.0, 0.0
                        try:
                            got = s.take(tok, 104.0, 0.0)
                        finally:
                            FP.MIN_WAIT_S, FP.WAIT_FACTOR = w0, f0
                        want = {"fallback_wait": 1, "failed_generations": 1, "ended_timeout": 1, "used": 0}
                    else:
                        T._suspend(gen.pid)
                        got = s.take(tok, 104.0, 0.05)
                        want = {"fallback_wait": 1, "failed_generations": 1, "ended_timeout": 1, "used": 0}
                    took = time.perf_counter() - t0
                    s.finish(tok, False)
                    wait_reaped(s, gen)
                    if got is not None and (case != "post_death" or not exact(got)):
                        problems.append(f"iteration {done}: an answer was used from a failed worker "
                                        f"(or not the serial result)")
                    if case == "frozen" and not took < FP.MIN_WAIT_S + 1.0:
                        problems.append(f"iteration {done}: frozen worker given up after {took:.2f} s")
                    expect(done, delta(b, s.stats), want)
                    FP.shutdown()
            elif case == "concurrent":
                s = ready_session()
                gen = s._gen
                stop = threading.Event()
                errors: list = []

                def poller(g=gen, ev=stop, errs=errors):
                    try:
                        while not ev.is_set():
                            g.proc_state()
                            g.proc_wait(0.01)
                    except BaseException as exc:  # noqa: BLE001
                        errs.append(repr(exc))

                def starter(ev=stop, errs=errors):
                    try:
                        ctx = mp.get_context("spawn")
                        while not ev.is_set():
                            p = ctx.Process(target=time.sleep, args=(0.0,))
                            p.start()
                            mp.active_children()
                            p.join(30)
                            p.close()
                    except BaseException as exc:  # noqa: BLE001
                        errs.append(repr(exc))

                ths = [threading.Thread(target=poller) for _ in range(3)] + [threading.Thread(target=starter)]
                for t in ths:
                    t.start()
                b = dict(s.stats)
                tok = s.prepare(st, week)
                s.submit(tok, 104.0, *run_args)
                gen.proc_kill()
                got = s.take(tok, 104.0, 0.05)
                s.finish(tok, False)
                wait_reaped(s, gen)
                stop.set()
                for t in ths:
                    t.join(60)
                if errors or any(t.is_alive() for t in ths):
                    problems.append(f"iteration {done}: thread errors {errors}")
                if got is not None and not exact(got):
                    problems.append(f"iteration {done}: the used answer is not the serial result")
                expect(done, delta(b, s.stats), {"lost_or_used": 1, "failed_generations": 1, "ended_death": 1,
                                                 "processes_not_ended": 0, "threads_not_ended": 0})
                FP.shutdown()
            closed(done, gen)
            FP.set_enabled(True, check_pool=False)
            # not counted as left behind: references of this tool only (an ended generation's Python locks)
            s = gen = got = poller = starter = ths = stop = errors = t = None  # R13: t, the last test thread
            record(done)
            done += 1
        if done < count:
            problems.append(f"only {done} of {count} iterations of this case happened (tries {tries})")
    FP.shutdown()
    end = settle(base)
    rows.append(end)
    final = FP.census_gate(ident[0], [r["census"] for r in rows])
    problems.extend(f"run: {b}" for b in final if not b.startswith("iteration"))
    rss = end["rss_mb"] - base["rss_mb"]
    if not rss < 20.0:
        problems.append(f"memory grew {rss:+.0f} MiB")
    problems.extend(f"thread exception: {e}" for e in thread_errors)
    new_handles = [FP.census_new(ident[0], r["census"]) for r in rows]
    # report only (after every measurement): what each new handle of the last measurement refers to
    described = ident[0].describe_new(end["census"]) if problems else []
    if described:
        problems.append(f"new handles at the end, described: {described}")
    rel = ident[0].close()  # every diagnostic reference released, verified
    if not rel["ok"]:
        problems.append(f"diagnostic references not all released: {rel}")
    from game.economy import handle_identity as HI

    if HI.held_references():
        problems.append(f"diagnostic references still held at the end: {HI.held_references()}")
    result = {"case": case, "count": count, "ok": not problems, "problems": problems, "platform": sys.platform,
              "pids": sorted(seen_pids), "base": {"threads": base["threads"], "census": base["census"]},
              "end": {"threads": end["threads"], "census": end["census"]}, "rss_change_mb": rss,
              "totals": [r["census"]["total"] if r["census"] else -1 for r in rows], "sample": sample,
              "host_closed": host_closed, "host_replaced": host_replaced, "new_handles": new_handles,
              "identity": ident[0].how, "diagnostic_references": rel, "slot_only": ident[0].slot_only_kinds()}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    return 0 if not problems else 1


# --------------------------------------------------------------------------------------------- the driver
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--json", default="")
    ap.add_argument("--child", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--probe", action="store_true", help="only: what each kind of handle is made of, measured")
    ap.add_argument("--observe-message-file", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    _utf8_output()
    if args.observe_message_file:
        return observe_message_file()
    if args.probe:
        return probe()
    if args.child:
        return child(args.child, args.count, args.out)
    sys.path.insert(0, ROOT)
    import game.core.engine  # noqa: F401 - import order
    from game.economy import forecast_pair as FP

    cases = [c for c in args.cases.split(",") if c]
    tmp = tempfile.mkdtemp(prefix="ets_m45_r12_")
    out, allok = [], True
    for case in cases:
        if case not in CASES:
            print(f"FAIL unknown case {case}")
            allok = False
            continue
        path = os.path.join(tmp, f"{case}.json")
        t0 = time.time()
        try:
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", case, "--count",
                                str(args.count), "--out", path], cwd=ROOT, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=1800,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            rc, text = r.returncode, (r.stdout or "") + (r.stderr or "")
        except subprocess.TimeoutExpired as exc:
            rc, text = None, f"timed out: {exc}"
        res = None
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                res = json.load(f)
        # after the case process ended: none of its workers outlives it
        left = [p for p in (res or {}).get("pids", []) if FP.pid_alive(p)]
        ok = rc == 0 and res is not None and res["ok"] and not left
        allok = allok and ok
        rc_s = "timeout" if rc is None else (f"{rc} (0x{rc & 0xFFFFFFFF:08X})" if rc else "0")
        print(("PASS " if ok else "FAIL ") + f"{case:13s} exit {rc_s}  {time.time() - t0:.0f} s  "
              + (f"totals {res['totals']}  RSS {res['rss_change_mb']:+.0f} MiB" if res else "no result (crash?)"),
              flush=True)
        if res and res["problems"]:
            for p in res["problems"][:12]:
                print(f"      {p}")
        if left:
            print(f"      workers outlived the case process: {left}")
        if not ok:
            print("      --- case output (tail) ---\n" + "\n".join("      " + x for x in text.splitlines()[-30:]))
        out.append({"case": case, "exit": rc, "result": res, "workers_left_after_exit": left})
    # R13: the evidence behind counts below the baseline: each baseline handle the host closed, by identity, and
    # whether the OFF control (no pair at all) saw that kind closed too
    off_kinds = set()
    for o in out:
        if o["case"] == "off" and o["result"]:
            for h in o["result"].get("host_closed", []):
                off_kinds.update(h)
    print(f"OFF control: kinds of baseline handles the host closed by itself: {sorted(off_kinds) or 'none'}")
    off_rep = set()
    for o in out:
        if o["case"] == "off" and o["result"]:
            for h in o["result"].get("host_replaced", []):
                off_rep.update(h)
            print(f"OFF control: {o['result'].get('sample')}; identity by {o['result'].get('identity')}; held by "
                  f"slot only (the system refuses a reference) {o['result'].get('slot_only') or 'none'}; "
                  f"diagnostic references {o['result'].get('diagnostic_references')}")
    print(f"OFF control: kinds the host replaced by itself (another object, within the baseline count): "
          f"{sorted(off_rep) or 'none'}")
    for o in out:
        res = o["result"] or {}
        seen: dict = {}
        for h in res.get("host_replaced", []):
            for k, ids in h.items():
                seen.setdefault(k, set()).update(ids)
        if seen:
            print(f"  {o['case']}: handles the host replaced "
                  + "; ".join(f"{k} {sorted(v)}" + ("" if k in off_rep or o["case"] == "off" else
                                                     " (kind not replaced in this run's OFF control)")
                              for k, v in sorted(seen.items())))
    for o in out:
        res = o["result"] or {}
        seen: dict = {}
        for h in res.get("host_closed", []):
            for k, ids in h.items():
                seen.setdefault(k, set()).update(ids)
        if seen:
            print(f"  {o['case']}: baseline handles closed by the host "
                  + "; ".join(f"{k} {sorted(v)}" + ("" if k in off_kinds or o["case"] == "off" else
                                                     " (kind not closed in this run's OFF control)")
                              for k, v in sorted(seen.items())))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    print("RESULT:", "PASS" if allok else "FAIL")
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
