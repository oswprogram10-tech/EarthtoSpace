"""ETS-M4-POWER-OUTAGE-CAUSE-R2: the cause line only claims what the finished week proves, and tells this week's
generation (made from last week's inputs) from this week's purchase (used next week).

Windows review of R1, 2035 Arcadia, seed 1000, all AI: P1 a reactor with 5 fuel in its store, 4.5 ordered and money for 1.4
was told "the store is short"; P2 one week after an unpaid order the base was dark and the line was gone."""

from __future__ import annotations

import copy
import html
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401
from test_m5b_power_rules import _core, _reactor, _week  # noqa: E402

from game.core import plant_cause as pc  # noqa: E402
from game.core.constants import GOOD_ID_BY_CODE, LOCAL_ELECTRICITY, STOCKPILE_OFFSET, TIER_LIFE_SUPPORT, TIER_POWER  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402

FUEL = int(GOOD_ID_BY_CODE["goods.nuclear_fuel"])
SP = FUEL - STOCKPILE_OFFSET
STORE = "창고 재고가 주문보다 적었음"
CASH = "창고에는 있었지만 이번 주 구매용으로 잡아 둔 돈이 모자람"
BOTH = "창고 재고도 이번 주 구매용으로 잡아 둔 돈도 모자람"
NEUTRAL = "기록만으로 알 수 없음"


# AI weeks run before the tests' own week (seed 1000), with and without the power rules: a week in which Arcadia's fuel price
# has just moved, so that money, store and price can each be the short one. The review found it after 197 weeks; the even
# staffing of growing colonies (test_bennu_long_staffing.py) moved the prices, so it is looked up again here. The names W197,
# W198 and W199 below stay the review's: this week, the next and the one after.
START_WEEK = {True: 189, False: 163}


@pytest.fixture(scope="module", params=[True, False], ids=["power_rules_on", "power_rules_off"])
def w197(request):
    """The review's own situation after START_WEEK AI weeks. Tests work on copies."""
    core = _core(request.param, seed=1000)
    for _ in range(START_WEEK[request.param]):
        _week(core)
    assert int(core.state.current_week) == START_WEEK[request.param]
    return request.param, core


def _branch(core, *, stock: float | None = None, spare_cash: float | None = None, cash: float | None = None):
    """A copy whose Arcadia reactor starts W198 with this store and this cash (``spare_cash``: beyond the wages)."""
    c = copy.deepcopy(core)
    st = c.state
    r = int(st.region_code_to_idx["mars_arcadia"])
    b = _reactor(st, r)
    if stock is not None:
        st.region_stockpile[r, SP] = stock
    if spare_cash is not None:
        cash = spare_cash + float(st.bldg_employed_by_prof[b].sum()) * float(st.bldg_wage_rate[b])
    if cash is not None:
        st.bldg_cash_reserve[b] = cash
    return c, st, r, b


def _line(st, r: int, b: int) -> str:
    return next((x for x in pc.base_lines(st, r) if x.startswith(st.bldg_display_names[b] + ":")), "")


def _own(core, r: int):
    diff = build_state_diff(core, player_country_id=int(core.state.region_owner_country_id[r]))
    return diff, next(x for x in diff.regions if x.region_id == r)


def _slot(st, b: int) -> int:
    return next(k for k in range(4) if int(st.bldg_in_good_ids[b, k]) == FUEL)


# ------------------------------------------------------------------------------------------------ P1, three ways
def test_p1_money_ran_out_beside_a_store_that_was_never_short(w197):
    on, base = w197
    core, st, r, b = _branch(base, stock=5.0, spare_cash=1620.927)
    _week(core)
    k = _slot(st, b)
    order, got, left = float(st.bldg_submitted_in_qty[b, k]), float(st.bldg_alloc_in_qty[b, k]), float(st.region_stockpile[r, SP])
    assert order == pytest.approx(4.5) and got + left == pytest.approx(5.0) and got < order
    if on:  # the review's order and money, at this run's price
        price = float(st.market_current_price[int(st.region_market_id[r]), FUEL])
        assert (got, left, price) == pytest.approx((1.373667, 3.626333, 1179.999916), abs=1e-5)
        assert left < order  # what fooled R1: the store after the plant took its share
        assert "주문 4.5 중 1.374 받음" in _line(st, r, b) and "주말 비축 3.626" in _line(st, r, b)
    line = _line(st, r, b)
    assert pc.why_short(st, r, b, k) == pc.CASH
    assert CASH in line and STORE not in line and "주말 시설 현금" in line and "다음 주 발전이 줄어듦" in line


def test_p1_same_store_with_the_cash_back(w197):
    on, base = w197
    core, st, r, b = _branch(base, stock=5.0)
    _week(core)
    k = _slot(st, b)
    got = float(st.bldg_alloc_in_qty[b, k])
    if on:  # the plant may use its own cash: the whole order comes and nothing is said
        assert got == pytest.approx(4.5) and float(st.region_stockpile[r, SP]) == pytest.approx(0.5)
        assert pc.base_lines(st, r) == ()
    else:  # without the rules the week's money is capped at an earlier price: rich plant, same true answer
        assert got < 0.95 * 4.5 and float(st.bldg_cash_reserve[b]) > 100_000.0
        assert pc.why_short(st, r, b, k) == pc.CASH and "구매할 때의 돈과 다름" in _line(st, r, b)


def test_p1_a_store_that_really_was_short(w197):
    _on, base = w197
    core, st, r, b = _branch(base, stock=1.575)
    _week(core)
    k = _slot(st, b)
    assert float(st.bldg_alloc_in_qty[b, k]) == pytest.approx(1.575) and float(st.region_stockpile[r, SP]) == pytest.approx(0.0, abs=1e-9)
    line = _line(st, r, b)
    assert pc.why_short(st, r, b, k) == pc.STORE
    assert STORE in line and "주문 4.5 중 1.575 받음" in line and "모자람(시장" not in line


def test_store_and_money_both_short(w197):
    on, base = w197
    core, st, r, b = _branch(base, stock=3.0, spare_cash=1100.0)
    _week(core)
    k = _slot(st, b)
    got, left = float(st.bldg_alloc_in_qty[b, k]), float(st.region_stockpile[r, SP])
    assert float(st.bldg_submitted_in_qty[b, k]) == pytest.approx(4.5) and got + left == pytest.approx(3.0) and left > 0.01
    assert pc.why_short(st, r, b, k) == pc.BOTH and BOTH in _line(st, r, b)


# ------------------------------------------------------------------------------------------------ P2, W198 and W199
def test_p2_the_dark_week_keeps_its_reason_after_the_next_order_succeeded(w197):
    on, base = w197
    core, st, r, b = _branch(base, cash=1.0)
    _week(core)  # W198: nothing ordered, still generating from W197's fuel
    el = st.region_local_goods[r, LOCAL_ELECTRICITY]
    assert float(el[0]) == pytest.approx(360.0) and float(st.bldg_submitted_in_qty[b].sum()) == 0.0
    lines = pc.base_lines(st, r)
    assert len(lines) == 1 and "살 돈이 없어 주문하지 못함" in lines[0] and "다음 주 발전이 줄어듦" in lines[0]
    week_end = float(st.bldg_cash_reserve[b])
    assert week_end > 1000.0  # not the $1 it had when it ordered
    assert f"주말 시설 현금 ${week_end:,.0f}(구매할 때의 돈과 다름)" in lines[0]
    _week(core)  # W199: dark
    el = st.region_local_goods[r, LOCAL_ELECTRICITY]
    assert float(el[0]) == 0.0 and float(el[1]) == pytest.approx(165.0)
    lines = pc.base_lines(st, r)
    assert lines and lines[0].startswith("이번 주 발전 0, 수요 165에 모자람 — 지난주 투입이 0%였기 때문")
    if on:  # this week's order came in full: R1 said nothing here
        assert float(st.bldg_min_input_ratio[b]) >= pc.FULL and len(lines) == 1
        assert "이번 주에는 주문대로 받아 다음 주 발전에 쓰임" in lines[0]
    else:  # the price rose in the same week: next week will be short again, and that is said apart
        assert float(st.bldg_min_input_ratio[b]) < pc.FULL and len(lines) == 2
        assert "주문대로" not in lines[0] and CASH in lines[1]
    assert _own(core, r)[1].support_causes == lines
    _week(core)
    if on:
        assert float(st.region_local_goods[r, LOCAL_ELECTRICITY, 0]) == pytest.approx(360.0) and pc.base_lines(st, r) == ()


def test_partly_fuelled_week_is_read_back_from_the_generation(w197):
    _on, base = w197
    core, st, r, b = _branch(base, stock=1.575)
    _week(core)
    st.region_stockpile[r, SP] = 900.0
    _week(core)
    assert float(st.region_local_goods[r, LOCAL_ELECTRICITY, 0]) == pytest.approx(0.35 * 360.0, rel=1e-4)
    assert "이번 주 발전 126" in pc.base_lines(st, r)[0] and "지난주 투입이 35%였기 때문" in pc.base_lines(st, r)[0]


# ------------------------------------------------------------------------------------------------ R3: last week does not move
def _generation_line(st, r: int) -> str:
    return next((x for x in pc.base_lines(st, r) if x.startswith("이번 주 발전")), "")


@pytest.fixture(scope="module")
def w198_at_35(w197):
    """The review's save: W198 finished with the reactor at 35 % of its fuel (1.575 of 4.5)."""
    core, st, r, b = _branch(w197[1], stock=1.575)
    _week(core)
    assert float(st.bldg_min_input_ratio[b]) == pytest.approx(0.35, abs=1e-6)
    st.region_stockpile[r, SP] = 900.0
    return core, float(st.market_prev_price[int(st.region_market_id[r]), FUEL])


# this week's cash (as a share of the order's cost, beyond the wages), store and earlier price
W199 = [("same", None, None, 1.0), ("half the money", 0.5, None, 1.0), ("a tenth", 0.1, None, 1.0), ("97 %", 0.97, None, 1.0),
        ("no money", 0.0, None, 1.0), ("small store", None, 2.0, 1.0), ("empty store", None, 0.0, 1.0),
        ("price x3", None, None, 3.0), ("price x3, half the money", 0.5, None, 3.0), ("price / 4", None, 2.0, 0.25)]


@pytest.mark.parametrize("share,stock,price", [x[1:] for x in W199], ids=[x[0] for x in W199])
def test_this_weeks_order_never_moves_last_weeks_share(w198_at_35, tmp_path, share, stock, price):
    """R2 showed 70 % instead of 35 % when only this week's cash halved the order (4.5 -> 2.25), at the same 126 generated."""
    base, prev = w198_at_35
    core, st, r, b = _branch(base, stock=stock)
    m = int(st.region_market_id[r])
    st.market_prev_price[m, FUEL] = prev * price
    if share is not None:
        wages = float(st.bldg_employed_by_prof[b].sum()) * float(st.bldg_wage_rate[b])
        st.bldg_cash_reserve[b] = wages + share * 4.5 * prev * price
    _week(core)
    assert float(st.region_local_goods[r, LOCAL_ELECTRICITY, 0]) == pytest.approx(126.0, rel=1e-5)
    order, got = float(st.bldg_submitted_in_qty[b].sum()), float(st.bldg_alloc_in_qty[b].sum())
    if share is not None:
        assert order == pytest.approx(4.5 * share)
    line = _generation_line(st, r)
    if got > 0.0:  # what was received and the input ratio give the plant's size back, however little was ordered
        assert "지난주 투입이 35%였기 때문" in line
    else:
        assert NEUTRAL in line and "였기 때문" not in line
    if share == 0.5:
        assert "핵연료 주문 2.25 중" in _line(st, r, b)  # this week's own order is shown as it was
    back = load_simulation(save_simulation(core, tmp_path / "r3.sav"), experiment=context_of(core))
    assert pc.base_lines(back.state, r) == pc.base_lines(st, r)


def test_a_dark_week_stays_proven_whatever_this_weeks_order(w197):
    """Zero generation by a manned plant proves zero input, with or without an order this week."""
    _on, base = w197
    core, st, r, b = _branch(base, cash=1.0)
    _week(core)
    for cash in (1.0, 900.0, 500_000.0):
        c = copy.deepcopy(core)
        c.state.bldg_cash_reserve[b] = cash
        _week(c)
        assert "이번 주 발전 0" in _generation_line(c.state, r) and "지난주 투입이 0%였기 때문" in _generation_line(c.state, r), cash


def test_last_weeks_share_matches_the_recorded_one_at_every_base(w197):
    """Independent check: the input ratio recorded the week before, against what the lines read back the week after, with
    stores and cash drawn at random; the figure is the true one or it is not given."""
    _on, base = w197
    rng = np.random.default_rng(11)
    said = unknown = 0
    for _ in range(8):
        core = copy.deepcopy(base)
        st = core.state
        plants = [int(b) for b in np.flatnonzero((st.bldg_tier == TIER_POWER) & (st.bldg_level > 0)
                                                 & (st.region_has_atmosphere[st.bldg_region_id] == 0)) if FUEL in st.bldg_in_good_ids[b]]
        for _week_no in range(3):
            before = {b: float(st.bldg_min_input_ratio[b]) for b in plants}
            for b in plants:
                if rng.random() < 0.7:
                    st.region_stockpile[int(st.bldg_region_id[b]), SP] = rng.uniform(0.0, 9.0)
                if rng.random() < 0.7:
                    wages = float(st.bldg_employed_by_prof[b].sum()) * float(st.bldg_wage_rate[b])
                    st.bldg_cash_reserve[b] = wages * rng.uniform(0.9, 1.0) + rng.uniform(0.0, 1.0) * 6.0 * 1000.0
            _week(core)
            for r in sorted({int(st.bldg_region_id[b]) for b in plants}):
                own = [b for b in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[b]) == r and int(st.bldg_tier[b]) == TIER_POWER
                       and int(st.bldg_level[b]) > 0]
                share = pc.last_week_input(st, own, float(st.region_local_goods[r, LOCAL_ELECTRICITY, 0]))
                if share is None:
                    unknown += 1
                    continue
                said += 1
                assert len(own) == 1 and share == pytest.approx(before[own[0]], abs=2e-5), (r, share, before[own[0]])
    assert said >= 40, (said, unknown)


# ------------------------------------------------------------------------------------------------ no false certainty
def test_every_claim_matches_the_store_the_settlement_really_saw(w197, monkeypatch):
    """Independent check: the store and the money are recorded at the settlement itself, for every space base, with stores
    and cash drawn at random; a named cause must be the true one (staying neutral is allowed, being wrong is not)."""
    import game.core.engine as engine

    _on, base = w197
    seen: dict = {}
    real = engine.stage4_clear_markets_and_trade

    def spy(state, *a, **kw):
        seen["store"] = state.region_stockpile.copy()
        return real(state, *a, **kw)

    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", spy)
    rng = np.random.default_rng(7)
    named = {pc.CASH: 0, pc.STORE: 0, pc.BOTH: 0, pc.UNKNOWN: 0}
    for _ in range(12):
        core = copy.deepcopy(base)
        st = core.state
        plants = np.flatnonzero((st.bldg_tier <= TIER_LIFE_SUPPORT) & (st.bldg_level > 0) & (st.region_has_atmosphere[st.bldg_region_id] == 0))
        for b in plants:
            r = int(st.bldg_region_id[b])
            for k in range(4):
                sp = int(st.bldg_in_good_ids[b, k]) - STOCKPILE_OFFSET
                if 0 <= sp < st.region_stockpile.shape[1] and rng.random() < 0.7:
                    st.region_stockpile[r, sp] = rng.uniform(0.0, 2.0) * max(1.0, float(st.bldg_submitted_in_qty[b, k]))
            if rng.random() < 0.5:
                st.bldg_cash_reserve[b] = rng.uniform(1.0, 8.0) * max(1.0, float(st.bldg_expected_wages[b]))
        _week(core)
        for b in plants:
            r = int(st.bldg_region_id[b])
            for k in range(4):
                sp, order = int(st.bldg_in_good_ids[b, k]) - STOCKPILE_OFFSET, float(st.bldg_submitted_in_qty[b, k])
                got = float(st.bldg_alloc_in_qty[b, k])
                if not 0 <= sp < st.region_stockpile.shape[1] or order <= 0.0 or got >= pc.FULL * order:
                    continue
                same = (st.bldg_region_id == r) & (st.bldg_tier <= TIER_LIFE_SUPPORT)
                orders = float(st.bldg_submitted_in_qty[(st.bldg_in_good_ids == sp + STOCKPILE_OFFSET) & same[:, None]].sum())
                offered = order * min(1.0, float(seen["store"][r, sp]) / orders)
                short, broke = offered < order * (1.0 - 1e-9), got < offered * (1.0 - 1e-9)
                why = pc.why_short(st, r, int(b), k)
                named[why] += 1
                assert why == pc.UNKNOWN or (why in (pc.STORE, pc.BOTH) and short) or (why == pc.CASH and broke), (r, b, k)
                assert why != pc.STORE or not broke, (r, b, k)
                assert why != pc.BOTH or broke, (r, b, k)
    assert named[pc.CASH] >= 20 and named[pc.STORE] >= 20 and named[pc.BOTH] >= 1, named


def test_no_cause_is_claimed_when_the_week_does_not_prove_one(w197):
    _on, base = w197
    core, st, r, b = _branch(base, stock=1.575)
    _week(core)
    k = _slot(st, b)
    # something else used this fuel during the week, more than the shortage: the store may have been full at the settlement
    st.tick_goods_consumed[FUEL] += 10.0
    line = _line(st, r, b)
    assert pc.why_short(st, r, b, k) == pc.UNKNOWN
    assert NEUTRAL in line and "주문 4.5 중 1.575 받음" in line and STORE not in line and CASH not in line


def test_local_production_after_the_settlement_is_not_taken_for_old_stock(w197):
    _on, base = w197
    core, st, r, b = _branch(base, stock=1.575)
    _week(core)
    k = _slot(st, b)
    # a plant of the base made fuel after the settlement (stage 5): 4 more in the store now, none of it was there before
    maker = next(x for x in range(st.bldg_id.shape[0]) if int(st.bldg_region_id[x]) == r and int(st.bldg_tier[x]) == TIER_LIFE_SUPPORT)
    st.bldg_out_good_ids[maker, 3], st.bldg_out_qty_per_lvl[maker, 3] = FUEL, 4.0 / float(st.bldg_level[maker])
    st.bldg_min_input_ratio[maker] = 1.0
    st.region_stockpile[r, SP] += 4.0
    assert pc.why_short(st, r, b, k) != pc.CASH and CASH not in _line(st, r, b)


def test_a_market_wide_good_shows_order_and_receipt_only(w197):
    _on, base = w197
    core, st, r, b = _branch(base)
    k = _slot(st, b)
    st.bldg_in_good_ids[b, k] = 1  # a good without a store
    st.bldg_submitted_in_qty[b, k], st.bldg_alloc_in_qty[b, k], st.bldg_min_input_ratio[b] = 4.0, 1.0, 0.25
    line = _line(st, r, b)
    assert "주문 4 중 1 받음" in line and NEUTRAL in line and "주말 비축" not in line


def test_a_plant_that_was_not_there_when_orders_were_made(w197):
    """No crew was counted, so nothing proves that money kept it from ordering."""
    _on, base = w197
    core, st, r, b = _branch(base)
    st.bldg_submitted_in_qty[b], st.bldg_alloc_in_qty[b] = 0.0, 0.0
    st.bldg_expected_wages[b], st.bldg_min_input_ratio[b] = 0.0, 0.0
    line = _line(st, r, b)
    assert "이번 주 주문 없음" in line and "살 돈이 없어" not in line


def test_power_short_for_another_reason_names_none(w197):
    _on, base = w197
    core, st, r, b = _branch(base)
    st.region_local_goods[r, LOCAL_ELECTRICITY] = (360.0, 500.0, 1.0, 0.28)  # full generation, more demand
    assert pc.last_week_input(st, [b], 360.0) == pytest.approx(1.0)
    line = pc.base_lines(st, r)[0]
    assert "수요 500에 모자람" in line and NEUTRAL in line and "였기 때문" not in line


# ------------------------------------------------------------------------------------------------ read only, saves, #43
def test_reading_is_free_and_a_save_says_the_same(w197, tmp_path):
    _on, base = w197
    core, st, r, b = _branch(base, stock=5.0, spare_cash=1620.927)
    _week(core)
    before = core.get_state_hash()
    arrays = {k: v.copy() for k, v in vars(st).items() if isinstance(v, np.ndarray)}
    lines = pc.base_lines(st, r)
    assert lines and core.get_state_hash() == before
    assert all(np.array_equal(getattr(st, k), v, equal_nan=v.dtype.kind == "f") for k, v in arrays.items())
    back = load_simulation(save_simulation(core, tmp_path / "cause.sav"), experiment=context_of(core))
    assert back.get_state_hash() == before and pc.base_lines(back.state, r) == lines


def test_another_countrys_unexplored_base_stays_hidden(w197):
    _on, base = w197
    core, st, r, b = _branch(base, cash=1.0)
    _week(core)
    _week(core)
    st.region_explored[r] = 0
    other = next(c for c in range(st.country_id.shape[0]) if c != int(st.region_owner_country_id[r]))
    row = next(x for x in build_state_diff(core, player_country_id=other).regions if x.region_id == r)
    assert pc.base_lines(st, r) and row.hidden and row.support_causes == ()


# ------------------------------------------------------------------------------------------------ the panel at 100 % and 125 %
SIZES = ((520, 700), (260, 700), (260, 260))


def measure() -> list[dict]:
    """The dark week with a second line for this week's purchase (the longest text), then an unexplored base, then back."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import m46_1836_closeout_r2_23 as r2

    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _core(True, seed=42)
    for _ in range(3):
        core.step_week()
    st = core.state
    r = int(st.region_code_to_idx["mars_arcadia"])
    b = _reactor(st, r)
    st.bldg_cash_reserve[b] = 1.0
    core.step_week()
    st.region_stockpile[r, SP] = 1.0
    core.step_week()
    diff, row = _own(core, r)
    assert len(row.support_causes) >= 2
    hidden = next(x.region_id for x in diff.regions if x.hidden)
    rows = []
    for w, h in SIZES:
        panel = RegionInspectorPanel()
        panel.update_state(diff)
        panel.resize(w, h)
        panel.show()
        app.processEvents()
        panel._tabs.setCurrentIndex(0)
        app.processEvents()
        for rid in (r, hidden, r):
            panel.set_selected_region(rid)
            m = r2.overview_metrics(panel)
            m.pop("tabs")
            rows.append({"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "size": [w, h], "own": rid == r,
                         "text": panel.overview_text(), "causes": [html.escape(x) for x in row.support_causes],
                         "label_width": panel._overview_lbl.width(),
                         "viewport_width": panel._overview_scroll.viewport().width(), **m})
        panel.close()
        panel.deleteLater()
        app.processEvents()
    return rows


def measure_pair() -> list[dict]:
    """The R3 case on the screen: one W4 with 35 % of the fuel, then a W5 with the money for the whole order or for half."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _core(True, seed=42)
    for _ in range(3):
        core.step_week()
    core, st, r, b = _branch(core, stock=1.575)
    core.step_week()
    st.region_stockpile[r, SP] = 900.0
    price = float(st.market_prev_price[int(st.region_market_id[r]), FUEL])
    rows = []
    for spare in (None, 2.25 * price):
        c, s, _r, _b = _branch(core, spare_cash=spare)
        c.step_week()
        panel = RegionInspectorPanel()
        panel.update_state(_own(c, r)[0])
        panel.set_selected_region(r)
        app.processEvents()
        text = panel.overview_text()
        rows.append({"scale": os.environ.get("QT_SCALE_FACTOR", "1"), "pair": True, "order": float(s.bldg_submitted_in_qty[b].sum()),
                     "generation": next(x for x in text.split("<br>") if "이번 주 발전" in x)})
        panel.close()
        panel.deleteLater()
        app.processEvents()
    return rows


def check_pair(rows: list[dict]) -> None:
    full, half = rows
    assert (full["order"], half["order"]) == pytest.approx((4.5, 2.25))
    assert all("이번 주 발전 126" in x["generation"] and "지난주 투입이 35%였기 때문" in x["generation"] for x in rows), rows


def check(rows: list[dict]) -> None:
    assert len(rows) == 3 * len(SIZES)
    for x in rows:
        assert x["label_height"] == x["needed"] > 0 and x["full_height"] and x["last_line_reachable"], x
        assert not x["hbar_visible"] and x["label_width"] <= x["viewport_width"], x  # wraps, never scrolls sideways
        if x["own"]:
            assert all(c in x["text"] for c in x["causes"]) and "이번 주 발전 0" in x["text"], x
        else:
            assert "⚠" not in x["text"] and "이번 주 발전" not in x["text"], x


@pytest.fixture
def font_ready(game_font):  # noqa: F811
    pytest.importorskip("PySide6")


def test_the_lines_fit_at_100_percent(font_ready):
    check(measure())
    check_pair(measure_pair())


def test_the_lines_fit_at_125_percent_in_its_own_process():
    """QT_SCALE_FACTOR must be set before Qt starts, so this runs the same check in a fresh process."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_SCALE_FACTOR="1.25", QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(ROOT), env.get("PYTHONPATH", "")) if p)
    res = subprocess.run([sys.executable, str(Path(__file__))], cwd=ROOT, env=env, capture_output=True, text=True,
                         timeout=600)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    rows = [json.loads(ln) for ln in res.stdout.splitlines() if ln.startswith("{")]
    assert rows and all(x["scale"] == "1.25" for x in rows)
    check([x for x in rows if "pair" not in x])
    check_pair([x for x in rows if "pair" in x])


if __name__ == "__main__":
    for item in measure() + measure_pair():
        print(json.dumps(item))
