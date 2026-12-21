"""ETS-M45 observation only (never a verdict; no exception, allowance or pre-open anywhere): what opens the Windows
message-resource file ``kernel32.dll.mui`` that the pair test once reported as a new File handle (access 0x100001)?

Two parts, both printed for the record; the exit code is 0 unless the observation itself could not run:

* ``--matrix``: each candidate trigger in its own fresh process (the game imported first, as in the tests), the
  open ``.mui`` files listed before and after it (and after doing it a second time).
* ``--loop N``: the pair test ``test_a_late_answer_six_times_leaves_nothing_behind`` N times, each in a fresh
  pytest process with this file's plugin: a ``sys.monitoring`` RAISE hook (Python 3.12) lists the open ``.mui``
  files at every OSError / EOFError raised, with the thread, the error (and its Windows error code) and the code
  line, so the first appearance is placed right after the error that preceded it; the pair's ``shutdown`` (the end
  of each test iteration) is a check point too.

The listing is independent of the code it observes: every handle value of this process up to ``_MAX_SLOT`` is
asked ``GetFileType`` (disk files only) and ``GetFinalPathNameByHandleW`` - no handle-table query, no object-name
query (which can block on a pipe), no game code.
"""
from __future__ import annotations

import argparse
import json
from collections import deque
import os
import re
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.dirname(os.path.abspath(__file__))
WIN = sys.platform == "win32"
_MAX_SLOT = 0x8000
LATE_TEST = "tests/test_m4_5_forecast_pair.py::test_a_late_answer_six_times_leaves_nothing_behind"

_k32 = None


def _kernel32():
    global _k32
    if _k32 is None:
        import ctypes
        from ctypes import wintypes as wt

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetFileType.argtypes = [wt.HANDLE]
        k.GetFileType.restype = wt.DWORD
        k.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
        k.GetFinalPathNameByHandleW.restype = wt.DWORD
        _k32 = (k, ctypes, wt)
    return _k32


def mui_files() -> dict:
    """{slot: path} of every open disk file of this process whose path ends in ``.mui`` (Linux: its descriptors,
    for a dry run of the plumbing only)."""
    if not WIN:
        out = {}
        try:
            fds = os.listdir("/proc/self/fd")
        except OSError:
            return {}
        for fd in fds:
            try:
                link = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                continue
            if link.lower().endswith(".mui"):
                out[fd] = link
        return out
    k, ctypes, wt = _kernel32()
    buf = ctypes.create_unicode_buffer(1024)
    out = {}
    for v in range(4, _MAX_SLOT, 4):
        h = wt.HANDLE(v)
        if k.GetFileType(h) != 1:  # FILE_TYPE_DISK only (a pipe, a device, a non-file handle: skipped)
            continue
        n = k.GetFinalPathNameByHandleW(h, buf, 1024, 0)
        if 0 < n < 1024 and buf.value.lower().endswith(".mui"):
            out[f"0x{v:x}"] = buf.value
    return out


# ------------------------------------------------------------------------------------------------- the triggers
def _t_close_invalid():
    try:
        import _winapi
    except ImportError:
        return "n/a (Windows only)"

    try:
        _winapi.CloseHandle(0x7FFF0000)
    except OSError as e:
        return f"{type(e).__name__}: {e}"
    return "no error"


def _t_format_error():
    import ctypes

    if not hasattr(ctypes, "FormatError"):
        return "n/a (Windows only)"
    return ctypes.FormatError(109)


def _t_stat_missing():
    try:
        os.stat(os.path.join(ROOT, "no-such-dir-ets-m45", "x"))
    except OSError as e:
        return f"{type(e).__name__}: {e}"
    return "no error"


def _t_pipe_write_closed():
    import multiprocessing as mp

    r, w = mp.Pipe(duplex=False)
    r.close()
    try:
        w.send_bytes(b"x" * 100)
        return "no error"
    except OSError as e:
        return f"{type(e).__name__}: {e} (winerror {getattr(e, 'winerror', None)})"
    finally:
        w.close()


def _t_pipe_read_closed():
    import multiprocessing as mp

    r, w = mp.Pipe(duplex=False)
    w.close()
    try:
        r.recv_bytes()
        return "no error"
    except (OSError, EOFError) as e:
        return f"{type(e).__name__}: {e}"
    finally:
        r.close()


def _t_worker_killed_mid_read():
    """The late-answer shape: a reader blocked on a pipe whose writer process is killed."""
    import multiprocessing as mp

    ctx = mp.get_context("spawn")
    r, w = ctx.Pipe(duplex=False)
    p = ctx.Process(target=time.sleep, args=(30,))
    p.start()
    box = []

    def read():
        try:
            box.append(("data", r.recv_bytes()))
        except (OSError, EOFError) as e:
            box.append((type(e).__name__, str(e)))

    t = threading.Thread(target=read)
    t.start()
    time.sleep(0.3)
    w.close()  # the only writer gone, as when the worker process ends
    p.kill()
    p.join(30)
    t.join(30)
    r.close()
    p.close()
    return str(box)


def _t_getwindowsversion():
    if not hasattr(sys, "getwindowsversion"):
        return "n/a (Windows only)"
    return str(sys.getwindowsversion())


def _t_platform_fresh():
    """platform's answers recomputed (its caches cleared): win32_ver, uname, platform."""
    import platform

    platform._uname_cache = None  # win32_ver and platform() are not cached; uname is
    return f"{platform.win32_ver()} {platform.uname()} {platform.platform()}"


def _ready_pipe(use_wait: bool):
    """A pipe whose message is already there, then multiprocessing's own wait() (Windows: its zero-length read
    completes at once, the branch that asks sys.getwindowsversion(), connection.py ``wait``) or poll() (Windows:
    PeekNamedPipe sees the message first and returns before wait() - the negative control)."""
    import multiprocessing as mp
    from multiprocessing.connection import wait

    r, w = mp.Pipe(duplex=False)
    try:
        w.send_bytes(b"x")
        time.sleep(0.05)
        ready = bool(wait([r], 0)) if use_wait else r.poll(0)
        got = r.recv_bytes()
        return f"{'wait()' if use_wait else 'poll()'} ready {ready}, received {got!r}"
    finally:
        r.close()
        w.close()


TRIGGERS = {
    "none": lambda: "nothing done",
    "mp_wait_on_ready_pipe": lambda: _ready_pipe(True),
    "mp_poll_on_ready_pipe": lambda: _ready_pipe(False),
    "sys_getwindowsversion": _t_getwindowsversion,
    "platform_fresh": _t_platform_fresh,
    "close_invalid_handle": _t_close_invalid,
    "format_error": _t_format_error,
    "stat_missing": _t_stat_missing,
    "pipe_write_closed": _t_pipe_write_closed,
    "pipe_read_closed": _t_pipe_read_closed,
    "reader_writer_gone": _t_worker_killed_mid_read,
}


def run_trigger(name: str, on_thread: bool) -> int:
    sys.path.insert(0, ROOT)
    import game.core.engine  # noqa: F401 - as in the tests: the game imported before anything is observed

    before = mui_files()
    res = []

    def call():
        try:
            return TRIGGERS[name]()
        except Exception as e:  # noqa: BLE001 - reported as the trigger's result
            return f"trigger raised {type(e).__name__}: {e}"

    for _ in range(2):
        if on_thread:
            box = []
            t = threading.Thread(target=lambda: box.append(call()))
            t.start()
            t.join(60)
            r = box[0] if box else "thread did not finish"
        else:
            r = call()
        res.append((r, mui_files()))
    print(json.dumps({"trigger": name, "thread": on_thread, "before": before,
                      "after_1": res[0][1], "after_2": res[1][1], "result": str(res[0][0])[:200]}))
    return 0


def matrix() -> bool:
    ok = True
    for name in TRIGGERS:
        for on_thread in (False, True):
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "--trigger", name]
                               + (["--on-thread"] if on_thread else []), cwd=ROOT, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            line = (r.stdout or "").strip().splitlines()[-1:] or [""]
            try:
                d = json.loads(line[0])
            except ValueError:
                ok = False
                print(f"matrix {name} thread={on_thread}: no result (exit {r.returncode}) "
                      f"{(r.stdout or '')[-300:]} {(r.stderr or '')[-600:]}", flush=True)
                continue
            new1 = {s: p for s, p in d["after_1"].items() if d["before"].get(s) != p}
            new2 = {s: p for s, p in d["after_2"].items() if d["after_1"].get(s) != p}
            gone = sorted(set(d["before"]) - set(d["after_2"]))
            print(f"matrix {name:22s} thread={str(on_thread):5s}: .mui open before {len(d['before'])} "
                  f"{sorted(d['before'].values())}; new after 1st {new1 or 'none'}; new after 2nd "
                  f"{new2 or 'none'}; closed {gone or 'none'}; result {d['result']}", flush=True)
    return ok


# ------------------------------------------------------------------------- the hooks (pytest plugin or installed)
_EVENTS: list = []  # the start, the test's checkpoints and every .mui change, each with what came just before it
_RECENT: deque = deque(maxlen=8)  # the latest observed events (raises and audit events), any thread
_COUNTS: dict = {}  # raises by kind/winerror and audit events by name, all observed
_LAST: dict = {}
_GUARD = threading.local()
_LOCK = threading.Lock()
_TOOL: list = []
_T0 = time.perf_counter()
_AUDIT_SKIP = ("ctypes.", "sys._getframe", "object.__getattr__", "sys._current_frames", "builtins.id")


def _check(where: str, extra: dict, keep: bool) -> None:
    """List the .mui files now; keep the event when asked or when the list changed (with the recent events)."""
    global _LAST
    if getattr(_GUARD, "busy", False):
        return  # inside a check on this thread: what the listing itself raises or audits is not observed
    _GUARD.busy = True
    try:
        with _LOCK:  # callbacks come from every thread: one listing and comparison at a time, in order
            now = mui_files()
            changed = now != _LAST
            brief = {"t": round(time.perf_counter() - _T0, 4), "thread": threading.current_thread().name,
                     "where": where, **extra}
            if changed or keep:
                ev = dict(brief, mui=now, changed=changed, recent=list(_RECENT))
                if changed:
                    ev["new"] = {s: p for s, p in now.items() if _LAST.get(s) != p}
                    ev["gone"] = sorted(set(_LAST) - set(now))
                    ev["whose"] = _whose(ev["new"], now)
                _EVENTS.append(ev)
            _RECENT.append(brief)
            _LAST = now
    finally:
        _GUARD.busy = False


def _whose(new: dict, now: dict) -> dict:
    """For each new .mui handle: is it one of the identity baseline's own references (listed in ``_HELD`` right
    now), and which other open handle refers to the same file object (NtCompareObjects)? Observation only."""
    hi = sys.modules.get("game.economy.handle_identity")
    if not new or hi is None or not WIN:
        return {}
    out = {}
    try:
        held = set(getattr(hi, "_HELD", ()))
        p = hi._platform()
        for slot in new:
            v = int(slot, 16)
            same = sorted(o for o in now if o != slot and now[o] == new[slot]
                          and p.same(v, int(o, 16)) == "same")
            out[slot] = {"baseline_ref": v in held, "same_object_as": same}
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def _count(key: str) -> None:
    _COUNTS[key] = _COUNTS.get(key, 0) + 1


def _on_raise(code, offset, exc):
    if getattr(_GUARD, "busy", False) or not isinstance(exc, (OSError, EOFError)):
        return
    line = None
    try:
        for start, _end, ln in code.co_lines():
            if start <= offset:
                line = ln
    except Exception:  # noqa: BLE001
        pass
    _count(f"raise {type(exc).__name__}/{getattr(exc, 'winerror', None)}")
    _check("raise", {"exc": type(exc).__name__, "winerror": getattr(exc, "winerror", None), "msg": str(exc)[:160],
                     "at": f"{os.path.basename(code.co_filename)}:{line} {code.co_name}"}, keep=False)


def _on_audit(event: str, args) -> None:
    if getattr(_GUARD, "busy", False) or event.startswith(_AUDIT_SKIP):
        return
    try:
        detail = repr(args)[:160]
    except Exception:  # noqa: BLE001
        detail = "?"
    _count(f"audit {event}")
    _check("audit", {"event": event, "args": detail}, keep=False)


def _start_monitoring() -> None:
    """Raises (OSError, EOFError) and audit events, from the observed code's start on."""
    if _TOOL:
        return
    mon = sys.monitoring
    for tid in (5, 4, 3):
        try:
            mon.use_tool_id(tid, "ets-m45-mui-observe")
        except ValueError:
            continue
        mon.register_callback(tid, mon.events.RAISE, _on_raise)
        mon.set_events(tid, mon.events.RAISE)
        _TOOL.append(tid)
        break
    else:
        _EVENTS.append({"where": "no sys.monitoring tool id free: raises not observed"})
    sys.addaudithook(_on_audit)  # cannot be removed: used in observation processes only


def _write(path: str | None) -> None:
    for tool in _TOOL:
        sys.monitoring.set_events(tool, 0)
        sys.monitoring.register_callback(tool, sys.monitoring.events.RAISE, None)
        sys.monitoring.free_tool_id(tool)
    _TOOL.clear()
    hi = sys.modules.get("game.economy.handle_identity")
    prepared = dict(getattr(hi, "_HOST_ONCE", {}) or {}) if hi else {}
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"events": _EVENTS, "counts": _COUNTS, "prepared": prepared}, f)


def _wrap_shutdown() -> None:
    import game.core.engine  # noqa: F401 - import order
    from game.economy import forecast_pair as FP

    if getattr(FP.shutdown, "_ets_m45_observed", False):
        return
    real = FP.shutdown

    def shutdown(*a, **k):
        r = real(*a, **k)
        _check("after FP.shutdown", {}, keep=True)
        return r

    shutdown._ets_m45_observed = True
    FP.shutdown = shutdown


def pytest_configure(config):
    global _LAST
    _LAST = mui_files()
    _EVENTS.append({"t": 0.0, "where": "session start", "mui": _LAST, "changed": False})


def pytest_runtest_setup(item):
    _wrap_shutdown()
    _check("test setup", {}, keep=True)
    _start_monitoring()  # from the test's setup on (collection's many import misses are not the question)


def pytest_runtest_logreport(report):
    if report.when == "call":
        _check(f"test {report.outcome}", {"longrepr_tail": str(report.longrepr)[-400:] if report.failed else ""},
               keep=True)


def pytest_unconfigure(config):
    _write(os.environ.get("ETS_M45_MUI_OUT"))


def run_observed_script(argv: list) -> int:
    """Run a tool script (``argv[0]``) with the hooks installed from its first line on; the record is written at
    exit to ``ETS_M45_MUI_OUT``."""
    import atexit
    import runpy

    global _LAST
    sys.path.insert(0, ROOT)
    _LAST = mui_files()
    _EVENTS.append({"t": 0.0, "where": "process start", "mui": _LAST, "changed": False})
    atexit.register(_write, os.environ.get("ETS_M45_MUI_OUT"))
    _start_monitoring()
    sys.argv = list(argv)
    try:
        runpy.run_path(argv[0], run_name="__main__")
    except SystemExit as e:
        return int(e.code or 0) if not isinstance(e.code, str) else 1
    return 0


def _report(label: str, i: int, data: dict, tail: str) -> int:
    ev, counts = data["events"], data["counts"]
    start = ev[0].get("mui", {})
    changes = [e for e in ev if e.get("changed")]
    raises = {k[6:]: v for k, v in sorted(counts.items()) if k.startswith("raise ")}
    audits = sum(v for k, v in counts.items() if k.startswith("audit "))
    print(f"{label} run {i + 1}: {tail}; .mui open at the start {sorted(start.values()) or 'none'}; raised "
          f"{raises}; audit events {audits}; .mui changes {len(changes)}", flush=True)
    for e in changes:
        print(f"  CHANGE at t={e.get('t')} s, seen at {e.get('where')} {e.get('exc', '')}{e.get('event', '')} "
              f"winerror {e.get('winerror')} {e.get('at', '')}{e.get('args', '')} thread {e.get('thread')}: "
              f"new {e.get('new')} gone {e.get('gone')}"
              f"{(' whose ' + str(e['whose'])) if e.get('whose') else ''}", flush=True)
        for x in e.get("recent", [])[-5:]:
            print(f"    before it: t={x.get('t')} {x.get('where')} {x.get('exc', '')}{x.get('event', '')} "
                  f"{x.get('winerror', '')} {x.get('at', '')}{x.get('args', '')} thread {x.get('thread')} "
                  f"{x.get('msg', '')}", flush=True)
    for e in ev:
        if e.get("longrepr_tail"):
            print(f"  test failure (as reported, not judged here): ...{e['longrepr_tail'][-300:]}", flush=True)
    return len(changes)


def _runs(label: str, n: int, cmd: list) -> bool:
    import tempfile

    tmp = tempfile.mkdtemp(prefix="ets_m45_mui_")
    seen, ok, k32, k32_ref, k32_other = 0, True, 0, 0, 0
    for i in range(n):
        out = os.path.join(tmp, f"{label}{i}.json")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", ETS_M45_MUI_OUT=out,
                   PYTHONPATH=os.pathsep.join([TOOLS] + [p for p in [os.environ.get("PYTHONPATH")] if p]))
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=1200, env=env)
        lines = [x for x in (r.stdout or "").strip().splitlines() if x.strip()]
        tail = f"exit {r.returncode}, last line: {(lines or [''])[-1][:160]}"
        if not os.path.exists(out):
            ok = False
            print(f"{label} run {i + 1}: no observation written ({tail}) {(r.stderr or '')[-400:]}", flush=True)
            continue
        with open(out, encoding="utf-8") as f:
            data = json.load(f)
        seen += _report(label, i, data, tail)
        # the handle the checks' own pre-call verified before any baseline (report 22.12): expected, once; any other
        # kernel32.dll.mui handle would be a second one, which the mechanism says cannot happen
        prep = str(data.get("prepared", {}).get("detail", ""))
        print(f"  pre-call (before any baseline): {prep or 'not made in this process'}", flush=True)
        pre_slots = set(re.findall(r"'(0x[0-9a-f]+) ", prep))
        for e in data["events"]:
            whose = e.get("whose") or {}
            if "error" in whose:
                print(f"  attribution error (observation): {whose['error']}", flush=True)
            for slot, p in (e.get("new") or {}).items():
                if "kernel32.dll.mui" in p.lower():
                    w = whose.get(slot, {})
                    if slot in pre_slots:
                        k32 += 1
                    elif w.get("baseline_ref") and pre_slots & set(w.get("same_object_as", [])):
                        # a DuplicateHandle the identity baseline made of the pre-call's own file object
                        k32_ref += 1
                    else:
                        k32_other += 1
                        print(f"  kernel32.dll.mui {slot} NOT the pre-call's handle nor a baseline reference to it "
                              f"({w or 'no attribution'})", flush=True)
    print(f"{label}: {n} fresh processes, .mui changes seen {seen}, kernel32.dll.mui appearances: the pre-call's "
          f"{k32}, the identity baseline's own references to that same file object {k32_ref}, any other "
          f"{k32_other}", flush=True)
    return ok


def loop(n: int) -> bool:
    return _runs("loop", n, [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p",
                             "m45_mui_observe", LATE_TEST])


def r10(n: int) -> bool:
    return _runs("r10", n, [sys.executable, os.path.abspath(__file__), "--run-observed",
                            os.path.join(TOOLS, "m45_r10_worker_check.py"), "failures", "--count", "6"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--matrix", action="store_true")
    ap.add_argument("--loop", type=int, default=0)
    ap.add_argument("--trigger", default="")
    ap.add_argument("--on-thread", action="store_true")
    ap.add_argument("--r10", type=int, default=0, help="the R10 failure check N times, each observed")
    ap.add_argument("--run-observed", nargs=argparse.REMAINDER, default=None, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.run_observed:
        return run_observed_script(a.run_observed)
    if a.trigger:
        return run_trigger(a.trigger, a.on_thread)
    if not WIN:
        print("observation (not a verdict): not Windows - a dry run of the plumbing only (no .mui files here)")
    ok = True
    if a.matrix:
        ok = matrix() and ok
    if a.loop:
        ok = loop(a.loop) and ok
    if a.r10:
        ok = r10(a.r10) and ok
    print("observation (not a verdict):", "complete" if ok else "INCOMPLETE (see above)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
