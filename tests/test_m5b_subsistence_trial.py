"""ETS-M5B-SUBSISTENCE-COMPARISON-R1: the household / self-supply comparison trial (game.economy.subsistence_trial). OFF by default."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import subsistence_compare as C  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core.commands import SplitRegionCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import NO_CONTEXT, context_of  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.economy import subsistence_trial as T  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as ML  # noqa: E402

S1836, S1957, S2035 = (ROOT / "data" / f"scenario_{y}.json" for y in (1836, 1957, 2035))
BOTH = {"split": True, "farm": True}
GRAIN = T.GRAIN - K.STOCKPILE_OFFSET


def game(options=None, scenario=S1836, seed=42):
    core = SimulationCore.load_scenario(scenario, seed=seed, subsistence_trial=options)
    core.set_player_country(0)
    return core


def weeks(core, n):
    """Steps with the money, goods, people and land checks of every week."""
    for _ in range(n):
        st = core.state
        money, goods = st.total_system_money(), st.snapshot_all_goods()
        core.step_week()
        assert abs(st.total_system_money() - money - st.tick_money_minted + st.tick_money_burned) < 1e-3
        assert np.allclose(st.snapshot_all_goods(), goods + st.tick_goods_produced - st.tick_goods_consumed - st.tick_goods_lost, atol=1e-3)
        assert min(st.pop_cash.min(), st.bldg_cash_reserve.min(), st.country_treasury.min()) >= -1e-6 and (st.pop_size >= 0).all()
        assert IL.check(st) == [] and ML.check(st) == []
        w = st._subsistence_week if st.m5b_subsistence else {}
        if "harvest" in w:
            crop = np.bincount(w["region"], weights=w["harvest"], minlength=w["land"].size)
            assert (crop <= np.maximum(0.0, w["land"] - w["land_market"]) + 1e-6).all()
            mine = np.bincount(st.pop_region_id, weights=st.m5b_subsistence["claim"], minlength=w["land"].size)
            assert (mine <= st.region_stockpile[:, GRAIN] + 1e-6).all()
    return core.state


def group(st, r, prof, status):
    p = np.nonzero((st.pop_region_id == r) & (st.pop_profession == prof) & (st.m5b_subsistence["status"] == status))[0]
    return int(p[0]) if p.size else -1


def no_farm_land(st, r):
    """Takes the market farms of a region out of work, so that its land is free."""
    b = np.nonzero((st.bldg_region_id == r) & np.isin(st.bldg_out_good_ids, T.FARM_FOOD).any(axis=1))[0]
    st.bldg_employed_by_prof[b] = 0
    st.bldg_employment_ratio[b] = 0.0
    st.bldg_job_slots[b] = 0
    return b


# ------------------------------------------------------------------------------------------------ OFF
@pytest.mark.parametrize("path", [S1836, S1957, S2035])
def test_off_is_the_game_as_it_was(path, monkeypatch, tmp_path):
    for name in ("harvest", "order_cash", "eat_own", "pay_for_grain", "before_production", "store_surplus", "living_standard", "after_stage8",
                 "wage_sizes", "align", "hash_update", "encode", "group_label"):
        monkeypatch.setattr(T, name, lambda *a, **k: pytest.fail("the trial ran in a game without it"))
    core = game(scenario=path)
    core.step_week()
    assert core.state.m5b_subsistence == {} and core.get_state_hash()
    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(Path(save_simulation(core, tmp_path / "a.sav")).read_bytes()), strict_map_key=False)
    assert "m5b_subsistence" not in raw and raw["__save_format__"] == T.BASE_FORMAT


def test_the_options_are_checked():
    for bad in ({}, {"split": False}, {"split": 1}, {"farm": True, "x": 1}, {"split": True, "h": 0.5}, {"split": True, "h": float("nan")}, {"farm": True, "land": True},
                {"farm": True, "rights": 1.5}, {"farm": True, "feeds": -1.0}, "both"):
        with pytest.raises(T.SubsistenceTrialError):
            game(bad)
    for other in (S1957, S2035):
        with pytest.raises(T.SubsistenceTrialError):
            game(BOTH, other)
    st = game(BOTH).state
    st.m5b_subsistence, st.m46_resources = {}, {"x": 1}
    with pytest.raises(T.SubsistenceTrialError):
        T.maybe_enable(st, BOTH, "scenario_1836")


def test_the_developer_flag(monkeypatch):
    monkeypatch.setenv(T.ENV_FLAG, "both")
    assert game().state.m5b_subsistence["options"] == {**T.DEFAULTS, **BOTH}
    assert game(scenario=S2035).state.m5b_subsistence == {}  # ignored with a warning, the game starts
    monkeypatch.setenv(T.ENV_FLAG, "yes")
    assert game().state.m5b_subsistence == {}


# ------------------------------------------------------------------------------------------------ evidence
def test_the_evidence_says_what_it_is_and_the_rest_of_the_world_has_no_land():
    d = json.loads(T.DATA.read_text(encoding="utf-8"))
    assert all(x["source"].startswith("https://") and x["year"] and x["regions"] for x in d["land"] + d["household"])
    named = [c for x in d["land"] for c in x["regions"]]
    assert len(named) == len(set(named))
    st = game(BOTH).state
    b, prov = st.m5b_subsistence, st.province_region_id
    land = np.bincount(prov[prov >= 0], weights=b["prov_food"][prov >= 0], minlength=st.region_id.size)
    known = np.isin(np.arange(land.size), [st.region_code_to_idx[c] for c in named])
    assert (land[known] > 0).all() and (land[~known] == 0).all()
    for code in ("hist1836.GBR_BENGAL", "hist1836.BRZ_BAHIA", "hist1836.USA_MICHIGAN_TERRITORY"):
        assert (code in named) == ("USA" in code)
    people = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=land.size)
    fra = [st.region_code_to_idx[c] for c in next(x for x in d["land"] if x["id"] == "france")["regions"]]
    assert land[fra].sum() == pytest.approx(people[fra].sum() * T.UNITS_PER_HEAD)


# ------------------------------------------------------------------------------------------------ split
def test_the_split_moves_nobody_out_of_the_country_and_counts_nobody_as_unemployed():
    a, b = game().state, game({"split": True}).state
    for x in ("pop_size", "pop_cash"):
        assert getattr(a, x).sum() == pytest.approx(getattr(b, x).sum())
        assert np.allclose(*(np.bincount(s.pop_region_id * 13 + s.pop_profession, weights=getattr(s, x), minlength=178 * 13) for s in (a, b)))
    assert np.array_equal(a.bldg_employed_by_prof, b.bldg_employed_by_prof)
    status = b.m5b_subsistence["status"]
    assert not (status == T.LOST).any() and (b.pop_profession[status == T.NONE] > K.PROF_ENGINEER).all()
    h, jobs = T._household(b), T._jobs(b, b.bldg_employed_by_prof)
    r = b.region_code_to_idx["hist1836.FRA_BRITTANY"]
    assert h[r] == pytest.approx(3.95) and h[b.region_code_to_idx["hist1836.GBR_YORKSHIRE"]] == pytest.approx(4.762)
    assert b.pop_size[group(b, r, K.PROF_FARMER, T.JOB)] == int(jobs[r, K.PROF_FARMER] * h[r])


def test_wages_reach_only_the_job_households():
    core = game({"split": True})
    st = weeks(core, 3)
    a = IL.current(st).arrays()
    m = (a["kind"] == IL.WAGE) & (a["payee_type"] == IL.ENT_POP) & (a["amount"] > 0)
    assert m.any() and (st.m5b_subsistence["status"][a["payee"][m]] <= T.JOB).all()


def test_a_lost_job_a_new_job_and_the_cash_that_goes_along():
    core = game({"split": True})
    st = weeks(core, 1)
    r, q = st.region_code_to_idx["hist1836.FRA_BRITTANY"], K.PROF_MINER
    own = np.nonzero((st.bldg_region_id == r) & (st.bldg_employed_by_prof[:, q] > 0))[0]
    job, out = group(st, r, q, T.JOB), group(st, r, q, T.OUT)
    h, before, cash = T._household(st)[r], int(st.pop_size[job]), float(st.pop_cash[job])
    held = st.bldg_employed_by_prof[own, q].copy()
    left_out, out_cash = int(st.pop_size[out]), float(st.pop_cash[out])
    st.bldg_employed_by_prof[own, q] = held // 2
    T.regroup(st)
    lost = group(st, r, q, T.LOST)
    gone = int(st.pop_size[lost])
    assert gone == before - int(st.pop_size[job]) and gone == pytest.approx((held - held // 2).sum() * h, abs=h)
    assert st.pop_cash[lost] == pytest.approx(cash * gone / before) and st.pop_cash[job] + st.pop_cash[lost] == pytest.approx(cash)
    assert st.pop_size[out] == left_out and st.pop_cash[out] == out_cash  # who was never employed is not mixed with who lost a job
    st.bldg_employed_by_prof[own, q] = held
    T.regroup(st)  # who lost a job comes first
    assert st.pop_size[lost] == 0 and st.pop_size[job] == before and st.pop_cash[job] == pytest.approx(cash) and st.pop_size[out] == left_out
    a = ML.current(st).recorded()
    assert (a["n"][a["kind"] == ML.HOUSEHOLD] >= gone).sum() >= 2


# ------------------------------------------------------------------------------------------------ farm
def test_need_ten_harvest_six_buy_three_eat_nine_short_one():
    """The case of the order: the market settles only the three that were bought, the fulfilment counts nine of ten."""
    core = game(BOTH)
    st = core.state
    w = st._subsistence_week = {}
    p = group(st, st.region_code_to_idx["hist1836.FRA_BRITTANY"], K.PROF_FARMER, T.OUT)
    st.market_prev_price[:, T.STAPLES] = 2.0
    st.pop_order_good_qty[:] = 0.0
    st.pop_order_good_qty[p, T.STAPLES] = (5.0, 3.0, 2.0)
    st.pop_basket_target_cost[:] = 0.0
    st.pop_basket_target_cost[p] = 20.0
    st.pop_cash[p] = 6.0  # enough for three
    w["harvest"] = np.zeros(st.pop_id.size)
    w["harvest"][p] = 6.0
    T.eat_own(st)
    assert st.pop_order_good_qty[p, T.STAPLES].sum() == pytest.approx(3.0) and w["eaten"][p] == pytest.approx(6.0) and w["surplus"][p] == pytest.approx(0.0)
    st.pop_basket_spent[p], st.pop_cash[p] = 6.0, 0.0  # the market delivered and was paid for the three
    seen = {}
    T.living_standard(st, lambda s: seen.update(got=s.pop_basket_spent[p] / s.pop_basket_target_cost[p]))
    assert seen["got"] == pytest.approx(0.9) and st.pop_basket_spent[p] == 6.0 and st.pop_cash[p] == 0.0
    assert w["staple_need"][p] - w["eaten"][p] - 3.0 == pytest.approx(1.0)


def test_no_land_no_harvest_and_the_market_farms_keep_theirs():
    for o in ({"land": 0.0}, {"rights": 0.0}):
        st = weeks(game({**BOTH, **o}), 2)
        assert st._subsistence_week["harvest"].sum() == 0
    st = weeks(game({"farm": True}), 1)
    w, bengal = st._subsistence_week, st.region_code_to_idx["hist1836.GBR_BENGAL"]
    assert w["harvest"].sum() > 0 and w["harvest"][st.pop_region_id == bengal].sum() == 0
    core = game(BOTH)  # land that falls out of market use is free for the households, land that is taken up is not
    st, r = core.state, core.state.region_code_to_idx["hist1836.FRA_BRITTANY"]
    T.harvest(st)
    before = st._subsistence_week["land_free"][r]
    no_farm_land(st, r)
    T.harvest(st)
    w = st._subsistence_week
    assert w["land_free"][r] == pytest.approx(w["land"][r]) and w["land_free"][r] > before
    p = group(st, r, K.PROF_FARMER, T.OUT)
    assert w["harvest"][p] == pytest.approx(min(st.pop_size[p] * T.UNITS_PER_HEAD, w["land"][r]))


def test_the_same_people_never_work_a_market_job_and_their_own_land():
    st = game({"farm": True, "unknown_land": 2.0, "land": 2.0}).state
    T.harvest(st)
    w, h, jobs = st._subsistence_week, T._household(st), T._jobs(st, st.bldg_employed_by_prof)[:, K.PROF_FARMER]
    farmers = np.bincount(st.pop_region_id, weights=np.where(st.pop_profession == K.PROF_FARMER, st.pop_size, 0), minlength=h.size)
    crop = np.bincount(st.pop_region_id, weights=w["harvest"], minlength=h.size)
    assert (crop <= np.maximum(0.0, farmers - jobs * h) * T.UNITS_PER_HEAD + 1e-6).all() and crop.sum() > 0


def test_only_the_surplus_is_sold_and_a_real_buyer_pays():
    core = game({**BOTH, "feeds": 3.0, "land": 2.0, "unknown_land": 2.0})
    st = weeks(core, 1)
    r = st.region_code_to_idx["hist1836.FRA_BRITTANY"]
    no_farm_land(st, r)
    sold = income = 0.0
    treasury_role = 0
    for _ in range(12):
        weeks(core, 1)
        w = st._subsistence_week
        assert (w["surplus"] <= np.maximum(0.0, w["harvest"] - w["staple_need"]) + 1e-9).all() and (w["stored"] <= np.bincount(
            st.pop_region_id, weights=w["surplus"], minlength=w["stored"].size) + 1e-9).all()
        if "sold" in w:
            sold += w["sold"].sum()
            income += w["sales"].sum()
            bought = np.bincount(st.pop_region_id, weights=st.pop_alloc_good_qty[:, T.GRAIN], minlength=w["sold"].size)
            taken = np.bincount(st.bldg_region_id, weights=np.where(st.bldg_in_good_ids == T.GRAIN, st.bldg_alloc_in_qty, 0.0).sum(axis=1), minlength=w["sold"].size)
            assert (w["sold"] <= bought + taken + 1e-6).all()
            treasury_role += int(w["sold"][r] > 0)
        assert st.bldg_revenue.min() >= -1e-6
    assert sold > 0 and income > 0 and treasury_role > 0  # weeks() has checked that no money or goods came out of nowhere


def test_a_low_wage_does_not_draw_a_household_from_its_land_and_a_good_one_does():
    taken = {}
    for name, wage in (("low", 0.001), ("good", 1000.0)):
        core = game(BOTH)
        st = core.state
        r = st.region_code_to_idx["hist1836.FRA_BRITTANY"]
        b = no_farm_land(st, r)
        T.regroup(st)
        lost, out = (group(st, r, K.PROF_FARMER, k) for k in (T.LOST, T.OUT))
        T._move(st, np.array([lost]), np.array([out]), np.array([int(st.pop_size[lost])]))  # nobody is looking for a job
        T.harvest(st)
        assert st._subsistence_week["per_head"][r] > 0
        st.bldg_job_slots[b, K.PROF_FARMER] = 50
        st.bldg_employed_by_prof[b, K.PROF_FARMER] = 50
        st.bldg_employment_ratio[b] = 1.0
        st.bldg_wage_rate[b] = wage
        people = int(st.pop_size.sum())
        T.after_stage8(st)
        taken[name] = int(st.bldg_employed_by_prof[b, K.PROF_FARMER].sum())
        job = group(st, r, K.PROF_FARMER, T.JOB)
        assert int(st.pop_size.sum()) == people and st.pop_size[job] == int(taken[name] * T._household(st)[r])
        assert (st.bldg_employment_ratio[b] == (1.0 if name == "good" else 0.0)).all()
        # the land the job takes is no longer the households'
        free = st._subsistence_week["land_free"][r]
        T.harvest(st)
        assert (st._subsistence_week["land_free"][r] < free) == (name == "good")
    assert taken["low"] == 0 and taken["good"] >= 50


def test_who_lost_a_job_takes_any():
    core = game(BOTH)
    st = core.state
    r = st.region_code_to_idx["hist1836.FRA_BRITTANY"]
    b = no_farm_land(st, r)
    T.regroup(st)
    assert st.pop_size[group(st, r, K.PROF_FARMER, T.LOST)] > 0
    T.harvest(st)
    st.bldg_job_slots[b, K.PROF_FARMER] = st.bldg_employed_by_prof[b, K.PROF_FARMER] = 10
    st.bldg_wage_rate[b] = 0.001
    T.after_stage8(st)
    assert (st.bldg_employed_by_prof[b, K.PROF_FARMER] == 10).all()


# ------------------------------------------------------------------------------------------------ region split, save, screen
def test_a_region_split_keeps_the_groups_the_land_and_the_grain():
    core = game({**BOTH, "feeds": 2.0, "land": 2.0})
    st = weeks(core, 8)
    prov = st.province_region_id
    owner = st.region_owner_country_id
    r = next(i for i in np.argsort(-np.bincount(prov[prov >= 0], minlength=owner.size)).tolist() if st.region_idx_to_code[i].startswith("hist1836.USA"))
    core.set_player_country(int(owner[r]))
    uids = [int(u) for u in st.province_uid[prov == r]]
    size = {k: int(st.pop_size[(st.pop_region_id == r) & (st.m5b_subsistence["status"] == k)].sum()) for k in (T.JOB, T.LOST, T.OUT)}
    b = st.m5b_subsistence
    land, claim, everyone = float(b["prov_food"][prov == r].sum()), float(b["claim"].sum()), int(st.pop_size.sum())
    done = None
    for cut in range(1, len(uids)):
        from game.geo.region_edit import apply_split

        verdict, new = apply_split(st, SplitRegionCommand(int(owner[r]), int(st.region_uid[r]), tuple(sorted(uids)[:cut]), tuple(sorted(uids))), core.player_country_id)
        if verdict.ok:
            done = new
            break
    assert done is not None
    b = T.align(st)
    rows = np.isin(st.pop_region_id, (r, done))
    assert int(st.pop_size.sum()) == everyone and b["claim"].sum() == pytest.approx(claim)
    assert {k: int(st.pop_size[rows & (b["status"] == k)].sum()) for k in size} == size
    assert b["prov_food"][np.isin(st.province_region_id, (r, done))].sum() == pytest.approx(land)
    weeks(core, 6)


@pytest.mark.parametrize("options", [{"split": True}, {"farm": True}, BOTH, {**BOTH, "feeds": 2.0, "unknown_land": 1.0}])
def test_a_saved_game_goes_on_exactly_as_if_never_saved(options, tmp_path):
    a = game(options)
    weeks(a, 30)
    b = load_simulation(save_simulation(a, tmp_path / "x.sav"), context_of(a))
    assert b.player_country_id == 0 and b.get_state_hash() == a.get_state_hash()
    weeks(a, 25)
    weeks(b, 25)
    assert a.get_state_hash() == b.get_state_hash()


def test_the_save_opens_only_in_the_same_trial_and_never_as_a_normal_save(tmp_path):
    core = game(BOTH)
    weeks(core, 2)
    path = Path(save_simulation(core, tmp_path / "x.sav"))
    for ctx in (None, NO_CONTEXT, context_of(game({"split": True})), context_of(game({**BOTH, "h": 1.0})), context_of(game())):
        with pytest.raises(SaveLoadError):
            load_simulation(path, ctx)
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), strict_map_key=False)

    def refused(change):
        bad = msgpack.unpackb(msgpack.packb(env, use_bin_type=True), strict_map_key=False)
        change(bad)
        bad = bad.get("only", bad)
        (tmp_path / "bad.sav").write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(bad, use_bin_type=True)))
        with pytest.raises(SaveLoadError):
            load_simulation(tmp_path / "bad.sav", context_of(core))

    block = env["state"]["m5b_subsistence"]
    assert len(block["status"]) == core.state.pop_id.size
    for change in (lambda e: e.update(only=e["state"]), lambda e: e.update(player_uid=999), lambda e: e.update(options_sha256="0"),
                   lambda e: e["state"]["m5b_subsistence"]["status"].pop(), lambda e: e["state"]["m5b_subsistence"]["status"].__setitem__(0, 9),
                   lambda e: e["state"]["m5b_subsistence"]["claim"].__setitem__(0, -1.0), lambda e: e["state"]["m5b_subsistence"]["prov_h"].__setitem__(0, float("nan")),
                   lambda e: e["state"]["m5b_subsistence"]["options"].update(h=2.0), lambda e: e["state"]["m5b_subsistence"].pop("jobs"),
                   lambda e: e["state"]["m5b_subsistence"]["jobs"][0].__setitem__(1, 7), lambda e: e["state"].update(m46_resources={"x": 1})):
        refused(change)


def test_the_region_screen_names_the_groups():
    core = game(BOTH)
    r = core.state.region_code_to_idx["hist1836.FRA_BRITTANY"]
    names = {(p.group[0] if p.group else "", p.profession) for p in next(x for x in build_state_diff(core).regions if x.region_id == r).pops}
    assert {("취업", "FARMER"), ("밖", "FARMER"), ("", "CAPITALIST")} <= names
    assert all(p.group is None for x in build_state_diff(game()).regions for p in x.pops)


def test_same_seed_same_hash_and_the_tool_agrees():
    a = C.run("both", 42, True, 60)
    b = C.run("both", 42, True, 60, resume_at=30)
    assert a["problem_count"] == b["problem_count"] == 0 and a["rows"][-1]["hash"] == b["rows"][-1]["hash"] and a["laws_and_tax_unchanged"]
    x = C.summary(a, a["rows"][-1])
    assert x["intake"] + x["unmet"] == pytest.approx(1.0, abs=1e-6) and 0 < x["own_share"] < x["intake"]
