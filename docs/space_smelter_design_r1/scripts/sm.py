"""Prototype smelter. argv: build(0/1) weeks_to_release(0=never) release_type total_weeks base ai [inputs none|drones]"""
import sys; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/exp4'; sys.path.insert(0,R)
import numpy as np
from game.core.engine import SimulationCore
from game.core.commands import BuildModuleCommand,ReleaseRegionCommand
from game.politics.independence import compute_region_independence_metrics as M
from game.ai import evaluate_all_ai_countries
build,rel,rt,N,base,ai=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],int(sys.argv[4]),sys.argv[5],sys.argv[6]=='1'
inp=sys.argv[7] if len(sys.argv)>7 else 'drones'
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
B={k:int(np.flatnonzero((st.bldg_region_id==r)&(np.array(st.bldg_idx_to_key)==k))[0]) for k in set(st.bldg_idx_to_key[b] for b in np.flatnonzero(st.bldg_region_id==r))}
sm=B['building.space_smelter']
if inp=='none': st.bldg_in_good_ids[sm,0]=-1; st.bldg_in_qty_per_lvl[sm,0]=0
pop=lambda:int(st.pop_size[st.pop_region_id==r].sum())
def show(tag):
    x=M(st,r); f=lambda b:round(float(st.bldg_min_input_ratio[b]),2)
    print(f"{base[:14]} b{build} {rt[:5]}@{rel} {'AI' if ai else 'off'} {inp} | {tag} W{st.current_week} pop {pop()} S {x.self_sufficiency_s:.0f} K {x.capability_k:.0f} W {x.will_w:.0f} own {int(st.region_owner_country_id[r])} | smelter lv {int(st.bldg_level[sm])} emp {st.bldg_employment_ratio[sm]:.2f} eff {st.bldg_efficiency[sm]:.2f} in {f(sm)} cash {st.bldg_cash_reserve[sm]:.0f} rev {st.bldg_revenue[sm]:.0f} wage {st.bldg_wage_rate[sm]:.1f} | in: "+' '.join(f"{k[9:16]}={f(b)}" for k,b in sorted(B.items()) if k!='building.space_smelter')+f" | power {st.region_local_goods[r,0].round(0).tolist()} stock {st.region_stockpile[r].round(0).tolist()} treas {st.country_treasury[int(st.region_owner_country_id[r])]:.0f}",flush=True)
n0=len(st.country_id); lo=None
for w in range(N):
    cmds=[]
    if ai: cmds+=evaluate_all_ai_countries(c.create_snapshot(),[k for k in range(len(st.country_id)) if k!=oc])
    if build and w==50:
        cmds.append(BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0))
    if build and w==52: st.country_tech_owned[oc,12]=1; cmds.append(BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0))
    if rel and w==rel: show('before'); cmds.append(ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type=rt,custom_name='',play_as=False))
    if cmds: c.enqueue_commands(cmds)
    c.step_week()
    if w in (50,) and build: print('  gate:',[x[1] for x in c.last_command_rejections])
    if w==52 and c.last_command_rejections: print('  rej:',[x[1] for x in c.last_command_rejections])
    for e in c.last_week_events:
        if e['type']=='CONSTRUCTION_COMPLETE' and e.get('building_id')==sm: show('built')
        if 'INDEPEND' in e['type']: print('  event',st.current_week,e['type'],e.get('region_id'),flush=True)
    if len(st.country_id)>n0: n0=len(st.country_id); show('RELEASED')
    if st.current_week in (rel+5,rel+50,rel+150,rel+300,rel+600,rel+1000,rel+2000,N): show('+%d'%(st.current_week-rel))
