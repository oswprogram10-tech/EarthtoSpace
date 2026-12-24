"""ETS-M5B-CIRCULATION-COMPARISON-R1: the circulation comparison trial (game.economy.circulation_trial). OFF by default."""

from __future__ import annotations

import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import circulation_compare as T  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core import engine as E  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import NO_CONTEXT, context_of  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.economy import circulation_trial as C  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as ML  # noqa: E402

S1836, S1957, S2035 = (ROOT / "data" / f"scenario_{y}.json" for y in (1836, 1957, 2035))
STORED = slice(K.STOCKPILE_OFFSET, K.MARKET_GOOD_COUNT)


def game(options=None, scenario=S1836, seed=42):
    core = SimulationCore.load_scenario(scenario, seed=seed, circulation_trial=options)
    core.set_player_country(0)
    return core


def weeks(core, n):
    for _ in range(n):
        st = core.state
        money, goods, people = st.total_system_money(), st.snapshot_all_goods(), int(st.pop_size.sum())
        core.step_week()
        assert abs(st.total_system_money() - money - st.tick_money_minted + st.tick_money_burned) < 1e-3
        assert np.allclose(st.snapshot_all_goods(), goods + st.tick_goods_produced - st.tick_goods_consumed - st.tick_goods_lost, atol=1e-3)
        assert min(st.pop_cash.min(), st.bldg_cash_reserve.min(), st.country_treasury.min()) >= -1e-6 and people > 0
        assert (st.bldg_employed_by_prof <= st.bldg_job_slots).all() and (st.pop_size >= 0).all()
        if IL.current(st) is not None:
            assert IL.check(st) == [] and ML.check(st) == []
    return core.state


# ------------------------------------------------------------------------------------------------ OFF
@pytest.mark.parametrize("path", [S1836, S1957, S2035])
def test_off_is_the_game_as_it_was(path, monkeypatch, tmp_path):
    for name in ("plan_production", "observe_market", "after_wages", "before_hiring", "after_hiring", "change_trades", "hash_update", "encode"):
        monkeypatch.setattr(C, name, lambda *a, **k: pytest.fail("the trial ran in a game without it"))
    core = game(scenario=path)
    core.step_week()
    assert core.state.m5b_circulation == {} and core.get_state_hash()
    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(save_simulation(core, tmp_path / "a.sav")).read_bytes()), strict_map_key=False)
    assert "m5b_circulation" not in raw and raw["__save_format__"] == C.BASE_FORMAT


def test_the_options_are_checked():
    for bad in ({}, {"D": {}}, {"A": {"floor": 0.0}}, {"A": {"wage": 1}}, {"B": {"hire_payable": 1}}, {"C": {"every": 0}}, {"C": {"every": 1.5}},
                {"B": {"step": True}}, {"C": {"gap": float("nan")}}, "A"):
        with pytest.raises(C.CirculationTrialError):
            game(bad)
    with pytest.raises(C.CirculationTrialError):
        game({"C": {}}, S2035)  # pop model 1 pays every trade the same per head
    with pytest.raises(C.CirculationTrialError):
        SimulationCore.load_scenario(ROOT / "data" / "m1_scenario.json", circulation_trial={"A": {}})


def test_never_together_with_another_trial():
    st = game({"A": {}}).state
    st.m5b_circulation, st.m46_resources = {}, {"x": 1}
    with pytest.raises(C.CirculationTrialError):
        C.maybe_enable(st, {"A": {}}, "scenario_1836")


# ------------------------------------------------------------------------------------------------ the reported cases
def _run(options, n):
    core = game(options)
    with T.Watch() as w:
        return T._run(core, w, "x", "1836", 42, False, n, 0)["rows"][-1], core.state


def test_the_layoffs_of_the_first_year_and_their_same_week_rehires():
    base, _ = _run(None, 52)
    trial, _ = _run({"B": {"wage_recovery": False}}, 52)
    assert base["sum"]["laid_off"] > 70000 and base["sum"]["retaken_same_week"] / base["sum"]["laid_off"] > 0.99
    assert trial["sum"]["retaken_same_week"] / trial["sum"]["laid_off"] < 0.6 and trial["sum"]["held_open_weeks"] > 0
    assert trial["sum"]["wages_paid"] <= trial["sum"]["wages_due"] + 1e-6


def test_uid239_is_not_refilled_in_the_week_it_could_not_pay():
    for options, back in ((None, True), ({"B": {}}, False)):
        core = game(options)
        weeks(core, 5)
        seen = {}
        real = E.stage7_accounting_and_dividends

        def spy(st, seen=seen, real=real):
            real(st)
            seen["cut"] = st.bldg_employed_by_prof[st.bldg_uid == 239].sum()

        with pytest.MonkeyPatch.context() as m:
            m.setattr(E, "stage7_accounting_and_dividends", spy)
            weeks(core, 1)
        st, b = core.state, core.state.bldg_uid == 239
        slots, now = int(st.bldg_job_slots[b].sum()), int(st.bldg_employed_by_prof[b].sum())
        assert seen["cut"] < slots and (now == slots) == back and now >= seen["cut"]
        assert st.bldg_employment_ratio[b][0] == pytest.approx(now / slots, abs=1e-6)


# ------------------------------------------------------------------------------------------------ A
def test_a_never_touches_space_life_support_or_the_construction_sector():
    core = game({"A": {}}, S2035)
    st = weeks(core, 60)
    plan = st.m5b_circulation["plan"]
    r = st.bldg_region_id
    sector = np.asarray(["construction_sector" in str(k) for k in st.bldg_idx_to_key])
    keep = (st.bldg_tier <= K.TIER_LIFE_SUPPORT) | (st.region_has_atmosphere[r] == 0) | sector | (st.bldg_out_good_ids >= K.MARKET_GOOD_COUNT).any(axis=1)
    assert (plan[keep] == 1.0).all() and (plan[~keep] < 1.0).any() and plan.min() >= 0.5


def test_a_keeps_the_stores_as_full_as_the_game_and_wastes_less():
    row0, off = _run(None, 400)
    row1, on = _run({"A": {}}, 400)
    assert row1["sum"]["overflow"] < 0.95 * row0["sum"]["overflow"]
    earth = off.region_has_atmosphere == 1
    assert on.region_stockpile[earth].sum() > 0.98 * off.region_stockpile[earth].sum()


def test_a_slows_by_the_step_and_comes_back_at_once():
    core = game({"A": {}})
    st = weeks(core, 2)
    blk = st.m5b_circulation
    before = blk["plan"].copy()
    weeks(core, 1)
    assert (blk["plan"] >= before - 0.02 - 1e-12).all() and (blk["plan"] < 1).any()
    blk["demand"][:] = np.inf
    st.region_stockpile[:] = 0.0  # an empty store: the plan is full again in the same week
    C.plan_production(st)
    assert (st.m5b_circulation["plan"] == 1.0).all()


# ------------------------------------------------------------------------------------------------ B
def test_b_pays_no_more_than_the_starting_rate_and_only_out_of_a_real_margin():
    core = game({"B": {"hire_payable": False}})
    raised = 0
    for _ in range(40):
        st = core.state
        real = E.stage7_accounting_and_dividends
        seen = {}

        def spy(s, seen=seen, real=real):
            real(s)
            seen["rate"] = s.bldg_wage_rate.copy()

        with pytest.MonkeyPatch.context() as m:
            m.setattr(E, "stage7_accounting_and_dividends", spy)
            core.step_week()
        up = st.bldg_wage_rate > seen["rate"]
        raised += int(up.sum())
        jobs = st.bldg_employed_by_prof.sum(axis=1)
        assert (st.bldg_wage_rate[up] <= st.m5b_circulation["rate0"][up] * (1 + 1e-6)).all() and (st.bldg_tier[up] > K.TIER_LIFE_SUPPORT).all()
        assert (st.bldg_wage_rate[up] * jobs[up] <= (0.85 * st.bldg_revenue - st.bldg_input_cost)[up] * (1 + 1e-6)).all()
        assert (st.bldg_wage_rate[up] <= seen["rate"][up] * 1.02 * (1 + 1e-6)).all()
    assert raised > 100


def test_b_dismisses_nobody_itself_and_gives_the_real_slots_back():
    core = game({"B": {}})
    weeks(core, 5)
    st = core.state
    st.bldg_cash_reserve[:], st.bldg_revenue[:] = 0.0, 0.0
    held, slots = st.bldg_employed_by_prof.copy(), st.bldg_job_slots.copy()
    real = C.before_hiring(st)
    assert (st.bldg_job_slots >= np.minimum(held, slots)).all()
    C.after_hiring(st, real)
    assert np.array_equal(st.bldg_job_slots, slots) and np.array_equal(st.bldg_employed_by_prof, held)


# ------------------------------------------------------------------------------------------------ C
def test_c_moves_people_with_their_cash_and_creates_neither():
    core = game({"C": {}})
    weeks(core, 4)
    st, seen = core.state, {}
    real = C.change_trades

    def spy(s):
        size, cash = np.bincount(s.pop_region_id, weights=s.pop_size), np.bincount(s.pop_region_id, weights=s.pop_cash)
        real(s)
        seen["gap"] = (np.abs(np.bincount(s.pop_region_id, weights=s.pop_size) - size).max(), np.abs(np.bincount(s.pop_region_id, weights=s.pop_cash) - cash).max())

    with pytest.MonkeyPatch.context() as m:
        m.setattr(C, "change_trades", spy)
        weeks(core, 1)
    a = ML.current(st).arrays()
    moves = a["kind"] == ML.RETRAIN
    assert st._circulation_week["moved"] == a["n"][moves].sum() > 0 and seen["gap"][0] == 0 and seen["gap"][1] < 1e-3
    assert set(st.pop_profession[a["dst"][moves]].tolist()) <= set(range(K.PROF_FARMER, K.PROF_ENGINEER + 1))
    weeks(core, 1)
    assert not (ML.current(st).arrays()["kind"] == ML.RETRAIN).any()  # only every fourth week


def test_c_follows_pay_and_stops_when_the_pay_is_even():
    core = game({"C": {"gap": 100.0}})
    st = weeks(core, 5)
    few = st._circulation_week["moved"]
    core = game({"C": {}})
    st = weeks(core, 5)
    assert st._circulation_week["moved"] > few
    first = st._circulation_week["moved"]
    weeks(core, 196)
    assert st._circulation_week["moved"] < 0.2 * first


# ------------------------------------------------------------------------------------------------ save
@pytest.mark.parametrize("path,options", [(S1836, {"A": {}, "B": {}, "C": {}}), (S2035, {"A": {}, "B": {}})])
def test_a_saved_game_goes_on_exactly_as_if_never_saved(path, options, tmp_path):
    a = game(options, path)
    weeks(a, 10)
    file = save_simulation(a, tmp_path / "a.sav")
    b = load_simulation(file, context_of(a))
    assert a.get_state_hash() == b.get_state_hash() and b.player_country_id == 0
    b.set_player_country(0)
    weeks(a, 10)
    weeks(b, 10)
    assert a.get_state_hash() == b.get_state_hash()


def test_the_save_opens_only_in_the_same_trial_and_never_as_a_normal_save(tmp_path):
    a = game({"A": {}})
    weeks(a, 2)
    file = save_simulation(a, tmp_path / "a.sav")
    for ctx in (NO_CONTEXT, context_of(game()), context_of(game({"B": {}})), context_of(game({"A": {"floor": 0.6}})), context_of(game({"A": {}}, S1957))):
        with pytest.raises(SaveLoadError):
            load_simulation(file, ctx)
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(file).read_bytes()), strict_map_key=False)
    assert env["__save_format__"] == C.EXPERIMENT_SAVE_FORMAT != C.BASE_FORMAT

    def write(payload):
        p = tmp_path / "b.sav"
        p.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(payload, use_bin_type=True)))
        return p

    with pytest.raises(SaveLoadError):  # the block inside a plain save
        load_simulation(write(env["state"]), context_of(a))
    load_simulation(write(env), context_of(a))
    for damage in ({"plan": [0.0] * len(env["state"]["m5b_circulation"]["plan"])}, {"uid": [1, 1]}, {"version": 9}, {"options": {"A": {}}}):
        broken = {**env, "state": {**env["state"], "m5b_circulation": {**env["state"]["m5b_circulation"], **damage}}}
        with pytest.raises(SaveLoadError):
            load_simulation(write(broken), context_of(a))


def test_same_seed_same_hash():
    assert weeks(game({"A": {}, "B": {}, "C": {}}), 12).compute_state_hash() == weeks(game({"A": {}, "B": {}, "C": {}}), 12).compute_state_hash()


def test_a_new_facility_starts_at_full_work_and_its_own_rate():
    st = weeks(game({"A": {}, "B": {}}), 30)
    blk = st.m5b_circulation
    plan = dict(zip(st.bldg_uid.tolist(), blk["plan"].tolist()))
    blk["uid"], blk["plan"], blk["rate0"] = blk["uid"][:0:-1], blk["plan"][:0:-1], blk["rate0"][:0:-1]  # rows moved, the first one unknown
    now = C._align(st)["plan"]
    assert now[0] == 1.0 and all(now[i] == plan[int(u)] for i, u in enumerate(st.bldg_uid.tolist()) if i) and blk["rate0"][0] == pytest.approx(st.bldg_wage_rate[0])
