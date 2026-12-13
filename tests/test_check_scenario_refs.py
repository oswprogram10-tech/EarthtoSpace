"""BE-02: reference audit against loader inputs, with no edits to shipped files."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from game.core.constants import OWNER_CORP, decode_owner_entity_id
from game.core.loader import load_scenario_into_state
from tools.check_scenario_refs import check_refs

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["m1_scenario", "scenario_1836", "scenario_1957", "scenario_2035"])
def test_shipped_scenarios(name):
    path = ROOT / "data" / f"{name}.json"
    original = path.read_bytes()
    data = json.loads(original)
    state = load_scenario_into_state(path)
    assert len(state.region_uid) == len(data["regions"])
    assert check_refs(data, path) == []
    assert path.read_bytes() == original


@pytest.fixture
def scenario():
    return {
        "countries": [{"id": 10, "code": "SOL"}, {"id": 20, "code": "USA"}],
        "corps": [{"hq_country": 20}],
        "markets": [{"id": 50, "code": "m", "owner_country_id": 10}],
        "regions": [
            {"id": 7, "code": "a", "uid": 1, "market_id": 50, "owner_country": "USA",
             "buildings": [{"id": 3, "key": "plant", "owner": {"type": "POP", "pop_id": 90}}]},
            {"id": 9, "code": "b", "market": "m", "pops": [{"id": 90}]},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }


def test_external_ids_foreign_pop_and_dense_fallback(scenario):
    assert check_refs(scenario) == []
    scenario["regions"][0]["market_id"] = 0
    scenario["regions"][0]["buildings"][0]["owner"] = {"type": "CORP", "index": 0}
    assert check_refs(scenario) == []


@pytest.mark.parametrize("path,value,reason", [
    ("countries.1.uid", 1, "duplicate_identifier"),
    ("countries.1.uid", 0, "invalid_uid"),
    ("regions.1.uid", 1, "duplicate_identifier"),
    ("regions.1.uid", 2**63, "invalid_uid"),
    ("regions.1.id", 7, "duplicate_identifier"),
    ("countries.1.id", 10, "duplicate_identifier"),
    ("regions.0.owner_country", "ZZ", "unknown_country"),
    ("markets.0.owner_country_id", 99, "unknown_country"),
    ("corps.0.hq_country", "ZZ", "unknown_country"),
    ("regions.0.market_id", 51, "unknown_market"),
    ("regions.1.market", "missing", "unknown_market"),
    ("edges.0.to", "missing", "unknown_region"),
    ("regions.0.buildings.0.owner.pop_id", 0, "unknown_pop"),
    ("regions.0.buildings.0.owner", 2 << 56 | 9, "invalid_encoded_owner"),
    ("regions.0.buildings.0.owner.type", "ALIEN", "unknown_owner_type"),
    ("regions.1.pops", {}, "expected_array"),
])
def test_bad_reference(scenario, path, value, reason):
    *parts, key = path.split(".")
    target = scenario
    expected = "$"
    for part in parts:
        target = target[int(part) if part.isdigit() else part]
        expected += f"[{part}]" if part.isdigit() else "." + part
    target[key] = value
    before = copy.deepcopy(scenario)
    assert any(i["path"] == expected + "." + key and i["reason"] == reason
               for i in check_refs(scenario))
    assert scenario == before


@pytest.mark.parametrize("entity", ["pops", "buildings"])
def test_anchor_must_belong_to_its_region(scenario, entity):
    table = json.loads((ROOT / "assets/maps/earth/earth_geo.json").read_bytes())
    state = table["states"][0]
    uid = state["province_uids"][0]
    row = scenario["regions"][1 if entity == "pops" else 0][entity][0]
    row["anchor"] = {"province_uid": uid}
    assert check_refs(scenario)[0]["reason"] == "invalid_anchor_region"
    scenario["geography"] = {"region_states": {"a": [state["code"]]}}
    if entity == "pops":
        assert check_refs(scenario)[0]["reason"] == "invalid_anchor_region"
        scenario["geography"] = {"region_provinces": {"b": [uid]}}
    assert check_refs(scenario) == []
    row["anchor"]["kind"] = "none"
    assert check_refs(scenario)[0]["reason"] == "unknown_anchor_kind"


@pytest.mark.parametrize("content,status,exit_code", [
    (b"{", "ERROR", 2), (b"\xff", "ERROR", 2), (b"[]", "FAIL", 1),
    (b'{"countries":[{}],"markets":[{"code":"m"}],"regions":[{"id":0,"code":"a"}]}', "PASS", 0),
])
def test_cli_read_only(tmp_path, content, status, exit_code):
    path = tmp_path / "input.json"
    path.write_bytes(content)
    result = subprocess.run([sys.executable, str(ROOT / "tools/check_scenario_refs.py"), str(path)],
                            cwd=tmp_path, capture_output=True)
    assert result.returncode == exit_code
    assert json.loads(result.stdout)[0]["status"] == status
    assert path.read_bytes() == content
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("block,reason", [
    ({"map_id": "missing"}, "map_id_mismatch"),
    ({"region_states": {"a": ["unknown"]}}, "unknown_state"),
    ({"region_provinces": {"a": [-99]}}, "unknown_province"),
    ({"region_provinces": {"missing": []}}, "unknown_region"),
    ({"region_provinces": {"a": [486], "b": [486]}}, "duplicate_province_assignment"),
])
def test_map_reference_errors(scenario, block, reason):
    scenario["geography"] = block
    assert check_refs(scenario)[0]["reason"] == reason


def test_market_duplicate_and_uid_override(scenario):
    scenario["countries"][0]["uid"] = "2"
    scenario["countries"][1]["uid"] = 9
    assert check_refs(scenario) == []
    scenario["markets"].append(dict(scenario["markets"][0]))
    assert [i["path"] for i in check_refs(scenario)] == ["$.markets[1].id", "$.markets[1].code"]


def test_unsorted_regions_match_loader_pop_id_defaults(scenario):
    # Region id 20 listed before id 10; loader sorts regions by id before assigning pop defaults.
    scenario["regions"][0]["id"] = 20
    scenario["regions"][0]["buildings"] = []
    scenario["regions"][0]["pops"] = [{}]
    scenario["regions"][1]["id"] = 10
    scenario["regions"][1]["pops"] = [{"id": 0}]
    assert check_refs(scenario) == []


def test_v2_regions_match_loader_uid_order_pop_id_defaults(scenario):
    # Pop model 2 sorts regions by permanent region_uid before flattening pops.
    scenario["pop_model_version"] = 2
    scenario["regions"][0]["id"] = 1
    scenario["regions"][0]["uid"] = 200
    scenario["regions"][0]["buildings"] = []
    scenario["regions"][0]["pops"] = [{}]
    scenario["regions"][1]["id"] = 2
    scenario["regions"][1]["uid"] = 100
    scenario["regions"][1]["pops"] = [{"id": 0}]
    assert check_refs(scenario) == []


def test_geography_null_map_id_rejected(scenario):
    scenario["geography"] = {"map_id": None}
    issues = check_refs(scenario)
    assert any(i["path"] == "$.geography.map_id" and i["reason"] == "map_id_mismatch" for i in issues)


def test_law_overrides_and_initial_leases_validate_refs(scenario):
    scenario["law_overrides"] = [{"region": "missing_region", "category": "C01", "option": "law.c01_abolished"}]
    scenario["initial_leases"] = [{"lessee_country": "ZZZ", "host_country": "USA", "host_region": "missing_reg"}]
    issues = check_refs(scenario)
    assert any(i["path"] == "$.law_overrides[0].region" and i["reason"] == "unknown_region" for i in issues)
    assert any(i["path"] == "$.initial_leases[0].lessee_country" and i["reason"] == "unknown_country" for i in issues)
    assert any(i["path"] == "$.initial_leases[0].host_region" and i["reason"] == "unknown_region" for i in issues)


def test_subject_of_forward_id_detected_even_after_invalid_earlier_country_id(scenario):
    scenario["countries"] = [
        {"id": "bad", "code": "SOL"},
        {"id": 10, "code": "USA", "subject_of": 20},
        {"id": 20, "code": "EUR"},
    ]
    scenario["corps"][0]["hq_country"] = "USA"
    scenario["markets"][0] = {"id": 50, "code": "m", "owner_country": "SOL"}
    issues = check_refs(scenario)
    assert any(i["path"] == "$.countries[1].subject_of" and i["reason"] == "forward_country_id_use_code"
               for i in issues)


# CLAUDE ASTRA-AUDIT-02 BE02-N01: map_markers references (capital/port lookup in game.ui.scenario_meta)
@pytest.mark.parametrize("field,value,reason", [
    ("region", "ZZZ", "unknown_region"),
    ("owner", "ZZZ", "unknown_country"),
    ("province_uid", 99999999, "invalid_marker_province"),
    ("anchor_kind", "nope", "unknown_anchor_kind"),
])
def test_map_marker_dangling_references_are_reported(field, value, reason):
    path = ROOT / "data" / "scenario_1836.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["map_markers"][0][field] = value
    issues = check_refs(data, path)
    assert any(i["path"] == f"$.map_markers[0].{field}" and i["reason"] == reason for i in issues), issues


def test_map_marker_province_of_another_region_is_reported():
    path = ROOT / "data" / "scenario_1836.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    other = next(m for m in data["map_markers"] if m["region"] != data["map_markers"][0]["region"])
    data["map_markers"][0]["province_uid"] = other["province_uid"]
    issues = check_refs(data, path)
    assert [i["reason"] for i in issues] == ["invalid_marker_province"]


# CLAUDE ASTRA-AUDIT-02 BE02-N02: the loader's int() accepts numeric-string ids; no false positive
def test_numeric_string_ids_accepted_like_loader(scenario, tmp_path):
    scenario["countries"][0]["id"] = "10"
    scenario["regions"][0]["buildings"][0]["owner"]["pop_id"] = "90"
    assert check_refs(scenario) == []
    data = json.loads((ROOT / "data" / "scenario_2035.json").read_text(encoding="utf-8"))
    data["countries"][0]["id"] = str(data["countries"][0]["id"])
    owner = next(b["owner"] for r in data["regions"] for b in r.get("buildings", [])
                 if isinstance(b.get("owner"), dict) and b["owner"].get("type") == "POP")
    owner["pop_id"] = str(owner["pop_id"])
    p = tmp_path / "s.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    load_scenario_into_state(p)  # the loader accepts both
    assert check_refs(data, p) == []


# BE02-N03: declarations, code references and dense owner rows have different contracts.
@pytest.mark.parametrize("region_id,market_id,index", [
    ("0", 0, 0), (0, "0", 0), (0, 0, "0"),
    (" +0020 ", " +050 ", " +01 "),
    ("-0", "0_0", "０"),
    ("-2147483648", "-50", "-0"),
    ("2147483647", str(2**80), "1"),
])
def test_loader_numeric_ids_and_owner_row(tmp_path, region_id, market_id, index):
    data = json.loads((ROOT / "data/scenario_2035.json").read_bytes())
    region = data["regions"][0]
    region["id"] = region_id
    data["markets"][0]["id"] = market_id
    region["market"] = int(market_id)
    building = region["buildings"][0]
    building["owner"] = {"type": "CORP", "index": index}
    path = tmp_path / "case.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    state = load_scenario_into_state(path)
    row = state.region_code_to_idx[region["code"]]
    assert state.region_id[row] == int(region_id)
    assert state.region_market_id[row] == 0
    b = state.bldg_code_to_idx[row, building["key"]]
    assert decode_owner_entity_id(int(state.bldg_owner_entity_id[b])) == (OWNER_CORP, int(index))
    assert check_refs(data, path) == []
    assert data == json.loads(path.read_bytes())


@pytest.mark.parametrize("bad", [False, 0.75, None, [], {}, "abc", "", " ", "+ 0", "0.0"])
def test_invalid_numeric_inputs_do_not_resolve(scenario, bad):
    scenario["regions"][0]["id"] = bad
    scenario["markets"][0]["id"] = bad
    scenario["regions"][0]["market_id"] = "m"
    scenario["regions"][0]["buildings"][0]["owner"] = {"type": "CORP", "index": bad}
    assert {(i["path"], i["reason"]) for i in check_refs(scenario)} == {
        ("$.regions[0].id", "invalid_identifier"),
        ("$.markets[0].id", "invalid_identifier"),
        ("$.regions[0].buildings[0].owner.index", "unknown_corp_row"),
    }


@pytest.mark.parametrize("value", [2**31, -(2**31)-1, "2147483648", "-2147483649"])
def test_region_id_must_fit_state_int32(scenario, value):
    scenario["regions"][0]["id"] = value
    assert check_refs(scenario) == [
        {"path": "$.regions[0].id", "reason": "invalid_identifier", "value": value}
    ]


@pytest.mark.parametrize("region,entity", [(1, "pops"), (0, "buildings")])
@pytest.mark.parametrize("convert", [int, str])
@pytest.mark.parametrize("number,valid", [
    (-2147483649, False), (-2147483648, True), (2147483647, True), (2147483648, False),
])
def test_global_id_int32_bounds(scenario, region, entity, convert, number, valid):
    value = convert(number)
    scenario["regions"][region][entity][0]["id"] = value
    if entity == "pops":
        scenario["regions"][0]["buildings"][0]["owner"]["pop_id"] = value
    expected = [] if valid else [
        {"path": f"$.regions[{region}].{entity}[0].id", "reason": "invalid_identifier", "value": value}
    ]
    assert check_refs(scenario) == expected


@pytest.mark.parametrize("region,entity", [(1, "pops"), (0, "buildings")])
def test_duplicate_global_id_across_regions(scenario, region, entity):
    value = scenario["regions"][region][entity][0]["id"]
    scenario["regions"][1 - region][entity] = [{"id": f"0{value}", "key": "other"}]
    assert check_refs(scenario) == [
        {"path": f"$.regions[1].{entity}[0].id", "first": f"$.regions[0].{entity}[0].id",
         "reason": "duplicate_identifier", "value": value}
    ]


@pytest.mark.parametrize("first,second", [(7, "007"), (" +07 ", 7), ("７", "+007")])
def test_duplicate_numeric_declarations(scenario, first, second):
    scenario["regions"][0]["id"] = scenario["markets"][0]["id"] = first
    scenario["regions"][1]["id"] = second
    scenario["markets"].append({"id": second, "code": "other"})
    scenario["regions"][0]["market_id"] = 7
    assert check_refs(scenario) == [
        {"path": f"$.{name}[1].id", "first": f"$.{name}[0].id",
         "reason": "duplicate_identifier", "value": 7}
        for name in ("markets", "regions")
    ]


def test_numeric_looking_references_still_require_codes(scenario):
    scenario["regions"][0]["id"] = "7"
    scenario["markets"][0]["id"] = "50"
    scenario["edges"][0]["from"] = "7"
    scenario["regions"][0]["market_id"] = "50"
    assert {(i["path"], i["reason"]) for i in check_refs(scenario)} == {
        ("$.edges[0].from", "unknown_region"),
        ("$.regions[0].market_id", "unknown_market"),
    }
    scenario["regions"][0]["code"] = "7"
    scenario["markets"].append({"code": "50"})
    assert check_refs(scenario) == []


@pytest.mark.parametrize("index", ["-1", "1", "50", "4294967296", 1])
def test_corp_index_must_be_an_existing_row_before_encoding(scenario, index):
    scenario["corps"][0]["id"] = 50
    scenario["regions"][0]["buildings"][0]["owner"] = {"type": "CORP", "index": index}
    assert check_refs(scenario) == [
        {"path": "$.regions[0].buildings[0].owner.index", "reason": "unknown_corp_row", "value": int(index)}
    ]


def test_default_corp_row_requires_a_corporation(scenario):
    scenario["regions"][0]["buildings"][0]["owner"] = {"type": "CORP"}
    assert check_refs(scenario) == []
    scenario["corps"] = []
    assert check_refs(scenario)[0]["reason"] == "unknown_corp_row"
