"""ETS-M5C-POLICY-UI-TRUTH-R1: what the design's conditions for the private space fund would change. Measurement only.

Design v4.4 (era table, Era 5): the private SPACE investment fund opens with (1) a space law of at least the public-private
consortium, (2) the reusable launch vehicle, (3) a stable base: SoL >= 10, life support in surplus, market access >= 0.5.
Chapter 3 keeps the general investment pool next to state construction and lets it into space after that. The game checks (1)
only, for every building.

Three worlds of the same scenario, seed and AI:
  now    the game as it is
  space  (2) and (3) are asked for buildings on space sites; Earth as now            <- the reading of the design's words
  all    (2) is also asked for every building on Earth                              <- the widest reading, for comparison

The conditions are put in from outside, on this process's copy of the engine's permission question; no game file changes and
nothing is saved. "Surplus" is read as: neither oxygen nor water was short last week (the design gives no formula).

    .venv\\Scripts\\python tools/m5c_fund_condition_check.py --scenarios scenario_1836 scenario_1957 --weeks 260
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import game.content.orders.economy as building_orders  # noqa: E402
from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.ai.profiles import RLV_TECH_IDX  # noqa: E402
from game.core.constants import LAYER_EARTH, LOCAL_OXYGEN, LOCAL_WATER  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402

WORLDS = ("now", "space", "all")
MIN_SOL, MIN_ACCESS = 10.0, 0.5  # design v4.4, Era 5
_ask_building, _ask = building_orders.building_action, building_orders.decide


def stable_base(st, r: int) -> bool:
    here = st.pop_region_id == r
    size = st.pop_size[here].astype(np.float64)
    if size.sum() <= 0.0:
        return False
    sol = float((st.pop_sol[here] * size).sum() / size.sum())
    short = st.region_local_goods[r, [LOCAL_OXYGEN, LOCAL_WATER], 3]
    return sol >= MIN_SOL and not (short > 0.0).any() and float(st.region_market_access[r]) >= MIN_ACCESS


def met(st, c: int, r: int, world: str) -> bool:
    """The conditions this world adds to the law."""
    on_earth = int(st.region_layer[r]) == LAYER_EARTH
    if world == "now" or (world == "space" and on_earth):
        return True
    return bool(st.country_tech_owned[c, RLV_TECH_IDX]) and (on_earth or stable_base(st, r))


def run(job) -> dict:
    scenario, seed, weeks, world = job
    asked = {}

    def ask_building(st, c, b, perm):
        asked["region"] = int(st.bldg_region_id[b])
        return _ask_building(st, c, b, perm)

    def ask(st, c, perm):
        d = _ask(st, c, perm)
        if perm == building_orders.PERM_PRIVATE_INVESTMENT_FUNDS and not met(st, c, asked["region"], world):
            return SimpleNamespace(allowed=False)
        return d

    building_orders.building_action, building_orders.decide = ask_building, ask
    try:
        core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed)
        st, last = core.state, -1
        deposits = {k: 0.0 for k in ("earth", "earth_fund", "space", "space_fund")}
        orders = {"earth": 0, "space": 0}
        start_level = int(st.bldg_level.sum())
        ids = list(range(st.country_id.shape[0]))
        for _ in range(weeks):
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
            core.apply_pending_commands()  # step_week would do it first: same order, and the new orders can be read
            for q in st.construction_queue:
                if q["queue_id"] > last:
                    last = q["queue_id"]
                    where = "earth" if int(st.region_layer[q["region_id"]]) == LAYER_EARTH else "space"
                    orders[where] += 1
                    deposits[where] += q["escrow_cash"]
                    deposits[where + "_fund"] += q["funded_investment_pool"]
            core.step_week()
        return {"scenario": scenario, "seed": seed, "world": world, "hash": st.compute_state_hash(), "orders": orders,
                "deposits": deposits, "levels_built": int(st.bldg_level.sum()) - start_level,
                "treasury": float(st.country_treasury.sum()), "pool": float(st.country_investment_pool.sum()),
                "pop": int(st.pop_size.sum()), "rlv": int((st.country_tech_owned[:, RLV_TECH_IDX] != 0).sum())}
    finally:
        building_orders.building_action, building_orders.decide = _ask_building, _ask


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenarios", nargs="+", default=["scenario_1836", "scenario_1957"])
    ap.add_argument("--seeds", nargs="+", type=int, default=[42, 777, 1000])
    ap.add_argument("--weeks", type=int, default=260)
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args()
    jobs = [(s, seed, a.weeks, w) for s in a.scenarios for seed in a.seeds for w in WORLDS]
    print("시나리오 시드 세계 | 지구 건설 수 (보증금, 기금 몫) | 우주 건설 수 (보증금, 기금 몫) | 늘어난 시설 단계 | 국고 합 | 기금 합 | "
          "인구 | 재사용 발사체 보유국 | 지금과 같은 결과")
    now = {}
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        for r in pool.map(run, jobs):
            d, o = r["deposits"], r["orders"]
            if r["world"] == "now":
                now[r["scenario"], r["seed"]] = r["hash"]
            print(f"{r['scenario'][9:]} {r['seed']} {r['world']} | {o['earth']} ({d['earth']:,.0f}, {d['earth_fund']:,.0f}) | "
                  f"{o['space']} ({d['space']:,.0f}, {d['space_fund']:,.0f}) | {r['levels_built']} | {r['treasury']:,.0f} | "
                  f"{r['pool']:,.0f} | {r['pop']:,} | {r['rlv']} | "
                  f"{'예' if r['hash'] == now[r['scenario'], r['seed']] else '아니오'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
