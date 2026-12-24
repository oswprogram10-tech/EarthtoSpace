"""Reorder request vs. dispatch for a released base. argv base root weeks"""
import sys,os; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/'+sys.argv[2]; sys.path.insert(0,R)
import numpy as np
import game.core.engine as E
from game.core.engine import SimulationCore
from game.core.constants import *
from game.core.commands import ReleaseRegionCommand
base=sys.argv[1]; LIVE=int(sys.argv[4])
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx[base]; oc=int(st.region_owner_country_id[r]); c.set_player_country(oc)
from game.core.commands import BuildModuleCommand
sm=int(np.flatnonzero((st.bldg_region_id==r)&(np.array(st.bldg_idx_to_key)=='building.space_smelter'))[0])
if LIVE==2: st.bldg_in_good_ids[sm,0]=-1; st.bldg_in_qty_per_lvl[sm,0]=0
for w in range(400):
    if LIVE==2 and w==50: st.country_tech_owned[oc,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=oc,site_id=r,module_type_id='building.space_smelter',priority_slot=0)])
    c.step_week()
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)]); c.step_week()
orig=E.stage4_clear_markets_and_trade if hasattr(E,'stage4_clear_markets_and_trade') else None
print('stage4 fn',orig, 'market',st.region_market_id.tolist(),'owner',st.region_owner_country_id.tolist())
rec=[]
if orig:
    def w4(s,*a,**k):
        q=s.region_reorder_req[r].copy(); n=set(s.escrow_cargo_id.tolist()); t=float(s.country_treasury[int(s.region_owner_country_id[r])]); o=orig(s,*a,**k)
        new=[(int(s.escrow_origin_region[j]),int(s.escrow_good_id[j]),round(float(s.escrow_qty[j]),1)) for j in range(len(s.escrow_cargo_id)) if int(s.escrow_cargo_id[j]) not in n and s.escrow_dest_region[j]==r and s.escrow_good_id[j]>=47]
        rec.append((s.current_week,{47+i:round(float(x)) for i,x in enumerate(q) if x>0 and i<10},round(t),new)); return o
    E.stage4_clear_markets_and_trade=w4
from game.ai import evaluate_all_ai_countries
n=len(st.country_id)-1; act=[]
for k in range(int(sys.argv[3])):
    cm=evaluate_all_ai_countries(c.create_snapshot(),[n]) if len(sys.argv)>5 else []
    c.enqueue_commands(cm); c.step_week(); act+=[(st.current_week,type(x).__name__[:-7],getattr(x,'good_id',getattr(x,'route_id','')),getattr(x,'source_market','')) for x in cm]
m=int(st.region_market_id[r]); print('AI cmds',len(act),act[:14]); print('strategic routes in',[(int(st.route_exporter_market[t]),int(st.route_good_id[t]),round(float(st.route_volume[t]),1)) for t in range(len(st.route_active)) if st.route_active[t] and int(st.route_importer_market[t])==m and st.route_good_id[t]>=47])
print('stock',st.region_stockpile[r].round(0).tolist())
for x in rec[:4]+rec[4::9]: print(x)
u=np.unique(st.escrow_status,return_counts=True); print('status',u)
for s_ in u[0]:
    j=np.flatnonzero((st.escrow_status==s_)&(st.escrow_dest_region==r)); print(int(s_),len(j),'eta min/max',(int(st.escrow_eta_week[j].min()),int(st.escrow_eta_week[j].max())) if len(j) else '')
