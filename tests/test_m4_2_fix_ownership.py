"""M42-002: 1836 private buildings are owned by pops of their own state, through stable pop ids.

The generator used to copy the 1957 template's POP owner {"index": 0/1/2} (a row of the loader's
id-sorted global pop list) and give every state the local pop ids 1..6. After the loader's sort,
rows 0/1/2 were the farmers of the first three Brazilian states, so all 458 private buildings of the
world paid their dividends to them (Brazil pop cash 517M of the world's ~600M after 400 weeks).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.constants import OWNER_POP, decode_owner_entity_id
from game.core.engine import SimulationCore

ROOT = Path(__file__).resolve().parents[1]
S1836 = ROOT / "data" / "scenario_1836.json"
FARMER, LABORER, MINER = 1, 2, 3
CAPITALIST, ARISTOCRAT = 9, 11


def _pop_owners(st):
    out = []
    for b in range(st.bldg_id.shape[0]):
        t, i = decode_owner_entity_id(int(st.bldg_owner_entity_id[b]))
        if t == OWNER_POP:
            out.append((b, i))
    return out


def test_every_private_building_is_owned_by_a_pop_of_its_own_state():
    st = SimulationCore.load_scenario(str(S1836), seed=1).state
    owners = _pop_owners(st)
    assert len(owners) == 458
    n_p = st.pop_id.shape[0]
    for b, p in owners:
        assert 0 <= p < n_p
        assert st.pop_region_id[p] == st.bldg_region_id[b], (b, p)
    # B2 (8.3.38): the owning cohorts keep their ids and are reclassified in place as the owning class:
    # a farm's owner is the state's landed ARISTOCRAT cohort, a mine's or steel mill's a CAPITALIST cohort
    # (before B2 they were the template's farmer / laborer / miner cohorts).
    want = {"building.earth_farm": ARISTOCRAT, "building.earth_mine": CAPITALIST, "building.earth_steel_mill": CAPITALIST}
    for b, p in owners:
        assert int(st.pop_profession[p]) == want[st.bldg_idx_to_key[b]], (b, p)
    assert len(set(st.pop_id.tolist())) == n_p and len(set(st.bldg_id.tolist())) == st.bldg_id.shape[0]


def test_scenario_file_uses_stable_pop_id_references():
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    for reg in raw["regions"]:
        ids = {p["id"] for p in reg["pops"]}
        for b in reg["buildings"]:
            o = b["owner"]
            if o["type"] == "POP":
                assert "index" not in o and o["pop_id"] in ids


def test_unknown_or_ambiguous_pop_id_is_refused(tmp_path):
    raw = json.loads(S1836.read_text(encoding="utf-8"))
    b = next(b for r in raw["regions"] for b in r["buildings"] if b["owner"]["type"] == "POP")
    b["owner"]["pop_id"] = 10**9
    bad = tmp_path / "unknown.json"
    bad.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="pop_id"):
        SimulationCore.load_scenario(str(bad), seed=1)

    raw = json.loads(S1836.read_text(encoding="utf-8"))
    raw["regions"][1]["pops"][0]["id"] = raw["regions"][0]["pops"][0]["id"]  # duplicate id
    dup = tmp_path / "dup.json"
    dup.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="not unique"):
        SimulationCore.load_scenario(str(dup), seed=1)


def test_dividends_stay_with_each_country_over_100_weeks():
    """Each country's share of pop cash stays near its share of population (Brazil: 2% of people
    used to end up with ~85% of the money)."""
    core = SimulationCore.load_scenario(str(S1836), seed=42)
    st = core.state
    for _ in range(100):
        core.step_week()
    own = st.region_owner_country_id[st.pop_region_id]
    n_c = st.country_id.shape[0]
    cash = np.bincount(own, weights=st.pop_cash, minlength=n_c)
    people = np.bincount(own, weights=st.pop_size.astype(np.float64), minlength=n_c)
    ratio = (cash / cash.sum()) / (people / people.sum())
    assert (ratio > 0.2).all() and (ratio < 5.0).all(), ratio
