"""Run python -IB gate_tests_ud10.py PKG [NEW_EVIDENCE_DIR] against a prepared gate package."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

LABEL = "F-111-R1-G2"
LOWER = LABEL.lower()


class Verify(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.release = self.root / "releases" / LABEL
        shutil.copytree(PKG / "release" / "releases" / LABEL, self.release)
        self.stage = self.root / ".staging"
        self.diag = self.root / "diagnostics"
        self.stage.mkdir()
        self.diag.mkdir()
        (self.root / ".gate.lock").touch()
        self.policy = PKG / "RELEASE_POLICY.json"
        self.gate = runpy.run_path(str(PKG / "scripts/release_gate_v2.py"))["main"].__globals__
        self.calls = []

    def snapshot(self, *, lock_held=False):
        state = {}
        for p in sorted(self.root.rglob("*")):
            key = p.relative_to(self.root).as_posix()
            st = p.stat()
            if lock_held and key == ".gate.lock":
                # Windows denies reads of the locked byte through another handle.
                value = [st.st_mode, st.st_size, st.st_mtime_ns]
            else:
                value = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            state[key] = [st.st_dev, st.st_ino, value]
        return state

    def verify(self, code, word, label=LABEL, policy=True, injection=None, added=None, *, lock_held=False):
        args = ["gate", "verify", "--root", str(self.root), "--label", label, "--lock-timeout", "0.1"]
        if policy:
            args.extend(["--policy", str(self.policy)])
        before = self.snapshot(lock_held=lock_held)
        output = io.StringIO()
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(output), injection or contextlib.nullcontext():
            actual = self.gate["main"]()
        after = self.snapshot(lock_held=lock_held)
        msg = output.getvalue()
        self.calls.append(dict(args=args, code=actual, stdout=msg, before=before, after=after))
        if OUT:
            (OUT / (self._testMethodName + ".json")).write_text(json.dumps(self.calls, indent=2), encoding="utf-8")
        if added:
            key = added.relative_to(self.root).as_posix()
            self.assertNotIn(key, before)
            self.assertIsNone(after.pop(key)[2])
        self.assertEqual(before, after)
        self.assertEqual(actual, code, msg)
        self.assertIn(word, msg)
        if code:
            self.assertNotIn("approval APPROVED", msg)
        if word == "V-IDENTITY":
            self.assertNotIn("V-COLLISION", msg)
        return msg

    def deny(self, operation, target):
        original = getattr(os, operation)

        def denied(path, *args, **kw):
            if Path(path) == target:
                raise PermissionError("injected")
            return original(path, *args, **kw)
        return patch.object(os, operation, denied)

    def test_clean(self):
        self.verify(0, "approval APPROVED")
        self.verify(0, "approval NOT_CHECKED", policy=False)

    def test_staging(self):
        (self.stage / (LOWER + ".run")).mkdir()
        self.verify(7, "V-COLLISION")
        self.verify(7, "V-COLLISION", policy=False)

    def test_diagnostics(self):
        (self.diag / LOWER).mkdir()
        self.verify(7, "V-COLLISION")

    def test_distinct_releases(self):
        alias = self.release.parent / LOWER
        if alias.exists():
            self.skipTest("requires case-sensitive directories")
        alias.mkdir()
        self.assertFalse(alias.samefile(self.release))
        self.verify(7, "V-COLLISION")
        self.verify(7, "V-COLLISION", LOWER, policy=False)

    def test_lowercase_on_disk(self):
        tmp = self.release.with_name("temporary")
        self.release.rename(tmp)
        tmp.rename(self.release.with_name(LOWER))
        self.verify(7, "V-COLLISION", LOWER)
        self.verify(7, "V-COLLISION")
        self.verify(7, "V-COLLISION", policy=False)
        msg = self.verify(7, "FAILED", LOWER, policy=False)
        self.assertNotIn("V-COLLISION", msg)

    def test_same_object_transitive(self):
        first = self.stage / (LABEL + ".run")
        first.write_bytes(b"preserve")
        os.link(first, self.diag / "Other")
        (self.stage / "other.job").mkdir()
        msg = self.verify(7, "V-COLLISION")
        for name in ("Other", "other"):
            self.assertIn(name, msg)

    def test_policy_only(self):
        data = json.loads(self.policy.read_bytes())
        data["diagnostic_only"].extend(["Unused", "unused"])
        self.policy = self.root / "custom.json"
        self.policy.write_text(json.dumps(data), encoding="utf-8")
        msg = self.verify(7, "FAILED", "Unused")
        self.assertNotIn("V-COLLISION", msg)
        (self.diag / "unused").mkdir()
        self.verify(7, "V-COLLISION", "Unused")

    def test_neighbor(self):
        (self.diag / "Other").mkdir()
        (self.stage / "other.run").mkdir()
        self.verify(0, "approval APPROVED", injection=self.deny("lstat", self.diag / "Other"))

    def test_lstat(self):
        target = self.stage / (LABEL + ".run")
        target.mkdir()
        self.verify(7, "V-IDENTITY", injection=self.deny("lstat", target))

    def test_no_identity(self):
        original = os.lstat

        def unidentified(path, *args, **kw):
            st = original(path, *args, **kw)
            if Path(path) == self.release:
                return SimpleNamespace(st_mode=st.st_mode, st_ino=0, st_dev=st.st_dev,
                                       st_reparse_tag=getattr(st, "st_reparse_tag", 0),
                                       st_file_attributes=getattr(st, "st_file_attributes", 0))
            return st
        self.verify(7, "V-IDENTITY", injection=patch.object(os, "lstat", unidentified))

    def test_listing(self):
        for directory in (self.stage, self.diag, self.release.parent):
            with self.subTest(directory=directory):
                self.verify(7, "V-IDENTITY", injection=self.deny("listdir", directory))

    def test_inconsistent_listing(self):
        original = os.listdir

        def hidden(path):
            return [] if Path(path) == self.release.parent else original(path)
        self.verify(7, "V-IDENTITY", injection=patch.object(os, "listdir", hidden))

    def test_root_only(self):
        self.verify(0, "cannot enumerate ROOT", injection=self.deny("listdir", self.root))

    def test_policy_and_layout_first(self):
        (self.stage / (LOWER + ".run")).mkdir()
        self.policy = self.root / "invalid.json"
        self.policy.write_bytes(b"{")
        self.verify(7, "V-POLICY")
        (self.diag / LABEL).touch()
        self.verify(7, "L-LAYOUT", policy=False)

    def test_timeout_first(self):
        (self.stage / (LOWER + ".run")).mkdir()
        lock = self.root / ".gate.lock"
        contents = lock.read_bytes()
        with self.gate["RootLock"](str(self.root), "build"):
            self.verify(8, "LOCK_TIMEOUT", lock_held=True)
        self.assertEqual(lock.read_bytes(), contents)

    def test_external_alias_during_check(self):
        original = self.gate["evaluate_pointer"]
        alias = self.stage / (LOWER + ".run")

        def insert(*args, **kwargs):
            result = original(*args, **kwargs)
            alias.mkdir()
            return result
        self.verify(7, "V-COLLISION", injection=patch.dict(self.gate, evaluate_pointer=insert), added=alias)


if __name__ == "__main__":
    PKG = Path(sys.argv.pop(1)).resolve()
    OUT = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else None
    if OUT:
        OUT.mkdir(parents=True)
    result = unittest.main(verbosity=2, exit=False).result
    sys.exit(0 if result.testsRun and result.wasSuccessful() and not result.skipped else 1)
