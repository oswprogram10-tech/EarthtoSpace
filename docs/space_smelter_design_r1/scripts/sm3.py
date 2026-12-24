"""Fuel ledger of Ceres after release: consumption, and escrow cargo leaving/arriving with fuel or modules."""
import sys; S='/tmp/claude-0/s/447853374976/scratchpad'; R=S+'/exp4'; sys.path.insert(0,R)
import numpy as np
from game.core.engine import SimulationCore
from game.core.constants import *
from game.core.commands import ReleaseRegionCommand
c=SimulationCore.load_scenario(R+'/data/scenario_2035.json',seed=1000); st=c.state; r=st.region_code_to_idx['asteroid_ceres']; oc=3; c.set_player_country(oc)
for _ in range(400): c.step_week()
c.enqueue_commands([ReleaseRegionCommand(country_id=oc,region_ids=(r,),release_type='INDEPENDENT',custom_name='',play_as=False)])
F=GOOD_ID_BY_CODE['goods.nuclear_fuel']; seen=set(st.escrow_cargo_id.tolist())
for k in range(26):
    a=st.region_stockpile[r,F-47]; c.step_week(); b=st.region_stockpile[r,F-47]
    out=[(int(st.escrow_dest_region[j]),round(float(st.escrow_qty[j]),1),round(float(st.escrow_amount_money[j]))) for j in range(len(st.escrow_cargo_id)) if int(st.escrow_cargo_id[j]) not in seen and st.escrow_good_id[j]==F and st.escrow_origin_region[j]==r]
    inn=[(int(st.escrow_origin_region[j]),round(float(st.escrow_qty[j]),1),int(st.escrow_eta_week[j]),int(st.escrow_waiting_window[j])) for j in range(len(st.escrow_cargo_id)) if st.escrow_good_id[j]==F and st.escrow_dest_region[j]==r and st.escrow_status[j]==1]
    seen|=set(st.escrow_cargo_id.tolist()); m=int(st.region_market_id[r])
    print(st.current_week,'fuel',round(float(a)),'->',round(float(b)),'out',out,'incoming',inn[:4],'price',round(float(st.market_current_price[m,F])),'others',[round(float(x)) for x in st.market_current_price[:6,F]])
