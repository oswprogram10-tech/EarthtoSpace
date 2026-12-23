"""ETS-M5B-SHARED-CONTRACT-CHECK: what a base founded in play shares with the rest of the game (candidate, OFF by default).

- ``region_has_atmosphere`` is the engine's "open air, Earth rules" switch, not physics: 0 on every one of the 31 worlds,
  Titan and Venus included. With 1 the station modules are refused and life support is skipped.
- a base has one permanent region uid made from its code, never the next free number or the row index
- founding gives exactly one level-0 plot per support facility and one leg, and nothing else
- no older rule of the game opens an empty world (no plot, no route), so the product policy holds it: ``site_activation``

Titan and Venus are played through the real commands with the tests' unapproved fixture policy.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from game.core.commands import BuildModuleCommand, FrontierCommand
from game.core.constants import PROF_LABORER
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.geo.regions import derive_region_uids
from game.space import frontier as F, settlement as S
from tools import m5b_solid_worlds_flow as flow

PLOTS = ("building.radiator_array", "building.space_reactor", "building.life_support_plant", "building.space_hab_module",
         "building.radiation_shield_dome")
# the 31 of this lane, also once another family of worlds is registered next to them
SOLID = tuple(b for b, w in F.worlds().items() if w.adapter.kind == "solid")
# codes and save formats of the giant planets' lane (branch m5b/giant-orbital-settlement-r1): 066528f, then 306960f
GIANT_CODES = ("jupiter_orbital_station", "saturn_orbital_station", "uranus_orbital_station", "neptune_orbital_station",
               "world_jupiter_orbit", "world_saturn_orbit", "world_uranus_orbit", "world_neptune_orbit")
GIANT_FORMATS = {5230, 5231, 5232, 5233, 5234}
CONTROLS = {"earth_usa_ksc": 1, "earth_eur_kourou": 1, "earth_leo_hub": 0, "mars_arcadia": 0}


def _core(owner="EUR", policy=str(flow.FIXTURE), seed=1000):
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=seed, m5b_frontier=policy)
    core.set_player_country(int(core.state.country_code_to_idx[owner]))
    return core


def _give(core, cmd):
    core.enqueue_commands([cmd])
    core.apply_pending_commands()
    return next((code for _cmd, code in core.last_command_rejections), "OK")


def _order(core, action, body, **kw):
    return _give(core, FrontierCommand(country_id=int(core.player_country_id), action=action, body_id=body,
                                       **{"request_id": "t", **kw}))


def _build(core, r, key):
    return _give(core, BuildModuleCommand(country_id=int(core.player_country_id), site_id=r, module_type_id=key, priority_slot=0))


def _survey_by_hand(core, body):
    """Numbering and row tests only: writes the survey record. Titan and Venus below are really surveyed."""
    core.state.m5b_frontier["surveys"][body] = {
        "country_uid": int(core.state.country_uid[int(core.player_country_id)]), "mission_id": "mission.neo_survey_probe",
        "started_week": 0, "ended_week": 0, "status": F.DONE, "request_id": "by-hand"}


def _in_flight(st, r):
    return np.flatnonzero((st.escrow_status == 0) & (st.escrow_dest_region == r) & (st.escrow_qty > 0.0))


def _refused_without_a_trace(core, body):
    """Founding again and sending a crew now are refused, and neither changes one bit of the game."""
    st = core.state
    home = S._owner_earth_regions(st, int(core.player_country_id))[0]
    h = core.get_state_hash()
    assert _order(core, "found", body) == "M5B_ALREADY_FOUNDED"
    code = _order(core, "dispatch", body, region_id=home, profession=PROF_LABORER, count=1)
    assert code == "M5B_SUPPORT"  # the existing gates: habitat, power, cooling, oxygen and water, cash
    assert core.get_state_hash() == h and F.people_in_transit(st) == 0


# ------------------------------------------------------------------------------------------------ Titan and Venus, really played
@pytest.mark.parametrize("body,owner", [("venus", "CHI"), ("titan", "CHI")])
def test_empty_world_becomes_a_working_base_only_by_flights_and_cargo(body, owner, tmp_path):
    core = _core(owner)
    st, code = core.state, F.CODE_PREFIX + body
    n_r, n_b, n_e = st.region_id.shape[0], st.bldg_id.shape[0], st.edge_id.shape[0]
    assert code not in st.region_code_to_idx  # nobody's: no row, so no owner, no plot and no route to order anything for
    assert _build(core, n_r, PLOTS[1]) != "OK" and _order(core, "found", body) == "M5B_UNEXPLORED"

    while F.DONE != flow._status(st, body):  # the real mission, paid again if it fails
        core.enqueue_commands(flow.orders(core, body, 60))
        core.step_week()
        assert (st.region_id.shape[0], st.bldg_id.shape[0], st.edge_id.shape[0]) == (n_r, n_b, n_e)
    assert int(st.current_week) >= F.leg_of(st, body)["transit_weeks"]

    money, pop, cargo = float(st.total_system_money()), float(st.pop_size.sum()), st.escrow_status.copy()
    assert _order(core, "found", body) == "OK"
    r = F.site_region(st, body)
    assert (st.region_id.shape[0], st.bldg_id.shape[0], st.edge_id.shape[0]) == (n_r + 1, n_b + 5, n_e + 1)
    uid = int(st.region_uid[r])
    assert uid == F.site_uid(body) == int(derive_region_uids([code])[0]) and uid != r
    assert int(st.region_has_atmosphere[r]) == 0
    assert sorted(st.bldg_idx_to_key[b] for b in S._site_buildings(st, r)) == sorted(PLOTS)
    assert not st.bldg_level[n_b:].any() and not st.bldg_cash_reserve[n_b:].any()
    assert not st.region_stockpile[r].any() and not st.region_local_goods[r].any() and S.residents(st, r) == 0
    assert float(st.region_max_battery_cap[r]) == 0.0 and not st.region_edu_inst_lvl[r].any()
    assert float(st.total_system_money()) == money and float(st.pop_size.sum()) == pop
    assert np.array_equal(st.escrow_status, cargo)
    _refused_without_a_trace(core, body)

    capacity = float(st.edge_capacity_max[-1])
    st.edge_capacity_max[-1] = 0.0  # without a way there and back nobody is even considered
    home = S._owner_earth_regions(st, int(core.player_country_id))[0]
    assert _order(core, "dispatch", body, region_id=home, profession=PROF_LABORER, count=1) == "M5B_NO_ROUTE"
    st.edge_capacity_max[-1] = capacity

    # cargo in flight, saved and reopened
    while _in_flight(st, r).size == 0:
        core.step_week()
        assert int(st.current_week) < 3000
    assert not st.region_stockpile[r].any() and not st.bldg_level[n_b:].any()
    flying = save_simulation(core, tmp_path / "flying.sav")
    again = load_simulation(flying, experiment=context_of(core))
    assert again.get_state_hash() == core.get_state_hash()
    assert int(again.state.region_uid[int(again.state.escrow_dest_region[_in_flight(again.state, r)[0]])]) == uid
    _refused_without_a_trace(again, body)

    # the first facility is built out of what landed; both games go on the same way
    landed = built = -1
    while built < 0:
        for c in (core, again):
            c.enqueue_commands(flow.orders(c, body, 60))
            c.step_week()
        week = int(st.current_week)
        assert week < 4000
        if landed < 0 and st.region_stockpile[r].any():
            landed = week
        if st.bldg_level[n_b:].any():
            built = week
    assert again.get_state_hash() == core.get_state_hash()
    assert 0 < landed < built and S.residents(st, r) == 0
    assert F.errors(st) == []
    _refused_without_a_trace(core, body)

    first = load_simulation(save_simulation(core, tmp_path / "first.sav"), experiment=context_of(core))
    assert first.get_state_hash() == core.get_state_hash() and int(first.state.region_uid[r]) == uid
    _refused_without_a_trace(first, body)
    for _ in range(12):
        for c in (core, first):
            c.enqueue_commands(flow.orders(c, body, 60))
            c.step_week()
    assert first.get_state_hash() == core.get_state_hash()


@pytest.mark.parametrize("body", ["venus", "titan"])
def test_open_air_switch_is_never_turned_on_for_a_thick_atmosphere(body, tmp_path):
    """Control: what would go wrong with 1. The engine refuses the base's own modules, and the block and its save say no."""
    core = _core()
    _survey_by_hand(core, body)
    assert _order(core, "found", body) == "OK"
    st = core.state
    r, sound = F.site_region(st, body), save_simulation(core, tmp_path / "sound.sav")
    assert _build(core, r, "building.space_reactor") == "OK"
    st.region_has_atmosphere[r] = 1
    assert _build(core, r, "building.space_hab_module") == "SPACE_ONLY_MODULE"
    assert any("야외 생활 표시" in e for e in F.errors(st))
    assert F.errors(load_simulation(sound, experiment=context_of(core)).state) == []


@pytest.mark.parametrize("field", ["region_has_atmosphere", "region_uid"])
def test_save_with_a_changed_switch_or_uid_is_refused(field, tmp_path):
    core = _core()
    _survey_by_hand(core, "titan")
    assert _order(core, "found", "titan") == "OK"
    st = core.state
    r = F.site_region(st, "titan")
    getattr(st, field)[r] += 1
    if field == "region_uid":  # the whole save agrees on the shifted number
        st.m5b_frontier["sites"]["titan"]["site_uid"] += 1
    assert F.errors(st)
    with pytest.raises(SaveLoadError):
        load_simulation(save_simulation(core, tmp_path / "bad.sav"), experiment=context_of(core))


# ------------------------------------------------------------------------------------------------ all 31 and the other lane
def test_uids_of_all_31_the_giants_and_every_scenario_region_are_different():
    worlds = [F.CODE_PREFIX + b for b in SOLID]
    assert len(worlds) == 31 and not set(worlds) & set(GIANT_CODES)
    new = {c: int(derive_region_uids([c])[0]) for c in (*worlds, *GIANT_CODES)}
    assert len(set(new.values())) == 39 and all(new[F.CODE_PREFIX + b] == F.site_uid(b) for b in SOLID)
    for path in sorted(flow.SCENARIO.parent.glob("*scenario*.json")):
        regions = json.loads(path.read_text(encoding="utf-8"))["regions"]
        old = derive_region_uids([str(x.get("code", x.get("id"))) for x in regions], [x.get("uid") for x in regions]).tolist()
        assert not set(old) & set(new.values()), path.name
    assert F.SAVE_FORMAT not in GIANT_FORMATS and F.SAVE_FORMAT not in {s.save_format for s in S.SITES}


def test_all_31_open_with_the_same_contract_in_any_order():
    a, b = _core(), _core()
    n_r, n_b, n_e = a.state.region_id.shape[0], a.state.bldg_id.shape[0], a.state.edge_id.shape[0]
    for core, order in ((a, list(SOLID)), (b, list(SOLID)[::-1])):
        st = core.state
        for i, body in enumerate(order, 1):
            _survey_by_hand(core, body)
            assert _order(core, "found", body) == "OK", body
            h = core.get_state_hash()
            assert _order(core, "found", body) == "M5B_ALREADY_FOUNDED" and core.get_state_hash() == h
            assert (st.region_id.shape[0], st.bldg_id.shape[0], st.edge_id.shape[0]) == (n_r + i, n_b + 5 * i, n_e + i)
        assert F.errors(st) == []
        for body in order:
            r = F.site_region(st, body)
            assert int(st.region_uid[r]) == F.site_uid(body) and int(st.region_has_atmosphere[r]) == 0
            assert sorted(st.bldg_idx_to_key[x] for x in S._site_buildings(st, r)) == sorted(PLOTS)
        assert not st.bldg_level[n_b:].any() and not st.region_stockpile[n_r:].any()
        assert len(set(st.region_uid.tolist())) == n_r + 31 and len(set(st.bldg_uid.tolist())) == n_b + 155


def test_a_taken_uid_is_refused_and_never_shifted():
    core = _core()
    _survey_by_hand(core, "titan")
    core.state.region_uid[0] = F.site_uid("titan")
    h = core.get_state_hash()
    assert _order(core, "found", "titan") == "M5B_UID_TAKEN" and core.get_state_hash() == h


def test_a_second_settlement_block_is_never_saved_into_a_file_nothing_can_open(tmp_path):
    """The giants' lane writes the game's one settlement block; with it this game would be saved in that test's envelope."""
    core = _core()
    path = save_simulation(core, tmp_path / "game.sav")
    before = path.read_bytes()
    core.state.m5b_settlement = {"start_variant": "m5b_jupiter_orbital"}
    assert F.errors(core.state) == [F.MSG_TWO_BLOCKS]
    with pytest.raises(SaveLoadError, match="이전 저장 파일은 그대로"):
        save_simulation(core, path)
    assert path.read_bytes() == before
    core.state.m5b_settlement = {}
    assert load_simulation(path, experiment=context_of(core)).get_state_hash() == core.get_state_hash()


# ------------------------------------------------------------------------------------------------ product HOLD and controls
@pytest.mark.parametrize("missing", ["operator_right", "site_activation", "leg_model", "leg_capacity"])
def test_opening_a_world_is_held_until_each_decision_is_made(missing, tmp_path):
    """First plot, operator and route: no older rule gives them, so one open answer is enough to refuse."""
    p = json.loads(flow.FIXTURE.read_text(encoding="utf-8"))
    p["values"][missing] = None
    f = tmp_path / "p.json"
    f.write_text(json.dumps(p), encoding="utf-8")
    core = _core(policy=str(f))
    _survey_by_hand(core, "titan")
    h = core.get_state_hash()
    assert _order(core, "found", "titan") == f"M5B_HOLD:{missing}" and core.get_state_hash() == h
    assert F.load_policy()["values"][missing] is None


def test_earth_low_orbit_and_arcadia_keep_their_rules_next_to_a_new_base():
    old = SimulationCore.load_scenario(flow.SCENARIO, seed=1000)
    new = _core()
    _survey_by_hand(new, "titan")
    assert _order(new, "found", "titan") == "OK"
    n = old.state.region_id.shape[0]
    for name in ("region_uid", "region_has_atmosphere", "region_layer", "region_node_type", "region_owner_country_id",
                 "region_max_battery_cap", "region_stockpile_max"):
        assert np.array_equal(getattr(new.state, name)[:n], getattr(old.state, name)), name
    for code, open_air in CONTROLS.items():
        assert int(new.state.region_has_atmosphere[new.state.region_code_to_idx[code]]) == open_air
        for key in (*PLOTS, "building.factory", "building.none"):
            got = []
            for core in (old, new):
                core.set_player_country(int(core.state.region_owner_country_id[core.state.region_code_to_idx[code]]))
                got.append(_build(core, core.state.region_code_to_idx[code], key))
            assert got[0] == got[1], (code, key, got)
            if key in PLOTS:
                assert (got[0] == "SPACE_ONLY_MODULE") == bool(open_air)
