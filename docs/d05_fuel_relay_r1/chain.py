"""Read-only diagnosis (never product code): every nuclear fuel cargo, every sale and the price split, week by week.
usage: chain.py basket lag seed nudge weeks out"""
import sys,json,time; sys.path[:0]=['.','tools']
import numpy as np, game.core.engine as E, treasury_ledger as TL
from game.core.constants import *
from game.ai.controller import evaluate_all_ai_countries as ai
b,l,seed,nudge,W,out=sys.argv[1]=='on',sys.argv[2]=='on',int(sys.argv[3]),float(sys.argv[4]),int(sys.argv[5]),sys.argv[6]
G=52; SP=G-STOCKPILE_OFFSET
def fresh():
    c=E.SimulationCore.load_scenario('data/scenario_2035.json',seed=seed,basket_basis=b,price_lag=l); c.state.pop_sol[:]+=np.float32(nudge); return c
c=fresh(); st=c.state; nr=len(st.region_id); nm=len(st.market_id); ids=list(range(len(st.country_id)))
C=[str(st.country_idx_to_code[i]) for i in ids]
cargo={}; P=[]; T=[]; F=[]; acts=[]; box={}; err=dict(price=0.,stock=0.,treas=0.)
NF=['prod','bought_route','bought_reorder','arrived','overflow','sold','sold_money_prod','sold_money_state','shipped_out','reactor_short']
F=np.zeros((W+1,nr,len(NF)))
def terms(st):
    """the same sums as the kernel makes for G, taken just before stage 4"""
    q=np.zeros((nm,6)); mk=st.region_market_id; ok=(st.bldg_level>0)&(st.bldg_is_bankrupt==0); bm=mk[st.bldg_region_id]
    o=(st.bldg_out_good_ids==G); pr=(st.bldg_out_qty_per_lvl*o).sum(1)*st.bldg_level*st.bldg_employment_ratio.astype(float)*st.bldg_efficiency.astype(float)
    d=(st.bldg_submitted_in_qty*(st.bldg_in_good_ids==G)).sum(1)*(st.bldg_is_bankrupt==0)
    s=st.region_stockpile[:,SP]; cap=st.region_stockpile_max[:,SP]; tgt=np.where(st.region_has_atmosphere==1,.2*cap,.5*cap)
    for m in range(nm):
        r=mk==m; q[m]=[pr[ok&(bm==m)].sum(),d[bm==m].sum(),np.maximum(0,s-tgt)[r].sum(),np.maximum(0,s-.2*cap)[r].sum(),st.region_reorder_req[r,SP].sum(),s[r].sum()]
    return q
def pof(q,base):
    pr,d,ex,sg,ro,_=q.T; S=pr+np.maximum(ex,np.minimum(sg,d)); D=d+.15*ro; m=np.maximum(S,D)
    return np.where(m<=0,base,np.clip(base*(1+.75*(D-S)/np.where(m<=0,1,m)),.25*base,1.75*base))
s1=E.stage1_clear_escrows; s4=E.stage4_clear_markets_and_trade; s5=E.stage5_finalize_production
def t1(st,*a,**k):
    pre=st.region_stockpile[:,SP].copy(); on=(st.escrow_status==ESCROW_IN_TRANSIT)&(st.escrow_good_id==G); o=s1(st,*a,**k); w=box['w']
    came=np.zeros(nr)
    for i in np.nonzero(on&(st.escrow_status!=ESCROW_IN_TRANSIT))[0]:
        k_=cargo.get(int(st.escrow_cargo_id[i]))
        if k_ is None: continue
        k_['end']=w; k_['lost']=bool(st.escrow_status[i]==ESCROW_LOST)
        if not k_['lost']: came[int(st.escrow_dest_region[i])]+=float(st.escrow_qty[i])
    got=st.region_stockpile[:,SP]-pre; F[w,:,3]=came; F[w,:,4]=np.maximum(0,came-got); box['ov']=np.divide(F[w,:,4],came,out=np.zeros(nr),where=came>0)
    for k_ in cargo.values():
        if k_.get('end')==w and not k_['lost']: k_['overflow']=k_['qty']*box['ov'][k_['db']]
    return o
def t4(st,*a,**k):
    w=box['w']; q=terms(st); base=st.market_base_price[:nm,G]; pre=st.region_stockpile[:,SP].copy(); old=int(st.escrow_next_cargo_id)
    vol={(int(st.route_exporter_market[t]),int(st.route_importer_market[t])):float(st.route_volume[t]) for t in np.nonzero((st.route_active==1)&(st.route_good_id==G))[0]}
    o=s4(st,*a,**k); pc=st.market_current_price[:nm,G].copy(); err['price']=max(err['price'],float(np.abs(pof(q,base)-pc).max())); P.append(pc); T.append(q)
    al=(st.bldg_alloc_in_qty*(st.bldg_in_good_ids==G)).sum(1); sub=(st.bldg_submitted_in_qty*(st.bldg_in_good_ids==G)).sum(1)
    sold=np.zeros(nr); np.add.at(sold,st.bldg_region_id,al); F[w,:,5]=sold; np.add.at(F[w,:,9],st.bldg_region_id,sub-al)
    has=np.zeros(nr); np.add.at(has,st.bldg_region_id,(st.bldg_out_good_ids==G).any(1)*(st.bldg_level>0)*(st.bldg_is_bankrupt==0)*st.bldg_employment_ratio*st.bldg_efficiency)
    mon=sold*pc[st.region_market_id]; F[w,:,6]=mon*(has>0); F[w,:,7]=mon*(has<=0)
    rt={(int(st.route_exporter_market[t]),int(st.route_importer_market[t])):t for t in np.nonzero(st.route_good_id==G)[0] if st.route_active[t]==1}
    for i in np.nonzero((st.escrow_status==ESCROW_IN_TRANSIT)&(st.escrow_cargo_id>=old)&(st.escrow_good_id==G))[0]:
        oa,db=int(st.escrow_origin_region[i]),int(st.escrow_dest_region[i]); em,im=int(st.region_market_id[oa]),int(st.region_market_id[db]); qy=float(st.escrow_qty[i]); u=float(st.escrow_amount_money[i])/qy
        t=rt.get((em,im)); kind='route' if em!=im and t is not None else 'reorder'
        F[w,db,1 if kind=='route' else 2]+=qy; F[w,oa,8]+=qy
        cargo[int(st.escrow_cargo_id[i])]=dict(w=w,kind=kind,em=em,im=im,oa=oa,db=db,qty=qy,pe=float(pc[em]),fr=u-float(pc[em]),pi=float(pc[im]),margin=float(pc[im])-u if t is None else float(pc[im])-u-float(st.route_export_tariff[t])-float(st.route_import_tariff[t]),new=(em,im) not in vol,stockdb=float(pre[db]))
    err['stock']=max(err['stock'],float(np.abs(pre-sold-F[w,:,8]-st.region_stockpile[:,SP]).max())); return o
def t5(st,*a,**k):
    pre=st.region_stockpile[:,SP].copy(); o=s5(st,*a,**k); F[box['w'],:,0]=st.region_stockpile[:,SP]-pre; return o
start=st.region_stockpile[:,SP].copy(); R={}; t0=st.country_treasury.copy()
with TL.TreasuryLedger(len(ids)+12) as led:
    t4in=E.stage4_clear_markets_and_trade; s1=E.stage1_clear_escrows; s4=t4in
    E.stage1_clear_escrows=t1; E.stage4_clear_markets_and_trade=t4; E.stage5_finalize_production=t5
    for w in range(1,W+1):
        box['w']=w; cm=ai(c.create_snapshot(),ids)
        for x in cm:
            if 'TradeRoute' in type(x).__name__: acts.append((w,int(x.country_id),type(x).__name__,int(getattr(x,'good_id',-1) if hasattr(x,'good_id') else st.route_good_id[x.route_id])))
        c.enqueue_commands(cm); c.step_week(); st=c.state
        if w%100==0:
            m=led.money(); err['treas']=max(err['treas'],float(np.abs(st.country_treasury[:len(ids)]-t0-sum(v.sum(1) for v in m.values())[:len(ids)]).max()))
            R[w]={C[i]:dict(tre=float(st.country_treasury[i]),fuel={k:float(v[i,G]) for k,v in m.items() if abs(v[i,G])>0 and v.shape[1]>G},tot={k:float(v[i].sum()) for k,v in m.items()}) for i in ids}
    E.stage5_finalize_production=s5
end=start+F.sum(0)@np.array([1,0,0,1,-1,-1,0,0,-1,0]); err['chain']=float(np.abs(end-st.region_stockpile[:,SP]).max())
h=c.get_state_hash()
np.savez_compressed(out+'.npz',P=np.array(P),T=np.array(T),F=F)
json.dump(dict(a=sys.argv[1:],err=err,R=R,cargo=list(cargo.values()),acts=acts,hash=h,mk=[int(x) for x in st.region_market_id],C=C),open(out+'.json','w'))
print(sys.argv[1:],err,len(cargo),h[:12])
