"""Linux path continuity controls. Run python -IB gate_tests_a19.py."""
import os
from pathlib import Path
import runpy
import struct
import tempfile
import unittest
from unittest.mock import patch

extra = runpy.run_path(str(Path(__file__).with_name("gate_tests_ud10_extra.py")))
observe = extra["observe_path"]
verify = extra["verify_path_events"]
identity = extra["identity"]


class PathContinuity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.root.mkdir()
        self.lock = self.root / "arbitrary.lock"
        self.lock.touch()
        self.evidence = {"status": "NOT_VERIFIED"}

    def test_stable(self):
        with observe(self.lock, self.evidence), self.lock.open() as held:
            (self.root / "alias").mkdir()
            st = self.lock.lstat()
            self.assertEqual(identity(held.fileno()), [st.st_dev, st.st_ino])
        self.assertEqual(self.evidence["status"], "verified")

    def test_unrelated(self):
        with observe(self.lock, self.evidence):
            scratch = self.lock.with_suffix(".lock.tmp")
            scratch.touch()
            scratch.rename(self.root / "other").unlink()
        self.assertEqual(self.evidence["status"], "verified")

    def test_restore(self):
        with self.assertRaisesRegex(AssertionError, "broken lock path"):
            with observe(self.lock, self.evidence), self.lock.open() as held:
                original = identity(held.fileno())
                parked = self.lock.rename(self.root / "away")
                self.lock.touch()
                (self.root / "alias").mkdir()
                self.assertNotEqual(original[1], self.lock.stat().st_ino)
                parked.replace(self.lock)
                self.assertEqual(original[1], self.lock.stat().st_ino)
        self.assertIn("raw_hex", self.evidence)

    def test_unlink_relink(self):
        other = self.root / "other"
        os.link(self.lock, other)
        with self.assertRaisesRegex(AssertionError, "broken lock path"):
            with observe(self.lock, self.evidence):
                self.lock.unlink()
                os.link(other, self.lock)

    def test_directory_move(self):
        with self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
            with observe(self.lock, self.evidence):
                self.root.rename(self.root.with_name("moved")).rename(self.root)

    def test_unknown_identity(self):
        with self.lock.open() as held, patch("os.fstat", return_value=os.stat_result((0,) * 10)):
            with self.assertRaisesRegex(RuntimeError, "ID unavailable"):
                identity(held.fileno())

    def test_watch_unavailable(self):
        with self.assertRaisesRegex(OSError, "NOT_VERIFIED"):
            with observe(self.root / "absent" / "lock", self.evidence):
                self.fail("watch setup unexpectedly succeeded")

    def test_incomplete(self):
        end = struct.pack("=iIII", 1, 0x8000, 0, 0)
        overflow = struct.pack("=iIII", -1, 0x4000, 0, 0)
        for raw in (b"", end[:-1], overflow + end, end + end,
                    struct.pack("=iIII", 1, 0x100, 0, 64) + b"x"):
            with self.subTest(raw=raw), self.assertRaisesRegex(AssertionError, "NOT_VERIFIED"):
                verify(raw, 1, os.fsencode(self.lock.name))


if __name__ == "__main__":
    unittest.main(verbosity=2)
