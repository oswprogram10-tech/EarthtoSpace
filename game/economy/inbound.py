"""ETS-M5B-P1-INBOUND-AWARE-COMPARISON-R1: an experiment, OFF by default, adopted by nothing (switch: game/space/supply_trial.py,
modes "P1", "P1A", "P1B", "P1AB"). OFF: the market stage takes exactly its old path.

Trade between two markets asks "how much room is in that store today?" and sends as much again every week until the first load
lands. With P1 it asks "how much room will be left when THIS load lands?" and nothing else changes: who may sell, what it
costs, how long it takes, what a leg, a store or the cargo table holds, who goes first, what is really used and paid.

  coming   every cargo in flight to that store, once per permanent cargo id, at the week the existing cargo rule
           (economy.escrow: windows, waiting, shared leg capacity) really lands it; cargo that rule loses is not counted;
           a load sent earlier in the same week, by the refill orders or another route, is counted at once; the load asked about
           itself queues behind all of these on every leg after its first
  used     week by week in the order of the tick: what the facilities and residents there ordered this week (residents and
           industry stop at a fifth of the store, as in the market), what is made there with last week's inputs, what the
           building sites there still need, at the pace of their own plans
  room     what fits every week from that landing on, so no cargo already on its way is pushed out either; if the store runs dry
           before a later cargo, the load is used up in that gap and the later cargo does not take its room away

A place without a store for that good (limit 0; the market takes "room for 1000" there) is served when today's rule picks it, never
because the stores with a limit will be full: the first runs sent 1000 t of grain a week to an asteroid that way.

Not foreseen: rockets, sales onward to other regions, buildings not ordered yet. Civil goods have no store and are untouched.

Working on this file: the market kernel (economy.market) compiles these functions into itself and numba notices only changes of
market.py, so remove game/economy/__pycache__/market.*.nb? after editing here, or the old arithmetic keeps running.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit

from game.core.constants import (
    ESCROW_DELIVERED, ESCROW_IN_TRANSIT, STOCKPILE_COUNT, STOCKPILE_OFFSET, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START, TIER_LIFE_SUPPORT,
)
from game.economy.escrow import _phase_penalty_escrow, _stage1_advance_multihop_and_mark

WINDOW_CLOSED = 0.35  # existing rule (economy.escrow, economy.market)
PASSES = 40           # loads tried per question; one or two are enough unless a building site is waiting
KEEP = 0.20           # existing rule (economy.market): residents and industry cannot draw a store below a fifth


@njit(fastmath=False, cache=True)
def goes_first(gid):
    """1 if the existing cargo rule (economy.escrow) lets this good board a crowded leg before the others, else 0."""
    return 1 if gid == 47 or gid == 48 or gid == 49 or gid == 50 or gid == 52 or gid == 57 or gid == 58 else 0


@njit(fastmath=False, cache=True)
def landing_of(load, gid, week, path, plen, transit, synodic, offset, cap_max, booked, book):
    """Week a ``load`` leaving now lands: after the first leg it waits for an open window and for room behind the cargo already
    expected on that leg. ``booked[first][weeks from now][leg]``: what boards there, 0 all goods, 1 only those that go first.
    ``book`` = 1: it was sent, so its places are taken for whoever asks next."""
    first = goes_first(gid)
    t = week + max(1, int(transit[int(path[0])]))
    for k in range(1, plen):
        e = int(path[k])
        cap = float(cap_max[e])
        last = week + booked.shape[1] + max(1, int(synodic[e]))  # nobody is expected any more after ``booked``
        while t < last:
            taken = booked[first, t - week, e] if t - week < booked.shape[1] else 0.0
            if _phase_penalty_escrow(t, int(offset[e]), int(synodic[e])) < WINDOW_CLOSED and (taken <= 0.0 or taken + load <= cap):
                break
            t += 1
        if book != 0 and t - week < booked.shape[1]:
            booked[0, t - week, e] += load
            if first != 0:
                booked[1, t - week, e] += load
        t += max(1, int(transit[e]))
    return t


@njit(fastmath=False, cache=True)
def put_in_order(first, after, land, r, sp, row):
    """Add a cargo to the list of store [r, sp]: ``first`` row, then ``after`` each row, by landing week and then as they were sent."""
    k, before = int(first[r, sp]), -1
    while k >= 0 and land[k] <= land[row]:
        k, before = int(after[k]), k
    after[row] = k
    if before < 0:
        first[r, sp] = row
    else:
        after[before] = row


@njit(fastmath=False, cache=True)
def _use(level, cap, util, other):
    """A week's use: the plants down to nothing, industry and residents down to a fifth."""
    level -= min(level, util)
    if level > KEEP * cap:
        level = max(KEEP * cap, level - other)
    return level


@njit(fastmath=False, cache=True)
def _thrown_away(load, lands, week, row, after, land, qty, stock, cap, util, other, made, site, left):
    """What is thrown away only because of ``load``: the store is followed week by week as it goes without the load and, from
    ``lands`` on, as it goes with it. A load used up before the next cargo lands (a store that would have run dry) keeps its
    room even if that next cargo fills the store."""
    level, t, k = stock, week, row
    full, full_left, lost = 0.0, 0.0, 0.0           # the store with the load
    while True:
        if t >= lands and (k < 0 or lost >= load or (full == level and full_left == left)):
            return lost
        nxt = lands if t < lands else int(land[k])
        if k >= 0 and land[k] < nxt:
            nxt = int(land[k])
        if nxt <= t:
            nxt = t + 1
        while t < nxt:
            level_0, left_0, full_0, full_left_0 = level, left, full, full_left
            # production of the week that is running, then the building sites
            if t >= lands:
                lost += max(0.0, full + made - cap) - max(0.0, level + made - cap)
                full = min(cap, full + made)
                take = min(full, min(site, full_left))
                full -= take
                full_left -= take
            level = min(cap, level + made)
            take = min(level, min(site, left))
            level -= take
            left -= take
            t += 1
            if t == nxt:
                break
            level = _use(level, cap, util, other)   # nothing landed: the next week's use
            if t > lands:
                full = _use(full, cap, util, other)
            if level == level_0 and left == left_0 and full == full_0 and full_left == full_left_0:
                t = nxt - 1                         # nothing moves any more until the next cargo
        while k >= 0 and land[k] <= t:
            q = qty[k]
            if t > lands:
                lost += max(0.0, full + q - cap) - max(0.0, level + q - cap)
                full = min(cap, full + q)
            level = min(cap, level + q)
            k = int(after[k])
        if t == lands:
            full, full_left, lost = min(cap, level + load), left, max(0.0, level + load - cap)
        level = _use(level, cap, util, other)
        if t >= lands:
            full = _use(full, cap, util, other)


@njit(fastmath=False, cache=True)
def room_when_landing(lands, week, row, after, land, qty, stock, cap, util, other, made, site, left):
    """What the store can still take from a load landing in week ``lands``, asked in the market stage of ``week`` after its use: the
    largest load because of which nothing is thrown away, neither its own part nor somebody else's."""
    load = cap
    for _ in range(PASSES):
        lost = _thrown_away(load, lands, week, row, after, land, qty, stock, cap, util, other, made, site, left)
        load -= lost
        if load <= 0.0 or lost <= 1e-9:
            return max(0.0, load)
        if other <= 0.0 and min(site, left) <= 0.0:
            return load     # plants alone use a smaller load in the same weeks: exact at once
    return 0.0              # what a smaller load no longer brings to a building site or to residents, a later cargo does: ask again


@njit(fastmath=False, cache=True)
def load_that_fits(load, week, path, plen, transit, synodic, offset, cap_max, booked, gid, row, after, land,
                   qty, stock, cap, util, other, made, site, left):
    """The part of ``load`` the store can take when that part lands (a smaller load may find a place on a crowded leg sooner)."""
    lands = -1
    for _ in range(3):
        at = landing_of(load, gid, week, path, plen, transit, synodic, offset, cap_max, booked, 0)
        if at == lands:
            return load
        lands = at
        load = min(load, room_when_landing(lands, week, row, after, land, qty, stock, cap,
                                           util, other, made, site, left))
        if load < 1e-6:
            return 0.0
    return load


@njit(fastmath=False, cache=True)
def _weeks_ahead(week, last, status, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, landed, booked):
    """Run the existing cargo rule week by week. ``landed`` gets the week a cargo is accepted at its destination (-1: lost, or
    ``last`` + 1: still queueing then), ``booked`` what boards each leg each week, counted from the week before ``week``."""
    n = status.shape[0]
    used, flags = np.zeros_like(cap_max), np.zeros(n, dtype=np.int8)
    landed[:] = last + 1
    t = week
    while t <= last:
        used[:] = 0.0
        was = eta.copy()
        _stage1_advance_multihop_and_mark(t, status, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset,
                                          cap_max, used, flags)
        nxt = last + 1
        for i in range(n):
            if status[i] != ESCROW_IN_TRANSIT:
                continue
            if flags[i] != 0:
                landed[i] = t if flags[i] == 1 else -1
                status[i] = ESCROW_DELIVERED  # done: the rule above looks at cargo in flight only
                continue
            if eta[i] != was[i]:  # it has just boarded a leg
                booked[0, t - week + 1, edge[i]] += qty[i]
                if goes_first(good[i]) != 0:
                    booked[1, t - week + 1, edge[i]] += qty[i]
            nxt = min(nxt, t + 1 if waiting[i] == 1 else max(t + 1, int(eta[i])))
        t = nxt


@dataclass(slots=True)
class Ahead:
    """What the market kernel needs; ``on`` = 0: nothing is read."""

    on: int
    land: np.ndarray    # int64 [cargo row] landing week, -1 not counted
    first: np.ndarray   # int64 [region, store] row of the first cargo to land there, -1 none
    after: np.ndarray   # int64 [cargo row] row of the next one for the same store, -1 none
    util: np.ndarray    # float64 [region, store] weekly use of power, cooling and life support plants
    other: np.ndarray   # float64 [region, store] weekly use of industry and residents
    made: np.ndarray    # float64 [region, store] weekly production there
    site: np.ndarray    # float64 [region, store] weekly need of the building sites there
    left: np.ndarray    # float64 [region, store] all they still need
    lead: np.ndarray    # int64 [goes first, region, region] scratch: landing of a small load by the ordinary path, 0 = not asked yet
    booked: np.ndarray  # float64 [goes first, weeks from now, leg] what boards there


_OFF = Ahead(0, np.zeros(1, np.int64), np.zeros((1, 1), np.int64), np.zeros(1, np.int64), *(np.zeros((1, 1)) for _ in range(5)), np.zeros((1, 1, 1), np.int64), np.zeros((1, 1, 1)))


def expected(state) -> tuple[np.ndarray, np.ndarray]:
    """Per cargo row the week the cargo lands, or -1 (no cargo, lost, or a second row under an id already counted), and what boards
    each leg in each week from now (``Ahead.booked``). Cargo still queueing for a leg at the end of the weeks looked at stays on
    its way, at that end: it is not forgotten."""
    out, n_e = np.full(state.escrow_status.shape[0], -1, dtype=np.int64), int(state.edge_transit_weeks.shape[0])
    at = np.flatnonzero(state.escrow_status == ESCROW_IN_TRANSIT)
    if at.size == 0:
        return out, np.zeros((2, 1, n_e))
    _ids, first = np.unique(state.escrow_cargo_id[at], return_index=True)
    at = at[np.sort(first)]
    path = state.escrow_path_edges[at].copy()
    slow = state.edge_transit_weeks.astype(np.int64) + 4 * state.edge_synodic_weeks.astype(np.int64) + 1
    first_week = int(state.current_week) + 1
    last = first_week + int(np.where(path >= 0, slow[path], 0).sum(axis=1).max())
    landed, booked = np.empty(at.size, dtype=np.int64), np.zeros((2, last - first_week + 2, n_e))
    _weeks_ahead(first_week, last, state.escrow_status[at].copy(), state.escrow_good_id[at].copy(), state.escrow_eta_week[at].copy(),
                 state.escrow_edge_id[at].copy(), state.escrow_qty[at].copy(), path, state.escrow_path_len[at].copy(),
                 state.escrow_current_hop[at].copy(), state.escrow_waiting_window[at].copy(), state.edge_transit_weeks,
                 state.edge_synodic_weeks, state.edge_window_offset, state.edge_capacity_max, landed, booked)
    out[at] = landed
    return out, booked


def landing_weeks(state) -> np.ndarray:
    return expected(state)[0]


def weekly_use(state) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(plants, industry and residents, made, building sites a week, building sites in all), each [region, store]. Read only."""
    st, shape = state, (int(state.region_id.shape[0]), STOCKPILE_COUNT)
    util, other, made, site, left = (np.zeros(shape) for _ in range(5))
    works = (st.bldg_is_bankrupt == 0) & (st.bldg_level > 0)
    # made: the production stage's own formula (economy.production) with last week's input shortage; bldg_prev_tick_actual_output
    # is no help, that stage leaves it at 0 for every good that goes into a store
    scale = (st.bldg_level * st.bldg_employment_ratio.astype(np.float64) * st.bldg_efficiency * st.bldg_min_input_ratio * (st.bldg_throttle > 1e-6))
    for ids, q, into in ((st.bldg_in_good_ids, st.bldg_submitted_in_qty, None), (st.bldg_out_good_ids, st.bldg_out_qty_per_lvl * scale[:, None], made)):
        b, k = np.nonzero((ids >= STRATEGIC_MARKET_START) & (ids < STRATEGIC_MARKET_END) & (q > 0.0) & works[:, None])
        r, sp = st.bldg_region_id[b].astype(np.int64), ids[b, k].astype(np.int64) - STOCKPILE_OFFSET
        plant = st.bldg_tier[b] <= TIER_LIFE_SUPPORT
        if into is None:
            np.add.at(util, (r[plant], sp[plant]), q[b, k][plant])
            np.add.at(other, (r[~plant], sp[~plant]), q[b, k][~plant])
        else:
            np.add.at(into, (r, sp), q[b, k])
    p, g = np.nonzero((st.pop_size > 0)[:, None] & (st.pop_order_good_qty[:, STRATEGIC_MARKET_START:STRATEGIC_MARKET_END] > 0.0))
    g = g + STRATEGIC_MARKET_START
    np.add.at(other, (st.pop_region_id[p].astype(np.int64), g - STOCKPILE_OFFSET), st.pop_order_good_qty[p, g])
    for q in st.construction_queue:
        r, c = int(q["region_id"]), int(q["country_id"])
        if not 0 <= r < shape[0] or int(st.region_owner_country_id[r]) != c or int(st.country_construction_paused[c]) == 1 and int(q.get("priority_slot", 1)) > 0:
            continue
        weeks = max(1, int(q["min_weeks"]) - int(q["weeks_elapsed"]))
        for key in sorted(q.get("materials_remaining", {}), key=int):
            if STRATEGIC_MARKET_START <= int(key) < STRATEGIC_MARKET_END:
                need = max(0.0, float(q["materials_remaining"][key]))
                left[r, int(key) - STOCKPILE_OFFSET] += need
                site[r, int(key) - STOCKPILE_OFFSET] += need / weeks
    return util, other, made, site, left


def look_ahead(state) -> Ahead:
    """Just before the market kernel runs: what is on its way and what each store will use. Reads the state, changes nothing."""
    from game.space.supply_trial import counts_inbound  # lazy: game.space imports this package

    if not counts_inbound(state):
        return _OFF
    land, booked = expected(state)
    store = (state.escrow_good_id >= STRATEGIC_MARKET_START) & (state.escrow_good_id < STRATEGIC_MARKET_END)
    rows = np.flatnonzero((land >= 0) & store)
    n_r = int(state.region_id.shape[0])
    first, after = np.full((n_r, STOCKPILE_COUNT), -1, dtype=np.int64), np.full(land.shape[0], -1, dtype=np.int64)
    for i in rows[np.argsort(land[rows], kind="stable")[::-1]].tolist():  # from the last to land to the first
        r, sp = int(state.escrow_dest_region[i]), int(state.escrow_good_id[i]) - STOCKPILE_OFFSET
        after[i], first[r, sp] = first[r, sp], i
    return Ahead(1, land, first, after, *weekly_use(state), np.zeros((2, n_r, n_r), dtype=np.int64), booked)

