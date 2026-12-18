"""ETS-M43-C: isolated 1836 farm-research pilot (research "인클로저·집약농업" -> Prussia's farms may switch to an
intensive method). OFF by default; every check here either proves the OFF path is unchanged or drives the pilot
through the real engine, the real save files and the real window/worker."""

from __future__ import annotations

import time

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: game.core before game.space)
from game.ai import evaluate_all_ai_countries
from game.core.commands import ChangePMCommand, SelectTechCommand
from game.core.constants import GOOD_ID_BY_CODE
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, ExperimentContext, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import farm_pilot as F
from game.space.tech import TECH_SPECS, get_country_research_mult, research_block_reason, spec_block_reason

S1836, S1957, S2035, SM1 = ("data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json",
                            "data/m1_scenario.json")
TOOLS, GRAIN = GOOD_ID_BY_CODE["goods.tools"], GOOD_ID_BY_CODE["goods.grain"]
SEED = 1000


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def _pilot(seed: int = SEED) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, farm_pilot=True)
    core.set_player_country(F.pilot_country(core.state))
    return core


def _farms(st, c: int) -> list[int]:
    return [b for b in range(st.bldg_id.shape[0])
            if st.bldg_idx_to_key[b] == F.FARM_KEY and int(st.region_owner_country_id[st.bldg_region_id[b]]) == c]


def _recipe(st, b: int) -> tuple[bytes, bytes, bytes, int]:
    return (st.bldg_in_good_ids[b].tobytes(), st.bldg_in_qty_per_lvl[b].tobytes(),
            st.bldg_out_qty_per_lvl[b].tobytes(), int(st.bldg_active_pms[b, 0]))


def _researched(seed: int = SEED) -> SimulationCore:
    core = _pilot(seed)
    c = core.player_country_id
    core.enqueue_commands([SelectTechCommand(country_id=c, tech_id=F.PILOT_TECH.tech_id)])
    for _ in range(40):
        core.step_week()
        if core.state.m43_farm["research"]["owned"]:
            return core
    raise AssertionError("pilot research did not finish in 40 weeks")


def _hash_without_block(st) -> str:
    keep = st.m43_farm
    st.m43_farm = {}
    try:
        return st.compute_state_hash()
    finally:
        st.m43_farm = keep


def _grain(st, b: int) -> float:
    """This week's grain of one farm: every output slot shares the same stage-5 factor (level x employment x
    efficiency x bought-input ratio); meat (slot 2) is a general good whose actual output is kept."""
    meat = int(np.nonzero(st.bldg_out_good_ids[b] == GOOD_ID_BY_CODE["goods.meat"])[0][0])
    g = int(np.nonzero(st.bldg_out_good_ids[b] == GRAIN)[0][0])
    return float(st.bldg_out_qty_per_lvl[b, g] * st.bldg_prev_tick_actual_output[b, meat] / st.bldg_out_qty_per_lvl[b, meat])


# ----------------------------------------------------------------------------------------------- OFF default
@pytest.mark.parametrize("path", [S1836, S1957, S2035, SM1])
def test_off_by_default_ids_and_commands_unchanged(path):
    core = SimulationCore.load_scenario(path, seed=SEED)
    st = core.state
    assert st.m43_farm == {} and core.create_snapshot().farm_pilot is None
    assert len(TECH_SPECS) == 20 and [t.idx for t in TECH_SPECS] == list(range(20))
    assert F.PILOT_TECH.tech_id not in {t.tech_id for t in TECH_SPECS}
    c = 0
    core.set_player_country(c)
    b = int(np.nonzero(st.bldg_region_id >= 0)[0][0])
    c = int(st.region_owner_country_id[st.bldg_region_id[b]])
    core.set_player_country(c)
    before = (_recipe(st, b), st.country_active_tech_id.tobytes(), st.country_tech_progress.tobytes())
    core.enqueue_commands([SelectTechCommand(country_id=c, tech_id=F.PILOT_TECH.tech_id),
                           ChangePMCommand(country_id=c, facility_id=b, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    reasons = sorted(r for _cmd, r in core.last_command_rejections)
    assert reasons == ["INVALID_PM_ID", "UNKNOWN_TECH"]
    assert _recipe(st, b) == before[0] and st.country_active_tech_id.tobytes() == before[1]
    assert not any(e["type"].startswith("M43C") for e in core.last_week_events)


def test_off_save_has_no_block_and_plain_save_with_block_is_refused(tmp_path):
    core = SimulationCore.load_scenario(S1836, seed=SEED)
    core.step_week()
    p = save_simulation(core, tmp_path / "off.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert "m43_farm" not in payload and payload["__save_format__"] == 6
    payload["m43_farm"] = {"version": 1}
    bad = tmp_path / "plain_with_block.sav"
    bad.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    raw = bad.read_bytes()
    with pytest.raises(SaveLoadError, match="농업 시험판 블록"):
        load_simulation(bad, experiment=ExperimentContext(True, "scenario_1836", str(core.state.geo_map_id), F.CONTEXT_KIND))
    assert bad.read_bytes() == raw  # refused unchanged


def test_switch_only_for_1836_and_never_with_pol21(monkeypatch, caplog):
    with pytest.raises(F.FarmPilotError):
        SimulationCore.load_scenario(S1957, seed=SEED, farm_pilot=True)
    with pytest.raises(F.FarmPilotError):
        SimulationCore.load_scenario(SM1, seed=SEED, farm_pilot=True)
    with pytest.raises(F.FarmPilotError, match="정치 실험"):
        SimulationCore.load_scenario(S1836, seed=SEED, pol21=True, farm_pilot=True)
    monkeypatch.setenv(F.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(S2035, seed=SEED).state.m43_farm == {}  # env ignored outside 1836
    assert SimulationCore.load_scenario(S1836, seed=SEED).state.m43_farm["country_code"] == "PRU"
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    st = SimulationCore.load_scenario(S1836, seed=SEED).state
    assert st.pol21 and st.m43_farm == {}  # both asked by environment: the older experiment wins, pilot stays OFF


def test_pilot_on_without_orders_changes_nothing_else():
    """Pilot mode alone (all AI running, no pilot order) leaves every simulated array as in the OFF run."""
    off = SimulationCore.load_scenario(S1836, seed=SEED)
    on = SimulationCore.load_scenario(S1836, seed=SEED, farm_pilot=True)
    for _ in range(12):
        for core in (off, on):
            n = int(core.state.country_id.shape[0])
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n)))
            for cmd in cmds:
                assert not (isinstance(cmd, SelectTechCommand) and cmd.tech_id == F.PILOT_TECH.tech_id)
                assert not (isinstance(cmd, ChangePMCommand) and cmd.target_pm_id in F.PM_IDS)
            core.enqueue_commands(cmds)
            core.step_week()
    assert _hash_without_block(on.state) == off.state.compute_state_hash()
    assert on.state.compute_state_hash() != off.state.compute_state_hash()  # the block itself is hashed when ON
    assert on.state.m43_farm["research"]["progress"] == 0.0 and on.state.m43_farm["farms"] == {}


# ----------------------------------------------------------------------------------------------- research
def test_research_uses_the_b_rule_and_refuses_without_change():
    for t in TECH_SPECS:  # the shared core gives the runtime rule exactly
        for era in range(0, 8):
            row = np.zeros(20, dtype=np.int8)
            for p in t.prerequisites[:1]:
                row[p] = 1
            expect = ("TECH_ERA_LOCKED" if t.era > era else
                      "TECH_PREREQ_MISSING" if any(row[p] == 0 for p in t.prerequisites) else None)
            assert research_block_reason(row, era, t.idx) == expect
    assert spec_block_reason(True, 1, 1, ()) == "TECH_ALREADY_OWNED"
    core = _pilot()
    st = core.state
    pru = core.player_country_id
    other = 0 if pru != 0 else 1
    snap = (repr(st.m43_farm), st.country_active_tech_id.tobytes())
    core.enqueue_commands([SelectTechCommand(country_id=other, tech_id=F.PILOT_TECH.tech_id)])
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M43C_OTHER_COUNTRY"]
    assert repr(st.m43_farm) == snap[0]
    core.set_player_country(other)  # Prussia while not the player (AI-run) cannot take it either
    core.enqueue_commands([SelectTechCommand(country_id=pru, tech_id=F.PILOT_TECH.tech_id)])
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M43C_NOT_PLAYER"]
    assert st.m43_farm["research"]["active"] is False


def test_weekly_progress_completion_once_and_no_double_effect():
    core = _pilot()
    st = core.state
    pru = core.player_country_id
    gain = float(st.country_innovation_per_week[pru]) * get_country_research_mult(st, pru)
    assert round(gain, 2) == 205.93
    core.enqueue_commands([SelectTechCommand(country_id=pru, tech_id=F.PILOT_TECH.tech_id)])
    core.step_week()
    assert st.m43_farm["research"]["progress"] == pytest.approx(gain)
    events = []
    weeks = 1
    while not st.m43_farm["research"]["owned"]:
        core.step_week()
        weeks += 1
        events += [e for e in core.last_week_events if e["type"] == "M43C_TECH_COMPLETED"]
    assert weeks == int(np.ceil(F.PILOT_TECH.cost / gain)) == 30
    assert len(events) == 1 and st.m43_farm["research"]["progress"] == F.PILOT_TECH.cost
    owned_row = st.country_tech_owned.tobytes()
    farms_before = [_recipe(st, b) for b in _farms(st, pru)]
    for _ in range(3):
        core.step_week()
        assert not [e for e in core.last_week_events if e["type"] == "M43C_TECH_COMPLETED"]
    assert st.country_tech_owned.tobytes() == owned_row  # the 20 runtime slots are untouched
    assert [_recipe(st, b) for b in _farms(st, pru)] == farms_before  # completion converts no farm
    core.enqueue_commands([SelectTechCommand(country_id=pru, tech_id=F.PILOT_TECH.tech_id)])
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["TECH_ALREADY_OWNED"]


def test_mid_research_save_resume_matches_an_uninterrupted_run(tmp_path):
    a = _pilot()
    pru = a.player_country_id
    a.enqueue_commands([SelectTechCommand(country_id=pru, tech_id=F.PILOT_TECH.tech_id)])
    for _ in range(15):
        a.step_week()
    p = save_simulation(a, tmp_path / "mid.sav")
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert env["__save_format__"] == F.EXPERIMENT_SAVE_FORMAT and env["__experiment__"] == F.EXPERIMENT_TAG
    assert "__save_format__" in env["state"] and env["state"]["m43_farm"]["research"]["active"] is True
    raw = p.read_bytes()
    pol21_ctx = ExperimentContext(True, "scenario_1836", str(a.state.geo_map_id))  # a pol21 session
    off_ctx = context_of(SimulationCore.load_scenario(S1836, seed=SEED))
    for ctx in (None, NO_CONTEXT, off_ctx, pol21_ctx):
        with pytest.raises(SaveLoadError, match="농업 시험판"):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == raw
    b = load_simulation(p, experiment=context_of(a))
    assert b.player_country_id == pru and b.state.compute_state_hash() == a.state.compute_state_hash()
    for _ in range(20):
        a.step_week()
        b.step_week()
    assert a.state.m43_farm["research"]["owned"] and b.state.m43_farm == a.state.m43_farm
    assert b.state.compute_state_hash() == a.state.compute_state_hash()


def test_pilot_context_never_opens_a_pol21_save(tmp_path):
    pol = SimulationCore.load_scenario(S1836, seed=SEED, pol21=True)
    pol.set_player_country(4)
    p = save_simulation(pol, tmp_path / "pol.sav")
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=context_of(_pilot()))


# ----------------------------------------------------------------------------------------------- the method
def test_method_refusals_change_nothing():
    core = _pilot()
    st = core.state
    pru = core.player_country_id
    farm = _farms(st, pru)[0]
    other = next(c for c in range(st.country_id.shape[0]) if c != pru and _farms(st, c))
    other_farm = _farms(st, other)[0]
    mill = next(b for b in range(st.bldg_id.shape[0]) if int(st.region_owner_country_id[st.bldg_region_id[b]]) == pru
                and st.bldg_idx_to_key[b] != F.FARM_KEY)
    before = {b: _recipe(st, b) for b in (farm, other_farm, mill)}
    core.enqueue_commands([
        ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE),  # not researched
        ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_TRADITIONAL),  # nothing to revert
        ChangePMCommand(country_id=pru, facility_id=other_farm, target_pm_id=F.PM_INTENSIVE),  # not Prussia's farm
        ChangePMCommand(country_id=other, facility_id=other_farm, target_pm_id=F.PM_INTENSIVE),  # not Prussia
    ])
    core.step_week()
    assert sorted(r for _c, r in core.last_command_rejections) == sorted(
        ["M43C_NOT_RESEARCHED", "M43C_NOT_INTENSIVE", "UNAUTHORIZED_FACILITY", "M43C_OTHER_COUNTRY"])
    assert {b: _recipe(st, b) for b in before} == before and st.m43_farm["farms"] == {}

    core = _researched()
    st = core.state
    pru = core.player_country_id
    farm, mill = _farms(st, pru)[0], mill
    before = _recipe(st, mill)
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=mill, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M43C_NOT_FARM"] and _recipe(st, mill) == before
    core.set_player_country(other)
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M43C_NOT_PLAYER"] and st.m43_farm["farms"] == {}


def test_switch_twice_stack_and_exact_revert():
    core = _researched()
    st = core.state
    pru = core.player_country_id
    farm = _farms(st, pru)[0]
    orig = _recipe(st, farm)
    g = int(np.nonzero(st.bldg_out_good_ids[farm] == GRAIN)[0][0])
    grain0 = float(st.bldg_out_qty_per_lvl[farm, g])
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    assert core.last_command_rejections == []
    assert int(st.bldg_in_good_ids[farm, 0]) == TOOLS and float(st.bldg_in_qty_per_lvl[farm, 0]) == F.TEST_TOOLS_PER_LEVEL
    assert float(st.bldg_out_qty_per_lvl[farm, g]) == grain0 + F.TEST_GRAIN_BONUS_PER_LEVEL
    on = _recipe(st, farm)
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE),
                           ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id="pm.advanced"),
                           ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id="pm.basic")])
    core.step_week()
    assert sorted(r for _c, r in core.last_command_rejections) == sorted(
        ["M43C_ALREADY_INTENSIVE", "M43C_PILOT_PM_ACTIVE", "M43C_PILOT_PM_ACTIVE"])
    assert _recipe(st, farm) == on
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_TRADITIONAL)])
    core.step_week()
    assert core.last_command_rejections == [] and _recipe(st, farm) == orig and st.m43_farm["farms"] == {}
    assert F.errors(st) == []


def test_same_seed_control_real_consumption_output_and_ledger():
    ctl, run = _researched(), _researched()
    assert ctl.state.compute_state_hash() == run.state.compute_state_hash()
    pru = run.player_country_id
    farm = _farms(run.state, pru)[0]
    lvl = int(run.state.bldg_level[farm])
    run.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)])
    m = int(run.state.region_market_id[run.state.bldg_region_id[farm]])
    for _ in range(4):
        ctl.step_week()
        money0 = run.state.total_system_money()
        run.step_week()
        r = run.state  # closed money: the tool purchases move money, only the named sources/sinks change the total
        assert abs(r.total_system_money() - (money0 + r.tick_money_minted - r.tick_money_burned)) < 1e-4 * max(1.0, money0)
    c, r = ctl.state, run.state
    assert float(r.bldg_min_input_ratio[farm]) == 1.0
    assert float(r.bldg_alloc_in_qty[farm, 0]) == pytest.approx(F.TEST_TOOLS_PER_LEVEL * lvl
                                                                  * float(r.bldg_employment_ratio[farm])
                                                                  * float(r.bldg_efficiency[farm]), rel=1e-6)
    assert float(c.bldg_alloc_in_qty[farm, 0]) == 0.0 and float(c.bldg_input_cost[farm]) == 0.0
    assert float(r.bldg_input_cost[farm]) > 0.0  # the farm really pays for its tools
    assert _grain(r, farm) - _grain(c, farm) == pytest.approx(F.TEST_GRAIN_BONUS_PER_LEVEL * lvl)
    assert float(r.tick_goods_produced[GRAIN]) - float(c.tick_goods_produced[GRAIN]) == pytest.approx(
        F.TEST_GRAIN_BONUS_PER_LEVEL * lvl)
    assert float(r.market_current_price[m, TOOLS]) > float(c.market_current_price[m, TOOLS])  # real demand


def test_shortage_never_gives_a_free_harvest():
    # (1) no money to buy tools: nothing is bought, the farm harvests less than the traditional method
    ctl, run = _researched(), _researched()
    pru = run.player_country_id
    farm = _farms(run.state, pru)[0]
    run.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)])
    ctl.step_week()
    run.step_week()
    for core in (ctl, run):  # same forced condition in both runs: the farm has no spendable cash
        core.state.country_treasury[pru] += float(core.state.bldg_cash_reserve[farm])
        core.state.bldg_cash_reserve[farm] = 0.0
    ctl.step_week()
    run.step_week()
    assert float(run.state.bldg_alloc_in_qty[farm, 0]) == 0.0 and float(run.state.bldg_min_input_ratio[farm]) == 0.0
    assert _grain(run.state, farm) < _grain(ctl.state, farm)
    # (2) market shortage: all nine Prussian farms want more tools than Prussia makes
    ctl, run = _researched(), _researched()
    farms = _farms(run.state, pru)
    assert len(farms) == 9
    run.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=f, target_pm_id=F.PM_INTENSIVE) for f in farms])
    ctl.step_week()
    run.step_week()
    assert run.last_command_rejections == []
    ctl.step_week()
    run.step_week()
    ratios = [float(run.state.bldg_min_input_ratio[f]) for f in farms]
    assert max(ratios) < 1.0
    full = sum(F.TEST_GRAIN_BONUS_PER_LEVEL * int(run.state.bldg_level[f]) for f in farms)
    gain = sum(_grain(run.state, f) for f in farms) - sum(_grain(ctl.state, f) for f in farms)
    assert gain < full
    assert gain < 0.0  # in the first short week the converted farms harvest less than the traditional ones
    meat = GOOD_ID_BY_CODE["goods.meat"]
    for f in farms:  # the other outputs shrink with the bought share as well: nothing grows for free
        s = int(np.nonzero(run.state.bldg_out_good_ids[f] == meat)[0][0])
        assert float(run.state.bldg_prev_tick_actual_output[f, s]) < float(ctl.state.bldg_prev_tick_actual_output[f, s])


def test_reload_after_switch_does_not_apply_twice_and_tampering_is_refused(tmp_path):
    core = _researched()
    st = core.state
    pru = core.player_country_id
    farm = _farms(st, pru)[0]
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    on = _recipe(st, farm)
    p = save_simulation(core, tmp_path / "on.sav")
    b = load_simulation(p, experiment=context_of(core))
    assert _recipe(b.state, farm) == on and b.state.compute_state_hash() == st.compute_state_hash()
    b.step_week()
    assert _recipe(b.state, farm) == on
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    raw = env["state"]["bldg_out_qty_per_lvl"]
    arr = np.frombuffer(raw["data"], dtype=raw["dtype"]).reshape(raw["shape"]).copy()
    g = int(np.nonzero(st.bldg_out_good_ids[farm] == GRAIN)[0][0])
    arr[farm, g] += F.TEST_GRAIN_BONUS_PER_LEVEL  # the bonus applied a second time
    raw["data"] = arr.tobytes()
    bad = tmp_path / "double.sav"
    bad.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    with pytest.raises(SaveLoadError, match="이중 적용"):
        load_simulation(bad, experiment=context_of(core))


# ----------------------------------------------------------------------------------------------- entry point
def _window(monkeypatch, on: bool):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if on:
        monkeypatch.setenv(F.ENV_FLAG, "1")
    from game.ui.main_window import MainWindow

    return MainWindow("data/scenario_1836.json", player_country_id=4, start_worker=False)


def _wait(app, cond, secs=60.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


def test_real_window_research_save_resume_complete_switch(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    try:
        worker = w.worker
        pru = 4
        assert worker._core.state.m43_farm["country_code"] == "PRU" and F.pilot_country(worker._core.state) == pru
        diff = worker._execute_one_week(True, 1, pru)
        w._on_state_diff(diff)
        sp = w.space_agency_panel
        rows = [sp._tech_table.item(i, 0).data(256) for i in range(sp._tech_table.rowCount())]
        assert rows[:20] == [t.tech_id for t in TECH_SPECS] and rows[20] == F.PILOT_TECH.tech_id
        sp._tech_table.setCurrentCell(19, 0)  # a runtime 1836 tech: locked, button off, reason shown
        assert not sp._tech_btn.isEnabled() and "시대" in sp._tech_lock_lbl.text()
        sp._tech_table.setCurrentCell(20, 0)
        assert sp._tech_btn.isEnabled()
        # the farm button: visible in the pilot, the click before research is refused with a Korean reason
        ri = w.region_inspector
        ri._tabs.setCurrentIndex(1)  # the player opens the "건물·PM" tab
        farm = _farms(worker._core.state, pru)[0]
        ri.set_selected_region(int(worker._core.state.bldg_region_id[farm]))
        row = next(i for i in range(ri._bldg_table.rowCount()) if ri._bldg_table.item(i, 0).data(256).bldg_id == farm)
        ri._bldg_table.setCurrentCell(row, 0)
        assert ri._btn_farm_pilot.isVisibleTo(ri) and "연구" in ri._btn_farm_pilot.toolTip()
        msgs = []
        worker.status_message.connect(msgs.append)
        ri._btn_farm_pilot.click()
        sp._tech_btn.click()  # player selects the pilot research in the research window
        diff = worker._execute_one_week(True, 1, pru)
        w._on_state_diff(diff)
        assert any("농장 생산 방식 거부" in m and "연구" in m for m in msgs)
        st = worker._core.state
        assert st.m43_farm["research"]["active"] and diff.player.active_tech_name == F.PILOT_TECH.name
        before = _recipe(st, farm)
        assert before[0] == np.full(4, -1, dtype=st.bldg_in_good_ids.dtype).tobytes()
        for _ in range(13):
            w._on_state_diff(worker._execute_one_week(True, 1, pru))
        prog = st.m43_farm["research"]["progress"]
        # save and load through the worker's own thread loop
        path = tmp_path / "pilot_mid.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        h = worker._core.state.compute_state_hash()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        assert worker._core is not None and worker._core.state.compute_state_hash() == h
        assert worker._core.state.m43_farm["research"]["progress"] == prog and worker.player_country_id == pru
        st = worker._core.state
        weeks = 0
        while not st.m43_farm["research"]["owned"]:
            diff = worker._execute_one_week(True, 1, pru)
            weeks += 1
        w._on_state_diff(diff)
        assert weeks == 16 and any("인클로저" in a.message for a in diff.alerts)
        assert _recipe(st, farm) == before  # completion changes no farm by itself
        ri.set_selected_region(int(st.bldg_region_id[farm]))
        ri._bldg_table.setCurrentCell(row, 0)
        assert "집약 농법" in ri._btn_farm_pilot.toolTip()
        ri._btn_farm_pilot.click()  # the player switches this one farm
        diff = worker._execute_one_week(True, 1, pru)
        w._on_state_diff(diff)
        assert int(st.bldg_in_good_ids[farm, 0]) == TOOLS and st.m43_farm["farms"]
        for _ in range(2):
            diff = worker._execute_one_week(True, 1, pru)
        assert float(st.bldg_alloc_in_qty[farm, 0]) > 0.0 and float(st.bldg_input_cost[farm]) > 0.0
        w._on_state_diff(diff)
        b = next(x for x in diff.regions if x.region_id == int(st.bldg_region_id[farm])).buildings
        assert next(x for x in b if x.bldg_id == farm).pilot_pm == "intensive"
        ri._bldg_table.setCurrentCell(row, 0)
        assert ri._bldg_table.item(row, 3).text() == "집약(시험)"
        ri._btn_farm_pilot.click()  # and switches it back
        worker._execute_one_week(True, 1, pru)
        assert _recipe(st, farm) == before and st.m43_farm["farms"] == {}
    finally:
        w.close()


def test_real_window_without_switch_has_no_pilot(monkeypatch):
    w = _window(monkeypatch, on=False)
    try:
        diff = w.worker._execute_one_week(True, 1, 4)
        w._on_state_diff(diff)
        assert diff.farm_pilot is None and w.worker._core.state.m43_farm == {}
        assert len(diff.space_agency.techs) == 20
        w.region_inspector._tabs.setCurrentIndex(1)
        assert w.region_inspector._btn_pm.isVisibleTo(w.region_inspector)  # the tab is shown ...
        assert not w.region_inspector._btn_farm_pilot.isVisibleTo(w.region_inspector)  # ... without the pilot button
    finally:
        w.close()


# ------------------------------------------------------------------- ETS-M43-C-FARM-OWNER-FIX (P1, owner change)
from game.core.commands import ReleaseRegionCommand, ResolveIndependenceCommand  # noqa: E402

BRANDENBURG_UID = 651  # the farm of the Windows review


def _uid_row(st, uid: int) -> int:
    return int(np.nonzero(st.bldg_uid == uid)[0][0])


def _switched(seed: int = SEED, extra: bool = True) -> tuple[SimulationCore, int, tuple, int]:
    """Researched pilot with Brandenburg (and, if extra, a second Prussian farm) switched to intensive."""
    core = _researched(seed)
    st = core.state
    pru = core.player_country_id
    farm = _uid_row(st, BRANDENBURG_UID)
    orig = _recipe(st, farm)
    other = next(f for f in _farms(st, pru) if int(st.bldg_region_id[f]) != int(st.bldg_region_id[farm]))
    cmds = [ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)]
    if extra:
        cmds.append(ChangePMCommand(country_id=pru, facility_id=other, target_pm_id=F.PM_INTENSIVE))
    core.enqueue_commands(cmds)
    core.step_week()
    assert core.last_command_rejections == []
    return core, farm, orig, other


def test_owner_change_by_release_restores_before_the_new_owner_produces_or_pays():
    ctl, farm, orig, other = _switched()
    run, _f, _o, _x = _switched()
    st, cs = run.state, ctl.state
    pru = run.player_country_id
    r = int(st.bldg_region_id[farm])
    ctl.step_week()
    run.step_week()
    paid_before = float(st.bldg_input_cost[farm])
    assert paid_before > 0.0 and paid_before == float(cs.bldg_input_cost[farm])  # earlier payment is the same
    other_on = _recipe(st, other)
    run.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(r,), release_type="INDEPENDENT")])
    money0 = st.total_system_money()
    ctl.step_week()
    run.step_week()
    new_owner = int(st.region_owner_country_id[r])
    assert new_owner != pru and int(cs.region_owner_country_id[r]) == pru
    # restored in the very week of the change, before stage 3 orders and stage 5 production of the new owner
    assert _recipe(st, farm) == orig and str(BRANDENBURG_UID) not in st.m43_farm["farms"]
    assert float(st.bldg_alloc_in_qty[farm, 0]) == 0.0 and float(st.bldg_input_cost[farm]) == 0.0
    assert abs(st.total_system_money() - (money0 + st.tick_money_minted - st.tick_money_burned)) < 1e-4 * money0
    ev = [e for e in run.last_week_events if e["type"] == "M43C_FARM_RESTORED"]
    assert len(ev) == 1 and ev[0]["bldg_uid"] == BRANDENBURG_UID and ev[0]["new_owner_id"] == new_owner
    # the same-country control keeps paying for its tools; the other Prussian pilot farm is untouched
    assert float(cs.bldg_alloc_in_qty[farm, 0]) > 0.0 and _recipe(cs, farm) != orig
    assert _recipe(st, other) == other_on and str(int(st.bldg_uid[other])) in st.m43_farm["farms"]
    assert float(st.bldg_alloc_in_qty[other, 0]) > 0.0
    for _ in range(2):
        run.step_week()
        assert not [e for e in run.last_week_events if e["type"] == "M43C_FARM_RESTORED"]  # once only
        assert float(st.bldg_input_cost[farm]) == 0.0 and _recipe(st, farm) == orig
    assert F.errors(st) == []


def test_other_owner_routes_province_release_split_and_crisis_resolution():
    # (a) release by provinces covering the whole region: the same hook restores
    core, farm, orig, _o = _switched(extra=False)
    st = core.state
    pru = core.player_country_id
    r = int(st.bldg_region_id[farm])
    provs = tuple(int(u) for u in st.province_uid[st.province_region_id == r])
    assert len(provs) == 3
    core.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(), province_ids=provs,
                                                release_type="INDEPENDENT")])
    core.step_week()
    assert core.last_command_rejections == [] and int(st.region_owner_country_id[st.bldg_region_id[farm]]) != pru
    assert _recipe(st, farm) == orig and st.m43_farm["farms"] == {} and float(st.bldg_input_cost[farm]) == 0.0
    # (b) a partial split release leaves the farm (buildings stay in the parent region) with Prussia: unchanged
    core, farm, orig, _o = _switched(extra=False)
    st = core.state
    on = _recipe(st, farm)
    r = int(st.bldg_region_id[farm])
    core.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(), province_ids=provs[:1],
                                                release_type="INDEPENDENT")])
    core.step_week()
    assert core.last_command_rejections == [] and int(st.region_owner_country_id[st.bldg_region_id[farm]]) == pru
    assert int(st.region_id.shape[0]) > r and _recipe(st, farm) == on and float(st.bldg_alloc_in_qty[farm, 0]) > 0.0
    assert not [e for e in core.last_week_events if e["type"] == "M43C_FARM_RESTORED"]
    # (c) peaceful independence after a crisis. Forced setup: 1836 opens no crisis on Earth regions, so the
    # crisis record is injected; the release itself is the game's own resolution path.
    core, farm, orig, _o = _switched(extra=False)
    st = core.state
    r = int(st.bldg_region_id[farm])
    st.independence_crises.append({"region_id": r, "region_name": "test", "country_id": pru, "country_tag": "PRU",
                                   "will_w": 0.9, "capability_k": 0.9, "opened_week": int(st.current_week), "stage": 1})
    core.enqueue_commands([ResolveIndependenceCommand(country_id=pru, region_id=r, choice="PEACEFUL_INDEPENDENCE")])
    core.step_week()
    assert core.last_command_rejections == [] and int(st.region_owner_country_id[r]) != pru
    assert _recipe(st, farm) == orig and st.m43_farm["farms"] == {} and float(st.bldg_input_cost[farm]) == 0.0
    assert len([e for e in core.last_week_events if e["type"] == "M43C_FARM_RESTORED"]) == 1


def test_return_to_the_pilot_country_does_not_switch_back_by_itself_and_reswitch_is_one_effect():
    core, farm, orig, _o = _switched(extra=False)
    st = core.state
    pru = core.player_country_id
    r = int(st.bldg_region_id[farm])
    core.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(r,), release_type="INDEPENDENT")])
    core.step_week()
    assert _recipe(st, farm) == orig
    # Forced setup: the game has no route that gives a region back, so the owner is set back directly.
    st.region_owner_country_id[r] = pru
    st.region_market_id[r] = int(st.region_market_id[int(st.bldg_region_id[_farms(st, pru)[0]])]) \
        if _farms(st, pru) else int(st.region_market_id[r])
    for _ in range(2):
        core.step_week()
    assert _recipe(st, farm) == orig and st.m43_farm["farms"] == {}  # nothing comes back by itself
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=farm, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    g = int(np.nonzero(st.bldg_out_good_ids[farm] == GRAIN)[0][0])
    base = np.frombuffer(orig[2], dtype=np.float64)
    assert float(st.bldg_out_qty_per_lvl[farm, g]) == float(base[g]) + F.TEST_GRAIN_BONUS_PER_LEVEL  # once
    assert float(st.bldg_in_qty_per_lvl[farm, 0]) == F.TEST_TOOLS_PER_LEVEL


def test_pilot_off_release_is_unchanged():
    core = SimulationCore.load_scenario(S1836, seed=SEED)
    st = core.state
    farm = _uid_row(st, BRANDENBURG_UID)
    r = int(st.bldg_region_id[farm])
    before = _recipe(st, farm)
    core.enqueue_commands([ReleaseRegionCommand(country_id=4, region_ids=(r,), release_type="INDEPENDENT")])
    core.step_week()
    rel = [e for e in core.last_week_events if e["type"] == "SUBJECT_RELEASED"]
    assert len(rel) == 1 and "m43c_farms_restored" not in rel[0]
    assert not [e for e in core.last_week_events if e["type"].startswith("M43C")]
    assert _recipe(st, farm) == before and st.m43_farm == {}


def test_save_written_before_the_fix_is_restored_on_read_only_and_damage_fails_closed(tmp_path, monkeypatch):
    """A 4303 save of the first candidate (no owner hook) can hold a pilot farm already owned by another
    country. Its record is verified byte for byte, so loading puts back the exact pre-switch recipe in
    memory (with a load warning); the file is never written. A damaged record is refused."""
    core, farm, orig, _o = _switched(extra=False)
    st = core.state
    pru = core.player_country_id
    r = int(st.bldg_region_id[farm])
    with monkeypatch.context() as m:  # emulate the first candidate: no owner hook anywhere
        m.setattr(F, "reconcile_owners", lambda _state: [])
        core.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(r,), release_type="INDEPENDENT")])
        core.step_week()
        core.step_week()
        assert str(BRANDENBURG_UID) in st.m43_farm["farms"] and float(st.bldg_input_cost[farm]) > 0.0
        path = save_simulation(core, tmp_path / "before_fix.sav")
    raw = path.read_bytes()
    ctx = context_of(_pilot())
    loaded = load_simulation(path, experiment=ctx)
    lst = loaded.state
    assert path.read_bytes() == raw
    assert _recipe(lst, farm) == orig and lst.m43_farm["farms"] == {}
    assert any("UID 651" in w for w in loaded.load_warnings)
    assert int(lst.region_owner_country_id[r]) != pru and loaded.player_country_id == pru
    loaded.step_week()
    assert float(lst.bldg_alloc_in_qty[farm, 0]) == 0.0 and float(lst.bldg_input_cost[farm]) == 0.0
    # damaged record (recipe no longer what the switch wrote): refused, file untouched
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(raw), raw=False)
    env["state"]["m43_farm"]["farms"][str(BRANDENBURG_UID)]["after_out_qty"][0] += 1.0
    bad = tmp_path / "damaged.sav"
    bad.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    braw = bad.read_bytes()
    with pytest.raises(SaveLoadError, match="전환 기록과 다릅니다"):
        load_simulation(bad, experiment=ctx)
    assert bad.read_bytes() == braw


def test_real_window_release_then_save_resume_cost_and_screen_agree(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    try:
        worker = w.worker
        pru = 4
        st = worker._core.state
        farm = _uid_row(st, BRANDENBURG_UID)
        r = int(st.bldg_region_id[farm])
        orig = _recipe(st, farm)
        worker.enqueue_command(SelectTechCommand(country_id=pru, tech_id=F.PILOT_TECH.tech_id))
        while not st.m43_farm["research"]["owned"]:
            diff = worker._execute_one_week(True, 1, pru)
        w._on_state_diff(diff)
        ri = w.region_inspector
        ri._tabs.setCurrentIndex(1)
        ri.set_selected_region(r)
        row = next(i for i in range(ri._bldg_table.rowCount()) if ri._bldg_table.item(i, 0).data(256).bldg_id == farm)
        ri._bldg_table.setCurrentCell(row, 0)
        ri._btn_farm_pilot.click()
        w._on_state_diff(worker._execute_one_week(True, 1, pru))
        w._on_state_diff(worker._execute_one_week(True, 1, pru))
        assert ri._bldg_table.item(row, 3).text() == "집약(시험)" and float(st.bldg_input_cost[farm]) > 0.0
        # The real engine release command goes into the worker's command queue (the queue every panel uses).
        # No screen offers an Earth region for release (the politics panel lists space regions only).
        assert w.politics_panel._rel_region_combo.findData(r) < 0
        worker.enqueue_command(ReleaseRegionCommand(country_id=pru, region_ids=(r,), release_type="INDEPENDENT"))
        diff = worker._execute_one_week(True, 1, pru)
        w._on_state_diff(diff)
        assert int(st.region_owner_country_id[r]) != pru
        assert any("전환 전 농법" in a.message for a in diff.alerts)
        assert _recipe(st, farm) == orig and float(st.bldg_input_cost[farm]) == 0.0  # right after the change
        # save and load through the worker thread, then the next week: engine, cost and screen agree
        path = tmp_path / "released.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        st = worker._core.state
        assert not any("UID" in x for x in worker._core.load_warnings)  # nothing left to repair in a fixed save
        diff = worker._execute_one_week(True, 1, pru)
        w._on_state_diff(diff)
        assert _recipe(st, farm) == orig and st.m43_farm["farms"] == {}
        assert float(st.bldg_alloc_in_qty[farm, 0]) == 0.0 and float(st.bldg_input_cost[farm]) == 0.0
        b = next(x for x in next(x for x in diff.regions if x.region_id == r).buildings if x.bldg_id == farm)
        assert b.active_pm == 0 and b.pilot_pm == ""
        ri.set_selected_region(r)
        row = next(i for i in range(ri._bldg_table.rowCount()) if ri._bldg_table.item(i, 0).data(256).bldg_id == farm)
        assert ri._bldg_table.item(row, 3).text() == "기본"  # the screen says basic and the engine buys no tools
        assert _grain(st, farm) == pytest.approx(65.0 * float(st.bldg_prev_tick_actual_output[farm, 2]) / 55.0)
    finally:
        w.close()


# --------------------------------------------------- ETS-M43-C-FARM-SAVE-VALIDATION (pre-switch record proof)
def _owner_mismatch_save(tmp_path, monkeypatch):
    """A 4303 save of the first candidate: Brandenburg (uid 651) intensive and already owned by another
    country (no owner hook), plus a second Prussian pilot farm that never left."""
    core, farm, orig, other = _switched(extra=True)
    st = core.state
    r = int(st.bldg_region_id[farm])
    with monkeypatch.context() as m:
        m.setattr(F, "reconcile_owners", lambda _state: [])
        core.enqueue_commands([ReleaseRegionCommand(country_id=core.player_country_id, region_ids=(r,),
                                                    release_type="INDEPENDENT")])
        core.step_week()
        path = save_simulation(core, tmp_path / "mismatch.sav")
    return core, farm, orig, other, path


def _rewrite(path, out, fn):
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    fn(env["state"])
    out.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return out


def _set(key, i, v):
    return lambda rec: rec[key].__setitem__(i, v)


BAD_RECORDS = {
    "value_1e9": _set("orig_out_qty", 1, 1e9),
    "nan": _set("orig_out_qty", 1, float("nan")),
    "negative": _set("orig_out_qty", 2, -5.0),
    "infinite_input": _set("orig_in_qty", 3, float("inf")),
    "input_before_switch": _set("orig_in_ids", 0, 5),  # the formal switch only takes farms without inputs
    "all_zero_same_length": lambda rec: rec.__setitem__("orig_out_qty", [0.0, 0.0, 0.0, 0.0]),
    "grain_changed": lambda rec: rec["orig_out_qty"].__setitem__(rec["grain_slot"], rec["orig_out_qty"][rec["grain_slot"]] + 5.0),
    "bool_id": _set("orig_in_ids", 1, True),
    "text_qty": _set("orig_out_qty", 0, "65"),
    "long_list": lambda rec: rec["orig_out_qty"].append(0.0),
    "extra_field": lambda rec: rec.__setitem__("note", 1),
    "missing_field": lambda rec: rec.pop("tools_slot"),
    "grain_slot": lambda rec: rec.__setitem__("grain_slot", rec["grain_slot"] + 1),
    "tools_slot": lambda rec: rec.__setitem__("tools_slot", 2),
    "since_future": lambda rec: rec.__setitem__("since_week", rec["since_week"] + 100),
    "since_before_research": lambda rec: rec.__setitem__("since_week", 0),
    "after_matches_bad_orig": lambda rec: (rec["orig_out_qty"].__setitem__(1, 7.0), rec["after_out_qty"].__setitem__(1, 7.0)),
}


@pytest.mark.parametrize("name", sorted(BAD_RECORDS))
def test_damaged_pre_switch_record_is_refused_before_any_restore(tmp_path, monkeypatch, name):
    core, _farm, _orig, _other, path = _owner_mismatch_save(tmp_path, monkeypatch)
    ctx = context_of(_pilot())

    def bad(state):
        BAD_RECORDS[name](state["m43_farm"]["farms"][str(BRANDENBURG_UID)])

    p = _rewrite(path, tmp_path / f"bad_{name}.sav", bad)
    raw = p.read_bytes()
    with pytest.raises(SaveLoadError, match="농업 시험판"):
        load_simulation(p, experiment=ctx)
    assert p.read_bytes() == raw  # never written


def test_state_recipe_out_of_step_with_a_sound_record_is_refused(tmp_path, monkeypatch):
    """Current recipe consistency: the farm's arrays must be exactly what the switch wrote."""
    core, farm, _orig, _other, path = _owner_mismatch_save(tmp_path, monkeypatch)
    ctx = context_of(_pilot())

    def arrays(state):
        raw = state["bldg_in_qty_per_lvl"]
        a = np.frombuffer(raw["data"], dtype=raw["dtype"]).reshape(raw["shape"]).copy()
        a[farm, 0] = 3.0  # tools per level no longer the switch's coefficient
        raw["data"] = a.tobytes()

    def pm_week(state):
        raw = state["bldg_pm_last_changed_week"]
        a = np.frombuffer(raw["data"], dtype=raw["dtype"]).reshape(raw["shape"]).copy()
        a[farm] += 1
        raw["data"] = a.tobytes()

    for name, fn in (("arrays", arrays), ("pm_week", pm_week)):
        p = _rewrite(path, tmp_path / f"{name}.sav", fn)
        raw = p.read_bytes()
        with pytest.raises(SaveLoadError, match="농업 시험판"):
            load_simulation(p, experiment=ctx)
        assert p.read_bytes() == raw


def test_sound_saves_still_load_exactly(tmp_path, monkeypatch):
    # the pre-fix owner-mismatch save: restored from its proved record, the other pilot farm untouched
    core, farm, orig, other, path = _owner_mismatch_save(tmp_path, monkeypatch)
    other_on = _recipe(core.state, other)
    raw = path.read_bytes()
    loaded = load_simulation(path, experiment=context_of(_pilot()))
    assert path.read_bytes() == raw
    st = loaded.state
    assert _recipe(st, farm) == orig and _recipe(st, other) == other_on
    assert list(st.m43_farm["farms"]) == [str(int(st.bldg_uid[other]))]
    # a normal pilot save (no owner change) round-trips byte for byte in state
    run, farm, _o, other = _switched()
    p = save_simulation(run, tmp_path / "normal.sav")
    back = load_simulation(p, experiment=context_of(run))
    assert back.state.compute_state_hash() == run.state.compute_state_hash() and back.load_warnings == []
    # revert after the record was proved and saved: exact original recipe
    back.enqueue_commands([ChangePMCommand(country_id=back.player_country_id, facility_id=farm,
                                           target_pm_id=F.PM_TRADITIONAL)])
    back.step_week()
    assert back.last_command_rejections == [] and _recipe(back.state, farm) == _o


def test_switch_rule_is_shared_and_refuses_bad_current_recipes():
    """The engine switch and the save check use the same rule: a farm with an input, a non-finite or a
    negative quantity is not switched (refused, unchanged)."""
    core = _researched()
    st = core.state
    pru = core.player_country_id
    farms = _farms(st, pru)
    st.bldg_out_qty_per_lvl[farms[0], 1] = float("nan")  # forced bad current recipes
    st.bldg_in_good_ids[farms[1], 2] = np.int16(TOOLS)
    st.bldg_out_qty_per_lvl[farms[2], 3] = -1.0
    before = [_recipe(st, f) for f in farms[:3]]
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=f, target_pm_id=F.PM_INTENSIVE)
                           for f in farms[:3]])
    core.step_week()
    assert sorted(r for _c, r in core.last_command_rejections) == ["M43C_RECIPE_NOT_TRADITIONAL"] * 3
    assert [_recipe(st, f) for f in farms[:3]] == before and st.m43_farm["farms"] == {}
    good = farms[3]
    g = int(np.nonzero(st.bldg_out_good_ids[good] == GRAIN)[0][0])
    o = [float(x) for x in st.bldg_out_qty_per_lvl[good]]
    want = F.switch_result([int(x) for x in st.bldg_in_good_ids[good]], [float(x) for x in st.bldg_in_qty_per_lvl[good]],
                           o, [int(x) for x in st.bldg_out_good_ids[good]], st.m43_farm["coeff"])
    core.enqueue_commands([ChangePMCommand(country_id=pru, facility_id=good, target_pm_id=F.PM_INTENSIVE)])
    core.step_week()
    rec = st.m43_farm["farms"][str(int(st.bldg_uid[good]))]
    assert (rec["after_in_ids"], rec["after_in_qty"], rec["after_out_qty"], rec["grain_slot"]) == want
    assert rec["orig_out_qty"] == o and rec["orig_out_qty"][g] + F.TEST_GRAIN_BONUS_PER_LEVEL == want[2][g]
    assert F.errors(st) == []
