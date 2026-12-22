"""ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: what the existing 2035 data and engine already do at the six economic space bases,
and which of them may run the existing passenger / return block. Read only: nothing here changes a game or a rule.

  static    the eligibility audit (``game.space.settlement_eligibility``) of every space base, from the scenario file alone
  run       the normal 2035 game with every country on AI (the engine's own commands only): per base the first and the
            number of delivered cargoes, reactor expansion weeks, refused foreign build orders (UNAUTHORIZED_REGION),
            residents, weeks short of oxygen/water, and whether the exploration flag ever changed
  bodies    the 35 bodies of the 41-body table that are not economic regions: the concrete fields each lacks
  all       the three above, printed as markdown tables (``--json OUT`` keeps the numbers)

    .venv\\Scripts\\python tools/m5b_eligible_sites_audit.py static
    .venv\\Scripts\\python tools/m5b_eligible_sites_audit.py run --weeks 125 --seed 42
    .venv\\Scripts\\python tools/m5b_eligible_sites_audit.py all --weeks 125 --seed 42 --json audit.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.core.engine as eng  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core.commands import BuildModuleCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.space import settlement_eligibility as E  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
SPACE = ("luna_shackleton", "luna_tranquillitatis", "mars_arcadia", "asteroid_ceres", "asteroid_psyche", "neo_bennu")


def static(core) -> list[dict]:
    rows = []
    for a in E.audit_all(core.state):
        rows.append({"code": a.code, "name": a.name, "owner": a.owner, "explored": a.explored, "residents": a.residents,
                     "status": a.status, "variant": a.variant, "route_out": list(a.route_out), "route_back": list(a.route_back),
                     "legs": [list(g) for g in a.legs], "hold": list(a.hold_reasons),
                     "checks": [(c.key, c.ok, c.text) for c in a.checks]})
    return rows


def run(weeks: int, seed: int) -> dict:
    core = SimulationCore.load_scenario(SCENARIO, seed=seed)
    st = core.state
    n_c = int(st.country_id.shape[0])
    from game.ai.controller import evaluate_all_ai_countries

    space = {c: int(st.region_code_to_idx[c]) for c in SPACE}
    delivered = {c: [] for c in SPACE}
    foreign_refused = {c: 0 for c in SPACE}
    reactor = {c: [] for c in SPACE}          # weeks a reactor level rose (built)
    reactor_orders = {c: [] for c in SPACE}   # weeks the OWNER's reactor build order was accepted (week before/after step shown as the engine's current_week after it)
    foreign_orders = {c: 0 for c in SPACE}    # build orders for the base by a country that does not own it
    short_o2 = {c: 0 for c in SPACE}
    res0 = {c: _res(st, r) for c, r in space.items()}
    explored0 = {c: int(st.region_explored[r]) for c, r in space.items()}
    explored_changed = {c: [] for c in SPACE}
    orig = eng.stage1_clear_escrows
    box = {"week": 0}

    def wrapped(state):  # count what the engine delivers, by destination (read only: the real function runs unchanged)
        flags = orig(state)
        for i in np.flatnonzero(flags == 1).tolist():
            d = int(state.escrow_dest_region[i])
            for code, r in space.items():
                if r == d:
                    delivered[code].append(box["week"])
        return flags

    eng.stage1_clear_escrows = wrapped
    try:
        lvl_prev = {c: _reactor_level(st, r) for c, r in space.items()}
        for _ in range(weeks):
            box["week"] = int(st.current_week)
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c)))
            core.enqueue_commands(cmds)
            core.step_week()
            refused = {(id(c)): reason for c, reason in core.last_command_rejections}
            for cmd in cmds:
                if not isinstance(cmd, BuildModuleCommand):
                    continue
                for code, r in space.items():
                    if int(cmd.site_id) != r:
                        continue
                    own = int(cmd.country_id) == int(st.region_owner_country_id[r])
                    if not own:
                        foreign_orders[code] += 1
                    elif "reactor" in str(cmd.module_type_id) and id(cmd) not in refused:
                        reactor_orders[code].append(int(st.current_week))
            for cmd, reason in core.last_command_rejections:
                if isinstance(cmd, BuildModuleCommand) and reason == "UNAUTHORIZED_REGION":
                    for code, r in space.items():
                        if int(cmd.site_id) == r:
                            foreign_refused[code] += 1
            for code, r in space.items():
                lv = _reactor_level(st, r)
                if lv > lvl_prev[code]:
                    reactor[code].append(int(st.current_week))
                lvl_prev[code] = lv
                if float(st.region_local_goods[r, K.LOCAL_OXYGEN, 3]) > 0.05 or float(st.region_local_goods[r, K.LOCAL_WATER, 3]) > 0.05:
                    short_o2[code] += 1
                if int(st.region_explored[r]) != explored0[code] and not explored_changed[code]:
                    explored_changed[code].append(int(st.current_week))
    finally:
        eng.stage1_clear_escrows = orig
    out = {}
    for code, r in space.items():
        out[code] = {"owner": str(st.country_idx_to_code[int(st.region_owner_country_id[r])]),
                     "first_cargo_week": min(delivered[code]) if delivered[code] else None,
                     "cargo_deliveries": len(delivered[code]),
                     "reactor_levels_rose_weeks": reactor[code], "owner_reactor_build_orders_accepted_weeks": reactor_orders[code],
                     "foreign_build_orders_issued": foreign_orders[code], "foreign_build_refused_unauthorized_region": foreign_refused[code],
                     "residents_start": res0[code], "residents_end": _res(st, r), "weeks_short_oxygen_or_water": short_o2[code],
                     "explored_start": explored0[code], "explored_end": int(st.region_explored[r]),
                     "explored_changed_week": explored_changed[code][0] if explored_changed[code] else None}
    return {"seed": seed, "weeks": weeks, "state_hash": core.get_state_hash(), "sites": out}


def _res(st, r: int) -> int:
    return int(np.asarray(st.pop_size)[np.asarray(st.pop_region_id) == r].sum())


def _reactor_level(st, r: int) -> int:
    return int(sum(int(st.bldg_level[b]) for b in range(int(st.bldg_region_id.shape[0]))
                   if int(st.bldg_region_id[b]) == r and st.bldg_idx_to_key[b] == "building.space_reactor"))


# fields an economic region has in data/scenario_2035.json today (regions + edges + buildings); what a body lacks is listed per body
_REGION_FIELDS = ("region record (code, layer, node_type, gravity, atmosphere, radiation, solar_flux)",
                  "owner_country", "market", "route edge(s) (route_type, delta_v, transit_weeks, synodic_weeks, window_offset, capacity_max)",
                  "buildings (reactor, radiator, habitation, life support)", "start residents / stocks", "exploration state + exploration mission")


def bodies() -> list[dict]:
    ids = json.loads((ROOT / "assets" / "bodies" / "body_asset_ids.json").read_text(encoding="utf-8"))["bodies"]
    cat = json.loads((ROOT / "assets" / "maps" / "provinces" / "catalog.json").read_text(encoding="utf-8"))
    surf = json.loads((ROOT / "assets" / "maps" / "surfaces.json").read_text(encoding="utf-8"))
    prov = {**{k: {"provinces": v.get("count")} for k, v in cat.items()}, **{k: {"provinces": None} for k in surf}}  # 27 + 9 = 36
    raw = json.loads(SCENARIO.read_text(encoding="utf-8"))
    codes = {r["code"] for r in raw["regions"]}
    economic = {"earth", "moon", "mars", "ceres", "psyche", "bennu"}
    gas = {"jupiter", "saturn", "uranus", "neptune"}
    rows = []
    for b in ids:
        bid = b["body_id"]
        if bid == "sun" or bid in economic:
            continue
        kind = "gas/ice giant (observation only)" if bid in gas else "solid (map only)"
        rows.append({"body": bid, "name_ko": b["name_ko"], "kind": kind, "radius_m": b["radius_m"],
                     "province_map": bid in prov, "scenario_region": any(c == bid or c.endswith("_" + bid) for c in codes),
                     "missing": list(_REGION_FIELDS) + (["a solid surface to build on (gas/ice giant: observation only)"] if bid in gas else [])})
    return rows


def _md_static(rows) -> str:
    out = ["| 거점 | 관할국 | 탐사 | 주민 | 판정 | 시작 방식 | 경로(나가는 쪽) | 보류 이유 |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['code']} | {r['owner']} | {'완료' if r['explored'] else '미탐사'} | {r['residents']:,} | {r['status']} | "
                   f"{r['variant'] or '-'} | {' → '.join(r['route_out'])} | {'; '.join(r['hold']) or '-'} |")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("static", "run", "bodies", "all"))
    ap.add_argument("--weeks", type=int, default=125)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("NUMBA_NUM_THREADS", "1")
    res: dict = {}
    if a.what in ("static", "all"):
        core = SimulationCore.load_scenario(SCENARIO, seed=a.seed)
        res["static"] = static(core)
        print(_md_static(res["static"]))
    if a.what in ("run", "all"):
        res["run"] = run(a.weeks, a.seed)
        print(f"\n시드 {a.seed} · {a.weeks}주 · AI 전 국가 · 해시 {res['run']['state_hash'][:16]}")
        for code, d in res["run"]["sites"].items():
            print(f"  {code:<22} {d['owner']}  첫 화물 W{d['first_cargo_week']} / {d['cargo_deliveries']}건 · 원자로 수락 {d['owner_reactor_build_orders_accepted_weeks'][:3]} · "
                  f"타국 건설 주문 {d['foreign_build_orders_issued']}(거부 {d['foreign_build_refused_unauthorized_region']}) · 주민 {d['residents_start']:,}→{d['residents_end']:,} · "
                  f"산소·물 부족 {d['weeks_short_oxygen_or_water']}주 · 탐사 {d['explored_start']}→{d['explored_end']}")
    if a.what in ("bodies", "all"):
        res["bodies"] = bodies()
        print(f"\n경제 지역이 아닌 천체 {len(res['bodies'])}개 (가스 {sum(1 for b in res['bodies'] if b['kind'].startswith('gas'))}개 포함)")
    if a.json:
        a.json.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
