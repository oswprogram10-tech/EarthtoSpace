"""B2-PERF-07 invariance runner (from tools/b2_perf03/inv_run.py, PERF-04 tools commit dc05a08).

Changes (B2-PERF-06 P06-OI-02, B2-PERF-07 item 10):
- every invocation writes into its own run directory OUT/<run_id>; an existing run directory is refused, so no
  earlier result is ever skipped, reused or overwritten;
- the synthetic case files are written once, sequentially, before any parallel job (bench.py --prepare-cases,
  which also writes atomically), so no job can read a half-written case file;
- every job's return code and stderr tail go to OUT/<run_id>/inv.log (JSON lines), failures included.

    python -I tools/b2_perf07/inv_run.py OUT RUN_ID "base=ROOT,perf07=ROOT,perf07off=ROOT|--cache off" N
Then: python -I tools/b2_perf07/invariance.py OUT/RUN_ID/runs TABLE_DIR (compares every variant with 'base').
Same 9 case / seed jobs as B2-PERF-02..06.
"""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BENCH = Path(__file__).resolve().parent / "bench.py"
JOBS = [("2035", 42), ("2035", 777), ("2035", 1000), ("1957", 1000), ("1957", 42), ("m1", 42), ("1836", 42),
        ("m4-600-40", 42), ("codex-500-1", 42)]


def main():
    base, run_id = Path(sys.argv[1]), sys.argv[2]
    variants = dict(v.split("=", 1) for v in sys.argv[3].split(","))
    n = int(sys.argv[4])
    run = base / run_id
    run.mkdir(parents=True, exist_ok=False)  # refuse to reuse a run directory
    out, cases, nbc = run / "runs", run / "cases", run / "nbcache_inv"
    out.mkdir()
    log_path = out / "inv.log"

    def env_for(root):
        return {**os.environ, "B2PERF02_CASES": str(cases), "NUMBA_CACHE_DIR": str(nbc / Path(root).name)}

    first_root = next(iter(variants.values())).partition("|")[0]
    cp = subprocess.run([sys.executable, "-I", "-B", str(BENCH), "--root", first_root, "--prepare-cases", "--out", str(out)],
                        env=env_for(first_root), capture_output=True, text=True)
    with open(log_path, "a", encoding="utf-8") as lg:
        lg.write(json.dumps({"step": "prepare_cases", "rc": cp.returncode, "out": cp.stdout.strip()[-400:],
                             "err": cp.stderr[-800:] if cp.returncode else ""}) + "\n")
    if cp.returncode:
        raise SystemExit("case preparation failed: " + cp.stderr[-400:])

    def one(job):
        (case, seed), (name, spec) = job
        root, _, extra = spec.partition("|")
        cp = subprocess.run([sys.executable, "-I", "-B", str(BENCH), "--root", root, "--variant", name, "--case", case,
                             "--seed", str(seed), "--warmup", "0", "--mode", "timing", "--out", str(out), *extra.split()],
                            env=env_for(root), capture_output=True, text=True)
        with open(log_path, "a", encoding="utf-8") as lg:
            lg.write(json.dumps({"case": case, "seed": seed, "variant": name, "extra": extra, "rc": cp.returncode,
                                 "err": cp.stderr[-800:] if cp.returncode else ""}) + "\n")

    # one priming job per distinct root first (each fills its own Numba cache), then all jobs
    seen = {}
    for name, spec in variants.items():
        seen.setdefault(spec.partition("|")[0], (name, spec))
    prime = run / "prime"
    prime.mkdir()

    def prime_one(v):
        name, spec = v
        root = spec.partition("|")[0]
        cp = subprocess.run([sys.executable, "-I", "-B", str(BENCH), "--root", root, "--variant", name, "--case", "codex-500-1",
                             "--seed", "42", "--warmup", "0", "--mode", "timing", "--weeks", "3", "--out", str(prime)],
                            env=env_for(root), capture_output=True, text=True)
        with open(log_path, "a", encoding="utf-8") as lg:
            lg.write(json.dumps({"step": "prime", "variant": name, "rc": cp.returncode,
                                 "err": cp.stderr[-800:] if cp.returncode else ""}) + "\n")

    with ThreadPoolExecutor(n) as ex:
        list(ex.map(prime_one, list(seen.values())))
    with ThreadPoolExecutor(n) as ex:
        list(ex.map(one, [(j, v) for j in JOBS for v in variants.items()]))


if __name__ == "__main__":
    main()
