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
    M4-M6 (acceptance R4) another build's manifest under _internal / next to the EXE (candidate under _internal), and a
        lower-case-only manifest: refused the same way. R4: every layout refusal stops at the layout - exactly the bundle
        check (failed) and the early-stop check, Numba and the game never loaded, nothing written anywhere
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
  python tools/ci_celestial_acceptance.py --replay <report.json> --case <case> --commit <sha> --nonce <n> --package <folder>
It says whether the report is ``official-kernels`` evidence (the 4 base files verified) or ``no-kernels`` evidence.
Acceptance R4 (``judged_run``, ``expected_evidence``, ``verify_expected``): values are compared type-aware (false is not 0) and
against evidence computed WITHOUT the report - the EXE and canonical manifest identity read from the package folder, the source
tree from git, this checker's own bundle comparison, and the sky case recomputed by this checkout's source in a separate
process with the same dated-sky variables. Each EXE start runs in a fresh sandbox (cwd, user data, LOCALAPPDATA, HOME, XDG
cache, temp): a passing start may change only its user data and cache, a refused start nothing. A replay therefore needs
``--package <folder of the EXE>`` or ``--expected <file from --make-expected>``; without it the verdict is NOT_VERIFIED (exit 3).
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


SANDBOX = ("cwd", "ud", "lad", "home", "xdg", "tmp")  # working folder, user data, LOCALAPPDATA, HOME, XDG cache, temp


def sandbox(work: Path, stem: str) -> dict[str, Path]:
    """Fresh folders for one start of the EXE (acceptance R4): every place a start may write to is one of these, so a
    before/after comparison shows exactly what the start left behind. The user-data folder is created by the self-test."""
    box = {k: work / f"{k}-{stem}" for k in SANDBOX}
    for k, d in box.items():
        if k != "ud":
            d.mkdir(parents=True, exist_ok=True)
    return box


def snapshot(box: dict[str, Path], pkg: Path) -> dict[str, dict[str, str] | None]:
    """Every file (SHA-256) of the sandbox folders and of the package folder; None for a folder that does not exist."""
    return {k: (tree(d) if d.is_dir() else None) for k, d in {**box, "package": pkg}.items()}


def left_behind(before: dict, after: dict, keys: tuple[str, ...]) -> list[str]:
    """Files added, changed or removed in ``keys`` between two snapshots (folder/relative path)."""
    out: list[str] = []
    for k in keys:
        b, a = before.get(k), after.get(k)
        if b is None and a is None:
            continue
        if b is None or a is None:
            out.append(f"{k}/ {'created' if b is None else 'removed'} ({len(a or b or {})} files)")
            continue
        out += [f"{k}/{r} {'added' if r not in b else ('removed' if r not in a else 'changed')}"
                for r in sorted(set(a) | set(b)) if a.get(r) != b.get(r)]
    return out


def run_selftest(exe: Path, work: Path, out: Path, case: str, extra: dict | None = None, timeout: float = 1500.0,
                 nonce: str | None = None, box: dict[str, Path] | None = None) -> tuple[int | None, dict]:
    """Start the EXE once for ``case`` in the sandbox ``box`` (made fresh when not given). The report file is deleted first, so
    an old report can never be read back."""
    box = box or sandbox(work, out.stem)
    if out.exists():
        out.unlink()
    env = clean_env({"EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_SELFTEST_OUT": str(out), "SOLARIS_NO_ERROR_DIALOG": "1",
                     "EARTHTOSPACE_USER_DATA": str(box["ud"]), "LOCALAPPDATA": str(box["lad"]), "HOME": str(box["home"]),
                     "XDG_CACHE_HOME": str(box["xdg"]), "TMP": str(box["tmp"]), "TEMP": str(box["tmp"]),
                     "TMPDIR": str(box["tmp"]), "EARTHTOSPACE_SELFTEST_SKY_CASE": case, ST.ENV_NONCE: nonce or "",
                     **(extra or {})})
    try:
        code = subprocess.run([str(exe)], cwd=str(box["cwd"]), env=env, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        code = None
    try:
        rep = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rep = {}
    return code, rep


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def same(a, b) -> bool:
    """JSON equality that also compares types (acceptance R4): ``false`` is not ``0``, ``true`` is not ``1``, ``1.0`` is not
    ``1``; dict keys and list order must match exactly. Python's ``==`` treats ``False == 0`` and would accept an edited
    report."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def is_int(x) -> bool:
    return type(x) is int  # bool is a subclass of int in Python; JSON false/true must not count as 0/1


def is_sha256(x) -> bool:
    return isinstance(x, str) and len(x) == 64 and all(ch in "0123456789abcdef" for ch in x)


def differences(got, want, where: str = "", limit: int = 8) -> list[str]:
    """Where two JSON values differ (type-aware, as ``same``): at most ``limit`` short paths."""
    out: list[str] = []

    def walk(a, b, at: str) -> None:
        if len(out) >= limit or same(a, b):
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b), key=str):
                here = f"{at}.{k}" if at else str(k)
                if k not in a:
                    out.append(f"{here}: missing (expected {str(b[k])[:60]})")
                elif k not in b:
                    out.append(f"{here}: unexpected field")
                else:
                    walk(a[k], b[k], here)
            return
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            for i, (x, y) in enumerate(zip(a, b)):
                walk(x, y, f"{at}[{i}]")
            return
        out.append(f"{at}: {json.dumps(a, ensure_ascii=False)[:70]} ({type(a).__name__}), expected "
                   f"{json.dumps(b, ensure_ascii=False)[:70]} ({type(b).__name__})")

    walk(got, want, where)
    return out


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
    # P1 R2: explicit Pluto-system rows (separate from the 10 / 29 rows above, which stay as they were)
    "pluto-base": (True, None, False, ("READY",)),
    "pluto-full": (True, True, True, ("READY",)),
    "pluto-sat-missing": (True, True, True, ("READY",)),
    "pluto-sat-rejected": (True, True, True, ("READY",)),
    "pluto-missing": (True, True, True, ("READY",)),
    "pluto-rejected": (True, True, True, ("READY",)),
}
PLUTO_KEYS = frozenset({"switch", "dir_set", "state", "reason", "files", "dates"})
PLUTO_DATE_KEYS = frozenset({"tdb", "drawn", "evidence", "wording", "reasons", "overview"})
PLUTO_OVERVIEW_KEYS = frozenset({"orbit_lines", "shortest_line", "targets", "pluto_target", "pluto_marker"})


def pluto_section_problems(sc: dict, kind: str) -> list[str]:
    """P1 R2: the pluto section of a pluto-* row, recomputed from the committed catalogue words and the game's own texts."""
    from game.engine1.adapters import dated_sky as D

    pl = sc.get("pluto")
    if not isinstance(pl, dict) or set(pl) != PLUTO_KEYS:
        return [f"pluto section {sorted(pl) if isinstance(pl, dict) else pl!r}, expected exactly {sorted(PLUTO_KEYS)}"]
    p: list[str] = []
    ok_file = kind not in ("pluto-missing", "pluto-rejected")
    want_file = "ok" if ok_file else ("missing" if kind == "pluto-missing" else "rejected")
    if pl.get("switch") is not True or pl.get("dir_set") is not True:
        p.append(f"pluto switch {pl.get('switch')} / folder set {pl.get('dir_set')}, expected both true")
    if pl.get("state") != D.SAT_OPEN or pl.get("reason") != D.PLU_STATE_KO[D.SAT_OPEN]:
        p.append(f"pluto state {pl.get('state')} '{str(pl.get('reason'))[:60]}', expected {D.SAT_OPEN} with its text")
    files = pl.get("files") if isinstance(pl.get("files"), dict) else {}
    if files.get(ST.PLUTO_FILE) != want_file or any(v != "ok" for f, v in files.items() if f != ST.PLUTO_FILE):
        p.append(f"pluto files {files}, expected {ST.PLUTO_FILE} {want_file} (and any other file ok)")
    dates = pl.get("dates") if isinstance(pl.get("dates"), list) else []
    if [d.get("tdb") if isinstance(d, dict) else None for d in dates] != list(ST.SKY_DATE_LABELS):
        return p + [f"pluto dates {[d.get('tdb') if isinstance(d, dict) else d for d in dates]}, expected {list(ST.SKY_DATE_LABELS)}"]
    why = "" if ok_file else D.PLU_REASON_KO["file_missing" if kind == "pluto-missing" else "file_rejected"]
    for i, d in enumerate(dates):
        if set(d) != PLUTO_DATE_KEYS or not isinstance(d.get("overview"), dict) or set(d["overview"]) != PLUTO_OVERVIEW_KEYS:
            p.append(f"{d.get('tdb')}: pluto row fields {sorted(d)}")
            continue
        want_drawn = list(D.PLUTO_SYSTEM) if ok_file else []
        want_ev = {b: ST.SKY_EXPECTED_PLUTO[b][i] for b in want_drawn}
        want_wd = {b: ST.SKY_PLUTO_WORDING[i] for b in want_drawn}
        want_rs = {} if ok_file else {b: why for b in D.PLUTO_SYSTEM}
        if d["drawn"] != want_drawn or not same(d["evidence"], want_ev) or not same(d["wording"], want_wd) \
                or not same(d["reasons"], want_rs):
            p.append(f"{d['tdb']}: Pluto system {d['drawn']} {d['evidence']} {d['wording']} {d['reasons']}, expected "
                     f"{want_drawn} {want_ev} {want_wd} {want_rs}")
        ov = d["overview"]
        n = 8 + (1 if ok_file else 0)
        if not all(is_int(ov.get(k)) for k in ("orbit_lines", "shortest_line", "targets")) \
                or ov["orbit_lines"] != n or ov["shortest_line"] < 2 or ov["targets"] != n \
                or ov.get("pluto_target") is not ok_file or ov.get("pluto_marker") is not ok_file:
            p.append(f"{d['tdb']}: overview {ov}, expected {n} lines of 2 points or more, {n} targets, Pluto {ok_file}")
    return p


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
    want_keys = SKY_CASE_KEYS | ({"base_present"} if kind == "pair-mismatch" else set()) \
        | ({"pluto"} if kind.startswith("pluto-") else set())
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
    if not is_sha256(rt) or rt == "0" * 64:
        p.append("sky_case report_text_sha256 is not a SHA-256")
    fam = {f: len(v) for f, v in _families().items()}
    if not same(sc.get("families"), fam):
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
        if kind in ("sat-missing", "sat-rejected", "pluto-sat-missing", "pluto-sat-rejected"):
            want_table[file] = "missing" if kind.endswith("sat-missing") else "rejected"
        if table != want_table:
            p.append(f"satellite files {table}, expected exactly {want_table}")
    elif table != {}:
        p.append(f"satellite files {table} while satellites are {want_state} (expected none)")
    if kind == "pair-mismatch" and isinstance(sc.get("base_present"), bool):
        if sc["base_present"] is not ready or sc["base_present"] is not sc.get("kernel_dir_set"):
            p.append(f"base_present {sc['base_present']} with kernel status {code} and kernel folder set {sc.get('kernel_dir_set')}")
    pl = sc.get("pluto") if kind.startswith("pluto-") and isinstance(sc.get("pluto"), dict) else {}
    plu_drawn = {r.get("tdb"): len(r.get("drawn") or []) for r in (pl.get("dates") if isinstance(pl.get("dates"), list) else [])
                 if isinstance(r, dict)}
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
        if not same(ev, counted):
            p.append(f"{tdb}: evidence totals {ev} are not the per-moon words counted {counted}")
        if not all(isinstance(v, str) for v in list(be.values()) + list(mr.values())) or not isinstance(tdb, str):
            p.append(f"{tdb}: a per-moon evidence word or reason is not text")
        if set(ev) - EVIDENCE_WORDS or set(be.values()) - EVIDENCE_WORDS:
            p.append(f"{tdb}: evidence words {sorted(set(ev) | set(be.values()))}, only {sorted(EVIDENCE_WORDS)} are possible")
        if set(be) & set(mr) or not set(be) | set(mr) <= set(D.SATELLITES):
            p.append(f"{tdb}: a moon is both drawn and refused, or not one of the 19")
        if want_state == D.SAT_OPEN and set(be) | set(mr) != set(D.SATELLITES):
            p.append(f"{tdb}: drawn {len(be)} + refused {len(mr)} moons, expected all 19 accounted for")
        if want_state != D.SAT_OPEN and (be or mr):
            p.append(f"{tdb}: moons listed while satellites are {want_state}")
        if not is_int(d.get("moons_drawn")) or d.get("moons_drawn") != len(be):
            p.append(f"{tdb}: moons_drawn {d.get('moons_drawn')} is not the {len(be)} moons with evidence")
        extra = plu_drawn.get(tdb, 0)  # P1 R2: Pluto and Charon as drawn on that date (pluto-* rows only)
        if not is_int(d.get("dated_bodies")) or d.get("dated_bodies") != (ST.BASE_BODIES if ready else 0) + len(be) + extra:
            p.append(f"{tdb}: {d.get('dated_bodies')} dated bodies, the base set, drawn moons and Pluto system give "
                     f"{(ST.BASE_BODIES if ready else 0) + len(be) + extra}")
    return p


def check_list_problems(checks: list) -> list[str]:
    """The report's details must be well formed and agree with its summary: each check a {name, ok, detail} record with a
    text name used once, ``ok`` exactly true or false and a text detail (acceptance R4)."""
    p: list[str] = []
    names = []
    for c in checks:
        if not isinstance(c, dict) or set(c) != {"name", "ok", "detail"} or not isinstance(c.get("name"), str) \
                or type(c.get("ok")) is not bool or not isinstance(c.get("detail"), str):
            p.append(f"malformed check record {str(c)[:80]}")
            continue
        names.append(c["name"])
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        p.append(f"check names used more than once: {dup[:3]}")
    return p


def evaluate(rep: dict, case: str, *, nonce: str, exe_sha256: str, commit: str, code: int | None = 0) -> tuple[list[str], str]:
    """Problems (empty = the report proves ``case`` for this exact build and run) and the evidence kind."""
    from game.engine1.adapters import dated_sky as D

    p: list[str] = []
    if not isinstance(rep, dict) or not rep:
        return ["no report (missing or unreadable)"], "none"
    if code != 0 or not is_int(rep.get("exit_code")) or rep.get("exit_code") != 0 or rep.get("passed") is not True:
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
    p += check_list_problems(checks)
    bad = [c.get("name") for c in checks if not isinstance(c, dict) or c.get("ok") is not True]
    if bad:
        p.append(f"failed checks {bad[:5]}")
    kind, _, file = case.partition(":")
    names = {c.get("name") for c in checks}
    need = [f"sky acceptance case {case}"] + ([BUNDLE_ALTERED, ST.MISMATCH_CHECK] if kind == "pair-mismatch" else [BUNDLE_OK, META_OK])
    p += [f"required check missing: {n}" for n in need if n not in names]
    meta = rep.get("sky_metadata")
    want_meta = ({"refused": "ManifestError", "refusal_reason": ST.MISMATCH_REASON} if kind == "pair-mismatch"
                 else expected_sky_metadata())
    if not same(meta, want_meta):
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
    elif kind == "pluto-base":  # P1 R2: the base set and Pluto / Charon, satellites at their default (off)
        dated, want_state = ST.BASE_BODIES + ST.PLUTO_BODIES, {D.SAT_OFF}
        p += pluto_section_problems(sc, kind)
    elif kind in ("full", "sat-missing", "sat-rejected", "pluto-full", "pluto-sat-missing", "pluto-sat-rejected",
                  "pluto-missing", "pluto-rejected"):
        sat_kind = kind.removeprefix("pluto-") if kind.startswith("pluto-sat-") else ("full" if kind.startswith("pluto-") else kind)
        gone = () if sat_kind == "full" else fam.get(file, ("?",))
        dated, want_state = ST.BASE_BODIES + len(D.SATELLITES) - len(gone), {D.SAT_OPEN}
        if kind.startswith("pluto-"):
            p += pluto_section_problems(sc, kind)
            if kind not in ("pluto-missing", "pluto-rejected"):
                dated += ST.PLUTO_BODIES
        want_files = {f: "ok" for f in D.SATELLITE_FILES}
        if sat_kind != "full":
            want_files[file] = "missing" if sat_kind == "sat-missing" else "rejected"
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
    why = "" if not gone else D.REASON_KO["file_missing" if kind.endswith("sat-missing") else "file_rejected"]
    for i, d in enumerate(dates):
        want = {} if gone is None else {m: ST.SKY_EXPECTED_EVIDENCE[m][i] for m in D.SATELLITES if m not in gone}
        if not is_int(d.get("dated_bodies")) or d.get("dated_bodies") != dated:
            p.append(f"{d['tdb']}: {d.get('dated_bodies')} dated bodies, expected {dated}")
        if not is_int(d.get("moons_drawn")) or d.get("moons_drawn") != len(want) or not same(d.get("body_evidence"), want):
            p.append(f"{d['tdb']}: {d.get('moons_drawn')} moons / evidence {d.get('evidence')}, expected {len(want)} with the pinned phases")
        reasons = d.get("moon_reasons") or {}
        if gone and (set(reasons) != set(gone) or any(v != why for v in reasons.values())):
            p.append(f"{d['tdb']}: moons not drawn {reasons}, expected {list(gone)} with '{why}'")
        if gone is not None and not gone and reasons:
            p.append(f"{d['tdb']}: moons not drawn {sorted(reasons)}, expected none")
    return p, evidence


NUMBA_CACHE_WROTE = "Numba wrote or reused cache files in that folder"


def evaluate_refusal(rep: dict, case: str, *, nonce: str, exe_sha256: str, commit: str, code: int | None,
                     failed_checks: tuple[str, ...], detail_has: tuple[str, ...], claims_commit: bool,
                     all_checks: tuple[str, ...] | None = None) -> list[str]:
    """Problems (empty = the report proves the EXE refused this folder for exactly the planted reason, acceptance R3): a fresh
    report of this EXE for ``case`` with exit 1, exactly ``failed_checks`` failed (report order, nothing else) and their
    details naming each of ``detail_has``. ``claims_commit``: the build identity names ``commit`` (the canonical manifest is
    there) - else it names no stage manifest at all (none counts)."""
    p: list[str] = []
    if not isinstance(rep, dict) or not rep:
        return ["no report (missing or unreadable)"]
    if code != 1 or not is_int(rep.get("exit_code")) or rep.get("exit_code") != 1 or rep.get("passed") is not False:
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
    if claims_commit is None and not isinstance(sm, dict):
        p.append("the build identity names no stage manifest, although one lies next to the EXE")
    if claims_commit is False and "stage_manifest" in b:
        p.append(f"the build identity names a stage manifest ({(sm or {}).get('source_commit')}) although none counts")
    checks = rep.get("checks") if isinstance(rep.get("checks"), list) else []
    p += check_list_problems(checks)
    checks = [c for c in checks if isinstance(c, dict)]
    if all_checks is not None and [c.get("name") for c in checks] != list(all_checks):
        p.append(f"checks {[c.get('name') for c in checks][:6]}, expected exactly {list(all_checks)} (acceptance R4: the "
                 f"self-test stops at the layout, before Numba and the player's data)")
    failed = [c for c in checks if c.get("ok") is not True]
    if [c.get("name") for c in failed] != list(failed_checks):
        p.append(f"failed checks {[c.get('name') for c in failed]}, expected exactly {list(failed_checks)}")
    detail = " ".join(str(c.get("detail")) for c in failed)
    p += [f"the refusal does not say: {d}" for d in detail_has if d not in detail]
    return p


# ------------------------------------------------------------------------------------------- independent evidence (R4)
EXPECTED_SCHEMA = "ets-acceptance-expected/1"
APP_DIR = "_internal"  # PyInstaller onedir: the staged files sit under it
PAIR_RELS = ("assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json")
BUILD_KEYS = frozenset({"frozen", "executable_name", "executable_sha256", "stage_manifest", "stage_manifest_sha256"})


def git_tree(commit: str) -> str | None:
    """The git tree of ``commit`` in this checkout (None: git or the commit is not available here)."""
    try:
        return PC.git("rev-parse", f"{commit}^{{tree}}") or None
    except Exception:  # noqa: BLE001 - reported as NOT_VERIFIED by the caller
        return None


def package_identity(pkg: Path, commit: str) -> tuple[dict, list[str], list[str]]:
    """The build section a report of the EXE in ``pkg`` must carry, computed here from the package folder itself (never from a
    report), and what this checkout proves about it: ``(identity, problems, not_verified)``.

    identity: the EXE's name and SHA-256 and - through the same canonical choice the EXE uses - the STAGE_MANIFEST.json next
    to it: its SHA-256, commit, source tree, tree hash and file count. problems: the manifest names another commit than
    ``commit``, its source tree is not the git tree of ``commit``, its tree hash does not match its own file list.
    not_verified: what could not be checked here (no git tree for the commit)."""
    exe = pkg / exe_name()
    ident: dict = {"frozen": True, "executable_name": exe.name}
    problems: list[str] = []
    nv: list[str] = []
    if not exe.is_file():
        return ident, [f"no {exe.name} in the package folder"], nv
    ident["executable_sha256"] = sha256_file(exe)
    manifest, _choice = ST.stage_manifest_choice(pkg)
    if manifest is None:
        return ident, problems, nv
    try:
        m = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ident, [f"the package's STAGE_MANIFEST.json is unreadable ({type(exc).__name__})"], nv
    files = m.get("files") if isinstance(m.get("files"), list) else []
    ident["stage_manifest"] = {"source_commit": m.get("source_commit"), "source_tree": m.get("source_tree"),
                               "tree_sha256": m.get("tree_sha256"), "files": len(files)}
    ident["stage_manifest_sha256"] = sha256_file(manifest)
    if m.get("source_commit") != commit:
        problems.append(f"the package's STAGE_MANIFEST.json names commit {m.get('source_commit')}, expected {commit}")
    tree_sha = git_tree(commit)
    if tree_sha is None:
        nv.append(f"the git tree of {commit[:12]} is not available in this checkout (source_tree not verified)")
    elif m.get("source_tree") != tree_sha:
        problems.append(f"the package's STAGE_MANIFEST.json names source tree {m.get('source_tree')}, git says {tree_sha}")
    if ST.manifest_tree_hash(files) != m.get("tree_sha256"):
        problems.append("the package's STAGE_MANIFEST.json tree_sha256 does not match its own file list")
    if not files:
        problems.append("the package's STAGE_MANIFEST.json lists no file")
    return ident, problems, nv


def bundle_problems(pkg: Path) -> list[str]:
    """This checker's own comparison of the package folder with its canonical STAGE_MANIFEST.json (build/installer_selftest.
    verify_bundle run here on the real files; the EXE's own bundle check is not trusted)."""
    manifest, choice = ST.stage_manifest_choice(pkg)
    if manifest is None:
        return choice
    return choice + ST.verify_bundle(pkg / APP_DIR, manifest, pkg)


_RECOMPUTE = r"""
import json, os, sys
root, case, cat, man = sys.argv[1:5]
sys.path.insert(0, root)
from game.sky import ext_manifest as M, source_catalog as SC
from pathlib import Path
SC.CATALOG_PATH, M.MANIFEST_PATH = Path(cat), Path(man)
from build import installer_selftest as ST
print("SKYCASE " + json.dumps(ST._step_sky_case(ST._Report(), os.environ, case), ensure_ascii=True))
"""


def recompute_sky_case(case: str, pkg: Path, sky_env: dict[str, str], work: Path, timeout: float = 1500.0) -> tuple[dict | None, str]:
    """The sky_case section computed again by THIS checkout's source code in a separate Python process, with the dated-sky
    variables ``sky_env`` (the ones the EXE was started with) and the package's own S32 pair files. Nothing is read from the
    report. ``(section, "")`` or ``(None, why it could not be computed)``."""
    work.mkdir(parents=True, exist_ok=True)
    env = clean_env({**sky_env, "NUMBA_CACHE_DIR": str(work / "numba-cache"), "PYTHONDONTWRITEBYTECODE": "1",
                     "QT_QPA_PLATFORM": "offscreen"})
    env.pop("EARTHTOSPACE_SELFTEST", None)
    cat, man = (pkg / APP_DIR / r for r in PAIR_RELS)
    try:
        r = subprocess.run([sys.executable, "-c", _RECOMPUTE, str(ROOT), case, str(cat), str(man)], cwd=str(work), env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"the recomputation did not finish within {timeout:.0f}s"
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("SKYCASE ")), None)
    if r.returncode != 0 or line is None:
        return None, f"the recomputation failed (exit {r.returncode}): {r.stderr.strip()[-300:]}"
    return json.loads(line[len("SKYCASE "):]), ""


def sky_env_of(extra: dict | None) -> dict[str, str]:
    return {k: v for k, v in (extra or {}).items() if k.startswith(SKY_ENV_PREFIX)}


def expected_evidence(pkg: Path, case: str, commit: str, sky_env: dict[str, str], work: Path, *, recompute: bool = True) -> dict:
    """Everything a report for ``case`` from the EXE in ``pkg`` must equal, computed without the report (acceptance R4)."""
    ident, problems, nv = package_identity(pkg, commit)
    exp = {"schema": EXPECTED_SCHEMA, "case": case, "commit": commit, "build": ident, "package_problems": problems,
           "bundle_problems": bundle_problems(pkg), "sky_env": sorted(sky_env), "not_verified": nv}
    if recompute:
        sc, why = recompute_sky_case(case, pkg, sky_env, work)
        if sc is None:
            exp["not_verified"].append(f"sky_case not recomputed: {why}")
        else:
            exp["sky_case"] = sc
    return exp


def verify_expected(rep: dict, exp: dict | None, case: str, *, refusal: bool = False) -> tuple[list[str], list[str]]:
    """``(problems, not_verified)``: the report against the independently computed evidence ``exp``. A report is proved only
    when both lists are empty; ``exp`` None, or evidence that could not be computed, gives NOT_VERIFIED - never PASS."""
    if not isinstance(exp, dict):
        return [], ["no independent evidence (give the package folder with --package, or --expected)"]
    p: list[str] = []
    nv = list(exp.get("not_verified") or [])
    if exp.get("schema") != EXPECTED_SCHEMA or exp.get("case") != case:
        return [f"the evidence is for {exp.get('schema')} / case {exp.get('case')!r}, not {EXPECTED_SCHEMA} / {case!r}"], nv
    if not refusal:  # a planted layout may name another build on purpose; the refusal itself is what is judged then
        p += [f"package: {x}" for x in exp.get("package_problems") or []]
    bp = exp.get("bundle_problems") or []
    kind = case.partition(":")[0]
    if refusal:
        pass  # the planted layout is what the EXE must refuse; the evaluator checks the refusal itself
    elif kind == "pair-mismatch":
        allowed = {f"changed: {r}" for r in PAIR_RELS}
        if not bp or not set(bp) <= allowed:
            p.append(f"the package differs from its STAGE_MANIFEST.json in {bp[:4]}, expected only the altered S32 pair")
    elif bp:
        p.append(f"the package differs from its STAGE_MANIFEST.json: {bp[:4]}")
    b = rep.get("build") if isinstance(rep, dict) else None
    want_b = exp.get("build") or {}
    if not isinstance(b, dict) or not set(b) <= BUILD_KEYS:
        p.append(f"build section fields {sorted(b) if isinstance(b, dict) else b!r}, allowed {sorted(BUILD_KEYS)}")
    elif not same(b, want_b):
        p += ["build." + d for d in differences(b, want_b)]
    if not refusal:
        if "sky_case" not in exp:
            nv.append("no recomputed sky_case")
        elif not same(rep.get("sky_case"), exp["sky_case"]):
            p += ["recomputed " + d for d in differences(rep.get("sky_case"), exp["sky_case"], "sky_case")]
    return p, nv


def verdict_of(problems: list[str], not_verified: list[str]) -> str:
    return "FAIL" if problems else ("NOT_VERIFIED" if not_verified else "PASS")


def row_v(name: str, verdict: str, detail: str) -> dict:
    print(f"{name}: {verdict} - {detail}")
    return {"case": name, "verdict": verdict, "detail": detail}


NORMAL_UNTOUCHED = ("cwd", "home", "xdg", "tmp", "package")  # a passing start writes only its user data and its cache
EARLY_CHECKS = (ST.BUNDLE_CHECK, ST.EARLY_STOP_CHECK)


def judged_run(name: str, pkg: Path, case: str, commit: str, work: Path, out: Path, extra: dict | None = None,
               refusal: dict | None = None, keep: dict | None = None) -> dict:
    """Start the EXE in ``pkg`` for ``case`` in a fresh sandbox and judge it (acceptance R4) against
      * the report contract (``evaluate``; ``refusal``: ``evaluate_refusal`` with those keyword arguments),
      * the evidence computed here without the report (``expected_evidence``/``verify_expected``: EXE and manifest
        identity from the package folder and git, this checker's own bundle comparison, the sky case recomputed by this
        checkout's source code with the same dated-sky variables), and
      * what the start left behind: a passing start may write only into its own user-data and cache folders; a refused
        start may write nothing at all (only its report, which lies outside the sandbox)."""
    stem = name.split(" ")[0]
    box = sandbox(work, stem)
    before = snapshot(box, pkg)
    nonce = uuid.uuid4().hex
    code, rep = run_selftest(pkg / exe_name(), work, out / f"selftest-acceptance-{stem}.json", case, extra, nonce=nonce, box=box)
    after = snapshot(box, pkg)
    exp = expected_evidence(pkg, case, commit, sky_env_of(extra), work / f"recompute-{stem}", recompute=refusal is None)
    exe_sha = exp["build"].get("executable_sha256", "")
    if refusal is None:
        problems, evidence = evaluate(rep, case, nonce=nonce, exe_sha256=exe_sha, commit=commit, code=code)
        residue = left_behind(before, after, NORMAL_UNTOUCHED)
    else:
        problems, evidence = evaluate_refusal(rep, case, nonce=nonce, exe_sha256=exe_sha, commit=commit, code=code, **refusal), "refusal"
        residue = left_behind(before, after, SANDBOX + ("package",))
    p2, nv = verify_expected(rep, exp, case, refusal=refusal is not None)
    problems = problems + p2 + ([f"left behind {len(residue)} file change(s): {residue[:6]}"] if residue else [])
    verdict = verdict_of(problems, nv)
    sc = rep.get("sky_case") if isinstance(rep.get("sky_case"), dict) else {}
    if refusal is None:
        detail = (f"case {case}; {evidence}; dates {[d.get('dated_bodies') for d in sc.get('dates', []) if isinstance(d, dict)]}; "
                  f"satellites {sc.get('satellite_state')}; independent evidence and recomputed sky case equal; nothing left in "
                  f"{'/'.join(NORMAL_UNTOUCHED)}")
    else:
        failed = [c.get("detail", "")[:150] for c in rep.get("checks", []) if isinstance(c, dict) and c.get("ok") is not True]
        detail = f"exit {code}; refused: {' | '.join(failed)}; nothing written anywhere ({'/'.join(SANDBOX)}/package unchanged)"
    detail += ("; PROBLEMS: " + " | ".join(problems) if problems else "") + ("; NOT VERIFIED: " + " | ".join(nv) if nv else "")
    r = row_v(name, verdict, detail)
    r.update({"evidence": evidence, "exit": code, "nonce": nonce})
    if keep is not None:  # a caller that stores the run (local matrix): the report, the evidence and what was left behind
        keep.update({"report": rep, "expected": exp, "residue": residue, "not_verified": nv, "problems": problems})
    return r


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


TWIN_MSG = "second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json"
NOT_NEXT = "STAGE_MANIFEST.json not found next to the EXE"


def _other_manifest(raw: bytes) -> bytes:
    """Another build's manifest for a twin: the same file list with another commit (different bytes, valid JSON)."""
    m = json.loads(raw)
    m["source_commit"] = "0" * 40
    return (json.dumps(m, indent=1) + "\n").encode()


def _plant(kind: str, pkg: Path) -> None:
    top, internal = pkg / ST.STAGE_MANIFEST_NAME, pkg / APP_DIR / ST.STAGE_MANIFEST_NAME
    raw = top.read_bytes()
    if kind == "twin-identical":
        internal.write_bytes(raw)
    elif kind == "only-internal":
        internal.write_bytes(raw)
        top.unlink()
    elif kind == "twin-candidate-top-other-internal":
        internal.write_bytes(_other_manifest(raw))
    elif kind == "twin-other-top-candidate-internal":
        internal.write_bytes(raw)
        top.write_bytes(_other_manifest(raw))
    elif kind == "lowercase-only":
        top.rename(pkg / "stage_manifest.json")
    else:
        raise ValueError(kind)


# (row, planted layout, words the refusal must contain, identity names the commit: True / names none: False / names the top
# manifest whatever it says: None). Every row: exit 1, exactly the bundle check failed and the early stop recorded, nothing
# written anywhere, and the build identity equal to the one computed here from the planted folder.
LAYOUT_ROWS = (
    ("M2-twin-stage-manifest-refused", "twin-identical", (TWIN_MSG,), True),
    ("M3-stage-manifest-only-in-internal-refused", "only-internal", (NOT_NEXT, TWIN_MSG), False),
    ("M4-twin-other-build-in-internal-refused", "twin-candidate-top-other-internal", (TWIN_MSG,), True),
    ("M5-twin-other-build-on-top-refused", "twin-other-top-candidate-internal", (TWIN_MSG,), None),
    ("M6-lowercase-stage-manifest-refused", "lowercase-only", (NOT_NEXT, "second STAGE_MANIFEST copy or alias: stage_manifest.json"), False),
)


def layout_rows(dist: Path, work: Path, out: Path, commit: str) -> list[dict]:
    rows = []
    for name, kind, has, claims in LAYOUT_ROWS:
        twin = work / f"{name} 복사본"
        shutil.copytree(dist, twin)
        _plant(kind, twin)
        rows.append(judged_run(name, twin, "none", commit, work, out,
                               refusal={"failed_checks": (BUNDLE_OK,), "all_checks": EARLY_CHECKS, "detail_has": has,
                                        "claims_commit": claims}))
        shutil.rmtree(twin, ignore_errors=True)
    return rows


def dist_rows(dist: Path, work: Path, out: Path) -> list[dict]:
    rows = []
    copy = work / "copy 복사본"
    shutil.copytree(dist, copy)
    res = PC.check(copy)
    rows.append(row("P1-raw-pair-in-copy", res["usable"] and not res["problems"],
                    "; ".join(res["problems"]) or f"pair = committed blobs of {res.get('commit')}"))
    commit = PC.git("rev-parse", "HEAD")
    rows.append(judged_run("N1-copy-case-none", copy, "none", commit, work, out))
    bad = work / "mismatch 불일치"
    shutil.copytree(dist, bad)
    cat = bad / CATALOGUE
    cat.write_bytes(cat.read_bytes() + b"\n")  # still valid JSON; another SHA-256 than the manifest pins
    rows.append(judged_run("M1-disposable-pair-mismatch", bad, "pair-mismatch", commit, work, out, {"EARTHTOSPACE_SKY_SATELLITES": "1"}))
    shutil.rmtree(bad, ignore_errors=True)
    # Acceptance R3/R4: one canonical STAGE_MANIFEST.json, next to the EXE. Every other layout is refused by the EXE before
    # it chooses a Numba cache folder or touches the player's data (build/installer_selftest.early_layout_refusal).
    rows += layout_rows(dist, work, out, commit)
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
    rows.append(judged_run("N2-installed-case-none", inst, "none", PC.git("rev-parse", "HEAD"), work, out))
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


def replay(a) -> int:
    """--replay: judge a report written elsewhere. PASS needs the independent evidence: the package folder the report's EXE
    ran from (--package; its dated-sky variables are this shell's EARTHTOSPACE_SKY_* - the same as for the run) or an evidence
    file made from it earlier (--expected, see --make-expected). Without it the verdict is NOT_VERIFIED (exit 3)."""
    try:
        rep = json.loads(a.replay.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"unreadable report: {type(exc).__name__}")
        return 2
    exp = None
    if a.expected:
        try:
            exp = json.loads(a.expected.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"unreadable evidence file: {type(exc).__name__}")
            return 2
    elif a.package:
        sky = {k: v for k, v in os.environ.items() if k.startswith(SKY_ENV_PREFIX)}
        print(f"evidence from {a.package.name}; dated-sky variables set here: {sorted(sky) or 'none'}")
        exp = expected_evidence(a.package.resolve(), a.case, a.commit, sky, Path(tempfile.mkdtemp(prefix="ets-acceptance-recompute-")))
    exe_sha = (a.exe_sha256 or "").lower() or ((exp or {}).get("build") or {}).get("executable_sha256", "")
    problems, evidence = evaluate(rep, a.case, nonce=a.nonce, exe_sha256=exe_sha, commit=a.commit)
    if a.exe_sha256 and exp is not None and a.exe_sha256.lower() != ((exp.get("build") or {}).get("executable_sha256")):
        problems.append("--exe-sha256 is not the SHA-256 of the package's EXE")
    if exp is not None and exp.get("commit") != a.commit:
        problems.append(f"the evidence was made for commit {exp.get('commit')}, not {a.commit}")
    p2, nv = verify_expected(rep, exp, a.case)
    problems += p2
    for x in problems:
        print("  PROBLEM:", x)
    for x in nv:
        print("  NOT VERIFIED:", x)
    v = verdict_of(problems, nv)
    print(f"REPLAY {a.case}: {v} ({evidence})")
    return {"PASS": 0, "FAIL": 1}.get(v, EXIT_NOT_VERIFIED)


EXIT_NOT_VERIFIED = 3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dist", type=Path)
    g.add_argument("--setup", type=Path)
    g.add_argument("--replay", type=Path, help="judge a report written elsewhere (needs --case --commit --nonce, and --package "
                                                "or --expected for a PASS)")
    g.add_argument("--make-expected", type=Path, help="write the independent evidence for --case of the EXE in --package")
    ap.add_argument("--case")
    ap.add_argument("--commit")
    ap.add_argument("--exe-sha256")
    ap.add_argument("--nonce")
    ap.add_argument("--package", type=Path, help="the folder of the EXE that wrote the report (its STAGE_MANIFEST.json next to it)")
    ap.add_argument("--expected", type=Path, help="an evidence file written by --make-expected")
    ap.add_argument("--out", type=Path, default=Path("reports"))
    a = ap.parse_args(argv)
    if a.make_expected:
        if not (a.case and a.commit and a.package):
            print("--make-expected needs --case, --commit and --package")
            return 2
        sky = {k: v for k, v in os.environ.items() if k.startswith(SKY_ENV_PREFIX)}
        exp = expected_evidence(a.package.resolve(), a.case, a.commit, sky, Path(tempfile.mkdtemp(prefix="ets-acceptance-recompute-")))
        a.make_expected.write_text(json.dumps(exp, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"evidence for {a.case} written; not verified: {exp['not_verified'] or 'nothing'}")
        return 0
    if a.replay:
        if not (a.case and a.commit and a.nonce and (a.exe_sha256 or a.package or a.expected)):
            print("--replay needs --case, --commit, --nonce and --package or --expected (or at least --exe-sha256)")
            return 2
        return replay(a)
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
