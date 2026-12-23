"""ETS-M5B-CARGO-MARKET-ENDPOINT-R2: a NEW dispatch's origin and destination must belong to the route's exporter / importer MARKET.

Independent Windows review of cargo R1 (46ec8ba) found the same stale-route defect still open in R1 and in the baseline: on the
valid 2035 EUR seed-1000 AI-OFF game at week 6695, with external edges 3 and 7 closed, market 3 -> market 2 had no replacement
endpoint (-1 in the market tables), so the endpoint was taken from the first edge of the stored path without looking at its market;
market 3's seller dispatched good 19 (quantity 14) from region 11, which is market 6 (escrow 1889.793974, settled to the market-3
seller). The physical path was valid, so the strict save check passed.

Here the same thing is made small: the normal 2035 game at week 80, Ceres (region 11) moved to another market and the two external
edges of region 3 closed, so market 3 -> 2 has no endpoint of its own. Fixed in the dispatch only: the chosen origin and destination are
checked against the exporter and importer market; with no endpoint of the right market (or no path for it) the dispatch is refused
(nothing debited, no stock taken, no reservation). Cargo already in transit and persisted routes are not touched; the R1 reroute and every
valid trajectory are exactly as before (the long-run equality is checked in the report with the hashes of 640 weeks).
"""

from __future__ import annotations

import numpy as np
import pytest

import game.core  # noqa: F401
import game.core.engine as engine_mod
from game.core.constants import ESCROW_IN_TRANSIT, STRATEGIC_MARKET_START
from game.core.persistence import escrow_errors, load_simulation, save_simulation

from test_m5b_civil_cargo_endpoint_save import (  # noqa: E402,F401  (the R1 helpers and its warm 2035 save)
    EUR,
    _assert_cargo_consistent,
    _cargo_rows,
    _fresh,
    _n,
    _step_and_capture,
    warm_save,
)

CERES, HUB_EDGE_A, HUB_EDGE_B = 11, 3, 7  # region 11; edges 3 (region 3 - hub) and 7 (region 1 - region 3) close region 3's links


def _isolate_market_3(core, to_market: int = 4):
    st = core.state
    st.region_market_id[CERES] = to_market  # what an independence / transfer does to a route's old endpoint
    st.edge_capacity_max[HUB_EDGE_A] = np.float32(0.0)
    st.edge_capacity_max[HUB_EDGE_B] = np.float32(0.0)
    return st


def _civil(box):
    s = box["snap"]
    return [j for j in range(len(box["rows"])) if int(s["escrow_good_id"][j]) < STRATEGIC_MARKET_START]


def _backing_route(st, box, j) -> bool:
    """A civil cargo is market-to-market: some active route of the same good runs from the market of its origin to the market of
    its destination (the buyer owns the importing market, the seller the exporting one)."""
    s = box["snap"]
    o, d, g = int(s["escrow_origin_region"][j]), int(s["escrow_dest_region"][j]), int(s["escrow_good_id"][j])
    mo, md = int(st.region_market_id[o]), int(st.region_market_id[d])
    return bool(np.any((st.route_active == 1) & (st.route_good_id == g) & (st.route_exporter_market == mo) & (st.route_importer_market == md)))


@pytest.mark.parametrize("to_market", [4, 2])
def test_no_civil_cargo_leaves_a_region_that_is_not_in_the_sellers_market(warm_save, monkeypatch, to_market):
    core = _fresh(warm_save)
    st = _isolate_market_3(core, to_market)
    stale = [tr for tr in np.flatnonzero(st.route_active == 1) if int(st.route_exporter_market[tr]) == 3 or int(st.route_importer_market[tr]) == 3]
    assert stale, "setup: routes of market 3 are active"
    shipped = 0
    for _ in range(10):
        box = _step_and_capture(core, monkeypatch)
        assert escrow_errors(st, *_n(st)) == [], "every in-transit cargo passes the strict persistence check"
        mk_owner = st.market_owner_country_id
        s = box["snap"]
        for j in _civil(box):
            o, d = int(s["escrow_origin_region"][j]), int(s["escrow_dest_region"][j])
            seller, buyer = int(s["escrow_seller_entity_id"][j]) & 0xFFFFFFFF, int(s["escrow_buyer_entity_id"][j]) & 0xFFFFFFFF
            assert int(mk_owner[int(st.region_market_id[o])]) == seller, f"week {box['week']}: origin region {o} is not in the seller's market"
            assert int(mk_owner[int(st.region_market_id[d])]) == buyer, f"week {box['week']}: destination region {d} is not in the buyer's market"
            assert _backing_route(st, box, j), f"week {box['week']}: cargo {j} has no route from its origin market to its destination market"
            assert not (o == CERES and seller == int(mk_owner[3])), "the reported cargo: market 3's seller shipping from the region that left"
            shipped += 1
        if box["rows"]:
            _assert_cargo_consistent(st, box, f"week {box['week']}")  # R1's whole-cargo consistency still holds
        assert abs(box["money_moved"]) < 1e-6 * max(1.0, abs(st.total_system_money())), "the books stay closed"
    assert shipped > 0, "other civil trade still flows: only the new dispatch of the wrong endpoint is refused"


def test_the_game_reloads_and_continues_identically_after_the_refusals(warm_save, tmp_path):
    core = _fresh(warm_save)
    st = _isolate_market_3(core)
    for k in range(8):
        core.step_week()
        back = load_simulation(save_simulation(core, tmp_path / f"w{k}.sav"))
        assert back.state.compute_state_hash() == st.compute_state_hash()
        assert escrow_errors(back.state, *_n(back.state)) == []


def test_cargo_already_in_transit_is_not_revalidated_or_changed(warm_save):
    """Rights and settlement of a cargo dispatched before the change are untouched: its row stays as it was until it settles."""
    core = _fresh(warm_save)
    st = core.state
    rows = _cargo_rows(st, 0)
    assert len(rows) > 5, "setup: cargo is in transit at week 80"
    keep = {int(st.escrow_cargo_id[i]): tuple(int(x) if k != "amt" else float(x) for k, x in (
        ("o", st.escrow_origin_region[i]), ("d", st.escrow_dest_region[i]), ("buy", st.escrow_buyer_entity_id[i]),
        ("sell", st.escrow_seller_entity_id[i]), ("g", st.escrow_good_id[i]))) + (float(st.escrow_amount_money[i]), float(st.escrow_qty[i]))
            for i in rows}
    _isolate_market_3(core)
    seen_settled = 0
    for _ in range(6):
        core.step_week()
        live = {int(st.escrow_cargo_id[i]): i for i in range(int(st.escrow_status.shape[0])) if int(st.escrow_status[i]) == ESCROW_IN_TRANSIT}
        for cid, row in keep.items():
            if cid in live:
                i = live[cid]
                now = tuple(int(x) for x in (st.escrow_origin_region[i], st.escrow_dest_region[i], st.escrow_buyer_entity_id[i],
                                             st.escrow_seller_entity_id[i], st.escrow_good_id[i])) + (float(st.escrow_amount_money[i]), float(st.escrow_qty[i]))
                assert now == row, f"in-flight cargo {cid} was changed"
            else:
                seen_settled += 1  # delivered (settled to its recorded seller) and gone: never rewritten
        assert escrow_errors(st, *_n(st)) == []
    assert seen_settled > 0, "some of them reached their destination during the six weeks"


def test_a_valid_game_is_dispatched_exactly_as_before(warm_save, monkeypatch):
    """No market change: every new civil cargo is backed by an active route of its two markets (the valid baseline path)."""
    core = _fresh(warm_save)
    st = core.state
    for _ in range(6):
        box = _step_and_capture(core, monkeypatch)
        for j in _civil(box):
            assert _backing_route(st, box, j)
        if box["rows"]:
            _assert_cargo_consistent(st, box, f"week {box['week']}")
        assert escrow_errors(st, *_n(st)) == []


def test_no_endpoint_of_the_right_market_ships_nothing(warm_save, monkeypatch):
    """Both sides negative: with Ceres gone AND Mars (region 10) moved to a third market, routes between markets 3 and 2 have no region of
    the right market at either end that is connected; no cargo may ship between those markets, and nothing is debited for it."""
    core = _fresh(warm_save)
    st = _isolate_market_3(core, 4)
    st.region_market_id[10] = 5
    for _ in range(8):
        box = _step_and_capture(core, monkeypatch)
        s = box["snap"]
        for j in _civil(box):
            o, d = int(s["escrow_origin_region"][j]), int(s["escrow_dest_region"][j])
            mo, md = int(st.region_market_id[o]), int(st.region_market_id[d])
            assert _backing_route(st, box, j)
            assert not ({mo, md} == {2, 3}), "no cargo between markets 3 and 2: neither has an endpoint region of its own market"
        assert escrow_errors(st, *_n(st)) == []
        assert abs(box["money_moved"]) < 1e-6 * max(1.0, abs(st.total_system_money()))
