"""ETS-M5B-R1-LEGACY-PAYROLL-R2: the Windows review counterexample, made again here (the reviewer's own file stays local).

2035 settlement test start, USA, seed 42, every other country played by the AI each week (as the window's worker does).
20 engineers and 200 machinists settle at Shackleton; a natural death leaves 20 engineers holding 21 engineer jobs (the
general weekly employment rules keep them; nothing to do with R1). Then 1 engineer withdraws; the save
is made right after the departure tick: 19 engineers, 20 jobs, as the R2..R6 rules leave it (at boarding R2 releases
the leaver's job, 21 -> 20, and keeps the general surplus of 1 that the death left). The first
candidate's automatic load step (17e9338) cut this to 19 jobs and changed the next week's pay; this file must load
unchanged and the explicit R1 tool must refuse it (no R1 provenance).

Run in a checkout of the code under review (R6 5d7ff95 or later); writes OUTDIR/r6_us42_death_then_return.sav and
OUTDIR/r6_us42_death_then_return.json (site counts, the continuous run's next-week pay, sha256):

    PYTHONPATH=. python tools/m5b_r1_counterexample_save.py OUTDIR
"""

import copy, hashlib, json, subprocess, sys
from pathlib import Path

import numpy as np

import game.core.engine  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.commands import BuildModuleCommand, SettlementCommand
from game.core.constants import PROF_ENGINEER, PROF_MACHINIST
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
from game.space import settlement as S

USA, KSC, SEED = 0, 0, 42
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
core = SimulationCore.load_scenario("data/scenario_2035.json", seed=SEED, m5b_settlement=True)
core.set_player_country(USA)


def step(c):
    ids = [i for i in range(int(c.state.country_id.shape[0])) if i != USA]
    cmds = evaluate_all_ai_countries(c.create_snapshot(), ids)
    if cmds:
        c.enqueue_commands(cmds)
    c.step_week()


def eng(c):
    s = c.state; r = S.site_region(s); b = np.flatnonzero(s.bldg_region_id == r)
    have = int(s.pop_size[(s.pop_region_id == r) & (s.pop_profession == PROF_ENGINEER)].sum())
    return have, int(s.bldg_employed_by_prof[b, PROF_ENGINEER].sum())


st = core.state
site = S.site_region(st)
hab = next(b for b in np.flatnonzero(st.bldg_region_id == site) if st.bldg_idx_to_key[b] == S.HAB_KEY)
core.enqueue_commands([BuildModuleCommand(country_id=USA, site_id=site, module_type_id=S.HAB_KEY)])
while int(st.bldg_level[hab]) == 0:
    step(core)
core.enqueue_commands([
    SettlementCommand(country_id=USA, action="dispatch", region_id=KSC, profession=PROF_ENGINEER, count=20, request_id="e20"),
    SettlementCommand(country_id=USA, action="dispatch", region_id=KSC, profession=PROF_MACHINIST, count=200, request_id="m200")])
while eng(core) != (20, 21):  # the natural death (seed 42: week 122)
    step(core)
    assert int(core.state.current_week) < 300, "no death with excess reached"
death_week = int(core.state.current_week)
core.enqueue_commands([SettlementCommand(country_id=USA, action="withdraw", region_id=KSC, profession=PROF_ENGINEER,
                                         count=1, request_id="w1")])
while not any(v["kind"] == S.RETURN and int(v["boarded_week"]) >= 0 for v in core.state.m5b_settlement["voyages"]):
    step(core)
p = save_simulation(core, out / "r6_us42_death_then_return.sav")
r = S.site_region(core.state)
b = np.flatnonzero(core.state.bldg_region_id == r)
ret = next(v for v in core.state.m5b_settlement["voyages"] if v["kind"] == S.RETURN)
info = {"week": int(core.state.current_week), "death_week": death_week, "boarded_week": int(ret["boarded_week"]),
        "engineers_have_held": list(eng(core)), "residents": int(S.residents(core.state, r)),
        "treasury_usa": float(core.state.country_treasury[USA]), "state_hash": core.get_state_hash()}
nxt = SimulationCore(copy.deepcopy(core.state)); nxt.set_player_country(USA)
step(nxt)  # the continuous run's next week (the same AI step as the window)
info["next_week"] = int(nxt.state.current_week)
info["next_week_site_wages_paid"] = float(nxt.state.bldg_wages_paid[b].sum())
info["next_week_treasury_usa"] = float(nxt.state.country_treasury[USA])
info["next_week_state_hash"] = nxt.get_state_hash()
info["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
info["_made_by"] = {"code": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
                    "seed": SEED, "player": "USA", "ai": True, "dispatch": {"engineers": 20, "machinists": 200}}
(out / "r6_us42_death_then_return.json").write_text(json.dumps(info, indent=1, ensure_ascii=False))
print(json.dumps(info, indent=1, ensure_ascii=False))
