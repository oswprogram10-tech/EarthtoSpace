"""ETS-M5B-ICE-R2 part "G" (OFF by default, game/economy/ice_trial.py): may the AI add a level to this space facility?

A level that uses a stored good (life support: ice, reactor: fuel, ice plant: drones) raises the base's use for good, while the store
stays the same size. Three questions, all answered from the snapshot, for every stored good the new level uses:

  "gap"    does a full store, with what the base makes itself, last the longest time in which nothing can land there? That time
           comes from the launch windows and flight times of the supply path, over a whole cycle of all its windows.
  "now"    with what is in store and what has really left, at its real landing week, does the store last until a load ordered this
           week can land, with the use before the level is ready and after it?
  "cash"   can the treasury pay for the extra use over that longest time, at today's price and freight, on top of the building?

Use is the facilities' real use: level, staff and the recipe in force; the new level counts as fully staffed; levels already being
built count too. The base's own production counts only for the part of the longest time its own stored inputs last. Industry stops
at a fifth of the store (existing rule), so a level of industry may use only the other four fifths; plants may use it all.

No waiting period, no extra stock, no order: the AI simply does not send this build order this week and asks again next time. A
player's own orders never come here.
"""

from __future__ import annotations

from functools import lru_cache
from math import lcm
from typing import NamedTuple

import numpy as np

from game.core.constants import (
    STOCKPILE_OFFSET, STRATEGIC_MARKET_END, STRATEGIC_MARKET_START, TIER_LIFE_SUPPORT,
)
from game.economy.escrow import _phase_penalty_escrow
from game.economy.inbound import KEEP, WINDOW_CLOSED, landing_of

GOOD_PROPELLANTS = 50


class Outlook(NamedTuple):
    """What the snapshot carries for G (built by ``outlook``; None when G is off)."""

    landings: tuple[tuple[int, int, float, int], ...]    # (region, good, quantity, week it really lands), cargo already under way
    paths: tuple[tuple[int, tuple[int, ...]], ...]       # [region] (supplying region, its legs), (-1, ()) none
    transit: np.ndarray
    synodic: np.ndarray
    offset: np.ndarray
    cap_max: np.ndarray
    booked: np.ndarray                                   # game.economy.inbound: what boards each leg in each coming week


def supply_paths(state) -> tuple[tuple[int, tuple[int, ...]], ...]:
    """The path each space region is refilled by: the Earth region of its owner or market with the shortest worst-case time, as
    logistics.build_region_supply_lead_weeks chooses it."""
    from game.economy.logistics import build_region_path_tables

    hops, length = build_region_path_tables(state)
    air, owner, market = state.region_has_atmosphere, state.region_owner_country_id, state.region_market_id
    out = []
    for dst in range(int(state.region_id.shape[0])):
        best = (float("inf"), -1, ())
        for src in range(int(state.region_id.shape[0])) if int(air[dst]) == 0 else ():
            if int(air[src]) != 1 or (int(owner[src]) != int(owner[dst]) and int(market[src]) != int(market[dst])) or int(length[src, dst]) <= 0:
                continue
            legs = tuple(int(hops[src, dst, k]) for k in range(int(length[src, dst])))
            if min(legs) < 0:
                continue
            weeks = sum(max(1, int(state.edge_transit_weeks[e])) + (int(state.edge_synodic_weeks[e]) if state.edge_synodic_weeks[e] > 1 else 0) for e in legs)
            if weeks < best[0]:
                best = (weeks, src, legs)
        out.append(best[1:])
    return tuple(out)


def outlook(state) -> Outlook | None:
    from game.economy.ice_trial import guards_building
    from game.economy.inbound import expected

    if not guards_building(state):
        return None
    land, booked = expected(state, before_the_week=True)
    at = np.flatnonzero((land >= 0) & (state.escrow_good_id >= STRATEGIC_MARKET_START) & (state.escrow_good_id < STRATEGIC_MARKET_END))
    cols = [np.array(a, copy=True) for a in (state.edge_transit_weeks, state.edge_synodic_weeks, state.edge_window_offset,
                                             state.edge_capacity_max, booked)]
    for a in cols:
        a.flags.writeable = False
    return Outlook(tuple((int(state.escrow_dest_region[i]), int(state.escrow_good_id[i]), float(state.escrow_qty[i]), int(land[i])) for i in at),
                   supply_paths(state), *cols)


@lru_cache(maxsize=256)
def longest_wait(legs: tuple[tuple[int, int, int], ...]) -> int:
    """Longest time between two weeks in which a load that keeps leaving can land; legs as (flight, window period, offset)."""
    open_ = [[p <= 1 or _phase_penalty_escrow(w, o, p) < WINDOW_CLOSED for w in range(max(1, p))] for _t, p, o in legs]
    cycle = lcm(*(max(1, p) for _t, p, _o in legs))
    weeks = set()
    for start in range(cycle):
        w = start
        for k, (t, _p, _o) in enumerate(legs):
            if k == 0 and not open_[0][w % len(open_[0])]:
                w = -1
                break
            while not open_[k][w % len(open_[k])]:
                w += 1
            w += max(1, t)
        if w >= 0:
            weeks.add(w % cycle)
    at = sorted(weeks)
    return max(b - a for a, b in zip(at, at[1:] + [at[0] + cycle])) if at else cycle


def _ordered_now_lands(out: Outlook, legs: tuple[int, ...], good: int, load: float, week: int) -> int:
    """Week a load ordered now lands, behind the cargo already expected on its legs."""
    path = np.array(legs, dtype=np.int64)
    first, start = legs[0], week
    while _phase_penalty_escrow(start, int(out.offset[first]), int(out.synodic[first])) >= WINDOW_CLOSED:
        start += 1
    ahead = min(start - week + 1, out.booked.shape[1])  # booked begins with last week
    load = min([load, *(float(out.cap_max[e]) for e in legs)])
    return int(landing_of(load, good, start, path, len(legs), out.transit, out.synodic, out.offset, out.cap_max, out.booked[:, ahead:].copy()))


def _freight(snapshot, src: int, legs: tuple[int, ...]) -> float:
    """Today's freight per unit, as the market charges it (economy.market)."""
    from game.economy.market import compute_effective_surcharge, compute_latitude_multiplier

    fuel, total = float(snapshot.market_current_price[int(snapshot.region_market_id[src]), GOOD_PROPELLANTS]), 0.0
    for e in legs:
        r = int(snapshot.edge_from_region[e])
        lat = compute_latitude_multiplier(float(snapshot.region_latitude[r])) if int(snapshot.region_has_atmosphere[r]) == 1 else 1.0
        phase = _phase_penalty_escrow(int(snapshot.current_week), int(snapshot.edge_window_offset[e]), int(snapshot.edge_synodic_weeks[e]))
        total += compute_effective_surcharge(float(snapshot.edge_delta_v[e]), fuel, 0.05, 1.0, phase) * lat
    return total


def _flows(snapshot, region: int, extra: dict[int, int]) -> tuple[dict[int, float], dict[int, float], dict[int, list]]:
    """(use per stored good, use with ``extra`` full levels, producers per good as (output, facility)) of the region, a week."""
    use, after, makers = {}, {}, {}
    for b in np.flatnonzero((snapshot.bldg_region_id == region) & (snapshot.bldg_is_bankrupt == 0)).tolist():
        level = int(snapshot.bldg_level[b])
        run = level * float(snapshot.bldg_employment_ratio[b])
        if int(snapshot.bldg_tier[b]) > TIER_LIFE_SUPPORT:
            run *= float(snapshot.bldg_efficiency[b])
        for s in range(4):
            g, q = int(snapshot.bldg_in_good_ids[b, s]), float(snapshot.bldg_in_qty_per_lvl[b, s])
            if STRATEGIC_MARKET_START <= g < STRATEGIC_MARKET_END and q > 0.0:
                use[g] = use.get(g, 0.0) + q * run
                after[g] = after.get(g, 0.0) + q * (run + extra.get(b, 0))
            g = int(snapshot.bldg_out_good_ids[b, s])
            if STRATEGIC_MARKET_START <= g < STRATEGIC_MARKET_END and level > 0:
                made = (float(snapshot.bldg_out_qty_per_lvl[b, s]) * level * float(snapshot.bldg_employment_ratio[b])
                        * float(snapshot.bldg_efficiency[b]) * float(snapshot.bldg_min_input_ratio[b]))
                if made > 0.0 and float(snapshot.bldg_throttle[b]) > 1e-6:
                    makers.setdefault(g, []).append((made, b))
    return use, after, makers


def refusal(snapshot, building: int, weeks_to_build: int, committed: float = 0.0) -> str:
    """"" if the AI may order one more level of ``building``, else the question answered with no: "gap", "now" or "cash".
    ``committed``: money the caller already keeps for the building itself and for today's supplies."""
    out: Outlook | None = snapshot.supply_outlook
    if out is None:
        return ""
    r = int(snapshot.bldg_region_id[building])
    src, legs = out.paths[r]
    if int(snapshot.region_has_atmosphere[r]) != 0 or not legs:
        return ""
    goods = [(int(snapshot.bldg_in_good_ids[building, s]), float(snapshot.bldg_in_qty_per_lvl[building, s])) for s in range(4)]
    goods = [(g, q) for g, q in goods if STRATEGIC_MARKET_START <= g < STRATEGIC_MARKET_END and q > 0.0]
    if not goods:
        return ""
    extra = {building: 1}
    for q in snapshot.construction_queue:
        if int(q["region_id"]) == r:
            extra[int(q["building_id"])] = extra.get(int(q["building_id"]), 0) + 1
    use, after, makers = _flows(snapshot, r, extra)
    wait = longest_wait(tuple((int(out.transit[e]), int(out.synodic[e]), int(out.offset[e])) for e in legs))
    week, floor_share, cost = int(snapshot.current_week), KEEP if int(snapshot.bldg_tier[building]) > TIER_LIFE_SUPPORT else 0.0, 0.0

    def cap(g: int) -> float:
        return float(snapshot.region_stockpile_max[r, g - STOCKPILE_OFFSET])

    for g, _q in goods:
        if cap(g) <= 0.0:
            continue
        made = 0.0  # the base's own production, for the part of the wait its own stored inputs last
        for much, b in makers.get(g, ()):
            keep = KEEP if int(snapshot.bldg_tier[b]) > TIER_LIFE_SUPPORT else 0.0
            share = 1.0
            for s in range(4):
                i = int(snapshot.bldg_in_good_ids[b, s])
                if i != g and after.get(i, 0.0) > 0.0 and float(snapshot.bldg_in_qty_per_lvl[b, s]) > 0.0 and cap(i) > 0.0:
                    share = min(share, (1.0 - keep) * cap(i) / (after[i] * wait))
            made += much * share
        floor = floor_share * cap(g)
        if cap(g) - floor + made * wait < after[g] * wait:
            return "gap"
        stock, until = float(snapshot.region_stockpile[r, g - STOCKPILE_OFFSET]), _ordered_now_lands(out, legs, g, after[g] * wait, week)
        come: dict[int, float] = {}
        for d, good, qty, lands in out.landings:
            if d == r and good == g:
                come[lands] = come.get(lands, 0.0) + qty
        for w in range(week, until):  # the week that starts now up to the one before the new load lands
            stock = min(cap(g), stock + come.get(w, 0.0))
            stock -= after[g] if w >= week + weeks_to_build else use.get(g, 0.0)
            if stock < floor:
                return "now"
            stock = min(cap(g), stock + made)
        price = float(snapshot.market_current_price[int(snapshot.region_market_id[src]), g])
        cost += (after[g] - use.get(g, 0.0)) * wait * (price + _freight(snapshot, src, legs))
    if float(snapshot.country_treasury[int(snapshot.region_owner_country_id[r])]) < committed + cost:
        return "cash"
    return ""
