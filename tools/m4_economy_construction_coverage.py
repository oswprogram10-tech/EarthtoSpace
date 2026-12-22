r"""ETS-M4-ECON-COVERAGE-R1: which buildings, techs and goods are really connected in each scenario. Read only.

    .venv\Scripts\python tools\m4_economy_construction_coverage.py [--weeks 8] [--json out.json]

Every scenario is loaded with the game's own loader; the numbers come from its state, the construction specs, the 20
runtime techs and the design registry files. Order checks run on throw-away copies. Nothing is written to the game.

  buildings  each construction spec: materials, first era that has them all, tech slot, where it stands, and what the
             engine answers to one real order in every scenario
  techs      the 124 design rows against the 20 runtime slots, and what each scenario can research at its start
  goods      after --weeks weeks: goods wanted but never offered, and offered but never wanted
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.core.engine import SimulationCore  # noqa: E402  (first: package import order)
from game.core.buildings import (  # noqa: E402
    BUILDING_CONSTRUCTION_SPECS,
    MATERIAL_UNLOCK_ERA,
    canonical_building_key,
)
from game.core.commands import BuildModuleCommand, ChangePMCommand  # noqa: E402
from game.core.constants import GOOD_CODE_BY_ID, MARKET_GOOD_COUNT  # noqa: E402
from game.space.tech import TECH_SPECS, research_block_reason  # noqa: E402

SCENARIOS = ("m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035")


def load(name: str) -> SimulationCore:
    return SimulationCore.load_scenario(str(ROOT / "data" / f"{name}.json"), seed=42)


def order_answer(name: str, key: str) -> str:
    """The engine's answer to one order: at the first region that has this building, else at a region of its kind."""
    core = load(name)
    st = core.state
    spec = BUILDING_CONSTRUCTION_SPECS[key]
    at = [int(st.bldg_region_id[b]) for b in range(st.bldg_id.shape[0])
          if canonical_building_key(st.bldg_idx_to_key[b]) == key]
    if not at:
        at = [r for r in range(st.region_id.shape[0]) if bool(st.region_has_atmosphere[r] == 0) == spec.space_only]
    if not at:
        return "NO_REGION_OF_KIND"
    core.enqueue_commands([BuildModuleCommand(country_id=int(st.region_owner_country_id[at[0]]), site_id=at[0],
                                              module_type_id=key)])
    core.step_week()
    return str(core.last_command_rejections[0][1]) if core.last_command_rejections else "ACCEPTED"


def buildings() -> list[dict]:
    placed = {}
    for name in SCENARIOS:
        st = load(name).state
        placed[name] = Counter(canonical_building_key(k) for k in st.bldg_idx_to_key)
    return [{
        "key": key, "materials": {GOOD_CODE_BY_ID[g]: q for g, q in s.materials.items()},
        "first_era": max(MATERIAL_UNLOCK_ERA[g] for g in s.materials), "tech_slot": s.required_tech_idx,
        "ai": s.ai_buildable, "placed": {n: placed[n][key] for n in SCENARIOS},
        "order": {n: order_answer(n, key) for n in SCENARIOS},
    } for key, s in BUILDING_CONSTRUCTION_SPECS.items()]


def techs() -> dict:
    rows = json.loads((ROOT / "data/tech/m43_design_registry_124.json").read_text(encoding="utf-8"))["rows"]
    cross = json.loads((ROOT / "data/tech/m43_runtime_crosswalk.json").read_text(encoding="utf-8"))["runtime"]
    out = {"design": len(rows), "design_with_permanent_id": sum(r["permanent_id"] is not None for r in rows),
           "design_with_prerequisites": sum(r["prereq_ids"] is not None for r in rows),
           "runtime_slots": len(TECH_SPECS), "runtime_eras": dict(Counter(t.era for t in TECH_SPECS)),
           "crosswalk_classes": dict(Counter(r["class"] for r in cross)), "scenarios": {}}
    for name in SCENARIOS:
        core = load(name)
        st = core.state
        own = st.country_tech_owned
        free = [t.tech_id for t in TECH_SPECS if research_block_reason(own[0], int(st.era), t.idx) is None]
        b = next(i for i in range(st.bldg_id.shape[0]) if int(st.bldg_level[i]) > 0)
        core.enqueue_commands([ChangePMCommand(country_id=int(st.region_owner_country_id[int(st.bldg_region_id[b])]),
                                               facility_id=b, target_pm_id="pm.advanced")])
        core.step_week()
        out["scenarios"][name] = {
            "era": int(st.era), "owned_by_first_country": int(own[0].sum()), "researchable_now": len(free),
            "advanced_method": str(core.last_command_rejections[0][1]) if core.last_command_rejections else "ACCEPTED"}
    return out


def goods(weeks: int) -> dict:
    out = {}
    for name in SCENARIOS:
        core = load(name)
        buy = sell = 0.0
        for _ in range(weeks):
            core.step_week()
            buy = buy + core.state.market_buy_orders.sum(axis=0)
            sell = sell + core.state.market_sell_orders.sum(axis=0)
        ids = range(MARKET_GOOD_COUNT)
        out[name] = {"wanted_never_offered": {GOOD_CODE_BY_ID[g]: round(float(buy[g]) / weeks, 1) for g in ids
                                              if buy[g] > 1e-6 and sell[g] <= 1e-6},
                     "offered_never_wanted": {GOOD_CODE_BY_ID[g]: round(float(sell[g]) / weeks, 1) for g in ids
                                              if sell[g] > 1e-6 and buy[g] <= 1e-6}}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", type=int, default=8)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    rep = {"buildings": buildings(), "techs": techs(), "goods": goods(args.weeks)}
    print("== buildings: first era | tech slot | placed (m1/1836/1957/2035) | answer to one order")
    for b in rep["buildings"]:
        print(f"{b['key']:32s} Era {b['first_era']} | {b['tech_slot']:2d} | " + "/".join(str(v) for v in b["placed"].values())
              + " | " + ", ".join(b["order"].values()))
    print("== techs", json.dumps(rep["techs"], ensure_ascii=False, indent=1))
    print("== goods", json.dumps(rep["goods"], ensure_ascii=False, indent=1))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
