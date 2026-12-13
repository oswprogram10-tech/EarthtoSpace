"""Run python -IB gate_tests_ud10_extra.py PKG [NEW_EVIDENCE_DIR] against a prepared gate package.

Negative control (expect two assertion failures, no contention):
  python -IB gate_tests_ud10_extra.py --after-release PKG NEW_EVIDENCE_DIR Extra.test_alias_added_while_waiting Extra.test_contention_clean

UD10-05 B (approved 2026-12-13): extra verify counterexamples that the 16 tests of gate_tests_ud10.py and the
R2D-AUDIT-14/15 probes do not cover. Selected in R2D-UD10-05-COUNTEREXAMPLE-SELECTION.md from the separate Claude
UD10-05 suite (gate_tests_ud10_05.py at c8cd1a5dc0821da9bcc2e6e47cb3f5f2e6785d86, branch
r2d-ud10-05-verify-b-claude); the source case of every test is named in its docstring.

Only contract facts are asserted, never the wording of one implementation:
  - the exit code;
  - V-COLLISION / V-IDENTITY printed where the approved contract requires the code;
  - no "approval APPROVED" when verify fails, no V-COLLISION when only identity is unknown;
  - nothing under ROOT changed: every path's file type and permission bits, device, file id, size and content
    (symbolic links: target) before and after verify.
A fault that is injected must be shown to have been reached; a real permission denial that does not take effect
(POSIX root) skips the test (LIMITED), it is never counted as a pass.
"""
import contextlib
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

LABEL = "F-111-R1-G2"
# Evidence clock. Windows: QueryPerformanceCounter (system-wide, ~100 ns); Python 3.12 monotonic_ns() there is
# GetTickCount64 (~15.6 ms), whose ties reorder cross-process events (R2D-WIN-OBSERVER-01). Linux: unchanged.
CLOCK = time.perf_counter_ns if os.name == "nt" else time.monotonic_ns
LOWER = LABEL.lower()

def identity(fd):
    st = os.fstat(fd)
    if not st.st_ino:
        raise RuntimeError("lock file ID unavailable")
    return [st.st_dev, st.st_ino]


def event(action, fd, **details):
    return dict(action=action, pid=os.getpid(), file_id=identity(fd), ns=CLOCK(), **details)


def observe(trace):
    """Child only. Forward the actual native call, including its original exception."""
    if os.name == "nt":
        import msvcrt as api
        name, acquire, unlock = "locking", api.LK_NBLCK, api.LK_UNLCK
    else:
        import fcntl as api
        name, acquire, unlock = "flock", api.LOCK_EX | api.LOCK_NB, api.LOCK_UN
    native = getattr(api, name)

    def record(item):
        with trace.open("a", encoding="utf-8") as stream:
            print(json.dumps(item), file=stream)

    def observed(fd, op, *args):
        if op not in (acquire, unlock):
            raise AssertionError("unexpected lock operation")
        if os.name == "nt" and (args != (1,) or os.lseek(fd, 0, os.SEEK_CUR) != 0):
            raise AssertionError("expected byte [0,1)")
        record(event("attempt" if op == acquire else "unlock", fd, api=name, op=op, args=args))
        try:
            result = native(fd, op, *args)
        except OSError as exc:
            record(event("denied", fd, errno=exc.errno, winerror=getattr(exc, "winerror", None)))
            # Publish only after closing the trace. Let the parent finish unlocking
            # before returning the real error to the gate's retry loop.
            trace.with_suffix(".ready").touch()
            if sys.stdin.buffer.read(1) != b"R":
                raise AssertionError("holder did not confirm release") from exc
            raise
        record(event("acquired" if op == acquire else "released", fd))
        if os.name == "nt" and op == acquire:
            # Windows observer: hold here until the lock witness is queued behind this hold.
            trace.with_suffix(".acquired").touch()
            if sys.stdin.buffer.read(1) != b"W":
                raise AssertionError("NOT_VERIFIED: lock witness not armed")
        return result

    with patch.object(api, name, observed):
        runpy.run_path(sys.argv[0], run_name="__main__")


def norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def called_from(name):
    f = sys._getframe(2)
    while f is not None:
        if f.f_code.co_name == name:
            return True
        f = f.f_back
    return False


class Deny:
    """A real listing denial of one directory (POSIX mode 0311, Windows ACL deny RD), proven before use."""

    def __init__(self, path):
        self.path = Path(path)
        self.user = self.mode = None
        self.established = False

    def __enter__(self):
        if os.name == "nt":
            self.user = os.environ.get("USERNAME") or subprocess.check_output(["whoami"], text=True).strip()
            p = subprocess.run(["icacls", str(self.path), "/deny", f"{self.user}:(RD)"], capture_output=True,
                               text=True, errors="replace")
            if p.returncode:
                raise RuntimeError(f"icacls deny failed: {p.stdout} {p.stderr}")
        else:
            self.mode = stat.S_IMODE(self.path.lstat().st_mode)
            self.path.chmod(0o311)
        try:
            os.listdir(self.path)
        except PermissionError:
            self.established = True
        return self

    def __exit__(self, *exc):
        if os.name == "nt":
            subprocess.run(["icacls", str(self.path), "/remove:d", self.user], capture_output=True, text=True,
                           errors="replace")
        else:
            self.path.chmod(self.mode)
        return False


def verify_path_events(raw, watch, name):
    """IN_IGNORED from our explicit removal must terminate the queue."""
    import struct
    header = struct.Struct("=iIII")
    offset = 0
    while offset + header.size <= len(raw):
        wd, mask, cookie, size = header.unpack_from(raw, offset)
        offset += header.size
        if wd != watch or offset + size > len(raw):
            break  # includes IN_Q_OVERFLOW (wd == -1)
        if mask == 0x8000 and not size and not cookie and offset == len(raw):
            return
        entry = raw[offset:offset + size]
        offset += size
        if (not entry.endswith(b"\0") or not entry[0] or b"\0" in entry.rstrip(b"\0")
                or (mask & ~0x40000000) not in (
                0x40, 0x80, 0x100, 0x200)):
            break  # directory moved/deleted, unmount or unknown record
        if entry.rstrip(b"\0") == name:
            raise AssertionError(f"broken lock path continuity: mask={mask:#x}")
    raise AssertionError("NOT_VERIFIED: incomplete or invalid directory watch")


_WINOBS = {}


def winobs():
    """R2D-WIN-OBSERVER-01 (Windows only): ReadDirectoryChangesExW path journal and LockFileEx witness."""
    if not _WINOBS:
        _WINOBS.update(runpy.run_path(str(Path(__file__).with_name("win_lock_observer.py"))))
    return _WINOBS


@contextlib.contextmanager
def observe_path(lock, evidence):
    """Bracket open through close, including mutations inside the mkdir call."""
    if os.name == "nt":
        ident = []
        watch = winobs()["PathWatch"](lock.parent, evidence)
        with watch.observe(lock.name, lambda: ident[0] if ident else None):
            st = lock.lstat()
            ident.append(st.st_ino)
            evidence["lock_file_id"] = [st.st_dev, st.st_ino]
            yield
        return
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)

    def checked(result):
        if result < 0:
            raise OSError(ctypes.get_errno(), "NOT_VERIFIED: inotify failed")
        return result

    queue = checked(libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC))
    try:
        # MOVED_FROM/TO, CREATE, DELETE, DELETE_SELF, MOVE_SELF, ONLYDIR, DONT_FOLLOW
        mask = 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800 | 0x01000000 | 0x02000000
        watch = checked(libc.inotify_add_watch(queue, os.fsencode(lock.parent), mask))
        evidence.update(watch=watch, mask=mask, name=lock.name)
        yield
        checked(libc.inotify_rm_watch(queue, watch))
        raw = bytearray()
        while True:
            try:
                chunk = os.read(queue, 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            raw.extend(chunk)
        evidence["raw_hex"] = raw.hex()
        try:
            verify_path_events(raw, watch, os.fsencode(lock.name))
        except AssertionError as exc:
            evidence["reason"] = str(exc)
            raise
        evidence["status"] = "verified"
    finally:
        os.close(queue)


@contextlib.contextmanager
def observe_kernel(prefix, evidence=None):
    """Attach before open. Separate PID logs avoid interleaved unfinished calls."""
    if os.name == "nt":
        witness = winobs()["Witness"](evidence if evidence is not None else {})
        try:
            yield witness
            if "armed2" in witness.marks:
                witness.release_witness(2)
        finally:
            witness.close()
        return
    if sys.platform != "linux":
        raise AssertionError("NOT_VERIFIED: Linux syscall observer required")
    import signal
    calls = ("flock,close,close_range,dup,dup2,dup3,fcntl,mkdir,mkdirat,"
             "openat,fstat,newfstatat,io_uring_setup,io_uring_enter,unshare")
    pid = os.getpid()
    if len(list(Path("/proc/self/task").iterdir())) != 1:
        raise AssertionError("NOT_VERIFIED: expected a single holder thread")
    cmd = ["strace", "-ff", "-ttt", "-yy", "-v", "-s", "4096", "-e", calls,
           "-o", str(prefix), "-p", str(pid)]
    with subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True,
                          env=dict(os.environ, LC_ALL="C")) as tracer:
        try:
            end = time.monotonic() + 5
            while True:
                status = Path("/proc/self/status").read_text().splitlines()
                if f"TracerPid:\t{tracer.pid}" in status:
                    break
                if tracer.poll() is not None or time.monotonic() >= end:
                    raise AssertionError("NOT_VERIFIED: strace attach failed")
                time.sleep(.01)
            yield
        finally:
            tracer.send_signal(signal.SIGINT)
            try:
                diagnostics = tracer.communicate(timeout=5)[1]
            except subprocess.TimeoutExpired:
                tracer.kill()
                tracer.wait()
                raise
            prefix.with_suffix(".observer").write_text(diagnostics)
        if tracer.returncode != -signal.SIGINT:
            raise AssertionError(f"NOT_VERIFIED: unexpected tracer exit {tracer.returncode}")


def verify_kernel(prefix, lock, file_id, fd, child, alias):
    """Require the entire native protocol, rejecting even transient extra locks."""
    import re

    def require(condition, detail):
        if not condition:
            raise AssertionError(f"broken lock continuity or NOT_VERIFIED: {detail}")

    def path(pid):
        return Path(f"{prefix}.{pid}")

    parent = os.getpid()
    files = set(prefix.parent.glob(prefix.name + ".*"))
    require(files == {path(parent), path(child)}, files)
    diagnostics = prefix.with_suffix(".observer").read_text().splitlines()
    require(diagnostics == [f"strace: Process {parent} attached",
                            f"strace: Process {child} attached",
                            f"strace: Process {parent} detached"], diagnostics)
    dev, ino = file_id
    identity_pattern = re.compile(r"st_dev=makedev\((\w+), (\w+)\), st_ino=(\d+),")
    sequence = []
    for pid in (parent, child):
        records = path(pid).read_text().splitlines()
        locks = []
        identities = {}
        for index, line in enumerate(records):
            stamp, call = line.split(maxsplit=1)
            require("unfinished ..." not in call and "resumed>" not in call, line)
            require("syscall_" not in call and "runs in " not in call, line)
            if call.startswith(("fstat(", "newfstatat(")):
                ident = identity_pattern.search(call)
                target = call.split("(", 1)[1].split(",", 1)[0]
                if ident and target.endswith(f"<{lock}>") and call.endswith("= 0"):
                    major, minor, inode = (int(n, 0) for n in ident.groups())
                    identities[target] = [
                        os.makedev(major, minor), inode]
            if call.startswith("close("):
                identities.pop(call[6:].split(")", 1)[0], None)
            if call.startswith("flock("):
                if not locks:
                    start = index
                target, operation = call[6:].split(", ", 1)
                locks.append((target, operation, identities.get(target)))
                sequence.append((float(stamp), pid, operation))

            if pid == parent and call.startswith(("mkdir(", "mkdirat(")):
                require(alias is not None and
                        re.fullmatch(r'mkdir\("' + re.escape(str(alias)) + r'", 0[0-7]+\)\s+= 0', call), line)
                sequence.append((float(stamp), parent, "alias"))
        require(bool(locks), pid)
        target = locks[0][0]
        require(target.endswith(f"<{lock}>"), target)
        if pid == parent:
            require(target == f"{fd}<{lock}>", target)
        acquire = "LOCK_EX|LOCK_NB) = 0"
        release = "LOCK_UN) = 0"
        denied = "LOCK_EX|LOCK_NB) = -1 EAGAIN (Resource temporarily unavailable)"
        operations = [acquire, release] if pid == parent else [denied, acquire, release]
        require(locks == [(target, op, file_id) for op in operations], locks)
        if pid == parent:
            # Require explicit close after unlock and reject implicit replacements.
            closes = [line for line in records[start:]
                      if line.split(maxsplit=1)[1].startswith((f"close({fd}<", f"close({fd})"))]
            require(len(closes) == 1 and f"close({target})" in closes[0]
                    and float(closes[0].split()[0]) > sequence[-1][0], closes)
            for line in records:
                call = line.split(maxsplit=1)[1]
                require(not call.startswith(("dup(", "dup2(", "dup3(", "close_range(",
                                             "io_uring_", "unshare(", f"fcntl({target}, F_DUP")), line)
        else:
            require(records[-1].endswith(f"+++ exited with {7 if alias else 0} +++"), records[-1])
    expected = [(parent, acquire), (child, denied)]
    if alias is not None:
        expected.append((parent, "alias"))
    expected.extend([(parent, release), (child, acquire), (child, release)])
    require(len(set(t for t, _, _ in sequence)) == len(sequence), sequence)
    require([(pid, op) for _, pid, op in sorted(sequence)] == expected, sequence)


class Extra(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.release = self.root / "releases" / LABEL
        shutil.copytree(PKG / "release" / "releases" / LABEL, self.release)
        self.stage = self.root / ".staging"
        self.diag = self.root / "diagnostics"
        self.stage.mkdir()
        self.diag.mkdir()
        (self.root / ".gate.lock").touch()
        self.work = Path(temp.name)
        self.policy = PKG / "RELEASE_POLICY.json"
        self.gate_path = PKG / "scripts/release_gate_v2.py"
        self.gate = runpy.run_path(str(self.gate_path))["main"].__globals__
        self.calls = []

    # --------------------------------------------------------------- evidence
    def snapshot(self):
        """Every path under ROOT: file type and permission bits, device, file id, size, content (X-1)."""
        state = {}

        def visit(p):
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                value = os.readlink(p)
            elif stat.S_ISREG(st.st_mode):
                value = hashlib.sha256(p.read_bytes()).hexdigest()
            else:
                value = None
            state[p.relative_to(self.root).as_posix() or "."] = [
                stat.filemode(st.st_mode), st.st_dev, st.st_ino, st.st_size if stat.S_ISREG(st.st_mode) else None,
                value]
            if stat.S_ISDIR(st.st_mode):
                for q in sorted(p.iterdir()):
                    visit(q)
        visit(self.root)
        return state

    def args(self, label=LABEL, timeout="0.1"):
        return ["verify", "--root", str(self.root), "--label", label, "--policy", str(self.policy),
                "--lock-timeout", timeout]

    def save(self, **record):
        self.calls.append(record)
        if OUT:
            (OUT / (self._testMethodName + ".json")).write_text(json.dumps(self.calls, indent=1), encoding="utf-8")

    def check(self, code, actual, msg, require=(), forbid=()):
        self.assertEqual(actual, code, msg)
        for word in require:
            self.assertIn(word, msg)
        for word in forbid:
            self.assertNotIn(word, msg)
        if code:
            self.assertNotIn("approval APPROVED", msg)
        if "V-IDENTITY" in require and "V-COLLISION" not in require:
            self.assertNotIn("V-COLLISION", msg)

    def verify(self, code, require=(), forbid=(), injection=None):
        """verify in this process (fresh gate globals) under an optional injection; ROOT must not change."""
        before = self.snapshot()
        out = io.StringIO()
        with patch.object(sys, "argv", ["gate"] + self.args()), contextlib.redirect_stdout(out), \
                (injection or contextlib.nullcontext()):
            actual = self.gate["main"]()
        after = self.snapshot()
        msg = out.getvalue()
        self.save(args=self.args(), code=actual, stdout=msg, unchanged=before == after)
        self.assertEqual(before, after)
        self.check(code, actual, msg, require, forbid)
        return msg

    def lstat_fault(self, target):
        """lstat of one path fails inside the gate's collision check only (also for an absent path); records hits."""
        real, want, hits = os.lstat, norm(target), []

        def probe(p, *a, **k):
            if norm(p) == want and called_from("label_collisions"):
                hits.append(str(p))
                raise PermissionError(13, "injected", str(p))
            return real(p, *a, **k)
        return patch.object(os, "lstat", probe), hits

    # ----------------------------------------------------------- HIGH (new conditions)
    def test_alias_identity_unknown(self):
        """U05-05d: a name-equal alias whose identity cannot be read still confirms the collision."""
        alias = self.stage / (LOWER + ".run")
        alias.mkdir()
        fault, hits = self.lstat_fault(alias)
        self.verify(7, ["V-COLLISION"], injection=fault)
        self.assertTrue(hits, "the injected lstat failure was not reached")

    def test_requested_spelling_unexaminable(self):
        """U05-05e: the requested spelling is not listed in a non-empty namespace and cannot be examined."""
        (self.diag / "ZZ-OTHER").mkdir()
        fault, hits = self.lstat_fault(self.diag / LABEL)
        self.verify(7, ["V-IDENTITY"], injection=fault)
        self.assertTrue(hits, "the injected lstat failure was not reached")

    def test_same_spelling_staging(self):
        """U05-09b: a leftover staging entry of the same spelling is not an alias."""
        (self.stage / (LABEL + ".cccccccccccc")).mkdir()
        self.verify(0, ["approval APPROVED"])

    def test_same_spelling_diagnostics(self):
        """U05-09c: a diagnostics folder of the same spelling is not an alias."""
        (self.diag / LABEL).mkdir()
        self.verify(0, ["approval APPROVED"])

    # ----------------------------------------------------- MEDIUM (other platform / real faults)
    def test_unrelated_hard_link(self):
        """U05-03b: two unrelated names that are one file do not hold a clean label."""
        (self.diag / "AA-ONE").write_bytes(b"x")
        os.link(self.diag / "AA-ONE", self.diag / "AA-TWO")
        self.assertTrue((self.diag / "AA-ONE").samefile(self.diag / "AA-TWO"))
        self.verify(0, ["approval APPROVED"])

    def denied(self, target, code, require):
        before = self.snapshot()
        with Deny(target) as d:
            if not d.established:
                self.skipTest("LIMITED: the denial did not take effect (POSIX root user)")
            mode_before = stat.filemode(target.lstat().st_mode)
            out = io.StringIO()
            with patch.object(sys, "argv", ["gate"] + self.args()), contextlib.redirect_stdout(out):
                actual = self.gate["main"]()
            mode_after = stat.filemode(target.lstat().st_mode)
        after = self.snapshot()
        msg = out.getvalue()
        self.save(args=self.args(), denied=target.relative_to(self.root).as_posix() or ".",
                  method="ACL deny RD" if os.name == "nt" else "mode 0311", code=actual, stdout=msg,
                  unchanged=before == after, mode_while_denied=[mode_before, mode_after])
        self.assertEqual(mode_before, mode_after)
        self.assertEqual(before, after)
        self.check(code, actual, msg, require)

    def test_listing_denied_real(self):
        """U05-06-*-denied: a namespace that cannot really be listed hides other spellings: V-IDENTITY."""
        for name in ("releases", "diagnostics", ".staging"):
            with self.subTest(namespace=name):
                self.denied(self.root / name, 7, ["V-IDENTITY"])

    def test_root_listing_denied_real(self):
        """U05-07b: only ROOT cannot really be listed, the subfolders are reachable: the release verifies."""
        self.denied(self.root, 0, ["approval APPROVED", "NOTE cannot enumerate ROOT"])

    after_release = False  # Negative control changes scheduling only.

    def waited(self, alias):
        before = self.snapshot()
        trace = self.work / "verify.jsonl"
        args = self.args(timeout="60")
        cmd = [sys.executable, "-IB", str(Path(__file__).resolve()), "--observe", str(trace),
               str(self.gate_path), *args]
        lock = self.root / ".gate.lock"
        events = []
        path_watch = {"status": "NOT_VERIFIED"}
        kernel_watch = {"status": "NOT_VERIFIED"}
        kernel = None  # Windows: lock witness (R2D-WIN-OBSERVER-01); Linux: strace attached by observe_kernel
        expected = before.copy()
        added = None
        first = None
        msg = err = ""
        child = None

        def read_trace():
            if not trace.exists():
                return []
            return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]

        def release():
            if os.name == "nt":
                import msvcrt
                if kernel is not None:
                    kernel.before_release()
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
            if os.name == "nt":
                events.append(event("holder_released", fd))

        def check_holder():
            st = lock.lstat()
            self.assertEqual([st.st_dev, st.st_ino], file_id)
            self.assertEqual(identity(fd), file_id)
            if sys.platform.startswith("linux"):
                # Check this open description, not just contention on the path.
                info = Path(f"/proc/self/fdinfo/{fd}").read_text()
                locks = [line.split() for line in info.splitlines() if line.startswith("lock:")]
                owner = ["FLOCK", "ADVISORY", "WRITE", str(os.getpid())]
                if len(locks) != 1 or locks[0][2:6] != owner:
                    events.append(event("holder_lost", fd, locks=locks))
                else:
                    major, minor, ino = locks[0][6].split(":")
                    self.assertEqual([os.makedev(int(major, 16), int(minor, 16)), int(ino)], file_id)

        def tracked_flock(target, operation):
            result = native(target, operation)
            if target == fd:
                action = "holder_released" if operation == fcntl.LOCK_UN else "holder_changed"
                events.append(event(action, fd))
            return result

        prefix = (OUT or self.work) / (f"{self._testMethodName}.{self.work.name}.trace")
        try:
            with (observe_kernel(prefix, kernel_watch) as kernel, observe_path(lock, path_watch),
                  lock.open("r+b", buffering=0) as holder, contextlib.ExitStack() as hooks):
                fd = holder.fileno()
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    native = fcntl.flock
                    hooks.enter_context(patch.object(fcntl, "flock", tracked_flock))
                events.append(event("held", fd))
                file_id = before[".gate.lock"][1:3]
                self.assertEqual(identity(fd), file_id)
                if kernel is not None:
                    kernel.start(lock, file_id)
                    kernel.arm(1)
                if self.after_release:
                    release()
                child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                ready = trace.with_suffix(".ready")
                end = time.monotonic() + 30
                acquired = trace.with_suffix(".acquired")
                while not ready.exists() and child.poll() is None and not acquired.exists():
                    if time.monotonic() >= end:
                        self.fail("timeout waiting for native lock contention")
                    time.sleep(0.01)
                if ready.exists():
                    first = read_trace()
                    self.assertEqual([e["action"] for e in first], ["attempt", "denied"])
                    self.assertTrue(all(e["pid"] == child.pid and e["file_id"] == file_id for e in first))
                    busy = (errno.EACCES, errno.EAGAIN, errno.EDEADLK) if os.name == "nt" else (
                        errno.EAGAIN, errno.EWOULDBLOCK)
                    self.assertIn(first[-1]["errno"], busy)
                    check_holder()
                    self.assertIsNone(child.poll())
                    if alias is not None:
                        self.assertFalse(os.path.lexists(alias), "pre-existing alias")
                        alias.mkdir()
                        added = alias.relative_to(self.root).as_posix()
                        self.assertNotIn(added, before)
                        st = alias.lstat()
                        expected[added] = [stat.filemode(st.st_mode), st.st_dev, st.st_ino, None, None]
                        events.append(event("alias_created", fd))
                    check_holder()
                    release()
                    if kernel is not None:
                        kernel.release_witness(1)
                if kernel is not None and first:
                    child.stdin.write(b"R")
                    child.stdin.flush()
                    end = time.monotonic() + 30
                    while not acquired.exists():
                        if child.poll() is not None or time.monotonic() >= end:
                            self.fail("verifier did not acquire the lock after release")
                        time.sleep(0.01)
                    kernel.arm(2)
                    stdout, stderr = child.communicate(input=b"W", timeout=120)
                else:
                    stdout, stderr = child.communicate(input=b"R" if first else None, timeout=120)
                msg, err = (s.decode("utf-8", errors="replace") for s in (stdout, stderr))
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.fail(f"contention trial failed: {exc}")
        finally:
            if child is not None and child.returncode is None:
                child.kill()
                child.communicate()
            reaped = child is not None and child.returncode is not None
            if child is not None and os.name == "posix":
                with self.assertRaises(ChildProcessError):
                    os.waitpid(child.pid, os.WNOHANG)
            after = self.snapshot()
            observed = read_trace()
            self.save(args=args, code=child.returncode if child else None, stdout=msg, stderr=err,
                      path_watch=path_watch, reaped=reaped, verifier_pid=child.pid if child else None, holder_pid=os.getpid(),
                      events=sorted(events + observed, key=lambda e: e["ns"]), added=added,
                      before=before, after=after, unchanged=expected == after,
                      **({"kernel_watch": kernel_watch} if os.name == "nt" else {}))
            self.assertEqual(expected, after)
        self.assertEqual(err, "")
        self.assertIsNotNone(first, "missing native lock contention before release")
        self.assertTrue(reaped)
        self.assertNotEqual(child.pid, os.getpid())
        self.assertTrue(all(e["pid"] == os.getpid() and e["file_id"] == file_id for e in events))
        timeline = sorted(events + observed, key=lambda e: e["ns"])
        order = ["held", "attempt", "denied"]
        if alias is not None:
            order.append("alias_created")
        order.extend(["holder_released", "attempt", "acquired", "unlock", "released"])
        self.assertEqual([e["action"] for e in timeline], order, "broken lock continuity")
        self.assertLessEqual(events[0]["ns"], first[0]["ns"])
        self.assertLessEqual(first[-1]["ns"], events[1]["ns"])
        self.assertEqual(observed[:2], first)
        self.assertEqual([e["action"] for e in observed[2:]], ["attempt", "acquired", "unlock", "released"])
        self.assertTrue(all(e["pid"] == child.pid and e["file_id"] == file_id for e in observed))
        self.assertLessEqual(events[-1]["ns"], observed[2]["ns"])
        if os.name == "nt":
            self.assertEqual(path_watch["status"], "verified")
            winobs()["verify_witness"](kernel_watch, events, observed)
            kernel_watch["status"] = "verified"
            self.save(kernel_watch=kernel_watch, verdict="witness verified")
        else:
            verify_kernel(prefix, lock, file_id, fd, child.pid, alias)
        return child.returncode, msg

    def test_alias_added_while_waiting(self):
        """U05-11c: an alias added while verify waits for a real cross-process lock is found after the wait."""
        code, msg = self.waited(self.stage / (LOWER + ".run"))
        self.check(7, code, msg, ["V-COLLISION"])

    def test_contention_clean(self):
        """U05-11d: after waiting for a real cross-process lock with no alias added, the release verifies."""
        code, msg = self.waited(None)
        self.check(0, code, msg, ["approval APPROVED"])


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        trace = Path(sys.argv[2])
        del sys.argv[:3]
        observe(trace)
        sys.exit(0)
    if sys.argv[1] == "--after-release":
        sys.argv.pop(1)
        Extra.after_release = True
    PKG = Path(sys.argv.pop(1)).resolve()
    OUT = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else None
    if OUT:
        OUT.mkdir(parents=True)
    runpy.run_path(str(Path(__file__).with_name("ud10_result.py")))["run"](
        "Extra", OUT, len(sys.argv) > 1)
