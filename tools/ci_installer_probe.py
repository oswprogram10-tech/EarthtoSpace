"""Installer lifecycle probe: silent install, three starts, uninstall, reinstall (installer foundation r1).

Runs the real setup program and the installed EXE without user input; it never clicks, types or plays the game. The EXE is
started in self-test mode (``EARTHTOSPACE_SELFTEST``, see build/installer_selftest.py) with an ISOLATED user-data folder.

Cases, in order
  I1 install            silent per-user install into a temp folder: EXE, uninstaller and STAGE_MANIFEST.json exist
  S1 start-1 foreign    cwd = a folder holding BROKEN data/*.json: the start must ignore it; creates the sentinel save,
                        sentinel user theme and settings file
  S2 start-2 exe-dir    cwd = the install folder; the sentinel files are intact and load
  S3 start-3 odd-path   cwd = a folder with spaces and non-ASCII characters; same checks
  U1 uninstall          silent; the install folder's EXE is gone; EVERY user-data file is byte-identical to before
  R1 reinstall          install again; EXE back
  S4 start-4 after      the sentinel save (written before the uninstall) still loads with the recorded state hash

Verdicts (kept apart so a runner limitation is never reported as PASS): PASS, FAIL (a product outcome contradicts the
expectation), NOT_RUN (the case could not be run or judged here). Exit code 0 all PASS, 1 any FAIL, 5 no FAIL but some NOT_RUN.
A FAIL or NOT_RUN in install/uninstall makes the later cases NOT_RUN (no judgement on a broken setup). Windows only.
Writes <out>/installer-probe.json and <out>/installer-probe-junit.xml.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

EXIT_FAIL = 1
EXIT_NOT_RUN = 5
EXE_NAME = "EarthtoSpace.exe"
UNINSTALLER = "unins000.exe"


def install_command(setup: Path, install_dir: Path, log: Path) -> list[str]:
    """Silent, per-user, no restart, no dialogs; the folder is outside Program Files so no elevation is needed."""
    return [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CURRENTUSER", f"/DIR={install_dir}", f"/LOG={log}"]


def uninstall_command(install_dir: Path) -> list[str]:
    return [str(install_dir / UNINSTALLER), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def tree_hashes(root: Path) -> dict[str, str]:
    """Relative path -> SHA-256 of every file under root (empty when root does not exist)."""
    if not root.is_dir():
        return {}
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def compare_trees(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Differences that count: a file that vanished or changed. New files are allowed (a start writes its own save)."""
    problems = []
    for rel, h in before.items():
        if rel not in after:
            problems.append(f"deleted: {rel}")
        elif after[rel] != h:
            problems.append(f"changed: {rel}")
    return problems


def aggregate(verdicts: list[str]) -> str:
    return "FAIL" if "FAIL" in verdicts else ("NOT_RUN" if "NOT_RUN" in verdicts else "PASS")


def read_selftest(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def case(name: str, verdict: str, reason: str, **extra) -> dict:
    return {"case": name, "verdict": verdict, "reason": reason, **extra}


class Probe:
    """The orchestration. ``run`` executes a command line and returns (exit code or None if it timed out); ``run_exe`` starts the
    installed EXE in self-test mode and returns its exit code. Both are injected so the logic runs on any OS in tests."""

    def __init__(self, setup: Path, work: Path, run: Callable[[list[str], Path, dict, float], int | None],
                 run_exe: Callable[[Path, Path, dict, float], int | None], timeout: float = 900.0,
                 keep_logs: Path | None = None, uninstall_wait: float = 120.0) -> None:
        self.setup, self.work, self.run, self.run_exe, self.timeout = setup, work, run, run_exe, timeout
        self.keep_logs = keep_logs  # setup logs are copied here (the CI report folder) so a failure can be diagnosed
        self.uninstall_wait = uninstall_wait
        self.install_dir = work / "install target 설치"
        self.user_data = work / "user data"
        self.out_dir = work / "selftest out"
        self.results: list[dict] = []
        self.sentinel_before: dict[str, str] = {}

    def _env(self, start: str, out: Path) -> dict:
        return {"EARTHTOSPACE_SELFTEST": start, "EARTHTOSPACE_SELFTEST_OUT": str(out), "EARTHTOSPACE_USER_DATA": str(self.user_data),
                "SOLARIS_NO_ERROR_DIALOG": "1"}

    def _listing(self) -> str:
        try:
            names = sorted(p.name for p in self.install_dir.iterdir())
        except OSError:
            return "install folder does not exist"
        return "install folder holds: " + (", ".join(names[:25]) + (" ..." if len(names) > 25 else "") if names else "nothing")

    def _keep_log(self, log: Path) -> None:
        if self.keep_logs is not None and log.is_file():
            self.keep_logs.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(log, self.keep_logs / log.name)

    def _install(self, name: str) -> bool:
        log = self.work / f"{name}.log"
        code = self.run(install_command(self.setup, self.install_dir, log), self.work, {}, self.timeout)
        self._keep_log(log)
        exe = self.install_dir / EXE_NAME
        if code is None:
            self.results.append(case(name, "NOT_RUN", f"setup still running after {self.timeout}s"))
        elif code != 0:
            self.results.append(case(name, "FAIL", f"setup exit code {code}", log=str(log)))
        elif not (exe.is_file() and (self.install_dir / UNINSTALLER).is_file()):
            self.results.append(case(name, "FAIL", "setup reported success but the EXE or the uninstaller is missing; " + self._listing()))
        elif not (self.install_dir / "STAGE_MANIFEST.json").is_file():
            self.results.append(case(name, "FAIL", "the installed folder has no STAGE_MANIFEST.json (not the staged package)"))
        else:
            self.results.append(case(name, "PASS", "installed: EXE, uninstaller and STAGE_MANIFEST.json present"))
        return self.results[-1]["verdict"] == "PASS"

    def _start(self, name: str, start: str, cwd: Path) -> None:
        out = self.out_dir / f"selftest-{start}.json"
        out.unlink(missing_ok=True)
        before = tree_hashes(self.user_data)
        code = self.run_exe(self.install_dir / EXE_NAME, cwd, self._env(start, out), self.timeout)
        report = read_selftest(out)
        after = tree_hashes(self.user_data)
        lost = compare_trees(before, after)
        if code is None:
            self.results.append(case(name, "NOT_RUN", f"EXE still running after {self.timeout}s", cwd=str(cwd)))
        elif report is None:
            self.results.append(case(name, "FAIL", f"EXE exit code {code} and no self-test report was written", cwd=str(cwd), exit_code=code))
        elif code != 0 or not report.get("passed"):
            bad = [c["name"] + ": " + c["detail"] for c in report.get("checks", []) if not c["ok"]]
            self.results.append(case(name, "FAIL", f"exit {code}; failed checks: {bad[:6]}", cwd=str(cwd), exit_code=code))
        elif lost:
            self.results.append(case(name, "FAIL", f"the start damaged earlier user data: {lost[:6]}", cwd=str(cwd)))
        else:
            self.results.append(case(name, "PASS", f"{len(report['checks'])} self-test checks passed; earlier user data untouched", cwd=str(cwd), exit_code=code))

    def _skip_rest(self, names: list[str], why: str) -> None:
        self.results.extend(case(n, "NOT_RUN", why) for n in names)

    def _prepare(self) -> tuple[Path, Path]:
        self.work.mkdir(parents=True, exist_ok=True)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        foreign = self.work / "foreign cwd"
        (foreign / "data").mkdir(parents=True, exist_ok=True)
        for n in ("m1_scenario.json", "scenario_2035.json", "scenario_1957.json"):
            (foreign / "data" / n).write_text("{ this is not json", encoding="utf-8")
        odd = self.work / "probe 경로 with spaces"
        odd.mkdir(exist_ok=True)
        return foreign, odd

    def execute_portable(self, dist: Path) -> list[dict]:
        """Three starts of an already built package folder (no installer): same self-test, same three working directories."""
        self.install_dir = dist
        foreign, odd = self._prepare()
        if not (dist / EXE_NAME).is_file():
            return [case("P0-package", "FAIL", f"{dist / EXE_NAME} not found")]
        self._start("P1-start-1-foreign-cwd", "1", foreign)
        self._start("P2-start-2-exe-dir-cwd", "2", dist)
        self._start("P3-start-3-odd-path-cwd", "3", odd)
        return self.results

    def execute(self) -> list[dict]:
        foreign, odd = self._prepare()

        rest = ["S1-start-1-foreign-cwd", "S2-start-2-exe-dir-cwd", "S3-start-3-odd-path-cwd", "U1-uninstall", "R1-reinstall", "S4-start-4-after-reinstall"]
        if not self._install("I1-install"):
            self._skip_rest(rest, "install did not pass")
            return self.results
        self._start("S1-start-1-foreign-cwd", "1", foreign)
        self._start("S2-start-2-exe-dir-cwd", "2", self.install_dir)
        self._start("S3-start-3-odd-path-cwd", "3", odd)
        if any(r["verdict"] == "FAIL" and r["case"].startswith("S") for r in self.results):
            self._skip_rest(rest[3:], "an earlier start failed; uninstall and reinstall are not judged")
            return self.results

        before = tree_hashes(self.user_data)
        code = self.run(uninstall_command(self.install_dir), self.work, {}, self.timeout)
        # Inno's uninstaller finishes in a helper process that removes unins000.exe/.dat after it exits. Reinstalling before that
        # is done would race with it (the first Windows run showed exactly that), so wait until the program and uninstaller are gone.
        gone = lambda: not (self.install_dir / EXE_NAME).exists() and not (self.install_dir / UNINSTALLER).exists()  # noqa: E731
        deadline = time.monotonic() + self.uninstall_wait
        while not gone() and time.monotonic() < deadline:
            time.sleep(0.5)
        lost = compare_trees(before, tree_hashes(self.user_data))
        if code is None:
            self.results.append(case("U1-uninstall", "NOT_RUN", f"uninstaller still running after {self.timeout}s"))
        elif code != 0 or not gone():
            self.results.append(case("U1-uninstall", "FAIL", f"uninstaller exit {code}; program or uninstaller still present after {self.uninstall_wait}s; " + self._listing()))
        elif lost:
            self.results.append(case("U1-uninstall", "FAIL", f"uninstall removed or changed player files: {lost[:6]}"))
        else:
            self.results.append(case("U1-uninstall", "PASS", f"app removed; all {len(before)} user-data files byte-identical"))
        if self.results[-1]["verdict"] != "PASS":
            self._skip_rest(rest[4:], "uninstall did not pass")
            return self.results

        if self._install("R1-reinstall"):
            self._start("S4-start-4-after-reinstall", "4", foreign)
        else:
            self._skip_rest(rest[5:], "reinstall did not pass")
        return self.results


def write_junit(results: list[dict], path: Path) -> None:
    suite = ET.Element("testsuite", name="installer-probe", tests=str(len(results)),
                       failures=str(sum(r["verdict"] == "FAIL" for r in results)), errors="0", skipped=str(sum(r["verdict"] == "NOT_RUN" for r in results)))
    for r in results:
        tc = ET.SubElement(suite, "testcase", classname="installer_probe", name=r["case"])
        if r["verdict"] == "FAIL":
            ET.SubElement(tc, "failure", message=r["reason"])
        elif r["verdict"] == "NOT_RUN":
            ET.SubElement(tc, "skipped", message="NOT_RUN: " + r["reason"])
    root = ET.Element("testsuites")
    root.append(suite)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def _subprocess_run(cmd: list[str], cwd: Path, env: dict, timeout: float) -> int | None:
    try:
        return subprocess.run(cmd, cwd=str(cwd), env=dict(os.environ, **env), timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return None


def _subprocess_exe(exe: Path, cwd: Path, env: dict, timeout: float) -> int | None:
    proc = subprocess.Popen([str(exe)], cwd=str(cwd), env=dict(os.environ, **env))
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--setup", type=Path, help="the built EarthtoSpace_Setup_*.exe (install, 3 starts, uninstall, reinstall)")
    ap.add_argument("--dist", type=Path, help="a built package folder holding EarthtoSpace.exe: only the 3 starts, no installer")
    ap.add_argument("--out", type=Path, default=Path("reports"))
    ap.add_argument("--timeout", type=float, default=900.0, help="seconds per step (the first start compiles with Numba)")
    args = ap.parse_args(argv)
    if bool(args.setup) == bool(args.dist):
        ap.error("give exactly one of --setup or --dist")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    args.out.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        results = [case("ALL", "NOT_RUN", "Windows only: the installer lifecycle was not run on this OS")]
    elif not (args.setup or args.dist).exists():
        print(f"ci_installer_probe: {args.setup or args.dist} not found", file=sys.stderr)
        return EXIT_FAIL
    else:
        work = Path(tempfile.mkdtemp(prefix="ets installer probe "))
        try:
            pr = Probe((args.setup or Path("none")).resolve(), work, _subprocess_run, _subprocess_exe, args.timeout, keep_logs=args.out)
            results = pr.execute_portable(args.dist.resolve()) if args.dist else pr.execute()
        finally:
            shutil.rmtree(work, ignore_errors=True)
    overall = aggregate([r["verdict"] for r in results])
    report = {"overall": overall, "setup": str(args.setup) if args.setup else None, "dist": str(args.dist) if args.dist else None, "results": results, "github_sha": os.environ.get("GITHUB_SHA"),
              "note": "Non-interactive: no clicks, no gameplay. The user-data folder is isolated (EARTHTOSPACE_USER_DATA), never the runner's real one."}
    stem = "portable-probe" if args.dist else "installer-probe"
    (args.out / f"{stem}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    write_junit(results, args.out / f"{stem}-junit.xml")
    for r in results:
        print(f"{r['verdict']:8s} {r['case']}: {r['reason']}")
    print(f"OVERALL {overall}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### {'Portable package self-test' if args.dist else 'Installer lifecycle probe'}: {overall}\n\n| case | verdict | reason |\n|---|---|---|\n")
            for r in results:
                fh.write(f"| {r['case']} | {r['verdict']} | {r['reason']} |\n")
    return {"PASS": 0, "FAIL": EXIT_FAIL, "NOT_RUN": EXIT_NOT_RUN}[overall]


if __name__ == "__main__":
    raise SystemExit(main())
