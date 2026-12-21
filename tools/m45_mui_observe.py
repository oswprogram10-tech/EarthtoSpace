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
import os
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


TRIGGERS = {
    "none": lambda: "nothing done",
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


# ------------------------------------------------------------------------------------------- the pytest plugin
_EVENTS: list = []
_LAST: dict = {}
_GUARD = threading.local()
_LOCK = threading.Lock()
_TOOL: list = []
_T0 = time.perf_counter()


def _record(where: str, extra: dict) -> None:
    if getattr(_GUARD, "busy", False) and where != "raise":
        return  # already inside a recording on this thread (never re-enter the lock)
    was = getattr(_GUARD, "busy", False)
    _GUARD.busy = True  # an error raised by the listing itself is not observed (and cannot re-enter)
    try:
        _record_locked(where, extra)
    finally:
        _GUARD.busy = was


def _record_locked(where: str, extra: dict) -> None:
    global _LAST
    with _LOCK:  # callbacks come from every thread: one listing and comparison at a time, in order
        now = mui_files()
        changed = now != _LAST
        ev = {"t": round(time.perf_counter() - _T0, 4), "thread": threading.current_thread().name,
              "where": where, **extra, "mui": now, "changed": changed}
        if changed:
            ev["new"] = {s: p for s, p in now.items() if _LAST.get(s) != p}
            ev["gone"] = sorted(set(_LAST) - set(now))
        _EVENTS.append(ev)
        _LAST = now


def _on_raise(code, offset, exc):
    if getattr(_GUARD, "busy", False) or not isinstance(exc, (OSError, EOFError)):
        return
    _GUARD.busy = True
    try:
        line = None
        try:
            for start, _end, ln in code.co_lines():
                if start <= offset:
                    line = ln
        except Exception:  # noqa: BLE001
            pass
        _record("raise", {"exc": type(exc).__name__, "winerror": getattr(exc, "winerror", None),
                          "msg": str(exc)[:160], "at": f"{os.path.basename(code.co_filename)}:{line} "
                                                     f"{code.co_name}"})
    finally:
        _GUARD.busy = False


def pytest_configure(config):
    global _LAST
    _LAST = mui_files()
    _EVENTS.append({"t": 0.0, "where": "session start", "mui": _LAST, "changed": False})


def _start_monitoring() -> None:
    """From the test's setup on (after collection's imports, whose many missing-file errors are not the question)."""
    if _TOOL:
        return
    mon = sys.monitoring
    tool = None
    for tid in (5, 4, 3):
        try:
            mon.use_tool_id(tid, "ets-m45-mui-observe")
            tool = tid
            break
        except ValueError:
            continue
    if tool is None:
        _EVENTS.append({"where": "no sys.monitoring tool id free: raises not observed"})
        return
    mon.register_callback(tool, mon.events.RAISE, _on_raise)
    mon.set_events(tool, mon.events.RAISE)
    _TOOL.append(tool)


def pytest_runtest_setup(item):
    import game.core.engine  # noqa: F401 - import order
    from game.economy import forecast_pair as FP

    if getattr(FP.shutdown, "_ets_m45_observed", False):
        return
    real = FP.shutdown

    def shutdown(*a, **k):
        r = real(*a, **k)
        _record("after FP.shutdown (an iteration's end)", {})
        return r

    shutdown._ets_m45_observed = True
    FP.shutdown = shutdown
    _record("test setup", {})
    _start_monitoring()


def pytest_runtest_logreport(report):
    if report.when == "call":
        _record(f"test {report.outcome}", {"longrepr_tail": str(report.longrepr)[-400:] if report.failed else ""})


def pytest_unconfigure(config):
    for tool in _TOOL:
        sys.monitoring.set_events(tool, 0)
        sys.monitoring.register_callback(tool, sys.monitoring.events.RAISE, None)
        sys.monitoring.free_tool_id(tool)
    path = os.environ.get("ETS_M45_MUI_OUT")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(_EVENTS, f)


def loop(n: int) -> bool:
    import tempfile

    tmp = tempfile.mkdtemp(prefix="ets_m45_mui_")
    appeared, ok = 0, True
    for i in range(n):
        out = os.path.join(tmp, f"run{i}.json")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", ETS_M45_MUI_OUT=out,
                   PYTHONPATH=os.pathsep.join([TOOLS] + [p for p in [os.environ.get("PYTHONPATH")] if p]))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "m45_mui_observe",
                            LATE_TEST], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, env=env)
        tail = ((r.stdout or "").strip().splitlines() or [""])[-1]
        if not os.path.exists(out):
            ok = False
            print(f"loop run {i + 1}: no observation written (exit {r.returncode}) {tail} "
                  f"{(r.stderr or '')[-400:]}", flush=True)
            continue
        with open(out, encoding="utf-8") as f:
            ev = json.load(f)
        start = ev[0].get("mui", {})
        raises = [e for e in ev if e.get("where") == "raise"]
        changes = [i2 for i2, e in enumerate(ev) if e.get("changed")]
        print(f"loop run {i + 1}: test {tail}; .mui open at session start {sorted(start.values()) or 'none'}; "
              f"OSError/EOFError raised {len(raises)} (by kind {_kinds(raises)}); .mui changes {len(changes)}",
              flush=True)
        for j in changes:
            appeared += 1
            e = ev[j]
            prev = [x for x in ev[max(0, j - 3):j]]
            print(f"  CHANGE at t={e.get('t')} s, seen at {e.get('where')} {e.get('exc', '')} winerror "
                  f"{e.get('winerror')} {e.get('at', '')} thread {e.get('thread')}: new {e.get('new')} gone "
                  f"{e.get('gone')}", flush=True)
            for x in prev:
                print(f"    before it: t={x.get('t')} {x.get('where')} {x.get('exc', '')} winerror "
                      f"{x.get('winerror')} {x.get('at', '')} thread {x.get('thread')} msg {x.get('msg', '')}",
                      flush=True)
        if r.returncode != 0 and "longrepr_tail" in str(ev):
            for e in ev:
                if e.get("longrepr_tail"):
                    print(f"  test failure (as reported, not judged here): ...{e['longrepr_tail'][-300:]}",
                          flush=True)
    print(f"loop: {n} fresh processes, .mui changes seen {appeared}", flush=True)
    return ok


def _kinds(raises: list) -> dict:
    out: dict = {}
    for e in raises:
        k = f"{e['exc']}/{e['winerror']}"
        out[k] = out.get(k, 0) + 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--matrix", action="store_true")
    ap.add_argument("--loop", type=int, default=0)
    ap.add_argument("--trigger", default="")
    ap.add_argument("--on-thread", action="store_true")
    a = ap.parse_args()
    if a.trigger:
        return run_trigger(a.trigger, a.on_thread)
    if not WIN:
        print("observation (not a verdict): not Windows - a dry run of the plumbing only (no .mui files here)")
    ok = True
    if a.matrix:
        ok = matrix() and ok
    if a.loop:
        ok = loop(a.loop) and ok
    print("observation (not a verdict):", "complete" if ok else "INCOMPLETE (see above)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
