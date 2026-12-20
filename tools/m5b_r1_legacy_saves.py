"""ETS-M5B-R1-LEGACY-PAYROLL: make the R1 settlement test saves (format 5201) used by tests/test_m5b_r1_legacy_payroll.py.

Runs ONLY on the R1 code e06a61df3fb7209601c6d608d42a3c98e01d1a05 (the code that wrote the saves the fix is for), in
its own worktree; synthetic test saves through the real code path (the test start, real cargo, real route):

    git worktree add --detach ../ets_r1 e06a61df3fb7209601c6d608d42a3c98e01d1a05
    cd ../ets_r1 && PYTHONPATH=. python <this repo>/tools/m5b_r1_legacy_saves.py OUTDIR [--ai]

Writes into OUTDIR:
  r1_evac1_after_departure.sav    1 machinist landed, withdrawn right away; saved right after the departure tick
                                  (0 residents, 1 job; R1 then pays 1.6150420059889559 the next week)
  r1_partial_after_departure.sav  10 engineers, 4 withdrawn; saved right after the departure tick (6 residents, 10 jobs)
  r1_partial_two_weeks_later.sav  the same game two weeks later (paid twice and stage 8 run since the departure)
  r1_crewed.sav                   10 engineers living and employed, nobody leaving
  r1_in_transit.sav               5 engineers on their way in (boarded, not landed)
  r1_saves.json                   what each save holds at the site, the R1 next-week wage, sha256 of each file
--ai plays every other country by the AI each week, as the window's worker does (the same saves result).
"""

import copy, json, sys
from pathlib import Path
import numpy as np
import game.core.engine  # noqa
from game.core.engine import SimulationCore
from game.core.commands import BuildModuleCommand, SettlementCommand
from game.core.constants import PROF_ENGINEER, PROF_MACHINIST
from game.core.persistence import save_simulation
from game.space import settlement as S

out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
AI = "--ai" in sys.argv  # the window's worker loop: every country but the player's is played by the AI each week
if AI:
    from game.ai import evaluate_all_ai_countries
    _orig_step = SimulationCore.step_week

    def _step_with_ai(self):
        ids = [c for c in range(int(self.state.country_id.shape[0])) if c != int(self.player_country_id)]
        cmds = evaluate_all_ai_countries(self.create_snapshot(), ids)
        if cmds:
            self.enqueue_commands(cmds)
        return _orig_step(self)

    SimulationCore.step_week = _step_with_ai
USA, KSC = 0, 0
core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000, m5b_settlement=True)
core.set_player_country(USA)
st = core.state
site = S.site_region(st)
hab = next(b for b in np.flatnonzero(st.bldg_region_id == site) if st.bldg_idx_to_key[b] == S.HAB_KEY)
core.enqueue_commands([BuildModuleCommand(country_id=USA, site_id=site, module_type_id=S.HAB_KEY)])
for _ in range(40):
    core.step_week()
    if int(st.bldg_level[hab]) > 0:
        break
assert int(st.bldg_level[hab]) == 1

def cp(c):
    n = SimulationCore(copy.deepcopy(c.state)); n.set_player_country(USA); return n

def send(c, n, prof, rid, action="dispatch"):
    c.enqueue_commands([SettlementCommand(country_id=USA, action=action, region_id=KSC, profession=prof, count=n, request_id=rid)])

def until(c, cond, lim=60):
    for _ in range(lim):
        c.step_week()
        if cond(c):
            return
    raise SystemExit("not reached")

def site_info(c):
    s = c.state; b = np.flatnonzero(s.bldg_region_id == site)
    have = {int(p): int(s.pop_size[(s.pop_region_id == site) & (s.pop_profession == p)].sum()) for p in range(1, s.bldg_employed_by_prof.shape[1])}
    held = {int(p): int(s.bldg_employed_by_prof[b, p].sum()) for p in range(1, s.bldg_employed_by_prof.shape[1])}
    return {"week": int(s.current_week), "residents": int(S.residents(s, site)),
            "have": {k: v for k, v in have.items() if v}, "held": {k: v for k, v in held.items() if v},
            "voyages": [{k: v[k] for k in ("id", "kind", "status", "n", "profession", "boarded_week", "arrived_week")} for v in s.m5b_settlement["voyages"]]}

info = {}
# 1 person: arrive, work, withdraw everyone; save right after the departure tick
c = cp(core)
send(c, 1, PROF_MACHINIST, "a1")
until(c, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
send(c, 1, PROF_MACHINIST, "w1", "withdraw")  # right after landing (the Windows review case: 1.615042 paid)
until(c, lambda c: c.state.m5b_settlement["voyages"][1]["boarded_week"] >= 0)
save_simulation(c, out / "r1_evac1_after_departure.sav"); info["r1_evac1_after_departure"] = site_info(c)
c.step_week()
b = np.flatnonzero(c.state.bldg_region_id == site)
info["r1_evac1_after_departure"]["r1_next_week_wages_paid"] = float(c.state.bldg_wages_paid[b].sum())
info["r1_evac1_after_departure"]["r1_next_week_paid_by_building"] = {int(x): float(c.state.bldg_wages_paid[x]) for x in b if float(c.state.bldg_wages_paid[x]) > 0}
info["r1_evac1_after_departure"]["r1_next_week_employed_after_stage8"] = int(c.state.bldg_employed_by_prof[b].sum())
# crewed (10 engineers), nobody leaving
c = cp(core)
send(c, 10, PROF_ENGINEER, "a10")
until(c, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
for _ in range(4):
    c.step_week()
crew = cp(c)
save_simulation(c, out / "r1_crewed.sav"); info["r1_crewed"] = site_info(c)
# partial: 4 of the 10 withdrawn, saved right after the departure tick
send(crew, 4, PROF_ENGINEER, "w4", "withdraw")
until(crew, lambda c: c.state.m5b_settlement["voyages"][1]["boarded_week"] >= 0)
save_simulation(crew, out / "r1_partial_after_departure.sav"); info["r1_partial_after_departure"] = site_info(crew)
crew.step_week()  # two more weeks: wages paid and stage 8 run since the departure (no longer the departure tick)
crew.step_week()
save_simulation(crew, out / "r1_partial_two_weeks_later.sav"); info["r1_partial_two_weeks_later"] = site_info(crew)
# a group on its way in (boarded, not arrived)
c = cp(core)
send(c, 5, PROF_ENGINEER, "t5")
until(c, lambda c: c.state.m5b_settlement["voyages"][0]["status"] in ("EN_ROUTE", "WAITING") and c.state.m5b_settlement["voyages"][0]["boarded_week"] >= 0)
save_simulation(c, out / "r1_in_transit.sav"); info["r1_in_transit"] = site_info(c)
import hashlib
import subprocess

for name in info:
    info[name]["sha256"] = hashlib.sha256((out / f"{name}.sav").read_bytes()).hexdigest()
info["_made_by"] = {"code": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
                    "seed": 1000, "scenario": "data/scenario_2035.json", "ai": AI}
(out / "r1_saves.json").write_text(json.dumps(info, indent=1, ensure_ascii=False))
print(json.dumps(info, indent=1, ensure_ascii=False))
