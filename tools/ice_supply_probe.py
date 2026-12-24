"""Where does the ice of a long game go? One run, week by week and building by building. Measures only: no rule is changed.

    .venv\\Scripts\\python tools/ice_supply_probe.py --mode I+G --seed 777 --player 0 --jitter 1 --weeks 9000 --out run.npz

Same options and columns as tools/ice_r2_probe.py, and besides for every building what decides its output in stage 5 (level,
staffing, efficiency, share of its inputs received, throttle, bankrupt, method), the ice it made, wages, revenue and input cost;
for every region the ice that found its own store full, people per profession and supply, demand and shortfall of each local good.

--what-if takes diagnoses made in memory, any of P,M,C,T,W,V,O. The game itself refuses P beside --mode and has no such thing as the
others, and none of these runs can be saved as a game. They show cause and effect; none is a proposed rule:
  P  the opt-in power rules (game.economy.power_rules) run beside the ice experiment
  M  the two moon bases are given 1,000 MW: what if their electricity never ran short?
  C  the AI's own stop at level 4 for an ice mine (game.ai.layers, L2) does not apply; every other condition does
  T  the AI does not halve the ice mine of a base in crisis (game.ai.layers, L1); the rest of its industry it still halves
  W  a space base's life-support plant sets the money for its ice aside before the money for its wages, not after
  V  the same for every plant a space base lives on: reactor and radiator (tiers up to POWER) as well as life support
  O  a tank below 20% is a crisis for the AI only while somebody really lacks oxygen or water: the tanks hold 40,000 and refill
     every week, so a healthy base of over 32,000 people is "below 20%" for good
"""

from __future__ import annotations

import inspect
import sys

import numpy as np

import ice_r2_probe as R
from game.ai import controller, layers
from game.core.constants import GOOD_ID_BY_CODE, TIER_LIFE_SUPPORT
from game.economy import power_rules

ICE = GOOD_ID_BY_CODE["goods.water_ice"]
S_ICE = ICE - R.G0
SOURCES: dict[str, str] = {}  # AI functions as already rewritten here


class Probe(R.Probe):
    def __init__(self, st) -> None:
        super().__init__(st)
        self.real5 = R.P.E.stage5_finalize_production
        R.P.E.stage5_finalize_production = self.stage5

    def stage5(self, st):
        run = (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0) & (st.bldg_throttle > 1e-6)
        scale = np.where(run, st.bldg_level * st.bldg_employment_ratio.astype(float) * st.bldg_efficiency.astype(float), 0.0)
        before, made0 = st.region_stockpile[:, S_ICE].copy(), float(st.tick_goods_produced[ICE])
        self.real5(st)
        slot = st.bldg_out_good_ids == ICE
        made = (np.where(slot, st.bldg_out_qty_per_lvl, 0.0).sum(1)) * scale * st.bldg_min_input_ratio.astype(float)
        assert abs(made.sum() - (float(st.tick_goods_produced[ICE]) - made0)) < 0.01, "the recomputed ice output is not the engine's"
        by_region = np.zeros(st.region_id.shape[0])
        np.add.at(by_region, st.bldg_region_id, made)
        self.put("ice_made", made)
        self.put("ice_full_store", by_region - (st.region_stockpile[:, S_ICE] - before))
        for name in ("employment_ratio", "efficiency", "min_input_ratio", "throttle", "is_bankrupt"):
            self.put(name, getattr(st, "bldg_" + name).astype(np.float32))
        self.put("method", st.bldg_active_pms[:, 0].astype(np.int8))

    def after(self, st) -> None:
        super().after(st)
        self.put("b_wages", st.bldg_wages_paid.astype(np.float32))
        self.put("b_revenue", st.bldg_revenue.astype(np.float32))
        self.put("b_input_cost", st.bldg_input_cost.astype(np.float32))
        self.put("b_cash", st.bldg_cash_reserve.astype(np.float32))
        self.put("ice_price", st.market_current_price[st.region_market_id, ICE].astype(np.float32))
        self.put("local_goods", st.region_local_goods[:, :, [0, 1, 3]].astype(np.float32))  # supply, demand, shortfall
        self.put("fiscal_avg", st.country_fiscal_balance_avg[:6].astype(np.float32))
        prof = np.zeros((st.region_id.shape[0], int(st.pop_profession.max()) + 1), dtype=np.float32)
        np.add.at(prof, (st.pop_region_id, st.pop_profession), st.pop_size.astype(np.float32))
        self.put("professions", prof)
        ice = np.where(st.bldg_in_good_ids == ICE, st.bldg_submitted_in_qty, 0.0).sum(1)
        self.put("ice_asked", ice.astype(np.float32))


def rewrite(name: str, old: str, new: str) -> None:
    """Replace one line of an AI function for this process only."""
    source = SOURCES.get(name) or inspect.getsource(getattr(layers, name))
    assert source.count(old) == 1, f"{name} no longer has the line this diagnosis is about"
    SOURCES[name] = source.replace(old, new)
    exec(compile(SOURCES[name], f"<what-if {name}>", "exec"), layers.__dict__)
    if hasattr(controller, name):
        setattr(controller, name, getattr(layers, name))


def what_if(st, names: list[str]) -> None:
    if "C" in names:
        rewrite("evaluate_l2_economy", "(space_nf_ratio < 0.45 or int(snapshot.bldg_level[b]) >= 4)", "space_nf_ratio < 0.45")
    if "O" in names:
        for tank in ("o2", "h2o"):
            rewrite("_diagnose_space_colony", f") / {tank}_cap) < 0.20", f") / {tank}_cap) < 0.20 and {tank}_def > 0.0")
        rewrite("_is_space_node_in_crisis", "if sp_idx >= 0:", "if sp_idx >= 0 and sp_idx < 10:")
    if "W" in names or "V" in names:
        real = R.P.E.stage3_aggregate_orders

        def stage3(state):
            """The engine's own stage 3 with the wages of these plants left out of what it keeps back; the wages due do not change."""
            own = (state.bldg_tier <= TIER_LIFE_SUPPORT) & (state.region_has_atmosphere[state.bldg_region_id] == 0)
            if "V" not in names:
                own &= (state.bldg_tier == TIER_LIFE_SUPPORT) & (state.bldg_in_good_ids == ICE).any(1)
            rate = state.bldg_wage_rate.copy()
            state.bldg_wage_rate[own] = 0.0
            real(state)
            state.bldg_wage_rate[:] = rate
            state.bldg_expected_wages[own] = state.bldg_employed_by_prof[own].sum(1) * rate[own].astype(float)

        R.P.E.stage3_aggregate_orders = stage3
    if "T" in names:
        rewrite("evaluate_l1_emergency", "if int(snapshot.bldg_tier[b]) == TIER_INDUSTRY and float(snapshot.bldg_throttle[b]) > 0.55:",
                "if int(snapshot.bldg_tier[b]) == TIER_INDUSTRY and float(snapshot.bldg_throttle[b]) > 0.55 "
                "and canonical_building_key(snapshot.bldg_keys[b]) != 'building.space_isru_plant':")
    if "P" in names:
        power_rules.enable(st)
    if "M" in names:
        for code in ("luna_shackleton", "luna_tranquillitatis"):
            st.region_power_override[st.region_code_to_idx[code]] = 1000.0


if __name__ == "__main__":
    asked: list[str] = []
    if "--what-if" in sys.argv:
        at = sys.argv.index("--what-if")
        asked = sys.argv[at + 1].split(",")
        del sys.argv[at:at + 2]
        if not set(asked) <= set("PMCTWVO"):
            raise SystemExit(f"--what-if takes P, M, C, T, W, V and O, not {asked}")

    class Asked(Probe):
        def __init__(self, st) -> None:
            what_if(st, asked)
            super().__init__(st)

    R.Probe = Asked
    raise SystemExit(R.main())
