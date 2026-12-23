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
    M2  (acceptance R3) a disposable copy with an identical second STAGE_MANIFEST.json under _internal: case ``none`` ->
        exit 1, the bundle check the only failed check, naming the second copy (one canonical manifest, next to the EXE)
    M3  (acceptance R3) a disposable copy whose STAGE_MANIFEST.json sits only under _internal: exit 1, the bundle check ("not
        found next to the EXE", the copy named) and - the same file being the stable-package marker - the Numba cache check
        fail, nothing else; the build identity names no commit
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
Acceptance R3 (``sky_case_contract``): every field of the sky case is present, typed and agrees with the case and with the
other fields - kernel folder / satellite folder / switch / status code / the four file states / the base reason (recomputed
with game/sky/status.reason) / the satellite state and its exact text (recomputed with the game's rule) / the satellite file
table / per-date totals recounted from the per-moon words - and sky_metadata is exactly the pinned pair (or exactly the
refusal in pair-mismatch). One edited field in an otherwise valid report is refused.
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


SKY_CASE_KEYS = frozenset({"case", "kernel_dir_set", "satellite_dir_set", "satellite_switch", "kernel_status", "base_reason",
                           "satellite_state", "satellite_reason", "satellite_files", "report_text_sha256", "dates", "families",
                           "problems"})
DATE_KEYS = frozenset({"tdb", "dated_bodies", "moons_drawn", "moon_reasons", "evidence", "body_evidence"})
EVIDENCE_WORDS = frozenset({"fitted_unsplit", "predicted"})  # the catalogue never rates these files "observed"
# The satellite file table of an OPEN sky: the five satellite kernels and pck00011.tpc (read with them for the moons' rotation)
SAT_TABLE_EXTRA = ("pck00011.tpc",)
# The detail of a FAILED satellite source in case pair-mismatch: the extended sky refuses the altered pair before any file
SAT_FAILED_PAIR_DETAIL = "SkyDataUnavailable"
# Per case: kernel folder set, satellite folder set, switch on (None: not fixed by the case), the kernel status codes allowed
CASE_SETUP: dict[str, tuple[bool | None, bool | None, bool | None, tuple[str, ...]]] = {
    "none": (False, False, None, ("DIR_NOT_SET",)),
    "base": (True, None, False, ("READY",)),
    "full": (True, True, True, ("READY",)),
    "sat-missing": (True, True, True, ("READY",)),
    "sat-rejected": (True, True, True, ("READY",)),
    "base-missing": (True, None, None, ("FILE_MISSING",)),
    "base-bad": (True, None, None, ("SIZE", "HASH")),
    "pair-mismatch": (None, None, True, ("READY", "DIR_NOT_SET")),
}


def expected_sky_metadata() -> dict:
    """The sky_metadata section of a run whose pair is the shipped one: the policy pins and the committed pair's own counts."""
    from game.sky import ext_manifest as M
    from game.sky import source_catalog as SC

    policy = json.loads((ROOT / "build" / "release_assets_policy.json").read_text(encoding="utf-8"))
    pins = {g["id"]: g.get("sha256") for g in policy["groups"]}
    raw = Path(SC.CATALOG_PATH).read_bytes()
    return {"catalogue_sha256": pins["s32-source-catalog"], "manifest_sha256": pins["s32-ext-manifest"],
            "catalogue_bodies": len(SC.loads(raw)["bodies"]), "manifest_files": len(M.load()["files"])}


def sky_case_contract(sc: dict, kind: str, file: str) -> list[str]:
    """Acceptance R3: every field of the sky_case section must be present, typed and agree with the case and with each other.

    The values the game derives are derived again here from the fields they depend on, with the game's own rules
    (game/sky/status.reason, game/engine1/adapters/dated_sky.open_satellites): the base reason from the kernel status, the
    satellite state and its text from the switch, the base set and the satellite folder, the satellite file table from the
    state, the per-date counts from the per-moon evidence. A report whose fields contradict each other - a valid run with one
    field edited - is refused even when its nonce, EXE SHA-256 and commit are right."""
    from game.engine1.adapters import dated_sky as D
    from game.sky import status as KS
    from game.sky.provider import REQUIRED_FILES

    p: list[str] = []
    want_keys = SKY_CASE_KEYS | ({"base_present"} if kind == "pair-mismatch" else set())
    if set(sc) != want_keys:
        p.append(f"sky_case fields: missing {sorted(want_keys - set(sc))}, unexpected {sorted(set(sc) - want_keys)}")
    for k in ("kernel_dir_set", "satellite_dir_set", "satellite_switch") + (("base_present",) if kind == "pair-mismatch" else ()):
        if not isinstance(sc.get(k), bool):
            p.append(f"sky_case {k} is {sc.get(k)!r}, expected true or false")
    for k in ("base_reason", "satellite_state", "satellite_reason"):
        if not isinstance(sc.get(k), str):
            p.append(f"sky_case {k} is {type(sc.get(k)).__name__}, expected text")
    if sc.get("problems") != []:
        p.append(f"sky_case problems is {sc.get('problems')!r}, expected an empty list")
    rt = sc.get("report_text_sha256")
    if not (isinstance(rt, str) and len(rt) == 64 and all(ch in "0123456789abcdef" for ch in rt)):
        p.append("sky_case report_text_sha256 is not a SHA-256")
    fam = {f: len(v) for f, v in _families().items()}
    if sc.get("families") != fam:
        p.append(f"satellite families {sc.get('families')}, expected {fam} (19 moons, each once)")
    ks = sc.get("kernel_status")
    if not isinstance(ks, dict) or set(ks) != {"code", "files"} or not isinstance(ks.get("files"), dict):
        p.append(f"kernel_status {ks!r}, expected exactly a code and the four file states")
        return p
    code, files = ks.get("code"), ks["files"]
    if list(files) != list(REQUIRED_FILES) or not all(isinstance(v, str) for v in files.values()):
        p.append(f"kernel file states {files}, expected exactly {list(REQUIRED_FILES)} in that order")
        return p
    kd_want, sd_want, sw_want, codes = CASE_SETUP[kind]
    for k, want in (("kernel_dir_set", kd_want), ("satellite_dir_set", sd_want), ("satellite_switch", sw_want)):
        if want is not None and sc.get(k) is not want:
            p.append(f"case {kind} needs {k} {want}, the report says {sc.get(k)}")
    if code not in codes:
        p.append(f"kernel status {code!r}, case {kind} expects {'/'.join(codes)}")
    # the status code and the four file states must tell the same story (game/sky/status.open_sky and _look)
    states = list(files.values())
    if code == "READY" and states != ["OK"] * 4:
        p.append(f"kernel status READY with file states {files}")
    if code == "DIR_NOT_SET" and (states != ["UNCHECKED"] * 4 or sc.get("kernel_dir_set") is not False):
        p.append(f"kernel status DIR_NOT_SET with file states {files} / kernel folder set {sc.get('kernel_dir_set')}")
    if code != "DIR_NOT_SET" and sc.get("kernel_dir_set") is not True:
        p.append(f"kernel status {code} without a kernel folder")
    if code == "FILE_MISSING" and "MISSING" not in states:
        p.append(f"kernel status FILE_MISSING with no file MISSING: {files}")
    if code in ("SIZE", "HASH") and (code not in states or "MISSING" in states):
        p.append(f"kernel status {code} with file states {files}")
    if kind in ("base-missing", "base-bad"):
        bad = "MISSING" if kind == "base-missing" else code
        if files.get(file) != bad or any(v != "OK" for f, v in files.items() if f != file):
            p.append(f"file states {files}, expected {file} {bad} and the other three OK")
    want_reason = KS.reason(KS.KernelStatus(str(code), tuple(KS.FileStatus(n, v, None, None) for n, v in files.items())))
    if sc.get("base_reason") != want_reason:
        p.append(f"base reason {str(sc.get('base_reason'))[:80]!r}, the status says {want_reason[:80]!r}")
    # the satellite state the game derives (dated_sky.open_satellites), and its exact text
    ready = code == "READY"
    if not sc.get("satellite_switch"):
        want_state = D.SAT_OFF
    elif not ready:
        want_state = D.SAT_NO_BASE
    elif not sc.get("satellite_dir_set"):
        want_state = D.SAT_NO_DIR
    else:
        want_state = D.SAT_FAILED if kind == "pair-mismatch" else D.SAT_OPEN
    if sc.get("satellite_state") != want_state:
        p.append(f"satellite state {sc.get('satellite_state')}, the switch/base/folder fields give {want_state}")
    want_text = D.SAT_STATE_KO[want_state] + (f": {SAT_FAILED_PAIR_DETAIL}" if want_state == D.SAT_FAILED else "")
    if sc.get("satellite_reason") != want_text:
        p.append(f"satellite reason {str(sc.get('satellite_reason'))[:70]!r}, expected {want_text!r}")
    table = sc.get("satellite_files")
    if want_state == D.SAT_OPEN:
        want_table = {f: "ok" for f in D.SATELLITE_FILES + SAT_TABLE_EXTRA}
        if kind in ("sat-missing", "sat-rejected"):
            want_table[file] = "missing" if kind == "sat-missing" else "rejected"
        if table != want_table:
            p.append(f"satellite files {table}, expected exactly {want_table}")
    elif table != {}:
        p.append(f"satellite files {table} while satellites are {want_state} (expected none)")
    if kind == "pair-mismatch" and isinstance(sc.get("base_present"), bool):
        if sc["base_present"] is not ready or sc["base_present"] is not sc.get("kernel_dir_set"):
            p.append(f"base_present {sc['base_present']} with kernel status {code} and kernel folder set {sc.get('kernel_dir_set')}")
    # per date: the aggregates are the per-moon facts counted again
    for d in sc.get("dates") if isinstance(sc.get("dates"), list) else []:
        if not isinstance(d, dict) or set(d) != DATE_KEYS:
            p.append(f"date row fields {sorted(d) if isinstance(d, dict) else d!r}, expected {sorted(DATE_KEYS)}")
            continue
        be, mr, ev = d.get("body_evidence"), d.get("moon_reasons"), d.get("evidence")
        if not (isinstance(be, dict) and isinstance(mr, dict) and isinstance(ev, dict)):
            p.append(f"{d.get('tdb')}: evidence / moon reasons are not tables")
            continue
        tdb = d.get("tdb")
        counted: dict[str, int] = {}
        for w in be.values():
            counted[w] = counted.get(w, 0) + 1
        if ev != counted:
            p.append(f"{tdb}: evidence totals {ev} are not the per-moon words counted {counted}")
        if set(ev) - EVIDENCE_WORDS or set(be.values()) - EVIDENCE_WORDS:
            p.append(f"{tdb}: evidence words {sorted(set(ev) | set(be.values()))}, only {sorted(EVIDENCE_WORDS)} are possible")
        if set(be) & set(mr) or not set(be) | set(mr) <= set(D.SATELLITES):
            p.append(f"{tdb}: a moon is both drawn and refused, or not one of the 19")
        if want_state == D.SAT_OPEN and set(be) | set(mr) != set(D.SATELLITES):
            p.append(f"{tdb}: drawn {len(be)} + refused {len(mr)} moons, expected all 19 accounted for")
        if want_state != D.SAT_OPEN and (be or mr):
            p.append(f"{tdb}: moons listed while satellites are {want_state}")
        if d.get("moons_drawn") != len(be):
            p.append(f"{tdb}: moons_drawn {d.get('moons_drawn')} is not the {len(be)} moons with evidence")
        if d.get("dated_bodies") != (ST.BASE_BODIES if ready else 0) + len(be):
            p.append(f"{tdb}: {d.get('dated_bodies')} dated bodies, the base set and drawn moons give "
                     f"{(ST.BASE_BODIES if ready else 0) + len(be)}")
    return p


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
    meta = rep.get("sky_metadata")
    want_meta = ({"refused": "ManifestError", "refusal_reason": ST.MISMATCH_REASON} if kind == "pair-mismatch"
                 else expected_sky_metadata())
    if meta != want_meta:
        p.append(f"sky_metadata {meta}, expected exactly {want_meta}")
    sc = rep.get("sky_case")
    if not isinstance(sc, dict) or sc.get("case") != case:
        p.append(f"no sky_case section for {case!r} (got {sc.get('case') if isinstance(sc, dict) else None!r})")
        return p, "none"
    if sc.get("problems"):
        p.append(f"sky case problems {sc['problems'][:3]}")
    if kind in CASE_SETUP:
        p += sky_case_contract(sc, kind, file)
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


NUMBA_CACHE_WROTE = "Numba wrote or reused cache files in that folder"


def evaluate_refusal(rep: dict, case: str, *, nonce: str, exe_sha256: str, commit: str, code: int | None,
                     failed_checks: tuple[str, ...], detail_has: tuple[str, ...], claims_commit: bool) -> list[str]:
    """Problems (empty = the report proves the EXE refused this folder for exactly the planted reason, acceptance R3): a fresh
    report of this EXE for ``case`` with exit 1, exactly ``failed_checks`` failed (report order, nothing else) and their
    details naming each of ``detail_has``. ``claims_commit``: the build identity names ``commit`` (the canonical manifest is
    there) - else it names no stage manifest at all (none counts)."""
    p: list[str] = []
    if not isinstance(rep, dict) or not rep:
        return ["no report (missing or unreadable)"]
    if code != 1 or rep.get("exit_code") != 1 or rep.get("passed") is not False:
        p.append(f"exit {code} / report exit {rep.get('exit_code')} / passed {rep.get('passed')}, expected a refusal (exit 1)")
    if rep.get("selftest") != ST.REPORT_SCHEMA:
        p.append(f"report schema {rep.get('selftest')!r}, expected {ST.REPORT_SCHEMA}")
    if not nonce or rep.get("nonce") != nonce:
        p.append("the report does not carry this run's nonce (stale or foreign report)")
    if rep.get("requested_sky_case") != case:
        p.append(f"requested case {rep.get('requested_sky_case')!r}, expected {case!r}")
    b = rep.get("build") or {}
    if b.get("frozen") is not True or not exe_sha256 or b.get("executable_sha256") != exe_sha256:
        p.append("not the packaged EXE that was started (frozen / executable_sha256 differ)")
    sm = b.get("stage_manifest")
    if claims_commit and (not isinstance(sm, dict) or sm.get("source_commit") != commit):
        p.append(f"build commit {(sm or {}).get('source_commit') if isinstance(sm, dict) else None}, expected {commit}")
    if not claims_commit and "stage_manifest" in b:
        p.append(f"the build identity names a stage manifest ({(sm or {}).get('source_commit')}) although none counts")
    checks = rep.get("checks") if isinstance(rep.get("checks"), list) else []
    failed = [c for c in checks if c.get("ok") is not True]
    if [c.get("name") for c in failed] != list(failed_checks):
        p.append(f"failed checks {[c.get('name') for c in failed]}, expected exactly {list(failed_checks)}")
    detail = " ".join(str(c.get("detail")) for c in failed)
    p += [f"the refusal does not say: {d}" for d in detail_has if d not in detail]
    return p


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
    # Acceptance R3: one canonical STAGE_MANIFEST.json (next to the EXE). A second copy - identical bytes - and a manifest only
    # under _internal must both be refused by the EXE itself (the bundle check), whatever the identity says.
    # M3: with no STAGE_MANIFEST.json next to the EXE the package is not a stable candidate for build/numba_cache.is_stable_package
    # either (the same file is its marker), so the game keeps no Numba cache: that check fails too, and only those two.
    twin_msg = "second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json"
    for name, move, has, claims, failed in (
            ("M2-twin-stage-manifest-refused", False, (twin_msg,), True, (BUNDLE_OK,)),
            ("M3-stage-manifest-only-in-internal-refused", True,
             ("STAGE_MANIFEST.json not found next to the EXE", twin_msg), False, (BUNDLE_OK, NUMBA_CACHE_WROTE))):
        twin = work / f"{name} 복사본"
        shutil.copytree(dist, twin)
        top = twin / "STAGE_MANIFEST.json"
        shutil.copy2(top, twin / "_internal" / "STAGE_MANIFEST.json")
        if move:
            top.unlink()
        nonce = uuid.uuid4().hex
        code, rep = run_selftest(twin / exe_name(), work, out / f"selftest-acceptance-{name.split('-')[0]}.json", "none", nonce=nonce)
        problems = evaluate_refusal(rep, "none", nonce=nonce, exe_sha256=sha256_file(twin / exe_name()), commit=commit, code=code,
                                    failed_checks=failed, detail_has=has, claims_commit=claims)
        rows.append(row(name, not problems, f"exit {code}; refused: {' | '.join(has)}" + ("; PROBLEMS: " + " | ".join(problems)
                                                                                           if problems else "")))
        shutil.rmtree(twin, ignore_errors=True)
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
