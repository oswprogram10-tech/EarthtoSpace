"""R3: the four HOLD classes from the Windows review of R2 (fe25c849), plus real acquisition URLs.

1. Pallas/Hygiea shape.txt source URLs swapped still verified (broad host prefix).
2. A derived mesh hash from the manifest was accepted instead of the exact source.sha256.
3. A 1-byte size or a non-calendar date still verified.
4. The genuine official ASC direct TIFF URL was rejected although hash and size matched.

Research record only: nothing here approves, activates or downloads an asset.
"""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

import asset_credit_anchor_fixtures as AF

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "m5d_asset_credits_r1_candidates.json"
_spec = importlib.util.spec_from_file_location("asset_credit_candidates_check_r3",
                                               ROOT / "tools" / "asset_credit_candidates_check.py")
T = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T)

DAY = "2026-12-22"
PALLAS_URL = "https://damit.cuni.cz/projects/damit/stored_files/open/51211/shape.txt"
HYGIEA_URL = "https://damit.cuni.cz/projects/damit/stored_files/open/50790/shape.txt"
ASC = "https://asc-pds-services.s3.us-west-2.amazonaws.com/mosaic/"
USGS = {"io": "Io_GalileoSSI-Voyager_Global_Mosaic_ClrMerge_1km.tif",
        "ganymede": "Ganymede_Voyager_GalileoSSI_Global_ClrMosaic_1435m.tif",
        "callisto": "Callisto_Voyager_GalileoSSI_global_mosaic_1km.tif",
        "triton": "Triton_Voyager2_ClrMosaic_GlobalFill_600m.tif"}


@pytest.fixture()
def doc():
    return json.loads(DOC.read_text(encoding="utf-8"))


def _row(doc, rid):
    return next(r for r in doc["rows"] if r["id"] == rid)


def _slot(doc, rid):
    return _row(doc, rid)["input_files"][0]


def _by(report):
    return {(x["id"], x["role"]): x["result"] for x in report}


def _actual_inputs(doc, usgs_host="asc"):
    """What a reviewer really has: the recorded file for Pallas/Hygiea and USGS, made-up hashes elsewhere.

    USGS files come from the URL they were really fetched from: the ASC direct URL ("asc") or the catalog link.
    """
    rows, n = {}, 0
    for r in doc["rows"]:
        if r["status"] != "CANDIDATE":
            continue
        for f in r["input_files"]:
            n += 1
            urls = T.approved_urls(f)
            if r["source"] == "USGS":
                url = ASC + f["expected_file"] if usgs_host == "asc" else urls[0]
            else:
                url = urls[0] if urls else "https://www.solarsystemscope.com/textures/x.jpg"
            rows.setdefault(r["id"], {})[f["role"]] = {
                "file": f["expected_file"] or f"{r['id']}_{f['role']}.jpg",
                "sha256": f["reference_sha256"] or f"{n:064x}",
                "bytes": f["reference_bytes"] or 1234 + n,
                "source_url": url, "retrieved": DAY}
    return {"schema": T.INPUT_SCHEMA, "rows": rows}


def _counts(report):
    return {k: sum(T.RESULTS[x["result"]] == k for x in report) for k in (T.PASS, T.UNVERIFIED, T.HOLD)}


# ------------------------------------------------------------------ positive: real acquisition URLs


@pytest.mark.parametrize("host", ["asc", "catalog"])
def test_actual_acquisition_urls_give_4_verified_15_unverified_0_hold(doc, host):
    """Windows audit: actual URLs gave 2/13/4 and catalog-only 6/13/0 on R2. R3 gives 4/15/0 for both.

    The four USGS files verify from either official URL; Pallas/Hygiea match their source.sha256 but no size is
    recorded, so they are UNVERIFIED instead of a pass; the 13 files with no reference stay UNVERIFIED.
    """
    report, verdict = T.compare(doc, _actual_inputs(doc, host))
    by = _by(report)
    assert verdict == T.UNVERIFIED
    assert _counts(report) == {T.PASS: 4, T.UNVERIFIED: 15, T.HOLD: 0}
    assert all(by[(f"usgs.{b}", "texture")] == "VERIFIED" for b in USGS)
    assert by[("damit.pallas", "shape")] == by[("damit.hygiea", "shape")] == "NO_REFERENCE_SIZE"
    assert sum(v == "NO_REFERENCE" for v in by.values()) == 13


@pytest.mark.parametrize("body", sorted(USGS))
def test_each_usgs_file_verifies_from_its_asc_direct_url(doc, body):
    inputs = _actual_inputs(doc)
    assert inputs["rows"][f"usgs.{body}"]["texture"]["source_url"] == ASC + USGS[body]
    report, _ = T.compare(doc, inputs)
    assert _by(report)[(f"usgs.{body}", "texture")] == "VERIFIED"


def test_triton_globalfill_alias_is_recorded_with_the_same_hash(doc):
    f = _slot(doc, "usgs.triton")
    alias = [u for u in f["approved_source_urls"] if u["kind"] == "OFFICIAL_ALIAS"]
    assert [u["url"] for u in alias] == [ASC + "Triton_Voyager2_ClrMosaic_GlobalFill_600m.tif"]
    down = f["reference_evidence"]["alias_downloads"]
    assert down == [dict(down[0], url=alias[0]["url"], sha256=f["reference_sha256"], bytes=299994887)]
    assert f["reference_sha256"] == "f20ed332e85df469725629b81d3a73ad026897fe561ec59d6245d249a09507db"
    assert sum(_slot(doc, f"usgs.{b}")["reference_bytes"] for b in USGS) == 810477841  # native audit total


@pytest.mark.parametrize("body, url", [
    ("triton", ASC + USGS["io"]),                                    # another product's ASC file
    ("triton", ASC + "Triton_Voyager2_ClrMosaic_600m.tif"),          # same product family, not this file
    ("io", ASC),                                                     # the bucket folder itself
    ("io", ASC.replace("us-west-2", "us-east-1") + USGS["io"]),     # another region / bucket host
    ("io", "https://planetarymaps.usgs.gov/mosaic/" + USGS["io"] + "?x=1"),
    ("ganymede", "https://planetarymaps.usgs.gov/mosaic/" + USGS["ganymede"].lower()),
])
def test_aliases_are_specific_to_the_source_file(doc, body, url):
    inputs = _actual_inputs(doc)
    inputs["rows"][f"usgs.{body}"]["texture"]["source_url"] = url
    report, verdict = T.compare(doc, inputs)
    assert verdict == T.HOLD and _by(report)[(f"usgs.{body}", "texture")] == "SOURCE_NOT_OFFICIAL"


# ------------------------------------------------------------------ 1. swapped DAMIT source URLs


def test_pallas_hygiea_source_urls_swapped_is_a_hold(doc):
    inputs = _actual_inputs(doc)
    inputs["rows"]["damit.pallas"]["shape"]["source_url"] = HYGIEA_URL
    inputs["rows"]["damit.hygiea"]["shape"]["source_url"] = PALLAS_URL
    report, verdict = T.compare(doc, inputs)
    by = _by(report)
    assert verdict == T.HOLD
    assert by[("damit.pallas", "shape")] == by[("damit.hygiea", "shape")] == "SOURCE_NOT_OFFICIAL"


def test_swap_is_a_hold_even_when_everything_else_would_pass(doc):
    """With sizes recorded (a synthetic copy) the same input passes; swapping the two URLs turns it into a HOLD."""
    d = copy.deepcopy(doc)
    for rid, size in (("damit.pallas", 111), ("damit.hygiea", 222)):
        f = _slot(d, rid)
        f["reference_bytes"] = size
        f["reference_evidence"] = {"kind": "OFFICIAL_DOWNLOAD", "url": T.approved_urls(f)[0], "retrieved": DAY,
                                   "bytes": size}
    anchors = AF.anchors_from(T, d)  # R4: sizes are synthetic, so the copy carries its own approved anchors
    assert T.check(d, anchors=anchors) == []
    inputs = _actual_inputs(d)
    report, _ = T.compare(d, inputs, anchors=anchors)
    assert _by(report)[("damit.pallas", "shape")] == "VERIFIED"
    inputs["rows"]["damit.pallas"]["shape"]["source_url"] = HYGIEA_URL
    report, verdict = T.compare(d, inputs, anchors=anchors)
    assert verdict == T.HOLD and _by(report)[("damit.pallas", "shape")] == "SOURCE_NOT_OFFICIAL"


def test_a_url_cannot_be_approved_for_two_files(doc):
    bad = copy.deepcopy(doc)
    _slot(bad, "damit.pallas")["approved_source_urls"].append(
        {"url": HYGIEA_URL, "kind": "OFFICIAL_ALIAS", "evidence": "x"})
    assert any("already approved for damit" in p for p in T.check(bad))


def test_damit_urls_are_exact_and_body_specific(doc):
    assert T.approved_urls(_slot(doc, "damit.pallas")) == [PALLAS_URL]
    assert T.approved_urls(_slot(doc, "damit.hygiea")) == [HYGIEA_URL]
    assert _slot(doc, "damit.pallas")["product_id"].startswith("DAMIT model 4395")
    assert _slot(doc, "damit.hygiea")["product_id"].startswith("DAMIT model 4392")
    for r in doc["rows"]:
        for f in r["input_files"]:
            assert f["body_id"] == r["body_id"] and "provenance_prefixes" not in f


# ------------------------------------------------------------------ 2. derived hash instead of source.sha256


DERIVED_PALLAS = "e061186df02c0c74f192cd36e5f326044add67c1b4dabe6447913c8cf9a31702"  # an output array hash


def test_the_derived_hash_really_is_in_the_manifest_but_not_its_source_field():
    man = json.loads((ROOT / "assets/maps/provinces/pallas/surface_runtime_manifest.json").read_text("utf-8"))
    text = json.dumps(man)
    assert DERIVED_PALLAS in text and man["source"]["sha256"] != DERIVED_PALLAS


def test_a_derived_manifest_hash_is_not_a_reference(doc):
    bad = copy.deepcopy(doc)
    _slot(bad, "damit.pallas")["reference_sha256"] = DERIVED_PALLAS
    assert any("field source.sha256 is not the reference hash" in p for p in T.check(bad))


@pytest.mark.parametrize("key, value", [
    ("sha256_path", "array_sha256"), ("sha256_path", "sha256"), ("sha256_path", None),
    ("url_path", "source.references"), ("body_path", "source.file"),
])
def test_repo_record_fields_are_fixed(doc, key, value):
    bad = copy.deepcopy(doc)
    _slot(bad, "damit.pallas")["reference_evidence"][key] = value
    assert any(f"{key} must be exactly" in p for p in T.check(bad))


def test_another_bodys_record_is_not_a_reference(doc):
    bad = copy.deepcopy(doc)
    f, h = _slot(bad, "damit.pallas"), _slot(bad, "damit.hygiea")
    f["reference_sha256"] = h["reference_sha256"]
    f["reference_evidence"]["file"] = h["reference_evidence"]["file"]
    problems = T.check(bad)
    assert any("body_id is not this file's body" in p for p in problems)
    assert any("source.url is not an approved source URL" in p for p in problems)


def test_a_derived_hash_given_as_input_is_a_hold(doc):
    inputs = _actual_inputs(doc)
    inputs["rows"]["damit.pallas"]["shape"]["sha256"] = DERIVED_PALLAS
    report, verdict = T.compare(doc, inputs)
    assert verdict == T.HOLD and _by(report)[("damit.pallas", "shape")] == "DIFFERS_FROM_REFERENCE"


# ------------------------------------------------------------------ 3. size and date


@pytest.mark.parametrize("size", [1, 10**9])
def test_pallas_size_with_nothing_recorded_is_unverified_not_verified(doc, size):
    inputs = _actual_inputs(doc)
    inputs["rows"]["damit.pallas"]["shape"]["bytes"] = size
    report, verdict = T.compare(doc, inputs)
    assert verdict == T.UNVERIFIED and _by(report)[("damit.pallas", "shape")] == "NO_REFERENCE_SIZE"


def test_a_recorded_size_is_compared(doc):
    inputs = _actual_inputs(doc)
    inputs["rows"]["usgs.callisto"]["texture"]["bytes"] = 1
    report, verdict = T.compare(doc, inputs)
    assert verdict == T.HOLD and _by(report)[("usgs.callisto", "texture")] == "SIZE_MISMATCH"


@pytest.mark.parametrize("when", ["2026-02-30", "2026-13-01", "2026-00-10", "0000-00-00", "2026-12-32",
                                  "2026-1-5", "2026-12-22T00:00", " 2026-12-22", "20261222"])
def test_non_calendar_dates_are_a_hold(doc, when):
    inputs = _actual_inputs(doc)
    inputs["rows"]["damit.pallas"]["shape"]["retrieved"] = when
    report, verdict = T.compare(doc, inputs)
    assert verdict == T.HOLD and _by(report)[("damit.pallas", "shape")] == "BAD_PROVENANCE"


@pytest.mark.parametrize("when, ok", [("2024-02-29", True), ("2026-12-22", True), ("2025-02-29", False),
                                      ("2026-04-31", False), (20261222, False), (None, False)])
def test_valid_date(when, ok):
    assert T.valid_date(when) is ok


def test_record_dates_must_be_calendar_dates(doc):
    bad = copy.deepcopy(doc)
    _slot(bad, "usgs.io")["reference_evidence"]["retrieved"] = "2026-02-30"
    assert any("valid retrieved date" in p for p in T.check(bad))
    bad = copy.deepcopy(doc)
    _slot(bad, "usgs.io")["reference_evidence"]["alias_downloads"][0]["retrieved"] = "2026-13-01"
    assert any("no same-hash, same-size download" in p for p in T.check(bad))


# ------------------------------------------------------------------ 4. aliases need evidence; inputs cannot approve


@pytest.mark.parametrize("mutate, needle", [
    (lambda f: f["reference_evidence"].update(alias_downloads=[]), "no same-hash, same-size download"),
    (lambda f: f["reference_evidence"]["alias_downloads"][0].update(sha256="0" * 64), "no same-hash"),
    (lambda f: f["reference_evidence"]["alias_downloads"][0].update(bytes=1), "no same-hash"),
    (lambda f: f["approved_source_urls"][1].update(evidence=""), "without evidence"),
    (lambda f: f["approved_source_urls"][1].update(kind="MIRROR"), "kind 'MIRROR'"),
    (lambda f: f["approved_source_urls"][0].update(kind="OFFICIAL_ALIAS", evidence="x"), "exactly one PRIMARY"),
    (lambda f: f["approved_source_urls"].append({"url": "https://planetarymaps.usgs.gov/mosaic/", "kind": "PRIMARY"}),
     "exactly one PRIMARY"),
    (lambda f: f["approved_source_urls"][1].update(url="https://planetarymaps.usgs.gov/"), "exact https URL"),
    (lambda f: f["approved_source_urls"][1].update(url="http://planetarymaps.usgs.gov/mosaic/x.tif"),
     "exact https URL"),
    (lambda f: f.update(body_id="io"), "not the row's body"),
    (lambda f: f.update(product_id=""), "without product_id"),
])
def test_check_catches_unvetted_aliases_and_identity(doc, mutate, needle):
    bad = copy.deepcopy(doc)
    mutate(_slot(bad, "usgs.triton"))
    problems = T.check(bad)
    assert problems and any(needle in p for p in problems), problems


def test_an_alias_without_a_reference_is_refused(doc):
    bad = copy.deepcopy(doc)
    _slot(bad, "sss.moon")["approved_source_urls"] = [
        {"url": "https://www.solarsystemscope.com/textures/download/8k_moon.jpg", "kind": "PRIMARY"},
        {"url": "https://example.org/8k_moon.jpg", "kind": "OFFICIAL_ALIAS", "evidence": "x"}]
    assert any("official alias without a reference hash" in p for p in T.check(bad))


@pytest.mark.parametrize("extra", [{"reference_sha256": "0" * 64}, {"reference_bytes": 1}, {"approved": True},
                                   {"approved_source_url": "https://example.org"}])
def test_an_input_cannot_bring_its_own_record(doc, extra):
    """No fake approval of a missing record: Psyche has no reference; an input cannot supply one."""
    inputs = _actual_inputs(doc)
    inputs["rows"]["damit.psyche"]["shape"].update(extra)
    report, verdict = T.compare(doc, inputs)
    assert verdict == T.HOLD and _by(report)[("damit.psyche", "shape")] == "BAD_ENTRY"


def test_files_with_no_reference_or_no_approved_url_never_verify(doc):
    inputs = _actual_inputs(doc)
    report, _ = T.compare(doc, inputs)
    for x in report:
        if x["id"].startswith("sss.") or x["id"] == "damit.psyche":
            assert x["result"] == "NO_REFERENCE"
            assert any("no exact source URL is approved" in w for w in x["reasons"])


def test_previous_record_content_and_holds_are_preserved(doc):
    assert {r["body_id"] for r in doc["rows"] if r["status"] == "HOLD"} == {
        "haumea", "makemake", "eris", "bennu", "ryugu", "pluto", "charon"}
    assert {h["body_id"] for h in doc["held_outside_record"]} == {"miranda", "ariel", "umbriel", "titania", "oberon"}
    for b in USGS:
        r = _row(doc, f"usgs.{b}")
        assert any(e["kind"] == "OFFICIAL_PAGE" and "public domain" in e["quote"].lower() for e in r["evidence"])
    assert all(r["approval"] == "NOT_APPROVED" for r in doc["rows"])
    assert T.check(doc) == []
