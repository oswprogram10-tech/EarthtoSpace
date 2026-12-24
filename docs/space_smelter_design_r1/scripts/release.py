"""Release each space base in a normal 2035 game (seed 1000) at one week; what is left 150 weeks later. argv: repo root, week, ai(0/1), out"""
import sys,pickle; root,W,AI=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]); sys.path.insert(0,root)
import numpy as np, copy
from game.core.engine import SimulationCore
from game.core.commands import ReleaseRegionCommand
from game.ai import evaluate_all_ai_countries
P=4
def step(core):
    if AI: core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(),[c for c in range(core.state.country_id.shape[0]) if c!=P]))
    core.step_week()
core=SimulationCore.load_scenario(root+'/data/scenario_2035.json',seed=1000)
for _ in range(W): step(core)
blob=pickle.dumps(core.state)
for rtype in (None,'INDEPENDENT','DOMINION'):
    for r in range(6,14) if rtype else (0,):
        c=SimulationCore(pickle.loads(blob)); st=c.state
        m0=st.total_system_money()+0
        pop0=[int(st.pop_size[st.pop_region_id==x].sum()) for x in range(14)]
        if rtype: c.enqueue_commands([ReleaseRegionCommand(country_id=int(st.region_owner_country_id[r]),region_ids=(r,),release_type=rtype,custom_name="",play_as=False)])
        h=[];first=None
        for k in range(150):
            step(c)
            p=int(c.state.pop_size[c.state.pop_region_id==r].sum()); h.append(p)
            if k==0 and rtype: rej=[x[1] for x in c.last_command_rejections]; t0=float(c.state.country_treasury[-1])
            if first is None and c.state.region_local_goods[r,0,3]>0: first=k
        if rtype is None: print('no release',pop0[6:],[int(c.state.pop_size[c.state.pop_region_id==x].sum()) for x in range(6,14)],flush=True); continue
        nr=[(int(e),int(i),int(g)) for a,e,i,g in zip(c.state.route_active,c.state.route_exporter_market,c.state.route_importer_market,c.state.route_good_id) if a and (e>=6 or i>=6)]
        print(rtype,st.region_idx_to_code[r],'pop',pop0[r],'->',h[9],h[24],h[49],h[149],'first O2 short +',first,'treasury',round(t0),'->',round(float(c.state.country_treasury[-1])),'owner',int(c.state.region_owner_country_id[r]),'routes with new market',len(nr),nr[:6],rej,flush=True)
