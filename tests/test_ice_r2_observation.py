"""The measuring tool of the ICE-R2 comparison: whose region a load landed in, and every country's money (docs/ice_r2_observation_followup_report.md)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ice_r2_probe as R  # noqa: E402
from game.core.commands import ReleaseRegionCommand  # noqa: E402
from game.core.constants import ESCROW_IN_TRANSIT, OWNER_CORP, OWNER_COUNTRY, OWNER_POP, encode_owner_entity_id  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.economy.escrow import dispatch_escrow_cargo  # noqa: E402
from game.politics.independence import release_region_as_subject  # noqa: E402

SCENARIO = ROOT / "data" / "scenario_2035.json"
ICE, GRAIN = 49, 47
SENT_AT = 3


@pytest.fixture
def watched():
    """A game and its probe; the engine gets its own stages back afterwards."""
    stages = R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade
    core = SimulationCore.load_scenario(SCENARIO, seed=42)
    yield core, R.Probe(core.state)
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = stages


def step(core, probe, weeks: int = 1) -> None:
    for _ in range(weeks):
        core.step_week()
        probe.after(core.state)


def free_mars(core) -> int:
    st = core.state
    r = st.region_code_to_idx["mars_arcadia"]
    owner = int(st.region_owner_country_id[r])
    assert release_region_as_subject(st, ReleaseRegionCommand(country_id=owner, region_ids=(r,))) is not None
    return int(st.region_owner_country_id[r])


def test_a_country_is_type_one_and_the_old_check_never_saw_one():
    entity = int(encode_owner_entity_id(OWNER_COUNTRY, 3))
    assert entity >> 56 == 1 and not entity >> 56 == 0  # `>> 56 == 0`, the check of 3e20e9d, was false for every country
    assert R.buyer_country(entity) == 3
    assert R.buyer_country(int(encode_owner_entity_id(OWNER_COUNTRY, 0))) == 0
    assert R.buyer_country(int(encode_owner_entity_id(OWNER_POP, 3))) == R.buyer_country(int(encode_owner_entity_id(OWNER_CORP, 3))) == -1


@pytest.mark.parametrize("buyer, sent, landed, name", [
    (2, 2, 2, "region the buyer's throughout"),
    (2, 2, 6, "region changed owner on the way"),
    (2, 3, 3, "region was not the buyer's when it left"),
    (2, 3, 2, "region was not the buyer's when it left"),
    (2, None, 2, "owner when it left unknown"),
    (-1, 2, 2, "buyer is no country"),
])
def test_the_two_owners_are_told_apart(buyer, sent, landed, name):
    assert R.whose_region(buyer, sent, landed) == name


def test_a_region_that_became_independent_on_the_way_is_no_wrong_delivery(watched):
    core, probe = watched
    st, mars = core.state, core.state.region_code_to_idx["mars_arcadia"]
    step(core, probe, SENT_AT)
    old, sent = int(st.region_owner_country_id[mars]), []
    edge = next(e for e in range(st.edge_id.shape[0]) if int(st.edge_to_region[e]) == mars)
    origin, who = int(st.edge_from_region[edge]), encode_owner_entity_id(OWNER_COUNTRY, old)
    room = float(st.region_stockpile_max[mars, ICE - R.G0] - st.region_stockpile[mars, ICE - R.G0])
    for good, qty in ((ICE, room + 1e6), (GRAIN, 0.5), (0, 2.0)):  # over the store's limit, into it, and a civil good
        sent.append(int(st.escrow_next_cargo_id))
        assert dispatch_escrow_cargo(st, edge, origin, mars, who, who, 0.0, good, qty, int(st.current_week) + 2) >= 0
        probe.sent[sent[-1]] = (int(st.current_week), old, -1)  # as stage4 writes it down for the game's own loads
    new = free_mars(core)
    assert new != old
    step(core, probe, 4)
    rows = {int(x[0]): dict(zip(R.OWNERSHIP, x)) for x in probe.ownership}
    assert set(sent) <= set(rows)
    for cargo in sent:
        x = rows[cargo]
        assert (x["buyer"], x["owner_sent"], x["owner_landed"], x["dest"]) == (old, old, new, mars)
        assert x["landed"] > x["sent"] == SENT_AT
    ice, grain, civil = (rows[c] for c in sent)
    assert ice["wasted"] > 0.0 and ice["stored"] + ice["wasted"] == pytest.approx(ice["qty"])
    assert (grain["stored"], grain["wasted"]) == (0.5, 0.0)
    assert (civil["stored"], civil["wasted"]) == (0.0, 0.0)
    assert probe.odd["region changed owner on the way"] == len(rows)
    assert probe.odd["region was not the buyer's when it left"] == 0


def test_the_games_own_loads_are_seen_when_they_leave(watched):
    core, probe = watched
    step(core, probe, 12)
    st = core.state
    live = {int(c) for c in st.escrow_cargo_id[st.escrow_status == ESCROW_IN_TRANSIT]}
    assert live == set(probe.sent) and probe.odd["landed"] > 0
    assert probe.odd["region the buyer's throughout"] == probe.odd["landed"] and not probe.ownership


def test_a_country_founded_during_the_game_is_in_the_sum(watched):
    core, probe = watched
    step(core, probe, 2)
    new = free_mars(core)
    step(core, probe, 2)
    each = probe.treasury_each()
    assert each.shape == (4, new + 1) and np.isnan(each[1, new]) and each[2, new] > 0.0
    assert np.nansum(each[-1]) == pytest.approx(float(core.state.country_treasury.sum()))
    assert float(np.sum(probe.cols["treasury"][-1])) < float(np.nansum(each[-1]))  # the six of the start alone miss it


def test_watching_changes_nothing(watched):
    core, probe = watched
    probe.watch_slips = True
    step(core, probe, 20)
    R.P.E.stage1_clear_escrows, R.P.E.stage4_clear_markets_and_trade = probe.real1, probe.real4
    plain = SimulationCore.load_scenario(SCENARIO, seed=42)
    for _ in range(20):
        plain.step_week()
    assert plain.get_state_hash() == core.get_state_hash()
    slips = np.array(probe.slips)
    assert len(slips) and (slips[:, R.SLIPS.index("expected")] > slips[:, R.SLIPS.index("sent")]).all()
