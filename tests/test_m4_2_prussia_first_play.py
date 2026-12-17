"""M4-2 1836 Prussia first play, headless: cargo, the trade law, and a 2-week save/load comparison.

The same flow as tools/smoke_1836_prussia_first_play.py (which drives the real window), through the commands the
panels emit and the AI the worker runs for the other five countries. Saves go to pytest's tmp_path only.
"""

from __future__ import annotations

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.commands import OpenTradeRouteCommand, StartLawCommand
from game.core.constants import ESCROW_DELIVERED, LAW_SLOT_TRADE
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.semantic_hash import compute_semantic_hash
from game.population import income_ledger as IL
from game.population import movement_ledger as ML

SCEN = "data/scenario_1836.json"
PRU, FRA_MKT, PRU_MKT, GRAIN = 4, 2, 4, 47
UID_FIELDS = ("country_uid", "pop_uid", "bldg_uid", "region_uid", "province_uid")


def _week(core: SimulationCore, cmds=()) -> dict:
    """One worker week: player commands, AI for the other countries, the tick; returns the ledger totals."""
    if cmds:
        core.enqueue_commands(list(cmds))
    n_c = int(core.state.country_id.shape[0])
    ai = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != PRU])
    if ai:
        core.enqueue_commands(ai)
    m0 = core.state.total_system_money()
    core.step_week()
    st = core.state
    assert abs(st.total_system_money() - m0) <= 1e-6 * max(1.0, m0)
    assert IL.check(st) == []
    assert ML.check(st) == []
    return {"income": IL.current(st).totals(), "moves": ML.current(st).totals()}


def _fp(core: SimulationCore) -> dict:
    st = core.state
    fp = {"week": int(st.current_week), "hash": st.compute_state_hash(), "semantic": compute_semantic_hash(st),
          "treasury": st.country_treasury.tolist(), "laws": st.country_laws.tolist(),
          "escrow": (st.escrow_cargo_id.tolist(), st.escrow_status.tolist(), st.escrow_qty.tolist()),
          "routes": (st.route_active.tolist(), st.route_volume.tolist())}
    for f in UID_FIELDS:
        fp[f] = np.asarray(getattr(st, f)).tolist()
    return fp


@pytest.fixture(scope="module")
def played(tmp_path_factory):
    core = SimulationCore.load_scenario(SCEN)
    st = core.state
    assert st.country_code_to_idx["PRU"] == PRU
    pru_r = set(np.nonzero(st.region_market_id == PRU_MKT)[0].tolist())
    fra_r = set(np.nonzero(st.region_market_id == FRA_MKT)[0].tolist())

    _week(core, [OpenTradeRouteCommand(country_id=PRU, source_market=PRU_MKT, target_market=FRA_MKT,
                                       good_id=GRAIN, is_import=True)])
    assert not [r for c, r in core.last_command_rejections if getattr(c, "country_id", -1) == PRU]
    cargo = [int(st.escrow_cargo_id[i]) for i in range(st.escrow_status.shape[0])
             if int(st.escrow_good_id[i]) == GRAIN and int(st.escrow_origin_region[i]) in pru_r
             and int(st.escrow_dest_region[i]) in fra_r and int(st.escrow_status[i]) != -1]
    assert cargo, "the PRU -> FRA grain route dispatched no cargo"
    cid = min(cargo)
    delivered = None
    for _ in range(20):
        i = int(np.nonzero(st.escrow_cargo_id == cid)[0][0])
        if int(st.escrow_status[i]) == ESCROW_DELIVERED:
            delivered = int(st.current_week)
            break
        _week(core)

    trade_before = int(st.country_laws[PRU, LAW_SLOT_TRADE])
    _week(core, [StartLawCommand(country_id=PRU, law_id="law.trade_free_trade")])
    enacted = None
    for _ in range(10):
        if int(st.country_enacting_law_option[PRU]) == -1 and int(st.country_laws[PRU, LAW_SLOT_TRADE]) != trade_before:
            enacted = int(st.current_week)
            break
        _week(core)

    path = tmp_path_factory.mktemp("prussia_saves") / "pru.sgs"
    save_simulation(core, path)
    fp_save = _fp(core)
    led_run = [_week(core) for _ in range(2)]
    fp_run = _fp(core)
    loaded = load_simulation(path)
    fp_loaded = _fp(loaded)
    led_loaded = [_week(loaded) for _ in range(2)]
    fp_loaded_2w = _fp(loaded)
    return {"delivered": delivered, "trade_before": trade_before, "trade_after": int(st.country_laws[PRU, LAW_SLOT_TRADE]),
            "enacted": enacted, "fp_save": fp_save, "fp_run": fp_run, "fp_loaded": fp_loaded,
            "fp_loaded_2w": fp_loaded_2w, "led_run": led_run, "led_loaded": led_loaded}


def test_pru_grain_cargo_is_delivered(played):
    assert played["delivered"] is not None


def test_pru_free_trade_is_enacted(played):
    assert played["enacted"] is not None
    assert (played["trade_before"], played["trade_after"]) == (1, 3)  # mercantilism -> free trade


def test_load_equals_the_saved_week(played):
    a, b = played["fp_save"], played["fp_loaded"]
    assert [k for k in a if a[k] != b[k]] == []


def test_two_weeks_after_load_equal_the_uninterrupted_run(played):
    a, b = played["fp_run"], played["fp_loaded_2w"]
    assert played["fp_save"]["hash"] != a["hash"]  # the two weeks did change the game
    assert [k for k in a if a[k] != b[k]] == []
    assert played["led_run"] == played["led_loaded"]
