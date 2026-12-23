"""Installer lifecycle probe: silent install, three starts, uninstall, reinstall (installer foundation r1).

Runs the real setup program and the installed EXE without user input; it never clicks, types or plays the game. The EXE is
started in self-test mode (``EARTHTOSPACE_SELFTEST``, see build/installer_selftest.py) with an ISOLATED user-data folder.

Layouts (--layout): separate (default; user data and install folder apart), inside (the user-data folder lies INSIDE the install
folder) and contains (the install folder lies inside the user-data folder). The overlapping two prove that an uninstall removes
only what the installer put there: player saves, settings, a theme and a dummy mod folder (mods/dummy_mod) must come back
byte-identical. --short runs only I1, S1, U1, R1, S4 (used for the overlapping layouts).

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
LAYOUTS = ("separate", "inside", "contains")
MOD_SENTINELS = ("mods/dummy_mod/mod.json", "mods/dummy_mod/payload.bin")  # written by the self-test of start 1


def install_command(setup: Path, install_dir: Path, log: Path) -> list[str]:
    """Silent, per-user, no restart, no dialogs; the folder is outside Program Files so no elevation is needed."""
    return [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/CURRENTUSER", f"/DIR={install_dir}", f"/LOG={log}"]


def uninstall_command(install_dir: Path) -> list[str]:
    return [str(install_dir / UNINSTALLER), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def parse_payload_list(text: str) -> dict[str, str]:
    """``sha256  bytes  path`` lines (tools/audit_release_payload.py --list) -> {path: sha256}."""
    out = {}
    for ln in text.splitlines():
        if ln.strip():
            sha, _size, path = ln.split("  ", 2)
            out[path] = sha
    return out


def cache_reuse_problems(prev: dict, cur: dict) -> list[str]:
    """Between two starts of the SAME packaged program (two new processes), the second must reuse the first one's Numba cache:
    the very same files (names, sizes, modification times: nothing recompiled or rewritten) and a clearly shorter first kernel use."""
    problems = []
    a = {f["name"]: (f["bytes"], f["mtime_ns"]) for f in prev.get("files", [])}
    b = {f["name"]: (f["bytes"], f["mtime_ns"]) for f in cur.get("files", [])}
    if not a:
        problems.append("the earlier start left no cache files to reuse")
    new = sorted(set(b) - set(a))
    gone = sorted(set(a) - set(b))
    changed = sorted(n for n in set(a) & set(b) if a[n] != b[n])
    for label, names in (("new", new), ("missing", gone), ("rewritten (size or time changed)", changed)):
        if names:
            problems.append(f"{len(names)} cache file(s) {label}: {names[:4]}")
    if cur.get("files_before") != prev.get("files_after"):
        problems.append(f"the start began with {cur.get('files_before')} cache files, the earlier start ended with {prev.get('files_after')}")
    p_s, c_s = float(prev.get("first_use_seconds", 0)), float(cur.get("first_use_seconds", 0))
    if p_s >= 3.0 and c_s > p_s * 0.5:
        problems.append(f"the later start took {c_s:.1f}s against {p_s:.1f}s: the cache did not help")
    return problems


def compare_installed_with_payload(installed: dict[str, str], payload: dict[str, str]) -> list[str]:
    """Differences between the installed tree and the audited payload. Only Inno's own uninstaller files may be extra."""
    extra_ok = lambda p: "/" not in p and p.startswith("unins")  # noqa: E731
    problems = [f"missing in install: {p}" for p in sorted(payload) if p not in installed]
    problems += [f"changed: {p}" for p in sorted(payload) if p in installed and installed[p] != payload[p]]
    problems += [f"not in the audited payload: {p}" for p in sorted(installed) if p not in payload and not extra_ok(p)]
    return problems


def tree_hashes(root: Path, exclude: Path | None = None) -> dict[str, str]:
    """Relative path -> SHA-256 of every file under root (empty when root does not exist). Files under ``exclude`` are skipped."""
    if not root.is_dir():
        return {}
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not (exclude is not None and p.is_relative_to(exclude)):
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def compare_trees(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Differences that count: a file that vanished or changed. New files are allowed (a start writes its own save)."""
    problems = []
    for rel, h in before.items():
        if rel not in after:
            problems.append(f"deleted: {rel}")
        elif after[rel] != h:
            problems.append(f"changed: {rel}")
    return problems


def tree_info(root: Path, exclude: Path | None = None) -> dict[str, tuple[str, int]]:
    """Relative path -> (SHA-256, bytes) of every file under root (empty when root does not exist)."""
    if not root.is_dir():
        return {}
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not (exclude is not None and p.is_relative_to(exclude)):
            data = p.read_bytes()
            out[p.relative_to(root).as_posix()] = (hashlib.sha256(data).hexdigest(), len(data))
    return out


def exact_diff(base: dict[str, tuple[str, int]], cur: dict[str, tuple[str, int]]) -> list[str]:
    """EVERY difference between two user-data snapshots: files that vanished, appeared, or changed (with both sizes)."""
    out = [f"deleted: {p} ({base[p][1]} bytes)" for p in sorted(base) if p not in cur]
    out += [f"changed: {p} ({base[p][1]} -> {cur[p][1]} bytes{', same size, different bytes' if base[p][1] == cur[p][1] else ''})" for p in sorted(base) if p in cur and base[p][0] != cur[p][0]]
    out += [f"added: {p} ({cur[p][1]} bytes)" for p in sorted(cur) if p not in base]
    return out


def aggregate(verdicts: list[str]) -> str:
    return "FAIL" if "FAIL" in verdicts else ("NOT_RUN" if "NOT_RUN" in verdicts else "PASS")


def read_selftest(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# Checks a start must report (acceptance R4): a report without them has not proved the start, however its summary reads. The
# names are build/installer_selftest.py's own (a test keeps them equal). FROZEN_CHECKS exist only in a packaged run.
BASE_CHECKS = ("packaged bundle matches the staged manifest",
               "Numba cache folder is chosen and Numba itself uses it",
               "Numba wrote or reused cache files in that folder")
FROZEN_CHECKS = ("Numba cache folder is outside the install folder",
                 "the only Numba cache locator is the packaged-program one (no fallback folder exists)",
                 "no Numba cache file in the install folder or in the working folder")


def required_checks(start: str, layout: str, frozen: bool = True) -> tuple[str, ...]:
    return BASE_CHECKS + (FROZEN_CHECKS if frozen else ()) + (
        f"user data layout is '{layout}' (user data vs install folder)", f"start {start}: save and load round trip keeps the state hash")


def report_problems(report: dict, code: int | None, start: str, layout: str, packaged: bool = True) -> list[str]:
    """Why a self-test report does not prove a passed start (acceptance R4): the summary must agree with the details. ``passed``
    exactly true and every check ``ok`` exactly true, ``exit_code`` the integer the EXE really returned (0), each check a
    {name, ok, detail} record with a name used once, and every check in ``required_checks`` present. ``packaged`` (the real probe):
    the report must also say it comes from a packaged EXE, and then the packaged-only checks are required too. A report whose top line
    says passed while a detailed check failed - or whose checks were cut short - is not a PASS."""
    p: list[str] = []
    checks = report.get("checks")
    if not isinstance(checks, list) or not checks:
        return ["the report lists no checks"]
    names: list[str] = []
    for c in checks:
        if not isinstance(c, dict) or set(c) != {"name", "ok", "detail"} or not isinstance(c.get("name"), str) \
                or type(c.get("ok")) is not bool or not isinstance(c.get("detail"), str):
            p.append(f"malformed check record {str(c)[:80]}")
            continue
        names.append(c["name"])
    failed = [c.get("name") for c in checks if not isinstance(c, dict) or c.get("ok") is not True]
    if report.get("passed") is not True:
        p.append(f"report summary passed={report.get('passed')!r}")
    if failed:
        p.append(f"{len(failed)} of {len(checks)} checks failed although the summary says passed={report.get('passed')!r}: {failed[:4]}")
    if type(report.get("exit_code")) is not int or report.get("exit_code") != code or code != 0:
        p.append(f"report exit_code {report.get('exit_code')!r}, the EXE returned {code}")
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        p.append(f"check names used more than once: {dup[:3]}")
    frozen = (report.get("build") or {}).get("frozen") is True or (report.get("cache") or {}).get("frozen") is True
    if packaged and (report.get("build") or {}).get("frozen") is not True:
        p.append("the report does not come from a packaged EXE (build.frozen is not true)")
    missing = [n for n in required_checks(start, layout, frozen or packaged) if n not in names]
    if missing:
        p.append(f"{len(missing)} required checks are missing: {missing[:4]}")
    return p


def case(name: str, verdict: str, reason: str, **extra) -> dict:
    return {"case": name, "verdict": verdict, "reason": reason, **extra}


class Probe:
    """The orchestration. ``run`` executes a command line and returns (exit code or None if it timed out); ``run_exe`` starts the
    installed EXE in self-test mode and returns its exit code. Both are injected so the logic runs on any OS in tests."""

    def __init__(self, setup: Path, work: Path, run: Callable[[list[str], Path, dict, float], int | None],
                 run_exe: Callable[[Path, Path, dict, float], int | None], timeout: float = 900.0,
                 keep_logs: Path | None = None, uninstall_wait: float = 120.0, layout: str = "separate",
                 payload_list: Path | None = None, packaged: bool = True) -> None:
        if layout not in LAYOUTS:
            raise ValueError(f"layout must be one of {LAYOUTS}")
        self.setup, self.work, self.run, self.run_exe, self.timeout = setup, work, run, run_exe, timeout
        self.keep_logs = keep_logs  # setup logs are copied here (the CI report folder) so a failure can be diagnosed
        self.uninstall_wait = uninstall_wait
        self.layout = layout
        self.packaged = packaged  # False only for tests that drive the source self-test in this process (no packaged EXE)
        self.payload = parse_payload_list(payload_list.read_text(encoding="utf-8")) if payload_list is not None else None
        if layout == "inside":  # the player's folder lies inside the install folder
            self.install_dir = work / "install target 설치"
            self.user_data = self.install_dir / "EarthtoSpace user data"
        elif layout == "contains":  # the install folder lies inside the player's folder
            self.user_data = work / "user data"
            self.install_dir = self.user_data / "app"
        else:
            self.install_dir = work / "install target 설치"
            self.user_data = work / "user data"
        self.out_dir = work / "selftest out"
        self.results: list[dict] = []
        self.sentinel_before: dict[str, str] = {}
        self.baseline: dict[str, tuple[str, int]] | None = None  # every user file as it was right after the uninstall (before the reinstall)
        self.prev_cache: dict | None = None  # the previous packaged start's cache report (cold/warm across new processes)

    def _env(self, start: str, out: Path) -> dict:
        return {"EARTHTOSPACE_SELFTEST": start, "EARTHTOSPACE_SELFTEST_OUT": str(out), "EARTHTOSPACE_USER_DATA": str(self.user_data),
                "EARTHTOSPACE_SELFTEST_LAYOUT": self.layout, "SOLARIS_NO_ERROR_DIALOG": "1",
                # the per-user cache folder is isolated like the player's data; NUMBA_CACHE_DIR is left unset on purpose (see _clean_env)
                "LOCALAPPDATA": str(self.work / "local appdata")}

    def stray_cache(self, cwd: Path | None = None) -> list[str]:
        """Numba cache files that ended up inside the install folder or in the folder the program was started from (none allowed)."""
        found = []
        for root in {r for r in (self.install_dir, cwd) if r is not None and r.is_dir()}:
            found += [f"{root.name}/{p.relative_to(root).as_posix()}" for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".nbi", ".nbc")]
        return sorted(found)

    def _snap(self) -> dict[str, str]:
        """Player files only: when the install folder lies inside the user-data folder, the program's own files are not player data."""
        return tree_hashes(self.user_data, exclude=self.install_dir if self.install_dir.is_relative_to(self.user_data) else None)

    def _info(self) -> dict[str, tuple[str, int]]:
        return tree_info(self.user_data, exclude=self.install_dir if self.install_dir.is_relative_to(self.user_data) else None)

    @staticmethod
    def _bytes_of(info: dict[str, tuple[str, int]]) -> dict[str, int]:
        return {p: v[1] for p, v in info.items()}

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
        elif self.payload is not None and (diff := compare_installed_with_payload(tree_hashes(self.install_dir, exclude=self.user_data if self.user_data.is_relative_to(self.install_dir) else None), self.payload)):
            self.results.append(case(name, "FAIL", f"the installed files are not exactly the audited payload ({len(diff)} differences): {diff[:6]}"))
        else:
            extra = f"; all {len(self.payload)} audited payload files are byte-identical in the install folder" if self.payload is not None else ""
            self.results.append(case(name, "PASS", "installed: EXE, uninstaller and STAGE_MANIFEST.json present" + extra))
        return self.results[-1]["verdict"] == "PASS"

    def _start(self, name: str, start: str, cwd: Path) -> None:
        out = self.out_dir / f"selftest-{start}.json"
        out.unlink(missing_ok=True)
        before = self._snap()
        before_info = self._info()
        code = self.run_exe(self.install_dir / EXE_NAME, cwd, self._env(start, out), self.timeout)
        report = read_selftest(out)
        if self.keep_logs is not None and out.is_file():  # the raw self-test report (cache file names, sizes, modification times, timings) is kept as evidence
            self.keep_logs.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out, self.keep_logs / f"selftest-{self.layout}-{name}.json")
        after = self._snap()
        after_info = self._info()
        lost = compare_trees(before, after)
        if self.baseline is not None:  # also against the state right after the uninstall: nothing that existed then may differ now
            lost += [d for d in exact_diff(self.baseline, after_info) if not d.startswith("added:")]
        own = f"saves/start_{start}.sgs"  # the one file a later start may add: its own round-trip save
        extra = [d for d in exact_diff(before_info, after_info) if d.startswith("added:") and d.split(": ", 1)[1].split(" (", 1)[0] != own] if start != "1" else []
        if code is None:
            self.results.append(case(name, "NOT_RUN", f"EXE still running after {self.timeout}s", cwd=str(cwd)))
        elif report is None:
            self.results.append(case(name, "FAIL", f"EXE exit code {code} and no self-test report was written", cwd=str(cwd), exit_code=code))
        elif summary := report_problems(report, code, start, self.layout, self.packaged):
            bad = [f"{c.get('name')}: {c.get('detail')}" for c in report.get("checks", []) if isinstance(c, dict) and c.get("ok") is not True]
            self.results.append(case(name, "FAIL", f"exit {code}; {' | '.join(summary)}; failed checks: {bad[:6]}", cwd=str(cwd), exit_code=code))
        elif lost:
            self.results.append(case(name, "FAIL", f"the start damaged earlier user data: {lost[:6]}", cwd=str(cwd)))
        elif extra:
            self.results.append(case(name, "FAIL", f"the start added user files other than its own save: {extra[:6]}", cwd=str(cwd)))
        elif stray := self.stray_cache(cwd):
            self.results.append(case(name, "FAIL", f"Numba cache files were written into the install folder or the working folder: {stray[:5]}", cwd=str(cwd)))
        elif (c := report.get("cache") or {}).get("frozen") and self.prev_cache is not None and (reuse := cache_reuse_problems(self.prev_cache, c)):
            self.results.append(case(name, "FAIL", f"the Numba cache of the earlier start was not reused by this new process: {reuse}", cwd=str(cwd)))
        else:
            note = ""
            if c.get("frozen"):
                if self.prev_cache is None:
                    note = f"; Numba cache (new process, cold): {c['files_before']} files before, {c['files_after']} after, first kernel use {c['first_use_seconds']}s"
                else:
                    note = (f"; Numba cache reused by a new process: {c['files_after']} files identical incl. modification times, "
                            f"first kernel use {self.prev_cache['first_use_seconds']}s -> {c['first_use_seconds']}s")
                self.prev_cache = c
            kept = ""
            if self.baseline is not None:
                kept = (f"; all {len(self.baseline)} files that existed right after the uninstall are byte-identical now "
                        f"({sum(v[1] for v in self.baseline.values())} bytes); new: {sorted(set(after_info) - set(self.baseline))}")
            n_ok = sum(1 for c in report["checks"] if c["ok"] is True)
            self.results.append(case(name, "PASS", f"{n_ok} of {len(report['checks'])} self-test checks passed (all required present); earlier user data untouched{note}{kept}", cwd=str(cwd), exit_code=code,
                                     user_files=self._bytes_of(after_info)))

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

    def execute(self, short: bool = False) -> list[dict]:
        foreign, odd = self._prepare()

        rest = ["S1-start-1-foreign-cwd", "S2-start-2-exe-dir-cwd", "S3-start-3-odd-path-cwd", "U1-uninstall", "R1-reinstall", "S4-start-4-after-reinstall"]
        if not self._install("I1-install"):
            self._skip_rest(rest, "install did not pass")
            return self.results
        self._start("S1-start-1-foreign-cwd", "1", foreign)
        if not short:
            self._start("S2-start-2-exe-dir-cwd", "2", self.install_dir)
            self._start("S3-start-3-odd-path-cwd", "3", odd)
        first = next(r for r in self.results if r["case"].startswith("S1"))["verdict"]
        if first != "PASS" or any(r["verdict"] == "FAIL" and r["case"].startswith("S") for r in self.results):
            # without a passed first start there are no player files and no dummy mod yet, so an uninstall proves nothing
            self._skip_rest(rest[3:], "a start did not pass (the first start creates the sentinel files); uninstall and reinstall are not judged")
            return self.results

        before = self._snap()
        code = self.run(uninstall_command(self.install_dir), self.work, {}, self.timeout)
        # Inno's uninstaller finishes in a helper process that removes unins000.exe/.dat after it exits. Reinstalling before that
        # is done would race with it (the first Windows run showed exactly that), so wait until the program and uninstaller are gone.
        gone = lambda: not (self.install_dir / EXE_NAME).exists() and not (self.install_dir / UNINSTALLER).exists()  # noqa: E731
        deadline = time.monotonic() + self.uninstall_wait
        while not gone() and time.monotonic() < deadline:
            time.sleep(0.5)
        after_u = self._snap()
        after_u_info = self._info()
        lost = compare_trees(before, after_u)
        mods_missing = [m for m in MOD_SENTINELS if m not in before or m not in after_u or after_u[m] != before[m]]
        if code is None:
            self.results.append(case("U1-uninstall", "NOT_RUN", f"uninstaller still running after {self.timeout}s"))
        elif code != 0 or not gone():
            self.results.append(case("U1-uninstall", "FAIL", f"uninstaller exit {code}; program or uninstaller still present after {self.uninstall_wait}s; " + self._listing()))
        elif lost or mods_missing:
            self.results.append(case("U1-uninstall", "FAIL", f"uninstall removed or changed player files: {lost[:6]}; mod sentinel problems: {mods_missing}"))
        else:
            self.results.append(case("U1-uninstall", "PASS", f"layout {self.layout}: app removed; all {len(before)} user-data files byte-identical, "
                                                              f"including the dummy mod sentinel ({len(MOD_SENTINELS)} files)"))
        if self.results[-1]["verdict"] != "PASS":
            self._skip_rest(rest[4:], "uninstall did not pass")
            return self.results

        self.baseline = after_u_info
        if self._install("R1-reinstall"):
            # Straight after the reinstall and BEFORE any start: the user data must be exactly what the uninstall left (no file
            # deleted, added or replaced, even by another valid save). The baseline stays in force for the start that follows.
            diff = exact_diff(self.baseline, self._info())
            if diff:
                self.results[-1] = case("R1-reinstall", "FAIL", f"the reinstall changed the user data that the uninstall had left: {diff[:8]}")
                self._skip_rest(["S4-start-4-after-reinstall"], "reinstall did not pass")
                return self.results
            self.results[-1]["reason"] += (f"; user data straight after the reinstall: {len(self.baseline)} files, "
                                           f"{sum(v[1] for v in self.baseline.values())} bytes, identical to the state right after the uninstall")
            self.results[-1]["user_files"] = self._bytes_of(self.baseline)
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


def _clean_env(env: dict) -> dict:
    """The environment of a probed EXE: this process's, without a NUMBA_CACHE_DIR of the CI job, plus the probe's own variables
    (the packaged program must choose its cache folder by itself; an explicit variable would hide that)."""
    base = {k: v for k, v in os.environ.items() if k != "NUMBA_CACHE_DIR"}
    base.update(env)
    return base


def _subprocess_run(cmd: list[str], cwd: Path, env: dict, timeout: float) -> int | None:
    try:
        return subprocess.run(cmd, cwd=str(cwd), env=dict(os.environ, **env), timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        return None


def _subprocess_exe(exe: Path, cwd: Path, env: dict, timeout: float) -> int | None:
    proc = subprocess.Popen([str(exe)], cwd=str(cwd), env=_clean_env(env))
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
    ap.add_argument("--layout", choices=LAYOUTS, default="separate", help="where the user-data folder lies relative to the install folder (--setup only)")
    ap.add_argument("--payload-list", type=Path, help="audited payload list (tools/audit_release_payload.py --list): the install must match it exactly")
    ap.add_argument("--short", action="store_true", help="only I1, S1, U1, R1, S4 (--setup only)")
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
            pr = Probe((args.setup or Path("none")).resolve(), work, _subprocess_run, _subprocess_exe, args.timeout, keep_logs=args.out, layout=args.layout, payload_list=args.payload_list)
            results = pr.execute_portable(args.dist.resolve()) if args.dist else pr.execute(short=args.short)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    overall = aggregate([r["verdict"] for r in results])
    report = {"overall": overall, "layout": args.layout, "short": bool(args.short), "setup": str(args.setup) if args.setup else None, "dist": str(args.dist) if args.dist else None, "results": results, "github_sha": os.environ.get("GITHUB_SHA"),
              "note": "Non-interactive: no clicks, no gameplay. The user-data folder is isolated (EARTHTOSPACE_USER_DATA), never the runner's real one."}
    stem = "portable-probe" if args.dist else ("installer-probe" if args.layout == "separate" else f"installer-probe-{args.layout}")
    (args.out / f"{stem}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    write_junit(results, args.out / f"{stem}-junit.xml")
    for r in results:
        print(f"{r['verdict']:8s} {r['case']}: {r['reason']}")
    print(f"OVERALL {overall}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### {'Portable package self-test' if args.dist else 'Installer lifecycle probe, layout ' + args.layout}: {overall}\n\n| case | verdict | reason |\n|---|---|---|\n")
            for r in results:
                fh.write(f"| {r['case']} | {r['verdict']} | {r['reason']} |\n")
    return {"PASS": 0, "FAIL": EXIT_FAIL, "NOT_RUN": EXIT_NOT_RUN}[overall]


if __name__ == "__main__":
    raise SystemExit(main())
