"""Installer acceptance evidence R3: two blockers the independent Windows review (D:) found on a95d291.

P1  tools/ci_celestial_acceptance.evaluate passed a real, valid report after ONE field was edited (base file state HASH, the
    kernel status removed, the satellite switch off, the per-date totals saying 19 "observed"): nonce, EXE SHA-256 and commit
    were right, so the row - and the --replay CLI - said PASS. Now every field of the sky case must be present, typed and agree
    with the case and with the other fields (``sky_case_contract``), and sky_metadata must be exactly the pinned pair.
P2  the bundle check, the build identity and the raw pair proof each chose STAGE_MANIFEST.json their own way (_internal first /
    next to the EXE first / next to the EXE then the pair folder): a real EXE copy with the candidate's manifest next to the EXE
    and an older one under _internal passed all checks. Now one choice (``installer_selftest.stage_manifest_choice``): only
    the exact name next to the EXE counts; any other copy or spelling anywhere is refused, even when identical.

Every test that refuses something fails on the previous code; the real reports (tests/data/acceptance_r2_reports, a frozen
Linux build, official kernels for the kernel cases) must still replay as valid evidence. Diagnostic integrity only: no
product, data, registry, rights or default change; the 126 GLB entries stay PENDING."""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

import game.core  # noqa: F401 - import order (game.core before game.space/sky users)
from build import installer_selftest as st
from game.engine1.adapters import dated_sky as D
from tools import ci_celestial_acceptance as ca
from tools import installed_metadata_pair_check as pc
from tools import stage_release_assets as sa

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "tests" / "data" / "acceptance_r2_reports"
META = json.loads((REPORTS / "meta.json").read_text(encoding="utf-8"))
REAL = sorted(k for k in META if not k.startswith("_"))
SM = "STAGE_MANIFEST.json"


def _load(name: str) -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def _eval(name: str, rep: dict):
    m = META[name]
    return ca.evaluate(rep, m["case"], nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=m.get("exit", 0))


def _named(case_kind: str, base_present: bool | None = None) -> str:
    for n in REAL:
        if META[n]["case"].partition(":")[0] == case_kind and (base_present is None or
                                                                 _load(n)["sky_case"].get("base_present") is base_present):
            return n
    raise LookupError(case_kind)


# ================================================================== P1: the real reports still pass the full contract
@pytest.mark.parametrize("name", REAL)
def test_every_real_report_meets_the_whole_sky_case_contract(name):
    rep = _load(name)
    kind, _, file = META[name]["case"].partition(":")
    assert ca.sky_case_contract(rep["sky_case"], kind, file) == [], name
    assert _eval(name, rep)[0] == [], name


def _set(path: str, value):
    """Edit one field (``a/b/c``; ``@`` first = the report itself; ``DEL`` removes it) of a report's sky case."""
    def edit(rep: dict) -> None:
        keys = path.split("/")
        node = rep["sky_case"] if keys[0] != "@" else rep
        keys = keys if keys[0] != "@" else keys[1:]
        for k in keys[:-1]:
            node = node[int(k)] if isinstance(node, list) else node[k]
        last = keys[-1]
        if value == "DEL":
            del node[last]
        elif isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value
    return edit


def _each_date(field: str, value):
    def edit(rep: dict) -> None:
        for d in rep["sky_case"]["dates"]:
            d[field] = copy.deepcopy(value)
    return edit


FULL_EDITS = {
    # the four edits of the D: review, each on its own
    "base file de440 HASH": _set("kernel_status/files/de440.bsp", "HASH"),
    "base file pck00011 HASH": _set("kernel_status/files/pck00011.tpc", "HASH"),
    "base file moon_pa SIZE": _set("kernel_status/files/moon_pa_de440_200625.bpc", "SIZE"),
    "base file moon tf MISSING": _set("kernel_status/files/moon_de440_250416.tf", "MISSING"),
    "kernel status code removed": _set("kernel_status/code", "DEL"),
    "kernel status removed": _set("kernel_status", "DEL"),
    "kernel status code HASH": _set("kernel_status/code", "HASH"),
    "satellite switch off": _set("satellite_switch", False),
    "observed 19 on 1836": _set("dates/0/evidence", {"observed": 19}),
    "observed 19 on 1957": _set("dates/1/evidence", {"observed": 19}),
    "observed 19 on 2035": _set("dates/2/evidence", {"observed": 19}),
    "observed 19 on 2100": _set("dates/3/evidence", {"observed": 19}),
    "observed 19 on every date": _each_date("evidence", {"observed": 19}),
    # more contradictions with a valid nonce, SHA-256 and commit
    "1957 totals all predicted": _set("dates/1/evidence", {"predicted": 19}),
    "satellite state removed": _set("satellite_state", "DEL"),
    "satellite state OFF": _set("satellite_state", "OFF"),
    "satellite reason removed": _set("satellite_reason", "DEL"),
    "satellite reason other text": _set("satellite_reason", D.SAT_STATE_KO[D.SAT_OPEN] + " (edited)"),
    "satellite folder not set": _set("satellite_dir_set", False),
    "kernel folder not set": _set("kernel_dir_set", False),
    "switch as text": _set("satellite_switch", "1"),
    "satellite table without pck00011": lambda r: r["sky_case"]["satellite_files"].pop("pck00011.tpc"),
    "satellite table extra file": _set("satellite_files/extra.bsp", "ok"),
    "base reason filled": _set("base_reason", "천체력 자료(JPL 커널) 폴더가 지정되지 않음"),
    "families edited": _set("families/jup365.bsp", 5),
    "families removed": _set("families", "DEL"),
    "problems removed": _set("problems", "DEL"),
    "problems not a list": _set("problems", None),
    "report text hash removed": _set("report_text_sha256", "DEL"),
    "unknown extra field": _set("note", "valid"),
    "date row without moon reasons": _set("dates/2/moon_reasons", "DEL"),
    "date row extra field": _set("dates/2/observed", 0),
    "dated bodies 28 with 19 moons": _set("dates/0/dated_bodies", 28),
    "sky metadata catalogue sha": _set("@/sky_metadata/catalogue_sha256", "0" * 64),
    "sky metadata removed": _set("@/sky_metadata", "DEL"),
    "sky metadata says refused": _set("@/sky_metadata", {"refused": "ManifestError", "refusal_reason": st.MISMATCH_REASON}),
}


@pytest.mark.parametrize("what", sorted(FULL_EDITS))
def test_a_valid_full_report_with_one_field_edited_is_refused(what):
    name = _named("full")
    rep = _load(name)
    FULL_EDITS[what](rep)
    problems, _ = _eval(name, rep)
    assert problems, what


OTHER_EDITS = {
    ("none", "kernel folder set"): _set("kernel_dir_set", True),
    ("none", "satellite folder set"): _set("satellite_dir_set", True),
    ("none", "status READY"): _set("kernel_status/code", "READY"),
    ("none", "files OK"): lambda r: r["sky_case"]["kernel_status"]["files"].update({k: "OK" for k in r["sky_case"]["kernel_status"]["files"]}),
    ("none", "NO_BASE with the switch off"): _set("satellite_state", "NO_BASE"),
    ("none", "reason empty"): _set("base_reason", ""),
    ("base", "switch on"): _set("satellite_switch", True),
    ("base", "one file MISSING"): _set("kernel_status/files/de440.bsp", "MISSING"),
    ("base", "satellite table filled"): _set("satellite_files", {"mar099.bsp": "ok"}),
    ("base", "a moon listed"): _set("dates/0/moon_reasons", {"io": "x"}),
    ("sat-missing", "file ok"): _set("satellite_files/jup365.bsp", "ok"),
    ("sat-missing", "pck00011 missing from the table"): lambda r: r["sky_case"]["satellite_files"].pop("pck00011.tpc"),
    ("sat-missing", "moon reasons empty on 2100 with 15 drawn"): _set("dates/3/moon_reasons", {}),
    ("sat-rejected", "evidence totals 15"): _set("dates/0/evidence", {"predicted": 4, "fitted_unsplit": 11}),
    ("base-missing", "status HASH"): _set("kernel_status/code", "HASH"),
    ("base-missing", "another file missing too"): _set("kernel_status/files/de440.bsp", "MISSING"),
    ("base-missing", "reason of another file"): _set("base_reason", "천체력 자료(JPL 커널) 파일이 없음 1개: de440.bsp"),
    ("base-missing", "satellites OFF while the switch is on"): _set("satellite_state", "OFF"),
    ("base-bad", "status SIZE with the file HASH"): _set("kernel_status/code", "SIZE"),
    ("base-bad", "file OK"): _set("kernel_status/files/pck00011.tpc", "OK"),
    ("base-bad", "kernel folder not set"): _set("kernel_dir_set", False),
    ("pair-mismatch+", "base_present false"): _set("base_present", False),
    ("pair-mismatch+", "base_present removed"): _set("base_present", "DEL"),
    ("pair-mismatch+", "FAILED for another reason"): _set("satellite_reason", D.SAT_STATE_KO[D.SAT_FAILED] + ": OSError"),
    ("pair-mismatch+", "switch off"): _set("satellite_switch", False),
    ("pair-mismatch+", "metadata accepted"): _set("@/sky_metadata", {"catalogue_sha256": "0" * 64}),
    ("pair-mismatch-", "base_present true without kernels"): _set("base_present", True),
    ("pair-mismatch-", "kernel folder set without a base"): _set("kernel_dir_set", True),
}


@pytest.mark.parametrize("key", sorted(OTHER_EDITS), ids=lambda k: f"{k[0]}: {k[1]}")
def test_every_case_kind_refuses_a_contradicting_field(key):
    kind, _ = key
    name = (_named("pair-mismatch", True) if kind == "pair-mismatch+" else
            _named("pair-mismatch", False) if kind == "pair-mismatch-" else _named(kind))
    rep = _load(name)
    OTHER_EDITS[key](rep)
    problems, _ = _eval(name, rep)
    assert problems, key


@pytest.mark.parametrize("what", ["base file de440 HASH", "satellite switch off", "observed 19 on 1957", "kernel status code removed"])
def test_the_replay_cli_exits_1_on_each_edit_of_the_review(tmp_path, what):
    name = _named("full")
    m = META[name]
    args = ["--case", m["case"], "--commit", m["commit"], "--exe-sha256", m["exe_sha256"], "--nonce", m["nonce"]]
    assert ca.main(["--replay", str(REPORTS / f"{name}.json"), *args]) == ca.EXIT_NOT_VERIFIED  # R4: no package, no PASS
    rep = _load(name)
    FULL_EDITS[what](rep)
    bad = tmp_path / "edited.json"
    bad.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    assert ca.main(["--replay", str(bad), *args]) == 1


def test_the_contract_derives_the_base_reason_and_satellite_text_from_the_game_rules():
    """The expected values are not copied from the reports: the base reason comes from game/sky/status.reason and the
    satellite state from the switch / base set / satellite folder rule of dated_sky.open_satellites."""
    rep = _load(_named("base-missing"))["sky_case"]
    assert rep["base_reason"].endswith("moon_pa_de440_200625.bpc") and rep["satellite_state"] == D.SAT_NO_BASE
    sc = copy.deepcopy(_load(_named("full"))["sky_case"])
    sc["satellite_dir_set"] = False  # the game would say NO_DIR, so OPEN with no folder is a contradiction
    assert any("give NO_DIR" in p for p in ca.sky_case_contract(sc, "full", ""))


# ================================================================== P2: one canonical STAGE_MANIFEST.json
def _manifest(commit: str) -> bytes:
    return json.dumps({"source_commit": commit, "source_tree": "t" * 40, "tree_sha256": "s" * 64, "files": []}).encode()


def _folder(tmp_path: Path, top: bytes | None = b"x", extra: dict[str, bytes] | None = None) -> Path:
    inst = tmp_path / "app 앱"
    (inst / "_internal" / "assets").mkdir(parents=True)
    if top is not None:
        (inst / SM).write_bytes(top)
    for rel, data in (extra or {}).items():
        (inst / rel).parent.mkdir(parents=True, exist_ok=True)
        (inst / rel).write_bytes(data)
    return inst


def _case_sensitive(folder: Path) -> bool:
    """False on a case-insensitive file system (Windows, macOS by default): there ``stage_manifest.json`` IS the file
    ``STAGE_MANIFEST.json``, so the two names cannot exist side by side and only the stored name can be checked."""
    probe = folder / "case_probe_a"
    probe.write_bytes(b"")
    try:
        return not (folder / "CASE_PROBE_A").exists()
    finally:
        probe.unlink()


OTHER_CASE = ("stage_manifest.json", "Stage_Manifest.JSON")


def test_the_normal_package_has_exactly_one_manifest_next_to_the_exe(tmp_path):
    inst = _folder(tmp_path)
    chosen, problems = st.stage_manifest_choice(inst)
    assert chosen == inst / SM and problems == []


@pytest.mark.parametrize("rel", [
    "_internal/STAGE_MANIFEST.json",              # the D: case: a second copy under _internal
    "_internal/assets/STAGE_MANIFEST.json",
    "stage_manifest.json",                        # another case next to the EXE
    "Stage_Manifest.JSON",
    "STAGE-MANIFEST.json",                        # another separator
    "STAGE_MANIFEST.json.bak",                    # an added suffix
    "Stage Manifest.json",
    "_internal/STAGE_MANIFEST (1).json",
])
@pytest.mark.parametrize("same", [True, False], ids=["identical", "different"])
def test_any_second_copy_or_alias_is_refused_even_when_identical(tmp_path, rel, same):
    if rel in OTHER_CASE and not _case_sensitive(tmp_path):
        pytest.skip("case-insensitive file system: another case next to the EXE is the same file (the only-other-case layout "
                    "is checked by test_without_the_exact_name_next_to_the_exe_there_is_no_manifest)")
    inst = _folder(tmp_path, b"x", {rel: b"x" if same else b"y"})
    chosen, problems = st.stage_manifest_choice(inst)
    assert chosen == inst / SM
    assert any(f"second STAGE_MANIFEST copy or alias: {rel}" in p for p in problems), problems


def test_a_folder_named_like_the_manifest_is_refused(tmp_path):
    inst = _folder(tmp_path)
    (inst / "_internal" / SM).mkdir()
    assert any("_internal/STAGE_MANIFEST.json/" in p for p in st.stage_manifest_choice(inst)[1])


@pytest.mark.parametrize("layout", ["missing", "only under _internal", "only in lower case", "only in upper case"])
def test_without_the_exact_name_next_to_the_exe_there_is_no_manifest(tmp_path, layout):
    extra = {"missing": {}, "only under _internal": {"_internal/STAGE_MANIFEST.json": b"x"},
             "only in lower case": {"stage_manifest.json": b"x"}, "only in upper case": {"STAGE_MANIFEST.JSON": b"x"}}[layout]
    inst = _folder(tmp_path, None, extra)
    chosen, problems = st.stage_manifest_choice(inst)
    assert chosen is None and problems and problems[0].startswith(f"{SM} not found next to the EXE"), problems


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_linked_manifest_does_not_count(tmp_path):
    inst = _folder(tmp_path, None, {"elsewhere.json": b"x"})
    (inst / SM).symlink_to(inst / "elsewhere.json")
    assert st.stage_manifest_choice(inst)[0] is None


@pytest.fixture
def frozen(monkeypatch, tmp_path):
    """A packaged run whose install folder (next to the EXE) and app folder (_internal) are a temporary folder."""
    inst = tmp_path / "inst"
    (inst / "_internal").mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(st, "install_root", lambda: inst)
    monkeypatch.setattr(st, "resolve_app_root_path", lambda: inst / "_internal")
    monkeypatch.setattr("build.numba_cache.resolve_app_root", lambda: inst / "_internal")
    seen = []
    monkeypatch.setattr(st, "verify_bundle", lambda root, man, install_dir=None: seen.append(man) or [])
    return inst, seen


@pytest.mark.parametrize("direction", ["candidate next to the EXE, old under _internal", "old next to the EXE, candidate under _internal"])
def test_the_bundle_check_and_the_identity_read_the_same_manifest_and_refuse_the_twin(frozen, direction):
    inst, seen = frozen
    top, low = ("cand", "old3b0a332") if direction.startswith("candidate") else ("old3b0a332", "cand")
    (inst / SM).write_bytes(_manifest(top))
    (inst / "_internal" / SM).write_bytes(_manifest(low))
    rep = st._Report()
    st._step_bundle(rep)
    ident = st.build_identity()
    assert seen == [inst / SM]  # the bundle was compared with the manifest next to the EXE, never the _internal one
    assert ident["stage_manifest"]["source_commit"] == top  # the identity names the same manifest
    assert rep.passed is False and "second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json" in rep.checks[0]["detail"]
    rep = st._Report()
    st._step_bundle(rep, altered_pair=True)  # the pair-mismatch bundle check refuses the twin too
    assert rep.passed is False


def test_the_bundle_check_passes_one_manifest_and_refuses_one_only_under_internal(frozen):
    inst, seen = frozen
    (inst / SM).write_bytes(_manifest("cand"))
    rep = st._Report()
    st._step_bundle(rep)
    assert rep.passed and seen == [inst / SM]
    (inst / SM).replace(inst / "_internal" / SM)
    rep = st._Report()
    st._step_bundle(rep)
    ident = st.build_identity()
    assert rep.passed is False and "stage_manifest" not in ident
    assert rep.checks[0]["detail"].startswith(f"{SM} not found next to the EXE")


def _install(tmp_path: Path) -> Path:
    stage = tmp_path / "stage"
    sa.stage(stage, "HEAD", sa.POLICY_PATH, strict=True)
    inst = tmp_path / "설치 install"
    shutil.copytree(stage, inst / "_internal")
    (inst / "_internal" / SM).replace(inst / SM)
    return inst


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    return _install(tmp_path_factory.mktemp("pairproof_r3"))


def _copy(staged: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "inst"
    shutil.copytree(staged, dst)
    return dst


def test_the_pair_proof_accepts_the_exact_install_with_its_one_manifest(staged, tmp_path):
    res = pc.check(_copy(staged, tmp_path))
    assert res["problems"] == [] and res["stage_manifest"] == SM


@pytest.mark.parametrize("direction", ["valid copy under _internal", "older copy under _internal", "valid copy only under _internal",
                                       "renamed to lower case next to the EXE", "lower-case copy next to the EXE"])
def test_the_pair_proof_makes_the_same_choice_as_the_self_test(staged, tmp_path, direction):
    inst = _copy(staged, tmp_path)
    top = inst / SM
    if direction == "valid copy under _internal":
        shutil.copy2(top, inst / "_internal" / SM)
    elif direction == "older copy under _internal":
        m = json.loads(top.read_bytes())
        m["source_commit"] = "3b0a332" + "0" * 33
        (inst / "_internal" / SM).write_text(json.dumps(m), encoding="utf-8")
    elif direction == "valid copy only under _internal":
        top.replace(inst / "_internal" / SM)
    elif direction == "renamed to lower case next to the EXE":
        top.rename(inst / "stage_manifest.json")  # one file whose stored name is not the exact one (any file system)
    else:
        if not _case_sensitive(inst):
            pytest.skip("case-insensitive file system: a lower-case copy next to the EXE is the same file")
        shutil.copy2(top, inst / "stage_manifest.json")
    res = pc.check(inst)
    assert res["problems"], direction
    assert res["problems"] == pc.check(inst)["problems"]  # deterministic
    names = " ".join(res["problems"])
    assert "second STAGE_MANIFEST copy or alias" in names or "not found" in names
    if direction in ("valid copy only under _internal", "renamed to lower case next to the EXE"):
        assert res["stage_manifest"] is None  # the pair proof no longer reads a manifest from the pair folder


def test_an_explicit_manifest_still_refuses_aliases_in_the_folder(staged, tmp_path):
    inst = _copy(staged, tmp_path)
    shutil.copy2(inst / SM, inst / "_internal" / SM)
    res = pc.check(inst, stage_manifest=inst / SM)
    assert any("second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json" in p for p in res["problems"])


# ================================================================== P2 on the real package (CI rows M2 / M3)
def _refusal(**over):
    rep = {"selftest": st.REPORT_SCHEMA, "exit_code": 1, "passed": False, "nonce": "n", "requested_sky_case": "none",
           "build": {"frozen": True, "executable_sha256": "e", "stage_manifest": {"source_commit": "c"}},
           "checks": [{"name": "a", "ok": True, "detail": ""},
                      {"name": ca.BUNDLE_OK, "ok": False, "detail": "second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json"}]}
    for k, v in over.items():
        rep[k] = v
    return rep


def _refused(rep, code=1, claims=True, failed=(ca.BUNDLE_OK,)):
    return ca.evaluate_refusal(rep, "none", nonce="n", exe_sha256="e", commit="c", code=code, failed_checks=failed,
                               detail_has=("second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json",), claims_commit=claims)


def test_the_m2_m3_refusal_rows_need_exactly_the_planted_refusal():
    assert _refused(_refusal()) == []
    assert _refused(_refusal(), code=0)
    assert _refused(_refusal(exit_code=0, passed=True))
    assert _refused(_refusal(nonce="old"))
    assert _refused(_refusal(checks=[{"name": ca.BUNDLE_OK, "ok": False, "detail": "missing: data/x.json"}]))
    assert _refused(_refusal(checks=_refusal()["checks"] + [{"name": "other", "ok": False, "detail": ""}]))
    assert _refused(_refusal(build={"frozen": True, "executable_sha256": "e", "stage_manifest": {"source_commit": "old"}}))
    assert _refused(_refusal(), claims=False)  # M3: the identity must name no manifest at all
    assert _refused(_refusal(build={"frozen": True, "executable_sha256": "e"}), claims=False) == []
    # M3: the bundle check and the Numba cache check (the same file is the stable-package marker), exactly those two
    m3 = _refusal(build={"frozen": True, "executable_sha256": "e"},
                  checks=_refusal()["checks"] + [{"name": ca.NUMBA_CACHE_WROTE, "ok": False, "detail": "cache files before 0, after 0"}])
    assert _refused(m3, claims=False, failed=(ca.BUNDLE_OK, ca.NUMBA_CACHE_WROTE)) == []
    assert _refused(m3, claims=False)  # M2 allows the bundle check alone
    assert _refused(_refusal(build={"frozen": True, "executable_sha256": "e"}), claims=False, failed=(ca.BUNDLE_OK, ca.NUMBA_CACHE_WROTE))


# ================================================================== P2 replay: real reports of the frozen EXE (66977f9)
R3_REPORTS = ROOT / "tests" / "data" / "acceptance_r3_reports"
R3_META = json.loads((R3_REPORTS / "meta.json").read_text(encoding="utf-8"))
TWIN = "second STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json"


def _r3(name: str) -> tuple[dict, dict]:
    return json.loads((R3_REPORTS / f"{name}.json").read_text(encoding="utf-8")), R3_META[name]


def test_the_real_m2_m3_reports_prove_the_refusal_of_the_real_exe():
    rep, m = _r3("M2-twin-stage-manifest")
    assert ca.evaluate_refusal(rep, "none", nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=m["exit"],
                               failed_checks=(ca.BUNDLE_OK,), detail_has=(TWIN,), claims_commit=True) == []
    rep, m = _r3("M3-stage-manifest-only-in-internal")
    assert ca.evaluate_refusal(rep, "none", nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=m["exit"],
                               failed_checks=(ca.BUNDLE_OK, ca.NUMBA_CACHE_WROTE),
                               detail_has=(f"{SM} not found next to the EXE", TWIN), claims_commit=False) == []
    assert "stage_manifest" not in rep["build"]


@pytest.mark.parametrize("name", [n for n in R3_META if n.startswith("twin-")])
def test_the_real_exe_refuses_the_reviewed_twin_layout_in_both_directions(name):
    """The independent review's case on the real EXE: one manifest next to the EXE, another build's under _internal."""
    rep, m = _r3(name)
    failed = [c for c in rep["checks"] if not c["ok"]]
    assert rep["exit_code"] == 1 and rep["passed"] is False
    assert [c["name"] for c in failed] == [ca.BUNDLE_OK] and TWIN in failed[0]["detail"]
    # the identity names the manifest next to the EXE - the same one the bundle check compared - in both directions
    top_is_old = name.startswith("twin-old-top")
    assert rep["build"]["stage_manifest"]["source_commit"].startswith("8215aa9" if top_is_old else m["commit"][:7])
    problems, _ = ca.evaluate(rep, m["case"], nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=m["exit"])
    assert any("failed checks" in p for p in problems)
