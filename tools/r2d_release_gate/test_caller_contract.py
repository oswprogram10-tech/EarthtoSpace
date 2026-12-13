"""Linux, non-root: python -IB test_caller_contract.py REPLAY NEW_OUTPUT

REPLAY is the replay directory of R2D-CALLER-01-EVIDENCE.zip.
Requires bash, strace, Python 3.12 and a filesystem with flock and mode bits.
"""
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
example = runpy.run_path(str(HERE / "verify_candidate.py"))
LABEL = example["LABEL"]


def snapshot(root):
    return {str(p.relative_to(root)): [p.stat().st_dev, p.stat().st_ino, p.stat().st_mode,
                                      hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None]
            for p in sorted(root.rglob("*"))}


class Contract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.pkg = self.tmp / "pkg"
        shutil.copytree(REPLAY / "package", self.pkg)
        shutil.copy2(HERE / "release_gate_v2.py", self.pkg / "scripts")
        self.policy = self.pkg / "RELEASE_POLICY.json"
        self.root = self.pkg / "release"
        for folder in (".staging", ".failed", ".quarantine", "diagnostics"):
            (self.root / folder).mkdir(exist_ok=True)
        self.lock = self.root / ".gate.lock"
        self.lock.touch()

    def check_shell(self, name, code, decision, log_failure=False):
        before = snapshot(self.root)
        trace = OUT / (name + ".trace")
        log = OUT / (name + ".json")
        env = os.environ.copy()
        if log_failure:
            tee = self.tmp / "tee"
            tee.write_text('#!/bin/sh\n/usr/bin/tee "$@"\nexit 33\n')
            tee.chmod(0o755)
            env["PATH"] = str(self.tmp) + ":" + env["PATH"]
        cmd = ["strace", "-f", "-s", "512", "-e", "trace=execve,unlink,unlinkat,rmdir,rename",
               "-o", str(trace), "bash", "-o", "pipefail", "-c",
               'bash "$@" | cat', "probe", str(HERE / "verify_candidate.sh"),
               str(self.root), str(self.policy), str(log)]
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=15)
        after = snapshot(self.root)
        data = json.loads(log.read_text())
        calls = [line for line in trace.read_text().splitlines() if "execve(" in line and " = 0" in line]
        gate = [line for line in calls if 'release_gate_v2.py"' in line]
        (OUT / (name + "-state.json")).write_text(json.dumps(dict(
            cmd=cmd, parent=p.returncode, stderr=p.stderr, before=before, after=after, gate=gate), indent=2))
        self.assertEqual((p.returncode, data["decision"]), (code, decision), p.stderr)
        self.assertEqual(data["rc"], 0 if log_failure else code)
        self.assertEqual(len(gate), 1)
        self.assertIn('"verify"', gate[0])
        for line in trace.read_text().splitlines():
            if any(op in line for op in ("unlink(", "unlinkat(", "rmdir(", "rename(")):
                # Only the gate's own temporary owner note may be retired.
                self.assertIn(str(self.lock) + '.owner"', line)
        if code in (6, 7, 8):
            mixed = example["EXPECTED"] + data["stdout"]
            self.assertNotEqual(example["verdict"](code, mixed, data["stderr"]), "PASS")
        self.assertEqual(before, after)
        self.assertEqual(p.stdout, log.read_text())
        print(name, data["rc"], decision, p.returncode, "gate calls", len(gate), "delta 0")
        return data["stdout"]

    def test_clean(self):
        self.check_shell("clean", 0, "PASS")

    def test_pipeline(self):
        self.check_shell("middle", 33, "PASS", log_failure=True)

    def test_collision(self):
        stage = self.root / ".staging" / (LABEL.lower() + ".run")
        stage.mkdir()
        (stage / "retain").write_text("sealed")
        self.check_shell("collision", 7, "V-COLLISION")

    def test_identity(self):
        diag = self.root / "diagnostics"
        diag.chmod(0o311)
        try:
            self.check_shell("identity", 7, "V-IDENTITY")
        finally:
            diag.chmod(0o755)

    def test_corrupt(self):
        bad = self.root / "releases" / LABEL / ("0" * 16)
        bad.mkdir()
        (bad / "retain").write_text("damaged")
        text = self.check_shell("bad-version", 7, "FAILED")
        self.assertIn("approval APPROVED", text)
        self.assertIn("RESULT FAILED", text)
        self.assertNotEqual(example["verdict"](0, text, ""), "PASS")

    def test_lock(self):
        with self.lock.open("r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.check_shell("lock", 8, "LOCK_TIMEOUT")
            before = snapshot(self.root)
            result = example["verify"](self.root, self.policy, timeout=0.2)
            self.assertEqual(result["decision"], "TIMEOUT")
            self.assertEqual(before, snapshot(self.root))
            (OUT / "timeout.json").write_text(json.dumps(result))

    def test_denied(self):
        self.lock.chmod(0o400)
        self.check_shell("denied", 6, "EXEC_ERROR")

    def test_evidence(self):
        result = example["verify"](self.root, None)
        self.assertEqual((result["rc"], result["decision"]), (0, "NOT_CHECKED"))
        (OUT / "no-policy.json").write_text(json.dumps(result))
        good = example["EXPECTED"]
        for code in (6, 7, 8, -9, 124):
            self.assertNotEqual(example["verdict"](code, good + "FAILED\n", ""), "PASS")
        for text in ("", good * 2, good.replace(LABEL, "OTHER"), good.replace(example["VERSION"], "0"),
                     good.replace(example["POLICY"], "0"), good + "RESULT FAILED\n"):
            self.assertNotEqual(example["verdict"](0, text, ""), "PASS")
        self.assertNotEqual(example["verdict"](0, good, "ERROR"), "PASS")

    def test_collector(self):
        for name, ids, expected, rc in (("candidate", "N3", "PASS", 0), ("missing", "N3,unknown", "PASS", 1),
                                        ("junction", "N7j", "NOT_RUN", 1), ("legacy", "N3", "FAIL", 1)):
            if name == "legacy":
                shutil.copy2(REPLAY / "originals/10-release_gate_v2.py", self.pkg / "scripts/release_gate_v2.py")
            cmd = [sys.executable, "-IB", HERE / "gate_tests_dplus10.py", "--pkg", self.pkg,
                   "--work", self.tmp / name, "--out", OUT / name, "--only", ids]
            p = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
            with (OUT / name / "tests/FIX10_TESTS.csv").open() as f:
                rows = list(csv.DictReader(f))
            (OUT / (name + ".json")).write_text(json.dumps(dict(
                rc=p.returncode, stdout=p.stdout, stderr=p.stderr, rows=rows), indent=2))
            self.assertEqual((p.returncode, [r["result"] for r in rows]), (rc, [expected]), p.stderr)


if __name__ == "__main__":
    if os.geteuid() == 0:
        sys.exit("requires non-root Linux")
    REPLAY, OUT = [Path(v).resolve() for v in sys.argv[1:]]
    OUT.mkdir()
    unittest.main(argv=sys.argv[:1], verbosity=2)
