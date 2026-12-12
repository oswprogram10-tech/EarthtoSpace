"""B2-PERF-08: checked multi-field reads, vector copies and trade selection."""

import numpy as np
import pytest

from game.ai import GREAT_POWER_PROFILES, evaluate_l1_emergency, evaluate_l2_economy
from game.ai import layers, snapshot_cache as cache
from game.core.commands import OpenTradeRouteCommand
from game.core.snapshot import _ro_copy
from test_ai_m2 import _build_m2_five_power_core


@pytest.fixture
def core():
    enabled = cache.is_enabled()
    cache.set_enabled(True)
    cache.reset_stats()
    try:
        yield _build_m2_five_power_core()
    finally:
        cache.set_enabled(enabled)
        cache.reset_stats()


@pytest.mark.parametrize("name", layers._L1_FIELDS_WITH_POP)
def test_l1_checks_each_column_again_after_hit(core, name):
    snap = core.create_snapshot()
    expected = evaluate_l1_emergency(snap, 0)
    assert evaluate_l1_emergency(snap, 0) == expected
    assert cache.STATS["l1_regions"] == [1, 1, 0]
    original = getattr(snap, name)
    object.__setattr__(snap, name, _ro_copy(original))
    assert evaluate_l1_emergency(snap, 0) == expected
    assert cache.STATS["l1_regions"] == [1, 1, 1]
    assert cache.BYPASS_REASONS["foreign_array"] >= 1


def test_route_intermediate_is_checked_in_both_directions(core):
    st = core.state
    st.route_active[:3] = [1, 0, 1]
    st.route_exporter_market[:3] = [0, 0, 2]
    st.route_importer_market[:3] = [1, 0, 3]
    st.route_good_id[:3] = [7, 0, 9]
    snap = core.create_snapshot()
    assert (0, 1, 7) in layers._active_route_pairs(snap)
    evaluate_l2_economy(snap, 0, GREAT_POWER_PROFILES["USA"])
    assert cache.STATS["route_table"] == [1, 1, 0]
    rows, free = cache.current_store()[("l2_routes", layers._ROUTE_PAIR_INPUTS, None)]
    assert rows == ((0, 0, 1, 7), (2, 2, 3, 9))
    assert free == len(st.route_active) - 2
    st.route_good_id[0] = 8
    object.__setattr__(snap, "route_good_id", _ro_copy(st.route_good_id))
    evaluate_l2_economy(snap, 0, GREAT_POWER_PROFILES["USA"])
    assert cache.STATS["l2_routes"] == [0, 1, 1]
    assert (0, 1, 8) in layers._active_route_pairs(snap)
    assert (0, 1, 7) not in layers._active_route_pairs(snap)


@pytest.mark.parametrize("price, direction", [(85, None), (115, None), (84, False), (116, True)])
def test_market_band_and_ties(core, price, direction):
    st = core.state
    st.market_base_price[:] = st.market_current_price[:] = 100
    st.market_current_price[0, :2] = price
    st.market_sell_orders[:] = st.market_buy_orders[:] = 0
    supply, demand = st.market_sell_orders, st.market_buy_orders
    if price < 100:
        supply, demand = demand, supply
    demand[0, :2] = supply[1:, :2] = 10
    commands = evaluate_l2_economy(core.create_snapshot(), 0, GREAT_POWER_PROFILES["USA"])
    trades = [c for c in commands if isinstance(c, OpenTradeRouteCommand)]
    if direction is None:
        assert not trades
    else:
        assert len(trades) == 1
        trade = trades[0]
        assert trade.good_id == 0 and trade.is_import is direction
        assert (trade.source_market, trade.target_market) == ((1, 0) if direction else (0, 1))


@pytest.mark.parametrize("a", [np.empty(4, dtype="V0"), np.arange(10, dtype=">i4")[::-2]])
def test_vector_buffer_preserves_layout_and_isolation(a):
    result = _ro_copy(a)
    reference = np.ndarray(a.shape, a.dtype, a.tobytes())
    assert (result.dtype, result.shape, result.strides) == (reference.dtype, reference.shape, reference.strides)
    assert result.tobytes() == reference.tobytes() and type(result.base) is bytes
    assert not np.shares_memory(result, a)
    with pytest.raises(ValueError):
        result.setflags(write=True)
