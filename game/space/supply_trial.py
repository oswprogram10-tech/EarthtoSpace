"""ETS-M5B-PAID-PRESTOCK-ARRIVAL-COVERAGE-R1: an experiment on top of the bases founded in play. OFF by default, approved by
nobody, adopted by nothing: ``m5b_supply_trial=None`` (or no ``ETS_M5B_SUPPLY_TRIAL``) leaves every tick, save and hash as it was.

  A   paid pre-stock     the base's own automatic reorder (existing right, existing payer) counts what its facilities will use
                         once they run, and a load may be made up of what several legal stores can spare in the same week
  B   arrival coverage   a crew is accepted, boards and flies on only if what is really in the stores plus cargo already in
                         flight, at the week it really lands there, lasts through every week until after the next delivery
  AB  both

A third part is compared under names of its own, never mixed into the three above (ETS-M5B-P1-INBOUND-AWARE-COMPARISON-R1):

  P1  trade between two markets asks how much room a store will have in the week the load lands, not today
      (game.economy.inbound). P1A, P1B, P1AB: the same together with the part(s) above.

What A may not do: it asks for goods and nothing else. The market stage sells, loads, charges and sends exactly as before (same
owner or market, the seller's keep-back share, first-leg window and capacity, treasury without debt, a free cargo slot), in its
own order of regions; a base gets no turn before anybody. So one cargo is one payment, one id and one settlement as always.

What B may not do: it never counts cargo as stock, never lets a later delivery hide an earlier empty week, and is not asked
when people go home. A base nobody lives in is not its business: an uncrewed plant may still stand still.

Arrival weeks are not guessed from the current leg: the existing week-by-week cargo rule (``economy.escrow``) is run ahead on a
copy of every cargo in flight, with its windows, waiting and shared leg capacity. Cargo that rule loses is not counted.

The two shares marked TODO(balance) below are the experiment's own, not the design's.
"""

from __future__ import annotations

import math
import os
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import numpy as np
from numba import njit

from game.core.constants import (
    ESCROW_DELIVERED, ESCROW_IN_TRANSIT, GOOD_CODE_BY_ID, STOCKPILE_COUNT, STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END, STRATEGIC_MARKET_START, TIER_POWER, TIER_RADIATOR,
)
from game.economy.escrow import _stage1_advance_multihop_and_mark
from game.economy.orders import REORDER_MIN_BATCH_FRAC, REORDER_SAFETY_WEEKS, space_reorder_levels
from game.space import settlement as _settle

ENV_FLAG = "ETS_M5B_SUPPLY_TRIAL"
KEY = "supply_trial"
MODES = ("A", "B", "AB")
P1_MODES = ("P1", "P1A", "P1B", "P1AB")
PART_SHARE = 0.25       # TODO(balance) smallest load A sends, as a share of the smallest load without A (a quarter store)
FREE_SLOT_SHARE = 0.2   # TODO(balance) A sends a load smaller than that only while this share of the cargo table is free (the Earth stores' keep-back share)
_NUMBERS = {"part_share": PART_SHARE, "free_slot_share": FREE_SLOT_SHARE}
FOOD_KEEP = 0.20        # existing rule (economy.market): residents cannot draw a store below a fifth
EPS = 1e-6
WINDOW_CLOSED = _settle.WINDOW_THRESHOLD
_SP = range(STRATEGIC_MARKET_START - STOCKPILE_OFFSET, STRATEGIC_MARKET_END - STOCKPILE_OFFSET)

# why A asked for nothing this week, in the order it looks
WHY = ("NO_PERMIT", "NO_SOURCE", "NO_ROUTE", "TAKEN", "WINDOW", "CAPACITY", "FUNDS", "TOO_SMALL", "SLOTS", "STORE_FULL")


# ------------------------------------------------------------------------------------------------ switch
def setting(value: Any) -> dict | None:
    """``value``: None (reads the environment), "" / "off", "A", "B", "AB", "P1"..., or a dict with "mode" and other numbers."""
    if value is None:
        value = os.environ.get(ENV_FLAG, "")
    if value in ("", "off", False):
        return None
    out = {"mode": value, **_NUMBERS} if isinstance(value, str) else {**_NUMBERS, **value} if isinstance(value, dict) else {}
    if not valid(out):
        raise ValueError(f"사전 비축·도착 검증 시험 설정이 맞지 않습니다: {value!r}")
    return out


def valid(d: Any) -> bool:
    return isinstance(d, dict) and set(d) == {"mode", *_NUMBERS} and d["mode"] in MODES + P1_MODES and all(
        isinstance(d[k], float) and 0.0 < d[k] <= 1.0 for k in _NUMBERS)


def _trial(state) -> dict:
    return (getattr(state, "m5b_frontier", None) or {}).get(KEY) or {}


def orders_ahead(state) -> bool:
    return "A" in _trial(state).get("mode", "")


def counts_inbound(state) -> bool:
    return _trial(state).get("mode", "").startswith("P1")


def covers(state) -> bool:
    return "B" in _trial(state).get("mode", "")


# ------------------------------------------------------------------------------------------------ when cargo really lands
@njit(cache=True)
def _run_ahead(week, last, status, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset, cap_max, landed):
    """Run the existing cargo rule week by week; ``landed`` gets the week a cargo is accepted at its destination, or -1."""
    n = status.shape[0]
    used = np.zeros_like(cap_max)
    flags = np.zeros(n, dtype=np.int8)
    left = n
    t = week
    while left > 0 and t <= last:
        used[:] = 0.0
        _stage1_advance_multihop_and_mark(t, status, good, eta, edge, qty, path, plen, hop, waiting, transit, synodic, offset,
                                          cap_max, used, flags)
        nxt = last + 1
        for i in range(n):
            if status[i] != ESCROW_IN_TRANSIT:
                continue
            if flags[i] != 0:
                landed[i] = t if flags[i] == 1 else -1
                status[i] = ESCROW_DELIVERED  # done: the rule above looks at cargo in flight only
                left -= 1
            elif waiting[i] == 1:
                nxt = t + 1
            elif eta[i] < nxt:
                nxt = max(t + 1, int(eta[i]))
        t = nxt


@dataclass(frozen=True, slots=True)
class Landing:
    slot: int      # row in the cargo table, -1 for a load that is only being considered
    dest: int
    good: int
    qty: float
    week: int      # week it is accepted at its destination; -1: never (lost, or it finds no window in the time looked at)
    latest: int    # the same if it still has a leg to board and misses that launch window (later cargo may take its place)


_CACHE: OrderedDict = OrderedDict()
_COLUMNS = ("escrow_status", "escrow_good_id", "escrow_eta_week", "escrow_edge_id", "escrow_qty", "escrow_path_edges",
            "escrow_path_len", "escrow_current_hop", "escrow_waiting_window")
_EDGES = ("edge_transit_weeks", "edge_synodic_weeks", "edge_window_offset", "edge_capacity_max")


def landings(state, first_week: int, extra: tuple = ()) -> tuple[Landing, ...]:
    """Where and when every cargo in flight (and each ``extra`` load leaving this week: (edges, dest, good, qty)) is accepted.
    ``first_week``: the first week whose cargo step is still to come. Read only."""
    at = np.flatnonzero(state.escrow_status == ESCROW_IN_TRANSIT)
    cols = [getattr(state, c)[at] for c in _COLUMNS]
    edges = [getattr(state, e) for e in _EDGES]
    key = (first_week, extra, *(c.tobytes() for c in cols), state.escrow_dest_region[at].tobytes(), *(e.tobytes() for e in edges))
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    if extra:
        rows = []
        for path, _dest, good, qty in extra:
            p = np.full(cols[5].shape[1], -1, dtype=cols[5].dtype)
            p[:len(path)] = path
            tw = max(1, int(state.edge_transit_weeks[path[0]]))
            rows.append((ESCROW_IN_TRANSIT, good, int(state.current_week) + tw, path[0], qty, p, len(path), 0, 0))
        cols = [np.concatenate([c, np.asarray([r[k] for r in rows], dtype=c.dtype).reshape(len(rows), *c.shape[1:])])
                for k, c in enumerate(cols)]
    landed, hop0, waiting0 = np.full(cols[0].shape[0], -1, dtype=np.int64), cols[7].astype(np.int64), cols[8].copy()
    # long enough for any path: every leg, one whole period of waiting on each, and a few periods of queueing for capacity
    slow = edges[0].astype(np.int64) + 4 * edges[1].astype(np.int64) + 1
    span = int(np.where(cols[5] >= 0, slow[cols[5]], 0).sum(axis=1).max()) if cols[0].shape[0] else 0
    _run_ahead(int(first_week), int(first_week) + span, *cols, *edges, landed)
    dest = state.escrow_dest_region[at].tolist() + [x[1] for x in extra]
    slots = at.tolist() + [-1] * len(extra)
    ahead = np.arange(cols[5].shape[1])[None, :] > (hop0 - (waiting0 == 1))[:, None]  # legs it has not left on yet
    miss = np.where((cols[5] >= 0) & ahead, edges[1][cols[5]], 0).sum(axis=1).astype(np.int64)
    out = tuple(Landing(s, int(d), int(g), float(q), int(w), int(w + m) if w >= 0 else -1)
                for s, d, g, q, w, m in zip(slots, dest, cols[1].tolist(), cols[4].tolist(), landed.tolist(), miss.tolist()))
    _CACHE[key] = out
    while len(_CACHE) > 8:
        _CACHE.popitem(last=False)
    return out


# ------------------------------------------------------------------------------------------------ what the base will use
@dataclass(frozen=True, slots=True)
class Plan:
    use: dict[int, float]  # store column -> units per week once every plot runs uncrewed (or as staffed now)
    starts: tuple[tuple[int, int, float], ...]  # (first week, store column, change in units per week)


def _uncrewed_share(state, b: int) -> float:
    """How much of a plot runs with nobody there: the policy's uncrewed operation of cooling, power and oxygen/water plants
    (``frontier.advance_week``); habitation and shielding stand still, and so does everything while it is unanswered."""
    runs = int(state.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER) or _settle._is_ls_plant(state, b)
    return float(state.m5b_frontier["policy"]["values"]["uncrewed_operation"] or 0.0) if runs else 0.0


def _inputs(state, b: int) -> list[tuple[int, float]]:
    ids, qty = state.bldg_in_good_ids[b], state.bldg_in_qty_per_lvl[b]
    return [(int(g) - STOCKPILE_OFFSET, float(q)) for g, q in zip(ids.tolist(), qty.tolist())
            if STRATEGIC_MARKET_START <= g < STRATEGIC_MARKET_END and q > 0.0]


def _ready_week(state, r: int, coming: list[Landing], first_week: int) -> int:
    """First week in which every store the base keeps holds an existing reorder batch (a quarter), from cargo really in
    flight; -1 when that cargo is not enough. Nothing is used before the plots are built."""
    out = first_week
    for sp in _SP:
        cap, have = float(state.region_stockpile_max[r, sp]), float(state.region_stockpile[r, sp])
        want = REORDER_MIN_BATCH_FRAC * cap - EPS
        if cap <= 0.0 or have >= want:
            continue
        for x in sorted((x for x in coming if x.good - STOCKPILE_OFFSET == sp and x.week >= 0), key=lambda x: x.week):
            have += x.qty
            if have >= want:
                out = max(out, x.week)
                break
        else:
            return -1
    return out


def plan(state, r: int, coming: list[Landing], first_week: int) -> Plan:
    """Inside ``frontier.site_view``."""
    from game.core.buildings import get_construction_spec

    crewed = _settle.residents(state, r) > 0
    crew = [] if crewed else _on_the_way(state, first_week)  # a crew runs the oxygen/water plant only as much as it breathes
    crew_at, crew_n = max([w for w, _n in crew] or [-1]), sum(n for _w, n in crew)
    queued = {int(q["building_id"]): q for q in state.construction_queue}
    use: dict[int, float] = {}
    starts, ready = [], None
    bs = _settle._site_buildings(state, r)
    weeks = {b: int(getattr(get_construction_spec(state.bldg_idx_to_key[b]), "min_weeks", 1)) for b in bs}
    core = max([weeks[b] for b in bs if int(state.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER)] or [0])
    for b in bs:
        if int(state.bldg_is_bankrupt[b]) != 0:
            continue
        level = int(state.bldg_level[b])
        if level > 0:
            at, share = first_week, float(state.bldg_employment_ratio[b]) if crewed else _uncrewed_share(state, b)
        else:
            share = _uncrewed_share(state, b)
            if b in queued:
                q = queued[b]
                at = first_week + max(1, int(q["min_weeks"]) - int(q["weeks_elapsed"]))
            else:
                if ready is None:
                    ready = _ready_week(state, r, coming, first_week)
                late = 0 if int(state.bldg_tier[b]) in (TIER_RADIATOR, TIER_POWER) else core
                at = ready + late + weeks[b] + int(REORDER_SAFETY_WEEKS) if ready >= 0 else -1  # the builder may be late
        for sp, q in _inputs(state, b):
            x = q * max(1, level) * share
            use[sp] = use.get(sp, 0.0) + x
            if at >= 0 and x > 0.0:
                starts.append((at, sp, x))
                if crew_at >= 0 and _settle._is_ls_plant(state, b):
                    makes = max(1, level) * min(_settle._outputs(state, b, _settle.GID_O2), _settle._outputs(state, b, _settle.GID_H2O))
                    starts.append((max(at, crew_at), sp, min(x, q * max(1, level) * crew_n * _settle.LS_PER_PERSON_WEEK / makes) - x))
    return Plan(use, tuple(starts))


@njit(cache=True)
def _peak(stock, cap, coming, use, frm):
    """Highest level the store reaches from week index ``frm`` on, before that week's use."""
    top = 0.0
    for i in range(coming.shape[0]):
        stock = min(cap, stock + coming[i])
        if i >= frm and stock > top:
            top = stock
        stock = max(0.0, stock - use[i])
    return top


def room_at(state, r: int, sp: int, week: int, coming: list[Landing], p: Plan, first_week: int) -> float:
    """What the store can still take from ``week`` on, so that neither this load nor one already flying is thrown away."""
    mine = [x for x in coming if x.good - STOCKPILE_OFFSET == sp and x.week >= 0]
    n = max([week] + [x.week for x in mine]) - first_week + 1
    got, use = np.zeros(n), np.zeros(n)
    for x in mine:
        got[x.week - first_week] += x.qty
    for at, col, q in p.starts:
        if col == sp:
            use[max(0, at - first_week):] += q
    cap = float(state.region_stockpile_max[r, sp])
    return cap - _peak(float(state.region_stockpile[r, sp]), cap, got, use, week - first_week)


# ------------------------------------------------------------------------------------------------ A: order
def _unit_costs(state, gid: int, orig: int, edges: list[int]) -> float:
    """The market stage's own price of one unit (last week's prices: this week's are not known yet)."""
    from game.economy.market import compute_effective_surcharge, compute_latitude_multiplier, compute_phase_penalty

    m, w = int(state.region_market_id[orig]), int(state.current_week)
    prop, out = float(state.market_current_price[m, 50]), float(state.market_current_price[m, gid])
    for e in edges:
        a = int(state.edge_from_region[e])
        lat = compute_latitude_multiplier(float(state.region_latitude[a])) if state.region_has_atmosphere[a] == 1 else 1.0
        pp = compute_phase_penalty(w, int(state.edge_window_offset[e]), int(state.edge_synodic_weeks[e]))
        out += compute_effective_surcharge(float(state.edge_delta_v[e]), prop, 0.05, 1.0, pp) * lat
    return out


def order_ahead(state) -> list[dict]:
    """Between stage 3 and stage 4, in place of ``frontier.hold_small_loads``: decide what each base asks the market stage for.

    The market stage's serving order is played through on copies (regions by number, emptiest store first, nearer stores first),
    so a store, a leg or a treasury that somebody before the base uses up is not counted for the base. One line per good
    missing at a base is returned: what it lacks, what it asks for from where, or why it asks for nothing."""
    from game.economy.logistics import build_region_path_tables, build_region_supply_lead_weeks
    from game.economy.market import _strategic_export_reserve_table
    from game.space.frontier import _hold, site_bodies, site_region, site_view

    t = _trial(state)
    bases = {site_region(state, b): b for b in site_bodies(state)}
    if not bases:
        return []
    st, week, n_r = state, int(state.current_week), int(state.region_id.shape[0])
    # only the founder ordered this base's plan; under anybody else the base keeps the ordinary reorder and nothing more
    planned = {r: b for r, b in bases.items()
             if int(st.country_uid[int(st.region_owner_country_id[r])]) == int(st.m5b_frontier["sites"][b]["start"]["owner_uid"])}
    _hold(st, bases, set(bases) - set(planned))
    lead = build_region_supply_lead_weeks(st)
    keep = _strategic_export_reserve_table(
        n_r, st.bldg_id.shape[0], st.region_has_atmosphere, st.region_stockpile_max, lead, st.bldg_region_id, st.bldg_level,
        st.bldg_employment_ratio, st.bldg_efficiency, st.bldg_is_bankrupt, st.bldg_in_good_ids, st.bldg_submitted_in_qty,
        st.bldg_out_good_ids, st.bldg_out_qty_per_lvl)
    whole = np.maximum(0.0, st.region_stockpile - keep)
    whole[list(bases)] = 0.0
    spare, cash = whole.copy(), st.country_treasury.copy()
    leg = np.maximum(0.0, st.edge_capacity_max.astype(np.float64) - st.edge_capacity_used)
    hops, lens = build_region_path_tables(st)
    free = int(np.count_nonzero(st.escrow_status != ESCROW_IN_TRANSIT))
    small_ok = t["free_slot_share"] * st.escrow_status.shape[0]
    first_week, out = week + 1, [{"type": "M5B_PRESTOCK", "body_id": b, "good": "", "missing": 0.0, "asked": 0.0, "from": (), "why": "NO_PERMIT",
                                  "lands": -1} for r, b in sorted(bases.items()) if r not in planned]
    flying = landings(st, first_week)

    def serve(dest: int, sp: int, want: float) -> tuple[list, str]:
        """(loads the market stage would send now, why there are not more)"""
        gid, me, mk = sp + STOCKPILE_OFFSET, int(st.region_owner_country_id[dest]), int(st.region_market_id[dest])
        legal = [o for o in range(n_r) if o != dest and (int(st.region_market_id[o]) == mk or int(st.region_owner_country_id[o]) == me)]
        have = [o for o in legal if whole[o, sp] > EPS]
        if not have:
            return [], "NO_SOURCE"
        have = [o for o in have if int(lens[o, dest]) > 0 and all(st.edge_capacity_max[int(e)] > 0.0 for e in hops[o, dest, : int(lens[o, dest])])]
        if not have:
            return [], "NO_ROUTE"
        have = [o for o in have if spare[o, sp] > EPS]
        if not have:
            return [], "TAKEN"
        have = [o for o in have if _settle._phase(week, int(st.edge_window_offset[hops[o, dest, 0]]),
                                                  int(st.edge_synodic_weeks[hops[o, dest, 0]])) < WINDOW_CLOSED]
        if not have:
            return [], "WINDOW"
        loads, why, money = [], "TOO_SMALL", float(cash[me])
        room = {int(hops[o, dest, 0]): float(leg[hops[o, dest, 0]]) for o in have}
        for o in sorted(have, key=lambda o: (int(lens[o, dest]), o)):
            path = tuple(int(e) for e in hops[o, dest, : int(lens[o, dest])])
            fits = min([room[path[0]]] + [float(st.edge_capacity_max[e]) for e in path[1:]])
            unit = _unit_costs(st, gid, o, list(path))
            pays = money / unit if unit > 0.0 else want
            q = min(want, float(spare[o, sp]), fits, pays)
            if q < min(want, float(spare[o, sp])) - EPS:
                why = "CAPACITY" if fits <= pays else "FUNDS"
            if q < EPS:
                continue
            loads.append((path, o, q, unit))
            want, money = want - q, money - q * unit
            room[path[0]] -= q
        return loads, why

    def take(dest: int, sp: int, loads: list) -> None:
        for path, o, q, unit in loads:
            spare[o, sp] -= q
            leg[path[0]] -= q
            cash[int(st.region_owner_country_id[dest])] -= q * unit

    for r in range(n_r):
        body = planned.get(r)
        coming, p = [], None
        if body is not None:
            coming = [x for x in flying if x.dest == r]
            with site_view(st, body):
                p = plan(st, r, coming, first_week)
            st.region_reorder_req[r] = 0.0
        cap = st.region_stockpile_max[r]
        for sp in sorted(_SP, key=lambda sp: (float(st.region_stockpile[r, sp] / cap[sp]) if cap[sp] > 0.0 else 1.0, sp)):
            if body is None:
                want = float(st.region_reorder_req[r, sp])
                if want > 0.0:
                    take(r, sp, serve(r, sp, want)[0])
                continue
            if cap[sp] <= 0.0:
                continue
            use = max(p.use.get(sp, 0.0), 0.0)
            point, up_to = space_reorder_levels(use, float(cap[sp]), float(lead[r]) if use > 0.0 else 0.0)
            if use <= 0.0:
                up_to = float(cap[sp])  # nothing uses it: the existing rule fills the store once
            have = float(st.region_stockpile[r, sp]) + float(st.escrow_qty[(st.escrow_status == ESCROW_IN_TRANSIT)
                                                                          & (st.escrow_dest_region == r) & (st.escrow_good_id == sp + STOCKPILE_OFFSET)].sum())
            if have >= point:
                continue
            want = up_to - have
            line = {"type": "M5B_PRESTOCK", "body_id": body, "good": GOOD_CODE_BY_ID[sp + STOCKPILE_OFFSET], "missing": want,
                    "asked": 0.0, "from": (), "why": "", "lands": -1}
            out.append(line)
            full = min(REORDER_MIN_BATCH_FRAC * float(cap[sp]), want)
            least = t["part_share"] * full
            loads, why = serve(r, sp, want)
            total = sum(x[2] for x in loads)
            if total < least - EPS:
                line["why"] = why
                continue
            if total < full - EPS and free - len(loads) < small_ok or free < len(loads):
                line["why"] = "SLOTS"
                continue
            tried = landings(st, first_week, tuple((path, r, sp + STOCKPILE_OFFSET, q) for path, _o, q, _u in loads))
            mine = [x for x in tried if x.slot < 0]
            if any(x.week < 0 for x in mine):
                line["why"] = "NO_ROUTE"
                continue
            room = room_at(st, r, sp, min(x.week for x in mine), coming, p, first_week)
            if room < least - EPS:
                line["why"] = "STORE_FULL"
                continue
            if room < total:
                loads, _why = serve(r, sp, room)
                tried = landings(st, first_week, tuple((path, r, sp + STOCKPILE_OFFSET, q) for path, _o, q, _u in loads))
                mine = [x for x in tried if x.slot < 0]
            take(r, sp, loads)
            free -= len(loads)
            total = sum(x[2] for x in loads)
            st.region_reorder_req[r, sp] = total
            line.update(asked=total, lands=max(x.week for x in mine),
                        **{"from": tuple((st.region_idx_to_code[o], round(q, 6)) for _p, o, q, _u in loads)})
            coming = coming + mine
            with site_view(st, body):
                p = plan(st, r, coming, first_week)
    return out


# ------------------------------------------------------------------------------------------------ B: does it last?
ITEMS = ("oxygen", "water", "food", "fuel", "modules")
ITEM_KO = {"oxygen": "산소", "water": "물", "food": "식품", "fuel": "원자로 연료", "modules": "거주 모듈 부품"}
NOTHING_FLYING, DELIVERY = "NOTHING_FLYING", "DELIVERY"


@njit(cache=True)
def _live_through(people, use, come, stock, cap, o2, h2o, o2_cap, h2o_cap, make, food_keep, per_food, per_air, eps, short):
    """Weeks ahead one by one, in the order of the tick. Columns of use/come/stock/cap: food, fuel, modules, ice.
    ``short[item, week]`` = 1 in every week people live there without enough of it."""
    for i in range(people.shape[0]):
        n = people[i]
        for k in range(4):
            stock[k] = min(cap[k], stock[k] + come[k, i])
        fed = True
        for k in range(1, 4):
            got = min(stock[k], use[k, i])
            if got < use[k, i] - eps:
                if k != 2:
                    fed = False  # no fuel or no ice: the plant makes nothing this week
                if n > 0 and k < 3:
                    short[k + 2, i] = 1
            stock[k] -= got
        if fed:
            o2, h2o = min(o2_cap, o2 + make), min(h2o_cap, h2o + make)
        if o2 < n * per_air - eps:
            short[0, i] = 1
        if h2o < n * per_air - eps:
            short[1, i] = 1
        o2, h2o = max(0.0, o2 - n * per_air), max(0.0, h2o - n * per_air)
        eat = n * per_food
        if max(0.0, stock[0] - food_keep) < eat - eps:
            short[2, i] = 1
        stock[0] = max(min(stock[0], food_keep), stock[0] - eat)


@dataclass(frozen=True, slots=True)
class Item:
    key: str
    until: int        # last week looked at
    basis: str        # DELIVERY: a cargo of it lands after the crew; NOTHING_FLYING: none does
    delivery: int     # that cargo's landing week or -1
    first_short: int  # first week people would be there without it, -1 = never in the weeks looked at
    short_weeks: int


@dataclass(frozen=True, slots=True)
class Coverage:
    ok: bool
    week: int
    lands: int        # week the last of the crew on the way lands; -1 when no trip can be worked out
    people: int
    items: tuple[Item, ...]

    def text(self) -> list[str]:
        if self.lands < 0:
            return ["도착 주를 계산할 수 없습니다(발사 창이나 경로가 없음)"]
        out = []
        for x in self.items:
            if x.first_short >= 0:
                why = f"{x.delivery}주차에 다음 화물이 실제로 도착하기 전후" if x.basis == DELIVERY else "오고 있는 화물이 없어 오늘 주문해도 걸리는 기간"
                out.append(f"{ITEM_KO[x.key]} 부족: {self.lands}주차 도착 인원 {self.people}명 기준 {x.first_short}주차부터 모자랍니다"
                           f"({why}, {x.until}주차까지 {x.short_weeks}주 부족)")
        return out


def _lands(state, edges, k: int, week: int) -> int:
    """Week a group ready to take leg ``k`` in ``week`` reaches its destination (windows and trip times only)."""
    for e in edges[k:]:
        go = _settle._next_open(state, int(e), week)
        if go < 0 or float(state.edge_capacity_max[int(e)]) <= 0.0:
            return -1
        week = go + max(1, int(state.edge_transit_weeks[int(e)]))
    return week


def _on_the_way(state, week: int) -> list[tuple[int, int]]:
    """(landing week, people) of every group on its way to the base. Inside ``frontier.site_view``."""
    out = []
    for v in _settle._voyages(state):
        if v["kind"] == _settle.SETTLE and v["status"] in _settle._OPEN:
            flying = v["status"] == _settle.EN_ROUTE
            out.append((_lands(state, v["edges"], int(v["leg"]) + (1 if flying else 0), int(v["eta"]) if flying else week), int(v["n"])))
    return out


def coverage(state, extra: int = 0, home: int = -1, end_of_week: bool = False) -> Coverage:
    """Does what is really there last for the residents, everybody on the way and ``extra`` more leaving ``home`` now?
    Inside ``frontier.site_view``. Read only."""
    from game.economy.logistics import build_region_supply_lead_weeks

    st, r, now = state, _settle.site_region(state), int(state.current_week)
    first = now + 1 if end_of_week else now
    arrive = _on_the_way(st, now)
    if extra > 0:
        rt = _settle.route(st, home, r, -1)
        arrive.append((_lands(st, rt[1], 0, now) if rt else -1, int(extra)))
    res = _settle.residents(st, r)
    total = res + sum(n for _w, n in arrive)
    if any(w < 0 for w, _n in arrive):
        return Coverage(False, now, -1, total, ())
    lands = max([w for w, _n in arrive] or [now])
    coming = [x for x in landings(st, first) if x.dest == r and x.week >= 0]
    lead = int(math.ceil(float(build_region_supply_lead_weeks(st)[r])))
    span = _settle.SUPPORT_COVER_WEEKS
    food = [g for g in _settle.FOOD_GOODS if STOCKPILE_OFFSET <= g < STOCKPILE_OFFSET + STOCKPILE_COUNT and st.region_stockpile_max[r, g - STOCKPILE_OFFSET] > 0.0]
    ice, fuel = _settle_good("goods.water_ice"), _settle_good("goods.nuclear_fuel")
    goods = (food, [fuel], [_settle.GID_MODULES], [ice])

    def horizon(k: int) -> tuple[int, str, int]:
        after = [x.latest for x in coming if x.good in goods[k] and x.latest > lands]
        if after:
            return max(lands, min(after)) + span, DELIVERY, min(after)
        return max(lands, now + lead) + span, NOTHING_FLYING, -1  # not ordered yet: it cannot come sooner than this

    looks = [horizon(k) for k in range(4)]
    n = max(h for h, _b, _d in looks) - first + 1
    people = np.full(n, res, dtype=np.int64)
    for w, m in arrive:
        people[max(0, w - first):] += m
    come, use = np.zeros((4, n)), np.zeros((4, n))
    for x in coming:
        for k in range(4):
            if x.good in goods[k] and x.latest - first < n:
                come[k, x.latest - first] += x.qty
    make = 0.0
    for b in _settle._site_buildings(st, r):
        level = int(st.bldg_level[b])
        if level <= 0 or int(st.bldg_is_bankrupt[b]) != 0:
            continue
        slots = max(1, int(st.bldg_job_slots[b].sum()))
        share = np.where(people > 0, np.minimum(1.0, people / slots), _uncrewed_share(st, b))
        for sp, q in _inputs(st, b):
            for k in range(1, 4):
                if sp + STOCKPILE_OFFSET in goods[k]:
                    use[k] += q * level * share
        if _settle._is_ls_plant(st, b):  # only what the plant really made last week counts as production
            ids, made = st.bldg_out_good_ids[b], st.bldg_prev_tick_actual_output[b]
            make += min(float(made[ids == _settle.GID_O2].sum()), float(made[ids == _settle.GID_H2O].sum()))
    stock = np.array([sum(_settle._stock(st, r, g) for g in gs) for gs in goods])
    cap = np.array([sum(float(st.region_stockpile_max[r, g - STOCKPILE_OFFSET]) for g in gs) for gs in goods])
    tank = [g - STOCKPILE_OFFSET for g in (_settle.GID_O2, _settle.GID_H2O)]
    short = np.zeros((5, n), dtype=np.int8)
    _live_through(people, use, come, stock, cap, *(float(st.region_stockpile[r, i]) for i in tank),
                  *(float(st.region_stockpile_max[r, i]) for i in tank), make, FOOD_KEEP * cap[0], _settle.FOOD_PER_PERSON_WEEK,
                  _settle.LS_PER_PERSON_WEEK, EPS, short)
    items = []
    for i, key in enumerate(ITEMS):
        until, basis, d = looks[{0: 3, 1: 3, 2: 0, 3: 1, 4: 2}[i]]
        at = np.flatnonzero(short[i, : until - first + 1])
        items.append(Item(key, until, basis, d, int(at[0]) + first if at.size else -1, int(at.size)))
    return Coverage(all(x.first_short < 0 for x in items), now, lands, total, tuple(items))


def _settle_good(code: str) -> int:
    from game.core.constants import GOOD_ID_BY_CODE

    return int(GOOD_ID_BY_CODE[code])


def blocks_departure(state) -> bool:
    """End of the week, for a group about to take its next leg to the base (it is already counted as on the way)."""
    return covers(state) and not coverage(state, end_of_week=True).ok
