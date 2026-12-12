"""BE-03 observer neutrality + attribution audit (independent harness, does not modify the tool).

Usage: python be03_neutrality.py <worktree> <scenario> <weeks> <seed> <on|off> <outdir>
Writes <outdir>/<tag>.json with control vs observed checkpoint hashes, identity check, and event summary.
"""
import hashlib, json, sys, time
from collections import Counter
from pathlib import Path
WT = Path(sys.argv[1]); sys.path.insert(0, str(WT)); sys.path.insert(0, str(WT / "tools"))
scenario, weeks, seed, ai = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5] == "on"
outdir = Path(sys.argv[6]); outdir.mkdir(parents=True, exist_ok=True)
from game.core.engine import SimulationCore
from game.core.semantic_hash import compute_semantic_hash
from game.ai import evaluate_all_ai_countries
import tools.diagnose_longrun as D
from tools.longrun_rules import Monitor

CK = sorted({1, 13, 26, 52} | ({52, 250, 500, 750, 1000} if weeks >= 1000 else set()))
CK = [w for w in CK if w <= weeks] + ([weeks] if weeks not in CK else [])

def order_hash(core):
    log = [[w, [c.to_log_key() for c in cmds]] for w, cmds in core.executed_commands_history]
    return hashlib.sha256(json.dumps(log).encode()).hexdigest()

def control():
    core = SimulationCore.load_scenario(str(WT / scenario), seed=seed); st = core.state
    cps = {}; t0 = time.perf_counter()
    for w in range(1, weeks + 1):
        if ai:
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(int(st.country_id.shape[0]))))
            core.enqueue_commands(cmds)
        core.step_week()
        if w in CK:
            cps[w] = dict(state=st.compute_state_hash(), semantic=compute_semantic_hash(st))
    return dict(checkpoints=cps, final=dict(state=st.compute_state_hash(), semantic=compute_semantic_hash(st),
                order=order_hash(core)), seconds=time.perf_counter() - t0)

def observed():
    holder = {}; cps = {}; ident = dict(checked=0, unknown_migration=0, violations=[])
    orig_load = D.SimulationCore.load_scenario
    def load(*a, **k):
        core = orig_load(*a, **k); holder["core"] = core; return core
    D.SimulationCore = type("SC", (), {"load_scenario": staticmethod(load)})
    orig_end, orig_region = Monitor.end, Monitor.region
    def end(self):
        orig_end(self)
        if self.week in CK:
            st = holder["core"].state
            cps[self.week] = dict(state=st.compute_state_hash(), semantic=compute_semantic_hash(st))
    def region(self, code, old, new, space, flow, *a, **k):
        if self.week > 1:  # week 1 'old' is the load-time population
            if flow["migration"] is None:
                ident["unknown_migration"] += 1
            else:
                ident["checked"] += 1
                lhs, rhs = new - old, flow["births"] - flow["deaths"] + flow["migration"]
                if lhs != rhs and len(ident["violations"]) < 20:
                    ident["violations"].append(dict(week=self.week, region=code, delta=lhs, births=flow["births"],
                                                    deaths=flow["deaths"], migration=flow["migration"]))
                elif lhs != rhs:
                    ident.setdefault("more_violations", 0); ident["more_violations"] += 1
        return orig_region(self, code, old, new, space, flow, *a, **k)
    Monitor.end, Monitor.region = end, region
    t0 = time.perf_counter()
    res = D.run(str(WT / scenario), weeks, seed, ai)
    secs = time.perf_counter() - t0
    Monitor.end, Monitor.region = orig_end, orig_region
    return res, dict(checkpoints=cps, final=res["hashes"], seconds=secs, identity=ident)

c = control()
res, o = observed()
tag = f"{Path(scenario).stem.replace('scenario_', '')}-{weeks}-{'on' if ai else 'off'}-{seed}"
match_cp = {w: c["checkpoints"][w] == o["checkpoints"].get(w) for w in c["checkpoints"]}
ev = [e for e in res["events"]]
summary = dict(tag=tag, checkpoints=CK, final_match={k: c["final"][k] == o["final"][k] for k in c["final"]},
               checkpoint_match=match_cp, all_match=all(match_cp.values()) and all(c["final"][k] == o["final"][k] for k in c["final"]),
               control_final=c["final"], observed_final=o["final"], identity=o["identity"],
               final_population=res["summary"]["final_population"],
               events=len(ev), severity=dict(Counter(e["severity"] for e in ev)),
               nonperf_events=len([e for e in ev if e["category"] != "performance"]),
               critical=[dict(id=e["event_id"], week=e["week"], metric=e["metric"], entity=e["entity_code"],
                              value=e["observed_value"], evidence={k: e["evidence"].get(k) for k in ("deficit", "local_deficits", "deaths", "births", "migration")} if isinstance(e["evidence"], dict) else None)
                         for e in ev if e["severity"] == "CRITICAL"],
               timing=res["summary"]["timing"], control_seconds=c["seconds"], observed_seconds=o["seconds"])
(outdir / f"{tag}.summary.json").write_text(json.dumps(summary, indent=1))
(outdir / f"{tag}.diag.json").write_text(json.dumps(res, allow_nan=False))
print(tag, "ALL_MATCH" if summary["all_match"] else "MISMATCH", "ident_checked", o["identity"]["checked"],
      "viol", len(o["identity"]["violations"]), "unknown", o["identity"]["unknown_migration"],
      "events", len(ev), summary["severity"], f"{c['seconds']:.0f}s/{o['seconds']:.0f}s")
