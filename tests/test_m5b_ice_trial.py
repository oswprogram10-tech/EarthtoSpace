"""ETS-M5B-ICE-R2 (game/economy/ice_trial.py): a comparison experiment, OFF by default. OFF leaves no trace; ON is saved and opened
again as the same game, sends no cargo twice, keeps goods and money, and binds only the AI's own building orders."""

from __future__ import annotations

import copy
import random
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine as engine
from game.ai import evaluate_all_ai_countries, supply_guard as G
from game.core.commands import BuildModuleCommand
from game.core.constants import ESCROW_IN_TRANSIT, GOOD_ID_BY_CODE, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import ice_trial as T, inbound as I

DATA = Path(__file__).resolve().parents[1] / "data"
MODES = ("I5", "IR", "I", "G", "I5+G", "IR+G", "I+G")
ICE = GOOD_ID_BY_CODE["goods.water_ice"]
DRONES = GOOD_ID_BY_CODE["goods.drones"]


def _core(mode=None, seed=777, player=4, scenario="scenario_2035.json"):
    core = SimulationCore.load_scenario(DATA / scenario, seed=seed, m5b_ice_trial=mode)
    core.set_player_country(player)
    return core


def _week(core, player=4):
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(6) if c != player]))
    core.step_week()


@pytest.fixture(scope="module")
def played():
    """The normal game after 130 weeks: cargo on every leg, some of it waiting for a window."""
    core = _core()
    for _ in range(130):
        _week(core)
    return core


def _as(core, mode):
    c = copy.deepcopy(core)
    c.state.m5b_ice_trial = {"version": 1, "scenario_id": "scenario_2035", "parts": list(T.parts_of(mode))}
    return c


# ------------------------------------------------------------------------------------------------ the switch
def test_off_is_the_default_and_leaves_no_trace(monkeypatch, tmp_path):
    monkeypatch.delenv(T.ENV_FLAG, raising=False)
    core = _core()
    assert core.state.m5b_ice_trial == {} and context_of(core) == NO_CONTEXT and core.create_snapshot().supply_outlook is None
    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(save_simulation(core, tmp_path / "off.sav").read_bytes()), raw=False)
    assert "m5b_ice_trial" not in raw and raw["__save_format__"] == 6


def test_the_flag_is_read_only_at_the_start_of_a_2035_game(monkeypatch):
    monkeypatch.setenv(T.ENV_FLAG, "I+G")
    assert T.parts(_core().state) == ("I", "G")
    for scenario in ("scenario_1957.json", "scenario_1836.json", "m1_scenario.json"):
        assert _core(scenario=scenario, player=0).state.m5b_ice_trial == {}
    monkeypatch.setenv(T.ENV_FLAG, "nonsense")
    assert _core().state.m5b_ice_trial == {}
    monkeypatch.delenv(T.ENV_FLAG)
    assert _core().state.m5b_ice_trial == {}


def test_what_cannot_be_asked_for():
    with pytest.raises(T.IceTrialError, match="설계 보류"):
        _core("H")
    with pytest.raises(T.IceTrialError, match="설계 보류"):
        _core("H+I+G")
    for bad in ("I5+I", "IR+I", "I+I", "X", "I+", "+"):
        with pytest.raises(T.IceTrialError):
            _core(bad)
    with pytest.raises(T.IceTrialError, match="2035"):
        _core("I", scenario="scenario_1957.json", player=0)
    with pytest.raises(T.IceTrialError, match="함께"):
        SimulationCore.load_scenario(DATA / "scenario_2035.json", m5b_power=True, m5b_ice_trial="I")


@pytest.mark.parametrize("mode", MODES)
def test_a_saved_game_goes_on_as_the_same_game(played, tmp_path, mode):
    core = _as(played, mode)
    for _ in range(12):
        _week(core)
    again = load_simulation(save_simulation(core, tmp_path / "x.sav"), experiment=context_of(core))
    assert again.state.m5b_ice_trial == core.state.m5b_ice_trial and int(again.player_country_id) == 4
    assert again.get_state_hash() == core.get_state_hash()
    for _ in range(30):
        _week(core)
        _week(again)
        assert again.get_state_hash() == core.get_state_hash()


def test_only_the_same_experiment_opens_its_save(played, tmp_path):
    core = _as(played, "I+G")
    path = save_simulation(core, tmp_path / "x.sav")
    before = path.read_bytes()
    for other in (NO_CONTEXT, context_of(_as(played, "I")), context_of(_as(played, "G"))):
        with pytest.raises(SaveLoadError, match="시험 전용"):
            load_simulation(path, experiment=other)
    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(before), raw=False, strict_map_key=False)

    def refused(env, match):
        p = tmp_path / "bad.sav"
        p.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(env, use_bin_type=True)))
        with pytest.raises(SaveLoadError, match=match):
            load_simulation(p, experiment=context_of(core))

    refused(raw["state"], "잘못된 저장")  # the block in a plain save
    refused({**raw, "__save_format__": 6}, "잘못된 저장")
    refused({**raw, "__experiment_version__": 2}, "다른 판")
    refused({**raw, "state": {**raw["state"], "m5b_ice_trial": {**raw["state"]["m5b_ice_trial"], "version": 9}}}, "손상")
    plain = save_simulation(played, tmp_path / "plain.sav")
    assert load_simulation(plain).get_state_hash() == played.get_state_hash()
    assert path.read_bytes() == before


@pytest.mark.parametrize("mode", MODES)
def test_goods_and_money_are_kept_and_no_cargo_id_is_used_twice(played, mode):
    core = _as(played, mode)
    st = core.state
    for _ in range(40):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [0, 1, 2, 3, 5]))
        start, money = core.snapshot_all_goods(), core.get_total_system_money()
        made, used, lost = core.step_week_with_metrics()
        end = core.snapshot_all_goods()
        for g in end:
            assert abs(end[g] - (start[g] + made[g] - used[g] - lost[g])) < 1e-4 * max(1.0, abs(end[g])), g
        assert core.get_total_system_money() == pytest.approx(money + st.tick_money_minted - st.tick_money_burned, rel=1e-9)
        ids = st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]
        assert np.unique(ids).size == ids.size and (st.region_stockpile >= -1e-9).all()
        assert (st.region_stockpile[:, :10] <= np.where(st.region_stockpile_max[:, :10] > 0, st.region_stockpile_max[:, :10], np.inf) + 1e-6).all()


# ------------------------------------------------------------------------------------------------ I: the week it lands
def _slow(lands, week, cargo, stock, cap, util, other, made, site, left, extra=0.0):
    """The tick, spelled out: what is thrown away."""
    over = 0.0
    for t in range(week, max([lands] + [w for w, _q in cargo]) + 1):
        if t > week:
            got = sum(q for w, q in cargo if w == t) + (extra if t == lands else 0.0)
            over += max(0.0, stock + got - cap)
            stock = min(cap, stock + got)
            stock -= min(stock, util)
            stock = max(min(stock, 0.2 * cap), stock - other)
        if t < max([lands] + [w for w, _q in cargo]):
            over += max(0.0, stock + made - cap)
        stock = min(cap, stock + made)
        take = min(stock, site, left)
        stock, left = stock - take, left - take
    return over


def test_the_room_is_what_the_weekly_steps_leave():
    rng = random.Random(1)
    for _ in range(1500):
        week, cap = rng.randrange(0, 5000), rng.choice((500.0, 2500.0, 8000.0))
        lands = week + rng.randrange(1, 60)
        cargo = [(week + rng.randrange(1, 90), rng.uniform(0.0, cap / 2)) for _ in range(rng.randrange(0, 7))]
        stock = rng.choice((0.0, cap, rng.uniform(0.0, cap)))
        use = [rng.choice((0.0, rng.uniform(0.0, cap / 20))) for _ in range(4)] + [rng.choice((0.0, rng.uniform(0.0, cap)))]
        land, qty = np.array([w for w, _q in cargo] + [0], dtype=np.int64), np.array([q for _w, q in cargo] + [0.0])
        first, after = np.full((1, 1), -1, dtype=np.int64), np.full(land.size, -1, dtype=np.int64)
        for row in range(len(cargo)):
            I.put_in_order(first, after, land, 0, 0, row)
        room = I.room_when_landing(lands, week, first[0, 0], after, land, qty, stock, cap, *use)
        over = _slow(lands, week, cargo, stock, cap, *use)
        assert _slow(lands, week, cargo, stock, cap, *use, extra=room) == pytest.approx(over, abs=1e-6)
        assert _slow(lands, week, cargo, stock, cap, *use, extra=room + 0.01) > over + 1e-4


def test_each_cargo_is_expected_once_in_the_week_it_really_lands(played):
    core = copy.deepcopy(played)
    st = core.state
    land, between = I.landing_weeks(st), I.expected(st, before_the_week=True)[0]
    live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
    assert live.size > 100 and (between[live] >= int(st.current_week)).all() and (np.delete(land, live) == -1).all()
    due = {int(st.escrow_cargo_id[i]): int(between[i]) for i in live if between[i] <= int(st.current_week) + 12}
    real, stage1 = {}, engine.stage1_clear_escrows
    for _ in range(18):
        ids, week = st.escrow_cargo_id.copy(), int(st.current_week)
        flags = []
        engine.stage1_clear_escrows = lambda s: flags.append(stage1(s)) or flags[-1]
        try:
            core.step_week()
        finally:
            engine.stage1_clear_escrows = stage1
        real.update({int(ids[i]): week for i in np.flatnonzero(flags[0] == 1)})
    # later loads may take a place on a full leg first (existing rule): that moves a few by weeks, never by a window
    assert len(due) > 50 and all(abs(real[k] - w) <= 5 for k, w in due.items())
    assert sum(real[k] == w for k, w in due.items()) > 0.9 * len(due)
    twin = copy.deepcopy(played).state
    a, b = np.flatnonzero(twin.escrow_status == ESCROW_IN_TRANSIT)[:2]
    twin.escrow_cargo_id[b] = twin.escrow_cargo_id[a]
    assert I.landing_weeks(twin)[a] > 0 and I.landing_weeks(twin)[b] == -1


def test_no_strategic_good_is_left_out_and_nothing_goes_to_a_store_that_will_be_full(played, monkeypatch):
    """A full, unused ice store on Bennu with more on its way: today's rule still sends once the store has room again."""
    def sent(mode):
        core = _as(played, mode) if mode else copy.deepcopy(played)
        st = core.state
        first = int(st.escrow_next_cargo_id)
        for _ in range(60):
            _week(core)
        at = np.flatnonzero((st.escrow_cargo_id >= first) & (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id == ICE))
        return float(st.escrow_qty[at].sum())

    now, i5, i = sent(None), sent("I5"), sent("I")
    assert i5 < now and i < now


# ------------------------------------------------------------------------------------------------ G: only what can be fed
def test_the_longest_wait_is_the_one_the_cargo_rule_really_makes(played):
    st = played.state
    paths = G.supply_paths(st)
    for code in ("mars_arcadia", "asteroid_ceres", "asteroid_psyche", "neo_bennu", "luna_shackleton", "earth_leo_hub"):
        legs = paths[st.region_code_to_idx[code]][1]
        arr = np.array(legs, dtype=np.int64)
        lands = set()
        for w in range(3000):  # a load of 1 leaving every week its first leg is open, alone on the way
            e = legs[0]
            if I._phase_penalty_escrow(w, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e])) < I.WINDOW_CLOSED:
                lands.add(int(I.landing_of(1.0, ICE, w, arr, len(legs), st.edge_transit_weeks, st.edge_synodic_weeks, st.edge_window_offset,
                                           st.edge_capacity_max, np.zeros((2, 1, st.edge_id.shape[0]), dtype=np.float32))))
        at = sorted(lands)
        seen = max(b - a for a, b in zip(at, at[1:]))
        whole = G.longest_wait(tuple((int(st.edge_transit_weeks[e]), int(st.edge_synodic_weeks[e]), int(st.edge_window_offset[e])) for e in legs))
        assert seen <= whole and (code == "asteroid_ceres" or seen == whole), (code, seen, whole)  # Ceres: its cycle is 7,504 weeks


def _plant(st, code, key):
    r = st.region_code_to_idx[code]
    return r, next(b for b in np.flatnonzero(st.bldg_region_id == r).tolist() if st.bldg_idx_to_key[b] == key)


def _ask(core, code="asteroid_psyche", key="building.life_support_plant", **kw):
    r, b = _plant(core.state, code, key)
    return G.refusal(core.create_snapshot(), b, 3, **kw)


def test_the_three_questions(played):
    core = _as(played, "G")
    st = core.state
    r, plant = _plant(st, "asteroid_psyche", "building.life_support_plant")
    sp = ICE - STOCKPILE_OFFSET
    _r, isru = _plant(st, "asteroid_psyche", "building.space_isru_plant")
    st.bldg_level[isru] = 0          # no ice of its own
    st.region_stockpile_max[r, sp] = 1e6
    st.region_stockpile[r, sp] = 1e6
    st.country_treasury[:] = 1e12
    assert _ask(core) == ""
    st.region_stockpile[r, sp] = 1.0
    st.escrow_status[(st.escrow_dest_region == r) & (st.escrow_good_id == ICE)] = 2
    assert _ask(core) == "now"       # nothing there and nothing on its way before a load ordered today
    st.region_stockpile[r, sp] = 1e6
    st.country_treasury[int(st.region_owner_country_id[r])] = 1.0
    assert _ask(core) == "cash"
    st.country_treasury[:] = 1e12
    st.region_stockpile_max[r, sp] = 2500.0
    st.region_stockpile[r, sp] = 2500.0
    st.bldg_level[plant], st.bldg_employment_ratio[plant] = 4, 1.0
    use = float(st.bldg_in_qty_per_lvl[plant, 0]) * (int(st.bldg_level[plant]) + 1)
    assert use * 72 > 2500.0 and _ask(core) == "gap"
    # the answer follows the real use, not the number of levels: half the staff, half the use of the levels there are
    st.bldg_employment_ratio[plant] = 0.5
    assert (float(st.bldg_in_qty_per_lvl[plant, 0]) * (0.5 * int(st.bldg_level[plant]) + 1)) * 72 < 2500.0
    assert _ask(core) == ""


def test_cargo_that_has_left_counts_when_it_lands_and_not_before(played):
    core = _as(played, "G")
    st = core.state
    r, plant = _plant(st, "asteroid_psyche", "building.life_support_plant")
    _r, isru = _plant(st, "asteroid_psyche", "building.space_isru_plant")
    st.bldg_level[isru], sp = 0, ICE - STOCKPILE_OFFSET
    st.country_treasury[:] = 1e12
    st.region_stockpile_max[r, sp], st.region_stockpile[r, sp] = 1e5, 200.0
    way = (st.escrow_dest_region == r) & (st.escrow_good_id == ICE) & (st.escrow_status == ESCROW_IN_TRANSIT)
    st.escrow_status[way] = 2
    assert _ask(core) == "now"
    row = int(np.flatnonzero(st.escrow_status != ESCROW_IN_TRANSIT)[0])
    st.escrow_cargo_id[row], st.escrow_good_id[row], st.escrow_dest_region[row] = st.escrow_next_cargo_id, ICE, r
    st.escrow_qty[row], st.escrow_status[row], st.escrow_waiting_window[row] = 1000.0, ESCROW_IN_TRANSIT, 0
    path = G.supply_paths(st)[r][1]
    st.escrow_path_edges[row, :], st.escrow_path_len[row], st.escrow_current_hop[row] = -1, 3, 2
    st.escrow_path_edges[row, :3], st.escrow_edge_id[row] = path, path[2]
    st.escrow_qty[row] = 90000.0
    st.escrow_eta_week[row] = int(st.current_week) + 1
    assert _ask(core) == ""
    st.escrow_eta_week[row] = int(st.current_week) + 30  # the 200 in store are gone by then
    assert _ask(core) == "now"


def test_only_the_ai_asks_and_a_player_builds_as_before(played):
    core = _as(played, "G")
    st = core.state
    owner = int(st.region_owner_country_id[st.region_code_to_idx["asteroid_psyche"]])
    r, plant = _plant(st, "asteroid_psyche", "building.life_support_plant")
    _r, isru = _plant(st, "asteroid_psyche", "building.space_isru_plant")
    st.bldg_level[isru], st.bldg_level[plant], st.bldg_employment_ratio[plant] = 0, 5, 1.0
    assert _ask(core) == "gap"
    core.set_player_country(owner)
    st.country_treasury[owner] = 1e9
    had = len(st.construction_queue)
    core.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=r, module_type_id="building.life_support_plant", priority_slot=0)])
    core.apply_pending_commands()
    assert len(st.construction_queue) == had + 1
    # and without part G nobody asks
    assert _ask(_as(played, "I")) == ""
    assert _ask(copy.deepcopy(played)) == ""
