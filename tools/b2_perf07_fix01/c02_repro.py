"""B2-PERF-07 FIX01 C02 reproduction (B2-AUDIT-10: KeyError 'tolist' in a real fork child, Linux).

Replays, in ONE process and on any OS, what tests/test_b2_perf03_cache_safety.py::test_real_fork_child does in the
child: the two at-fork hooks run (the issued-snapshot registry and the cache slot are dropped), then the parent's
snapshot is looked up twice (expected: untrusted, 2 bypasses, STATS["tolist"] == [0, 0, 2]) and a snapshot issued
in the child is looked up twice (expected: 1 miss then 1 hit, [1, 1, 0]). On eaf62a6 (P07-01, threshold 256) the
small field took the tolist() shortcut, STATS["tolist"] was never created and the read raised KeyError 'tolist'.

    python -I tools/b2_perf07_fix01/c02_repro.py ROOT
The real fork test itself runs only where os.fork exists (Linux; Windows: skipped, NOT_RUN)."""
import sys, traceback
from pathlib import Path
root = Path(sys.argv[1]).resolve(); sys.path[:0] = [str(root)]
import game.core
assert Path(game.core.__file__).resolve().parents[2] == root
import game.core.snapshot as SNAP
from game.ai import snapshot_cache as C
from game.ai.layers import _snap_list as sl
import game.ai.layers as L
from game.core.engine import SimulationCore
S2035 = str(root / "data" / "scenario_2035.json"); F = "region_owner_country_id"
print("tree", root.name, "threshold", getattr(L, "SNAP_LIST_CACHE_MIN_SIZE", "none"))
snap = SimulationCore.load_scenario(S2035, seed=42).create_snapshot()
sl(snap, F)
SNAP._forget_issued_after_fork(); C._drop_slot_after_fork()
try:
    C.set_enabled(True); C.reset_stats(); sl(snap, F); sl(snap, F)
    parent = list(C.STATS["tolist"])
    s2 = SimulationCore.load_scenario(S2035, seed=42).create_snapshot()
    C.reset_stats(); sl(s2, F); sl(s2, F)
    child = list(C.STATS["tolist"])
    ok = SNAP.issued_fields(snap) is None and parent == [0, 0, 2] and child == [1, 1, 0]
    print("parent", parent, "child", child, "PASS" if ok else "FAIL")
except Exception:
    traceback.print_exc(); print("RESULT EXCEPTION")
