"""ETS-M5B-ROUTE-BOARDING-R3: BS (as sent) and BR (as ready for the leg) change only who of the same class boards a crowded leg first.

What boards is read from the result by the cargo's permanent id, never from equal rows: the point of the two orders is that rows do not matter."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

import game.core.engine as E
from game.ai import evaluate_all_ai_countries
from game.core import save_kind as K
from game.core.constants import ESCROW_DELIVERED, ESCROW_EMPTY, ESCROW_IN_TRANSIT
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy import boarding as Q
from game.economy import inbound as I
from game.economy import inbound_fast as F
from game.economy import route_intake as R

ROOT = Path(__file__).resolve().parents[1]
ICE, FUEL, FOOD, ORE = 49, 52, 48, 40  # the first three go first, ore is any other good
ORDERS = {"rows": Q.ROWS, "sent": Q.SENT, "ready": Q.READY}


class Table:
    """Cargo as (uid, good, amount, legs, sent-and-ready data): two legs unless said otherwise, 0 = to the hub, 1 = the crowded one."""

    def __init__(self, loads, cap=(1e6, 1200.0), transit=(1, 8), synodic=(1, 1), offset=(0, 0), rows=None, size=None):
        n = size or (max(rows) + 1 if rows else len(loads))
        self.transit, self.synodic, self.offset = (np.array(x, np.int16) for x in (transit, synodic, offset))
        self.cap = np.array(cap, np.float32)
        self.status, self.uid = np.full(n, ESCROW_EMPTY, np.int8), np.zeros(n, np.int64)
        self.good, self.eta, self.edge, self.qty = np.zeros(n, np.int16), np.zeros(n, np.int32), np.zeros(n, np.int32), np.zeros(n)
        self.path, self.plen = np.full((n, 6), -1, np.int32), np.ones(n, np.int8)
        self.hop, self.waiting = np.zeros(n, np.int8), np.zeros(n, np.int8)
        for k, x in enumerate(loads):
            i, x = rows[k] if rows else k, {"path": (0, 1), "hop": 0, "waiting": 0} | x
            self.status[i], self.uid[i], self.good[i], self.qty[i], self.eta[i] = ESCROW_IN_TRANSIT, x["uid"], x["good"], x["qty"], x["eta"]
            self.path[i, : len(x["path"])], self.plen[i], self.hop[i], self.waiting[i] = x["path"], len(x["path"]), x["hop"], x["waiting"]
            self.edge[i] = x["path"][x["hop"]]

    def shuffled(self, rng):
        at, other = rng.permutation(self.uid.size), object.__new__(Table)
        other.__dict__ = {k: v[at].copy() if v.shape[0] == at.size and k not in ("transit", "synodic", "offset", "cap") else v
                          for k, v in self.__dict__.items()}
        return other

    def outlook(self, order, week):
        land, _booked = F.foresee(week - 1, self.status, self.uid, self.good, self.eta, self.edge, self.qty, self.path, self.plen, self.hop,
                                  self.waiting, self.transit, self.synodic, self.offset, self.cap, ORDERS[order])
        return {int(u): int(w) for u, w, s in zip(self.uid, land, self.status) if s == ESCROW_IN_TRANSIT}

    def play(self, order, first, weeks):
        """[(week, uid, leg, amount)] in no order that depends on rows, {uid: week landed}; the table itself stays."""
        status, eta, edge, hop, waiting = (x.copy() for x in (self.status, self.eta, self.edge, self.hop, self.waiting))
        boards, lands = [], {}
        for w in range(first, first + weeks):
            used, flags, was = np.zeros_like(self.cap), np.zeros(status.size, np.int8), eta.copy()
            Q.advance(ORDERS[order], w, status, self.uid, self.good, eta, edge, self.qty, self.path, self.plen, hop, waiting, self.transit,
                      self.synodic, self.offset, self.cap, used, flags)
            took = np.zeros_like(self.cap)
            for i in np.flatnonzero(status == ESCROW_IN_TRANSIT):
                if flags[i]:
                    assert int(self.uid[i]) not in lands
                    lands[int(self.uid[i])] = w if flags[i] == 1 else -1
                    status[i] = ESCROW_DELIVERED
                elif eta[i] != was[i]:
                    boards.append((w, int(self.uid[i]), int(hop[i]), float(self.qty[i])))
                    took[edge[i]] += np.float32(self.qty[i])
            assert (used <= self.cap + 1e-3).all() and np.allclose(used, took)
        return sorted(boards), lands


def _waiting(uid, good, qty, since):
    return dict(uid=uid, good=good, qty=qty, eta=since, hop=1, waiting=1)


def _who(table, order, week):
    return {u for w, u, _hop, _q in table.play(order, week, 1)[0] if w == week}


# ------------------------------------------------------------------------------------------------ made-up cases
def test_the_case_of_w2906():
    """Packaged food sent in 2897 took a low row and went before ice sent in 2855; both orders ask the ice first, the food then has no room."""
    loads = [_waiting(92220, FOOD, 767.2561, 2898), _waiting(91132, ICE, 1000.0, 2856), _waiting(91398, FUEL, 301.5, 2867)]
    t = Table(loads, rows=[42, 47, 55])
    assert _who(t, "rows", 2906) == {92220, 91398}
    for order in ("sent", "ready"):
        assert _who(t, order, 2906) == {91132}
        later = {u: w for w, u, _h, _q in t.play(order, 2906, 3)[0]}
        assert later == {91132: 2906, 91398: 2907, 92220: 2907}  # 1068.8 of 1200: both of the others go a week later


def test_a_cargo_that_arrives_now_and_one_that_waits():
    new = dict(uid=20, good=FOOD, qty=900.0, eta=100)
    old = _waiting(10, ICE, 1000.0, 90)
    for rows in ([0, 1], [1, 0]):
        t = Table([new, old], rows=rows)
        assert _who(t, "rows", 100) == ({20} if rows == [0, 1] else {10})  # the normal game: whoever has the lower row
        assert _who(t, "sent", 100) == _who(t, "ready", 100) == {10}


def test_the_two_orders_differ_when_the_later_one_reached_the_hub_first():
    t = Table([_waiting(10, ICE, 700.0, 99), _waiting(20, ICE, 700.0, 95)])  # 10 was sent earlier by a longer first leg
    assert _who(t, "sent", 100) == {10} and _who(t, "ready", 100) == {20}


def test_equal_weeks_and_exact_room():
    loads = [_waiting(u, ICE, 600.0, 95) for u in (13, 11, 12)]
    for order in ("sent", "ready"):  # 600 + 600 is all of 1200: the third waits, and it is the one sent last
        assert _who(Table(loads), order, 100) == {11, 12}
        assert _who(Table(loads, cap=(1e6, 1199.9)), order, 100) == {11}
        assert _who(Table(loads, cap=(1e6, 599.9)), order, 100) == set()


def test_the_classes_and_the_smaller_one_behind_stay_as_they_were():
    loads = [_waiting(1, ORE, 100.0, 50), _waiting(2, ORE, 5.0, 60), _waiting(8, ICE, 1000.0, 98), _waiting(9, FUEL, 195.0, 99)]
    for order in ORDERS:  # ore waits longest, yet ice and fuel go first; then the ore that still fits
        assert _who(Table(loads), order, 100) == {8, 9, 2}


def test_a_closed_window_and_a_blocked_leg_stay_closed():
    loads = [_waiting(1, ICE, 100.0, 50), _waiting(2, FOOD, 100.0, 51)]
    for order in ORDERS:
        shut = Table(loads, synodic=(1, 100), offset=(0, 50))
        assert shut.play(order, 100, 1) == Table(loads, synodic=(1, 100), offset=(0, 50)).play("rows", 100, 1)
        assert _who(shut, order, 100) == set()
        assert Table(loads, cap=(1e6, 0.0)).play(order, 100, 1) == ([], {1: -1, 2: -1})


def _made_up(rng, n=50):
    legs = 7
    loads = []
    for uid in rng.choice(np.arange(1, 10 * n), n, replace=False):
        path = tuple(int(x) for x in rng.integers(0, legs, rng.integers(1, 5)))
        hop = int(rng.integers(0, len(path)))
        wait = int(hop > 0 and rng.random() < 0.6)
        loads.append(dict(uid=int(uid), good=int(rng.choice([ICE, FUEL, FOOD, ORE, 41])), qty=float(rng.choice([20, 120, 300]) * (0.4 + 0.6 * rng.random())),
                          path=path, hop=hop, waiting=wait, eta=int(100 - rng.integers(0, 6) if wait else 100 + rng.integers(0, 9))))
    return Table(loads, cap=rng.choice([320.0, 420.0], legs), transit=rng.integers(1, 9, legs), synodic=rng.choice([1, 4, 26], legs),
                 offset=rng.integers(0, 26, legs), rows=rng.permutation(n + 10)[:n].tolist(), size=n + 10)


def test_rows_do_not_matter_any_more():
    rng, moved = np.random.default_rng(3), 0
    for _ in range(60):
        t = _made_up(rng)
        other = t.shuffled(rng)
        for order in ("sent", "ready"):
            assert t.play(order, 100, 150) == other.play(order, 100, 150)
            assert t.outlook(order, 100) == other.outlook(order, 100)
        moved += t.play("rows", 100, 150) != other.play("rows", 100, 150)
    assert moved > 30  # the normal rule: the same cargo in other rows boards in other weeks


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_the_outlook_is_what_then_happens(order):
    rng, crowded = np.random.default_rng(5), 0
    for _ in range(80):
        t = _made_up(rng)
        assert t.outlook(order, 100) == t.play(order, 100, 700)[1]
        crowded += t.play("rows", 100, 700) != t.play("sent", 100, 700)
    assert crowded > 30


def test_cargo_sent_later_delays_nobody_of_its_class_with_sent_only():
    """One reason to tell the orders apart: with "sent" an outlook once given to food, ice or fuel is not made worse by later cargo."""
    rng, worse = np.random.default_rng(9), dict.fromkeys(ORDERS, 0)
    for _ in range(150):
        t = _made_up(rng)
        free = int(np.flatnonzero(t.status == ESCROW_EMPTY)[rng.integers(0, 10)])
        plus = object.__new__(Table)
        plus.__dict__ = {k: v.copy() for k, v in t.__dict__.items()}
        plus.status[free], plus.uid[free], plus.good[free], plus.qty[free], plus.eta[free] = ESCROW_IN_TRANSIT, 9999, ICE, 290.0, 100
        plus.path[free, :3], plus.plen[free] = rng.integers(0, 7, 3), 3
        plus.edge[free] = plus.path[free, 0]
        for order in ORDERS:
            a, b = t.play(order, 100, 400)[1], plus.play(order, 100, 400)[1]
            first = {int(u) for u, g in zip(t.uid, t.good) if I.goes_first(int(g))}
            worse[order] += any(b[u] != w for u, w in a.items() if u in first)
    assert worse["sent"] == 0 and worse["ready"] > 0 and worse["rows"] > 0


# ------------------------------------------------------------------------------------------------ the real game
def _core(mode="BS", scenario="scenario_2035", seed=42):
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed, m5b_route_intake=mode)
    core.set_player_country(0)
    return core


def _step(core):
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
    core.step_week()


def _watch(core, weeks):
    """Play on: every boarding of a later leg and every landing as (week, uid, leg or "lands", amount), and the hash of every week."""
    real, seen, hashes = E.stage1_clear_escrows, [], []

    def stage1(st):
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        eta = st.escrow_eta_week.copy()
        flags = real(st)
        for i in live:
            if flags[i] or st.escrow_eta_week[i] != eta[i]:
                seen.append((int(st.current_week), int(st.escrow_cargo_id[i]), "lands" if flags[i] else int(st.escrow_current_hop[i]), float(st.escrow_qty[i])))
        return flags

    E.stage1_clear_escrows = stage1
    try:
        for _ in range(weeks):
            _step(core)
            hashes.append(core.state.compute_state_hash())
    finally:
        E.stage1_clear_escrows = real
    return sorted(seen, key=str), hashes


@pytest.mark.parametrize("mode", ["BS", "BR"])
def test_a_reloaded_game_boards_the_same_cargo_in_the_same_week(mode, tmp_path):
    core = _core(mode)
    for _ in range(90):
        _step(core)
    while not (core.state.escrow_waiting_window == 1).sum() > 5:
        _step(core)
    p = save_simulation(core, tmp_path / "s.sgs")
    back = load_simulation(p, experiment=context_of(core))
    assert R.mode_of(back.state) == mode and back.get_state_hash() == core.get_state_hash()
    a, b = _watch(core, 40), _watch(back, 40)
    assert a == b and sum(x[2] != "lands" for x in a[0]) > 20
    uids = [x[1] for x in a[0] if x[2] == "lands"]
    assert len(uids) == len(set(uids)) > 20  # nothing lands twice


@pytest.mark.parametrize("mode", ["B", "BS", "BR"])
def test_the_running_game_foresees_with_the_rule_it_boards_with(mode):
    """The table as it stands, nothing sent any more: the outlook of the market and stage 1 of the game itself, week after week."""
    core = _core(mode)
    for _ in range(150):
        _step(core)
    st = core.state
    st.current_week -= 1  # the outlook is asked during a week, about the weeks after it
    land, _booked = F.expected(st)
    st.current_week += 1
    want = {int(st.escrow_cargo_id[i]): int(land[i]) for i in np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)}
    waiting, got = int((st.escrow_waiting_window == 1).sum()), {}
    while (st.escrow_status == ESCROW_IN_TRANSIT).any():
        live = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        flags = E.stage1_clear_escrows(st)
        got |= {int(st.escrow_cargo_id[i]): int(st.current_week) for i in live if flags[i] == 1}
        st.current_week += 1
        assert st.current_week < 2000
    assert got == want and waiting > 5


@pytest.mark.parametrize("mode,scenario", [("BS", "scenario_2035"), ("BR", "scenario_2035"), ("BS", "scenario_1957"), ("BR", "scenario_1836")])
def test_goods_and_money_are_kept_and_the_game_is_the_same_twice(mode, scenario):
    core, n = _core(mode, scenario, 777), 150 if scenario == "scenario_2035" else 30
    st = core.state
    for _ in range(n):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        start, money = st.snapshot_all_goods(), st.total_system_money()
        core.step_week()
        gap = np.abs(st.snapshot_all_goods() - start - st.tick_goods_produced + st.tick_goods_consumed + st.tick_goods_lost)
        assert (gap <= 1e-9 * np.maximum(1.0, np.abs(start))).all()
        assert st.total_system_money() == pytest.approx(money + st.tick_money_minted - st.tick_money_burned, rel=1e-12)
        assert st.region_stockpile.min() >= -1e-9 and st.country_treasury.min() >= -1e-9
        assert (st.edge_capacity_used <= st.edge_capacity_max + 1e-2).all()
    again = _core(mode, scenario, 777)
    for _ in range(n):
        _step(again)
    assert again.get_state_hash() == core.get_state_hash()


def test_buyer_seller_and_money_of_a_cargo_are_not_touched():
    """The candidate changes when a cargo boards, never whose it is, what was paid or where it goes."""
    core = _core("BS")
    for _ in range(120):
        _step(core)
    st = core.state
    names = ("escrow_buyer_entity_id", "escrow_seller_entity_id", "escrow_amount_money", "escrow_good_id", "escrow_qty", "escrow_origin_region",
             "escrow_dest_region", "escrow_cargo_id", "escrow_path_edges", "escrow_path_len")
    before = {n: getattr(st, n).copy() for n in names}
    E.stage1_clear_escrows(st)
    for n in names:
        assert np.array_equal(before[n], getattr(st, n)), n


# ------------------------------------------------------------------------------------------------ OFF and B stay what they are
@pytest.mark.parametrize("mode", [None, "A", "B", "AB", "P", "BP"])
def test_the_other_games_never_come_near_the_new_code(mode, monkeypatch):
    monkeypatch.delenv(R.ENV_FLAG, raising=False)

    def no(*_a, **_k):
        raise AssertionError("another order was asked for")

    core = _core(mode)
    assert "boarding" not in core.state.m5b_route_intake and Q.order_of(core.state) == Q.ROWS
    monkeypatch.setattr(Q, "advance", no)
    for _ in range(3):
        _step(core)


# (scenario, mode) -> sha256 over 200 (1836: 60) weekly hashes, sha256 of the save, in untouched checkouts: OFF main 7f7f2ba, B R2 ada1ff2 (Linux)
OLD = {
    ("scenario_2035", "OFF"): ("f44617f7c77b0b85", "1c2e73a3b3872bfe"),
    ("scenario_1957", "OFF"): ("86a6ce1a75b46ad9", "afec65060340e98e"),
    ("scenario_1836", "OFF"): ("5beb03485ee6dde6", "e0364115f92ad2c3"),
    ("scenario_2035", "B"): ("d40511a06efe7547", "361b2b75b159c50a"),
    ("scenario_1957", "B"): ("8eb78c64badd49b5", "2ba4d044c9671bd5"),
    ("scenario_1836", "B"): ("35b1686489044efb", "c024acab26d7351e"),
}


@pytest.mark.skipif(sys.platform != "linux", reason="measured on Linux")
@pytest.mark.parametrize("case", sorted(OLD), ids="-".join)
def test_off_is_main_and_b_is_r2(case, tmp_path):
    core, every = _core(case[1] if case[1] != "OFF" else False, case[0]), hashlib.sha256()
    for _ in range(200 if case[0] != "scenario_1836" else 60):
        _step(core)
        every.update(core.state.compute_state_hash().encode())
    save = hashlib.sha256(Path(save_simulation(core, tmp_path / "x.sgs")).read_bytes()).hexdigest()
    assert (every.hexdigest()[:16], save[:16]) == OLD[case]


# ------------------------------------------------------------------------------------------------ switch and saves
def test_never_on_by_itself_each_its_own_word_and_never_with_a_or_p(monkeypatch):
    monkeypatch.delenv(R.ENV_FLAG, raising=False)
    assert _core(None).state.m5b_route_intake == {}
    for word in ("S", "R", "AS", "ABS", "BPS", "BSR", "bs"):
        with pytest.raises(R.RouteIntakeError):
            _core(word)
    for word, order in R.BOARDING.items():
        monkeypatch.setenv(R.ENV_FLAG, word)
        st = _core(None).state
        assert R.mode_of(st) == word and st.m5b_route_intake["boarding"] == order and R.inbound_on(st) and not R.prestock_on(st)


@pytest.mark.parametrize("change", [{"boarding": "rows"}, {"boarding": True}, {"boarding": ["sent"]}, {"prestock": True}, {"inbound": False},
                                    {"latest_price": True}, {"more": True}])
def test_a_damaged_block_is_refused(change):
    st = _core("BS").state
    with pytest.raises(R.RouteIntakeError):
        R.decode(dict(st.m5b_route_intake) | change, st)


def test_no_other_session_opens_or_overwrites_these_saves(tmp_path):
    games = {m: _core(m) for m in ("", "B", "BP", "BS", "BR")}
    kinds = {m: K.kind_of(c) for m, c in games.items()}
    paths = {m: save_simulation(c, tmp_path / f"{m or 'normal'}.sgs") for m, c in games.items()}
    assert len({k.file_suffix for k in kinds.values()}) == 5
    for a in games:
        assert K.look(paths[a]).kind == kinds[a]
        for b in games:
            assert (K.overwrite_refusal(paths[b], kinds[a]) == "") == (a == b), (a, b)
            if a != b and b:
                with pytest.raises(SaveLoadError):
                    load_simulation(paths[b], experiment=context_of(games[a]))
