"""Run python -IB gate_tests_ud10_extra.py PKG [NEW_EVIDENCE_DIR] against a prepared gate package.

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
LOWER = LABEL.lower()

HOLDER = r'''
import os, sys, time
root, ready, release = sys.argv[1:4]
fd = os.open(os.path.join(root, ".gate.lock"), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
if os.name == "nt":
    import msvcrt
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
open(ready, "w").close()
end = time.monotonic() + 120
while not os.path.exists(release) and time.monotonic() < end:
    time.sleep(0.05)
if os.name == "nt":
    os.lseek(fd, 0, 0)
    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
os.close(fd)
'''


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
        self.denied(self.root, 0, ["approval APPROVED"])

    def hold(self):
        ready, release = self.work / "holder.ready", self.work / "holder.release"
        p = subprocess.Popen([sys.executable, "-I", "-c", HOLDER, str(self.root), str(ready), str(release)])
        self.addCleanup(lambda: (release.touch(), p.wait(timeout=60)))
        end = time.monotonic() + 30
        while not ready.exists() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(ready.exists(), "the lock holder did not start")
        return release

    def waited(self, alias):
        """verify (its own process) waits for a lock another process holds; optionally an alias appears."""
        before = self.snapshot()
        release = self.hold()
        v = subprocess.Popen([sys.executable, "-I", "-B", str(self.gate_path)] + self.args(timeout="60"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                             errors="replace")
        time.sleep(1.5)
        waiting = v.poll() is None
        if alias is not None:
            alias.mkdir()
        release.touch()
        msg, err = v.communicate(timeout=120)
        after = self.snapshot()
        added = None
        if alias is not None:
            added = alias.relative_to(self.root).as_posix()
            self.assertNotIn(added, before)
            self.assertIsNone(after.pop(added)[4])
        self.save(args=self.args(timeout="60"), code=v.returncode, stdout=msg, stderr=err, waiting=waiting,
                  added=added, unchanged=before == after)
        self.assertTrue(waiting, "verify did not wait for the held lock")
        self.assertEqual(err, "")
        self.assertEqual(before, after)
        return v.returncode, msg

    def test_alias_added_while_waiting(self):
        """U05-11c: an alias added while verify waits for a real cross-process lock is found after the wait."""
        code, msg = self.waited(self.stage / (LOWER + ".run"))
        self.check(7, code, msg, ["V-COLLISION"])

    def test_contention_clean(self):
        """U05-11d: after waiting for a real cross-process lock with no alias added, the release verifies."""
        code, msg = self.waited(None)
        self.check(0, code, msg, ["approval APPROVED"])


if __name__ == "__main__":
    PKG = Path(sys.argv.pop(1)).resolve()
    OUT = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else None
    if OUT:
        OUT.mkdir(parents=True)
    unittest.main(verbosity=2)
