"""Windows process-tree controls for ud10_parent.py (E2S-B-WINJOB-FIX-01, CODEX-B-AUDIT-01 F-01).

  python -IB test_ud10_parent_winjob.py NEW_OUT [HARNESS_DIR]

Runs the parent in HARNESS_DIR (default: this directory) against stand-in Verify/Extra children that publish a
valid FULL result and differ from a clean run in how they treat their own child processes. Windows only; on any
other OS every test is skipped and the run exits 1 (a skip is never a pass).

Liveness of a stand-in descendant is judged by a heartbeat file it rewrites every 50 ms, never by its PID, so a
reused PID cannot make a dead process look alive or the other way round.

Against the unmodified 49547e3 parent the F-01 cases end in a false PASS with the follow-up executed and the
grandchild still running; that is the reproduction this file records before the fix.
"""
import importlib.util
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
WINDOWS = os.name == "nt"
SUITE_FILES = (("Verify", "gate_tests_ud10.py"), ("Extra", "gate_tests_ud10_extra.py"))

# A descendant: rewrites its heartbeat file, optionally spawns one more level, then lives for LIFE seconds.
BEAT = r'''
import os, subprocess, sys, time
from pathlib import Path
beat, life, then = Path(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
beat.with_suffix(".pid").write_text(str(os.getpid()))
start = time.monotonic()
spawned = False
while time.monotonic() - start < life:
    beat.write_text(repr(time.time()))
    if then == "spawn_late" and not spawned and time.monotonic() - start > 0.5:
        subprocess.Popen([sys.executable, __file__, str(beat) + "-late", "30", "none"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        spawned = True
    time.sleep(0.05)
'''

CHILD = r'''
import json, os, signal, subprocess, sys, time
from pathlib import Path
import runpy
r = runpy.run_path(str(Path(__file__).with_name("ud10_result.py")))
SUITE, MODE = __SUITE__, __MODE__
work = Path(os.environ["WINJOB_WORK"])
with open(work / "launch.log", "a") as f:
    f.write(SUITE + " " + MODE + "\n")
beat_py = work / "beat.py"
pkg, out = Path(sys.argv[1]), Path(sys.argv[2])
NEW_GROUP, DETACHED, BREAKAWAY = 0x00000200, 0x00000008, 0x01000000

def descendant(tag, life, then="none", pipes="closed", flags=NEW_GROUP):
    io = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if pipes == "held":
        io = dict(stdin=subprocess.DEVNULL)  # inherits this child's stdout/stderr pipes from the parent
    return subprocess.Popen([sys.executable, str(beat_py), str(work / tag), str(life), then],
                            creationflags=flags, **io)

def wait_beat(tag):
    deadline = time.monotonic() + 30
    while not (work / tag).exists():
        if time.monotonic() > deadline:
            raise SystemExit("descendant never started")
        time.sleep(0.02)

if MODE == "hang":
    descendant("gc-hang", 600)
    wait_beat("gc-hang")
    time.sleep(600)
if MODE == "gc_hang":
    p = descendant("gc-hang", 600, pipes="held")
    wait_beat("gc-hang")
    p.wait()
out.mkdir(parents=True)
expected, group, cases = r["inventory"](SUITE)
report = dict(suite=SUITE, run_id=os.environ["UD10_RUN_ID"], scope="FULL", complete=True,
              methods=sorted(expected), results=[[c, "PASS"] for c in sorted(cases)],
              NOT_RUN=[], missing=[], unexpected=[], duplicate=[])
receipt = r["publish"](out, report)
if MODE == "gc_ok":
    p = descendant("gc-ok", 0.5)
    p.wait()
elif MODE == "orphan_closed":
    descendant("gc-orphan", 30)
    wait_beat("gc-orphan")
elif MODE == "orphan_held":
    descendant("gc-orphan", 30, pipes="held")
    wait_beat("gc-orphan")
elif MODE == "orphan_detached_late":
    descendant("gc-orphan", 3, then="spawn_late", flags=NEW_GROUP | DETACHED)
    wait_beat("gc-orphan")
elif MODE == "breakaway":
    try:
        descendant("gc-escape", 30, flags=NEW_GROUP | BREAKAWAY)
        (work / "breakaway.txt").write_text("created")
        wait_beat("gc-escape")
    except OSError as exc:
        (work / "breakaway.txt").write_text("refused " + str(getattr(exc, "winerror", exc)))
elif MODE == "killed":
    descendant("gc-orphan", 30)
    wait_beat("gc-orphan")
sys.stderr.write("\n".join([receipt, json.dumps(report, indent=2), "Ran 1 test", ""]))
sys.stderr.flush()
if MODE == "killed":
    os.kill(os.getpid(), signal.SIGTERM)  # TerminateProcess(self, 15)
sys.exit(0)
'''

MARK = "import os, sys; open(os.path.join(sys.argv[1], 'FOLLOWUP_MARKER'), 'x').write('ran')"

# Load the parent under test as a module and break one Job Object step, then run its main().
INJECT = r'''
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ud10_parent", sys.argv[1])
parent = importlib.util.module_from_spec(spec)
sys.modules["ud10_parent"] = parent
spec.loader.exec_module(parent)
FAULT = sys.argv[2]
if FAULT == "assign":
    def assign(self, handle):
        raise parent.Reject("Windows job: AssignProcessToJobObject failed (injected)")
    parent.WinJob.assign = assign
elif FAULT == "create":
    def create(self):
        raise parent.Reject("Windows job: CreateJobObjectW failed (injected)")
    parent.WinJob.create = create
elif FAULT == "resume":
    def resume(self, pid):
        raise parent.Reject("Windows job: ResumeThread failed (injected)")
    parent.WinJob.resume = resume
elif FAULT == "handle_lost":
    original = parent.win_start
    def win_start(cmd, record, **popen):
        proc, job = original(cmd, record, **popen)
        time_ = __import__("time")
        deadline = time_.monotonic() + 30
        work = __import__("pathlib").Path(__import__("os").environ["WINJOB_WORK"])
        while not (work / "gc-hang").exists() and time_.monotonic() < deadline:
            time_.sleep(0.02)
        job.k32.CloseHandle(job.handle)  # handle gone behind the parent's back: KILL_ON_JOB_CLOSE fires
        return proc, job
    parent.win_start = win_start
code = parent.main(sys.argv[3:])
sys.exit(code)
'''


def beating(path, window=1.0):
    """True when the heartbeat file changes within window seconds (process alive, independent of PID)."""
    if not path.exists():
        return False
    first = path.read_bytes()
    time.sleep(window)
    return path.read_bytes() != first


class WinJobControls(unittest.TestCase):

    def setUp(self):
        if not WINDOWS:
            self.skipTest("Windows Job Object controls")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = OUT / self.id().split(".")[-1]
        self.prepare(self.root)

    def prepare(self, root):
        self.harness = root / "harness"
        self.harness.mkdir(parents=True)
        for name in ("ud10_parent.py", "ud10_result.py"):
            shutil.copy2(HARNESS / name, self.harness)
        self.pkg = root / "pkg"
        (self.pkg / "scripts").mkdir(parents=True)
        (self.pkg / "RELEASE_POLICY.json").write_text('{"policy": 1}')
        (self.pkg / "scripts" / "release_gate_v2.py").write_text("# stand-in\n")
        self.work = root / "work"
        self.work.mkdir()
        (self.work / "beat.py").write_text(BEAT)
        self.fakes()

    def fakes(self, verify="full", extra="full"):
        for suite, script in SUITE_FILES:
            mode = verify if suite == "Verify" else extra
            code = CHILD.replace("__SUITE__", repr(suite)).replace("__MODE__", repr(mode))
            (self.harness / script).write_text(code)

    def launched(self):
        log = self.work / "launch.log"
        return log.read_text().split("\n")[:-1] if log.exists() else []

    def run_parent(self, extra=(), fault=None, timeout=240, evidence=None, case=None):
        case = case or self.case
        case.mkdir(parents=True, exist_ok=True)
        evidence = evidence or case / "evidence"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        marker_dir = self.work / "marker"
        marker_dir.mkdir(exist_ok=True)
        then = ["--then", sys.executable, "-c", MARK, str(marker_dir)]
        if fault:
            (self.work / "inject.py").write_text(INJECT)
            cmd = [sys.executable, "-IB", str(self.work / "inject.py"), str(self.harness / "ud10_parent.py"), fault,
                   str(self.pkg), str(evidence), *extra, *then]
        else:
            cmd = [sys.executable, "-IB", str(self.harness / "ud10_parent.py"), str(self.pkg), str(evidence),
                   *extra, *then]
        started = time.monotonic()
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                              env=dict(os.environ, WINJOB_WORK=str(self.work)))
        elapsed = time.monotonic() - started
        report = json.loads((evidence / "PARENT.json").read_bytes()) if (evidence / "PARENT.json").exists() else None
        marker = (marker_dir / "FOLLOWUP_MARKER").exists()
        (case / "parent.stdout").write_bytes(proc.stdout)
        (case / "parent.stderr").write_bytes(proc.stderr)
        (case / "cmd.json").write_text(json.dumps([str(c) for c in cmd], ensure_ascii=False))
        line = (f"{case.name}: parent rc {proc.returncode} decision {report and report['decision']} "
                f"follow-up {'RAN' if marker else 'not run'} {elapsed:.1f}s")
        print(line, flush=True)
        with (OUT / "summary.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if marker:
            (marker_dir / "FOLLOWUP_MARKER").unlink()
        return proc, report, marker, elapsed

    def passed(self, **kw):
        proc, report, marker, elapsed = self.run_parent(**kw)
        self.assertEqual((proc.returncode, report["decision"], marker), (0, "PASS", True), proc.stderr)
        for run in report["runs"]:
            self.assertEqual(run["decision"], "ACCEPT")
            self.assertEqual(run["job"]["left_after_child_exit"], [])
            self.assertEqual(run["job"]["accounting"]["active"], 0)
            self.assertNotIn("terminated_for", run["job"])
        return report

    def failed(self, suite, reason, **kw):
        proc, report, marker, elapsed = self.run_parent(**kw)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertFalse(marker, "follow-up ran after a failed verification")
        self.assertEqual(report["decision"], "FAIL")
        runs = {r["suite"]: r for r in report["runs"]}
        self.assertEqual(runs[suite]["decision"], "REJECT")
        self.assertIn(reason, runs[suite]["reason"])
        self.assertIn(b"UD10-PARENT FAIL", proc.stdout)
        return report, runs[suite], elapsed

    def assert_dead(self, *tags):
        for tag in tags:
            self.assertFalse(beating(self.work / tag), f"{tag} still running after the parent returned")

    # 1 / 15
    def test_01_clean_pass_runs_follow_up(self):
        report = self.passed()
        self.assertEqual(self.launched(), ["Verify full", "Extra full"])
        self.assertTrue(all(r["job"]["assigned"] and r["job"]["kill_on_job_close"] for r in report["runs"]))

    # 2
    def test_02_child_waits_for_grandchild(self):
        self.fakes(verify="gc_ok", extra="gc_ok")
        for _ in range(5):  # exit ordering race: the grandchild ends just before its parent, five times
            report = self.passed(case=self.case / f"run{_}", evidence=self.case / f"run{_}" / "evidence")
            self.assertTrue(all(r["job"]["accounting"]["total"] == 2 for r in report["runs"]))

    # 3 (F-01)
    def test_03_orphan_with_closed_pipes(self):
        self.fakes(verify="orphan_closed")
        report, run, _ = self.failed("Verify", "left processes running")
        self.assertTrue(run["orphans"])
        self.assertEqual(len(run["job"]["left_after_child_exit"]), 1)
        self.assertEqual(run["job"]["terminated_for"], ["orphans"])
        self.assert_dead("gc-orphan")

    # 4
    def test_04_orphan_holding_pipes(self):
        self.fakes(extra="orphan_held")
        report, run, elapsed = self.failed("Extra", "left processes running")
        self.assertLess(elapsed, 30, "no 60 s wait for pipes held by a grandchild")
        self.assert_dead("gc-orphan")

    # 5
    def test_05_detached_grandchild_spawns_after_child_exit(self):
        self.fakes(verify="orphan_detached_late")
        report, run, _ = self.failed("Verify", "left processes running")
        time.sleep(1.5)  # the late great-grandchild would have been created by now if anything survived
        self.assert_dead("gc-orphan", "gc-orphan-late")

    def test_05b_breakaway_is_refused(self):
        self.fakes(verify="breakaway")
        report = self.passed()
        self.assertTrue((self.work / "breakaway.txt").read_text().startswith("refused"),
                        "a descendant left the job with CREATE_BREAKAWAY_FROM_JOB")
        self.assert_dead("gc-escape")

    # 6
    def test_06_child_killed(self):
        self.fakes(extra="killed")
        report, run, _ = self.failed("Extra", "child exit 15")
        self.assertTrue(run["orphans"])
        self.assert_dead("gc-orphan")

    # 7
    def test_07_parent_timeout_kills_tree(self):
        self.fakes(verify="hang")
        report, run, elapsed = self.failed("Verify", "timeout", extra=("--timeout", "4"))
        self.assertTrue(run["timed_out"])
        self.assertIn("timeout", run["job"]["terminated_for"])
        self.assertEqual(run["job"]["accounting"]["active"], 0)
        self.assert_dead("gc-hang")

    # 8
    def test_08_grandchild_timeout(self):
        self.fakes(extra="gc_hang")
        report, run, elapsed = self.failed("Extra", "timeout", extra=("--timeout", "4"))
        self.assertLess(elapsed, 60)
        self.assert_dead("gc-hang")

    # 9
    def test_09_job_assignment_failure(self):
        report, run, _ = self.failed("Verify", "AssignProcessToJobObject failed", fault="assign")
        self.assertEqual(self.launched(), [], "a child ran outside a job")
        self.assertIsNone(run["returncode"])

    def test_09b_job_creation_failure(self):
        report, run, _ = self.failed("Extra", "CreateJobObjectW failed", fault="create")
        self.assertEqual(self.launched(), [])

    def test_09c_resume_failure_kills_suspended_child(self):
        report, run, _ = self.failed("Verify", "ResumeThread failed", fault="resume")
        self.assertEqual(self.launched(), [])

    # 10
    def test_10_job_handle_lost(self):
        self.fakes(verify="hang")
        report, run, _ = self.failed("Verify", "", fault="handle_lost", extra=("--timeout", "60"))
        self.assertIn("winerror 6", run.get("collect_error", ""), "a lost job handle must be reported")
        self.assert_dead("gc-hang")

    def test_10b_parent_killed_kills_tree(self):
        self.fakes(verify="hang")
        evidence = self.case / "evidence"
        self.case.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([sys.executable, "-IB", str(self.harness / "ud10_parent.py"), str(self.pkg),
                                 str(evidence), "--then", sys.executable, "-c", MARK, str(self.work)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=dict(os.environ, WINJOB_WORK=str(self.work)))
        deadline = time.monotonic() + 60
        while not beating(self.work / "gc-hang", 0.2):
            self.assertLess(time.monotonic(), deadline, "grandchild never started")
        proc.kill()  # TerminateProcess on the parent: its job handle closes with it
        proc.wait()
        time.sleep(0.5)
        self.assert_dead("gc-hang")
        self.assertFalse((self.work / "FOLLOWUP_MARKER").exists())

    # 11
    def test_11_back_to_back_runs(self):
        pids = []
        for i in range(12):
            mode = "orphan_closed" if i % 3 == 2 else "full"
            self.fakes(verify=mode)
            case = self.case / f"run{i:02d}"
            proc, report, marker, _ = self.run_parent(case=case)
            expected = (1, "FAIL", False) if mode != "full" else (0, "PASS", True)
            self.assertEqual((proc.returncode, report["decision"], marker), expected, f"run {i} {mode}")
            if mode != "full":
                self.assert_dead("gc-orphan")
                (self.work / "gc-orphan").unlink()
            pids += [pid for r in report["runs"] for pid in r["job"].get("left_after_child_exit", [])]
        (self.case / "orphan_pids.json").write_text(json.dumps(pids))

    # 12
    def test_12_korean_and_space_path(self):
        base = self.root / "한글 경로 공백 (테스트)"
        self.prepare(base)
        self.passed(evidence=self.case / "증빙 폴더" / "evidence")
        self.fakes(verify="orphan_closed")
        self.failed("Verify", "left processes running", evidence=self.case / "증빙 폴더 2" / "evidence")
        self.assert_dead("gc-orphan")

    # 13
    def test_13_path_longer_than_260(self):
        base = self.root
        while len(str(base)) < 300:
            base = base / ("긴경로-long-path-segment-" + str(len(str(base))))
        self.prepare(base)
        evidence = base / "evidence-더-긴-경로"
        self.assertGreater(len(str(evidence)), 260)
        self.assertGreater(len(str(self.harness / "gate_tests_ud10_extra.py")), 260)
        self.passed(evidence=evidence)
        self.fakes(extra="orphan_held")
        self.failed("Extra", "left processes running", evidence=base / "evidence-2")
        self.assert_dead("gc-orphan")

    # nested jobs: the parent itself runs inside an outer kill-on-close job without breakaway
    def test_16_parent_inside_outer_job(self):
        spec = importlib.util.spec_from_file_location("ud10_parent_outer", self.harness / "ud10_parent.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        record = {}
        evidence = self.case / "evidence"
        self.case.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-IB", str(self.harness / "ud10_parent.py"), str(self.pkg), str(evidence),
               "--then", sys.executable, "-c", MARK, str(self.work)]
        proc, outer = module.win_start(cmd, record, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       env=dict(os.environ, WINJOB_WORK=str(self.work)))
        try:
            out, err = proc.communicate(timeout=240)
        finally:
            outer.close()
        report = json.loads((evidence / "PARENT.json").read_bytes())
        self.assertEqual((proc.returncode, report["decision"]), (0, "PASS"), err)
        self.assertTrue(all(r["parent_in_job"] for r in report["runs"]), "parent did not see its outer job")
        self.assertTrue((self.work / "FOLLOWUP_MARKER").exists())


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    OUT = Path(sys.argv[1]).absolute()
    HARNESS = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else HERE
    OUT.mkdir(parents=True)
    (OUT / "harness.json").write_text(json.dumps({
        name: __import__("hashlib").sha256((HARNESS / name).read_bytes()).hexdigest()
        for name in ("ud10_parent.py", "ud10_result.py")} | {"harness": str(HARNESS)}, ensure_ascii=False))
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WinJobControls)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    counts = dict(run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped))
    ok = result.wasSuccessful() and result.testsRun and not result.skipped
    print("WINJOB-CONTROLS", json.dumps(counts), "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
