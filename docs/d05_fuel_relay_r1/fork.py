"""same state, four ways to price stage 3 for 60 weeks: none/all/buildings only/residents only (in memory, never saved)"""
import sys,json,copy; sys.path.insert(0,'.')
import numpy as np, game.core.engine as E, game.economy.orders as O, game.population.baskets as Bk
from game.economy import price_lag as PL
from game.ai.controller import evaluate_all_ai_countries as ai
base,seed,out=sys.argv[1]=='on',int(sys.argv[2]),sys.argv[3]
c=E.SimulationCore.load_scenario('data/scenario_2035.json',seed=seed); ids=list(range(len(c.state.country_id)))
arm={'b':base,'p':base}
O.order_prices=lambda st: st.market_current_price if arm['b'] else st.market_prev_price
Bk.order_prices=lambda st: st.market_current_price if arm['p'] else st.market_prev_price
def step(c): c.enqueue_commands(ai(c.create_snapshot(),ids)); c.step_week()
bn=int(c.state.region_code_to_idx['neo_bennu']); res=[]
def go(c,n,b,p):
    arm.update(b=b,p=p); P=[c.state.market_current_price[:6,52].copy()]; req=[]; sh=np.zeros(2)
    for _ in range(n):
        step(c); st=c.state; P.append(st.market_current_price[:6,52].copy()); k=(st.bldg_tier==1)&(st.bldg_level>0)&(st.region_has_atmosphere[st.bldg_region_id]==0)
        sh+=[(st.bldg_min_input_ratio[k]<.5).sum(),(st.bldg_min_input_ratio[k&(st.bldg_region_id==bn)]<.5).any()]
    P=np.array(P); return dict(j=(P[1:]>3*P[:-1]).sum(0).tolist(),hi=(P[1:]>700).sum(0).tolist(),short=sh.tolist(),mean=P[1:].mean(0).tolist())
chk=None
for w in range(1,1201):
    arm.update(b=base,p=base); step(c)
    if w>=200 and w%100==0:
        row={'w':w}
        for n,(b,p) in dict(off=(0,0),all=(1,1),bldg=(1,0),pop=(0,1)).items(): row[n]=go(copy.deepcopy(c),60,bool(b),bool(p))
        res.append(row)
json.dump(dict(base=base,seed=seed,hash=c.get_state_hash(),res=res),open(out,'w')); print(c.get_state_hash()[:12])
