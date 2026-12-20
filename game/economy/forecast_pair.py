"""M4-5 relief forecast pair (ETS-M45-R9-FORECAST-PAIR): one independent projection on a second CPU process.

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

Safety
------
* The second process is a ``multiprocessing`` "spawn" process on every platform (the Windows default), started on
  the first use and warmed there (Numba kernels loaded by one projected week of the first start sent to it). It is
  not used until it has reported warm: before that the trial runs here.
* A request is tagged with a sequence number valid only inside one ``protect_allowance`` call; a late, failed or
  foreign answer is never used. A wait longer than ``wait_limit`` (a few times the base run), a dead process, a
  pickling or worker error all fall back to running the trial here, exactly as when OFF, and the process is
  restarted on a later use.
* Nothing of this is saved or hashed: saves and state hashes are the same ON and OFF.
* A frozen (packaged) build uses it only if its entry point called ``multiprocessing.freeze_support()`` and marked
  ``FROZEN_READY``; otherwise it stays serial.

* It stays serial when this process's Numba thread pool plus the worker would not fit in the cores (``pool_fits``):
  measured, that makes the game slower, not faster.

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
from typing import Any

ENV = "ETS_M45_FORECAST_PAIR"
FROZEN_READY = False  # a packaged entry point sets this after calling multiprocessing.freeze_support()
MIN_WAIT_S = 2.0  # TODO(balance): not a game rule; how long a ready worker may lag before the trial runs here
WAIT_FACTOR = 3.0  # ... or this many times the base projection's own time, whichever is longer
WORKER_THREADS = int(os.environ.get("ETS_M45_FORECAST_PAIR_THREADS", "1") or 1)  # Numba threads in the 2nd process

_WORKER_ENV = ("NUMBA_NUM_THREADS", "OMP_WAIT_POLICY", "KMP_BLOCKTIME")
_OVERRIDE: bool | None = None
_SESSION: "_Pair | None" = None
_LOCK = threading.Lock()


_CHECK_POOL = True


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


def shutdown() -> None:
    global _SESSION
    with _LOCK:
        s, _SESSION = _SESSION, None
    if s is not None:
        s.close()


atexit.register(shutdown)


def pid_alive(pid: int) -> bool:
    """Whether a process id is running, without touching it (os.kill(pid, 0) would end it on Windows)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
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


# ----------------------------------------------------------------------------------------------- worker process
def _worker_main(inq, outq, threads: int = 1) -> None:
    """The second process: keeps the latest start state; runs the trial it is asked for on it."""
    import numba

    from game.economy import relief_pilot as R

    # the parallel kernels write strictly per index (no cross-iteration sums), so the thread count never changes a
    # result; one thread here keeps the two processes' thread pools from fighting over the cores
    try:
        numba.set_num_threads(max(1, min(int(threads), numba.config.NUMBA_NUM_THREADS)))
    except Exception:  # noqa: BLE001
        pass

    import multiprocessing as mp

    parent = mp.parent_process()
    start, start_seq, week, warm = None, -1, -1, False
    while True:
        try:
            msg = inq.get(timeout=1.0)
        except queue.Empty:
            if parent is not None and not parent.is_alive():
                return  # the game process is gone (even killed): do not stay behind
            continue
        except (EOFError, OSError):
            return
        kind = msg[0]
        if kind == "stop":
            return
        try:
            if kind == "start":
                start_seq, week = int(msg[1]), int(msg[2])
                start = pickle.loads(msg[3])
                if not warm:
                    # load / compile every kernel of a weekly tick once (one projected week, result discarded)
                    rss0, t0 = peak_rss_mb(), time.perf_counter()
                    R._project(start, week, 0.0, abort=lambda k, run: True)
                    warm = True
                    outq.put(("warm", start_seq, time.process_time(), peak_rss_mb(),
                              {"warm_s": time.perf_counter() - t0, "peak_mb_before_warm": rss0,
                               "numba_cache_dir": os.environ.get("NUMBA_CACHE_DIR", "")}))
            elif kind == "run":
                seq = int(msg[1])
                if seq != start_seq or start is None:
                    outq.put(("error", seq, "stale start"))
                    continue
                q, limits, bf_all, fall_room, base_over = msg[2:7]
                out = R._project(start, week, q, limits,
                                 abort=functools.partial(R._failed_so_far, bf_all, fall_room, base_over))
                outq.put(("result", seq, float(q), out, time.process_time(), peak_rss_mb()))
        except Exception as exc:  # noqa: BLE001 - reported, the caller runs the trial itself
            outq.put(("error", int(msg[1]) if len(msg) > 1 else -1, f"{type(exc).__name__}: {exc}"))


class _Pair:
    """One worker process, used synchronously by the simulation thread."""

    def __init__(self) -> None:
        self._proc = None
        self._inq = None
        self._outq = None
        self._seq = 0
        self._live = -1  # the only sequence number whose answer may be used
        self._warm = False
        self.stats = {"spawned": 0, "submitted": 0, "used": 0, "discarded": 0, "not_warm": 0, "fallback_wait": 0,
                      "fallback_error": 0, "worker_cpu_s": 0.0, "worker_peak_mb": 0.0, "send_ms": 0.0,
                      "wait_ms": 0.0, "last_error": ""}

    # -- process
    def _ensure(self) -> bool:
        if self._proc is not None and self._proc.is_alive():
            return True
        self._kill()
        try:
            import multiprocessing as mp

            ctx = mp.get_context("spawn")
            self._inq, self._outq = ctx.Queue(), ctx.Queue()
            from game.core.forecast_worker import worker_main

            self._proc = ctx.Process(target=worker_main, args=(self._inq, self._outq, WORKER_THREADS), daemon=True,
                                     name="ets-m45-forecast-pair")
            # The worker's own environment, read by Numba / OpenMP when it starts: its thread count, and OpenMP
            # threads that sleep instead of spinning while they wait (measured on 4 cores: a spinning idle team in
            # the worker made the overlapped trial here 12x slower). A spawned process copies the environment at
            # start; this process's own Numba / OpenMP already read theirs and are not affected.
            saved = {k: os.environ.get(k) for k in _WORKER_ENV}
            main = sys.modules.get("__main__")
            main_file = main.__dict__.pop("__file__", None) if main is not None else None
            main_spec = main.__dict__.get("__spec__") if main is not None else None
            try:
                os.environ.update({"NUMBA_NUM_THREADS": str(max(1, WORKER_THREADS)), "OMP_WAIT_POLICY": "PASSIVE",
                                   "KMP_BLOCKTIME": "0"})
                # A spawned process normally imports the starting script as its __main__ first: a script without an
                # ``if __name__ == "__main__":`` guard would run again inside the worker, and the game window's
                # modules would load there for nothing. The worker needs nothing from __main__ (its entry is
                # game.core.forecast_worker), so the script is hidden from the spawn while it starts. (A packaged
                # build is started through freeze_support() and does not import it either.)
                if main is not None:
                    main.__spec__ = None
                self._proc.start()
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
            self.stats["spawned"] += 1
            self._warm = False
            return True
        except Exception as exc:  # noqa: BLE001 - stay serial
            self.stats["last_error"] = f"spawn: {type(exc).__name__}: {exc}"
            self._kill()
            return False

    def _kill(self) -> None:
        p, self._proc = self._proc, None
        for q in (self._inq, self._outq):
            if q is not None:
                try:
                    q.cancel_join_thread()
                    q.close()
                except Exception:  # noqa: BLE001
                    pass
        self._inq = self._outq = None
        self._warm = False
        if p is not None:
            try:
                if p.is_alive():
                    p.terminate()
                p.join(2.0)
                if p.is_alive():
                    p.kill()
                    p.join(1.0)
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        if self._proc is not None and self._inq is not None:
            try:
                self._inq.put(("stop",))
                self._proc.join(1.0)
            except Exception:  # noqa: BLE001
                pass
        self._live = -1
        self._kill()

    def pid(self) -> int:
        return int(self._proc.pid) if self._proc is not None and self._proc.pid is not None else -1

    # -- answers
    def _note(self, msg) -> Any:
        kind = msg[0]
        if kind == "warm":
            self._warm = True
            self.stats["worker_cpu_s"] = float(msg[2])
            self.stats["worker_peak_mb"] = max(self.stats["worker_peak_mb"], float(msg[3]))
            if len(msg) > 4:
                self.stats["warm"] = dict(msg[4])
        elif kind == "result":
            self.stats["worker_cpu_s"] = float(msg[4])
            self.stats["worker_peak_mb"] = max(self.stats["worker_peak_mb"], float(msg[5]))
        elif kind == "error":
            self.stats["last_error"] = str(msg[2])
        return msg

    def _drain(self) -> None:
        while self._outq is not None:
            try:
                self._note(self._outq.get_nowait())
            except queue.Empty:
                return
            except Exception:  # noqa: BLE001
                return

    def warm_up(self, start, week: int) -> None:
        """Start the worker and warm it on this start, ahead of the first relief check that can use it (called at
        the start of a week with an open relief order). No answer is ever asked for this start."""
        if self._warm or (self._proc is not None and self._proc.is_alive()):
            return
        if self.prepare(start, week) >= 0:
            self._live = -1

    # -- one protect_allowance call
    def prepare(self, start, week: int) -> int:
        """Send this week's start state (before the base run, so the transfer overlaps it). Returns a token, or -1."""
        if not self._ensure():
            return -1
        self._drain()
        self._seq += 1
        t = time.perf_counter()
        try:
            blob = pickle.dumps(start, protocol=pickle.HIGHEST_PROTOCOL)
            self._inq.put(("start", self._seq, int(week), blob))
        except Exception as exc:  # noqa: BLE001
            self.stats["last_error"] = f"send: {type(exc).__name__}: {exc}"
            self._kill()
            return -1
        self.stats["send_ms"] += (time.perf_counter() - t) * 1000.0
        self._live = self._seq
        return self._seq

    def submit(self, token: int, q: float, limits, bf_all, fall_room: float, base_over: float) -> bool:
        """Ask for the trial of ``q``; False (run it here) if the worker is not warm or not this call's."""
        if token < 0 or token != self._live or self._proc is None:
            return False
        self._drain()
        if not self._warm:
            self.stats["not_warm"] += 1
            return False
        try:
            self._inq.put(("run", token, float(q), limits, bf_all, float(fall_room), float(base_over)))
        except Exception as exc:  # noqa: BLE001
            self.stats["last_error"] = f"submit: {type(exc).__name__}: {exc}"
            self._kill()
            return False
        self.stats["submitted"] += 1
        return True

    def take(self, token: int, q: float, base_seconds: float) -> tuple | None:
        """The worker's trial result for ``q`` in this call, or None (then the caller runs it, as when OFF)."""
        if token < 0 or token != self._live or self._outq is None:
            return None
        limit = max(MIN_WAIT_S, WAIT_FACTOR * float(base_seconds))
        t0 = time.perf_counter()
        try:
            while True:
                left = limit - (time.perf_counter() - t0)
                if left <= 0.0:
                    self.stats["fallback_wait"] += 1
                    self._kill()  # a lagging worker would answer late: start afresh on a later use
                    return None
                try:
                    msg = self._note(self._outq.get(timeout=min(left, 0.25)))
                except queue.Empty:
                    if self._proc is None or not self._proc.is_alive():
                        self.stats["fallback_error"] += 1
                        self._kill()
                        return None
                    continue
                if msg[0] == "result" and int(msg[1]) == token and float(msg[2]) == float(q):
                    self.stats["used"] += 1
                    return msg[3]
                if msg[0] == "error" and int(msg[1]) == token:
                    self.stats["fallback_error"] += 1
                    return None
                if self._proc is None or not self._proc.is_alive():
                    self.stats["fallback_error"] += 1
                    self._kill()
                    return None
        except Exception as exc:  # noqa: BLE001
            self.stats["fallback_error"] += 1
            self.stats["last_error"] = f"take: {type(exc).__name__}: {exc}"
            self._kill()
            return None
        finally:
            self.stats["wait_ms"] += (time.perf_counter() - t0) * 1000.0
            self._live = -1  # one use per call

    def finish(self, token: int, unused_answer: bool) -> None:
        """End of the call: an answer asked for and not taken is never used later (it is dropped when it comes)."""
        if token >= 0 and token == self._live:
            self._live = -1
        if unused_answer:
            self.stats["discarded"] += 1
