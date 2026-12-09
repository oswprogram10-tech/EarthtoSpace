"""M3.6 regression and verification test suite."""

from __future__ import annotations

import pathlib
import tomllib

import pytest

from game.core.constants import (
    GOOD_ID_BY_CODE,
    LAW_SLOT_TRADE,
    OWNER_COUNTRY,
    STOCKPILE_OFFSET,
    TIER_INDUSTRY,
    TRADE_LAW_FREE_TRADE,
    encode_owner_entity_id,
)
from game.core.state import SimState
from game.economy.accounting import verify_invariants
from game.economy.escrow import stage1_clear_escrows
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from tools.run_headless import run_headless


def test_v01_pyproject_pep440_version():
    """V-01: pyproject.toml version must be valid PEP 440 so pip install works in CI."""
    cfg = tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))
    ver = str(cfg["project"]["version"])
    try:
        from packaging.version import Version

        parsed = Version(ver)
        assert str(parsed) == ver
    except ImportError:
        import re

        assert re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?", ver), f"Invalid PEP440: {ver}"


def test_v02_money_invariant_not_bypassed_and_catches_leak():
    """V-02: Strict money conservation check passes normally and rejects fabricated cash leaks."""
    ice_id = GOOD_ID_BY_CODE["goods.water_ice"]
    ice_sp = ice_id - STOCKPILE_OFFSET

    st = SimState.allocate(1, 0, 1, 2, 1, 0, 1, era=5)
    st.country_treasury[0] = 500_000.0
    st.country_laws[0, LAW_SLOT_TRADE] = TRADE_LAW_FREE_TRADE
    st.region_has_atmosphere[:] = [1, 0]
    st.region_owner_country_id[:] = [0, 0]
    st.region_market_id[:] = [0, 0]
    st.region_stockpile[0, ice_sp] = 1000.0
    st.region_stockpile_max[0, ice_sp] = 1200.0
    st.region_stockpile[1, ice_sp] = 0.0
    st.region_stockpile_max[1, ice_sp] = 1000.0
    st.bldg_region_id[0] = 1
    st.bldg_owner_entity_id[0] = encode_owner_entity_id(OWNER_COUNTRY, 0)
    st.bldg_tier[0] = TIER_INDUSTRY
    st.bldg_level[0] = 1
    st.bldg_cash_reserve[0] = 50_000.0
    st.bldg_max_reserve[0] = 100_000.0
    st.bldg_in_good_ids[0, 0] = ice_id
    st.bldg_in_qty_per_lvl[0, 0] = 20.0
    st.edge_from_region[0] = 0
    st.edge_to_region[0] = 1
    st.edge_transit_weeks[0] = 2
    st.edge_synodic_weeks[0] = 1
    st.edge_capacity_max[0] = 500.0

    snap_goods = st.snapshot_all_goods()
    money_before = st.total_system_money()

    st.bldg_submitted_in_qty[0, 0] = 20.0
    stage1_clear_escrows(st)
    stage3_aggregate_orders(st)
    st.bldg_submitted_in_qty[0, 0] = 20.0
    stage4_clear_markets_and_trade(st)
    st.current_week += 3
    stage1_clear_escrows(st)

    verify_invariants(st, snap_goods, money_before)

    # Inject unrecorded money leak and verify verify_invariants raises RuntimeError
    st.country_treasury[0] += 5.0
    with pytest.raises(RuntimeError, match="ERR_ACCOUNTING_MONEY_VIOLATION"):
        verify_invariants(st, snap_goods, money_before)


def test_v04_headless_diagnostics_separate_earth_space_and_track_rejections():
    """V-04: Headless runner separates Earth vs Space colonies and tracks rejections & checkpoints."""
    res = run_headless("data/scenario_2035.json", weeks=12, seed=1000, all_ai=True)
    assert res["earth_pop_start"] > 0
    assert res["space_pop_start"] == 13850
    assert len(res["space_colonies"]) == 8
    assert res["total_commands"] == res["accepted_commands"] + res["rejected_commands"]
    assert "steel" in res["consumed_totals"] and "water_ice" in res["consumed_totals"]
