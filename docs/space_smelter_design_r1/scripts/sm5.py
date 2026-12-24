"""Weekly trace: argv base inputs from to step"""
import sys,os; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/'+os.environ.get('EXP_R','exp4'); sys.path.insert(0,R)
import numpy as np
from game.core.engine import SimulationCore
from game.core.constants import *
from game.core.commands import BuildModuleCommand,ReleaseRegionCommand
from game.ai import evaluate_all_ai_countries
base,inp,a,b_,step=sys.argv[1],sys.argv[2],*map(int,sys.argv[3:6])
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
bs=[int(b) for b in np.flatnonzero(st.bldg_region_id==r)]; B={st.bldg_idx_to_key[b][9:]:b for b in bs}; sm=B['space_smelter']
if inp=='none': st.bldg_in_good_ids[sm,0]=-1; st.bldg_in_qty_per_lvl[sm,0]=0
for w in range(400):
    if w==50: st.country_tech_owned[oc,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0)])
    c.step_week()
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)]); c.step_week()
n=len(st.country_id)-1; m=int(st.region_market_id[r]); nm={g:k[6:] for k,g in GOOD_ID_BY_CODE.items()}
AL,SL=GOOD_ID_BY_CODE['goods.alloys'],GOOD_ID_BY_CODE['goods.steel']
G=[GOOD_ID_BY_CODE['goods.'+g] for g in('nuclear_fuel','spacecraft_modules','drones','water_ice','propellants')]
for k in range(1,b_+1):
    cm=evaluate_all_ai_countries(c.create_snapshot(),[n]); c.enqueue_commands(cm); c.step_week()
    if k>=a and k%step==0:
        L=st.region_local_goods[r]; inn={nm[g]:round(float(st.escrow_qty[(st.escrow_status==1)&(st.escrow_dest_region==r)&(st.escrow_good_id==g)].sum())) for g in G}
        al=lambda b:[(nm[int(g)][:6],round(float(x),1),round(float(y),1)) for g,x,y in zip(st.bldg_in_good_ids[b],st.bldg_alloc_in_qty[b],st.bldg_submitted_in_qty[b]) if g>=0]
        print(f"+{k} elec {L[0+LOCAL_ELECTRICITY,0]:.0f} heat {L[LOCAL_THERMAL,0]:.0f} sm lv{int(st.bldg_level[sm])} emp {st.bldg_employment_ratio[sm]:.2f} eff {st.bldg_efficiency[sm]:.2f} thr {float(st.bldg_throttle[sm]):.2f} out {[round(float(x),1) for x in st.bldg_prev_tick_actual_output[sm][:2]]} bankrupt {int(st.bldg_is_bankrupt[sm])} cash {st.bldg_cash_reserve[sm]:.0f} rad {al(B['radiator_array'])} rx {al(B['space_reactor'])} hab {al(B['space_hab_module'])} stock {[round(float(st.region_stockpile[r,g-STOCKPILE_OFFSET])) for g in G]} transit {list(inn.values())} tre {st.country_treasury[n]:.0f} cmds {[type(x).__name__.replace('Command','')+':'+str(getattr(x,'module_type_id',getattr(x,'method_key',nm.get(getattr(x,'good_id',-1),''))))[-22:] for x in cm][:3]}",flush=True)
