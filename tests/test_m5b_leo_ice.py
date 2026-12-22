"""ETS-M5B-FAIR-EXPORT-SHARE-ALL-R1: in every game a contested export of a strategic good is shared by requested volume
(design 7.4) out of what may really leave (stock above the existing export reserve). Found with ETS-M5B-LEO-ICE-R1: the
low-orbit hub got no ice once the uncrewed Shackleton start stopped making any."""

from __future__ import annotations

import numpy as np
import pytest

from game.core.constants import ESCROW_IN_TRANSIT
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.economy.logistics import find_market_connecting_path
from game.economy.market import stage4_clear_markets_and_trade
from game.economy.orders import stage3_aggregate_orders
from tools.m5b_fair_share_ab import run as books
from tools.m5b_leo_ice_ledger import HUB, ICE, K, export_reserve, orders, run, start


def _contest(kind: str, volumes: dict[str, float], spare: float = 100.0):
    """One stage 4 at a week when Ceres can ship: only the given India -> importer ice routes, in the given slot order,
    and Ceres holding ``spare`` above its export reserve. Returns (state, reserve, {importer: shipped})."""
    core = start(kind, 777)
    for _ in range(8):
        core.step_week()
    st = core.state
    code = {st.country_idx_to_code[int(o)]: m for m, o in enumerate(st.market_owner_country_id.tolist())}
    # every other slot is taken by a route for one unit of another good, so stage 4 can open no ice route of its own
    st.route_active[:] = 1
    st.route_good_id[:] = 0
    st.route_exporter_market[:], st.route_importer_market[:], st.route_volume[:] = code["INI"], code["CHI"], 1.0
    st.region_reorder_req[:] = 0.0
    st.edge_capacity_used[:] = 0.0
    ceres = int(st.region_code_to_idx["asteroid_ceres"])
    port = int(st.region_code_to_idx["earth_ini_shriharikota"])
    stage3_aggregate_orders(st)
    st.region_stockpile[port, K] = 0.0
    st.region_reorder_req[:, :] = 0.0  # no home orders: the routes alone compete
    for slot, (to, vol) in enumerate(volumes.items()):
        st.route_active[slot] = 1
        st.route_good_id[slot] = ICE
        st.route_exporter_market[slot], st.route_importer_market[slot] = code["INI"], code[to]
        st.route_volume[slot], st.route_hop_count[slot], st.route_deficit_streak[slot] = vol, 0, 0
        st.route_origin_region[slot] = st.route_dest_region[slot] = -1
        _o, _d, edges = find_market_connecting_path(st, code["INI"], code[to])
        st.route_edge_id[slot], st.route_hop_count[slot] = edges[0], len(edges)
        st.route_hop_edges[slot, :] = -1
        st.route_hop_edges[slot, :len(edges)] = edges
        # a price that pays: the volume moves the same way for every route
        st.market_base_price[code[to], ICE] = 5000.0
    used = float(np.where((st.bldg_region_id[:, None] == ceres) & (st.bldg_in_good_ids == ICE), st.bldg_submitted_in_qty, 0.0).sum())
    st.region_stockpile[ceres, K] = export_reserve(st)[ceres] + used + spare
    st.region_stockpile[[r for r in range(st.region_id.shape[0]) if r != ceres], K] = 0.0
    first = int(st.escrow_next_cargo_id)
    stage4_clear_markets_and_trade(st)
    got = dict.fromkeys(volumes, 0.0)
    back = {m: c for c, m in code.items()}
    for i in np.flatnonzero((st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_good_id == ICE) & (st.escrow_cargo_id >= first)).tolist():
        assert int(st.escrow_origin_region[i]) == ceres
        got[back[int(st.region_market_id[int(st.escrow_dest_region[i])])]] += float(st.escrow_qty[i])
    return st, float(export_reserve(st)[ceres]), got


@pytest.mark.parametrize("volumes", [{"IDN": 300.0, "USA": 100.0}, {"USA": 100.0, "IDN": 300.0},
                                     {"IDN": 200.0, "EUR": 200.0, "USA": 400.0}])
def test_contested_ice_is_shared_by_requested_volume_whatever_the_slot_order(volumes):
    st, reserve, got = _contest("uncrewed", volumes)
    total = sum(volumes.values())
    for to, vol in volumes.items():
        assert got[to] == pytest.approx(100.0 * vol / total, rel=1e-3), got
    ceres = int(st.region_code_to_idx["asteroid_ceres"])
    assert float(st.region_stockpile[ceres, K]) >= reserve - 1e-6, "the exporter keeps its own reserve"


def test_enough_ice_for_everyone_ships_every_request_in_full():
    _st, _reserve, got = _contest("uncrewed", {"IDN": 30.0, "USA": 10.0}, spare=500.0)
    assert got["IDN"] == pytest.approx(3.0 * got["USA"], rel=1e-3) and got["USA"] >= 9.0 - 1e-6


def test_the_normal_start_shares_the_same_way():
    """One rule for every game: no scenario, start or test switch changes how a contested export is shared."""
    for volumes in ({"IDN": 300.0, "USA": 100.0}, {"USA": 100.0, "IDN": 300.0}):
        _st, _reserve, got = _contest("normal", volumes)
        assert got["IDN"] == pytest.approx(75.0, rel=1e-3) and got["USA"] == pytest.approx(25.0, rel=1e-3), got


@pytest.mark.parametrize("scenario,ai", [("m1", "off"), ("1836", "all"), ("1957", "all"), ("2035", "all")])
def test_books_close_every_week_in_every_scenario(scenario, ai):
    """Money, goods, reserved cash, cargo payments and the exporters' own reserves (tools/m5b_fair_share_ab.py)."""
    r = books(scenario, 40, 42, ai)
    assert r["errors"] == [] and r["under_reserve"] == 0


def test_the_hub_lives_on_its_orders_through_the_uncrewed_start():
    """Before the fix (AI off, seed 777): ice 0 from W104, oxygen 0 from W123, nobody left at W149."""
    r = run("uncrewed", weeks=160)
    assert not r["errors"], r["errors"][:5]
    hub = r["hub"]
    assert min(h["ice"] for h in hub) > 400.0
    assert max(h["o2_short"] for h in hub) == 0.0 and max(h["died"] for h in hub) <= 5
    assert all(b["people"] >= a["people"] - 5 for a, b in zip(hub, hub[1:]))
    assert hub[-1]["people"] > 2_300
    # paid like any cargo: nothing is free, nothing is refunded or paid twice
    m = r["money"]
    assert m["refunded"] == 0.0 and m["escrowed"] == pytest.approx(m["paid"] + m["in_transit"])


def test_save_and_reload_in_the_middle_ends_the_same(tmp_path):
    def on(core, until):
        while int(core.state.current_week) < until:
            core.enqueue_commands(orders(core))
            core.step_week()
        return core

    core = on(start("uncrewed", 777), 62)
    assert int(core.state.region_code_to_idx[HUB]) >= 0
    p = save_simulation(core, tmp_path / "leo.sav")
    again = load_simulation(p, experiment=context_of(core))
    assert on(core, 90).get_state_hash() == on(again, 90).get_state_hash()
