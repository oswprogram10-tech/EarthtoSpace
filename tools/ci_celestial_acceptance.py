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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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


def run_selftest(exe: Path, work: Path, out: Path, case: str, extra: dict | None = None, timeout: float = 1500.0) -> tuple[int | None, dict]:
    cwd = work / f"cwd-{out.stem}"
    cwd.mkdir(parents=True, exist_ok=True)
    env = clean_env({"EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_SELFTEST_OUT": str(out), "SOLARIS_NO_ERROR_DIALOG": "1",
                     "EARTHTOSPACE_USER_DATA": str(work / f"ud-{out.stem}"), "LOCALAPPDATA": str(work / f"lad-{out.stem}"),
                     "HOME": str(work / f"home-{out.stem}"), "EARTHTOSPACE_SELFTEST_SKY_CASE": case, **(extra or {})})
    try:
        code = subprocess.run([str(exe)], cwd=str(cwd), env=env, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        code = None
    try:
        rep = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rep = {}
    return code, rep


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
    code, rep = run_selftest(copy / exe_name(), work, out / "selftest-acceptance-N1-none.json", "none")
    case = rep.get("sky_case", {})
    rows.append(row("N1-copy-case-none", code == 0 and rep.get("passed") is True,
                    f"exit {code}; failed {failed_checks(rep)}; dates {[d.get('dated_bodies') for d in case.get('dates', [])]}; "
                    f"satellites {case.get('satellite_state')}"))
    bad = work / "mismatch 불일치"
    shutil.copytree(dist, bad)
    cat = bad / CATALOGUE
    cat.write_bytes(cat.read_bytes() + b"\n")  # still valid JSON; another SHA-256 than the manifest pins
    code, rep = run_selftest(bad / exe_name(), work, out / "selftest-acceptance-M1-pair-mismatch.json", "pair-mismatch",
                             {"EARTHTOSPACE_SKY_SATELLITES": "1"})
    rows.append(row("M1-disposable-pair-mismatch", code == 0 and rep.get("passed") is True,
                    f"exit {code}; failed {failed_checks(rep)}; refused {rep.get('sky_metadata', {}).get('refused')}"))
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
    code, rep = run_selftest(inst / exe_name(), work, out / "selftest-acceptance-N2-installed-none.json", "none")
    rows.append(row("N2-installed-case-none", code == 0 and rep.get("passed") is True, f"exit {code}; failed {failed_checks(rep)}"))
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
    ap.add_argument("--out", type=Path, default=Path("reports"))
    a = ap.parse_args(argv)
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
