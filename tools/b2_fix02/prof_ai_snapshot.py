"""B2-FIX-02 phase 5: where the weekly AI and snapshot time goes (cProfile, report only).

    python tools/b2_fix02/prof_ai_snapshot.py [scenario.json|m4] [weeks] [pop_model]
"""
import cProfile
import json
import pstats
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
import game.core  # noqa: E402,F401
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

which = sys.argv[1] if len(sys.argv) > 1 else "m4"
weeks = int(sys.argv[2]) if len(sys.argv) > 2 else 30
pm = int(sys.argv[3]) if len(sys.argv) > 3 else 2
if which == "m4":
    import bench_scale as BS
    scen = BS.make_scenario(600, 40, True)
    scen["pop_model_version"] = pm
    f = Path(tempfile.mkdtemp()) / "s.json"
    f.write_text(json.dumps(scen), encoding="utf-8")
else:
    f = ROOT / "data" / which
core = SimulationCore.load_scenario(str(f), seed=42)
if pm and which != "m4":
    core.state.pop_model_version = pm
ids = list(range(len(core.state.country_id)))
for _ in range(5):  # JIT / warm-up
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
    core.step_week()
snap_t, ai_t, tick_t = [], [], []
prof = cProfile.Profile()
for _ in range(weeks):
    t0 = time.perf_counter(); snap = core.create_snapshot(); t1 = time.perf_counter()
    prof.enable(); cmds = evaluate_all_ai_countries(snap, ids); prof.disable(); t2 = time.perf_counter()
    core.enqueue_commands(cmds); core.step_week(); t3 = time.perf_counter()
    snap_t.append((t1 - t0) * 1e3); ai_t.append((t2 - t1) * 1e3); tick_t.append((t3 - t2) * 1e3)
def st(x):
    x = sorted(x); return f"mean {sum(x)/len(x):7.2f} p95 {x[int(0.95*(len(x)-1))]:7.2f} max {x[-1]:7.2f} ms"
print(f"{which} pm{pm} countries {len(ids)} weeks {weeks}")
print("snapshot", st(snap_t)); print("ai      ", st(ai_t)); print("tick    ", st(tick_t))
ps = pstats.Stats(prof); ps.sort_stats("cumulative").print_stats(28)
