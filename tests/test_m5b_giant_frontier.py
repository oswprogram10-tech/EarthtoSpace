"""ETS-M5B-GIANT-R2: the four giant orbits played through the shared rules of game.space.frontier.

They run only where the shared rules know orbits (solid-worlds branch + docs/m5b_giant_orbit_shared_request.patch); before
that combination they are skipped, which is not a pass. The product policy answers nothing, so there every order is
refused. The played tests use the fixture policy, which nobody approved: they show that the rules work, not that a number
or a permission is right. Everything goes through the player's commands."""

from __future__ import annotations

import json

import numpy as np
import pytest

import game.core.engine  # noqa: F401
from game.space import giant_orbital as G

try:
    G.world_adapter()
except G.GiantOrbitalError as exc:
    pytest.skip(f"공용 규칙 결합 전: {exc}", allow_module_level=True)

from game.core.commands import BuildModuleCommand, FrontierCommand  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.space import frontier as F, settlement as S  # noqa: E402
from tools import m5b_solid_worlds_flow as flow  # noqa: E402

SHORT = 8 / 37  # the shortening of the existing Mars leg; an open question, used here only to keep the tests short
FOUND_HOLDS = "operator_right,site_activation,leg_model,leg_capacity,store_capacity,radiation_index"


def _core(policy, owner="EUR", seed=1000):
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=seed, m5b_frontier=policy)
    core.set_player_country(int(core.state.country_code_to_idx[owner]))
    return core


def _order(core, action, body, **kw):
    core.enqueue_commands([FrontierCommand(country_id=int(core.player_country_id), action=action, body_id=body,
                                           **{"request_id": "t", **kw})])
    core.apply_pending_commands()
    return next((code for _cmd, code in core.last_command_rejections), "OK")


def _step(core):
    st = core.state
    before = float(st.total_system_money())
    core.step_week()
    drift = float(st.total_system_money()) - before - float(st.tick_money_minted) + float(st.tick_money_burned)
    assert abs(drift) < 1e-9 * before + 1e-2


@pytest.fixture(scope="module")
def policy(tmp_path_factory):
    return str(flow.compressed(SHORT, tmp_path_factory.mktemp("policy")))


@pytest.fixture(scope="module")
def four_surveyed(policy, tmp_path_factory):
    """One country surveys all four giants in one game (a failed probe is sent again), then the game is saved."""
    core = _core(policy)
    while any(flow._status(core.state, b) != F.DONE for b in G.BODIES):
        core.enqueue_commands([c for b in G.BODIES if flow._status(core.state, b) != F.DONE for c in flow.orders(core, b, 0)])
        _step(core)
        assert core.state.current_week < 4000
    return save_simulation(core, tmp_path_factory.mktemp("four") / "surveyed.sav"), context_of(core)


def _surveyed(four_surveyed):
    return load_simulation(four_surveyed[0], experiment=four_surveyed[1])


# ------------------------------------------------------------------------------------------------ the product: all refused
def test_the_product_policy_refuses_every_order_by_name_of_the_open_question():
    core = _core(True)
    h0 = core.get_state_hash()
    for b in G.BODIES:
        assert _order(core, "survey", b) == "M5B_HOLD:survey_mission,leg_model"
        cond = ",conditions.outer_moon_hub,conditions.orbital_technology,conditions.station_orbit"
        cond += ",conditions.active_magnetic_shielding" if b == "jupiter_orbit" else ""
        assert _order(core, "found", b) == "M5B_HOLD:" + FOUND_HOLDS + cond
        assert _order(core, "dispatch", b) == "M5B_HOLD:uncrewed_operation"
    assert core.get_state_hash() == h0


def test_a_design_condition_alone_keeps_a_surveyed_giant_closed(policy, tmp_path):
    raw = json.loads(open(policy, encoding="utf-8").read())
    raw["values"]["conditions"]["jupiter_orbit"].remove("active_magnetic_shielding")
    f = tmp_path / "p.json"
    f.write_text(json.dumps(raw), encoding="utf-8")
    st = _core(str(f)).state
    assert F.holds(st, "jupiter_orbit", "found") == ["conditions.active_magnetic_shielding"]
    assert F.holds(st, "saturn_orbit", "found") == [] and F.holds(st, "vesta", "found") == []


def test_no_founding_without_a_survey_and_a_giant_itself_is_no_world(policy):
    core = _core(policy)
    h0 = core.get_state_hash()
    assert [_order(core, "found", b) for b in G.BODIES] == ["M5B_UNEXPLORED"] * 4
    assert [_order(core, "found", b.split("_")[0]) for b in G.BODIES] == ["M5B_UNKNOWN_WORLD"] * 4
    assert core.get_state_hash() == h0


def test_registering_the_orbits_changes_no_week_of_a_game_that_does_not_use_them(policy):
    on, off = _core(policy), SimulationCore.load_scenario(flow.SCENARIO, seed=1000)
    off.set_player_country(int(on.player_country_id))
    for _ in range(30):
        on.step_week()
        off.step_week()
    on.state.m5b_frontier = {}
    assert on.get_state_hash() == off.get_state_hash()


# ------------------------------------------------------------------------------------------------ four stations, one game
def test_four_stations_in_one_game(four_surveyed, tmp_path):
    core = _surveyed(four_surveyed)
    st = core.state
    old = {f: getattr(st, f).copy() for p in ("region_", "bldg_", "edge_", "pop_", "country_") for f in F._array_fields(st, p)}
    money, n_r = float(st.total_system_money()), int(st.region_id.shape[0])
    for b in G.BODIES:
        assert _order(core, "found", b) == "OK" and _order(core, "found", b) == "M5B_ALREADY_FOUNDED"
    for f, a in old.items():
        assert np.array_equal(getattr(st, f)[: a.shape[0]], a), f
    rows = [F.site_region(st, b) for b in G.BODIES]
    assert rows == list(range(n_r, n_r + 4)) and len(set(st.region_uid.tolist())) == n_r + 4
    n_b = old["bldg_id"].shape[0]
    assert not st.bldg_cash_reserve[n_b:].any() and not st.bldg_reserved_cash[n_b:].any() and not st.bldg_level[n_b:].any()
    # every old row is bit-identical and every new one is 0; only the order numpy adds them in moves the last bit
    assert float(st.total_system_money()) == pytest.approx(money, rel=1e-15) and not st.region_stockpile[rows].any()
    hub = int(st.region_code_to_idx[F.HUB_CODE])
    for r in rows:  # one way there, straight from the shared hub: never through anybody's base
        assert st.edge_from_region[(st.edge_from_region == r) | (st.edge_to_region == r)].tolist() == [hub]
    assert not any(S.residents(st, r) for r in rows) and G.orbit_errors(st) == [] and F.errors(st) == []
    # real API: opens in a session with the same worlds, nowhere else, and is never a plain save
    path = save_simulation(core, tmp_path / "four.sav")
    for ctx in (None, context_of(SimulationCore.load_scenario(flow.SCENARIO, seed=1000)), context_of(_core(True))):
        with pytest.raises(SaveLoadError):
            load_simulation(path, experiment=ctx)
    back = load_simulation(path, experiment=context_of(core))
    assert back.get_state_hash() == core.get_state_hash() and F.site_bodies(back.state) == sorted(G.BODIES)
    for _ in range(20):
        _step(core)
        back.step_week()
    assert back.get_state_hash() == core.get_state_hash() and G.orbit_errors(st) == []


def test_two_games_side_by_side_do_not_see_each_other(four_surveyed, tmp_path):
    sites = S.SITES
    plain = SimulationCore.load_scenario(flow.SCENARIO, seed=1000)
    alone = SimulationCore.load_scenario(flow.SCENARIO, seed=1000)
    core = _surveyed(four_surveyed)
    assert _order(core, "found", "saturn_orbit") == "OK"
    for _ in range(10):  # interleaved, in one process
        _step(core)
        plain.step_week()
    for _ in range(10):
        alone.step_week()
    assert plain.get_state_hash() == alone.get_state_hash() and plain.state.region_id.shape[0] == 14
    assert S.SITES is sites and len(sites) == 4
    assert load_simulation(save_simulation(plain, tmp_path / "p.sav")).get_state_hash() == plain.get_state_hash()


def test_an_orbit_and_solid_worlds_in_one_game(four_surveyed):
    core = _surveyed(four_surveyed)
    while flow._status(core.state, "phobos") != F.DONE:
        core.enqueue_commands(flow.orders(core, "phobos", 0))
        _step(core)
    st = core.state
    for b in ("jupiter_orbit", "phobos", "neptune_orbit"):
        assert _order(core, "found", b) == "OK"
    kinds = {b: int(st.region_node_type[F.site_region(st, b)]) for b in F.site_bodies(st)}
    assert kinds == {"jupiter_orbit": K.NODE_TYPE_ORBITAL_STATION, "neptune_orbit": K.NODE_TYPE_ORBITAL_STATION,
                     "phobos": K.NODE_TYPE_SURFACE_OUTPOST}
    assert len(set(st.region_uid.tolist())) == st.region_uid.shape[0] and len(set(st.bldg_uid.tolist())) == st.bldg_uid.shape[0]
    assert G.orbit_errors(st) == [] and F.errors(st) == []


@pytest.mark.parametrize("name,value,key", [
    ("region_node_type", K.NODE_TYPE_SURFACE_OUTPOST, "NODE_TYPE"), ("region_has_atmosphere", 1, "OPEN_AIR"), ("region_layer", 0, "LAYER")])
def test_the_contract_check_finds_a_broken_row(four_surveyed, name, value, key):
    core = _surveyed(four_surveyed)
    assert _order(core, "found", "uranus_orbit") == "OK"
    r, arr = F.site_region(core.state, "uranus_orbit"), getattr(core.state, name)
    assert int(arr[r]) != value
    arr[r] = value  # the only written row in this file, on a throw-away game
    assert f"uranus_orbit: {key}" in G.orbit_errors(core.state)


# ------------------------------------------------------------------------------------------------ the reported payroll fault
@pytest.mark.parametrize("body", G.BODIES)
def test_new_buildings_with_nobody_there_hire_nobody_and_pay_nobody(body, four_surveyed):
    core = _surveyed(four_surveyed)
    st = core.state
    assert _order(core, "found", body) == "OK"
    r = F.site_region(st, body)
    bs, done = S._site_buildings(st, r), {}
    ordered = False
    for _ in range(1500):
        stocked = not np.any((st.region_stockpile[r] < 0.25 * st.region_stockpile_max[r])[flow.SHIPPED])
        if stocked and not ordered:
            core.enqueue_commands([BuildModuleCommand(country_id=int(core.player_country_id), site_id=r, priority_slot=0,
                                                      module_type_id=st.bldg_idx_to_key[b]) for b in bs])
            ordered = True
        _step(core)
        assert S.residents(st, r) == 0 and G.orbit_errors(st) == []
        assert not st.bldg_employed_by_prof[bs].any() and not st.bldg_wages_paid[bs].any()
        for b in bs:
            if int(st.bldg_level[b]) > 0:
                done.setdefault(b, int(st.current_week))
        if len(done) == len(bs) and st.current_week > max(done.values()) + 5:
            return
    raise AssertionError(f"built {len(done)} of {len(bs)}")


# ------------------------------------------------------------------------------------------------ the whole loop
def _loop(body, tmp_path, **kw):
    r = flow.run(body, save_dir=tmp_path, **kw)
    assert r["ok"], r
    m, t = r["marks"], r["transit_weeks"]
    assert m["surveyed"] >= t - 1 and m["first_delivery"] >= m["founded"] + t and m["built"] > m["first_delivery"]
    assert m["crew_landed"] >= m["crew_departed"] + t and m["crew_home"] >= m["going_home"] + t
    assert r["totals"]["arrived"] == 25 and r["totals"]["returned"] > 0


@pytest.mark.parametrize("body", G.BODIES)
def test_survey_to_return_with_shorter_trips(body, tmp_path):
    _loop(body, tmp_path, weeks_factor=SHORT)


def test_the_same_loop_with_the_other_countries_ai_and_another_seed():
    a, b = (flow.run("jupiter_orbit", owner="CHI", seed=42, ai="others", resume=False, weeks_factor=SHORT) for _ in range(2))
    assert a["ok"] and a["hash"] == b["hash"], a


@pytest.mark.slow
@pytest.mark.parametrize("body", G.BODIES)
def test_survey_to_return_with_the_real_trip_times(body, tmp_path):
    _loop(body, tmp_path)
