"""Trusted upper caller for the two UD10 suites (R2D-CALLER-INTEGRATION-01).

  python -IB ud10_parent.py PKG NEW_EVIDENCE_DIR [--timeout S] [--expect-manifest FILE] [--then CMD ARG...]
  python -IB ud10_parent.py --manifest PKG          # print the input/seal manifest to pin as FILE

This process, and only this process, launches gate_tests_ud10.py (suite Verify) and gate_tests_ud10_extra.py
(suite Extra) once each, with shell=False, a timeout, fixed arguments and a fresh UUID in UD10_RUN_ID. Each child
writes into a new directory that this process created for that run alone. The raw stdout and stderr bytes, the
child's real return code and the UUID this process generated are handed to ud10_result.consume(...,
control="full"); nothing is read back from a file to learn what was expected.

Exit 0 only when, for both suites: the child exited 0 within the timeout and left no process behind in its
group (POSIX) or job (Windows Job Object), consume accepted the run, the report printed after the receipt equals the published result, and
the input/seal manifest (every entry under PKG plus the harness files) is identical before and after the child
and, with --expect-manifest, identical to the pinned list. Any other outcome, including an error in this
process, exits non-zero. --then runs only after all of that, as a list (shell=False), and its exit status is
propagated; a failed verification never reaches it. A zero exit never grants deployment or approval.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
SUITES = (("Verify", "gate_tests_ud10.py"), ("Extra", "gate_tests_ud10_extra.py"))
HARNESS = ("ud10_parent.py", "ud10_result.py") + tuple(script for _, script in SUITES)
TIMEOUT = 900.0
GRACE = 5.0  # seconds the pipes may stay open after the child itself exited
RECEIPT = b"UD10-SHA256 "


class Reject(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tree(root):
    """Every entry under root without following links: regular files hashed, links by target."""
    entries = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(dirs + files):
            path = os.path.join(current, name)
            key = Path(path).relative_to(root).as_posix()
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                entries[key] = "link:" + os.readlink(path)
            elif stat.S_ISDIR(mode):
                entries[key] = "dir"
            elif stat.S_ISREG(mode):
                with open(path, "rb") as f:
                    entries[key] = "sha256:" + digest(f.read())
            else:
                entries[key] = "other:" + oct(stat.S_IFMT(mode))
    return entries


def manifest(pkg):
    harness = {}
    for name in HARNESS:
        with open(HERE / name, "rb") as f:
            harness[name] = "sha256:" + digest(f.read())
    return {"pkg": tree(pkg), "harness": harness}


def compare(expected, actual):
    """Added, removed and replaced entries per section; empty when identical."""
    delta = {}
    for section in sorted(set(expected) | set(actual)):
        a, b = expected.get(section, {}), actual.get(section, {})
        found = dict(added=sorted(b.keys() - a.keys()), removed=sorted(a.keys() - b.keys()),
                     changed=sorted(k for k in a.keys() & b.keys() if a[k] != b[k]))
        if any(found.values()):
            delta[section] = found
    return delta


def echoed(transcript, raw):
    """The JSON the child printed right after its single receipt must be the published result."""
    start = transcript.index(RECEIPT)
    text = transcript[start:].decode("utf-8", errors="replace")
    body = text.index("{")
    printed, _ = json.JSONDecoder().raw_decode(text, body)
    if printed != json.loads(raw):
        raise Reject("printed report differs from result.json")


class WinJob:
    """Windows Job Object holding one suite child and every process it creates (B-WINJOB-FIX-01, F-01).

    The child is created suspended, assigned to a new job with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE and no
    breakaway permission, and resumed only after the assignment succeeded, so none of its code (and none of its
    descendants) runs outside the job. Membership is inherited by every process created inside the job,
    including processes created after the child itself exited. Any failure to create, configure, assign, query
    or terminate the job raises Reject: there is no fallback to the untracked CREATE_NEW_PROCESS_GROUP mode.
    Closing the last job handle, including when this parent dies, kills everything still in the job.
    """

    CREATE_SUSPENDED = 0x00000004
    KILL_ON_JOB_CLOSE = 0x00002000
    BREAKAWAY_OK = 0x00000800
    SILENT_BREAKAWAY_OK = 0x00001000
    BASIC_ACCOUNTING = 1
    BASIC_PROCESS_ID_LIST = 3
    EXTENDED_LIMIT = 9
    TERMINATED_EXIT_CODE = 0xE0D10001  # exit code of processes killed by this parent through the job
    _api = None

    @classmethod
    def api(cls):
        if cls._api is None:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)

            class BasicLimit(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IoCounters(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOperationCount", "WriteOperationCount",
                            "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class ExtendedLimit(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

            class Accounting(ctypes.Structure):
                _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                            ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                            ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                            ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

            class ThreadEntry(ctypes.Structure):
                _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                            ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
                            ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG), ("dwFlags", wintypes.DWORD)]

            sigs = {
                "CreateJobObjectW": (wintypes.HANDLE, [ctypes.c_void_p, wintypes.LPCWSTR]),
                "SetInformationJobObject": (wintypes.BOOL, [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                            wintypes.DWORD]),
                "QueryInformationJobObject": (wintypes.BOOL, [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                              wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]),
                "AssignProcessToJobObject": (wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE]),
                "TerminateJobObject": (wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]),
                "IsProcessInJob": (wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE,
                                                   ctypes.POINTER(wintypes.BOOL)]),
                "TerminateProcess": (wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]),
                "GetCurrentProcess": (wintypes.HANDLE, []),
                "CloseHandle": (wintypes.BOOL, [wintypes.HANDLE]),
                "CreateToolhelp32Snapshot": (wintypes.HANDLE, [wintypes.DWORD, wintypes.DWORD]),
                "Thread32First": (wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]),
                "Thread32Next": (wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]),
                "OpenThread": (wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
                "ResumeThread": (wintypes.DWORD, [wintypes.HANDLE]),
            }
            for name, (restype, argtypes) in sigs.items():
                fn = getattr(k32, name)
                fn.restype, fn.argtypes = restype, argtypes
            cls._api = dict(ctypes=ctypes, wintypes=wintypes, k32=k32, BasicLimit=BasicLimit,
                            ExtendedLimit=ExtendedLimit, Accounting=Accounting, ThreadEntry=ThreadEntry)
        return cls._api

    def __init__(self):
        self.handle = None
        self.closed = False
        self.terminated = False
        api = self.api()
        self.k32, self.ctypes = api["k32"], api["ctypes"]

    def fail(self, what):
        raise Reject(f"Windows job: {what} failed (winerror {self.ctypes.get_last_error()})")

    @classmethod
    def parent_in_job(cls):
        api = cls.api()
        flag = api["wintypes"].BOOL()
        if not api["k32"].IsProcessInJob(api["k32"].GetCurrentProcess(), None, api["ctypes"].byref(flag)):
            return None
        return bool(flag.value)

    def create(self):
        handle = self.k32.CreateJobObjectW(None, None)
        if not handle:
            self.fail("CreateJobObjectW")
        self.handle = handle
        info = self.api()["ExtendedLimit"]()
        info.BasicLimitInformation.LimitFlags = self.KILL_ON_JOB_CLOSE  # no BREAKAWAY_OK / SILENT_BREAKAWAY_OK
        if not self.k32.SetInformationJobObject(handle, self.EXTENDED_LIMIT, self.ctypes.byref(info),
                                                self.ctypes.sizeof(info)):
            self.fail("SetInformationJobObject(KILL_ON_JOB_CLOSE)")
        check = self.api()["ExtendedLimit"]()
        if not self.k32.QueryInformationJobObject(handle, self.EXTENDED_LIMIT, self.ctypes.byref(check),
                                                  self.ctypes.sizeof(check), None):
            self.fail("QueryInformationJobObject(limits)")
        flags = check.BasicLimitInformation.LimitFlags
        if not flags & self.KILL_ON_JOB_CLOSE or flags & (self.BREAKAWAY_OK | self.SILENT_BREAKAWAY_OK):
            raise Reject(f"Windows job: unexpected limit flags {flags:#x}")
        return self

    def assign(self, proc_handle):
        if not self.k32.AssignProcessToJobObject(self.handle, proc_handle):
            self.fail("AssignProcessToJobObject")
        member = self.api()["wintypes"].BOOL()
        if not self.k32.IsProcessInJob(proc_handle, self.handle, self.ctypes.byref(member)) or not member.value:
            self.fail("IsProcessInJob after assignment")

    def resume(self, pid):
        """Resume the single primary thread of a process created with CREATE_SUSPENDED."""
        api = self.api()
        snap = self.k32.CreateToolhelp32Snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD
        if not snap or snap == api["wintypes"].HANDLE(-1).value:
            self.fail("CreateToolhelp32Snapshot")
        threads = []
        try:
            entry = api["ThreadEntry"]()
            entry.dwSize = self.ctypes.sizeof(entry)
            ok = self.k32.Thread32First(snap, self.ctypes.byref(entry))
            while ok:
                if entry.th32OwnerProcessID == pid:
                    threads.append(entry.th32ThreadID)
                ok = self.k32.Thread32Next(snap, self.ctypes.byref(entry))
        finally:
            self.k32.CloseHandle(snap)
        if len(threads) != 1:
            raise Reject(f"Windows job: suspended child has {len(threads)} threads, expected 1")
        thread = self.k32.OpenThread(0x0002, False, threads[0])  # THREAD_SUSPEND_RESUME
        if not thread:
            self.fail("OpenThread")
        try:
            if self.k32.ResumeThread(thread) != 1:  # previous suspend count must be exactly 1
                self.fail("ResumeThread")
        finally:
            self.k32.CloseHandle(thread)

    def accounting(self):
        info = self.api()["Accounting"]()
        if self.closed or not self.k32.QueryInformationJobObject(
                self.handle, self.BASIC_ACCOUNTING, self.ctypes.byref(info), self.ctypes.sizeof(info), None):
            self.fail("QueryInformationJobObject(accounting)")
        return dict(active=info.ActiveProcesses, total=info.TotalProcesses,
                    terminated=info.TotalTerminatedProcesses)

    def pids(self):
        """Process ids still assigned to the job (any process created inside it, at any depth)."""
        c, wintypes = self.ctypes, self.api()["wintypes"]
        size = 64
        while True:
            class ProcessIdList(c.Structure):  # JOBOBJECT_BASIC_PROCESS_ID_LIST with room for `size` ids
                _fields_ = [("NumberOfAssignedProcesses", wintypes.DWORD),
                            ("NumberOfProcessIdsInList", wintypes.DWORD), ("ProcessIdList", c.c_size_t * size)]

            buf = ProcessIdList()
            if self.closed:
                self.fail("QueryInformationJobObject(process list) on a closed job")
            ok = self.k32.QueryInformationJobObject(self.handle, self.BASIC_PROCESS_ID_LIST, c.byref(buf),
                                                    c.sizeof(buf), None)
            if ok:
                listed = int(buf.NumberOfProcessIdsInList)
                if listed >= int(buf.NumberOfAssignedProcesses):
                    return sorted(int(buf.ProcessIdList[i]) for i in range(listed))
            elif c.get_last_error() != 234:  # ERROR_MORE_DATA
                self.fail("QueryInformationJobObject(process list)")
            size *= 4
            if size > 1 << 20:
                raise Reject("Windows job: process list does not fit")

    def terminate(self):
        self.terminated = True
        if not self.k32.TerminateJobObject(self.handle, self.TERMINATED_EXIT_CODE):
            self.fail("TerminateJobObject")

    def drain(self, timeout):
        """Wait until no process is left in the job; True when empty within timeout."""
        deadline = time.monotonic() + timeout
        while True:
            if self.accounting()["active"] == 0:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def close(self):
        if self.handle and not self.closed:
            self.closed = True
            self.k32.CloseHandle(self.handle)  # KILL_ON_JOB_CLOSE: anything left in the job dies here


def win_start(cmd, record, **popen):
    """Start cmd suspended, put it in a new kill-on-close job, then let it run. Fail closed on any error."""
    record["parent_in_job"] = WinJob.parent_in_job()
    job = WinJob().create()
    popen["creationflags"] = popen.get("creationflags", 0) | WinJob.CREATE_SUSPENDED
    try:
        proc = subprocess.Popen(cmd, **popen)
    except BaseException:
        job.close()
        raise
    try:
        job.assign(int(proc._handle))
        job.resume(proc.pid)
    except BaseException:
        # Never let an unassigned or half-started child run: kill it while it is still suspended.
        job.k32.TerminateProcess(int(proc._handle), WinJob.TERMINATED_EXIT_CODE)
        job.close()
        proc.wait()
        for stream in (proc.stdout, proc.stderr):
            if stream:
                stream.close()
        raise
    record["job"] = dict(assigned=True, kill_on_job_close=True, breakaway=False)
    return proc, job


def group_alive(pid):
    if os.name != "posix":
        return None
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_group(proc, job=None):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        # The job holds the child and every descendant, also after the child exited (no PID lookups).
        job.terminate()


def job_after_exit(proc, job, record):
    """Right after the child exited: anything else still in its job is an orphan, whatever its pipes."""
    info = record["job"]
    try:
        left = [pid for pid in job.pids() if pid != proc.pid]  # the child's PID cannot be reused: handle open
        info["left_after_child_exit"] = left
        if left:
            info.setdefault("terminated_for", []).append("orphans")
            job.terminate()
        if not job.drain(30.0):
            record["collect_error"] = "processes still in the job after terminate"
        info["accounting"] = job.accounting()
    except Reject as exc:
        record["collect_error"] = str(exc)
        left = [None]
    return bool(left)


def collect(proc, timeout, record, job=None):
    """Read both pipes while waiting; a descendant still holding them after the child exits is an orphan.

    On Windows (job given) a descendant is an orphan when it is still in the child's job once the child
    exited, whether or not it closed the pipes; the job is then terminated as a whole.
    """
    chunks = {"stdout": [], "stderr": []}

    def pump(name):
        stream = getattr(proc, name)
        for block in iter(lambda: stream.read1(65536), b""):
            chunks[name].append(block)

    def stop():
        try:
            kill_group(proc, job)
        except Reject as exc:  # Windows only: the job can no longer be terminated; the run is rejected anyway
            record["collect_error"] = str(exc)
            proc.kill()

    threads = [threading.Thread(target=pump, args=(name,), daemon=True) for name in chunks]
    for thread in threads:
        thread.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        record["timed_out"] = True
        if job is not None:
            record["job"].setdefault("terminated_for", []).append("timeout")
        stop()
        proc.wait()
    record["returncode"] = proc.returncode
    record["ended"] = time.time()
    if job is not None:
        alive = job_after_exit(proc, job, record)
    for thread in threads:
        thread.join(GRACE)
    held = any(thread.is_alive() for thread in threads)
    if job is None:
        alive = group_alive(proc.pid)
    record["orphans"] = bool(held or alive) if (held or alive is not None) else None
    if held or alive:
        stop()
        for thread in threads:
            thread.join(60)
        if any(thread.is_alive() for thread in threads):
            record["collect_error"] = "output pipes still open after kill"
    return b"".join(chunks["stdout"]), b"".join(chunks["stderr"])


def launch(suite, script, pkg, evidence, timeout, consume, before):
    run_id = uuid.uuid4().hex
    run_dir = evidence / f"{suite}-{run_id}"
    run_dir.mkdir(mode=0o700)
    out = run_dir / "out"
    cmd = [sys.executable, "-IB", str(HERE / script), str(pkg), str(out)]
    env = dict(os.environ, UD10_RUN_ID=run_id)
    record = dict(suite=suite, run_id=run_id, cmd=cmd, out=str(out), timeout=timeout,
                  started=time.time(), returncode=None, timed_out=False, orphans=None)
    popen = dict(shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    job = None
    if os.name == "posix":
        proc = subprocess.Popen(cmd, start_new_session=True, **popen)
    else:
        try:
            proc, job = win_start(cmd, record, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **popen)
        except Exception as exc:  # job unavailable: the child never ran; no fallback to an untracked launch
            record.update(decision="REJECT", reason=f"{type(exc).__name__}: {exc}")
            return record
    try:
        stdout, stderr = collect(proc, timeout, record, job)
    finally:
        if job is not None:
            job.close()
    for name, data in (("stdout", stdout), ("stderr", stderr)):
        (run_dir / (name + ".bin")).write_bytes(data)
        record[name + "_sha256"] = digest(data)
        record[name + "_bytes"] = len(data)
    try:
        if record["timed_out"]:
            raise Reject(f"timeout after {timeout}s")
        if proc.returncode != 0:
            raise Reject(f"child exit {proc.returncode}")
        if record["orphans"]:
            raise Reject("child left processes running in its group or holding its output")
        if record.get("collect_error"):
            raise Reject(record["collect_error"])
        transcript = stdout + b"\n" + stderr
        data = consume(out, suite, run_id, proc.returncode, transcript, control="full")
        echoed(transcript, (out / "result.json").read_bytes())
        if data["scope"] != "FULL" or data["complete"] is not True:
            raise Reject("result is not a complete FULL run")
        after = manifest(pkg)
        record["inputs_delta"] = compare(before, after)
        if record["inputs_delta"]:
            raise Reject("inputs or seal changed during the run")
        record["result_sha256"] = digest((out / "result.json").read_bytes())
        record["decision"] = "ACCEPT"
    except Exception as exc:
        record["decision"] = "REJECT"
        record["reason"] = f"{type(exc).__name__}: {exc}"
    return record


def write_once(path, document):
    raw = json.dumps(document, indent=2, sort_keys=True, allow_nan=False).encode("utf-8")
    with open(path, "xb") as f:
        f.write(raw)
    if path.read_bytes() != raw:
        raise OSError(f"{path} changed after writing")
    return digest(raw)


def verify(pkg, evidence, timeout, expected=None):
    consume = runpy.run_path(str(HERE / "ud10_result.py"))["consume"]
    before = manifest(pkg)
    write_once(evidence / "INPUTS.json", dict(python=sys.version, executable=sys.executable, pkg=str(pkg),
                                              manifest=before))
    report = dict(pkg=str(pkg), evidence=str(evidence), inputs_sha256=digest(
        json.dumps(before, sort_keys=True).encode()), runs=[], NOT_RUN=[])
    if expected is not None:
        report["expected_delta"] = compare(expected, before)
        if report["expected_delta"]:
            report["NOT_RUN"] = [suite for suite, _ in SUITES]
            report["reason"] = "inputs differ from the pinned manifest"
    if not report["NOT_RUN"]:
        for suite, script in SUITES:
            report["runs"].append(launch(suite, script, pkg, evidence, timeout, consume, before))
    final = manifest(pkg)
    report["final_delta"] = compare(before, final)
    report["complete"] = (not report["NOT_RUN"] and not report["final_delta"]
                          and [r["suite"] for r in report["runs"]] == [s for s, _ in SUITES]
                          and all(r["decision"] == "ACCEPT" for r in report["runs"]))
    report["decision"] = "PASS" if report["complete"] else "FAIL"
    return report


def follow_up(command, evidence, receipt):
    env = dict(os.environ, UD10_PARENT_RESULT=str(evidence / "PARENT.json"), UD10_PARENT_SHA256=receipt)
    started = time.time()
    try:
        proc = subprocess.run(command, shell=False, env=env, stdin=subprocess.DEVNULL)
        code = proc.returncode
    except OSError as exc:
        code = None
        print(f"follow-up could not start: {exc}", file=sys.stderr)
    write_once(evidence / "FOLLOWUP.json", dict(cmd=command, returncode=code, started=started, ended=time.time(),
                                                parent_sha256=receipt))
    return code if isinstance(code, int) and code > 0 else (0 if code == 0 else 1)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--manifest"]:
        if len(argv) != 2:
            print("usage: ud10_parent.py --manifest PKG", file=sys.stderr)
            return 2
        print(json.dumps(manifest(Path(argv[1]).resolve()), indent=2, sort_keys=True))
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pkg")
    parser.add_argument("evidence")
    parser.add_argument("--timeout", type=float, default=TIMEOUT)
    parser.add_argument("--expect-manifest")
    parser.add_argument("--then", nargs=argparse.REMAINDER, default=None)
    args = parser.parse_args(argv)
    if args.then is not None and not args.then:
        parser.error("--then needs a command")
    if not args.timeout > 0:
        parser.error("--timeout must be positive")
    pkg = Path(args.pkg).resolve()
    if not pkg.is_dir():
        parser.error(f"PKG is not a directory: {pkg}")
    expected = None
    if args.expect_manifest:
        expected = json.loads(Path(args.expect_manifest).read_bytes())
    evidence = Path(args.evidence).absolute()
    evidence.mkdir(mode=0o700)  # must be new: never reuse an earlier run's directory
    report = verify(pkg, evidence, args.timeout, expected)
    receipt = write_once(evidence / "PARENT.json", report)
    for run in report["runs"]:
        print(run["suite"], run["run_id"], "rc", run["returncode"], run["decision"], run.get("reason", ""))
    for suite in report["NOT_RUN"]:
        print(suite, "NOT_RUN", report.get("reason", ""))
    print("UD10-PARENT", report["decision"], receipt)
    if not report["complete"]:
        return 1
    if args.then:
        return follow_up(args.then, evidence, receipt)
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit:
        raise
    except BaseException as exc:
        print(f"UD10-PARENT FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 1
    sys.exit(code)
