"""time stage-7 pieces on the m4 600-region pop-model-2 world: usage prof_s7.py REPO"""
import sys, time, copy, json
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
import numpy as np
import game.core  # noqa
from game.core.engine import SimulationCore
from game.core.indexes import SpatialIndex
from game.economy import accounting as A
from game.economy import income_v2 as V
from game.population import income_ledger as IL
import bench_scale as BS
if len(sys.argv) > 2:
    f = ROOT / "data" / sys.argv[2]
else:
    scen = BS.make_scenario(600, 40, True); scen["pop_model_version"] = 2
    import tempfile, os
    f = Path(tempfile.mkdtemp()) / "s.json"; f.write_text(json.dumps(scen), encoding="utf-8")
core = SimulationCore.load_scenario(str(f), seed=42)
if len(sys.argv) > 3: core.state.pop_model_version = int(sys.argv[3])
for _ in range(12): core.step_week()
st = core.state
def t(fn, n=200):
    xs = []
    for _ in range(n):
        s = copy.deepcopy(st) if fn.__name__.startswith("w_") else None
        t0 = time.perf_counter(); fn(s); xs.append((time.perf_counter() - t0) * 1000)
    xs.sort(); return round(sum(xs) / len(xs), 4), round(xs[int(0.95 * (len(xs) - 1))], 4)
def spatial(_): SpatialIndex(st)
def w_accounting(s):
    IL.begin(s, int(s.current_week)); A.stage7_accounting_and_dividends(s)
def w_payroll(s):
    IL.begin(s, int(s.current_week)); V.stage7_public_payroll(s)
def w_recirc(s): A.stage7_recirculate_savings(s)
def w_public(s): A.stage7_public_spending(s)
def w_ledger_begin(s): IL.begin(s, int(s.current_week))
for fn in (spatial, w_ledger_begin, w_accounting, w_payroll, w_recirc, w_public):
    print(fn.__name__, t(fn, 60 if fn.__name__.startswith("w_") else 200), flush=True)
print("pops", st.pop_id.shape[0], "bldgs", st.bldg_id.shape[0])
# break the v2 distribution down
orig_kernel = V._stage7_distribute_v2_serial
acc = {"kernel": [], "dist": [], "add": []}
def k(*a):
    t0 = time.perf_counter(); r = orig_kernel(*a); acc["kernel"].append((time.perf_counter() - t0) * 1000); return r
orig_dist = V.stage7_distribute_v2
def d(*a):
    t0 = time.perf_counter(); orig_dist(*a); acc["dist"].append((time.perf_counter() - t0) * 1000)
orig_add = IL.IncomeLedger.add
def ad(self, *a):
    t0 = time.perf_counter(); orig_add(self, *a); acc["add"].append((time.perf_counter() - t0) * 1000)
V._stage7_distribute_v2_serial = k; V.stage7_distribute_v2 = d; IL.IncomeLedger.add = ad
t(w_accounting, 60)
for kk, xs in acc.items():
    print(kk, round(sum(xs) / len(xs), 4))
s = copy.deepcopy(st); IL.begin(s, 0); A.stage7_accounting_and_dividends(s); print("rows", len(IL.current(s).amount) if hasattr(IL.current(s), "amount") else "?", "cap", V._ledger_capacity(st))
