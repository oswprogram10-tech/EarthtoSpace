"""Independent BE-03 defect probes (D02-D05) against tools.longrun_rules / compare_longrun."""
import json, math, sys
from pathlib import Path
WT = Path(sys.argv[1]); sys.path.insert(0, str(WT))
from tools.longrun_rules import Monitor, Rules
from tools import compare_longrun
out = {}

def mon():
    return Monitor("s", 42, True)

# D02a: births == deaths > 0 with migration loss: must NOT be NET_OUTFLOW/INFO
m = mon(); m.begin(1)
m.region("X", 100, 70, True, dict(births=5, deaths=5, migration=-30), 0.0, 10.0, 10.0, 0)
e = [x for x in m.events if x["metric"] == "weekly_drop"]
out["D02a_births_eq_deaths"] = dict(cause=e[0]["suspected_cause"], severity=e[0]["severity"], ok=e[0]["suspected_cause"] == "UNKNOWN" and e[0]["severity"] == "WARNING")
# D02b: 7 weeks of deaths then 1 week outflow: declining_weeks must not be NET_OUTFLOW
m = mon(); pop = 1000
for w in range(1, 9):
    m.begin(w)
    if w < 8: m.region("X", pop, pop - 1, False, dict(births=0, deaths=1, migration=0), 0.0, 0.0, 0.0, 0)
    else: m.region("X", pop, pop - 1, False, dict(births=0, deaths=0, migration=-1), 0.0, 0.0, 0.0, 1)
    pop -= 1; m.end()
e = [x for x in m.events if x["metric"] == "declining_weeks"]
out["D02b_trend_cause"] = dict(cause=e[0]["suspected_cause"] if e else None, ok=bool(e) and e[0]["suspected_cause"] == "UNKNOWN")
# D02c: pure outflow 8 weeks -> NET_OUTFLOW (no false alarm suppression lost)
m = mon(); pop = 1000
for w in range(1, 9):
    m.begin(w); m.region("X", pop, pop - 1, False, dict(births=0, deaths=0, migration=-1), 0.0, 0.0, 0.0, 0); pop -= 1; m.end()
e = [x for x in m.events if x["metric"] == "declining_weeks"]
out["D02c_pure_outflow"] = dict(cause=e[0]["suspected_cause"] if e else None, ok=bool(e) and e[0]["suspected_cause"] == "NET_OUTFLOW")
# D03: path separators
base = dict(scenario="data\\scenario_2035.json", rules={}, summary=dict(weeks=1, timing={"tick_ms": {"mean": 1}}), ai_enabled=True, seed=1,
            environment={}, hashes={"state": "a"}, weekly=[dict(week=1, money=1, population=1, countries={}, outposts={})])
other = json.loads(json.dumps(base)); other["scenario"] = "data/scenario_2035.json"
try: compare_longrun.compare(base, other); out["D03_sep"] = dict(ok=True)
except ValueError as ex: out["D03_sep"] = dict(ok=False, err=str(ex))
other["scenario"] = "/abs/repo/data/scenario_2035.json"
try: compare_longrun.compare(base, other); out["D03_abs_vs_rel"] = dict(accepted=True)
except ValueError as ex: out["D03_abs_vs_rel"] = dict(accepted=False, err=str(ex), note="relative vs absolute path of same file is rejected")
# D04a: NaN treasury
m = mon(); m.begin(1)
row = dict(treasury=float("nan"), balance_avg=0.0, population=1, pop_cash=0.0, revenue=0.0, investment=0.0)
try: m.country("A", 1.0, row); out["D04a_nan"] = dict(result="accepted", ok=False)
except ValueError as ex: out["D04a_nan"] = dict(result="ValueError", ok=True, note="run aborts; no event / no partial report")
# D04b: route history bounded (uses Observer.logistics pruning via frequent/history pop)
import numpy as np
from tools.diagnose_longrun import Observer
class St:  # minimal fake state for Observer.logistics
    pass
r = Rules(); m = mon()
obs = Observer.__new__(Observer); obs.m = m; obs.codes = []; obs.stock = np.zeros((0, 12)); obs.declines = np.zeros((0, 12), dtype=np.int64)
obs.routes = set(); obs.changed = {}
import tools.diagnose_longrun as D
peak = 0
for w in range(1, 400):
    m.begin(w)
    st = St(); st.region_idx_to_code = []; st.region_stockpile = np.zeros((0, 12)); st.region_layer = np.zeros(0)
    st.escrow_status = np.zeros(0); st.escrow_waiting_window = np.zeros(0)
    D.routes = (lambda st, w=w: {(w, w + 1, "goods.x")})  # a new route every week
    obs.logistics(st); m.end()
    peak = max(peak, sum(1 for k in m.history if k[0] == "route"))
out["D04b_route_history_peak"] = dict(peak=peak, ok=peak <= 2 * r.window + 2)
# D05: thermal-only shortage with deaths -> no CRITICAL; O2 shortage -> CRITICAL
m = mon(); m.begin(1)
m.region("X", 1000, 998, True, dict(births=0, deaths=2, migration=0), 0.30, 100.0, 100.0, 0, lethal_shortage=0.0,
         local_deficits=dict(oxygen=0, water=0, thermal=0.3, electricity=0, habitation=0, shielding=0))
crit = [x for x in m.events if x["severity"] == "CRITICAL"]; warn = [x for x in m.events if x["metric"] == "life_support_deficit"]
out["D05_thermal_only"] = dict(critical=len(crit), ls_warning=len(warn), ok=not crit and len(warn) == 1)
m = mon(); m.begin(1)
m.region("X", 1000, 960, True, dict(births=0, deaths=40, migration=0), 0.18, 100.0, 100.0, 0, lethal_shortage=0.18)
out["D05_o2_lethal"] = dict(critical=len([x for x in m.events if x["severity"] == "CRITICAL"]), ok=any(x["metric"] == "deaths_with_deficit" for x in m.events))
print(json.dumps(out, indent=1))
