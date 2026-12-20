from pathlib import Path
import csv, json, sys
from collections import Counter
out = Path(__file__).resolve().parent
root = out.parents[1]
sys.path.insert(0, str(root))
from game.geo.schema import load_geo
from game.geo.world1836 import load_world_layer
from game.geo.world_display import load_world_display, layer_for_year
from game.geo.state_bindings import load_year_bindings
from game.core.engine import SimulationCore


geo, grid = load_geo(root/'assets/maps/earth',check_pixels=True)
layer = load_world_layer(geo,grid)
for year in [1836]:
    path=root/f'data/scenario_{year}.json'
    st=SimulationCore.load_scenario(str(path)).state
    codes={k:int(st.region_uid[i]) for k,i in st.region_code_to_idx.items()}
    owners={r['code']:r['owner_country'] for r in json.loads(path.read_text())['regions'] if r['node_type']=='EARTH_STATE'}
    for k,v in owners.items():
        assert st.region_owner_country_id[st.region_code_to_idx[k]]==st.country_code_to_idx[v]
    byid={i:k for k,i in st.region_code_to_idx.items()}
    base={int(u):byid[int(r)] for u,r in zip(st.province_uid,st.province_region_id) if r>=0}
    d=load_world_display(layer,year)
    view=layer_for_year(layer,d,geo)
    b=load_year_bindings(view,d,year,game_codes=codes,reserved_uids=set(codes.values()))
    parents={int(view.parent_uid[i]) for i,j in enumerate(b.state_of_dense) if j>=0 and b.states[j].entity_key=='BELGIUM'}
    rows=[]
    for i,j in enumerate(b.state_of_dense):
        if j<0: continue
        s=b.states[j]
        u=int(view.parent_uid[i])
        p=geo.raw['provinces'][int(view.parent_dense[i])]
        if u not in parents and p['adm0']!='BEL': continue
        rows.append(dict(base_uid=u,adm0=p['adm0'],admin1=p['name'],piece_uid=int(view.geo.province_uid[i]),entity=s.entity_key,display_code=s.code,display_uid=s.region_uid,link=s.link,active_parent=base.get(u,'')))
    bel=[r for r in rows if r['entity']=='BELGIUM']
    assert len(bel)==86 and all(not r['active_parent'] and r['link']=='readonly' for r in bel)

    def read_csv(name):
        with (out/name).open(encoding='utf8') as f:
            return list(csv.DictReader(f))

    actual = [{k:str(v) for k,v in r.items()} for r in sorted(rows,key=lambda r:(r['base_uid'],r['piece_uid']))]
    assert actual == read_csv('pieces.csv')
    pop = read_csv('population.csv')
    assert Counter((r['display_code'],str(r['display_uid'])) for r in bel) == {
        (r['display_code'],r['display_uid']):int(r['pieces']) for r in pop if r['display_code']}
    assert sum(int(r['P1_1846_people']) for r in pop)==4335319
    assert sum(int(r['P2_1846_people']) for r in pop)==4337196
    assert all(not r['observed_1836_people'] for r in pop)
    assert len(parents)==13 and len(actual)==116
    assert len({r["base_uid"] for r in rows if r["entity"]!="BELGIUM"})==7
    assert sum(r['adm0']!='BEL' for r in bel)==12
    assert sum(r['adm0']=='BEL' and r['entity']!='BELGIUM' for r in rows)==23
    assert len(read_csv('evidence.csv'))==9
    print('Verified 8 read-only Belgian states, 86 pieces, 30 neighboring pieces and both 1846 sums')
