import sys; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/expC'; sys.path.insert(0,R)
import numpy as np, pickle
from game.core.engine import SimulationCore
from game.core.commands import BuildModuleCommand,ReleaseRegionCommand
from game.economy.logistics import build_region_path_tables
base,build=sys.argv[1],sys.argv[2]=='1'
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
sm=int(np.flatnonzero((st.bldg_region_id==r)&(np.array(st.bldg_idx_to_key)=='building.space_smelter'))[0]); st.bldg_in_good_ids[sm,0]=-1; st.bldg_in_qty_per_lvl[sm,0]=0
for w in range(400):
    if build and w==50: st.country_tech_owned[oc,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0)])
    c.step_week()
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)])
for _ in range(20): c.step_week()
pickle.dump(st,open(S+"/luna.pkl","wb"))
h,l=build_region_path_tables(st); m=int(st.region_market_id[r])
print(base,'smelter',build,'reg_len from each',l[:,r].tolist(),'active routes total',int(st.route_active.sum()),'/',len(st.route_active))
print(' price fuel by market',[round(float(x)) for x in st.market_current_price[:,52]],'prop',[round(float(x)) for x in st.market_current_price[:,50]],'treasury',round(float(st.country_treasury[-1])))
print(' escrow slots',{int(k):int(v) for k,v in zip(*np.unique(st.escrow_status,return_counts=True))},'free check n',len(st.escrow_status))
print(' stage4 req',st.region_reorder_req[r].round(0).tolist(),'stock',st.region_stockpile[r].round(0).tolist())
print(' routes to/from',[(int(st.route_exporter_market[t]),int(st.route_importer_market[t]),int(st.route_good_id[t]),round(float(st.route_volume[t]),1)) for t in range(len(st.route_active)) if st.route_active[t] and m in(int(st.route_importer_market[t]),int(st.route_exporter_market[t]))][:12])
