"""Unit tests for Phase 1: game/core constants, RNG, and SimState SoA container."""

from __future__ import annotations

import json
import numpy as np

from game.core.constants import (
    GENERAL_GOOD_END,
    GENERAL_GOOD_START,
    GOOD_BASE_PRICES,
    GOOD_CODE_BY_ID,
    GOOD_COUNT,
    GOOD_ID_BY_CODE,
    GOOD_IS_LOCAL,
    GOOD_IS_STOCKPILE,
    LOCAL_INFRA_END,
    LOCAL_INFRA_START,
    LOCAL_TANK_END,
    LOCAL_TANK_START,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    PROFESSION_COUNT,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
    decode_owner_entity_id,
    encode_owner_entity_id,
)
from game.core.loader import load_scenario_into_state
from game.core.rng import rng_float64, splitmix64_next
from game.core.state import SimState


def test_66_goods_contiguous_layout():
    assert GOOD_COUNT == 66
    assert len(GOOD_CODE_BY_ID) == 66
    assert len(GOOD_ID_BY_CODE) == 66
    assert GENERAL_GOOD_END - GENERAL_GOOD_START == 47
    assert STRATEGIC_MARKET_END - STRATEGIC_MARKET_START == 10
    assert LOCAL_TANK_END - LOCAL_TANK_START == 2
    assert LOCAL_INFRA_END - LOCAL_INFRA_START == 7

    assert np.sum(GOOD_IS_STOCKPILE) == 12
    assert np.sum(GOOD_IS_LOCAL) == 9
    assert np.all(GOOD_IS_STOCKPILE[0:47] == 0)
    assert np.all(GOOD_IS_STOCKPILE[47:59] == 1)
    assert np.all(GOOD_IS_STOCKPILE[59:66] == 0)
    assert np.all(GOOD_IS_LOCAL[0:57] == 0)
    assert np.all(GOOD_IS_LOCAL[57:66] == 1)
    assert np.all(GOOD_BASE_PRICES > 0.0)
    assert PROFESSION_COUNT == 13


def test_owner_entity_id_roundtrip():
    for etype in (OWNER_COUNTRY, OWNER_POP, OWNER_CORP):
        for idx in (0, 1, 42, 100_000, 0x7FFFFFFF):
            encoded = encode_owner_entity_id(etype, idx)
            dec_type, dec_idx = decode_owner_entity_id(encoded)
            assert dec_type == etype
            assert dec_idx == idx


def test_deterministic_rng_repeatability():
    s1 = np.uint64(123456789)
    s2 = np.uint64(123456789)
    seq1 = []
    seq2 = []
    for _ in range(20):
        s1, v1 = rng_float64(s1)
        s2, v2 = rng_float64(s2)
        seq1.append(v1)
        seq2.append(v2)
        assert 0.0 <= v1 < 1.0
    assert seq1 == seq2

    _, r_a = splitmix64_next(np.uint64(42))
    _, r_b = splitmix64_next(np.uint64(42))
    assert r_a == r_b


def test_state_hash_and_accounting_snapshots():
    s1 = SimState.allocate(1, 1, 1, 2, 2, 2, 1, seed=99)
    s2 = SimState.allocate(1, 1, 1, 2, 2, 2, 1, seed=99)

    s1.country_treasury[0] = 5000.0
    s2.country_treasury[0] = 5000.0
    s1.bldg_cash_reserve[0] = 1200.0
    s2.bldg_cash_reserve[0] = 1200.0
    s1.pop_cash[1] = 300.0
    s2.pop_cash[1] = 300.0
    s1.region_stockpile[0, 2] = 150.0  # goods.water_ice (gid 49)
    s2.region_stockpile[0, 2] = 150.0

    assert s1.compute_state_hash() == s2.compute_state_hash()
    assert abs(s1.total_system_money() - 6500.0) < 1e-12
    snap = s1.snapshot_all_goods()
    assert abs(snap[GOOD_ID_BY_CODE["goods.water_ice"]] - 150.0) < 1e-12

    s2.pop_cash[1] = 300.01
    assert s1.compute_state_hash() != s2.compute_state_hash()


def test_loader_region_sorting_and_init(tmp_path):
    scenario = {
        "seed": 77,
        "era": 5,
        "countries": [{"id": 0, "code": "SOL", "treasury": 100000.0, "laws": {"trade_law": "FREE_TRADE"}}],
        "markets": [{"id": 0, "code": "m_earth", "owner_country": "SOL"}],
        "regions": [
            {
                "id": 1,
                "code": "leo_station_alpha",
                "layer": "LEO",
                "node_type": "ORBITAL_STATION",
                "market": "m_earth",
                "has_atmosphere": False,
                "stockpiles": {"local.oxygen": {"amount": 20000.0, "max_capacity": 40000.0}},
                "buildings": [
                    {
                        "id": 2,
                        "key": "solar_array",
                        "tier": "POWER",
                        "level": 4,
                        "power_cap_per_lvl": 40.0,
                        "jobs": {"ENGINEER": 40, "MACHINIST": 40, "LABORER": 20},
                    }
                ],
                "pops": [{"id": 1, "profession": "ENGINEER", "size": 2000, "cash": 5000.0}],
            },
            {
                "id": 0,
                "code": "earth_home",
                "layer": "EARTH",
                "node_type": "EARTH_STATE",
                "market": "m_earth",
                "has_atmosphere": True,
                "buildings": [
                    {
                        "id": 0,
                        "key": "grain_farm",
                        "tier": "INDUSTRY",
                        "level": 1,
                        "outputs": {"goods.grain": 30.0},
                        "jobs": {"FARMER": 90, "LABORER": 10},
                    }
                ],
                "pops": [{"id": 0, "profession": "FARMER", "size": 5000, "cash": 8000.0}],
            },
        ],
        "edges": [
            {
                "id": 0,
                "from": "earth_home",
                "to": "leo_station_alpha",
                "route_type": "LAUNCH_WELL",
                "delta_v": 9.4,
                "transit_weeks": 1,
                "synodic_weeks": 1,
            }
        ],
    }
    p = tmp_path / "mini.json"
    p.write_text(json.dumps(scenario), encoding="utf-8")

    st = load_scenario_into_state(p)
    assert list(st.region_id) == [0, 1]
    assert st.region_idx_to_code == ["earth_home", "leo_station_alpha"]
    assert abs(st.region_stockpile[1, 10] - 20000.0) < 1e-9
    assert abs(st.total_system_money() - 133000.0) < 1e-9
