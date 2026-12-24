"""ETS-M5B-AI-SUPPLY-R1 (game.ai.supply_growth): OFF by default and without a trace; ON it changes only what the AI asks for, is recorded
in the game, kept in its own save, and may run with or without the power rules. docs/m5b_power_ai_supply_r1_report.md."""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (engine before game.space)
from game.ai import supply_growth as G
from game.ai.controller import evaluate_all_ai_countries
from game.ai.layers import _diagnose_space_colony, _is_space_node_in_crisis, evaluate_l1_emergency, evaluate_l2_economy
from game.ai.profiles import DEFAULT_PROFILE
from game.core.constants import LOCAL_ELECTRICITY, LOCAL_OXYGEN, LOCAL_THERMAL, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, validate_loaded_state
from game.space import settlement as S

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
S2035 = ROOT / "data" / "scenario_2035.json"
BOTH = "MINE+OXYGEN"
MOON = "luna_shackleton"
SP_ICE = G.ICE - STOCKPILE_OFFSET


def _core(supply: str | None = BOTH, seed: int = 42, **kw) -> SimulationCore:
    core = SimulationCore.load_scenario(S2035, seed=seed, m5b_ai_supply=supply, **kw)
    core.set_player_country(0)
    return core


def _weeks(core, n: int, ai: bool = True) -> None:
    for _ in range(n):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(6))))
        core.step_week()


@pytest.fixture(scope="module")
def grown():
    core = _core()
    _weeks(core, 30)
    return core


def _mine(st, code: str = MOON) -> int:
    r = st.region_code_to_idx[code]
    return next(int(b) for b in np.flatnonzero(st.bldg_region_id == r) if G.ICE in st.bldg_out_good_ids[b])


def _view(core, **changes):
    """The snapshot with some arrays replaced: {name: {index: value}}."""
    snap = core.create_snapshot()
    new = {}
    for name, cells in changes.items():
        arr = getattr(snap, name).copy()
        for at, value in cells.items():
            arr[at] = value
        new[name] = arr
    return dataclasses.replace(snap, **new)


# ------------------------------------------------------------------------------------------------ OFF, switching on
def test_off_is_the_default_and_leaves_no_trace(monkeypatch, tmp_path):
    monkeypatch.delenv(G.ENV_FLAG, raising=False)
    core = _core(None)
    snap = core.create_snapshot()
    assert core.state.m5b_ai_supply == {} and snap.ai_supply == () and snap.bldg_power_need.size == 0 and context_of(core) == NO_CONTEXT
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(save_simulation(core, tmp_path / "off.sav").read_bytes()), raw=False)
    assert "m5b_ai_supply" not in env and env["__save_format__"] == 6


def test_the_flag_is_read_once_when_a_2035_game_starts(monkeypatch):
    monkeypatch.setenv(G.ENV_FLAG, "OXYGEN+MINE")
    core = _core(None)
    assert G.parts(core.state) == ("MINE", "OXYGEN") and G.parts(_core("").state) == ()
    monkeypatch.delenv(G.ENV_FLAG)
    assert G.parts(core.state) == ("MINE", "OXYGEN") and validate_loaded_state(core.state) == []


@pytest.mark.parametrize("scenario", ["scenario_1957.json", "m1_scenario.json", "scenario_1836.json"])
def test_other_scenarios_never_get_it(monkeypatch, scenario):
    monkeypatch.setenv(G.ENV_FLAG, BOTH)
    assert SimulationCore.load_scenario(ROOT / "data" / scenario).state.m5b_ai_supply == {}
    with pytest.raises(G.AiSupplyError, match="2035 시나리오에서만"):
        SimulationCore.load_scenario(ROOT / "data" / scenario, m5b_ai_supply=BOTH)


@pytest.mark.parametrize("text", ["MINE+MINE", "mine", "MINE+", "P", "MINE,OXYGEN"])
def test_an_unknown_setting_is_refused(text):
    with pytest.raises(G.AiSupplyError, match="중에서 고릅니다"):
        _core(text)


def test_only_the_power_rules_may_run_beside_it():
    core = _core(m5b_power=True)
    assert core.state.m5b_power and core.state.m5b_ai_supply and validate_loaded_state(core.state) == []
    with pytest.raises(G.AiSupplyError, match="다른 시험 설정"):
        _core(m5b_settlement=S.START_VARIANT)


# ------------------------------------------------------------------------------------------------ only the AI's wishes
def test_without_ai_the_game_is_the_same_but_for_the_mark():
    off, on = _core(None), _core()
    _weeks(off, 30, ai=False)
    _weeks(on, 30, ai=False)
    assert on.get_state_hash() != off.get_state_hash()
    on.state.m5b_ai_supply = {}
    assert on.get_state_hash() == off.get_state_hash()


def test_the_made_quantity_is_the_engines(grown, monkeypatch):
    """What the AI adds up from the snapshot is what stage 5 really puts out a week, for ice and for oxygen."""
    import game.core.engine as E

    seen = {}
    real = E.stage5_finalize_production

    def stage5(st):
        before = st.tick_goods_produced.copy()
        real(st)
        seen["made"] = st.tick_goods_produced - before

    core = _core()
    _weeks(core, 10)
    monkeypatch.setattr(E, "stage5_finalize_production", stage5)
    core.step_week()
    snap = core.create_snapshot()
    every = np.arange(snap.bldg_ids.shape[0])
    assert G._made(snap, every, G.ICE).sum() == pytest.approx(seen["made"][G.ICE], rel=1e-5) and seen["made"][G.ICE] > 0


def test_the_mine_grows_past_four_only_while_everything_is_there(grown):
    st, b = grown.state, _mine(grown.state)
    r = int(st.bldg_region_id[b])
    power = float(st.bldg_power_req_per_lvl[b])
    fine = dict(bldg_level={b: 4}, bldg_min_input_ratio={b: 1.0}, region_stockpile={(r, SP_ICE): 100.0},
                region_local_goods={(r, LOCAL_ELECTRICITY, 0): 360.0, (r, LOCAL_ELECTRICITY, 1): 360.0 - power})
    assert G.mine_blocked_by(_view(grown, **fine), b, 10.0) == ""
    assert G.mine_blocked_by(_view(grown, **fine), b, 0.0) == "supplied"
    full = float(st.region_stockpile_max[r, SP_ICE])
    assert G.mine_blocked_by(_view(grown, **{**fine, "region_stockpile": {(r, SP_ICE): full}}), b, 10.0) == "supplied"
    assert G.mine_blocked_by(_view(grown, **{**fine, "bldg_min_input_ratio": {b: 0.79}}), b, 10.0) == "inputs"
    dark = {(r, LOCAL_ELECTRICITY, 0): 360.0, (r, LOCAL_ELECTRICITY, 1): 360.5 - power}
    assert G.mine_blocked_by(_view(grown, **{**fine, "region_local_goods": dark}), b, 10.0) == "power"


def test_a_full_store_counts_with_no_more_than_the_base_needs(grown):
    st = grown.state
    ceres = _mine(st, "asteroid_ceres")
    r = int(st.bldg_region_id[ceres])
    open_, full = (G.ice_wanted(_view(grown, region_stockpile={(r, SP_ICE): x})) for x in (0.0, float(st.region_stockpile_max[r, SP_ICE])))
    snap = grown.create_snapshot()
    own = np.flatnonzero(snap.bldg_region_id == r)
    made = G._made(snap, own, G.ICE).sum()
    need = float((np.where(st.bldg_in_good_ids[own] == G.ICE, st.bldg_in_qty_per_lvl[own], 0.0).sum(1) * st.bldg_level[own] * st.bldg_employment_ratio[own]).sum())
    assert made > need > 0.0 and full - open_ == pytest.approx(made - need, rel=1e-5)


def test_psyches_metal_mine_keeps_its_stop(grown):
    st = grown.state
    r = st.region_code_to_idx["asteroid_psyche"]
    metal = next(int(b) for b in np.flatnonzero(st.bldg_region_id == r) if st.bldg_idx_to_key[b] == "building.space_isru_plant")
    assert not G.digs_ice(grown.create_snapshot(), metal)


@pytest.mark.parametrize("supply, people_use, crisis", [(None, 100.0, True), (BOTH, 100.0, False), (BOTH, 1e9, True)])
def test_a_low_tank_is_a_crisis_only_if_less_is_made_than_used(supply, people_use, crisis):
    core = _core(supply)
    _weeks(core, 10)
    r = core.state.region_code_to_idx[MOON]
    goods = {(r, lg, 3): 0.0 for lg in (LOCAL_ELECTRICITY, LOCAL_THERMAL, LOCAL_OXYGEN, 1)}
    snap = _view(core, region_stockpile={(r, 10): 0.15 * float(core.state.region_stockpile_max[r, 10])},
                 region_local_goods={**goods, (r, LOCAL_OXYGEN, 1): people_use})
    found, modules, _urgent = _diagnose_space_colony(snap, r)
    assert found is crisis and _is_space_node_in_crisis(snap, r) is crisis
    assert ("life_support" in modules) <= crisis


@pytest.mark.parametrize("supply, short_of, halved", [(None, LOCAL_OXYGEN, True), (BOTH, LOCAL_OXYGEN, False), (BOTH, LOCAL_ELECTRICITY, True)])
def test_the_ice_mine_is_not_halved_for_want_of_oxygen(supply, short_of, halved):
    core = _core(supply)
    _weeks(core, 10)
    st, b = core.state, _mine(core.state)
    r = int(st.bldg_region_id[b])
    snap = _view(core, region_local_goods={(r, lg, 3): 0.5 if lg == short_of else 0.0 for lg in (LOCAL_ELECTRICITY, LOCAL_THERMAL, LOCAL_OXYGEN)},
                 bldg_throttle={b: 1.0})
    cut = {int(c.facility_id) for c in evaluate_l1_emergency(snap, int(st.region_owner_country_id[r]))
           if getattr(c, "target_pm_id", "") == "pm.tier3_throttle_50"}
    assert (b in cut) is halved


@pytest.mark.parametrize("supply, target", [(None, None), (BOTH, "building.space_reactor")])
def test_a_mine_held_up_by_power_lets_the_reactor_grow(supply, target):
    """The reactor of a base with enough electricity today is enlarged only because the wanted mine level would not fit."""
    core = _core(supply)
    _weeks(core, 10)
    st, b = core.state, _mine(core.state)
    r = int(st.bldg_region_id[b])
    c = int(st.region_owner_country_id[r])
    reactor = next(int(x) for x in np.flatnonzero(st.bldg_region_id == r) if st.bldg_idx_to_key[x] == "building.space_reactor")
    thirsty = next(int(x) for x in np.flatnonzero(st.bldg_region_id != r) if G.ICE in st.bldg_in_good_ids[x])  # somebody needs more ice than is dug
    snap = _view(core, region_stockpile={(r, SP_ICE): 0.0, (r, 5): float(st.region_stockpile_max[r, 5])},
                 region_local_goods={(r, LOCAL_ELECTRICITY, 0): 360.0, (r, LOCAL_ELECTRICITY, 1): 359.0, (r, LOCAL_ELECTRICITY, 3): 0.0, (r, LOCAL_ELECTRICITY, 2): 1e6},
                 bldg_level={b: 4, thirsty: 100}, bldg_employment_ratio={reactor: 1.0, b: 1.0}, bldg_min_input_ratio={b: 1.0}, country_treasury={c: 1e12},
                 country_fiscal_balance_avg={c: 1e12}, country_construction_capacity={c: 1e6})
    snap = dataclasses.replace(snap, construction_queue=())
    built = {(int(x.site_id), x.module_type_id) for x in evaluate_l2_economy(snap, c, DEFAULT_PROFILE) if type(x).__name__ == "BuildModuleCommand"}
    assert ((r, target) in built) if target else ((r, "building.space_reactor") not in built)


# ------------------------------------------------------------------------------------------------ the numbers the AI reads
@pytest.mark.parametrize("power", [False, True])
def test_the_electricity_the_ai_reads(power, monkeypatch):
    """Industry + life support + radiators + residents, added up from the buildings, is the demand in the snapshot with the power
    rules on; without them only the residents are."""
    import game.core.engine as E
    from m5b_supply_runs import facility_power

    core, week = _core(None, m5b_power=power), {}
    real = E.stage2_tiered_infrastructure
    monkeypatch.setattr(E, "stage2_tiered_infrastructure", lambda st: (week.update(need=facility_power(st)), real(st), week.update(made=st.region_local_goods[:, 2, 0].copy())))
    for _ in range(12):
        _weeks(core, 1)
        st, snap = core.state, core.create_snapshot()
        space = np.flatnonzero(st.region_has_atmosphere == 0)
        residents = np.bincount(st.pop_region_id, weights=st.pop_order_good_qty[:, 59], minlength=14)[space]
        need = week["need"][space].sum(1)
        shown = snap.region_local_goods[space, LOCAL_ELECTRICITY]
        assert (residents > 0).all() and (need > 10 * residents).all()
        assert np.allclose(shown[:, 0], week["made"][space])
        assert np.allclose(shown[:, 1], residents + (need if power else 0.0), rtol=1e-5)
        assert np.allclose(shown[:, 3], np.maximum(0.0, (shown[:, 1] - shown[:, 0]) / shown[:, 1]), atol=1e-6)


# ------------------------------------------------------------------------------------------------ saves
@pytest.mark.parametrize("supply, power", [("MINE", False), ("OXYGEN", True), (BOTH, False), (BOTH, True)])
def test_a_saved_game_goes_on_the_same(monkeypatch, tmp_path, supply, power):
    monkeypatch.delenv(G.ENV_FLAG, raising=False)
    core = _core(supply, seed=1000, m5b_power=power)
    _weeks(core, 12)
    p = save_simulation(core, tmp_path / "on.sav")
    again = load_simulation(p, experiment=context_of(core))
    assert again.state.m5b_ai_supply == core.state.m5b_ai_supply and again.state.m5b_power == core.state.m5b_power
    assert again.player_country_id == 0 and save_simulation(again, tmp_path / "again.sav").read_bytes() == p.read_bytes()
    _weeks(core, 12)
    _weeks(again, 12)
    assert again.get_state_hash() == core.get_state_hash()


def test_only_the_same_experiment_opens_its_save(tmp_path):
    p = save_simulation(_core(), tmp_path / "on.sav")
    before = p.read_bytes()
    for other in (None, _core(None), _core(None, m5b_power=True), _core("MINE"), _core(m5b_power=True), _core(None, m5b_settlement=S.START_VARIANT)):
        with pytest.raises(SaveLoadError, match="시험 전용 저장"):
            load_simulation(p, experiment=context_of(other) if other else None)
    for other in (_core(None), _core(None, m5b_power=True)):
        q = save_simulation(other, tmp_path / "other.sav")
        if other.state.m5b_power:
            with pytest.raises(SaveLoadError):
                load_simulation(q, experiment=context_of(_core()))
        else:
            assert load_simulation(q, experiment=context_of(_core())).state.m5b_ai_supply == {}  # a normal save stays a normal game
    assert p.read_bytes() == before


def _rewritten(path: Path, out: Path, change) -> Path:
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    env = change(env) or env
    out.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(env, use_bin_type=True)))
    return out


@pytest.mark.parametrize("change", [
    lambda e: e["state"],                                                   # taken out of its envelope
    lambda e: e.update(__save_format__=5202),
    lambda e: e.update(__experiment__="ets.experiment.m5b.power_rules"),
    lambda e: e.update(__experiment_version__=2),
    lambda e: e["state"].pop("m5b_ai_supply") and None,
    lambda e: e["state"]["m5b_ai_supply"].update(version=2),
    lambda e: e["state"]["m5b_ai_supply"].update(parts=["OXYGEN", "MINE"]),
    lambda e: e["state"]["m5b_ai_supply"].update(parts=[]),
    lambda e: e["state"]["m5b_ai_supply"].update(extra=1),
    lambda e: e["state"].update(m5b_settlement={"version": 1}),
    lambda e: e["state"].update(m5b_power={}),
    lambda e: e["state"].update(m5b_power={"version": 1, "scenario_id": "scenario_2035"}),
    lambda e: e["player"].update(code="ZZZ"),
])
def test_a_damaged_or_disguised_save_is_refused(tmp_path, change):
    core = _core()
    p = _rewritten(save_simulation(core, tmp_path / "on.sav"), tmp_path / "bad.sav", change)
    before = p.read_bytes()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=context_of(core))
    assert p.read_bytes() == before
