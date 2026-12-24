"""A trade route counts the cargo already flying to a region (docs/cargo_table_full_r1_report.md, option A).

Before, a route saw only the empty room of the destination's store and sent the same missing modules again every week while they
waited for a launch window. Food, ice, propellants and nuclear fuel keep the old rule on purpose.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

import game.core.engine as E
from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_IN_TRANSIT, ROUTE_IGNORES_IN_FLIGHT_GOODS, STOCKPILE_OFFSET, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START
from game.economy.logistics import build_region_supply_lead_weeks
from game.economy.orders import route_supply_position, stage3_aggregate_orders

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
COUNTED = [g for g in range(STRATEGIC_MARKET_START, STRATEGIC_MARKET_END) if g not in ROUTE_IGNORES_IN_FLIGHT_GOODS]


def _position(st):
    return route_supply_position(
        st.region_id.shape[0], st.bldg_id.shape[0], st.bldg_region_id, st.bldg_in_good_ids, st.bldg_submitted_in_qty,
        st.region_has_atmosphere, st.region_stockpile_max, build_region_supply_lead_weeks(st), st.edge_from_region, st.edge_to_region,
        st.edge_synodic_weeks, st.edge_capacity_max, st.escrow_status, st.escrow_dest_region, st.escrow_good_id, st.escrow_qty)


def test_the_limit_is_the_level_the_regions_own_reorder_fills_up_to():
    core = E.SimulationCore.load_scenario(SCENARIO, seed=777)
    for _ in range(20):
        core.step_week()
    st = core.state
    ceres = st.region_idx_to_code.index("asteroid_ceres")
    for cut_off in (False, True):
        if cut_off:  # Ceres after an independence: a market of its own, so no Earth port supplies it
            st.region_owner_country_id[ceres] = st.country_id.shape[0]
            st.region_market_id[ceres] = st.market_id.shape[0]
            assert build_region_supply_lead_weeks(st)[ceres] == 0.0
        st.region_stockpile[:] = 0.0
        st.escrow_status[st.escrow_status == ESCROW_IN_TRANSIT] = 1
        stage3_aggregate_orders(st)
        limit, flying = _position(st)
        assert not flying.any()
        used = 0
        for r in np.flatnonzero(st.region_has_atmosphere == 0):
            for g in range(STRATEGIC_MARKET_START, STRATEGIC_MARKET_END):
                s = g - STOCKPILE_OFFSET
                if st.region_stockpile_max[r, s] > 0.0:
                    assert limit[r, s] >= st.region_stockpile_max[r, s]
                    assert np.isclose(limit[r, s], st.region_reorder_req[r, s]), (st.region_idx_to_code[int(r)], g)
                    used += limit[r, s] > st.region_stockpile_max[r, s]
        assert used, "setup: some far base must order more than its store holds"


def test_no_route_sends_modules_beyond_the_limit_and_ice_keeps_the_old_rule(monkeypatch):
    core = E.SimulationCore.load_scenario(SCENARIO, seed=777)
    core.set_player_country(4)
    st, real = core.state, E.stage4_clear_markets_and_trade
    sent = {"counted": 0, "ice over the store": 0}

    def stage4(state, *a, **k):
        first = int(state.escrow_next_cargo_id)
        out = real(state, *a, **k)
        limit, flying = _position(state)
        for i in np.flatnonzero((state.escrow_status == ESCROW_IN_TRANSIT) & (state.escrow_cargo_id >= first)):
            o, d, g = int(state.escrow_origin_region[i]), int(state.escrow_dest_region[i]), int(state.escrow_good_id[i])
            if state.region_market_id[o] == state.region_market_id[d] or g < STRATEGIC_MARKET_START:
                continue  # a reorder within one market, or a civil good
            s = g - STOCKPILE_OFFSET
            held = state.region_stockpile[d, s] + flying[d, s]
            if g in COUNTED:
                assert held <= limit[d, s] + 1e-6, f"week {state.current_week}: good {g} to {state.region_idx_to_code[d]}: {held} > {limit[d, s]}"
                sent["counted"] += 1
            elif g == 49 and held > limit[d, s] + 1e-6:
                sent["ice over the store"] += 1
        return out

    monkeypatch.setattr(E, "stage4_clear_markets_and_trade", stage4)
    others = [c for c in range(st.country_id.shape[0]) if c != 4]
    for _ in range(250):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), others))
        core.step_week()
    assert sent["counted"] > 100, "setup: routes must really carry the counted goods"
    assert sent["ice over the store"] > 0, "ice routes are not limited by what is in flight"
