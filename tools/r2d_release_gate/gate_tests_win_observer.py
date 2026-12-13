"""R2D-WIN-OBSERVER-01 controls for win_lock_observer.py. Windows NTFS only. Run: python -IB gate_tests_win_observer.py

Positive controls must verify; every counterexample must be rejected (broken continuity) or closed as NOT_VERIFIED.
A fixture that cannot be built here (no 8.3 names) is a SKIP, never a pass. All mutations happen in fresh
TemporaryDirectory trees; no package, policy or sealed file is touched.
"""
import ctypes
import json
import msvcrt
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if os.name != "nt":
    raise SystemExit("Windows only")

OBS = runpy.run_path(str(Path(__file__).with_name("win_lock_observer.py")))
PathWatch, Witness = OBS["PathWatch"], OBS["Witness"]
verify_path_events, parse_batch, verify_witness = OBS["verify_path_events"], OBS["parse_batch"], OBS["verify_witness"]
k32 = OBS["k32"]
_H, _D = ctypes.c_void_p, ctypes.c_uint32
for _n in ("LockFile", "UnlockFile"):
    getattr(k32, _n).argtypes, getattr(k32, _n).restype = [_H, _D, _D, _D, _D], ctypes.c_int
k32.GetShortPathNameW.argtypes, k32.GetShortPathNameW.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p, _D], _D
LOG = []


def share_delete_fd(path):
    """A holder that permits rename/delete of its file (FILE_SHARE_DELETE): the only way to stage a swap on NTFS."""
    h = OBS["CreateFileW"](str(path), 0xC0000000, 7, None, 3, 0, None)
    if h in (None, OBS["INVALID"]):
        raise ctypes.WinError(ctypes.get_last_error())
    return msvcrt.open_osfhandle(h, os.O_RDWR)


def ident(path):
    st = os.stat(path)
    return [st.st_dev, st.st_ino]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.lock = self.root / ".gate.lock"
        self.lock.write_bytes(b"")
        self.evidence = {}

    def tearDown(self):
        LOG.append(dict(test=self.id(), evidence={k: v for k, v in self.evidence.items() if k != "batches"},
                        batches=len(self.evidence.get("batches", []))))

    def watch(self):
        lock_id = ident(self.lock)[1]
        return PathWatch(self.root, self.evidence).observe(self.lock.name, lambda: lock_id)


class PathContinuity(Base):
    # ------------------------------------------------------------------ positive controls (must verify)
    def test_stable(self):
        with self.watch(), self.lock.open("r+b") as held:
            msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
            (self.root / ".staging").mkdir()
            (self.root / ".staging" / "f-111-r1-g2.run").mkdir()  # subtree change: not a lock path event
            msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertEqual(self.evidence["status"], "verified")

    def test_unrelated(self):
        with self.watch():
            scratch = self.root / ".gate.lock.tmp"
            scratch.write_bytes(b"x")
            scratch.rename(self.root / "other")
            (self.root / "other").unlink()
            (self.root / ".gate.lock.owner").write_bytes(b"pid")
        self.assertEqual(self.evidence["status"], "verified")

    def test_repeated(self):
        for _ in range(5):
            self.evidence.clear()
            with self.watch(), self.lock.open("r+b"):
                (self.root / "n").mkdir()
                (self.root / "n").rmdir()
            self.assertEqual(self.evidence["status"], "verified")

    # ------------------------------------------------------------------ counterexamples (must fail)
    def test_swap_restore(self):
        """AUDIT-19 T1: the path names another file for a moment and is restored; final state looks clean."""
        fd = share_delete_fd(self.lock)
        try:
            original = ident(self.lock)
            with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
                with self.watch():
                    parked = self.lock.rename(self.root / "away")
                    self.lock.write_bytes(b"")
                    self.assertNotEqual(ident(self.lock), original)
                    (self.root / "alias").mkdir()
                    self.lock.unlink()
                    parked.rename(self.lock)
                    self.assertEqual(ident(self.lock), original)
        finally:
            os.close(fd)
        self.assertIn("batches", self.evidence)

    def test_unlink_relink(self):
        os.link(self.lock, self.root / "other")
        with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
            with self.watch():
                self.lock.unlink()
                os.link(self.root / "other", self.lock)

    def test_delete_recreate(self):
        with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
            with self.watch():
                self.lock.unlink()
                self.lock.write_bytes(b"")

    def test_case_alias_rename(self):
        """Rename through a different case spelling of the same name (case-insensitive lookup)."""
        if OBS["case_sensitive"](self._dir_handle()) :
            self.skipTest("case-sensitive directory: the case alias is a different name")
        with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
            with self.watch():
                os.rename(self.root / ".GATE.LOCK", self.root / "away")
                os.rename(self.root / "away", self.lock)

    def test_junction_alias_rename(self):
        """Rename through a junction that reaches the lock directory under another path."""
        import _winapi
        junction = self.base / "j"
        _winapi.CreateJunction(str(self.root), str(junction))
        try:
            with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
                with self.watch():
                    os.rename(junction / ".gate.lock", junction / "away")
                    os.rename(junction / "away", junction / ".gate.lock")
        finally:
            os.rmdir(junction)

    def test_short_name_alias_rename(self):
        """Rename through the 8.3 short name of the lock file."""
        long_name = self.root / "a-very-long-lock-name.lock"
        long_name.write_bytes(b"")
        buf = ctypes.create_unicode_buffer(1024)
        k32.GetShortPathNameW(str(long_name), buf, 1024)
        if Path(buf.value).name.lower() == long_name.name.lower():
            self.skipTest("8.3 names disabled on this volume (fixture NOT_RUN)")
        lock_id = ident(long_name)[1]
        with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
            with PathWatch(self.root, self.evidence).observe(long_name.name, lambda: lock_id):
                os.rename(buf.value, self.root / "away")
                os.rename(self.root / "away", long_name)

    def test_hard_link_alias_changed(self):
        """A second name of the lock object in the directory is renamed: the file ID gives it away."""
        os.link(self.lock, self.root / "alias-link")
        with self.assertRaisesRegex(AssertionError, "broken lock path continuity"):
            with self.watch():
                os.rename(self.root / "alias-link", self.root / "alias-link2")

    def test_directory_move_blocked(self):
        """The lock directory and its ancestors are pinned: moving them is refused by the OS during the trial."""
        with self.watch():
            with self.assertRaises(PermissionError):
                self.root.rename(self.base / "moved")
            with self.assertRaises(PermissionError):
                self.base.rename(self.base.with_name(self.base.name + "-moved"))
        self.assertEqual(self.evidence["status"], "verified")
        self.assertIn(str(self.base.resolve()).lower(), [p.lower() for p in self.evidence["start"]["pinned"]])

    def test_reparse_in_path(self):
        import _winapi
        junction = self.base / "j"
        _winapi.CreateJunction(str(self.root), str(junction))
        try:
            with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED: reparse point"):
                with PathWatch(junction, self.evidence).observe(".gate.lock", lambda: 1):
                    self.fail("observation through a junction unexpectedly started")
        finally:
            os.rmdir(junction)

    def test_watch_unavailable(self):
        with self.assertRaises((OSError, AssertionError)):
            with PathWatch(self.root / "absent", self.evidence).observe(".gate.lock", lambda: 1):
                self.fail("watch on a missing directory unexpectedly started")

    def test_overflow_is_not_verified(self):
        """Notifications lost to a full buffer can never be read as 'nothing happened'."""
        watch = PathWatch(self.root, self.evidence)
        watch.BUFFER, watch.slow_consumer_s = 256, 1.0
        lock_id = ident(self.lock)[1]
        with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
            with watch.observe(self.lock.name, lambda: lock_id):
                for i in range(300):
                    (self.root / f"n{i:04d}").write_bytes(b"")
                time.sleep(1.5)
        batches = self.evidence["batches"]
        self.assertTrue(any(b.get("raw_hex") == "" or "overflow" in str(b.get("error", "")) for b in batches),
                        batches[-3:])

    def test_watcher_crash_is_not_verified(self):
        def crash(self_):
            self_.armed.set()
            raise RuntimeError("observer killed")
        with patch.object(PathWatch, "run", crash):
            with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
                with self.watch():
                    pass

    def test_start_delay_is_not_verified(self):
        """A watch that is not live yet when the trial would begin: the start sentinel is never seen."""
        real = PathWatch.run

        def late(self_):
            self_.armed.set()
            time.sleep(12)
            real(self_)
        with patch.object(PathWatch, "run", late):
            with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED: start sentinel"):
                with self.watch():
                    self.fail("trial started without a live watch")

    def _dir_handle(self):
        h = OBS["open_handle"](self.root, 0x80, 7, OBS["FLAG_BACKUP"])
        self.addCleanup(OBS["CloseHandle"], h)
        return h


def record(action, name, fid=5, nxt=0):
    raw = name.encode("utf-16-le")
    body = bytearray(84 + len(raw))
    body[0:4] = nxt.to_bytes(4, "little")
    body[4:8] = action.to_bytes(4, "little")
    body[64:72] = fid.to_bytes(8, "little")
    body[80:84] = len(raw).to_bytes(4, "little")
    body[84:] = raw
    while nxt and len(body) < nxt:
        body.append(0)
    return bytes(body)


class Incomplete(unittest.TestCase):
    """Partial, damaged or forged observation data is NOT_VERIFIED, never a pass."""
    S, E = ".winobs-start-x", ".winobs-end-y"

    def good(self):
        a = record(1, self.S)
        a = record(1, self.S, nxt=(len(a) + 3) // 4 * 4)
        return [dict(raw_hex=(a + record(2, self.S)).hex()), dict(raw_hex=(record(1, self.E) + b"").hex()),
                dict(raw_hex=record(2, self.E).hex())]

    def check(self, batches):
        return verify_path_events(batches, ".gate.lock", 99, (self.S, self.E))

    def test_good(self):
        self.assertEqual(len(self.check(self.good())), 4)

    def test_rejections(self):
        good = self.good()
        cases = {
            "overflow": good[:1] + [dict(raw_hex="")] + good[1:],
            "error": good + [dict(error=1022)],
            "truncated": [dict(raw_hex=bytes.fromhex(good[0]["raw_hex"])[:-3].hex())] + good[1:],
            "bad_action": [dict(raw_hex=record(9, "x").hex())] + good,
            "no_start": good[1:],
            "no_end": good[:1],
            "reversed": [dict(raw_hex=record(2, self.E).hex())] + [good[0]],
            "odd_name": [dict(raw_hex=record(1, "x")[:-1].hex())] + good,
        }
        for name, batches in cases.items():
            with self.subTest(case=name), self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
                self.check(batches)

    def test_batch_chain(self):
        """A lost, reordered or altered notification batch is NOT_VERIFIED even if no lock event is visible."""
        chain, check = OBS["chain_digest"], OBS["check_batch_chain"]
        batches, prev = [], ""
        for i, b in enumerate(self.good()):
            b = dict(b, seq=i)
            b["chain"] = prev = chain(prev, b)
            batches.append(b)
        check(batches, len(batches), prev)
        cases = {"dropped": (batches[:1] + batches[2:], 3), "dropped_counted": (batches[:1] + batches[2:], 2),
                 "reordered": ([batches[1], batches[0], batches[2]], 3),
                 "altered": ([dict(batches[0], raw_hex="00" + batches[0]["raw_hex"][2:])] + batches[1:], 3),
                 "truncated_tail": (batches[:2], 2)}
        for name, (bs, count) in cases.items():
            with self.subTest(case=name), self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
                check(bs, count, prev)

    def test_lock_events(self):
        for batch in (record(2, ".gate.lock"), record(5, ".GATE.LOCK"), record(4, "anything", fid=99)):
            with self.subTest(raw=batch[:8]), self.assertRaisesRegex(AssertionError, "broken lock path"):
                self.check(self.good()[:1] + [dict(raw_hex=batch.hex())] + self.good()[1:])


class EvidenceClock(unittest.TestCase):
    def test_cross_process_causality(self):
        """The evidence clock orders events of different processes (t_parent_before <= t_child <= t_parent_after)."""
        code = "import sys,time;sys.stdin.readline();print(time.perf_counter_ns(),flush=True);sys.stdin.readline()"
        for _ in range(20):
            child = subprocess.Popen([sys.executable, "-IB", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            before = time.perf_counter_ns()
            child.stdin.write(b"go\n")
            child.stdin.flush()
            stamp = int(child.stdout.readline())
            after = time.perf_counter_ns()
            child.communicate(b"x\n")
            self.assertLessEqual(before, stamp)
            self.assertLessEqual(stamp, after)

    def test_monotonic_resolution_recorded(self):
        """Python 3.12 time.monotonic_ns() on Windows ticks coarsely; the observer must not rely on it."""
        info = time.get_clock_info("monotonic")
        perf = time.get_clock_info("perf_counter")
        LOG.append(dict(test=self.id(), monotonic=str(info), perf_counter=str(perf)))
        self.assertLess(perf.resolution, 1e-5)
        self.assertIs(OBS["CLOCK"], time.perf_counter_ns)


class LockWitness(Base):
    """The witness turns any instant in which byte [0,1) is free into a recorded grant."""

    def held(self):
        f = self.lock.open("r+b", buffering=0)
        self.addCleanup(f.close)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f

    def witness(self):
        w = Witness(self.evidence)
        self.addCleanup(w.close)
        w.start(self.lock, ident(self.lock))
        return w

    def raw_unlock(self, f):
        return k32.UnlockFile(msvcrt.get_osfhandle(f.fileno()), 0, 0, 1, 0)

    def raw_lock(self, f):
        return k32.LockFile(msvcrt.get_osfhandle(f.fileno()), 0, 0, 1, 0)

    def test_continuous_hold(self):
        f = self.held()
        w = self.witness()
        w.arm(1)
        time.sleep(0.2)
        w.before_release()
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        grant = w.release_witness(1)
        self.assertGreaterEqual(grant["grant_ns"], w.marks["releasing_ns"])

    def test_not_acquired(self):
        """The holder never took the lock: the witness request is not queued."""
        with self.lock.open("r+b"):
            w = self.witness()
            with self.assertRaisesRegex(AssertionError, "broken lock continuity: lock range free"):
                w.arm(1)

    def test_bare_gap(self):
        """A18 'bare': the holder drops the lock behind the harness's back and takes it again."""
        f = self.held()
        w = self.witness()
        w.arm(1)
        self.assertTrue(self.raw_unlock(f))
        (self.root / "alias").mkdir()
        relocked = self.raw_lock(f)
        time.sleep(0.2)
        self.assertFalse(relocked, "the witness must own the range after the gap")
        with self.assertRaisesRegex(AssertionError, "broken lock continuity: witness acquired before"):
            w.before_release()

    def test_other_handle_gap(self):
        """A18 'gap': another handle tries to own the lock during the gap; the queued witness wins it."""
        f = self.held()
        w = self.witness()
        w.arm(1)
        self.assertTrue(self.raw_unlock(f))
        with self.lock.open("r+b", buffering=0) as other:
            got = self.raw_lock(other)
            (self.root / "alias").mkdir()
            if got:
                self.raw_unlock(other)
        self.raw_lock(f)
        time.sleep(0.2)
        with self.assertRaisesRegex(AssertionError, "broken lock continuity: witness acquired before"):
            w.before_release()

    def test_close_reopen_gap(self):
        f = self.held()
        w = self.witness()
        w.arm(1)
        f.close()
        g = self.held_again()
        time.sleep(0.2)
        with self.assertRaisesRegex(AssertionError, "broken lock continuity"):
            w.before_release()
        g.close()

    def held_again(self):
        g = self.lock.open("r+b", buffering=0)
        try:
            msvcrt.locking(g.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            pass  # the witness already owns it: that is the evidence
        return g

    def test_holder_process_killed(self):
        """An abnormal exit of the holder releases its lock: the witness records it."""
        code = ("import msvcrt,sys,time;f=open(sys.argv[1],'r+b',buffering=0);"
                "msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1);print('held',flush=True);time.sleep(60)")
        holder = subprocess.Popen([sys.executable, "-IB", "-c", code, str(self.lock)], stdout=subprocess.PIPE)
        self.addCleanup(lambda: (holder.kill(), holder.wait()))
        self.assertEqual(holder.stdout.readline().strip(), b"held")
        w = self.witness()
        w.arm(1)
        holder.kill()
        holder.wait()
        time.sleep(0.2)
        with self.assertRaisesRegex(AssertionError, "broken lock continuity: witness acquired before"):
            w.before_release()

    def test_witness_killed(self):
        self.held()
        w = self.witness()
        w.arm(1)
        w.proc.kill()
        w.proc.wait()
        with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
            w.before_release()

    def test_identity_mismatch(self):
        other = self.root / "other.lock"
        other.write_bytes(b"")
        w = Witness(self.evidence)
        self.addCleanup(w.close)
        with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
            w.start(self.lock, ident(other))

    def test_report_tampering(self):
        """verify_witness rejects forged, missing or reordered witness records."""
        good = self.full_report()
        verify_witness(good["evidence"], good["holder"], good["child"])

        def mutate(fn):
            import copy
            g = copy.deepcopy(good)
            fn(g)
            return g
        lines = lambda g: g["evidence"]["witness_lines"]
        cases = {
            "missing_grant": lambda g: lines(g).pop(3),
            "early_grant": lambda g: lines(g)[3].update(grant_ns=g["evidence"]["witness_marks"]["releasing_ns"] - 1),
            "child_early": lambda g: lines(g)[6].update(grant_ns=g["child"][-2]["ns"] - 1),
            "forged_pid": lambda g: lines(g)[2].update(pid=1),
            "rc": lambda g: g["evidence"].update(witness_rc=1),
            "stderr": lambda g: g["evidence"].update(witness_stderr="Traceback"),
            "late_arm": lambda g: g["evidence"]["witness_marks"]["armed2"].update(ns=g["child"][-1]["ns"] + 1),
            "status_granted": lambda g: g["evidence"]["witness_marks"]["status_before_release"].update(granted=True),
            "no_eof": lambda g: lines(g).pop(),
        }
        for name, fn in cases.items():
            with self.subTest(case=name), self.assertRaises(AssertionError):
                g = mutate(fn)
                verify_witness(g["evidence"], g["holder"], g["child"])

    def full_report(self):
        f = self.held()
        holder = [dict(action="held", ns=time.perf_counter_ns())]
        w = self.witness()
        w.arm(1)
        child = [dict(action="attempt", ns=time.perf_counter_ns()), dict(action="denied", ns=time.perf_counter_ns())]
        w.before_release()
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        w.release_witness(1)
        g = self.lock.open("r+b", buffering=0)
        child.append(dict(action="attempt", ns=time.perf_counter_ns()))
        msvcrt.locking(g.fileno(), msvcrt.LK_NBLCK, 1)
        child.append(dict(action="acquired", ns=time.perf_counter_ns()))
        w.arm(2)
        child.append(dict(action="unlock", ns=time.perf_counter_ns()))
        msvcrt.locking(g.fileno(), msvcrt.LK_UNLCK, 1)
        child.append(dict(action="released", ns=time.perf_counter_ns()))
        g.close()
        w.release_witness(2)
        w.close()
        return dict(evidence=json.loads(json.dumps(self.evidence)), holder=holder, child=child)


if __name__ == "__main__":
    out = None
    if len(sys.argv) > 1 and sys.argv[1] == "--out":
        out = Path(sys.argv[2])
        del sys.argv[1:3]
    prog = unittest.main(verbosity=2, exit=False)
    r = prog.result
    summary = dict(run=r.testsRun, failures=len(r.failures), errors=len(r.errors), skipped=[(t.id(), m) for t, m in r.skipped],
                   ok=r.wasSuccessful())
    if out:
        out.write_text(json.dumps(dict(summary=summary, log=LOG), indent=1, default=str), encoding="utf-8")
    print("WINOBS-SUMMARY " + json.dumps(summary))
    sys.exit(0 if r.wasSuccessful() else 1)
