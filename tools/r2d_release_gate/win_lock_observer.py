"""R2D-WIN-OBSERVER-01: Windows NTFS lock and path continuity observer for the UD10 Extra contention trials.

Loaded by path (runpy) from gate_tests_ud10_extra.py on Windows only; the Linux strace/inotify observer is untouched.
Run as a separate process with --witness for the lock witness (see Witness).

Two independent observers, both fed by the kernel, neither needing administrator rights:

PathWatch  (replaces inotify)  ReadDirectoryChangesExW with ReadDirectoryNotifyExtendedInformation on the lock's
           directory: every name created, deleted or renamed in it, by any process and through any alias, with the
           file ID of the object. Live from a start sentinel to an end sentinel that must both be observed; a lost
           notification buffer (0 bytes / ERROR_NOTIFY_ENUM_DIR), a malformed record, a watcher error or a missing
           sentinel closes the observation as NOT_VERIFIED. Any record that names the lock (case folded) or carries
           the lock's file ID breaks continuity. The directory and every ancestor are pinned (handles without
           FILE_SHARE_DELETE) so they cannot be renamed or replaced during the trial, and are checked to be NTFS,
           free of reparse points and to keep their file ID and final path from start to end.

Witness    (replaces strace)   a separate process opens the lock file (identity checked) and queues a blocking
           exclusive LockFileEx on byte [0,1) while the holder owns it. NTFS grants a queued waiter at the first
           instant the range becomes free (unlock, handle close, process exit), so any transient gap in the holder's
           lock becomes a durable, time stamped grant. A grant before the official release, a request that is not
           queued (the range was free), a second grant, or a missing / abnormal witness report breaks continuity or
           closes as NOT_VERIFIED.

Never assumes an event that was not observed: every failure to observe raises AssertionError("NOT_VERIFIED: ...").
"""
import contextlib
import ctypes
import hashlib
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import uuid

if os.name != "nt":
    raise ImportError("win_lock_observer is Windows only")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
# Evidence clock shared with gate_tests_ud10_extra.event(): QueryPerformanceCounter, comparable across processes.
CLOCK = time.perf_counter_ns

GENERIC_READ = 0x80000000
FILE_LIST_DIRECTORY = 0x0001
FILE_READ_ATTRIBUTES = 0x0080
SYNCHRONIZE = 0x00100000
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
OPEN_EXISTING = 3
FLAG_BACKUP = 0x02000000
FLAG_OVERLAPPED = 0x40000000
FLAG_OPEN_REPARSE = 0x00200000
ATTR_REPARSE = 0x400
INVALID = ctypes.c_void_p(-1).value
ERROR_IO_PENDING = 997
ERROR_OPERATION_ABORTED = 995
ERROR_NOTIFY_ENUM_DIR = 1022
WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 0x102
NOTIFY_NAMES = 0x1 | 0x2  # FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_DIR_NAME
EXTENDED = 2  # ReadDirectoryNotifyExtendedInformation
ACTIONS = {1: "ADDED", 2: "REMOVED", 3: "MODIFIED", 4: "RENAMED_OLD", 5: "RENAMED_NEW"}
LOCKFILE_EXCLUSIVE = 0x2
FileAttributeTagInfo, FileIdInfo, FileCaseSensitiveInfo = 9, 18, 23


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


class FILE_ID_INFO(ctypes.Structure):
    _fields_ = [("VolumeSerialNumber", ctypes.c_ulonglong), ("FileId", ctypes.c_ubyte * 16)]


class FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


def _sig(name, res, *args):
    f = getattr(k32, name)
    f.restype, f.argtypes = res, list(args)
    return f


H, D, B, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
CreateFileW = _sig("CreateFileW", H, wintypes.LPCWSTR, D, D, P, D, D, H)
CloseHandle = _sig("CloseHandle", B, H)
CreateEventW = _sig("CreateEventW", H, P, B, B, wintypes.LPCWSTR)
ResetEvent = _sig("ResetEvent", B, H)
WaitForSingleObject = _sig("WaitForSingleObject", D, H, D)
GetOverlappedResult = _sig("GetOverlappedResult", B, H, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(D), B)
CancelIoEx = _sig("CancelIoEx", B, H, ctypes.POINTER(OVERLAPPED))
ReadDirectoryChangesExW = _sig("ReadDirectoryChangesExW", B, H, P, D, B, D, ctypes.POINTER(D),
                               ctypes.POINTER(OVERLAPPED), P, ctypes.c_int)
GetFileInformationByHandleEx = _sig("GetFileInformationByHandleEx", B, H, ctypes.c_int, P, D)
GetFinalPathNameByHandleW = _sig("GetFinalPathNameByHandleW", D, H, wintypes.LPWSTR, D, D)
GetLongPathNameW = _sig("GetLongPathNameW", D, wintypes.LPCWSTR, wintypes.LPWSTR, D)
GetVolumeInformationByHandleW = _sig("GetVolumeInformationByHandleW", B, H, wintypes.LPWSTR, D, ctypes.POINTER(D),
                                     ctypes.POINTER(D), ctypes.POINTER(D), wintypes.LPWSTR, D)
LockFileEx = _sig("LockFileEx", B, H, D, D, D, D, ctypes.POINTER(OVERLAPPED))
UnlockFileEx = _sig("UnlockFileEx", B, H, D, D, D, ctypes.POINTER(OVERLAPPED))


def not_verified(detail):
    return AssertionError(f"NOT_VERIFIED: {detail}")


def open_handle(path, access, share, flags=0):
    h = CreateFileW(str(path), access, share, None, OPEN_EXISTING, flags, None)
    if h in (None, INVALID):
        raise OSError(ctypes.get_last_error(), "CreateFileW failed", str(path))
    return h


def file_id(h):
    """[volume serial, 128-bit file id as int] from FileIdInfo (the identity Python 3.12 st_dev/st_ino report)."""
    info = FILE_ID_INFO()
    if not GetFileInformationByHandleEx(h, FileIdInfo, ctypes.byref(info), ctypes.sizeof(info)):
        raise not_verified(f"FileIdInfo failed {ctypes.get_last_error()}")
    ident = int.from_bytes(bytes(info.FileId), "little")
    if not ident:
        raise not_verified("file ID unavailable")
    return [info.VolumeSerialNumber, ident]


def attributes(h):
    info = FILE_ATTRIBUTE_TAG_INFO()
    if not GetFileInformationByHandleEx(h, FileAttributeTagInfo, ctypes.byref(info), ctypes.sizeof(info)):
        raise not_verified(f"FileAttributeTagInfo failed {ctypes.get_last_error()}")
    return info.FileAttributes, info.ReparseTag


def case_sensitive(h):
    flags = wintypes.ULONG()
    if not GetFileInformationByHandleEx(h, FileCaseSensitiveInfo, ctypes.byref(flags), ctypes.sizeof(flags)):
        return None
    return bool(flags.value & 1)


def final_path(h):
    buf = ctypes.create_unicode_buffer(32768)
    n = GetFinalPathNameByHandleW(h, buf, len(buf), 0)
    if not n or n >= len(buf):
        raise not_verified(f"final path unavailable {ctypes.get_last_error()}")
    return buf.value.removeprefix("\\\\?\\")


def long_path(p):
    buf = ctypes.create_unicode_buffer(32768)
    n = GetLongPathNameW(str(p), buf, len(buf))
    if not n or n >= len(buf):
        raise not_verified(f"long path unavailable {ctypes.get_last_error()}: {p}")
    return buf.value


def filesystem(h):
    name = ctypes.create_unicode_buffer(64)
    if not GetVolumeInformationByHandleW(h, None, 0, None, None, None, name, len(name)):
        raise not_verified(f"volume information unavailable {ctypes.get_last_error()}")
    return name.value


# ------------------------------------------------------------------------------------------------ path observer
def parse_batch(raw):
    """FILE_NOTIFY_EXTENDED_INFORMATION records of one completion; any malformed record is NOT_VERIFIED."""
    entries, offset = [], 0
    if not raw:
        raise not_verified("notification buffer overflow (0 bytes)")
    while True:
        if offset % 4 or offset + 84 > len(raw):
            raise not_verified(f"malformed notification record at {offset}")
        nxt, action = int.from_bytes(raw[offset:offset + 4], "little"), int.from_bytes(raw[offset + 4:offset + 8],
                                                                                        "little")
        fid = int.from_bytes(raw[offset + 64:offset + 72], "little", signed=False)
        parent = int.from_bytes(raw[offset + 72:offset + 80], "little", signed=False)
        size = int.from_bytes(raw[offset + 80:offset + 84], "little")
        end = offset + 84 + size
        if action not in ACTIONS or size % 2 or not size or end > len(raw) or (nxt and offset + nxt < end):
            raise not_verified(f"malformed notification record at {offset}")
        entries.append(dict(action=ACTIONS[action], name=raw[offset + 84:end].decode("utf-16-le"), file_id=fid,
                            parent_id=parent))
        if not nxt:
            if end > len(raw):
                raise not_verified("truncated notification batch")
            return entries
        offset += nxt


def chain_digest(prev, batch):
    body = batch.get("raw_hex", "") if "raw_hex" in batch else "error:" + str(batch.get("error"))
    return hashlib.sha256((prev + "|" + str(batch["seq"]) + "|" + body).encode()).hexdigest()


def check_batch_chain(batches, count, head):
    """Contiguous sequence numbers and an unbroken hash chain: a lost or altered batch is NOT_VERIFIED."""
    prev = ""
    if count != len(batches):
        raise not_verified(f"notification batches lost: recorded {count}, present {len(batches)}")
    for i, batch in enumerate(batches):
        if batch.get("seq") != i or batch.get("chain") != chain_digest(prev, batch):
            raise not_verified(f"notification batch {i} missing, reordered or altered")
        prev = batch["chain"]
    if prev != head:
        raise not_verified("notification batch chain head mismatch")


def verify_path_events(batches, lock_name, lock_id, sentinels):
    """batches: [{"raw_hex", "ns"} | {"error"}]. Raises on broken continuity or an incomplete observation."""
    start, end = sentinels
    entries = []
    for batch in batches:
        if "error" in batch:
            raise not_verified(f"directory watch error {batch['error']}")
        entries.extend(parse_batch(bytes.fromhex(batch["raw_hex"])))
    names = [(e["action"], e["name"]) for e in entries]
    if ("ADDED", start) not in names or ("REMOVED", end) not in names:
        raise not_verified("start or end sentinel not observed")
    first, last = names.index(("ADDED", start)), len(names) - 1 - names[::-1].index(("REMOVED", end))
    if first > last:
        raise not_verified("sentinels out of order")
    low64 = lock_id & 0xFFFFFFFFFFFFFFFF
    for e in entries:
        if e["name"].casefold() == lock_name.casefold() or e["file_id"] == low64:
            raise AssertionError(f"broken lock path continuity: {e['action']} {e['name']!r} id={e['file_id']:#x}")
    return entries


class PathWatch:
    """ReadDirectoryChangesExW journal of one directory, pinned with all its ancestors."""

    BUFFER = 64 * 1024
    slow_consumer_s = 0

    def __init__(self, directory, evidence):
        self.dir = Path(directory)
        self.evidence = evidence
        self.batches = []
        self.pins = []
        self.armed = threading.Event()
        self.stopping = threading.Event()
        self.seen = []
        self.seen_cv = threading.Condition()
        self.thread = None
        self.handle = None

    # pins: no FILE_SHARE_DELETE, so no ancestor can be renamed, deleted or replaced while we hold them
    def pin(self):
        target = Path(long_path(os.path.abspath(self.dir)))
        chain = [target, *target.parents]
        for p in reversed(chain):
            h = open_handle(p, FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES | SYNCHRONIZE, SHARE_READ | SHARE_WRITE,
                            FLAG_BACKUP | FLAG_OPEN_REPARSE)
            self.pins.append((str(p), h))
            attrs, tag = attributes(h)
            if attrs & ATTR_REPARSE:
                raise not_verified(f"reparse point {tag:#x} in the lock path: {p}")
        h = self.pins[-1][1]
        if filesystem(h) != "NTFS":
            raise not_verified(f"not NTFS: {filesystem(h)}")
        final = final_path(h)
        if os.path.normcase(final) != os.path.normcase(str(target)):
            raise not_verified(f"lock directory resolves elsewhere: {final} != {target}")
        return dict(path=str(target), final=final, file_id=file_id(h), case_sensitive=case_sensitive(h),
                    pinned=[p for p, _ in self.pins])

    def add(self, **batch):
        batch["seq"] = len(self.batches)
        batch["chain"] = chain_digest(self.batches[-1]["chain"] if self.batches else "", batch)
        self.batches.append(batch)

    def run(self):
        buf = ctypes.create_string_buffer(self.BUFFER)
        ov = OVERLAPPED()
        ov.hEvent = CreateEventW(None, True, False, None)
        got = D()
        try:
            while True:
                ResetEvent(ov.hEvent)
                if not ReadDirectoryChangesExW(self.handle, buf, self.BUFFER, False, NOTIFY_NAMES, None,
                                               ctypes.byref(ov), None, EXTENDED):
                    self.add(error=ctypes.get_last_error(), ns=CLOCK())
                    return
                self.armed.set()
                while WaitForSingleObject(ov.hEvent, 20) == WAIT_TIMEOUT:
                    if self.stopping.is_set():
                        CancelIoEx(self.handle, ctypes.byref(ov))
                        GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(got), True)
                        return
                if not GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(got), False):
                    err = ctypes.get_last_error()
                    self.add(error="overflow ERROR_NOTIFY_ENUM_DIR" if err == ERROR_NOTIFY_ENUM_DIR else err, ns=CLOCK())
                    return
                raw = buf.raw[:got.value]
                self.add(raw_hex=raw.hex(), ns=CLOCK())
                if self.slow_consumer_s:  # negative controls only: let the kernel buffer overflow
                    time.sleep(self.slow_consumer_s)
                if not raw:
                    return  # overflow: verify_path_events reports NOT_VERIFIED
                try:
                    names = [(e["action"], e["name"]) for e in parse_batch(raw)]
                except AssertionError:
                    return
                with self.seen_cv:
                    self.seen.extend(names)
                    self.seen_cv.notify_all()
        except BaseException as exc:  # never lose the reason the watch ended
            self.add(error=f"watcher crashed: {exc!r}", ns=CLOCK())
        finally:
            CloseHandle(ov.hEvent)
            self.armed.set()

    def sentinel(self, kind, timeout=10):
        name = f".winobs-{kind}-{uuid.uuid4().hex}"
        p = self.dir / name
        p.touch(exist_ok=False)
        p.unlink()
        end = time.monotonic() + timeout
        with self.seen_cv:
            while ("REMOVED", name) not in self.seen:
                if not self.thread.is_alive() or time.monotonic() >= end:
                    raise not_verified(f"{kind} sentinel not observed (watch start delay or loss)")
                self.seen_cv.wait(0.05)
        return name

    @contextlib.contextmanager
    def observe(self, lock_name, lock_id_ref):
        self.evidence.update(observer="ReadDirectoryChangesExW/extended", status="NOT_VERIFIED", name=lock_name)
        try:
            start_state = self.pin()
            self.evidence["start"] = start_state
            self.handle = open_handle(self.dir, FILE_LIST_DIRECTORY | SYNCHRONIZE, SHARE_READ | SHARE_WRITE | SHARE_DELETE,
                                      FLAG_BACKUP | FLAG_OVERLAPPED)
            self.thread = threading.Thread(target=self.run, name="winobs-path", daemon=True)
            self.thread.start()
            if not self.armed.wait(10) or not self.thread.is_alive():
                raise not_verified(f"directory watch did not start: {self.batches}")
            start = self.sentinel("start")
            yield self
            end = self.sentinel("end")
            pinned = self.pins[-1][1]
            end_state = dict(file_id=file_id(pinned), final=final_path(pinned))
            self.evidence["end"] = end_state
            if end_state["file_id"] != start_state["file_id"] or end_state["final"] != start_state["final"]:
                raise AssertionError(f"broken lock path continuity: directory identity changed {end_state}")
        finally:
            self.stopping.set()
            if self.thread is not None:
                self.thread.join(10)
                if self.thread.is_alive():
                    self.add(error="watcher did not stop")
            if self.handle not in (None, INVALID):
                CloseHandle(self.handle)
            for _, h in reversed(self.pins):
                CloseHandle(h)
            self.evidence["batches"] = self.batches
            self.evidence["batch_count"] = len(self.batches)
            self.evidence["chain"] = self.batches[-1]["chain"] if self.batches else ""
        lock_id = lock_id_ref()
        if lock_id is None:
            raise not_verified("lock file ID unknown")
        try:
            check_batch_chain(self.batches, self.evidence["batch_count"], self.evidence["chain"])
            entries = verify_path_events(self.batches, lock_name, lock_id, (start, end))
        except AssertionError as exc:
            self.evidence["reason"] = str(exc)
            raise
        self.evidence.update(status="verified", sentinels=[start, end], entries=len(entries))


# ------------------------------------------------------------------------------------------------ lock witness
def witness_main(lock, volume, ident):
    """Child process. Commands on stdin, one JSON line per event on stdout:
    Q queue a blocking exclusive lock on [0,1) (reply pending | free), S status, U unlock, X close and exit."""
    out_lock = threading.Lock()

    def say(event, **kw):
        with out_lock:
            print(json.dumps(dict(event=event, pid=os.getpid(), ns=CLOCK(), **kw)), flush=True)

    h = open_handle(lock, GENERIC_READ, SHARE_READ | SHARE_WRITE | SHARE_DELETE, FLAG_OVERLAPPED)
    actual = file_id(h)
    say("ready", file_id=actual)
    if actual != [volume, ident]:
        say("identity_mismatch", expected=[volume, ident])
        return 3
    state = dict(phase=0, granted=False, held=False)
    ov = OVERLAPPED()
    ov.hEvent = CreateEventW(None, True, False, None)

    def wait_grant(phase):
        got = D()
        WaitForSingleObject(ov.hEvent, 0xFFFFFFFF)
        ok = GetOverlappedResult(h, ctypes.byref(ov), ctypes.byref(got), False)
        ns = CLOCK()
        if ok:
            state.update(granted=True, held=True)
            say("granted", phase=phase, grant_ns=ns)
        else:
            say("wait_failed", phase=phase, error=ctypes.get_last_error())

    for line in sys.stdin.buffer:
        cmd = line.strip()
        if cmd == b"Q":
            state["phase"] += 1
            state["granted"] = False
            ResetEvent(ov.hEvent)
            ov.Offset = ov.OffsetHigh = 0
            if LockFileEx(h, LOCKFILE_EXCLUSIVE, 0, 1, 0, ctypes.byref(ov)):
                state.update(granted=True, held=True)
                say("free", phase=state["phase"])  # the range was not held when the witness queued
            elif ctypes.get_last_error() == ERROR_IO_PENDING:
                say("pending", phase=state["phase"])
                threading.Thread(target=wait_grant, args=(state["phase"],), daemon=True).start()
            else:
                say("lock_error", phase=state["phase"], error=ctypes.get_last_error())
        elif cmd == b"S":
            say("status", phase=state["phase"], granted=state["granted"])
        elif cmd == b"U":
            unlock = OVERLAPPED()
            ok = state["held"] and UnlockFileEx(h, 0, 1, 0, ctypes.byref(unlock))
            state["held"] = False
            say("unlocked" if ok else "unlock_error", phase=state["phase"], error=0 if ok else ctypes.get_last_error())
        elif cmd == b"X":
            break
    CloseHandle(h)
    say("closed")
    return 0


class Witness:
    """Parent side of the lock witness process."""

    def __init__(self, evidence, script=None):
        self.lock = None
        self.evidence = evidence
        self.script = script or __file__
        self.proc = None
        self.lines = []
        self.cv = threading.Condition()
        self.marks = {}

    def _reader(self):
        for raw in self.proc.stdout:
            try:
                item = json.loads(raw)
            except ValueError:
                item = dict(event="garbage", raw=raw.decode("utf-8", "replace"))
            with self.cv:
                self.lines.append(item)
                self.cv.notify_all()
        with self.cv:
            self.lines.append(dict(event="eof", ns=CLOCK()))
            self.cv.notify_all()

    def _expect(self, events, timeout=10, since=0):
        end = time.monotonic() + timeout
        with self.cv:
            while True:
                for item in self.lines[since:]:
                    if item["event"] in events:
                        return item
                    if item["event"] in ("eof", "garbage", "identity_mismatch", "lock_error", "wait_failed",
                                         "unlock_error"):
                        raise not_verified(f"witness failed: {item}")
                if time.monotonic() >= end:
                    raise not_verified(f"witness silent waiting for {events}: {self.lines[since:]}")
                self.cv.wait(0.05)

    def _send(self, cmd):
        try:
            self.proc.stdin.write(cmd + b"\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise not_verified(f"witness unreachable: {exc}") from exc

    def start(self, lock, ident):
        self.lock = Path(lock)
        cmd =[sys.executable, "-IB", str(self.script), "--witness", str(self.lock), str(ident[0]), str(ident[1])]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self._reader, daemon=True).start()
        ready = self._expect({"ready"})
        self.evidence.update(witness_pid=self.proc.pid, witness_cmd=cmd, file_id=ready["file_id"])
        if ready["file_id"] != [int(ident[0]), int(ident[1])] or ready.get("pid") != self.proc.pid:
            raise not_verified(f"witness opened another file: {ready['file_id']} != {ident}")

    def arm(self, phase):
        """The holder (phase 1: test process, phase 2: verifier) must own [0,1): the request has to be queued."""
        mark = len(self.lines)
        self._send(b"Q")
        reply = self._expect({"pending", "free"}, since=mark)
        self.marks[f"armed{phase}"] = reply
        if reply["event"] != "pending":
            raise AssertionError(f"broken lock continuity: lock range free when witness armed (phase {phase})")

    def before_release(self):
        """Immediately before the official release the witness must still be waiting."""
        mark = len(self.lines)
        self._send(b"S")
        status = self._expect({"status"}, since=mark)
        self.marks["status_before_release"] = status
        if status["granted"] or any(i["event"] == "granted" for i in self.lines):
            raise AssertionError("broken lock continuity: witness acquired before the official release")
        self.marks["releasing_ns"] = CLOCK()

    def granted(self, phase, timeout=10):
        end = time.monotonic() + timeout
        with self.cv:
            while True:
                hits = [i for i in self.lines if i["event"] == "granted" and i["phase"] == phase]
                if hits:
                    return hits[0]
                failure = [i for i in self.lines if i["event"] in ("eof", "wait_failed", "garbage")]
                if failure or time.monotonic() >= end:
                    raise not_verified(f"witness grant {phase} not observed: {failure or self.lines[-3:]}")
                self.cv.wait(0.05)

    def release_witness(self, phase):
        grant = self.granted(phase)
        mark = len(self.lines)
        self._send(b"U")
        self.marks[f"unlocked{phase}"] = self._expect({"unlocked"}, since=mark)
        return grant

    def close(self):
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None:
                try:
                    self._send(b"X")
                    self._expect({"closed"}, timeout=10)
                    self.proc.stdin.close()
                    self.proc.wait(10)
                except AssertionError as exc:  # recorded; verify_witness then fails on the report
                    self.marks["close_error"] = str(exc)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            err = self.proc.stderr.read().decode("utf-8", "replace")
            self.evidence.update(witness_rc=self.proc.returncode, witness_stderr=err, witness_lines=self.lines,
                                 witness_marks=self.marks)


def verify_witness(evidence, holder_events, child_events):
    """Lock continuity from the witness report: two queued requests, each granted only after the official unlock."""
    def require(cond, detail):
        if not cond:
            raise AssertionError(f"broken lock continuity or NOT_VERIFIED: {detail}")

    lines = evidence.get("witness_lines", [])
    marks = evidence.get("witness_marks", {})
    require(evidence.get("witness_rc") == 0 and not evidence.get("witness_stderr"), "witness exit")
    events = [i["event"] for i in lines]
    require(events == ["ready", "pending", "status", "granted", "unlocked", "pending", "granted", "unlocked",
                       "closed", "eof"], events)  # eof: the reader saw the witness's stdout end
    grants = [i for i in lines if i["event"] == "granted"]
    require([g["phase"] for g in grants] == [1, 2], grants)
    require(not marks["status_before_release"]["granted"], marks)
    releasing = marks["releasing_ns"]
    held = [e for e in holder_events if e["action"] == "held"]
    require(len(held) == 1 and held[0]["ns"] <= marks["armed1"]["ns"], "witness armed after the hold began")
    first_attempt = next(e for e in child_events if e["action"] == "attempt")
    require(marks["armed1"]["ns"] <= first_attempt["ns"], "witness armed before the verifier started")
    require(grants[0]["grant_ns"] >= releasing, "phase 1 grant precedes the official release")
    acquired = [e for e in child_events if e["action"] == "acquired"]
    unlock = [e for e in child_events if e["action"] == "unlock"]
    require(len(acquired) == 1 and len(unlock) == 1, child_events)
    require(marks["unlocked1"]["ns"] <= acquired[0]["ns"], "verifier acquired while the witness held the range")
    require(acquired[0]["ns"] <= marks["armed2"]["ns"] <= unlock[0]["ns"], "phase 2 witness outside the hold")
    require(grants[1]["grant_ns"] >= unlock[0]["ns"], "phase 2 grant precedes the verifier's unlock")
    pid = evidence["witness_pid"]
    require(all(i.get("pid") == pid for i in lines if i["event"] != "eof"), "witness pid")


def reverify(out):
    """Independent consumer check: recompute both observer verdicts of the 11c/11d trials from the raw evidence in
    OUT/<test>.json (directory notification bytes, witness lines, harness events). Never trusts a stored 'verified'."""
    verdicts = {}
    for name in ("test_alias_added_while_waiting", "test_contention_clean"):
        records = json.loads((Path(out) / f"{name}.json").read_text(encoding="utf-8"))
        trials = [r for r in records if "events" in r and "path_watch" in r and "kernel_watch" in r]
        if len(trials) != 1:
            raise not_verified(f"{name}: expected one trial record, found {len(trials)}")
        t = trials[0]
        pw, kw = t["path_watch"], t["kernel_watch"]
        if t["code"] != (7 if name == "test_alias_added_while_waiting" else 0) or not t["reaped"] or not t["unchanged"]:
            raise AssertionError(f"{name}: trial outcome {t['code']} reaped={t['reaped']} unchanged={t['unchanged']}")
        check_batch_chain(pw["batches"], pw["batch_count"], pw["chain"])
        entries = verify_path_events(pw["batches"], pw["name"], pw["lock_file_id"][1], pw["sentinels"])
        if pw["lock_file_id"] != kw["file_id"]:
            raise AssertionError(f"{name}: path and witness observed different lock files")
        holder = [e for e in t["events"] if e["pid"] == t["holder_pid"]]
        child = [e for e in t["events"] if e["pid"] == t["verifier_pid"]]
        if len(holder) + len(child) != len(t["events"]):
            raise AssertionError(f"{name}: events from an unknown process")
        verify_witness(kw, holder, child)
        verdicts[name] = dict(path_entries=len(entries), witness_pid=kw["witness_pid"], verifier_pid=t["verifier_pid"],
                              holder_pid=t["holder_pid"], file_id=kw["file_id"])
    return verdicts


if __name__ == "__main__":
    if sys.argv[1:2] == ["--witness"]:
        sys.exit(witness_main(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])))
    if sys.argv[1:2] == ["--reverify"]:
        print(json.dumps(reverify(sys.argv[2]), indent=1))
        sys.exit(0)
    raise SystemExit("usage: win_lock_observer.py --witness LOCK VOLUME FILEID | --reverify OUT")
