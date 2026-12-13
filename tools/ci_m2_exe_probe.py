"""C-PR-CI-01: non-interactive resource checks against a built SolarisM2.exe (PyInstaller onedir).

Runs the real windowed EXE without user input and records, per case, the process exit code or the
first visible top-level window owned by that PID. It never clicks, types or plays the game.

Cases
  P1 foreign-cwd   cwd = temp dir that holds a *broken* data/ (invalid JSON). The fixed EXE must ignore it
                   and reach the country-select window. The original defect exited 1 before any window.
  P2 exe-dir-cwd   cwd = the EXE's own folder.
  N1 missing-m1    copy of the dist without _internal/data/m1_scenario.json -> exit code 2, no window.
  N2 missing-2035  copy of the dist without _internal/data/scenario_2035.json -> exit code 2, no window.

Verdicts (per case and overall), kept apart so a runner limitation is never reported as PASS:
  PASS     expected outcome observed
  FAIL     product outcome contradicts the expectation (e.g. exit 1 in P1, window in N1)
  NOT_RUN  the runner could not show the expectation either way (alive with no visible window at timeout)

Exit codes: 0 all PASS, 1 any FAIL, 5 no FAIL but some NOT_RUN.
Writes <out>/exe-probe.json, <out>/exe-probe-junit.xml and <out>/m2-dist-SHA256SUMS.txt.
Windows only.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from ctypes import wintypes
from pathlib import Path

EXIT_FAIL = 1
EXIT_NOT_RUN = 5


def visible_windows(pid: int) -> list[str]:
    """Titles of visible top-level windows owned by pid (empty title shown as '')."""
    user32 = ctypes.windll.user32
    found: list[str] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            found.append(buf.value)
        return True

    user32.EnumWindows(proto(cb), 0)
    return found


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False)


def run_case(name: str, exe: Path, cwd: Path, expect: str, timeout: float) -> dict:
    """expect: 'window' (reach a visible window while alive) or 'exit2' (exit code 2, no window)."""
    env = dict(os.environ, SOLARIS_NO_ERROR_DIALOG="1")
    t0 = time.monotonic()
    proc = subprocess.Popen([str(exe)], cwd=str(cwd), env=env)
    titles: list[str] = []
    exit_code = None
    seconds_to_window = None
    try:
        while time.monotonic() - t0 < timeout:
            exit_code = proc.poll()
            if exit_code is not None:
                break
            titles = visible_windows(proc.pid)
            if titles:
                seconds_to_window = round(time.monotonic() - t0, 3)
                break
            time.sleep(0.25)
        elapsed = round(time.monotonic() - t0, 3)
    finally:
        if proc.poll() is None:
            kill_tree(proc.pid)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass

    if expect == "window":
        if titles:
            verdict, why = "PASS", "visible window while the process was alive"
        elif exit_code is not None:
            verdict, why = "FAIL", f"process exited with {exit_code} before any window"
        else:
            verdict, why = "NOT_RUN", f"alive after {timeout}s with no visible window (runner desktop?)"
    else:
        if titles:
            verdict, why = "FAIL", "a window opened although a required file was removed"
        elif exit_code == 2:
            verdict, why = "PASS", "exit code 2 (MissingResourceError), no window"
        elif exit_code is not None:
            verdict, why = "FAIL", f"exit code {exit_code}, expected 2"
        else:
            verdict, why = "NOT_RUN", f"still running after {timeout}s"
    return {"case": name, "cwd": str(cwd), "expect": expect, "verdict": verdict, "reason": why,
            "exit_code": exit_code, "window_titles": titles, "seconds_to_window": seconds_to_window,
            "elapsed_s": elapsed, "timeout_s": timeout}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_hashes(dist: Path, out: Path) -> dict:
    lines, exe_hash = [], None
    data_hashes = {}
    for p in sorted(dist.rglob("*")):
        if p.is_file():
            rel = p.relative_to(dist).as_posix()
            d = sha256(p)
            lines.append(f"{d}  {rel}")
            if rel == "SolarisM2.exe":
                exe_hash = d
            if rel.startswith("_internal/data/"):
                data_hashes[rel] = d
    (out / "m2-dist-SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"files": len(lines), "exe_sha256": exe_hash, "bundled_data": data_hashes}


def without(dist: Path, rel: str, work: Path) -> Path:
    """Copy of dist with one bundled data file removed (no exe-side data folder either)."""
    dst = work / f"dist-without-{Path(rel).stem}"
    shutil.copytree(dist, dst)
    target = dst / "_internal" / rel
    if not target.is_file():
        raise SystemExit(f"probe setup error: {target} does not exist in the built dist")
    target.unlink()
    if (dst / "data").exists():
        shutil.rmtree(dst / "data")
    return dst


def write_junit(results: list[dict], path: Path) -> None:
    fails = sum(r["verdict"] == "FAIL" for r in results)
    skips = sum(r["verdict"] == "NOT_RUN" for r in results)
    suite = ET.Element("testsuite", name="m2-exe-probe", tests=str(len(results)),
                       failures=str(fails), errors="0", skipped=str(skips))
    for r in results:
        tc = ET.SubElement(suite, "testcase", classname="m2_exe_probe", name=r["case"], time=str(r["elapsed_s"]))
        if r["verdict"] == "FAIL":
            ET.SubElement(tc, "failure", message=r["reason"])
        elif r["verdict"] == "NOT_RUN":
            ET.SubElement(tc, "skipped", message="NOT_RUN: " + r["reason"])
    root = ET.Element("testsuites")
    root.append(suite)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dist", type=Path, required=True, help="PyInstaller onedir folder holding SolarisM2.exe")
    ap.add_argument("--out", type=Path, default=Path("reports"))
    ap.add_argument("--timeout", type=float, default=600.0, help="seconds per positive case (first run JITs)")
    ap.add_argument("--neg-timeout", type=float, default=600.0)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # window titles contain non-ASCII text on cp949/cp1252 consoles
        sys.stdout.reconfigure(errors="backslashreplace")
    if os.name != "nt":
        print("ci_m2_exe_probe: Windows only", file=sys.stderr)
        return EXIT_NOT_RUN

    dist = args.dist.resolve()
    exe = dist / "SolarisM2.exe"
    if not exe.is_file():
        print(f"ci_m2_exe_probe: {exe} not found", file=sys.stderr)
        return EXIT_FAIL
    args.out.mkdir(parents=True, exist_ok=True)
    hashes = write_hashes(dist, args.out)

    work = Path(tempfile.mkdtemp(prefix="m2 probe 경로 "))
    foreign = work / "foreign cwd"
    (foreign / "data").mkdir(parents=True)
    for name in ("m1_scenario.json", "scenario_2035.json", "scenario_1957.json"):
        (foreign / "data" / name).write_text("{ this is not json", encoding="utf-8")

    results = [
        run_case("P1-foreign-cwd-broken-data", exe, foreign, "window", args.timeout),
        run_case("P2-exe-dir-cwd", exe, dist, "window", args.timeout),
    ]
    n1 = without(dist, "data/m1_scenario.json", work)
    results.append(run_case("N1-missing-m1_scenario", n1 / "SolarisM2.exe", foreign, "exit2", args.neg_timeout))
    n2 = without(dist, "data/scenario_2035.json", work)
    results.append(run_case("N2-missing-scenario_2035", n2 / "SolarisM2.exe", foreign, "exit2", args.neg_timeout))

    verdicts = [r["verdict"] for r in results]
    overall = "FAIL" if "FAIL" in verdicts else ("NOT_RUN" if "NOT_RUN" in verdicts else "PASS")
    report = {"overall": overall, "dist": str(dist), "hashes": hashes, "results": results,
              "github_sha": os.environ.get("GITHUB_SHA"), "github_run_id": os.environ.get("GITHUB_RUN_ID"),
              "note": "Non-interactive probe: no clicks, no gameplay. Desktop GUI play is out of scope."}
    (args.out / "exe-probe.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    write_junit(results, args.out / "exe-probe-junit.xml")
    for r in results:
        print(f"{r['verdict']:8s} {r['case']}: {r['reason']} (exit={r['exit_code']}, "
              f"window={r['window_titles']!r}, {r['elapsed_s']}s)")
    print(f"OVERALL {overall}  exe_sha256={hashes['exe_sha256']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### M2 EXE probe: {overall}\n\n| case | verdict | exit | window s | reason |\n|---|---|---|---|---|\n")
            for r in results:
                fh.write(f"| {r['case']} | {r['verdict']} | {r['exit_code']} | {r['seconds_to_window']} | {r['reason']} |\n")
            fh.write(f"\nSolarisM2.exe SHA-256 `{hashes['exe_sha256']}` ({hashes['files']} files hashed)\n")
    shutil.rmtree(work, ignore_errors=True)
    return {"PASS": 0, "FAIL": EXIT_FAIL, "NOT_RUN": EXIT_NOT_RUN}[overall]


if __name__ == "__main__":
    raise SystemExit(main())
