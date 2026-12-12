"""B2-PERF-07 M02-01 runner (protocol docs/b2_perf07/M02_01_PROTOCOL.md). Windows and Linux.

    python -I tools/b2_perf07/m02_runner.py OUT RUN_ID CONFIG.json SERIES[,SERIES...] [--trial-rounds N]
(--trial-rounds caps every series at N rounds: tool trials only, never used for the protocol's judgement)
CONFIG.json: {"variants": {"main": ROOT, "p04": ROOT, "p05": ROOT, "p06": ROOT, "p07": ROOT}}
Every run writes into OUT/<RUN_ID>/ (refused if it exists): one file per run, named by series, load level,
variant, round and position, so nothing can be overwritten (B2-PERF-06 P06-OI-03); every run is appended to
OUT/<RUN_ID>/<series>.csv as soon as it ends; nothing is dropped or re-run. Numba caches: OUT/<RUN_ID>/nbc/<variant>.

S1   the existing pytest test unchanged, 24 rounds x 5 variants, Williams design for 5 (10 sequences, round r uses
     sequence (r-1) mod 10), one process at a time
W    tools/b2_perf07/work_cost.py --reps 8, 12 rounds x (main, p06, p07), Williams design for 3 (6 sequences)
S2a  m02_probe.py, 12 rounds x 5 variants (S1's order rule)
S3L1 m02_probe.py under a stated load of cpu_count//2 busy-loop processes, 6 rounds x (main, p06, p07)
"""
# B2-PERF-07 FIX01 copy (DEC-0259): only the variant names differ from tools/b2_perf07/m02_runner.py. The FIX01 candidate
# "f01" takes the p05 slot in the 5-variant design (S1, S2a) and the p07 slot in the 3-variant design (W, S3L1).
# Rounds, Williams sequences, commands, limits and judgement rules are unchanged (docs/b2_perf07_fix01/M02_FIX01_PROTOCOL.md).

import csv, json, os, re, subprocess, sys, time
from pathlib import Path

PY = sys.executable
BASE, RUN_ID, CONFIG = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
SERIES = sys.argv[4].split(",")
TRIAL = int(sys.argv[sys.argv.index("--trial-rounds") + 1]) if "--trial-rounds" in sys.argv else 0
cap = (lambda n: min(n, TRIAL)) if TRIAL else (lambda n: n)
RUN = BASE / RUN_ID
RUN.mkdir(parents=True, exist_ok=False)
HERE = Path(__file__).resolve().parents[1] / "b2_perf07"  # unchanged work_cost.py / m02_probe.py
V = json.loads(CONFIG.read_text(encoding="utf-8"))["variants"]
(RUN / "config.json").write_text(json.dumps({"variants": V, "series": SERIES, "python": PY, "trial_rounds": TRIAL}, indent=1),
                                 encoding="utf-8")
NCPU = os.cpu_count()
W5 = [[0, 1, 4, 2, 3], [1, 2, 0, 3, 4], [2, 3, 1, 4, 0], [3, 4, 2, 0, 1], [4, 0, 3, 1, 2]]
W5 = W5 + [list(reversed(s)) for s in W5]
W3 = [[0, 1, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0], [0, 2, 1], [1, 0, 2]]
ALL5 = ["main", "p04", "p06", "p07", "f01"]
TRIO = ["main", "p06", "f01"]

if os.name == "nt":
    import ctypes, ctypes.wintypes as wt

    class FT(ctypes.Structure):
        _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]

    def sys_times():
        i, k, u = FT(), FT(), FT()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
        v = lambda f: (f.hi << 32) | f.lo
        return v(i), v(k) + v(u)
else:
    def sys_times():
        v = list(map(int, open("/proc/stat").readline().split()[1:]))
        return v[3] + v[4], sum(v)


def busy(a, b):
    tot = b[1] - a[1]
    return round(1 - (b[0] - a[0]) / tot, 4) if tot else ""


def env_for(v):
    return {**os.environ, "NUMBA_CACHE_DIR": str(RUN / "nbc" / v)}


def order5(r):
    return [ALL5[i] for i in W5[(r - 1) % 10]]


def order3(r):
    return [TRIO[i] for i in W3[(r - 1) % 6]]


def append(series, row):
    p = RUN / f"{series}.csv"
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new:
            w.writeheader()
        w.writerow(row)


def run_s1():
    for r in range(1, cap(24) + 1):
        for pos, v in enumerate(order5(r), 1):
            d = RUN / "S1" / v; d.mkdir(parents=True, exist_ok=True)
            log = d / f"S1-r{r:02d}-p{pos}-{v}.log"
            a = sys_times(); t = time.perf_counter()
            cp = subprocess.run([PY, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "tests/test_ai_m2.py::test_ai_tick_overhead"],
                                cwd=V[v], env=env_for(v), capture_output=True, text=True, errors="replace")
            wall = time.perf_counter() - t; b = sys_times()
            log.write_text(cp.stdout + cp.stderr, encoding="utf-8")
            m = re.search(r"mean=([\d.]+) ms, peak=([\d.]+) ms", cp.stdout)
            mean, peak = (float(m.group(1)), float(m.group(2))) if m else ("", "")
            append("S1", {"series": "S1", "round": r, "position": pos, "variant": v, "mean_ms": mean, "peak_ms": peak,
                          "mean_lt_2": mean != "" and mean < 2.0, "peak_lt_8": peak != "" and peak < 8.0,
                          "pytest_rc": cp.returncode, "verdict": "PASS" if cp.returncode == 0 else "FAIL",
                          "system_busy_share": busy(a, b), "wall_s": round(wall, 2), "log": str(log.relative_to(RUN))})
            print("S1", r, pos, v, mean, peak, cp.returncode, flush=True)


def run_w():
    for r in range(1, cap(12) + 1):
        for pos, v in enumerate(order3(r), 1):
            d = RUN / "W" / v; d.mkdir(parents=True, exist_ok=True)
            out = d / f"W-r{r:02d}-p{pos}-{v}.json"
            a = sys_times()
            cp = subprocess.run([PY, "-I", str(HERE / "work_cost.py"), V[v], str(out), "--reps", "8"],
                                env=env_for(v), capture_output=True, text=True, errors="replace")
            b = sys_times()
            append("W", {"series": "W", "round": r, "position": pos, "variant": v, "rc": cp.returncode, "system_busy_share": busy(a, b),
                         "json": str(out.relative_to(RUN)), "stdout": cp.stdout.strip()[-200:], "stderr": cp.stderr.strip()[-300:]})
            print("W", r, pos, v, cp.stdout.strip(), cp.returncode, flush=True)


def probe(series, r, pos, v, load=""):
    lvl = load.split(":")[0] if load else ""
    d = RUN / series / v; d.mkdir(parents=True, exist_ok=True)
    out = d / f"{series}{('-' + lvl) if lvl else ''}-r{r:02d}-p{pos}-{v}.json"
    assert not out.exists()
    a = sys_times()
    cp = subprocess.run([PY, "-I", str(HERE / "m02_probe.py"), V[v], str(out), "--label", f"{series}-r{r}-{v}"],
                        env=env_for(v), capture_output=True, text=True, errors="replace")
    b = sys_times()
    append(series, {"series": series, "round": r, "position": pos, "variant": v, "load": load, "rc": cp.returncode,
                    "system_busy_share_outer": busy(a, b), "json": str(out.relative_to(RUN)),
                    "stdout": cp.stdout.strip()[-200:], "stderr": cp.stderr.strip()[-300:]})
    print(series, r, pos, v, load, cp.stdout.strip(), cp.returncode, flush=True)


def run_s2a():
    for r in range(1, cap(12) + 1):
        for pos, v in enumerate(order5(r), 1):
            probe("S2a", r, pos, v)


def run_s3l1():
    n = NCPU // 2
    for r in range(1, cap(6) + 1):
        for pos, v in enumerate(order3(r), 1):
            procs = [subprocess.Popen([PY, "-I", "-c", "import time\nt=time.time()+600\nwhile time.time()<t: pass"]) for _ in range(n)]
            time.sleep(2.0)
            try:
                probe("S3L1", r, pos, v, f"L1:{n}_busy_loops_of_{NCPU}_logical_cpus")
            finally:
                for p in procs:
                    p.terminate()
                for p in procs:
                    p.wait()


for s in SERIES:
    print("series", s, time.strftime("%H:%M:%S"), flush=True)
    {"S1": run_s1, "W": run_w, "S2a": run_s2a, "S3L1": run_s3l1}[s]()
print("done", time.strftime("%H:%M:%S"), flush=True)
