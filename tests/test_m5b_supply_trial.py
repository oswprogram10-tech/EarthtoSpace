"""ETS-M5B-PAID-PRESTOCK-ARRIVAL-COVERAGE-R1 (game/space/supply_trial.py): an experiment, OFF by default.

The base of these tests is really surveyed, founded and supplied by the game (Umbriel for Brazil, trips shortened like the Mars
leg, 8/37). Where a test needs a shortage it empties a store, a treasury or a leg of its own copy and says so."""

import copy
import json

import numpy as np
import pytest

import game.core.engine  # noqa: F401
from game.core.commands import FrontierCommand
from game.core.constants import ESCROW_IN_TRANSIT, ESCROW_LOST, GOOD_ID_BY_CODE, PROF_ENGINEER, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.space import frontier as F, settlement as S, supply_trial as T
from tools import m5b_solid_worlds_flow as flow, m5b_supply_compare as cmp
from tools.m5b_cargo_receipts import DELIVERED, Receipts

BODY, FACTOR = "umbriel", 8 / 37
ICE = GOOD_ID_BY_CODE["goods.water_ice"]
SP = ICE - STOCKPILE_OFFSET


def _start(tmp, mode, owner="BRZ"):
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_frontier=str(flow.compressed(FACTOR, tmp)), m5b_supply_trial=mode)
    core.set_player_country(int(core.state.country_code_to_idx[owner]))
    return core


def _play(core, until, crew=False):
    """Weeks with the player's normal orders (no crew unless asked) until ``until(state)``."""
    for _ in range(900):
        if until(core.state):
            return core
        todo = flow.orders(core, BODY, 60)
        core.enqueue_commands([c for c in todo if crew or not (isinstance(c, FrontierCommand) and c.action == "dispatch")])
        core.step_week()
    raise AssertionError("not reached in 900 weeks")


@pytest.fixture(scope="module")
def founded(tmp_path_factory):
    """Both parts on, the base just founded: nothing in its stores, nothing in flight to it."""
    core = _play(_start(tmp_path_factory.mktemp("f"), "AB"), lambda st: flow._status(st, BODY) == F.DONE)
    core.enqueue_commands(flow.orders(core, BODY, 60))
    core.apply_pending_commands()
    assert BODY in core.state.m5b_frontier["sites"] and not _flying(core.state)
    return core


@pytest.fixture(scope="module")
def built(founded):
    """The same game with every facility built and nobody there yet."""
    core = copy.deepcopy(founded)
    return _play(core, lambda st: all(int(st.bldg_level[b]) > 0 for b in S._site_buildings(st, F.site_region(st, BODY)))
                 and float(st.region_stockpile[F.site_region(st, BODY), S.GID_O2 - STOCKPILE_OFFSET]) > 20000.0)


def _flying(st, good=None):
    r = F.site_region(st, BODY)
    return [int(i) for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r))
            if good is None or int(st.escrow_good_id[i]) == good]


def _only_ice(core):
    """The copy's base lacks ice alone, so that one answer is looked at; the owner's stores hold no ice to spare."""
    st = core.state
    r = F.site_region(st, BODY)
    st.region_stockpile[r] = st.region_stockpile_max[r]
    st.region_stockpile[r, SP] = 0.0
    mine = _stores(st)
    st.region_stockpile[mine, SP] = 0.0
    st.region_reorder_req[:] = 0.0
    return st, r, mine


def _stores(st):
    r = F.site_region(st, BODY)
    return [o for o in range(st.region_id.shape[0]) if o != r and st.region_stockpile_max[o, SP] > 0.0
            and (st.region_owner_country_id[o] == st.region_owner_country_id[r] or st.region_market_id[o] == st.region_market_id[r])]


def _spare(st, o, qty):
    """``qty`` above what the store keeps for itself."""
    from game.economy.logistics import build_region_supply_lead_weeks
    from game.economy.market import _strategic_export_reserve_table

    keep = _strategic_export_reserve_table(
        st.region_id.shape[0], st.bldg_id.shape[0], st.region_has_atmosphere, st.region_stockpile_max, build_region_supply_lead_weeks(st),
        st.bldg_region_id, st.bldg_level, st.bldg_employment_ratio, st.bldg_efficiency, st.bldg_is_bankrupt, st.bldg_in_good_ids,
        st.bldg_submitted_in_qty, st.bldg_out_good_ids, st.bldg_out_qty_per_lvl)
    st.region_stockpile[o, SP] = keep[o, SP] + qty


def _ice(lines):
    return next(x for x in lines if x["good"] == "goods.water_ice")


# ------------------------------------------------------------------------------------------------ off, and what switches it on
def test_off_by_default_and_only_inside_the_worlds_experiment(tmp_path, monkeypatch):
    monkeypatch.delenv(T.ENV_FLAG, raising=False)
    off = _start(tmp_path, None)
    assert T.KEY not in off.state.m5b_frontier and not T.orders_ahead(off.state) and not T.covers(off.state)
    d = off.state.m5b_frontier
    import hashlib
    assert F.session_sha(d) == hashlib.sha256(json.dumps([d["catalogs"], d["policy"]], sort_keys=True).encode()).hexdigest()
    monkeypatch.setenv(T.ENV_FLAG, "AB")
    assert _start(tmp_path, None).state.m5b_frontier[T.KEY]["mode"] == "AB"
    plain = SimulationCore.load_scenario(flow.SCENARIO, seed=1000)  # the switch alone does nothing in an ordinary game
    assert not plain.state.m5b_frontier
    with pytest.raises(F.FrontierError):
        SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_supply_trial="A")
    for bad in ("C", {"mode": "A", "part_share": 0.0}, {"mode": "A", "free": 1.0}, 3):
        with pytest.raises(ValueError):
            T.setting(bad)


def test_the_product_policy_still_refuses_every_world(monkeypatch):
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_frontier=True, m5b_supply_trial="AB")
    core.set_player_country(0)
    for body in F.worlds():
        assert F.check(core.state, 0, 0, FrontierCommand(country_id=0, action="survey", body_id=body, request_id="q"))[0].startswith("M5B_HOLD:")


# ------------------------------------------------------------------------------------------------ A: ordering
def test_several_stores_together_make_a_load_and_each_part_is_an_ordinary_paid_cargo(founded):
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    least = T.PART_SHARE * 0.25 * float(st.region_stockpile_max[r, SP])
    a, b = stores[:2]
    _spare(st, a, 0.6 * least)
    assert _ice(T.order_ahead(st))["why"] == "TOO_SMALL" and float(st.region_reorder_req[r].sum()) == 0.0
    _spare(st, b, 0.6 * least)
    line = _ice(T.order_ahead(st))
    assert line["why"] == "" and {code for code, _q in line["from"]} == {st.region_idx_to_code[a], st.region_idx_to_code[b]}
    assert line["asked"] == pytest.approx(1.2 * least) and float(st.region_reorder_req[r, SP]) == line["asked"]
    # the real week carries it out
    cash, money, first_id, me = st.country_treasury.copy(), float(st.total_system_money()), int(st.escrow_next_cargo_id), int(core.player_country_id)
    core.step_week()
    line = _ice([e for e in core.last_week_events if e["type"] == "M5B_PRESTOCK"])
    mine = _flying(st, ICE)
    sent, asked = {st.region_idx_to_code[int(st.escrow_origin_region[i])]: float(st.escrow_qty[i]) for i in mine}, dict(line["from"])
    # a store's own facilities are served first this week, so a part may turn out smaller than asked, never bigger
    assert len(mine) == 2 and set(sent) == set(asked) and all(0.8 * asked[c] < q <= asked[c] + 1e-6 for c, q in sent.items())
    ids = {int(st.escrow_cargo_id[i]) for i in mine}
    assert len(ids) == 2 and min(ids) >= first_id
    assert all(float(st.escrow_amount_money[i]) > 0.0 and int(st.escrow_buyer_entity_id[i]) & 0xFFFFFFFF == me for i in mine)
    assert np.all(st.country_treasury >= 0.0) and cash[me] > sum(float(st.escrow_amount_money[i]) for i in mine)
    assert float(st.total_system_money()) - money == pytest.approx(float(st.tick_money_minted) - float(st.tick_money_burned), abs=1e-2)


def test_a_foreign_store_is_no_source_however_full(founded):
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    foreign = [o for o in range(st.region_id.shape[0]) if o != r and o not in stores and st.region_stockpile_max[o, SP] > 0.0]
    assert foreign
    st.region_stockpile[foreign, SP] = st.region_stockpile_max[foreign, SP]
    line = _ice(T.order_ahead(st))
    assert line["why"] == "NO_SOURCE" and line["from"] == () and float(st.region_reorder_req[r, SP]) == 0.0


def test_a_store_that_somebody_served_earlier_empties_is_not_counted_twice(founded):
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    a, first = stores[0], stores[1]
    _spare(st, a, 1000.0)
    free = copy.deepcopy(core)
    assert _ice(T.order_ahead(free.state))["asked"] == pytest.approx(1000.0)
    st.region_reorder_req[first, SP] = 5000.0  # a region with a lower number asks for more than there is
    line = _ice(T.order_ahead(st))
    assert line["why"] == "TAKEN" and line["asked"] == 0.0 and float(st.region_reorder_req[first, SP]) == 5000.0


def _case_funds(st, r, a):
    st.country_treasury[int(st.region_owner_country_id[r])] = 0.0


def _case_window(st, r, a):
    from game.economy.logistics import build_region_path_tables

    e = int(build_region_path_tables(st)[0][a, r, 0])
    st.edge_synodic_weeks[e], st.edge_window_offset[e] = 100, int(st.current_week) - 50


def _case_capacity(st, r, a):
    from game.economy.logistics import build_region_path_tables

    e = int(build_region_path_tables(st)[0][a, r, 0])
    st.edge_capacity_used[e] = st.edge_capacity_max[e]


def _case_route(st, r, a):
    st.edge_capacity_max[(st.edge_from_region == r) | (st.edge_to_region == r)] = 0.0


def _case_slots(st, r, a):
    empty = st.escrow_status != ESCROW_IN_TRANSIT
    st.escrow_status[empty] = ESCROW_IN_TRANSIT
    st.escrow_dest_region[empty], st.escrow_eta_week[empty], st.escrow_good_id[empty] = a, int(st.current_week) + 5, 47
    st.escrow_path_edges[empty, 0], st.escrow_path_len[empty] = 0, 1


@pytest.mark.parametrize("case,why", [(None, ""), (_case_funds, "FUNDS"), (_case_window, "WINDOW"), (_case_capacity, "CAPACITY"),
                                      (_case_route, "NO_ROUTE"), (_case_slots, "SLOTS")])
def test_every_hindrance_alone_stops_the_order_and_is_named(founded, case, why):
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    _spare(st, stores[0], 1000.0)
    if case is not None:
        case(st, r, stores[0])
    lines = [x for x in T.order_ahead(st) if x["good"] == "goods.water_ice"]
    assert [x["why"] for x in lines] == [why]
    assert (float(st.region_reorder_req[r, SP]) > 0.0) == (why == "")


def test_a_small_part_waits_while_the_cargo_table_is_nearly_full(founded):
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    _spare(st, stores[0], 200.0)  # more than the least part, less than a whole load
    assert _ice(T.order_ahead(copy.deepcopy(core).state))["asked"] == pytest.approx(200.0)
    st.m5b_frontier[T.KEY]["free_slot_share"] = 1.0
    assert _ice(T.order_ahead(st))["why"] == "SLOTS"


def test_only_the_founder_orders_ahead(founded):
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    _spare(st, stores[0], 200.0)
    st.m5b_frontier["sites"][BODY]["start"]["owner_uid"] += 1
    st.region_reorder_req[r, SP] = 2500.0  # what the ordinary reorder asks for
    lines = T.order_ahead(st)
    assert [x["why"] for x in lines] == ["NO_PERMIT"]
    assert float(st.region_reorder_req[r, SP]) == 0.0  # and the ordinary smallest-load rule still judges it


def test_nothing_is_ordered_that_the_store_could_not_take(founded):
    """On a leg of 841 weeks the pipeline should hold more than the store does. While no start of the facilities can be worked
    out from cargo really in flight, nothing will be used, and only what fits is ordered."""
    core = copy.deepcopy(founded)
    st, r, stores = _only_ice(core)
    leg = np.flatnonzero((st.edge_from_region == r) | (st.edge_to_region == r))
    st.edge_transit_weeks[leg] = 841
    st.edge_capacity_max[:] = 9000.0
    cap = float(st.region_stockpile_max[r, SP])
    st.region_stockpile[r, SP] = 0.2 * cap
    _spare(st, stores[0], 5000.0)
    line = _ice(T.order_ahead(st))
    assert line["missing"] > 0.9 * cap and line["asked"] == pytest.approx(0.8 * cap)
    # with ice there the start could be worked out and the room it makes counted; without parts for the modules it cannot
    st.region_stockpile[:, S.GID_MODULES - STOCKPILE_OFFSET] = 0.0
    st.region_stockpile[r, SP] = 0.97 * cap  # less room than the least part of a load
    st.region_reorder_req[:] = 0.0
    line = _ice(T.order_ahead(st))
    assert line["why"] == "STORE_FULL" and line["asked"] == 0.0 and float(st.region_reorder_req[r, SP]) == 0.0


def test_pre_stock_leaves_before_the_first_facility_runs_and_none_of_it_is_thrown_away(tmp_path):
    rows = {m: cmp.run(BODY, "BRZ", 1000, m, 1500, design=True, factor=FACTOR) for m in ("control", "A", "B")}
    assert len({x["start_hash"] for x in rows.values()}) == 1
    assert all(x["n_errors"] == 0 and x["reopened"] is True and x["cargo"]["lost"] == 0 for x in rows.values()), rows
    dry = {m: x["missing"].get("life_support_plant:water_ice", {"weeks": 0})["weeks"] for m, x in rows.items()}
    assert dry["control"] == dry["B"] == 38 and dry["A"] == 0
    assert rows["A"]["cargo"]["overflow"] == 0.0
    # B never speaks for a base nobody is sent to: the same game to the last bit
    assert rows["B"]["plain_hash"] == rows["control"]["hash"] != rows["A"]["plain_hash"]
    ids = [x["id"] for x in rows["A"]["cargo_list"]]
    assert len(ids) == len(set(ids))


# ------------------------------------------------------------------------------------------------ when cargo really lands
def test_the_landing_week_is_the_last_leg_not_the_current_one(founded):
    core = copy.deepcopy(founded)
    core.step_week()
    st = core.state
    mine = _flying(st)
    assert mine
    told = {x.slot: x for x in T.landings(st, int(st.current_week)) if x.dest == F.site_region(st, BODY)}
    ids = {int(st.escrow_cargo_id[i]): told[i] for i in mine}
    assert all(told[i].week > int(st.escrow_eta_week[i]) + 100 and told[i].latest >= told[i].week for i in mine)
    seen, book = {}, Receipts(st)  # by its own id: the row may hold the next cargo by the end of the same week
    for _ in range(400):
        with book:
            core.step_week()
        seen.update({x.id: x.week for x in book.week if x.id in ids and x.status == DELIVERED})
        if set(ids) <= set(seen):
            break
    assert not book.errors and set(seen) == set(ids)
    # later cargo may push it to the next free week of the same window, never earlier than a missed window allows
    assert all(ids[c].week <= seen[c] <= ids[c].latest for c in ids), {c: (ids[c], seen[c]) for c in ids}


def test_a_closed_leg_loses_the_cargo_and_a_missed_window_makes_it_wait(founded):
    core = copy.deepcopy(founded)
    core.step_week()
    st, r = core.state, F.site_region(core.state, BODY)
    week = int(st.current_week)
    last = int(st.escrow_path_edges[_flying(st)[0]][int(st.escrow_path_len[_flying(st)[0]]) - 1])
    now = min(x.week for x in T.landings(st, week) if x.dest == r)
    late = copy.deepcopy(core).state
    late.edge_synodic_weeks[last], late.edge_window_offset[last] = 200, week + 100
    assert min(x.week for x in T.landings(late, week) if x.dest == r) > now
    st.edge_capacity_max[last] = 0.0
    assert {x.week for x in T.landings(st, week) if x.dest == r} == {-1}
    from game.economy.escrow import stage1_clear_escrows

    before, me, lost = st.total_system_money(), int(core.player_country_id), 0
    for _ in range(3):  # the rule itself: the cargo is lost at the hub and its price goes back to the buyer once
        cash, was = float(st.country_treasury[me]), st.escrow_status.copy()
        stage1_clear_escrows(st)
        done = np.flatnonzero((was == ESCROW_IN_TRANSIT) & (st.escrow_status != ESCROW_IN_TRANSIT))
        owed = sum(float(st.escrow_amount_money[i]) for i in done
                   if int((st.escrow_buyer_entity_id if int(st.escrow_status[i]) == ESCROW_LOST else st.escrow_seller_entity_id)[i]) & 0xFFFFFFFF == me)
        lost += sum(int(st.escrow_dest_region[i]) == r and int(st.escrow_status[i]) == ESCROW_LOST for i in done)
        assert float(st.country_treasury[me]) == pytest.approx(cash + owed, rel=1e-12)
        st.current_week += 1
    assert lost > 0
    assert st.total_system_money() == pytest.approx(before, abs=1e-3)


# ------------------------------------------------------------------------------------------------ B: week by week
def _weeks(n, people=0, fuel_use=0.0, stock=(0, 0, 0, 0), come=None, o2=0.0, make=0.0, food_keep=0.0):
    use, arrive, short = np.zeros((4, n)), np.zeros((4, n)), np.zeros((5, n), dtype=np.int8)
    use[1] = fuel_use
    for k, w, q in come or ():
        arrive[k, w] += q
    T._live_through(np.full(n, people, dtype=np.int64), use, arrive, np.array(stock, dtype=float), np.full(4, 1e4), o2, o2, 4e4, 4e4,
                    make, food_keep, 0.02, 1.0, 1e-6, short)
    return short


def test_a_later_delivery_does_not_hide_an_earlier_empty_week():
    s = _weeks(60, people=10, fuel_use=1.0, stock=(100, 20, 0, 0), come=[(1, 40, 500.0)], o2=1e4)
    assert np.flatnonzero(s[3]).tolist() == list(range(20, 40))  # food, fuel, modules, ice -> item 3 is the fuel
    on_time = _weeks(60, people=10, fuel_use=1.0, stock=(100, 20, 0, 0), come=[(1, 20, 500.0)], o2=1e4)
    assert not on_time.any()


def test_air_lasts_as_long_as_the_tank_and_food_keeps_its_reserve():
    s = _weeks(30, people=10, stock=(4, 0, 0, 0), o2=100.0, food_keep=2.0)
    assert np.flatnonzero(s[0]).tolist() == list(range(10, 30)) and np.flatnonzero(s[2]).tolist() == list(range(10, 30))
    assert not _weeks(30, people=0, stock=(0, 0, 0, 0), fuel_use=1.0).any()  # nobody there: nobody goes without


def _ask(core, count=25):
    st = core.state
    home = S._owner_earth_regions(st, int(core.player_country_id))[0]
    cmd = FrontierCommand(country_id=int(core.player_country_id), action="dispatch", body_id=BODY, region_id=home, profession=PROF_ENGINEER,
                          count=count, request_id=f"r{int(st.current_week)}")
    core.enqueue_commands([cmd])
    core.apply_pending_commands()
    return next((c for _x, c in core.last_command_rejections), "OK"), cmd


def _old_rule(core, count=25):
    with F.site_view(core.state, BODY):
        return not S.support_failures(S.support_gates(core.state, count))


def _sees(core, extra=25):
    st = core.state
    with F.site_view(st, BODY):
        return T.coverage(st, extra, S._owner_earth_regions(st, int(core.player_country_id))[0])


def test_the_game_refuses_a_crew_the_present_rule_would_send(built):
    core = copy.deepcopy(built)
    st, r = core.state, F.site_region(core.state, BODY)
    assert _old_rule(core) and _sees(core).ok and _ask(copy.deepcopy(core))[0] == "OK"
    fuel = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
    st.region_stockpile[r, fuel - STOCKPILE_OFFSET] = 20.0  # there is fuel (the present rule asks no more), not enough for the trip
    for i in _flying(st, fuel):
        st.escrow_dest_region[i] = _stores(st)[0]
    seen = _sees(core)
    assert _old_rule(core) and not seen.ok and [x.key for x in seen.items if x.first_short >= 0] == ["fuel"]
    h = core.get_state_hash()
    code, cmd = _ask(core)
    assert code == "M5B_COVERAGE" and core.get_state_hash() == h
    text = F.check(st, int(core.player_country_id), int(core.player_country_id), cmd)[1]
    assert text and "원자로 연료" in text[0] and F.reason_text("M5B_COVERAGE", BODY) != "M5B_COVERAGE"
    off = copy.deepcopy(core)
    off.state.m5b_frontier[T.KEY]["mode"] = "A"
    assert _ask(off)[0] == "OK"  # the 26-week rule alone sends them


def test_supplies_lost_after_the_order_stop_the_crew_at_the_hub_and_it_may_turn_back(built):
    core = copy.deepcopy(built)
    st, r = core.state, F.site_region(core.state, BODY)
    assert _ask(core)[0] == "OK"
    for _ in range(60):
        core.step_week()
        v = st.m5b_frontier["sites"][BODY]["voyages"][0]
        if v["status"] == S.EN_ROUTE:
            break
    assert v["status"] == S.EN_ROUTE and int(v["leg"]) == 0  # on the way to the hub
    fuel = GOOD_ID_BY_CODE["goods.nuclear_fuel"]
    st.region_stockpile[r, fuel - STOCKPILE_OFFSET] = 20.0
    for i in _flying(st, fuel):
        st.escrow_dest_region[i] = _stores(st)[0]
    # nothing may be sent after it: a treasury without money buys nothing
    st.country_loss_account[0] += st.country_treasury[int(core.player_country_id)]
    st.country_treasury[int(core.player_country_id)] = 0.0
    core.step_week()
    assert v["status"] == S.WAITING and v["wait"] == "COVERAGE"
    core.enqueue_commands([FrontierCommand(country_id=int(core.player_country_id), action="cancel", body_id=BODY, voyage_id=int(v["id"]))])
    core.step_week()
    assert v["status"] == S.CANCELLED and st.m5b_frontier["sites"][BODY]["voyages"][-1]["kind"] == S.RETURN


def test_going_home_is_never_asked_about_supplies(built, tmp_path):
    core = _play(copy.deepcopy(built), lambda st: S.residents(st, F.site_region(st, BODY)) >= 25, crew=True)
    st, r, me = core.state, F.site_region(core.state, BODY), int(core.player_country_id)
    st.region_stockpile[r, GOOD_ID_BY_CODE["goods.nuclear_fuel"] - STOCKPILE_OFFSET] = 0.0  # the tanks keep them alive until the window opens
    assert not _sees(core, 0).ok
    cmd = FrontierCommand(country_id=me, action="withdraw", body_id=BODY, region_id=S._owner_earth_regions(st, me)[0],
                          profession=PROF_ENGINEER, count=1, request_id="home")
    assert F.check(st, me, me, cmd)[0] == "OK"
    core.enqueue_commands([cmd])
    for _ in range(120):
        core.step_week()
        v = st.m5b_frontier["sites"][BODY]["voyages"][-1]
        if v["status"] == S.EN_ROUTE:
            break
    assert v["kind"] == S.RETURN and v["status"] == S.EN_ROUTE, v


# ------------------------------------------------------------------------------------------------ saves
def test_a_save_with_paid_cargo_in_flight_goes_on_alike_and_opens_only_in_the_same_experiment(founded, tmp_path):
    core = copy.deepcopy(founded)
    for _ in range(12):
        core.step_week()
    assert _flying(core.state)
    path = save_simulation(core, tmp_path / "x.sav")
    again = load_simulation(path, experiment=context_of(core))
    assert again.get_state_hash() == core.get_state_hash() and again.state.m5b_frontier[T.KEY] == core.state.m5b_frontier[T.KEY]
    for _ in range(200):  # over the landing of the first cargo: the same payments, the same receipts
        core.step_week()
        again.step_week()
    assert again.get_state_hash() == core.get_state_hash() and int(again.state.escrow_next_cargo_id) == int(core.state.escrow_next_cargo_id)
    for other in (None, "A"):
        with pytest.raises(SaveLoadError):
            load_simulation(path, experiment=context_of(_start(tmp_path, other)))
    bad = copy.deepcopy(core.state)
    bad.m5b_frontier[T.KEY]["part_share"] = 2.0
    assert F.errors(bad)
