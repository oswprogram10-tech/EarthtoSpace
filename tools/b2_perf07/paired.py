"""B2-PERF-07 paired benchmark driver (from tools/b2_perf02/paired.py, PERF-04 tools commit dc05a08).

Change (B2-PERF-07 item 10): every invocation writes into its own run directory OUT/<run_id> (refused if it
exists); case files are prepared once before any timing run. Order and measurement are unchanged: repetition r
runs the variants rotated by r, case by case, strictly one process at a time; every variant first runs one
untimed priming process (its own Numba cache).

    python -I tools/b2_perf07/paired.py --out DIR --run-id ID --variants base=PATH,p07=PATH,... [--reps 6] [--cases ...]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = ["1836", "1957", "2035", "codex-500-1", "m4-600-40", "codex-1000-1"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--variants", required=True)
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--cases", default=",".join(CASES))
    a = ap.parse_args(argv)
    variants = [tuple(v.split("=", 1)) for v in a.variants.split(",")]
    cases = a.cases.split(",")
    run = a.out / a.run_id
    run.mkdir(parents=True, exist_ok=False)
    log = open(run / "paired.log", "a", encoding="utf-8")
    env_base = {**os.environ, "B2PERF02_CASES": str(run / "cases")}

    def run_one(name, spec, case, mode, rep, sub, extra_args=()):
        root, _, extra = spec.partition("|")
        env = {**env_base, "NUMBA_CACHE_DIR": str(run / "nbcache" / Path(root).name)}
        d = run / sub
        d.mkdir(parents=True, exist_ok=True)
        t = time.perf_counter()
        cmd = [sys.executable, "-I", "-B", str(HERE / "bench.py"), "--root", root, "--out", str(d), *extra_args]
        if mode:
            cmd += ["--variant", name, "--case", case, "--mode", mode, "--rep", str(rep), *extra.split()]
        cp = subprocess.run(cmd, env=env, capture_output=True, text=True)
        rec = {"variant": name, "case": case, "mode": mode, "rep": rep, "rc": cp.returncode, "wall_s": round(time.perf_counter() - t, 1),
               "stdout": cp.stdout.strip()[-300:], "stderr": cp.stderr.strip()[-600:] if cp.returncode else ""}
        log.write(json.dumps(rec) + "\n")
        log.flush()
        print(json.dumps(rec)[:300], flush=True)

    run_one(variants[0][0], variants[0][1], "", "", 0, "prepare", ("--prepare-cases",))
    for name, spec in variants:  # priming: cold JIT into the variant's own cache, recorded, not used for timing
        run_one(name, spec, "codex-500-1", "timing", 99, "prime")
    for rep in range(a.reps):
        order = variants[rep % len(variants):] + variants[:rep % len(variants)]
        for case in cases:
            for name, spec in order:
                run_one(name, spec, case, "timing", rep, "timing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
