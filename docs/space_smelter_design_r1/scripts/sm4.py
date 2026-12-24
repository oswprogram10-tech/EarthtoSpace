"""Release with/without smelter, with new-state AI. argv: base build(0/1) ai(0/1) inputs seed release_week weeks_after detail"""
import sys,os; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/'+os.environ.get('EXP_R','exp4'); sys.path.insert(0,R)
import numpy as np
from game.core.engine import SimulationCore
from game.core.constants import *
from game.core.commands import BuildModuleCommand,ReleaseRegionCommand
from game.politics.independence import compute_region_independence_metrics as M
from game.ai import evaluate_all_ai_countries
base,build,ai,inp,seed,rel,after,det=sys.argv[1],sys.argv[2]=='1',sys.argv[3]=='1',sys.argv[4],int(sys.argv[5]),int(sys.argv[6]),int(sys.argv[7]),int(sys.argv[8])
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=seed); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
bs=[int(b) for b in np.flatnonzero(st.bldg_region_id==r)]; B={st.bldg_idx_to_key[b][9:]:b for b in bs}; sm=B['space_smelter']
if inp=='none': st.bldg_in_good_ids[sm,0]=-1; st.bldg_in_qty_per_lvl[sm,0]=0
F,MO,DR,ICE=[GOOD_ID_BY_CODE['goods.'+g]-STOCKPILE_OFFSET for g in('nuclear_fuel','spacecraft_modules','drones','water_ice')]
def run(n):
    global st
    new=len(st.country_id)-1
    if ai:
        ids=[k for k in range(len(st.country_id)) if k!=oc]
        c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(),ids))
    elif st.current_week>rel: c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(),[new]))
    c.step_week()
pop=lambda:int(st.pop_size[st.pop_region_id==r].sum())
for w in range(rel):
    if build and w==50: st.country_tech_owned[oc,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0)])
    run(0)
x=M(st,r); p0=pop(); lv=int(st.bldg_level[sm]); emp=float(st.bldg_employment_ratio[sm])
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)]); run(0)
h=[]; low=None
for k in range(1,after+1):
    run(0); h.append(pop())
    if low is None and max(st.region_local_goods[r,LOCAL_OXYGEN,3],st.region_local_goods[r,LOCAL_WATER,3])>0.02: low=k
    if det and k%det==0:
        f=lambda b:round(float(st.bldg_min_input_ratio[b]),2); q=st.region_stockpile[r]
        print(f"   +{k} pop {h[-1]} in "+' '.join(f'{n[:9]}={f(b)}' for n,b in B.items())+f" emp_sm {st.bldg_employment_ratio[sm]:.2f} fuel {q[F]:.0f} mod {q[MO]:.0f} drone {q[DR]:.0f} ice {q[ICE]:.0f} rx cash {st.bldg_cash_reserve[B['space_reactor']]:.0f} tre {st.country_treasury[int(st.region_owner_country_id[r])]:.0f}",flush=True)
g=lambda k:h[k-1] if k<=len(h) else '-'
print(f"{base:22s} {os.environ.get('EXP_R','exp4')} {inp} B={os.environ.get('EXP_B','0')} smelter {int(build)}(lv{lv} emp {emp:.2f}) AI {int(ai)} seed {seed} | S {x.self_sufficiency_s:.0f} K {x.capability_k:.0f} pop {p0} | +50 {g(50)} +150 {g(150)} +300 {g(300)} +600 {g(600)} +1000 {g(1000)} | first air/water short {low}",flush=True)
