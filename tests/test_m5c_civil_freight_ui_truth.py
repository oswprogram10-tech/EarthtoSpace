"""ETS-M5-C-CIVIL-FREIGHT-UI-R1: the logistics screen says what its freight numbers are.

Independent Windows review of main #57: four existing technology flags (none, nuclear thermal 9, the MPD proxy 13, D-T
fusion 16) changed only the displayed "실효 할증", while the freight actually paid (the cargo ledger) and every game array
were identical, and the technology descriptions already say actual freight reduction is not implemented. So the screen is
corrected in words only:

  "실효 할증"          -> "추진 단계 참고 지수"  (a reference index of the screen, not a charge)
  "활성 추진 기술"     -> "추진 기술 단계 · 실제 운임 미반영"
  route table "운송비" -> "대표 경로 예상 단가"  (an estimate per unit, not the actual total)

Civil freight only. These tests pin (1) the four conditions: the shown reference index changes with the stage while the
actual ledger and all arrays do not, before and after a save/reload; (2) the labels, their tooltips and that no label
claims a discount or a payment; (3) that no value shown was changed (the shown cells equal the state's own numbers).
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import numpy as np
import pytest

from game.core.commands import OpenTradeRouteCommand
from game.core.constants import GOOD_ID_BY_CODE
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.economy.logistics import PROPULSION_TIERS

ROOT = Path(__file__).resolve().parents[1]
S2035 = ROOT / "data" / "scenario_2035.json"
ICE = GOOD_ID_BY_CODE["goods.water_ice"]
USA, CHI = 0, 1
# the four conditions: the technology index set for the player (None = no propulsion technology), and the tier it gives
CONDITIONS = {"none": (None, 0), "nuclear_thermal": (9, 1), "mpd_proxy": (13, 2), "dt_fusion": (16, 3)}
WEEKS = 12


def _run(flag, weeks: int = WEEKS) -> SimulationCore:
    """2035, seed 42: the player (USA) imports Chinese ice through an opened trade route, as in the review."""
    core = SimulationCore.load_scenario(S2035, seed=42)
    st = core.state
    if flag is not None:
        st.country_tech_owned[USA, flag] = 1
    owners = st.market_owner_country_id.tolist()
    core.enqueue_commands(
        [OpenTradeRouteCommand(country_id=USA, source_market=owners.index(CHI), target_market=owners.index(USA), good_id=ICE, is_import=True)]
    )
    for _ in range(weeks):
        core.step_week()
    return core


@pytest.fixture(scope="module")
def cores() -> dict[str, SimulationCore]:
    return {name: _run(flag) for name, (flag, _tier) in CONDITIONS.items()}


def _arrays(st) -> dict[str, np.ndarray]:
    return {f.name: getattr(st, f.name) for f in dataclasses.fields(st) if isinstance(getattr(st, f.name), np.ndarray)}


def _ledger(st) -> list[tuple]:
    """The actual cargo ledger rows (what is shipped, where, for how much), in row order."""
    rows = np.flatnonzero(st.escrow_status != -1)
    return [
        (int(st.escrow_cargo_id[i]), int(st.escrow_good_id[i]), float(st.escrow_qty[i]).hex(), float(st.escrow_amount_money[i]).hex(),
         int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]), int(st.escrow_status[i]), int(st.escrow_eta_week[i]))
        for i in rows
    ]


# ------------------------------------------------------------------------------- (1) the four conditions
def test_each_condition_gives_its_own_propulsion_stage(cores):
    for name, (_flag, tier) in CONDITIONS.items():
        d = build_state_diff(cores[name], player_country_id=USA)
        assert d.markets.propulsion_tier == PROPULSION_TIERS[tier][0], name
    assert len({build_state_diff(c, player_country_id=USA).markets.propulsion_tier for c in cores.values()}) == 4


def test_the_actual_ledger_and_every_game_array_are_identical_in_all_four_conditions(cores):
    base = cores["none"].state
    assert len(_ledger(base)) > 100 and int(base.route_active.sum()) > 0  # a real ledger with real freight rows
    for name, core in cores.items():
        st = core.state
        assert _ledger(st) == _ledger(base), name
        for key, arr in _arrays(st).items():
            if key == "country_tech_owned":  # the only thing the four conditions set
                continue
            assert np.array_equal(arr, _arrays(base)[key]), (name, key)
        assert st.total_system_money() == base.total_system_money(), name
        assert float(st.country_treasury[USA]) == float(base.country_treasury[USA]), name
        assert float(st.country_treasury[CHI]) == float(base.country_treasury[CHI]), name


def test_only_the_shown_reference_index_changes_with_the_stage(cores):
    shown = {}
    for name, core in cores.items():
        d = build_state_diff(core, player_country_id=USA)
        shown[name] = ([e.effective_surcharge for e in d.markets.edges], [w.effective_surcharge for w in d.markets.windows])
    order = ["none", "nuclear_thermal", "mpd_proxy", "dt_fusion"]
    pos = [i for i, v in enumerate(shown["none"][0]) if v > 1e-9]
    assert pos, "an edge with a delta-v exists"
    for i in pos:  # the reference index falls with each stage ...
        vals = [shown[n][0][i] for n in order]
        assert vals[0] > vals[1] > vals[2] > vals[3], vals
    # ... while nothing paid does (previous test): the screen's number is not the charge
    assert shown["none"] != shown["dt_fusion"]


def test_a_save_and_reload_keeps_the_ledger_arrays_and_the_screen_data_in_every_condition(cores, tmp_path):
    for name, core in cores.items():
        path = tmp_path / f"{name}.sgs"
        save_simulation(core, str(path))
        loaded = load_simulation(str(path))
        assert _ledger(loaded.state) == _ledger(core.state), name
        for key, arr in _arrays(loaded.state).items():
            assert np.array_equal(arr, _arrays(core.state)[key]), (name, key)
        d0, d1 = build_state_diff(core, player_country_id=USA), build_state_diff(loaded, player_country_id=USA)
        assert d0.markets.propulsion_tier == d1.markets.propulsion_tier
        assert [e.effective_surcharge for e in d0.markets.edges] == [e.effective_surcharge for e in d1.markets.edges]
        assert [r.transport_cost for r in d0.markets.routes] == [r.transport_cost for r in d1.markets.routes]


def test_the_route_estimate_is_not_the_actual_freight_total(cores):
    """The route table's number is the route's own stored per-unit estimate; it is not what a cargo is charged."""
    st = cores["none"].state
    routes = [r for r in build_state_diff(cores["none"], player_country_id=USA).markets.routes if r.good_id == ICE]
    assert routes and all(r.transport_cost == float(st.route_transport_cost[r.route_id]) for r in routes)
    rows = np.flatnonzero((st.escrow_status != -1) & (st.escrow_good_id == ICE))
    assert rows.size
    # a cargo's ledger amount per unit is a different quantity from the route estimate (price + freight + tariffs of that cargo)
    per_unit = {round(float(st.escrow_amount_money[i] / st.escrow_qty[i]), 6) for i in rows if st.escrow_qty[i] > 0}
    est = {round(r.transport_cost, 6) for r in routes}
    assert per_unit and not (per_unit <= est)


# --------------------------------------------------------------------------------------------- (2) the labels
@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _header(table, col) -> tuple[str, str]:
    it = table.horizontalHeaderItem(col)
    return it.text(), it.toolTip()


def _panel(app, core):
    from game.ui.panels.market_logistics_panel import MarketLogisticsPanel

    p = MarketLogisticsPanel()
    p.update_state(build_state_diff(core, player_country_id=USA))
    return p


def test_headers_and_tooltips_say_estimate_and_reference_not_actual(app, cores):
    from game.ui.panels import market_logistics_panel as m

    p = _panel(app, cores["none"])
    edge_h, edge_tip = _header(p._edge_table, 3)
    win_h, win_tip = _header(p._win_table, 4)
    route_h, route_tip = _header(p._route_table, 4)
    assert edge_h == win_h == "추진 단계 참고 지수" and route_h == "대표 경로 예상 단가"
    assert edge_tip == win_tip == m.REF_INDEX_TIP and route_tip == m.ROUTE_UNIT_TIP
    assert "실제로 결제되는 운임에는 쓰이지 않" in edge_tip and "운임 절감은 미구현" in edge_tip
    assert "실제 화물의 결제 운임·총액과는 다를 수 있" in route_tip and "EscrowLedger" in route_tip
    for table in (p._edge_table, p._win_table, p._route_table, p._cargo_table, p._goods_table, p._stk_table):
        for c in range(table.columnCount()):
            assert table.horizontalHeaderItem(c).text() not in ("실효 할증", "운송비"), (c, table.horizontalHeaderItem(c).text())


@pytest.mark.parametrize("name", list(CONDITIONS))
def test_the_stage_label_says_the_actual_freight_is_not_reflected_in_every_condition(app, cores, name):
    p = _panel(app, cores[name])
    tier = PROPULSION_TIERS[CONDITIONS[name][1]][0]
    assert p._prop_tier_lbl.text() == f"추진 기술 단계 · 실제 운임 미반영: {tier}"
    assert "활성 추진 기술" not in p._prop_tier_lbl.text()
    assert "실제 화물 운임·결제액은 바뀌지 않습니다" in p._prop_tier_lbl.toolTip()


def test_no_label_claims_a_discount_or_a_payment(app, cores):
    from game.ui.panels import market_logistics_panel as m

    p = _panel(app, cores["dt_fusion"])
    texts = [m.REF_INDEX_HEADER, m.REF_INDEX_TIP, m.PROP_TIER_PREFIX, m.PROP_TIER_TIP, m.ROUTE_UNIT_HEADER, m.ROUTE_UNIT_TIP, p._prop_tier_lbl.text()]
    for t in texts:
        for bad in ("절감됨", "할인", "깎", "줄어듭니다", "환급", "지급", "청구"):
            assert bad not in t.replace("줄지 않습니다", ""), (bad, t)
    # estimate vs actual: the screen's numbers are called reference / estimate, the ledger is named as the actual
    assert "참고" in m.REF_INDEX_HEADER and "예상" in m.ROUTE_UNIT_HEADER and "EscrowLedger" in m.ROUTE_UNIT_TIP


def test_the_other_languages_are_not_present():
    """There is no English (or other) string table for these labels in the game: nothing else to match. Checked by search."""
    for path in (ROOT / "game", ROOT / "data"):
        for f in path.rglob("*"):
            if f.suffix in (".py", ".json") and f.is_file():
                text = f.read_text(encoding="utf-8", errors="ignore")
                assert "Effective surcharge" not in text and "Active propulsion" not in text, f


# ----------------------------------------------------------------------------------- (3) no value changed
def test_the_shown_cells_are_the_states_own_numbers(app, cores):
    for name, core in cores.items():
        d = build_state_diff(core, player_country_id=USA)
        p = _panel(app, core)
        for row, e in enumerate(d.markets.edges):
            assert p._edge_table.item(row, 3).text() == f"{e.effective_surcharge:.1f}", (name, row)
        for row, w in enumerate(d.markets.windows):
            assert p._win_table.item(row, 4).text() == f"{w.effective_surcharge:.2f}", (name, row)
        for row, r in enumerate(d.markets.routes):
            assert p._route_table.item(row, 4).text() == f"${r.transport_cost:.1f}", (name, row)


def test_the_headers_do_not_change_the_tables_width_and_scroll_policy(app, cores):
    """Wording only: the header modes and scroll policies are the ones the panel always had."""
    from PySide6.QtWidgets import QHeaderView

    p = _panel(app, cores["none"])
    for table in (p._edge_table, p._win_table, p._route_table):
        assert table.horizontalHeader().sectionResizeMode(3) == QHeaderView.ResizeMode.Interactive
    assert p._cargo_table.horizontalHeader().sectionResizeMode(4) == QHeaderView.ResizeMode.ResizeToContents
