"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: 2035 Shackleton first civilian settlement test start (OFF by default).

Flow: uncrewed test start -> habitation module built from real cargo -> support gates -> real passengers from the
owner's Earth region over the real route -> landing -> existing hiring/wages -> withdrawal -> save / reopen.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

import game.core.engine  # noqa: F401  (import order: engine before game.space, see HANDOFF)
from game.core.commands import BuildModuleCommand, LaunchMissionCommand, SettlementCommand
from game.core.constants import GOOD_ID_BY_CODE, LOCAL_HABITATION, PROF_ENGINEER, PROF_MACHINIST, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.population import movement_ledger as moves
from game.space import settlement as S

SCEN = "data/scenario_2035.json"
KSC = 0  # earth_usa_ksc (owner USA, country 0)
USA = 0


def _trial(seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(SCEN, seed=seed, m5b_settlement=True)
    core.set_player_country(USA)
    return core


def _site(core) -> int:
    return S.site_region(core.state)


def _hab(core) -> int:
    st = core.state
    return next(b for b in np.flatnonzero(st.bldg_region_id == _site(core)) if st.bldg_idx_to_key[b] == S.HAB_KEY)


def _site_bldgs(core) -> np.ndarray:
    return np.flatnonzero(core.state.bldg_region_id == _site(core))


def _step(core, n: int = 1, check=None) -> list[dict]:
    evs = []
    for _ in range(n):
        st = core.state
        m0 = float(st.total_system_money())
        core.step_week()
        # closed ledger: money changes only by this tick's recorded sources and sinks; people only by the ledger
        dm = float(st.total_system_money()) - m0
        assert dm == pytest.approx(float(st.tick_money_minted) - float(st.tick_money_burned), abs=1e-4 * max(1.0, abs(m0)))
        assert moves.check(st) == []
        evs.extend(core.last_week_events)
        if check is not None:
            check(core)
    return evs


@pytest.fixture(scope="module")
def built() -> SimulationCore:
    """Trial start with the habitation module ordered at week 0 and run until it is built (real cargo)."""
    core = _trial()
    core.enqueue_commands([BuildModuleCommand(country_id=USA, site_id=_site(core), module_type_id=S.HAB_KEY)])
    for _ in range(30):
        _step(core)
        if int(core.state.bldg_level[_hab(core)]) > 0:
            break
    assert int(core.state.bldg_level[_hab(core)]) == 1
    return core


def _copy(core) -> SimulationCore:
    c = SimulationCore(copy.deepcopy(core.state))
    c.set_player_country(USA)
    return c


def _send(core, n=10, prof=PROF_ENGINEER, origin=KSC, rid="r1", action="dispatch", **kw):
    core.enqueue_commands([SettlementCommand(country_id=USA, action=action, region_id=origin, profession=prof,
                                             count=n, request_id=rid, **kw)])


def _rejections(core) -> list[str]:
    return [str(code) for cmd, code in core.last_command_rejections if isinstance(cmd, SettlementCommand)]


def _run_until(core, cond, limit=40) -> list[dict]:
    evs = []
    for _ in range(limit):
        evs += _step(core)
        if cond(core):
            return evs
    raise AssertionError("condition not reached")


# ------------------------------------------------------------------------------------------------ OFF / start
def test_off_by_default_and_flag_alone_switches_nothing(monkeypatch):
    monkeypatch.setenv(S.ENV_FLAG, "1")
    core = SimulationCore.load_scenario(SCEN, seed=1000)
    plain = SimulationCore.load_scenario(SCEN, seed=1000, m5b_settlement=None)
    monkeypatch.delenv(S.ENV_FLAG)
    ref = SimulationCore.load_scenario(SCEN, seed=1000)
    assert core.state.m5b_settlement == {} and plain.state.m5b_settlement == {}
    r = int(core.state.region_code_to_idx[S.SITE_CODE])
    assert S.residents(core.state, r) == 1950
    for c in (core, plain, ref):
        c.step_week()
        c.step_week()
    assert core.get_state_hash() == plain.get_state_hash() == ref.get_state_hash()
    assert S.cash_in_transit(core.state) == 0.0


def test_other_scenarios_and_other_experiments_refuse_it():
    with pytest.raises(S.SettlementError):
        SimulationCore.load_scenario("data/scenario_1957.json", m5b_settlement=True)
    with pytest.raises(Exception):
        SimulationCore.load_scenario(SCEN, m5b_settlement=True, relief_pilot=True)


def test_trial_start_changes_only_shackleton():
    ref = SimulationCore.load_scenario(SCEN, seed=1000).state
    st = _trial().state
    r = int(st.region_code_to_idx[S.SITE_CODE])
    other = st.pop_region_id != r
    assert np.array_equal(st.pop_size[other], ref.pop_size[other])
    assert np.array_equal(st.pop_cash[other], ref.pop_cash[other])
    assert np.array_equal(st.country_treasury, ref.country_treasury)
    assert S.residents(st, r) == 0 and float(st.pop_cash[~other].sum()) == 0.0
    assert st.m5b_settlement["start"]["removed_people"] == 1950
    assert st.m5b_settlement["start"]["removed_cash"] == pytest.approx(97000.0)
    slot = int(GOOD_ID_BY_CODE["goods.spacecraft_modules"]) - STOCKPILE_OFFSET
    assert float(st.region_stockpile[r, slot]) == 0.0
    st.region_stockpile[r, slot] = ref.region_stockpile[r, slot]
    st_other = np.arange(st.region_id.shape[0]) != r
    assert np.array_equal(st.region_stockpile[st_other], ref.region_stockpile[st_other])
    in_r = st.bldg_region_id == r
    assert int(st.bldg_employed_by_prof[in_r].sum()) == 0
    hab = next(b for b in np.flatnonzero(in_r) if st.bldg_idx_to_key[b] == S.HAB_KEY)
    assert int(st.bldg_level[hab]) == 0 and int(st.bldg_job_slots[hab].sum()) == 0
    assert float(st.bldg_cash_reserve[hab]) == float(ref.bldg_cash_reserve[hab])
    assert np.array_equal(st.bldg_level[~in_r], ref.bldg_level[~in_r])


def test_uncrewed_weeks_pay_no_one_and_stay_empty():
    core = _trial()
    _step(core, 6)
    b = _site_bldgs(core)
    assert S.residents(core.state, _site(core)) == 0
    assert int(core.state.bldg_employed_by_prof[b].sum()) == 0
    assert float(core.state.bldg_wages_paid[b].sum()) == 0.0


# ------------------------------------------------------------------------------------------------ construction
def test_habitation_module_needs_real_cargo_and_gates_follow_it():
    core = _trial()
    st = core.state
    r = _site(core)
    gates = {g.key: g for g in S.support_gates(st, 10)}
    assert not gates["HAB"].ok and "거주 모듈이 없습니다" in gates["HAB"].text
    assert S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 10)[0] == "M5B_SUPPORT"
    _send(core)
    _step(core)
    assert _rejections(core) == ["M5B_SUPPORT"] and st.m5b_settlement["voyages"] == []
    core.enqueue_commands([BuildModuleCommand(country_id=USA, site_id=r, module_type_id=S.HAB_KEY)])
    slot = int(GOOD_ID_BY_CODE["goods.spacecraft_modules"]) - STOCKPILE_OFFSET
    settled = 0
    while int(st.bldg_level[_hab(core)]) == 0:
        s0 = int(st.escrow_settled_count_by_region[r])
        before = float(st.region_stockpile[r, slot])
        _step(core)
        settled += int(st.escrow_settled_count_by_region[r]) - s0
        assert int(st.current_week) < 30
        if int(st.bldg_level[_hab(core)]) == 0:
            assert before == 0.0 or settled > 0  # no module stock appears without a cargo delivery
    assert settled > 0
    gates = {g.key: g for g in S.support_gates(st, 10)}
    assert all(g.ok for g in gates.values()), [g.text for g in gates.values()]
    assert S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 10) == ("OK", [])


@pytest.mark.parametrize("key,tweak,expect", [
    ("LIFE", lambda st, r: st.region_stockpile.__setitem__((r, 10), 100.0), "생명유지 부족: 산소 100"),
    ("LIFE", lambda st, r: st.region_stockpile.__setitem__((r, 11), 50.0), "물 50"),
    ("FOOD", lambda st, r: st.region_stockpile.__setitem__(
        (r, int(GOOD_ID_BY_CODE["goods.packaged_food"]) - STOCKPILE_OFFSET), 0.0), "식품 부족: 식품 재고 0.0"),
    ("POWER", lambda st, r: st.region_stockpile.__setitem__(
        (r, int(GOOD_ID_BY_CODE["goods.nuclear_fuel"]) - STOCKPILE_OFFSET), 0.0), "원자로 연료 재고 0"),
    ("FUNDS", lambda st, r: st.bldg_cash_reserve.__setitem__(st.bldg_region_id == r, 1.0), "운영비 부족: 지원 시설 현금"),
])
def test_each_support_gate_refuses_with_its_reason(built, key, tweak, expect):
    core = _copy(built)
    st = core.state
    r = _site(core)
    tweak(st, r)
    gates = {g.key: g for g in S.support_gates(st, 10)}
    assert not gates[key].ok and expect in gates[key].text, gates[key].text
    code, detail = S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 10)
    assert code == "M5B_SUPPORT" and any(expect in t for t in detail)
    h0 = copy.deepcopy(st.m5b_settlement)
    _send(core)
    core.apply_pending_commands()
    assert _rejections(core) == ["M5B_SUPPORT"] and st.m5b_settlement == h0


def test_habitation_nameplate_caps_the_group(built):
    st = built.state
    cap = 2500  # one level of the habitation module
    assert S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 500)[0] == "OK"
    gates = {g.key: g for g in S.support_gates(st, cap + 1)}
    assert not gates["HAB"].ok and "거주 공간 부족: 거주 모듈 정격 2,500명분" in gates["HAB"].text
    assert S.headroom(st) == S.MAX_GROUP


def test_orders_refused_for_bad_inputs(built):
    st = built.state
    assert S.dispatch_check(st, USA, 1, KSC, PROF_ENGINEER, 10)[0] == "M5B_NOT_PLAYER"
    assert S.dispatch_check(st, 1, 1, 1, PROF_ENGINEER, 10)[0] == "M5B_NOT_OWNER"
    assert S.dispatch_check(st, USA, USA, 1, PROF_ENGINEER, 10)[0] == "M5B_BAD_ORIGIN"  # Wenchang (CHI)
    assert S.dispatch_check(st, USA, USA, 6, PROF_ENGINEER, 10)[0] == "M5B_BAD_ORIGIN"  # LEO hub: not Earth
    assert S.dispatch_check(st, USA, USA, KSC, 1, 10)[0] == "M5B_BAD_PROFESSION"
    assert S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 0)[0] == "M5B_BAD_COUNT"
    assert S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 501)[0] == "M5B_BAD_COUNT"
    assert S.withdraw_check(st, USA, USA, KSC, PROF_ENGINEER, 1)[0] == "M5B_SITE_SHORT"


# ------------------------------------------------------------------------------------------------ route
def test_no_real_route_refused_even_with_spare_edges_elsewhere(built):
    core = _copy(built)
    st = core.state
    leg = next(e for e in range(st.edge_id.shape[0]) if _site(core) in (int(st.edge_from_region[e]),
                                                                         int(st.edge_to_region[e])))
    st.edge_capacity_max[leg] = 0.0
    assert float(st.edge_capacity_max[0]) > 0.0  # KSC still has spare launch capacity
    assert S.dispatch_check(st, USA, USA, KSC, PROF_ENGINEER, 10)[0] == "M5B_NO_ROUTE"


def test_full_leg_makes_the_group_wait_although_other_edges_have_room(built):
    core = _copy(built)
    st = core.state
    _send(core, n=10)
    _step(core)
    v = st.m5b_settlement["voyages"][0]
    last = v["edges"][-1]
    st.edge_capacity_max[last] = 5.0  # the real last leg can carry 5 (other LEO edges keep 1,000+)
    for _ in range(12):
        _step(core)
    assert v["status"] == "WAITING" and v["wait"] == "CAPACITY" and v["leg"] == len(v["edges"]) - 1
    assert S.residents(st, _site(core)) == 0
    st.edge_capacity_max[last] = 1800.0
    _run_until(core, lambda c: v["status"] == "ARRIVED")
    assert S.residents(st, _site(core)) == 10


def test_route_is_the_cargo_route_and_waits_for_the_launch_window(built):
    core = _copy(built)
    st = core.state
    _send(core)
    evs = _run_until(core, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
    v = st.m5b_settlement["voyages"][0]
    rows = [int(np.flatnonzero(st.region_uid == h)[0]) for h in v["hops"]]
    assert rows[0] == KSC and rows[-1] == _site(core)
    from game.economy.logistics import build_region_path_tables

    hops_t, lens_t = build_region_path_tables(st)  # the table the weekly market ships cargo on
    assert list(v["edges"]) == [int(e) for e in hops_t[KSC, _site(core), : int(lens_t[KSC, _site(core)])]]
    for i, e in enumerate(v["edges"]):
        assert {int(st.edge_from_region[e]), int(st.edge_to_region[e])} == {rows[i], rows[i + 1]}
    deps = [e for e in evs if e["type"] == "M5B_VOYAGE_DEPARTED"]
    assert len(deps) == len(v["edges"])
    last = v["edges"][-1]
    from game.economy.logistics import compute_edge_phase_penalty

    # the final leg (synodic 4 weeks) left only in an open window
    wk = [e for e in evs if e["type"] == "M5B_VOYAGE_DEPARTED" and e["edge"] == last]
    assert wk and compute_edge_phase_penalty(int(wk[0]["eta"]) - 1, int(st.edge_window_offset[last]),
                                             int(st.edge_synodic_weeks[last])) < 0.35


# ------------------------------------------------------------------------------------------------ people / money
def test_people_and_cash_move_with_the_group(built):
    core = _copy(built)
    st = core.state
    src = next(p for p in np.flatnonzero((st.pop_region_id == KSC) & (st.pop_profession == PROF_ENGINEER)))
    _send(core, n=50)
    _step(core)
    v = st.m5b_settlement["voyages"][0]
    assert v["status"] == "EN_ROUTE" and v["cash"] > 0.0
    led = moves.current(st).recorded()
    dep = led["kind"] == moves.DEPART
    assert int(led["n"][dep].sum()) == 50 and float(led["cash"][dep].sum()) == pytest.approx(v["cash"])
    assert S.people_in_transit(st) == 50 and S.cash_in_transit(st) == pytest.approx(v["cash"])
    carried = v["cash"]
    _run_until(core, lambda c: v["status"] == "ARRIVED")
    led = moves.current(st).recorded()
    arr = led["kind"] == moves.ARRIVE
    assert int(led["n"][arr].sum()) == 50 and float(led["cash"][arr].sum()) == pytest.approx(carried)
    assert S.people_in_transit(st) == 0 and S.cash_in_transit(st) == 0.0
    assert S.residents(st, _site(core)) == 50
    assert int(st.pop_size[src]) > 0
    assert st.m5b_settlement["totals"] == {"arrived": 50, "returned": 0}


def test_people_total_is_closed_through_the_trip(built):
    core = _copy(built)
    st = core.state

    def total(c):
        return int(c.state.pop_size.sum()) + S.people_in_transit(c.state)

    _send(core, n=100)
    for _ in range(12):
        n0 = total(core)
        core.step_week()
        born = int(st.pop_weekly_births.sum())
        died = int(st.pop_weekly_deaths.sum())
        assert total(core) == n0 + born - died


def test_existing_migration_never_fills_the_test_base(built):
    core = _copy(built)
    st = core.state
    _send(core, n=200, prof=PROF_MACHINIST)
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
    site_uid = int(st.region_uid[_site(core)])
    site_pops = set()
    for _ in range(16):  # several 4-week migration steps
        core.step_week()
        site_pops = {int(u) for u in st.pop_uid[st.pop_region_id == _site(core)]}
        led = moves.current(st).recorded()
        mig = led["kind"] == moves.MIGRATION
        assert not (set(led["dst_uid"][mig].tolist()) & site_pops)
        assert moves.check(st) == []
    assert site_uid == int(st.region_uid[_site(core)])


def test_mission_completion_and_cargo_add_no_residents(built):
    core = _copy(built)
    st = core.state
    r = _site(core)
    core.enqueue_commands([LaunchMissionCommand(country_id=USA, mission_id="mission.lunar_crewed_landing")])
    settled = 0
    done = False
    for _ in range(20):
        s0 = int(st.escrow_settled_count_by_region[r])
        evs = _step(core)
        settled += int(st.escrow_settled_count_by_region[r]) - s0
        done = done or any(e.get("type") == "MISSION" for e in evs)
        assert S.residents(st, r) == 0
    assert done and settled > 0


def test_one_arrival_gets_one_job_and_one_wage(built):
    core = _copy(built)
    st = core.state
    _send(core, n=1, prof=PROF_MACHINIST)
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
    b = _site_bldgs(core)
    for _ in range(6):
        _step(core)
        emp = int(st.bldg_employed_by_prof[b].sum())
        assert emp <= 1
        assert float(st.bldg_wages_paid[b].sum()) <= 2.0 + 1e-9
    assert int(st.bldg_employed_by_prof[b].sum()) == 1
    paid = [int(x) for x in b if float(st.bldg_wages_paid[x]) > 0.0]
    assert len(paid) == 1
    x = paid[0]
    assert float(st.bldg_wages_paid[x]) == pytest.approx(float(st.bldg_wage_rate[x]), rel=0.05)


def test_withdraw_and_full_evacuation(built):
    core = _copy(built)
    st = core.state
    _send(core, n=10)
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
    _step(core, 2)
    ksc_eng = lambda: int(st.pop_size[(st.pop_region_id == KSC) & (st.pop_profession == PROF_ENGINEER)].sum())  # noqa
    _send(core, n=4, origin=KSC, rid="w1", action="withdraw")
    _step(core)
    back = st.m5b_settlement["voyages"][1]
    assert back["kind"] == "RETURN" and back["status"] in ("EN_ROUTE", "WAITING")
    assert S.residents(st, _site(core)) == 6
    _run_until(core, lambda c: back["status"] == "ARRIVED")
    assert st.m5b_settlement["totals"]["returned"] == 4
    led = moves.current(st).recorded()
    assert int(led["n"][led["kind"] == moves.ARRIVE].sum()) == 4
    assert int(st.bldg_employed_by_prof[_site_bldgs(core)].sum()) <= 6
    n_site = S.residents(st, _site(core))
    _send(core, n=n_site, origin=KSC, rid="w2", action="withdraw")
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][2]["status"] == "ARRIVED")
    _step(core, 2)
    b = _site_bldgs(core)
    assert S.residents(st, _site(core)) == 0
    assert int(st.bldg_employed_by_prof[b].sum()) == 0 and float(st.bldg_wages_paid[b].sum()) == 0.0
    assert st.m5b_settlement["totals"] == {"arrived": 10, "returned": 10}
    assert ksc_eng() > 0


def test_cancel_before_departure_and_turn_back_at_hub(built):
    core = _copy(built)
    st = core.state
    last = None
    # cancel while waiting at the origin: block the first leg's window by making it 0-capacity is not used; instead
    # order and cancel in the same week (the order is PLANNED until the end-of-week departure)
    _send(core, n=5, rid="c1")
    core.apply_pending_commands()
    v = st.m5b_settlement["voyages"][0]
    assert v["status"] == "PLANNED"
    core.enqueue_commands([SettlementCommand(country_id=USA, action="cancel", voyage_id=v["id"], request_id="x1")])
    core.apply_pending_commands()
    assert v["status"] == "CANCELLED" and S.inbound(st) == 0
    # turn back at the hub: the last leg is closed by capacity, the group waits, then turns around
    _send(core, n=5, rid="c2")
    _step(core)
    v2 = st.m5b_settlement["voyages"][1]
    last = v2["edges"][-1]
    st.edge_capacity_max[last] = 1.0
    _run_until(core, lambda c: v2["status"] == "WAITING" and v2["leg"] == len(v2["edges"]) - 1)
    pre = int(st.pop_size.sum()) + S.people_in_transit(st)
    core.enqueue_commands([SettlementCommand(country_id=USA, action="cancel", voyage_id=v2["id"], request_id="x2")])
    core.apply_pending_commands()
    back = st.m5b_settlement["voyages"][2]
    assert v2["status"] == "CANCELLED" and back["kind"] == "RETURN" and back["parent_id"] == v2["id"]
    assert int(st.pop_size.sum()) + S.people_in_transit(st) == pre
    assert S.errors(st) == []
    _run_until(core, lambda c: back["status"] == "ARRIVED")
    assert int(np.flatnonzero(st.region_uid == back["to_uid"])[0]) == KSC
    assert S.residents(st, _site(core)) == 0


def test_retried_request_counts_once(built):
    core = _copy(built)
    _send(core, n=5, rid="same")
    _send(core, n=5, rid="same")
    _step(core)
    assert len(core.state.m5b_settlement["voyages"]) == 1
    assert _rejections(core) == ["M5B_DUPLICATE_REQUEST"]
    _send(core, n=5, rid="same")
    _step(core)
    assert _rejections(core) == ["M5B_DUPLICATE_REQUEST"]


# ------------------------------------------------------------------------------------------------ save / reload
def test_save_reload_mid_trip_equals_the_continuous_run(built, tmp_path):
    a = _copy(built)
    _send(a, n=30)
    _step(a, 2)  # on the way (left Earth, not landed)
    assert S.people_in_transit(a.state) == 30
    path = save_simulation(a, tmp_path / "mid.sav")
    b = load_simulation(path, experiment=context_of(a))
    c = load_simulation(path, experiment=context_of(a))
    assert b.player_country_id == USA
    assert b.get_state_hash() == a.get_state_hash() == c.get_state_hash()
    for _ in range(14):
        a.step_week()
        b.step_week()
        c.step_week()
        assert a.get_state_hash() == b.get_state_hash() == c.get_state_hash()
    for core in (a, b, c):
        assert core.state.m5b_settlement["totals"]["arrived"] == 30
        assert S.residents(core.state, _site(core)) + 0 <= 30
        assert [v["status"] for v in core.state.m5b_settlement["voyages"]] == ["ARRIVED"]
    wages = [float(x.state.bldg_wages_paid[_site_bldgs(x)].sum()) for x in (a, b, c)]
    assert wages[0] == wages[1] == wages[2] and wages[0] > 0.0


def test_same_seed_same_hash_with_the_test_on(built):
    a, b = _copy(built), _copy(built)
    for core in (a, b):
        _send(core, n=20)
    for _ in range(10):
        a.step_week()
        b.step_week()
    assert a.get_state_hash() == b.get_state_hash()


def test_save_envelope_contract(built, tmp_path):
    core = _copy(built)
    _send(core, n=5)
    _step(core)
    path = save_simulation(core, tmp_path / "t.sav")
    with pytest.raises(SaveLoadError, match="섀클턴 정착 시험 저장"):
        load_simulation(path)
    with pytest.raises(SaveLoadError, match="섀클턴 정착 시험 저장"):
        load_simulation(path, experiment=NO_CONTEXT)
    normal = SimulationCore.load_scenario(SCEN, seed=1000)
    with pytest.raises(SaveLoadError):
        load_simulation(path, experiment=context_of(normal))
    # a settlement block inside a normal format-6 save is never opened
    import msgpack
    import zstandard as zstd

    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    inner = raw["state"]
    bad = tmp_path / "plain.sav"
    bad.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(inner, use_bin_type=True)))
    with pytest.raises(SaveLoadError, match="다른 저장 형식"):
        load_simulation(bad, experiment=context_of(core))
    # a damaged block (totals that disagree with the arrival records) is refused
    raw["state"]["m5b_settlement"]["totals"]["arrived"] = 99
    dmg = tmp_path / "dmg.sav"
    dmg.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(raw, use_bin_type=True)))
    with pytest.raises(SaveLoadError, match="정착 시험"):
        load_simulation(dmg, experiment=context_of(core))


def test_off_saves_carry_no_block(tmp_path):
    core = SimulationCore.load_scenario(SCEN, seed=1000)
    core.step_week()
    path = save_simulation(core, tmp_path / "off.sav")
    import msgpack
    import zstandard as zstd

    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    assert "m5b_settlement" not in raw and "__experiment__" not in raw
    assert load_simulation(path).get_state_hash() == core.get_state_hash()


def test_view_reports_gates_routes_and_voyages(built):
    core = _copy(built)
    st = core.state
    _send(core, n=10)
    _step(core)
    v = S.view(st, USA)
    assert v.is_owner and v.residents == 0 and v.inbound == 10 and v.in_transit == 10
    assert [g.key for g in v.gates] == ["HAB", "POWER", "LIFE", "FOOD", "FUNDS"]
    assert v.route_lines and "섀클턴" in v.route_lines[0]
    assert v.voyages[0].kind == "정착" and "이동 중" in v.voyages[0].where_text
    assert not S.view(st, 1).is_owner
    assert S.view(SimulationCore.load_scenario(SCEN).state, USA) is None


def test_unstaffed_life_support_is_named_on_the_screen(built):
    """1,000-week finding: with few residents the existing hiring rule can leave the life-support plant with nobody
    at work, so the base lives on its tanks. The screen names it (read only: no gate, order or hiring change)."""
    core = _copy(built)
    st = core.state
    assert S.staffing_warnings(st) == ()  # nobody lives there yet: an empty base is not warned about
    _send(core, n=1, prof=PROF_MACHINIST)
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "ARRIVED")
    _step(core, 2)
    ls = [int(b) for b in _site_bldgs(core) if S._outputs(st, int(b), S.GID_O2) > 0.0]
    assert ls and all(int(st.bldg_employed_by_prof[b].sum()) == 0 for b in ls)  # 1 person: works elsewhere
    w = S.staffing_warnings(st)
    assert any("생명유지 설비 근무자 0명" in x and "바닥납니다" in x for x in w)
    assert S.view(st, USA).warnings == w
    h0 = st.compute_state_hash()
    S.view(st, USA)
    assert st.compute_state_hash() == h0
    # R2: the life-support priority cannot help one person: the only resident is the reactor's worker, and moving
    # them makes no oxygen (no power or cooling then). The screen says why instead of hiding it.
    assert any("생명유지 우선 배정 후에도 부족" in x and "전력·냉각 부족" in x for x in w)
    # the estimate is the stage-5 rule: staffing the plant fully covers the resident, so the tank notice goes away
    for b in ls:
        st.bldg_employment_ratio[b] = 1.0
        st.bldg_efficiency[b] = 1.0
    assert not any("바닥납니다" in x for x in S.staffing_warnings(st))


def test_group_at_hub_shows_the_support_shortfall_every_week_not_the_window(built):
    """1,000-week finding: a reinforcement stuck at LEO showed "window closed" 3 weeks in 4 while the real block was
    the base's support (operating funds). The lasting reason now shows every week; it departs once support returns."""
    core = _copy(built)
    st = core.state
    _send(core, n=10)
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][0]["status"] == "WAITING"
               and int(c.state.m5b_settlement["voyages"][0]["leg"]) == 1)
    v = st.m5b_settlement["voyages"][0]
    sup = [int(b) for b in _site_bldgs(core) if int(st.bldg_level[b]) > 0]
    cash = st.bldg_cash_reserve[sup].copy()
    st.bldg_cash_reserve[sup] = 0.0  # a test lever: the funds gate fails (no money is counted; restored below)
    seen = set()
    for _ in range(8):  # two full 4-week windows
        st.bldg_cash_reserve[sup] = 0.0
        S.advance_week(st)  # the settlement step alone, so the lever is not spent by the weekly economy
        st.current_week += 1
        seen.add(v["wait"])
    assert seen == {"SUPPORT"} and v["status"] == "WAITING"
    assert "지원 조건 부족" in S.view(st, USA).voyages[0].where_text
    st.current_week -= 8
    st.bldg_cash_reserve[sup] = cash
    _run_until(core, lambda c: v["status"] == "ARRIVED")
    assert S.residents(st, _site(core)) == 10


# ------------------------------------------------------------------------------------------------ R2
def _employed_by_prof(st, r) -> np.ndarray:
    return st.bldg_employed_by_prof[np.flatnonzero(st.bldg_region_id == r)].sum(axis=0)


def _people_by_prof(st, r) -> np.ndarray:
    out = np.zeros(st.bldg_employed_by_prof.shape[1], dtype=np.int64)
    for p in np.flatnonzero(st.pop_region_id == r):
        out[int(st.pop_profession[p])] += int(st.pop_size[p])
    return out


def _settled(core, n, prof, rid="r1"):
    _send(core, n=n, prof=prof, rid=rid)
    _run_until(core, lambda c: next(v for v in c.state.m5b_settlement["voyages"] if v["request_id"] == rid)
               ["status"] == "ARRIVED")
    _step(core, 3)


def test_r2_one_resident_leaving_takes_the_job_and_no_wage_is_paid_after(built):
    """Windows review (1): 1 resident withdrawn -> residents 0 but 1 job, and the next week paid 1.615042."""
    core = _copy(built)
    st = core.state
    _settled(core, 1, PROF_MACHINIST)
    b = _site_bldgs(core)
    assert int(st.bldg_employed_by_prof[b].sum()) == 1
    _send(core, n=1, prof=PROF_MACHINIST, rid="w1", action="withdraw")
    evs = []
    while not any(e["type"] == "M5B_VOYAGE_DEPARTED" for e in evs):  # the first leg leaves on its window
        assert int(st.bldg_employed_by_prof[b].sum()) == 1 and S.residents(st, _site(core)) == 1
        evs = _step(core)
    dep = [e for e in evs if e["type"] == "M5B_VOYAGE_DEPARTED"]
    assert dep[0]["jobs_released"] == 1
    assert S.residents(st, _site(core)) == 0 and int(st.bldg_employed_by_prof[b].sum()) == 0
    assert float(st.bldg_employment_ratio[b].max()) == 0.0
    for _ in range(3):
        _step(core)
        assert float(st.bldg_wages_paid[b].sum()) == 0.0 and int(st.bldg_employed_by_prof[b].sum()) == 0


def test_r2_partial_withdrawal_leaves_no_job_without_a_qualified_resident(built):
    """Windows review (1): 20 of 200 withdrawn -> more jobs and wages than the residents left."""
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled(core, 200, PROF_MACHINIST)
    _send(core, n=20, prof=PROF_MACHINIST, rid="w1", action="withdraw")
    _run_until(core, lambda c: c.state.m5b_settlement["voyages"][-1]["status"] != "PLANNED")
    assert S.residents(st, r) <= 181
    b = _site_bldgs(core)
    for _ in range(6):  # every week, at the end of the tick and in the wages paid the next week
        assert (_employed_by_prof(st, r) <= _people_by_prof(st, r)).all()
        emp = int(st.bldg_employed_by_prof[b].sum())
        _step(core)
        rate = float(st.bldg_wage_rate[b].max())
        assert float(st.bldg_wages_paid[b].sum()) <= emp * rate + 1e-6
        assert emp <= S.residents(st, r) + 20  # (paid on last week's staff, never above last week's residents)


def test_r2_jobs_leave_the_earth_region_with_its_settlers_only_as_far_as_they_held_them(built):
    core = _copy(built)
    st = core.state
    before = _job_excess = S._job_excess(st, KSC, PROF_ENGINEER)
    _send(core, n=10)
    evs = _step(core)
    dep = next(e for e in evs if e["type"] == "M5B_VOYAGE_DEPARTED")
    after = S._job_excess(st, KSC, PROF_ENGINEER)
    assert dep["jobs_released"] == max(0, before + 10) - max(0, before)
    assert after <= max(0, before)


def _drain_life_support(st, r):
    """The 1,000-week state (week 767): the plant's workers moved to the reactor by the hiring rule (a test lever:
    real people stay employed, only the building they work in changes)."""
    bs = np.flatnonzero(st.bldg_region_id == r)
    ls = [int(b) for b in bs if S._is_ls_plant(st, int(b))]
    rx = next(int(b) for b in bs if st.bldg_idx_to_key[b] == "building.space_reactor")
    for b in ls:
        for q in range(1, st.bldg_employed_by_prof.shape[1]):
            k = int(st.bldg_employed_by_prof[b, q])
            room = int(st.bldg_job_slots[rx, q]) - int(st.bldg_employed_by_prof[rx, q])
            m = min(k, max(0, room))
            st.bldg_employed_by_prof[b, q] -= m
            st.bldg_employed_by_prof[rx, q] += m
        S._set_ratio(st, b)
    S._set_ratio(st, rx)
    return ls, rx


def test_r2_life_support_plant_gets_the_fewest_qualified_workers_it_needs(built):
    core = _copy(built)
    st = core.state
    r = _site(core)
    _send(core, n=200, prof=PROF_MACHINIST)
    _send(core, n=20, prof=PROF_ENGINEER, rid="r2")
    _run_until(core, lambda c: all(v["status"] == "ARRIVED" for v in c.state.m5b_settlement["voyages"]))
    _step(core, 3)
    ls, rx = _drain_life_support(st, r)
    assert all(int(st.bldg_employed_by_prof[b].sum()) == 0 for b in ls)
    people0, emp0, money0 = _people_by_prof(st, r).copy(), int(_employed_by_prof(st, r).sum()), st.total_system_money()
    stocks0 = st.region_stockpile[r].copy()
    plan = S.life_support_plan(st)
    assert plan.make_before < plan.need and plan.ok and plan.moves
    evs = S.prioritize_life_support(st)
    assert evs and evs[0]["type"] == "M5B_LIFE_SUPPORT_STAFFED" and evs[0]["ok"]
    # nothing is created: the same people, the same number of jobs, money and stock untouched
    assert (_people_by_prof(st, r) == people0).all() and int(_employed_by_prof(st, r).sum()) == emp0
    assert st.total_system_money() == money0 and (st.region_stockpile[r] == stocks0).all()
    assert (_employed_by_prof(st, r) <= _people_by_prof(st, r)).all()
    staff = sum(int(st.bldg_employed_by_prof[b].sum()) for b in ls)
    need = S.residents(st, r) * S.LS_PER_PERSON_WEEK
    per_worker = 3000.0 * int(st.bldg_level[ls[0]]) / float(st.bldg_job_slots[ls[0]].sum())
    assert staff == int(np.ceil(need / per_worker))  # the fewest (full power and cooling, inputs met)
    assert S.life_support_plan(st).ok and S.life_support_plan(st).moves == ()
    # and the real next week makes at least what the residents use
    o2 = S._stock(st, r, S.GID_O2)
    _step(core)
    assert S._stock(st, r, S.GID_O2) >= o2 - 1e-6
    assert not any("생명유지" in x for x in S.staffing_warnings(st))


def test_r2_an_unmet_power_prerequisite_is_calculated_and_shown_not_hidden(built):
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled(core, 200, PROF_MACHINIST)
    ls, rx = _drain_life_support(st, r)
    rad = [int(b) for b in _site_bldgs(core) if st.bldg_idx_to_key[b] == "building.radiator_array"]
    st.bldg_is_bankrupt[rad] = 1  # no cooling: the reactor cannot run, so the plant cannot either
    st.bldg_employed_by_prof[rad] = 0
    st.bldg_employment_ratio[rad] = 0.0
    plan = S.life_support_plan(st)
    assert not plan.ok and plan.make_after < plan.need
    assert any("전력·냉각 부족" in x for x in plan.reasons)
    w = S.staffing_warnings(st)
    assert any("생명유지 우선 배정 후에도 부족" in x for x in w)


def test_r2_priority_is_off_and_absent_outside_the_test_base():
    off = SimulationCore.load_scenario(SCEN, seed=1000)
    assert S.life_support_plan(off.state) is None and S.prioritize_life_support(off.state) == []


def test_r2_view_route_status_is_the_engine_route_rule(built):
    core = _copy(built)
    st = core.state
    v = S.view(st, USA)
    assert dict((o, (a, b)) for o, a, b in v.routes)[KSC] == (True, True)
    leg = next(e for e in range(st.edge_id.shape[0]) if _site(core) in (int(st.edge_from_region[e]),
                                                                         int(st.edge_to_region[e])))
    st.edge_capacity_max[leg] = 0.0
    v = S.view(st, USA)
    for o, out_ok, back_ok in v.routes:
        assert out_ok == (S.dispatch_check(st, USA, USA, o, PROF_ENGINEER, 1)[0] != "M5B_NO_ROUTE")
        assert out_ok == (S.route(st, o, _site(core), USA) is not None)
        assert back_ok == (S.route(st, _site(core), o, USA) is not None)
    assert dict((o, (a, b)) for o, a, b in v.routes)[KSC] == (False, False)
    assert "실제 수송 경로 없음" in dict(v.route_by_origin)[KSC]


def test_r2_the_weekly_tick_restores_a_drained_life_support_plant(built):
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled(core, 200, PROF_MACHINIST)
    ls, _rx = _drain_life_support(st, r)
    evs = _step(core)  # the engine's end-of-tick hook (after stage 8 hiring)
    assert any(e["type"] == "M5B_LIFE_SUPPORT_STAFFED" and e["ok"] for e in evs)
    assert S.life_support_plan(st).make_after >= S.residents(st, r) * S.LS_PER_PERSON_WEEK
    assert sum(int(st.bldg_employed_by_prof[b].sum()) for b in ls) > 0


def test_r2_no_qualified_people_or_no_inputs_are_named_not_made_up(built):
    """Real shortages stay shortages: miners cannot work the plant (its slots are laborers, machinists, engineers),
    and a plant without its input makes nothing however it is staffed. Nobody, nothing and no money is created."""
    from game.core.constants import PROF_MINER

    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled(core, 30, PROF_MINER)
    money0, people0 = st.total_system_money(), _people_by_prof(st, r).copy()
    plan = S.life_support_plan(st)
    assert not plan.ok and plan.moves == () and plan.ls_staff == 0
    assert any("옮길 수 있는 자격 인력" in x for x in plan.reasons)
    assert S.prioritize_life_support(st) == []
    assert st.total_system_money() == money0 and (_people_by_prof(st, r) == people0).all()
    # inputs: a staffed plant with no input reports it
    core2 = _copy(built)
    st2 = core2.state
    _settled(core2, 200, PROF_MACHINIST)
    ls = [int(b) for b in _site_bldgs(core2) if S._is_ls_plant(st2, int(b))]
    st2.bldg_min_input_ratio[ls] = 0.0
    plan2 = S.life_support_plan(st2)
    assert not plan2.ok and any("투입재 부족" in x for x in plan2.reasons)
    assert any("생명유지 우선 배정 후에도 부족" in x for x in S.staffing_warnings(st2))


# ------------------------------------------------------------------------- R3: habitation priority (option A)
def _drain_habitation(st, r):
    """The 1,000-week state (week 760): the habitation module's workers moved to the reactor by the hiring rule (a
    test lever: real people stay employed, only the building they work in changes)."""
    bs = np.flatnonzero(st.bldg_region_id == r)
    hab = next(int(b) for b in bs if st.bldg_idx_to_key[b] == S.HAB_KEY)
    rx = next(int(b) for b in bs if st.bldg_idx_to_key[b] == "building.space_reactor")
    for q in range(1, st.bldg_employed_by_prof.shape[1]):
        k = int(st.bldg_employed_by_prof[hab, q])
        room = int(st.bldg_job_slots[rx, q]) - int(st.bldg_employed_by_prof[rx, q])
        m = min(k, max(0, room))
        st.bldg_employed_by_prof[hab, q] -= m
        st.bldg_employed_by_prof[rx, q] += m
    S._set_ratio(st, hab)
    S._set_ratio(st, rx)
    return hab, rx


def _ls_make(st):
    plan = S.life_support_plan(st)
    return plan.make_before


def _settled_group(core):
    _send(core, n=200, prof=PROF_MACHINIST)
    _send(core, n=20, prof=PROF_ENGINEER, rid="r2")
    _run_until(core, lambda c: all(v["status"] == "ARRIVED" for v in c.state.m5b_settlement["voyages"]))
    _step(core, 3)


def test_r3_drained_habitation_gets_the_fewest_qualified_workers_it_needs(built):
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled_group(core)
    hab, rx = _drain_habitation(st, r)
    assert int(st.bldg_employed_by_prof[hab].sum()) == 0
    people0, emp0, money0 = _people_by_prof(st, r).copy(), int(_employed_by_prof(st, r).sum()), st.total_system_money()
    stocks0 = st.region_stockpile[r].copy()
    ls_before = _ls_make(st)
    shield = [int(b) for b in _site_bldgs(core) if st.bldg_idx_to_key[b] == "building.radiation_shield_dome"]
    ls = [int(b) for b in _site_bldgs(core) if S._is_ls_plant(st, int(b))]
    fixed0 = st.bldg_employed_by_prof[shield + ls].copy()
    plan = S.habitation_plan(st)
    assert plan.make_before < plan.need and plan.ok and plan.moves
    evs = S.prioritize_habitation(st)
    assert evs and evs[0]["type"] == "M5B_HABITATION_STAFFED" and evs[0]["ok"]
    # nothing is created: the same people, the same number of jobs, money and stock untouched
    assert (_people_by_prof(st, r) == people0).all() and int(_employed_by_prof(st, r).sum()) == emp0
    assert st.total_system_money() == money0 and (st.region_stockpile[r] == stocks0).all()
    assert (_employed_by_prof(st, r) <= _people_by_prof(st, r)).all()
    # the oxygen/water plant and the shielding were not touched, and oxygen/water is not lower
    assert (st.bldg_employed_by_prof[shield + ls] == fixed0).all()
    assert _ls_make(st) >= ls_before - 1e-9
    staff = int(st.bldg_employed_by_prof[hab].sum())
    per_worker = 2500.0 * int(st.bldg_level[hab]) / float(st.bldg_job_slots[hab].sum())
    assert staff == int(np.ceil(S.residents(st, r) / per_worker))  # the fewest (full power and cooling)
    assert S.habitation_plan(st).ok and S.habitation_plan(st).moves == ()
    # and the real next week houses every resident
    _step(core)
    assert float(st.region_local_goods[r, LOCAL_HABITATION, 3]) == 0.0
    assert not any("거주 우선 배정 후에도 부족" in x for x in S.staffing_warnings(st))


def test_r3_habitation_never_takes_oxygen_water_or_shielding_workers(built):
    """With no idle residents and no industry workers, the only people left are in the oxygen/water plant, the
    shielding and power/cooling: the first two are never moved, and power/cooling only when oxygen/water stays."""
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled_group(core)
    hab, rx = _drain_habitation(st, r)
    bs = [int(b) for b in _site_bldgs(core)]
    isru = [b for b in bs if int(st.bldg_tier[b]) >= 3]
    for b in isru:  # (lever: industry workers go to the reactor too, so there is no idle or industry source)
        for q in range(1, st.bldg_employed_by_prof.shape[1]):
            k = int(st.bldg_employed_by_prof[b, q])
            room = int(st.bldg_job_slots[rx, q]) - int(st.bldg_employed_by_prof[rx, q])
            m = min(k, max(0, room))
            st.bldg_employed_by_prof[b, q] -= m
            st.bldg_employed_by_prof[rx, q] += m
        S._set_ratio(st, b)
    S._set_ratio(st, rx)
    shield = [b for b in bs if st.bldg_idx_to_key[b] == "building.radiation_shield_dome"]
    ls = [b for b in bs if S._is_ls_plant(st, b)]
    fixed0 = st.bldg_employed_by_prof[shield + ls].copy()
    ls_before = _ls_make(st)
    plan = S.habitation_plan(st)
    srcs = {s for s, _t, _q, _k in plan.moves}
    assert not srcs & set(shield + ls)
    S.prioritize_habitation(st)
    assert (st.bldg_employed_by_prof[shield + ls] == fixed0).all()
    assert _ls_make(st) >= ls_before - 1e-9
    assert (_employed_by_prof(st, r) <= _people_by_prof(st, r)).all()
    # short of power (lever: reactor nameplate x0.2): a reactor worker moved to the module would house more people
    # but cut the oxygen/water plant's power, so oxygen/water wins and the shortfall is named
    st.bldg_power_cap_per_lvl[rx] *= 0.2
    _drain_habitation(st, r)
    ls_before = _ls_make(st)
    emp0 = st.bldg_employed_by_prof.copy()
    plan = S.habitation_plan(st)
    assert not plan.ok and any("전력·냉각 부족: 거주 모듈 효율" in x for x in plan.reasons)
    S.prioritize_habitation(st)
    assert _ls_make(st) >= ls_before - 1e-9
    assert int(st.bldg_employed_by_prof[rx].sum()) >= int(emp0[rx].sum())


def test_r3_power_nameplate_and_people_shortfalls_are_named_not_hidden(built):
    from game.core.constants import PROF_MINER

    # no cooling: the reactor cannot run, so neither life support nor habitation can
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled(core, 200, PROF_MACHINIST)
    _drain_habitation(st, r)
    rad = [int(b) for b in _site_bldgs(core) if st.bldg_idx_to_key[b] == "building.radiator_array"]
    st.bldg_is_bankrupt[rad] = 1
    st.bldg_employed_by_prof[rad] = 0
    st.bldg_employment_ratio[rad] = 0.0
    plan = S.habitation_plan(st)
    assert not plan.ok and plan.make_after < plan.need
    assert any("전력·냉각 부족: 거주 모듈 효율" in x for x in plan.reasons)
    assert any("거주 우선 배정 후에도 부족" in x for x in S.staffing_warnings(st))
    # a module smaller than the residents: the shortfall is the nameplate (no free places)
    core2 = _copy(built)
    st2 = core2.state
    _settled(core2, 200, PROF_MACHINIST)
    hab2 = _hab(core2)
    k = next(i for i in range(st2.bldg_out_good_ids.shape[1]) if int(st2.bldg_out_good_ids[hab2, i]) == S.GID_HAB)
    st2.bldg_out_qty_per_lvl[hab2, k] = 100.0  # (lever: nameplate 100 for 200 residents)
    plan2 = S.habitation_plan(st2)
    assert not plan2.ok and plan2.make_after <= 100.0 + 1e-6
    assert any("정격" in x for x in plan2.reasons)
    # miners cannot work the module (its jobs are laborers, machinists, engineers): named, nothing made up
    core3 = _copy(built)
    st3 = core3.state
    r3 = _site(core3)
    _settled(core3, 30, PROF_MINER)
    money0, people0 = st3.total_system_money(), _people_by_prof(st3, r3).copy()
    plan3 = S.habitation_plan(st3)
    assert not plan3.ok and plan3.moves == () and plan3.hab_staff == 0
    assert any("옮길 수 있는 자격 인력" in x for x in plan3.reasons)
    assert S.prioritize_habitation(st3) == []
    assert st3.total_system_money() == money0 and (_people_by_prof(st3, r3) == people0).all()


def test_r3_the_weekly_tick_restores_a_drained_habitation_module(built):
    core = _copy(built)
    st = core.state
    r = _site(core)
    _settled_group(core)
    hab, _rx = _drain_habitation(st, r)
    evs = _step(core)  # the engine's end-of-tick hook (after stage 8 hiring and the oxygen/water priority)
    assert any(e["type"] == "M5B_HABITATION_STAFFED" and e["ok"] for e in evs)
    assert int(st.bldg_employed_by_prof[hab].sum()) > 0
    assert S.habitation_plan(st).make_after >= S.residents(st, r)


def test_r3_habitation_priority_is_off_and_absent_outside_the_test_base():
    off = SimulationCore.load_scenario(SCEN, seed=1000)
    assert S.habitation_plan(off.state) is None and S.prioritize_habitation(off.state) == []
    on = _trial()
    assert S.habitation_plan(on.state) is None  # (nobody lives at the base yet)
