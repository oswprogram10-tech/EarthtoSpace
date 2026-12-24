import sys; root,seed=sys.argv[1],int(sys.argv[2]); sys.path[:0]=[root+'/tools',root]
import m5b_arcadia_flow as tool
af=tool.af; core=tool.new_core(seed,True); hits=[]
for w in range(int(sys.argv[3])):
    tool.ai_week(core,"ai_all",w,0); core.step_week()
    v=af.flow_view(core); x=v.facilities[0]; fuel=next(g for g in v.goods if g.good_id==tool.FUEL)
    if x.input_ratio<0.95 or v.row.systems[0][2]>0: hits.append((int(core.state.current_week),round(x.input_ratio,3),round(fuel.stock),round(v.row.systems[0][2],3)))
print(root[-6:],seed,"weeks of partial fuel",sum(h[1]<0.95 for h in hits),"weeks short of power",sum(h[3]>0 for h in hits),flush=True)
