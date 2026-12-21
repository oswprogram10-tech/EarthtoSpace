"""ETS-M46-WORLD-DATA-AUDIT-R1/R2: the standalone 1836 world-state join (population / resources / industry).

The join is audit data only (the game does not read it). These tests pin: the counted baseline (1,295 states, not
178), one row per permanent state UID, reproducibility (rebuild == committed file, byte for byte), source revisions,
the four R2 evidence packages (committed tables == ZIP members; population R3 1,253 values / 1,110 grid / 42 holds,
industry R2 471 rows on 315 states, facilities R3 7,770 key rows, resource R2 12 deposits), the population rules
(Bourbon 108538 as the approved 1836-12-31 year-end stand-in with its four printed parts, record / partial / grid /
zero / hold kept apart, legacy estimate, simulation and Belgian pilot values kept apart and never summed, unknown =
null never 0), the Belgian mixed parents (never given whole to a region), the resource rules (four statuses kept
apart, splits by transferred land area with conservation) and the industry rules (documentary first, GDP fallback
only for evidence-absent states, <= 10 start levels including existing stock, R3 delta counted once, the 169 legacy
over-cap pairs flagged and never reduced).
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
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
        for part in ("legacy_estimate", "sim_activation", "recorded", "candidate", "belgium_pilot"):
            if p[part]:
                refs.add(p[part]["ref"]["src"])
        if p["belgium_pilot"]:
            refs.add(p["belgium_pilot"]["sim_ref"]["src"])
        if p["recorded"]:
            refs.update((p["recorded"]["evidence_source"], p["recorded"]["approval"]))
        ind = r["industry"]
        refs.update(e["ref"]["src"] for e in ind["evidence"])
        refs.update((ind["primary"]["ref"]["src"], ind["facilities"]["ref"]["src"]))
        refs.update(k["ref"]["src"] for k in ind["facilities"]["keys"])
    assert refs <= ids
    assert {"SRC-POP-R3", "SRC-IND-R2-EVIDENCE", "SRC-IND-R2-MANIFEST", "SRC-FAC-R3-KEYAUDIT", "SRC-FAC-R3-STATES",
            "SRC-BELGIUM-PILOT", "SRC-BELGIUM-SCENARIO", "SRC-BOURBON-MARINE", "SRC-PRODUCER-2026-12-20"} <= refs


def _copy_inputs(tmp_path):
    for rel in ("data/history/1836/world_audit", "data/review", "assets/maps/history/bindings"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    for rel in ("data/history/1836/countries.json", "data/history/1836/resource_deposits.json",
                "data/history/1836/belgium_pilot.json", "data/scenario_1836_belgium_pilot.json",
                "data/scenario_1836.json", "assets/maps/history/world_1836/world_1836_geo.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)


def test_changed_input_makes_the_check_fail_until_rebuilt(tmp_path):
    _copy_inputs(tmp_path)
    assert wda.check(tmp_path) == []
    pop = tmp_path / "data/history/1836/world_audit/population_evidence_1836.json"
    raw = json.loads(pop.read_text(encoding="utf-8"))
    raw["rows"][0]["scope_constraint"] += " (edited)"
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
def test_bourbon_approved_year_end_proxy_kept_apart_from_legacy_and_sim(join, inputs):
    p = _row(join, BOURBON)["population"]
    assert p["status"] == "approved_year_end_proxy"
    rec = p["recorded"]
    # the 1836-12-31 comparison column of the Marine table (pp. 52-53), not a 1 January count: a labelled stand-in
    assert rec["value"] == 108538 and rec["date"] == "1836-12-31" and rec["proxy_for_start"] is True
    assert rec["components"] == [36803, 69296, 1346, 1093] and sum(rec["components"]) == 108538
    assert "garrison" in rec["scope_constraint"]
    assert rec["evidence_source"] == "SRC-BOURBON-MARINE" and rec["approval"] == "SRC-PRODUCER-2026-12-20"
    reg = {s["id"]: s for s in inputs["sources"]["sources"]}
    assert reg["SRC-PRODUCER-2026-12-20"]["revision"].startswith("2026-12-20T12:53:17+09:00")
    assert "SCH13274.pdf#page=64" in reg["SRC-BOURBON-MARINE"]["revision"]
    assert p["candidate"]["value"] == 108538 and p["candidate"]["coverage_status"] == "approved_year_proxy"
    assert p["legacy_estimate"]["value"] == 100000 and p["legacy_estimate"]["date"] == "1830s-1840s"
    assert p["sim_activation"]["people"] == 100000  # the game still starts with its own number: no activation
    assert p["recorded_minus_legacy"] == 8538
    assert wda.bourbon_errors(inputs, {}) == []


def test_bourbon_mismatch_between_evidence_and_r3_is_refused(inputs):
    bad = dict(inputs, population=copy.deepcopy(inputs["population"]))
    bad["population"]["rows"][0]["value"] = 108539
    assert any("부르봉" in e for e in wda.bourbon_errors(bad, {}))
    bad["population"]["rows"][0]["value"] = 108538
    bad["population"]["rows"][0]["evidence"]["approval"] = "SRC-NOPE"
    assert any("승인" in e for e in wda.bourbon_errors(bad, {}))


def test_unknown_population_is_null_never_zero(join):
    held = [r for r in join["rows"] if r["population"]["status"] == "hold_unknown"]
    assert len(held) == 42
    for r in held:
        p = r["population"]
        assert p["candidate"]["value"] is None and p["candidate"]["decision"] == "hold"
        assert p["recorded"] is None and p["partial"] == []
    # no zero anywhere: no state has an evidenced zero (historical_zero is never 'established')
    assert all(r["population"]["status"] != "evidenced_zero" for r in join["rows"])
    for r in join["rows"]:
        p = r["population"]
        assert p["candidate"]["historical_zero"] != wda.ZERO_ESTABLISHED
        assert p["candidate"]["value"] is None or p["candidate"]["value"] >= 1
        for part in ("recorded", "legacy_estimate"):
            assert p[part] is None or p[part]["value"] >= 1


def test_legacy_estimate_equals_sim_activation_for_every_play_state(join):
    play = [r for r in join["rows"] if r["link"] == "game"]
    assert len(play) == 178
    for r in play:
        p = r["population"]
        assert p["legacy_estimate"]["value"] == p["sim_activation"]["people"], r["state_code"]
        assert p["candidate"]["value"] is not None  # every play state has an R3 candidate, kept apart from both
    assert sum(r["population"]["recorded"] is not None for r in join["rows"]) == 1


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
    ({"date": "1836-12-31"}, "proxy_for_start"),
    ({"components": [600, 300]}, "components"),
    ({"components": [1000, -1]}, "components"),
    ({"scope_constraint": " "}, "scope_constraint"),
    ({"guess": 1}, "규격"),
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
    assert (cov["ind_accepted_documentary"], cov["ind_accepted_gdp_fallback"]) == (0, 0)
    assert (cov["ind_documentary_1836"], cov["ind_indirect_only"], cov["ind_unknown_hold"]) == (84, 231, 980)
    assert cov["ind_legacy_over_cap_pairs"] == join["overlaps"]["legacy_over_cap_pairs"] == 169
    java = _row(join, "hist1836.DEI_CENTRAL_JAVA")["industry"]
    assert java["legacy_sim_levels"]["building.earth_farm"] == 24  # kept as it is
    assert "building.earth_farm" in java["legacy_over_cap"]
    for r in join["rows"]:
        ind = r["industry"]
        if r["link"] == "readonly":
            assert ind["legacy_sim_levels"] is None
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


# ------------------------------------------------------------------------------------------------ R2 packages
ZIPS = {"population_r3": "33204c8204b7cf7c240c15f3627d64b4f752c32138df931f767da376062460aa",
        "industry_r2": "8af80bee", "facilities_r3": "89d4cde1", "resource_r2": "a01488cd"}


def test_committed_input_tables_are_the_zip_members_byte_for_byte(inputs):
    pk = {p["id"]: p for p in inputs["archives"]["packages"]}
    assert set(pk) == set(ZIPS)
    for pid, sha in ZIPS.items():
        assert pk[pid]["zip_sha256"].startswith(sha)
        for fn, c in pk[pid]["committed"].items():
            raw = (ROOT / wda.INPUTS_DIR / pid / fn).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == c["sha256"] == pk[pid]["members"][c["member"]], fn
    assert sum(len(p["committed"]) for p in pk.values()) == 11


def test_edited_input_table_is_refused(tmp_path):
    _copy_inputs(tmp_path)
    p = tmp_path / wda.INPUTS_DIR / "facilities_r3" / "KeyAudit.tsv"
    p.write_bytes(p.read_bytes().replace(b"\tGT10\t0\t0\t", b"\tGT10\t0\t1\t", 1))
    with pytest.raises(wda.AuditError, match="ZIP"):
        wda.load_inputs(tmp_path)


def test_every_package_row_matches_the_authoritative_uid_code_and_link(inputs, by_uid):
    for key, name in (("pop_r3", "pop"), ("pop_r3_changes", "chg"), ("ind_evidence", "ev"), ("ind_manifest", "mf"),
                      ("fac_keys", "ka"), ("fac_states", "st"), ("fac_delta", "d"), ("fac_legacy", "lx")):
        assert wda.uid_code_errors(inputs[key], by_uid, name) == [], key
    bad = [dict(inputs["pop_r3"][0], state_code="hist1836.FRA_ALSACE")]
    assert any("코드" in e for e in wda.uid_code_errors(bad, by_uid, "pop"))
    bad = [dict(inputs["pop_r3"][0], link="game" if inputs["pop_r3"][0]["link"] == "readonly" else "readonly")]
    assert any("link" in e for e in wda.uid_code_errors(bad, by_uid, "pop"))


def test_population_r3_classes_are_kept_apart_per_state(join, inputs):
    assert len(inputs["pop_r3"]) == 1295
    cov = join["coverage_by_team"]["ALL"]
    got = {b: cov[f"pop_{b}"] for b in wda.POP_BUCKETS}
    assert got == {"record_start_date": 8, "record_1836_year": 10, "approved_year_end_proxy": 1,
                   "off_date_record_proxy": 111, "partial_estimate": 13, "grid_estimate": 1110,
                   "evidenced_zero": 0, "hold_unknown": 42}
    assert cov["pop_joined_value"] == 1253 == 1295 - 42
    for team in wda.TEAMS + ("ALL",):
        c = join["coverage_by_team"][team]
        assert sum(c[f"pop_{b}"] for b in wda.POP_BUCKETS) == c["states"], team
        assert c["pop_joined_value"] + c["pop_hold_unknown"] == c["states"], team
    grid = [r for r in join["rows"] if r["population"]["status"] == "grid_estimate"]
    assert all(r["population"]["candidate"]["coverage_status"] == "grid_proxy" for r in grid)
    assert all(r["population"]["candidate"]["date"] != wda.START_DATE for r in grid)


def test_population_r3_contract_refuses_zero_or_value_on_a_hold(inputs, by_uid):
    assert wda.pop_r3_errors(inputs, by_uid) == []
    rows = copy.deepcopy(inputs["pop_r3"])
    held = next(r for r in rows if r["decision"] == "hold")
    held["start_population_persons"] = "1200"
    grid = next(r for r in rows if r["coverage_status"] == "grid_proxy")
    grid["start_population_persons"] = "0"
    errs = wda.pop_r3_errors(dict(inputs, pop_r3=rows), by_uid)
    assert any("0은 근거 있는 0" in e for e in errs) and any("수치 분류" in e or "decision" in e for e in errs)


BENEVENTO = "hist1836.EUR.IT_PAP_BENEVENTO"


def _pop_rows_with(inputs, code, **change):
    rows = copy.deepcopy(inputs["pop_r3"])
    row = next(r for r in rows if r["state_code"] == code)
    row.update(change)
    return rows, row


def test_benevento_zero_on_a_hold_without_source_fails_the_audit(inputs, by_uid):
    real = next(r for r in inputs["pop_r3"] if r["state_code"] == BENEVENTO)
    assert (real["coverage_status"], real["decision"], real["start_population_persons"]) == ("unstable_hold", "hold", "")
    rows, row = _pop_rows_with(inputs, BENEVENTO, start_population_persons="0", historical_zero="established",
                               coverage_status="unstable_hold", decision="hold", source_url="")
    errs = wda.pop_r3_errors(dict(inputs, pop_r3=rows), by_uid)
    assert any(f"줄 {row['_line']}" in e and "출처 URL" in e for e in errs)
    assert any(f"줄 {row['_line']}" in e and "보류·부분·격자" in e for e in errs)
    assert any(f"줄 {row['_line']}" in e and "decision" in e for e in errs)
    with pytest.raises(wda.AuditError, match="검증되지 않은 0"):
        wda._pop_bucket(row)  # never relabelled evidenced_zero
    with pytest.raises(wda.AuditError):
        wda.build_join(dict(inputs, pop_r3=rows))


ZERO_CODE = "hist1836.EUR.CH_NW"  # synthetic only: a real record row turned into a 0 inside the test


def _zero_evidence(row, **change):
    ev = {"row_id": "ZERO-T1", "state_uid": int(row["state_uid"]), "state_code": row["state_code"], "value": 0,
          "date": row["observation_date"], "scope": wda.ZERO_SCOPE, "r3_source_geography": row["source_geography"],
          "source": {"url": wda._URL.findall(row["source_url"])[0], "title": "synthetic test table",
                     "table": "Tab. 1, total row", "page": "p. 4"},
          "registered_by": "test reviewer", "registered_on": "2026-12-21",
          "checked": {k: True for k in wda.ZERO_CHECKS}}
    ev.update(change)
    return {"schema": wda.ZERO_EVIDENCE_SCHEMA, "year": 1836, "rows": [ev]}


def _valid_zero(inputs, **row_change):
    """A real dated whole-state record row (Swiss canton, 1836) turned into a 0 with a complete registered evidence
    row: synthetic, inside the test only (no real zero exists, nothing is added to the canon)."""
    rows, row = _pop_rows_with(inputs, ZERO_CODE, start_population_persons="0", historical_zero="established",
                               observation_date="1836-06-30")
    ze = _zero_evidence(row)
    row.update(row_change)
    return rows, row, ze


def _zero_inputs(inputs, rows, ze):
    # in memory only: the evidence registered as a source, as load_inputs does when the file is present
    sources = dict(inputs["sources"], sources=inputs["sources"]["sources"] + [
        {"id": wda.ZERO_EVIDENCE_SRC, "kind": "repo_file", "path": str(wda.ZERO_EVIDENCE_PATH),
         "revision_kind": "canonical_json_sha256", "role": "synthetic test"}])
    return dict(inputs, pop_r3=rows, zero_evidence=ze, sources=sources,
                revisions=dict(inputs["revisions"], **{wda.ZERO_EVIDENCE_SRC: wda.canonical_sha(ze)}))


@pytest.mark.parametrize("text, code, name_ko, ok", [
    ("Kanton NW", "hist1836.EUR.CH_NW", "", True),
    ("West Flanders", "hist1836.EUR.BEL_WEST_FLANDERS", "", True),
    ("MALACCA", "hist1836.GBR_MALACCA", "", True),
    ("서플랑드르 주 전체", "hist1836.EUR.BEL_WEST_FLANDERS", "서플랑드르", True),
    ("Paris, France", "hist1836.EUR.CH_NW", "", False),
    ("Kanton NW (Stans only)", "hist1836.EUR.CH_NW", "", False),
    ("One household only", "hist1836.EUR.CH_NW", "", False),
    ("Kanton SNWX", "hist1836.EUR.CH_NW", "", False),  # the key must stand as a word, not inside another
])
def test_zero_scope_guard(text, code, name_ko, ok):
    assert (wda.zero_scope_errors(text, code, name_ko) == []) is ok


def test_canon_has_no_zero_evidence_and_no_zero(inputs, join):
    assert not (ROOT / wda.ZERO_EVIDENCE_PATH).exists()  # no fabricated evidence in the canon
    assert inputs["zero_evidence"]["rows"] == [] and wda.ZERO_EVIDENCE_SRC not in join["source_revisions"]
    assert join["coverage_by_team"]["ALL"]["pop_evidenced_zero"] == 0
    assert all("zero_evidence_ref" not in r["population"]["candidate"] for r in join["rows"])


def test_verified_explicit_zero_with_registered_evidence_is_accepted(inputs, by_uid, join):
    rows, row, ze = _valid_zero(inputs)
    ev = ze["rows"][0]
    assert row["coverage_status"] == "year_proxy" and wda.pop_zero_errors(row, ev) == []
    assert wda.zero_evidence_errors(ze, by_uid) == []
    zin = _zero_inputs(inputs, rows, ze)
    assert wda.pop_r3_errors(zin, by_uid) == []
    assert wda._pop_bucket(row, ev) == "evidenced_zero"
    built = wda.build_join(zin)
    cov = built["coverage_by_team"]["ALL"]
    assert (cov["pop_evidenced_zero"], cov["pop_record_1836_year"], cov["pop_hold_unknown"]) == (1, 9, 42)
    got = next(r for r in built["rows"] if r["state_code"] == ZERO_CODE)["population"]
    assert got["status"] == "evidenced_zero" and got["candidate"]["value"] == 0
    assert got["candidate"]["zero_evidence_ref"] == {"src": wda.ZERO_EVIDENCE_SRC, "field": "rows[row_id=ZERO-T1]"}
    others = [r for r in built["rows"] if r["state_code"] != ZERO_CODE]
    assert others == [r for r in join["rows"] if r["state_code"] != ZERO_CODE]


def test_zero_without_registered_evidence_is_refused_even_if_every_r3_field_looks_right(inputs, by_uid):
    rows, row, _ = _valid_zero(inputs)
    errs = wda.pop_r3_errors(dict(inputs, pop_r3=rows), by_uid)
    assert any(f"줄 {row['_line']}" in e and "명시 증거" in e for e in errs)
    with pytest.raises(wda.AuditError, match="명시 증거"):
        wda.build_join(dict(inputs, pop_r3=rows))


# the counterexamples reproduced in the Windows review: each passed R3's full build_join; each must fail now,
# even with a registered evidence row that copies the bad field
@pytest.mark.parametrize("row_change, ev_change, fragment", [
    ({"observation_date": "1836-02-31"}, {"date": "1836-02-31"}, "실제 달력 날짜"),
    ({"coverage_status": "unknown"}, {}, "보류·부분·격자"),
    ({"coverage_status": "dated_admin_total", "observation_date": "2025-12-31"}, {"date": "2025-12-31"},
     "시간 범위"),
    ({"source_geography": "One household only, Paris, France"}, {}, "범위 표기"),
    # even when the registered evidence copies the bad scope text, the scope guard refuses it
    ({"source_geography": "One household only, Paris, France"},
     {"r3_source_geography": "One household only, Paris, France"}, "주 일부"),
    ({"source_geography": "Paris, France"}, {"r3_source_geography": "Paris, France"}, "가리키지 않습니다"),
    ({"source_geography": "Kanton NW, one village only"}, {"r3_source_geography": "Kanton NW, one village only"},
     "주 일부"),
    ({"confidence": "UNKNOWN"}, {}, "허용 목록"),
])
def test_windows_review_counterexamples_fail_the_full_build_join(inputs, row_change, ev_change, fragment):
    rows, row, ze = _valid_zero(inputs, **row_change)
    ze["rows"][0].update(ev_change)
    with pytest.raises(wda.AuditError) as exc:
        wda.build_join(_zero_inputs(inputs, rows, ze))
    assert fragment in str(exc.value), str(exc.value)[:600]


@pytest.mark.parametrize("change, fragment", [
    ({"historical_zero": "not_established"}, "historical_zero"),
    ({"source_url": ""}, "출처 URL"),
    ({"source_url": "see archive"}, "출처 URL"),
    ({"coverage_status": "unstable_hold"}, "보류·부분·격자"),
    ({"coverage_status": "partial_estimate"}, "보류·부분·격자"),
    ({"coverage_status": "grid_proxy"}, "보류·부분·격자"),
    ({"coverage_status": "interpolated_proxy"}, "보류·부분·격자"),
    ({"coverage_status": "approved_year_proxy"}, "보류·부분·격자"),
    ({"source_geography": " "}, "source_geography"),
    ({"observation_date": ""}, "시점"),
    ({"observation_date": "1836"}, "실제 달력 날짜"),
    ({"observation_date": "1835/1836"}, "실제 달력 날짜"),
    ({"coverage_status": "dated_admin_total"}, "시간 범위"),           # 1836-06-30 is not the start day
    ({"coverage_status": "earlier_proxy"}, "시간 범위"),               # not before the start
    ({"coverage_status": "later_proxy", "observation_date": "1850-01-01"}, "시간 범위"),
    ({"confidence": "unknown"}, "허용 목록"),
    ({"confidence": "n/a"}, "허용 목록"),
    ({"confidence": "very_low"}, "허용 목록"),
    ({"confidence": "Low"}, "허용 목록"),
    ({"decision": "hold"}, "decision"),
])
def test_explicit_zero_missing_any_r3_condition_is_refused(inputs, by_uid, change, fragment):
    rows, row, ze = _valid_zero(inputs, **change)
    errs = wda.pop_r3_errors(_zero_inputs(inputs, rows, ze), by_uid)
    assert any(f"줄 {row['_line']}" in e and fragment in e for e in errs), errs
    with pytest.raises(wda.AuditError):
        wda._pop_bucket(row, ze["rows"][0])


@pytest.mark.parametrize("ev_change, fragment", [
    ({"state_code": "hist1836.EUR.CH_OW"}, "정본 영구 UID"),
    ({"value": 1}, "정수 0"),
    ({"value": False}, "정수 0"),
    ({"date": "1836-06-29"}, "날짜"),
    ({"date": "1836-13-01"}, "실제 달력 날짜"),
    ({"scope": "part_of_land"}, "주 전체 집계"),
    ({"r3_source_geography": "Kanton OW"}, "범위 표기"),
    ({"source": {"url": "https://example.org/other.pdf", "title": "t", "table": "1", "page": "2"}}, "원문 URL"),
    ({"source": {"url": "https://www.e-rara.ch/download/pdf/22266821.pdf#page=4", "title": "t", "table": " ",
                 "page": "2"}}, "table"),
    ({"registered_by": ""}, "registered_by"),
    ({"registered_on": "2026-02-30"}, "registered_on"),
    ({"checked": {"table_page": True, "date": True, "whole_state_total": False, "uid": True, "value_zero": True}},
     "checked"),
])
def test_zero_evidence_mismatch_or_incomplete_is_refused(inputs, by_uid, ev_change, fragment):
    rows, row, ze = _valid_zero(inputs)
    ze["rows"][0].update(ev_change)
    errs = wda.pop_r3_errors(_zero_inputs(inputs, rows, ze), by_uid)
    assert any(fragment in e for e in errs), errs
    with pytest.raises(wda.AuditError):
        wda.build_join(_zero_inputs(inputs, rows, ze))


def test_zero_evidence_for_another_uid_or_a_positive_or_hold_row_is_refused(inputs, by_uid):
    rows, row, ze = _valid_zero(inputs)
    other = next(r for r in inputs["pop_r3"] if r["state_code"] == "hist1836.EUR.CH_SH")
    ze["rows"][0].update(state_uid=int(other["state_uid"]), state_code=other["state_code"])
    errs = wda.pop_r3_errors(_zero_inputs(inputs, rows, ze), by_uid)
    assert any(f"줄 {row['_line']}" in e and "명시 증거" in e for e in errs)  # the zero row has no evidence
    assert any("양수" in e and "0 증거" in e for e in errs)                    # the positive row carries one
    held = next(r for r in inputs["pop_r3"] if r["state_code"] == BENEVENTO)
    ze2 = _zero_evidence(held)
    errs = wda.pop_r3_errors(_zero_inputs(inputs, inputs["pop_r3"], ze2), by_uid)
    assert any("보류·미상 행에 0 증거" in e for e in errs)
    bad_uid = _zero_evidence(row, state_uid=999_999_999)
    assert any("정본 영구 UID" in e for e in wda.zero_evidence_errors(bad_uid, by_uid))


def test_zero_evidence_file_is_pinned_as_a_source_when_present(tmp_path):
    _copy_inputs(tmp_path)
    shutil.copytree(ROOT / "data/history/1836/world_audit", tmp_path / "data/history/1836/world_audit",
                    dirs_exist_ok=True)
    inp = wda.load_inputs(tmp_path)
    rows, row, ze = _valid_zero(inp)
    (tmp_path / wda.ZERO_EVIDENCE_PATH).write_text(json.dumps(ze), encoding="utf-8")
    # present but not named in sources.json: refused
    assert any(wda.ZERO_EVIDENCE_SRC in p for p in wda.check(tmp_path))
    src = tmp_path / wda.SOURCES_PATH
    reg = json.loads(src.read_text(encoding="utf-8"))
    reg["sources"].append({"id": wda.ZERO_EVIDENCE_SRC, "kind": "repo_file", "path": str(wda.ZERO_EVIDENCE_PATH),
                           "revision_kind": "canonical_json_sha256", "role": "synthetic test"})
    src.write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
    inp = wda.load_inputs(tmp_path)
    assert inp["revisions"][wda.ZERO_EVIDENCE_SRC] == wda.canonical_sha(ze)
    built = wda.build_join(dict(inp, pop_r3=rows))
    assert built["coverage_by_team"]["ALL"]["pop_evidenced_zero"] == 1


def test_holds_and_positive_values_are_never_turned_into_zero(inputs, by_uid, join):
    # a hold carrying the zero flag is refused, not converted
    rows, row = _pop_rows_with(inputs, BENEVENTO, historical_zero="established")
    errs = wda.pop_r3_errors(dict(inputs, pop_r3=rows), by_uid)
    assert any(f"줄 {row['_line']}" in e and "보류를 0으로" in e for e in errs)
    assert wda._pop_bucket(row) == "hold_unknown"
    # a positive value carrying the zero flag is refused, not converted
    rows, row = _pop_rows_with(inputs, "hist1836.EUR.CH_NW", historical_zero="established")
    errs = wda.pop_r3_errors(dict(inputs, pop_r3=rows), by_uid)
    assert any(f"줄 {row['_line']}" in e and "양수를 0으로" in e for e in errs)
    assert wda._pop_bucket(row) == "record_1836_year"
    # in the committed join: 42 holds keep null, every value stays >= 1
    held = [r for r in join["rows"] if r["population"]["status"] == "hold_unknown"]
    assert len(held) == 42 and all(r["population"]["candidate"]["value"] is None for r in held)
    assert all(r["population"]["candidate"]["value"] is None or r["population"]["candidate"]["value"] >= 1
               for r in join["rows"])


def test_byte_pinned_inputs_are_not_line_ending_converted_but_others_follow_the_root_rules(inputs):
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("git checkout needed")
    pinned = sorted(s["path"] for s in inputs["sources"]["sources"]
                    if s.get("revision_kind") == "raw_sha256" and s["path"].startswith(str(wda.INPUTS_DIR.as_posix())))
    assert len(pinned) == 11
    others = ["data/history/1836/world_audit/inputs/archives.json", "data/history/1836/resource_deposits.json",
              "data/history/1836/belgium_pilot.json"]
    out = subprocess.run([git, "check-attr", "text", "--", *pinned, *others], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.splitlines()
    attr = {line.split(": ")[0]: line.split(": ")[-1] for line in out}
    assert all(attr[p] == "unset" for p in pinned), attr
    assert all(attr[p] == "unspecified" for p in others), attr  # no blanket rule over the audit folder
    root = subprocess.run([git, "check-attr", "text", "--", str(wda.JOIN_PATH.as_posix()),
                           str(wda.SOURCES_PATH.as_posix())], cwd=ROOT, capture_output=True, text=True,
                          check=True).stdout
    assert root.count(": unset") == 2  # the existing root JSON rule of the audit folder is kept


def test_belgium_canon_and_pilot_values_are_separate_fields(join):
    bel = [r for r in join["rows"] if r["population"]["belgium_pilot"]]
    assert len(bel) == 8 and all(r["link"] == "readonly" for r in bel)
    for r in bel:
        p = r["population"]
        cand, pilot = p["candidate"], p["belgium_pilot"]
        assert cand["ref"]["src"] == "SRC-POP-R3" and pilot["ref"]["src"] == "SRC-BELGIUM-PILOT"
        assert cand["coverage_status"] == "dated_admin_total" and cand["date"] == pilot["date"] == "1836-01-01"
        assert pilot["equals_candidate"] is (cand["value"] == pilot["value"]) is True  # equal, still two fields
        assert pilot["sim_people"] == pilot["sim_units"] * 10 and abs(pilot["sim_people"] - pilot["value"]) < 20
        assert pilot["activation"] == "opt_in_pilot_off_by_default"
        assert p["sim_activation"] is None and p["legacy_estimate"] is None  # not in the default scenario
        assert set(pilot["sim_base_uids"]).isdisjoint(wda.BELGIUM_MIXED_BASES)
    assert join["overlaps"]["belgium_pilot_and_r3_candidate"] == sorted(r["state_code"] for r in bel)


def test_belgium_mixed_parents_are_never_given_whole(join, inputs, by_uid):
    parents = join["belgium_parents"]
    assert [p["base_uid"] for p in parents if p["mixed"]] == list(wda.BELGIUM_MIXED_BASES)
    assert [p["base_uid"] for p in parents if not p["mixed"]] == [279, 280, 281, 284, 286, 288]
    b287 = next(p for p in parents if p["base_uid"] == 287)["units"]
    assert {c: u["pieces"] for c, u in b287.items()} == {"hist1836.EUR.BEL_LIEGE": 5,
                                                         "hist1836.EUR.ONE_LUXEMBOURG": 3, "hist1836.EUR.PRU_PRH": 5}
    assert wda.belgium_errors(inputs, by_uid, parents) == []
    scen = copy.deepcopy(inputs["belgium_scenario"]["geography"])
    scen["region_provinces"]["hist1836.EUR.BEL_BRABANT"] = sorted(
        scen["region_provinces"]["hist1836.EUR.BEL_BRABANT"] + [278])
    bad = dict(inputs, belgium_scenario=dict(inputs["belgium_scenario"], geography=scen))
    errs = wda.belgium_errors(bad, by_uid, parents)
    assert any("혼합 부모 278" in e for e in errs)


def test_industry_r2_evidence_joined_by_uid_with_specific_zero_apart(join, inputs, by_uid):
    assert len(inputs["ind_evidence"]) == 471 and len({r["state_uid"] for r in inputs["ind_evidence"]}) == 315
    assert wda.ind_r2_errors(inputs, by_uid) == []
    assert join["coverage_by_team"]["ALL"]["ind_evidence_rows"] == 471
    assert sum(bool(r["industry"]["evidence"]) for r in join["rows"]) == 315
    zero = [(r["state_code"], z) for r in join["rows"] for z in r["industry"]["specific_zero"]]
    assert zero == [("hist1836.AFR.MOROCCO_SOUS", "IND0419")]
    for team in wda.TEAMS + ("ALL",):
        c = join["coverage_by_team"][team]
        assert c["ind_documentary_1836"] + c["ind_indirect_only"] + c["ind_unknown_hold"] == c["states"]
    mf = copy.deepcopy(inputs["ind_manifest"])
    row = next(m for m in mf if m["evidence_ids"])
    row["evidence_ids"] += ",IND9999"
    assert any("evidence_ids" in e for e in wda.ind_r2_errors(dict(inputs, ind_manifest=mf), by_uid))


def test_facility_candidates_counted_once_and_split_by_decision(join, inputs):
    f = join["facility_totals"]
    assert (len(inputs["fac_keys"]), len(inputs["fac_delta"])) == (7770, 49)
    assert (f["r2_levels"], f["r3_levels"], f["new_levels"]) == (788, 49, 837)
    # R3 Delta rows are inside KeyAudit r3_delta: the join never adds them a second time
    assert f["new_levels"] == sum(int(r["cumulative_candidate"]) for r in inputs["fac_keys"])
    assert f["r3_levels"] == sum(int(r["add_level"]) for r in inputs["fac_delta"])
    assert f["pairs_by_decision"] == {"gdp_fallback_candidate": 165, "hold_documentary_first": 13,
                                      "hold_no_document_or_gdp": 359, "refuse_over_cap": 0}
    assert f["levels_by_decision"] == {"gdp_fallback_candidate": 366, "hold_documentary_first": 24,
                                       "hold_no_document_or_gdp": 447, "refuse_over_cap": 0}
    assert sum(f["levels_by_decision"].values()) == f["new_levels"]
    assert f["documentary_facility_levels"] == 0
    for r in join["rows"]:
        fac = r["industry"]["facilities"]
        doc = r["industry"]["status"] == "documentary_1836"
        for k in fac["keys"]:
            assert k["legacy"] + k["new"] <= wda.FACILITY_CAP or k["new"] == 0
            if k["decision"] == "gdp_fallback_candidate":
                assert fac["method"] in wda.FAC_GDP_METHODS and not doc
            if k["decision"] == "hold_documentary_first":
                assert fac["method"] in wda.FAC_GDP_METHODS and doc


def test_legacy_over_cap_169_pairs_flagged_never_reduced(join, inputs):
    legacy = wda.legacy_levels(inputs["scenario"])
    f = join["facility_totals"]
    over = [(r["state_code"], k) for r in join["rows"] for k in r["industry"]["facilities"]["keys"]
            if k["legacy_over_cap_flag"]]
    assert len(over) == f["legacy_over_cap_pairs"] == join["overlaps"]["legacy_over_cap_pairs"] == 169
    assert len(inputs["fac_legacy"]) == 169
    kept = 0
    for code, k in over:
        assert k["legacy"] == legacy[code][k["key"]] > wda.FACILITY_CAP  # exactly the scenario level, not cut
        assert k["new"] == 0 and k["decision"] is None and k["legacy_class"] == "GT10"
        kept += k["legacy"]
    assert kept == f["legacy_over_cap_levels_kept"] == 5056


@pytest.mark.parametrize("legacy, new, method, doc, want", [
    (0, 0, "MPD_1836", False, None),
    (0, 3, "MPD_1836", False, "gdp_fallback_candidate"),
    (7, 3, "MPD_NEAR", False, "gdp_fallback_candidate"),
    (8, 3, "MPD_1836", False, "refuse_over_cap"),
    (12, 1, "MPD_1836", False, "refuse_over_cap"),
    (0, 2, "MPD_1836", True, "hold_documentary_first"),
    (0, 2, "POP_ALTERNATIVE", False, "hold_no_document_or_gdp"),
    (0, 1, "POP_UID_SUBSET", True, "hold_no_document_or_gdp"),
])
def test_facility_decision_rule(legacy, new, method, doc, want):
    assert wda.facility_decision(legacy, new, method, doc) == want


def test_facility_audit_arithmetic_tamper_is_refused(inputs, by_uid):
    legacy = wda.legacy_levels(inputs["scenario"])
    keys = {k for per in legacy.values() for k in per}
    for field, value, fragment in (("r3_delta", "5", "cumulative"), ("legacy_class", "EMPTY", "legacy_class"),
                                   ("room_after", "9", "room_after")):
        ka = copy.deepcopy(inputs["fac_keys"])
        row = next(r for r in ka if r["legacy_class"] == "GT10")
        row[field] = value
        errs = wda.fac_r3_errors(dict(inputs, fac_keys=ka), by_uid, legacy, keys)
        assert any(fragment in e for e in errs), (field, errs[:3])
    delta = copy.deepcopy(inputs["fac_delta"])
    delta.append(dict(delta[0], _line=999))
    errs = wda.fac_r3_errors(dict(inputs, fac_delta=delta), by_uid, legacy, keys)
    assert any("Delta" in e for e in errs)


def test_resource_rows_equal_the_r2_input(inputs):
    assert wda.resource_r2_errors(inputs["resources"], inputs["res_r2"]) == []
    bad = copy.deepcopy(inputs["res_r2"])
    bad["deposits"][0]["status"] = "producing"
    bad["deposits"][1]["parts"][0]["share"] = 0.5
    errs = wda.resource_r2_errors(inputs["resources"], bad)
    assert any("status" in e for e in errs) and any("parts" in e for e in errs)


# ------------------------------------------------------------------------------------------------ scope
def test_runtime_does_not_read_the_audit():
    for p in (ROOT / "game").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert "world_audit" not in text and "m46_world_data_audit" not in text, p
