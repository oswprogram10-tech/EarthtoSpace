"""Trusted upper caller for the two UD10 suites (R2D-CALLER-INTEGRATION-01).

  python -IB ud10_parent.py PKG NEW_EVIDENCE_DIR [--timeout S] [--expect-manifest FILE] [--then CMD ARG...]
  python -IB ud10_parent.py --manifest PKG          # print the input/seal manifest to pin as FILE

This process, and only this process, launches gate_tests_ud10.py (suite Verify) and gate_tests_ud10_extra.py
(suite Extra) once each, with shell=False, a timeout, fixed arguments and a fresh UUID in UD10_RUN_ID. Each child
writes into a new directory that this process created for that run alone. The raw stdout and stderr bytes, the
child's real return code and the UUID this process generated are handed to ud10_result.consume(...,
control="full"); nothing is read back from a file to learn what was expected.

Exit 0 only when, for both suites: the child exited 0 within the timeout and left no process behind in its
group (POSIX), consume accepted the run, the report printed after the receipt equals the published result, and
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


def kill_group(proc):
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        # Kill the whole tree while the child still exists: a surviving grandchild would keep the pipes open.
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=60)
        proc.kill()


def collect(proc, timeout, record):
    """Read both pipes while waiting; a descendant still holding them after the child exits is an orphan."""
    chunks = {"stdout": [], "stderr": []}

    def pump(name):
        stream = getattr(proc, name)
        for block in iter(lambda: stream.read1(65536), b""):
            chunks[name].append(block)

    threads = [threading.Thread(target=pump, args=(name,), daemon=True) for name in chunks]
    for thread in threads:
        thread.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        record["timed_out"] = True
        kill_group(proc)
        proc.wait()
    record["returncode"] = proc.returncode
    record["ended"] = time.time()
    for thread in threads:
        thread.join(GRACE)
    held = any(thread.is_alive() for thread in threads)
    alive = group_alive(proc.pid)
    record["orphans"] = bool(held or alive) if (held or alive is not None) else None
    if held or alive:
        kill_group(proc)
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
    options = dict(start_new_session=True) if os.name == "posix" else dict(
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    proc = subprocess.Popen(cmd, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, **options)
    stdout, stderr = collect(proc, timeout, record)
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
