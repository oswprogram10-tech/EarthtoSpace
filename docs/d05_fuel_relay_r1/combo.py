"""price source + power rules together, in memory only: nothing is saved, no format or start check is changed"""
import sys,json; sys.path.insert(0,'.')
import numpy as np, game.core.engine as E
from game.economy import power_rules as PR
from game.ai.controller import evaluate_all_ai_countries as ai
l,p,seed,nudge,out=sys.argv[1]=='on',sys.argv[2]=='on',int(sys.argv[3]),float(sys.argv[4]),sys.argv[5]
c=E.SimulationCore.load_scenario('data/scenario_2035.json',seed=seed,price_lag=l); st=c.state; st.pop_sol[:]+=np.float32(nudge)
if p: PR.enable(st)
ids=list(range(len(st.country_id))); C=[str(st.country_idx_to_code[i]) for i in ids]; nr=len(st.region_id); R={int(i):k for k,i in st.region_code_to_idx.items()}
sp=[r for r in range(nr) if st.region_has_atmosphere[r]==0]; p0=np.bincount(st.pop_region_id,np.maximum(st.pop_size,0),nr)[:nr]; low=np.ones(nr); rs=np.zeros(nr,int); lf=np.zeros(nr,int); t={}; m0=st.total_system_money(); dr=0.; j=np.zeros(6,int); at=np.zeros(nr,int)
for w in range(1,1501):
    pp=c.state.market_current_price[:6,52].copy(); c.enqueue_commands(ai(c.create_snapshot(),ids)); c.step_week(); st=c.state
    m0+=float(st.tick_money_minted)-float(st.tick_money_burned); dr=max(dr,abs(st.total_system_money()-m0)); j+=(st.market_current_price[:6,52]>3*pp)
    live=(st.bldg_level>0)
    for r in sp:
        k=live&(st.bldg_region_id==r)
        if (st.bldg_min_input_ratio[k&(st.bldg_tier==1)]<.5).any(): rs[r]+=1
        if (st.bldg_efficiency[k&(st.bldg_tier==2)]<.5).any(): lf[r]+=1
    cur=np.bincount(st.pop_region_id,np.maximum(st.pop_size,0),nr)[:nr]; q=np.where(p0>0,cur/np.maximum(p0,1),1); at[q<low]=w; low=np.minimum(low,q)
    if w in (300,800,900,1500): t[w]={C[i]:float(st.country_treasury[i]) for i in ids}
json.dump(dict(a=sys.argv[1:],treas=t,low={R[r]:[float(low[r]),int(at[r]),float(q[r])] for r in range(nr) if p0[r]>0},rs={R[r]:int(rs[r]) for r in sp},lf={R[r]:int(lf[r]) for r in sp},jump=j.tolist(),drift=dr,hash=c.get_state_hash()),open(out,'w')); print(sys.argv[1:5],dr,c.get_state_hash()[:12])
