import sys,os; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/expC'; sys.path.insert(0,R)
import numpy as np
from game.core.engine import SimulationCore
from game.core.commands import ReleaseRegionCommand
base=sys.argv[1]
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
for w in range(400): c.step_week()
def show():
    E=[(int(e),st.region_idx_to_code[st.edge_from_region[e]][:14],st.region_idx_to_code[st.edge_to_region[e]][:14],round(float(st.edge_capacity_max[e]),1),round(float(st.edge_capacity_used[e]),1)) for e in range(len(st.edge_id)) if r in(st.edge_from_region[e],st.edge_to_region[e])]
    q=[(int(st.escrow_good_id[j]),round(float(st.escrow_qty[j])),int(st.escrow_eta_week[j]),int(st.escrow_waiting_window[j]),int(st.escrow_current_hop[j]),int(st.escrow_path_len[j]),[int(x) for x in st.escrow_path_edges[j][:4]]) for j in range(len(st.escrow_cargo_id)) if st.escrow_status[j]==1 and st.escrow_dest_region[j]==r]
    print('W',st.current_week,'edges',E,'cargo',q[:8],'req',st.region_reorder_req[r].round(0).tolist(),flush=True)
show()
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)]); c.step_week(); show()
for k in (1,30,100):
    for _ in range(k): c.step_week()
    show()
print('laws', {n:int(st.country_laws[-1,i]) for i,n in enumerate(range(st.country_laws.shape[1]))}, 'fuel stock',[(st.region_idx_to_code[x][:12],round(float(st.region_stockpile[x,5])),round(float(st.region_stockpile_max[x,5]))) for x in range(len(st.region_id))])
