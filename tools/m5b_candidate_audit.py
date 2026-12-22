"""ETS-M5B-LEO-ICE-R1: what the approved 2035 data already says about four bases that are not connected to the
settlement / passenger tests: Mare Tranquillitatis, Ceres, Psyche and Bennu (Shackleton and Arcadia are printed beside
them for comparison). Read only: it loads the official scenario and asks the existing rules; no people, goods, routes or
permissions are made. ``room`` puts the question of the existing passenger gate (settlement.support_gates, 26 weeks of
supplies) to each base on a copy of the state thrown away afterwards.

    .venv\\Scripts\\python tools/m5b_candidate_audit.py [--weeks 0] [--json OUT.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.core.constants import GOOD_ID_BY_CODE  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.economy.market import compute_effective_surcharge, compute_latitude_multiplier  # noqa: E402
from game.space import settlement as S  # noqa: E402
from game.space.missions import ALL_MISSION_SPECS, can_country_launch_mission  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
CANDIDATES = ("luna_tranquillitatis", "asteroid_ceres", "asteroid_psyche", "neo_bennu")
CONNECTED = tuple(s.code for s in S.SITES)
PROP = int(GOOD_ID_BY_CODE["goods.propellants"])


def _freight(st, regions, edges, market: int) -> float:
    """Money per unit of cargo over the route with every window open: the stage 4 formula at today's fuel price."""
    price, out = float(st.market_current_price[market, PROP]), 0.0
    for e in edges:
        f = int(st.edge_from_region[e])
        lat = compute_latitude_multiplier(float(st.region_latitude[f])) if st.region_has_atmosphere[f] else 1.0
        out += compute_effective_surcharge(float(st.edge_delta_v[e]), price, 0.05, 1.0, 0.0) * lat
    return out


def audit(weeks: int = 0, seed: int = 777) -> list[dict]:
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_settlement=S.ARCADIA_VARIANT)
    core.set_player_country(int(core.state.region_owner_country_id[core.state.region_code_to_idx[S.ARCADIA_CODE]]))
    for _ in range(weeks):
        core.step_week()
    st, rows = core.state, []
    block = st.m5b_settlement
    name = {int(o): c for o, c in enumerate(st.country_idx_to_code)}
    for code in CONNECTED + CANDIDATES:
        r = int(st.region_code_to_idx[code])
        owner = int(st.region_owner_country_id[r])
        hab = [b for b in S._site_buildings(st, r) if st.bldg_idx_to_key[b] == S.HAB_KEY]
        port = S._owner_earth_regions(st, owner)[0]
        out, home = S.route(st, port, r, owner), S.route(st, r, port, owner)
        st.m5b_settlement = dict(block, site_uid=int(st.region_uid[r]), voyages=[])
        try:
            gates = [(g.key, bool(g.ok)) for g in S.support_gates(st, 1)]
            room = S.headroom(st)
        finally:
            st.m5b_settlement = block
        missions = {}
        for mid, spec in ALL_MISSION_SPECS.items():
            if spec.default_target_code == code:
                missions[mid] = {"cash": spec.base_cost, "propellants": spec.base_propellants, "modules": spec.base_modules,
                                 "weeks": spec.duration_weeks, "crewed": spec.is_manned,
                                 "owner_may": can_country_launch_mission(st, owner, mid)[1]}
        rows.append({
            "code": code, "connected": code in CONNECTED, "owner": name[owner],
            "market_owner": name[int(st.market_owner_country_id[int(st.region_market_id[r])])],
            "explored": bool(st.region_explored[r]), "residents": S.residents(st, r), "hab_modules": len(hab),
            "hab_nameplate": sum(int(st.bldg_level[b]) * S._outputs(st, b, S.GID_HAB) for b in hab),
            "port": st.region_idx_to_code[port],
            "route": [st.region_idx_to_code[x] for x in out[0]] if out else None,
            "windows": [[int(st.edge_synodic_weeks[e]), int(st.edge_window_offset[e]), int(st.edge_transit_weeks[e]),
                         float(st.edge_capacity_max[e])] for e in out[1]] if out else [],
            "trip": [list(map(int, x)) for x in S.trip_plan(st, out[1])] if out else [],
            "trip_home": [list(map(int, x)) for x in S.trip_plan(st, home[1])] if home else [],
            "freight": _freight(st, *out, int(st.region_market_id[port])) if out else None,
            "gates": gates, "room": room, "missions": missions,
        })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--weeks", type=int, default=0)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    rows = audit(a.weeks)
    for x in rows:
        print(f"{x['code']:<22}{'연결됨' if x['connected'] else '후보':<5} 소유 {x['owner']} · 시장 {x['market_owner']} · "
              f"{'탐사됨' if x['explored'] else '미탐사'} · 주민 {x['residents']:,} · 거주 모듈 {x['hab_modules']}곳 정격 {x['hab_nameplate']:,.0f}명")
        print(f"    길: {' → '.join(x['route'] or ['없음'])} · (회합, 어긋남, 이동 주, 용량) {x['windows']}")
        print(f"    지금 떠나면 (출발, 도착) 주 {x['trip']} · 귀환 {x['trip_home']} · 화물 운임 {x['freight']:.1f}/개(창 열림 기준)")
        print(f"    현행 26주 지원 조건: {', '.join(k + ('✓' if ok else '✗') for k, ok in x['gates'])} · 더 받을 수 있는 인원 {x['room']}")
        print(f"    탐사·비행 임무: {x['missions'] or '없음'}")
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
