"""R2D-WIN-OBSERVER-01 NTFS matrix: python -IB win_observer_matrix.py PKG BASE_TEMP OUT [--controls N]

For each of W1 (NTFS default, case-insensitive) and W1-CS (a directory with the NTFS case-sensitive attribute) and each
console encoding (cp949 = chcp 949 + python -X utf8=0, UTF-8 = chcp 65001 + python -X utf8=1), TEMP/TMP point to a new
directory with Hangul and a space under BASE_TEMP and these run as separate python -IB children:
  verify   gate_tests_ud10.py PKG OUT          16 methods / 18 cases (W1: 1 SKIP is preserved, never counted as pass)
  extra    gate_tests_ud10_extra.py PKG OUT    9 methods / 11 cases with the Windows lock and path observer
  a13      gate_tests_audit13.py PKG
  observer gate_tests_win_observer.py          observer positive controls and counterexamples
  controls gate_tests_win_controls.py PKG OUT N   (only with --controls N)
Each row keeps the exact command, exit code, SHA-256 of the raw output bytes, the consume() verdict of result.json, and
the package hash list before and after (the package must not change). OUT/MATRIX.csv, OUT/<combo>/..., OUT/env.json.
"""
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent


def tree_hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root).rglob("*")) if p.is_file()}


def run(cmd_args, temp, codepage, utf8, log):
    """cmd /c chcp CP & python -X utf8=N -IB ... with TEMP/TMP replaced; raw stdout+stderr bytes kept."""
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp), UD10_RUN_ID=uuid.uuid4().hex)
    py = [sys.executable, "-X", f"utf8={utf8}", "-IB", *map(str, cmd_args)]
    line = subprocess.list2cmdline(py)
    full = f"chcp {codepage} >nul & {line}"
    start = time.time()
    proc = subprocess.run(["cmd.exe", "/d", "/s", "/c", full], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=env, timeout=3600)
    log.write_bytes(proc.stdout)
    return dict(cmd=full, rc=proc.returncode, seconds=round(time.time() - start, 2),
                sha256=hashlib.sha256(proc.stdout).hexdigest(), run_id=env["UD10_RUN_ID"], bytes=len(proc.stdout)), proc


def main():
    args = sys.argv[1:]
    controls = 0
    if "--controls" in args:
        i = args.index("--controls")
        controls = int(args[i + 1])
        del args[i:i + 2]
    pkg, base, out = Path(args[0]).resolve(), Path(args[1]).resolve(), Path(args[2]).resolve()
    out.mkdir(parents=True)
    consume = runpy.run_path(str(HERE / "ud10_result.py"))["consume"]
    pkg_before = tree_hashes(pkg)
    env = dict(platform=platform.platform(), python=sys.version, executable=sys.executable,
               head=subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"], capture_output=True,
                                   text=True).stdout.strip(),
               scripts={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(HERE.glob("*.py"))},
               pkg_files=len(pkg_before), pkg_sha256_of_list=hashlib.sha256(
                   json.dumps(pkg_before, sort_keys=True).encode()).hexdigest(),
               user=os.environ.get("USERNAME"), started=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    rows = []
    for mode in ("W1", "W1-CS"):
        mode_dir = base / f"{mode} 임시 폴더"
        mode_dir.mkdir(exist_ok=True)
        cs = subprocess.run(["fsutil", "file", "queryCaseSensitiveInfo", str(mode_dir)], capture_output=True,
                            text=True, errors="replace").stdout.strip()
        if (mode == "W1-CS") != cs.endswith("enabled."):
            raise SystemExit(f"{mode}: case sensitivity fixture not established: {cs}")
        for enc, cp, utf8 in (("cp949", 949, 0), ("UTF-8", 65001, 1)):
            combo = f"{mode}-{enc}"
            cdir = out / combo
            cdir.mkdir()
            temp = mode_dir / f"{enc} 실행 {uuid.uuid4().hex[:6]}"
            temp.mkdir()
            suites = [("verify", [HERE / "gate_tests_ud10.py", pkg, cdir / "verify"], "Verify"),
                      ("extra", [HERE / "gate_tests_ud10_extra.py", pkg, cdir / "extra"], "Extra"),
                      ("a13", [HERE / "gate_tests_audit13.py", pkg], None),
                      ("observer", [HERE / "gate_tests_win_observer.py", "--out", cdir / "observer.json"], None)]
            if controls:
                suites.append(("controls", [HERE / "gate_tests_win_controls.py", pkg, cdir / "controls", controls],
                               None))
            for name, cmd, suite in suites:
                info, proc = run(cmd, temp, cp, utf8, cdir / f"{name}.log")
                verdict = "rc=%d" % info["rc"]
                if suite:
                    try:
                        data = consume(cdir / name, suite, info["run_id"], info["rc"], proc.stdout)
                        verdict = f"CONSUMED full complete={data['complete']} cases={len(data['results'])}"
                    except (OSError, ValueError, KeyError) as exc:
                        res = cdir / name / "result.json"
                        detail = ""
                        if res.exists():
                            d = json.loads(res.read_bytes())
                            detail = " ".join(f"{k}:{s}" for k, s in d["results"] if s != "PASS")
                        verdict = f"REJECTED ({type(exc).__name__}: {exc}) {detail}".strip()
                tail = proc.stdout.decode("cp949" if utf8 == 0 else "utf-8", "replace").strip().splitlines()[-3:]
                rows.append(dict(combo=combo, ntfs=mode, case_sensitive=cs.endswith("enabled."), encoding=enc,
                                 chcp=cp, python_utf8=utf8, temp=str(temp), suite=name, **info, verdict=verdict,
                                 tail=" | ".join(tail)))
                print(combo, name, info["rc"], verdict, flush=True)
    pkg_after = tree_hashes(pkg)
    env.update(pkg_unchanged=pkg_after == pkg_before, finished=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    (out / "env.json").write_text(json.dumps(env, indent=1, ensure_ascii=False), encoding="utf-8")
    with open(out / "MATRIX.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("PKG unchanged:", env["pkg_unchanged"])
    sys.exit(0 if env["pkg_unchanged"] else 2)


if __name__ == "__main__":
    main()
