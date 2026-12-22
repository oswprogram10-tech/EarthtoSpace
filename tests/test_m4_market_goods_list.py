"""ETS-M4-MARKET-BUILD-STATUS-UI-R1: the market screen lists every good the game's buildings make or use (1836 coal was missing)."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from game.core.constants import (
    GOOD_BASE_PRICES,
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    GOOD_ID_BY_CODE,
    M2_CORE_GOOD_CODES,
    M2_CORE_GOOD_IDS,
)
from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff, market_good_ids

ROOT = Path(__file__).resolve().parents[1]
CONSUMER = ["goods.meat", "goods.clothes", "goods.furniture", "goods.liquor", "goods.pharmaceuticals"]
EXTRA = {
    "scenario_1836": ["goods.meat", "goods.coal", "goods.tools", "goods.clothes", "goods.furniture", "goods.liquor",
                      "goods.pharmaceuticals"],
    "scenario_1957": CONSUMER,
    "scenario_2035": CONSUMER,
}


@pytest.mark.parametrize("scenario", sorted(EXTRA))
def test_every_traded_good_is_listed_with_its_real_orders(scenario):
    core = SimulationCore.load_scenario(str(ROOT / "data" / f"{scenario}.json"), seed=42)
    st = core.state
    before = core.get_state_hash()
    goods = build_state_diff(core, player_country_id=0).markets.goods
    assert core.get_state_hash() == before
    assert [g.code for g in goods] == [*M2_CORE_GOOD_CODES, *EXTRA[scenario]]
    for _ in range(3):
        core.step_week()
    diff = build_state_diff(core, player_country_id=0)
    listed = {g.good_id: g for g in diff.markets.goods}
    assert [*listed] == [g.good_id for g in goods]  # same list every week
    assert set(np.flatnonzero((st.market_sell_orders[:, :] > 1e-6).any(axis=0)).tolist()) & set(range(57)) <= set(listed)
    for gid, g in listed.items():
        assert g.base_price == pytest.approx(float(st.market_base_price[0, gid]))
        assert g.buy_orders == pytest.approx(float(st.market_buy_orders[0, gid]))
        assert g.sell_orders == pytest.approx(float(st.market_sell_orders[0, gid]))
        assert re.search("[가-힣]", g.name)
    if scenario == "scenario_1836":
        coal = listed[GOOD_ID_BY_CODE["goods.coal"]]
        assert coal.name == "석탄" and coal.sell_orders > 0.0 and coal.buy_orders > 0.0


def test_added_names_and_prices_are_the_master_design_rows():
    text = (ROOT / "docs" / "design" / "master_design_v4.1.md").read_text(encoding="utf-8")
    rows = {m[1].replace("\\", ""): (m[0].strip(), float(m[2])) for m in
            re.findall(r"^\|(?:[^|\n]*\|)?\s*([^|\n(]+?)\s*\((goods\.[a-z0-9\\_]+)\)\s*\|\s*(\d+)\s*\|", text, re.M)}
    added = [c for c in GOOD_DISPLAY_NAMES if c not in M2_CORE_GOOD_CODES]
    assert set(EXTRA["scenario_1836"]) <= set(added)
    for code in added:
        assert rows[code] == (GOOD_DISPLAY_NAMES[code], float(GOOD_BASE_PRICES[GOOD_ID_BY_CODE[code]])), code


def test_market_panel_list_follows_a_loaded_game():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.market_logistics_panel import MarketLogisticsPanel

    app = QApplication.instance() or QApplication([])
    panel = MarketLogisticsPanel()
    for scenario in ("scenario_1836", "scenario_2035", "scenario_1836"):
        core = SimulationCore.load_scenario(str(ROOT / "data" / f"{scenario}.json"), seed=42)
        panel.update_state(build_state_diff(core, player_country_id=0))
        want = [GOOD_ID_BY_CODE[c] for c in (*M2_CORE_GOOD_CODES, *EXTRA[scenario])]
        combo = panel._good_combo
        assert [combo.itemData(i) for i in range(combo.count())] == want == list(market_good_ids(core.state))
        assert panel._goods_table.rowCount() == len(want)
        assert panel._tabs.tabText(panel._goods_tab) == f"시장 가격 ({len(want)}종)"
        names = [panel._goods_table.item(r, 0).text() for r in range(len(want))]
        assert ("석탄" in names) == (scenario == "scenario_1836")
        assert names == [combo.itemText(i) for i in range(combo.count())]
    # same number of goods but another list: still replaced
    other = build_state_diff(core, player_country_id=0)
    combo.removeItem(combo.count() - 1)
    combo.addItem("다른 재화", int(M2_CORE_GOOD_IDS[0]))
    panel.update_state(other)
    assert [combo.itemData(i) for i in range(combo.count())] == want
    assert GOOD_CODE_BY_ID[want[-1]] == EXTRA["scenario_1836"][-1]
    panel.deleteLater()
    app.processEvents()
