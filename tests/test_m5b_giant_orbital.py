"""ETS-M5B-GIANT-ORBITAL-SETTLEMENT-R1: civilian orbital stations around the four giant planets (candidate, OFF).

The chain is run with the game's own commands on the unmodified engine. What the design has not decided (route numbers,
exploration mission, technology condition, Jupiter's shielding, the first oxygen of an uncrewed station) is given here as
FIXTURE values only: they show that the adapter and the shared rules fit together, not that the numbers are approved."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import game.core.engine  # noqa: F401  (engine before game.space)
from game.core import constants as K
from game.core.commands import BuildModuleCommand, SettlementCommand
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.space import giant_orbital as G
from game.space import settlement as S

SCEN = "data/scenario_2035.json"
ROOT = Path(__file__).resolve().parents[1]
FOUR = pytest.mark.parametrize("code", G.CODES)
FIXTURE_MISSION = "mission.neo_survey_probe"  # the only uncrewed deep-space probe there is; a Bennu mission by design
FIXTURE_TECH = ("tech.commercial_fission",)   # the USA starts with it, Brazil does not
LIFE_ICE, LIFE_OUT = 8.0, 3000.0              # one week of a level-1 life support plant (scenario data)


def _route(code, **kw) -> G.RouteInput:
    """Fixture: the scenario's own LEO -> Bennu edge numbers with a longer flight; Jupiter's window is the design's 57 weeks."""
    d = dict(from_code="earth_leo_hub", delta_v=4.8, transit_weeks=8, synodic_weeks=57 if code == G.CODES[0] else 53,
             window_offset=4, propellant_per_unit=0.2, capacity_max=1000.0)
    d.update(kw)
    return G.RouteInput(**d)


def _inputs(*codes, **kw) -> G.Inputs:
    d = dict(label="test fixture", routes={c: _route(c) for c in codes}, exploration_mission=FIXTURE_MISSION,
             technology=FIXTURE_TECH, prerequisites_met=frozenset({"active_magnetic_shielding"}), activation=G.ACTIVATION_RULE)
    d.update(kw)
    return G.Inputs(**d)


def _core(inputs=None, on=True, seed=1000, player="USA") -> SimulationCore:
    core = SimulationCore.load_scenario(SCEN, seed=seed)
    if on:
        G.enable_state(core.state, inputs)
    core.set_player_country(int(core.state.country_code_to_idx[player]))
    return core


def _explored(code, inputs=None, **kw) -> tuple[SimulationCore, G.Inputs]:
    """The real probe, launched and flown by the engine."""
    inputs = inputs or _inputs(code)
    core = _core(inputs, **kw)
    p = core.player_country_id
    why, cmd = G.exploration_order(core.state, inputs, p, p, code)
    assert why == G.OK
    core.enqueue_commands([cmd])
    r = G.site_index(core.state, code)
    for _ in range(9):
        core.step_week()
        assert not core.last_command_rejections
    assert int(core.state.region_explored[r]) == 1
    return core, inputs


def _step(core) -> None:
    m0 = core.get_total_system_money()
    core.step_week()
    st = core.state
    assert core.get_total_system_money() - m0 == pytest.approx(st.tick_money_minted - st.tick_money_burned, abs=1e-3)


def _same_prefix(a, b) -> list[str]:
    """Fields of ``a`` that ``b`` (which has more rows) does not repeat exactly."""
    out = []
    for f in dataclasses.fields(type(a)):
        x, y = getattr(a, f.name), getattr(b, f.name)
        if isinstance(x, np.ndarray):
            y = y[tuple(slice(0, s) for s in x.shape)]
            if x.dtype != y.dtype or x.tobytes() != np.ascontiguousarray(y).tobytes():
                out.append(f.name)
        elif isinstance(x, list) and f.name.startswith("region_"):
            if x != y[: len(x)]:
                out.append(f.name)
        elif f.name == "region_code_to_idx":
            if x != {k: v for k, v in y.items() if k in x}:
                out.append(f.name)
        elif x != y:
            out.append(f.name)
    return out


# ------------------------------------------------------------------------------------------------ data and gate
def test_catalog_is_orbit_only_and_gives_nothing_away():
    raw = json.loads(G.DATA_PATH.read_text(encoding="utf-8"))
    assert [s["code"] for s in raw["sites"]] == list(G.CODES) and raw["status"] == "CANDIDATE_OFF"
    for s in raw["sites"]:
        assert s["node_type"] == "ORBITAL_STATION" and s["layer"] == "DEEP_SPACE"
        assert s["route"] is None and s["exploration_mission"] is None and s["technology_condition"] is None
        assert not {"owner", "owner_country", "pops", "buildings", "stockpiles", "provinces", "market"} & set(s)
    assert [e.synodic_weeks_design for e in G.load_catalog()] == [57, None, None, None]


@pytest.mark.parametrize("change", [
    lambda s: s.update(owner_country="USA"), lambda s: s.update(node_type="SURFACE_OUTPOST"),
    lambda s: s.update(route={"transit_weeks": 9}), lambda s: s.pop("planet"), lambda s: s.update(semi_major_axis_au=0),
    lambda s: s.update(code="jupiter_surface_colony")])
def test_catalog_refuses_other_shapes(tmp_path, change):
    raw = json.loads(G.DATA_PATH.read_text(encoding="utf-8"))
    change(raw["sites"][0])
    f = tmp_path / "x.json"
    f.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(G.GiantOrbitalError):
        G.load_catalog(f)


def test_nothing_in_the_game_switches_it_on():
    hits = [p for d in ("game", "build", "tools", "endgame") for p in (ROOT / d).rglob("*.py")
            if "giant_orbital" in p.read_text(encoding="utf-8") and p.name != "giant_orbital.py"]
    assert hits == []
    code = ("import sys, game.core.engine as e; c = e.SimulationCore.load_scenario('data/scenario_2035.json', seed=1); "
            "assert 'game.space.giant_orbital' not in sys.modules; from game.space import settlement as S; "
            "assert len(S.SITES) == 4 and 'jupiter_orbital_station' not in c.state.region_code_to_idx")
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=120)


def test_scenario_files_know_no_giant_site():
    for name in ("scenario_1836", "scenario_1957", "scenario_2035", "m1_scenario"):
        text = (ROOT / "data" / f"{name}.json").read_text(encoding="utf-8")
        assert not any(c in text for c in G.CODES)


def test_only_a_fresh_plain_2035_start():
    for scen in ("data/scenario_1957.json", "data/m1_scenario.json"):
        with pytest.raises(G.GiantOrbitalError):
            G.enable_state(SimulationCore.load_scenario(scen, seed=1).state)
    core = _core()
    with pytest.raises(G.GiantOrbitalError):
        G.enable_state(core.state)  # twice
    late = _core(on=False)
    late.step_week()
    with pytest.raises(G.GiantOrbitalError):
        G.enable_state(late.state)
    with pytest.raises(G.GiantOrbitalError):
        G.enable_state(SimulationCore.load_scenario(SCEN, seed=1, m5b_settlement=S.ARCADIA_VARIANT).state)


@pytest.mark.parametrize("kw", [dict(from_code="mars_arcadia"), dict(from_code="nowhere"), dict(capacity_max=0.0),
                                dict(capacity_max=float("nan")), dict(transit_weeks=0), dict(transit_weeks=True),
                                dict(synodic_weeks=60), dict(window_offset=57), dict(propellant_per_unit=-1.0)])
def test_bad_route_inputs_change_nothing(kw):
    core = _core(on=False)
    h = core.get_state_hash()
    with pytest.raises(G.GiantOrbitalError):  # Jupiter: 57 weeks is the design's own number, 60 is not accepted
        G.enable_state(core.state, _inputs(routes={G.CODES[0]: _route(G.CODES[0], **kw)}))
    assert core.get_state_hash() == h


# ------------------------------------------------------------------------------------------------ the world stays the same
@pytest.mark.parametrize("inputs", [None, _inputs(*G.CODES)], ids=["catalogue", "with_routes"])
def test_sites_start_empty_and_the_existing_world_does_not_move(inputs):
    a, b = _core(on=False), _core(inputs)
    n = int(a.state.region_id.shape[0])
    st = b.state
    assert n == 14 and int(st.region_id.shape[0]) == 18 and len(set(st.region_uid.tolist())) == 18
    for code in G.CODES:
        r = G.site_index(st, code)
        assert r >= n and int(st.region_owner_country_id[r]) == -1 and int(st.region_market_id[r]) == -1
        assert int(st.region_explored[r]) == 0 and int(st.region_node_type[r]) == K.NODE_TYPE_ORBITAL_STATION
        assert int(st.region_layer[r]) == K.LAYER_DEEP_SPACE and int(st.region_has_atmosphere[r]) == 0
        assert float(st.region_stockpile[r].sum()) == 0.0 == float(st.region_stockpile_max[r].sum())
        assert not (st.bldg_region_id == r).any() and not (st.pop_region_id == r).any()
        s = G.status(st, inputs, code)
        assert (s.stage, s.owner, s.residents, s.built) == ("UNEXPLORED", "", 0, ())
    assert a.get_total_system_money() == b.get_total_system_money()
    for _ in range(30):  # the six bases, Earth, prices, cargo, random numbers: every existing row, byte for byte
        assert _same_prefix(a.state, st) == []
        a.step_week()
        b.step_week()
    assert _same_prefix(a.state, st) == []


def test_existing_world_does_not_move_with_ai():
    from game.ai import evaluate_all_ai_countries

    a, b = _core(on=False), _core(_inputs(*G.CODES))
    for _ in range(24):
        sent = []
        for core in (a, b):
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(6)))
            core.enqueue_commands(cmds)
            core.step_week()
            sent.append(cmds)
        assert sent[0] == sent[1]
    assert _same_prefix(a.state, b.state) == []
    for code in G.CODES:
        assert G.status(b.state, None, code).stage == "UNEXPLORED"


# ------------------------------------------------------------------------------------------------ holds
@FOUR
def test_without_approved_values_everything_is_on_hold(code):
    core = _core()
    st, p = core.state, core.player_country_id
    want = ["GIANT_MISSION_HOLD", "GIANT_TECH_HOLD"] + (["GIANT_PREREQUISITE_HOLD"] if code == G.CODES[0] else [])
    assert G.holds(st, None, code) == (*want, "GIANT_ROUTE_HOLD", "GIANT_ACTIVATION_HOLD")
    h = core.get_state_hash()
    assert G.exploration_order(st, None, p, p, code) == ("GIANT_MISSION_HOLD", None)
    assert G.found_station(core, None, code) == ("GIANT_MISSION_HOLD", -1)
    full = _inputs(code)
    for name, val, reason in (("technology", None, "GIANT_TECH_HOLD"), ("routes", {}, "GIANT_ROUTE_HOLD"),
                              ("activation", None, "GIANT_ACTIVATION_HOLD"), ("activation", "other", "GIANT_ACTIVATION_HOLD")):
        part = dataclasses.replace(full, **{name: val})
        assert G.found_station(core, part, code) == (reason, -1)
        assert G.exploration_order(st, part, p, p, code)[0] == reason
    if code == G.CODES[0]:
        part = dataclasses.replace(full, prerequisites_met=frozenset())
        assert G.exploration_order(st, part, p, p, code)[0] == "GIANT_PREREQUISITE_HOLD"
    assert core.get_state_hash() == h


@FOUR
def test_order_of_steps_owner_and_player_cannot_be_skipped(code):
    inputs = _inputs(code)
    core = _core(inputs)
    st, p = core.state, core.player_country_id
    r = G.site_index(st, code)
    other = int(st.country_code_to_idx["CHI"])
    h = core.get_state_hash()
    with G.session():
        assert G.exploration_order(st, inputs, other, p, code)[0] == "GIANT_NOT_PLAYER"
        assert G.found_station(core, inputs, code) == ("GIANT_UNEXPLORED", -1)
        assert G.found_station(core, inputs, "jupiter_surface_colony") == ("GIANT_UNKNOWN_SITE", -1)
        brz = _core(inputs, player="BRZ")
        q = brz.player_country_id
        assert G.exploration_order(brz.state, inputs, q, q, code)[0] == "GIANT_TECH_LOCKED"
    # the engine's own commands do not get around it either: nobody owns the site, so nobody builds or settles there
    core.enqueue_commands([BuildModuleCommand(country_id=c, site_id=r, module_type_id=G.POWER, priority_slot=0)
                           for c in range(int(st.country_id.shape[0]))]
                          + [SettlementCommand(country_id=p, action="dispatch", region_id=0, profession=K.PROF_ENGINEER,
                                               count=5, request_id="x")])
    assert core.apply_pending_commands() == []
    assert sorted(w for _c, w in core.last_command_rejections) == ["M5B_OFF"] + ["UNAUTHORIZED_REGION"] * 6
    assert core.get_state_hash() == h


def test_routes_do_not_pass_another_countrys_base():
    code = G.CODES[1]
    core, inputs = _explored(code)
    st, p = core.state, core.player_country_id
    r = G.site_index(st, code)
    with G.session():
        assert G.found_check(st, inputs, p, p, code) == G.OK
        assert G._route_block(st, p, int(st.region_code_to_idx["asteroid_ceres"])) == "GIANT_TRANSIT_HOLD"  # via Mars
        e = int(st.edge_id.shape[0]) - 1
        assert int(st.edge_to_region[e]) == r
        st.edge_capacity_max[e] = 0.0
        assert G.found_station(core, inputs, code) == ("GIANT_NO_ROUTE", -1)


def test_founding_refusals_put_everything_back():
    code = G.CODES[2]
    core, inputs = _explored(code)
    st = core.state
    p = core.player_country_id
    before = {f.name: getattr(st, f.name) for f in dataclasses.fields(type(st))}
    h = core.get_state_hash()
    assert G.found_station(core, inputs, code) == ("GIANT_SESSION", -1)  # outside session(): the shared rules do not know it
    with G.session():
        for facility in G.FLOATING_FACILITIES:
            assert G.found_station(core, inputs, code, facility) == ("GIANT_FLOATING_HOLD", -1)
        for module in (G.HABITAT, G.LIFE, "building.space_isru_plant", "nonsense"):
            assert G.found_station(core, inputs, code, module) == ("GIANT_NOT_MODULE", -1)
        money, pool = float(st.country_treasury[p]), float(st.country_investment_pool[p])
        st.country_treasury[p] = st.country_investment_pool[p] = 0.0
        assert G.found_station(core, inputs, code) == ("INSUFFICIENT_TREASURY", -1)  # the engine's own refusal
        st.country_treasury[p], st.country_investment_pool[p] = money, pool
        key = G.SHIELD  # an unexpected error half way (here: no such module on the LEO station) also puts all back
        b = st.bldg_idx_to_key.index(key, list(st.bldg_region_id).index(G.site_index(st, G.TEMPLATE_CODE)))
        st.bldg_idx_to_key[b] = "x"
        with pytest.raises(G.GiantOrbitalError):
            G.found_station(core, inputs, code)
        st.bldg_idx_to_key[b] = key
    assert core.get_state_hash() == h
    for name, val in before.items():
        assert getattr(st, name) is val or getattr(st, name) == val, name
    assert G.status(st, inputs, code).stage == "EXPLORED" and not st.m5b_settlement


def test_one_station_per_game_until_the_shared_block_holds_more():
    first, second = G.CODES[1], G.CODES[2]
    core, inputs = _explored(first, _inputs(first, second))
    p = core.player_country_id
    with G.session():
        assert G.found_station(core, inputs, first)[0] == G.OK
        r = G.site_index(core.state, second)
        for _ in range(6):  # the real probe can fail (15 %); a failed one opens nothing and the player pays for another
            core.enqueue_commands([G.exploration_order(core.state, inputs, p, p, second)[1]])
            for _w in range(9):
                _step(core)
            if int(core.state.region_explored[r]) == 1:
                break
            assert G.found_station(core, inputs, second)[0] == "GIANT_UNEXPLORED"
        assert int(core.state.region_explored[r]) == 1
        assert G.found_station(core, inputs, second) == ("GIANT_ONE_BLOCK", -1)
        assert int(core.state.region_owner_country_id[r]) == -1


def test_session_restores_the_shared_table():
    before = S.SITES
    with pytest.raises(RuntimeError):
        with G.session():
            assert len(S.SITES) == 8 and S.SITES[:4] == before
            raise RuntimeError
    assert S.SITES is before
    ids = [(x.variant, x.save_format, x.tag, x.kind) for x in (*before, *G.GIANT_SITES)]
    for col in zip(*ids):
        assert len(set(col)) == 8


# ------------------------------------------------------------------------------------------------ the whole chain
def _found_and_build(core, inputs, code) -> int:
    """Found, order the other modules with the engine's command, and wait for cargo and builders. Returns the region."""
    st, p = core.state, core.player_country_id
    r = G.site_index(st, code)
    money = core.get_total_system_money()
    why, qid = G.found_station(core, inputs, code)
    assert why == G.OK and qid > 0
    assert core.get_total_system_money() == pytest.approx(money, abs=1e-6)  # the deposit moved, nothing was made
    s = G.status(st, inputs, code)
    assert (s.stage, s.owner, s.residents) == ("UNCREWED", "USA", 0) and all(lvl == 0 for _k, lvl in s.built)
    bs = S._site_buildings(st, r)
    assert float(st.region_stockpile[r].sum()) == 0.0 and float(st.bldg_cash_reserve[bs].sum()) == 0.0
    assert st.construction_queue[-1]["region_id"] == r and st.construction_queue[-1]["points_done"] == 0.0
    assert G.found_station(core, inputs, code) == ("GIANT_OWNED", -1)
    core.enqueue_commands([BuildModuleCommand(country_id=p, site_id=r, module_type_id=k, priority_slot=0)
                           for k in G.STATION_MODULES if k != G.POWER])
    flown = 0
    for _ in range(140):
        _step(core)
        assert S.residents(st, r) == 0  # no migration, no free people
        mine = (st.escrow_dest_region == r) & (st.escrow_status == K.ESCROW_IN_TRANSIT)
        flown = max(flown, int(mine.sum()))
        if flown == 0:  # nothing can be built before the first ship: modules and propellant come from elsewhere
            assert all(lvl == 0 for _k, lvl in G.status(st, inputs, code).built)
        if all(lvl == 1 for _k, lvl in G.status(st, inputs, code).built):
            break
    s = G.status(st, inputs, code)
    assert [lvl for _k, lvl in s.built] == [1] * 5 and flown > 0
    assert s.stage == "UNCREWED" and s.unstaffed_jobs_filled == 0
    return r


def _first_air(st, r) -> None:
    """FIXTURE for the open decision FIRST_AIR: one week of the built plant, paid with ice that really arrived."""
    ice = 49 - K.STOCKPILE_OFFSET
    assert float(st.region_stockpile[r, ice]) >= LIFE_ICE
    st.region_stockpile[r, ice] -= LIFE_ICE
    for g in (S.GID_O2, S.GID_H2O):
        st.region_stockpile[r, g - K.STOCKPILE_OFFSET] += LIFE_OUT


@FOUR
def test_explore_build_supply_crew_save_return(code, tmp_path):
    with G.session():
        core, inputs = _explored(code)
        st, p = core.state, core.player_country_id
        assert G.exploration_order(st, inputs, p, p, code)[0] == "GIANT_ALREADY_EXPLORED"
        r = _found_and_build(core, inputs, code)
        home = S._owner_earth_regions(st, p)[0]
        # built and supplied, but still no crew: nobody made oxygen or water (open decision FIRST_AIR)
        want = [(K.PROF_LABORER, 20), (K.PROF_MACHINIST, 40), (K.PROF_ENGINEER, 40)]
        why, fails = S.dispatch_check(st, p, p, home, K.PROF_ENGINEER, 40)
        assert why == "M5B_SUPPORT" and any("산소 0" in t for t in fails)
        _first_air(st, r)
        for _ in range(60):  # facility funds come from the existing public upkeep contract, week by week
            if S.dispatch_check(st, p, p, home, K.PROF_ENGINEER, 100)[0] == G.OK:
                break
            _step(core)
        core.enqueue_commands([SettlementCommand(country_id=p, action="dispatch", region_id=home, profession=q, count=n,
                                                 request_id=f"go{q}") for q, n in want])
        _step(core)
        assert not core.last_command_rejections and S.inbound(st) == 100
        path = tmp_path / "giant.sav"
        reopened = None
        for _ in range(90):
            _step(core)
            if reopened is None and any(v["status"] == S.EN_ROUTE and v["leg"] == 1 for v in S._voyages(st)):
                G.save_world(core, path)  # people and their cash are between the hub and the planet
                reopened = G.load_world(path)
                assert reopened.get_state_hash() == core.get_state_hash() and S.cash_in_transit(st) > 0.0
                assert reopened.player_country_id == p
            elif reopened is not None:
                _step(reopened)
            if S.inbound(st) == 0:
                break
        assert reopened is not None and reopened.get_state_hash() == core.get_state_hash()
        for _ in range(12):
            _step(core)
            assert int(st.region_weekly_deaths[r]) == 0
        s = G.status(st, inputs, code)
        assert s.stage == "CREWED" and s.residents >= 100 and s.unstaffed_jobs_filled == 0
        lg = st.region_local_goods[r]
        assert float(lg[K.LOCAL_ELECTRICITY, 0]) > 0.0 and float(lg[[K.LOCAL_OXYGEN, K.LOCAL_WATER, K.LOCAL_HABITATION], 3].max()) == 0.0
        assert S.dispatch_check(st, p, p, home, K.PROF_ENGINEER, 0)[0] == "M5B_BAD_COUNT"
        # return with the real order; the people and their money come home
        core.enqueue_commands([SettlementCommand(country_id=p, action="withdraw", region_id=home, profession=q, count=n,
                                                 request_id=f"back{q}") for q, n in want])
        for _ in range(90):
            _step(core)
            assert not core.last_command_rejections
            if st.m5b_settlement["totals"]["returned"] == 100:
                break
        assert st.m5b_settlement["totals"] == {"arrived": 100, "returned": 100}
        assert S.residents(st, r) == s.residents - 100 or S.residents(st, r) < 10
        assert S.cash_in_transit(st) == 0.0 and G.status(st, inputs, code).owner == "USA"


# ------------------------------------------------------------------------------------------------ saves
def test_saves_never_open_in_a_normal_session(tmp_path):
    code = G.CODES[3]
    core, inputs = _explored(code)
    f = G.save_world(core, tmp_path / "before.sav")
    digest = hashlib.sha256(f.read_bytes()).hexdigest()
    with pytest.raises(SaveLoadError):
        load_simulation(f)
    back = G.load_world(f)
    assert back.get_state_hash() == core.get_state_hash() and back.player_country_id == core.player_country_id
    with G.session():
        assert G.found_station(core, inputs, code)[0] == G.OK
        g = G.save_world(core, tmp_path / "after.sav")
        assert G.load_world(g).get_state_hash() == core.get_state_hash()
        with pytest.raises(SaveLoadError):  # a session of another start
            from game.core.experiment_save import ExperimentContext

            load_simulation(g, experiment=ExperimentContext(True, S.SCENARIO_2035, "", S.ARCADIA.kind))
    with pytest.raises(SaveLoadError):
        load_simulation(g)
    with pytest.raises(SaveLoadError):
        G.load_world(save_simulation(_core(on=False), tmp_path / "plain.sav"))
    bad = tmp_path / "bad.sav"
    bad.write_bytes(f.read_bytes()[:-20])
    with pytest.raises(SaveLoadError):
        G.load_world(bad)
    assert hashlib.sha256(f.read_bytes()).hexdigest() == digest


def test_hooks_name_real_places():
    keys = [h.key for h in G.HOOKS]
    assert len(set(keys)) == len(keys) and {"SITES", "LATE_BIND", "SAVE", "FIRST_AIR", "ROUTES", "COMMAND"} <= set(keys)
    for h in G.HOOKS:
        for word in h.place.split():
            if word.endswith((".py", ".json")):
                assert (ROOT / word).is_file(), word
