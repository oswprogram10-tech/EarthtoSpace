"""ETS-M5B-ROUTE-INTAKE-COMPARE-R1: the two experimental supply rules (game.economy.route_intake), OFF by default.

First small made-up cases for the arithmetic (limits, leg capacity, a load that lands and is used in the same week, nothing counted
twice), then the real game: OFF must be main 7f7f2ba bit for bit; ON keeps goods and money, never takes an order away, and is saved
apart from every normal save."""

from __future__ import annotations

import copy
import hashlib
import inspect
import logging
import os
import random
import sys
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.ai import evaluate_all_ai_countries
from game.core import save_kind as K
from game.core.constants import ESCROW_IN_TRANSIT, STOCKPILE_OFFSET
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of, session_context
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.economy import inbound as I, market, prestock as P, route_intake as R
from game.economy.logistics import build_region_path_tables

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import m5b_route_intake_compare as cmp  # noqa: E402

S2035 = ROOT / "data" / "scenario_2035.json"
MODES = ("A", "B", "AB")
ICE, SP = 49, 49 - STOCKPILE_OFFSET
G = ICE - 47


def _core(mode: str | None = "", seed: int = 42, scenario: str = "scenario_2035") -> SimulationCore:
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, m5b_route_intake=mode)
    core.set_player_country(0)
    return core


def _run(core, weeks: int, ai: bool = True) -> SimulationCore:
    for _ in range(weeks):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.step_week()
    return core


def _as(core, mode: str):
    c = copy.deepcopy(core)
    a, b = R.MODES[mode]
    c.state.m5b_route_intake = {"version": 1, "scenario_id": "scenario_2035", "prestock": a, "inbound": b}
    return c


@pytest.fixture(scope="module")
def played():
    """The normal game after 130 weeks: cargo on every leg, some of it waiting for a window."""
    return _run(_core("", 777), 130)


# ------------------------------------------------------------------------------------------------ made-up routes and stores
def _legs(*legs):
    """(transit, synodic, offset, capacity) per leg -> path, plen, transit, synodic, offset, cap."""
    t, s, o, c = (np.array(x) for x in zip(*legs))
    return np.arange(len(legs)), len(legs), t.astype(np.int32), s.astype(np.int32), o.astype(np.int32), c.astype(np.float32)


def _cargo(*loads):
    """(week, amount) -> first row, after, land, qty as the market keeps them."""
    land, qty = np.array([w for w, _q in loads] + [0], dtype=np.int64), np.array([float(q) for _w, q in loads] + [0.0])
    first, after = np.full((1, 1), -1, dtype=np.int64), np.full(land.size, -1, dtype=np.int64)
    for row in range(len(loads)):
        I.put_in_order(first, after, land, 0, 0, row)
    return int(first[0, 0]), after, land, qty


def _slow_missing(load, lands, until, week, loads, stock, cap, use, other):
    """The tick, spelled out for a store without production or building sites: cargo first, then plants, then residents to a fifth."""
    short = 0.0
    for t in range(week + 1, until):
        for q in [q for w, q in loads if w == t] + ([load] if t == lands else []):
            stock = min(cap, stock + q)
        got = min(stock, use)
        stock -= got
        res = min(other, max(0.0, stock - 0.2 * cap))
        stock -= res
        if t >= lands:
            short += use - got + other - res
    return short


def test_the_weeks_in_which_something_can_land_are_those_of_the_cargo_rule():
    rng = random.Random(3)
    for _ in range(60):
        legs = [(rng.randrange(1, 9), rng.choice((1, 4, 26, 60)), rng.randrange(0, 60), 1000.0) for _ in range(rng.randrange(1, 4))]
        path, n, tr, sy, of, cap = _legs(*legs)
        week, last = rng.randrange(0, 300), 0
        last = week + 260
        empty, real = np.zeros((2, 1, n), dtype=np.float32), set()
        for d in range(week, last + 1):
            if I._phase_penalty_escrow(d, int(of[0]), int(sy[0])) < I.WINDOW_CLOSED:
                real.add(int(I.landing_of(1.0, ICE, d, path, n, tr, sy, of, cap, empty)))
        slots = P.landing_slots(week, last, path, n, tr, sy, of)
        assert {week + k for k in np.flatnonzero(slots)} == {w for w in real if w <= last}


def test_the_pause_starts_after_the_last_landing_in_a_row_and_ends_with_the_next_one():
    slots = np.array([0, 0, 1, 1, 1, 0, 0, 0, 1, 1, 0, 1], dtype=np.int8)
    assert P.pause_after(102, 100, slots) == (104, 108) and P.pause_after(104, 100, slots) == (104, 108)
    assert P.pause_after(109, 100, slots) == (109, 111)
    assert P.pause_after(111, 100, slots) == (-1, -1)                     # nothing more in the weeks looked at: no guess
    assert P.pause_after(100, 100, np.ones(9, dtype=np.int8)) == (-1, -1)  # something can land every week


def test_the_amount_is_what_will_be_missing_no_more_and_no_less():
    rng = random.Random(5)
    for _ in range(800):
        week, cap = rng.randrange(0, 5000), rng.choice((500.0, 2500.0))
        lands = week + rng.randrange(1, 40)
        until = lands + rng.randrange(2, 80)
        loads = [(week + rng.randrange(1, 100), rng.uniform(1.0, cap / 2)) for _ in range(rng.randrange(0, 5))]
        stock, use, other = rng.uniform(0.0, cap), rng.uniform(0.1, cap / 30), rng.choice((0.0, rng.uniform(0.0, cap / 60)))
        args = (week, *_cargo(*loads), stock, cap, use, other, 0.0, 0.0, 0.0)
        for load in (0.0, rng.uniform(0.0, cap)):
            assert P.missing(load, lands, until, *args) == pytest.approx(_slow_missing(load, lands, until, week, loads, stock, cap, use, other), abs=1e-6)
        q = P.load_needed(lands, until, cap, *args)
        assert 0.0 <= q <= cap
        at_most = P.missing(cap, lands, until, *args)          # what even a full store leaves open
        assert P.missing(q, lands, until, *args) <= at_most + 1e-5
        if q > 0.01:
            assert P.missing(q - 0.01, lands, until, *args) > at_most + 1e-6  # a smaller load would leave something missing


def test_a_load_that_lands_this_week_is_there_for_the_use_of_this_week():
    # the store is empty when the load lands in week 5; the next one can land in week 9: weeks 5, 6, 7, 8 are to be covered
    first, after, land, qty = _cargo((5, 30.0))
    args = (0, first, after, land, qty, 0.0, 1000.0, 10.0, 0.0, 0.0, 0.0, 0.0)
    assert P.missing(0.0, 5, 9, *args) == pytest.approx(10.0)      # the 30 already on their way land in week 5 and are used from then on
    assert P.load_needed(5, 9, 1000.0, *args) == pytest.approx(10.0)
    assert P.load_needed(5, 8, 1000.0, *args) == 0.0               # the cargo of week 8 is there for week 8


def test_a_store_that_is_exactly_large_enough_and_one_that_is_too_small():
    none = _cargo()
    exact = (0, *none, 0.0, 400.0, 10.0, 0.0, 0.0, 0.0, 0.0)
    assert P.load_needed(4, 44, 400.0, *exact) == pytest.approx(400.0) and P.missing(400.0, 4, 44, *exact) == 0.0
    small = (0, *none, 0.0, 399.0, 10.0, 0.0, 0.0, 0.0, 0.0)
    assert P.load_needed(4, 44, 399.0, *small) == 399.0 and P.missing(399.0, 4, 44, *small) == pytest.approx(1.0)
    assert P.load_needed(4, 44, 100.0, *exact) == 100.0            # never more than the room the caller gives


def test_only_what_still_boards_before_the_window_closes_is_asked_for():
    # leg 1 is always open, 10 weeks; leg 2 opens a few weeks out of 40 and carries 100 a week, all taken but 40 in its last week
    path, n, tr, sy, of, cap = _legs((10, 1, 0, 1e4), (5, 40, 10, 100.0))
    opens = [w for w in range(100, 140) if I._phase_penalty_escrow(w, 10, 40) < I.WINDOW_CLOSED]
    assert opens == list(range(opens[0], opens[-1] + 1)) and 2 < len(opens) < 30
    week = opens[0] - 10
    booked = np.zeros((2, 60, 2), dtype=np.float32)
    booked[:, opens[0] - week : opens[-1] - week, 1] = 100.0
    booked[:, opens[-1] - week, 1] = 60.0
    way = (ICE, week, path, n, tr, sy, of, cap, booked)
    end = opens[-1] + 5
    assert I.landing_of(40.0, *way) == end and I.landing_of(40.1, *way) == opens[0] + 40 + 5  # exactly the room that is left, and a little more
    assert P.largest_in_time(90.0, end + 1, *way) == pytest.approx(40.0, abs=1e-4)
    assert P.largest_in_time(30.0, end + 1, *way) == 30.0
    assert P.largest_in_time(90.0, end, *way) < 1e-6
    assert P.largest_in_time(100.0, end + 41, *way) == 100.0


# ------------------------------------------------------------------------------------------------ rule A in the real 2035 world
def _psyche(st, use=30.0, stock=2400.0, bring=0.0):
    """Psyche lives on ice from Earth alone: ``use`` a week, no drill, nothing on its way; its Earth ports are full."""
    r = int(st.region_code_to_idx["asteroid_psyche"])
    for b in np.flatnonzero(st.bldg_region_id == r):
        if st.bldg_idx_to_key[int(b)] == "building.space_isru_plant":
            st.bldg_level[b] = 0
        if st.bldg_idx_to_key[int(b)] == "building.life_support_plant":
            st.bldg_submitted_in_qty[b, 0] = use
    st.escrow_status[(st.escrow_dest_region == r) & (st.escrow_good_id == ICE)] = 0
    st.region_stockpile[r, SP] = stock
    earth = st.region_has_atmosphere != 0
    st.region_stockpile[earth, SP] = st.region_stockpile_max[earth, SP]
    return r


def _ask(core):
    return P.plan(core.state, I.look_ahead(core.state))


def _first_order(core, stock):
    """The first week from now on in which rule A orders ice for Psyche."""
    r = _psyche(core.state, stock=stock)
    for _ in range(200):
        p = _ask(core)
        if p.reason[r, G] in (P.ORDERED, P.PARTLY):
            return r, p
        core.state.current_week += 1
    raise AssertionError("no order in 200 weeks")


def test_an_order_covers_the_pause_and_is_a_wish_until_a_load_leaves(played):
    core = copy.deepcopy(played)
    r, p = _first_order(core, 300.0)
    st = core.state
    lands, until, load = int(p.lands[r, G]), int(p.until[r, G]), float(p.load[r, G])
    assert int(st.current_week) < lands < until and until - lands > 20 and 0.0 < load <= st.region_stockpile_max[r, SP]
    assert st.region_market_id[p.source[r, G]] == st.region_market_id[r] or st.region_owner_country_id[p.source[r, G]] == st.region_owner_country_id[r]
    h, again = core.get_state_hash(), _ask(core)
    assert core.get_state_hash() == h and np.array_equal(again.load, p.load)       # asking changes nothing and counts nothing
    hops, length = build_region_path_tables(st)
    o = int(p.source[r, G])
    legs = hops[o, r, : length[o, r]]
    assert load == float(st.edge_capacity_max[legs].min()) and p.reason[r, G] == P.PARTLY  # one cargo carries no more: the rest later
    # a cargo that has really left is counted at the week it lands ...
    row = int(np.flatnonzero(st.escrow_status != ESCROW_IN_TRANSIT)[0])
    st.escrow_cargo_id[row], st.escrow_good_id[row], st.escrow_dest_region[row], st.escrow_origin_region[row] = 10**7, ICE, r, o
    st.escrow_path_edges[row], st.escrow_path_len[row], st.escrow_current_hop[row] = hops[o, r], length[o, r], 0
    st.escrow_edge_id[row], st.escrow_waiting_window[row], st.escrow_status[row] = hops[o, r, 0], 0, ESCROW_IN_TRANSIT
    st.escrow_eta_week[row], st.escrow_qty[row] = int(st.current_week) + 1, load
    rest = _ask(core)
    assert rest.reason[r, G] == P.ORDERED and rest.until[r, G] == until
    use = 30.0 * (until - lands)
    assert load + rest.load[r, G] <= use + 1e-3 and load + rest.load[r, G] == pytest.approx(use, rel=0.25)  # together the use of the pause
    # ... and once only: a second row under the same permanent id brings nothing
    half = float(rest.load[r, G])
    twin = int(np.flatnonzero(st.escrow_status != ESCROW_IN_TRANSIT)[0])
    for name in ("cargo_id", "good_id", "dest_region", "origin_region", "path_edges", "path_len", "current_hop", "edge_id", "waiting_window",
                 "status", "eta_week", "qty"):
        getattr(st, f"escrow_{name}")[twin] = getattr(st, f"escrow_{name}")[row]
    assert half > 0.0 and float(_ask(core).load[r, G]) == pytest.approx(half)


def test_why_nothing_is_ordered(played):
    core = copy.deepcopy(played)
    r, p = _first_order(core, 300.0)
    st = core.state
    hops, _length = build_region_path_tables(st)
    e0 = int(hops[p.source[r, G], r, 0])

    def reason(change):
        c = copy.deepcopy(core)
        change(c.state)
        q = _ask(c)
        assert q.load[r, G] == 0.0
        return P.REASONS[q.reason[r, G]]

    assert reason(lambda s: s.region_stockpile.__setitem__((slice(None), SP), 0.0)) == "no_source"
    assert reason(lambda s: s.edge_capacity_used.__setitem__(slice(None), s.edge_capacity_max)) == "capacity"

    def shut(s):  # the first leg of every way to Psyche opens in some other week only
        s.edge_synodic_weeks[e0], s.edge_window_offset[e0] = 100, (int(s.current_week) + 50) % 100
        s.edge_synodic_weeks[hops[:, r, 0][hops[:, r, 0] >= 0]] = 100
        s.edge_window_offset[hops[:, r, 0][hops[:, r, 0] >= 0]] = (int(s.current_week) + 50) % 100
    assert reason(shut) == "window"

    def no_use(s):
        s.bldg_submitted_in_qty[s.bldg_region_id == r] = 0.0
        s.pop_size[s.pop_region_id == r] = 0
    assert reason(no_use) == "nothing_used"


def test_earth_and_the_station_that_can_be_reached_every_week_get_nothing_from_rule_a():
    for scenario in ("scenario_2035", "scenario_1957", "scenario_1836"):
        core = _run(_core("A", scenario=scenario), 8)
        p, st = _ask(core), core.state
        ground = st.region_has_atmosphere != 0
        assert (p.load[ground] == 0.0).all() and (p.reason[ground] == P.NOTHING_USED).all()
        if scenario != "scenario_2035":
            assert (p.load == 0.0).all()


def _market_only(core, monkeypatch, reqs=None):
    """One week of the game; what each region had asked for before and after rule A."""
    real, seen = R.before_market, []

    def look(st):
        was = st.region_reorder_req.copy()
        out = real(st)
        seen.append((was, st.region_reorder_req.copy()))
        return out
    monkeypatch.setattr(market, "before_market", look)
    core.step_week()
    monkeypatch.setattr(market, "before_market", real)
    return seen[0]


def test_an_order_is_raised_and_never_lowered_and_no_other_region_or_good_is_touched(played, monkeypatch):
    core, raised = _as(played, "A"), 0
    for _ in range(60):
        was, now = _market_only(core, monkeypatch)
        assert (now >= was).all()
        assert np.array_equal(now[core.state.region_has_atmosphere != 0], was[core.state.region_has_atmosphere != 0])
        raised += int((now > was).any())
    assert raised > 0
    b = _as(played, "B")
    was, now = _market_only(b, monkeypatch)
    assert np.array_equal(was, now)


def test_without_money_no_load_leaves_and_a_load_that_leaves_is_paid(played):
    base = _as(played, "A")
    r, p = _first_order(base, 300.0)
    buyer = int(base.state.region_owner_country_id[r])

    def week(money):
        c = copy.deepcopy(base)
        st = c.state
        st.country_treasury[buyer] = money
        st.region_reorder_req[:] = 0.0
        first, m0, g0 = int(st.escrow_next_cargo_id), st.total_system_money(), c.snapshot_all_goods()
        P.raise_orders(st, P.plan(st, I.look_ahead(st)))
        assert st.region_reorder_req[r, SP] == pytest.approx(p.load[r, G])
        c.step_week()
        assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned, rel=1e-12)
        del g0
        new = np.flatnonzero((st.escrow_cargo_id >= first) & (st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_dest_region == r)
                             & (st.escrow_good_id == ICE))
        return new, st
    new, st = week(0.0)
    poor = float(st.escrow_qty[new].sum())
    new, st = week(1e9)
    assert new.size and poor < float(st.escrow_qty[new].sum()) and (st.escrow_amount_money[new] > 0.0).all()


# ------------------------------------------------------------------------------------------------ B is ICE-R2 "I", not a new rule
# sha256 of the source of every compiled function of 3e20e9d:game/economy/inbound.py
ICE_R2 = {"goes_first": "9216e8fd9e38", "_board": "c1f72e7a3d7f", "landing_of": "7b5d7d5103b8", "send_off": "a7b7f52ddc4d",
          "put_in_order": "4969eddb9170", "_use": "d7c2c20c98c1", "_thrown_away": "bf41ebd46a4e", "room_when_landing": "447f11ea9ef5",
          "load_that_fits": "e1ae10d73099", "_weeks_ahead": "afcdb0d78698", "foresee": "2117e406cdab", "line_up": "83a4c4a947d3",
          "what_fits": "37c84b3c608a"}


def test_the_arithmetic_of_b_is_the_one_of_ice_r2():
    names = [n for n, f in vars(I).items() if hasattr(f, "py_func") and f.py_func.__module__ == I.__name__]
    assert {n: hashlib.sha256(inspect.getsource(getattr(I, n).py_func).encode()).hexdigest()[:12] for n in names} == ICE_R2


def test_nothing_is_sent_that_will_not_fit_when_it_lands(played):
    """Overflow of the loads sent from now on, over 200 weeks: B throws away less than the normal game, and stores are never passed."""
    lost = {}
    for mode in ("", "B"):
        core = _as(played, mode) if mode else copy.deepcopy(played)
        tr, first = cmp.Tracer(core, 1), int(core.state.escrow_next_cargo_id)
        restore = tr.wrap()
        try:
            for _ in range(200):
                cmp.play(core, True)
                tr.step()
        finally:
            restore()
        c = tr.data()["cargo"]
        c = c[(c[:, 0] >= first) & (c[:, cmp.C["landed"]] >= 0)]
        lost[mode] = float(c[:, cmp.C["overflow"]].sum() / c[:, cmp.C["qty"]].sum())
        assert tr.err["over_limit"] < 1e-6 and tr.err["double_uid"] == 0
    assert lost["B"] < 0.5 * lost[""]


# ------------------------------------------------------------------------------------------------ the whole game, ON
@pytest.mark.parametrize("mode", MODES)
def test_goods_and_money_are_kept_and_no_cargo_id_is_used_twice(played, mode):
    core = _as(played, mode)
    st = core.state
    for _ in range(40):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [1, 2, 3, 4, 5]))
        start, money = core.snapshot_all_goods(), core.get_total_system_money()
        made, used, lost = core.step_week_with_metrics()
        end = core.snapshot_all_goods()
        for g in end:
            assert abs(end[g] - (start[g] + made[g] - used[g] - lost[g])) < 1e-9 * max(1.0, abs(end[g])), g
        assert core.get_total_system_money() == pytest.approx(money + st.tick_money_minted - st.tick_money_burned, rel=1e-12)
        ids = st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]
        assert np.unique(ids).size == ids.size and (st.region_stockpile >= -1e-9).all()
        cap = st.region_stockpile_max[:, :10]
        assert (st.region_stockpile[:, :10] <= np.where(cap > 0, cap, np.inf) + 1e-6).all()


@pytest.mark.parametrize("mode", MODES)
def test_the_same_seed_gives_the_same_game(mode):
    a, b = (_run(_core(mode, 777), 60).get_state_hash() for _ in range(2))
    assert a == b != _run(_core("", 777), 60).get_state_hash()


@pytest.mark.parametrize("mode", MODES)
def test_prices_windows_capacity_and_limits_are_untouched(played, mode):
    on, off = _as(played, mode).state, played.state
    for c in (on, off):
        R.before_market(c)
    for name in ("edge_transit_weeks", "edge_synodic_weeks", "edge_window_offset", "edge_capacity_max", "region_stockpile_max", "region_stockpile",
                 "market_current_price", "country_treasury", "bldg_wage_rate", "escrow_qty", "escrow_status", "escrow_eta_week"):
        assert np.array_equal(getattr(on, name), getattr(off, name)), name


# ------------------------------------------------------------------------------------------------ OFF = main
# (scenario, AI, weeks) -> state hash, save sha256, save bytes; seed 1000, measured on an untouched checkout of main 7f7f2ba (Linux).
# Long runs of main differ between Linux and Windows in the last bits; there use tools/m5b_route_intake_off_check.py on both checkouts.
MAIN = {("scenario_2035", True, 60): ("dae429d4ce5a55d5", "390e387dc7837be9", 58719),
        ("scenario_2035", False, 60): ("2e17ee50f50c0dd6", "53656515a737bb99", 57275),
        ("scenario_1957", True, 60): ("d823323247e53301", "16ef9778a116dbff", 30051),
        ("scenario_1836", True, 26): ("54705c8e558caf2a", "ea1889f44d07970c", 294309),
        ("m1_scenario", False, 60): ("8c1462758a9e62b8", "c872520c71b5a737", 10168)}


@pytest.mark.skipif(sys.platform != "linux", reason="measured on Linux")
@pytest.mark.parametrize("case", MAIN, ids=lambda c: f"{c[0]}-{'ai' if c[1] else 'noai'}")
def test_off_is_the_default_and_is_main_bit_for_bit(case, monkeypatch, tmp_path):
    monkeypatch.delenv(R.ENV_FLAG, raising=False)
    scenario, ai, weeks = case
    core = _run(_core(None, 1000, scenario), weeks, ai)
    assert core.state.m5b_route_intake == {} and not R.is_on(core.state) and R.status_text(core.state) == ""
    data = save_simulation(core, tmp_path / "s.sav").read_bytes()
    assert b"m5b_route_intake" not in zstd.ZstdDecompressor().decompress(data)
    assert (core.get_state_hash()[:16], hashlib.sha256(data).hexdigest()[:16], len(data)) == MAIN[case]


def test_off_never_asks_the_new_rules(monkeypatch):
    def no(*_a, **_k):
        raise AssertionError("OFF must not compute anything")
    monkeypatch.setattr(P, "plan", no)
    monkeypatch.setattr(I, "look_ahead", no)
    _run(_core(""), 5)


# ------------------------------------------------------------------------------------------------ the switch
@pytest.mark.parametrize("value", [*MODES, "", "1", "ab"])
def test_the_environment_is_read_once_when_the_game_starts(monkeypatch, value, caplog):
    monkeypatch.setenv(R.ENV_FLAG, value)
    with caplog.at_level(logging.WARNING):
        core = _core(None)
    assert R.mode_of(core.state) == (value if value in MODES else "")
    assert bool(caplog.records) == (value in ("1", "ab"))  # an unknown word is said, never guessed
    monkeypatch.setenv(R.ENV_FLAG, "A" if value != "A" else "B")
    before = dict(core.state.m5b_route_intake)
    core.step_week()
    assert core.state.m5b_route_intake == before


def test_refused_where_it_does_not_belong(monkeypatch):
    with pytest.raises(R.RouteIntakeError):
        _core("yes")
    with pytest.raises(R.RouteIntakeError):
        _core("AB", scenario="m1_scenario")
    with pytest.raises(R.RouteIntakeError):
        SimulationCore.load_scenario(S2035, m5b_route_intake="AB", m5b_power=True)
    monkeypatch.setenv(R.ENV_FLAG, "AB")  # the environment never overrides another test: it is ignored with a warning
    assert not R.is_on(SimulationCore.load_scenario(S2035, m5b_power=True).state)
    assert not R.is_on(_core(None, scenario="m1_scenario").state)


# ------------------------------------------------------------------------------------------------ saves
@pytest.mark.parametrize("scenario,mode", [("scenario_2035", m) for m in MODES] + [("scenario_1957", "AB"), ("scenario_1836", "AB")])
def test_a_saved_game_goes_on_exactly_as_if_it_was_never_saved(scenario, mode, tmp_path, monkeypatch):
    core = _run(_core(mode, 777, scenario), 12)
    p = save_simulation(core, tmp_path / "s.sav")
    monkeypatch.setenv(R.ENV_FLAG, "B" if mode != "B" else "AB")  # the environment has no say in a running game
    back = load_simulation(p, experiment=context_of(core))
    assert back.state.m5b_route_intake == core.state.m5b_route_intake and back.get_state_hash() == core.get_state_hash()
    assert back.player_country_id == 0
    assert save_simulation(back, tmp_path / "t.sav").read_bytes() == p.read_bytes()
    assert _run(back, 12).get_state_hash() == _run(core, 12).get_state_hash()


@pytest.mark.parametrize("mode", MODES)
def test_a_save_with_cargo_on_its_way_goes_on_the_same(played, mode, tmp_path):
    core = _run(_as(played, mode), 10)
    back = load_simulation(save_simulation(core, tmp_path / "s.sav"), experiment=context_of(core))
    for _ in range(25):
        assert _run(back, 1).get_state_hash() == _run(core, 1).get_state_hash()


def test_only_a_game_with_the_same_rules_opens_the_save(tmp_path):
    core = _core("AB")
    p = save_simulation(core, tmp_path / "s.sav")
    before = p.read_bytes()
    normal = save_simulation(_core(""), tmp_path / "n.sav")
    for ctx in (None, NO_CONTEXT, *(context_of(_core(m)) for m in ("", "A", "B")), context_of(_core("AB", scenario="scenario_1957")),
                context_of(SimulationCore.load_scenario(S2035, m5b_power=True))):
        with pytest.raises(SaveLoadError, match="시험"):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before
    assert not R.is_on(load_simulation(normal, experiment=context_of(core)).state)  # a normal save never gets the rules


def _damaged(p: Path, change) -> Path:
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    out = change(env)
    raw = out if isinstance(out, bytes) else msgpack.packb(env if out is None else out, use_bin_type=True)
    q = p.with_name("bad.sav")
    q.write_bytes(zstd.ZstdCompressor().compress(raw))
    return q


@pytest.mark.parametrize("change", [
    lambda e: e["state"],  # the bare block in a normal format-6 file
    lambda e: e.update(__save_format__=5202), lambda e: e.update(__save_format__=6), lambda e: e.update(__experiment__="x"),
    lambda e: e.update(__experiment_version__=2), lambda e: e.update(base_format=5), lambda e: e.update(scenario_id="scenario_1957"),
    lambda e: e.update(geo_map_id="other"), lambda e: e.update(player={"uid": 99, "code": "USA"}), lambda e: e.pop("player") and None,
    lambda e: e["state"]["m5b_route_intake"].update(version=2), lambda e: e["state"]["m5b_route_intake"].update(inbound=1),
    lambda e: e["state"]["m5b_route_intake"].update(prestock=False, inbound=False), lambda e: e["state"]["m5b_route_intake"].update(extra=1),
    lambda e: e["state"].update(m5b_power={"version": 1, "scenario_id": "scenario_2035"}),
    lambda e: bytes([0x80 | (len(e) + 1)]) + msgpack.packb("__save_format__") + msgpack.packb(R.EXPERIMENT_SAVE_FORMAT)
    + msgpack.packb(e, use_bin_type=True)[1:],
], ids=["bare", "power_number", "normal_number", "tag", "version", "base", "scenario", "map", "player", "no_player", "block_version",
        "not_bool", "no_rule", "extra_key", "two_tests", "repeated_key"])
def test_a_damaged_save_is_refused_and_never_written_over(change, tmp_path):
    core = _core("AB")
    bad = _damaged(save_simulation(core, tmp_path / "s.sav"), change)
    with pytest.raises(SaveLoadError):
        load_simulation(bad, experiment=context_of(core))
    assert K.overwrite_refusal(bad, K.kind_of(_core("A"))) != ""


def test_an_experiment_never_writes_over_a_normal_save_nor_the_other_way_round(tmp_path):
    games = {m: _core(m) for m in ("", *MODES)}
    games["1957 AB"] = _core("AB", scenario="scenario_1957")
    kinds, paths = {n: K.kind_of(c) for n, c in games.items()}, {}
    for n, c in games.items():
        paths[n] = save_simulation(c, tmp_path / f"{n or 'normal'}.sgs")
        assert K.look(paths[n]).kind == kinds[n] == K.read_kind(paths[n])
    for a in games:
        for b in games:
            assert (K.overwrite_refusal(paths[b], kinds[a]) == "") == (a == b), (a, b)
    names = {kinds[n].file_suffix for n in ("", *MODES)}
    assert len(names) == 4 and "" in names                         # each proposes its own file name; the normal one is as before
    assert K.free_name(paths[""], kinds["A"]).name == "normal_운송입고시험A.sgs"
    started = context_of(games["AB"])                              # a window started with AB that has opened a normal save since
    assert session_context(started, games[""]) == started and K.session_kind(started).route == "AB"
    assert "ETS_M5B_ROUTE_INTAKE=AB" in K.missing_settings_text(kinds["AB"], kinds[""])
    assert "운송입고 시험 AB" in K.opened_text("x", kinds[""], kinds[""], K.session_kind(started))
    assert K.missing_settings_text(kinds[""], kinds["AB"]) == ""


def test_the_game_window_keeps_the_experiment_apart(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel
    from game.ui.worker import SimWorker

    app = QApplication.instance() or QApplication([])
    core = _run(_core("AB"), 2)
    core.set_player_country(3)
    p = str(save_simulation(core, tmp_path / "s.sgs"))
    plain = str(save_simulation(_core(""), tmp_path / "n.sgs"))
    monkeypatch.delenv(R.ENV_FLAG, raising=False)
    normal, said = SimWorker(str(S2035), 0), []
    normal.load_failed.connect(said.append)
    running = normal._core
    assert normal._try_load(p, 0, 1) is None and normal._core is running and R.NAME in said[0] and f"{R.ENV_FLAG}=AB" in said[0]
    before = Path(p).read_bytes(), Path(plain).read_bytes()
    normal._write_save(p, 0)                                       # the normal game does not write over the experiment
    monkeypatch.setenv(R.ENV_FLAG, "AB")                           # the way a player starts it
    on = SimWorker(str(S2035), 0)
    on._write_save(plain, 0)                                       # nor the experiment over the normal save
    assert (Path(p).read_bytes(), Path(plain).read_bytes()) == before
    assert on._try_load(p, 0, 1) == 3 and on._core.get_state_hash() == core.get_state_hash()
    assert on._try_load(plain, 0, 1) is not None and not R.is_on(on._core.state)
    assert on._try_load(p, 0, 1) == 3 and R.mode_of(on._core.state) == "AB"  # after a normal save the window still opens its own
    panel = RegionInspectorPanel()
    for c, text in ((core, R.status_text(core.state)), (running, "")):
        diff = build_state_diff(c, player_country_id=3)
        assert diff.power_rules == text
        panel.update_state(diff)
        panel.set_selected_region(diff.regions[0].region_id)
        assert ("[시험]" in panel._overview_lbl.text()) is bool(text)
    assert app is not None


# ------------------------------------------------------------------------------------------------ the comparison tool
@pytest.mark.parametrize("scenario,weeks", [("2035", 80), ("1957", 60), ("1836", 15)])
def test_watching_a_run_does_not_change_it_and_its_books_balance(scenario, weeks):
    meta, data = cmp.run(scenario, "AB", 42, True, weeks, 5)
    assert meta["hash"][str(weeks)] == cmp.untraced(scenario, "AB", 42, True, weeks)[0]
    err = meta["errors"]
    assert err["money"] < 1e-4 and err["goods"] < 1e-9 and err["intake"] < 1e-9 and err["double_uid"] == 0
    assert err["negative_stock"] == 0.0 and err["negative_cash"] == 0.0 and err["over_limit"] < 1e-6
    assert data["reg"].shape == (weeks // 5, len(meta["regions"]), len(cmp.REG)) and np.isfinite(data["reg"]).all()
    if scenario == "2035":
        c, C = data["cargo"], cmp.C
        done = c[c[:, C["landed"]] >= 0]
        assert done.shape[0] > 50 and np.allclose(done[:, C["stored"]] + done[:, C["overflow"]], done[:, C["qty"]], rtol=1e-6)
        assert np.unique(c[:, 0]).size == c.shape[0] and (done[:, C["landed"]] > done[:, C["sent"]]).all()
