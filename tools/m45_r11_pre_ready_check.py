"""M4-5 R11 forecast pair: worker ends before and after ready, each with a real W11 week compared with OFF
(ETS-M45-R11-PRE-READY-CLEANUP, verification only; the game is not changed by it).

One game process. A W11 test save of the Windows review's case (1836, Prussia, relief order 3,000 / 1,000 at W8) is
written to a fresh temporary folder (the player's own saves are never read or written). The OFF result of its week
is the reference ("원본"); every case below plays that week again and must give the same state hash and relief
decision. After each case: this process's threads, open handles (Windows GetProcessHandleCount, Linux file
descriptors), memory and live worker processes against a baseline taken after one clean worker generation.

  A  shutdown before ready        x N  worker started, the week played while it warms (serial: not_ready, no
                                       error), the pair shut down before ready
  B  worker death before ready    x N  worker killed while it starts or warms, the week played (serial);
                                       counted once as a death, no fallback_error (no answer was asked)
  C  worker death after ready     x N  killed right after the answer was asked: fallback_error +1 exactly
  D  late answer after ready      x N  wait limit 0: fallback_wait +1, the worker ended
  E  reuse                             a new worker, ready: its answer used
  F  save and resume                   the game saved and loaded, the week played at once, then again once ready
  OFF                                  default OFF: no session, no worker
  OFF W11 control                 x N  (ETS-M45-R13) after the baseline, the pair OFF: the real W11 week played N
                                       times from the test save (each checked: the same state hash and relief
                                       decision as the reference, week 11 -> 12), measured like every case: which
                                       baseline handles the host closes or replaces by itself with no pair at all

Handles are judged by KERNEL OBJECT against one fixed baseline (``forecast_pair.identity_baseline``: Windows
NtCompareObjects / CompareObjectHandles, Linux kcmp; a slot number, type and access is not an identity). A host-side
replacement of a kind the pair never opens is listed, never counted away; the diagnostic references of the baseline
are released and verified at the end.

    python tools/m45_r11_pre_ready_check.py [--count 6] [--thread-origin] [--linger S] [--trace-calls]

ETS-M45-R14-THREAD-ORIGIN (report only, never a verdict; the gate and every check are unchanged): each case's steps
are marked on a timeline (``game.economy.thread_origin``). When the handle gate fails (or with ``--thread-origin``)
the tool also prints, per measurement, the new handles by kind with the case they followed, every new Thread / Event
handle's thread id, owning process, creation time, start module+offset and place on the timeline, and every thread
of this process that was not there at the baseline. ``--linger S`` measures once more S seconds after the end (same
objects or not, threads still there); ``--trace-calls`` also marks process creation / termination, pipe waits,
Python thread starts, the W11 week and the pair's shutdown.

A handle count that cannot be measured (-1) fails the check as 미검증 (unverified); it never passes.
Exit code 0 = every check passed. Real app entry and exit: tools/m45_r9_app_pair_check.py.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import random
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _r10():
    spec = importlib.util.spec_from_file_location("m45_r10_worker_check",
                                                  os.path.join(ROOT, "tools", "m45_r10_worker_check.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument("--thread-origin", action="store_true", help="print the thread-origin report even on PASS")
    ap.add_argument("--linger", type=float, default=0.0, help="report only: measure again S seconds after the end")
    ap.add_argument("--trace-calls", action="store_true", help="report only: mark the process / pipe / thread calls")
    args = ap.parse_args()
    for f in (sys.stdout, sys.stderr):  # Korean words (미검증): a Windows console code page cannot print them
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    os.environ.pop("ETS_M45_FORECAST_PAIR", None)
    os.environ["ETS_M45_RELIEF_PILOT"] = "1"
    T = _r10()
    T._setup_game_imports()
    if not T._prepare_host():  # before any baseline (report 22.12); not prepared = 미검증
        return 1
    import multiprocessing as mp

    from game.core.persistence import save_simulation
    from game.economy import forecast_pair as FP
    from game.economy import thread_origin as TO

    case = ["start"]  # the case being run, for the timeline and the per-measurement report
    TO.mark("tool start")
    if args.trace_calls:
        _trace_calls(T, FP, TO)

    tmp = tempfile.mkdtemp(prefix="ets_m45_r11_")
    save = os.path.join(tmp, "W11.sgs")
    T._make_save(save)
    loader = T._Loader()
    template = loader.load(save)
    import copy

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)

    # OFF reference
    FP.set_enabled(None)
    off_default = (not FP.enabled()) and FP.session() is None
    ref = T._step(copy.deepcopy(template), None)
    check("OFF: default OFF starts no session and no worker; reference week played", off_default and
          FP._SESSION is None, f"hash {ref['hash'][:12]}, {ref['wall_ms']:.0f} ms")

    FP.MAX_FAILURES = 10 * args.count + 10  # this check counts real failures past the give-up limit
    FP.set_enabled(True, check_pool=False)

    def workers() -> int:
        # R12: the pair's own registry (its workers are no longer on multiprocessing.active_children); both counted
        return len(FP.live_workers()) + len([p for p in mp.active_children()
                                             if p.name.startswith("ets-m45-forecast-pair")])

    def snap() -> tuple:
        return threading.active_count(), FP.open_handles(), T._rss_mb(), workers()

    s = FP.session()
    if not s.wait_ready(300):
        check("a worker becomes ready", False, str(s.stats))
        return 1
    FP.shutdown()
    FP.set_enabled(True, check_pool=False)
    # R12: measured without this tool's own references to ended sessions / generations (their Python locks are one
    # Semaphore handle each on Windows while referenced; not a leak of the pair).
    # R13 (CODEX-EVIDENCE): the baseline and every measurement with NO session (R12 kept one idle session at each:
    # after a case's shutdown, FP.session() made a NEW one, whose lock is a new Semaphore handle on Windows in place
    # of the baseline session's; same count, other identity, rightly reported by the identity gate). A measurement
    # never creates a session now: the session a case leaves is closed first, once the pair's objects of its ended
    # generations are all gone while it is still open (checked, no allowance).
    s = None
    time.sleep(0.5)
    import gc

    gc.collect()
    ident = FP.identity_baseline()  # by kernel object; fixed for the whole run, never taken again
    base = snap()
    base_threads, base_threads_why = TO.threads()  # report only (thread origin); no handle is opened
    TO.mark("baseline")
    measured = base[1] >= 0 and base[2] >= 0 and not ident.problems
    print(f"baseline: threads {base[0]}  handles {base[1]}  RSS {base[2]:.0f} MiB  workers {base[3]}", flush=True)
    check("handle and memory counts and kernel-object identity measurable on this platform (else 미검증)", measured,
          f"handles {base[1]}, RSS {base[2]:.0f}, identity by {ident.how}, {len(ident.refs)} baseline handles "
          f"referenced, held by slot only (the system refuses a reference) {ident.slot_only_kinds() or 'none'}"
          f"{', problems ' + str(ident.problems) if ident.problems else ''}")
    tol = 0  # R13: exact on every platform (R12 let Windows differ by 1)

    censuses: list = []
    labels: list = []  # the case each measurement followed (report only)
    objects: list = []  # R13: the pair's objects still existing after each case (all must be 0)

    def settle(timeout: float = 5.0, off: bool = False) -> tuple:
        """R13: back to the baseline exactly (threads, total, workers, every handle by identity, the same pipes), with
        no session, waited for at most ``timeout`` with the pair's threads reclaimed and garbage collected between
        tries."""
        t0 = time.time()
        if FP._SESSION is not None:
            objects.append(pair_objects(timeout))  # in the still-open session: all 0 (no allowance)
        if not off:  # the OFF control stays OFF (it has no session to close)
            FP.shutdown()
            FP.set_enabled(True, check_pool=False)
        while True:
            FP.reclaim(0.0)
            gc.collect()
            x = snap()
            c = ident.census()
            o = FP.live_objects()  # R13: waited for too (a thread ending between reclaim and snap is joined next try)
            same = (x[0], x[3]) == (base[0], 0) and c is not None and \
                not FP.census_gate(ident, [c]) and not any(o.values())  # by kernel object
            if same or time.time() - t0 >= timeout:
                break
            time.sleep(0.05)
        censuses.append(c)
        objects.append(o)
        labels.append(case[0])
        TO.mark(f"{case[0]} measured")
        return x

    def pair_objects(timeout: float) -> dict:
        # R13: the pair's generations / sender threads / Process objects / pipe ends / un-joined threads / workers,
        # waited for (bounded) until all are 0, the pair's threads reclaimed and garbage collected between tries
        t0 = time.time()
        while True:
            FP.reclaim(0.0)
            gc.collect()
            o = FP.live_objects()
            if not any(o.values()) or time.time() - t0 >= timeout:
                return o

    def clean(x) -> bool:
        # R13: no total above the baseline; below it only by kinds the host closed (census_host_closed, printed)
        return measured and x[1] >= 0 and x[0] == base[0] and x[1] - base[1] <= tol and x[3] == 0

    def res(x) -> str:
        return f"threads {x[0]} handles {x[1]} RSS {x[2]:.0f} MiB workers {x[3]}"

    def delta(b: dict, a: dict, keys=("not_ready", "used", "fallback_error", "fallback_wait", "failed_generations",
                                      "ended_death", "ended_timeout")) -> dict:
        return {k: a.get(k, 0) - b.get(k, 0) for k in keys}

    def wait_reaped(s, gen, timeout: float = 10.0) -> None:
        t0 = time.time()
        while not (gen.reaped and not gen.thread.is_alive()) and time.time() - t0 < timeout:
            s.ready()
            time.sleep(0.02)

    rnd = random.Random(11)
    # OFF W11 control: the real W11 week with the pair OFF, measured exactly like the cases below
    off_rows = []
    for i in range(args.count):
        case[0] = f"OFF{i + 1}"
        TO.mark(f"{case[0]} start")
        FP.set_enabled(False)
        core = copy.deepcopy(template)
        week0 = int(core.state.current_week)
        off_state = (FP.enabled(), FP.session() is None, FP._SESSION is None, workers())
        r = T._step(core, None)
        week1 = int(core.state.current_week)
        core = None
        time.sleep(rnd.uniform(0.5, 1.5))
        x = settle(off=True)
        c = censuses[-1]
        rep_h, closed_h = FP.census_host_replaced(ident, c), FP.census_host_closed(ident, c)
        gate = FP.census_gate(ident, [c])
        ok = (r["hash"], r["dispatch"]) == (ref["hash"], ref["dispatch"]) and off_state == (False, True, True, 0) \
            and (week0, week1) == (11, 12) and clean(x) and not gate
        off_rows.append({"week": [week0, week1], "hash": r["hash"][:12], "replaced": rep_h, "closed": closed_h})
        check(f"OFF W11 control {i + 1}: real W11 week played with the pair OFF, back to the baseline", ok,
              f"week {week0} -> {week1}, hash same {r['hash'] == ref['hash']} ({r['hash'][:12]}), OFF state "
              f"{off_state}, {res(x)}, host replaced {rep_h or 'none'}, host closed {closed_h or 'none'}"
              + (f", gate {gate[:3]}" if gate else ""))
    FP.set_enabled(True, check_pool=False)
    # A: shutdown before ready
    for i in range(args.count):
        case[0] = f"A{i + 1}"
        TO.mark(f"{case[0]} start")
        s = FP.session()
        s.start_background()
        gen = s._gen
        b = dict(s.stats)
        r = T._step(copy.deepcopy(template), s)
        was_ready = gen.ready
        FP.shutdown()
        FP.set_enabled(True, check_pool=False)
        d, reaped = delta(b, s.stats), gen.reaped
        s = gen = None
        x = settle()
        ok = (r["hash"], r["dispatch"]) == (ref["hash"], ref["dispatch"]) and clean(x) and reaped and \
            d["failed_generations"] == 0 and d["fallback_error"] == 0 and (was_ready or d["not_ready"] >= 1)
        check(f"A{i + 1} shutdown before ready", ok and not was_ready,
              f"ready at shutdown {was_ready}, hash same {r['hash'] == ref['hash']}, {d}, {res(x)}")
    # B: death before ready
    done = tries = 0
    while done < args.count and tries < 4 * args.count:
        tries += 1
        case[0] = f"B try {tries}"
        TO.mark(f"{case[0]} start")
        s = FP.session()
        s.start_background()
        gen = s._gen
        t0 = time.time()
        while gen.pid < 0 and time.time() - t0 < 60:
            time.sleep(0.005)
        time.sleep(rnd.uniform(0.0, 0.3))
        if gen.ready or gen.pid < 0:
            FP.shutdown()
            FP.set_enabled(True, check_pool=False)
            continue
        done += 1
        case[0] = f"B{done}"
        TO.mark(f"{case[0]} kill")
        b = dict(s.stats)
        gen.proc_kill()  # R12: through the pair's process lock
        r = T._step(copy.deepcopy(template), s)
        wait_reaped(s, gen)
        d = delta(b, s.stats)
        FP.shutdown()  # also a replacement the week may have started
        FP.set_enabled(True, check_pool=False)
        reaped = gen.reaped
        s = gen = None
        x = settle()
        ok = (r["hash"], r["dispatch"]) == (ref["hash"], ref["dispatch"]) and clean(x) and reaped and \
            d["failed_generations"] == 1 and d["ended_death"] == 1 and d["fallback_error"] == 0 and d["used"] == 0
        check(f"B{done} worker death before ready", ok, f"hash same {r['hash'] == ref['hash']}, {d}, {res(x)}")
    if done < args.count:
        check("B enough deaths before ready", False, f"{done} of {args.count} (the worker was ready too soon)")
    # C: death after ready, right after the answer was asked
    for i in range(args.count):
        case[0] = f"C{i + 1}"
        TO.mark(f"{case[0]} start")
        s = FP.session()
        if not s.wait_ready(300):
            check(f"C{i + 1} ready", False, str(s.stats))
            break
        gen = s._gen
        orig = s.submit

        def submit_then_kill(*a, _orig=orig, _gen=gen, **k):
            ok = _orig(*a, **k)
            _gen.proc_kill()
            return ok

        s.submit = submit_then_kill
        b = dict(s.stats)
        try:
            r = T._step(copy.deepcopy(template), s)
        finally:
            del s.submit
        wait_reaped(s, gen)
        d, reaped = delta(b, s.stats), gen.reaped
        s = gen = orig = submit_then_kill = None
        x = settle()
        ok = (r["hash"], r["dispatch"]) == (ref["hash"], ref["dispatch"]) and clean(x) and reaped and \
            d["fallback_error"] == 1 and d["failed_generations"] == 1 and d["used"] == 0
        check(f"C{i + 1} worker death after ready", ok, f"hash same {r['hash'] == ref['hash']}, {d}, {res(x)}")
    # D: late answer after ready
    for i in range(args.count):
        case[0] = f"D{i + 1}"
        TO.mark(f"{case[0]} start")
        s = FP.session()
        if not s.wait_ready(300):
            check(f"D{i + 1} ready", False, str(s.stats))
            break
        gen = s._gen
        b = dict(s.stats)
        w0, f0 = FP.MIN_WAIT_S, FP.WAIT_FACTOR
        FP.MIN_WAIT_S, FP.WAIT_FACTOR = 0.0, 0.0
        try:
            r = T._step(copy.deepcopy(template), s)
        finally:
            FP.MIN_WAIT_S, FP.WAIT_FACTOR = w0, f0
        wait_reaped(s, gen)
        d, reaped = delta(b, s.stats), gen.reaped
        s = gen = orig = submit_then_kill = None
        x = settle()
        ok = (r["hash"], r["dispatch"]) == (ref["hash"], ref["dispatch"]) and clean(x) and reaped and \
            d["fallback_wait"] == 1 and d["ended_timeout"] == 1 and d["used"] == 0
        check(f"D{i + 1} late answer after ready", ok, f"hash same {r['hash'] == ref['hash']}, {d}, {res(x)}")
    # E: reuse
    case[0] = "E"
    TO.mark("E start")
    s = FP.session()
    ok_ready = s.wait_ready(300)
    b = dict(s.stats)
    r = T._step(copy.deepcopy(template), s)
    d = delta(b, s.stats)
    check("E reuse: a new worker, ready, its answer used", ok_ready and r["hash"] == ref["hash"] and d["used"] == 1,
          f"{d}, {r['wall_ms']:.0f} ms")
    # F: save and resume
    case[0] = "F"
    TO.mark("F start")
    p2 = os.path.join(tmp, "resaved.sgs")
    save_simulation(copy.deepcopy(template), p2)
    b = dict(s.stats)
    core = loader.load(p2)
    r1 = T._step(core, s)
    core = loader.load(p2)
    r2 = T._step(core, s)
    d = delta(b, s.stats)
    check("F save and resume: loaded and played at once, twice", r1["hash"] == ref["hash"] and r2["hash"] ==
          ref["hash"] and d["fallback_error"] == 0 and d["failed_generations"] == 0,
          f"{d}, {r1['wall_ms']:.0f} / {r2['wall_ms']:.0f} ms")
    case[0] = "end"
    TO.mark("end start")
    FP.shutdown()
    s = core = None
    x = settle()
    check("end: after shutdown back to the baseline", clean(x) and x[2] - base[2] < 20.0,
          f"{res(x)}; RSS change {x[2] - base[2]:+.0f} MiB")
    # R12: per kind of handle, every case's census: the pair's own kinds exactly back, no other kind growing
    bad = FP.census_gate(ident, censuses)
    check("handles by kind (R13): own kinds and Python locks exact, no kind above the baseline (no allowance)",
          not bad,
          f"baseline {ident.kinds}, end "
          f"{censuses[-1]['kinds'] if censuses and censuses[-1] else None}; {bad or 'no problem'}")
    host = [FP.census_host_closed(ident, c) for c in censuses]
    print(f"closed by the host itself (baseline handles no longer referring to their object, kinds other than the "
          f"pair's own): {[h for h in host if h] or 'none'}")
    replaced = [FP.census_host_replaced(ident, c) for c in censuses]
    print(f"replaced by the host itself (new handles of kinds the pair never opens, within their baseline count; *: "
          f"the same slot, another object): {[h for h in replaced if h] or 'none'}")
    off_kinds = sorted({k for r in off_rows for k in list(r["replaced"]) + list(r["closed"])})
    on_kinds = sorted({k for h in replaced + host for k in h} - set(off_kinds))
    print(f"OFF W11 control: kinds the host replaced or closed with no pair at all {off_kinds or 'none'}; kinds seen "
          f"only in the pair cases {on_kinds or 'none'} (listed, not counted away)")
    if bad and censuses:  # report only (after every measurement): what each new handle left open refers to
        print(f"new handles described (last measurement): {ident.describe_new(censuses[-1])}")
    if bad or args.thread_origin:  # ETS-M45-R14-THREAD-ORIGIN: report only, after every measurement
        _origin_report(ident, censuses, labels, base_threads, base_threads_why, TO)
    if args.linger > 0:  # report only: the same objects S seconds later, or not
        TO.mark("linger start")
        time.sleep(args.linger)
        c2 = ident.census()
        TO.mark("linger measured")
        print(f"after {args.linger:.0f} s more (report only): new {_kinds_of(ident.new(c2))}, gone "
              f"{ident.gone(c2) if c2 is not None else '미검증'}")
        print(f"  described: {ident.describe_new(c2)}")
        for line in TO.origin_report(base_threads, " after the linger"):
            print(line)
    rel = ident.close()
    from game.economy import handle_identity as HI

    check("diagnostic references of the identity baseline all released (verified)", rel["ok"] and
          HI.held_references() == 0, f"held {rel['held']}, released {rel['released']}, errors "
          f"{rel['errors'] or 'none'}, still open {rel['left'] or 'none'}, held now {HI.held_references()}")
    left = [o for o in objects if any(o.values())]
    check("pair objects (R13): no generation, sender thread, Process, pipe end or un-joined thread left after any "
          "case", bool(objects) and not left, f"{left or 'none'} over {len(objects)} measurements")
    allok = bool(results) and all(r[1] for r in results)
    if not measured:
        print("RESULT: FAIL (미검증: handle / memory count unavailable)")
        return 1
    print(f"test saves in {tmp}")
    print("RESULT:", "PASS" if allok else "FAIL")
    return 0 if allok else 1


def _kinds_of(rows: list) -> dict:
    out: dict = {}
    for _slot, kind, _d in rows:
        out[kind] = out.get(kind, 0) + 1
    return out


def _origin_report(ident, censuses: list, labels: list, base_threads, why: str, TO) -> None:
    """ETS-M45-R14-THREAD-ORIGIN, report only: when the new handles appeared (per measurement, with the case it
    followed: a fixed set appears once and stays, a growing leak grows) and where their threads came from."""
    print("thread origin (report only, not a verdict):")
    for k, c in enumerate(censuses):
        rows = ident.new(c) if c is not None else None
        print(f"  measurement {k + 1} after {labels[k] if k < len(labels) else '?'}: new "
              f"{_kinds_of(rows) if rows is not None else '미검증'}")
    if base_threads is None:
        print(f"  baseline thread census 미검증: {why}")
    for line in TO.origin_report(base_threads):
        print(line)


def _trace_calls(T, FP, TO) -> None:
    """ETS-M45-R14-THREAD-ORIGIN, ``--trace-calls`` only: mark entry and exit of the calls that can start a system
    thread on the way (process creation / termination, pipe waits, Python thread starts, the W11 week, the pair's
    shutdown). Report only: each wrapper calls the original with the same arguments and returns its result."""
    import functools
    import multiprocessing.connection as mpc

    def traced(fn, name):
        @functools.wraps(fn)
        def w(*a, **k):
            TO.mark(f"> {name}")
            try:
                return fn(*a, **k)
            finally:
                TO.mark(f"< {name}")
        return w

    T._step = traced(T._step, "W11 week")
    FP.shutdown = traced(FP.shutdown, "FP.shutdown")
    mpc.wait = traced(mpc.wait, "connection.wait")
    threading.Thread.start = traced(threading.Thread.start, "Thread.start")
    if sys.platform == "win32":
        import _winapi

        for name in ("CreateProcess", "TerminateProcess", "WaitForMultipleObjects"):
            setattr(_winapi, name, traced(getattr(_winapi, name), f"_winapi.{name}"))


if __name__ == "__main__":
    sys.exit(main())
