"""Controls for ud10_parent.py (R2D-CALLER-INTEGRATION-01).

  python -IB test_ud10_parent.py NEW_OUT              # parent fault matrix with stand-in children
  python -IB test_ud10_parent.py NEW_OUT PKG          # + real Verify/Extra and A17/A18 counterexamples (Linux)

Stand-in children reuse ud10_result.publish/inventory and differ from a clean run in one fault each. Every
faulty run must end with a non-zero parent exit, decision FAIL and no follow-up marker. Real runs execute the
unmodified parent against copies of the harness in a temporary directory; only the copy is mutated.
Process-group checks (orphans, timeout kill of grandchildren, signal death) are POSIX only and skip elsewhere;
a skip is never a pass. Every parent run keeps its evidence directory and transcript under NEW_OUT.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
POSIX = os.name == "posix"

FAKE = r'''
import json, os, signal, subprocess, sys, time, uuid
from pathlib import Path
import runpy
r = runpy.run_path(str(Path(__file__).with_name("ud10_result.py")))
SUITE, MODE = __SUITE__, __MODE__
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(SUITE + " " + MODE + "\n")
pkg, out = Path(sys.argv[1]), Path(sys.argv[2])
if MODE == "crash":
    raise RuntimeError("crash before publish")
if MODE == "kill":
    os.kill(os.getpid(), signal.SIGKILL)
if MODE == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    (Path(os.environ["FAKE_LOG"]).parent / "grandchild.pid").write_text(str(child.pid))
    time.sleep(120)
out.mkdir(parents=True)
expected, group, cases = r["inventory"](SUITE)
report = dict(suite=SUITE, run_id=os.environ["UD10_RUN_ID"], scope="FULL", complete=True,
              methods=sorted(expected), results=[[c, "PASS"] for c in sorted(cases)],
              NOT_RUN=[], missing=[], unexpected=[], duplicate=[])
rc = 0
if MODE == "wrong_run_id":
    report["run_id"] = uuid.uuid4().hex
elif MODE == "empty_run_id":
    report["run_id"] = ""
elif MODE == "wrong_suite":
    report["suite"] = "Extra" if SUITE == "Verify" else "Verify"
elif MODE == "renamed_case":
    report["results"][0][0] += "_renamed"
elif MODE == "missing_case":
    del report["results"][0]
elif MODE == "case_fail_claims_complete":
    report["results"][0][1] = "FAIL"
elif MODE == "partial_claims_full":
    report["methods"] = report["methods"][:1]
elif MODE == "partial_rc0":
    report.update(scope="SELECTED", complete=False, methods=report["methods"][:1],
                  results=report["results"][:1], NOT_RUN=report["methods"][1:])
elif MODE == "rc1":
    rc = 1
receipt = r["publish"](out, report)
printed = report
dest = out / "result.json"
if MODE == "missing_json":
    dest.unlink()
elif MODE == "tamper":
    dest.write_text(json.dumps(dict(report, complete=False), indent=2))
elif MODE == "corrupt":
    dest.write_bytes(dest.read_bytes()[:40])
elif MODE == "echo_mismatch":
    printed = dict(report, complete=False)
elif MODE == "seal_add":
    (pkg / "added.txt").write_text("x")
elif MODE == "seal_remove":
    (pkg / "RELEASE_POLICY.json").unlink()
elif MODE == "seal_replace":
    (pkg / "RELEASE_POLICY.json").write_text("{}")
elif MODE == "orphan":
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
lines = [receipt]
if MODE == "double_receipt":
    lines.append(receipt)
elif MODE == "no_receipt":
    lines = []
elif MODE == "receipt_on_stdout":
    sys.stdout.write(receipt + "\n")
sys.stderr.write("\n".join(lines + [json.dumps(printed, indent=2), "Ran 1 test", ""]))
sys.exit(rc)
'''

MARK = "import os, sys; open(os.path.join(sys.argv[1], 'FOLLOWUP_MARKER'), 'x').write('ran')"


def parent_run(harness, pkg, evidence, extra=(), then=None, timeout=60, env=None):
    marker_dir = evidence.parent
    then = then or [sys.executable, "-c", MARK, str(marker_dir)]
    cmd = [sys.executable, "-IB", str(harness / "ud10_parent.py"), str(pkg), str(evidence), *extra, "--then", *then]
    marker_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                          env=dict(os.environ, **(env or {})))
    (marker_dir / "parent.cmd.json").write_text(json.dumps([str(c) for c in cmd]))
    (marker_dir / "parent.stdout").write_bytes(proc.stdout)
    (marker_dir / "parent.stderr").write_bytes(proc.stderr)
    report = None
    if (evidence / "PARENT.json").exists():
        report = json.loads((evidence / "PARENT.json").read_bytes())
    marker = (marker_dir / "FOLLOWUP_MARKER").exists()
    line = f"{marker_dir.name}: parent rc {proc.returncode} decision {report and report['decision']} " \
           f"follow-up {'RAN' if marker else 'not run'} {time.time() - started:.1f}s"
    print(line, flush=True)
    (OUT / "summary.log").open("a").write(line + "\n")
    return proc, report, marker


class StandIn(unittest.TestCase):
    """Parent behaviour against stand-in children (any OS)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.harness = self.tmp / "harness"
        self.harness.mkdir()
        for name in ("ud10_parent.py", "ud10_result.py"):
            shutil.copy2(HERE / name, self.harness)
        self.pkg = self.tmp / "p k;echo injected"  # shell=False: metacharacters stay inert
        (self.pkg / "scripts").mkdir(parents=True)
        (self.pkg / "RELEASE_POLICY.json").write_text('{"policy": 1}')
        (self.pkg / "scripts" / "release_gate_v2.py").write_text("# stand-in\n")
        self.log = self.tmp / "launch.log"
        self.case = OUT / self.id().split(".")[-1]
        self.fakes()

    def fakes(self, verify="full", extra="full"):
        for suite, script, mode in (("Verify", "gate_tests_ud10.py", verify),
                                    ("Extra", "gate_tests_ud10_extra.py", extra)):
            code = FAKE.replace("__SUITE__", repr(suite)).replace("__MODE__", repr(mode))
            (self.harness / script).write_text(code)

    def launched(self):
        return self.log.read_text().split("\n")[:-1] if self.log.exists() else []

    def run_parent(self, extra=(), then=None, timeout=60):
        return parent_run(self.harness, self.pkg, self.case / "evidence", extra, then, timeout,
                          env=dict(FAKE_LOG=str(self.log)))

    def failed(self, suite, mode, reason, **kw):
        self.fakes(**{suite.lower(): mode})
        proc, report, marker = self.run_parent(**kw)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertFalse(marker, "follow-up ran after a failed verification")
        self.assertEqual(report["decision"], "FAIL")
        self.assertFalse(report["complete"])
        runs = {r["suite"]: r for r in report["runs"]}
        self.assertEqual(sorted(runs), ["Extra", "Verify"], "both suites still run and are recorded")
        self.assertEqual(runs[suite]["decision"], "REJECT")
        self.assertIn(reason, runs[suite]["reason"])
        other = "Extra" if suite == "Verify" else "Verify"
        if not mode.startswith("seal_"):  # a persistent input change also rejects the later suite
            self.assertEqual(runs[other]["decision"], "ACCEPT", "a passing suite does not make the whole pass")
        self.assertIn(b"UD10-PARENT FAIL", proc.stdout)
        return report

    def test_clean_pass_runs_follow_up(self):
        proc, report, marker = self.run_parent()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(marker)
        self.assertEqual(self.launched(), ["Verify full", "Extra full"])
        ids = [r["run_id"] for r in report["runs"]]
        self.assertEqual(len(set(ids)), 2)
        follow = json.loads((self.case / "evidence" / "FOLLOWUP.json").read_bytes())
        self.assertEqual(follow["returncode"], 0)
        for run in report["runs"]:
            folder = Path(run["out"]).parent
            self.assertEqual(folder.name, f"{run['suite']}-{run['run_id']}")
            self.assertTrue((folder / "stdout.bin").exists() and (folder / "stderr.bin").exists())

    def test_follow_up_failure_propagates(self):
        proc, report, marker = self.run_parent(then=[sys.executable, "-c", "raise SystemExit(5)"])
        self.assertEqual((proc.returncode, report["decision"]), (5, "PASS"))

    # 2.2: result file missing, damaged or changed
    def test_missing_json(self):
        self.failed("Verify", "missing_json", "FileNotFoundError")

    def test_tampered_json(self):
        self.failed("Extra", "tamper", "result changed after publication")

    def test_corrupt_json(self):
        self.failed("Verify", "corrupt", "JSONDecodeError")

    def test_printed_report_differs(self):
        self.failed("Extra", "echo_mismatch", "printed report differs")

    def test_double_receipt(self):
        self.failed("Verify", "double_receipt", "missing receipt")

    def test_no_receipt(self):
        self.failed("Extra", "no_receipt", "missing receipt")

    def test_receipt_on_both_streams(self):
        self.failed("Verify", "receipt_on_stdout", "missing receipt")

    # 2.2: identity of the execution
    def test_wrong_run_id(self):
        self.failed("Verify", "wrong_run_id", "wrong execution")

    def test_empty_run_id(self):
        self.failed("Extra", "empty_run_id", "wrong execution")

    def test_wrong_suite(self):
        self.failed("Extra", "wrong_suite", "wrong execution")

    def test_renamed_case(self):
        self.failed("Verify", "renamed_case", "execution/result mismatch")

    def test_missing_case(self):
        self.failed("Extra", "missing_case", "execution/result mismatch")

    # 2.2: exit status
    def test_nonzero_exit_with_full_result(self):
        self.failed("Verify", "rc1", "child exit 1")

    def test_crash_before_publish(self):
        self.failed("Extra", "crash", "child exit 1")

    @unittest.skipUnless(POSIX, "signal death is POSIX")
    def test_killed_by_signal(self):
        self.failed("Verify", "kill", "child exit -9")

    def test_timeout(self):
        report = self.failed("Extra", "hang", "timeout", extra=("--timeout", "3"))
        run = [r for r in report["runs"] if r["suite"] == "Extra"][0]
        self.assertTrue(run["timed_out"])
        if POSIX:
            pid = int((self.tmp / "grandchild.pid").read_text())
            time.sleep(0.5)
            alive = Path(f"/proc/{pid}").exists() and "Z" not in Path(f"/proc/{pid}/stat").read_text().split()[2]
            self.assertFalse(alive, "timeout must kill the whole child group")

    def test_orphan_left_running(self):  # POSIX: group check; Windows: inherited pipes still held
        report = self.failed("Verify", "orphan", "left processes running", timeout=180)
        self.assertTrue(report["runs"][0]["orphans"])

    # 2.2: partial success is never total success
    def test_partial_claims_full(self):
        self.failed("Verify", "partial_claims_full", "execution/result mismatch")

    def test_partial_selected_exit0(self):
        self.failed("Extra", "partial_rc0", "execution/result mismatch")

    def test_case_fail_claims_complete(self):
        self.failed("Verify", "case_fail_claims_complete", "execution/result mismatch")

    # 2.2: inputs and seal changed by a child
    def test_seal_added_during_run(self):
        self.failed("Verify", "seal_add", "inputs or seal changed")

    def test_seal_removed_during_run(self):
        self.failed("Extra", "seal_remove", "inputs or seal changed")

    def test_seal_replaced_during_run(self):
        self.failed("Verify", "seal_replace", "inputs or seal changed")

    # 2.2: pinned manifest checked before any child starts
    def pinned(self):
        proc = subprocess.run([sys.executable, "-IB", str(self.harness / "ud10_parent.py"), "--manifest",
                               str(self.pkg)], stdout=subprocess.PIPE, check=True)
        pin = self.tmp / "trusted.json"
        pin.write_bytes(proc.stdout)
        return ("--expect-manifest", str(pin))

    def not_launched(self, pin, delta_section, kind):
        proc, report, marker = self.run_parent(extra=pin)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(marker)
        self.assertEqual(self.launched(), [], "no child may start when the pinned inputs differ")
        self.assertEqual(report["NOT_RUN"], ["Verify", "Extra"])
        self.assertTrue(report["expected_delta"][delta_section][kind])

    def test_pinned_manifest_match(self):
        proc, report, marker = self.run_parent(extra=self.pinned())
        self.assertEqual((proc.returncode, report["decision"], marker), (0, "PASS", True))
        self.assertEqual(report["expected_delta"], {})

    def test_pinned_file_added(self):
        pin = self.pinned()
        (self.pkg / "scripts" / "extra.py").write_text("x")
        self.not_launched(pin, "pkg", "added")

    def test_pinned_file_removed(self):
        pin = self.pinned()
        (self.pkg / "RELEASE_POLICY.json").unlink()
        self.not_launched(pin, "pkg", "removed")

    def test_pinned_file_replaced(self):
        pin = self.pinned()
        (self.pkg / "scripts" / "release_gate_v2.py").write_text("# replaced\n")
        self.not_launched(pin, "pkg", "changed")

    def test_pinned_harness_replaced(self):
        pin = self.pinned()
        with open(self.harness / "ud10_result.py", "a") as f:
            f.write("\n# replaced\n")
        self.not_launched(pin, "harness", "changed")

    # parent's own boundaries
    def test_existing_evidence_refused(self):
        (self.case / "evidence").mkdir(parents=True)  # e.g. a previous run's directory
        proc, report, marker = self.run_parent()
        self.assertEqual(proc.returncode, 1)
        self.assertIsNone(report)
        self.assertFalse(marker)
        self.assertEqual(self.launched(), [])

    def test_then_without_command(self):
        proc = subprocess.run([sys.executable, "-IB", str(self.harness / "ud10_parent.py"), str(self.pkg),
                               str(self.case / "evidence"), "--then"], capture_output=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self.launched(), [])


@unittest.skipUnless(POSIX, "the real UD10 suites need the Linux observer")
class Real(unittest.TestCase):
    """Unmodified parent against the real suites; counterexamples mutate a temporary harness copy only."""

    def harness(self, suite_file=None, transform=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        copy = Path(tmp.name) / "harness"
        shutil.copytree(HERE, copy, ignore=shutil.ignore_patterns("__pycache__"))
        if suite_file:
            path = copy / suite_file
            path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8")
        return copy

    def test_real_pass(self):
        case = OUT / "real-pass"
        proc, report, marker = parent_run(HERE, PKG, case / "evidence", timeout=1800)
        self.assertEqual((proc.returncode, report["decision"], marker), (0, "PASS", True), proc.stderr)
        for run in report["runs"]:
            data = json.loads((Path(run["out"]) / "result.json").read_bytes())
            self.assertEqual((data["suite"], data["run_id"], data["complete"]), (run["suite"], run["run_id"], True))
            print(run["suite"], len(data["methods"]), "methods", len(data["results"]), "cases", flush=True)

    def counter(self, name, suite_file, transform, reason):
        case = OUT / ("real-" + name)
        copy = self.harness(suite_file, transform)
        proc, report, marker = parent_run(copy, PKG, case / "evidence", timeout=1800)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertFalse(marker)
        self.assertEqual(report["decision"], "FAIL")
        suite = "Extra" if "extra" in suite_file else "Verify"
        run = [r for r in report["runs"] if r["suite"] == suite][0]
        self.assertEqual(run["decision"], "REJECT")
        self.assertIn(reason, run["reason"])
        transcript = Path(run["out"]).parent / "stderr.bin"
        return transcript.read_bytes()


EXTRA = "gate_tests_ud10_extra.py"
LISTING = '("releases", "diagnostics", ".staging")'
METHOD = "def test_alias_identity_unknown(self):"
ALIAS = "alias.mkdir()\n                        added ="


def once(old, new):
    def transform(text):
        if text.count(old) != 1:
            raise ValueError(old)
        return text.replace(old, new)
    return transform


A17 = {  # gate_tests_a17.py cases, reached through the parent instead of a test-side consumer
    "a17-no_wait": once("    PKG = Path(sys.argv.pop(1)).resolve()",
                        "    Extra.after_release = True\n    PKG = Path(sys.argv.pop(1)).resolve()"),
    "a17-early": once(ALIAS, "fcntl.flock(fd, fcntl.LOCK_UN)\n                        " + ALIAS),
    "a17-seeded": once("before = self.snapshot()\n        trace",
                       "if alias is not None:\n            alias.mkdir()\n        before = self.snapshot()\n        trace"),
    "a17-skip": once(METHOD, METHOD + '\n        self.skipTest("control")'),
    "a17-error": once(METHOD, METHOD + '\n        raise RuntimeError("control")'),
    "a17-missing": once(LISTING, '("releases", "diagnostics")'),
    "a17-duplicate": once(LISTING, '("releases", "diagnostics", ".staging", ".staging")'),
}
A17_REASON = {"a17-early": b"broken lock continuity", "a17-seeded": b"pre-existing alias"}

DAMAGE = """
from pathlib import Path
original_replace = Path.replace
def damage(self, dest):
    published = original_replace(self, dest)
    if published.name == "result.json":
        if MODE == "lost":
            published.unlink()
        elif MODE == "partial":
            published.write_bytes(published.read_bytes()[:40])
        else:
            published.write_bytes(b"{!}")
    return published
Path.replace = damage
"""
GAP = """
import ctypes
flock = ctypes.CDLL(None).flock
self.assertEqual(flock(fd, 8), 0)
with lock.open("r+b") as other:
    self.assertEqual(flock(other.fileno(), 6), 0)
    if MODE == "gap":
        alias.mkdir()
    self.assertEqual(flock(other.fileno(), 8), 0)
if MODE == "bare":
    alias.mkdir()
self.assertEqual(flock(fd, 6), 0)
added =""".strip()


def make_counter(name, suite_file, transform, reason):
    def test(self):
        transcript = self.counter(name, suite_file, transform, reason)
        if name in A17_REASON:
            self.assertIn(A17_REASON[name], transcript)
    return test


for _name, _transform in A17.items():
    setattr(Real, "test_" + _name.replace("-", "_"), make_counter(_name, EXTRA, _transform, "child exit 1"))
for _suite_file in ("gate_tests_ud10.py", EXTRA):  # gate_tests_a18.py inject(): damage after the atomic replace
    for _mode in ("lost", "partial", "invalid"):
        _tag = ("extra" if _suite_file == EXTRA else "verify") + "-" + _mode
        setattr(Real, "test_a18_" + _tag.replace("-", "_"), make_counter(
            "a18-" + _tag, _suite_file, lambda text, m=_mode: DAMAGE.replace("MODE", repr(m)) + text, "child exit"))
for _mode in ("gap", "bare"):  # gate_tests_a18.py inject(): lock bypass in Extra
    setattr(Real, "test_a18_extra_" + _mode, make_counter(
        "a18-extra-" + _mode, EXTRA,
        once(ALIAS, GAP.replace("MODE", repr(_mode)).replace("\n", "\n" + " " * 24)), "child exit 1"))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    OUT = Path(sys.argv[1]).absolute()
    PKG = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
    OUT.mkdir(parents=True)
    names = [StandIn] + ([Real] if PKG else [])
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in names)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    counts = dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped))
    print("PARENT-CONTROLS", json.dumps(counts), "PASS" if result.wasSuccessful() and result.testsRun else "FAIL")
    sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
