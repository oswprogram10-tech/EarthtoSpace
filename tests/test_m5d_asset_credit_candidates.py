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
    # R2 (schema 2): reviewer input hashes are never stored in the record; only reference hashes with evidence are.
    for r in doc["rows"]:
        assert r["approval"] == "NOT_APPROVED"
        assert "input_sha256" not in r and "repo_recorded_source_sha256" not in r
        for f in r["input_files"]:
            assert (f["reference_sha256"] is None) == (f["reference_evidence"] is None)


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
    (lambda d: _row(d, "sss.moon")["input_files"][0].update(reference_sha256="abc"), "64-hex"),
    (lambda d: d["rows"].pop(), "expected"),
])
def test_checker_catches_each_problem(doc, mutate, needle):
    bad = copy.deepcopy(doc)
    mutate(bad)
    problems = T.check(bad)
    assert problems and any(needle in p for p in problems), problems


def _entry(doc, rid, sha, name="shape.txt"):
    f = _row(doc, rid)["input_files"][0]
    urls = T.approved_urls(f)
    url = urls[0] if urls else "https://www.solarsystemscope.com/textures/" + name
    return {f["role"]: {"file": f["expected_file"] or name, "sha256": sha, "bytes": f["reference_bytes"] or 100,
                        "source_url": url, "retrieved": "2026-12-22"}}


def test_compare_reports_match_missing_and_differs(doc):
    # R2: per-file results and a PASS/UNVERIFIED/HOLD verdict replace the R1 (result, ok) pair.
    pallas = _row(doc, "damit.pallas")["input_files"][0]["reference_sha256"]
    inputs = {"schema": T.INPUT_SCHEMA, "rows": {
        "damit.pallas": _entry(doc, "damit.pallas", pallas),
        "damit.hygiea": _entry(doc, "damit.hygiea", "0" * 64),
        "usgs.io": _entry(doc, "usgs.io", "1" * 64)}}
    report, verdict = T.compare(doc, inputs)
    by_id = {(x["id"], x["role"]): x["result"] for x in report}
    assert verdict == T.HOLD
    assert by_id[("damit.pallas", "shape")] == "NO_REFERENCE_SIZE"  # R3: no recorded size, so not VERIFIED
    assert by_id[("damit.hygiea", "shape")] == "DIFFERS_FROM_REFERENCE"
    assert by_id[("usgs.io", "texture")] == "DIFFERS_FROM_REFERENCE"  # R2 records the official Io hash
    assert by_id[("sss.sun", "texture")] == "MISSING_INPUT"
    assert not any(k[0] == "nh.pluto" for k in by_id) and len(report) == 19


def test_compare_never_passes_on_made_up_hashes(doc):
    # R1 passed this input (one made-up hash for all 17 candidates). That was the defect: R2 must not pass it.
    sums = {r["id"]: {"file": r["id"], "sha256": "2" * 64} for r in doc["rows"] if r["status"] == "CANDIDATE"}
    assert T.compare(doc, sums)[1] == T.HOLD  # flat R1 form: no roles, no provenance
    rows = {r["id"]: {f["role"]: {"file": f["expected_file"] or "x.jpg", "sha256": "2" * 64, "bytes": 1,
                                  "source_url": (T.approved_urls(f) or ["https://example.org/x"])[0],
                                  "retrieved": "2026-12-22"}
                      for f in r["input_files"]} for r in doc["rows"] if r["status"] == "CANDIDATE"}
    report, verdict = T.compare(doc, {"schema": T.INPUT_SCHEMA, "rows": rows})
    assert verdict == T.HOLD and all(x["result"] != "VERIFIED" for x in report)
    rows["nh.pluto"] = {"map": {"file": "x", "sha256": "3" * 64}}
    report, verdict = T.compare(doc, {"schema": T.INPUT_SCHEMA, "rows": rows})
    assert verdict == T.HOLD and any(x["result"] == "HOLD_ROW_INPUT" for x in report)  # never silently skipped
