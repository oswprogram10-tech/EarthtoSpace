"""M4-2 transport structure (b): internal / border / sea edges, hop limit, canals, ice."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest

from game.core.constants import MAX_ROUTE_HOPS
from game.geo.schema import load_geo
from game.geo.transport import RegionSpec, TransportError, plan_transport

ROOT = Path(__file__).resolve().parents[1]
ARCTIC = ("sea.arctic", "sea.barents", "sea.kara", "sea.east_siberian", "sea.beaufort")
OWNERS = {"GBR": "GBR", "FRA": "FRA", "DEU": "PRU", "USA": "USA", "BRA": "BRZ", "IDN": "DEI",
          "IND": "GBR", "CAN": "GBR", "AUS": "GBR", "ZAF": "GBR"}
HUBS = {"GBR_SOUTH_WEST", "FRA_NIEVRE", "DEU_BRANDENBURG", "USA_NORTHEAST", "BRA_BAHIA", "IDN_RIAU"}


@pytest.fixture(scope="module")
def earth():
    geo, _ = load_geo(ROOT / "assets" / "maps" / "earth", check_pixels=False)
    regs = []
    for si, sc in enumerate(geo.state_codes):
        a = sc.split("_")[0]
        if a in OWNERS:
            uids = tuple(int(geo.province_uid[d]) for d in np.flatnonzero(geo.province_state_idx == si))
            regs.append(RegionSpec(sc, OWNERS[a], uids, hub=sc in HUBS))
    return geo, regs


def _pair(plan, a: str, b: str) -> dict:
    lo, hi = sorted((a, b))
    return next(e for e in plan.edges if e["from"] == lo and e["to"] == hi)


def test_every_region_reaches_every_other_within_the_hop_limit(earth):
    geo, regs = earth
    plan = plan_transport(geo, regs, ice=ARCTIC)
    assert plan.max_hops <= MAX_ROUTE_HOPS and plan.unreachable_pairs == 0
    kinds = {e["transport_kind"] for e in plan.edges}
    assert kinds == {"internal", "border", "sea"}
    # one edge per region pair whatever its route type (M42-008: 92 pairs had LAND_RAIL and SEA_CONVOY)
    pairs = [(e["from"], e["to"]) for e in plan.edges]
    assert len(pairs) == len(set(pairs)) and all(e["from"] < e["to"] for e in plan.edges)
    # internal edges stay inside one owner; border and sea edges join territories
    owner = {r.code: r.owner for r in regs}
    terr = {c: t for t, cs in plan.territories.items() for c in cs}
    for e in plan.edges:
        if e["transport_kind"] == "internal":
            assert owner[e["from"]] == owner[e["to"]]
        else:
            assert terr[e["from"]] != terr[e["to"]]
        if e["transport_kind"] == "border":
            assert owner[e["from"]] != owner[e["to"]]
    # each hub is one of its territory's regions; the flagged capitals are hubs
    assert set(HUBS) <= set(plan.hubs.values())


def test_suez_closed_goes_round_africa_and_open_is_faster(earth):
    geo, regs = earth
    closed = _pair(plan_transport(geo, regs, ice=ARCTIC), "GBR_SOUTH_WEST", "IND_WEST")
    opened = _pair(plan_transport(geo, regs, ice=ARCTIC, open_canals=["canal.suez"]), "GBR_SOUTH_WEST", "IND_WEST")
    assert closed["route_type"] == "SEA_CONVOY" and "canal.suez" not in closed["lanes"]
    assert "sea.south_atlantic" in closed["sea_path"]
    assert "canal.suez" in opened["lanes"] and opened["transit_weeks"] < closed["transit_weeks"]
    assert 18_000 < closed["km"] < 26_000 and 9_000 < opened["km"] < 14_000  # real voyages ~19,800 / ~11,500 km
    # lanes follow the row direction (from GBR): Gibraltar first
    assert opened["lanes"][0] == "strait.gibraltar"


def test_iced_seas_are_never_on_a_sea_route(earth):
    geo, regs = earth
    plan = plan_transport(geo, regs, ice=ARCTIC)
    for e in plan.edges:
        if e["transport_kind"] == "sea":
            assert not set(e["sea_path"]) & set(ARCTIC)
    free = plan_transport(geo, regs)
    assert any(set(e["sea_path"]) & set(ARCTIC) for e in free.edges if e["transport_kind"] == "sea")


def test_plan_does_not_depend_on_input_order(earth):
    geo, regs = earth
    shuffled = list(regs)
    random.Random(7).shuffle(shuffled)
    assert plan_transport(geo, regs, ice=ARCTIC).edges == plan_transport(geo, shuffled, ice=ARCTIC).edges


def test_exclave_on_the_same_landmass_is_joined_overland(earth):
    geo, _ = earth
    deu = [d for d in range(geo.n_provinces) if geo.province_codes[d].startswith("DEU-")]
    a = deu[0]
    touching = set(geo.neighbor_idx[geo.neighbor_ptr[a]: geo.neighbor_ptr[a + 1]].tolist())
    b = next(d for d in deu[1:] if d not in touching)
    regs = [RegionSpec("X_A", "X", (int(geo.province_uid[a]),), hub=True),
            RegionSpec("X_B", "X", (int(geo.province_uid[b]),))]
    plan = plan_transport(geo, regs)
    assert len(plan.territories) == 2
    assert [(e["transport_kind"], e["route_type"]) for e in plan.edges] == [("internal", "LAND_RAIL")]


def test_bad_inputs_are_refused(earth):
    geo, regs = earth
    sea_uid = int(geo.province_uid[geo.province_codes.index("sea.north_sea")])
    with pytest.raises(TransportError):
        plan_transport(geo, [RegionSpec("S", "X", (sea_uid,))])
    with pytest.raises(TransportError):
        plan_transport(geo, [regs[0], RegionSpec("DUP", regs[0].owner, regs[0].province_uids[:1])])
    gbr = [r for r in regs if r.code.startswith("GBR_")]
    two_hubs = [RegionSpec(r.code, r.owner, r.province_uids, hub=True) for r in gbr]
    with pytest.raises(TransportError):
        plan_transport(geo, two_hubs)
