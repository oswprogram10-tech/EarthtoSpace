"""ETS-M4-POWER-OUTAGE-CAUSE-R1: the region panel says why a space base's support plant ran short: no cash after wages, an
empty store, or neither. It only reads the finished week."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.core.constants import GOOD_ID_BY_CODE, STOCKPILE_OFFSET, TIER_LIFE_SUPPORT, TIER_POWER
from game.core.engine import SimulationCore
from game.core.plant_cause import base_lines
from game.core.state_diff import build_state_diff

ROOT = Path(__file__).resolve().parents[1]
FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"])
ICE = int(GOOD_ID_BY_CODE["goods.water_ice"])


def _bennu(weeks: int = 3):
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    core.set_player_country(0)
    for _ in range(weeks):
        core.step_week()
    st = core.state
    r = int(st.region_code_to_idx["neo_bennu"])
    reactor = next(b for b in range(st.bldg_id.shape[0]) if st.bldg_region_id[b] == r and st.bldg_tier[b] == TIER_POWER)
    return core, st, r, reactor


def _ice_plant(st, r: int) -> int:
    return next(b for b in range(st.bldg_id.shape[0])
                if st.bldg_region_id[b] == r and st.bldg_tier[b] == TIER_LIFE_SUPPORT and ICE in st.bldg_in_good_ids[b])


def _own_diff(core, r: int):
    """The screen data of the country that owns base r (PR #43 hides another country's unexplored site)."""
    return build_state_diff(core, player_country_id=int(core.state.region_owner_country_id[r]))


def _line(st, r: int, b: int) -> str:
    return next((x for x in base_lines(st, r) if x.startswith(st.bldg_display_names[b] + ":")), "")


def test_nothing_is_said_when_every_plant_ran():
    core, st, r, _ = _bennu()
    st.bldg_min_input_ratio[st.bldg_region_id == r] = 1.0
    assert base_lines(st, r) == ()
    assert all(x.support_causes == () for x in build_state_diff(core).regions if not x.is_space)


def test_no_cash_beside_a_full_fuel_store():
    core, st, r, b = _bennu()
    st.bldg_cash_reserve[b] = 1.0
    fuel = float(st.region_stockpile[r, FUEL - STOCKPILE_OFFSET])
    core.step_week()
    line = _line(st, r, b)
    assert fuel > 100.0 and st.bldg_submitted_in_qty[b].sum() == 0.0
    assert "투입 0%" in line and "살 돈이 없어 주문하지 못함" in line and "핵연료 주말 비축" in line and "주말 시설 현금" in line
    assert line in next(x for x in _own_diff(core, r).regions if x.region_id == r).support_causes


def test_another_countrys_unexplored_base_keeps_its_secret():
    core, st, r, b = _bennu()
    st.bldg_cash_reserve[b] = 1.0
    core.step_week()
    assert base_lines(st, r)
    row = next(x for x in build_state_diff(core, player_country_id=0).regions if x.region_id == r)
    assert row.hidden and row.support_causes == ()
    st.region_explored[r] = 1
    row = next(x for x in build_state_diff(core, player_country_id=0).regions if x.region_id == r)
    assert not row.hidden and row.support_causes == base_lines(st, r)


def test_cash_for_part_of_the_order_only():
    core, st, r, b = _bennu()
    wages = float(st.bldg_employed_by_prof[b].sum()) * float(st.bldg_wage_rate[b])
    st.bldg_cash_reserve[b] = wages + 0.4 * float((st.bldg_submitted_in_qty[b, :1] * st.market_prev_price[st.region_market_id[r], FUEL]).sum())
    core.step_week()
    assert 0.0 < st.bldg_min_input_ratio[b] < 0.95 and "적게 주문" in _line(st, r, b)


def test_an_empty_store_with_plenty_of_cash():
    core, st, r, reactor = _bennu()
    b = _ice_plant(st, r)
    # Bennu's own drill rests: what it digs this week would be in the store at the week's end, and the record could no
    # longer tell that the store was empty when the plant bought.
    st.bldg_throttle[(st.bldg_region_id == r) & (st.bldg_out_good_ids == ICE).any(axis=1)] = 0.0
    st.region_stockpile[r, ICE - STOCKPILE_OFFSET] = 0.0
    core.step_week()
    line = _line(st, r, b)
    assert st.bldg_cash_reserve[b] > 10.0 * st.bldg_expected_wages[b]
    assert "창고 재고가 주문보다 적었음" in line and "주말 비축 0" in line and "살 돈" not in line
    assert _line(st, r, reactor) == ""  # the reactor beside it is fine


def test_a_bankrupt_and_an_unstaffed_plant():
    _core, st, r, b = _bennu()
    st.bldg_is_bankrupt[b] = 1
    assert "파산으로 멈춤" in _line(st, r, b)
    st.bldg_is_bankrupt[b] = 0
    st.bldg_employment_ratio[b] = 0.0
    assert "일하는 사람이 없어 멈춤" in _line(st, r, b)


def test_reading_changes_nothing():
    core, st, r, b = _bennu()
    st.bldg_cash_reserve[b] = 1.0
    core.step_week()
    before = core.get_state_hash()
    arrays = {k: v.copy() for k, v in vars(st).items() if isinstance(v, np.ndarray)} if hasattr(st, "__dict__") else {}
    assert base_lines(st, r) and build_state_diff(core)
    assert core.get_state_hash() == before and all(np.array_equal(getattr(st, k), v, equal_nan=v.dtype.kind == "f") for k, v in arrays.items())


def test_the_panel_shows_the_lines(monkeypatch):
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = widgets.QApplication.instance() or widgets.QApplication([])
    core, st, r, b = _bennu()
    st.bldg_cash_reserve[b] = 1.0
    core.step_week()
    panel = RegionInspectorPanel()
    panel.update_state(_own_diff(core, r))
    panel.set_selected_region(r)
    assert "살 돈이 없어 주문하지 못함" in panel._overview_lbl.text()
    assert app is not None
