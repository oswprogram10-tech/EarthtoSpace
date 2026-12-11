"""B2-PERF-02 paired benchmark driver: every case x variant x repetition, strictly one process at a time.

Order: repetition r runs the variants rotated by r (base, P01, P03, P02, combination -> P01, P03, P02, combination,
base -> ...), case by case, so heat / cache / power drift is spread over the variants instead of hitting the
last one. Every variant first runs one untimed priming process (fills its own Numba cache; its cold JIT time is
recorded). Then the timing runs start warm. The cprofile pass (call counts) runs after all timing runs.

    python -I tools/b2_perf02/paired.py --out DIR --variants base=PATH,p01=PATH,... [--reps 3]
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
CASES = ["1836", "codex-500-1", "m4-600-40", "codex-1000-1"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--variants", required=True)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--skip-cprofile", action="store_true")
    a = ap.parse_args(argv)
    # name=ROOT or name=ROOT|extra bench.py args (B2-PERF-03: e.g. "p03off=D:/x|--cache off")
    variants = [tuple(v.split("=", 1)) for v in a.variants.split(",")]
    cases = a.cases.split(",")
    a.out.mkdir(parents=True, exist_ok=True)
    log = open(a.out / "paired.log", "a", encoding="utf-8")
    env_base = {**os.environ, "B2PERF02_CASES": str(a.out / "cases")}

    def run(name, root, case, mode, rep, sub):
        env = {**env_base, "NUMBA_CACHE_DIR": str(a.out / "nbcache" / Path(root.partition("|")[0]).name)}
        d = a.out / sub
        d.mkdir(parents=True, exist_ok=True)
        t = time.perf_counter()
        root, _, extra = root.partition("|")
        cp = subprocess.run([sys.executable, "-I", "-B", str(HERE / "bench.py"), "--root", root, "--variant", name, "--case", case,
                             "--mode", mode, "--rep", str(rep), "--out", str(d), *extra.split()], env=env, capture_output=True, text=True)
        rec = {"variant": name, "case": case, "mode": mode, "rep": rep, "rc": cp.returncode, "wall_s": round(time.perf_counter() - t, 1),
               "stdout": cp.stdout.strip()[-300:], "stderr": cp.stderr.strip()[-600:] if cp.returncode else ""}
        log.write(json.dumps(rec) + "\n")
        log.flush()
        print(json.dumps(rec)[:300], flush=True)

    for name, root in variants:  # priming: cold JIT into the variant's own cache, recorded, not used for timing
        run(name, root, "codex-500-1", "timing", 99, "prime")
    for rep in range(a.reps):
        order = variants[rep % len(variants):] + variants[:rep % len(variants)]
        for case in cases:
            for name, root in order:
                run(name, root, case, "timing", rep, "timing")
    if not a.skip_cprofile:
        for case in ("1836", "m4-600-40"):
            for name, root in variants:
                run(name, root, case, "cprofile", 0, "cprofile")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
