"""ETS-M5B-PAID-PRESTOCK-R2 (tools/m5b_cargo_receipts.py): what really happened to a cargo, told by its own id.

R1's tools looked at the cargo table after the week was over. A row is used again in the very week its cargo ends, so a lost cargo
whose row already held the next one was written down as landed (found by the independent Windows review: food 1000 lost, row
reused, reported as landed). Every case here is played by the real weekly step of the 2035 game; a test only puts a cargo on its
way, sets how much room the store has, or closes a leg."""

import copy

import numpy as np
import pytest

import game.core.engine as engine
from game.core.constants import ESCROW_EMPTY, ESCROW_IN_TRANSIT, ESCROW_LOST, GOOD_ID_BY_CODE, OWNER_COUNTRY, STOCKPILE_OFFSET
from game.core.persistence import load_simulation, save_simulation
from game.economy.escrow import dispatch_escrow_cargo
from tools import m5b_solid_worlds_flow as flow, m5b_supply_compare as cmp
from tools.m5b_cargo_receipts import DELIVERED, LOST, Receipts, totals

ICE, FOOD = GOOD_ID_BY_CODE["goods.water_ice"], GOOD_ID_BY_CODE["goods.packaged_food"]
SP = ICE - STOCKPILE_OFFSET
PRICE = 5000.0


@pytest.fixture(scope="module")
def game():
    """The plain game after 45 weeks: every row of the cargo table has been used at least once, as in any longer game."""
    core = engine.SimulationCore.load_scenario(flow.SCENARIO, seed=1000)
    for _ in range(45):
        core.step_week()
    assert not np.any(core.state.escrow_status == ESCROW_EMPTY)
    return core


def _leg(st):
    """A leg from Earth to a base whose own facilities use ice every week (so the week's use must not hide what came in)."""
    for e in range(int(st.edge_from_region.shape[0])):
        a, b = int(st.edge_from_region[e]), int(st.edge_to_region[e])
        if st.region_has_atmosphere[a] and not st.region_has_atmosphere[b] and st.edge_capacity_max[e] > 0 \
                and float(st.region_stockpile_max[b, SP]) > 1000.0:
            use = sum(float(st.bldg_submitted_in_qty[x, k]) for x in np.flatnonzero(st.bldg_region_id == b)
                      for k in range(st.bldg_in_good_ids.shape[1]) if int(st.bldg_in_good_ids[x, k]) == ICE)
            if use > 1.0:
                return e, a, b
    raise AssertionError("no such base in the scenario")


def _nothing_else_ends(st, r):
    """Keeps other cargo from landing at ``r`` in the week under test."""
    st.escrow_eta_week[(st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r)] += 500


def _send(st, qty, room=None, good=ICE, buyer=None):
    e, a, b = _leg(st)
    _nothing_else_ends(st, b)
    k = good - STOCKPILE_OFFSET
    if room is not None:
        st.region_stockpile[b, k] = float(st.region_stockpile_max[b, k]) - room
    buyer = int(st.region_owner_country_id[b]) if buyer is None else buyer
    seller = next(c for c in range(int(st.country_id.shape[0])) if c != buyer)
    cid = int(st.escrow_next_cargo_id)
    st.country_treasury[buyer] -= PRICE  # paid when it left, as every cargo of the game
    slot = dispatch_escrow_cargo(st, e, a, b, (OWNER_COUNTRY << 56) | buyer, (OWNER_COUNTRY << 56) | seller, PRICE, good, qty,
                                 int(st.current_week), [e])
    assert slot >= 0
    return cid, slot, e, b, buyer, seller


def _seen_at_the_end_of_the_week(st, cid):
    """What R1's tool concluded: a row that no longer holds the id, or is not marked lost, means landed."""
    i = np.flatnonzero(st.escrow_cargo_id == cid)
    return LOST if i.size and int(st.escrow_status[i[0]]) == ESCROW_LOST else DELIVERED


@pytest.mark.parametrize("room, accepted, overflow", [(100.0, 100.0, 0.0), (500.0, 100.0, 0.0), (20.0, 20.0, 80.0), (0.0, 0.0, 100.0)])
def test_what_the_store_takes_in_is_measured_before_the_week_uses_it(game, room, accepted, overflow):
    core = copy.deepcopy(game)
    st = core.state
    cid, slot, _e, r, _buyer, _seller = _send(st, 100.0, room)
    before = float(st.region_stockpile[r, SP])
    with Receipts(st) as rec:
        core.step_week()
    x = rec.ended[cid]
    assert (x.status, x.slot, x.nominal, x.lost, x.refund, x.paid_out) == (DELIVERED, slot, 100.0, 0.0, 0.0, PRICE)
    assert (x.accepted, x.overflow) == pytest.approx((accepted, overflow), abs=1e-9)
    assert rec.errors == []
    # the end of the week shows something else: the base's own facilities have used ice since
    assert float(st.region_stockpile[r, SP]) < before + accepted - 1.0
    t = totals([x])
    assert (t["landed"], t["positive"], t["landed_full_store"], t["lost"]) == (1, int(accepted > 0), int(accepted == 0), 0)


def test_two_cargoes_of_one_week_share_the_room_that_is_left(game):
    core = copy.deepcopy(game)
    st = core.state
    a = _send(st, 100.0, 120.0)[0]
    e, o, r = _leg(st)
    b = int(st.escrow_next_cargo_id)
    assert dispatch_escrow_cargo(st, e, o, r, OWNER_COUNTRY << 56, OWNER_COUNTRY << 56, 0.0, ICE, 100.0, int(st.current_week), [e]) >= 0
    with Receipts(st) as rec:
        core.step_week()
    got = [rec.ended[x] for x in (a, b)]
    assert sorted(round(x.accepted, 6) for x in got) == [20.0, 100.0] and sum(x.overflow for x in got) == pytest.approx(80.0)
    assert min(got, key=lambda x: x.slot).accepted == pytest.approx(100.0)  # the stage goes row by row
    assert rec.errors == []


def test_a_lost_cargo_whose_row_is_used_again_the_same_week_is_not_a_landed_one(game):
    """The case the Windows review found: food 1000 lost, its row taken by the next cargo in the same week."""
    core = copy.deepcopy(game)
    st = core.state
    cid, slot, e, r, buyer, _seller = _send(st, 1000.0, good=FOOD)
    st.edge_capacity_max[e] = 0.0
    cash, food = float(st.country_treasury[buyer]), float(st.region_stockpile[r, FOOD - STOCKPILE_OFFSET])
    seen = {}
    real = engine.stage1_clear_escrows

    def look(state):  # right after stage 1, before anything else of the week moves money or goods
        flags = real(state)
        seen.update(cash=float(state.country_treasury[buyer]), food=float(state.region_stockpile[r, FOOD - STOCKPILE_OFFSET]))
        return flags

    engine.stage1_clear_escrows = look
    try:
        with Receipts(st) as rec:
            core.step_week()
    finally:
        engine.stage1_clear_escrows = real
    assert int(st.escrow_cargo_id[slot]) > cid and int(st.escrow_status[slot]) == ESCROW_IN_TRANSIT  # the row holds the next cargo
    assert _seen_at_the_end_of_the_week(st, cid) == DELIVERED  # wrong: that is what R1 wrote down
    x = rec.ended[cid]
    assert (x.status, x.accepted, x.overflow, x.lost, x.paid_out, x.refund) == (LOST, 0.0, 0.0, 1000.0, 0.0, PRICE)
    assert seen["food"] == food
    owed = sum(y.refund for y in rec.week if y.id != cid and y.status == LOST) + sum(y.paid_out for y in rec.week)
    assert PRICE <= seen["cash"] - cash <= PRICE + owed + 1e-6  # the price came back, once
    for _ in range(30):  # and never again
        with rec:
            core.step_week()
    assert rec.ended[cid] is x and rec.errors == []


def test_writing_down_changes_nothing(game):
    plain, watched = copy.deepcopy(game), copy.deepcopy(game)
    rec = Receipts(watched.state)
    other = Receipts(plain.state)  # open at the same time, on another game: it must not see this one
    for _ in range(60):
        plain.step_week()
        with rec:
            watched.step_week()
        assert plain.get_state_hash() == watched.get_state_hash()
    assert engine.stage1_clear_escrows.__name__ == "stage1_clear_escrows"
    assert rec.errors == [] and len(rec.ended) > 500 and other.ended == {}
    t = totals(rec.ended.values())
    assert t["nominal"] == pytest.approx(t["accepted"] + t["overflow"] + t["lost_qty"], rel=1e-9)
    assert t["ended"] == t["positive"] + t["landed_full_store"] + t["lost"]


def test_an_id_that_ends_twice_and_goods_out_of_nowhere_are_errors(game):
    core = copy.deepcopy(game)
    st = core.state
    cid, slot, *_ = _send(st, 100.0, 500.0)
    keep = {n: getattr(st, n)[slot].copy() for n in vars(st) if n.startswith("escrow_") and isinstance(getattr(st, n), np.ndarray)
            and getattr(st, n).shape[0] == st.escrow_status.shape[0]}
    rec = Receipts(st)
    with rec:
        core.step_week()
    assert rec.errors == []
    for n, v in keep.items():  # the same cargo put back by force
        getattr(st, n)[slot] = v
    with rec:
        core.step_week()
    assert any(f"cargo {cid} ended twice" in e for e in rec.errors)

    core = copy.deepcopy(game)
    st, r = core.state, _leg(core.state)[2]
    real = engine.stage1_clear_escrows

    def gift(state):
        flags = real(state)
        state.region_stockpile[r, SP] += 7.0
        return flags

    engine.stage1_clear_escrows = gift
    try:
        with Receipts(st) as rec:
            core.step_week()
    finally:
        engine.stage1_clear_escrows = real
    assert any("stores" in e for e in rec.errors)


def test_a_reopened_game_ends_the_same_cargo_each_once(game, tmp_path):
    core = copy.deepcopy(game)
    with Receipts(core.state) as rec:
        for _ in range(3):
            core.step_week()
        path, week = save_simulation(core, tmp_path / "a.sav"), int(core.state.current_week)
        flying = {int(i) for i in core.state.escrow_cargo_id[core.state.escrow_status == ESCROW_IN_TRANSIT]}
        again = load_simulation(path)
        with Receipts(again.state) as rec2:
            for _ in range(80):
                core.step_week()
                again.step_week()
    assert again.get_state_hash() == core.get_state_hash() and rec.errors == rec2.errors == []
    assert rec2.ended == {k: x for k, x in rec.ended.items() if x.week >= week}
    assert len(flying & set(rec2.ended)) > 10  # cargo that was in flight in the save is among them


def test_the_two_tools_tell_a_lost_first_cargo_from_a_first_delivery(tmp_path):
    """Umbriel for Brazil with short trips: the leg is closed while the first cargo flies, later opened again."""
    core = engine.SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_frontier=str(flow.compressed(8 / 37, tmp_path)))
    st = core.state
    core.set_player_country(int(st.country_code_to_idx["BRZ"]))
    watch = flow.Watch(core, "umbriel")
    book, closed, cap = cmp.Book(core, "umbriel", watch.receipts), None, 0.0
    player = cmp.Player("umbriel", 60, True)
    while int(st.current_week) < 900 and "first_delivery" not in watch.seen:
        r = flow._site(st, "umbriel")
        if closed is None and book.cargo:
            i = next(iter(book.cargo.values()))["slot"]
            closed = int(st.escrow_path_edges[i][int(st.escrow_path_len[i]) - 1])
            cap = float(st.edge_capacity_max[closed])
            st.edge_capacity_max[closed] = 0.0
        if closed is not None and st.edge_capacity_max[closed] == 0.0 and not any(x["status"] == cmp.FLYING for x in book.cargo.values()):
            assert "first_delivery" not in watch.seen and watch.delivered() == {} and float(st.region_stockpile[r].max()) == 0.0
            lost = list(book.cargo.values())
            assert lost and all(x["lost"] and x["landed"] is None and x["accepted"] == 0.0 and x["refund"] == x["paid"] for x in lost)
            st.edge_capacity_max[closed] = cap
        core.enqueue_commands(player.orders(core))
        watch.before(st)
        book.before(st)
        core.step_week()
        watch.after(core, True)
        book.after(core)
    came = [x for x in book.cargo.values() if x["landed"] is not None]
    assert any(x["lost"] for x in book.cargo.values()) and came
    assert watch.seen["first_delivery"] == min(x["landed"] for x in came if x["accepted"] > 0.0)
    assert book.errs == [] and [e for e in watch.errs if "수송량" not in e] == []


def test_every_world_at_once_reopened_ends_the_same_cargo():
    """35 bases in one game (short trips, no crew yet), saved while cargo is on its way and played on to the end twice."""
    x = cmp.together("USA", 1000, "A", 420, False, 8 / 37, 60, 0.25, 0.2, save_at=300)
    assert x["reopened"] is True and x["reopened_same_cargo"] is True and x["n_errors"] == 0, x["errors"]
    c = x["base_cargo"]
    assert c["positive"] > 100 and c["lost"] == 0 and c["landed"] == c["positive"] + c["landed_full_store"]
    assert c["nominal"] == pytest.approx(c["accepted"] + c["overflow"], rel=1e-9)


def test_the_slot_diagnosis_reads_only(tmp_path):
    from tools import m5b_cargo_slots as slots

    x = slots.play(1000, 4, 60, ai=False)
    core = engine.SimulationCore.load_scenario(flow.SCENARIO, seed=1000)
    core.set_player_country(4)
    for _ in range(60):
        core.step_week()
    assert x["hash"] == core.get_state_hash() and x["errors"] == [] and x["accounted"] is True
    # a longer table whose new rows count as used: week after week the very same game while the old rows are enough
    longer = copy.deepcopy(core)
    slots.longer(longer.state, 4096)
    a, b, n = core.state, longer.state, int(core.state.escrow_status.shape[0])
    for _ in range(80):
        core.step_week()
        longer.step_week()
        assert np.count_nonzero(a.escrow_status == ESCROW_IN_TRANSIT) < n
    for k, v in vars(a).items():
        if isinstance(v, np.ndarray):
            w = getattr(b, k)
            assert np.array_equal(v, w[:n] if k in slots._columns(a) else w, equal_nan=v.dtype.kind == "f"), k
