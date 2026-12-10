"""M42-012: building owners are stable pop_id / country references in every scenario.

Before: 1957 and 2035 wrote POP owners as {"index": region id * 10 + position} and the loader read that
number as a row of the id-sorted pop list. Of 18 POP owners per scenario only 3 were right: 1957 had
2 wrong pops of the same region, 7 pops of another country and 6 numbers past the end of the pop list;
2035 had 2 and 13 (none past the end). M1 was right (its pop ids equal the rows).
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.constants import (
    OWNER_COUNTRY,
    OWNER_POP,
    PROF_NAME_BY_ID,
    decode_owner_entity_id,
    encode_owner_entity_id,
)
from game.core.engine import SimulationCore
from game.core.owners import classify_owners, owner_errors
from game.core.persistence import SaveLoadError, load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import migrate_pop_owner_refs as migrate  # noqa: E402

ALL = ("m1_scenario.json", "scenario_1957.json", "scenario_2035.json", "scenario_1836.json")
TEMPLATE_PROFESSION = {"building.earth_farm": "FARMER", "building.earth_mine": "LABORER",
                       "building.earth_steel_mill": "MINER"}


def _raw(name):
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))


def _load_raw(raw, tmp_path, name="s.json"):
    p = tmp_path / name
    if "geography" in raw:
        raw = dict(raw)
        raw["geography"] = dict(raw["geography"])
        raw["geography"]["geo_dir"] = str(ROOT / "assets" / "maps" / "earth")
    p.write_text(json.dumps(raw), encoding="utf-8")
    return SimulationCore.load_scenario(str(p), seed=1)


@pytest.mark.parametrize("name", ALL)
def test_every_owner_is_a_stable_reference_to_something_real(name):
    raw = _raw(name)
    assert migrate.plan(raw) == []  # no legacy row numbers left
    for r in raw["regions"]:
        for b in r.get("buildings", []):
            o = b.get("owner", {})
            if str(o.get("type", "")).upper() == "POP":
                assert set(o) == {"type", "pop_id"}
    st = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1).state
    assert owner_errors(st) == []
    rel = {row["relation"] for row in classify_owners(st)}
    assert rel <= {"own_country", "pop_same_region"}, rel  # no scenario has a deliberate foreign owner today


@pytest.mark.parametrize("name", ("scenario_1957.json", "scenario_2035.json"))
def test_template_pop_owners_are_the_regions_own_professions(name):
    st = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=1).state
    n_pop_owned = 0
    for b in range(st.bldg_id.shape[0]):
        etype, eidx = decode_owner_entity_id(int(st.bldg_owner_entity_id[b]))
        if etype != OWNER_POP:
            continue
        n_pop_owned += 1
        assert int(st.pop_region_id[eidx]) == int(st.bldg_region_id[b])

        assert PROF_NAME_BY_ID[int(st.pop_profession[eidx])] == TEMPLATE_PROFESSION[st.bldg_idx_to_key[b]]
    assert n_pop_owned == 18


def test_legacy_row_numbers_and_unknown_pops_are_refused(tmp_path):
    raw = _raw("scenario_2035.json")
    legacy = copy.deepcopy(raw)
    b = next(b for b in legacy["regions"][0]["buildings"] if b["owner"].get("type") == "POP")
    b["owner"] = {"type": "POP", "index": 0}
    with pytest.raises(ValueError, match="pop_id"):
        _load_raw(legacy, tmp_path)
    unknown = copy.deepcopy(raw)
    b = next(b for b in unknown["regions"][0]["buildings"] if b["owner"].get("type") == "POP")
    b["owner"] = {"type": "POP", "pop_id": 999_999}
    with pytest.raises(ValueError, match="999999"):
        _load_raw(unknown, tmp_path)


def test_deliberate_foreign_owners_are_kept_and_reported(tmp_path):
    raw = _raw("scenario_2035.json")
    usa, chi = raw["regions"][0], raw["regions"][1]
    assert usa["owner_country"] == "USA" and chi["owner_country"] == "CHI"
    pop_b = next(b for b in usa["buildings"] if b["owner"].get("type") == "POP")
    pop_b["owner"] = {"type": "POP", "pop_id": int(chi["pops"][0]["id"])}  # a Chinese pop owns a US farm
    cty_b = next(b for b in usa["buildings"] if b["owner"].get("type") == "COUNTRY")
    cty_b["owner"] = {"type": "COUNTRY", "country": "EUR"}
    st = _load_raw(raw, tmp_path).state
    rows = {(r["building"], r["region"]): r for r in classify_owners(st)}
    assert rows[(pop_b["key"], "earth_usa_ksc")]["relation"] == "pop_foreign_country"
    assert rows[(cty_b["key"], "earth_usa_ksc")]["relation"] == "foreign_country"
    assert owner_errors(st) == []


@pytest.mark.parametrize("bad", [encode_owner_entity_id(OWNER_POP, 10_000), encode_owner_entity_id(OWNER_COUNTRY, 99),
                                 (7 << 56) | 1])
def test_saves_with_owners_that_point_at_nothing_are_refused(tmp_path, bad):
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1957.json"), seed=1)
    core.state.bldg_owner_entity_id[0] = bad
    path = save_simulation(core, tmp_path / "bad_owner.sgs")
    with pytest.raises(SaveLoadError, match="소유자"):
        load_simulation(path)


@pytest.mark.parametrize("name", ("scenario_1957.json", "scenario_2035.json"))
def test_owners_survive_save_and_load(tmp_path, name):
    core = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=5)
    for _ in range(3):
        core.step_week()
    other = load_simulation(save_simulation(core, tmp_path / "o.sgs"))
    assert np.array_equal(other.state.bldg_owner_entity_id, core.state.bldg_owner_entity_id)
    for _ in range(5):
        core.step_week()
        other.step_week()
    assert other.state.compute_state_hash() == core.state.compute_state_hash()


def test_migration_round_trip_and_refusal():
    raw = _raw("scenario_1957.json")
    legacy = copy.deepcopy(raw)
    for r in legacy["regions"]:  # back to the old template numbers: region id * 10 + position
        pos = {int(p["id"]): k for k, p in enumerate(r.get("pops", []))}
        for b in r.get("buildings", []):
            if b["owner"].get("type") == "POP":
                b["owner"] = {"type": "POP", "index": int(r["id"]) * 10 + pos[b["owner"]["pop_id"]]}
    text = json.dumps(legacy, indent=1)
    rows = migrate.plan(legacy)
    assert len(rows) == 18 and json.loads(migrate.migrate_text(text, rows)) == raw
    broken = copy.deepcopy(legacy)
    next(b for b in broken["regions"][1]["buildings"] if b["owner"].get("type") == "POP")["owner"]["index"] = 3
    with pytest.raises(migrate.MigrationError):
        migrate.plan(broken)
