"""B2-PERF-03: AI-command / state-hash invariance runs (bench.py --warmup 0, every week recorded), N at a time.

    python -I tools/b2_perf03/inv_run.py OUT_DIR "base=ROOT,perf02=ROOT,perf03=ROOT,perf03off=ROOT|--cache off" N

Same 9 case / seed jobs as B2-PERF-02. A variant may carry extra bench.py arguments after '|'.
Then: python -I tools/b2_perf02/invariance.py OUT_DIR TABLE_DIR (compares every variant with 'base').
"""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1] / "b2_perf02" / "bench.py"
JOBS = [("2035", 42), ("2035", 777), ("2035", 1000), ("1957", 1000), ("1957", 42), ("m1", 42), ("1836", 42),
        ("m4-600-40", 42), ("codex-500-1", 42)]


def main():
    out = Path(sys.argv[1])
    variants = dict(v.split("=", 1) for v in sys.argv[2].split(","))
    n = int(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)

    def one(job):
        (case, seed), (name, spec) = job
        root, _, extra = spec.partition("|")
        if (out / f"timing-{case}-s{seed}-{name}-r0.json").exists():
            return
        env = {**os.environ, "B2PERF02_CASES": str(out.parent / "cases"),
               "NUMBA_CACHE_DIR": str(out.parent / "nbcache_inv" / Path(root).name)}
        cp = subprocess.run([sys.executable, "-I", "-B", str(BENCH), "--root", root, "--variant", name, "--case", case,
                             "--seed", str(seed), "--warmup", "0", "--mode", "timing", "--out", str(out), *extra.split()],
                            env=env, capture_output=True, text=True)
        with open(out / "inv.log", "a", encoding="utf-8") as lg:
            lg.write(json.dumps({"case": case, "seed": seed, "variant": name, "extra": extra, "rc": cp.returncode,
                                 "err": cp.stderr[-800:] if cp.returncode else ""}) + "\n")

    # one priming job per distinct root first, so parallel jobs do not race to fill the same Numba cache
    seen = {}
    for name, spec in variants.items():
        seen.setdefault(spec.partition("|")[0], (name, spec))
    with ThreadPoolExecutor(n) as ex:
        list(ex.map(one, [(("codex-500-1", 42), v) for v in seen.values()]))
    with ThreadPoolExecutor(n) as ex:
        list(ex.map(one, [(j, v) for j in JOBS for v in variants.items()]))


if __name__ == "__main__":
    main()
