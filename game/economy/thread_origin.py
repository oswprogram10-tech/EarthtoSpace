"""Where a thread and its handles came from, for the M4-5 forecast pair's leak reports (ETS-M45-R14-THREAD-ORIGIN).
Diagnostics only: the game never imports this module; the checks, tests and tools do. REPORT ONLY: nothing here is a
verdict, no gate reads it, and it opens no handle that outlives a call.

Why: the independent Windows 11 review (build 26300, CPython 3.12.9) saw R11 ``--count 6`` fail on both the review
base and the candidate with 14 new Event / Thread handles that were still the same objects 60 s later, the threads
starting in ``combase.dll`` and ``ntdll.dll``; ``--count 1`` and ``--count 3`` passed. Who started those threads, at
which step, and whether they are a fixed set held for the process lifetime or grow with every case was not known.
This module records what can be measured exactly, without changing what is measured:

* ``mark(label)``: a timeline of the tool's own actions, each stamped with ``GetSystemTimePreciseAsFileTime`` (100 ns
  units since 1601, the clock a thread's creation time is kept in) and the Python thread that made it.
* ``threads()``: every thread of this process (or another), from ``NtQuerySystemInformation`` class 57
  (``SystemExtendedProcessInformation``): thread id, creation time, Win32 start address (resolved to
  ``module+offset``), state and wait reason. No handle is opened. The x64 layout is checked before it is trusted
  (every thread record names its own process; this process's image name and its Python threads must be found);
  anything not verified is reported as 미검증 and nothing is inferred from it.
* ``describe_thread`` / ``describe_event``: what a Thread / Event handle refers to (thread id, owning process,
  creation time, start, still running or exit code, description; event type and state).
* ``place(ft)``: the last mark at or before a creation time and the first after it, with the system timer resolution
  (a creation time may be kept at clock-tick granularity, so a placement is "between these two marks, within one
  tick", never an exact caller).

On other platforms the timeline works; thread ids come from ``/proc/self/task`` without start or creation times.
"""
from __future__ import annotations

import os
import struct
import sys
import threading
import time

WIN = sys.platform == "win32"
_EPOCH_FT = 116444736000000000  # 1970-01-01 in FILETIME units (100 ns since 1601)
MAX_MARKS = 200000

_MARK_LOCK = threading.Lock()
_MARKS: list = []  # (filetime, label, Python thread name)
_DROPPED = [0]

# SYSTEM_PROCESS_INFORMATION / SYSTEM_EXTENDED_THREAD_INFORMATION, 64-bit Windows (checked before use, see above)
_P_NEXT, _P_NTHREADS, _P_NAME_LEN, _P_NAME_BUF, _P_PID, _P_HANDLES = 0x00, 0x04, 0x38, 0x40, 0x50, 0x60
_P_SIZE = 0x100
_T_CREATE, _T_START, _T_PID, _T_TID, _T_STATE, _T_WAIT, _T_WIN32_START = 0x10, 0x20, 0x28, 0x30, 0x44, 0x48, 0x60
_T_SIZE = 0x88
_SYSTEM_EXTENDED_PROCESS_INFORMATION = 57
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
_STILL_ACTIVE = 259

THREAD_STATES = {0: "initialized", 1: "ready", 2: "running", 3: "standby", 4: "terminated", 5: "waiting",
                 6: "transition", 7: "deferred ready"}
WAIT_REASONS = {0: "Executive", 4: "DelayExecution", 5: "Suspended", 6: "UserRequest", 7: "WrExecutive",
                13: "WrUserRequest", 15: "WrQueue", 16: "WrLpcReceive", 17: "WrLpcReply", 21: "WrKeyedEvent",
                22: "WrTerminated", 28: "WrPushLock", 37: "WrAlertByThreadId"}


# ------------------------------------------------------------------------------------------------ the timeline
def now_ft() -> int:
    """The current time in FILETIME units (Windows: ``GetSystemTimePreciseAsFileTime``)."""
    if WIN:
        k = _k32()
        v = _ct().c_ulonglong()
        k.GetSystemTimePreciseAsFileTime(_ct().byref(v))
        return int(v.value)
    return time.time_ns() // 100 + _EPOCH_FT


def mark(label: str) -> int:
    """Record one step of the timeline; returns its time."""
    t = now_ft()
    with _MARK_LOCK:
        _MARKS.append((t, str(label), threading.current_thread().name))
        if len(_MARKS) > MAX_MARKS:
            del _MARKS[: len(_MARKS) - MAX_MARKS]
            _DROPPED[0] += 1
    return t


def marks() -> list:
    with _MARK_LOCK:
        return list(_MARKS)


def clear_marks() -> None:
    with _MARK_LOCK:
        _MARKS.clear()
        _DROPPED[0] = 0


def place(ft: int | None, timeline: list | None = None) -> dict:
    """Where ``ft`` falls on the timeline: the last mark at or before it and the first mark after it (pure)."""
    if ft is None:
        return {"placed": False, "why": "no creation time"}
    tl = sorted(marks() if timeline is None else timeline)
    before = [m for m in tl if m[0] <= ft]
    after = [m for m in tl if m[0] > ft]
    out = {"placed": bool(before or after)}
    if before:
        out["after_mark"] = before[-1][1]
        out["after_mark_thread"] = before[-1][2]
        out["ms_after_it"] = (ft - before[-1][0]) / 1e4
    else:
        out["after_mark"] = None  # created before the first mark
    if after:
        out["before_mark"] = after[0][1]
        out["ms_before_it"] = (after[0][0] - ft) / 1e4
    else:
        out["before_mark"] = None  # created after the last mark
    return out


def ft_text(ft: int | None) -> str:
    if ft is None:
        return "?"
    import datetime

    secs, rest = divmod(int(ft), 10_000_000)  # from 1601 (no platform time conversion: any FILETIME value)
    when = datetime.datetime(1601, 1, 1) + datetime.timedelta(seconds=secs)
    return when.strftime("%Y-%m-%dT%H:%M:%S") + f".{rest:07d}Z"


def timer_resolution() -> dict | None:
    """The system timer resolution in 100 ns units (``NtQueryTimerResolution``: coarsest, finest, current)."""
    if not WIN:
        return None
    ct = _ct()
    mx, mn, cur = ct.c_ulong(), ct.c_ulong(), ct.c_ulong()
    st = _ntdll().NtQueryTimerResolution(ct.byref(mx), ct.byref(mn), ct.byref(cur)) & 0xFFFFFFFF
    return None if st else {"coarsest": mx.value, "finest": mn.value, "current": cur.value}


# ------------------------------------------------------------------------------------------- Windows plumbing
_CACHE: dict = {}


def _ct():
    import ctypes

    return ctypes


def _k32():
    if "k32" not in _CACHE:
        ctypes = _ct()
        from ctypes import wintypes as wt

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetSystemTimePreciseAsFileTime.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
        k.GetSystemTimePreciseAsFileTime.restype = None
        for name in ("GetThreadId", "GetProcessIdOfThread"):
            getattr(k, name).argtypes = [wt.HANDLE]
            getattr(k, name).restype = wt.DWORD
        k.GetThreadTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
        k.GetThreadTimes.restype = wt.BOOL
        k.GetExitCodeThread.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k.GetExitCodeThread.restype = wt.BOOL
        k.GetModuleHandleExW.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.HMODULE)]
        k.GetModuleHandleExW.restype = wt.BOOL
        k.GetModuleFileNameW.argtypes = [wt.HMODULE, wt.LPWSTR, wt.DWORD]
        k.GetModuleFileNameW.restype = wt.DWORD
        k.LocalFree.argtypes = [ctypes.c_void_p]
        k.LocalFree.restype = ctypes.c_void_p
        try:
            k.GetThreadDescription.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
            k.GetThreadDescription.restype = ctypes.c_long
        except AttributeError:  # before Windows 10 1607
            pass
        _CACHE["k32"] = k
    return _CACHE["k32"]


def _ntdll():
    if "nt" not in _CACHE:
        ctypes = _ct()
        from ctypes import wintypes as wt

        n = ctypes.WinDLL("ntdll")
        n.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
                                               ctypes.POINTER(ctypes.c_ulong)]
        n.NtQuerySystemInformation.restype = ctypes.c_long
        n.NtQueryTimerResolution.argtypes = [ctypes.POINTER(ctypes.c_ulong)] * 3
        n.NtQueryTimerResolution.restype = ctypes.c_long
        n.NtQueryEvent.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
                                   ctypes.POINTER(ctypes.c_ulong)]
        n.NtQueryEvent.restype = ctypes.c_long
        n.NtQueryInformationThread.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
                                               ctypes.POINTER(ctypes.c_ulong)]
        n.NtQueryInformationThread.restype = ctypes.c_long
        _CACHE["nt"] = n
    return _CACHE["nt"]


def module_of(addr: int | None) -> str:
    """``module.dll+0xoffset`` for an address in this process (``GetModuleHandleExW`` FROM_ADDRESS, unchanged
    reference count), or the bare address when no module contains it."""
    if not addr:
        return "0x0"
    if not WIN:
        return f"0x{addr:x}"
    ctypes = _ct()
    from ctypes import wintypes as wt

    k = _k32()
    hm = wt.HMODULE()
    if not k.GetModuleHandleExW(0x4 | 0x2, ctypes.c_void_p(addr), ctypes.byref(hm)) or not hm.value:
        return f"0x{addr:x} (in no module)"
    buf = ctypes.create_unicode_buffer(1024)
    n = k.GetModuleFileNameW(hm, buf, 1024)
    name = os.path.basename(buf.value) if 0 < n < 1024 else f"module@0x{hm.value:x}"
    return f"{name}+0x{addr - hm.value:x}"


# ------------------------------------------------------------------------------- thread census (no handles)
def parse_processes(buf: bytes, base_addr: int = 0) -> tuple[dict | None, str]:
    """Parse a ``SystemExtendedProcessInformation`` buffer (64-bit layout; pure, testable anywhere): {pid: {"name",
    "handles", "threads": [{tid, create, start, win32_start, state, wait}]}}, or (None, why) when a record does not
    hold together (a thread naming another process, a record running past the buffer or past the next one)."""
    out: dict = {}
    off, n = 0, len(buf)
    while True:
        if off + _P_SIZE > n:
            return None, f"process record at 0x{off:x} runs past the buffer ({n} bytes)"
        nxt, nthreads = struct.unpack_from("<II", buf, off)
        pid = struct.unpack_from("<Q", buf, off + _P_PID)[0]
        handles = struct.unpack_from("<I", buf, off + _P_HANDLES)[0]
        name_len = struct.unpack_from("<H", buf, off + _P_NAME_LEN)[0]
        name_ptr = struct.unpack_from("<Q", buf, off + _P_NAME_BUF)[0]
        name = ""
        if name_len and base_addr and base_addr <= name_ptr and name_ptr + name_len <= base_addr + n:
            s = name_ptr - base_addr
            name = buf[s:s + name_len].decode("utf-16-le", errors="replace")
        end = off + _P_SIZE + nthreads * _T_SIZE
        if end > n or (nxt and end > off + nxt):
            return None, f"process {pid}: {nthreads} thread records run past the record (layout not as expected)"
        threads = []
        for i in range(nthreads):
            t = off + _P_SIZE + i * _T_SIZE
            tpid, tid = struct.unpack_from("<QQ", buf, t + _T_PID)
            if tpid != pid:
                return None, f"process {pid}: thread record {i} names process {tpid} (layout not as expected)"
            threads.append({"tid": int(tid), "create": struct.unpack_from("<Q", buf, t + _T_CREATE)[0],
                            "start": struct.unpack_from("<Q", buf, t + _T_START)[0],
                            "win32_start": struct.unpack_from("<Q", buf, t + _T_WIN32_START)[0],
                            "state": struct.unpack_from("<I", buf, t + _T_STATE)[0],
                            "wait": struct.unpack_from("<I", buf, t + _T_WAIT)[0]})
        out[int(pid)] = {"name": name, "handles": int(handles), "threads": threads}
        if not nxt:
            return out, ""
        off += nxt


def _system_buffer() -> tuple[bytes, int] | tuple[None, str]:
    ctypes = _ct()
    size = 1 << 20
    for _ in range(8):
        buf = ctypes.create_string_buffer(size)
        need = ctypes.c_ulong()
        st = _ntdll().NtQuerySystemInformation(_SYSTEM_EXTENDED_PROCESS_INFORMATION, buf, size,
                                               ctypes.byref(need)) & 0xFFFFFFFF
        if st == 0:
            return buf.raw, ctypes.addressof(buf)
        if st != _STATUS_INFO_LENGTH_MISMATCH:
            return None, f"NtQuerySystemInformation(57) status 0x{st:08x}"
        size = max(size * 2, need.value + (1 << 16))
    return None, "NtQuerySystemInformation(57): buffer still too small"


def threads(pid: int | None = None) -> tuple[list | None, str]:
    """(every thread of process ``pid`` (default: this one), "") or (None, why it is 미검증). This process's record is
    checked first: its image name must be this interpreter's and every live Python thread must be in it."""
    me = os.getpid()
    if not WIN:
        try:
            return [{"tid": int(t), "create": None, "start": None, "win32_start": None, "state": None,
                     "wait": None} for t in sorted(os.listdir("/proc/self/task"), key=int)], ""
        except OSError as e:
            return None, f"/proc/self/task not readable: {e}"
    if struct.calcsize("P") != 8:
        return None, "not 64-bit: thread census layout not verified: 미검증"
    py0 = {t.native_id for t in threading.enumerate() if t.native_id is not None}
    got = _system_buffer()
    py1 = {t.native_id for t in threading.enumerate() if t.native_id is not None}
    if got[0] is None:
        return None, got[1] + ": 미검증"
    procs, why = parse_processes(*got)
    if procs is None:
        return None, why + ": 미검증"
    mine = procs.get(me)
    if mine is None:
        return None, "this process not in the system thread census: 미검증"
    exe = os.path.basename(sys.executable).lower()
    if mine["name"].lower() != exe:
        return None, f"this process's record names {mine['name']!r}, not {exe!r}: layout not verified: 미검증"
    tids = {t["tid"] for t in mine["threads"]}
    py = py0 & py1  # alive before and after the query: must be in it
    if not py or not py <= tids:
        return None, f"Python threads {sorted(py - tids)} missing from the census: layout not verified: 미검증"
    if pid is None or pid == me:
        return mine["threads"], ""
    other = procs.get(pid)
    return (other["threads"], "") if other is not None else (None, f"process {pid} not found")


def census_start_text(addr: int | None) -> str:
    """A start address from the thread census: 0 (seen on Windows 11 build 26300 for a thread whose held handle gives
    the real start) is not an address, it is 미검증."""
    return module_of(addr) if addr else "미검증 (the census gives 0)"


def thread_text(t: dict) -> str:
    st = t.get("state")
    w = t.get("wait")
    state = THREAD_STATES.get(st, str(st)) + (f" ({WAIT_REASONS.get(w, 'reason')} {w})" if st == 5 else "")
    return (f"tid {t['tid']} created {ft_text(t.get('create'))} start {census_start_text(t.get('win32_start'))} "
            f"(kernel start {census_start_text(t.get('start'))}, from the census, no handle held) {state}")


def start_of_handle(value: int) -> tuple[int | None, str]:
    """(Win32 start address, "") read from a Thread handle this process holds (``NtQueryInformationThread``
    ThreadQuerySetWin32StartAddress), or (None, why it is 미검증): the call refused (its status: the handle's access
    may not allow it) or it gave 0."""
    ctypes = _ct()
    from ctypes import wintypes as wt

    addr = ctypes.c_void_p()
    st = _ntdll().NtQueryInformationThread(wt.HANDLE(value), 9, ctypes.byref(addr), ctypes.sizeof(addr),
                                           None) & 0xFFFFFFFF
    if st:
        return None, f"NtQueryInformationThread status 0x{st:08x}"
    return (int(addr.value), "") if addr.value else (None, "the held handle gives 0")


def new_threads(before: list | None, after: list | None) -> list:
    """Threads in ``after`` not in ``before``, a thread being (id, creation time): an id can be reused."""
    if before is None or after is None:
        return []
    old = {(t["tid"], t.get("create")) for t in before}
    return [t for t in after if (t["tid"], t.get("create")) not in old]


# ------------------------------------------------------------------------------------- handle descriptions
def thread_of_handle(value: int) -> dict:
    """What a Thread handle of this process refers to (needs only THREAD_QUERY_LIMITED_INFORMATION)."""
    ctypes = _ct()
    from ctypes import wintypes as wt

    k = _k32()
    h = wt.HANDLE(value)
    out: dict = {"tid": int(k.GetThreadId(h)), "pid": int(k.GetProcessIdOfThread(h))}
    c, e, kt, ut = (ctypes.c_ulonglong() for _ in range(4))
    out["create"] = int(c.value) if k.GetThreadTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt),
                                                     ctypes.byref(ut)) else None
    code = wt.DWORD()
    out["exit"] = ("running" if code.value == _STILL_ACTIVE else f"exited, code {code.value}") \
        if k.GetExitCodeThread(h, ctypes.byref(code)) else f"exit code not readable ({ctypes.get_last_error()})"
    desc = getattr(k, "GetThreadDescription", None)  # Windows 10 1607+
    if desc is not None:
        p = ctypes.c_void_p()
        if desc(h, ctypes.byref(p)) >= 0 and p.value:
            out["description"] = ctypes.wstring_at(p.value)
            k.LocalFree(p)
    # R14 (independent Windows 11 review, build 26300): the census gave start 0 for a thread whose held handle gives
    # its real start: the start is read from the handle held; the census value is reported beside it, 0 = 미검증
    start, why = start_of_handle(value)
    out["win32_start"] = start
    out["start_from"] = "the held handle" if start else f"미검증 ({why})"
    if out["tid"] and out["pid"]:
        ts, why = threads(out["pid"])
        hit = [t for t in (ts or []) if t["tid"] == out["tid"]]
        if hit:
            out.update(census_win32_start=hit[0]["win32_start"], census_start=hit[0]["start"], state=hit[0]["state"],
                       wait=hit[0]["wait"], census_create=hit[0]["create"])
        else:
            out["census"] = why or "thread not in the census (exited)"
    return out


def describe_thread(value: int) -> str:
    try:
        d = thread_of_handle(value)
    except Exception as e:  # noqa: BLE001
        return f"thread not readable: {type(e).__name__}: {e}"
    whose = "this process" if d["pid"] == os.getpid() else f"process {d['pid']}"
    text = f"thread tid {d['tid']} of {whose}, created {ft_text(d.get('create'))}, {d['exit']}"
    mine = d["pid"] == os.getpid()
    if d.get("win32_start"):
        text += f", start {module_of(d['win32_start']) if mine else hex(d['win32_start'])} (from the held handle)"
    else:
        text += f", start {d['start_from']}"
    if "census_win32_start" in d:
        c = d["census_win32_start"]
        text += f", census start {census_start_text(c) if mine or not c else hex(c)}"
        st, w = d.get("state"), d.get("wait")
        text += f", {THREAD_STATES.get(st, st)}" + (f" ({WAIT_REASONS.get(w, 'reason')} {w})" if st == 5 else "")
    elif "census" in d:
        text += f", not in the census ({d['census']})"
    if d.get("description"):
        text += f", description {d['description']!r}"
    p = place(d.get("create"))
    if p.get("placed"):
        text += f"; on the timeline after {p.get('after_mark')!r} (+{p.get('ms_after_it', 0):.1f} ms), before " \
                f"{p.get('before_mark')!r}"
    return text


def describe_event(value: int) -> str:
    ctypes = _ct()
    from ctypes import wintypes as wt

    info = (ctypes.c_ulong * 2)()
    n = ctypes.c_ulong()
    st = _ntdll().NtQueryEvent(wt.HANDLE(value), 0, info, 8, ctypes.byref(n)) & 0xFFFFFFFF
    if st:
        return f"event state not readable (0x{st:08x})"
    kind = {0: "notification (manual reset)", 1: "synchronization (auto reset)"}.get(info[0], f"type {info[0]}")
    return f"{kind} event, {'signaled' if ctypes.c_long(info[1]).value else 'not signaled'}"


def origin_report(base_threads: list | None, label: str = "") -> list:
    """Report lines (never a verdict): the threads of this process now that were not there at the baseline, each with
    its start, state and place on the timeline, and the timer resolution placements are subject to."""
    now, why = threads()
    lines = []
    if base_threads is None or now is None:
        return [f"thread origin{label}: 미검증 ({why or 'no baseline thread census'})"]
    new = new_threads(base_threads, now)
    gone = new_threads(now, base_threads)
    res = timer_resolution()
    lines.append(f"thread origin{label}: threads at the baseline {len(base_threads)}, now {len(now)}, new {len(new)}, "
                 f"gone {len(gone)}; timer resolution (100 ns) {res}; timeline marks {len(marks())}"
                 f"{', oldest dropped' if _DROPPED[0] else ''}")
    for t in sorted(new, key=lambda x: (x.get("create") or 0, x["tid"])):
        p = place(t.get("create"))
        lines.append(f"  new {thread_text(t)}; after {p.get('after_mark')!r} (+{p.get('ms_after_it', 0):.1f} ms, "
                     f"thread {p.get('after_mark_thread')}), before {p.get('before_mark')!r}")
    for t in gone:
        lines.append(f"  gone tid {t['tid']} created {ft_text(t.get('create'))}")
    return lines
