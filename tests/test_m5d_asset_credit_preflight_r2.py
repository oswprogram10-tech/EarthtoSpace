"""R2: the credit preflight fails closed (fake hashes, missing or extra inputs never PASS) and keeps a per-file matrix.

Research record only: nothing here approves, activates or downloads an asset. Hashes in the synthetic PASS case are
made up inside the test and live only in a copy of the record.
"""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

import asset_credit_anchor_fixtures as AF

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "m5d_asset_credits_r1_candidates.json"
_spec = importlib.util.spec_from_file_location("asset_credit_candidates_check_r2",
                                               ROOT / "tools" / "asset_credit_candidates_check.py")
T = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(T)

DAY = "2026-12-22"


@pytest.fixture()
def doc():
    return json.loads(DOC.read_text(encoding="utf-8"))


def _row(doc, rid):
    return next(r for r in doc["rows"] if r["id"] == rid)


def _slots(doc):
    for r in doc["rows"]:
        if r["status"] == "CANDIDATE":
            for f in r["input_files"]:
                yield r, f


def _url(f):
    urls = T.approved_urls(f)  # R3: exact approved URLs replace the R2 prefixes
    return urls[0] if urls else "https://www.solarsystemscope.com/textures/file.jpg"


def _inputs_for(doc, *, fake_for_missing=True):
    """Inputs that copy every recorded reference exactly; slots with no reference get a fake well-formed hash."""
    rows, n = {}, 0
    for r, f in _slots(doc):
        n += 1
        rows.setdefault(r["id"], {})[f["role"]] = {
            "file": f["expected_file"] or f"{r['id']}_{f['role']}.jpg",
            "sha256": f["reference_sha256"] or (f"{n:064x}" if fake_for_missing else None),
            "bytes": f["reference_bytes"] or 4096 + n,
            "source_url": _url(f),
            "retrieved": DAY,
        }
    return {"schema": T.INPUT_SCHEMA, "rows": rows}


@pytest.fixture()
def full(doc, monkeypatch):
    """A copy of the record in which every file has an OFFICIAL_DOWNLOAD reference, and the inputs that match it."""
    d = copy.deepcopy(doc)
    for n, (r, f) in enumerate(_slots(d), start=1):
        if f["reference_sha256"] is None:
            host = "https://damit.cuni.cz/projects/damit/" if r["source"] == "DAMIT" else \
                "https://www.solarsystemscope.com/textures/"
            url = host + f"{r['id']}_{f['role']}.jpg"
            f["approved_source_urls"] = [{"url": url, "kind": "PRIMARY"}]
            f["reference_sha256"] = f"{0xA000 + n:064x}"
            f["reference_bytes"] = 10_000 + n
            f["reference_evidence"] = {"kind": "OFFICIAL_DOWNLOAD", "url": url, "retrieved": DAY,
                                       "bytes": 10_000 + n}
        elif f["reference_bytes"] is None:  # R3: Pallas/Hygiea record no size; the synthetic copy gives one
            f["reference_bytes"] = 20_000 + n
            f["reference_evidence"] = {"kind": "OFFICIAL_DOWNLOAD", "url": T.approved_urls(f)[0],
                                       "retrieved": DAY, "bytes": 20_000 + n}
    # R4: compare judges against anchors, not the editable record. The synthetic copy gets anchors fixed from itself,
    # before any change a test makes; the real anchors only know six files.
    monkeypatch.setattr(T, "ANCHORS", AF.anchors_from(T, d))
    assert T.check(d) == []
    return d, _inputs_for(d)


def _by(report):
    return {(x["id"], x["role"]): x["result"] for x in report}


# ------------------------------------------------------------------ the reported defect


def test_r1_defect_fake_hashes_with_two_matches_is_not_a_pass(doc):
    """R1: 15 rows with no repo record + 2 matching rows gave PASS. Now every fake one is UNVERIFIED."""
    inputs = _inputs_for(doc)
    report, verdict = T.compare(doc, inputs)
    by = _by(report)
    assert verdict == T.UNVERIFIED
    # R3: the repository records no size for Pallas/Hygiea, so their size stays UNVERIFIED (was VERIFIED in R2)
    assert by[("damit.pallas", "shape")] == "NO_REFERENCE_SIZE" and by[("damit.hygiea", "shape")] == "NO_REFERENCE_SIZE"
    assert all(by[(f"usgs.{b}", "texture")] == "VERIFIED" for b in ("io", "ganymede", "callisto", "triton"))
    no_ref = [k for k, v in by.items() if v == "NO_REFERENCE"]
    assert len(no_ref) == 13  # 10 SSS rows = 12 files, plus Psyche
    assert {k[0] for k in no_ref} == {f"sss.{b}" for b in ("sun", "mercury", "venus", "earth", "moon", "mars",
                                                            "jupiter", "saturn", "uranus", "neptune")} | {
        "damit.psyche"}
    assert len(report) == 19  # one line per required file, nothing hidden


def test_r1_defect_exit_code_is_not_zero(doc, tmp_path, capsys):
    p = tmp_path / "inputs.json"
    p.write_text(json.dumps(_inputs_for(doc)), encoding="utf-8")
    assert T.main(["compare", "--inputs", str(p)]) == 3
    out = capsys.readouterr().out
    assert "verdict UNVERIFIED" in out and "not a pass" in out and "not a rights approval" in out


def test_the_flat_r1_input_form_is_refused(doc):
    pallas = _row(doc, "damit.pallas")["input_files"][0]["reference_sha256"]
    flat = {"damit.pallas": {"file": "shape.txt", "sha256": pallas}}
    report, verdict = T.compare(doc, flat)
    assert verdict == T.HOLD
    assert _by(report)[("(input)", None)] == "BAD_INPUT_FORMAT"


# ------------------------------------------------------------------ PASS is reachable, then every change fails


def test_pass_only_when_every_file_matches_a_recorded_reference(full, tmp_path, capsys):
    d, inputs = full
    report, verdict = T.compare(d, inputs)
    assert verdict == T.PASS
    assert len(report) == 19 and all(x["result"] == "VERIFIED" for x in report)


def _set(path, value):
    def f(inp):
        node = inp["rows"]
        for k in path[:-1]:
            node = node[k]
        if value is _DEL:
            del node[path[-1]]
        else:
            node[path[-1]] = value(node[path[-1]]) if callable(value) else value
    return f


_DEL = object()


@pytest.mark.parametrize("mutate, where, result, verdict", [
    # missing inputs: UNVERIFIED, never PASS
    (_set(("sss.earth", "clouds"), _DEL), ("sss.earth", "clouds"), "MISSING_INPUT", T.UNVERIFIED),
    (_set(("sss.venus", "atmosphere"), _DEL), ("sss.venus", "atmosphere"), "MISSING_INPUT", T.UNVERIFIED),
    (_set(("usgs.triton",), _DEL), ("usgs.triton", "texture"), "MISSING_INPUT", T.UNVERIFIED),
    (_set(("usgs.io", "texture", "retrieved"), _DEL), ("usgs.io", "texture"), "MISSING_PROVENANCE", T.UNVERIFIED),
    (_set(("usgs.io", "texture", "source_url"), _DEL), ("usgs.io", "texture"), "MISSING_PROVENANCE",
     T.UNVERIFIED),
    (_set(("sss.sun", "texture", "bytes"), _DEL), ("sss.sun", "texture"), "MISSING_PROVENANCE", T.UNVERIFIED),
    (_set(("sss.sun", "texture", "file"), ""), ("sss.sun", "texture"), "MISSING_PROVENANCE", T.UNVERIFIED),
    # multiple or misplaced inputs: HOLD
    (_set(("sss.earth", "clouds"), lambda e: [e, dict(e)]), ("sss.earth", "clouds"), "MULTIPLE_FILES_FOR_ROLE",
     T.HOLD),
    (_set(("sss.earth", "night"), None), ("sss.earth", "night"), "UNKNOWN_ROLE", T.HOLD),
    (_set(("sss.earth", "night"), {"file": "n.jpg", "sha256": "e" * 64}), ("sss.earth", "night"), "UNKNOWN_ROLE",
     T.HOLD),
    (_set(("sss.pluto",), {"texture": {}}), ("sss.pluto", None), "UNKNOWN_ROW", T.HOLD),
    (_set(("nh.pluto",), {"map": {"file": "p.jpg", "sha256": "f" * 64}}), ("nh.pluto", None), "HOLD_ROW_INPUT",
     T.HOLD),
    (_set(("sss.moon",), "moon.jpg"), ("sss.moon", None), "BAD_ENTRY", T.HOLD),
    (_set(("sss.moon", "texture"), "moon.jpg"), ("sss.moon", "texture"), "BAD_ENTRY", T.HOLD),
    # contradicting inputs: HOLD
    (_set(("usgs.io", "texture", "sha256"), "0" * 64), ("usgs.io", "texture"), "DIFFERS_FROM_REFERENCE", T.HOLD),
    (_set(("damit.pallas", "shape", "sha256"), str.upper), ("damit.pallas", "shape"), "BAD_HASH", T.HOLD),
    (_set(("damit.pallas", "shape", "sha256"), "abc"), ("damit.pallas", "shape"), "BAD_HASH", T.HOLD),
    (_set(("damit.pallas", "shape", "sha256"), None), ("damit.pallas", "shape"), "BAD_HASH", T.HOLD),
    (_set(("usgs.callisto", "texture", "bytes"), lambda b: b + 1), ("usgs.callisto", "texture"), "SIZE_MISMATCH",
     T.HOLD),
    (_set(("usgs.callisto", "texture", "bytes"), True), ("usgs.callisto", "texture"), "BAD_PROVENANCE", T.HOLD),
    (_set(("usgs.ganymede", "texture", "file"), "Ganymede_small.jpg"), ("usgs.ganymede", "texture"),
     "NAME_MISMATCH", T.HOLD),
    (_set(("usgs.triton", "texture", "source_url"), "https://example.org/Triton.tif"), ("usgs.triton", "texture"),
     "SOURCE_NOT_OFFICIAL", T.HOLD),
    (_set(("sss.mars", "texture", "source_url"), "https://www.solarsystemscope.com.example.net/textures/m.jpg"),
     ("sss.mars", "texture"), "SOURCE_NOT_OFFICIAL", T.HOLD),
    (_set(("sss.mars", "texture", "source_url"), "http://www.solarsystemscope.com/textures/m.jpg"),
     ("sss.mars", "texture"), "SOURCE_NOT_OFFICIAL", T.HOLD),
    (_set(("sss.mars", "texture", "retrieved"), "22/12/2026"), ("sss.mars", "texture"), "BAD_PROVENANCE", T.HOLD),
])
def test_each_single_change_from_pass_fails_closed(full, mutate, where, result, verdict):
    d, inputs = full
    bad = copy.deepcopy(inputs)
    mutate(bad)
    report, got = T.compare(d, bad)
    assert got == verdict, report
    assert _by(report)[where] == result, report
    assert sum(x["result"] != "VERIFIED" for x in report) >= 1


def test_earth_day_and_clouds_cannot_be_swapped(full):
    d, inputs = full
    bad = copy.deepcopy(inputs)
    e = bad["rows"]["sss.earth"]
    e["day"]["sha256"], e["clouds"]["sha256"] = e["clouds"]["sha256"], e["day"]["sha256"]
    report, verdict = T.compare(d, bad)
    by = _by(report)
    assert verdict == T.HOLD
    assert by[("sss.earth", "day")] == by[("sss.earth", "clouds")] == "DIFFERS_FROM_REFERENCE"


def test_one_file_given_for_two_roles_is_a_hold(full):
    """Venus atmosphere 'filled' with the surface file: the hash is reused, so both lines are HOLD."""
    d, inputs = full
    bad = copy.deepcopy(inputs)
    v = bad["rows"]["sss.venus"]
    v["atmosphere"] = dict(v["surface"])
    report, verdict = T.compare(d, bad)
    by = _by(report)
    assert verdict == T.HOLD
    assert by[("sss.venus", "surface")] == "DUPLICATE_HASH"
    assert by[("sss.venus", "atmosphere")] == "DIFFERS_FROM_REFERENCE"
    assert any("same sha256" in w for x in report if x["id"] == "sss.venus" for w in x["reasons"])


def test_no_reference_is_never_a_pass_even_with_full_provenance(full):
    d, inputs = full
    d2 = copy.deepcopy(d)
    f = _row(d2, "sss.saturn")["input_files"][0]
    f["reference_sha256"] = f["reference_bytes"] = f["reference_evidence"] = None
    f["approved_source_urls"] = []
    T.ANCHORS = AF.anchors_from(T, d2)  # R4: Saturn's source is unknown again, so it has no anchor (monkeypatched)
    report, verdict = T.compare(d2, inputs)
    assert verdict == T.UNVERIFIED
    assert _by(report)[("sss.saturn", "texture")] == "NO_REFERENCE"


def test_empty_inputs_are_unverified_not_pass(doc):
    report, verdict = T.compare(doc, {"schema": T.INPUT_SCHEMA, "rows": {}})
    assert verdict == T.UNVERIFIED
    assert all(x["result"] == "MISSING_INPUT" for x in report) and len(report) == 19


def test_a_broken_record_is_a_hold_whatever_the_inputs(full):
    d, inputs = full
    d2 = copy.deepcopy(d)
    _row(d2, "sss.sun")["approval"] = "APPROVED"
    report, verdict = T.compare(d2, inputs)
    assert verdict == T.HOLD and _by(report)[("(record)", None)] == "RECORD_PROBLEM"


def test_duplicate_keys_in_the_input_file_are_a_hold(doc, tmp_path, capsys):
    p = tmp_path / "inputs.json"
    p.write_text('{"schema": "%s", "rows": {"usgs.io": {}, "usgs.io": {}}}' % T.INPUT_SCHEMA, encoding="utf-8")
    assert T.main(["compare", "--inputs", str(p)]) == 1
    assert "duplicate JSON key 'usgs.io'" in capsys.readouterr().out


def test_unreadable_input_file_is_a_hold(tmp_path, capsys):
    p = tmp_path / "inputs.json"
    p.write_text("{not json", encoding="utf-8")
    assert T.main(["compare", "--inputs", str(p)]) == 1
    assert "verdict HOLD" in capsys.readouterr().out


def test_output_never_prints_the_reviewers_folders(full, tmp_path, capsys, monkeypatch):
    d, inputs = full
    inp = copy.deepcopy(inputs)
    inp["rows"]["usgs.io"]["texture"]["file"] = "D:\\private\\pack\\Io_GalileoSSI-Voyager_Global_Mosaic_ClrMerge_1km.tif"
    inp["rows"]["sss.sun"]["texture"]["file"] = "/home/someone/pack/" + inp["rows"]["sss.sun"]["texture"]["file"]
    report, verdict = T.compare(d, inp)
    assert verdict == T.PASS  # a folder in front of the right name is not a mismatch
    docp, inpp = tmp_path / "doc.json", tmp_path / "inputs.json"
    docp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    inpp.write_text(json.dumps(inp), encoding="utf-8")
    assert T.main(["compare", "--file", str(docp), "--inputs", str(inpp)]) == 0
    out = capsys.readouterr().out
    assert "private" not in out and "someone" not in out and "D:" not in out
    assert "Io_GalileoSSI-Voyager_Global_Mosaic_ClrMerge_1km.tif" in out


# ------------------------------------------------------------------ the record: evidence matrix and wording


def test_evidence_matrix_roles(doc):
    roles = {r["id"]: [f["role"] for f in r["input_files"]] for r in doc["rows"] if r["status"] == "CANDIDATE"}
    assert roles["sss.earth"] == ["day", "clouds"]
    assert roles["sss.venus"] == ["surface", "atmosphere"]
    assert sum(len(v) for v in roles.values()) == 19  # 17 candidates, Earth and Venus two files each
    assert all(not r["input_files"] for r in doc["rows"] if r["status"] == "HOLD")


def test_only_independently_recorded_references_exist(doc):
    refs = {r["id"]: f["reference_evidence"]["kind"] for r, f in _slots(doc) if f["reference_sha256"]}
    assert refs == {"damit.pallas": "REPO_RECORD", "damit.hygiea": "REPO_RECORD", "usgs.io": "OFFICIAL_DOWNLOAD",
                    "usgs.ganymede": "OFFICIAL_DOWNLOAD", "usgs.callisto": "OFFICIAL_DOWNLOAD",
                    "usgs.triton": "OFFICIAL_DOWNLOAD"}
    for r, f in _slots(doc):  # the other 13 files stay without a reference: no invented value
        if r["id"] not in refs:
            assert f["reference_sha256"] is None and f["reference_bytes"] is None and f["reference_evidence"] is None


def test_usgs_rows_name_the_exact_official_products(doc):
    want = {
        "usgs.io": ("Io Galileo SSI / Voyager Color Merged Global Mosaic 1km",
                    "Io_GalileoSSI-Voyager_Global_Mosaic_ClrMerge_1km.tif", 196637696),
        "usgs.ganymede": ("Ganymede Voyager - Galileo SSI Color Global Mosaic 1.4km",
                          "Ganymede_Voyager_GalileoSSI_Global_ClrMosaic_1435m.tif", 199204541),
        "usgs.callisto": ("Callisto Galileo/Voyager Global Mosaic 1km",
                          "Callisto_Voyager_GalileoSSI_global_mosaic_1km.tif", 114640717),
        "usgs.triton": ("Triton Voyager 2 Global Color Mosaic 600m",
                        "Triton_Voyager2_ClrMosaic_GlobalFill_600m.tif", 299994887),
    }
    for rid, (title, tif, size) in want.items():
        r = _row(doc, rid)
        f = r["input_files"][0]
        assert r["exact_source_version"] == title
        assert f["expected_file"] == tif and f["reference_bytes"] == size
        assert f["reference_evidence"]["url"] == f"https://planetarymaps.usgs.gov/mosaic/{tif}"
        page = [e for e in r["evidence"] if e["kind"] == "OFFICIAL_PAGE"]
        assert page and "access constraints: public domain" in page[0]["quote"].lower()
        assert r["license_candidate"] == "US-PUBLIC-DOMAIN-USGS"


def test_triton_author_citation(doc):
    r = _row(doc, "usgs.triton")
    cite = " ".join(r["required_citations"])
    for t in ("Lunar and Planetary Institute", "NASA", "Jet Propulsion Laboratory", "Dr. Paul Schenk",
              "USGS Astrogeology Science Center", "PIA18668"):
        assert t in cite
    for t in ("Lunar and Planetary Institute", "NASA/JPL/Dr. Paul Schenk", "USGS Astrogeology Science Center",
              "PIA18668", "please cite authors"):
        assert t in r["attribution_template"]
    assert "Please cite authors" in [e for e in r["evidence"] if e["kind"] == "OFFICIAL_PAGE"][0]["quote"]


def test_sss_and_damit_wording(doc):
    for b in ("sun", "mercury", "venus", "earth", "moon", "mars", "jupiter", "saturn", "uranus", "neptune"):
        r = _row(doc, f"sss.{b}")
        assert all(t in r["credit_candidate"] for t in ("INOVE", "NASA", "CC BY 4.0"))
        assert "Changes:" in r["attribution_template"] and r["license_candidate"] == "CC-BY-4.0"
    assert "screen blend at 83 %" in _row(doc, "sss.earth")["modification_template"]
    for rid, model in (("damit.psyche", "1806"), ("damit.pallas", "4395"), ("damit.hygiea", "4392")):
        r = _row(doc, rid)
        assert r["exact_source_version"].startswith(f"DAMIT model {model}")
        assert any("Ďurech" in c and "513, A46" in c for c in r["required_citations"])
    assert any(c.startswith("{") for c in _row(doc, "damit.psyche")["required_citations"])  # paper still open
    assert "Marsset" in " ".join(_row(doc, "damit.pallas")["required_citations"])
    assert "Vernazza" in " ".join(_row(doc, "damit.hygiea")["required_citations"])


def test_holds_unchanged_and_uranian_five_held(doc):
    assert {r["body_id"] for r in doc["rows"] if r["status"] == "HOLD"} == {
        "haumea", "makemake", "eris", "bennu", "ryugu", "pluto", "charon"}
    held = {h["body_id"]: h["status"] for h in doc["held_outside_record"]}
    assert held == dict.fromkeys(("miranda", "ariel", "umbriel", "titania", "oberon"), "HOLD")
    assert all(r["approval"] == "NOT_APPROVED" for r in doc["rows"])


# ------------------------------------------------------------------ check() catches broken matrices and wording


@pytest.mark.parametrize("mutate, needle", [
    (lambda d: _row(d, "sss.earth")["input_files"].pop(), "exactly ['day', 'clouds']"),
    (lambda d: _row(d, "sss.venus")["input_files"].pop(), "exactly ['surface', 'atmosphere']"),
    (lambda d: _row(d, "sss.moon")["input_files"].append(dict(_row(d, "sss.moon")["input_files"][0], role="x")),
     "expected one input file"),
    (lambda d: _row(d, "sss.moon").update(input_files=[]), "without input_files"),
    (lambda d: _row(d, "nh.pluto").update(input_files=[{"role": "map"}]), "HOLD row lists input files"),
    (lambda d: _row(d, "sss.moon")["input_files"][0].update(reference_sha256="1" * 64), "without reference_evidence"),
    (lambda d: _row(d, "sss.moon")["input_files"][0].update(reference_sha256="1" * 64, reference_evidence={
        "kind": "REPO_RECORD", "file": "assets/bodies/body_asset_ids.json", "sha256_path": "source.sha256",
        "url_path": "source.url", "body_path": "body_id"}), "has no field source.sha256"),
    (lambda d: _row(d, "damit.pallas")["input_files"][0]["reference_evidence"].update(file="../outside.json"),
     "names no file in this repository"),
    (lambda d: _row(d, "usgs.io")["input_files"][0]["reference_evidence"].update(bytes=1), "matching byte size"),
    (lambda d: _row(d, "usgs.io")["input_files"][0]["reference_evidence"].update(retrieved=None), "retrieved date"),
    (lambda d: _row(d, "usgs.io")["input_files"][0]["reference_evidence"].update(url="https://example.org/io.tif"),
     "not an approved source URL"),
    (lambda d: _row(d, "usgs.io")["input_files"][0].update(reference_sha256="XYZ"), "64-hex"),
    (lambda d: _row(d, "usgs.io")["input_files"][0].update(provenance_prefixes=["planetarymaps.usgs.gov"]),
     "schema 2"),
    (lambda d: _row(d, "usgs.io")["input_files"][0].update(expected_file="mosaic/io.tif"), "bare file name"),
    (lambda d: _row(d, "sss.moon").update(input_sha256=None), "schema 1"),
    (lambda d: _row(d, "sss.sun").update(credit_candidate="Texture: Solar System Scope, CC BY 4.0"), "INOVE, NASA"),
    (lambda d: _row(d, "sss.sun").update(attribution_template="Sun texture: Solar System Scope"), "change notice"),
    (lambda d: _row(d, "sss.earth").update(modification_template="Changes: {changes}"), "83 %"),
    (lambda d: [e.update(quote="Use Constraints: None") for e in _row(d, "usgs.callisto")["evidence"]
                if e["kind"] == "OFFICIAL_PAGE"], "public domain"),
    (lambda d: _row(d, "usgs.triton").update(required_citations=["Schenk, P. (LPI)"]), "author citation"),
    (lambda d: _row(d, "damit.psyche").update(exact_source_version=None), "model number"),
    (lambda d: d["held_outside_record"].pop(), "Uranian five"),
    (lambda d: _row(d, "sss.uranus").update(body_id="titania"), "held outside the record"),
    (lambda d: _row(d, "usgs.io")["open_items"].append("copied from D:\\pack\\io.tif"), "local path"),
    (lambda d: _row(d, "usgs.io")["open_items"].append("see /home/someone/pack"), "local path"),
    (lambda d: _row(d, "sss.sun").update(status="VERIFIED"), "looks like an approval"),
    (lambda d: d.update(schema="ets.asset_credits.candidates/1"), "schema"),
])
def test_check_catches_each_r2_problem(doc, mutate, needle):
    bad = copy.deepcopy(doc)
    mutate(bad)
    problems = T.check(bad)
    assert problems and any(needle in p for p in problems), problems
