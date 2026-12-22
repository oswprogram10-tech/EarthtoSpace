"""TELECOM-REVENUE-REAL-SUPPLY-R1: residents' local fees go to the facilities by their real (staffed) supply.

Stage 2 counts a facility's transport, services and comms supply as qty x level x employment x efficiency; stage 4
part 3a used to split the residents' payment by qty x level x efficiency, so an unstaffed facility that supplied
nothing still took its share. Every case plays one real week of the 2035 start (GEO hub, EUR: space reactor
level 3 and hydroponic farm level 2 both sell local comms) and reads the real ledger right after stage 4.
"""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from game.core.constants import GOOD_ID_BY_CODE, LOCAL_COMMS, LOCAL_GOOD_OFFSET
from game.core.engine import SimulationCore

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("local_fee_split_probe", ROOT / "tools" / "local_fee_split_probe.py")
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

COMMS = "local.comms"
REACTOR_DEF, FARM_DEF = 10, 9


def _week(emp: dict[int, float] | None = None, warmup: int = 3):
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    st = core.state
    for _ in range(warmup):
        core.step_week()
    r = int(st.region_code_to_idx["earth_geo_station"])
    ids = {d: P._find_building(st, f"earth_geo_station:{d}") for d in (REACTOR_DEF, FARM_DEF)}
    for d, v in (emp or {}).items():
        st.bldg_employment_ratio[ids[d]] = np.float32(v)
    probe = P._Probe(core.arcadia_flow, {int(st.current_week)}, [r])
    core.arcadia_flow = probe
    money0 = float(core.get_total_system_money())
    core.step_week()
    rec = probe.records[0]
    return {"rec": rec, "ids": ids, "money0": money0, "money1": float(core.get_total_system_money()),
            "hash": st.compute_state_hash(), "state": st, "region": r}


def _comms(res):
    return res["rec"]["goods"][COMMS]


def _fac(res, d):
    return _comms(res)["facilities"][str(res["ids"][d])]


def test_staffed_week_split_is_unchanged_and_closed():
    res = _week()
    g = _comms(res)
    assert g["paid"] > 0.0
    for d in (REACTOR_DEF, FARM_DEF):
        f = _fac(res, d)
        assert f["employment"] == 1.0 and f["new"] == f["old"]
    assert _fac(res, FARM_DEF)["new"] == pytest.approx(0.4 * g["paid"], rel=1e-12)
    assert sum(f["new"] for f in g["facilities"].values()) == pytest.approx(g["paid"], rel=1e-12)
    assert g["sum_w_new"] == g["supply_stage2"]
    assert res["money1"] == pytest.approx(res["money0"], abs=1e-6)


def test_unstaffed_farm_gets_no_comms_fee():
    res = _week({FARM_DEF: 0.0})
    g = _comms(res)
    st, r = res["state"], res["region"]
    assert g["paid"] > 0.0
    assert float(st.region_local_goods[r, LOCAL_COMMS, 0]) == g["supply_stage2"] == 600.0  # the reactor alone
    farm, reactor = _fac(res, FARM_DEF), _fac(res, REACTOR_DEF)
    assert farm["old"] == pytest.approx(0.4 * g["paid"], rel=1e-12)  # what the old weights paid for nothing
    assert farm["new"] == 0.0 and reactor["new"] == g["paid"]
    # real ledger: the unstaffed farm sells nothing else either, so its whole stage-4 revenue is the fee it gets
    assert res["rec"]["actual_revenue"][str(res["ids"][FARM_DEF])] == 0.0
    assert res["money1"] == pytest.approx(res["money0"], abs=1e-6)


def test_partly_staffed_farm_is_paid_by_its_real_share():
    res = _week({FARM_DEF: 0.5})
    g = _comms(res)
    assert g["supply_stage2"] == 800.0 and g["sum_w_new"] == 800.0
    assert _fac(res, FARM_DEF)["new"] == pytest.approx(0.25 * g["paid"], rel=1e-12)
    assert _fac(res, REACTOR_DEF)["new"] == pytest.approx(0.75 * g["paid"], rel=1e-12)
    assert sum(f["new"] for f in g["facilities"].values()) == pytest.approx(g["paid"], rel=1e-12)


def test_no_supplier_staffed_means_no_comms_fee_at_all():
    res = _week({FARM_DEF: 0.0, REACTOR_DEF: 0.0})
    g = res["rec"]["goods"].get(COMMS)
    st, r = res["state"], res["region"]
    assert float(st.region_local_goods[r, LOCAL_COMMS, 0]) == 0.0
    assert g is None or g["paid"] == 0.0
    comms = GOOD_ID_BY_CODE[COMMS]
    assert comms == LOCAL_GOOD_OFFSET + LOCAL_COMMS
    pops = np.flatnonzero(st.pop_region_id == r)
    assert float(np.sum(st.pop_alloc_good_qty[pops, comms])) == 0.0
    assert res["money1"] == pytest.approx(res["money0"], abs=1e-6)


def test_same_forced_week_is_deterministic():
    assert _week({FARM_DEF: 0.0})["hash"] == _week({FARM_DEF: 0.0})["hash"]
