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


def open_handles() -> int:
    """This process's open kernel handles (Windows: GetProcessHandleCount) or file descriptors (Linux), else -1. For
    the checks that a failed or closed worker leaves nothing behind."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            n = wintypes.DWORD()
            if k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(n)):
                return int(n.value)
            return -1
        if os.path.isdir("/proc/self/fd"):
            return len(os.listdir("/proc/self/fd"))
    except Exception:  # noqa: BLE001 - a measurement only
        pass
    return -1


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
def _stop_process(proc, polite: bool) -> None:
    """End a worker process with bounded waits: a polite stop gets up to a second to leave by itself; a failed one is
    killed at once (its state is worthless: nothing of it is ever used)."""
    if proc is None:
        return
    try:
        if polite:
            proc.join(min(1.0, JOIN_S))
        if proc.is_alive():
            proc.kill()
            proc.join(JOIN_S)
    except Exception:  # noqa: BLE001 - a process not started or already closed
        pass


class _Gen:
    """One worker generation: its process, this process's two pipe ends, the sender thread and its outbox."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.proc = None
        self.pid = -1  # the worker's process id once started (kept after the process object is closed)
        self.req_w = None  # this process's write end of the request pipe (only the sender thread writes)
        self.rep_r = None  # this process's read end of the reply pipe (only the simulation thread reads)
        self.outbox: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.ready = False
        self.dead = False  # ended: never used again
        self.reaped = False
        self.sending_since = 0.0  # perf_counter when the current write began; 0.0 when none
        self.lock = threading.Lock()


class _Pair:
    """The worker generations of this process, used synchronously by the simulation thread."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._gen: _Gen | None = None
        self._gen_no = 0
        self._seq = 0
        self._live = -1  # the only sequence number whose answer may be used (in the current generation)
        self._live_gen = -1
        self._failures = 0  # failed generations in a row
        self._closed = False
        self.stats = {"spawned": 0, "ready": 0, "submitted": 0, "used": 0, "discarded": 0, "not_ready": 0,
                      "fallback_wait": 0, "fallback_error": 0, "fallback_stuck": 0, "failed_generations": 0,
                      "closed_generations": 0, "threads_not_ended": 0, "processes_not_ended": 0, "gave_up": False,
                      "worker_cpu_s": 0.0, "worker_peak_mb": 0.0, "send_ms": 0.0, "wait_ms": 0.0,
                      "last_error": ""}

    # -- generations
    def start_background(self) -> bool:
        """Start a new generation in the background unless one is running; returns at once. False when it will not
        (given up after MAX_FAILURES, or closed)."""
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
            gen.thread.start()
            return True

    def _sender(self, gen: _Gen) -> None:
        """The generation's sender thread: starts the process, then writes queued requests until told to stop."""
        why = ""
        try:
            import multiprocessing as mp

            from game.core.forecast_worker import worker_main

            ctx = mp.get_context("spawn")
            req_r, req_w = ctx.Pipe(duplex=False)
            rep_r, rep_w = ctx.Pipe(duplex=False)
            with gen.lock:
                gen.req_w, gen.rep_r = req_w, rep_r
            proc = ctx.Process(target=worker_main, args=(req_r, rep_w, WORKER_THREADS, warm_scenario_path()),
                               daemon=True, name=f"ets-m45-forecast-pair-{gen.number}")
            try:
                with _SPAWN_LOCK:
                    self._spawn(proc)
                with gen.lock:
                    gen.proc, gen.pid = proc, int(proc.pid)
            finally:
                # this process keeps only its own ends: a worker that ends gives a broken pipe / end-of-file here
                for conn in (req_r, rep_w):
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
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
            self._end(gen, why or "sender ended", failed=bool(why) and why != "program ended", join=False)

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

    def _end(self, gen: _Gen, why: str, failed: bool, join: bool = True, polite: bool = False) -> None:
        """End a generation for good (idempotent): the process ends, the sender thread ends, everything is closed."""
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
                self._failures += 1
                if self._failures >= MAX_FAILURES:
                    self.stats["gave_up"] = True
        if polite and gen.ready:
            try:
                gen.outbox.put(pickle.dumps(("stop",)))
            except Exception:  # noqa: BLE001
                pass
        gen.outbox.put(None)
        _stop_process(gen.proc, polite)
        # with the worker gone, a pending write in the sender thread fails at once (no reader is left)
        t = gen.thread
        if join and t is not None and t is not threading.current_thread():
            t.join(JOIN_S)
            if t.is_alive():
                self._close_conns(gen)  # a write still pending is cancelled by closing its pipe end
                t.join(JOIN_S)
        _stop_process(gen.proc, False)  # a process the sender thread was still starting a moment ago
        self._reap(gen)

    def _close_conns(self, gen: _Gen) -> None:
        with gen.lock:
            conns, gen.req_w, gen.rep_r = (gen.req_w, gen.rep_r), None, None
        for conn in conns:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

    def _reap(self, gen: _Gen) -> None:
        """Close this process's resources of an ended generation (by the thread that ended it, after the kill)."""
        with gen.lock:
            if gen.reaped:
                return
            proc = gen.proc
            thread_alive = gen.thread is not None and gen.thread.is_alive() and \
                gen.thread is not threading.current_thread()
            gen.reaped = True
        self._close_conns(gen)
        if proc is not None:
            try:
                if proc.is_alive():
                    raise RuntimeError("still running")
                proc.close()  # the process handle / sentinel
            except Exception:  # noqa: BLE001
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
            self._end(gen, str(msg[2]), failed=True)
        return msg

    def _recv(self, gen: _Gen, timeout: float):
        """One answer of this generation within ``timeout`` seconds, or None. A closed or dead worker ends it."""
        conn = gen.rep_r
        if gen.dead or conn is None:
            return None
        try:
            if not conn.poll(timeout):
                proc = gen.proc
                if proc is not None and not proc.is_alive():
                    self._end(gen, "worker ended", failed=True)
                return None
            return self._note(gen, pickle.loads(conn.recv_bytes()))
        except Exception as exc:  # noqa: BLE001 - end-of-file, broken pipe, a closed end: the worker is gone
            self._end(gen, f"receive: {type(exc).__name__}: {exc}", failed=True)
            return None

    def _drain(self, gen: _Gen) -> None:
        while not gen.dead and self._recv(gen, 0.0) is not None:
            pass

    def ready(self) -> bool:
        """True when the current generation reported ready and is not stuck (never waits)."""
        gen = self._gen
        if gen is None or gen.dead or gen.rep_r is None:
            return False
        self._drain(gen)
        if gen.dead:
            return False
        since = gen.sending_since
        if since and time.perf_counter() - since > MIN_WAIT_S:
            self.stats["fallback_stuck"] += 1  # the worker has not read a request for too long
            self._end(gen, "worker not reading", failed=True)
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
            self._end(gen, f"send: {type(exc).__name__}: {exc}", failed=True)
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
            self._end(gen, f"submit: {type(exc).__name__}: {exc}", failed=True)
            return False
        self.stats["submitted"] += 1
        return True

    def take(self, token: int, q: float, base_seconds: float) -> tuple | None:
        """The worker's trial result for ``q`` in this call, or None (then the caller runs it, as when OFF)."""
        gen = self._current(token)
        if gen is None:
            return None
        limit = max(MIN_WAIT_S, WAIT_FACTOR * float(base_seconds))
        t0 = time.perf_counter()
        try:
            while True:
                left = limit - (time.perf_counter() - t0)
                if left <= 0.0:
                    self.stats["fallback_wait"] += 1
                    self._end(gen, "late answer", failed=True)  # a lagging worker would answer late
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
                    self._end(gen, str(msg[2]), failed=True)
                    return None
        except Exception as exc:  # noqa: BLE001
            self.stats["fallback_error"] += 1
            self._end(gen, f"take: {type(exc).__name__}: {exc}", failed=True)
            return None
        finally:
            self.stats["wait_ms"] += (time.perf_counter() - t0) * 1000.0
            self._live, self._live_gen = -1, -1  # one use per call

    def finish(self, token: int, unused_answer: bool) -> None:
        """End of the call: an answer asked for and not taken is never used later (it is dropped when it comes)."""
        if token >= 0 and token == self._live:
            self._live, self._live_gen = -1, -1
        if unused_answer:
            self.stats["discarded"] += 1
