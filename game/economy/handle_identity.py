"""Kernel-object identity of this process's handles, for the M4-5 forecast pair's leak checks (ETS-M45-R13-EXACT-
HEAD-IDENTITY-EVIDENCE). Diagnostics only: the game never imports this module; the checks, tests and tools do.

Why: up to R13 ``3efb03d`` a handle's "identity" was its slot number, object type and granted access (Windows) or
descriptor number, kind and target (Linux). Those three values say nothing about WHICH kernel object the slot refers
to: a handle closed and a different object of the same type opened with the same access usually lands in the very
same slot (Windows reuses the last freed slot first; POSIX the lowest free descriptor), and looked unchanged. The
independent Windows review reproduced it 5/5 for Semaphore / Event / File / Process / Thread, and a deliberately kept
``_Gen.outbox.mutex`` 3/3.

How (no slot number or access value is taken as identity):

* At the baseline, every handle of this process is referenced once more by the check itself (Windows
  ``DuplicateHandle`` into this process, same access, not inheritable; Linux ``os.dup``, close-on-exec): these
  "diagnostic references" keep the baseline objects alive, so a later slot can be compared with the object that was
  there at the baseline. The references are excluded from every census, and ``close`` releases each one and
  verifies it (every close must succeed, none may remain).
* At each measurement, every slot of the baseline is compared with its diagnostic reference by the kernel: Windows
  ``NtCompareObjects`` (the system call behind ``CompareObjectHandles``), Linux ``kcmp(KCMP_FILE)`` (the same open
  file description). Same object -> "same"; another object, or a slot that was not in the baseline -> "new"; a
  baseline slot no longer referring to its object -> "gone".
* Anything not measured (no reference could be taken, the comparison failed, the platform offers neither call) is
  "unverified" and fails the gate: never passed, never hidden. The one exception is named, not hidden: the ONE
  measured system refusal ``UNMEASURABLE_HOST_REFUSALS`` = (``EtwRegistration``, ERROR_NOT_SUPPORTED 50) of Windows
  ``DuplicateHandle`` (the ETW provider registrations of loaded system DLLs, never opened by the pair; measured on
  Windows Server 2022 / Python 3.12.10 and on the Codex review machine, build 26300 / Python 3.12.9). Their
  kernel-object identity cannot be measured from user mode: they are recorded apart (``slot_only``,
  ``slot_only_changes``), never called the same object, replaced or closed by the host, and held to the baseline
  by slot: exactly the same set of slots with the same type and access and the same count, no new handle of that
  kind; any change fails. The same error for any other kind, or any other error, stays 미검증 and fails.

The gate (``Baseline.gate``), with no allowance and no moving baseline:

* unverified -> fails.
* a "new" handle of a kind the pair or its Python objects can hold (Windows: Semaphore, Event, File, Process, Thread;
  Linux: every kind) -> fails, whatever its slot.
* a "new" handle of a kind only the host itself opens (Windows: timers, ALPC ports, thread-pool and ETW objects, ...)
  is a host-side REPLACEMENT only while that kind is not above its baseline count; it is listed by slot and kind
  (``host_replaced``), never counted away. Above the baseline count -> fails.
* a "gone" baseline handle of the pair's own kinds (Windows File / Process / Semaphore, Linux pipe) -> fails; of any
  other kind it is listed as closed by the host (``host_closed``), with its slot, as evidence.
* the pair's own kinds' counts exact; Linux: the same pipes.
"""
from __future__ import annotations

import os
import sys
import threading
import time

from game.economy.forecast_pair import EXACT_KINDS, OWNED_KINDS  # noqa: F401 - the pair's own kinds, one place
# ETS-M45-R14-THREAD-ORIGIN: loaded with this module, so its own lock (a Semaphore handle on Windows) exists before
# any baseline is taken; imported only at a report's time it was a new handle the gate rightly failed (Windows run
# 51036157983, test_repeated_worker_failures_leave_nothing_behind)
from game.economy import thread_origin as _TO  # noqa: F401,E402

WIN = sys.platform == "win32"
# Windows kinds the pair or Python objects of its generations can hold: Semaphore (every Python lock / event / queue:
# the runtime's emulated condition variable), Event (overlapped pipe I/O), File (pipes), Process (the worker), Thread
# (the worker's first thread at process creation). A new one of these is never a host replacement.
PAIR_KINDS = ("Semaphore", "Event", "File", "Process", "Thread") if WIN else ()

_STATUS_SUCCESS = 0
_STATUS_NOT_SAME_OBJECT = 0xC00001AC
_STATUS_INVALID_HANDLE = 0xC0000008
_DUPLICATE_SAME_ACCESS = 2
_ERROR_NOT_SUPPORTED = 50  # DuplicateHandle of a kind the system does not allow to be referenced
# ETS-M45-ETW50-NARROW: the ONE (kind, DuplicateHandle error) pair measured to be refused by the system itself and
# held by slot instead (Windows Server 2022 / Python 3.12.10 on the GitHub runner: 60-61 handles; the Codex review
# machine, build 26300 / Python 3.12.9: 58 without the game, 65 in the candidate; every refusal seen was this pair).
# Exactly this pair, nothing wider: the same error for any other kind (a Mutant / Semaphore / Event / File / Process /
# Thread / an unknown kind) or another error for this kind stays a 미검증 failure. 28823c4 up to 298fe32 sent every
# kind with error 50 to the slot-only set.
UNMEASURABLE_HOST_REFUSALS = (("EtwRegistration", _ERROR_NOT_SUPPORTED),)
_KCMP_FILE = 0
_SYS_KCMP = {"x86_64": 312, "amd64": 312, "aarch64": 272, "arm64": 272}

_REG_LOCK = threading.Lock()
_HELD: set = set()  # slot values (Windows) / descriptor numbers (Linux) of every live Baseline's references


def _release_owned(p, ref: int) -> str:
    """Release one diagnostic reference this module owns (ETS-M45-NATIVE-EXCEPTION-CLEANUP): never raises. "" when
    closed; otherwise what went wrong. A release that raised leaves the reference listed in ``_HELD`` (its state is
    unknown, so ``held_references`` keeps counting it); a close the system answered with an error drops it."""
    try:
        e = p.release(ref)
    except BaseException as x:  # noqa: BLE001 - reported, never masks the error being cleaned up after
        return f"release raised {type(x).__name__}: {x}"
    with _REG_LOCK:
        _HELD.discard(ref)
    return f"close error {e}" if e else ""


def _note(exc: BaseException, where: str, errs: list) -> None:
    """Attach cleanup failures to the error being propagated; the original error itself is kept as raised."""
    if errs:
        try:
            exc.add_note(f"{where}: cleanup after this error also failed: {errs}")
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------------------------- platform calls
class _Win:
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        from game.economy import forecast_pair as FP

        self.ctypes, self.FP = ctypes, FP
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        self.k32.GetCurrentProcess.argtypes = []
        self.k32.GetCurrentProcess.restype = wintypes.HANDLE
        self.k32.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                             ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL,
                                             wintypes.DWORD]
        self.k32.DuplicateHandle.restype = wintypes.BOOL
        self.k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32.CloseHandle.restype = wintypes.BOOL
        self.ntdll.NtCompareObjects.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.ntdll.NtCompareObjects.restype = ctypes.c_long
        self.HANDLE = wintypes.HANDLE
        try:  # the documented wrapper (Windows 10 1607+): used for the cross-check of the native call
            kb = ctypes.WinDLL("kernelbase", use_last_error=True)
            kb.CompareObjectHandles.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kb.CompareObjectHandles.restype = wintypes.BOOL
            self.compare_object_handles = kb.CompareObjectHandles
        except (OSError, AttributeError):
            self.compare_object_handles = None

    def table(self) -> list | None:
        """[(slot value, kind, granted access)] of this process's handle table (one snapshot), or None."""
        c = self.FP.handle_census()
        if c is None or "handles" not in c:
            return None
        return [(int(h[0], 16), h[1], int(h[2], 16)) for h in c["handles"]]

    def reference(self, value: int) -> tuple[int, int]:
        """(reference value, 0) or (0, error)."""
        out = self.HANDLE()
        me = self.k32.GetCurrentProcess()
        if self.k32.DuplicateHandle(me, self.HANDLE(value), me, self.ctypes.byref(out), 0, False,
                                    _DUPLICATE_SAME_ACCESS):
            return int(out.value or 0), 0
        return 0, self.ctypes.get_last_error() or -1

    def same(self, ref: int, value: int) -> str:
        """"same", "other", "closed" (the slot was closed meanwhile) or "error 0x..."."""
        st = self.ntdll.NtCompareObjects(self.HANDLE(ref), self.HANDLE(value)) & 0xFFFFFFFF
        if st == _STATUS_SUCCESS:
            return "same"
        if st == _STATUS_NOT_SAME_OBJECT:
            return "other"
        if st == _STATUS_INVALID_HANDLE:
            return "closed"
        return f"error 0x{st:08x}"

    def release(self, ref: int) -> int:
        return 0 if self.k32.CloseHandle(self.HANDLE(ref)) else (self.ctypes.get_last_error() or -1)

    def disk_path(self, value: int) -> str | None:
        """The path of a disk-file handle (``GetFileType`` = disk, then ``GetFinalPathNameByHandleW``), else None. No
        object-name query (it can block on a pipe)."""
        ctypes, wt = self.ctypes, self.ctypes.wintypes
        k32 = self.k32
        k32.GetFileType.argtypes = [wt.HANDLE]
        k32.GetFileType.restype = wt.DWORD
        h = self.HANDLE(value)
        if k32.GetFileType(h) != 1:
            return None
        k32.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
        k32.GetFinalPathNameByHandleW.restype = wt.DWORD
        buf = ctypes.create_unicode_buffer(1024)
        n = k32.GetFinalPathNameByHandleW(h, buf, 1024, 0)
        return buf.value if 0 < n < 1024 else None

    def describe(self, value: int, kind: str) -> str:
        """What a handle refers to, for a report only (never a verdict): a File's type (disk file / directory with
        its path, pipe server or client end, character device) and its kernel object name; another kind's object
        name, if it has one. Called only by ``Baseline.describe_new`` (bounded, on its own thread)."""
        ctypes, wt = self.ctypes, self.ctypes.wintypes
        h = self.HANDLE(value)
        what = ""
        if kind == "File":
            k32 = self.k32
            k32.GetFileType.argtypes = [wt.HANDLE]
            k32.GetFileType.restype = wt.DWORD
            t = k32.GetFileType(h)
            if t == 1:  # FILE_TYPE_DISK: a file or a directory
                k32.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
                k32.GetFinalPathNameByHandleW.restype = wt.DWORD
                k32.GetFileAttributesW.argtypes = [wt.LPCWSTR]
                k32.GetFileAttributesW.restype = wt.DWORD
                buf = ctypes.create_unicode_buffer(1024)
                n = k32.GetFinalPathNameByHandleW(h, buf, 1024, 0)
                path = buf.value if 0 < n < 1024 else f"(path not readable, error {ctypes.get_last_error()})"
                a = k32.GetFileAttributesW(buf.value) if 0 < n < 1024 else 0xFFFFFFFF
                what = ("directory " if a != 0xFFFFFFFF and a & 0x10 else "disk file ") + path
            elif t == 3:  # FILE_TYPE_PIPE (also the named-pipe file system's own root)
                k32.GetNamedPipeInfo.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
                                                 ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
                k32.GetNamedPipeInfo.restype = wt.BOOL
                flags = wt.DWORD()
                if k32.GetNamedPipeInfo(h, ctypes.byref(flags), None, None, None):
                    what = "pipe " + ("server end" if flags.value & 1 else "client end")
                else:
                    what = f"pipe type, not a pipe end (GetNamedPipeInfo error {ctypes.get_last_error()})"
            else:
                what = {2: "character device", 0: "unknown file type"}.get(t, f"file type {t}")
        self.ntdll.NtQueryObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.ULONG,
                                             ctypes.POINTER(wt.ULONG)]
        self.ntdll.NtQueryObject.restype = ctypes.c_long
        buf = ctypes.create_string_buffer(4096)
        n = wt.ULONG()
        st = self.ntdll.NtQueryObject(h, 1, buf, 4096, ctypes.byref(n)) & 0xFFFFFFFF  # ObjectNameInformation
        if st != 0:
            name = f"name not readable (0x{st:08x})"
        else:
            length = ctypes.c_ushort.from_buffer(buf, 0).value
            ptr = ctypes.c_void_p.from_buffer(buf, 8).value
            name = ctypes.wstring_at(ptr, length // 2) if ptr and length else "(no name)"
        if kind in ("Thread", "Event"):  # ETS-M45-R14-THREAD-ORIGIN: report only (``thread_origin``)
            from game.economy import thread_origin as TO

            try:
                what = TO.describe_thread(value) if kind == "Thread" else TO.describe_event(value)
            except Exception as e:  # noqa: BLE001
                what = f"{kind.lower()} details not readable: {type(e).__name__}: {e}"
        return f"{what}; object name {name}" if what else f"object name {name}"


class _Posix:
    def __init__(self) -> None:
        import ctypes
        import platform

        self.libc = ctypes.CDLL(None, use_errno=True)
        self.ctypes = ctypes
        self.nr = _SYS_KCMP.get(platform.machine().lower())
        self.pid = os.getpid()

    def table(self) -> list | None:
        try:
            fds = os.listdir("/proc/self/fd")
        except OSError:
            return None
        out = []
        for fd in fds:
            try:
                link = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                continue  # the listing's own descriptor, closed meanwhile
            if link.startswith("pipe:"):
                k = "pipe"
            elif link.startswith("socket:"):
                k = "socket"
            elif link.startswith("anon_inode:"):
                k = link
            else:
                k = "file"
            out.append((int(fd), k, link))
        return out

    def reference(self, value: int) -> tuple[int, int]:
        try:
            return os.dup(value), 0
        except OSError as e:
            return 0, e.errno or -1

    def same(self, ref: int, value: int) -> str:
        if self.nr is None:
            return "error kcmp unavailable on this machine"
        self.ctypes.set_errno(0)
        r = self.libc.syscall(self.nr, self.pid, self.pid, _KCMP_FILE, ref, value)
        if r == 0:
            return "same"
        if r in (1, 2):
            return "other"
        err = self.ctypes.get_errno()
        if err == 9:  # EBADF: the descriptor was closed meanwhile
            return "closed"
        return f"error errno {err}"

    def release(self, ref: int) -> int:
        try:
            os.close(ref)
            return 0
        except OSError as e:
            return e.errno or -1

    def describe(self, value: int, kind: str) -> str:
        try:
            return os.readlink(f"/proc/self/fd/{value}")
        except OSError as e:
            return f"not readable: {e}"


def refusal_verdict(kind: str, err: int, win: bool | None = None) -> str:
    """What a refused diagnostic reference means: "slot_only" only for the measured system refusal
    (``UNMEASURABLE_HOST_REFUSALS``, Windows), held to the baseline by slot and recorded apart; "unverified" for
    anything else (the gate then fails)."""
    win = WIN if win is None else win
    return "slot_only" if win and (kind, err) in UNMEASURABLE_HOST_REFUSALS else "unverified"


def _platform():
    return _Win() if WIN else _Posix()


def _fmt(v: int) -> str:
    return f"0x{v:x}" if WIN else str(v)


# ------------------------------------------------------------------------------- the host's one-time resource
# ETS-M45 (user-approved 2026-12-21, report 22.12): CPython's multiprocessing.connection.wait() calls
# sys.getwindowsversion() when a pipe's zero-length read completes at once (an answer landing between poll's peek and
# the read: rare). Its first call in a process makes Windows open kernel32.dll.mui and keep it for the process's
# lifetime (Windows controls b2c6861: wait() on a ready pipe opens it 2/2, poll() 0/2, the call itself 2/2, a second
# call nothing). The checks call it once BEFORE any baseline, so that one host resource exists before measuring;
# then they verify it is open (else 미검증). No gate, allowance or game code changes: any new handle still fails.
HOST_ONCE_FILE = "kernel32.dll.mui"
_HOST_ONCE: dict = {}


def prepare_host_once(p=None) -> dict:
    """Once per process, before any baseline: ``sys.getwindowsversion()``, then the open ``kernel32.dll.mui`` handle
    verified in this process's handle table. ``{"ok", "detail"}``; not ok = 미검증 (a baseline taken after it has a
    problem and fails every census). Not Windows: nothing to prepare. Only a success is kept (a failure is tried
    again)."""
    if not WIN:
        return {"ok": True, "detail": "not Windows: nothing to prepare"}
    if _HOST_ONCE.get("ok"):
        return dict(_HOST_ONCE)
    try:
        v = sys.getwindowsversion()
        p = _platform() if p is None else p
        tab = p.table()
        if tab is None:
            res = {"ok": False, "detail": "handle table unavailable after sys.getwindowsversion(): 미검증"}
        else:
            found = []
            for val, k, _a in tab:
                if k != "File":
                    continue
                path = p.disk_path(val)
                if path and path.lower().endswith("\\" + HOST_ONCE_FILE):
                    found.append(f"{_fmt(val)} {path}")
            res = {"ok": bool(found),
                   "detail": (f"sys.getwindowsversion() called ({v[0]}.{v[1]}.{v[2]}) before any baseline; "
                              f"{HOST_ONCE_FILE} open: {sorted(found)}") if found else
                   f"sys.getwindowsversion() called, but no {HOST_ONCE_FILE} open after it: 미검증"}
    except Exception as e:  # noqa: BLE001 - reported as 미검증, never passed
        res = {"ok": False, "detail": f"host preparation failed: {type(e).__name__}: {e}: 미검증"}
    if res["ok"]:
        _HOST_ONCE.update(res)
    return res


# ------------------------------------------------------------------------------------------------ the baseline
class Baseline:
    """This process's handles at one moment, each referenced once more so it can later be compared by the kernel
    (see the module text). Release it with ``close()`` (or use it as a context manager); ``close`` reports and
    verifies the release of every diagnostic reference."""

    def __init__(self, attempts: int = 6) -> None:
        self.how = "NtCompareObjects (CompareObjectHandles)" if WIN else "kcmp(KCMP_FILE)"
        self.problems: list = []  # anything that makes this baseline unverified
        self.refs: dict = {}  # slot -> (kind, detail, reference)
        self.slot_only: dict = {}  # slot -> (kind, detail): kinds the system refuses to reference (see module text)
        self.unreferenced: dict = {}  # slot -> (kind, detail, error): any other refusal (미검증, fails every census)
        self.closed = False
        self.release_report: dict | None = None
        self.renewed: list = []  # the last gate's identified wait-lock renewals (see ``gate``)
        self.host_prepared: dict = {"ok": False, "detail": "not attempted (no identity calls)"}
        try:
            self._p = _platform()
        except Exception as e:  # noqa: BLE001
            self._p = None
            self.problems.append(f"identity calls unavailable: {type(e).__name__}: {e}")
            return
        self.host_prepared = prepare_host_once(self._p)  # before the first snapshot (see the section above)
        if not self.host_prepared["ok"]:
            self.problems.append(f"host one-time resource not prepared before the baseline: "
                                 f"{self.host_prepared['detail']}")
        try:
            for _ in range(max(1, attempts)):
                if self._acquire():
                    break
            else:
                self.problems.append("no consistent baseline after several attempts (handles kept changing)")
            # measured even with a baseline problem (ETS-M45-ETW50-NATIVE): the problem fails every census as 미검증,
            # and the run is still judged beside it (a leak is reported too); only no table at all leaves it unmeasured
            self.census0 = self.census()
            self.kinds = dict(self.census0["kinds"]) if self.census0 else {}
        except BaseException as exc:  # ETS-M45-NATIVE-EXCEPTION-CLEANUP: no reference outlives a failed construction
            _note(exc, "Baseline construction", self._drop_refs())
            self.closed = True
            raise

    # -- acquisition: one snapshot, a reference to each slot, then the same snapshot again with every slot the same
    def _acquire(self) -> bool:
        self._drop_refs()
        tab = self._snapshot()
        if tab is None:
            self.problems.append("handle table unavailable")
            return True
        refs, failed, slot_only = {}, [], {}
        self.refs = refs  # owned from the first reference on: ``_drop_refs`` releases them if anything below raises
        for v, k, d in tab:
            ref, err = self._p.reference(v)
            if ref:
                refs[v] = (k, d, ref)
                with _REG_LOCK:
                    _HELD.add(ref)
            elif refusal_verdict(k, err) == "slot_only":
                slot_only[v] = (k, d)  # the measured system refusal (ETW registration): held to the baseline by slot
            else:
                failed.append((v, k, d, err))  # any other refusal, the same error 50 included: 미검증
        self.refs, self.slot_only = refs, slot_only
        again = self._snapshot()
        if again is None:
            self.problems.append("handle table unavailable")
            return True
        if {(v, k, d) for v, k, d in again} != {(v, k, d) for v, k, d in tab} or \
                any(self._p.same(refs[v][2], v) != "same" for v, *_ in again if v in refs):
            return False  # the host opened or closed a handle meanwhile: take the baseline again
        self.unreferenced = {v: (k, d, err) for v, k, d, err in failed}
        for v, k, d, err in failed:
            why = " ERROR_NOT_SUPPORTED, a kind not known to be refused by the system" if \
                err == _ERROR_NOT_SUPPORTED else ""
            self.problems.append(f"no diagnostic reference to baseline {k} {_fmt(v)} (error {err}{why}): 미검증")
        return True

    def _snapshot(self) -> list | None:
        tab = self._p.table()
        if tab is None:
            return None
        with _REG_LOCK:
            held = set(_HELD)
        return [t for t in tab if t[0] not in held]

    def _drop_refs(self) -> list:
        """Release every baseline reference; never raises (each failure is returned, the rest still released)."""
        errs = []
        refs, self.refs = self.refs, {}
        for v, (k, _d, ref) in sorted(refs.items()):
            e = _release_owned(self._p, ref)
            if e:
                errs.append(f"{k} {_fmt(v)}: reference {_fmt(ref)} {e}")
        return errs

    # -- measurement
    def census(self, attempts: int = 6, pin_kinds: tuple = ()) -> dict | None:
        """This process's handles now, against this baseline: ``{"total", "kinds", "pipes", "handles": [[slot, kind,
        detail, "same"|"new"|"slot"|"unverified"]], "gone": [[slot, kind, detail]], "replaced_same_slot": [...],
        "unverified": [...], "how"}`` (the diagnostic references of every live Baseline excluded), or None when not
        measurable. With ``pin_kinds`` (ETS-M45-WAIT-IDENTITY), every "new" handle of those kinds is referenced at
        once and judged by that reference (the very object, not the slot), listed under ``"pinned"`` {slot:
        reference}; the caller releases them (``release_pins``)."""
        if self._p is None or self.closed:
            return None
        for _ in range(max(1, attempts)):
            pinned: dict = {}  # every pin of this attempt, owned from the moment it exists (released on any exit)
            try:
                out = self._census_once(pin_kinds, pinned)
            except BaseException as exc:  # ETS-M45-NATIVE-EXCEPTION-CLEANUP: the original error, no pin left live
                _note(exc, "census", self.release_pins(pinned))
                raise
            if out is None or out is False:
                errs = self.release_pins(pinned)
                if errs:
                    raise OSError(f"census pins not released: {errs}")
                if out is False:
                    return None  # no handle table: not measurable
                continue  # closed meanwhile: measure again
            if pin_kinds:
                out["pinned"] = pinned
            return out
        return None

    def _census_once(self, pin_kinds: tuple, pinned: dict) -> dict | None:
        """One look at the table (see ``census``): the census dict; None = a handle closed meanwhile (measure again);
        False = no handle table (not measurable). Every pin it takes goes into ``pinned`` at once (the caller owns
        and releases them, on every path)."""
        tab = self._snapshot()
        if tab is None:
            return False
        rows, unverified, retry = [], [], False
        for v, k, d in tab:
            so = self.slot_only.get(v)
            if so is not None:  # a kind the system refuses to reference: the same slot, type and access only
                rows.append([_fmt(v), k, self._detail(k, d), "slot" if so == (k, d) else "new"])
                continue
            un = self.unreferenced.get(v)
            if un is not None and un[:2] == (k, d):  # never referenced: not measurable, never "same" or "new"
                rows.append([_fmt(v), k, self._detail(k, d), "unverified"])
                continue
            r = self.refs.get(v)
            if r is None or r[0] != k:
                if k in pin_kinds:
                    pin = self._pin(v)
                    if pin is None:
                        retry = True  # closed meanwhile: measure again
                        break
                    pinned[_fmt(v)] = pin
                rows.append([_fmt(v), k, self._detail(k, d), "new"])
                continue
            verdict = self._p.same(r[2], v)
            if verdict == "other" and k in pin_kinds:
                pin = self._pin(v)  # the object now in the slot, judged by itself from here on
                if pin is None:
                    verdict = "closed"
                else:
                    pinned[_fmt(v)] = pin  # owned before it is compared
                    verdict = self._p.same(r[2], pin)
                    if verdict != "other":
                        e = self._unpin(pinned.pop(_fmt(v)))
                        if e:
                            raise OSError(f"census pin of {_fmt(v)} not released: {e}")
                        verdict = "closed"  # changed between the two looks: measure again
            if verdict == "same":
                rows.append([_fmt(v), k, self._detail(k, d), "same"])
            elif verdict == "other":
                rows.append([_fmt(v), k, self._detail(k, d), "new"])
            elif verdict == "closed":
                retry = True  # closed between the snapshot and the comparison: measure again
                break
            else:
                unverified.append(f"{k} {_fmt(v)}: {verdict}")
        if retry:
            return None
        same_slots = {r[0] for r in rows if r[3] in ("same", "slot")}
        gone = [[_fmt(v), k, self._detail(k, d)] for v, (k, d, *_ref) in
                sorted(list(self.refs.items()) + list(self.slot_only.items())) if _fmt(v) not in same_slots]
        replaced = [r[0] for r in rows if r[3] == "new" and int(r[0], 0) in self.refs]
        slot_only: dict = {}
        for r in rows:
            if r[3] == "slot":
                slot_only[r[1]] = slot_only.get(r[1], 0) + 1
        kinds: dict = {}
        for r in rows:
            kinds[r[1]] = kinds.get(r[1], 0) + 1
        out = {"total": len(rows), "kinds": kinds, "handles": sorted(rows), "gone": gone,
               "replaced_same_slot": sorted(replaced), "slot_only": slot_only,
               "unverified": unverified + list(self.problems),
               "pipes": sorted(d for _v, k, d in tab if k == "pipe") if not WIN else [], "how": self.how}
        return out

    # -- pins: references to objects seen in a census, held only while they are compared (ETS-M45-WAIT-IDENTITY)
    def _pin(self, value: int) -> int | None:
        ref, _err = self._p.reference(value)
        if not ref:
            return None
        with _REG_LOCK:
            _HELD.add(ref)
        return ref

    def _unpin(self, ref: int):
        return _release_owned(self._p, ref)

    def release_pins(self, pinned: dict | None) -> list:
        """Release a census's pins (each close must succeed): the errors, [] when all released."""
        errs = []
        for slot, ref in sorted((pinned or {}).items()):  # every one attempted, whatever an earlier one did
            e = self._unpin(ref)
            if e:
                errs.append(f"pin of {slot}: {e}")
        if pinned:
            pinned.clear()
        return errs

    @staticmethod
    def _detail(kind: str, d) -> str:
        return f"0x{d:x}" if isinstance(d, int) else str(d)

    def describe_new(self, c: dict | None, timeout: float = 3.0) -> list:
        """For a report only (never a verdict): what each "new" handle of the census ``c`` refers to now, as
        ``[slot, kind, detail, description]``; read on a separate daemon thread bounded by ``timeout`` (a query on a
        file object another thread is blocked in could wait), so call it after the measurements, not between."""
        rows = self.new(c)
        if not rows or self._p is None:
            return []
        out: list = []

        def run():
            for slot, kind, detail in rows:
                try:
                    d = self._p.describe(int(slot, 0), kind)
                except Exception as e:  # noqa: BLE001
                    d = f"not readable: {type(e).__name__}: {e}"
                out.append([slot, kind, detail, d])

        t = threading.Thread(target=run, name="ets-m45-identity-describe", daemon=True)
        t.start()
        t.join(timeout)
        return out if not t.is_alive() else out + [["...", "", "", f"description still running after {timeout} s"]]

    # -- verdicts
    def new(self, c: dict | None) -> list:
        return [] if c is None else [r[:3] for r in c["handles"] if r[3] == "new"]

    def gone(self, c: dict | None) -> list:
        return [] if c is None else [list(g) for g in c["gone"]]

    def gate(self, series: list, waits: list | None = None) -> list:
        """The problems of a run's measurements against this baseline ([] = passes); see the module text.
        ``waits`` (optional, one per census) from ``measure_with_waits``: (baseline Semaphore slots whose baseline
        object was identified, by kernel object, as a queue's wait lock at the baseline and is now gone; new
        Semaphore slots whose object at that census was identified, by kernel object, as a queue's live wait lock
        then) or None (not identified: 미검증). Those are listed in ``self.renewed``, not as problems; the Semaphore
        count must be exactly the baseline's minus the identified ended wait locks plus the identified live ones.
        Nothing else is exempted; a slot number is never taken as identity."""
        self.renewed = []
        bad = [f"baseline: {p}" for p in self.problems]  # reported, and the run is still judged below
        if self.census0 is None or not series or any(c is None for c in series):
            return bad + ["handle census unavailable: 미검증"]
        so_kinds = {k for k, _d in self.slot_only.values()}
        for i, c in enumerate(series):
            w = waits[i] if waits is not None and i < len(waits) else None
            if waits is not None and (w is None or w[0] is None or w[1] is None):
                bad.append(f"iteration {i}: the pair's wait locks could not be identified: 미검증")
                w = None
            # identified by kernel object in ``measure_with_waits`` (never by slot number): ended baseline wait
            # locks and the live wait locks at this census
            w_new = set(w[1]) if w else set()
            w_gone = set(w[0]) if w else set()
            if c.get("how") != self.how:
                bad.append(f"iteration {i}: not measured against this baseline: 미검증")
                continue
            for u in c["unverified"]:
                bad.append(f"iteration {i}: identity unverified: {u}: 미검증")
            if so_kinds:  # held by slot: every such baseline slot still there unchanged, no new handle of the kind
                kept = {r[0] for r in c["handles"] if r[3] == "slot"}
                lost = sorted(f"{k} {_fmt(v)}" for v, (k, _d) in self.slot_only.items() if _fmt(v) not in kept)
                extra = sorted(f"{r[1]} {r[0]}" for r in c["handles"] if r[3] == "new" and r[1] in so_kinds)
                if lost or extra:
                    bad.append(f"iteration {i}: handles held by slot (the system refuses a reference) changed: "
                               f"gone or changed {lost[:6]}, new {extra[:6]}")
            for slot, k, d in self.new(c):
                if k == "Semaphore" and slot in w_new:
                    self.renewed.append(f"iteration {i}: Semaphore {slot}: a pair queue's current wait lock")
                    continue
                if not WIN or k in PAIR_KINDS:
                    same_slot = " (same slot as a baseline handle, another object)" if slot in \
                        c["replaced_same_slot"] else ""
                    bad.append(f"iteration {i}: new {k} {slot} ({d}) not closed{same_slot}")
            for k, n in c["kinds"].items():
                if WIN and k not in PAIR_KINDS and n > self.kinds.get(k, 0):
                    bad.append(f"iteration {i}: {k} {self.kinds.get(k, 0)} -> {n} (above the baseline)")
            for slot, k, d in self.gone(c):
                if k == "Semaphore" and slot in w_gone:
                    self.renewed.append(f"iteration {i}: Semaphore {slot}: the baseline's wait lock, ended")
                    continue
                if k in EXACT_KINDS:
                    bad.append(f"iteration {i}: baseline {k} {slot} ({d}) gone")
            new_slots = {r[0] for r in c["handles"] if r[3] == "new" and r[1] == "Semaphore"}
            gone_slots = {g[0] for g in c["gone"] if g[1] == "Semaphore"}
            for k in EXACT_KINDS:
                want = self.kinds.get(k, 0)
                if k == "Semaphore":  # exactly: minus the identified ended wait locks, plus the identified live ones
                    want += len(w_new & new_slots) - len(w_gone & gone_slots)
                if c["kinds"].get(k, 0) != want:
                    bad.append(f"iteration {i}: {k} {want} -> {c['kinds'].get(k, 0)}")
            if c["pipes"] != self.census0["pipes"]:
                bad.append(f"iteration {i}: pipes {sorted(set(c['pipes']) ^ set(self.census0['pipes']))}")
        return bad

    def slot_only_kinds(self) -> dict:
        """{kind: count} of the baseline handles held by slot only (the system refuses a reference to them)."""
        out: dict = {}
        for k, _d in self.slot_only.values():
            out[k] = out.get(k, 0) + 1
        return out

    def host_closed(self, c: dict | None) -> dict:
        """Baseline handles of kinds other than the pair's own that no longer refer to their object: {kind: [slot]}."""
        out: dict = {}
        so_kinds = {k for k, _d in self.slot_only.values()}
        for slot, k, d in self.gone(c):
            if k not in EXACT_KINDS and k not in so_kinds:  # slot-only: not measurable by object, never "closed"
                out.setdefault(k, []).append(slot if k != "file" else f"{slot} {d}")
        return out

    def slot_only_changes(self, c: dict | None) -> dict:
        """The slot-only handles (measured system refusal, see ``UNMEASURABLE_HOST_REFUSALS``) in the census ``c``,
        recorded apart and never called the same object or replaced: ``{"kept": n, "gone_or_changed": [...],
        "new": [...]}`` by slot, type and access only. Any change fails the gate."""
        if c is None:
            return {}
        so_kinds = {k for k, _d in self.slot_only.values()}
        kept = {r[0] for r in c["handles"] if r[3] == "slot"}
        return {"kept": len(kept),
                "gone_or_changed": sorted(f"{k} {_fmt(v)}" for v, (k, _d) in self.slot_only.items()
                                          if _fmt(v) not in kept),
                "new": sorted(f"{r[1]} {r[0]}" for r in c["handles"] if r[3] == "new" and r[1] in so_kinds)}

    def host_replaced(self, c: dict | None) -> dict:
        """New handles of kinds only the host opens (Windows), not above their baseline count: {kind: [slot (*: the
        same slot as a baseline handle, another object)]}. Observed and listed; empty off Windows."""
        out: dict = {}
        if not WIN or c is None:
            return out
        so_kinds = {k for k, _d in self.slot_only.values()}
        for slot, k, _d in self.new(c):
            if k not in PAIR_KINDS and k not in so_kinds:
                out.setdefault(k, []).append(slot + ("*" if slot in c["replaced_same_slot"] else ""))
        return out

    # -- release of the diagnostic references
    def close(self) -> dict:
        """Release every diagnostic reference and verify it: ``{"held", "released", "errors", "left", "ok"}`` (each
        close must succeed and none of the references may still be open afterwards)."""
        if self.closed:
            return self.release_report or {"held": 0, "released": 0, "errors": [], "left": [], "ok": True}
        held = sorted(r[2] for r in self.refs.values())
        errs = self._drop_refs()
        self.closed = True
        left = []
        if self._p is not None:
            import time

            # every close above returned success (that alone means released); a slot value still open afterwards is
            # looked at again a bounded number of times (a host handle may briefly reuse a freed slot); one that
            # stays open fails the release, not passed
            for _ in range(10):
                tab = self._p.table()
                if tab is None:
                    errs.append("handle table unavailable after release: 미검증")
                    break
                open_now = {t[0] for t in tab}
                left = [_fmt(r) for r in held if r in open_now]
                if not left:
                    break
                time.sleep(0.2)
        self.release_report = {"held": len(held), "released": len(held) - len(errs), "errors": errs, "left": left,
                               "ok": not errs and not left}
        return self.release_report

    def __enter__(self) -> "Baseline":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def held_references() -> int:
    """Diagnostic references currently held by live baselines (0 once every baseline is closed)."""
    with _REG_LOCK:
        return len(_HELD)


def settled(base: Baseline, timeout: float = 5.0, before=None) -> dict | None:
    """The census once ``base.gate`` passes on it, waited for at most ``timeout`` seconds with ``before()`` (for
    example the pair's thread reclaim and a garbage collection) between tries; else the last one measured."""
    import time

    t_end = time.perf_counter() + max(0.0, float(timeout))
    while True:
        if before is not None:
            before()
        c = base.census()
        if c is None or not base.gate([c]) or time.perf_counter() >= t_end:
            return c
        time.sleep(0.05)


# ------------------------------------------------------- the sender's wait lock (Windows: renewed at every wait)
# A thread blocked in ``queue.Queue.get(timeout=...)`` waits in ``threading.Condition.wait``, which allocates a NEW
# Python lock for every wait (CPython ``Condition._waiters``) and frees it when the wait ends: on Windows one new
# Semaphore handle per wait, usually in the slot the last one freed. The pair's sender thread waits so once a second
# for as long as a warm worker runs, so with a warm worker that one Semaphore is another kernel object at nearly
# every measurement, without anything being left behind.
#
# ETS-M45-WAIT-IDENTITY (replaces the slot reading of 7557a19..fcd4790): the review found that reading the wait
# lock's slot before and after a census and seeing the same number does not mean the census saw that lock: between
# the two readings the wait lock ended, an unrelated lock took its slot at the census moment, and the next wait lock
# took the slot back (7/7 through ``waits``, 3/3 through the probe's identity controls; CompareObjectHandles said
# "different"). Now, all by kernel object:
#
# * ``held_waits`` (test / diagnostic synchronization only) holds the queues' own mutex while it looks: a thread in
#   ``Condition.wait`` can neither leave its wait (it must re-take that mutex first) nor start a new one, so the
#   waiter locks in ``_waiters`` are exactly the live wait locks for the whole time the mutex is held. Each is kept
#   by a strong reference while its Semaphore handle is read and referenced ("pinned": DuplicateHandle of that very
#   object), and the handle is checked to be a Semaphore in the handle table.
# * ``measure_with_waits`` takes the census inside that hold, pinning every new Semaphore it sees; a new Semaphore
#   is a renewal only if its pinned object IS a pinned live wait lock (NtCompareObjects). A gone baseline Semaphore
#   is an ended wait lock only if its baseline object was identified, the same way, as a wait lock at the baseline
#   (``baseline_with_waits``). Anything not identified stays new / gone and fails as usual; nothing not measured
#   passes (unverified -> None -> the gate fails with 미검증).
# * The raw reading of a lock's Semaphore (lockobject.lock_lock -> NRMUTEX.cv.sem) is used only after the build is
#   checked (CPython 3.12, 64-bit Windows, no trace-refs object header, ``_thread.LockType`` of 40 bytes), only on an
#   object whose type is exactly ``_thread.LockType``, and only once ``lock_mapping_verified`` confirmed the offset
#   against the real handle table. Every pin is released and each close checked.
_LOCK_MAP_OK: list = []
_SEM_OFFSETS = (40, 8)  # sizeof(CRITICAL_SECTION) on 64-bit Windows (the emulated condition variable); SRWLOCK
_SEM_AT: list = []  # the verified offset of ``cv.sem`` in NRMUTEX (one entry once verified)
_LOCK_BASICSIZE = 40  # CPython 3.12 lockobject: PyObject_HEAD, lock_lock, in_weakreflist, locked


def raw_lock_build() -> tuple[bool, str]:
    """(supported, why): whether this runtime is the build the raw lock reading is written for, checked before any
    memory is read."""
    import ctypes
    import _thread

    if not WIN:
        return False, "not Windows (a lock owns no handle here)"
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        return False, f"not CPython 3.12 ({sys.implementation.name} {sys.version_info[:3]})"
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return False, "not 64-bit"
    if hasattr(sys, "getobjects"):
        return False, "a trace-refs build (another object header)"
    if _thread.LockType.__basicsize__ != _LOCK_BASICSIZE:
        return False, f"_thread.LockType is {_thread.LockType.__basicsize__} bytes, not {_LOCK_BASICSIZE}"
    return True, "CPython 3.12, 64-bit Windows, _thread.LockType 40 bytes"


def _lock_semaphore_at(lock, offset: int) -> str | None:
    import ctypes
    import _thread

    if type(lock) is not _thread.LockType:  # exactly a Python lock object, nothing else is read
        return None
    try:
        p = ctypes.c_void_p.from_address(id(lock) + 16).value  # lockobject.lock_lock, after PyObject_HEAD
        if not p:
            return None
        h = ctypes.c_void_p.from_address(p + offset).value
        return f"0x{h:x}" if h else None
    except Exception:  # noqa: BLE001
        return None


def lock_semaphore(lock) -> str | None:
    """The slot value (``0x...``) of the Semaphore a live ``_thread.LockType`` object owns, read only on the checked
    build with the verified offset; None otherwise. The caller must hold a strong reference to ``lock``."""
    if not raw_lock_build()[0] or not lock_mapping_verified():
        return None
    return _lock_semaphore_at(lock, _SEM_AT[0])


def lock_mapping_verified() -> bool:
    """True only if reading a lock's Semaphore works here: on the checked build, for one candidate offset, three new
    locks add exactly the three Semaphore slots read from them, and dropping them removes exactly those (checked
    once per process)."""
    if _LOCK_MAP_OK:
        return _LOCK_MAP_OK[0]
    ok = False
    if raw_lock_build()[0]:
        import _thread

        from game.economy import forecast_pair as FP

        def sems():
            c = FP.handle_census()
            return None if c is None else {h[0] for h in c["handles"] if h[1] == "Semaphore"}

        for _ in range(5):
            before = sems()
            locks = [_thread.allocate_lock() for _ in range(3)]
            during = sems()
            reads = {off: [_lock_semaphore_at(x, off) for x in locks] for off in _SEM_OFFSETS}
            del locks
            after = sems()
            if None in (before, during, after):
                break
            if after != before or len(during - before) != 3:
                continue  # the host changed a Semaphore meanwhile: measured again
            for off in _SEM_OFFSETS:
                r = reads[off]
                if None not in r and len(set(r)) == 3 and set(r) == during - before:
                    _SEM_AT.append(off)
                    ok = True
                    break
            if ok:
                break  # else measured again (a host change can coincide); five times at most, then unverified
    _LOCK_MAP_OK.append(ok)
    return ok


def pair_queues() -> list:
    """The pair's live generations' outbox queues, by generation number."""
    from game.economy import forecast_pair as FP

    with FP._REG_LOCK:
        gens = list(FP._OBJECTS["generations"])
    return [g.outbox for g in sorted(gens, key=lambda g: g.number) if getattr(g, "outbox", None) is not None]


class held_waits:
    """Test / diagnostic synchronization (ETS-M45-WAIT-IDENTITY): while entered, every given queue's mutex is held
    (in order), so no thread can leave or start a wait on those queues; ``pins`` are references to the live wait
    locks' Semaphore objects (Windows), ``verified`` says whether every live wait lock was identified. Leaving it
    releases every pin (each close checked, ``release_errors``) and then the mutexes. ``read`` is injectable for
    the platform-independent tests (default ``lock_semaphore``)."""

    def __init__(self, queues: list | None = None, read=None, timeout: float = 5.0) -> None:
        self.queues = pair_queues() if queues is None else list(queues)
        self.read = read or lock_semaphore
        self.timeout = timeout
        self.pins: list = []
        self.taken: list = []
        self.verified = False
        self.why = ""
        self.waiters = 0
        self.release_errors: list = []
        self._p = None

    def __enter__(self) -> "held_waits":
        # ETS-M45-NATIVE-EXCEPTION-CLEANUP: ``with`` never calls ``__exit__`` when ``__enter__`` raises, so a failure
        # part-way (a later queue's mutex, a read, a reference) releases every pin and mutex taken so far here, and
        # the original error propagates unchanged
        try:
            return self._enter()
        except BaseException as exc:
            _note(exc, "held_waits entry", self._cleanup())
            raise

    def _enter(self) -> "held_waits":
        for q in self.queues:
            if not q.mutex.acquire(timeout=self.timeout):
                self.why = "a queue's mutex not taken in time: 미검증"
                return self
            self.taken.append(q.mutex)
        locks = []
        for q in self.queues:  # exactly the live wait locks while the mutexes are held
            for cond in (q.not_empty, q.not_full, q.all_tasks_done):
                locks.extend(list(cond._waiters))
        self.waiters = len(locks)
        if not locks:
            self.verified = True
            return self
        if not WIN and self.read is lock_semaphore:
            self.verified = True  # a lock owns no descriptor off Windows: nothing to identify
            return self
        try:
            self._p = _platform()
        except Exception as e:  # noqa: BLE001
            self.why = f"identity calls unavailable: {e}: 미검증"
            return self
        table = {(v, k) for v, k, _d in (self._p.table() or [])}
        for lock in locks:  # each kept alive by ``locks`` while it is read and pinned
            slot = self.read(lock)
            if slot is None or (int(slot, 0), "Semaphore") not in table:
                self.why = f"a wait lock's Semaphore not read or not in the handle table ({slot}): 미검증"
                return self
            ref, err = self._p.reference(int(slot, 0))
            if not ref:
                self.why = f"a wait lock's Semaphore not referenced (error {err}): 미검증"
                return self
            self.pins.append(ref)  # owned from here on (released by ``_cleanup`` on every path)
            with _REG_LOCK:
                _HELD.add(ref)
        del locks
        self.verified = True
        return self

    def is_wait_lock(self, ref: int) -> bool:
        """Whether the object behind ``ref`` IS one of the pinned live wait locks (kernel-object comparison)."""
        return self._p is not None and any(self._p.same(w, ref) == "same" for w in self.pins)

    def _cleanup(self) -> list:
        """Release every pin, then every mutex taken (in reverse), each attempted whatever the others did; never
        raises. The failures are kept in ``release_errors`` and returned."""
        errs = []
        pins, self.pins = self.pins, []
        for ref in pins:
            e = _release_owned(self._p, ref) if self._p is not None else "no identity calls to release it"
            if e:
                errs.append(f"wait-lock pin {_fmt(ref)}: {e}")
        taken, self.taken = self.taken, []
        for m in reversed(taken):
            try:
                m.release()
            except BaseException as x:  # noqa: BLE001 - reported, never masks the error being cleaned up after
                errs.append(f"queue mutex not released: {type(x).__name__}: {x}")
        self.release_errors.extend(errs)
        return errs

    def __exit__(self, exc_type, exc, tb) -> None:
        errs = self._cleanup()
        if exc is not None:
            _note(exc, "held_waits exit", errs)  # the original error propagates; a cleanup failure rides on it


def baseline_with_waits(queues: list | None = None, read=None) -> Baseline:
    """A fixed Baseline taken while the queues' waits are held: ``wait_slots`` = the baseline slots whose object IS a
    live wait lock then (by kernel object). Not identified -> a baseline problem (미검증, fails every census)."""
    with held_waits(queues, read) as h:
        b = Baseline()
        try:
            b.wait_slots = set()
            if not h.verified:
                b.problems.append(f"the queues' wait locks at the baseline not identified: {h.why}")
            elif h.pins:
                b.wait_slots = {_fmt(v) for v, (k, _d, ref) in b.refs.items()
                                if k == "Semaphore" and h.is_wait_lock(ref)}
                if len(b.wait_slots) != len(h.pins):
                    b.problems.append(f"{len(h.pins)} wait lock(s) at the baseline, {len(b.wait_slots)} found among "
                                      f"the baseline's handles by kernel object: 미검증")
        except BaseException as exc:  # ETS-M45-NATIVE-EXCEPTION-CLEANUP: the baseline's references released too
            rel = b.close()
            _note(exc, "baseline_with_waits", rel.get("errors", []) + [f"left {x}" for x in rel.get("left", [])])
            raise
    if h.release_errors:
        b.problems.append(f"wait-lock pins not released: {h.release_errors}")
    return b


def measure_with_waits(base: Baseline, queues: list | None = None, read=None, attempts: int = 5):
    """(census, waits entry for ``Baseline.gate``) with the queues' waits held during the census: entry = (ended
    baseline wait-lock slots, live wait-lock slots), both by kernel object (see the section text), or None when not
    identified (the gate then fails with 미검증). Every pin is released before returning; a release error makes the
    entry None."""
    gone_ok, new_ok, c = set(), set(), None
    for _ in range(max(1, attempts)):
        with held_waits(queues, read) as h:
            if not h.verified:
                c = base.census()
                continue  # bounded retry, then 미검증
            c = base.census(pin_kinds=("Semaphore",))
            if c is None:
                break
            pinned = c.pop("pinned", {})
            errs = None
            try:  # ETS-M45-NATIVE-EXCEPTION-CLEANUP: the census pins are released on every path, an error included
                new_ok = {slot for slot, ref in pinned.items() if h.is_wait_lock(ref)}
            except BaseException as exc:
                errs = base.release_pins(pinned)
                _note(exc, "measure_with_waits", errs)
                raise
            finally:
                if errs is None:
                    errs = base.release_pins(pinned)
            gone_ok = {g[0] for g in c["gone"] if g[1] == "Semaphore"} & getattr(base, "wait_slots", set())
        if errs or h.release_errors:
            return c, None
        return c, (gone_ok, new_ok)
    return c, None


def wait_identity_controls(timeout: float = 10.0, attempts: int = 8) -> dict:
    """Deterministic controls of the wait identification on a queue of this check's own (Windows; elsewhere a lock
    owns no handle and only the machinery runs). The review's case exactly: a control thread waits on ``q`` (wait
    lock W1 in slot X); the baseline is taken (W1 identified by object); W1 ends and the SAME thread then makes an
    unrelated lock U (a freed handle slot is reused by the thread that freed it: U normally lands in X) and blocks on
    a pre-allocated raw lock. Measured while U is in X: must FAIL. Then the thread drops U and waits again (W2,
    normally in X again: the slot before and after is the same, which the old slot reading took as a renewal); the
    measurement must PASS as a renewal identified by object. Then an extra lock beside the live wait: must FAIL.
    Repeated (bounded) until U and W2 both took slot X; on Windows not reproduced within ``attempts`` -> not ok.
    Everything is released and checked after each attempt."""
    tries = []
    out: dict = {}
    for n in range(max(1, attempts)):
        out = _wait_identity_attempt(timeout)
        out["attempt"] = n + 1
        tries.append((out["unrelated_lock_slot"], out["baseline_wait_slots"], out["new_wait_slot"]))
        if not out["ok_parts"] or not WIN or out["exact_case"]:
            break
    out["tries"] = tries
    out["ok"] = out["ok_parts"] and (out["exact_case"] if WIN else True)
    return out


def _wait_identity_attempt(timeout: float) -> dict:
    import queue
    import _thread

    q: queue.Queue = queue.Queue()
    go = _thread.allocate_lock()
    go.acquire()
    ended = _thread.allocate_lock()
    ended.acquire()
    stop: list = []
    box: list = []  # U, made and dropped by the control thread itself

    def run():
        try:
            q.get(timeout=0.4)  # W1
        except queue.Empty:
            pass
        box.append(_thread.allocate_lock())  # U: the slot W1 freed, normally
        ended.release()
        go.acquire()  # blocked, no new lock of anyone
        box.clear()  # U gone (its slot freed by this thread)
        while not stop:
            try:
                if q.get(timeout=0.5) is None:  # W2, W3, ...
                    break
            except queue.Empty:
                pass

    out = {"build": raw_lock_build(), "verified": lock_mapping_verified() if WIN else None}
    t = threading.Thread(target=run, name="ets-m45-wait-identity-control", daemon=True)
    t.start()
    t_end = time.perf_counter() + timeout
    while not q.not_empty._waiters and time.perf_counter() < t_end:
        time.sleep(0.001)
    b = baseline_with_waits([q])
    out["baseline_problems"] = list(b.problems)
    out["baseline_wait_slots"] = sorted(getattr(b, "wait_slots", set()))
    ended.acquire()  # W1 has ended and U exists (made by the control thread)
    u_slot = lock_semaphore(box[0]) if WIN and box else None
    out["unrelated_lock_slot"] = u_slot
    out["unrelated_in_old_wait_slot"] = u_slot is not None and u_slot in out["baseline_wait_slots"]
    c, w = measure_with_waits(b, [q])
    out["unrelated"] = b.gate([c], waits=[w])
    out["unrelated_waits"] = w
    go.release()
    while not q.not_empty._waiters and time.perf_counter() < t_end:
        time.sleep(0.001)
    with held_waits([q]):  # the new wait lock's slot, for the record only (what the old slot reading saw)
        w2 = [lock_semaphore(x) for x in list(q.not_empty._waiters)] if WIN else []
    out["new_wait_slot"] = w2
    out["slot_before_and_after_equal"] = bool(w2) and w2[0] in out["baseline_wait_slots"]
    out["exact_case"] = out["unrelated_in_old_wait_slot"] and out["slot_before_and_after_equal"]
    c, w = measure_with_waits(b, [q])
    out["renewal"] = b.gate([c], waits=[w])
    out["renewed"] = list(b.renewed)
    extra = _thread.allocate_lock()
    c, w = measure_with_waits(b, [q])
    out["extra"] = b.gate([c], waits=[w])
    del extra
    stop.append(1)
    q.put(None)
    t.join(timeout)
    out["thread_ended"] = not t.is_alive()
    out["release"] = b.close()
    out["held_after"] = held_references()
    sem = WIN
    out["ok_parts"] = (not out["baseline_problems"] and out["thread_ended"] and out["release"]["ok"]
                       and out["held_after"] == 0 and not out["renewal"]
                       and (bool(out["unrelated"]) and bool(out["extra"]) and bool(out["renewed"]) if sem else True))
    return out
