"""ETS-M4-EARTH-REORDER-SOURCE-KEEP-R1: filling one Earth region never makes the region that gave order it back.

Before, an Earth region gave other regions everything above 20 % of its store but reorders below 25 %. So whoever gave
ordered again the week after and drew the same stock back: from week 52 of the 1836 game some 200,000 grain (over 20
weeks of Prussia's need) went round between nine Prussian regions while their people went short.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.core.constants import ESCROW_IN_TRANSIT, GOOD_ID_BY_CODE, STOCKPILE_OFFSET, STRATEGIC_MARKET_END, \
    STRATEGIC_MARKET_START
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.economy.orders import EARTH_REORDER_SHARE

DATA = Path(__file__).resolve().parents[1] / "data"
GRAIN = GOOD_ID_BY_CODE["goods.grain"]
SP = GRAIN - STOCKPILE_OFFSET


def _core(name="scenario_1836"):
    return SimulationCore.load_scenario(str(DATA / f"{name}.json"), seed=42)


def _prussia(st):
    return np.nonzero(st.region_owner_country_id == st.country_code_to_idx["PRU"])[0]


def _new_domestic_cargo(st, known: set[int]):
    """(origin, good) of the strategic cargo sent this week between two Earth regions of one country."""
    out = []
    for i in np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0]:
        cid, g = int(st.escrow_cargo_id[i]), int(st.escrow_good_id[i])
        o, d = int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i])
        if cid in known or not STRATEGIC_MARKET_START <= g < STRATEGIC_MARKET_END:
            continue
        known.add(cid)
        if st.region_has_atmosphere[o] and st.region_has_atmosphere[d] \
                and st.region_owner_country_id[o] == st.region_owner_country_id[d]:
            out.append((o, g))
    return out


def test_no_earth_region_is_drawn_below_its_own_reorder_point():
    core = _core()
    st, known, sent = core.state, set(), 0
    for _ in range(60):
        core.step_week()
        for o, g in _new_domestic_cargo(st, known):
            sent += 1
            sp = g - STOCKPILE_OFFSET
            assert st.region_stockpile[o, sp] >= EARTH_REORDER_SHARE * st.region_stockpile_max[o, sp] - 1e-6
    assert sent > 20  # the ordinary reorder still works


def test_prussian_people_do_not_go_short_beside_grain_that_goes_round():
    core = _core()
    st, home = core.state, _prussia(core.state)
    moving = 0.0
    for w in range(156):
        core.step_week()
        pops = np.nonzero(np.isin(st.pop_region_id, home) & (st.pop_size > 0))[0]
        need, got = st.pop_order_good_qty[pops, GRAIN], st.pop_alloc_good_qty[pops, GRAIN]
        if w >= 52:
            for r in home:  # every region, not the total
                here = st.pop_region_id[pops] == r
                assert got[here].sum() == pytest.approx(need[here].sum(), rel=1e-6), (w, st.region_idx_to_code[r])
            m = (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id == GRAIN) \
                & np.isin(st.escrow_dest_region, home) & np.isin(st.escrow_origin_region, home)
            moving = max(moving, float(st.escrow_qty[m].sum()) / float(st.region_stockpile[home, SP].sum()))
    assert moving < 1.0  # before: more on the road than in the stores


def test_supply_to_space_keeps_the_rule_it_had():
    """A colony may still take Earth stock down to 20 %: only cargo between Earth regions stops at the reorder point."""
    core = _core("scenario_2035")
    st = core.state
    earth = np.nonzero(st.region_has_atmosphere)[0]
    known, below = set(), 0
    for _ in range(40):
        st.region_stockpile[earth] = np.minimum(st.region_stockpile[earth], 0.24 * st.region_stockpile_max[earth])
        core.step_week()
        for i in np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0]:
            cid, g = int(st.escrow_cargo_id[i]), int(st.escrow_good_id[i])
            o, d = int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i])
            if cid in known:
                continue
            known.add(cid)
            if STRATEGIC_MARKET_START <= g < STRATEGIC_MARKET_END and st.region_has_atmosphere[o]:
                assert not st.region_has_atmosphere[d] or st.region_owner_country_id[o] != st.region_owner_country_id[d]
                below += not st.region_has_atmosphere[d]
    assert below > 0


def test_money_is_conserved_and_a_save_goes_on_the_same(tmp_path):
    core = _core()
    st = core.state
    for _ in range(12):
        before = core.get_total_system_money()
        core.step_week()
        change = core.get_total_system_money() - before - (st.tick_money_minted - st.tick_money_burned)
        assert abs(change) < 1e-9 * before
    again = load_simulation(save_simulation(core, tmp_path / "a.sav"))
    for _ in range(8):
        core.step_week()
        again.step_week()
    assert core.get_state_hash() == again.get_state_hash()
