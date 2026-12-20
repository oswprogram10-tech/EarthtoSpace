from pathlib import Path
import csv, json, sys
from collections import Counter, defaultdict
out = Path(__file__).resolve().parent
root = out.parents[1]
sys.path.insert(0, str(root))
from game.geo.schema import load_geo
from game.geo.world1836 import load_world_layer
from game.geo.world_display import load_world_display, layer_for_year
from game.geo.state_bindings import load_year_bindings
from game.core.engine import SimulationCore
from game.geo.history import resolve_ownership

def dump(name, data):
    (out/name).write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n',encoding='utf8')

def table(name, rows):
    with (out/name).open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)

geo, grid = load_geo(root/'assets/maps/earth',check_pixels=True)
layer = load_world_layer(geo,grid)
summary={}
states=[]
entities=[]
for year in [1836,1957,2035]:
    path=root/f'data/scenario_{year}.json'
    st=SimulationCore.load_scenario(str(path)).state
    codes={k:int(st.region_uid[i]) for k,i in st.region_code_to_idx.items()}
    owners={r['code']:r['owner_country'] for r in json.loads(path.read_text())['regions'] if r['node_type']=='EARTH_STATE'}
    countries={k:int(st.country_uid[i]) for k,i in st.country_code_to_idx.items()}
    for k,v in owners.items():
        assert st.region_owner_country_id[st.region_code_to_idx[k]]==st.country_code_to_idx[v]
    byid={i:k for k,i in st.region_code_to_idx.items()}
    base={int(u):byid[int(r)] for u,r in zip(st.province_uid,st.province_region_id) if r>=0}
    d=load_world_display(layer,year)
    view=layer_for_year(layer,d,geo)
    b=load_year_bindings(view,d,year,game_codes=codes,reserved_uids=set(codes.values()))
    linked={s.code for s in b.states if s.link=='game'}
    assert linked<=owners.keys()
    hits=defaultdict(Counter)
    sax=[]
    for i,j in enumerate(b.state_of_dense):
        if j<0:
            assert d.entity_of_dense[i]<0
            continue
        s=b.states[j]
        u=int(view.parent_uid[i])
        hits[s.region_uid][base.get(u,'-')]+=1
        if year==1836 and s.entity_key=='SAXONY':
            p=geo.raw['provinces'][int(view.parent_dense[i])]
            sax.append(dict(piece_uid=int(view.geo.province_uid[i]),base_uid=u,adm0=p['adm0'],name=p['name'],existing_region=base.get(u,'')))
    groups=defaultdict(list)
    for s in b.states:
        groups[s.entity_key].append(s)
        h=hits[s.region_uid]
        assert sum(h.values())==s.pieces
        states.append(dict(year=year,team=s.team,entity=s.entity_key,kind=s.kind,link=s.link or 'area',code=s.code,uid=s.region_uid,name=s.name,pieces=s.pieces,active_owner=owners.get(s.code,''),pieces_without_sim_parent=h['-'],sim_parent_regions=json.dumps({k:v for k,v in h.items() if k!='-'},sort_keys=True),group=s.group,group_kind=s.group_kind))
    for e in d.entities:
        rows=groups[e.key]
        a={owners[s.code] for s in rows if s.link=='game'}
        entities.append(dict(year=year,entity=e.key,name=e.name,kind=e.kind,same_code_country=e.key if e.key in countries else '',active_countries='|'.join(sorted(a)),game=sum(s.link=='game' for s in rows),readonly=sum(s.link=='readonly' for s in rows),areas=sum(s.kind=='area' for s in rows),pieces=sum(s.pieces for s in rows)))
    summary[year]=dict(countries=countries,base_provinces_assigned=len(base),earth_states=len(owners),unlinked_earth_states=sorted(owners.keys()-linked),countries_without_game_link=sorted(countries.keys()-{owners[k] for k in linked}),display=Counter(e.kind for e in d.entities),polities_without_game_link=sum(r['year']==year and r['kind']=='polity' and not r['active_countries'] for r in entities),bindings=Counter(s.link or 'area' for s in b.states),pieces={k:sum(s.pieces for s in b.states if (s.link or 'area')==k) for k in ['game','readonly','area']},readonly_pieces_with_sim_parent=sum(s.pieces-hits[s.region_uid]['-'] for s in b.states if s.link=='readonly'),game_pieces_without_matching_sim_parent=sum(s.pieces-hits[s.region_uid][s.code] for s in b.states if s.link=='game'))
    print(year,summary[year],flush=True)
    if year==1836:

        candidate=json.loads((out/'owners.candidate.json').read_text())
        original=json.loads((root/'data/history/1836/owners.json').read_text())
        assert candidate['countries'].keys().isdisjoint(original['countries'])
        original['countries'].update(candidate['countries'])
        [pilot]=resolve_ownership(geo,candidate)
        assert set(resolve_ownership(geo,original))==set(resolve_ownership(geo,json.loads((root/'data/history/1836/owners.json').read_text())))|{pilot}
        pack=json.loads((out/'pilot.json').read_text())
        assert pilot.owner==pack['proposed_country_code']
        assert pilot.owner not in json.loads((root/'data/country_uids.json').read_text())['uids']
        row=pack['countries_json_fragment'][pilot.owner]
        assert row['population_k'][pilot.code.split('_',1)[1]]*1000==pack['population_evidence']['1836']['persons']
        assert b.by_uid(pack['display']['region_uid']).code==pack['display']['code']
        assert codes[pack['exclude']['code']]==pack['exclude']['region_uid']
        assert row['color_hex']==next(e['color'] for e in json.loads(next((root/'assets/maps/history/display').glob('*1836*.json')).read_text())['entities'] if e['key']=='SAXONY')
        selected=set(pilot.province_uids)
        assert not selected.intersection(base)
        foreign=Counter()
        bordering=set()
        for i,j in enumerate(b.state_of_dense):
            if j<0: continue
            key=b.states[j].entity_key
            if int(view.parent_uid[i]) in selected and key!='SAXONY':
                foreign[key]+=1
                sax.append(dict(piece_uid=int(view.geo.province_uid[i]),base_uid=int(view.parent_uid[i]),adm0='DEU',name='Sachsen',existing_region=base.get(int(view.parent_uid[i]),''),entity=key))
            if key=='SAXONY':
                for n in view.geo.raw['provinces'][i]['neighbors']:
                    other=b.state_at(int(view.geo.dense_of([n])[0]))
                    if other and other.link=='game': bordering.add(other.code)
        data=dict(proposed_region=pilot.code,base_uids=sorted(selected),included_display_pieces=sum(r['base_uid'] in selected and 'entity' not in r for r in sax),omitted_display_pieces=sum(r['base_uid'] not in selected for r in sax),other_entities_inside_candidate=foreign,adjacent_game_regions=sorted(bordering))
        for r in sax:
            r.setdefault('entity','SAXONY')
            r['fit']='spill' if r['entity']!='SAXONY' else ('included' if r['base_uid'] in selected else 'omitted')
        table('saxony-pieces.csv',sax)
        dump('saxony-fit.json',data)
        print(data)
table('states.csv',states)
table('entities.csv',entities)
dump('summary.json',summary)
