"""B2-DET-02 verification matrix (Windows evidence). Runs tools/b2_det02/evidence_collect.py jobs in parallel.

Groups
  a0reg_main   24 conditions x 1000 weeks, the code of --main-root (product base), light records
  a0reg_det02  the same 24 conditions on this checkout, no contract argument (= LEGACY_A0 default), light
  bcos24       the same 24 conditions on this checkout with --numeric-contract DETERMINISTIC_B_COS, light
  full_bcos    the 6 B2-DET-01 B_cos conditions, full records + NPZ (initial, final, B_cos/A0 divergence weeks)
  full_a0      the same 6 conditions, LEGACY_A0, full records + NPZ (compared with the B2-DET-01 A0 reruns)
  repeat       2 of the full B_cos conditions again (same-environment repeat)

The 24 conditions: M1 / 1836 / 1957 / 2035 x seeds 42, 777, 1000 x AI on / off (design 11.8.6 / 11.8.7).

    python -I tools/b2_det02/run_matrix.py --out DIR --main-root MAIN_CHECKOUT [--groups a0reg_main,...] [--jobs 6]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCEN = {"m1": "data/m1_scenario.json", "1836": "data/scenario_1836.json", "1957": "data/scenario_1957.json",
        "2035": "data/scenario_2035.json"}
COND24 = [(s, seed, ai) for s in ("m1", "1836", "1957", "2035") for seed in (42, 777, 1000) for ai in (True, False)]
# B2-DET-01 conditions with the B_cos / A0 divergence interval ends (EVIDENCE-01 comparison) as NPZ weeks
FULL6 = [
    ("2035", 42, True, 400, [335, 372]),
    ("2035", 42, False, 400, [278, 349]),
    ("2035", 777, False, 400, [278, 349]),
    ("1957", 1000, True, 400, [335]),
    ("1957", 777, False, 400, []),
    ("2035", 1000, True, 1000, [278, 339, 660, 687, 777, 860]),
]


def jobs(groups: set[str], main_root: str) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    tool = str(HERE / "evidence_collect.py")
    for s, seed, ai in COND24:
        base = ["--scenario", SCEN[s], "--weeks", "1000", "--seed", str(seed)] + (["--all-ai"] if ai else []) + ["--light"]
        tag = f"s{s}_{seed}_{'on' if ai else 'off'}_1000"
        if "a0reg_main" in groups:
            out.append((f"a0reg_main/{tag}", [tool, "run", "--root", main_root] + base))
        if "a0reg_det02" in groups:
            out.append((f"a0reg_det02/{tag}", [tool, "run"] + base))
        if "bcos24" in groups:
            out.append((f"bcos24/{tag}", [tool, "run", "--numeric-contract", "DETERMINISTIC_B_COS"] + base))
    for s, seed, ai, weeks, div in FULL6:
        npz = ",".join(str(w) for w in sorted({0, weeks, *div}))
        base = ["--scenario", SCEN[s], "--weeks", str(weeks), "--seed", str(seed)] + (["--all-ai"] if ai else []) + ["--npz-weeks", npz]
        tag = f"s{s}_{seed}_{'on' if ai else 'off'}_{weeks}"
        if "full_bcos" in groups:
            out.append((f"full_bcos/{tag}", [tool, "run", "--numeric-contract", "DETERMINISTIC_B_COS"] + base))
        if "full_a0" in groups:
            out.append((f"full_a0/{tag}", [tool, "run"] + base))
        if "repeat" in groups and (s, seed, ai, weeks) in (("2035", 42, True, 400), ("1957", 1000, True, 400)):
            out.append((f"repeat_bcos/{tag}", [tool, "run", "--numeric-contract", "DETERMINISTIC_B_COS"] + base))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--main-root", required=True)
    ap.add_argument("--groups", default="a0reg_main,a0reg_det02,bcos24,full_bcos,full_a0,repeat")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    todo = jobs(set(a.groups.split(",")), a.main_root)
    log = a.out / "matrix.log"

    def run(job):
        name, args = job
        d = a.out / name
        if (d / "run.json").exists():
            return name, 0, 0.0, "skip (done)"
        d.mkdir(parents=True, exist_ok=True)
        t = time.perf_counter()
        with open(str(d) + ".log", "w", encoding="utf-8") as f:
            rc = subprocess.run([sys.executable, "-I", "-B"] + args + ["--out", str(d)], cwd=ROOT, stdout=f, stderr=subprocess.STDOUT,
                                env={**os.environ, "PYTHONHASHSEED": "0"}).returncode
        return name, rc, time.perf_counter() - t, ""

    with ThreadPoolExecutor(a.jobs) as ex, open(log, "a", encoding="utf-8") as lf:
        for name, rc, dt, note in ex.map(run, todo):
            line = json.dumps({"job": name, "rc": rc, "s": round(dt, 1), "note": note})
            print(line, flush=True)
            lf.write(line + "\n")
            lf.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
