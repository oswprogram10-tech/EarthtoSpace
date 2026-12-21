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

from game.economy.forecast_pair import EXACT_KINDS, OWNED_KINDS  # noqa: F401 - the pair's own kinds, one place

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
        try:
            self._p = _platform()
        except Exception as e:  # noqa: BLE001
            self._p = None
            self.problems.append(f"identity calls unavailable: {type(e).__name__}: {e}")
            return
        for _ in range(max(1, attempts)):
            if self._acquire():
                break
        else:
            self.problems.append("no consistent baseline after several attempts (handles kept changing)")
        # measured even with a baseline problem (ETS-M45-ETW50-NATIVE): the problem fails every census as 미검증, and
        # the run is still judged beside it (a leak is reported too); only no table at all leaves it unmeasured
        self.census0 = self.census()
        self.kinds = dict(self.census0["kinds"]) if self.census0 else {}

    # -- acquisition: one snapshot, a reference to each slot, then the same snapshot again with every slot the same
    def _acquire(self) -> bool:
        self._drop_refs()
        tab = self._snapshot()
        if tab is None:
            self.problems.append("handle table unavailable")
            return True
        refs, failed, slot_only = {}, [], {}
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
        errs = []
        for v, (k, _d, ref) in sorted(self.refs.items()):
            e = self._p.release(ref)
            with _REG_LOCK:
                _HELD.discard(ref)
            if e:
                errs.append(f"{k} {_fmt(v)}: reference {_fmt(ref)} close error {e}")
        self.refs = {}
        return errs

    # -- measurement
    def census(self, attempts: int = 6) -> dict | None:
        """This process's handles now, against this baseline: ``{"total", "kinds", "pipes", "handles": [[slot, kind,
        detail, "same"|"new"|"slot"|"unverified"]], "gone": [[slot, kind, detail]], "replaced_same_slot": [...], "unverified": [...],
        "how"}`` (the diagnostic references of every live Baseline excluded), or None when not measurable."""
        if self._p is None or self.closed:
            return None
        for _ in range(max(1, attempts)):
            tab = self._snapshot()
            if tab is None:
                return None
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
                    rows.append([_fmt(v), k, self._detail(k, d), "new"])
                    continue
                verdict = self._p.same(r[2], v)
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
                continue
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
            return {"total": len(rows), "kinds": kinds, "handles": sorted(rows), "gone": gone,
                    "replaced_same_slot": sorted(replaced), "slot_only": slot_only,
                    "unverified": unverified + list(self.problems),
                    "pipes": sorted(d for _v, k, d in tab if k == "pipe") if not WIN else [], "how": self.how}
        return None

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
        ``waits`` (optional, one per census): (baseline wait-lock slots, wait-lock slots at that census) from
        ``pair_wait_semaphores``: a new Semaphore that is exactly a pair queue's live wait lock now, or a gone
        baseline Semaphore that was the baseline's wait lock, is listed in ``self.renewed``, not a problem; the
        Semaphore count stays exact. Nothing else is exempted."""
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
            # a slot holding a pair queue's wait lock NOW holds exactly that live lock's Semaphore (read from the
            # lock itself); a baseline slot that held the baseline's wait lock and no longer refers to that object
            # is that lock ended. By object, not by slot: the new wait lock usually takes the old one's slot.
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
            for k in EXACT_KINDS:
                if c["kinds"].get(k, 0) != self.kinds.get(k, 0):
                    bad.append(f"iteration {i}: {k} {self.kinds.get(k, 0)} -> {c['kinds'].get(k, 0)}")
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
# Semaphore handle per wait, in place of the last one (usually in the very same slot). The pair's sender thread
# waits so, once a second, for as long as a warm worker runs. Measured with a warm worker running, that one
# Semaphore is therefore another kernel object at every measurement, without anything being left behind. It is not
# allowed for by a count: each such handle is identified exactly as the live wait lock of a pair queue, by reading
# that lock's own Semaphore handle (CPython 3.12, 64-bit Windows: lockobject.lock_lock -> NRMUTEX {PyMUTEX_T cs;
# PyCOND_T cv {HANDLE sem; ...}; ...}), a reading verified first against the real handle table
# (``lock_mapping_verified``); unverified -> nothing is identified and the gate fails as usual.
#
# Where ``sem`` lies in NRMUTEX depends on the runtime's build: with the emulated condition variable (the default,
# ``_PY_EMULATED_WIN_CV``) ``cs`` is a CRITICAL_SECTION (40 bytes on 64-bit Windows), otherwise an SRWLOCK (8 bytes;
# but then a lock owns no Semaphore at all). The first candidate that the verification confirms for three new locks
# at once is used; R13 up to 7557a19 assumed 8 and the Windows run found it unverified (the gate then failed).
_LOCK_MAP_OK: list = []
_SEM_OFFSETS = (40, 8)  # sizeof(CRITICAL_SECTION) on 64-bit Windows; sizeof(SRWLOCK)
_SEM_AT: list = []  # the verified offset of ``cv.sem`` in NRMUTEX (one entry once verified)


def _lock_semaphore_at(lock, offset: int) -> str | None:
    import ctypes

    try:
        p = ctypes.c_void_p.from_address(id(lock) + 16).value  # lockobject / rlockobject: after PyObject_HEAD
        if not p:
            return None
        h = ctypes.c_void_p.from_address(p + offset).value
        return f"0x{h:x}" if h else None
    except Exception:  # noqa: BLE001
        return None


def lock_semaphore(lock) -> str | None:
    """The slot value (``0x...``) of the Semaphore a live Python lock owns, or None when it cannot be read here (not
    Windows / CPython 3.12 / 64-bit, or the reading not verified by ``lock_mapping_verified``)."""
    if not WIN or sys.version_info[:2] != (3, 12):
        return None
    import ctypes

    if ctypes.sizeof(ctypes.c_void_p) != 8 or not lock_mapping_verified():
        return None
    return _lock_semaphore_at(lock, _SEM_AT[0])


def lock_mapping_verified() -> bool:
    """True only if reading a lock's Semaphore works here: for one candidate offset, three new locks add exactly the
    three Semaphore slots read from them, and dropping them removes exactly those (checked once per process)."""
    if _LOCK_MAP_OK:
        return _LOCK_MAP_OK[0]
    ok = False
    import ctypes

    if WIN and sys.version_info[:2] == (3, 12) and ctypes.sizeof(ctypes.c_void_p) == 8:
        from game.economy import forecast_pair as FP

        def sems():
            c = FP.handle_census()
            return None if c is None else {h[0] for h in c["handles"] if h[1] == "Semaphore"}

        for _ in range(5):
            before = sems()
            locks = [threading.Lock(), threading.Lock(), threading.RLock()]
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


def pair_wait_semaphores() -> set | None:
    """The Semaphore slots of the wait locks the pair's live generations' queues have right now (a thread waiting
    in ``outbox.get``); an empty set off Windows (a lock holds no descriptor) or with nobody waiting; None when they
    cannot be identified (the reading not verified, or a lock not readable): then nothing is identified."""
    if not WIN:
        return set()
    from game.economy import forecast_pair as FP

    with FP._REG_LOCK:
        gens = list(FP._OBJECTS["generations"])
    locks = []
    for g in gens:
        q = getattr(g, "outbox", None)
        for cond in (getattr(q, "not_empty", None), getattr(q, "not_full", None), getattr(q, "all_tasks_done", None)):
            if cond is not None:
                locks.extend(list(cond._waiters))
    if not locks:
        return set()
    out = {lock_semaphore(x) for x in locks}
    return None if None in out else out
