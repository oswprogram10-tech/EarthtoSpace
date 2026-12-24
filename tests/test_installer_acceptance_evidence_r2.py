"""Installer acceptance evidence R2: the independent D: reviews found checks that passed without proving anything.

Each defect has a negative test here (it fails on the previous code), plus replays of REAL self-test reports written by a frozen
Linux build of this branch (tests/data/acceptance_r2_reports, official kernels for the kernel cases; paths redacted), which the
strict evaluator must accept, and must refuse once any field it relies on is altered.
Diagnostic integrity only: no product, data, registry, rights or default change; the 126 GLB entries stay PENDING."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

import game.core  # noqa: F401 - import order (game.core before game.space/sky users)
from build import installer_selftest as st
from game.engine1.adapters import dated_sky as D
from game.sky import source_catalog as SC
from tools import body_glb_release_allowlist as gl
from tools import ci_celestial_acceptance as ca
from tools import installed_metadata_pair_check as pc
from tools import stage_release_assets as sa

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "tests" / "data" / "acceptance_r2_reports"
META = json.loads((REPORTS / "meta.json").read_text(encoding="utf-8")) if (REPORTS / "meta.json").is_file() else {}
PAIR = ("assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json")


def _load(name: str) -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def _eval(name: str, rep: dict | None = None, **over):
    m = {**META[name], **over}
    return ca.evaluate(_load(name) if rep is None else rep, m["case"], nonce=m["nonce"], exe_sha256=m["exe_sha256"],
                       commit=m["commit"], code=m.get("exit", 0))


# ================================================================== 1. replay of real reports (frozen build, official kernels)
REAL = sorted(k for k in META if not k.startswith("_"))


def test_the_real_reports_are_present_and_cover_every_case_kind():
    kinds = {META[n]["case"].partition(":")[0] for n in REAL}
    assert kinds == {"none", "base", "full", "sat-missing", "sat-rejected", "base-missing", "base-bad", "pair-mismatch"}
    for n in REAL:
        text = (REPORTS / f"{n}.json").read_text(encoding="utf-8")
        assert "/tmp/" not in text and "/home/" not in text and "\\Users\\" not in text  # paths redacted


@pytest.mark.parametrize("name", REAL)
def test_every_real_report_replays_as_valid_evidence(name):
    problems, evidence = _eval(name)
    assert problems == [], (name, problems)
    kind = META[name]["case"].partition(":")[0]
    if kind in ("base", "full", "sat-missing", "sat-rejected"):
        assert evidence == "official-kernels"  # the 4 base files verified by the run itself
    elif kind == "none":
        assert evidence == "no-kernels"


def test_the_replay_cli_passes_a_real_report_and_fails_a_changed_one(tmp_path):
    name = next(n for n in REAL if META[n]["case"] == "full")
    m = META[name]
    args = ["--case", m["case"], "--commit", m["commit"], "--exe-sha256", m["exe_sha256"], "--nonce", m["nonce"]]
    # acceptance R4: without the package folder (or an evidence file made from it) nothing independent is there to compare
    # with, so a real report is NOT_VERIFIED (exit 3) - never PASS on its own word. An edited one still FAILS (exit 1).
    assert ca.main(["--replay", str(REPORTS / f"{name}.json"), *args]) == ca.EXIT_NOT_VERIFIED == 3
    rep = _load(name)
    rep["sky_case"]["dates"][1]["body_evidence"]["io"] = "predicted"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(rep), encoding="utf-8")
    assert ca.main(["--replay", str(bad), *args]) == 1
    assert ca.main(["--replay", str(bad), "--case", "full"]) == 2  # identity arguments are required


# ================================================================== 2. reports that must NOT pass
def _full():
    return next(n for n in REAL if META[n]["case"] == "full")


def _none():
    return next(n for n in REAL if META[n]["case"] == "none")


def _mismatch():
    return next(n for n in REAL if META[n]["case"] == "pair-mismatch" and _load(n)["sky_case"].get("base_present"))


def test_an_old_report_without_a_sky_case_never_passes_n1_m1_n2():
    """The f8286ec no-kernel report: exit 0, passed true, but no sky_case and the old schema."""
    old = {"selftest": "ets-installer-selftest/1", "passed": True, "exit_code": 0,
           "checks": [{"name": "packaged bundle matches the staged manifest", "ok": True, "detail": ""}]}
    for case in ("none", "pair-mismatch"):
        problems, _ = ca.evaluate(old, case, nonce="n", exe_sha256="a" * 64, commit="c" * 40)
        assert problems and any("schema" in p for p in problems) and any("sky_case" in p for p in problems)


def test_a_fake_full_29_report_with_one_date_open_and_a_failed_subcheck_never_passes():
    name = _full()
    rep = _load(name)
    rep["sky_case"]["dates"] = rep["sky_case"]["dates"][:1]
    rep["checks"][3]["ok"] = False
    problems, _ = _eval(name, rep)
    assert any("dates" in p for p in problems) and any("failed checks" in p for p in problems)


MUTATIONS = {
    "stale nonce": lambda r: r.update(nonce="0" * 32),
    "other requested case": lambda r: r.update(requested_sky_case="base"),
    "sky_case of another case": lambda r: r["sky_case"].update(case="base"),
    "not frozen": lambda r: r["build"].update(frozen=False),
    "other EXE": lambda r: r["build"].update(executable_sha256="f" * 64),
    "other commit": lambda r: r["build"]["stage_manifest"].update(source_commit="0" * 40),
    "passed false": lambda r: r.update(passed=False),
    "exit 1": lambda r: r.update(exit_code=1),
    "a failed sub-check": lambda r: r["checks"][-1].update(ok=False),
    "required check removed": lambda r: r.update(checks=[c for c in r["checks"] if not c["name"].startswith("sky acceptance case")]),
    "bundle check removed": lambda r: r.update(checks=[c for c in r["checks"] if "bundle" not in c["name"]]),
    "no checks": lambda r: r.update(checks=[]),
    "three dates": lambda r: r["sky_case"].update(dates=r["sky_case"]["dates"][:3]),
    "a date relabelled": lambda r: r["sky_case"]["dates"][2].update(tdb="2036-01-01"),
    "28 dated bodies on one date": lambda r: r["sky_case"]["dates"][3].update(dated_bodies=28),
    "all moons predicted": lambda r: [d.update(body_evidence={b: "predicted" for b in d["body_evidence"]}) for d in r["sky_case"]["dates"]],
    "a moon observed": lambda r: r["sky_case"]["dates"][0]["body_evidence"].update(io="observed"),
    "one moon missing": lambda r: r["sky_case"]["dates"][1]["body_evidence"].pop("triton"),
    "moons drawn count": lambda r: r["sky_case"]["dates"][1].update(moons_drawn=18),
    "a moon reason without a missing file": lambda r: r["sky_case"]["dates"][0]["moon_reasons"].update(io="x"),
    "satellites FAILED": lambda r: r["sky_case"].update(satellite_state="FAILED"),
    "satellite reason blank": lambda r: r["sky_case"].update(satellite_reason=""),
    "a satellite file rejected": lambda r: r["sky_case"]["satellite_files"].update({"jup365.bsp": "rejected"}),
    "sky case problems": lambda r: r["sky_case"].update(problems=["x"]),
}


@pytest.mark.parametrize("what", sorted(MUTATIONS))
def test_any_altered_field_of_a_real_full_report_is_refused(what):
    name = _full()
    rep = copy.deepcopy(_load(name))
    MUTATIONS[what](rep)
    problems, _ = _eval(name, rep)
    assert problems, what


@pytest.mark.parametrize("what", ["no refusal", "another refusal", "refusal reason blank", "moons drawn", "satellites OPEN"])
def test_a_pair_mismatch_report_needs_the_exact_refusal_and_no_moon(what):
    name = _mismatch()
    rep = copy.deepcopy(_load(name))
    meta = rep["sky_metadata"]
    if what == "no refusal":
        rep["sky_metadata"] = {}
    elif what == "another refusal":
        meta.update(refused="FileNotFoundError", refusal_reason="other: FileNotFoundError")
    elif what == "refusal reason blank":
        meta.pop("refusal_reason", None)
    elif what == "moons drawn":
        rep["sky_case"]["dates"][0].update(moons_drawn=19, body_evidence={b: "fitted_unsplit" for b in D.SATELLITES})
    else:
        rep["sky_case"]["satellite_state"] = "OPEN"
    problems, _ = _eval(name, rep)
    assert problems, what


def test_a_missing_file_report_needs_the_exact_reason_for_exactly_its_family():
    name = next(n for n in REAL if META[n]["case"].startswith("sat-missing:"))
    assert _eval(name)[0] == []
    for mutate in (lambda d: d["moon_reasons"].update(io="그 날짜의 공식 자료가 없음"),  # another reason
                   lambda d: d["moon_reasons"].pop("europa"),  # one moon of the family unexplained
                   lambda d: d["moon_reasons"].update(titan=D.REASON_KO["file_missing"])):  # a moon of another family
        rep = copy.deepcopy(_load(name))
        mutate(rep["sky_case"]["dates"][2])
        assert _eval(name, rep)[0]


def test_a_base_file_report_needs_the_reason_to_name_exactly_that_file():
    name = next(n for n in REAL if META[n]["case"].startswith("base-missing:"))
    assert _eval(name)[0] == []
    rep = copy.deepcopy(_load(name))
    rep["sky_case"]["base_reason"] += " de440.bsp"
    assert _eval(name, rep)[0]


# ================================================================== 3. the packaged self-test itself
def test_the_pinned_evidence_table_is_the_committed_catalogue():
    cat = SC.loads(Path(SC.CATALOG_PATH).read_bytes())
    by = {b["body_id"]: b for b in cat["bodies"]}
    assert tuple(st.SKY_EXPECTED_EVIDENCE) == D.SATELLITES
    for b in D.SATELLITES:
        assert st.SKY_EXPECTED_EVIDENCE[b] == tuple(SC.position_evidence(by[b], d) for d in st.SKY_DATE_LABELS), b
    assert [sum(v[i] == "fitted_unsplit" for v in st.SKY_EXPECTED_EVIDENCE.values()) for i in range(4)] == [13, 19, 0, 0]


def test_an_unrelated_error_is_not_the_expected_pair_refusal(monkeypatch, tmp_path):
    monkeypatch.setattr(SC, "CATALOG_PATH", tmp_path / "gone.json")  # OSError: the file is simply not there
    rep = st._Report()
    info = st._step_sky_metadata(rep, expect_pair=False)
    assert rep.checks[-1]["ok"] is False and info["refusal_reason"].startswith("other:")


def test_the_real_pair_refusal_still_passes(monkeypatch, tmp_path):
    cat = tmp_path / "cat.json"
    cat.write_bytes(Path(SC.CATALOG_PATH).read_bytes() + b"\n")
    monkeypatch.setattr(SC, "CATALOG_PATH", cat)
    rep = st._Report()
    info = st._step_sky_metadata(rep, expect_pair=False)
    assert rep.checks[-1]["ok"] is True and info == {"refused": "ManifestError", "refusal_reason": st.MISMATCH_REASON}


def test_the_selftest_tree_hash_is_the_stager_tree_hash():
    files = [{"path": "b", "sha256": "1" * 64}, {"path": "a", "sha256": "2" * 64}]
    assert st.manifest_tree_hash(files) == sa.tree_hash(files)


def _app(tmp_path: Path):
    app = tmp_path / "inst" / "_internal"
    files = []
    for rel in ("data/a.json", "assets/b.json"):
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_bytes(rel.encode())
        files.append({"path": rel, "bytes": len(rel), "sha256": hashlib.sha256(rel.encode()).hexdigest()})
    return app, files


def _write(tmp_path, files, **over):
    m = tmp_path / "STAGE_MANIFEST.json"
    m.write_text(json.dumps({"files": files, "totals": {"files": len(files)}, "tree_sha256": st.manifest_tree_hash(files), **over}), encoding="utf-8")
    return m


def test_verify_bundle_accepts_an_exact_canonical_bundle(tmp_path):
    app, files = _app(tmp_path)
    assert st.verify_bundle(app, _write(tmp_path, files), app.parent) == []


@pytest.mark.parametrize("what", ["invalid first then valid", "valid twice", "case twin", "backslash", "_internal prefix", "dot-dot",
                                  "totals", "tree hash", "top-level twin", "damaged top-level twin"])
def test_verify_bundle_refuses_repeated_rows_counts_and_second_copies(tmp_path, what):
    app, files = _app(tmp_path)
    rows = list(files)
    over = {}
    if what == "invalid first then valid":
        rows = [{**files[0], "sha256": "0" * 64}] + rows
    elif what == "valid twice":
        rows = rows + [files[0]]
    elif what == "case twin":
        rows = rows + [{**files[0], "path": "DATA/a.json"}]
    elif what == "backslash":
        rows = rows + [{**files[0], "path": "data\\a.json"}]
    elif what == "_internal prefix":
        rows = rows + [{**files[0], "path": "_internal/data/a.json"}]
    elif what == "dot-dot":
        rows = rows + [{**files[0], "path": "data/../data/a.json"}]
    elif what == "totals":
        over = {"totals": {"files": 3}}
    elif what == "tree hash":
        over = {"tree_sha256": "0" * 64}
    else:
        twin = app.parent / "data" / "a.json"
        twin.parent.mkdir(parents=True)
        twin.write_bytes(b"data/a.json" if what == "top-level twin" else b"damaged")
    m = tmp_path / "STAGE_MANIFEST.json"
    m.write_text(json.dumps({"files": rows, "totals": {"files": len(rows)}, "tree_sha256": st.manifest_tree_hash(rows), **over}), encoding="utf-8")
    assert st.verify_bundle(app, m, app.parent), what


# ================================================================== 4. the raw-byte pair proof
def _install(tmp_path: Path) -> Path:
    stage = tmp_path / "stage"
    sa.stage(stage, "HEAD", sa.POLICY_PATH, strict=True)
    inst = tmp_path / "설치 install"
    shutil.copytree(stage, inst / "_internal")
    (inst / "_internal" / "STAGE_MANIFEST.json").replace(inst / "STAGE_MANIFEST.json")
    return inst


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    return _install(tmp_path_factory.mktemp("pairproof"))


def _copy(staged: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "inst"
    shutil.copytree(staged, dst)
    return dst


def test_the_pair_proof_accepts_the_exact_staged_install_and_counts_the_expected_files(staged, tmp_path):
    res = pc.check(_copy(staged, tmp_path))
    assert res["problems"] == [] and res["expected_files"] == len(pc.expected_stage_paths(pc.git("rev-parse", "HEAD"))) == 205


def _sm(inst: Path, fn):
    p = inst / "STAGE_MANIFEST.json"
    m = json.loads(p.read_text(encoding="utf-8"))
    fn(m)
    p.write_text(json.dumps(m), encoding="utf-8")


@pytest.mark.parametrize("what, expect", [
    ("invalid first row then the valid one", "listed 2 times"),
    ("the valid row twice", "listed 2 times"),
    ("source_tree", "source_tree"),
    ("an extra listed file", "staging the commit yields"),
    ("a listed file dropped", "staging the commit yields"),
    ("tree hash", "tree_sha256"),
    ("valid top-level twin", "second copy outside the canonical place"),
    ("damaged top-level twin", "second copy outside the canonical place"),
    ("one top-level twin file", "second copy outside the canonical place"),
])
def test_the_pair_proof_refuses_duplicates_wrong_trees_wrong_counts_and_twins(staged, tmp_path, what, expect):
    inst = _copy(staged, tmp_path)
    cat = inst / "_internal" / PAIR[0]
    if what == "invalid first row then the valid one":
        _sm(inst, lambda m: m["files"].insert(0, {**next(f for f in m["files"] if f["path"] == PAIR[0]), "sha256": "0" * 64}))
    elif what == "the valid row twice":
        _sm(inst, lambda m: m["files"].append(next(f for f in m["files"] if f["path"] == PAIR[0])))
    elif what == "source_tree":
        _sm(inst, lambda m: m.update(source_tree="0" * 40))
    elif what == "an extra listed file":
        def add(m):
            m["files"].append({"path": "assets/extra.json", "bytes": 2, "sha256": "1" * 64})
            m["totals"]["files"] += 1
            m["tree_sha256"] = st.manifest_tree_hash(m["files"])
        _sm(inst, add)
    elif what == "a listed file dropped":
        def drop(m):
            m["files"] = [f for f in m["files"] if not f["path"].startswith("data/")][:]
            m["totals"]["files"] = len(m["files"])
            m["tree_sha256"] = st.manifest_tree_hash(m["files"])
        _sm(inst, drop)
    elif what == "tree hash":
        _sm(inst, lambda m: m.update(tree_sha256="0" * 64))
    else:
        for rel in (PAIR if what != "one top-level twin file" else PAIR[:1]):
            (inst / rel).parent.mkdir(parents=True, exist_ok=True)
            data = (inst / "_internal" / rel).read_bytes()
            (inst / rel).write_bytes(data if what != "damaged top-level twin" else data + b" ")
    res = pc.check(inst)
    assert cat.is_file() and any(expect in p for p in res["problems"]), (what, res["problems"])


def test_a_pair_only_at_the_top_level_of_an_install_is_not_canonical(staged, tmp_path):
    inst = _copy(staged, tmp_path)
    for rel in PAIR:
        (inst / rel).parent.mkdir(parents=True, exist_ok=True)
        (inst / "_internal" / rel).replace(inst / rel)
    res = pc.check(inst)
    assert res["usable"] is False and "canonical place _internal/assets/sky" in res["problems"][0]


# ================================================================== 5. GLB records and payload placement
def _ids():
    return json.loads((ROOT / "assets/bodies/body_asset_ids.json").read_text(encoding="utf-8"))


# P0 (schema /2): an approved record must also link its required notice(s); one synthetic notice, made here, never shipped
NOTICE_BYTES = b"Synthetic test notice (P0): not a real licence; approves nothing.\n"
NOTICE = {"notice_id": "pack-t/license", "role": "license", "file_name": "LICENSE.txt",
          "path": "assets/bodies/glb/notices/pack-t/LICENSE.txt", "bytes": len(NOTICE_BYTES),
          "sha256": hashlib.sha256(NOTICE_BYTES).hexdigest()}


def _with_notice(base):
    f = base / NOTICE["path"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(NOTICE_BYTES)


def _approved(e, **kw):
    return {**e, "rights_status": "APPROVED", "evidence": "decision record X", "bytes": 10, "sha256": "a" * 64, "reuse_confirmed": True,
            "source": "private pack v1", "notices": [dict(NOTICE)], **kw}


@pytest.mark.parametrize("src", ["tests\\pack\\body.glb", "tests/pack/body.glb", "TESTS/pack/body.glb", "Tests\\Pack", ".\\tests\\x",
                                 "./tests//pack/body.glb", "tests%2Fpack%2Fbody.glb", "tests%5Cpack", "tests%252Fpack",
                                 "C:\\work\\fixtures\\a.glb", "pack/test/a.glb", "a/mock/b.glb", "samples\\b.glb", "x/test_data/y"])
def test_a_test_source_in_any_spelling_is_never_approvable(src):
    doc = gl.generate(_ids())
    e = _approved(doc["entries"][0], source=src)
    assert gl.is_test_source(src) and not gl.releasable(e), src
    bad = json.loads(json.dumps(doc))
    bad["entries"][0] = e
    assert gl.problems(bad, _ids()), src


@pytest.mark.parametrize("src", ["private pack v1", "studio contest pack 2026", "NASA 3D Resources (record 17)", "D:\\packs\\cleared\\v2"])
def test_a_real_source_text_is_still_approvable(src):
    assert gl.releasable(_approved(gl.generate(_ids())["entries"][0], source=src)), src


def _glb_doc(data: bytes):
    doc = gl.generate(_ids())
    doc["entries"][0] = _approved(doc["entries"][0], bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    return doc, doc["entries"][0]["payload_path"]


def test_check_payload_needs_each_allowlisted_model_exactly_once_at_its_canonical_place(tmp_path):
    data = b"glTF" + b"\0" * 6
    doc, rel = _glb_doc(data)
    pay = tmp_path / "p"
    (pay / "_internal").mkdir(parents=True)
    _with_notice(pay / "_internal")  # P0: the required notice is present, so only the model is counted here
    assert gl.check_payload(pay, doc) == [f"_internal/{rel}: allowlisted but found 0 times in the payload (exactly once required)"]
    (pay / "_internal" / rel).parent.mkdir(parents=True)
    (pay / "_internal" / rel).write_bytes(data)
    assert gl.check_payload(pay, doc) == []
    (pay / rel).parent.mkdir(parents=True)
    (pay / rel).write_bytes(data)  # a second copy at the top level (same bytes)
    assert gl.check_payload(pay, doc) == [f"{rel}: not at its canonical place _internal/{rel}"]
    (pay / rel).write_bytes(b"damaged")
    assert gl.check_payload(pay, doc) == [f"{rel}: not at its canonical place _internal/{rel}"]


def test_check_payload_refuses_a_model_only_at_the_wrong_place(tmp_path):
    data = b"glTF" + b"\0" * 6
    doc, rel = _glb_doc(data)
    pay = tmp_path / "p"
    (pay / "_internal").mkdir(parents=True)
    _with_notice(pay / "_internal")  # P0: the required notice is present, so only the model is judged here
    (pay / rel).parent.mkdir(parents=True)
    (pay / rel).write_bytes(data)
    assert sorted(gl.check_payload(pay, doc)) == sorted([f"{rel}: not at its canonical place _internal/{rel}",
                                                         f"_internal/{rel}: allowlisted but found 0 times in the payload (exactly once required)"])


def test_the_committed_glb_manifest_is_unchanged_and_nothing_is_releasable():
    committed = json.loads(gl.MANIFEST_PATH.read_text(encoding="utf-8"))
    assert gl.MANIFEST_PATH.read_bytes() == gl.dumps(gl.generate(_ids()))
    assert [e["rights_status"] for e in committed["entries"]] == ["PENDING"] * 126 and gl.allowlist(committed) == []
    empty = ROOT / "tests"  # any folder without models passes an empty allowlist
    assert gl.check_payload(empty, committed) == []


def test_both_installer_ci_jobs_run_these_tests():
    ci = (ROOT / ".github" / "workflows" / "installer-foundation.yml").read_text(encoding="utf-8")
    assert ci.count("tests/test_installer_acceptance_evidence_r2.py") == 2


def test_the_driver_judges_every_row_with_evaluate():
    src = (ROOT / "tools" / "ci_celestial_acceptance.py").read_text(encoding="utf-8")
    assert 'rep.get("passed") is True' not in src  # the old "passed true" shortcut is gone
    # acceptance R4: every EXE row goes through judged_run, which calls evaluate (or evaluate_refusal) AND the independent
    # evidence (verify_expected) AND the left-behind comparison
    run = src[src.index("def judged_run("):src.index("def evaluated_row(")]
    assert "evaluate(rep, case" in run and "verify_expected(rep, exp" in run and "left_behind(before, after" in run
    assert src.count("judged_run(") >= 5 and "out.unlink()" in src and "uuid.uuid4()" in src


if sys.platform == "win32":  # the same strictness must hold where the matrix is actually run
    def test_windows_paths_in_a_source_are_normalised():
        assert gl.normalized_source("TESTS\\Pack\\\\Body.GLB") == "tests/pack/body.glb"


# ================================================================== 6. with the official kernels (local runs; NOT_RUN on CI)
import os  # noqa: E402

KDIR, SDIR = os.environ.get("EARTHTOSPACE_SKY_KERNEL_DIR", ""), os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")
needs_kernels = pytest.mark.skipif(not (KDIR and SDIR), reason="official kernels are external: set EARTHTOSPACE_SKY_KERNEL_DIR and ETS_TEST_SKY_SATELLITE_DIR")


@needs_kernels
def test_the_selftest_refuses_a_full_run_whose_moons_all_say_predicted(monkeypatch):
    from game.sky import ext_provider as EP

    monkeypatch.setenv(D.ENV_SATELLITES, "1")
    monkeypatch.setenv(D.ENV_SATELLITE_DIR, SDIR)
    rep = st._Report()
    st._step_sky_case(rep, None, "full")
    assert rep.checks[-1]["ok"] is True, rep.checks[-1]["detail"]  # the real data pass
    monkeypatch.setattr(EP.SC, "position_evidence", lambda b, day: "predicted")
    rep = st._Report()
    info = st._step_sky_case(rep, None, "full")
    assert rep.checks[-1]["ok"] is False and any("evidence differs" in p for p in info["problems"])
