"""R4: an edited record plus a matching input must not pass. Anchors in the tool's code fix body, issuer and roles.

Windows negative controls on R3 dfc5e47 (reproduced here): changing Triton's role, or swapping the Io and Triton file
evidence wholesale, in BOTH the editable record and the input, gave PASS for all 19 files of a synthetic copy, and on the
real record the Io row verified with the Triton file.

Research record only: nothing here approves, activates or downloads an asset.
"""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

import asset_credit_anchor_fixtures as AF

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "m5d_asset_credits_r1_candidates.json"
_spec = importlib.util.spec_from_file_location("asset_credit_candidates_check_r4",
                                               ROOT / "tools" / "asset_credit_candidates_check.py")
T = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T)
# The R3 checker exactly as committed in dfc5e47 (tools/asset_credit_candidates_check.py), kept only to show the old
# false pass; CI checks out without history, so it cannot be read from git there.
R3_FILE = ROOT / "tests" / "asset_credit_check_r3_dfc5e47.py"
R3_SHA256 = "47ed795a04d286109a05ae75c7232b4bab0f8b9ed1d16a86314a318dcc317f76"
_spec3 = importlib.util.spec_from_file_location("asset_credit_check_r3_dfc5e47", R3_FILE)
R3 = importlib.util.module_from_spec(_spec3)
_spec3.loader.exec_module(R3)

DAY = "2026-12-22"
ASC = "https://asc-pds-services.s3.us-west-2.amazonaws.com/mosaic/"
KNOWN = {"damit.pallas", "damit.hygiea", "usgs.io", "usgs.ganymede", "usgs.callisto", "usgs.triton"}


@pytest.fixture()
def doc():
    return json.loads(DOC.read_text(encoding="utf-8"))


def _row(doc, rid):
    return next(r for r in doc["rows"] if r["id"] == rid)


def _by(report):
    return {(x["id"], x["role"]): x["result"] for x in report}


def _counts(report):
    return {k: sum(T.RESULTS[x["result"]] == k for x in report) for k in (T.PASS, T.UNVERIFIED, T.HOLD)}


def _inputs(d, asc=True):
    """Inputs written from the record as it stands (so they follow any edit made to it)."""
    rows, n = {}, 0
    for r in d["rows"]:
        if r["status"] != "CANDIDATE":
            continue
        for f in r["input_files"]:
            n += 1
            urls = T.approved_urls(f)
            url = ASC + f["expected_file"] if (r["source"] == "USGS" and asc and f["expected_file"]) else \
                (urls[0] if urls else "https://www.solarsystemscope.com/textures/x.jpg")
            rows.setdefault(r["id"], {})[f["role"]] = {
                "file": f["expected_file"] or f"{r['id']}_{f['role']}.jpg",
                "sha256": f["reference_sha256"] or f"{n:064x}", "bytes": f["reference_bytes"] or 1234 + n,
                "source_url": url, "retrieved": DAY}
    return {"schema": T.INPUT_SCHEMA, "rows": rows}


def _full(doc):
    """Synthetic copy in which every one of the 19 files has a reference (as in the Windows controls)."""
    d = copy.deepcopy(doc)
    for n, r in enumerate(r for r in d["rows"] if r["status"] == "CANDIDATE"):
        for f in r["input_files"]:
            n += 100
            if f["reference_sha256"] is None:
                host = "https://damit.cuni.cz/projects/damit/" if r["source"] == "DAMIT" else \
                    "https://www.solarsystemscope.com/textures/"
                url = host + f"{r['id']}_{f['role']}.jpg"
                f["approved_source_urls"] = [{"url": url, "kind": "PRIMARY"}]
                f["reference_sha256"] = f"{0xB000 + n:064x}"
                f["reference_bytes"] = 10_000 + n
                f["reference_evidence"] = {"kind": "OFFICIAL_DOWNLOAD", "url": url, "retrieved": DAY,
                                           "bytes": 10_000 + n}
            elif f["reference_bytes"] is None:
                f["reference_bytes"] = 20_000 + n
                f["reference_evidence"] = {"kind": "OFFICIAL_DOWNLOAD", "url": T.approved_urls(f)[0],
                                           "retrieved": DAY, "bytes": 20_000 + n}
    return d


def _role_change(d):
    _row(d, "usgs.triton")["input_files"][0]["role"] = "shape"


def _swap_io_triton(d):
    io, tr = _row(d, "usgs.io"), _row(d, "usgs.triton")
    io["input_files"], tr["input_files"] = tr["input_files"], io["input_files"]
    io["input_files"][0]["body_id"], tr["input_files"][0]["body_id"] = "io", "triton"
    io["evidence"], tr["evidence"] = tr["evidence"], io["evidence"]  # page evidence travels with the file


TAMPER = {"triton_role": _role_change, "io_triton_swap": _swap_io_triton}


# ------------------------------------------------------------------ the reported false pass, and the R4 rejection


def test_the_kept_r3_checker_is_the_committed_r3_file():
    assert hashlib.sha256(R3_FILE.read_bytes()).hexdigest() == R3_SHA256


@pytest.mark.parametrize("name", sorted(TAMPER))
def test_r3_false_pass_on_the_synthetic_19(doc, name):
    """The Windows controls on the R3 checker: record + input edited together -> PASS for all 19 files, no problem."""
    d = _full(doc)
    TAMPER[name](d)
    assert R3.check(d) == []
    report, verdict = R3.compare(d, _inputs(d))
    assert verdict == R3.PASS and sum(x["result"] == "VERIFIED" for x in report) == 19


def test_r3_false_pass_on_the_real_record_io_verified_with_the_triton_file(doc):
    d = copy.deepcopy(doc)
    _swap_io_triton(d)
    inputs = _inputs(d)
    report, _ = R3.compare(d, inputs)
    assert R3.check(d) == []
    assert inputs["rows"]["usgs.io"]["texture"]["file"].startswith("Triton_")
    assert _by(report)[("usgs.io", "texture")] == "VERIFIED"


@pytest.mark.parametrize("name", sorted(TAMPER))
def test_r4_rejects_the_same_edit_against_anchors_fixed_before_it(doc, name):
    d = _full(doc)
    fixed = AF.anchors_from(T, d)  # approved before any edit
    report, verdict = T.compare(d, _inputs(d), anchors=fixed)
    assert verdict == T.PASS and _counts(report)[T.PASS] == 19  # the valid 19 still pass
    TAMPER[name](d)
    report, verdict = T.compare(d, _inputs(d), anchors=fixed)
    assert verdict == T.HOLD
    assert _by(report)[("(record)", None)] == "RECORD_PROBLEM"
    assert _by(report)[("usgs.triton", "texture")] != "VERIFIED"


def test_triton_role_change_in_record_and_input_against_real_anchors(doc):
    d = copy.deepcopy(doc)
    _role_change(d)
    report, verdict = T.compare(d, _inputs(d))
    by = _by(report)
    problems = T.check(d)
    assert verdict == T.HOLD
    assert any("file roles ['shape'] are not the anchored ['texture']" in p for p in problems)
    assert any("role 'shape' is not a USGS file role" in p for p in problems)
    assert by[("usgs.triton", "texture")] == "MISSING_INPUT" and by[("usgs.triton", "shape")] == "UNKNOWN_ROLE"


def test_io_triton_swap_in_record_and_input_against_real_anchors(doc):
    """R3 on the real record: Io VERIFIED with the Triton file. R4: HOLD, neither file verifies for the wrong body."""
    d = copy.deepcopy(doc)
    _swap_io_triton(d)
    inputs = _inputs(d)
    assert inputs["rows"]["usgs.io"]["texture"]["file"] == "Triton_Voyager2_ClrMosaic_GlobalFill_600m.tif"
    report, verdict = T.compare(d, inputs)
    by = _by(report)
    assert verdict == T.HOLD
    assert by[("usgs.io", "texture")] == by[("usgs.triton", "texture")] == "DIFFERS_FROM_REFERENCE"
    problems = T.check(d)
    for key in ("expected_file", "approved_source_urls", "reference_sha256", "reference_bytes"):
        assert any(f"usgs.io/texture: {key} is not the anchored value for io texture" in p for p in problems)
    assert any("usgs.io: no OFFICIAL_PAGE evidence from the anchored product page" in p for p in problems)


@pytest.mark.parametrize("where", ["record", "input"])
def test_a_one_sided_swap_is_a_hold_too(doc, where):
    d = copy.deepcopy(doc)
    inputs = _inputs(d)
    if where == "record":
        _swap_io_triton(d)
    else:
        r = inputs["rows"]
        r["usgs.io"], r["usgs.triton"] = r["usgs.triton"], r["usgs.io"]
    report, verdict = T.compare(d, inputs)
    assert verdict == T.HOLD
    if where == "record":  # the input is the genuine Io file: it matches its anchor, but the record is refused
        assert _by(report)[("(record)", None)] == "RECORD_PROBLEM"
        assert _by(report)[("usgs.io", "texture")] == "VERIFIED"
    else:
        assert _by(report)[("usgs.io", "texture")] == "DIFFERS_FROM_REFERENCE"


@pytest.mark.parametrize("edit", [
    lambda f: f.update(reference_sha256="1" * 64),
    lambda f: f.update(reference_bytes=f["reference_bytes"] + 1),
    lambda f: f.update(expected_file="Triton_small.tif"),
    lambda f: f["approved_source_urls"].append({"url": ASC + "copy/Triton.tif", "kind": "OFFICIAL_ALIAS",
                                                "evidence": "x"}),
])
def test_editing_trusted_values_in_record_and_input_together_is_a_hold(doc, edit):
    d = copy.deepcopy(doc)
    f = _row(d, "usgs.triton")["input_files"][0]
    edit(f)
    ev = f["reference_evidence"]
    ev["bytes"] = f["reference_bytes"]
    for a in ev["alias_downloads"]:
        a.update(sha256=f["reference_sha256"], bytes=f["reference_bytes"])
    if len(f["approved_source_urls"]) > 2:
        ev["alias_downloads"].append({"url": f["approved_source_urls"][2]["url"], "sha256": f["reference_sha256"],
                                      "bytes": f["reference_bytes"], "retrieved": DAY})
    inputs = _inputs(d)
    inputs["rows"]["usgs.triton"]["texture"]["source_url"] = T.approved_urls(f)[-1]  # the edited URL, if any
    report, verdict = T.compare(d, inputs)
    assert verdict == T.HOLD and _by(report)[("usgs.triton", "texture")] != "VERIFIED"
    assert any("not the anchored value for triton texture" in p for p in T.check(d))


# ------------------------------------------------------------------ the valid set is unchanged


@pytest.mark.parametrize("asc", [True, False])
def test_real_record_and_real_inputs_unchanged_4_15_0(doc, asc):
    report, verdict = T.compare(doc, _inputs(doc, asc))
    by = _by(report)
    assert T.check(doc) == []
    assert verdict == T.UNVERIFIED and _counts(report) == {T.PASS: 4, T.UNVERIFIED: 15, T.HOLD: 0}
    assert all(by[(f"usgs.{b}", "texture")] == "VERIFIED" for b in ("io", "ganymede", "callisto", "triton"))
    assert by[("damit.pallas", "shape")] == by[("damit.hygiea", "shape")] == "NO_REFERENCE_SIZE"
    assert len(report) == 19


def test_anchors_match_the_record_and_keep_the_sanctioned_aliases(doc):
    known = {rid for rid, a in T.ANCHORS.items() if any(fa is not None for fa in a.roles.values())}
    assert known == KNOWN
    for rid in KNOWN:
        f = _row(doc, rid)["input_files"][0]
        fa = next(iter(T.ANCHORS[rid].roles.values()))
        assert (fa.file, fa.urls, fa.sha256, fa.bytes) == (
            f["expected_file"], tuple(T.approved_urls(f)), f["reference_sha256"], f["reference_bytes"])
        if rid.startswith("usgs."):
            assert fa.urls == ("https://planetarymaps.usgs.gov/mosaic/" + fa.file, ASC + fa.file)
    assert sum(next(iter(T.ANCHORS[r].roles.values())).bytes for r in KNOWN if r.startswith("usgs.")) == 810477841


def test_anchors_cover_every_candidate_with_fixed_body_issuer_and_roles(doc):
    cands = {r["id"]: r for r in doc["rows"] if r["status"] == "CANDIDATE"}
    assert set(T.ANCHORS) == set(cands)
    for rid, a in T.ANCHORS.items():
        assert (a.body, a.source) == (cands[rid]["body_id"], cands[rid]["source"])
        assert sorted(a.roles) == sorted(f["role"] for f in cands[rid]["input_files"])
    assert sorted(T.ANCHORS["sss.earth"].roles) == ["clouds", "day"]
    assert sorted(T.ANCHORS["sss.venus"].roles) == ["atmosphere", "surface"]


def test_no_provenance_is_invented_for_unknown_sources():
    for rid, a in T.ANCHORS.items():
        if rid not in KNOWN:
            assert all(fa is None for fa in a.roles.values()), rid


def test_anchors_cannot_be_changed_at_run_time():
    with pytest.raises(TypeError):
        T.ANCHORS["usgs.io"] = None
    with pytest.raises(TypeError):
        T.ANCHORS["usgs.io"].roles["texture"] = None
    with pytest.raises(AttributeError):
        T.ANCHORS["usgs.io"].roles["texture"].sha256 = "0" * 64


# ------------------------------------------------------------------ issuer and role of the file evidence


@pytest.mark.parametrize("rid, edit, needle", [
    ("usgs.triton", lambda f: f["approved_source_urls"].append(
        {"url": "https://damit.cuni.cz/projects/damit/x.tif", "kind": "OFFICIAL_ALIAS", "evidence": "x"}),
     "is not issued by USGS"),
    ("usgs.io", lambda f: f["reference_evidence"].update(url="https://example.org/io.tif"), "is not issued by USGS"),
    ("sss.moon", lambda f: f.update(approved_source_urls=[{"url": "https://example.org/moon.jpg", "kind": "PRIMARY"}]),
     "is not issued by SSS"),
    ("damit.psyche", lambda f: f.update(approved_source_urls=[
        {"url": "https://planetarymaps.usgs.gov/mosaic/psyche.tif", "kind": "PRIMARY"}]), "is not issued by DAMIT"),
    ("damit.pallas", lambda f: f.update(role="texture"), "role 'texture' is not a DAMIT file role"),
    ("sss.mars", lambda f: f.update(role="shape"), "role 'shape' is not a SSS file role"),
    ("usgs.callisto", lambda f: f.update(body_id="ganymede"), "file body 'ganymede' is not the anchored 'callisto'"),
])
def test_file_evidence_must_come_from_the_right_issuer_and_role(doc, rid, edit, needle):
    d = copy.deepcopy(doc)
    edit(_row(d, rid)["input_files"][0])
    problems = T.check(d)
    assert any(needle in p for p in problems), problems


@pytest.mark.parametrize("rid, field, value", [
    ("usgs.io", "body_id", "triton"), ("usgs.io", "source", "DAMIT"), ("damit.pallas", "body_id", "hygiea"),
])
def test_a_row_cannot_change_its_body_or_issuer(doc, rid, field, value):
    d = copy.deepcopy(doc)
    _row(d, rid)[field] = value
    assert any("is not the anchored" in p for p in T.check(d))


def test_a_new_candidate_row_has_no_anchor(doc):
    d = copy.deepcopy(doc)
    nh = _row(d, "nh.pluto")
    nh.update(status="CANDIDATE", hold_reason=None)
    assert any("nh.pluto: candidate row has no anchor in the tool" in p for p in T.check(d))


def test_a_record_reference_for_an_unanchored_file_is_not_verified(doc):
    """A made-up Moon reference in the record plus a matching input: no anchor, so never VERIFIED."""
    d = copy.deepcopy(doc)
    f = _row(d, "sss.moon")["input_files"][0]
    url = "https://www.solarsystemscope.com/textures/download/8k_moon.jpg"
    f.update(approved_source_urls=[{"url": url, "kind": "PRIMARY"}], reference_sha256="c" * 64,
             reference_bytes=999, expected_file="8k_moon.jpg",
             reference_evidence={"kind": "OFFICIAL_DOWNLOAD", "url": url, "retrieved": DAY, "bytes": 999})
    assert T.check(d) == []  # a well-formed record is allowed to name a candidate reference...
    inputs = _inputs(d)
    report, verdict = T.compare(d, inputs)
    x = next(x for x in report if x["id"] == "sss.moon")
    assert verdict == T.UNVERIFIED and x["result"] == "NO_REFERENCE"  # ...but compare never verifies it
    assert any("no anchor in the tool" in w for w in x["reasons"])
