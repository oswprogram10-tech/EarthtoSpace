"""ETS-M5B-GIANT-SHARED-CONTRACT-CHECK: what the four giant-planet orbits must keep to when they meet the shared core.

Two kinds of test: the game's own commands on an ownerless orbit (they all refuse: there is NO approved activation, HOLD),
and the adapter's fixture activation, which shows that the rest of the contract (permanent id, empty level-0 slots, real
cargo, crew gate, saves) holds once a rule is approved. Fixture values are those of ``test_m5b_giant_orbital``."""

from __future__ import annotations

import dataclasses
import zlib

import numpy as np
import pytest
from test_m5b_giant_orbital import (
    FOUR, _core, _explored, _found_and_build, _inputs, _same_prefix, _step)

from game.core import constants as K
from game.core.commands import (
    BuildModuleCommand, NegotiateLeaseCommand, ReleaseRegionCommand, RenameRegionCommand, ResolveIndependenceCommand,
    SettlementCommand, SplitRegionCommand)
from game.core.engine import SimulationCore
from game.core.state import SimState
from game.geo.regions import derive_region_uids
from game.space import giant_orbital as G
from game.space import settlement as S

# stand-ins for the other lane's 31 bodies (its real codes are not published yet)
SOLID = [f"placeholder_solid_{i:02d}" for i in range(31)]


def _add_solid(st) -> None:
    """31 ownerless empty placeholder rows, as another lane would add them by the game's own UID rule."""
    n, m = int(st.region_id.shape[0]), len(SOLID)
    names = G._group(st, "region_", "region_id")
    blank = SimState.allocate(1, 0, 1, m, 0, 0, 0, max_routes=1, max_escrows=1)
    blank.region_id[:] = int(st.region_id.max()) + 1 + np.arange(m)
    blank.region_uid[:] = derive_region_uids(list(st.region_idx_to_code) + SOLID, st.region_uid.tolist() + [None] * m)[n:]
    blank.region_node_type[:] = K.NODE_TYPE_SURFACE_OUTPOST
    blank.region_layer[:] = K.LAYER_DEEP_SPACE
    blank.region_owner_country_id[:] = blank.region_market_id[:] = -1
    blank.region_explored[:] = 0
    for name in names:
        setattr(st, name, G._append(getattr(st, name), getattr(blank, name)))
    st.escrow_settled_count_by_region = G._append(st.escrow_settled_count_by_region, np.zeros(m, dtype=np.int32))
    st.next_region_uid = max(int(st.next_region_uid), int(st.region_uid.max()) + 1)
    for i, c in enumerate(SOLID):
        st.region_idx_to_code.append(c)
        st.region_code_to_idx[c] = n + i
        st.region_display_names.append(c)
        st.region_parent_code.append("placeholder")


def _fields(st) -> dict:
    out = {}
    for f in dataclasses.fields(type(st)):
        v = getattr(st, f.name)
        out[f.name] = v.copy() if isinstance(v, np.ndarray) else (dict(v) if isinstance(v, dict) else
                                                                  list(v) if isinstance(v, list) else v)
    return out


def _changed(before: dict, st) -> set[str]:
    out = set()
    for name, x in before.items():
        y = getattr(st, name)
        same = x.shape == y.shape and x.tobytes() == y.tobytes() if isinstance(x, np.ndarray) else x == y
        if not same:
            out.add(name)
    return out


# ------------------------------------------------------------------------------------------------ ids, types, flags
def test_ids_types_and_flags_against_the_controls():
    st = _core(_inputs(*G.CODES)).state
    assert G.contract_errors(st) == []
    row = {c: (int(st.region_node_type[r]), int(st.region_layer[r]), int(st.region_has_atmosphere[r]),
               int(st.region_owner_country_id[r]) >= 0)
           for c, r in st.region_code_to_idx.items()}
    for code in G.CODES:
        assert row[code] == (K.NODE_TYPE_ORBITAL_STATION, K.LAYER_DEEP_SPACE, 0, False)
        assert G.SITE_UIDS[code] == zlib.crc32(code.encode()) & 0x7FFFFFFF
        assert int(st.region_uid[G.site_index(st, code)]) != G.site_index(st, code)
    assert row["earth_usa_ksc"] == (K.NODE_TYPE_EARTH_STATE, K.LAYER_EARTH, 1, True)
    assert row["earth_leo_hub"][0] == K.NODE_TYPE_ORBITAL_STATION and row["earth_leo_hub"][2:] == (0, True)
    assert row["mars_arcadia"] == (K.NODE_TYPE_COLONY_STAGE_1, K.LAYER_DEEP_SPACE, 0, True)
    assert st.province_uid.shape[0] == 0  # no surface land at all in this start


@pytest.mark.parametrize("name,value,key", [
    ("region_has_atmosphere", 1, "ATMOSPHERE"), ("region_node_type", K.NODE_TYPE_SURFACE_OUTPOST, "NODE_TYPE"),
    ("region_layer", K.LAYER_EARTH, "LAYER"), ("region_uid", 18, "UID"), ("region_market_id", 0, "MARKET")])
def test_the_contract_check_finds_a_broken_row(name, value, key):
    st = _core().state
    getattr(st, name)[G.site_index(st, G.CODES[1])] = value
    assert G.contract_errors(st) == [f"{G.CODES[1]}: {key}"]


def test_the_open_air_flag_would_turn_the_station_rules_off():
    """Why the flag stays 0 although the planet has an atmosphere: with 1 the engine applies the Earth rules."""
    core = _core()
    st, p = core.state, core.player_country_id
    r = G.site_index(st, G.CODES[0])
    st.region_owner_country_id[r] = p  # test only, to get past the owner check
    order = [BuildModuleCommand(country_id=p, site_id=r, module_type_id=G.POWER, priority_slot=0)]
    for flag, reason in ((0, "BUILDING_NOT_FOUND"), (1, "SPACE_ONLY_MODULE")):
        st.region_has_atmosphere[r] = flag
        core.enqueue_commands(order)
        assert core.apply_pending_commands() == [] and [w for _c, w in core.last_command_rejections] == [reason]


# ------------------------------------------------------------------------------------------------ the other lane
def test_uids_do_not_depend_on_which_lane_comes_first():
    a, b = _core(on=False).state, _core(on=False).state
    G.enable_state(a)
    _add_solid(a)
    _add_solid(b)
    G.enable_state(b)
    for st in (a, b):
        assert G.contract_errors(st) == [] and len(set(st.region_uid.tolist())) == 14 + 31 + 4
        assert {c: int(st.region_uid[G.site_index(st, c)]) for c in G.CODES} == G.SITE_UIDS
    assert dict(zip(a.region_idx_to_code, a.region_uid.tolist())) == dict(zip(b.region_idx_to_code, b.region_uid.tolist()))
    assert G.site_index(a, G.CODES[0]) != G.site_index(b, G.CODES[0])  # the dense index does move
    assert int(a.next_region_uid) == int(b.next_region_uid) > int(a.region_uid.max())


def test_a_clash_with_the_other_lane_is_refused_not_renumbered():
    assert G.registry_conflicts(SOLID) == ()
    assert G.registry_conflicts([*SOLID, G.CODES[2]]) == (G.CODES[2],)
    core = _core(on=False)
    core.state.region_uid[3] = G.SITE_UIDS[G.CODES[2]]
    h = core.get_state_hash()
    with pytest.raises(G.GiantOrbitalError):
        G.enable_state(core.state)
    assert core.get_state_hash() == h


# ------------------------------------------------------------------------------------------------ no approved activation
@FOUR
def test_no_existing_command_turns_an_explored_orbit_into_a_base(code):
    """HOLD evidence. The day a shared activation is approved this test changes together with hook ACTIVATE."""
    core, inputs = _explored(code)
    st, p = core.state, core.player_country_id
    r = G.site_index(st, code)
    uid, n_c = int(st.region_uid[r]), int(st.country_id.shape[0])
    orders = [BuildModuleCommand(country_id=c, site_id=r, module_type_id=k, priority_slot=0)
              for c in range(n_c) for k in G.STATION_MODULES]
    orders += [ReleaseRegionCommand(country_id=p, region_ids=(r,)),
               NegotiateLeaseCommand(country_id=p, host_country_id=-1, host_region_id=r),
               ResolveIndependenceCommand(country_id=p, region_id=r),
               SplitRegionCommand(country_id=p, region_uid=uid, province_uids=(1,), expected_province_uids=(1, 2)),
               RenameRegionCommand(country_id=p, region_uid=uid, new_name="x", expected_name=st.region_display_names[r]),
               SettlementCommand(country_id=p, action="dispatch", region_id=0, profession=K.PROF_ENGINEER, count=5,
                                 request_id="x")]
    h = core.get_state_hash()
    core.enqueue_commands(orders)
    assert core.apply_pending_commands() == [] and len(core.last_command_rejections) == len(orders)
    assert core.get_state_hash() == h
    with G.session():
        assert G.found_station(core, dataclasses.replace(inputs, activation=None), code) == ("GIANT_ACTIVATION_HOLD", -1)
    assert core.get_state_hash() == h and G.contract_errors(st) == []
    for _ in range(12):
        _step(core)
    assert G.status(st, inputs, code).stage == "EXPLORED" and G.contract_errors(st) == []


# ------------------------------------------------------------------------------------------------ after a (fixture) activation
# The only fields the accepted first order may touch: the site's own row, its level-0 facility rows, the order's deposit.
ORDER_FIELDS = {"construction_queue", "country_investment_pool", "country_treasury", "construction_next_queue_id", "m5b_settlement"}


@FOUR
def test_activation_gives_empty_slots_and_nothing_else(code):
    core, inputs = _explored(code)
    st, p = core.state, core.player_country_id
    r, n_b = G.site_index(st, code), int(st.bldg_uid.shape[0])
    before, money = _fields(st), core.get_total_system_money()
    with G.session():
        assert G.found_station(core, inputs, code)[0] == G.OK
        changed = _changed(before, st)
        assert {n for n in changed if not n.startswith(("region_", "bldg_"))} <= ORDER_FIELDS | {"next_bldg_uid"}
        assert not any(n.startswith(("pop_", "escrow_", "corp_", "edge_", "province_")) for n in changed)
        assert "lease_treaties" not in changed
        for n in changed:  # other regions and buildings: untouched, byte for byte
            if isinstance(before[n], np.ndarray) and n.startswith("region_"):
                keep = np.arange(before[n].shape[0]) != r
                assert before[n][keep].tobytes() == getattr(st, n)[keep].tobytes(), n
            elif isinstance(before[n], np.ndarray) and n.startswith("bldg_"):
                assert before[n].tobytes() == getattr(st, n)[:n_b].tobytes(), n
        assert {n for n in changed if n.startswith("region_")} == {  # no battery, school, defence or identity as a gift
            "region_owner_country_id", "region_market_id", "region_stockpile_max", "region_base_power_load",
            "region_base_heat_load"}
        new = slice(n_b, None)
        assert int(st.bldg_uid.shape[0]) == n_b + 5 and st.bldg_level[new].tolist() == [0] * 5
        assert not any(float(np.abs(getattr(st, n)[new]).sum()) for n in
                       ("bldg_cash_reserve", "bldg_employed_by_prof", "bldg_employment_ratio", "bldg_efficiency"))
        assert (int(st.region_owner_country_id[r]), S.residents(st, r), float(st.region_stockpile[r].sum())) == (p, 0, 0.0)
        assert core.get_total_system_money() == pytest.approx(money, abs=1e-6)
        assert int(st.region_uid[r]) == G.SITE_UIDS[code] == st.m5b_settlement["site_uid"] and G.contract_errors(st) == []


def _crew(st, p):
    return S.dispatch_check(st, p, p, S._owner_earth_regions(st, p)[0], K.PROF_ENGINEER, 5)


def _refound_refused(core, inputs, code) -> None:
    h = core.get_state_hash()
    for module in G.UNCREWED_MODULES:
        assert G.found_station(core, inputs, code, module) == ("GIANT_OWNED", -1)
    assert core.get_state_hash() == h


def _reopen(core, path):
    back = G.load_world(G.save_world(core, path))
    assert back.get_state_hash() == core.get_state_hash() and G.contract_errors(back.state) == []
    return back


@pytest.mark.parametrize("solid_first", [False, True], ids=["alone", "with_solid_lane"])
@FOUR
def test_saves_during_cargo_and_after_the_first_build(code, solid_first, tmp_path, monkeypatch):
    if solid_first:  # the same chain with 31 other rows in front: the dense index is another one, the UID is not
        real = G.enable_state
        monkeypatch.setattr(G, "enable_state", lambda st, inputs=None: (_add_solid(st), real(st, inputs)))
    with G.session():
        core, inputs = _explored(code)
        st, p = core.state, core.player_country_id
        r = G.site_index(st, code)
        assert r == 14 + 31 * solid_first + G.CODES.index(code)
        assert G.found_station(core, inputs, code)[0] == G.OK
        why, fails = _crew(st, p)
        assert why == "M5B_SUPPORT" and [any(w in t for t in fails) for w in ("거주 공간", "전력", "생명유지")] == [True] * 3
        _refound_refused(core, inputs, code)

        def cargo(s):
            return np.flatnonzero((s.escrow_dest_region == r) & (s.escrow_status == K.ESCROW_IN_TRANSIT))

        for _ in range(80):
            _step(core)
            if cargo(st).size:
                break
        assert cargo(st).size > 0 and not st.bldg_level[S._site_buildings(st, r)].any()
        assert float(st.region_stockpile[r].sum()) == 0.0  # under way, not there yet
        a = _reopen(core, tmp_path / "cargo.sav")
        assert (a.state.region_uid[a.state.escrow_dest_region[cargo(a.state)]] == G.SITE_UIDS[code]).all()
        _refound_refused(a, inputs, code)
        assert _crew(a.state, p)[0] == "M5B_SUPPORT"

        for _ in range(80):
            _step(core)
            _step(a)
            if st.bldg_level[S._site_buildings(st, r)].any():
                break
        assert dict(G.status(st, inputs, code).built)[G.POWER] == 1  # built from what arrived
        assert a.get_state_hash() == core.get_state_hash()
        b = _reopen(core, tmp_path / "built.sav")
        _refound_refused(b, inputs, code)
        why, fails = _crew(b.state, p)
        assert why == "M5B_SUPPORT" and any("방열판이 없어" in t for t in fails)
        for _ in range(10):
            _step(core)
            _step(b)
        assert b.get_state_hash() == core.get_state_hash()
        assert (S.residents(st, r), S.inbound(st)) == (0, 0)
        assert S.site_region(b.state) == r and int(b.state.region_uid[r]) == G.SITE_UIDS[code]


def test_crew_needs_a_way_there_and_the_return_uses_the_same_real_route():
    code = G.CODES[3]
    with G.session():
        core, inputs = _explored(code)
        st, p = core.state, core.player_country_id
        r = _found_and_build(core, inputs, code)
        home = S._owner_earth_regions(st, p)[0]
        assert S.route(st, home, r, p) is not None and S.route(st, r, home, p) is not None
        e = int(np.flatnonzero(st.edge_to_region == r)[0])
        assert {int(st.region_uid[st.edge_from_region[e]]), int(st.region_uid[st.edge_to_region[e]])} == {
            int(st.region_uid[st.region_code_to_idx["earth_leo_hub"]]), G.SITE_UIDS[code]}
        assert _crew(st, p)[0] == "M5B_SUPPORT"  # all five modules stand and there is still no air (hook FIRST_AIR)
        st.edge_capacity_max[e] = 0.0
        assert _crew(st, p)[0] == "M5B_NO_ROUTE"
        assert S.route(st, r, home, p) is None


def test_the_existing_world_does_not_move_next_to_both_lanes():
    a, b = _core(on=False), _core(on=False)
    _add_solid(b.state)
    G.enable_state(b.state, _inputs(*G.CODES))
    for _ in range(26):
        a.step_week()
        b.step_week()
    diff = _same_prefix(a.state, b.state)
    assert diff == [] or diff == ["next_region_uid"]  # the counter may rise with the other lane's codes; no row moves


def test_the_1957_slots_are_the_games_own_form_of_an_empty_base():
    """Control: an owned, empty, unexplored base with level-0 rows takes the ordinary build order, no activation involved."""
    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=1000)
    st = core.state
    r = int(st.region_code_to_idx["mars_arcadia"])
    c = int(st.region_owner_country_id[r])
    core.set_player_country(c)
    assert c >= 0 and not st.bldg_level[S._site_buildings(st, r)].any() and S.residents(st, r) == 0
    order = [BuildModuleCommand(country_id=c, site_id=r, module_type_id=G.POWER, priority_slot=0)]
    core.enqueue_commands(order)
    assert core.apply_pending_commands() == order and core.last_command_rejections == []
    st.region_owner_country_id[r] = -1  # test only: the same slot without an owner is closed to everybody
    core.enqueue_commands(order)
    core.apply_pending_commands()
    assert [w for _c, w in core.last_command_rejections] == ["UNAUTHORIZED_REGION"]
