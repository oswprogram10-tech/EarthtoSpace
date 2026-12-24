"""Highest independence capability K any base reaches in 9,000 weeks, player 4. argv: root seed ai(0/1)"""
import sys; root,sd,ai=sys.argv[1],int(sys.argv[2]),sys.argv[3]=='1'; sys.path.insert(0,root)
import numpy as np
from game.core.engine import SimulationCore
from game.ai import evaluate_all_ai_countries
from game.politics.independence import compute_region_independence_metrics as m
c=SimulationCore.load_scenario(root+'/data/scenario_2035.json',seed=sd); c.set_player_country(4); st=c.state
B=[int(r) for r in np.flatnonzero(st.region_has_atmosphere==0)]; best={r:(0,0,0) for r in B}; n0=len(st.country_id); ind=[]
for w in range(1,9001):
    if ai: c.enqueue_commands(evaluate_all_ai_countries(c.create_snapshot(),[k for k in range(len(st.country_id)) if k!=4]))
    c.step_week()
    if len(st.country_id)!=n0: n0=len(st.country_id); ind.append(w)
    if w%26==0:
        for r in B:
            if st.pop_size[st.pop_region_id==r].sum()>=100:
                x=m(st,r,advance_residency=False); best[r]=max(best[r],(x.capability_k,w,x.will_w))
print(root[-6:],sd,'AI' if ai else 'off',{st.region_idx_to_code[r]:best[r] for r in B},'independence weeks',ind,flush=True)
