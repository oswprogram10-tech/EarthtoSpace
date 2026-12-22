"""Power rules ON (game.economy.power_rules): a base short of power says so at the week's end: on the screen, to the AI
and in the independence rule. OFF keeps the old row (last test).

Before: stage 4 replaced the region's electricity demand (165 for Arcadia's facilities) with the residents' household
order (about 2), so a reactor giving a third of what the base needs left "supply 126, demand 2, no shortage"."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import game.core.engine as engine
from game.ai.layers import _diagnose_space_colony, _is_space_node_in_crisis
from game.core.constants import GOOD_ID_BY_CODE, LOCAL_ELECTRICITY, LOCAL_GOOD_OFFSET, STOCKPILE_OFFSET, TIER_POWER
from game.core.state_diff import build_state_diff
from game.politics.independence import _compute_local_self_sufficiency_pct

ROOT = Path(__file__).resolve().parents[1]
FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"]) - STOCKPILE_OFFSET
POWER_GID = LOCAL_GOOD_OFFSET + LOCAL_ELECTRICITY


def _weeks(monkeypatch, fuel_share: float | None, weeks: int = 6, rules: bool = True):
    """Arcadia with only this share of the fuel its reactor orders; the row as stage 2 left it in the last week."""
    stage2, real = engine.stage2_tiered_infrastructure, {}

    def watched(st, *a, **k):
        out = stage2(st, *a, **k)
        real["row"] = st.region_local_goods[:, LOCAL_ELECTRICITY].copy()
        return out

    monkeypatch.setattr(engine, "stage2_tiered_infrastructure", watched)
    core = engine.SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42, m5b_power=rules)
    st = core.state
    r = st.region_code_to_idx["mars_arcadia"]
    b = int(np.flatnonzero((st.bldg_region_id == r) & (st.bldg_tier == TIER_POWER) & (st.bldg_level > 0))[0])
    core.step_week()
    order = float(st.bldg_submitted_in_qty[b].sum())
    for _ in range(weeks):
        if fuel_share is not None:
            st.region_stockpile[r, FUEL] = fuel_share * order
        core.step_week()
    return core, r, real["row"][r]


def _household(st, r) -> float:
    return float(st.pop_order_good_qty[st.pop_region_id == r, POWER_GID].sum())


def test_a_partial_shortage_reaches_the_screen_the_ai_and_the_independence_rule(monkeypatch):
    core, r, (supply, facilities, _price, real_deficit) = _weeks(monkeypatch, 0.35)
    st = core.state
    assert 0.0 < supply < facilities and real_deficit > 0.1  # some power, not enough
    row = st.region_local_goods[r, LOCAL_ELECTRICITY]
    assert _household(st, r) > 0.0
    assert row[1] == pytest.approx(facilities + _household(st, r))
    assert row[3] == pytest.approx((row[1] - supply) / row[1]) and row[3] >= real_deficit

    diff = build_state_diff(core)
    base = next(x for x in diff.regions if x.region_id == r)
    assert base.power.demand == pytest.approx(row[1]) and base.power.deficit_ratio == pytest.approx(row[3])
    assert any(w.region_id == r for w in diff.outliner.life_support_warnings)

    snap = core.create_snapshot()
    assert _is_space_node_in_crisis(snap, r) and _diagnose_space_colony(snap, r)[0]

    people = float(st.pop_size[st.pop_region_id == r].sum())
    short = _compute_local_self_sufficiency_pct(st, r, people)
    st.region_local_goods[r, LOCAL_ELECTRICITY, 1] = _household(st, r)  # what the row used to hold
    assert short < _compute_local_self_sufficiency_pct(st, r, people) - 5.0


def test_a_base_with_enough_power_raises_no_alarm(monkeypatch):
    core, r, (supply, facilities, _price, _deficit) = _weeks(monkeypatch, None)
    st = core.state
    assert supply > facilities + _household(st, r)
    assert st.region_local_goods[r, LOCAL_ELECTRICITY, 3] == 0.0
    assert not any(w.region_id == r for w in build_state_diff(core).outliner.life_support_warnings)


def test_the_demand_does_not_pile_up_and_other_local_goods_keep_the_residents_order(monkeypatch):
    core, r, (_supply, facilities, _price, _deficit) = _weeks(monkeypatch, None, weeks=30)
    st = core.state
    assert st.region_local_goods[r, LOCAL_ELECTRICITY, 1] == pytest.approx(facilities + _household(st, r))
    services = int(GOOD_ID_BY_CODE["local.services"])
    ordered = float(st.pop_order_good_qty[st.pop_region_id == r, services].sum())
    assert ordered > 0.0
    assert st.region_local_goods[r, services - LOCAL_GOOD_OFFSET, 1] == pytest.approx(ordered)


def test_the_inspector_bar_shows_the_shortage(monkeypatch):
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from game.ui.panels.region_inspector import _set_bar

    app = widgets.QApplication.instance() or widgets.QApplication([])
    core, r, _row = _weeks(monkeypatch, 0.35)
    data = next(x for x in build_state_diff(core).regions if x.region_id == r).power
    bar, label = widgets.QProgressBar(), widgets.QLabel()
    _set_bar(bar, label, "전력", data)
    assert bar.objectName() in ("AlertWarn", "AlertDanger") and bar.value() < 100
    assert f"적자 {data.deficit_ratio * 100:.0f}%" in label.text()
    assert app is not None


def test_without_the_rules_the_row_is_the_residents_order_as_before(monkeypatch):
    core, r, (supply, facilities, _price, real_deficit) = _weeks(monkeypatch, 0.35, rules=False)
    st = core.state
    assert not st.m5b_power and supply < facilities and real_deficit > 0.1
    row = st.region_local_goods[r, LOCAL_ELECTRICITY]
    assert row[1] == pytest.approx(_household(st, r)) and row[3] == 0.0
