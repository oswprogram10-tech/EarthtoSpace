import sys; S='/tmp/claude-0/s/447853374976/scratchpad'; root,build=sys.argv[1],sys.argv[2]=='1'; sys.path.insert(0,root)
import numpy as np
from game.core.engine import SimulationCore
from game.core.commands import BuildModuleCommand
compute_state_hash=lambda s: s.compute_state_hash()
total_system_money=lambda s: s.total_system_money()
from game.core.constants import GOOD_ID_BY_CODE as G
c=SimulationCore.load_scenario(root+'/data/scenario_2035.json',seed=1000); st=c.state; k=np.array(st.bldg_idx_to_key); sms=[int(b) for b in np.flatnonzero(k=='building.space_smelter')]; m0=total_system_money(st)
for b in sms: st.bldg_in_good_ids[b,0]=-1; st.bldg_in_qty_per_lvl[b,0]=0
for w in range(400):
    if build and w==50:
        for b in sms: o=int(st.region_owner_country_id[st.bldg_region_id[b]]); st.country_tech_owned[o,12]=1; c.enqueue_commands([BuildModuleCommand(country_id=o,site_id=int(st.bldg_region_id[b]),module_type_id='building.space_smelter',priority_slot=0)])
    c.step_week()
sp=st.region_has_atmosphere==0
print(root[-12:],'build',int(build),'hash',compute_state_hash(st)[:16] if isinstance(compute_state_hash(st),str) else compute_state_hash(st),'money drift',round(float(total_system_money(st)-m0),3),'pop by base',[int(st.pop_size[st.pop_region_id==r].sum()) for r in np.flatnonzero(sp)],'steel',st.market_current_price[:6,G['goods.steel']].round(1).tolist(),'alloys',st.market_current_price[:6,G['goods.alloys']].round(1).tolist())
for b in sms:
    r=int(st.bldg_region_id[b])
    if build: L=st.region_local_goods[r]; print('  ',st.region_idx_to_code[r],'emp',round(float(st.bldg_employment_ratio[b]),2),'eff',round(float(st.bldg_efficiency[b]),2),'jobs',st.bldg_job_slots[b].tolist(),'power %d/%d heat %d/%d'%(L[0,0],0,0,0) if 0 else 'local[elec,heat] sup/dem',[[round(float(L[i,0])),round(float(L[i,1]))] for i in range(len(L)) if 100<L[i,0]<900][:2],'rev',round(float(st.bldg_revenue[b])),'wages',round(float(st.bldg_wages_paid[b])),'cash',round(float(st.bldg_cash_reserve[b])))
