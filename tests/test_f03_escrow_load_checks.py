"""F-03: a save whose in-transit cargo points at nothing is refused.

Before: validate_loaded_state checked escrow rows with ``escrow_status != 0``, but IN_TRANSIT is 0 and an
empty slot is -1, so it checked every row except the cargo actually in transit. A save whose in-transit
cargo went to region 9999 (or was owed to a buyer that does not exist) loaded, and the settlement then
indexed a region that is not there or credited the money to nobody.
"""

from __future__ import annotations

import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_IN_TRANSIT, OWNER_COUNTRY, OWNER_POP, encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation


@pytest.fixture(scope="module")
def core_with_cargo():
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=42)
    n_c = int(core.state.country_id.shape[0])
    for _ in range(80):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
        core.step_week()
        if (core.state.escrow_status == ESCROW_IN_TRANSIT).any():
            break
    assert (core.state.escrow_status == ESCROW_IN_TRANSIT).any(), "no cargo in transit to test with"
    return core


def _first_live(core):
    return int((core.state.escrow_status == ESCROW_IN_TRANSIT).nonzero()[0][0])


def test_a_good_save_with_cargo_loads(core_with_cargo, tmp_path):
    other = load_simulation(save_simulation(core_with_cargo, tmp_path / "ok.sgs"))
    assert other.state.compute_state_hash() == core_with_cargo.state.compute_state_hash()


CORRUPTIONS = {
    "dest_region": lambda st, i: st.escrow_dest_region.__setitem__(i, 9999),
    "dest_region_none": lambda st, i: st.escrow_dest_region.__setitem__(i, -1),
    "origin_region": lambda st, i: st.escrow_origin_region.__setitem__(i, 9999),
    "good": lambda st, i: st.escrow_good_id.__setitem__(i, 999),
    "qty": lambda st, i: st.escrow_qty.__setitem__(i, -5.0),
    "money": lambda st, i: st.escrow_amount_money.__setitem__(i, float("nan")),
    "buyer": lambda st, i: st.escrow_buyer_entity_id.__setitem__(i, encode_owner_entity_id(OWNER_POP, 10**6)),
    "seller": lambda st, i: st.escrow_seller_entity_id.__setitem__(i, encode_owner_entity_id(OWNER_COUNTRY, 99)),
    "path_len": lambda st, i: st.escrow_path_len.__setitem__(i, 0),
    "hop": lambda st, i: st.escrow_current_hop.__setitem__(i, int(st.escrow_path_len[i])),
    "edge": lambda st, i: st.escrow_path_edges.__setitem__((i, 0), 10**6),
    "status": lambda st, i: st.escrow_status.__setitem__(i, 7),
}


@pytest.mark.parametrize("what", sorted(CORRUPTIONS))
def test_broken_in_transit_cargo_is_refused(core_with_cargo, tmp_path, what):
    st = core_with_cargo.state
    i = _first_live(core_with_cargo)
    saved = {k: getattr(st, k).copy() for k in vars(st) if k.startswith("escrow_") and hasattr(getattr(st, k), "copy")}
    try:
        CORRUPTIONS[what](st, i)
        path = save_simulation(core_with_cargo, tmp_path / f"bad_{what}.sgs")
    finally:
        for k, v in saved.items():
            setattr(st, k, v)
    with pytest.raises(SaveLoadError, match="화물"):
        load_simulation(path)
