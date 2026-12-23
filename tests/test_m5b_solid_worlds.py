"""ETS-M5B-SOLID-WORLD-EXPANSION-R1: the 31 solid worlds the 2035 scenario only draws on the map.

The product policy leaves its questions open, so there every world is refused by name of the open question. The played tests
use the fixture policy (approved by nobody): survey -> found -> real deliveries -> five facilities -> uncrewed oxygen and
water -> crew -> life there -> home, through the engine and the player's own commands, no state written by the test."""

import json
from pathlib import Path

import numpy as np
import pytest

import game.core.engine  # noqa: F401
from game.core.commands import BuildModuleCommand, FrontierCommand, LaunchMissionCommand
from game.core.constants import PROF_LABORER, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy.logistics import build_market_path_tables, reorder_only_regions
from game.space import frontier as F, settlement as S
from tools import m5b_solid_catalog as catalog_tool, m5b_solid_worlds_flow as flow

BODIES = (
    "mercury", "venus", "phobos", "deimos", "vesta", "pallas", "hygiea", "ryugu", "apophis",
    "io", "europa", "ganymede", "callisto",
    "titan", "enceladus", "rhea", "iapetus", "mimas", "tethys", "dione",
    "miranda", "ariel", "umbriel", "titania", "oberon", "triton",
    "pluto", "charon", "haumea", "makemake", "eris")
DESIGN_UNCREWED = {"venus", "ryugu", "umbriel", "haumea"}
# one per class; all 31 run in tools/m5b_solid_worlds_flow.py
END_TO_END = ("mercury", "apophis", "phobos", "vesta", "europa")
END_TO_END_SLOW = ("titan", "miranda", "oberon", "triton")
# The worlds beyond Neptune: with the real 2400-5300 weeks one way the base runs dry before its first regular supplies come and
# facilities go bankrupt (haumea, eris; report, section 4), so nothing here claims that loop works. They pass with the trips
# shortened like the Mars leg (8/37). Charon passes with the real trip as well (own test below).
END_TO_END_SHORTER = ("pluto", "charon", "haumea", "makemake", "eris")
SCENARIO, FIXTURE = flow.SCENARIO, flow.FIXTURE


def _core(policy=str(FIXTURE), owner="EUR", seed=1000):
    core = SimulationCore.load_scenario(SCENARIO, seed=seed, m5b_frontier=policy)
    core.set_player_country(int(core.state.country_code_to_idx[owner]))
    return core


def _order(core, action, body, **kw):
    c = kw.pop("country_id", int(core.player_country_id))
    core.enqueue_commands([FrontierCommand(country_id=c, action=action, body_id=body, **{"request_id": "t", **kw})])
    core.apply_pending_commands()
    return next((code for _cmd, code in core.last_command_rejections), "OK")


def _founded(body="phobos", owner="EUR"):
    """Survey by the real mission and found; the weeks are really played."""
    core = _core(owner=owner)
    for _ in range(400):
        core.enqueue_commands([c for c in flow.orders(core, body, 60) if isinstance(c, FrontierCommand)])
        core.step_week()
        if body in core.state.m5b_frontier["sites"]:
            return core
    raise AssertionError("no base after 400 weeks")


@pytest.fixture(scope="module")
def surveyed_save(tmp_path_factory):
    """Phobos surveyed (nothing founded), saved: every test opens its own copy."""
    core = _core()
    while flow._status(core.state, "phobos") != F.DONE:
        core.enqueue_commands(flow.orders(core, "phobos", 60) if flow._status(core.state, "phobos") != F.DONE else [])
        core.step_week()
    return save_simulation(core, tmp_path_factory.mktemp("phobos") / "surveyed.sav"), context_of(core)


def _surveyed(surveyed_save):
    return load_simulation(surveyed_save[0], experiment=surveyed_save[1])


# ------------------------------------------------------------------------------------------------ catalog and policy
def test_catalog_is_exactly_the_31_map_only_solids_and_equals_its_formula():
    assert tuple(b for b, w in F.worlds().items() if w.adapter.kind == "solid") == BODIES and len(BODIES) == 31
    assert all(w.adapter.solid == (b in BODIES) for b, w in F.worlds().items())
    assert {b for b, w in F.worlds().items() if w.row["design_uncrewed"]} == DESIGN_UNCREWED
    assert catalog_tool.main(["--check"]) == 0


def test_product_policy_decides_nothing():
    p = F.load_policy()
    assert p["approved"] is False and all(v in (None, {}) for v in p["values"].values())


@pytest.mark.parametrize("key,bad", [
    ("leg_capacity", 0.0), ("leg_capacity", float("nan")), ("uncrewed_operation", 1.5), ("survey_mission", "mission.none"),
    ("store_capacity", {"goods.steel": 1.0}), ("leg_model", {"kind": "magic", "weeks_factor": 1.0}),
    ("leg_model", {"kind": "least_energy", "weeks_factor": 0.0}), ("operator_right", "sovereign"),
    ("site_activation", "free_base"), ("crewed", {"venus": 1})])
def test_bad_policy_values_are_refused(tmp_path, key, bad):
    p = json.loads(FIXTURE.read_text(encoding="utf-8"))
    p["values"][key] = bad
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p), encoding="utf-8")
    with pytest.raises(F.FrontierError):
        _core(policy=str(f))


# ------------------------------------------------------------------------------------------------ every body, refused
@pytest.fixture(scope="module")
def product_core():
    return _core(policy=True)


@pytest.mark.parametrize("body", BODIES)
def test_product_policy_holds_every_world_by_name_of_the_open_question(product_core, body):
    core = product_core
    h0 = core.get_state_hash()
    assert _order(core, "survey", body) == "M5B_HOLD:survey_mission,leg_model"
    found = _order(core, "found", body)
    want = "operator_right,site_activation,leg_model,leg_capacity,store_capacity,radiation_index"
    assert found == "M5B_HOLD:" + want + (",gravity_g" if body == "apophis" else "")
    assert _order(core, "dispatch", body) == "M5B_HOLD:uncrewed_operation" + (",crewed" if body in DESIGN_UNCREWED else "")
    assert core.get_state_hash() == h0  # a refused order changes nothing


@pytest.fixture(scope="module")
def fixture_core():
    return _core()


@pytest.mark.parametrize("body", BODIES)
def test_no_shortcut_for_any_world_even_with_a_full_policy(fixture_core, body):
    core = fixture_core
    h0 = core.get_state_hash()
    other = (int(core.player_country_id) + 1) % 6
    assert _order(core, "survey", body, country_id=other) == "M5B_NOT_PLAYER"
    assert _order(core, "survey", body, request_id="") == "M5B_BAD_REQUEST"
    assert _order(core, "found", body) == "M5B_UNEXPLORED"
    for action in F.CREW_ACTIONS:
        assert _order(core, action, body, region_id=2, profession=PROF_LABORER, count=1) == "M5B_NO_SITE"
    assert _order(core, "annex", body) == "M5B_BAD_ACTION"
    assert core.get_state_hash() == h0


@pytest.mark.parametrize("body", BODIES)
def test_survey_of_every_world_is_a_paid_flight_of_the_real_length(body):
    core = _core(owner=flow.owner_for(body))
    st, me = core.state, int(core.player_country_id)
    money = float(st.country_treasury[me])
    assert _order(core, "survey", body) == "OK"
    m = next(m for m in st.active_missions if m.get("world_body") == body)
    spec = F.worlds()[body].row["leg_from_leo"]
    assert int(m["total_weeks"]) >= int(spec["transit_weeks"]) and int(m["target_region_id"]) == -1
    assert float(st.country_treasury[me]) < money
    assert _order(core, "survey", body) == "M5B_SURVEY_RUNNING" and _order(core, "found", body) == "M5B_UNEXPLORED"


def test_off_game_refuses_and_carries_nothing():
    core = SimulationCore.load_scenario(SCENARIO, seed=1000)
    core.set_player_country(0)
    h0 = core.get_state_hash()
    assert core.state.m5b_frontier == {} and _order(core, "survey", "vesta") == "M5B_FRONTIER_OFF"
    assert core.get_state_hash() == h0 and not reorder_only_regions(core.state).any()


def test_switched_on_but_unused_plays_exactly_the_old_game():
    on, off = _core(), SimulationCore.load_scenario(SCENARIO, seed=1000)
    off.set_player_country(int(on.player_country_id))
    for _ in range(30):
        on.step_week()
        off.step_week()
    on.state.m5b_frontier = {}
    assert on.get_state_hash() == off.get_state_hash()


def test_other_scenarios_and_other_experiments_cannot_switch_it_on():
    with pytest.raises(F.FrontierError):
        SimulationCore.load_scenario(SCENARIO.parent / "scenario_1957.json", seed=1000, m5b_frontier=str(FIXTURE))
    with pytest.raises(F.FrontierError):
        SimulationCore.load_scenario(SCENARIO, seed=1000, m5b_frontier=str(FIXTURE), m5b_power=True)
    with pytest.raises(FileNotFoundError):
        SimulationCore.load_scenario(SCENARIO, seed=1000, m5b_frontier="no_such_policy.json")


@pytest.mark.parametrize("name", ["ceres", "psyche", "mars", "luna", "moon", "bennu", "earth", "jupiter", "saturn", "uranus",
                                  "neptune"])
def test_worlds_outside_the_31_get_no_new_right(fixture_core, name):
    """Ceres and Psyche keep their own open transit-right question; the giants belong to another adapter."""
    assert _order(fixture_core, "survey", name) == "M5B_UNKNOWN_WORLD"


# ------------------------------------------------------------------------------------------------ founding
def test_founding_adds_an_empty_base_and_changes_no_existing_row(surveyed_save):
    core = _surveyed(surveyed_save)
    st = core.state
    n_r, n_b, n_e = st.region_id.shape[0], st.bldg_id.shape[0], st.edge_id.shape[0]
    keep = {f: getattr(st, f).copy() for p in ("region_", "bldg_", "edge_", "pop_", "country_", "escrow_", "market_")
            for f in F._array_fields(st, p)}
    money = float(st.total_system_money())
    assert _order(core, "found", "phobos") == "OK"
    for f, old in keep.items():
        assert np.array_equal(getattr(st, f)[: old.shape[0]], old), f
    r = F.site_region(st, "phobos")
    assert (st.region_id.shape[0], st.bldg_id.shape[0], st.edge_id.shape[0]) == (n_r + 1, n_b + 5, n_e + 1) and r == n_r
    assert len(set(st.region_id.tolist())) == n_r + 1 and len(set(st.region_uid.tolist())) == n_r + 1
    assert float(st.region_stockpile[r].sum()) == 0.0 and float(st.region_local_goods[r].sum()) == 0.0
    assert not st.bldg_level[n_b:].any() and not st.bldg_cash_reserve[n_b:].any() and S.residents(st, r) == 0
    assert float(st.total_system_money()) == money
    assert _order(core, "found", "phobos") == "M5B_ALREADY_FOUNDED"
    row = F.worlds()["phobos"].row
    assert int(st.edge_transit_weeks[-1]) == row["leg_from_leo"]["transit_weeks"]
    assert float(st.region_gravity_g[r]) == pytest.approx(row["gravity_g"]) and int(st.edge_to_region[-1]) == r
    assert next(s for s in F.status(st) if s.body_id == "phobos").status == "FOUNDED"


def test_another_country_cannot_found_on_my_survey(surveyed_save):
    core = _surveyed(surveyed_save)
    core.set_player_country(0)
    assert _order(core, "found", "phobos") == "M5B_UNEXPLORED"


def test_every_region_and_building_array_is_classified():
    st = _core().state
    assert set(F._array_fields(st, "region_")) == F._REGION_SET | F._REGION_ZERO
    assert set(F._array_fields(st, "bldg_")) == F._BLDG_SET | F._BLDG_ZERO
    assert not (F._REGION_SET & F._REGION_ZERO) and not (F._BLDG_SET & F._BLDG_ZERO)


def test_empty_base_gets_no_crew_and_no_building_without_delivered_goods(surveyed_save):
    core = _surveyed(surveyed_save)
    st = core.state
    assert _order(core, "found", "phobos") == "OK"
    r, home = F.site_region(st, "phobos"), S._owner_earth_regions(st, int(core.player_country_id))[0]
    code = _order(core, "dispatch", "phobos", region_id=home, profession=PROF_LABORER, count=1)
    assert code not in ("OK", "M5B_NO_SITE") and not F.people_in_transit(st)
    plots = S._site_buildings(st, r)
    core.enqueue_commands([BuildModuleCommand(country_id=int(core.player_country_id), site_id=r,
                                              module_type_id=st.bldg_idx_to_key[b], priority_slot=0) for b in plots])
    for _ in range(F.leg_of(st, "phobos")["transit_weeks"] - 1):  # before any cargo can have landed
        core.step_week()
        assert not st.bldg_level[plots].any() and float(st.region_stockpile[r].sum()) == 0.0
    assert S.residents(st, r) == 0


def test_imports_never_bypass_the_ports_to_a_far_base(surveyed_save):
    core = _surveyed(surveyed_save)
    st = core.state
    before = build_market_path_tables(st)[1].copy()
    assert _order(core, "found", "phobos") == "OK"
    r = F.site_region(st, "phobos")
    assert reorder_only_regions(st).tolist() == [0] * r + [1]
    assert np.array_equal(build_market_path_tables(st)[1], before)
    for _ in range(120):
        core.step_week()
        to_base = np.flatnonzero((st.escrow_status == 0) & (st.escrow_dest_region == r))
        # what flies there never exceeds the store plus the demand of the way (existing order-up-to level)
        for g in set(st.escrow_good_id[to_base].tolist()):
            assert float(st.escrow_qty[to_base][st.escrow_good_id[to_base] == g].sum()) \
                <= float(st.region_stockpile_max[r, g - STOCKPILE_OFFSET]) * 2.0 + 1e-6
        assert to_base.size <= 40
    assert not np.any(st.escrow_origin_region[st.escrow_status >= 0] == r)  # and nothing is ever sent away again


def test_small_loads_wait_and_real_loads_go(surveyed_save):
    core = _surveyed(surveyed_save)
    st = core.state
    assert _order(core, "found", "phobos") == "OK"
    r = F.site_region(st, "phobos")
    sp = next(i for i in range(st.region_stockpile.shape[1]) if st.region_stockpile_max[r, i] == 600.0)  # modules
    near = (st.region_market_id == st.region_market_id[r]) | (st.region_owner_country_id == st.region_owner_country_id[r])
    others = [o for o in np.flatnonzero(near) if o != r]
    keep = np.where(st.region_has_atmosphere != 0, 0.2, 0.5) * st.region_stockpile_max[:, sp]
    for extra, want in ((149.0, 0.0), (151.0, 600.0)):
        st.region_stockpile[others, sp] = keep[others] + extra
        st.region_reorder_req[r, sp] = 600.0
        F.hold_small_loads(st)
        assert float(st.region_reorder_req[r, sp]) == want


# ------------------------------------------------------------------------------------------------ preflight = order
def _survey_cmd(core, body, site=-1):
    return FrontierCommand(country_id=int(core.player_country_id), action="survey", body_id=body, region_id=site, request_id="t")


def _ask_then_order(core, body, site=-1):
    """The answer before the order, and what the engine then does with the very same order on the same state."""
    h0 = core.get_state_hash()
    said, why = F.check(core.state, int(core.player_country_id), int(core.player_country_id), _survey_cmd(core, body, site))
    assert core.get_state_hash() == h0  # asking changes nothing
    did = _order(core, "survey", body, region_id=site)
    assert said == did and (did == "OK") == (body in core.state.m5b_frontier["surveys"])
    if did != "OK":
        assert core.get_state_hash() == h0  # neither does a refused order
    return did, why


@pytest.mark.parametrize("owner,slots", [("USA", 3), ("CHI", 3), ("EUR", 2), ("INI", 2), ("BRZ", 2), ("IDN", 2)])
def test_the_answer_before_a_survey_is_what_the_order_gets_when_the_slots_run_out(owner, slots):
    """79b91c8 answered OK to a fourth survey after three had taken every slot, and the engine then refused it."""
    core = _core(owner=owner)
    st, me = core.state, int(core.player_country_id)
    assert int(st.country_launchpad_free_slots[me]) == slots
    got = [_ask_then_order(core, b) for b in BODIES[:slots + 1]]
    assert got == [("OK", [])] * slots + [("M5B_LAUNCH_REFUSED", ["NO_LAUNCH_SLOT"])]
    assert int(st.country_launchpad_free_slots[me]) == 0 and len(st.active_missions) == slots
    while int(st.country_launchpad_free_slots[me]) == 0:  # the first ship is there: the slot, and the answer, come back
        core.step_week()
        assert st.current_week < 200
    assert _ask_then_order(core, BODIES[slots]) == ("OK", [])


def _empty(good):
    def harm(st, me):
        st.region_stockpile[:, good - STOCKPILE_OFFSET] = 0.0
    return harm


@pytest.mark.parametrize("why,harm", [
    ("NO_FUNDS", lambda st, me: st.country_treasury.__setitem__(me, 1.0)),
    ("NO_PROPELLANT", _empty(50)), ("NO_MODULES", _empty(51)),
    ("ERA_LOCKED", lambda st, me: setattr(st, "era", 1)),
    ("SITE_NOT_AUTHORIZED", None)])
def test_every_other_launch_condition_is_answered_before_the_order_too(why, harm):
    core = _core(owner="EUR")
    st, me = core.state, int(core.player_country_id)
    site = -1
    if harm is None:
        site = int(np.flatnonzero(st.region_owner_country_id != me)[0])
    else:
        harm(st, me)
    code, said = _ask_then_order(core, "vesta", site)
    assert code == "M5B_LAUNCH_REFUSED" and said[0].split(":")[0] == why


# ------------------------------------------------------------------------------------------------ the whole loop
def _loop(body, tmp_path, **kw):
    r = flow.run(body, save_dir=tmp_path, **kw)
    assert r["ok"], r
    m = r["marks"]
    t = r["transit_weeks"]
    assert m["surveyed"] >= t - 1 and m["first_delivery"] >= m["founded"] + t
    assert m["built"] > m["first_delivery"] and m["crew_landed"] >= m["crew_departed"] + t
    assert m["all_landed"] >= m["crew_landed"] and r["least_full_crew"] >= 23
    assert m["going_home"] >= m["crew_landed"] + 60 and m["crew_home"] >= m["going_home"] + t
    assert r["totals"]["arrived"] == 25 and r["totals"]["returned"] > 0
    assert r["delivered"]["goods.spacecraft_modules"] > 0 and r["delivered"]["goods.nuclear_fuel"] > 0
    return r


@pytest.mark.parametrize("body", END_TO_END)
def test_survey_to_return_end_to_end(body, tmp_path):
    _loop(body, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("body", END_TO_END_SLOW)
def test_survey_to_return_end_to_end_far(body, tmp_path):
    _loop(body, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("body", END_TO_END_SHORTER)
def test_survey_to_return_with_shorter_trips(body, tmp_path):
    _loop(body, tmp_path, weeks_factor=8 / 37)


@pytest.mark.slow
def test_a_crew_that_lands_in_two_groups_is_not_counted_as_a_loss(tmp_path):
    """Charon with the real trip: 15 land in W7272, the other 10 fly on and land in W7274. The old number (15, taken while
    they were still flying) stays in the result; the stay is judged from the week all 25 were there."""
    r = _loop("charon", tmp_path)
    m = r["marks"]
    assert (m["crew_landed"], m["all_landed"]) == (7272, 7274)
    assert r["least_people"] == 15 and r["least_full_crew"] == 25 and r["totals"] == {"arrived": 25, "returned": 26}


def test_people_really_lost_during_the_stay_still_fail_the_run(monkeypatch):
    """The other side of the same measure: a third of the crew disappears after everybody had landed."""
    class Harm(flow.Watch):
        def after(self, core, off_ai):
            super().after(core, off_ai)
            if "all_landed" in self.seen and not getattr(self, "done", False):
                self.done, st = True, core.state
                at = np.flatnonzero(st.pop_region_id == F.site_region(st, self.body))
                st.pop_size[at] = st.pop_size[at] * 2 // 3

    monkeypatch.setattr(flow, "Watch", Harm)
    r = flow.run("phobos", resume=False)
    assert not r["ok"] and r["least_full_crew"] < 23
    assert any("모두 도착한 뒤 귀환 전 최저 인원" in e for e in r["errors"]) or r["n_errors"] > len(r["errors"])


def test_same_loop_with_the_other_countries_ai_and_another_seed(tmp_path):
    a = _loop("vesta", tmp_path, seed=42, ai="others", resume=False)
    b = flow.run("vesta", seed=42, ai="others", resume=False)
    assert a["hash"] == b["hash"]


def test_design_uncrewed_world_takes_no_crew_when_the_policy_says_so(tmp_path):
    p = json.loads(FIXTURE.read_text(encoding="utf-8"))
    p["values"]["crewed"]["ryugu"] = False
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p), encoding="utf-8")
    core = _core(policy=str(f), owner="CHI")
    while "ryugu" not in core.state.m5b_frontier["sites"]:
        core.enqueue_commands(flow.orders(core, "ryugu", 60))
        core.step_week()
        assert core.state.current_week < 300
    assert _order(core, "dispatch", "ryugu", region_id=1, profession=PROF_LABORER, count=1) == "M5B_DESIGN_UNCREWED"


def test_survey_mission_order_without_a_world_is_the_old_one():
    """The mission lent to the surveys still behaves as before when it is launched the normal way."""
    a = SimulationCore.load_scenario(SCENARIO, seed=1000)
    b = _core()
    for core in (a, b):
        core.set_player_country(2)
        core.enqueue_commands([LaunchMissionCommand(country_id=2, mission_id="mission.neo_survey_probe", launch_site_id=-1)])
        core.apply_pending_commands()
    ma, mb = a.state.active_missions[-1], b.state.active_missions[-1]
    assert ma == mb and "world_body" not in ma


# ------------------------------------------------------------------------------------------------ saves
def test_save_opens_only_with_the_same_worlds_and_policy(surveyed_save, tmp_path):
    path, ctx = surveyed_save
    core = _surveyed(surveyed_save)
    assert core.state.current_week > 0 and core.player_country_id == 2
    for other in (None, context_of(_core(policy=True)), context_of(SimulationCore.load_scenario(SCENARIO, seed=1000))):
        with pytest.raises(SaveLoadError):
            load_simulation(path, experiment=other)


@pytest.mark.parametrize("harm", ["session", "survey", "policy", "plain", "uid", "site"])
def test_damaged_saves_are_refused(surveyed_save, tmp_path, harm):
    import msgpack
    import zstandard

    path, ctx = surveyed_save
    raw = Path(path).read_bytes()
    env = msgpack.unpackb(zstandard.ZstdDecompressor().decompress(raw), raw=False)
    assert env["__save_format__"] == F.SAVE_FORMAT
    block = env["state"]["m5b_frontier"]
    if harm == "session":
        env["session_sha256"] = "0" * 64
    elif harm == "survey":
        block["surveys"]["phobos"]["status"] = F.FLYING
    elif harm == "policy":
        block["policy"]["values"]["leg_capacity"] = 9e9
    elif harm == "plain":
        env = env["state"]
    elif harm == "uid":
        env["player"]["uid"] = 999_999
    elif harm == "site":
        block["sites"]["phobos"] = {"start_variant": F.SITE_PREFIX + "phobos"}
    bad = tmp_path / "bad.sav"
    bad.write_bytes(zstandard.ZstdCompressor().compress(msgpack.packb(env, use_bin_type=True)))
    with pytest.raises(SaveLoadError):
        load_simulation(bad, experiment=ctx)


# ------------------------------------------------------------------------------------------------ the contract for a second adapter
def test_a_world_without_a_surface_is_refused_by_the_surface_rules(tmp_path, monkeypatch):
    cat = tmp_path / "gas.json"
    cat.write_text(json.dumps({"bodies": [{"body_id": "gasball", "name_ko": "시험 거대 행성"}]}), encoding="utf-8")
    fake = F.WorldAdapter(kind="gas", catalog=cat, solid=False)
    real = F.adapters()
    for f in (F.worlds, F.catalog_hashes):
        f.cache_clear()
    monkeypatch.setattr(F, "adapters", lambda: (*real, fake))
    try:
        core = _core()
        assert "gas" in core.state.m5b_frontier["catalogs"]
        for action in ("survey", "found", "dispatch"):
            assert _order(core, action, "gasball") == "M5B_NO_SURFACE"
        assert [s.body_id for s in F.status(core.state)] == [b for b in F.worlds() if b != "gasball"]
    finally:
        for f in (F.worlds, F.catalog_hashes):
            f.cache_clear()
