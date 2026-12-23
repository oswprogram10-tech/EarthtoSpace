#!/usr/bin/env python3
"""CI part of the celestial metadata acceptance matrix (docs/installer_celestial_acceptance_matrix.md). No kernels.

The real kernels are external and not on a CI runner, so CI proves the rows that need none:
  --dist <package folder>   (any OS)
    P1  a raw copy of the package (what an installer or a portable unzip writes): the S32 pair's raw bytes are the
        committed blobs, the policy pins and STAGE_MANIFEST.json (tools/installed_metadata_pair_check.py, commit HEAD)
    N1  the copied EXE with a clean environment (no EARTHTOSPACE_SKY_* variable): case ``none`` -> exit 0 (the schematic
        sky, the player-facing setup text, nothing dated, satellites off)
    M1  a disposable copy whose catalogue got one extra byte (valid JSON, other SHA-256) and the satellite switch on:
        case ``pair-mismatch`` -> exit 0 (the loaders refuse the pair; the bundle differs in that file only)
  --setup <Setup.exe>       (Windows, Inno Setup)
    I1  silent per-user install into a temporary folder; the installed pair passes the same raw-byte check
    N2  the installed EXE, clean environment, case ``none`` -> exit 0
    U1  two mock external folders (dummy files named like the 9 kernels, NOT kernels): one outside the install folder and
        one nested inside it; after the silent uninstall both are byte-identical and the installed pair is gone
Writes <out>/celestial-acceptance.json and the self-test reports; prints PASS/FAIL per row. Exit 0 = all PASS.

Acceptance R2: a row passes only on a report that proves the requested case (``evaluate``), never on "exit 0 / passed true":
  * a fresh report: the file is deleted before the run, and the report echoes this run's random nonce;
  * the report schema ets-installer-selftest/2, the requested case and the sky case both equal to the row's case;
  * the exact build: a packaged EXE whose SHA-256 is the EXE that was started, and the STAGE_MANIFEST commit expected;
  * every check passed, and the checks the case needs are present by name;
  * the four dates, each with the expected count of dated bodies, moons drawn, per-moon evidence word (pinned table),
    satellite state and reason, file states, and - for a refusal - the exact refusal reason.
The same evaluation replays a report written elsewhere (for example on the Windows test machine with the official kernels):
  python tools/ci_celestial_acceptance.py --replay <report.json> --case <case> --commit <sha> --exe-sha256 <sha> --nonce <n>
It says whether the report is ``official-kernels`` evidence (the 4 base files verified) or ``no-kernels`` evidence.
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
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from build import installer_selftest as ST  # noqa: E402
from tools import installed_metadata_pair_check as PC  # noqa: E402
from tools.ci_installer_probe import UNINSTALLER, install_command, uninstall_command  # noqa: E402

KERNEL_NAMES = ("de440.bsp", "pck00011.tpc", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf", "mar099.bsp", "jup365.bsp",
                "sat441.bsp", "ura184_part-3.bsp", "nep098_part-1.bsp")
SKY_ENV_PREFIX = "EARTHTOSPACE_SKY_"
CATALOGUE = "_internal/assets/sky/s32_source_catalog.json"


def exe_name() -> str:
    return "EarthtoSpace.exe" if os.name == "nt" else "EarthtoSpace"


def clean_env(extra: dict) -> dict:
    """The CI job's environment without any dated-sky variable or NUMBA_CACHE_DIR, plus ``extra``."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(SKY_ENV_PREFIX) and k != "NUMBA_CACHE_DIR"}
    env.update(extra)
    return env


def run_selftest(exe: Path, work: Path, out: Path, case: str, extra: dict | None = None, timeout: float = 1500.0,
                 nonce: str | None = None) -> tuple[int | None, dict]:
    """Start the EXE once for ``case``. The report file is deleted first, so an old report can never be read back."""
    cwd = work / f"cwd-{out.stem}"
    cwd.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    env = clean_env({"EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_SELFTEST_OUT": str(out), "SOLARIS_NO_ERROR_DIALOG": "1",
                     "EARTHTOSPACE_USER_DATA": str(work / f"ud-{out.stem}"), "LOCALAPPDATA": str(work / f"lad-{out.stem}"),
                     "HOME": str(work / f"home-{out.stem}"), "EARTHTOSPACE_SELFTEST_SKY_CASE": case,
                     ST.ENV_NONCE: nonce or "", **(extra or {})})
    try:
        code = subprocess.run([str(exe)], cwd=str(cwd), env=env, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        code = None
    try:
        rep = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rep = {}
    return code, rep


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


BUNDLE_OK = "packaged bundle matches the staged manifest"
BUNDLE_ALTERED = "packaged bundle differs from the staged manifest only in the altered S32 pair (disposable copy)"
META_OK = "S32 sky catalogue and external manifest found by the dated sky in the application folder and consistent"
BASE_FILES = ("de440.bsp", "pck00011.tpc", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf")


def _families() -> dict[str, tuple[str, ...]]:
    return ST.satellite_families()


def evaluate(rep: dict, case: str, *, nonce: str, exe_sha256: str, commit: str, code: int | None = 0) -> tuple[list[str], str]:
    """Problems (empty = the report proves ``case`` for this exact build and run) and the evidence kind."""
    from game.engine1.adapters import dated_sky as D

    p: list[str] = []
    if not isinstance(rep, dict) or not rep:
        return ["no report (missing or unreadable)"], "none"
    if code != 0 or rep.get("exit_code") != 0 or rep.get("passed") is not True:
        p.append(f"exit {code} / report exit {rep.get('exit_code')} / passed {rep.get('passed')}")
    if rep.get("selftest") != ST.REPORT_SCHEMA:
        p.append(f"report schema {rep.get('selftest')!r}, expected {ST.REPORT_SCHEMA} (an older self-test cannot prove a case)")
    if not nonce or rep.get("nonce") != nonce:
        p.append("the report does not carry this run's nonce (stale or foreign report)")
    if rep.get("requested_sky_case") != case:
        p.append(f"requested case {rep.get('requested_sky_case')!r}, expected {case!r}")
    b = rep.get("build") or {}
    sm = b.get("stage_manifest") or {}
    if b.get("frozen") is not True or not exe_sha256 or b.get("executable_sha256") != exe_sha256:
        p.append("not the packaged EXE that was started (frozen / executable_sha256 differ)")
    if not commit or sm.get("source_commit") != commit:
        p.append(f"build commit {sm.get('source_commit')}, expected {commit}")
    checks = rep.get("checks")
    if not isinstance(checks, list) or not checks:
        p.append("no checks in the report")
        checks = []
    bad = [c.get("name") for c in checks if c.get("ok") is not True]
    if bad:
        p.append(f"failed checks {bad[:5]}")
    kind, _, file = case.partition(":")
    names = {c.get("name") for c in checks}
    need = [f"sky acceptance case {case}"] + ([BUNDLE_ALTERED, ST.MISMATCH_CHECK] if kind == "pair-mismatch" else [BUNDLE_OK, META_OK])
    p += [f"required check missing: {n}" for n in need if n not in names]
    sc = rep.get("sky_case")
    if not isinstance(sc, dict) or sc.get("case") != case:
        p.append(f"no sky_case section for {case!r} (got {sc.get('case') if isinstance(sc, dict) else None!r})")
        return p, "none"
    if sc.get("problems"):
        p.append(f"sky case problems {sc['problems'][:3]}")
    files = (sc.get("kernel_status") or {}).get("files") or {}
    official = all(files.get(f) == "OK" for f in BASE_FILES)
    evidence = "official-kernels" if official else "no-kernels"
    dates = sc.get("dates") if isinstance(sc.get("dates"), list) else []
    if [d.get("tdb") for d in dates] != list(ST.SKY_DATE_LABELS):
        p.append(f"dates {[d.get('tdb') for d in dates]}, expected exactly {list(ST.SKY_DATE_LABELS)}")
        return p, evidence
    sat_state, sat_reason = sc.get("satellite_state"), str(sc.get("satellite_reason") or "")
    fam = _families()
    gone: tuple[str, ...] | None = None  # None: no moon drawn
    dated = 0
    if kind == "none":
        dated = 0
        if (sc.get("kernel_status") or {}).get("code") != "DIR_NOT_SET" or sc.get("kernel_dir_set"):
            p.append("case none needs no kernel folder (status DIR_NOT_SET)")
        want_state = {D.SAT_OFF, D.SAT_NO_BASE}
    elif kind == "base":
        dated, want_state = ST.BASE_BODIES, {D.SAT_OFF}
    elif kind in ("full", "sat-missing", "sat-rejected"):
        gone = () if kind == "full" else fam.get(file, ("?",))
        dated, want_state = ST.BASE_BODIES + len(D.SATELLITES) - len(gone), {D.SAT_OPEN}
        want_files = {f: "ok" for f in D.SATELLITE_FILES}
        if kind != "full":
            want_files[file] = "missing" if kind == "sat-missing" else "rejected"
        got_files = sc.get("satellite_files") if isinstance(sc.get("satellite_files"), dict) else {}
        others = {f: v for f, v in got_files.items() if f not in want_files}  # e.g. pck00011.tpc, read with the satellites
        if {f: got_files.get(f) for f in want_files} != want_files or any(v != "ok" for v in others.values()):
            p.append(f"satellite files {got_files}, expected {want_files} (and any other file ok)")
    elif kind in ("base-missing", "base-bad"):
        dated, want_state = 0, {D.SAT_OFF, D.SAT_NO_BASE}
        bad_states = ("MISSING",) if kind == "base-missing" else ("SIZE", "HASH")
        if files.get(file) not in bad_states or any(files.get(f) != "OK" for f in BASE_FILES if f != file):
            p.append(f"base file states {files}, expected {file} {'/'.join(bad_states)} and the other three OK")
        reason = str(sc.get("base_reason") or "")
        if file not in reason or any(f in reason for f in BASE_FILES if f != file):
            p.append(f"the base reason does not name exactly {file}: {reason[:120]}")
        evidence = "official-kernels (one base file withheld on purpose)" if all(files.get(f) == "OK" for f in BASE_FILES if f != file) else evidence
    elif kind == "pair-mismatch":
        meta = rep.get("sky_metadata") or {}
        if meta.get("refused") != "ManifestError" or meta.get("refusal_reason") != ST.MISMATCH_REASON:
            p.append(f"refusal {meta.get('refused')} / {meta.get('refusal_reason')}, expected ManifestError / '{ST.MISMATCH_REASON}'")
        if sc.get("base_present"):
            dated, want_state = ST.BASE_BODIES, {D.SAT_FAILED}
        else:
            dated, want_state = 0, {D.SAT_OFF, D.SAT_NO_BASE, D.SAT_FAILED}
    else:
        return p + [f"unknown case {case!r}"], evidence
    if sat_state not in want_state or not sat_reason.startswith(D.SAT_STATE_KO.get(sat_state, "\0")):
        p.append(f"satellites {sat_state} '{sat_reason[:60]}', expected {sorted(want_state)} with its reason")
    why = "" if not gone else D.REASON_KO["file_missing" if kind == "sat-missing" else "file_rejected"]
    for i, d in enumerate(dates):
        want = {} if gone is None else {m: ST.SKY_EXPECTED_EVIDENCE[m][i] for m in D.SATELLITES if m not in gone}
        if d.get("dated_bodies") != dated:
            p.append(f"{d['tdb']}: {d.get('dated_bodies')} dated bodies, expected {dated}")
        if d.get("moons_drawn") != len(want) or d.get("body_evidence") != want:
            p.append(f"{d['tdb']}: {d.get('moons_drawn')} moons / evidence {d.get('evidence')}, expected {len(want)} with the pinned phases")
        reasons = d.get("moon_reasons") or {}
        if gone and (set(reasons) != set(gone) or any(v != why for v in reasons.values())):
            p.append(f"{d['tdb']}: moons not drawn {reasons}, expected {list(gone)} with '{why}'")
        if gone is not None and not gone and reasons:
            p.append(f"{d['tdb']}: moons not drawn {sorted(reasons)}, expected none")
    return p, evidence


def evaluated_row(name: str, rep: dict, case: str, *, nonce: str, exe: Path, commit: str, code: int | None, extra: str = "") -> dict:
    problems, evidence = evaluate(rep, case, nonce=nonce, exe_sha256=sha256_file(exe), commit=commit, code=code)
    sc = rep.get("sky_case") or {}
    detail = (f"case {case}; {evidence}; dates {[d.get('dated_bodies') for d in sc.get('dates', [])]}; satellites {sc.get('satellite_state')}"
              + (f"; {extra}" if extra else "") + ("; PROBLEMS: " + " | ".join(problems) if problems else ""))
    r = row(name, not problems, detail)
    r["evidence"] = evidence
    return r


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def row(name: str, ok: bool, detail: str) -> dict:
    print(f"{name}: {'PASS' if ok else 'FAIL'} - {detail}")
    return {"case": name, "verdict": "PASS" if ok else "FAIL", "detail": detail}


def failed_checks(rep: dict) -> list[str]:
    return [c["name"] for c in rep.get("checks", []) if not c.get("ok")]


def dist_rows(dist: Path, work: Path, out: Path) -> list[dict]:
    rows = []
    copy = work / "copy 복사본"
    shutil.copytree(dist, copy)
    res = PC.check(copy)
    rows.append(row("P1-raw-pair-in-copy", res["usable"] and not res["problems"],
                    "; ".join(res["problems"]) or f"pair = committed blobs of {res.get('commit')}"))
    commit = PC.git("rev-parse", "HEAD")
    nonce = uuid.uuid4().hex
    code, rep = run_selftest(copy / exe_name(), work, out / "selftest-acceptance-N1-none.json", "none", nonce=nonce)
    rows.append(evaluated_row("N1-copy-case-none", rep, "none", nonce=nonce, exe=copy / exe_name(), commit=commit, code=code))
    bad = work / "mismatch 불일치"
    shutil.copytree(dist, bad)
    cat = bad / CATALOGUE
    cat.write_bytes(cat.read_bytes() + b"\n")  # still valid JSON; another SHA-256 than the manifest pins
    nonce = uuid.uuid4().hex
    code, rep = run_selftest(bad / exe_name(), work, out / "selftest-acceptance-M1-pair-mismatch.json", "pair-mismatch",
                             {"EARTHTOSPACE_SKY_SATELLITES": "1"}, nonce=nonce)
    rows.append(evaluated_row("M1-disposable-pair-mismatch", rep, "pair-mismatch", nonce=nonce, exe=bad / exe_name(), commit=commit,
                              code=code, extra=f"refused {rep.get('sky_metadata', {}).get('refused')}"))
    shutil.rmtree(bad, ignore_errors=True)
    return rows


def setup_rows(setup: Path, work: Path, out: Path, timeout: float = 900.0) -> list[dict]:
    rows = []
    inst = work / "install 설치"
    log = work / "acceptance-install.log"
    code = subprocess.run(install_command(setup, inst, log), cwd=str(work), timeout=timeout).returncode
    if code != 0 or not (inst / exe_name()).is_file():
        return [row("I1-install", False, f"setup exit {code}")]
    res = PC.check(inst)
    rows.append(row("I1-install-raw-pair", res["usable"] and not res["problems"],
                    "; ".join(res["problems"]) or f"installed pair = committed blobs of {res.get('commit')}"))
    nonce = uuid.uuid4().hex
    code, rep = run_selftest(inst / exe_name(), work, out / "selftest-acceptance-N2-installed-none.json", "none", nonce=nonce)
    rows.append(evaluated_row("N2-installed-case-none", rep, "none", nonce=nonce, exe=inst / exe_name(), commit=PC.git("rev-parse", "HEAD"),
                              code=code))
    outside, nested = work / "my kernels 외부", inst / "my kernels nested"
    for folder in (outside, nested):
        folder.mkdir(parents=True, exist_ok=True)
        for i, n in enumerate(KERNEL_NAMES):
            (folder / n).write_bytes(f"MOCK, not a kernel: {n} {i}\n".encode() * (i + 1))
    before = {"outside": tree(outside), "nested": tree(nested)}
    code = subprocess.run(uninstall_command(inst), cwd=str(work), timeout=timeout).returncode
    deadline = time.monotonic() + 120
    while ((inst / exe_name()).exists() or (inst / UNINSTALLER).exists()) and time.monotonic() < deadline:
        time.sleep(0.5)
    after = {"outside": tree(outside) if outside.is_dir() else {}, "nested": tree(nested) if nested.is_dir() else {}}
    pair_gone = not (inst / CATALOGUE).exists() and not (inst / "_internal/assets/sky/s32_ext_manifest.json").exists()
    kept = after == before and all(len(v) == len(KERNEL_NAMES) for v in after.values())
    rows.append(row("U1-uninstall-keeps-external-files", code == 0 and kept and pair_gone and not (inst / exe_name()).exists(),
                    f"uninstaller exit {code}; outside {len(after['outside'])}/9 and nested {len(after['nested'])}/9 mock files "
                    f"byte-identical: {kept}; installed pair removed: {pair_gone}"))
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dist", type=Path)
    g.add_argument("--setup", type=Path)
    g.add_argument("--replay", type=Path, help="evaluate a report written elsewhere (needs --case --commit --exe-sha256 --nonce)")
    ap.add_argument("--case")
    ap.add_argument("--commit")
    ap.add_argument("--exe-sha256")
    ap.add_argument("--nonce")
    ap.add_argument("--out", type=Path, default=Path("reports"))
    a = ap.parse_args(argv)
    if a.replay:
        if not (a.case and a.commit and a.exe_sha256 and a.nonce):
            print("--replay needs --case, --commit, --exe-sha256 and --nonce")
            return 2
        try:
            rep = json.loads(a.replay.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"unreadable report: {type(exc).__name__}")
            return 2
        problems, evidence = evaluate(rep, a.case, nonce=a.nonce, exe_sha256=a.exe_sha256.lower(), commit=a.commit)
        for x in problems:
            print("  PROBLEM:", x)
        print(f"REPLAY {a.case}: {'PASS' if not problems else 'FAIL'} ({evidence})")
        return 0 if not problems else 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    a.out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="ets-celestial-acceptance-"))
    if a.setup and os.name != "nt":
        rows = [row("ALL", False, "--setup is Windows only")]
    else:
        rows = dist_rows(a.dist.resolve(), work, a.out.resolve()) if a.dist else setup_rows(a.setup.resolve(), work, a.out.resolve())
    name = "celestial-acceptance-dist.json" if a.dist else "celestial-acceptance-setup.json"
    (a.out / name).write_text(json.dumps({"rows": rows, "note": "mock external files only; real kernels are not on CI"}, indent=1,
                                         ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if rows and all(r["verdict"] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
