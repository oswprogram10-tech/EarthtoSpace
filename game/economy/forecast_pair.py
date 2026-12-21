"""M4-5 relief forecast pair (ETS-M45-R9-FORECAST-PAIR, R10 worker lifecycle): one independent projection on a
second CPU process.

Default OFF. Off, nothing here runs and the relief check is the serial one, unchanged.

What runs in parallel, and why it is exact
------------------------------------------
``relief_pilot.protect_allowance`` projects the week ``PROTECT_HORIZON_WEEKS`` ahead once without a purchase (the
base run), then tries purchases of ``floor(surplus * share)`` for the shares in ``PROTECT_STEPS``, largest first, and
stops at the first that passes. The first purchase under test depends on the base run (``surplus`` comes from the
base run's real surplus and the stricken people's projected need), so the base run and the first trial are NOT run
side by side. Once the base run is done, the first two trials are fixed: the same start state, the same week, the
same real-surplus limits and the same early-stop rule (all from the base run), with the quantities ``floor(surplus *
PROTECT_STEPS[0])`` and ``floor(surplus * PROTECT_STEPS[1])``. Neither reads the other. So while this process runs
the first trial, the second process runs the second; the second's result is used only when the serial check would
run that same trial (the first failed), and only once. Every other projection stays in this process, in the same
order. ``_project`` is a pure function of its inputs (it works on its own copy of the start), so the second
process's result is the serial result; the tests and tools compare them byte for byte.

Worker lifecycle (ETS-M45-R10-WORKER-RECOVERY)
----------------------------------------------
* One worker at a time, called a generation. A generation is a ``multiprocessing`` "spawn" process (the Windows
  default, used on every platform) with two one-way pipes, and one sender thread in this process. The sender thread
  starts the process (so the simulation thread never waits for a start), then writes the requests the simulation
  thread queued for it. This process keeps only its own pipe ends: when the worker ends, a pending write fails with a
  broken pipe and a read with end-of-file, so nothing here can wait on a dead worker.
* The worker warms itself: it loads the 1836 scenario file and projects one week (every Numba kernel of a weekly tick
  loaded), then reports ready. Nothing is sent to it before that.
* Not ready (just started, just loaded, restarting, given up): ``prepare`` returns at once and the relief check runs
  every projection here, exactly as when OFF. No waiting and no start-up work on the simulation thread.
* A failure (a wait longer than ``wait_limit``, a dead worker, a send, pickling or worker error, a write stuck longer
  than the wait limit) ends that generation for good: the process is terminated (then killed) with bounded waits,
  the sender thread is ended and joined, every pipe end and the process handle are closed, and its answers can never
  be used (a request is tagged with the generation and a sequence number valid only inside one call). A later use
  starts a new generation in the background. After ``MAX_FAILURES`` failures in a row the pair stays serial for the
  rest of this process.
* Turning off, ``shutdown`` and the end of the program (before Python waits for threads) close the generation the
  same way. The sender thread is an ordinary (non-daemon) thread that is always ended, not hidden.
* Nothing of this is saved or hashed: saves and state hashes are the same ON and OFF.
* A frozen (packaged) build uses it only if its entry point called ``multiprocessing.freeze_support()`` and marked
  ``FROZEN_READY``; otherwise it stays serial. It stays serial when this process's Numba thread pool plus the worker
  would not fit in the cores (``pool_fits``): measured, that makes the game slower, not faster.

Process and pipe ownership (ETS-M45-R12-WINDOWS-WORKER-CLOSE)
--------------------------------------------------------------
* The pair alone owns a worker's ``Process`` object. Every use of it (a poll, a kill, a bounded wait, the close) goes
  through the generation's ``proc_lock``, held for one short step at a time, so the process handle is never closed
  while another thread waits on it or polls it. (Windows R11: a wait in one thread while another closed the handle
  crashed once with 0xc0000008, STATUS_INVALID_HANDLE; closing a handle with a wait pending on it is undefined.)
* The worker is taken off ``multiprocessing``'s list of children right after it starts: otherwise any other
  ``Process.start()`` or ``active_children()`` anywhere in the program polls its handle from another thread, outside
  that lock. ``live_workers()`` lists the workers this process started and has not finished with (still running or
  not yet closed) for the checks that nothing stays behind.
* A process the sender thread finished starting after its generation was already closed is ended and closed by the
  sender thread itself (exactly one of the two closes it).
* The request pipe end is closed only by its writer (the sender thread), or after that thread has ended; it is never
  closed under a pending write. ``handle_census()`` counts this process's handles by kind (Windows object types,
  Linux descriptor kinds and pipe identities), so a leak of the pair's own pipes or process handles can be told apart
  from other handles the host opens and closes meanwhile.

Reclamation of ended objects (ETS-M45-R13-INTEGRATION)
-------------------------------------------------------
* Every sender thread is joined by the pair, also one that ended its own generation (a failed write or start): it
  stays on a list until the pair has seen it end (at the next use: ``start_background``, ``ready``, ``prepare``,
  ``finish``, ``close``, or ``reclaim()``). (Python keeps the lock of an ended thread that nobody joined until the
  next thread starts: Windows counted it as one more Semaphore handle while errors went on.)
* The pair keeps no reference to an ended generation: the answer asked for in the current call names its generation
  weakly. An ended generation's own locks and queue (on Windows about five Semaphore handles) go with it; a caller
  that still holds it keeps only those, never a pipe, process or thread handle (Codex measured 53 -> 58 -> 63 -> 58
  -> 53 Semaphores for 0 -> 1 -> 2 -> 1 -> 0 ended generations held by a tool).
* ``live_objects()`` counts the generations, sender threads, worker ``Process`` objects and pipe ends that still
  exist (weakly registered, so the count itself holds nothing), and the threads not yet joined. The checks require
  them all to be 0 once a session is closed; and by the identity of every handle (``census_gate``): no handle
  opened during the run may stay open, the pair's own kinds and Python locks' Semaphores are the very baseline
  handles, and a baseline handle the host closed by itself is listed by its identity (no growth allowance, no moving
  baseline).

Turn on: environment ``ETS_M45_FORECAST_PAIR=1`` before the game starts (``build/m2_app.py`` then also sizes the
game's Numba thread pool, unless ``NUMBA_NUM_THREADS`` is set), or ``set_enabled(True)`` (tools, tests).
"""
from __future__ import annotations

import atexit
import functools
import os
import pickle
import queue
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import Any

ENV = "ETS_M45_FORECAST_PAIR"
FROZEN_READY = False  # a packaged entry point sets this after calling multiprocessing.freeze_support()
MIN_WAIT_S = 2.0  # TODO(balance): not a game rule; how long a ready worker may lag before the trial runs here
WAIT_FACTOR = 3.0  # ... or this many times the base projection's own time, whichever is longer
MAX_FAILURES = 3  # TODO(balance): not a game rule; failed generations in a row before staying serial
JOIN_S = 2.0  # bound of each wait for a worker process or the sender thread to end
WORKER_THREADS = int(os.environ.get("ETS_M45_FORECAST_PAIR_THREADS", "1") or 1)  # Numba threads in the 2nd process
WARM_SCENARIO = "data/scenario_1836.json"  # what the worker loads to warm itself (the relief pilot's scenario)

_WORKER_ENV = ("NUMBA_NUM_THREADS", "OMP_WAIT_POLICY", "KMP_BLOCKTIME", ENV)
_OVERRIDE: bool | None = None
_CHECK_POOL = True
_IN_WORKER = False  # True inside the worker process
_SESSION: "_Pair | None" = None
_LOCK = threading.Lock()
_SPAWN_LOCK = threading.Lock()  # one process start at a time (it briefly sets the environment the worker copies)


def set_enabled(on: bool | None, check_pool: bool = True) -> None:
    """Tools and tests: force ON / OFF (None: follow the environment). Turning off stops the worker.
    ``check_pool=False`` (tests of exactness only) skips the core-budget check below, which is about speed."""
    global _OVERRIDE, _CHECK_POOL
    _OVERRIDE = on
    _CHECK_POOL = bool(check_pool)
    if on is False:
        shutdown()


def main_thread_budget(cpu_count: int | None = None) -> int:
    """Numba threads for the game process when the pair is ON: the cores minus the worker's and one for the window
    and the system (at least 1). Measured on 4 cores (OpenMP layer): a game process whose own Numba thread pool plus
    the worker exceed the cores runs its projections about 10x slower while the worker computes, because idle
    OpenMP threads spin; a pool of 3 or less with a 1-thread worker ran at full speed. A pool size can only be set
    before Numba loads (``build/m2_app.py`` does it when the pair is requested)."""
    n = int(cpu_count if cpu_count is not None else (os.cpu_count() or 1))
    return max(1, n - max(1, WORKER_THREADS) - 1)


def pool_fits() -> bool:
    """True when this process's Numba thread pool leaves the worker its core (see ``main_thread_budget``)."""
    try:
        import numba

        pool = int(numba.config.NUMBA_NUM_THREADS)
    except Exception:  # noqa: BLE001
        return False
    return pool + max(1, WORKER_THREADS) <= int(os.cpu_count() or 1)


def enabled() -> bool:
    if _IN_WORKER:
        return False  # never a worker of its own inside the worker
    on = _OVERRIDE if _OVERRIDE is not None else os.environ.get(ENV, "") == "1"
    if not on:
        return False
    if getattr(sys, "frozen", False) and not FROZEN_READY:
        return False
    if _CHECK_POOL and not pool_fits():
        return False  # it would make the game slower, not faster: stay serial
    return True


def session() -> "_Pair | None":
    """The process's pair session when ON, else None."""
    global _SESSION
    if not enabled():
        return None
    with _LOCK:
        if _SESSION is None:
            _SESSION = _Pair()
        return _SESSION


def start_soon() -> None:
    """Start the worker in the background if ON and none is running (returns at once; called when a relief game
    starts or loads, and at a week with an open relief order)."""
    s = session()
    if s is not None:
        s.start_background()


def shutdown() -> None:
    global _SESSION
    with _LOCK:
        s, _SESSION = _SESSION, None
    if s is not None:
        s.close()


# At the end of the program: before Python waits for its non-daemon threads (so the sender thread is ended first),
# and again with the ordinary exit functions (idempotent).
try:
    threading._register_atexit(shutdown)  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001 - older or unusual runtimes: the ordinary exit function below still runs
    pass
atexit.register(shutdown)


def warm_scenario_path() -> str:
    """The scenario file the worker warms itself on (absolute), or "" when it cannot be found."""
    try:
        from build.numba_cache import resolve_resource

        return str(resolve_resource(WARM_SCENARIO))
    except Exception:  # noqa: BLE001
        pass
    p = Path(__file__).resolve().parents[2] / WARM_SCENARIO
    return str(p) if p.exists() else ""


def pid_alive(pid: int) -> bool:
    """Whether a process id is running, without touching it (os.kill(pid, 0) would end it on Windows)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # argument and result types set: a handle is pointer-sized
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = wintypes.DWORD()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a finished child not yet reaped is a zombie: not running
        with open(f"/proc/{int(pid)}/stat", encoding="ascii") as f:
            return f.read().split(") ")[-1][:1] != "Z"
    except OSError:
        return True


def peak_rss_mb() -> float:
    """This process's peak resident memory in MB (Linux/macOS: getrusage, Windows: GetProcessMemoryInfo)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return float(pmc.PeakWorkingSetSize) / 1e6
            return -1.0
        if sys.platform.startswith("linux"):
            # VmHWM: this process image's own high-water mark (getrusage's ru_maxrss keeps the parent's across the
            # fork + exec a spawned process starts with)
            with open("/proc/self/status", encoding="ascii") as f:
                for line in f:
                    if line.startswith("VmHWM:"):
                        return float(line.split()[1]) / 1e3
        import resource

        kb = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return kb / 1e6 if sys.platform == "darwin" else kb / 1e3
    except Exception:  # noqa: BLE001 - a measurement only
        return -1.0


def open_handles() -> int:
    """This process's open kernel handles (Windows: GetProcessHandleCount) or file descriptors (Linux), else -1 (not
    measured: a check that needs it must fail, not pass). For the checks that a worker leaves nothing behind."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # argument and result types set: a handle is pointer-sized (R10 left them unset, and the 64-bit
            # pseudo handle of this process did not convert to a C int: the count came back -1)
            k32.GetCurrentProcess.argtypes = []
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetProcessHandleCount.restype = wintypes.BOOL
            n = wintypes.DWORD()
            if k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(n)):
                return int(n.value)
            return -1
        if os.path.isdir("/proc/self/fd"):
            return len(os.listdir("/proc/self/fd"))
    except Exception:  # noqa: BLE001 - a measurement only
        pass
    return -1


# Kinds of handle the pair itself opens and closes: their counts must come back exactly (Linux: the very same pipes).
OWNED_KINDS = ("File", "Process") if sys.platform == "win32" else ("pipe",)
# R13: kinds held by the pair or by Python objects of its generations (Windows: each Python lock / event / queue is
# one Semaphore while the object lives, measured by ``tools/m45_r12_isolated_stress.py --probe``): exact as well.
EXACT_KINDS = OWNED_KINDS + (("Semaphore",) if sys.platform == "win32" else ())


def _win_object_type_names(ctypes, ntdll) -> dict:
    """Object type index -> name (NtQueryObject(NULL, ObjectTypesInformation)). Reads only this call's own buffer."""
    import struct

    size = 1 << 16
    for _ in range(8):
        buf = ctypes.create_string_buffer(size)
        ret = ctypes.c_ulong(0)
        st = ntdll.NtQueryObject(None, 3, buf, size, ctypes.byref(ret)) & 0xFFFFFFFF
        if st == 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH
            size = max(size * 2, int(ret.value) + 4096)
            continue
        if st != 0:
            return {}
        base = ctypes.addressof(buf)
        n = struct.unpack_from("<I", buf, 0)[0]
        names, off = {}, 8  # the first entry is pointer-aligned after the ULONG count
        for i in range(n):
            if off + 104 > size:
                break
            length, maxlen = struct.unpack_from("<HH", buf, off)
            ptr = struct.unpack_from("<Q", buf, off + 8)[0]
            # x64 OBJECT_TYPE_INFORMATION is 104 bytes, TypeIndex (UCHAR) at 90; the name follows the structure
            at = ptr - base if base <= ptr < base + size else off + 104
            name = bytes(buf[at:at + length]).decode("utf-16-le", "replace")
            names[struct.unpack_from("<B", buf, off + 90)[0] or i + 2] = name
            off = (off + 104 + maxlen + 7) & ~7
        return names
    return {}


def handle_census() -> dict | None:
    """This process's open handles by kind, for telling a leak of the pair's own pipes / process handles apart from
    other handles the host opens and closes meanwhile (ETS-M45-R12). Returns ``{"total", "kinds": {kind: n}, "pipes":
    sorted pipe identities (Linux) or [], "how"}``, or None when it cannot be measured (a check needing it must fail
    as 미검증). Windows: one NtQueryInformationProcess(ProcessHandleInformation) snapshot of this process's own handle
    table (type of each handle, no handle is opened or touched); Linux: /proc/self/fd."""
    try:
        if sys.platform == "win32":
            import ctypes
            import struct
            from ctypes import wintypes

            if ctypes.sizeof(ctypes.c_void_p) != 8:
                return None  # the layouts below are the 64-bit ones
            ntdll = ctypes.WinDLL("ntdll")
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.argtypes = []
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p,
                                                        ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
            ntdll.NtQueryInformationProcess.restype = ctypes.c_long
            ntdll.NtQueryObject.argtypes = [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
                                            ctypes.POINTER(ctypes.c_ulong)]
            ntdll.NtQueryObject.restype = ctypes.c_long
            names = _win_object_type_names(ctypes, ntdll)
            if not names:
                return None
            size = 1 << 16
            for _ in range(8):
                buf = ctypes.create_string_buffer(size)
                ret = ctypes.c_ulong(0)
                st = ntdll.NtQueryInformationProcess(k32.GetCurrentProcess(), 51, buf, size,
                                                     ctypes.byref(ret)) & 0xFFFFFFFF
                if st == 0xC0000004:
                    size = max(size * 2, int(ret.value) + 4096)
                    continue
                if st != 0:
                    return None
                n = struct.unpack_from("<Q", buf, 0)[0]
                kinds: dict = {}
                handles = []
                for i in range(int(n)):
                    # PROCESS_HANDLE_TABLE_ENTRY_INFO, 40 bytes: HandleValue at 0, GrantedAccess at 24,
                    # ObjectTypeIndex at 28
                    at = 16 + 40 * i
                    if at + 40 > size:
                        return None
                    value = struct.unpack_from("<Q", buf, at)[0]
                    access, t = struct.unpack_from("<II", buf, at + 24)
                    k = names.get(t, f"type#{t}")
                    kinds[k] = kinds.get(k, 0) + 1
                    handles.append([f"0x{value:x}", k, f"0x{access:x}"])  # R13: the identity of each handle
                return {"total": int(n), "kinds": kinds, "pipes": [], "handles": sorted(handles),
                        "how": "NtQueryInformationProcess/51"}
            return None
        if os.path.isdir("/proc/self/fd"):
            kinds, pipes, handles = {}, [], []
            fds = os.listdir("/proc/self/fd")
            for fd in fds:
                try:
                    link = os.readlink(f"/proc/self/fd/{fd}")
                except OSError:
                    continue  # the descriptor of the listing itself, closed meanwhile
                if link.startswith("pipe:"):
                    k = "pipe"
                    pipes.append(link)
                elif link.startswith("socket:"):
                    k = "socket"
                elif link.startswith("anon_inode:"):
                    k = link
                else:
                    k = "file"
                kinds[k] = kinds.get(k, 0) + 1
                handles.append([str(fd), k, link])  # R13: the identity of each descriptor
            return {"total": sum(kinds.values()), "kinds": kinds, "pipes": sorted(pipes), "handles": sorted(handles),
                    "how": "/proc/self/fd"}
    except Exception:  # noqa: BLE001 - a measurement only
        return None
    return None


def _ids(c: dict) -> set:
    return {tuple(h) for h in c.get("handles", [])}


def census_new(base: dict | None, c: dict | None) -> list:
    """Handles open now that were not open at the baseline (identity: Windows handle value, object type and granted
    access; Linux descriptor number, kind and target), sorted."""
    if base is None or c is None:
        return []
    return sorted(_ids(c) - _ids(base))


def census_gone(base: dict | None, c: dict | None) -> list:
    """Handles open at the baseline that are closed now (same identity), sorted: the evidence for a count below the
    baseline (each one existed before the run, so nothing the run opened)."""
    if base is None or c is None:
        return []
    return sorted(_ids(base) - _ids(c))


def census_gate(base: dict | None, series: list, final: bool = True) -> list:
    """The per-resource check of a run against its baseline (ETS-M45-R12; R13: by the identity of every handle): the
    problems found, [] when it passes. No allowance, no moving baseline:

    * Not measured (None, or a census without handle identities) fails.
    * A handle that was not open at the baseline and is still open (``census_new``) fails, whatever its kind: a new
      handle not taken back.
    * A baseline handle of ``EXACT_KINDS`` (the pair's own pipes / File / Process, and on Windows the Semaphores of
      Python locks) that is gone fails too: those kinds must be exactly the baseline's handles (Linux: the same
      pipes).
    * A baseline handle of any other kind that is gone (``census_gone``) is not a leak (it existed before the run;
      Windows closes some of its own: idle ALPC connections, thread-pool threads with their events and timers, seen
      also with the worker OFF) and is listed by its identity as evidence, not hidden.
    A handle the host opens and closes by itself is told apart only by waiting a bounded time for it to go
    (``settled_census``). ``final`` is kept for callers; every iteration is held to the same rule."""
    bad = []
    if base is None or not series or any(c is None for c in series):
        return ["handle census unavailable: 미검증"]
    if "handles" not in base or any("handles" not in c for c in series):
        return ["handle identities unavailable: 미검증"]
    for i, c in enumerate(series):
        for h in census_new(base, c):
            bad.append(f"iteration {i}: new {h[1]} {h[0]} ({h[2]}) not closed")
        for h in census_gone(base, c):
            if h[1] in EXACT_KINDS:
                bad.append(f"iteration {i}: baseline {h[1]} {h[0]} ({h[2]}) gone")
        for k in EXACT_KINDS:  # implied by the identities; kept as a count check of its own
            if c["kinds"].get(k, 0) != base["kinds"].get(k, 0):
                bad.append(f"iteration {i}: {k} {base['kinds'].get(k, 0)} -> {c['kinds'].get(k, 0)}")
        if c["pipes"] != base["pipes"]:
            bad.append(f"iteration {i}: pipes {sorted(set(c['pipes']) ^ set(base['pipes']))}")
    return bad


def census_host_closed(base: dict | None, c: dict | None) -> dict:
    """Baseline handles of kinds the pair never holds that are closed now, by kind: {kind: [identity, ...]} (each
    one open before the run: the evidence behind a count below the baseline)."""
    out: dict = {}
    for h in census_gone(base, c):
        if h[1] not in EXACT_KINDS:
            out.setdefault(h[1], []).append(h[0] if h[1] != "file" else f"{h[0]} {h[2]}")
    return out


def python_sync_objects() -> dict:
    """Live Python objects that hold a kernel object on Windows (threads, events, conditions, queues, processes,
    pipe ends), counted through the garbage collector after a collection (ETS-M45-R13): for telling a reference a
    caller still holds (a tool's loop variable keeping a finished Thread, for example) from anything of the pair."""
    import gc
    import multiprocessing.connection as mpc
    from multiprocessing.process import BaseProcess

    gc.collect()
    kinds = {"Thread": threading.Thread, "Event": threading.Event, "Condition": threading.Condition,
             "Queue": queue.Queue, "Process": BaseProcess, "Connection": mpc._ConnectionBase}
    out = dict.fromkeys(kinds, 0)
    for o in gc.get_objects():
        for name, cls in kinds.items():
            if isinstance(o, cls):
                out[name] += 1
    return out


def settled_census(base: dict | None, timeout: float = 5.0) -> dict | None:
    """The census once it passes ``census_gate`` against ``base`` (exact kinds exact, the same pipes, no kind above the
    baseline), waited for at most ``timeout`` seconds, with the pair's threads reclaimed and garbage collected between
    tries; else the last one measured (a check then fails on it)."""
    import gc

    t_end = time.perf_counter() + max(0.0, float(timeout))
    while True:
        reclaim(0.0)
        gc.collect()
        c = handle_census()
        if base is None or c is None:
            return c
        if not census_gate(base, [c]):
            return c
        if time.perf_counter() >= t_end:
            return c
        time.sleep(0.05)


# Objects of the pair that still exist, registered weakly (ETS-M45-R13): the checks that ended ones are collected.
_OBJECTS = {k: weakref.WeakSet() for k in ("generations", "threads", "processes", "pipe_ends")}
# Sender threads started and not yet seen ended by another thread (joined): see ``reclaim``.
_UNJOINED: list = []


def _track(kind: str, obj) -> None:
    try:
        with _REG_LOCK:
            _OBJECTS[kind].add(obj)
    except TypeError:  # noqa: PERF203 - not weakly referable on an unusual runtime: then not counted
        pass


def reclaim(timeout: float = 0.0) -> int:
    """Join the pair's sender threads that have ended (waiting up to ``timeout`` seconds in all for ones still
    ending); returns how many are still running. Called at each use of the pair and when it closes, so an ended
    thread is joined even when it ended its own generation (nobody else would join it)."""
    with _REG_LOCK:
        todo = list(_UNJOINED)
    t_end = time.perf_counter() + max(0.0, float(timeout))
    me = threading.current_thread()
    done = []
    for t in todo:
        if t is me:
            continue
        t.join(max(0.0, t_end - time.perf_counter()))
        if not t.is_alive():  # seen ended here: Python drops the thread's lock now (not at the next thread start)
            done.append(t)
    with _REG_LOCK:
        for t in done:
            try:
                _UNJOINED.remove(t)
            except ValueError:
                pass
        return len(_UNJOINED)


def live_objects() -> dict:
    """How many of the pair's generations, sender threads, worker Process objects and pipe ends still exist, and how
    many sender threads are not yet joined (``unjoined``) and workers not finished with (``workers``). All 0 once a
    session is closed and nothing outside holds an ended generation (call ``gc.collect()`` first for cycles)."""
    with _REG_LOCK:
        out = {k: len(v) for k, v in _OBJECTS.items()}
        out["unjoined"] = len(_UNJOINED)
        out["workers"] = len(_WORKER_PIDS)
    return out


# Worker processes this process started and has not finished with (pid -> generation): removed only once the process
# has ended and its handle is closed.
_WORKER_PIDS: dict = {}
_REG_LOCK = threading.Lock()


def _register(pid: int, number: int) -> None:
    with _REG_LOCK:
        _WORKER_PIDS[int(pid)] = int(number)


def _unregister(pid: int) -> None:
    with _REG_LOCK:
        _WORKER_PIDS.pop(int(pid), None)


def live_workers() -> list:
    """Workers this process started and has not finished with: still running, or ended but their process handle not
    closed (both left behind). The pair takes its workers off ``multiprocessing.active_children()``, so leak checks
    use this; ``pid_alive`` says which of them still run."""
    with _REG_LOCK:
        return sorted(_WORKER_PIDS)


# ----------------------------------------------------------------------------------------------- worker process
def _worker_main(req, rep, threads: int = 1, warm_path: str = "") -> None:
    """The second process: warms itself, then keeps the latest start state and runs the trial it is asked for on it.
    ``req`` is its read end of the request pipe, ``rep`` its write end of the reply pipe."""
    global _IN_WORKER
    _IN_WORKER = True
    os.environ[ENV] = "0"
    import numba

    # the parallel kernels write strictly per index (no cross-iteration sums), so the thread count never changes a
    # result; one thread here keeps the two processes' thread pools from fighting over the cores
    try:
        numba.set_num_threads(max(1, min(int(threads), numba.config.NUMBA_NUM_THREADS)))
    except Exception:  # noqa: BLE001
        pass

    import gc
    import multiprocessing as mp

    def send(msg) -> bool:
        try:
            rep.send_bytes(pickle.dumps(msg, protocol=pickle.HIGHEST_PROTOCOL))
            return True
        except (OSError, EOFError, ValueError):
            return False  # the game process closed its end or is gone

    try:
        from game.core.engine import SimulationCore
        from game.economy import relief_pilot as R

        if not warm_path or not os.path.exists(warm_path):
            raise FileNotFoundError(f"warm scenario not found: {warm_path!r}")
        rss0, t0 = peak_rss_mb(), time.perf_counter()
        core = SimulationCore.load_scenario(warm_path, relief_pilot=True)
        t1 = time.perf_counter()
        # load / compile every kernel of a weekly tick once (one projected week, result discarded)
        R._project(core.state, int(core.state.current_week), 0.0, abort=lambda k, run: True)
        info = {"load_s": t1 - t0, "warm_s": time.perf_counter() - t0, "peak_mb_before_warm": rss0,
                "numba_cache_dir": os.environ.get("NUMBA_CACHE_DIR", "")}
        del core
        gc.collect()
    except Exception as exc:  # noqa: BLE001 - reported; the game stays serial
        send(("fatal", -1, f"warm: {type(exc).__name__}: {exc}"))
        return
    if not send(("ready", -1, time.process_time(), peak_rss_mb(), info)):
        return

    parent = mp.parent_process()
    start, start_seq, week = None, -1, -1
    while True:
        try:
            if not req.poll(1.0):
                if parent is not None and not parent.is_alive():
                    return  # the game process is gone (even killed): do not stay behind
                continue
            msg = pickle.loads(req.recv_bytes())
        except (EOFError, OSError):
            return  # the game process closed its end or is gone
        kind = msg[0]
        if kind == "stop":
            return
        try:
            if kind == "start":
                start_seq, week, start = int(msg[1]), int(msg[2]), msg[3]
            elif kind == "run":
                seq = int(msg[1])
                if seq != start_seq or start is None:
                    ok = send(("error", seq, "stale start"))
                else:
                    q, limits, bf_all, fall_room, base_over = msg[2:7]
                    out = R._project(start, week, q, limits,
                                     abort=functools.partial(R._failed_so_far, bf_all, fall_room, base_over))
                    ok = send(("result", seq, float(q), out, time.process_time(), peak_rss_mb()))
                if not ok:
                    return
        except Exception as exc:  # noqa: BLE001 - reported, the caller runs the trial itself
            if not send(("error", int(msg[1]) if len(msg) > 1 else -1, f"{type(exc).__name__}: {exc}")):
                return


# ------------------------------------------------------------------------------------------- this process's side
_WAIT_STEP_S = 0.02  # one step of a bounded wait for a worker process (proc_lock is held for one step at a time)


def _stop_process(gen: "_Gen", polite: bool) -> None:
    """End a generation's worker process with bounded waits: a polite stop gets up to a second to leave by itself; a
    failed one is killed at once (its state is worthless: nothing of it is ever used)."""
    if polite:
        gen.proc_wait(min(1.0, JOIN_S))
    if gen.proc_state() == "running":
        gen.proc_kill()
        gen.proc_wait(JOIN_S)


def _cancel_pending_write(conn) -> None:
    """Cancel a write pending on ``conn`` without closing it (called under the generation's lock, which its writer
    takes to close it). Windows: CancelIoEx on the overlapped write. POSIX: nothing is done (closing a descriptor
    under a blocked writer could make it write to another file that reuses the number); a thread that stays is
    counted as threads_not_ended."""
    if conn is None or sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.CancelIoEx.restype = wintypes.BOOL
        k32.CancelIoEx(int(conn.fileno()), None)
    except Exception:  # noqa: BLE001
        pass


def _close_quietly(conn) -> None:
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


class _ChildEnd:
    """A pipe end handed to the worker at its start, duplicated straight into the worker process (ETS-M45-R11).

    The standard pickling of a pipe end for a spawned process on Windows first duplicates the handle inside THIS
    process and lets the child take it over (and close the duplicate here) when it reads its start data. A worker
    that ends before that point (shut down or dead while starting) never takes it over, and the duplicate stays in
    this process for good: two handles per such worker (measured on Windows: +12 after six shutdowns before ready).
    Here the handle is duplicated into the worker process itself while it is being started (as multiprocessing does
    for its own locks); nothing of it stays here, whatever happens to the worker. On POSIX the same call passes the
    file descriptor to the new process, which is also what the standard pickling does there."""

    def __init__(self, conn) -> None:
        self.conn = conn

    def __reduce__(self):
        from multiprocessing import context

        popen = context.get_spawning_popen()
        if popen is None:
            raise RuntimeError("a worker pipe end can only be sent to a worker being started")
        from game.core.forecast_worker import rebuild_end

        return rebuild_end, (popen.duplicate_for_child(self.conn.fileno()), bool(self.conn.readable),
                             bool(self.conn.writable))


def _child_end_supported() -> bool:
    try:
        from multiprocessing import context

        return callable(getattr(context, "get_spawning_popen", None))
    except Exception:  # noqa: BLE001
        return False


class _Gen:
    """One worker generation: its process, this process's two pipe ends, the sender thread and its outbox."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.proc = None
        self.pid = -1  # the worker's process id once started (kept after the process object is closed)
        self.req_w = None  # this process's write end of the request pipe: only the sender thread writes or closes it
        self.rep_r = None  # this process's read end of the reply pipe: read by the simulation thread under io_lock
        self.outbox: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.ready = False
        self.dead = False  # ended: never used again
        self.reaped = False
        self.sending_since = 0.0  # perf_counter when the current write began; 0.0 when none
        self.lock = threading.Lock()  # the fields above
        self.io_lock = threading.Lock()  # a read of rep_r, or its closing: never both at once
        # R12: every use of ``proc`` (poll, kill, wait step, close): the handle is never closed while another thread
        # waits on it or polls it. Order: proc_lock before lock, never the other way round.
        self.proc_lock = threading.Lock()
        self.proc_closed = False
        _track("generations", self)

    # -- the worker process, only through these (ETS-M45-R12)
    def proc_state(self) -> str:
        """"none" (not started yet), "running", "ended" or "closed"."""
        with self.proc_lock:
            if self.proc_closed:
                return "closed"
            p = self.proc
            if p is None:
                return "none"
            try:
                return "running" if p.exitcode is None else "ended"
            except Exception:  # noqa: BLE001 - never seen: a Process object not usable here
                return "ended"

    def proc_kill(self) -> bool:
        with self.proc_lock:
            p = self.proc
            if p is None or self.proc_closed:
                return False
            try:
                p.kill()
                return True
            except Exception:  # noqa: BLE001 - already ended
                return False

    def proc_wait(self, timeout: float) -> bool:
        """Wait up to ``timeout`` seconds for the process to end, in short steps (the lock is let go between them).
        True when it has ended (or was closed)."""
        t_end = time.perf_counter() + max(0.0, float(timeout))
        while True:
            left = t_end - time.perf_counter()
            with self.proc_lock:
                if self.proc_closed:
                    return True
                p = self.proc
                if p is not None:
                    try:
                        p.join(max(0.0, min(_WAIT_STEP_S, left)))
                        if p.exitcode is not None:
                            return True
                    except Exception:  # noqa: BLE001 - never seen
                        return True
            if left <= 0.0:
                return False
            if p is None:
                time.sleep(min(_WAIT_STEP_S, left))  # not started yet

    def proc_close(self) -> bool:
        """Close the process handle once the process has ended. True when closed (or never started); False when it
        still runs (it is then left open, and counted by the caller)."""
        with self.proc_lock:
            if self.proc_closed or self.proc is None:
                return True
            try:
                if self.proc.exitcode is None:
                    return False
                self.proc.close()
            except Exception:  # noqa: BLE001
                return False
            self.proc_closed = True
        _unregister(self.pid)
        return True


class _Pair:
    """The worker generations of this process, used synchronously by the simulation thread."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._gen: _Gen | None = None
        self._gen_no = 0
        self._seq = 0
        self._live = -1  # the only sequence number whose answer may be used (in the current generation)
        self._live_gen = -1
        # (weak reference to the generation, token) of the answer asked for in the current call (R13: weak, so the
        # pair never keeps an ended generation alive)
        self._asked: tuple | None = None
        self._failures = 0  # failed generations in a row
        self._closed = False
        self.stats = {"spawned": 0, "ready": 0, "submitted": 0, "used": 0, "discarded": 0, "not_ready": 0,
                      "fallback_wait": 0, "fallback_error": 0, "fallback_stuck": 0, "failed_generations": 0,
                      "ended_death": 0, "ended_error": 0, "ended_timeout": 0, "ended_stuck": 0,
                      "closed_generations": 0, "threads_not_ended": 0, "processes_not_ended": 0, "gave_up": False,
                      "worker_cpu_s": 0.0, "worker_peak_mb": 0.0, "send_ms": 0.0, "wait_ms": 0.0,
                      "last_error": ""}

    # -- generations
    def start_background(self) -> bool:
        """Start a new generation in the background unless one is running; returns at once. False when it will not
        (given up after MAX_FAILURES, or closed). A current generation whose process has ended is ended first (a
        death, counted once)."""
        reclaim(0.0)
        gen = self._gen
        if gen is not None and not gen.dead and gen.proc_state() == "ended":
            self._end(gen, "worker ended", failed=True, cause="death")
        gen = None
        with self._lock:
            if self._closed or self.stats["gave_up"]:
                return False
            if self._gen is not None and not self._gen.dead:
                return True
            self._gen_no += 1
            gen = _Gen(self._gen_no)
            gen.thread = threading.Thread(target=self._sender, args=(gen,), daemon=False,
                                          name=f"ets-m45-forecast-pair-{gen.number}")
            self._gen = gen
            self.stats["spawned"] += 1
            _track("threads", gen.thread)
            gen.thread.start()
            with _REG_LOCK:
                _UNJOINED.append(gen.thread)  # until another thread has seen it end (``reclaim``)
            return True

    def _sender(self, gen: _Gen) -> None:
        """The generation's sender thread: starts the process, then writes queued requests until told to stop. It
        alone writes and closes the request pipe end."""
        why, req_w = "", None
        try:
            import multiprocessing as mp

            from game.core.forecast_worker import worker_main

            ctx = mp.get_context("spawn")
            req_r, req_w = ctx.Pipe(duplex=False)
            rep_r, rep_w = ctx.Pipe(duplex=False)
            for c in (req_r, req_w, rep_r, rep_w):
                _track("pipe_ends", c)
            with gen.lock:
                gen.req_w, gen.rep_r = req_w, rep_r
            try:
                ends = (_ChildEnd(req_r), _ChildEnd(rep_w)) if _child_end_supported() else (req_r, rep_w)
                proc = ctx.Process(target=worker_main, args=ends + (WORKER_THREADS, warm_scenario_path()),
                                   daemon=True, name=f"ets-m45-forecast-pair-{gen.number}")
                _track("processes", proc)
                with _SPAWN_LOCK:
                    self._spawn(proc)
                    _register(int(proc.pid), gen.number)
                with gen.proc_lock:
                    with gen.lock:
                        orphan = gen.reaped  # closed while it was starting: nobody else will close this process
                        gen.proc, gen.pid = proc, int(proc.pid)
                if orphan:
                    _stop_process(gen, False)
                    if not gen.proc_close():
                        with self._lock:
                            self.stats["processes_not_ended"] += 1
            finally:
                # this process keeps only its own ends: a worker that ends gives a broken pipe / end-of-file here
                _close_quietly(req_r)
                _close_quietly(rep_w)
            while not gen.dead:
                try:
                    item = gen.outbox.get(timeout=1.0)
                except queue.Empty:
                    if not threading.main_thread().is_alive():
                        why = "program ended"
                        break  # the program is ending without a shutdown call: end the generation anyway
                    continue
                if item is None:
                    break
                gen.sending_since = time.perf_counter()
                req_w.send_bytes(item)
                gen.sending_since = 0.0
        except Exception as exc:  # noqa: BLE001 - the generation fails; the game runs the trial itself
            why = f"sender: {type(exc).__name__}: {exc}"
        finally:
            gen.sending_since = 0.0
        if not gen.dead:  # this thread found the failure first: it ends the generation (otherwise the one that did)
            self._end(gen, why or "sender ended", failed=bool(why) and why != "program ended", join=False,
                      cause="death")
        with gen.lock:
            if gen.req_w is req_w:
                gen.req_w = None
            _close_quietly(req_w)  # by its writer, after the process is gone: nothing is pending on it any more

    def _spawn(self, proc) -> None:
        # The worker's own environment, read by Numba / OpenMP when it starts: its thread count, OpenMP threads that
        # sleep instead of spinning while they wait (measured on 4 cores: a spinning idle team in the worker made the
        # overlapped trial here 12x slower), and no pair of its own. A spawned process copies the environment at
        # start; this process's own Numba / OpenMP already read theirs and are not affected.
        saved = {k: os.environ.get(k) for k in _WORKER_ENV}
        main = sys.modules.get("__main__")
        main_file = main.__dict__.pop("__file__", None) if main is not None else None
        main_spec = main.__dict__.get("__spec__") if main is not None else None
        try:
            os.environ.update({"NUMBA_NUM_THREADS": str(max(1, WORKER_THREADS)), "OMP_WAIT_POLICY": "PASSIVE",
                               "KMP_BLOCKTIME": "0", ENV: "0"})
            # A spawned process normally imports the starting script as its __main__ first: a script without an
            # ``if __name__ == "__main__":`` guard would run again inside the worker, and the game window's modules
            # would load there for nothing. The worker needs nothing from __main__ (its entry is
            # game.core.forecast_worker), so the script is hidden from the spawn while it starts. (A packaged build
            # is started through freeze_support() and does not import it either.)
            if main is not None:
                main.__spec__ = None
            proc.start()
            # R12: the pair alone owns this process. On multiprocessing's list of children, any other
            # Process.start() or active_children() in the program polls its handle from another thread, outside
            # gen.proc_lock, and may do so while the handle is being closed here.
            try:
                from multiprocessing import process as _mp_process

                _mp_process._children.discard(proc)
            except Exception:  # noqa: BLE001 - an unusual runtime: it stays listed (then only polled there)
                pass
        finally:
            if main is not None:
                if main_file is not None:
                    main.__file__ = main_file
                main.__spec__ = main_spec
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def _end(self, gen: _Gen, why: str, failed: bool, join: bool = True, polite: bool = False,
             cause: str = "error") -> None:
        """End a generation for good (once; a second caller returns at once). In order: the worker process ends (a
        polite stop only for a ready worker being closed), the sender thread ends (its pending write fails now that
        no reader is left) and closes its pipe end, this process's reply end and the process handle are closed.
        ``cause`` (death / error / timeout / stuck) is counted once, for a failure only."""
        with self._lock:
            if gen.dead:
                return  # another thread is ending it
            gen.dead = True
            if self._gen is gen:
                self._gen = None
            if gen.number == self._live_gen:
                self._live, self._live_gen = -1, -1
            if why:
                self.stats["last_error"] = why
            if failed:
                self.stats["failed_generations"] += 1
                self.stats["ended_" + cause] = self.stats.get("ended_" + cause, 0) + 1
                self._failures += 1
                if self._failures >= MAX_FAILURES:
                    self.stats["gave_up"] = True
        polite = polite and gen.ready
        if polite:
            try:
                gen.outbox.put(pickle.dumps(("stop",)))
            except Exception:  # noqa: BLE001
                pass
        gen.outbox.put(None)
        _stop_process(gen, polite)
        t = gen.thread
        if join and t is not None and t is not threading.current_thread():
            t.join(JOIN_S)
            if t.is_alive():
                # last resort (never seen: with the worker gone its write fails at once): cancel a write still
                # pending on the request end, without closing it under its writer
                with gen.lock:
                    _cancel_pending_write(gen.req_w)
                t.join(JOIN_S)
        _stop_process(gen, False)  # a process the sender thread was still starting a moment ago
        self._reap(gen)

    def _reap(self, gen: _Gen) -> None:
        """Close this process's resources of an ended generation (by the thread that ended it, after the kill)."""
        with gen.lock:
            if gen.reaped:
                return
            started = gen.proc is not None  # if not yet, the sender thread closes it once started (``orphan``)
            thread_alive = gen.thread is not None and gen.thread.is_alive() and \
                gen.thread is not threading.current_thread()
            gen.reaped = True
        with gen.io_lock:  # not while the simulation thread is reading it
            with gen.lock:
                r, gen.rep_r = gen.rep_r, None
            _close_quietly(r)
        if not thread_alive:
            with gen.lock:
                w, gen.req_w = gen.req_w, None
                _close_quietly(w)  # normally closed by the sender thread itself already
        if started and not gen.proc_close():  # the process handle / sentinel, never under a wait or poll
            with self._lock:
                self.stats["processes_not_ended"] += 1
        with self._lock:
            self.stats["closed_generations"] += 1
            if thread_alive:
                self.stats["threads_not_ended"] += 1

    def close(self) -> None:
        with self._lock:
            self._closed = True
            gen = self._gen
        if gen is not None:
            self._end(gen, "", failed=False, polite=True)
            t = gen.thread
            if t is not None and t is not threading.current_thread() and t.is_alive():
                t.join(2 * JOIN_S)  # a generation another thread was already ending
        gen = None
        reclaim(2 * JOIN_S)  # R13: also a sender thread that ended its own generation earlier

    def pid(self) -> int:
        gen = self._gen
        return gen.pid if gen is not None else -1

    def generation(self) -> int:
        gen = self._gen
        return gen.number if gen is not None else -1

    # -- answers (simulation thread)
    def _note(self, gen: _Gen, msg) -> Any:
        kind = msg[0]
        if kind == "ready":
            gen.ready = True
            self.stats["ready"] += 1
            self.stats["worker_cpu_s"] = float(msg[2])
            self.stats["worker_peak_mb"] = max(self.stats["worker_peak_mb"], float(msg[3]))
            self.stats["warm"] = dict(msg[4])
        elif kind == "result":
            self.stats["worker_cpu_s"] = float(msg[4])
            self.stats["worker_peak_mb"] = max(self.stats["worker_peak_mb"], float(msg[5]))
        elif kind == "error":
            self.stats["last_error"] = str(msg[2])
        elif kind == "fatal":
            self._end(gen, str(msg[2]), failed=True, cause="error")
        return msg

    def _recv(self, gen: _Gen, timeout: float):
        """One answer of this generation within ``timeout`` seconds, or None. A closed or dead worker ends it (a
        death, counted once, by whichever thread notices first)."""
        raw, failure = None, ""
        with gen.io_lock:
            conn = gen.rep_r
            if gen.dead or conn is None:
                return None
            try:
                if conn.poll(timeout):
                    raw = conn.recv_bytes()
            except Exception as exc:  # noqa: BLE001 - end-of-file, broken pipe: the worker is gone
                failure = f"receive: {type(exc).__name__}: {exc}"
        if failure:
            self._end(gen, failure, failed=True, cause="death")
            return None
        if raw is None:
            if gen.proc_state() == "ended":
                self._end(gen, "worker ended", failed=True, cause="death")
            return None
        try:
            msg = pickle.loads(raw)
        except Exception as exc:  # noqa: BLE001
            self._end(gen, f"answer: {type(exc).__name__}: {exc}", failed=True, cause="error")
            return None
        return self._note(gen, msg)

    def _drain(self, gen: _Gen) -> None:
        while not gen.dead and self._recv(gen, 0.0) is not None:
            pass

    def ready(self) -> bool:
        """True when the current generation reported ready and is not stuck (never waits). Not ready yet (starting,
        warming) is not an error: the check simply runs here."""
        reclaim(0.0)
        gen = self._gen
        if gen is None or gen.dead or gen.rep_r is None:
            return False
        self._drain(gen)
        if gen.dead:
            return False
        since = gen.sending_since
        if since and time.perf_counter() - since > MIN_WAIT_S:
            self.stats["fallback_stuck"] += 1  # the worker has not read a request for too long
            self._end(gen, "worker not reading", failed=True, cause="stuck")
            return False
        return gen.ready

    def wait_ready(self, timeout: float) -> bool:
        """Tools and tests only (the game never waits): start if needed and wait up to ``timeout`` for ready."""
        self.start_background()
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < timeout:
            if self.ready():
                return True
            gen = self._gen
            if gen is None and (self._closed or self.stats["gave_up"]):
                return False
            if gen is None:
                self.start_background()
            time.sleep(0.02)
        return self.ready()

    # -- one protect_allowance call
    def prepare(self, start, week: int) -> int:
        """Send this week's start state (before the base run, so the transfer overlaps it). Returns a token, or -1
        at once when the worker is not ready (the check then runs every projection here, as when OFF)."""
        self._asked = None
        if not self.ready():
            self.stats["not_ready"] += 1
            self.start_background()
            return -1
        gen = self._gen
        if gen is None:
            return -1
        self._seq += 1
        t = time.perf_counter()
        try:
            gen.outbox.put(pickle.dumps(("start", self._seq, int(week), start), protocol=pickle.HIGHEST_PROTOCOL))
        except Exception as exc:  # noqa: BLE001
            self._end(gen, f"send: {type(exc).__name__}: {exc}", failed=True, cause="error")
            return -1
        self.stats["send_ms"] += (time.perf_counter() - t) * 1000.0
        self._live, self._live_gen = self._seq, gen.number
        return self._seq

    def _current(self, token: int) -> _Gen | None:
        gen = self._gen
        if token < 0 or token != self._live or gen is None or gen.dead or gen.number != self._live_gen:
            return None
        return gen

    def submit(self, token: int, q: float, limits, bf_all, fall_room: float, base_over: float) -> bool:
        """Ask for the trial of ``q``; False (run it here) if the worker is not this call's or not ready."""
        gen = self._current(token)
        if gen is None or not gen.ready:
            return False
        try:
            gen.outbox.put(pickle.dumps(("run", token, float(q), limits, bf_all, float(fall_room), float(base_over)),
                                        protocol=pickle.HIGHEST_PROTOCOL))
        except Exception as exc:  # noqa: BLE001
            self._end(gen, f"submit: {type(exc).__name__}: {exc}", failed=True, cause="error")
            return False
        self._asked = (weakref.ref(gen), int(token))
        self.stats["submitted"] += 1
        return True

    def take(self, token: int, q: float, base_seconds: float) -> tuple | None:
        """The worker's trial result for ``q`` in this call, or None (then the caller runs it, as when OFF). An
        answer asked for and lost (the worker died or erred, whoever noticed first) counts once as fallback_error, a
        late one as fallback_wait."""
        asked, self._asked = self._asked, None
        mine = asked is not None and asked[1] == int(token) and token >= 0
        asked_gen = asked[0]() if mine else None  # None: ended and already collected
        gen = self._current(token)
        if gen is None:
            if mine and (asked_gen is None or asked_gen.dead):
                self.stats["fallback_error"] += 1  # its generation ended before this call came to take it
            self._live, self._live_gen = -1, -1
            return None
        limit = max(MIN_WAIT_S, WAIT_FACTOR * float(base_seconds))
        t0 = time.perf_counter()
        try:
            while True:
                left = limit - (time.perf_counter() - t0)
                if left <= 0.0:
                    self.stats["fallback_wait"] += 1
                    self._end(gen, "late answer", failed=True, cause="timeout")  # it would answer late
                    return None
                msg = self._recv(gen, min(left, 0.25))
                if gen.dead:
                    self.stats["fallback_error"] += 1
                    return None
                if msg is None:
                    continue
                if msg[0] == "result" and int(msg[1]) == token and float(msg[2]) == float(q):
                    self.stats["used"] += 1
                    self._failures = 0
                    return msg[3]
                if msg[0] == "error" and int(msg[1]) == token:
                    self.stats["fallback_error"] += 1
                    self._end(gen, str(msg[2]), failed=True, cause="error")
                    return None
        except Exception as exc:  # noqa: BLE001
            self.stats["fallback_error"] += 1
            self._end(gen, f"take: {type(exc).__name__}: {exc}", failed=True, cause="error")
            return None
        finally:
            self.stats["wait_ms"] += (time.perf_counter() - t0) * 1000.0
            self._live, self._live_gen = -1, -1  # one use per call

    def finish(self, token: int, unused_answer: bool) -> None:
        """End of the call: an answer asked for and not taken is never used later (it is dropped when it comes)."""
        if token >= 0 and token == self._live:
            self._live, self._live_gen = -1, -1
        if self._asked is not None and self._asked[1] == int(token):
            self._asked = None
        if unused_answer:
            self.stats["discarded"] += 1
        reclaim(0.0)
