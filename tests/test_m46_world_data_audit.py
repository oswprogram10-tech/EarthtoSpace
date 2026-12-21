"""ETS-M46-WORLD-DATA-AUDIT-R1: the standalone 1836 world-state join (population / resources / industry).

The join is audit data only (the game does not read it). These tests pin: the counted baseline (1,295 states, not
178), one row per permanent state UID, reproducibility (rebuild == committed file, byte for byte), source revisions,
the population rules (Bourbon 108538 labelled 1836, legacy estimate kept apart, unknown = null never 0, partial
counts need an estimator and scope), the resource rules (four statuses kept apart, known undeveloped = no start
output, splits by transferred land area with conservation) and the industry rules (documentary first, GDP
fallback only for evidence-absent states, <= 10 start levels including existing stock, legacy over-cap kept and
flagged, never stacked twice).
"""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from game.core.engine import SimulationCore  # noqa: F401  (load the engine first: avoids the tech import cycle)

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("m46_world_data_audit", ROOT / "tools" / "m46_world_data_audit.py")
wda = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wda)

BOURBON_UID, BOURBON = 250066549, "hist1836.FRA_BOURBON"


@pytest.fixture(scope="module")
def inputs():
    return wda.load_inputs(ROOT)


@pytest.fixture(scope="module")
def join(inputs):
    return wda.build_join(inputs)


@pytest.fixture(scope="module")
def by_uid(inputs):
    return {s["state_uid"]: s for s in wda.state_table(inputs)}


def _row(join, code):
    return next(r for r in join["rows"] if r["state_code"] == code)


# ------------------------------------------------------------------------------------------------ baseline / join
def test_counted_baseline_is_1295_states_not_178(join):
    b = join["baseline"]
    assert (b["states"], b["play_states"], b["readonly_states"]) == (1295, 178, 1117)
    assert len(join["rows"]) == 1295
    per_team = {t: join["coverage_by_team"][t]["states"] for t in wda.TEAMS}
    assert per_team == {"EUR": 615, "ASI": 257, "AFR": 169, "SAM": 136, "NAO": 118}
    assert "not the whole world" in b["note"]


def test_one_row_per_permanent_uid_sorted_and_no_overlaps(join):
    uids = [r["state_uid"] for r in join["rows"]]
    assert uids == sorted(uids) and len(set(uids)) == 1295
    assert len({r["state_code"] for r in join["rows"]}) == 1295
    o = join["overlaps"]
    assert o["duplicate_uids"] == [] and o["duplicate_codes"] == []
    assert o["pieces_in_more_than_one_unit"] == 0 and o["pieces_without_land_area"] == 0
    assert o["pieces_total"] == 79988
    assert all(Decimal(r["land_area_km2"]) > 0 for r in join["rows"])


def test_committed_join_is_the_rebuilt_join_byte_for_byte(join):
    assert wda.check(ROOT) == []
    assert (ROOT / wda.JOIN_PATH).read_text(encoding="utf-8") == wda.dumps_join(join)
    again = wda.build_join(wda.load_inputs(ROOT))
    assert wda.dumps_join(again) == wda.dumps_join(join)
    assert join["join_sha256"] == wda.canonical_sha({k: v for k, v in join.items() if k != "join_sha256"})


def test_every_input_revision_is_recorded_and_named_in_sources(join, inputs):
    revs = join["source_revisions"]
    ids = {s["id"] for s in inputs["sources"]["sources"]}
    assert set(revs) == ids
    assert revs["SRC-WORLD-GEO"] == "5615b9941807aa17b72b3c346dd3cd0924413e9496466854f7163b2901e119e1"
    for team in wda.TEAMS:
        assert revs[f"SRC-BIND-{team}"] == inputs["bindings"][team]["content_sha256"]
    refs = set()
    for r in join["rows"]:
        refs.add(r["binding_ref"]["src"])
        for d in r["resources"]["deposits"]:
            refs.add(d["ref"]["src"])
        p = r["population"]
        for part in ("legacy_estimate", "sim_activation", "recorded"):
            if p[part]:
                refs.add(p[part]["ref"]["src"])
    assert refs <= ids


def test_changed_input_makes_the_check_fail_until_rebuilt(tmp_path):
    for rel in ("data/history/1836/world_audit", "data/review", "assets/maps/history/bindings"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    for rel in ("data/history/1836/countries.json", "data/history/1836/resource_deposits.json",
                "data/scenario_1836.json", "assets/maps/history/world_1836/world_1836_geo.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    assert wda.check(tmp_path) == []
    pop = tmp_path / "data/history/1836/world_audit/population_evidence_1836.json"
    raw = json.loads(pop.read_text(encoding="utf-8"))
    raw["rows"][0]["date"] = "1836-12-31"
    pop.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    problems = wda.check(tmp_path)
    assert any("SRC-POP-EVIDENCE" in p for p in problems)
    # a hand-edited join is caught too
    built = wda.build_join(wda.load_inputs(tmp_path))
    (tmp_path / wda.JOIN_PATH).write_text(wda.dumps_join(built), encoding="utf-8")
    assert wda.check(tmp_path) == []
    j = json.loads((tmp_path / wda.JOIN_PATH).read_text(encoding="utf-8"))
    j["rows"][0]["population"]["status"] = "recorded"
    (tmp_path / wda.JOIN_PATH).write_text(json.dumps(j), encoding="utf-8")
    assert any("join_sha256" in p for p in wda.check(tmp_path))


def test_unapproved_binding_is_refused(tmp_path):
    for rel in ("data/history/1836/world_audit", "data/review", "assets/maps/history/bindings"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    p = tmp_path / "assets/maps/history/bindings/SAM/state_binding_1836.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["states"][0]["name_ko"] += "x"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(wda.AuditError, match="SAM"):
        wda.load_inputs(tmp_path)


# ------------------------------------------------------------------------------------------------ population
def test_bourbon_recorded_1836_kept_apart_from_legacy_and_sim(join):
    p = _row(join, BOURBON)["population"]
    assert p["status"] == "recorded"
    assert p["recorded"]["value"] == 108538 and p["recorded"]["date"] == "1836"
    assert p["recorded"]["evidence_source"] == "SRC-PRODUCER-2026-12-21"
    assert p["legacy_estimate"]["value"] == 100000 and p["legacy_estimate"]["date"] == "1830s-1840s"
    assert p["sim_activation"]["people"] == 100000  # the game still starts with its own number: no activation
    assert p["recorded_minus_legacy"] == 8538


def test_unknown_population_is_null_never_zero(join):
    unknown = [r for r in join["rows"] if r["population"]["status"] == "unknown"]
    assert len(unknown) == 1117
    for r in unknown:
        p = r["population"]
        assert r["link"] == "readonly"
        assert p["recorded"] is None and p["legacy_estimate"] is None and p["sim_activation"] is None
        assert p["partial"] == []
    for r in join["rows"]:
        p = r["population"]
        for part in ("recorded", "legacy_estimate"):
            assert p[part] is None or p[part]["value"] >= 1


def test_legacy_estimate_equals_sim_activation_for_every_play_state(join):
    play = [r for r in join["rows"] if r["link"] == "game"]
    assert len(play) == 178
    for r in play:
        p = r["population"]
        assert p["legacy_estimate"]["value"] == p["sim_activation"]["people"], r["state_code"]
        assert p["status"] in ("recorded", "legacy_estimate_only")
    assert sum(r["population"]["status"] == "recorded" for r in join["rows"]) == 1


def _pop(**kw):
    row = {"row_id": "POP-T1", "state_uid": BOURBON_UID, "state_code": BOURBON, "kind": "recorded",
           "value": 1000, "unit": "persons", "date": "1836", "scope": "whole_state", "estimator": None,
           "evidence": {"status": "sourced", "source": "x", "field": "y", "upstream_citation": None}}
    row.update(kw)
    return {"schema": wda.POP_SCHEMA, "year": 1836, "note": "", "rows": [row]}


@pytest.mark.parametrize("change, fragment", [
    ({"value": 0}, "value"), ({"value": None}, "value"), ({"value": 12.5}, "value"),
    ({"kind": "partial_count", "scope": "part_of_land", "estimator": None}, "estimator"),
    ({"kind": "estimate", "scope": "whole_state", "estimator": "  "}, "estimator"),
    ({"kind": "recorded", "scope": "part_of_people"}, "whole_state"),
    ({"state_code": "hist1836.FRA_ALSACE"}, "UID"),
    ({"date": ""}, "date"),
    ({"evidence": {"status": "guess", "source": "x", "field": "y"}}, "evidence"),
])
def test_population_contract_refuses(by_uid, change, fragment):
    errs = wda.population_errors(_pop(**change), by_uid)
    assert errs and any(fragment in e for e in errs), errs


def test_population_partial_count_with_estimator_and_scope_is_accepted(by_uid):
    raw = _pop(kind="partial_count", scope="part_of_land", estimator="parish returns of 3 of 4 districts")
    assert wda.population_errors(raw, by_uid) == []
    dup = copy.deepcopy(raw)
    dup["rows"].append(dict(dup["rows"][0], row_id="POP-T2"))
    assert any("중복" in e for e in wda.population_errors(dup, by_uid))


def test_official_population_file_is_sound(inputs, by_uid):
    assert wda.population_errors(inputs["population"], by_uid) == []
    assert [r["row_id"] for r in inputs["population"]["rows"]] == ["POP-0001"]


# ------------------------------------------------------------------------------------------------ resources
def test_resource_statuses_kept_apart_and_unknown_elsewhere(join):
    deps = {d["deposit_id"]: (r["state_code"], d) for r in join["rows"] for d in r["resources"]["deposits"]}
    assert len(deps) == 12
    by_status = {}
    for did, (_, d) in deps.items():
        by_status.setdefault(d["status"], set()).add(did)
    assert {k: len(v) for k, v in by_status.items()} == {"producing": 8, "known_undeveloped": 3,
                                                         "hidden_post_start": 1}
    assert by_status["hidden_post_start"] == {"ets36_oignies"}
    for _, d in deps.values():
        assert d["start_output"] == ("producing" if d["status"] == "producing" else "none")
        assert d["amount"] is None  # unknown amount stays unknown, never 0
    listed = {r["state_code"] for r in join["rows"] if r["resources"]["status"] == "listed"}
    assert len(listed) == 9
    assert join["coverage_by_team"]["ALL"]["res_unknown"] == 1295 - 9
    assert all(r["resources"]["deposits"] == [] and r["resources"]["activation"] is None
               for r in join["rows"] if r["resources"]["status"] == "unknown")


def test_join_does_not_change_the_official_deposit_file(inputs):
    raw = json.loads((ROOT / "data/history/1836/resource_deposits.json").read_text(encoding="utf-8"))
    assert raw == inputs["resources"] and len(raw["deposits"]) == 12


def test_split_by_transferred_land_area_not_equal_counts():
    # two parts, one with three times the land: 75/25, not 50/50
    assert wda.split_by_land_area(1000, [(1, Decimal("300")), (2, Decimal("100"))]) == [750, 250]
    # three provinces vs one province of the same total land: area decides, not province count
    assert wda.split_by_land_area(10, [(5, Decimal("1.5")), (9, Decimal("1.5"))]) == [5, 5]


@pytest.mark.parametrize("amount", [0, 1, 7, 10_000_000_000, 2 ** 63 - 1])
def test_split_by_land_area_conserves_and_is_order_independent(amount):
    parts = [(11, Decimal("1234.567")), (3, Decimal("0.001")), (7, Decimal("98765.432")), (5, Decimal("1234.567"))]
    q = wda.split_by_land_area(amount, parts)
    assert sum(q) == amount and all(x >= 0 for x in q)
    rev = wda.split_by_land_area(amount, list(reversed(parts)))
    assert dict(zip([u for u, _ in parts], q)) == dict(zip([u for u, _ in reversed(parts)], rev))
    total = sum(Fraction(str(a)) for _, a in parts)
    for (u, a), x in zip(parts, q):
        assert abs(x - amount * Fraction(str(a)) / total) < 1


def test_split_by_land_area_unknown_and_bad_inputs():
    assert wda.split_by_land_area(None, [(1, Decimal(1)), (2, Decimal(2))]) == [None, None]
    for bad in ([(1, Decimal(0))], [(1, Decimal(1)), (1, Decimal(2))], []):
        with pytest.raises(ValueError):
            wda.split_by_land_area(5, bad)
    with pytest.raises(ValueError):
        wda.split_by_land_area(-1, [(1, Decimal(1))])


def test_transferred_area_uses_real_piece_areas(inputs, by_uid):
    st = by_uid[BOURBON_UID]
    pieces = st["piece_uids"]
    whole = wda.land_area(pieces, inputs["areas"])
    part = wda.transferred_area(pieces, pieces[:1], inputs["areas"])
    assert 0 < part <= whole
    a, b = wda.split_by_land_area(1000, [(1, part), (2, whole - part)]) if whole > part else (1000, 0)
    assert a + b == 1000
    with pytest.raises(ValueError):
        wda.transferred_area(pieces, [999_999_999], inputs["areas"])


# ------------------------------------------------------------------------------------------------ industry
def test_industry_has_no_fabricated_rows_and_legacy_over_cap_is_flagged(join, inputs):
    assert inputs["industry"]["rows"] == []
    cov = join["coverage_by_team"]["ALL"]
    assert (cov["ind_documented"], cov["ind_gdp_fallback"]) == (0, 0)
    assert (cov["ind_legacy_sim_only"], cov["ind_unknown"]) == (178, 1117)
    assert cov["ind_legacy_over_cap_pairs"] == join["overlaps"]["legacy_over_cap_pairs"] == 169
    java = _row(join, "hist1836.DEI_CENTRAL_JAVA")["industry"]
    assert java["legacy_sim_levels"]["building.earth_farm"] == 24  # kept as it is
    assert "building.earth_farm" in java["legacy_over_cap"]
    for r in join["rows"]:
        ind = r["industry"]
        if r["link"] == "readonly":
            assert ind["legacy_sim_levels"] is None and ind["status"] == "unknown"
        for k in ind["legacy_over_cap"]:
            assert ind["legacy_sim_levels"][k] > wda.FACILITY_CAP


def _ind(rows):
    return {"schema": wda.IND_SCHEMA, "year": 1836, "note": "", "cap_per_facility_type": 10, "rows": rows}


def _doc(**kw):
    r = {"row_id": "IND-T1", "state_uid": BOURBON_UID, "state_code": BOURBON, "facility": "building.earth_farm",
         "kind": "documentary", "start_levels": 3, "date": "1836",
         "evidence": {"status": "sourced", "source": "x", "field": "y"}}
    r.update(kw)
    return r


def _fb(**kw):
    r = _doc(row_id="IND-F1", kind="gdp_fallback",
             evidence={"status": "national_gdp_fallback", "national_gdp_source": "SRC-X",
                       "national_gdp_field": "FRA.1836", "method": "share of national GDP by population"})
    r.update(kw)
    return r


@pytest.fixture(scope="module")
def ind_ctx(inputs, by_uid):
    legacy = wda.legacy_levels(inputs["scenario"])
    keys = {k for per in legacy.values() for k in per}
    return by_uid, legacy, keys


def test_industry_documentary_row_within_cap_is_accepted(ind_ctx):
    assert wda.industry_errors(_ind([_doc(start_levels=10)]), *ind_ctx) == []
    assert wda.industry_errors(_ind([_fb()]), *ind_ctx) == []


@pytest.mark.parametrize("rows, fragment", [
    ([_doc(start_levels=11)], "1~10"),
    ([_doc(start_levels=0)], "1~10"),
    ([_doc(), _doc(row_id="IND-T2", start_levels=2)], "두 번"),
    ([_doc(), _fb(facility="building.earth_mine")], "GDP 대체"),
    ([_fb(evidence={"status": "national_gdp_fallback"})], "national_gdp_source"),
    ([_doc(facility="earth_mine")], "정식 building"),
    ([_doc(facility="building.orbital_shipyard")], "정식 building"),
    ([_doc(evidence={"status": "guess"})], "documentary"),
    ([_doc(kind="vibes")], "kind"),
])
def test_industry_contract_refuses(ind_ctx, rows, fragment):
    errs = wda.industry_errors(_ind(rows), *ind_ctx)
    assert errs and any(fragment in e for e in errs), errs


def test_industry_no_new_row_on_legacy_over_cap_pair(ind_ctx, by_uid):
    java = next(s for s in by_uid.values() if s["state_code"] == "hist1836.DEI_CENTRAL_JAVA")
    row = _doc(state_uid=java["state_uid"], state_code=java["state_code"], start_levels=5)
    errs = wda.industry_errors(_ind([row]), *ind_ctx)
    assert any("상한" in e for e in errs)


def test_industry_cap_is_10_in_the_official_file(inputs):
    assert inputs["industry"]["cap_per_facility_type"] == wda.FACILITY_CAP == 10
    bad = copy.deepcopy(inputs["industry"])
    bad["cap_per_facility_type"] = 12
    assert wda.industry_errors(bad, {}, {}, set())


# ------------------------------------------------------------------------------------------------ scope
def test_runtime_does_not_read_the_audit():
    for p in (ROOT / "game").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert "world_audit" not in text and "m46_world_data_audit" not in text, p
