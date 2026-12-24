"""Natural long run, AI off: smelter in every base (or none). argv root build(0/1) seed weeks"""
import sys,os; S='/tmp/claude-0/s/447853374976/scratchpad'; root,build,seed,N=sys.argv[1],sys.argv[2]=='1',int(sys.argv[3]),int(sys.argv[4]); sys.path.insert(0,S+'/'+root)
import numpy as np
from game.core.engine import SimulationCore
from game.core.commands import BuildModuleCommand
from game.politics.independence import compute_region_independence_metrics as M
PL=4; AI=True
from game.ai import evaluate_all_ai_countries
c=SimulationCore.load_scenario(S+'/'+root+'/data/scenario_2035.json',seed=seed); st=c.state; keys=np.array(st.bldg_idx_to_key); sms=[int(b) for b in np.flatnonzero(keys=='building.space_smelter')]
for b in sms: st.bldg_in_good_ids[b,0]=-1; st.bldg_in_qty_per_lvl[b,0]=0
c.set_player_country(PL)
rs=[int(r) for r in np.flatnonzero(st.region_has_atmosphere==0)]; pop=lambda r:int(st.pop_size[st.pop_region_id==r].sum())
mx={r:(0,0,0) for r in rs}; ev=[]; dead={}; nc=len(st.country_id); snap={}
for w in range(N):
    if build and w==int(os.environ.get('EXP_W','50')):
        for b in [x for x in sms if int(st.region_owner_country_id[st.bldg_region_id[x]])==PL]:
            r=int(st.bldg_region_id[b]); o=int(st.region_owner_country_id[r]); st.country_tech_owned[o,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=o,site_id=r,module_type_id=os.environ.get('EXP_K','building.space_smelter'),priority_slot=0)])
    c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(),[k for k in range(len(st.country_id)) if k!=PL]))
    c.step_week()
    for e in c.last_week_events:
        if any(k in e['type'] for k in('INDEPEND','SECE','RELEASE','CRISIS')) and len(ev)<14: ev.append((st.current_week,e['type'],st.region_idx_to_code[e['region_id']][-10:] if 'region_id' in e else e.get('new_name')))
    if w%50==0:
        for r in rs:
            p=pop(r)
            if p<100 and w>300 and r not in dead: dead[r]=st.current_week
            if p>=100: x=M(st,r); mx[r]=(max(mx[r][0],round(x.capability_k)),max(mx[r][1],round(x.will_w)),max(mx[r][2],round(x.self_sufficiency_s)))
print(os.environ.get('EXP_K','smelter'),os.environ.get('EXP_W','50'),root,'smelter',int(build),'seed',seed,'| '+' '.join(f"{st.region_idx_to_code[r][-10:]}:K{mx[r][0]}/W{mx[r][1]}/pop{pop(r)}"+(f"/dead{dead[r]}" if r in dead else '') for r in rs)); print('   events',ev); print('   smelter emp',[(st.region_idx_to_code[st.bldg_region_id[b]][-10:],int(st.bldg_level[b]),round(float(st.bldg_employment_ratio[b]),2),round(float(st.bldg_cash_reserve[b]))) for b in sms],flush=True)
