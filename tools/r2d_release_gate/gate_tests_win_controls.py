"""R2D-WIN-OBSERVER-01 end-to-end controls on Windows NTFS: python -IB gate_tests_win_controls.py PKG NEW_DIR [REPEAT]

Windows counterparts of gate_tests_a17.py / gate_tests_a18.py. Each case runs an isolated copy of
gate_tests_ud10_extra.py (with win_lock_observer.py and ud10_result.py) as a fresh child with its own UD10_RUN_ID,
then judges the child's exit code, stdout and published result.json:
  A17   full / no_wait / early / seeded / skip / error / missing / duplicate / selected / duplicate_method,
        through ud10_result.consume (the same contract the parent consumes)
  A18   gap / bare (raw kernel32 unlock that bypasses every Python hook) and lost / partial / invalid result
        files damaged after publication; C1 consumer rejections through gate_tests_a18.check
  WIN   kill_child (verifier killed while it holds the lock), kill_witness, witness_skip (observer never armed),
        swap (path swap during the wait, refused by NTFS sharing: must stay refused and the trial must still pass),
        neighbor (unrelated names in ROOT during the wait: must not fail), repeat (REPEAT clean full runs)
Every verifier and witness PID found in the evidence must be gone afterwards (no orphan).
"""
import ctypes
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
EXTRA = HERE / "gate_tests_ud10_extra.py"
ALIAS = "alias.mkdir()\n                        added ="
IND = "\n" + " " * 24
ALIAS_T = "Extra.test_alias_added_while_waiting"
CLEAN_T = "Extra.test_contention_clean"
ROWS = []


def alive(pid):
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
    k32.CloseHandle(ctypes.c_void_p(h))
    return code.value == 259


def fault(code):
    return code.strip().replace("\n", IND)


WIN_FAULTS = {
    "early": "import msvcrt\nos.lseek(fd, 0, os.SEEK_SET)\nmsvcrt.locking(fd, msvcrt.LK_UNLCK, 1)",
    "gap": """
import ctypes, msvcrt
k32 = ctypes.WinDLL("kernel32")
k32.UnlockFile.argtypes = k32.LockFile.argtypes = [ctypes.c_void_p] + [ctypes.c_uint32] * 4
mine = msvcrt.get_osfhandle(fd)
self.assertTrue(k32.UnlockFile(mine, 0, 0, 1, 0))
with lock.open("r+b", buffering=0) as other:
    theirs = msvcrt.get_osfhandle(other.fileno())
    got = k32.LockFile(theirs, 0, 0, 1, 0)
    print("GAP other-handle lock", got, flush=True)
    alias.mkdir()
    if got:
        k32.UnlockFile(theirs, 0, 0, 1, 0)
print("GAP relock", k32.LockFile(mine, 0, 0, 1, 0), flush=True)
added =""",
    "bare": """
import ctypes, msvcrt
k32 = ctypes.WinDLL("kernel32")
k32.UnlockFile.argtypes = k32.LockFile.argtypes = [ctypes.c_void_p] + [ctypes.c_uint32] * 4
mine = msvcrt.get_osfhandle(fd)
self.assertTrue(k32.UnlockFile(mine, 0, 0, 1, 0))
alias.mkdir()
print("BARE relock", k32.LockFile(mine, 0, 0, 1, 0), flush=True)
added =""",
    "swap": """
for attempt in ("rename", "replace", "unlink"):
    try:
        if attempt == "rename":
            lock.rename(lock.with_name("away"))
        elif attempt == "replace":
            other = lock.with_name("impostor")
            other.write_bytes(b"")
            try:
                os.replace(other, lock)
            finally:
                if other.exists():
                    other.unlink()
        else:
            lock.unlink()
    except PermissionError as exc:
        print("OS_BLOCKED", attempt, exc.winerror, flush=True)
    else:
        raise AssertionError("path swap was not refused: " + attempt)
alias.mkdir()
added =""",
    "neighbor": """
scratch = lock.with_name("neighbor.tmp")
scratch.write_bytes(b"x")
scratch.rename(lock.with_name("neighbor.moved"))
lock.with_name("neighbor.moved").unlink()
alias.mkdir()
added =""",
}
LINE_FAULTS = {
    "kill_child": ("kernel.arm(2)\n", "kernel.arm(2)\n                    child.kill()\n"),
    "kill_witness": ("kernel.arm(1)\n", "kernel.arm(1)\n                    kernel.proc.kill()\n"),
    "witness_skip": ("kernel.arm(1)\n", "pass  # witness never armed\n"),
}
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


def prepare(tmp, source):
    for name in ("ud10_result.py", "win_lock_observer.py"):
        shutil.copy(HERE / name, tmp)
    script = Path(tmp) / EXTRA.name
    script.write_text(source, encoding="utf-8", newline="\n")
    return script


def launch(script, pkg, dest, args=(), pre=()):
    run_id = uuid.uuid4().hex
    cmd = [sys.executable, "-IB", str(script), *pre, str(pkg), str(dest), *args]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600,
                          env=dict(os.environ, UD10_RUN_ID=run_id))
    dest.with_suffix(".log").write_bytes(proc.stdout)
    return run_id, proc, cmd


def orphans(dest):
    pids = set()
    for f in Path(dest).glob("*.json"):
        if f.name == "result.json":
            continue
        for rec in json.loads(f.read_text(encoding="utf-8")):
            for key in ("verifier_pid",):
                if rec.get(key):
                    pids.add(rec[key])
            if rec.get("kernel_watch", {}).get("witness_pid"):
                pids.add(rec["kernel_watch"]["witness_pid"])
    return sorted(p for p in pids if alive(p)), sorted(pids)


def row(case, ok, rc, detail, dest, cmd):
    left, pids = orphans(dest) if Path(dest).is_dir() else ([], [])
    ok = ok and not left
    ROWS.append(dict(case=case, verdict="DETECTED_AS_EXPECTED" if ok else "UNEXPECTED", rc=rc, detail=detail,
                     pids=pids, orphans=left, cmd=[str(c) for c in cmd]))
    print(case, "OK" if ok else "UNEXPECTED", rc, detail, "orphans", left, flush=True)
    if not ok:
        raise AssertionError((case, rc, detail, left))


def a17(pkg, out, original, consume):
    listing = '("releases", "diagnostics", ".staging")'
    method = "def test_alias_identity_unknown(self):"
    cases = [
        ("full", "", "", [], ()),
        ("no_wait", "", "", [], ("--after-release",)),
        ("early", ALIAS, fault(WIN_FAULTS["early"]) + IND + ALIAS, [], ()),
        ("seeded", "before = self.snapshot()\n        trace", "if alias is not None:\n"
         "            alias.mkdir()\n        before = self.snapshot()\n        trace", [], ()),
        ("skip", method, method + '\n        self.skipTest("control")', [], ()),
        ("error", method, method + '\n        raise RuntimeError("control")', [], ()),
        ("missing", listing, '("releases", "diagnostics")', [], ()),
        ("duplicate", listing, '("releases", "diagnostics", ".staging", ".staging")', [], ()),
        ("selected", "", "", [CLEAN_T], ()),
        ("duplicate_method", "", "", [CLEAN_T] * 2, ()),
    ]
    reason = {"early": b"broken lock continuity", "seeded": b"pre-existing alias"}
    for name, old, new, args, pre in cases:
        if old and original.count(old) != 1:
            raise ValueError(old)
        with tempfile.TemporaryDirectory() as tmp:
            script = prepare(tmp, original.replace(old, new) if old else original)
            dest = out / ("a17-" + name)
            run_id, proc, cmd = launch(script, pkg, dest, args, pre)
            data = consume(dest, "Extra", run_id, proc.returncode, proc.stdout, control=name)
            ok = name not in reason or reason[name] in proc.stdout
            row("A17-" + name, ok, proc.returncode, data["results"], dest, cmd)


def a18(pkg, out, original):
    for mode in ("gap", "bare", "lost", "partial", "invalid"):
        if mode in ("gap", "bare"):
            source = original.replace(ALIAS, fault(WIN_FAULTS[mode]))
        else:
            source = DAMAGE.replace("MODE", repr(mode)) + original
        with tempfile.TemporaryDirectory() as tmp:
            script = prepare(tmp, source)
            dest = out / ("a18-" + mode)
            run_id, proc, cmd = launch(script, pkg, dest)
            want = {"lost": b"FileNotFoundError", "partial": b"JSONDecodeError",
                    "invalid": b"JSONDecodeError"}.get(mode, b"broken lock continuity")
            ok = proc.returncode == 1 and want in proc.stdout
            detail = want.decode()
            if mode in ("gap", "bare"):
                data = json.loads((dest / "result.json").read_bytes())
                ok = ok and not data["complete"] and [ALIAS_T, "FAIL"] in data["results"]
                detail = [r for r in data["results"] if r[0] in (ALIAS_T, CLEAN_T)]
            row("A18-" + mode, ok, proc.returncode, detail, dest, cmd)


def windows(pkg, out, original, consume, repeat):
    for mode, (old, new) in LINE_FAULTS.items():
        if original.count(old) != 1:
            raise ValueError(old)
        with tempfile.TemporaryDirectory() as tmp:
            script = prepare(tmp, original.replace(old, new))
            dest = out / ("win-" + mode)
            run_id, proc, cmd = launch(script, pkg, dest)
            data = json.loads((dest / "result.json").read_bytes())
            fails = {r[0]: r[1] for r in data["results"] if r[0] in (ALIAS_T, CLEAN_T)}
            ok = proc.returncode == 1 and not data["complete"] and set(fails.values()) <= {"FAIL", "ERROR"} \
                and len(fails) == 2
            want = b"NOT_VERIFIED" if mode != "kill_child" else b"AssertionError"
            row("WIN-" + mode, ok and want in proc.stdout, proc.returncode, fails, dest, cmd)
    for mode in ("swap", "neighbor"):
        with tempfile.TemporaryDirectory() as tmp:
            script = prepare(tmp, original.replace(ALIAS, fault(WIN_FAULTS[mode])))
            dest = out / ("win-" + mode)
            run_id, proc, cmd = launch(script, pkg, dest)
            data = consume(dest, "Extra", run_id, proc.returncode, proc.stdout, control="full")
            ok = mode != "swap" or proc.stdout.count(b"OS_BLOCKED") == 3
            row("WIN-" + mode, ok, proc.returncode, data["complete"], dest, cmd)
    reverify = runpy.run_path(str(HERE / "win_lock_observer.py"))["reverify"]
    for i in range(repeat):
        dest = out / f"win-repeat-{i}"
        run_id, proc, cmd = launch(EXTRA, pkg, dest)
        data = consume(dest, "Extra", run_id, proc.returncode, proc.stdout, control="full")
        verdicts = reverify(dest)
        row(f"WIN-repeat-{i}", data["complete"], proc.returncode, verdicts, dest, cmd)
    tamper(out / "win-repeat-0", out, reverify)


def tamper(src, out, reverify):
    """The independent reverify must reject damaged or forged observer evidence."""
    cases = {
        "drop_batch": lambda r: r["path_watch"]["batches"].pop(1),
        "overflow_hidden": lambda r: r["path_watch"]["batches"].append(dict(r["path_watch"]["batches"][-1], raw_hex="")),
        "lock_event_forged_away": lambda r: r["path_watch"].update(batch_count=r["path_watch"]["batch_count"] + 1),
        "early_grant": lambda r: next(l for l in r["kernel_watch"]["witness_lines"] if l["event"] == "granted").update(
            grant_ns=r["kernel_watch"]["witness_marks"]["releasing_ns"] - 1),
        "witness_line_lost": lambda r: r["kernel_watch"]["witness_lines"].pop(5),
        "forged_child_pid": lambda r: r["events"][1].update(pid=4),
        "wrong_code": lambda r: r.update(code=0),
        "other_lock_file": lambda r: r["kernel_watch"].update(file_id=[1, 2]),
    }
    for name, fn in cases.items():
        dest = out / f"tamper-{name}"
        shutil.copytree(src, dest)
        p = dest / "test_alias_added_while_waiting.json"
        records = json.loads(p.read_text(encoding="utf-8"))
        fn(next(r for r in records if "events" in r and "path_watch" in r))
        p.write_text(json.dumps(records), encoding="utf-8")
        try:
            reverify(dest)
        except AssertionError as exc:
            row(f"TAMPER-{name}", True, None, str(exc)[:120], dest, ["win_lock_observer.reverify"])
        else:
            row(f"TAMPER-{name}", False, None, "ACCEPTED", dest, ["win_lock_observer.reverify"])


def main(pkg, out, repeat=3, verify_suite=False):
    out.mkdir(parents=True)
    consume = runpy.run_path(str(HERE / "ud10_result.py"))["consume"]
    original = EXTRA.read_text(encoding="utf-8")
    try:
        a17(pkg, out, original, consume)
        a18(pkg, out, original)
        check = runpy.run_path(str(HERE / "gate_tests_a18.py"))["check"]
        for suite, script in (("Extra", EXTRA),) + ((("Verify", HERE / "gate_tests_ud10.py"),) if verify_suite else ()):
            (out / ("c1-" + suite)).mkdir()
            check(script, suite, str(pkg), out / ("c1-" + suite))
            row(f"C1-{suite}-14-rejections", True, 0, "lost partial syntax stale exit tampered wrong duplicate missing "
                "SKIP FAIL ERROR NOT_RUN method", out / ("c1-" + suite), ["gate_tests_a18.check"])
        windows(pkg, out, original, consume, repeat)
    finally:
        (out / "CONTROLS.json").write_text(json.dumps(ROWS, indent=1, default=str), encoding="utf-8")
    print("WIN-CONTROLS-SUMMARY", len(ROWS), "cases, all as expected", flush=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    verify = "--with-verify" in args
    args = [a for a in args if a != "--with-verify"]
    main(Path(args[0]).resolve(), Path(args[1]), int(args[2]) if len(args) > 2 else 3, verify)
