"""ETS-M5B-P1-INBOUND-AWARE-COMPARISON-R1 and R2 (game/economy/inbound.py): an experiment, OFF by default.

The week looked at is a real one of the normal 2035 game (seed 777, India not led by the AI): Mars has 264.071 modules in a store of
600 and 593.981 on the way, and today's rule sends another 8.017. Where a test changes a store or a cargo it does so in its own copy."""

import copy
import random

import numpy as np
import pytest

import game.core.engine as engine
from game.core.constants import ESCROW_IN_TRANSIT, GOOD_ID_BY_CODE, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import inbound as I, market
from game.space import frontier as F, supply_trial as T
from tools import m5b_supply_compare as cmp
from tools.m5b_cargo_receipts import Receipts

MODULES = GOOD_ID_BY_CODE["goods.spacecraft_modules"]
SP = MODULES - STOCKPILE_OFFSET


def _start(mode="off", seed=777, player=3, **kw):
    core = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=seed, m5b_frontier=True, m5b_supply_trial=mode, **kw)
    core.set_player_country(player)
    return core


def _week(core):
    core.enqueue_commands(cmp.others(core))
    core.step_week()


def _mode(core, mode):
    c = copy.deepcopy(core)
    c.state.m5b_frontier.pop(T.KEY, None)
    if mode != "off":
        c.state.m5b_frontier[T.KEY] = T.setting(mode)
    return c


def _to(st, r, good=MODULES):
    return np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r) & (st.escrow_good_id == good))


@pytest.fixture(scope="module")
def before():
    """The game just before the week in question."""
    core = _start()
    while int(core.state.current_week) < 96:
        _week(core)
    return core


def _market_stage(core, monkeypatch):
    """Play one week; returns (store of Mars modules, on the way before, sent now) as the market stage saw and left them."""
    seen, real = {}, engine.stage4_clear_markets_and_trade

    def around(st, *a, **k):
        r, last = st.region_code_to_idx["mars_arcadia"], int(st.escrow_next_cargo_id)
        seen["way"] = float(st.escrow_qty[_to(st, r)].sum())
        real(st, *a, **k)
        now = _to(st, r)
        seen["sent"] = sorted(float(q) for q in st.escrow_qty[now[st.escrow_cargo_id[now] >= last]])
        seen["store"] = float(st.region_stockpile[r, SP])

    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", around)
    _week(core)
    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", real)
    return seen


# ------------------------------------------------------------------------------------------------ the case that was reported
def test_todays_rule_sends_more_to_a_store_that_is_already_filled_on_paper(before, monkeypatch):
    x = _market_stage(_mode(before, "off"), monkeypatch)
    assert x["store"] == pytest.approx(264.071, abs=1e-3) and x["way"] == pytest.approx(593.981, abs=1e-3)
    assert x["sent"] == pytest.approx([8.017], abs=1e-3)
    assert x["store"] + x["way"] > 600.0  # 601.998 on the way once it has left


def test_p1_sends_nothing_there_because_the_use_until_the_landing_does_not_free_enough(before, monkeypatch):
    core = _mode(before, "P1")
    st, r = core.state, core.state.region_code_to_idx["mars_arcadia"]
    x = _market_stage(core, monkeypatch)
    # by hand: what is there, less three a week until the first week the load can land, with everything on its way landed by then
    land = I.landing_weeks(st)
    rows = _to(st, r)
    util, other, made, site, left = I.weekly_use(st)
    assert util[r, SP] + other[r, SP] == pytest.approx(3.0) and made[r, SP] == left[r, SP] == 0.0
    simple = 600.0 - (x["store"] + x["way"])  # stock and cargo added up, use ignored: nothing may be sent
    assert simple < 0.0
    last = max(int(w) for w in land[rows])
    assert last - 96 < 30 and simple + 3.0 * (last - 96) < 0.0  # what is used until everything has landed does not make up for it
    assert x["sent"] == []


# ------------------------------------------------------------------------------------------------ the forecast itself
def _slow(lands, week, cargo, stock, cap, util, other, made, site, left, extra=0.0):
    """The tick, spelled out: returns (highest level after a landing from ``lands`` on, thrown away)."""
    top, over = 0.0, 0.0
    for t in range(week, max([lands] + [w for w, _q in cargo]) + 1):
        if t > week:
            got = sum(q for w, q in cargo if w == t) + (extra if t == lands else 0.0)
            over += max(0.0, stock + got - cap)
            stock = min(cap, stock + got)
            if t >= lands:
                top = max(top, stock)
            stock -= min(stock, util)
            stock = max(min(stock, 0.2 * cap), stock - other)
        if t < max([lands] + [w for w, _q in cargo]):  # what is made after the last landing meets no cargo any more
            over += max(0.0, stock + made - cap)
        stock = min(cap, stock + made)
        take = min(stock, site, left)
        stock, left = stock - take, left - take
    return top, over


def _ask(lands, week, cargo, stock, cap, use):
    land, qty = np.array([w for w, _q in cargo] + [0], dtype=np.int64), np.array([q for _w, q in cargo] + [0.0])
    first, after = np.full((2, 3), -1, dtype=np.int64), np.full(land.size, -1, dtype=np.int64)
    for row in range(len(cargo)):  # as the market does it: one at a time, in any order of landing
        I.put_in_order(first, after, land, 1, 2, row)
    assert (np.delete(first.ravel(), 5) == -1).all()
    return I.room_when_landing(lands, week, first[1, 2], after, land, qty, stock, cap, *use)


def test_the_room_is_what_the_weekly_steps_leave():
    rng = random.Random(1)
    full = gap = exact = 0
    for _ in range(4000):
        week, cap = rng.randrange(0, 5000), rng.choice((50.0, 600.0, 1200.0))
        lands = week + rng.randrange(1, 60)
        cargo = [(week + rng.randrange(1, 90), rng.uniform(0.0, cap / 2)) for _ in range(rng.randrange(0, 7))]
        stock = rng.choice((0.0, cap, rng.uniform(0.0, cap)))
        use = [rng.choice((0.0, rng.uniform(0.0, cap / 20))) for _ in range(4)] + [rng.choice((0.0, rng.uniform(0.0, cap)))]
        room = _ask(lands, week, cargo, stock, cap, use)
        top, over = _slow(lands, week, cargo, stock, cap, *use)
        gap += room > cap - top + 1.0  # the load is used up in a gap before a later cargo
        # a load of that size pushes nothing out, its own or anybody's
        assert _slow(lands, week, cargo, stock, cap, *use, extra=room)[1] == pytest.approx(over, abs=1e-6)
        # and it is all that fits: of a little more, something is thrown away
        exact += _slow(lands, week, cargo, stock, cap, *use, extra=room + 0.01)[1] > over + 1e-4
        full += room < 1e-9
    assert 100 < full < 3900 and gap > 200 and exact == 4000, (full, gap, exact)  # every case was really asked for


def test_a_store_that_runs_dry_before_a_later_cargo_has_room_for_that_gap():
    """Found base by base (Psyche, water ice, a closed window of 44 weeks): the cargo of the next window fills the store again, and the
    first version of this experiment therefore refused the load that would have carried the people through until then."""
    use = (40.0, 0.0, 0.0, 0.0, 0.0)
    later = [(1956, 1000.0), (1957, 1500.0)]
    # 850 left at the landing in W1912 last 21 weeks; the 23 weeks after them need 40 each
    room = _ask(1912, 1910, later, 930.0, 2500.0, use)
    top, over = _slow(1912, 1910, later, 930.0, 2500.0, *use)
    assert 2500.0 - top < 100.0 and 850.0 < room < 1000.0
    assert _slow(1912, 1910, later, 930.0, 2500.0, *use, extra=room)[1] == pytest.approx(over, abs=1e-6)


def test_use_before_the_landing_opens_a_store_that_is_full_today_and_a_later_cargo_keeps_it_shut():
    use = (3.0, 0.0, 0.0, 0.0, 0.0)
    assert _ask(110, 100, [], 600.0, 600.0, use) == pytest.approx(27.0)  # nine weeks of use between; today's rule: no room at all
    assert _ask(110, 100, [(130, 87.0)], 600.0, 600.0, use) == pytest.approx(0.0)
    assert _ask(110, 100, [(105, 200.0)], 264.0, 600.0, (0.0,) * 5) == pytest.approx(136.0)
    assert _ask(110, 100, [], 600.0, 600.0, (0.0, 0.0, 0.0, 50.0, 120.0)) == pytest.approx(120.0)  # a building site takes no more than it needs


def test_every_cargo_is_expected_when_it_really_lands_and_a_lost_one_is_not_counted(before):
    core = copy.deepcopy(before)
    _week(core)
    st = core.state
    land = I.landing_weeks(st)
    live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
    assert live.size > 100 and (land[live] > int(st.current_week)).all() and (np.delete(land, live) == -1).all()
    same = {x.slot: x.week for x in T.landings(st, int(st.current_week) + 1)}  # experiment A's own forecast
    assert all(same[int(i)] == int(land[i]) for i in live)
    short = {int(st.escrow_cargo_id[i]): int(land[i]) for i in live if land[i] <= int(st.current_week) + 40}
    with Receipts(st) as rec:
        for _ in range(46):
            core.step_week()
    # cargo sent later may take a place on a full leg first (existing rule): a few weeks, never a window
    assert len(short) > 100 and all(abs(rec.ended[k].week - w) <= 5 for k, w in short.items())
    # a second row under the same id, and a cargo whose leg is closed
    twin = copy.deepcopy(before).state
    a, b = np.flatnonzero(twin.escrow_status == ESCROW_IN_TRANSIT)[:2]
    twin.escrow_cargo_id[b] = twin.escrow_cargo_id[a]
    assert I.landing_weeks(twin)[a] > 0 and I.landing_weeks(twin)[b] == -1
    twin.edge_capacity_max[twin.escrow_path_edges[a, twin.escrow_path_len[a] - 1]] = 0.0
    assert I.landing_weeks(twin)[a] == -1


def test_a_cargo_that_queues_longer_than_the_weeks_looked_at_is_not_forgotten(before):
    st = copy.deepcopy(before).state
    r = st.region_code_to_idx["mars_arcadia"]
    i = int(_to(st, r)[0])
    st.escrow_qty[i] = 1e9  # larger than the leg ever carries
    st.escrow_current_hop[i], st.escrow_waiting_window[i] = 1, 1
    st.escrow_edge_id[i] = st.escrow_path_edges[i, 1]
    assert I.landing_weeks(st)[i] > int(st.current_week) + 500


def test_use_and_production_foreseen_are_those_of_the_real_week(before, monkeypatch):
    """Per region and good against what the market stage really took and the production stage really put into the stores."""
    core = _mode(before, "off")
    seen, market, make = {}, engine.stage4_clear_markets_and_trade, engine.stage5_finalize_production

    def stage4(st, *a, **k):
        seen["use"], old = I.weekly_use(st), st.tick_goods_consumed.copy()
        seen["had"] = st.region_stockpile[:, :10].copy()
        market(st, *a, **k)
        seen["took"] = st.tick_goods_consumed - old

    def stage5(st):
        cap, old = st.region_stockpile_max[:, :10], st.region_stockpile[:, :10].copy()
        made_before = st.tick_goods_produced.copy()
        make(st)
        seen["made"], seen["open"] = st.region_stockpile[:, :10] - old, st.region_stockpile[:, :10] < cap - 1e-6
        seen["all"] = (st.tick_goods_produced - made_before)[47:57]

    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", stage4)
    monkeypatch.setattr(engine, "stage5_finalize_production", stage5)
    _week(core)
    util, other, made = (x[:, :10] for x in seen["use"][:3])
    # last week's shortage of inputs stands in for this week's, which nobody knows yet: a plant short of some may be a few percent off
    assert made.sum() > 1000.0 and made[seen["open"]] == pytest.approx(seen["made"][seen["open"]], rel=0.1, abs=1.0)
    assert made.sum(axis=0) == pytest.approx(seen["all"], rel=0.03, abs=1.0)
    want = (util + other).sum(axis=0)
    assert (seen["took"][47:57] <= want * (1 + 1e-9) + 1e-6).all() and seen["took"][47:57].sum() > 0.9 * want.sum()


# ------------------------------------------------------------------------------------------------ R2: the week and the room agree
class Legs:
    """A small world of legs with the real cargo rule (economy.escrow) to try a forecast against."""

    def __init__(self, transit, synodic, cap, offset=None):
        self.transit, self.synodic = np.array(transit, dtype=np.int32), np.array(synodic, dtype=np.int32)
        self.offset = np.array(offset if offset is not None else [0] * len(transit), dtype=np.int32)
        self.cap, self.cargo = np.array(cap, dtype=np.float32), []

    def rule(self):
        return self.transit, self.synodic, self.offset, self.cap

    def send(self, qty, week, path, good=MODULES):
        self.cargo.append((qty, week, path, good))

    def lands(self, until=4000):
        """The weeks the cargo rule itself lands them, in table order."""
        n, h = len(self.cargo), I._stage1_advance_multihop_and_mark
        status, good = np.full(n, ESCROW_IN_TRANSIT, dtype=np.int8), np.array([g for *_x, g in self.cargo], dtype=np.int16)
        eta = np.array([w + max(1, int(self.transit[p[0]])) for _q, w, p, _g in self.cargo], dtype=np.int32)
        edge, qty = np.array([p[0] for _q, _w, p, _g in self.cargo], dtype=np.int32), np.array([q for q, *_x in self.cargo], dtype=np.float64)
        path = np.full((n, 6), -1, dtype=np.int32)
        for i, (_q, _w, p, _g) in enumerate(self.cargo):
            path[i, : len(p)] = p
        plen, hop, wait = np.array([len(p) for _q, _w, p, _g in self.cargo], dtype=np.int8), np.zeros(n, dtype=np.int8), np.zeros(n, dtype=np.int8)
        out, flags = [-1] * n, np.zeros(n, dtype=np.int8)
        for t in range(min(w for _q, w, _p, _g in self.cargo) + 1, until):
            used = np.zeros_like(self.cap)
            h(t, status, good, eta, edge, qty, path, plen, hop, wait, *self.rule(), used, flags)
            for i in np.flatnonzero((flags == 1) & (status == ESCROW_IN_TRANSIT)).tolist():
                out[i], status[i] = t, I.ESCROW_DELIVERED
            if (status != ESCROW_IN_TRANSIT).all():
                return out
        raise AssertionError("cargo never landed")


def _hops(path):
    return np.array(list(path) + [-1] * (6 - len(path)), dtype=np.int32)


def _nothing(legs):
    return np.zeros((2, 1, legs), dtype=np.float32)


def _fits(load, legs, booked, cargo, stock, cap, use, week=0, path=(0, 1), good=MODULES):
    land, qty = np.array([w for w, _q in cargo] + [0], dtype=np.int64), np.array([q for _w, q in cargo] + [0.0])
    first, after = np.full((1, 1), -1, dtype=np.int64), np.full(land.size, -1, dtype=np.int64)
    for row in range(len(cargo)):
        I.put_in_order(first, after, land, 0, 0, row)
    return I.load_that_fits(load, week, _hops(path), len(path), *legs.rule(), booked, good, first[0, 0], after, land, qty, stock, cap, *use)


def _taken(*weeks):
    """Two legs of 10; what others board on the second one in W1, W2, ..."""
    booked = np.zeros((2, len(weeks) + 1, 2), dtype=np.float32)
    booked[0, 1:, 1] = weeks
    return Legs([1, 1], [1, 1], [10.0, 10.0]), booked


def _lands(load, legs, booked, path=(0, 1), week=0, good=MODULES):
    return I.landing_of(load, good, week, _hops(path), len(path), *legs.rule(), booked)


def test_the_load_is_cut_until_the_week_it_lands_and_the_room_in_that_week_agree():
    """Found by the independent review of R1: 10 lands in W5 where 5 fit, 5 in W4 where 4 fit, 4 in W3 (3), 3 in W2 (2). R1 asked three
    times and sent 3: 2 went into the store and 1 was thrown away."""
    use = (1.0, 0.0, 0.0, 0.0, 0.0)  # a store of 10 with 9 in it, one used a week: W2 has room for 2, W5 for 5
    legs, booked = _taken(6.5, 5.5, 4.5)
    assert [_lands(q, legs, booked) for q in (10.0, 5.0, 4.0, 3.0, 2.0)] == [5, 4, 3, 2, 2]
    assert [_ask(w, 0, [], 9.0, 10.0, use) for w in (5, 4, 3, 2)] == pytest.approx([5.0, 4.0, 3.0, 2.0])
    assert _slow(2, 0, [], 9.0, 10.0, *use, extra=3.0)[1] == pytest.approx(1.0)  # what R1 did
    got = _fits(10.0, legs, booked, [], 9.0, 10.0, use)
    assert got == pytest.approx(2.0) and _slow(2, 0, [], 9.0, 10.0, *use, extra=got)[1] == pytest.approx(0.0, abs=1e-9)
    # the same staircase with forty steps: as many rounds as it takes
    n = 40
    legs, booked = _taken(*[1000.0 - (w + 2.5) for w in range(1, n)])
    legs.cap[:] = 1000.0
    assert _lands(1000.0, legs, booked) == n + 1
    assert _fits(1000.0, legs, booked, [], 999.0, 1000.0, use) == pytest.approx(2.0)


def test_the_edges_of_that_question():
    use, none = (1.0, 0.0, 0.0, 0.0, 0.0), (0.0,) * 5
    legs, booked = _taken()
    assert _fits(10.0, legs, booked, [], 0.0, 10.0, none) == pytest.approx(10.0)   # an empty store, nothing on the way: all of it
    assert _fits(10.0, legs, booked, [], 10.0, 10.0, none) == 0.0                  # a full one that nobody uses: nothing
    assert _fits(10.0, legs, booked, [], 10.0, 10.0, use) == pytest.approx(1.0)    # what is used until W2
    assert _fits(10.0, legs, booked, [(1, 4.0)], 0.0, 10.0, none) == pytest.approx(6.0)
    assert _fits(1e-7, legs, booked, [], 0.0, 10.0, none) == 0.0
    # a leg that is exactly full, exactly filled up, and a little more than that
    legs, booked = _taken(10.0, 6.0)
    assert [_lands(q, legs, booked) for q in (4.0, 4.0 + 5e-10, 4.001, 10.0)] == [3, 3, 4, 4]
    # the cut load finds a place in a week in which the store has no room at all: nothing is sent, not "what was asked last"
    legs, booked = _taken(7.5)
    assert [_lands(q, legs, booked) for q in (10.0, 2.0, 1.0)] == [3, 2, 2]
    assert _fits(10.0, legs, booked, [(2, 1.0)], 9.0, 10.0, use) == pytest.approx(1.0)  # 10 -> 2 in W3 -> 1 in W2
    assert _fits(10.0, legs, booked, [(2, 2.0)], 9.0, 10.0, use) == 0.0                 # 10 -> 1 in W3 -> nothing in W2


def test_whatever_is_answered_fits_in_the_week_it_really_lands():
    """Random queues, windows, stores and cargo: the answer is never too much, and all of the load when all of it fits."""
    rng, cut, whole, late = random.Random(2), 0, 0, 0
    for _ in range(4000):
        n, cap = rng.randrange(0, 25), rng.choice((50.0, 600.0))
        legs, booked = _taken(*[rng.choice((0.0, cap, rng.uniform(0.0, cap))) for _ in range(n)])
        legs.cap[:], legs.synodic[1], legs.offset[1], legs.transit[1] = cap, rng.choice((1, 2, 13, 26)), rng.randrange(26), rng.randrange(1, 30)
        cargo = [(rng.randrange(1, 70), rng.uniform(0.0, cap / 2)) for _ in range(rng.randrange(0, 6))]
        stock = rng.choice((0.0, cap, rng.uniform(0.0, cap)))
        use = [rng.choice((0.0, rng.uniform(0.0, cap / 10))) for _ in range(4)] + [rng.choice((0.0, rng.uniform(0.0, cap)))]
        load = rng.uniform(1.0, cap)
        got, at = _fits(load, legs, booked, cargo, stock, cap, use), _lands(load, legs, booked)
        over = lambda q: _slow(_lands(q, legs, booked), 0, cargo, stock, cap, *use, extra=q)[1] - _slow(_lands(q, legs, booked), 0, cargo, stock, cap, *use)[1]
        assert 0.0 <= got <= load
        if got > 0.0:
            assert over(got) == pytest.approx(0.0, abs=1e-6)
            late += _lands(got, legs, booked) < at
        if over(load) < 1e-9:
            assert got == pytest.approx(load)
            whole += 1
        cut += 0.0 < got < load - 1e-6
    assert cut > 500 and whole > 500 and late > 100, (cut, whole, late)


def test_loads_of_one_week_queue_behind_each_other_even_when_nothing_was_on_its_way():
    """Found by the independent review of R1: with no cargo in flight the list of places was one week wide, so the second load of 60 for
    a leg of 100 was expected in the week of the first."""
    legs, booked, path = Legs([1, 1], [1, 1], [200.0, 100.0]), _nothing(2), _hops((0, 1))
    seen = []
    for _ in range(3):
        at, booked, _full = I.send_off(60.0, MODULES, 0, path, 2, *legs.rule(), booked)
        legs.send(60.0, 0, (0, 1))
        seen.append(at)
    assert seen == [2, 3, 4] == legs.lands()
    # 40 more find their place beside the first; and a window far beyond the weeks known so far is waited for
    assert _lands(40.0, legs, booked) == 2 and _lands(40.001, legs, booked) == 5
    far = Legs([70, 9], [1, 26], [100.0, 100.0], [0, 5])
    far.send(60.0, 3, (0, 1))
    far.send(60.0, 3, (0, 1))
    one, booked, _full = I.send_off(60.0, MODULES, 3, path, 2, *far.rule(), _nothing(2))
    two, booked, _full = I.send_off(60.0, MODULES, 3, path, 2, *far.rule(), booked)
    assert [one, two] == far.lands() and one < two and booked.shape[1] > two - 3


def test_a_series_of_loads_lands_when_the_cargo_rule_says_from_any_width():
    """Up to three legs, windows, crowded capacity, dozens of loads in the first and later weeks; the rule itself is the judge."""
    rng, waited, grown = random.Random(3), 0, 0
    for _ in range(300):
        n = rng.randrange(2, 5)
        legs = Legs([rng.randrange(1, 40) for _ in range(n)], [rng.choice((1, 1, 2, 13, 26, 111)) for _ in range(n)],
                    [rng.uniform(80.0, 200.0) for _ in range(n)], [rng.randrange(111) for _ in range(n)])
        booked, said, food = _nothing(n), [], rng.random() < 0.3
        for _ in range(rng.randrange(2, 30)):
            path = rng.sample(range(n), rng.randrange(1, min(n, 3) + 1))
            qty, good = rng.choice((60.0, rng.uniform(1.0, 80.0))), 47 if food else rng.choice((MODULES, 3))
            before, width = _lands(qty, legs, _nothing(n), path, 7, good), booked.shape[1]
            at, booked, _full = I.send_off(qty, good, 7, _hops(path), len(path), *legs.rule(), booked)
            legs.send(qty, 7, path, good)
            said.append(at)
            waited, grown = waited + (at > before), grown + (booked.shape[1] > width)
        assert said == legs.lands()
    assert waited > 500 and grown > 300, (waited, grown)


def test_a_load_that_will_get_a_row_before_older_cargo_is_asked_about_where_it_really_lands():
    """The cargo rule goes by the rows of the table and a new cargo takes the first free one. Random tables with holes, crowded legs,
    food and other goods: what is answered is put into the table, the rule itself lands everything, and nothing is thrown away."""
    rng, crowd, sooner, cut, none = random.Random(4), 0, 0, 0, 0
    for _ in range(1500):
        legs = Legs([rng.randrange(1, 6) for _ in range(3)], [rng.choice((1, 1, 4, 13)) for _ in range(3)], [100.0] * 3, [rng.randrange(13) for _ in range(3)])
        n, cap = 14, rng.choice((100.0, 400.0))
        status = np.array([rng.choice((I.ESCROW_EMPTY, ESCROW_IN_TRANSIT, ESCROW_IN_TRANSIT)) for _ in range(n)], dtype=np.int8)
        goods = [rng.choice((MODULES, MODULES, 49, 3)) for _ in range(n)]
        good, dests = np.array(goods, dtype=np.int16), np.array([rng.choice((0, 0, 1)) for _ in range(n)], dtype=np.int32)
        cargo_id, eta = np.arange(n, dtype=np.int64), np.array([rng.randrange(1, 9) for _ in range(n)], dtype=np.int32)
        qty, path = np.array([rng.uniform(20.0, 100.0) for _ in range(n)]), np.array([_hops((0, 1, 2)) for _ in range(n)], dtype=np.int32)
        plen, zero = np.full(n, 3, dtype=np.int8), np.zeros(n, dtype=np.int8)
        table = (status, cargo_id, good, eta, path[:, 0].copy(), qty, path, plen, zero, zero.copy())
        land, booked = I.foresee(0, *table, *legs.rule())
        first, after = np.empty((2, I.STOCKPILE_COUNT), dtype=np.int64), np.empty(n, dtype=np.int64)
        I.line_up(land, dests, good, first, after)
        stock, use = rng.uniform(0.0, cap), (rng.uniform(0.0, 20.0), 0.0, 0.0, 0.0, 0.0)
        load, copies = rng.uniform(30.0, 100.0), [z.copy() for z in (*table, dests, booked, first, after, land)]
        got = I.what_fits(load, 0, MODULES, 0, _hops((0, 1, 2)), 3, *table, dests, *legs.rule(), booked, first, after, land, stock, cap, *use)
        assert all((a == b).all() for a, b in zip(copies, (*table, dests, booked, first, after, land)))  # asked, nothing changed
        assert 0.0 <= got <= load
        none, cut = none + (got == 0.0), cut + (0.0 < got < load)
        empty = np.flatnonzero(status == I.ESCROW_EMPTY)
        if got == 0.0 or empty.size == 0:
            continue
        row = int(empty[0])
        thought = _lands(got, legs, booked, (0, 1, 2))
        status[row], good[row], dests[row], eta[row], qty[row] = ESCROW_IN_TRANSIT, MODULES, 0, max(1, int(legs.transit[0])), got
        real, _booked = I.foresee(0, *table, *legs.rule())
        crowd, sooner = crowd + int((real != land).sum() > 1), sooner + (int(real[row]) < thought)
        cargo = [(int(real[i]), float(qty[i])) for i in range(n) if i != row and real[i] >= 0 and dests[i] == 0 and good[i] == MODULES]
        assert _slow(int(real[row]), 0, cargo, stock, cap, *use, extra=got)[1] == pytest.approx(_slow(int(real[row]), 0, cargo, stock, cap, *use)[1], abs=1e-6)
    assert crowd > 100 and sooner > 100 and cut > 100 and none > 100, (crowd, sooner, cut, none)


# ------------------------------------------------------------------------------------------------ the game with it
def test_several_sellers_over_many_weeks_share_one_room(before):
    """The store and the way to it are emptied in both copies; twenty weeks of trade, refill orders included, then the arithmetic."""
    out = {}
    for mode in ("off", "P1"):
        core = _mode(before, mode)
        st = core.state
        r = st.region_code_to_idx["mars_arcadia"]
        st.escrow_dest_region[_to(st, r)] = st.region_code_to_idx["earth_usa_ksc"]
        st.region_stockpile[r, SP] = 0.0
        for _ in range(20):
            _week(core)
        rows, land = _to(st, r), I.landing_weeks(st)
        assert np.unique(st.escrow_origin_region[rows]).size > 1
        cargo = [(int(land[i]), float(st.escrow_qty[i])) for i in rows]
        use = [float(z[r, SP]) for z in I.weekly_use(st)]
        out[mode] = sum(q for _w, q in cargo), _slow(min(w for w, _q in cargo), int(st.current_week) - 1, cargo, float(st.region_stockpile[r, SP]), 600.0, *use)[1]
    assert out["off"][0] > 900.0 and out["off"][1] > 300.0, out
    # what is left: loads foreseen a week or more apart end up queueing for the same leg and land together
    assert out["P1"][0] < 700.0 and out["P1"][1] < 0.05 * out["off"][1], out


def test_off_is_the_game_as_it_was_and_the_three_older_modes_do_not_count_inbound(before):
    plain = SimulationCore.load_scenario(cmp.flow.SCENARIO, seed=777)
    plain.set_player_country(3)
    while int(plain.state.current_week) < 96:
        _week(plain)
    for k in ("country_treasury", "region_stockpile", "market_current_price", "pop_size", "escrow_cargo_id", "escrow_qty", "escrow_status"):
        assert getattr(plain.state, k).tobytes() == getattr(before.state, k).tobytes(), k
    assert I.look_ahead(plain.state).on == 0 and I.look_ahead(before.state).on == 0
    assert [T.counts_inbound(_mode(before, m).state) for m in ("A", "B", "AB", "P1", "P1A", "P1B", "P1AB")] == [False] * 3 + [True] * 4
    assert [T.orders_ahead(_mode(before, m).state) for m in ("P1", "P1A", "P1B", "P1AB")] == [False, True, False, True]
    assert [T.covers(_mode(before, m).state) for m in ("P1", "P1A", "P1B", "P1AB")] == [False, False, True, True]
    for bad in ("P2", "1", "p1"):
        with pytest.raises(ValueError):
            T.setting(bad)


def test_looking_ahead_changes_nothing(before):
    core = _mode(before, "P1")
    h = core.get_state_hash()
    x = I.look_ahead(core.state)
    assert x.on == 1 and (x.first >= 0).sum() > 10 and core.get_state_hash() == h


def test_money_goods_ids_and_limits_hold_and_a_save_goes_on_alike(before, tmp_path):
    core = _mode(before, "P1")
    st = core.state
    path = save_simulation(core, tmp_path / "p1.sav")
    again = load_simulation(path, experiment=context_of(core))
    assert again.get_state_hash() == core.get_state_hash()
    rec, more, seen = Receipts(st), Receipts(again.state), set()
    for _ in range(150):
        money, last = float(st.total_system_money()), int(st.escrow_next_cargo_id)
        with rec:
            _week(core)
        with more:
            _week(again)
        assert float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned) == pytest.approx(0.0, abs=1e-2)
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        ids = st.escrow_cargo_id[live].tolist()
        assert len(set(ids)) == len(ids) and not seen & {k for k in ids if k >= last}
        seen |= set(ids)
        assert (st.edge_capacity_used <= st.edge_capacity_max + 0.5).all() and (st.country_treasury >= -1e-6).all()
        cap = st.region_stockpile_max
        assert (st.region_stockpile >= -1e-9).all() and (st.region_stockpile[cap > 0] <= cap[cap > 0] + 1e-6).all()
    assert not rec.errors and not more.errors and rec.ended == more.ended and len(rec.ended) > 1000
    assert again.get_state_hash() == core.get_state_hash()
    for other in ("off", "A", "P1A"):  # the save opens in the same experiment only
        with pytest.raises(SaveLoadError):
            load_simulation(path, experiment=context_of(_mode(before, other)))
    assert not F.errors(st)


def test_a_place_without_a_store_is_not_served_because_the_stores_will_be_full(before, monkeypatch):
    """Found in the long runs (seed 42 EUR, seed 1000 CHI): with every grain store of a market full on paper the route went on to
    that market's asteroid, which has no grain store and therefore "room for 1000", every week for thirty years."""
    grain, sent = 47, {}
    look = market.look_ahead

    def stores_will_be_full(st):
        x = look(st)
        if x.on:
            x.made[:, grain - STOCKPILE_OFFSET] = 1e6
        return x

    monkeypatch.setattr(market, "look_ahead", stores_will_be_full)
    for mode in ("off", "P1"):
        core = _mode(before, mode)
        st, last = core.state, int(before.state.escrow_next_cargo_id)
        cap = st.region_stockpile_max[:, grain - STOCKPILE_OFFSET]
        assert (cap <= 0.0).any() and (cap > 0.0).any()
        out = set()
        for _ in range(12):
            _week(core)
            rows = np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= last) & (st.escrow_good_id == grain))
            out |= {int(st.escrow_dest_region[i]) for i in rows}
        sent[mode] = out, {r for r in out if cap[r] <= 0.0}
    assert len(sent["off"][0]) > 0 and sent["off"][1] == set() and sent["P1"][0] == set(), sent


def test_the_landing_foreseen_for_a_load_being_sent_is_the_one_the_cargo_rule_gives_it(before, monkeypatch):
    """The load queues behind what is already expected on each leg. Asked again from the table itself once it is in it."""
    core, box = _mode(before, "P1"), {}
    look, stage4, diff = market.look_ahead, engine.stage4_clear_markets_and_trade, []

    def keep(st):
        box["x"] = look(st)
        return box["x"]

    def around(st, *a, **k):
        old = set(np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT).tolist())
        stage4(st, *a, **k)
        land = I.landing_weeks(st)
        for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id >= STOCKPILE_OFFSET)).tolist():
            if i not in old:
                diff.append((int(st.escrow_path_len[i]), int(land[i]) - int(box["x"].land[i])))

    monkeypatch.setattr(market, "look_ahead", keep)
    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", around)
    for _ in range(40):
        _week(core)
    far = [d for n, d in diff if n > 1]
    assert len(far) > 100 and all(d == 0 for n, d in diff if n == 1), (len(diff), len(far))
    # not always the same: a new cargo may stand in a row before older ones and board a crowded leg first (existing rule)
    assert sum(d == 0 for d in far) > 0.8 * len(far) and sum(d > 2 for d in far) < 0.02 * len(far), (len(far), sorted(set(far)))


def _sent_in_one_week(core, monkeypatch, prepare):
    """The strategic cargo the market stage sends this week, with the forecast it was sent on (as the stage left it); "judge": the cargo
    rule run over the whole table as it is right after that stage."""
    look, stage4, box, new = market.look_ahead, engine.stage4_clear_markets_and_trade, {}, []

    def ahead(st):
        box["x"] = look(st)
        prepare(st, box["x"])
        return box["x"]

    def around(st, *a, **k):
        last = int(st.escrow_next_cargo_id)
        stage4(st, *a, **k)
        new.extend(np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_cargo_id >= last)).tolist())
        box["judge"] = I.landing_weeks(st)

    monkeypatch.setattr(market, "look_ahead", ahead)
    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", around)
    _week(core)
    monkeypatch.setattr(market, "look_ahead", look)
    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", stage4)
    return new, box["x"], box["judge"]


def test_a_load_cut_by_the_buyers_money_is_asked_about_again(before, monkeypatch):
    """The Mars leg opens in W102 and has 70 places left then, none again until W140. A large load of modules therefore lands in W148,
    when the full store has used 150; the 60 the buyer can pay for land in W110, when it has used 42. R1 asked about the large one."""
    core = _mode(before, "P1")
    st = core.state
    r, leg = st.region_code_to_idx["mars_arcadia"], int(st.escrow_path_edges[_to(st, st.region_code_to_idx["mars_arcadia"])[0], 1])

    def play(money):
        c = copy.deepcopy(core)
        s, home = c.state, int(st.region_market_id[r])
        s.escrow_status[:] = I.ESCROW_EMPTY  # in this copy only
        s.region_stockpile[r, SP] = 600.0
        for row, week in enumerate(range(102, 140)):  # ice for another place, over the same leg: it goes first
            s.escrow_status[row], s.escrow_good_id[row], s.escrow_cargo_id[row] = ESCROW_IN_TRANSIT, 49, int(s.escrow_next_cargo_id)
            s.escrow_qty[row] = float(s.edge_capacity_max[leg]) - (70.0 if week == 102 else 0.0)
            s.escrow_path_edges[row], s.escrow_path_len[row], s.escrow_edge_id[row] = _hops((0, leg)), 2, 0
            s.escrow_eta_week[row], s.escrow_current_hop[row], s.escrow_waiting_window[row] = week, 0, 0
            s.escrow_dest_region[row] = int(s.region_code_to_idx["earth_leo_hub"])
            s.escrow_next_cargo_id += 1

        def prepare(s, x):
            here = np.flatnonzero(s.region_market_id == home)  # every other store of that market is full whatever it uses
            s.region_stockpile[here, SP] = s.region_stockpile_max[here, SP] * np.where(here == r, 1.0, 2.0)
            for z in (x.util, x.other, x.made, x.site, x.left):
                z[here, SP] = 0.0
            x.util[r, SP] = 3.0
            s.country_treasury[int(s.market_owner_country_id[home])] = money
            s.route_volume[(s.route_good_id == MODULES) & (s.route_importer_market == home)] = 120.0  # more than its usual 9 a week
        rows, _x, _judge = _sent_in_one_week(c, monkeypatch, prepare)
        return [float(s.escrow_qty[i]) for i in rows if s.escrow_dest_region[i] == r and s.escrow_good_id[i] == MODULES]

    assert play(1e9) == [pytest.approx(132.0)]
    assert play(314000.0) == [pytest.approx(37.528, abs=1e-2)]  # all the money buys, and it fits
    assert play(320000.0) == [pytest.approx(42.0)]              # the money buys 55
    assert play(100000.0) == []


def test_everything_sent_in_the_first_week_of_an_empty_table_keeps_its_place(before, monkeypatch):
    """Civil goods too: they have no store, but they board the same legs. The judge is the cargo rule run over the whole table."""
    width, waited = [], 0
    for size in (1.0, 0.02):  # the legs as they are, and so small that the loads of one week wait for each other
        core = _mode(before, "P1")
        st = core.state
        st.escrow_status[:] = I.ESCROW_DELIVERED  # in this copy only
        st.edge_capacity_max[:] *= np.float32(size)
        rows, x, land = _sent_in_one_week(core, monkeypatch, lambda s, x: width.append(x.booked.shape[1]))
        assert len(rows) > 20 and any(st.escrow_good_id[i] < STOCKPILE_OFFSET for i in rows)
        # the existing rule lets food, water and fuel board before other goods sent earlier; the forecast knows it at once
        assert [int(x.land[i]) for i in rows] == [int(land[i]) for i in rows]
        waited += sum(int(land[i]) > _lands_alone(st, i) for i in rows)
    assert width == [1, 1] and waited > 5, (width, waited)


def _lands_alone(st, i):
    path, n = st.escrow_path_edges[i], int(st.escrow_path_len[i])
    return I.landing_of(float(st.escrow_qty[i]), int(st.escrow_good_id[i]), 96, path, n, st.edge_transit_weeks, st.edge_synodic_weeks,
                        st.edge_window_offset, st.edge_capacity_max, np.zeros((2, 1, st.edge_transit_weeks.size), dtype=np.float32))


def test_a_closed_leg_loses_the_cargo_pays_the_buyer_back_once_and_p1_sends_nothing_into_it(before):
    core = _mode(before, "P1")
    st = core.state
    mars, last = st.region_code_to_idx["mars_arcadia"], int(st.escrow_next_cargo_id)
    way = _to(st, mars)
    legs = np.unique([int(st.escrow_path_edges[i, st.escrow_path_len[i] - 1]) for i in way])
    flying, capacity, resumed = set(st.escrow_cargo_id[way].tolist()), st.edge_capacity_max[legs].copy(), 0
    with Receipts(st) as rec:
        for week in range(160):
            st.edge_capacity_max[legs] = 0.0 if week < 20 else capacity
            money = float(st.total_system_money())
            _week(core)
            assert float(st.total_system_money()) - money - float(st.tick_money_minted) + float(st.tick_money_burned) == pytest.approx(0.0, abs=1e-2)
            assert (st.region_stockpile >= -1e-9).all() and (st.country_treasury >= -1e-6).all()
            # another seller may still fill the room over a leg that is open; over the closed one nobody sends
            new = sum(int(st.escrow_cargo_id[i]) >= last and bool(np.isin(st.escrow_path_edges[i, :st.escrow_path_len[i]], legs).any()) for i in _to(st, mars))
            assert week >= 20 or new == 0
            resumed += new > 0
    gone = {k: x for k, x in rec.ended.items() if x.lost > 0.0}
    assert not rec.errors and set(gone) & flying and resumed > 0
    assert all(x.accepted == 0.0 and x.refund > 0.0 and x.paid_out == 0.0 for x in gone.values())
