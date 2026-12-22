"""Research record for 1.0 body-asset credits: structure checks only, nothing is approved or activated."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "m5d_asset_credits_r1_candidates.json"
_spec = importlib.util.spec_from_file_location("asset_credit_candidates_check",
                                               ROOT / "tools" / "asset_credit_candidates_check.py")
T = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T)


@pytest.fixture()
def doc():
    return json.loads(DOC.read_text(encoding="utf-8"))


def _row(doc, rid):
    return next(r for r in doc["rows"] if r["id"] == rid)


def test_document_is_clean(doc):
    assert T.check(doc) == []


def test_split_is_18_existing_4_new_17_candidates(doc):
    rows = doc["rows"]
    assert sum(r["set"] == "existing18" for r in rows) == 18
    assert sum(r["set"] == "new_usgs4" for r in rows) == 4
    cands = {r["id"] for r in rows if r["status"] == "CANDIDATE"}
    assert len(cands) == 17
    assert {r["body_id"] for r in rows if r["status"] == "HOLD"} == {
        "haumea", "makemake", "eris", "bennu", "ryugu", "pluto", "charon"}
    assert {r["body_id"] for r in rows if r["source"] == "SSS"} == {
        "sun", "mercury", "venus", "earth", "moon", "mars", "jupiter", "saturn", "uranus", "neptune"}


def test_nothing_is_approved_and_no_input_hash_is_invented(doc):
    for r in doc["rows"]:
        assert r["approval"] == "NOT_APPROVED"
        assert r["input_sha256"] is None  # filled later from the real downloaded file


def test_registry_and_third_party_file_untouched_by_this_record():
    ids = json.loads((ROOT / "assets" / "bodies" / "body_asset_ids.json").read_text(encoding="utf-8"))
    assert all("rights" not in b and "credit" not in b for b in ids["bodies"])


@pytest.mark.parametrize("mutate, needle", [
    (lambda d: _row(d, "sss.sun").update(status="CONFIRMED"), "status"),
    (lambda d: _row(d, "sss.sun").update(approval="APPROVED"), "NOT_APPROVED"),
    (lambda d: _row(d, "usgs.io").update(official_source_urls=["https://drive.google.com/file/d/x"]), "Drive"),
    (lambda d: _row(d, "damit.pallas").update(required_citations=["Marsset et al. (2020)"]), "513 A46"),
    (lambda d: _row(d, "damit.hygiea").update(required_citations=[d["sources"]["DAMIT"]["core_citation"]]),
     "own paper"),
    (lambda d: _row(d, "damit.psyche").update(open_items=["something else"]), "placeholder"),
    (lambda d: _row(d, "usgs.triton").update(required_citations=[]), "Triton"),
    (lambda d: _row(d, "nh.pluto").update(status="CANDIDATE"), "Pluto/Charon"),
    (lambda d: _row(d, "nh.charon")["identifier_check"].update(result="RESOLVED"), "Pluto/Charon"),
    (lambda d: _row(d, "self.eris").update(hold_reason=None), "hold_reason"),
    (lambda d: _row(d, "self.eris").update(license_candidate="CC-BY-4.0"), "names a license"),
    (lambda d: _row(d, "usgs.callisto").update(attribution_template=""), "attribution_template"),
    (lambda d: _row(d, "sss.moon").update(body_id="luna"), "body_asset_ids"),
    (lambda d: _row(d, "sss.moon").update(input_sha256="abc"), "64-hex"),
    (lambda d: d["rows"].pop(), "expected"),
])
def test_checker_catches_each_problem(doc, mutate, needle):
    bad = copy.deepcopy(doc)
    mutate(bad)
    problems = T.check(bad)
    assert problems and any(needle in p for p in problems), problems


def test_compare_reports_match_missing_and_differs(doc):
    pallas = _row(doc, "damit.pallas")["repo_recorded_source_sha256"]
    sums = {"damit.pallas": {"file": "Pallas.shape", "sha256": pallas},
            "damit.hygiea": {"file": "Hygiea.shape", "sha256": "0" * 64},
            "usgs.io": {"file": "io.tif", "sha256": "1" * 64}}
    report, ok = T.compare(doc, sums)
    by_id = {x["id"]: x["result"] for x in report}
    assert not ok
    assert by_id["damit.pallas"] == "MATCH_REPO_RECORD"
    assert by_id["damit.hygiea"] == "DIFFERS_FROM_REPO_RECORD"
    assert by_id["usgs.io"] == "NO_REPO_RECORD"
    assert by_id["sss.sun"] == "MISSING"
    assert "nh.pluto" not in by_id and len(report) == 17


def test_compare_passes_only_when_all_17_have_hashes(doc):
    sums = {r["id"]: {"file": r["id"], "sha256": "2" * 64} for r in doc["rows"] if r["status"] == "CANDIDATE"}
    assert T.compare(doc, sums)[1] is True
    sums["nh.pluto"] = {"file": "x", "sha256": "2" * 64}
    report, ok = T.compare(doc, sums)
    assert ok is True  # a HOLD row is not compared
    sums["bogus.row"] = {"file": "x", "sha256": "2" * 64}
    assert T.compare(doc, sums)[1] is False
