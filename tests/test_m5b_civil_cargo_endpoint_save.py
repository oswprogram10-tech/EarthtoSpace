"""ETS-M5B-CIVIL-CARGO-ENDPOINT-SAVE-R1: a cargo's recorded endpoints, path, freight cost and capacity agree.

Found on a normal 2035 game (EUR, seed 1000, AI OFF, no commands): when Ceres became independent (market 3 -> 6) the
trade routes that had been laid while it was part of market 3 kept their old regions and path. The market stage then
replaced the endpoint that no longer belonged to the route's market from the market tables but dispatched on the
route's older path. One tick after week 6695 two ordinary civil cargos were recorded 10 -> 3 with a path that ended in
region 11 and 3 -> 10 with a path that did not start in region 3; the persistence check (rightly) refused every save
after that.

Here the same thing is made small and fast: a normal 2035 game is run for 80 weeks, then one region is moved to another
market (what an independence or transfer does to a route) and the following weeks are checked. Fixed: a cargo whose
endpoints and path agree ships exactly as before; one that does not goes by the existing region-to-region path between
the endpoints it already has, with that path's freight cost, or does not ship at all. The strict save check is kept
as it was (a corrupted file is refused, never repaired).
"""

from __future__ import annotations

import numpy as np
import pytest

import game.core  # noqa: F401
import game.core.engine as engine_mod
from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_IN_TRANSIT, MAX_ROUTE_HOPS, STRATEGIC_MARKET_START
from game.core.commands import ReleaseRegionCommand
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, escrow_errors, load_simulation, save_simulation
from game.economy.accounting import verify_invariants
from game.economy.logistics import build_region_path_tables
from game.economy.market import (
    _freight_path_surcharge,
    _freight_path_walks,
    compute_effective_surcharge,
    compute_latitude_multiplier,
    compute_phase_penalty,
)

EUR = 2
WARM_WEEKS = 80


@pytest.fixture(scope="module")
def warm_save(tmp_path_factory):
    """A valid, ordinary 2035 game at week 80: routes exist and carry cargo (no AI, no player commands)."""
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    core.set_player_country(EUR)
    for _ in range(WARM_WEEKS):
        core.step_week()
    st = core.state
    assert escrow_errors(st, int(st.region_id.shape[0]), int(st.edge_id.shape[0])) == []
    path = tmp_path_factory.mktemp("civil_cargo") / "warm.sav"
    save_simulation(core, path)
    return path


def _fresh(warm_save):
    core = load_simulation(warm_save)
    core.set_player_country(EUR)
    return core


def _n(st):
    return int(st.region_id.shape[0]), int(st.edge_id.shape[0])


def _stale_sides(st):
    """(routes whose stored origin region left the exporter market, routes whose stored destination left the importer)."""
    o = d = 0
    for tr in np.flatnonzero(st.route_active == 1):
        if int(st.region_market_id[int(st.route_origin_region[tr])]) != int(st.route_exporter_market[tr]):
            o += 1
        if int(st.region_market_id[int(st.route_dest_region[tr])]) != int(st.route_importer_market[tr]):
            d += 1
    return o, d


def _cargo_rows(st, first_id):
    return [i for i in range(int(st.escrow_status.shape[0]))
            if int(st.escrow_status[i]) == ESCROW_IN_TRANSIT and int(st.escrow_cargo_id[i]) >= first_id]


def _step_and_capture(core, monkeypatch):
    """One week; also the cargos the market stage dispatched, read the instant that stage returns."""
    box: dict = {}
    real = engine_mod.stage4_clear_markets_and_trade

    def wrapped(state, *a, **k):
        first = int(state.escrow_next_cargo_id)
        out = real(state, *a, **k)
        box["rows"] = _cargo_rows(state, first)
        box["week"] = int(state.current_week)
        box["price"] = state.market_current_price.copy()
        box["snap"] = {
            n: getattr(state, n)[box["rows"]].copy() if box["rows"] else getattr(state, n)[:0].copy()
            for n in ("escrow_origin_region", "escrow_dest_region", "escrow_good_id", "escrow_qty", "escrow_amount_money",
                      "escrow_buyer_entity_id", "escrow_seller_entity_id", "escrow_edge_id", "escrow_path_len")
        }
        box["snap"]["path"] = state.escrow_path_edges[box["rows"]].copy() if box["rows"] else state.escrow_path_edges[:0].copy()
        return out

    monkeypatch.setattr(engine_mod, "stage4_clear_markets_and_trade", wrapped)
    money0 = core.state.total_system_money()
    core.step_week()
    monkeypatch.setattr(engine_mod, "stage4_clear_markets_and_trade", real)
    box["money_moved"] = core.state.total_system_money() - money0  # a whole week: the books are closed (sources and sinks are explicit)
    return box


def _surcharge_by_hand(st, path, plen, week, prop_price):
    total = 0.0
    for k in range(plen):
        e = int(path[k])
        pph = compute_phase_penalty(week, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e]))
        rf = int(st.edge_from_region[e])
        lat = compute_latitude_multiplier(float(st.region_latitude[rf])) if int(st.region_has_atmosphere[rf]) == 1 else 1.0
        total += compute_effective_surcharge(float(st.edge_delta_v[e]), prop_price, 0.05, 1.0, pph) * lat
    return total


def _assert_cargo_consistent(st, box, label):
    """Each dispatched cargo: regions in the markets of the countries that pay and are paid, path walks origin -> destination,
    the current edge is the first hop, quantity and money are positive and (civil) the money is quantity x (price + THAT path's freight)."""
    snap, price = box["snap"], box["price"]
    assert len(box["rows"]) > 0, f"{label}: a week with no new cargo proves nothing"
    mk_owner = st.market_owner_country_id
    for j in range(len(box["rows"])):
        o, d = int(snap["escrow_origin_region"][j]), int(snap["escrow_dest_region"][j])
        plen = int(snap["escrow_path_len"][j])
        path = snap["path"][j]
        node = o
        for k in range(plen):
            e = int(path[k])
            a, b = int(st.edge_from_region[e]), int(st.edge_to_region[e])
            assert node in (a, b), f"{label}: cargo {j} edge {e}({a}-{b}) does not touch region {node}"
            node = b if node == a else a
        assert node == d, f"{label}: cargo {j} path ends at {node}, recorded destination {d}"
        assert len(set(path[:plen].tolist())) == plen
        assert int(snap["escrow_edge_id"][j]) == int(path[0])
        qty, money = float(snap["escrow_qty"][j]), float(snap["escrow_amount_money"][j])
        assert qty > 0.0 and money > 0.0, f"{label}: cargo {j} would be a free or empty delivery"
        buyer = int(snap["escrow_buyer_entity_id"][j]) & 0xFFFFFFFF
        seller = int(snap["escrow_seller_entity_id"][j]) & 0xFFFFFFFF
        g = int(snap["escrow_good_id"][j])
        if g >= STRATEGIC_MARKET_START:
            # a strategic cargo is either a region-to-region reorder (the regions' owners) or a market route's strategic leg
            # (the markets' owners); either way the two ends must be the buyer's and the seller's, never a third party's
            by_owner = int(st.region_owner_country_id[d]) == buyer and int(st.region_owner_country_id[o]) == seller
            by_market = int(mk_owner[int(st.region_market_id[d])]) == buyer and int(mk_owner[int(st.region_market_id[o])]) == seller
            assert by_owner or by_market, f"{label}: strategic cargo {j} ends belong to neither the owners nor the markets of its parties"
        else:
            # ordinary civil trade is market to market: the buyer owns the importing market, the seller the exporting one
            assert int(mk_owner[int(st.region_market_id[d])]) == buyer, f"{label}: destination region {d} is not the buyer's market"
            assert int(mk_owner[int(st.region_market_id[o])]) == seller, f"{label}: origin region {o} is not the seller's market"
            m_exp = int(st.region_market_id[o])
            want = qty * (float(price[m_exp, g]) + _surcharge_by_hand(st, path, plen, box["week"], float(price[m_exp, 50])))
            assert money == pytest.approx(want, rel=1e-9, abs=1e-9), f"{label}: cargo {j} money {money} != quantity x (price + this path's freight) {want}"


# ---------------------------------------------------------------- the bug, both directions
@pytest.mark.parametrize(
    "moved_region,to_market,sides",
    [
        (11, 4, "origin"),   # Ceres leaves market 3: routes that started there (exporter side) keep the old path
        (10, 3, "both"),     # Mars joins market 3: routes on both ends of the stale path
    ],
)
def test_market_change_never_dispatches_a_cargo_whose_path_misses_its_endpoints(warm_save, monkeypatch, moved_region, to_market, sides):
    core = _fresh(warm_save)
    st = core.state
    st.region_market_id[moved_region] = to_market
    stale_o, stale_d = _stale_sides(st)
    if sides == "origin":
        assert stale_o > 0, "the test must start with routes whose stored origin left their market"
    else:
        assert stale_o > 0 and stale_d > 0, "the test must start with stale routes in BOTH directions"
    dispatched = 0
    for _ in range(8):
        box = _step_and_capture(core, monkeypatch)
        dispatched += len(box["rows"])
        assert escrow_errors(st, *_n(st)) == [], "every in-transit cargo must pass the strict persistence check"
        if box["rows"]:
            _assert_cargo_consistent(st, box, f"week {box['week']}")
        assert abs(box["money_moved"]) < 1e-6 * max(1.0, abs(st.total_system_money())), "no money is created or destroyed in the week"
    assert dispatched > 0


def test_game_with_the_market_change_saves_and_reloads(warm_save, tmp_path):
    core = _fresh(warm_save)
    st = core.state
    st.region_market_id[10] = 3
    for _ in range(8):
        core.step_week()
    back = load_simulation(save_simulation(core, tmp_path / "after.sav"))
    assert back.state.compute_state_hash() == core.state.compute_state_hash()


@pytest.mark.parametrize("ai", [False, True], ids=["ai_off", "ai_on"])
@pytest.mark.parametrize("moved_region,to_market", [(11, 4), (10, 3)])
def test_goods_and_money_stay_closed_while_stale_routes_ship(warm_save, moved_region, to_market, ai):
    """Every good (not only the money) balances each week: stock + cargo changes only by what was produced, consumed or lost."""
    core = _fresh(warm_save)
    st = core.state
    st.region_market_id[moved_region] = to_market
    assert _stale_sides(st)[0] > 0, "setup: a route's stored origin left its market"
    first = int(st.escrow_next_cargo_id)
    for _ in range(8):
        if ai:
            countries = [c for c in range(int(st.country_id.shape[0])) if c != EUR]
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), countries))
        goods0, money0 = st.snapshot_all_goods(), st.total_system_money()
        core.step_week()
        verify_invariants(st, goods0, money0)
        assert escrow_errors(st, *_n(st)) == []
    assert int(st.escrow_next_cargo_id) > first, "cargo was dispatched in these weeks"


# ---------------------------------------------------------------- no eligible route: nothing ships, nothing is paid
def test_no_region_path_between_the_endpoints_ships_nothing(warm_save, monkeypatch):
    """Mars' link to the Earth hub (edge 13) is closed and Ceres leaves market 3. A route still holding Mars -> Ceres
    (edge 15) has no region path from Mars to market 3, so it must ship nothing; before the fix it shipped a cargo recorded
    Mars -> Earth whose path ended at Ceres."""
    core = _fresh(warm_save)
    st = core.state
    st.edge_capacity_max[13] = np.float32(0.0)
    st.region_market_id[11] = 4
    hops, lens = build_region_path_tables(st)
    mars, india = 10, 3
    assert int(lens[mars, india]) == 0, "setup: no region path from Mars to India"
    stale = [tr for tr in np.flatnonzero(st.route_active == 1)
             if int(st.route_origin_region[tr]) == mars or int(st.route_dest_region[tr]) == mars]
    assert stale, "setup: a route that uses Mars is still active"
    for _ in range(6):
        box = _step_and_capture(core, monkeypatch)
        assert escrow_errors(st, *_n(st)) == []
        s = box["snap"]
        for j in range(len(box["rows"])):
            pair = (int(s["escrow_origin_region"][j]), int(s["escrow_dest_region"][j]))
            assert pair not in ((mars, india), (india, mars)), "a cargo between regions with no path must not exist"
        if box["rows"]:
            _assert_cargo_consistent(st, box, f"week {box['week']}")
        assert abs(box["money_moved"]) < 1e-6 * max(1.0, abs(st.total_system_money()))


# ---------------------------------------------------------------- the strict save check is unchanged
def _a_live_cargo(core):
    st = core.state
    rows = _cargo_rows(st, 0)
    assert rows
    return rows[0]


def test_a_cargo_with_the_reported_defects_is_still_refused_not_repaired(warm_save, tmp_path):
    for defect in ("ends_elsewhere", "does_not_start"):
        core = _fresh(warm_save)
        st = core.state
        i = next(r for r in _cargo_rows(st, 0) if int(st.escrow_path_len[r]) == 1)
        e = int(st.escrow_path_edges[i, 0])
        a, b = int(st.edge_from_region[e]), int(st.edge_to_region[e])
        other = next(r for r in range(int(st.region_id.shape[0])) if r not in (a, b))
        if defect == "ends_elsewhere":
            st.escrow_origin_region[i], st.escrow_dest_region[i] = a, other
        else:
            st.escrow_origin_region[i], st.escrow_dest_region[i] = other, b
        n_live = int((st.escrow_status == ESCROW_IN_TRANSIT).sum())
        with pytest.raises(SaveLoadError):
            load_simulation(save_simulation(core, tmp_path / f"{defect}.sav"))
        assert int((st.escrow_status == ESCROW_IN_TRANSIT).sum()) == n_live, "nothing was discarded from the running game"


# ---------------------------------------------------------------- the two small kernels
def _graph():
    # regions 0-1-2-3 in a line plus a 1-3 shortcut; edges: 0:(0,1) 1:(1,2) 2:(2,3) 3:(1,3)
    return np.array([0, 1, 2, 1], dtype=np.int32), np.array([1, 2, 3, 3], dtype=np.int32)


@pytest.mark.parametrize(
    "orig,dest,path,ok",
    [
        (0, 1, [0], True),
        (1, 0, [0], True),            # edges are undirected
        (0, 3, [0, 3], True),
        (0, 3, [0, 1, 2], True),
        (3, 0, [2, 1, 0], True),
        (0, 3, [0, 1], False),        # ends at region 2
        (3, 0, [0, 3], False),        # does not start at 3
        (0, 2, [0, 3, 2], True),
        (0, 1, [0, 0], False),        # repeats an edge
        (1, 1, [0], False),           # same origin and destination
        (0, 3, [], False),
        (0, 9, [0], False),           # destination outside the graph
        (-1, 1, [0], False),
        (0, 1, [7], False),           # edge outside the graph
    ],
)
def test_freight_path_walks(orig, dest, path, ok):
    ef, et = _graph()
    buf = np.full(MAX_ROUTE_HOPS, -1, dtype=np.int32)
    buf[: len(path)] = path
    assert bool(_freight_path_walks(orig, dest, buf, len(path), 4, ef, et)) is ok


def test_freight_path_surcharge_is_the_sum_over_the_hops():
    ef = np.array([0, 1], dtype=np.int32)
    dv = np.array([3.0, 5.0], dtype=np.float32)
    syn = np.array([1, 10], dtype=np.int32)
    off = np.array([0, 2], dtype=np.int32)
    lat = np.array([0.5, 0.0, 0.0], dtype=np.float64)
    atm = np.array([1, 0, 0], dtype=np.int8)
    buf = np.array([0, 1, -1, -1, -1, -1][:MAX_ROUTE_HOPS], dtype=np.int32)
    week, prop = 7, 12.5
    want = 0.0
    for e in (0, 1):
        pph = compute_phase_penalty(week, int(off[e]), int(syn[e]))
        m = compute_latitude_multiplier(float(lat[int(ef[e])])) if atm[int(ef[e])] == 1 else 1.0
        want += compute_effective_surcharge(float(dv[e]), prop, 0.05, 1.0, pph) * m
    got = _freight_path_surcharge(buf, 2, week, prop, ef, dv, syn, off, lat, atm)
    assert got == pytest.approx(want, rel=1e-12)
    assert _freight_path_surcharge(buf, 0, week, prop, ef, dv, syn, off, lat, atm) == 0.0


# ---------------------------------------------------------------- the real timeline (slow)
@pytest.mark.slow
def test_normal_2035_eur_seed1000_through_the_reported_weeks_saves_and_reloads(tmp_path):
    """The reported game: 2035, EUR, seed 1000, AI off. Ceres became independent by itself at week 6669 until the capability
    score counted imported alloys/steel (COLONY-R1); its owner now releases it in that week by command. A save at week
    6695 plus one tick used to produce the two invalid cargos (359079, 359091) and an unloadable save; week 7178 had
    five more. Every week from 6660 to 7180 must hold only valid cargo, and the saves at 6695, 6696 and 7178 must reload."""
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=1000)
    core.set_player_country(EUR)
    st = core.state
    n_r, n_e = _n(st)
    changed = False
    last_market = st.region_market_id.copy()
    ceres = st.region_code_to_idx["asteroid_ceres"]
    while st.current_week < 7180:
        if st.current_week == 6668:
            assert not changed and _stale_sides(st) == (0, 0)
            core.enqueue_commands([ReleaseRegionCommand(country_id=int(st.region_owner_country_id[ceres]), region_ids=(ceres,),
                                                        release_type="INDEPENDENT", custom_name="", play_as=False)])
        core.step_week()
        if st.current_week == 6669:
            assert min(_stale_sides(st)) > 0, "routes laid while Ceres was in its old market are what the bug needed"
        w = int(st.current_week)
        if not np.array_equal(st.region_market_id, last_market):
            changed = True
            last_market = st.region_market_id.copy()
        if w >= 6660:
            assert escrow_errors(st, n_r, n_e) == [], f"week {w}"
        if w in (6695, 6696, 7178):
            back = load_simulation(save_simulation(core, tmp_path / f"w{w}.sav"))
            assert back.state.compute_state_hash() == core.state.compute_state_hash(), f"week {w}"
    assert changed, "Ceres' market change is part of this timeline"
    assert abs(st.total_system_money() - 234544000.0) < 1.0, "money stays closed"
