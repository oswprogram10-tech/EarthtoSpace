"""Linux evidence controls. Run python -IB gate_tests_a18.py PKG NEW_DIR."""
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import uuid


def check(script, suite, pkg, out):
    consume = runpy.run_path(str(script.with_name("ud10_result.py")))["consume"]

    def launch(dest):
        token = uuid.uuid4().hex
        proc = subprocess.run([sys.executable, "-IB", script, pkg, dest],
                              env=dict(os.environ, UD10_RUN_ID=token), timeout=180,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        dest.with_suffix(".log").write_bytes(proc.stdout)
        proc.check_returncode()
        report = consume(dest, suite, token, proc.returncode, proc.stdout)
        return token, proc.stdout, report

    previous = out / "previous"
    current = out / "current"
    launch(previous)
    token, receipt, original = launch(current)
    raw = (current / "result.json").read_bytes()

    def reject(name, payload, rc=0, *, matching=False):
        dest = out / name
        dest.mkdir()
        if payload is not None:
            (dest / "result.json").write_bytes(payload)
        # Even with a matching digest the independent inventory must reject invalid rows.
        transcript = receipt
        if matching:
            transcript = b"UD10-SHA256 " + hashlib.sha256(payload).hexdigest().encode()
        try:
            consume(dest, suite, token, rc, transcript)
        except (FileNotFoundError, ValueError) as exc:
            print(suite, name, "rejected", exc)
        else:
            raise AssertionError(name)

    reject("lost", None)
    reject("partial", raw[:len(raw) // 2])
    reject("syntax", b"{!}")
    reject("stale", (previous / "result.json").read_bytes(), matching=True)
    reject("exit", raw, 23)
    reject("tampered", raw + b" ")
    for mode in ("wrong", "duplicate", "missing", "SKIP", "FAIL", "ERROR", "NOT_RUN", "method"):
        data = copy.deepcopy(original)
        rows = data["results"]
        if mode == "wrong":
            rows[0][0] = "Unregistered"
        elif mode == "duplicate":
            rows.append(rows[0])
        elif mode == "missing":
            rows.pop()
        elif mode == "method":
            data["methods"][0] = data["methods"][1]
        elif mode == "NOT_RUN":
            data["NOT_RUN"].append(data["methods"][0])
        else:
            rows[0][1] = mode
        reject(mode, json.dumps(data).encode(), matching=True)


def inject(script, suite, pkg, out):
    """Exercise actual CLI exits, including faults *after* the atomic replace."""
    source = script.read_text(encoding="utf-8")
    isolated = out / script.name
    contract = script.with_name("ud10_result.py")
    shutil.copy(contract, out)
    marker = "alias.mkdir()\n                        added ="
    for mode in ["lost", "partial", "invalid"] + (["gap", "bare"] if suite == "Extra" else []):
        if mode in ("gap", "bare"):
            if source.count(marker) != 1:
                raise ValueError(marker)
            # Bypass both Python lock hooks. Do not rely on assert for side effects.
            fault = """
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
added =""".strip().replace("MODE", repr(mode))
            isolated.write_text(source.replace(marker, fault.replace("\n", "\n" + " " * 24)))
        else:
            fault = """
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
            isolated.write_text(fault.replace("MODE", repr(mode)) + source)
        dest = out / ("cli-" + mode)
        proc = subprocess.run([sys.executable, "-IB", isolated, pkg, dest], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=180)
        dest.with_suffix(".log").write_bytes(proc.stdout)
        reason = {"lost": b"FileNotFoundError", "partial": b"JSONDecodeError",
                  "invalid": b"JSONDecodeError"}.get(mode, b"broken lock continuity")
        if proc.returncode != 1 or reason not in proc.stdout:
            raise AssertionError((suite, mode, proc.returncode))
        if mode in ("gap", "bare"):
            data = json.loads((dest / "result.json").read_bytes())
            if data["complete"] or ["Extra.test_alias_added_while_waiting", "FAIL"] not in data["results"]:
                raise AssertionError(data)
        print(suite, mode, "CLI", proc.returncode, reason.decode())


if __name__ == "__main__":
    root = Path(sys.argv[2])
    root.mkdir(parents=True)
    for suite, suffix in (("Verify", ""), ("Extra", "_extra")):
        script = Path(__file__).with_name(f"gate_tests_ud10{suffix}.py")
        check(script, suite, sys.argv[1], root / suite)
        inject(script, suite, sys.argv[1], root / suite)
