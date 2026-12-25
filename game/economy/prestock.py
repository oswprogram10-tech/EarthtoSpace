"""Rule A of ETS-M5B-ROUTE-INTAKE-COMPARE-R1: paid stock laid in before the weeks in which nothing can land. OFF by default.

Today a space store is refilled when stock + everything on its way falls below a level (``orders.space_reorder_levels``). That sum
does not ask WHEN the cargo lands. Psyche had 11,867 ice on its way and an empty store of 2,500 for 16 weeks: the cargo waited for
the next window, and then most of it did not fit. Rule A asks, every week, for every strategic good a space region uses:

  1  who can send it now: of the region's lawful sources (same owner or market, as in the refill order) the one with the most to
     spare above what it must keep; its first leg must be open and have room
  2  when would a load leaving now really land: the existing cargo rule, with the cargo already on its way (``economy.inbound``)
  3  until when can later loads still follow it week by week, and in which week does the first one after that pause land: from the
     real windows of every leg of that path
  4  what will be missing from (2) until (3): this week's real orders, week by week, less the store, its own production and every
     cargo that has really left, each at the week it lands and only as far as it fits
  5  as much of that as one cargo can carry (the smallest leg of the path), still lands before (3) and fits into the store when it
     lands; the rest is asked about again next week, when this load has left and is counted

and raises the region's own refill order to that amount if it was smaller. It never lowers an order. Everything after that is the
existing refill order: the same sources and what they keep, the same order among regions, price, freight, treasury, leg capacity.
A wish is not cargo: it counts for nothing until a load has left and has its permanent cargo id, and is worked out anew each week.

No number of our own: no safety margin, no minimum load, no growth of the demand (candidates, not applied: report, section 9).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit

from game.core.constants import STOCKPILE_OFFSET, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START
from game.economy.inbound import KEEP, PASSES, WINDOW_CLOSED, Ahead, _use, landing_of, room_when_landing
from game.economy.escrow import _phase_penalty_escrow

# why a store got no order from rule A (``Plan.reason``)
NOTHING_USED, NO_PAUSE, COVERED, ORDERED, PARTLY, NO_SOURCE, WINDOW, CAPACITY, TOO_LATE, STORE_FULL = range(10)
REASONS = ("nothing_used", "no_pause", "covered", "ordered", "partly", "no_source", "window", "capacity", "too_late", "store_full")


@njit(fastmath=False, cache=True)
def landing_slots(week, last, path, plen, transit, synodic, offset):
    """[0 .. last - week]: 1 where a load that leaves in ``week`` or later can land if no leg is full."""
    out = np.zeros(last - week + 1, dtype=np.int8)
    for d in range(week, last + 1):
        t = d
        for k in range(plen):
            e = int(path[k])
            while t <= last and _phase_penalty_escrow(t, int(offset[e]), int(synodic[e])) >= WINDOW_CLOSED:
                if k == 0:
                    t = last + 1  # it does not leave in week d; a later d speaks for itself
                t += 1
            t += max(1, int(transit[e]))
            if t > last:
                break
        if t <= last:
            out[t - week] = 1
    return out


@njit(fastmath=False, cache=True)
def pause_after(lands, week, slots):
    """(last week of the unbroken run of landings that goes on from ``lands``, first landing after the pause); -1, -1: no pause
    in the weeks looked at."""
    end = lands - week
    while end + 1 < slots.shape[0] and slots[end + 1] != 0:
        end += 1
    for k in range(end + 2, slots.shape[0]):
        if slots[k] != 0:
            return week + end, week + k
    return -1, -1


@njit(fastmath=False, cache=True)
def missing(load, lands, until, week, row, after, land, qty, stock, cap, util, other, made, site, left):
    """What plants, industry and residents ask for in the weeks ``lands`` .. ``until`` - 1 and do not get, with ``load`` landing in
    ``lands``. ``stock``: after this week's use. The order within a week is the tick's (see ``inbound._thrown_away``)."""
    level, k, short = stock, row, 0.0
    for t in range(week + 1, until):
        level = min(cap, level + made)
        take = min(level, min(site, left))
        level -= take
        left -= take
        while k >= 0 and land[k] <= t:
            level = min(cap, level + qty[k])
            k = int(after[k])
        if t == lands:
            level = min(cap, level + load)
        if t >= lands:
            got = min(level, util)
            short += util - got + other - min(other, max(0.0, level - got - KEEP * cap))
        level = _use(level, cap, util, other)
    return short


@njit(fastmath=False, cache=True)
def load_needed(lands, until, room, week, row, after, land, qty, stock, cap, util, other, made, site, left):
    """The smallest load landing in ``lands``, at most ``room``, that helps as much as one of ``room`` would: nothing is missing
    before ``until``, or what is missing would be missing anyway (the store is full by then, or a later cargo comes too late)."""
    args = (lands, until, week, row, after, land, qty, stock, cap, util, other, made, site, left)
    least = missing(room, *args) + 1e-6
    load = 0.0
    for _ in range(PASSES):
        short = missing(load, *args) - least
        if short <= 0.0 or load >= room:
            return load
        load = min(room, load + short + 1e-6)  # one unit more never covers more than one unit: from below, never too much
    lo, hi = load, room                 # residents take only a part of each unit: narrow it down
    for _ in range(PASSES):
        mid = 0.5 * (lo + hi)
        if missing(mid, *args) <= least:
            hi = mid
        else:
            lo = mid
    return hi


@njit(fastmath=False, cache=True)
def largest_in_time(load, until, gid, week, path, plen, transit, synodic, offset, cap_max, booked):
    """The largest part of ``load`` that still lands before ``until``: a smaller load finds a place on a crowded leg sooner."""
    if landing_of(load, gid, week, path, plen, transit, synodic, offset, cap_max, booked) < until:
        return load
    lo, hi = 0.0, load
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        if landing_of(mid, gid, week, path, plen, transit, synodic, offset, cap_max, booked) < until:
            lo = mid
        else:
            hi = mid
    return lo


@njit(fastmath=False, cache=True)
def plan_kernel(week, space, owner, market, stock, stock_max, keep, reg_hops, reg_len, transit, synodic, offset, cap_max, cap_used,
                land, first, after, util, other, made, site, left, booked, escrow_qty):
    """Per [region, strategic good]: the load, why (``REASONS``), its landing week, the first landing after the pause, the source."""
    n_r, n_g = space.shape[0], STRATEGIC_MARKET_END - STRATEGIC_MARKET_START
    load, reason = np.zeros((n_r, n_g)), np.zeros((n_r, n_g), dtype=np.int8)
    lands_at, until_at, source = np.full((n_r, n_g), -1, np.int64), np.full((n_r, n_g), -1, np.int64), np.full((n_r, n_g), -1, np.int64)
    for r in range(n_r):
        if space[r] == 0:
            continue
        slots, slots_of, slots_last = np.zeros(1, dtype=np.int8), -1, -1
        for g in range(n_g):
            sp, gid = g + STRATEGIC_MARKET_START - STOCKPILE_OFFSET, g + STRATEGIC_MARKET_START
            cap = float(stock_max[r, sp])
            if cap <= 0.0 or util[r, sp] + other[r, sp] <= 0.0:
                continue
            best, spare, why = -1, 0.0, NO_SOURCE
            for o in range(n_r):
                hops = int(reg_len[o, r])
                if o == r or hops <= 0 or (market[o] != market[r] and owner[o] != owner[r]):
                    continue
                can = stock[o, sp] - max(keep[o, sp], 0.0)
                if can <= 1e-6 or can <= spare:
                    continue
                blocked = False
                for k in range(hops):
                    blocked = blocked or cap_max[reg_hops[o, r, k]] <= 0.0
                e0 = int(reg_hops[o, r, 0])
                if blocked:
                    continue
                if _phase_penalty_escrow(week, int(offset[e0]), int(synodic[e0])) >= WINDOW_CLOSED:
                    why = WINDOW if best < 0 else why
                    continue
                if float(cap_max[e0]) - float(cap_used[e0]) <= 1e-6:
                    why = CAPACITY if best < 0 else why
                    continue
                best, spare = o, can
            if best < 0:
                reason[r, g] = why
                continue
            source[r, g] = best
            path, plen = reg_hops[best, r], int(reg_len[best, r])
            now = _use(float(stock[r, sp]), cap, util[r, sp], other[r, sp])
            at = landing_of(1.0, gid, week, path, plen, transit, synodic, offset, cap_max, booked)
            span = 0
            for k in range(plen):
                span += max(1, int(transit[path[k]])) + max(1, int(synodic[path[k]]))
            if slots_of != best or slots_last < at + span:
                slots, slots_of, slots_last = landing_slots(week, at + span, path, plen, transit, synodic, offset), best, at + span
            _end, until = pause_after(at, week, slots)
            lands_at[r, g], until_at[r, g] = at, until
            if until < 0:
                reason[r, g] = NO_PAUSE
                continue
            row = int(first[r, sp])
            use = (util[r, sp], other[r, sp], made[r, sp], site[r, sp], left[r, sp])
            wish = load_needed(at, until, cap, week, row, after, land, escrow_qty, now, cap, *use)
            if wish <= 1e-6:
                reason[r, g] = COVERED
                continue
            most = float(cap_max[int(path[0])]) - float(cap_used[int(path[0])])
            for k in range(1, plen):  # the refill order cuts every cargo to the smallest leg: a larger one would never board
                most = min(most, float(cap_max[int(path[k])]))
            part = largest_in_time(min(wish, most), until, gid, week, path, plen, transit, synodic, offset, cap_max, booked)
            if part <= 1e-6:
                reason[r, g] = TOO_LATE
                continue
            at = landing_of(part, gid, week, path, plen, transit, synodic, offset, cap_max, booked)
            room = room_when_landing(at, week, row, after, land, escrow_qty, now, cap, *use)
            part = min(part, load_needed(at, until, room, week, row, after, land, escrow_qty, now, cap, *use))
            lands_at[r, g] = at
            if part <= 1e-6:
                reason[r, g] = STORE_FULL
                continue
            load[r, g], reason[r, g] = part, ORDERED if part >= wish - 1e-6 else PARTLY
    return load, reason, lands_at, until_at, source


@dataclass(slots=True)
class Plan:
    load: np.ndarray    # float64 [region, strategic good 47..56] what rule A asks for this week; a wish, not cargo
    reason: np.ndarray  # int8, index into REASONS
    lands: np.ndarray   # int64 week that load lands, -1 not asked
    until: np.ndarray   # int64 first landing after the pause, -1 none
    source: np.ndarray  # int64 region that would send most of it


def plan(state, ahead: Ahead) -> Plan:
    """Just before the market stage; reads the state, changes nothing."""
    from game.economy.logistics import build_region_path_tables, build_region_supply_lead_weeks
    from game.economy.market import _strategic_export_reserve_table

    st = state
    hops, length = build_region_path_tables(st)
    keep = _strategic_export_reserve_table(
        int(st.region_id.shape[0]), int(st.bldg_id.shape[0]), st.region_has_atmosphere, st.region_stockpile_max,
        build_region_supply_lead_weeks(st), st.bldg_region_id, st.bldg_level, st.bldg_employment_ratio, st.bldg_efficiency,
        st.bldg_is_bankrupt, st.bldg_in_good_ids, st.bldg_submitted_in_qty, st.bldg_out_good_ids, st.bldg_out_qty_per_lvl)
    return Plan(*plan_kernel(
        int(st.current_week), (st.region_has_atmosphere == 0).astype(np.int8), st.region_owner_country_id, st.region_market_id,
        st.region_stockpile, st.region_stockpile_max, keep, hops, length, st.edge_transit_weeks, st.edge_synodic_weeks,
        st.edge_window_offset, st.edge_capacity_max, st.edge_capacity_used, ahead.land, ahead.first, ahead.after, ahead.util,
        ahead.other, ahead.made, ahead.site, ahead.left, ahead.booked, st.escrow_qty))


def raise_orders(state, p: Plan) -> None:
    req = state.region_reorder_req[:, STRATEGIC_MARKET_START - STOCKPILE_OFFSET : STRATEGIC_MARKET_END - STOCKPILE_OFFSET]
    np.maximum(req, p.load, out=req)
