"""ETS-M5B-CARGO-ALLOCATION-P2: a route whose dispatch is refused for its endpoints must not dilute the others' share.

Found by the independent Windows review of the market-endpoint fix (d13e05b): with external edges closed the route 93 (good 38,
market 2 -> 3) was rightly refused at dispatch, but its requested volume still sat in the denominator of the proportional share of the same
exporter market and good, so the valid routes shipped a little less (2.973704 vs 2.974743, escrow 73.588391 vs 73.614079 once the bad route is
removed). Fixed: civil routes whose dispatch is refused for their endpoints (no endpoint of their own market, no path) are left out of the
denominator. Valid-route allocation, capacity, treasury and quantity rules are untouched.
"""

from __future__ import annotations

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.constants import ESCROW_IN_TRANSIT, MAX_ROUTE_HOPS, STRATEGIC_MARKET_START
from game.core.persistence import escrow_errors
from game.economy.logistics import build_region_path_tables
from game.economy.market import _civil_route_can_dispatch, build_market_path_tables

from test_m5b_civil_cargo_endpoint_save import _fresh, _n, warm_save  # noqa: F401


def _ineligible(st):
    mo, md, _, _ = build_market_path_tables(st)
    rh, rl = build_region_path_tables(st)
    buf = np.full(MAX_ROUTE_HOPS, -1, dtype=np.int32)
    out = []
    for tr in np.flatnonzero(st.route_active == 1):
        if int(st.route_good_id[tr]) >= STRATEGIC_MARKET_START:
            continue
        ok = _civil_route_can_dispatch.py_func(
            int(tr), int(st.route_exporter_market[tr]), int(st.route_importer_market[tr]), int(st.region_id.shape[0]),
            st.route_hop_edges, st.route_edge_id, st.route_hop_count, st.route_origin_region, st.route_dest_region,
            st.region_market_id, mo, md, st.edge_from_region, st.edge_to_region, rl, rh, buf)
        if not ok:
            out.append(int(tr))
    return out


def _isolate(core):
    st = core.state
    st.region_market_id[11] = 4
    st.edge_capacity_max[13] = np.float32(0.0)  # Mars' link to the Earth hub: routes through Mars/Ceres lose their path
    return st


def _tick(core):
    st = core.state
    first = int(st.escrow_next_cargo_id)
    core.step_week()
    rows = [i for i in range(int(st.escrow_status.shape[0])) if int(st.escrow_status[i]) == ESCROW_IN_TRANSIT and int(st.escrow_cargo_id[i]) >= first]
    return sorted(
        (int(st.escrow_good_id[i]), int(st.escrow_origin_region[i]), int(st.escrow_dest_region[i]), int(st.escrow_buyer_entity_id[i]),
         int(st.escrow_seller_entity_id[i]), float(st.escrow_qty[i]), float(st.escrow_amount_money[i])) for i in rows)


def test_dropping_an_ineligible_route_changes_no_dispatch_of_the_valid_routes(warm_save):
    """The fixed game ships exactly the cargo that a game WITHOUT the ineligible routes ships (week by week), so the dropped request has
    no direct or indirect allocation effect; every valid cargo has the right source/destination markets and the books are closed."""
    a, b = _fresh(warm_save), _fresh(warm_save)
    sa, sb = _isolate(a), _isolate(b)
    bad = _ineligible(sa)
    assert bad, "setup: the isolation leaves routes whose dispatch is refused"
    shared = [tr for tr in bad if any(int(sa.route_exporter_market[v]) == int(sa.route_exporter_market[tr]) and int(sa.route_good_id[v]) == int(sa.route_good_id[tr])
                                      for v in np.flatnonzero(sa.route_active == 1) if int(v) not in bad)]
    assert shared, "setup: a refused route shares its exporter market and good with a valid one (it used to share the denominator)"
    sb.route_active[bad] = 0
    total = 0
    for _ in range(6):
        ca, cb = _tick(a), _tick(b)
        assert ca == cb, "valid-route allocation differs because of the ineligible requests"
        total += len(ca)
        mk = sa.market_owner_country_id
        for g, o, d, buyer, seller, q, amt in ca:
            if g >= STRATEGIC_MARKET_START:
                continue  # strategic reorders go by region owners, not market owners
            assert int(mk[int(sa.region_market_id[o])]) == (seller & 0xFFFFFFFF) and int(mk[int(sa.region_market_id[d])]) == (buyer & 0xFFFFFFFF)
            assert q > 0 and amt > 0
        assert escrow_errors(sa, *_n(sa)) == []
    assert total > 0


def test_a_valid_game_has_no_ineligible_route(warm_save):
    st = _fresh(warm_save).state
    assert _ineligible(st) == [], "without a market change every active civil route has endpoints: nothing is dropped"
