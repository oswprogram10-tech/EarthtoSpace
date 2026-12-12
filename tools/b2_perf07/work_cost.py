"""B2-PERF-07 target metric: interference-robust work cost of test_ai_tick_overhead's measured span.

The test's sequence (_build_m2_five_power_core(seed=0x5EED_2035), 3 warm-up weeks, gc.collect + gc.freeze,
100 weeks of [create_snapshot + evaluate_all_ai_countries] with step_week between) is replayed REPS times in one
process, each on a freshly built core. The run is deterministic, so week k is the same world state in every
repetition (the command hash of every repetition is checked equal). For each week the minimum span over the
repetitions is taken: the repetition least disturbed by other programs. Work cost = mean over the 100 weeks of
those minima (total span; snapshot and AI parts likewise). Nothing inside the span is added or changed.

    python -I tools/b2_perf07/work_cost.py ROOT OUT.json [--reps 8]
"""
import gc, hashlib, json, os, platform, statistics as S, sys, time
from pathlib import Path
root = Path(sys.argv[1]).resolve(); sys.path[:0] = [str(root), str(root / "tests")]
import game.core  # noqa: E402
assert Path(game.core.__file__).resolve().parents[2] == root, "imported another tree"
from game.ai import evaluate_all_ai_countries  # noqa: E402
from test_ai_m2 import _build_m2_five_power_core  # noqa: E402
REPS = int(sys.argv[sys.argv.index("--reps") + 1]) if "--reps" in sys.argv else 8
P = time.perf_counter
reps = []
for rep in range(REPS):
    core = _build_m2_five_power_core(seed=0x5EED_2035); cids = list(range(5))
    for _ in range(3):
        s = core.create_snapshot(); core.enqueue_commands(evaluate_all_ai_countries(s, cids)); core.step_week()
    gc.collect(); gc.freeze()
    h = hashlib.sha256(); wk = []
    try:
        for _ in range(100):
            t0 = P(); s = core.create_snapshot(); tm = P(); cmds = evaluate_all_ai_countries(s, cids); t1 = P()
            wk.append(((t1 - t0) * 1e3, (tm - t0) * 1e3, (t1 - tm) * 1e3))
            h.update(repr(cmds).encode())
            core.enqueue_commands(cmds); core.step_week()
    finally:
        gc.unfreeze()
    reps.append({"weeks": wk, "cmd_hash": h.hexdigest()})
    del core, s
    gc.collect()
assert len({r["cmd_hash"] for r in reps}) == 1, "repetitions diverged"
n = len(reps[0]["weeks"])
mins = [tuple(min(r["weeks"][i][j] for r in reps) for j in range(3)) for i in range(n)]
res = {"root": root.name, "platform": platform.platform(), "python": platform.python_version(), "pid": os.getpid(),
       "reps": REPS, "cmd_hash": reps[0]["cmd_hash"],
       "work_span_ms": S.mean(m[0] for m in mins), "work_snapshot_ms": S.mean(m[1] for m in mins), "work_ai_ms": S.mean(m[2] for m in mins),
       "first_rep_mean_ms": S.mean(w[0] for w in reps[0]["weeks"]), "first_rep_peak_ms": max(w[0] for w in reps[0]["weeks"]),
       "rep_means_ms": [S.mean(w[0] for w in r["weeks"]) for r in reps], "per_week_min_span_ms": [m[0] for m in mins]}
Path(sys.argv[2]).write_text(json.dumps(res), encoding="utf-8")
print(round(res["work_span_ms"], 4), round(res["work_snapshot_ms"], 4), round(res["work_ai_ms"], 4), round(res["first_rep_mean_ms"], 4))
