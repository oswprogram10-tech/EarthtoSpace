"""ETS-M5B-ROUTE-INTAKE-R2: rule B (``economy.inbound``) with less repeated work and the SAME answers, bit for bit.

``economy.inbound`` stays as it is: it is the definition, and the tests compare every function here with it. What is saved, from
the profile of 1836 (one week: 4,948 questions "how much room will there be?", 9,801 stores followed week by week):

  weekly_use   the same sums in the same order in compiled loops instead of numpy index lists
  foresee      cargo on its last leg takes no more places on any leg and lands when it is due, so it is not run through the cargo
               rule week by week; all other cargo still goes through the cargo rule itself, windows and shared legs included
  line_up      sorts only the cargo that goes into a store
  what_fits    unchanged, asks the ``foresee`` of this file
  (economy.market) a pair of regions is not asked for its room if even an empty store could not make it the best pair, and an answer
               is kept while nothing that it depends on has changed

NOT saved on purpose: the week a small load would land (``in_lead``) is still asked at the very moment the old code asked it. It is
kept for the rest of the week and depends on what had left until then, so asking later would change decisions.

Working on this file: remove game/economy/__pycache__/market.*.nb? after editing here (see ``economy.inbound``).
"""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import (
    ESCROW_EMPTY, ESCROW_IN_TRANSIT, STOCKPILE_COUNT, STOCKPILE_OFFSET, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START, TIER_LIFE_SUPPORT,
)
from game.economy.boarding import ROWS, order_of, weeks_ahead
from game.economy.inbound import Ahead, _board, _weeks_ahead, landing_of, load_that_fits, room_when_landing


@njit(fastmath=False, cache=True)
def foresee(week, status, cargo_id, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, by=ROWS):
    """``inbound.foresee``, the same two results; ``by``: the order of boarding (economy.boarding), ROWS in every game but the R3 candidates."""
    out = np.full(status.shape[0], -1, dtype=np.int64)
    at = np.flatnonzero(status == ESCROW_IN_TRANSIT)
    by_id = at[np.argsort(cargo_id[at], kind="mergesort")]
    again = np.zeros(status.shape[0], dtype=np.int8)
    for k in range(1, by_id.size):
        if cargo_id[by_id[k]] == cargo_id[by_id[k - 1]]:
            again[by_id[k]] = 1
    at = at[again[at] == 0]
    if at.size == 0:
        return out, np.zeros((2, 1, cap_max.shape[0]), dtype=np.float32)
    weeks, stuck = 0, np.zeros(at.size, dtype=np.int8)
    for k in range(at.size):
        i, slow = at[k], 0
        for h in range(path.shape[1]):
            e = int(path[i, h])
            if e < 0:
                continue
            slow += int(transit[e]) + 4 * int(synodic[e]) + 1
            if h >= int(hop[i]) + (0 if waiting[i] == 1 else 1) and qty[i] - 1e-9 > cap_max[e]:
                stuck[k] = 1
        weeks = max(weeks, slow)
    # on the last leg: it boards nothing any more, so nobody else feels it, and its week is known
    rest = np.ones(at.size, dtype=np.bool_)
    for k in range(at.size):
        i = at[k]
        h, lands = int(hop[i]), max(week + 1, int(eta[i]))
        if waiting[i] == 1 or h + 1 < max(1, int(plen[i])) or lands > week + 1 + weeks:
            continue
        e = int(path[i, h]) if 0 <= h < path.shape[1] and path[i, h] >= 0 else int(edge[i])
        out[i] = -1 if e >= 0 and cap_max[e] <= 0.0 else lands
        rest[k] = False
    at, stuck = at[rest], stuck[rest]
    if at.size == 0:
        return out, np.zeros((2, weeks + 2, cap_max.shape[0]), dtype=np.float32)
    while True:
        last = week + 1 + weeks
        landed, booked = np.empty(at.size, dtype=np.int64), np.zeros((2, weeks + 2, cap_max.shape[0]), dtype=np.float32)
        if by == ROWS:
            _weeks_ahead(week + 1, last, status[at], good[at], eta[at], edge[at], qty[at], path[at], plen[at], hop[at], waiting[at],
                         transit, synodic, offset, cap_max, landed, booked)
        else:
            weeks_ahead(by, week + 1, last, status[at], cargo_id[at], good[at], eta[at], edge[at], qty[at], path[at], plen[at], hop[at],
                        waiting[at], transit, synodic, offset, cap_max, landed, booked)
        if not ((landed > last) & (stuck == 0)).any():
            break
        weeks *= 2
    for k in range(at.size):
        out[at[k]] = landed[k]
    return out, booked


@njit(fastmath=False, cache=True)
def line_up(land, dest, good, first, after):
    """``inbound.line_up``, the same lists."""
    first[:] = -1
    after[:] = -1
    rows = np.flatnonzero((land >= 0) & (good >= STRATEGIC_MARKET_START) & (good < STRATEGIC_MARKET_END))
    order = rows[np.argsort(land[rows], kind="mergesort")]
    for k in range(order.size - 1, -1, -1):
        i = order[k]
        r, sp = int(dest[i]), int(good[i]) - STOCKPILE_OFFSET
        after[i] = first[r, sp]
        first[r, sp] = i


@njit(fastmath=False, cache=True)
def what_fits(load, dest, gid, week, hops, plen, status, cargo_id, good, eta, edge, qty, path, path_len, hop, waiting, dests,
              transit, synodic, offset, cap_max, booked, first, after, land, stock, cap, util, other, made, site, left, by=ROWS):
    """``inbound.what_fits`` word for word; ``foresee`` and ``line_up`` are the ones above."""
    sp = gid - STOCKPILE_OFFSET
    load = load_that_fits(load, week, hops, plen, transit, synodic, offset, cap_max, booked, gid, first[dest, sp], after, land,
                          qty, stock, cap, util, other, made, site, left)
    if load <= 0.0 or _board(load, gid, week, hops, plen, transit, synodic, offset, cap_max, booked, 0)[1] == 0:
        return load
    row = -1
    for i in range(status.shape[0]):  # as dispatch_escrow_cargo_numba (economy.escrow) picks it
        if status[i] == ESCROW_EMPTY:
            row = i
            break
    if row < 0:
        for i in range(status.shape[0]):
            if status[i] != ESCROW_IN_TRANSIT:
                row = i
                break
    if row < 0:
        return load  # no row, no cargo: refused by that function
    status, cargo_id, good, eta, edge, qty = status.copy(), cargo_id.copy(), good.copy(), eta.copy(), edge.copy(), qty.copy()
    path, path_len, hop, waiting = path.copy(), path_len.copy(), hop.copy(), waiting.copy()
    cargo_id[row] = cargo_id.max() + 1
    status[row], good[row], eta[row], edge[row] = ESCROW_IN_TRANSIT, gid, week + max(1, int(transit[int(hops[0])])), hops[0]
    path_len[row], hop[row], waiting[row] = plen, 0, 0
    for k in range(path.shape[1]):
        path[row, k] = hops[k] if k < plen else -1
    first, after = np.empty_like(first), np.empty_like(after)
    for _ in range(landing_of(load, gid, week, hops, plen, transit, synodic, offset, cap_max, booked) - week + 1):
        qty[row] = load
        lands, _booked = foresee(week, status, cargo_id, good, eta, edge, qty, path, path_len, hop, waiting, transit, synodic, offset, cap_max, by)
        at = int(lands[row])
        if at < 0:
            return 0.0
        lands[row] = -1
        line_up(lands, dests, good, first, after)
        room = room_when_landing(at, week, first[dest, sp], after, lands, qty, stock, cap, util, other, made, site, left)
        if room >= load:
            return load
        load = room
        if load < 1e-6:
            return 0.0
    return 0.0


@njit(fastmath=False, cache=True)
def _facilities_and_people(level, emp, eff, min_in, bankrupt, throttle, tier, region, in_ids, in_q, out_ids, out_q, pop_size, pop_region,
                           pop_q, util, other, made):
    """The sums of ``inbound.weekly_use`` over facilities and residents: every store adds the same numbers in the same order."""
    for b in range(level.shape[0]):
        if bankrupt[b] != 0 or level[b] <= 0:
            continue
        r = int(region[b])
        scale = float(level[b]) * float(emp[b]) * float(eff[b]) * float(min_in[b]) * (1.0 if throttle[b] > np.float32(1e-6) else 0.0)
        for k in range(in_ids.shape[1]):
            if STRATEGIC_MARKET_START <= in_ids[b, k] < STRATEGIC_MARKET_END and in_q[b, k] > 0.0:
                if tier[b] <= TIER_LIFE_SUPPORT:
                    util[r, in_ids[b, k] - STOCKPILE_OFFSET] += in_q[b, k]
                else:
                    other[r, in_ids[b, k] - STOCKPILE_OFFSET] += in_q[b, k]
        for k in range(out_ids.shape[1]):
            if STRATEGIC_MARKET_START <= out_ids[b, k] < STRATEGIC_MARKET_END:
                q = out_q[b, k] * scale
                if q > 0.0:
                    made[r, out_ids[b, k] - STOCKPILE_OFFSET] += q
    for p in range(pop_size.shape[0]):
        if pop_size[p] > 0:
            r = int(pop_region[p])
            for g in range(STRATEGIC_MARKET_START, STRATEGIC_MARKET_END):
                if pop_q[p, g] > 0.0:
                    other[r, g - STOCKPILE_OFFSET] += pop_q[p, g]


def weekly_use(state) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """``inbound.weekly_use``, the same five tables. Read only."""
    st, shape = state, (int(state.region_id.shape[0]), STOCKPILE_COUNT)
    util, other, made, site, left = (np.zeros(shape) for _ in range(5))
    _facilities_and_people(st.bldg_level, st.bldg_employment_ratio, st.bldg_efficiency, st.bldg_min_input_ratio, st.bldg_is_bankrupt,
                           st.bldg_throttle, st.bldg_tier, st.bldg_region_id, st.bldg_in_good_ids, st.bldg_submitted_in_qty,
                           st.bldg_out_good_ids, st.bldg_out_qty_per_lvl, st.pop_size, st.pop_region_id, st.pop_order_good_qty,
                           util, other, made)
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


def expected(state) -> tuple[np.ndarray, np.ndarray]:
    """``foresee`` for the state, in the order of boarding of this game."""
    st = state
    return foresee(int(st.current_week), st.escrow_status, st.escrow_cargo_id, st.escrow_good_id, st.escrow_eta_week, st.escrow_edge_id,
                   st.escrow_qty, st.escrow_path_edges, st.escrow_path_len, st.escrow_current_hop, st.escrow_waiting_window,
                   st.edge_transit_weeks, st.edge_synodic_weeks, st.edge_window_offset, st.edge_capacity_max, order_of(st))


def look_ahead(state) -> Ahead:
    """``inbound.look_ahead``, the same tables. Reads the state, changes nothing."""
    st = state
    land, booked = expected(st)
    n_r = int(st.region_id.shape[0])
    first, after = np.empty((n_r, STOCKPILE_COUNT), dtype=np.int64), np.empty(land.shape[0], dtype=np.int64)
    line_up(land, st.escrow_dest_region, st.escrow_good_id, first, after)
    return Ahead(2, land, first, after, *weekly_use(st), np.zeros((2, n_r, n_r), dtype=np.int64), booked)
