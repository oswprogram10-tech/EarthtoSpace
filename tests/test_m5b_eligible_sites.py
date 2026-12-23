"""ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1: the existing passenger block on two more already-existing bases (Mare Tranquillitatis
of China, the asteroid Bennu of Brazil), default OFF, and the eligibility audit that keeps Ceres and Psyche on hold.

Nothing new is invented: owner, route, windows, capacity, support rule, cash and cargo are the existing ones. The tests pin
what must NOT change (the four existing save envelopes byte for byte, Shackleton/Arcadia behaviour) and what is new
(two starts, one extra refusal for an unexplored base, one audit)."""

from __future__ import annotations

import copy
import dataclasses

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (import order: engine before game.space, see HANDOFF)
from game.core import constants as K
from game.core.commands import BuildModuleCommand, SettlementCommand
from game.core.constants import PROF_ENGINEER, PROF_LABORER
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.population import movement_ledger as moves
from game.space import settlement as S
from game.space import settlement_eligibility as E
from game.space import settlement_power as PAIR

SCEN = "data/scenario_2035.json"

# the two new starts: (site, variant, owner, home region, owner->LEO edge, LEO->site edge, site transit weeks of the last leg)
SITES = {
    "tranq": dict(site=S.TRANQUILLITATIS, code="luna_tranquillitatis", owner="CHI", home="earth_chi_wenchang",
                  edges=(1, 12), fmt=5205),
    "bennu": dict(site=S.BENNU, code="neo_bennu", owner="BRZ", home="earth_brz_alcantara", edges=(4, 14), fmt=5206),
}
BOTH = pytest.mark.parametrize("key", ["tranq", "bennu"])


def _core(key, on=True, seed=1000) -> SimulationCore:
    d = SITES[key]
    core = SimulationCore.load_scenario(SCEN, seed=seed, m5b_settlement=d["site"].variant if on else None)
    core.set_player_country(int(core.state.country_code_to_idx[d["owner"]]))
    return core


def _base(st, key) -> int:
    return int(st.region_code_to_idx[SITES[key]["code"]])


def _home(st, key) -> int:
    return int(st.region_code_to_idx[SITES[key]["home"]])


def _order(core, key, action, n=0, prof=PROF_LABORER, rid="r1", **kw):
    core.enqueue_commands([SettlementCommand(country_id=core.player_country_id, action=action,
                                             region_id=_home(core.state, key), profession=prof, count=n, request_id=rid, **kw)])


def _week(core, n=1) -> list[dict]:
    evs = []
    for _ in range(n):
        st = core.state
        m0 = float(st.total_system_money())
        core.step_week()
        dm = float(st.total_system_money()) - m0
        assert dm == pytest.approx(float(st.tick_money_minted) - float(st.tick_money_burned), abs=1e-4 * abs(m0))
        assert moves.check(st) == [] and S.errors(st) == []
        evs += [e for e in core.last_week_events if str(e.get("type", "")).startswith("M5B_")]
    return evs


def _refused(core) -> list[str]:
    return [str(code) for cmd, code in core.last_command_rejections if isinstance(cmd, SettlementCommand)]


def _copy(core) -> SimulationCore:
    c = SimulationCore(copy.deepcopy(core.state))
    c.set_player_country(core.player_country_id)
    return c


def _explore(core, key) -> None:
    """What a completed exploration mission does (game.space.missions: region_explored[target] = 1)."""
    core.state.region_explored[_base(core.state, key)] = 1


@pytest.fixture(scope="module")
def roomy_tranq() -> SimulationCore:
    """W12: 550 residents without a job went home at W0 and the stores filled up, so the existing 26-week rule admits a crew."""
    core = _core("tranq")
    for q, n in ((2, 170), (3, 200), (4, 120), (6, 60)):
        _order(core, "tranq", "withdraw", n, q, f"home{q}")
    _week(core, 12)
    assert S.headroom(core.state) >= 20
    return core


# ------------------------------------------------------------------------------------------------ the audit
def test_audit_says_start_for_four_bases_and_hold_for_ceres_and_psyche():
    st = SimulationCore.load_scenario(SCEN, seed=42).state
    a = {x.code: x for x in E.audit_all(st)}
    assert set(a) == {"luna_shackleton", "luna_tranquillitatis", "mars_arcadia", "asteroid_ceres", "asteroid_psyche", "neo_bennu"}
    assert [a[c].status for c in a] == [E.START, E.START, E.START, E.HOLD, E.HOLD, E.START]
    assert a["luna_tranquillitatis"].route_out == ("earth_chi_wenchang", "earth_leo_hub", "luna_tranquillitatis")
    assert a["neo_bennu"].route_out == ("earth_brz_alcantara", "earth_leo_hub", "neo_bennu")
    for c, owner in (("asteroid_ceres", "INI"), ("asteroid_psyche", "IDN")):
        assert a[c].owner == owner and a[c].route_out[2] == "mars_arcadia" and a[c].variant == ""
        assert any(h.startswith("TRANSIT_mars_arcadia") and "통과 권리 자료 없음" in h for h in a[c].hold_reasons)
        assert all(x.ok for x in a[c].checks if not x.key.startswith("TRANSIT_mars"))  # route, window, support are all there
    assert not a["neo_bennu"].explored and a["neo_bennu"].residents == 200 and a["luna_tranquillitatis"].explored
    assert E.audit_site(st, "earth_usa_ksc").status == E.NOT_SPACE_SITE and E.audit_site(st, "nowhere").status == E.NOT_SPACE_SITE
    assert {x.code for x in E.audit_all(st)} == {s.code for s in S.SITES} | {"asteroid_ceres", "asteroid_psyche"}


def test_audit_reads_the_data_it_does_not_invent_it():
    """Owner, route and legs of the audit are the scenario's own; a changed hub owner changes the verdict, not a rule."""
    st = SimulationCore.load_scenario(SCEN, seed=42).state
    legs = {x.code: x.legs for x in E.audit_all(st)}
    assert legs["luna_tranquillitatis"] == ((1, 1, 1, 0, 2500.0), (12, 1, 4, 1, 1800.0))
    assert legs["neo_bennu"] == ((4, 1, 1, 0, 2500.0), (14, 4, 60, 4, 1000.0))
    assert [g[0] for g in legs["asteroid_ceres"]] == [3, 13, 15] and [g[0] for g in legs["asteroid_psyche"]] == [5, 13, 16]
    before = SimulationCore.load_scenario(SCEN, seed=42).get_state_hash()
    E.audit_all(st)
    assert SimulationCore.load_scenario(SCEN, seed=42).get_state_hash() == before  # read only
    st.region_node_type[int(st.region_code_to_idx["mars_arcadia"])] = K.NODE_TYPE_LOGISTICS_HUB
    assert E.audit_site(st, "asteroid_ceres").status == E.HOLD and E.audit_site(st, "asteroid_ceres").variant == ""  # no start exists


def test_ceres_and_psyche_have_no_start():
    for v in ("m5b_ceres_passengers", "m5b_psyche_passengers"):
        assert S.site_of_variant(v) is None
        with pytest.raises(S.SettlementError, match="알 수 없는 시작 방식"):
            SimulationCore.load_scenario(SCEN, m5b_settlement=v)
    assert {s.code for s in S.SITES} == {"luna_shackleton", "mars_arcadia", "luna_tranquillitatis", "neo_bennu"}
    assert len({s.save_format for s in S.SITES}) == 4 and len({s.tag for s in S.SITES}) == 4 and len({s.kind for s in S.SITES}) == 4
    assert [s.save_format for s in S.SITES[:2]] == [5201, 5203]  # the existing envelopes keep their numbers


# ------------------------------------------------------------------------------------------------ OFF / start
@BOTH
def test_off_by_default_and_the_start_is_the_official_2035_start(key, monkeypatch):
    monkeypatch.setenv(S.ENV_FLAG, "1")  # the flag only offers the start
    off, on = _core(key, False), _core(key)
    d = SITES[key]
    assert off.state.m5b_settlement == {} and on.state.m5b_settlement["site_code"] == d["code"]
    assert on.state.m5b_settlement["start"]["residents"] == S.residents(off.state, _base(off.state, key))
    on.state.m5b_settlement = {}
    assert on.get_state_hash() == off.get_state_hash()  # nothing but the block was added
    for f in dataclasses.fields(on.state):
        a, b = getattr(on.state, f.name), getattr(off.state, f.name)
        if isinstance(a, np.ndarray):
            assert np.array_equal(a, b, equal_nan=a.dtype.kind == "f"), f.name


def test_bennu_keeps_its_scenario_start_unexplored_and_200_people():
    off, on = _core("bennu", False), _core("bennu")
    r = _base(on.state, "bennu")
    assert int(on.state.region_explored[r]) == 0 == int(off.state.region_explored[r])
    assert S.residents(on.state, r) == 200 == S.residents(off.state, r) and on.state.m5b_settlement["start"]["residents"] == 200
    assert not S.site_explored(on.state) and S.site_explored(_core("tranq").state)


@BOTH
def test_wrong_scenario_variant_or_week_is_refused(key):
    site = SITES[key]["site"]
    with pytest.raises(S.SettlementError, match=f"{site.test_ko}은 2035"):
        SimulationCore.load_scenario("data/scenario_1957.json", m5b_settlement=site.variant)
    late = _core(key, False)
    late.step_week()
    with pytest.raises(S.SettlementError, match="시작 시점"):
        S.enable_crewed(late.state, site)


@BOTH
def test_only_that_base_skips_the_routeless_migration(key):
    on, off = _core(key), _core(key, False)
    for _ in range(5):
        on.step_week()
        off.step_week()
    n = lambda c, r: int(c.state.pop_size[c.state.pop_region_id == r].sum())  # noqa: E731
    diff = [r for r in range(on.state.region_id.shape[0]) if n(on, r) != n(off, r)]
    assert set(diff) <= {_base(on.state, key), _home(on.state, key)} and _base(on.state, key) in diff
    assert n(off, _base(on.state, key)) > n(on, _base(on.state, key))


@BOTH
def test_shackleton_hiring_priority_stays_shackleton_only(key):
    assert S.life_support_plan(_core(key).state) is None and S.habitation_plan(_core(key).state) is None


# ------------------------------------------------------------------------------------------------ gates and permission
def test_the_existing_support_rule_refuses_a_full_lunar_base_with_its_reason():
    core = _core("tranq")
    code, why = S.dispatch_check(core.state, core.player_country_id, core.player_country_id, _home(core.state, "tranq"),
                                 PROF_LABORER, 1)
    assert code == "M5B_SUPPORT" and any("생명유지 부족" in t for t in why)
    _order(core, "tranq", "dispatch", 1)
    _week(core)
    assert _refused(core) == ["M5B_SUPPORT"] and core.state.m5b_settlement["voyages"] == []
    assert S.full_store_limit(core.state) == 1538
    assert any("1,538명까지만" in t for t in S.view(core.state, core.player_country_id).warnings)


@BOTH
def test_orders_only_from_the_player_who_owns_the_base(key):
    core = _core(key)
    core.set_player_country(int(core.state.country_code_to_idx["USA"]))
    _order(core, key, "withdraw", 1)
    _week(core)
    assert _refused(core) == ["M5B_NOT_OWNER"]
    name = SITES[key]["site"].name_ko
    assert S.reason_text("M5B_NOT_OWNER", name) == f"{name} 소유국만 사람을 보내거나 귀환시킬 수 있습니다"
    assert S.reason_text("M5B_NO_ROUTE", name) == f"출발지와 {name}를 잇는 실제 수송 경로가 없습니다"


def test_existing_texts_do_not_change():
    assert S.reason_text("M5B_NOT_OWNER", "아르카디아") == "아르카디아 소유국만 사람을 보내거나 귀환시킬 수 있습니다"
    assert S.reason_text("M5B_SUPPORT", "아르카디아") == "아르카디아 지원 조건이 부족합니다"
    assert S.reason_text("M5B_SUPPORT") == "섀클턴 지원 조건이 부족합니다" and S.reason_text("M5B_UNEXPLORED") == "M5B_UNEXPLORED"
    assert S.opt_in_message(S.SHACKLETON) == S.MSG_NEEDS_OPT_IN and S.opt_in_message(S.ARCADIA) == S.MSG_NEEDS_OPT_IN_ARCADIA
    assert S.ARCADIA.start_short == "" and not S.ARCADIA.needs_explored and not S.SHACKLETON.needs_explored


def test_the_owner_builds_and_a_foreign_country_is_refused_unauthorized_region():
    """The existing region-ownership rule of the build command, at all four bases the audit lists as START."""
    core = SimulationCore.load_scenario(SCEN, seed=42)
    st = core.state
    reactor = "building.space_reactor"
    for code in ("luna_tranquillitatis", "neo_bennu", "mars_arcadia", "luna_shackleton"):
        r = int(st.region_code_to_idx[code])
        owner = int(st.region_owner_country_id[r])
        other = next(c for c in range(int(st.country_id.shape[0])) if c != owner)
        core.enqueue_commands([BuildModuleCommand(country_id=other, site_id=r, module_type_id=reactor)])
        core.enqueue_commands([BuildModuleCommand(country_id=owner, site_id=r, module_type_id=reactor)])
        core.step_week()
        why = {int(c.country_id): reason for c, reason in core.last_command_rejections if isinstance(c, BuildModuleCommand)}
        assert why.get(other) == "UNAUTHORIZED_REGION" and owner not in why, code


# ------------------------------------------------------------------------------------------------ the exploration gate (Bennu)
def test_a_new_group_is_not_sent_to_an_unexplored_base_but_returns_and_cancels_are_not_held_back():
    core = _core("bennu")
    st = core.state
    me, home = int(core.player_country_id), _home(st, "bennu")
    assert S.dispatch_check(st, me, me, home, PROF_LABORER, 1) == ("M5B_UNEXPLORED", [])
    assert S.dispatch_check(st, me, me, home, PROF_ENGINEER, 20) == ("M5B_UNEXPLORED", [])
    _order(core, "bennu", "dispatch", 5)
    _week(core)
    assert _refused(core) == ["M5B_UNEXPLORED"] and st.m5b_settlement["voyages"] == []
    notes = S.view(st, me).warnings
    assert any("아직 탐사되지 않았습니다" in t for t in notes)
    # returning residents is not a new settlement: the 200 engineers there may go home
    assert S.withdraw_check(st, me, me, home, PROF_ENGINEER, 10) == ("OK", [])
    _order(core, "bennu", "withdraw", 10, PROF_ENGINEER, "back")
    _week(core)
    v = st.m5b_settlement["voyages"][-1]
    assert v["kind"] == S.RETURN and _refused(core) == []
    # ... and a group can be cancelled while it still waits
    _order(core, "bennu", "cancel", rid="c1", voyage_id=v["id"])
    _week(core)
    assert S.errors(st) == []


def test_after_the_exploration_the_existing_rules_carry_a_group_to_bennu():
    core = _core("bennu")
    st = core.state
    me, home, base = int(core.player_country_id), _home(st, "bennu"), _base(st, "bennu")
    assert S.dispatch_check(st, me, me, home, PROF_LABORER, 20)[0] == "M5B_UNEXPLORED"
    _explore(core, "bennu")
    assert S.site_explored(st) and S.dispatch_check(st, me, me, home, PROF_LABORER, 20) == ("OK", [])
    hops, edges = S.route(st, home, base, me)
    assert edges == (4, 14) and [int(st.edge_transit_weeks[e]) for e in edges] == [1, 4]
    twin = _copy(core)
    plan = S.trip_plan(st, edges)
    _order(core, "bennu", "dispatch", 20)
    _week(core)
    _week(twin)
    v = st.m5b_settlement["voyages"][-1]
    assert v["kind"] == S.SETTLE and v["cash"] > 0.0 and _refused(core) == []
    n = lambda c, r: int(c.state.pop_size[c.state.pop_region_id == r].sum())  # noqa: E731
    assert n(twin, home) - n(core, home) == 20 and n(core, base) == n(twin, base)
    for _ in range(plan[-1][1] + 12):
        _week(core)
        for e in edges:
            assert float(st.edge_capacity_used[e]) <= float(st.edge_capacity_max[e]) + 0.01
        if v["status"] == S.ARRIVED:
            break
    assert v["status"] == S.ARRIVED and v["arrived_week"] >= plan[1][1] and v["cash"] == 0.0
    assert st.m5b_settlement["totals"]["arrived"] == 20 and int(st.pop_region_id[S._row_of_uid(st.pop_uid, v["dst_pop_uid"])]) == base
    assert not [e for e in _week(core, 10) if e["type"].endswith("_ARRIVED")]  # never a second time


def test_the_real_exploration_mission_lifts_the_gate():
    """No shortcut: the existing mission code of ``mission.neo_survey_probe`` sets the flag the gate reads."""
    from game.space import missions as M

    spec = M.MISSION_SPECS["mission.neo_survey_probe"]
    assert spec.default_target_code == "neo_bennu" and spec.milestone_id == "milestone.neo_exploration"
    core = _core("bennu", seed=42)
    st = core.state
    entry = {"country_id": int(core.player_country_id), "country_tag": "BRZ", "mission_id": spec.mission_id, "mission_name": spec.name,
             "safety_mode": "normal", "launch_site_id": int(st.region_code_to_idx["earth_brz_alcantara"]),
             "target_region_id": _base(st, "bennu"), "reliability": 1.0, "remaining_weeks": 1, "total_weeks": 1,
             "prestige_reward": float(spec.prestige_reward), "started_week": 0}
    st.active_missions.append(entry)
    me = int(core.player_country_id)
    assert S.dispatch_check(st, me, me, _home(st, "bennu"), PROF_LABORER, 1)[0] == "M5B_UNEXPLORED"
    for _ in range(3):
        core.step_week()
        if S.site_explored(st):
            break
    assert S.site_explored(st), "the mission did not finish"
    assert S.dispatch_check(st, me, me, _home(st, "bennu"), PROF_LABORER, 1)[0] != "M5B_UNEXPLORED"


# ------------------------------------------------------------------------------------------------ the trips (Mare Tranquillitatis)
def test_crew_flies_the_cargo_route_with_real_people_and_cash(roomy_tranq):
    core = _copy(roomy_tranq)
    st = core.state
    base, home = _base(st, "tranq"), _home(st, "tranq")
    hops, edges = S.route(st, home, base, core.player_country_id)
    assert edges == (1, 12) and [int(st.edge_transit_weeks[e]) for e in edges] == [1, 1]
    twin = _copy(core)
    plan = S.trip_plan(st, edges)
    _order(core, "tranq", "dispatch", 20)
    evs = _week(core)
    _week(twin)
    v = st.m5b_settlement["voyages"][-1]
    assert v["kind"] == S.SETTLE and v["boarded_week"] == plan[0][0] and v["cash"] > 0.0
    assert [e["type"] for e in evs][:2] == ["M5B_SETTLE_ORDERED", "M5B_VOYAGE_DEPARTED"]
    n = lambda c, r: int(c.state.pop_size[c.state.pop_region_id == r].sum())  # noqa: E731
    assert n(twin, home) - n(core, home) == 20 and n(core, base) == n(twin, base)
    assert float(core.state.total_system_money()) == pytest.approx(float(twin.state.total_system_money()), rel=1e-12)
    for f in (f.name for f in dataclasses.fields(st) if f.name.startswith("escrow_")):  # cargo untouched by the order
        a, b = getattr(st, f), getattr(twin.state, f)
        assert np.array_equal(a, b) if isinstance(a, np.ndarray) else a == b, f
    for _ in range(40):
        _week(core)
        for e in edges:
            assert float(st.edge_capacity_used[e]) <= float(st.edge_capacity_max[e]) + 0.01
        if v["status"] == S.ARRIVED:
            break
    assert v["status"] == S.ARRIVED and v["arrived_week"] >= plan[1][1] and v["cash"] == 0.0
    assert int(st.pop_region_id[S._row_of_uid(st.pop_uid, v["dst_pop_uid"])]) == base
    assert st.m5b_settlement["totals"]["arrived"] == 20 and not [e for e in _week(core, 10) if e["type"].endswith("_ARRIVED")]


def test_a_return_lands_once_with_its_share_of_cash():
    core = _core("tranq")
    st = core.state
    base, home = _base(st, "tranq"), _home(st, "tranq")
    m_home = int(st.pop_size[st.pop_region_id == home].sum())
    _order(core, "tranq", "withdraw", 50, PROF_LABORER)
    evs = _week(core, 4)
    v = st.m5b_settlement["voyages"][-1]
    assert v["status"] == S.ARRIVED and v["kind"] == S.RETURN and st.m5b_settlement["totals"]["returned"] == 50
    assert [(e["n"], e["region_uid"]) for e in evs if e["type"] == "M5B_RETURN_ARRIVED"] == [(50, int(st.region_uid[home]))]
    assert int(st.pop_size[st.pop_region_id == home].sum()) >= m_home + 50 - 2  # rounding only


def test_closed_window_holds_the_group_in_orbit_and_it_can_turn_back(roomy_tranq):
    core = _copy(roomy_tranq)
    st = core.state
    hops, edges = S.route(st, _home(st, "tranq"), _base(st, "tranq"), core.player_country_id)
    # an order whose group reaches low orbit one week later, when the 4-week LEO -> Mare Tranquillitatis window is shut
    while S._next_open(st, edges[1], int(st.current_week) + 1) == int(st.current_week) + 1:
        _week(core)
    _order(core, "tranq", "dispatch", 5, rid="late")
    _week(core, 2)
    v = next(x for x in st.m5b_settlement["voyages"] if x["request_id"] == "late")
    assert v["status"] == S.WAITING and v["wait"] == "WINDOW" and v["leg"] == 1
    text = next(x for x in S.view(st, core.player_country_id).voyages if x.voyage_id == v["id"])
    assert text.cancellable and "발사 창이 닫혀 있음" in text.where_text and "다음 발사 창" in text.where_text
    _order(core, "tranq", "cancel", rid="turn", voyage_id=v["id"])
    evs = _week(core, 3)
    back = next(x for x in st.m5b_settlement["voyages"] if x["parent_id"] == v["id"])
    assert v["status"] == S.CANCELLED and back["status"] == S.ARRIVED and v["cash"] == back["cash"] == 0.0
    assert [(e["n"], e["region_uid"]) for e in evs if e["type"] == "M5B_RETURN_ARRIVED"] == [(5, int(st.region_uid[_home(st, "tranq")]))]
    assert not [e for e in _week(core, 12) if e["type"].endswith("_ARRIVED")]


def test_a_repeated_request_counts_once():
    core = _core("tranq")
    _order(core, "tranq", "withdraw", 10)
    _order(core, "tranq", "withdraw", 10)
    _week(core)
    assert len(core.state.m5b_settlement["voyages"]) == 1 and _refused(core) == ["M5B_DUPLICATE_REQUEST"]


def test_no_payer_no_fare_and_ids_are_stable(roomy_tranq):
    """The existing rule has no fare or launch cost (a planning decision is still open): no treasury moves, the group's cash
    is the residents' own, ids are consecutive and the command class is the one main already has."""
    core = _copy(roomy_tranq)
    st = core.state
    twin = _copy(core)
    t0 = np.array(st.country_treasury, dtype=np.float64).copy()
    _order(core, "tranq", "dispatch", 20, rid="a")
    _order(core, "tranq", "dispatch", 5, rid="b")
    _week(core)
    _week(twin)
    assert np.array_equal(np.array(st.country_treasury), np.array(twin.state.country_treasury))  # nobody pays
    assert float(np.sum(st.corp_capital)) == float(np.sum(twin.state.corp_capital))  # nor does any corporation
    ids = [v["id"] for v in st.m5b_settlement["voyages"]]
    assert ids == list(range(1, len(ids) + 1)) and st.m5b_settlement["next_id"] == len(ids) + 1
    uids = [(v["request_id"], v["from_uid"], v["to_uid"]) for v in st.m5b_settlement["voyages"] if v["request_id"] in ("a", "b")]
    assert {u[0] for u in uids} == {"a", "b"} and all(u[1] == int(st.region_uid[_home(st, "tranq")]) for u in uids)
    assert all(u[2] == int(st.region_uid[_base(st, "tranq")]) for u in uids)
    cmd = SettlementCommand(country_id=3, action="dispatch", region_id=1, profession=2, count=5, request_id="x")
    assert cmd.type_id == 51 and cmd.to_log_key() == "M5BSETTLE:3:dispatch:1:2:5:-1:x"


# ------------------------------------------------------------------------------------------------ the whole flow, both bases, with resume
@pytest.mark.parametrize("key", ["tranq", "bennu"])
def test_flow_return_crew_and_resume_in_the_normal_game(key, tmp_path):
    from tools.m5b_eligible_sites_flow import run

    r = run(key, weeks=70, seed=777, resume=(3, 20), save_dir=tmp_path)
    assert r["errors"] == [] and all(r["resumed"].values()) and len(r["resumed"]) == 4 and r["ok"], r["errors"][:5]
    assert r["totals"]["returned"] > 0
    if key == "bennu":  # the exploration gate: nobody was sent before the flag turned on, somebody afterwards
        assert r["refused_unexplored"] > 0 or r["explored_week"] is not None
    else:
        assert r["totals"]["arrived"] > 0


# ------------------------------------------------------------------------------------------------ saves
def _pack(path, env):
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return path


def _unpack(path):
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


@BOTH
def test_save_roundtrip_has_its_own_envelope_and_resumes_the_same_game(key, tmp_path):
    d = SITES[key]
    core = _core(key)
    _order(core, key, "withdraw", 10, PROF_ENGINEER if key == "bennu" else PROF_LABORER, "w1")
    _week(core, 2)
    p = save_simulation(core, tmp_path / f"{key}.sav")
    env = _unpack(p)
    assert env["__save_format__"] == d["fmt"] and env["__experiment__"] == d["site"].tag
    again = load_simulation(p, experiment=context_of(core))
    assert again.get_state_hash() == core.get_state_hash() and again.state.m5b_settlement == core.state.m5b_settlement
    for c in (core, again):
        _week(c, 6)
    assert again.get_state_hash() == core.get_state_hash()
    _order(again, key, "withdraw", 10, PROF_ENGINEER if key == "bennu" else PROF_LABORER, "w1")  # the same request id after a load
    _week(again)
    assert _refused(again) == ["M5B_DUPLICATE_REQUEST"]


def test_every_start_opens_only_its_own_saves(tmp_path):
    cores = {"tranq": _core("tranq"), "bennu": _core("bennu")}
    arc = SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=S.ARCADIA_VARIANT)
    arc.set_player_country(int(arc.state.country_code_to_idx["EUR"]))
    luna = SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=True)
    luna.set_player_country(0)
    cores.update(arc=arc, luna=luna)
    paths = {k: save_simulation(c, tmp_path / f"{k}.sav") for k, c in cores.items()}
    before = {k: p.read_bytes() for k, p in paths.items()}
    for opener, c in cores.items():
        for k, p in paths.items():
            if k == opener:
                assert load_simulation(p, experiment=context_of(c)).get_state_hash() == c.get_state_hash()
            else:
                with pytest.raises(SaveLoadError):
                    load_simulation(p, experiment=context_of(c))
    # no session at all, and a normal game, never open a settlement save
    for p in paths.values():
        with pytest.raises(SaveLoadError):
            load_simulation(p)
    plain = SimulationCore.load_scenario(SCEN, seed=1000)
    for p in paths.values():
        with pytest.raises(SaveLoadError):
            load_simulation(p, experiment=context_of(plain))
    assert {k: p.read_bytes() for k, p in paths.items()} == before  # a refusal never touches a file


@BOTH
def test_a_block_outside_its_envelope_and_a_mixed_marker_are_refused(key, tmp_path):
    core = _core(key)
    p = save_simulation(core, tmp_path / "s.sav")
    env = _unpack(p)
    plain = _pack(tmp_path / "plain.sav", env["state"])  # the bare block in a normal format-6 file
    with pytest.raises(SaveLoadError, match=SITES[key]["site"].test_ko):
        load_simulation(plain, experiment=context_of(core))
    for fmt in (5201, 5203, 5204, 5202):
        mixed = _pack(tmp_path / f"mix{fmt}.sav", dict(env, __save_format__=fmt))
        with pytest.raises(SaveLoadError):
            load_simulation(mixed, experiment=context_of(core))


def _existing_envelope_saves(tmp_path) -> dict:
    import hashlib

    cases = {
        "5201_shackleton": dict(m5b_settlement=S.START_VARIANT, player="USA"),
        "5203_arcadia": dict(m5b_settlement=S.ARCADIA_VARIANT, player="EUR"),
        "5202_power": dict(m5b_power=True, player="USA"),
        "5204_shackleton_power": dict(m5b_settlement=S.START_VARIANT, m5b_power=True, m5b_combined=True, player="USA"),
        "5204_arcadia_power": dict(m5b_settlement=S.ARCADIA_VARIANT, m5b_power=True, m5b_combined=True, player="EUR"),
    }
    got = {}
    for name, kw in cases.items():
        kw = dict(kw)
        pl = kw.pop("player")
        core = SimulationCore.load_scenario(SCEN, seed=1000, **kw)
        core.set_player_country(int(core.state.country_code_to_idx[pl]))
        for w in (0, 3):
            while int(core.state.current_week) < w:
                core.step_week()
            b = save_simulation(core, tmp_path / f"{name}_{w}.sav").read_bytes()
            got[f"{name}_W{w}"] = dict(sha256=hashlib.sha256(b).hexdigest(), bytes=len(b), state_hash=core.get_state_hash())
    return got


def _without_the_import_rule(monkeypatch) -> None:
    """COLONY-R1 rule 3 off: the capability score does not look at general goods (alloys, steel)."""
    from game.politics import independence

    monkeypatch.setattr(independence, "GENERAL_GOOD_END", 0)


def test_the_existing_save_envelopes_are_what_main_5f31c86_wrote_when_the_leo_ice_rule_is_off(tmp_path, monkeypatch):
    """The OLD basis (kept, never overwritten): 5201 / 5202 / 5203 / 5204 at W0 and W3 as main 5f31c86 (PR #44) wrote them. The
    code adds two approved rules since (PR #48, the LEO ice split for the uncrewed Shackleton start; COLONY-R1, imported
    alloys and steel in the independence score); with only those switched off every one of the ten saves is byte for byte the old one."""
    from tests.m5b_pinned_saves import PINNED_5F31C86

    monkeypatch.setattr(S, "shares_exports_by_volume", lambda state: False, raising=False)
    _without_the_import_rule(monkeypatch)
    assert _existing_envelope_saves(tmp_path) == PINNED_5F31C86


def test_the_existing_save_envelopes_on_the_latest_main_differ_only_by_the_approved_leo_ice_rule(tmp_path, monkeypatch):
    """The basis of main 1edbbd3 (PR #48; the later import rule is off here): ten saves. Exactly the two uncrewed Shackleton W3 entries differ from the old basis
    (that is the approved rule at work); the eight others, W0 of everything and every Arcadia/power-only save, do not."""
    from tests.m5b_pinned_saves import PINNED_1EDBBD3, PINNED_5F31C86

    _without_the_import_rule(monkeypatch)
    got = _existing_envelope_saves(tmp_path)
    if not hasattr(S, "shares_exports_by_volume"):  # a code line from before PR #48: the old basis is the only one
        assert got == PINNED_5F31C86
        return
    assert got == PINNED_1EDBBD3
    assert {k for k in got if got[k] != PINNED_5F31C86[k]} == {"5201_shackleton_W3", "5204_shackleton_power_W3"}


def test_the_existing_save_envelopes_after_the_import_rule(tmp_path):
    """The NEWEST basis (COLONY-R1): every W0 save is still the one of main 1edbbd3; the W3 ones hold the new
    independence scores and nothing else new."""
    from tests.m5b_pinned_saves import PINNED_1EDBBD3, PINNED_COLONY_R1

    got = _existing_envelope_saves(tmp_path)
    assert got == PINNED_COLONY_R1
    assert {k for k in got if got[k] != PINNED_1EDBBD3[k]} == {k for k in got if k.endswith("_W3")}


# ------------------------------------------------------------------------------------------------ the combined test (5204) stays as it was
@BOTH
def test_the_new_starts_are_refused_with_the_power_rules(key):
    d = SITES[key]
    with pytest.raises(PAIR.CombinedError, match="섀클턴 정착 시험과 아르카디아 여객 시험에서만"):
        SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=d["site"].variant, m5b_power=True, m5b_combined=True)
    with pytest.raises(Exception):  # without the third switch the existing refusal stands as before
        SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=d["site"].variant, m5b_power=True)
    assert PAIR.COMBINED_VARIANTS == (S.START_VARIANT, S.ARCADIA_VARIANT) and PAIR.SAVE_FORMAT == 5204


@BOTH
def test_a_5204_envelope_that_names_a_new_start_is_never_opened(key, tmp_path):
    core = SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=S.ARCADIA_VARIANT, m5b_power=True, m5b_combined=True)
    core.set_player_country(int(core.state.country_code_to_idx["EUR"]))
    env = _unpack(save_simulation(core, tmp_path / "pair.sav"))
    assert env["__save_format__"] == 5204
    env[PAIR.VARIANT_KEY] = SITES[key]["site"].variant
    env["state"]["m5b_settlement"]["start_variant"] = SITES[key]["site"].variant
    with pytest.raises(SaveLoadError):
        load_simulation(_pack(tmp_path / "bad.sav", env), experiment=context_of(core))


# ------------------------------------------------------------------------------------------------ the start screen (needs Qt; skipped without it)
def test_start_screen_offers_the_new_starts_only_with_the_flag_and_lists_only_the_owner(monkeypatch):
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from pathlib import Path

    from game.ui.country_select import CountrySelectDialog

    scen = Path(__file__).resolve().parents[1] / "data" / "scenario_2035.json"
    monkeypatch.delenv(S.ENV_FLAG, raising=False)
    off = CountrySelectDialog(scenario_path=scen)
    assert not [off._scen_combo.itemData(i, 257) for i in range(off._scen_combo.count()) if off._scen_combo.itemData(i, 257)]
    off.close()
    monkeypatch.setenv(S.ENV_FLAG, "1")
    on = CountrySelectDialog(scenario_path=scen)
    shown = {on._scen_combo.itemData(i, 257): on._scen_combo.itemText(i) for i in range(on._scen_combo.count())
             if on._scen_combo.itemData(i, 257)}
    assert set(shown) == {s.variant for s in S.SITES}
    for key, tag in (("tranq", "[CHI]"), ("bennu", "[BRZ]")):
        v = SITES[key]["site"]
        on._scen_combo.setCurrentIndex(next(i for i in range(on._scen_combo.count()) if on._scen_combo.itemData(i, 257) == v.variant))
        assert on.selected_start_variant == v.variant and shown[v.variant] == v.label
        texts = [on._list.item(i).text() for i in range(on._list.count())]
        assert len(texts) == 1 and tag in texts[0]
    on.close()


# ------------------------------------------------------------------------------------------------ R2: the screen follows the engine's restriction and the real exploration
def test_the_view_carries_the_engines_refusal_of_a_new_group_only_while_unexplored():
    bennu, tranq = _core("bennu"), _core("tranq")
    me = int(bennu.player_country_id)
    assert S.view(bennu.state, me).send_block == "M5B_UNEXPLORED"
    assert S.view(bennu.state, int(bennu.state.country_code_to_idx["USA"])).send_block == "M5B_UNEXPLORED"  # a read-only view too
    assert S.view(tranq.state, int(tranq.player_country_id)).send_block == ""
    code = S.dispatch_check(bennu.state, me, me, _home(bennu.state, "bennu"), PROF_LABORER, 1)[0]
    assert code == S.view(bennu.state, me).send_block  # the very code the engine refuses with
    _explore(bennu, "bennu")
    assert S.view(bennu.state, me).send_block == ""


def test_the_base_name_drops_its_unexplored_tag_after_the_real_exploration_and_after_a_reload(tmp_path):
    core = _core("bennu")
    st, me = core.state, int(core.player_country_id)
    tag = S.UNEXPLORED_TAG
    v0 = S.view(st, me)
    assert v0.site_name.endswith(tag) and any(tag in t for _o, t in v0.route_by_origin)
    other = S._region_name(st, int(st.region_code_to_idx["luna_tranquillitatis"]))
    _explore(core, "bennu")
    v1 = S.view(st, me)
    assert tag not in v1.site_name and v1.site_name == v0.site_name[: -len(tag)] == "근지구 소행성 베누"
    assert all(tag not in t for _o, t in v1.route_by_origin) and "근지구 소행성 베누" in v1.route_by_origin[0][1]
    assert S._region_name(st, int(st.region_code_to_idx["luna_tranquillitatis"])) == other  # nothing else changes
    again = load_simulation(save_simulation(core, tmp_path / "x.sav"), experiment=context_of(core))
    assert tag not in S.view(again.state, me).site_name and S.view(again.state, me).send_block == ""
    unexplored = load_simulation(save_simulation(_core("bennu"), tmp_path / "y.sav"), experiment=context_of(core))
    assert S.view(unexplored.state, me).site_name.endswith(tag)  # an unexplored game still shows it


def test_the_names_a_foreign_player_sees_follow_the_same_rule():
    core = _core("bennu")
    st, usa = core.state, int(core.state.country_code_to_idx["USA"])
    assert S.view(st, usa).site_name.endswith(S.UNEXPLORED_TAG)
    _explore(core, "bennu")
    assert not S.view(st, usa).site_name.endswith(S.UNEXPLORED_TAG)


def test_tab_disables_only_the_new_send_for_an_unexplored_base_and_follows_the_exploration(monkeypatch):
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.core.state_diff import build_state_diff
    from game.ui.panels.space_agency_panel import SpaceAgencyPanel

    core = _core("bennu")
    me = int(core.player_country_id)
    pnl = SpaceAgencyPanel()
    tab = pnl.settlement_tab
    got = []
    pnl.command_emitted.connect(got.append)
    pnl.update_state(build_state_diff(core, player_country_id=me))
    tab.count_spin.setValue(20)
    ok, text = tab.preview_text()
    assert not ok and "아직 탐사되지 않아" in text and not tab.send_btn.isEnabled() and "보낼 수 있음" not in tab.preview_lbl.text()
    tab.send_btn.click()  # a disabled button sends nothing
    assert got == []
    # returns are not held back: the 200 engineers may go home, and the 200 stay in the start
    tab.back_prof_combo.setCurrentIndex(tab.back_prof_combo.findData(PROF_ENGINEER))
    tab.back_spin.setValue(10)
    assert tab.back_btn.isEnabled() and tab.back_lbl.text().startswith("귀환시킬 수 있음")
    assert S.residents(core.state, _base(core.state, "bennu")) == 200 and "(미탐사)" in tab.title_lbl.text()
    _explore(core, "bennu")
    pnl.update_state(build_state_diff(core, player_country_id=me))
    assert "(미탐사)" not in tab.title_lbl.text() and tab.route_lbl.text().count("(미탐사)") == 0
    assert tab.send_btn.isEnabled() and tab.preview_lbl.text().startswith("보낼 수 있음")
    tab.send_btn.click()
    assert got and got[-1].action == "dispatch" and got[-1].count == 20


# ------------------------------------------------------------------------------------------------ R3: shared display names, cancel selection, narrow tab, employment note
def test_display_name_is_display_only_and_keeps_the_scenario_original(tmp_path):
    from game.core.display_names import UNEXPLORED_TAG, display_name, region_display_name

    assert display_name("A (미탐사)", True) == "A" and display_name("A (미탐사)", False) == "A (미탐사)"
    assert display_name("A", True) == "A" and display_name("(미탐사)", True) == "(미탐사)"  # only a trailing " (미탐사)"
    core = _core("bennu")
    st = core.state
    r = _base(st, "bennu")
    original, h0 = list(st.region_display_names), core.get_state_hash()
    assert region_display_name(st, r).endswith(UNEXPLORED_TAG)
    _explore(core, "bennu")
    assert region_display_name(st, r) == "근지구 소행성 베누" and st.region_display_names == original  # the name list is never edited
    assert core.get_state_hash() != h0  # (the flag itself is a state change, the name list is not)
    again = load_simulation(save_simulation(core, tmp_path / "n.sav"), experiment=context_of(core))
    assert again.state.region_display_names == original and region_display_name(again.state, r) == "근지구 소행성 베누"


def test_every_screen_summary_uses_the_shared_name_and_the_foreign_hiding_is_untouched():
    from game.core.state_diff import build_state_diff

    core = _core("bennu")
    st, brz, usa = core.state, int(core.player_country_id), int(core.state.country_code_to_idx["USA"])
    r = _base(st, "bennu")
    for who in (brz, usa):
        d = build_state_diff(core, player_country_id=who)
        assert d.regions[r].name.endswith(" (미탐사)") and d.render_frame.node_names[r].endswith(" (미탐사)") and not d.regions[r].explored
    assert build_state_diff(core, player_country_id=usa).regions[r].hidden is True  # #43: another country's unexplored site stays hidden
    assert build_state_diff(core, player_country_id=brz).regions[r].hidden is False
    _explore(core, "bennu")
    for who in (brz, usa):
        d = build_state_diff(core, player_country_id=who)
        assert d.regions[r].name == "근지구 소행성 베누" and d.render_frame.node_names[r] == "근지구 소행성 베누"
        assert d.regions[r].explored and d.regions[r].hidden is False
    names = {x.region_id: x.name for x in build_state_diff(core, player_country_id=usa).regions}
    assert names[_base(st, "tranq")] == st.region_display_names[_base(st, "tranq")]  # no other name changes


def test_the_inspector_title_list_and_state_text_follow_the_explored_flag():
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.core.state_diff import build_state_diff
    from game.ui.panels.region_inspector import RegionInspectorPanel

    core = _core("bennu")
    st, brz = core.state, int(core.player_country_id)
    r = _base(st, "bennu")
    pnl = RegionInspectorPanel()
    pnl.update_state(build_state_diff(core, player_country_id=brz))
    pnl.set_selected_region(r)
    listed = lambda: pnl._region_combo.itemText(r)  # noqa: E731
    assert "(미탐사)" in listed() and "(미탐사)" in pnl.title_text() and "미탐사 (우주국" in pnl._overview_lbl.text()
    _explore(core, "bennu")
    pnl.update_state(build_state_diff(core, player_country_id=brz))
    pnl.set_selected_region(r)
    assert "(미탐사)" not in listed() and "(미탐사)" not in pnl.title_text() and "(미탐사)" not in pnl._overview_lbl.text()
    assert "탐사 완료" in pnl._overview_lbl.text()
    # another country keeps the #43 hiding for an unexplored site: the list text is the same "[미탐사] <name>" as on main
    core2 = _core("bennu")
    usa = int(core2.state.country_code_to_idx["USA"])
    pnl2 = RegionInspectorPanel()
    pnl2.update_state(build_state_diff(core2, player_country_id=usa))
    assert pnl2._region_combo.itemText(r) == f"[미탐사] {core2.state.region_display_names[r]}"
    _explore(core2, "bennu")
    pnl2.update_state(build_state_diff(core2, player_country_id=usa))
    assert "(미탐사)" not in pnl2._region_combo.itemText(r) and "BRZ" in pnl2._region_combo.itemText(r)


def _tab_for(core):
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.core.state_diff import build_state_diff
    from game.ui.panels.space_agency_panel import SpaceAgencyPanel

    pnl = SpaceAgencyPanel()
    pnl.update_state(build_state_diff(core, player_country_id=int(core.player_country_id)))
    return pnl, pnl.settlement_tab, build_state_diff


def test_the_cancel_button_is_on_only_for_a_movement_that_can_be_cancelled(roomy_tranq):
    core = _copy(roomy_tranq)
    st = core.state
    pnl, tab, diff = _tab_for(core)
    assert not tab.cancel_btn.isEnabled()  # nothing selected
    hops, edges = S.route(st, _home(st, "tranq"), _base(st, "tranq"), core.player_country_id)
    while S._next_open(st, edges[1], int(st.current_week) + 1) == int(st.current_week) + 1:
        _week(core)
    _order(core, "tranq", "dispatch", 5, rid="late")
    _order(core, "tranq", "withdraw", 3, PROF_LABORER, "back")
    _week(core, 2)
    pnl.update_state(diff(core, player_country_id=int(core.player_country_id)))
    rows = {int(tab.voy_table.item(i, 0).data(256)): i for i in range(tab.voy_table.rowCount())}
    by = {v["request_id"]: v for v in st.m5b_settlement["voyages"]}
    waiting, flying = by["late"], by["back"]
    assert waiting["status"] == S.WAITING and flying["status"] in (S.EN_ROUTE, S.ARRIVED)
    tab.voy_table.selectRow(rows[waiting["id"]])
    assert tab.cancel_btn.isEnabled()  # a group waiting in orbit may be turned round
    tab.voy_table.selectRow(rows[flying["id"]])
    assert not tab.cancel_btn.isEnabled()  # already moving or finished: no valid command
    got = []
    pnl.command_emitted.connect(got.append)
    tab.cancel_btn.click()
    assert got == []
    tab.voy_table.selectRow(rows[waiting["id"]])
    tab.cancel_btn.click()
    assert got and got[-1].action == "cancel" and got[-1].voyage_id == waiting["id"]
    assert not tab.cancel_btn.isEnabled()  # one click until the next week's result
    core2 = _core("tranq")
    pnl2, tab2, _d = _tab_for(core2)
    assert tab2.back_btn.isEnabled() or tab2.back_lbl.text() != ""  # return stays available


@pytest.mark.parametrize("scale", [1.25, 1.5, 1.75])
@pytest.mark.parametrize("key", ["tranq", "bennu", "luna"])
def test_the_narrow_tab_reflows_instead_of_scrolling_sideways(scale, key):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QScrollArea

    if key == "luna":  # Shackleton's own game: the longest base name in the old titles
        core = SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=True)
        core.set_player_country(0)
    else:
        core = _core(key)
    pnl, tab, _d = _tab_for(core)
    from PySide6.QtGui import QFont

    f = QFont("Sans Serif", int(round(tab.font().pointSizeF() or 9)))  # the Windows reviewer's family (Sans Serif)
    f.setPointSizeF(f.pointSizeF() * scale)  # the enlarged-font case that scrolled sideways on Windows (12/60/16 px)
    tab.setFont(f)
    tab.setParent(None)
    tab.resize(358, 900)
    tab.show()
    QApplication.processEvents()
    sa = tab.findChildren(QScrollArea)[0]
    assert sa.horizontalScrollBar().maximum() == 0
    assert tab.minimumSizeHint().width() <= 358 and sa.widget().minimumSizeHint().width() <= 358
    assert max(g.minimumSizeHint().width() for g in tab.findChildren(QGroupBox)) <= 358 or all(g.minimumWidth() == 0 for g in tab.findChildren(QGroupBox))
    if key == "tranq":  # the long warning of that game is still all there (wrapped, not dropped)
        assert any("1,538명" in lbl.text() for lbl in tab.findChildren(QLabel))
    assert tab.warn_lbl.text() == "\n".join(tab._view.warnings) and tab.gate_lbls["HAB"].text()
    name = {"tranq": "고요의 바다", "bennu": "베누", "luna": "섀클턴"}[key]
    texts = [lbl.text() for lbl in tab.findChildren(QLabel)]
    assert f"{name} 주민 → 소유국 지구 지역" in texts and f"{name}: 주민 + 이동 중 인원 기준" in texts  # the base name, in wrapping text
    assert name not in tab.gate_box.title() and name not in tab.back_box.title()  # ... and not in a title that cannot wrap
    for name in ("send_btn", "back_btn", "cancel_btn", "hab_btn"):
        assert getattr(tab, name).text()  # controls kept
    tab.close()


def _two_voyages_one_waiting():
    """A Mare Tranquillitatis game with a group waiting in orbit (cancellable) and another already flying."""
    core = _core("tranq")
    st = core.state
    for q, n in ((2, 170), (3, 200), (4, 120), (6, 60)):
        _order(core, "tranq", "withdraw", n, q, f"home{q}")
    _week(core, 12)
    hops, edges = S.route(st, _home(st, "tranq"), _base(st, "tranq"), core.player_country_id)
    while S._next_open(st, edges[1], int(st.current_week) + 1) == int(st.current_week) + 1:
        _week(core)
    _order(core, "tranq", "dispatch", 5, rid="late")
    _order(core, "tranq", "withdraw", 3, PROF_LABORER, "back")
    _week(core, 2)
    by = {v["request_id"]: v for v in st.m5b_settlement["voyages"]}
    assert by["late"]["status"] == S.WAITING and by["back"]["status"] in (S.EN_ROUTE, S.ARRIVED)
    return core, by["late"], by["back"]


def _row_of(tab, voyage_id):
    return next(i for i in range(tab.voy_table.rowCount()) if int(tab.voy_table.item(i, 0).data(256)) == voyage_id)


def test_a_cleared_selection_neither_enables_the_cancel_button_nor_sends_a_command():
    """Windows W26/W38: select a waiting movement, Ctrl+click it off (the current cell stays, nothing is selected): the button
    stayed on and a click cancelled that movement (and sent the group home)."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    core, waiting, flying = _two_voyages_one_waiting()
    pnl, tab, diff = _tab_for(core)
    pnl.update_state(diff(core, player_country_id=int(core.player_country_id)))
    got = []
    pnl.command_emitted.connect(got.append)
    tab.show()
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    assert tab.cancel_btn.isEnabled() and tab._selected_cancellable() == waiting["id"]
    pos = tab.voy_table.visualRect(tab.voy_table.model().index(_row_of(tab, waiting["id"]), 1)).center()
    QTest.mouseClick(tab.voy_table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, QPoint(pos))  # Ctrl+click off
    assert tab.voy_table.selectionModel().selectedRows() == [] and tab.voy_table.currentRow() >= 0  # the exact Windows state
    assert not tab.cancel_btn.isEnabled() and tab._selected_cancellable() is None
    tab.cancel_btn.click()
    tab._on_cancel()  # even called directly (the command side re-checks the selection)
    assert got == []
    tab.voy_table.clearSelection()
    tab._on_cancel()
    assert got == [] and not tab.cancel_btn.isEnabled()
    # a flying movement selected: still no command; the waiting one selected again: exactly that one
    tab.voy_table.selectRow(_row_of(tab, flying["id"]))
    tab._on_cancel()
    assert got == [] and not tab.cancel_btn.isEnabled()
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    tab.cancel_btn.click()
    assert [(c.action, c.voyage_id) for c in got] == [("cancel", waiting["id"])]


def test_the_selection_is_one_movement_and_follows_the_uid_not_the_row_number():
    core, waiting, flying = _two_voyages_one_waiting()
    pnl, tab, diff = _tab_for(core)
    pnl.update_state(diff(core, player_country_id=int(core.player_country_id)))
    tab.voy_table.selectAll()  # single-selection mode: at most one row
    assert len(tab.voy_table.selectionModel().selectedRows()) <= 1
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    uid = tab._selected_cancellable()
    assert uid == waiting["id"]
    # the view changes under the same row number (the waiting group is turned round): the stale selection cancels nothing new
    _order(core, "tranq", "cancel", rid="turn", voyage_id=waiting["id"])
    _week(core, 1)
    pnl.update_state(diff(core, player_country_id=int(core.player_country_id)))
    sel = tab._selected_cancellable()
    assert sel is None or sel != waiting["id"]
    got = []
    pnl.command_emitted.connect(got.append)
    tab._on_cancel()
    assert all(c.voyage_id != waiting["id"] for c in got)


def test_the_start_state_employment_record_is_shown_as_what_it_is():
    core = _core("bennu")
    st, me = core.state, int(core.player_country_id)
    emp = lambda: int(st.bldg_employed_by_prof[st.bldg_region_id == _base(st, "bennu")].sum())  # noqa: E731
    assert emp() == 1400 and S.residents(st, _base(st, "bennu")) == 200
    h0 = core.get_state_hash()
    notes = S.view(st, me).warnings
    assert any("시작 기록의 고용 1,400명이 주민 200명보다 많습니다" in t for t in notes) and core.get_state_hash() == h0  # shown, not changed
    core.step_week()
    assert emp() == 200 and not any("시작 기록의 고용" in t for t in S.view(st, me).warnings)
    assert not any("시작 기록의 고용" in t for t in S.view(_core("tranq").state, int(_core("tranq").player_country_id)).warnings)


def _by_uid_table(core, key="tranq"):
    pnl, tab, diff = _tab_for(core)
    pnl.update_state(diff(core, player_country_id=int(core.player_country_id)))
    return pnl, tab, diff


def _new_voyage_week(core, rid):
    _order(core, "tranq", "withdraw", 2, PROF_LABORER, rid)
    _week(core)


def test_a_selected_movement_stays_selected_by_uid_when_new_rows_arrive_and_never_jumps_to_a_new_one():
    """Windows W26/W38: select UID 2, order a return, next week UID 3 is listed FIRST: the selection must stay on UID 2 (or be
    cleared), never move to the new first row, and a click may only ever send the exact selected UID."""
    core, waiting, flying = _two_voyages_one_waiting()
    pnl, tab, diff = _by_uid_table(core)
    got = []
    pnl.command_emitted.connect(got.append)
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    assert tab._selected_uid() == waiting["id"]
    for k in range(3):  # new movements appear (the list shows the newest first)
        _new_voyage_week(core, f"new{k}")
        pnl.update_state(diff(core, player_country_id=int(core.player_country_id)))
        newest = max(v["id"] for v in core.state.m5b_settlement["voyages"])
        assert tab.voy_table.item(0, 0).data(256) == newest  # the newest row is first, as on Windows
        sel = tab._selected_uid()
        assert sel in (waiting["id"], None) and sel != newest  # same UID or cleared: never the new first row
        assert tab._selected_cancellable() in (waiting["id"], None)
        assert tab.cancel_btn.isEnabled() == (tab._selected_cancellable() is not None)
    if tab._selected_cancellable() is not None:
        tab.cancel_btn.click()
        assert [(c.action, c.voyage_id) for c in got] == [("cancel", waiting["id"])]
    else:
        tab._on_cancel()
        assert got == []


def test_selection_by_uid_survives_insert_sort_and_reload_and_is_dropped_on_delete_or_ineligibility():
    core, waiting, flying = _two_voyages_one_waiting()
    pnl, tab, diff = _by_uid_table(core)
    got = []
    pnl.command_emitted.connect(got.append)
    me = int(core.player_country_id)
    # reload of the same view (the weekly refresh): same UID, same selection, the button follows
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    pnl.update_state(diff(core, player_country_id=me))
    assert tab._selected_uid() == waiting["id"] and tab.cancel_btn.isEnabled()
    # sort: reverse the order of the rows in the view (the UID, not the row number, is what is kept)
    v = tab._view
    import dataclasses

    flipped = dataclasses.replace(v, voyages=tuple(reversed(v.voyages)))
    tab.update_view(flipped, me)
    assert tab._selected_uid() == waiting["id"] and tab._selected_cancellable() == waiting["id"]
    assert int(tab.voy_table.item(tab.voy_table.currentRow(), 0).data(256)) == waiting["id"]
    # delete: the movement leaves the list: nothing is selected, no new row is selected, nothing can be cancelled
    gone = dataclasses.replace(v, voyages=tuple(x for x in v.voyages if x.voyage_id != waiting["id"]))
    tab.update_view(gone, me)
    assert tab._selected_uid() is None and not tab.cancel_btn.isEnabled() and tab.voy_table.selectionModel().selectedRows() == []
    tab.cancel_btn.click()
    tab._on_cancel()
    assert got == []
    # ineligible: the same UID is still listed but can no longer be cancelled: it is not selected again
    tab.update_view(v, me)
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    frozen = dataclasses.replace(v, voyages=tuple(dataclasses.replace(x, cancellable=False) if x.voyage_id == waiting["id"] else x for x in v.voyages))
    tab.update_view(frozen, me)
    assert tab._selected_uid() is None and not tab.cancel_btn.isEnabled()
    tab._on_cancel()
    assert got == []
    # a valid cancel is kept: re-select, click, exactly that UID
    tab.update_view(v, me)
    tab.voy_table.selectRow(_row_of(tab, waiting["id"]))
    tab.cancel_btn.click()
    assert [(c.action, c.voyage_id) for c in got] == [("cancel", waiting["id"])]


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 1.75])
def test_margins_are_responsive_and_the_wide_tab_keeps_the_styles(scale):
    """R6: a 358 px tab at 175 % Sans Serif needed 336 px of body for a 320 px viewport (16 px sideways). Side margins go below
    480 px; a wide tab keeps the margins it had, so the 100 % look is unchanged."""
    pytest.importorskip("PySide6")
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QScrollArea

    for key in ("tranq", "bennu"):
        pnl, tab, _d = _tab_for(_core(key))
        f = QFont("Sans Serif", 9)
        f.setPointSizeF(f.pointSizeF() * scale)
        tab.setFont(f)
        tab.setParent(None)
        wide = (tab._outer.contentsMargins().left(), tab._body_lay.contentsMargins().left())
        tab.resize(900, 700)
        tab.show()
        QApplication.processEvents()
        assert (tab._outer.contentsMargins().left(), tab._body_lay.contentsMargins().left()) == wide  # wide: the style's own margins
        sa = tab.findChildren(QScrollArea)[0]
        assert sa.horizontalScrollBar().maximum() == 0
        for width in (358, 400, 479):
            tab.resize(width, 900)
            QApplication.processEvents()
            assert tab._outer.contentsMargins().left() == tab._body_lay.contentsMargins().left() == 0
            assert sa.horizontalScrollBar().maximum() == 0, (key, scale, width)
            assert sa.widget().minimumSizeHint().width() <= sa.viewport().width()
            assert tab.warn_lbl.text() == "\n".join(tab._view.warnings)  # the warning text is whole
        tab.resize(900, 700)
        QApplication.processEvents()
        assert (tab._outer.contentsMargins().left(), tab._body_lay.contentsMargins().left()) == wide  # and back to wide again
        tab.close()
