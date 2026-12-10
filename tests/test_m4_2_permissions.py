"""M4-2e: economic action permissions (design 8.3.15) on the existing commands, option 가.

Only 'restricted' refuses; 'induce'/'conditional' pass and are noted; a country with B01 unset is not checked.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core import constants as K
from game.core.commands import BuildModuleCommand, ChangePMCommand, OpenTradeRouteCommand
from game.core.engine import SimulationCore
from game.politics.permissions import (
    PERM_IMPORT_EXPORT,
    PERM_PRIVATE_PRODUCTION_METHOD,
    PERM_PRODUCTION_TARGETS,
    PERM_PUBLIC_INVESTMENT,
    is_public_asset,
    matrix,
)
from game.politics.registry import registry

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"


def test_matrix_matches_the_design_table():
    m = matrix()
    assert len(m) == 16
    b01 = {o.id.removeprefix("law.b01_"): o.value for o in registry().category("B01").options}
    assert set(m[PERM_PUBLIC_INVESTMENT]) == {"direct"}
    assert all(lv != "restricted" for lv in m[PERM_IMPORT_EXPORT])
    assert m[PERM_PRIVATE_PRODUCTION_METHOD][b01["laissez_faire"]] == "restricted"
    assert m[PERM_PRIVATE_PRODUCTION_METHOD][b01["central_planning"]] == "direct"
    assert m[PERM_PRODUCTION_TARGETS][b01["industrial_planning"]] == "direct"
    assert m["perm.private_investment_funds"][b01["traditional"]] == "restricted"


def _core(path=S1836) -> SimulationCore:
    return SimulationCore.load_scenario(str(path), seed=11)


def _building(st, country: str, public: bool, key: str | None = None) -> int:
    cid = st.country_code_to_idx[country]
    for b in range(st.bldg_id.shape[0]):
        r = int(st.bldg_region_id[b])
        if int(st.region_owner_country_id[r]) != cid or is_public_asset(st, cid, b) != public:
            continue
        if key is None or st.bldg_idx_to_key[b] == key:
            return b
    raise AssertionError(f"no {'public' if public else 'private'} building for {country}")


def _apply(core: SimulationCore, cmd):
    core.enqueue_commands([cmd])
    return core.apply_pending_commands()


def test_laissez_faire_state_cannot_change_a_private_production_method():
    core = _core()
    st = core.state
    gbr = st.country_code_to_idx["GBR"]
    b = _building(st, "GBR", public=False)
    before = st.compute_state_hash()
    out_before = st.bldg_out_qty_per_lvl[b].copy()
    assert _apply(core, ChangePMCommand(country_id=gbr, facility_id=b, target_pm_id="pm.basic")) == []
    assert core.last_command_rejections[-1][1] == "PERMISSION_RESTRICTED:perm.private_production_method"
    assert st.compute_state_hash() == before and np.array_equal(st.bldg_out_qty_per_lvl[b], out_before)
    # production targets (throttle) are restricted too under laissez-faire
    assert _apply(core, ChangePMCommand(country_id=gbr, facility_id=b, target_pm_id="pm.tier3_throttle_50")) == []
    assert core.last_command_rejections[-1][1] == "PERMISSION_RESTRICTED:perm.production_targets"


def test_public_assets_are_always_direct():
    core = _core()
    st = core.state
    gbr = st.country_code_to_idx["GBR"]
    b = _building(st, "GBR", public=True)
    applied = _apply(core, ChangePMCommand(country_id=gbr, facility_id=b, target_pm_id="pm.tier3_throttle_50"))
    assert len(applied) == 1 and core.last_command_permission_notes == []
    assert float(st.bldg_throttle[b]) == pytest.approx(0.5)


@pytest.mark.parametrize("country,level", [("PRU", "induce"), ("DEI", "conditional")])
def test_induce_and_conditional_pass_and_are_noted(country, level):
    core = _core()
    st = core.state
    cid = st.country_code_to_idx[country]
    b = _building(st, country, public=False)
    applied = _apply(core, ChangePMCommand(country_id=cid, facility_id=b, target_pm_id="pm.basic"))
    assert len(applied) == 1
    assert core.last_command_permission_notes == [(applied[0], PERM_PRIVATE_PRODUCTION_METHOD, level)]


def test_laissez_faire_construction_does_not_spend_private_investment_funds():
    core = _core()
    st = core.state
    for country, uses_pool in (("GBR", False), ("PRU", True)):
        cid = st.country_code_to_idx[country]
        st.country_investment_pool[cid] = 1.0e6
        b = _building(st, country, public=False, key="building.earth_farm")
        applied = _apply(core, BuildModuleCommand(country_id=cid, site_id=int(st.bldg_region_id[b]), module_type_id="building.earth_farm"))
        assert len(applied) == 1
        q = st.construction_queue[-1]
        assert (q["funded_investment_pool"] > 0.0) == uses_pool, country
        assert core.last_command_permission_notes[0][1] == "perm.new_construction"


def test_trade_routes_are_never_refused_by_permission():
    core = _core()
    st = core.state
    for country in ("GBR", "FRA", "PRU", "USA", "BRZ", "DEI"):
        cid = st.country_code_to_idx[country]
        own_m = int(np.flatnonzero(st.market_owner_country_id == cid)[0])
        other = (own_m + 1) % st.market_id.shape[0]
        _apply(core, OpenTradeRouteCommand(country_id=cid, source_market=other, target_market=own_m,
                                           good_id=K.GOOD_ID_BY_CODE["goods.grain"], is_import=True))
        assert not any(r.startswith("PERMISSION") for _, r in core.last_command_rejections)


def test_scenarios_without_b01_are_not_checked():
    core = _core(ROOT / "data" / "scenario_2035.json")
    st = core.state
    assert (st.country_laws[:, K.LAW_SLOT_ECONOMIC_SYSTEM] == K.LAW_VALUE_UNSET).all()
    for b in range(st.bldg_id.shape[0]):
        r = int(st.bldg_region_id[b])
        cid = int(st.region_owner_country_id[r])
        if cid >= 0 and not is_public_asset(st, cid, b) and st.bldg_is_bankrupt[b] == 0:
            break
    applied = _apply(core, ChangePMCommand(country_id=cid, facility_id=b, target_pm_id="pm.tier3_throttle_50"))
    assert len(applied) == 1 and core.last_command_permission_notes == []
