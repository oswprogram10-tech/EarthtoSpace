"""Weekly trace after Ceres' release at W400 with a smelter. argv: inputs(none|drones) ai_new(0/1) weeks step base"""
import sys; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/exp4'; sys.path.insert(0,R)
import numpy as np
from game.core.engine import SimulationCore
from game.core.constants import *
from game.core.commands import BuildModuleCommand,ReleaseRegionCommand
from game.ai import evaluate_all_ai_countries
inp,ain,N,step,base=sys.argv[1],sys.argv[2]=='1',int(sys.argv[3]),int(sys.argv[4]),sys.argv[5]
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
bs=np.flatnonzero(st.bldg_region_id==r); sm=int(bs[-1])
if inp=='none': st.bldg_in_good_ids[sm,0]=-1; st.bldg_in_qty_per_lvl[sm,0]=0
AL,SL=GOOD_ID_BY_CODE['goods.alloys'],GOOD_ID_BY_CODE['goods.steel']
for w in range(400):
    if w==50: st.country_tech_owned[oc,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0)])
    c.step_week()
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)]); c.step_week()
n=len(st.country_id)-1; m=int(st.region_market_id[r]); names={g:k for k,g in GOOD_ID_BY_CODE.items()}
for k in range(1,N+1):
    if ain: c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(),[n]))
    c.step_week()
    if ain and c.last_command_rejections: rej=[x[1] for x in c.last_command_rejections][:2]
    else: rej=''
    if k%step==0:
        al=lambda b,g:next((round(float(st.bldg_alloc_in_qty[b,s]),1),round(float(st.bldg_submitted_in_qty[b,s]),1)) for s in range(4) if st.bldg_in_good_ids[b,s]==g)
        rad,hab=[int(b) for b in bs if st.bldg_idx_to_key[b]=='building.radiator_array'][0],[int(b) for b in bs if st.bldg_idx_to_key[b]=='building.space_hab_module'][0]
        rt=[(names[int(g)][6:],int(e),int(i),round(float(q),1)) for a,e,i,g,q in zip(st.route_active,st.route_exporter_market,st.route_importer_market,st.route_good_id,st.route_volume_max if hasattr(st,'route_volume_max') else st.route_active) if a and m in(int(e),int(i))]
        L=st.region_local_goods[r]
        print(f"+{k} pop {int(st.pop_size[st.pop_region_id==r].sum())} elec {L[LOCAL_ELECTRICITY,0]:.0f}/{L[LOCAL_ELECTRICITY,1]:.0f} heat {L[LOCAL_THERMAL,0]:.0f} rad alloy {al(rad,AL)} hab steel {al(hab,SL)} smelt out {[round(float(x),1) for x in st.bldg_prev_tick_actual_output[sm][:2]]} emp {st.bldg_employment_ratio[sm]:.2f} ind eff {st.bldg_efficiency[sm]:.2f} price al {st.market_current_price[m,AL]:.0f} st {st.market_current_price[m,SL]:.0f} cash rad {st.bldg_cash_reserve[rad]:.0f} fuel {st.region_stockpile[r,GOOD_ID_BY_CODE['goods.nuclear_fuel']-STOCKPILE_OFFSET]:.0f} mod {st.region_stockpile[r,GOOD_ID_BY_CODE['goods.spacecraft_modules']-STOCKPILE_OFFSET]:.0f} tre {st.country_treasury[n]:.0f} routes {rt} {rej}",flush=True)
