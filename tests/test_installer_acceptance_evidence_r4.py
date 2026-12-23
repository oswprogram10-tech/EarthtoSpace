"""Installer acceptance evidence R4: what the independent Windows review (D:) found on 582b937 / the #66 synthetic build.

M3  a real EXE copy whose STAGE_MANIFEST.json sat only under _internal was refused correctly, but the run went on and Numba
    wrote 97 cache files into the foreign working folder (no stable marker -> no packaged locator -> Numba's own folder
    choice). Now a packaged self-test checks the layout FIRST (build/installer_selftest.early_layout_refusal, called by
    build/m2_app.py before a Numba cache folder is chosen or a game module is imported) and stops there: nothing is written
    anywhere. In normal play a package holding any STAGE_MANIFEST copy keeps the per-user cache and the packaged locator.
P1  six single edits of a real normal report still passed: a satellite count ``false`` instead of 0 (none, base), the manifest
    file count 205 -> 0, the source tree / manifest SHA-256 / report text SHA-256 set to zeros. Field values were only checked
    for form. Now values are compared type-aware and against evidence computed WITHOUT the report: the package folder (EXE
    and manifest identity), git (source tree), this checker's own bundle comparison and the sky case recomputed by this
    checkout's source code. Without that evidence the verdict is NOT_VERIFIED, never PASS.
P2  tools/ci_installer_probe.py took a report whose summary said passed while a detailed check had failed. Now the summary,
    the exit code and every check must agree, and the required checks must be there.

The real reports in tests/data/acceptance_r4_reports come from a frozen Linux build (PyInstaller 6.22.3) of 1b38f89 on this
branch, with the official kernels for the kernel cases; each has the evidence file this checker computed from the package
folder. Diagnostic integrity only: no product, data, registry, rights or default change; the 126 GLB entries stay PENDING."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import game.core  # noqa: F401 - import order (game.core before game.space/sky users)
from build import installer_selftest as st
from build import numba_cache as nc
from tools import ci_celestial_acceptance as ca
from tools import ci_installer_probe as probe

ROOT = Path(__file__).resolve().parents[1]
R4 = ROOT / "tests" / "data" / "acceptance_r4_reports"
META = json.loads((R4 / "meta.json").read_text(encoding="utf-8"))
NORMAL = sorted(n for n in META if n.startswith("K"))
R3 = ROOT / "tests" / "data" / "acceptance_r3_reports"
R3META = json.loads((R3 / "meta.json").read_text(encoding="utf-8"))
SM = "STAGE_MANIFEST.json"


def _rep(name: str) -> dict:
    return json.loads((R4 / f"{name}.json").read_text(encoding="utf-8"))


def _exp(name: str) -> dict:
    return json.loads((R4 / f"{name}.expected.json").read_text(encoding="utf-8"))


def _named(case: str) -> str:
    return next(n for n in NORMAL if META[n]["case"] == case)


def _judge(name: str, rep: dict) -> tuple[list[str], list[str]]:
    m = META[name]
    problems, _ = ca.evaluate(rep, m["case"], nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"])
    p2, nv = ca.verify_expected(rep, _exp(name), m["case"])
    return problems + p2, nv


# ================================================================== type-aware equality
def test_same_tells_false_from_zero_and_true_from_one():
    assert ca.same(0, 0) and ca.same({"a": [1, "x"]}, {"a": [1, "x"]}) and ca.same({"a": 1, "b": 2}, {"b": 2, "a": 1})
    for a, b in ((False, 0), (True, 1), (1.0, 1), ({"a": False}, {"a": 0}), ([0], [False]), ({"a": 1}, {"a": 1, "b": 1}),
                 ([1, 2], [2, 1]), ("0", 0), (None, 0)):
        assert not ca.same(a, b) and not ca.same(b, a), (a, b)
    assert ca.is_int(0) and not ca.is_int(False) and not ca.is_int(0.0)
    assert ca.differences({"x": [1, False]}, {"x": [1, 0]}) == ["x[1]: false (bool), expected 0 (int)"]


# ================================================================== real reports + their independent evidence
@pytest.mark.parametrize("name", NORMAL)
def test_every_real_report_equals_its_independent_evidence(name):
    problems, nv = _judge(name, _rep(name))
    assert problems == [] and nv == [], problems + nv
    assert META[name]["verdict"] == "PASS"


def test_the_stored_runs_cover_none_base_full_and_both_pair_mismatch_forms():
    cases = sorted(META[n]["case"] for n in NORMAL)
    assert cases == ["base", "full", "none", "pair-mismatch", "pair-mismatch"]
    full = _rep(_named("full"))["sky_case"]
    assert [d["dated_bodies"] for d in full["dates"]] == [29] * 4 and full["satellite_state"] == "OPEN"
    assert [d["dated_bodies"] for d in _rep(_named("none"))["sky_case"]["dates"]] == [0] * 4  # the schematic fallback
    assert {META[n]["commit"] for n in META if not n.startswith("_")} == {"1b38f89392078a36ee60b0c5fbf3c72caeaedd59"}


SIX = {  # the review's six single edits of a real normal report (and one more: another well-formed text hash)
    "none: satellite count false": ("none", lambda r: r["sky_case"]["dates"][0].__setitem__("moons_drawn", False)),
    "base: satellite count false": ("base", lambda r: r["sky_case"]["dates"][2].__setitem__("moons_drawn", False)),
    "none: dated bodies false": ("none", lambda r: r["sky_case"]["dates"][1].__setitem__("dated_bodies", False)),
    "manifest file count 205 -> 0": ("full", lambda r: r["build"]["stage_manifest"].__setitem__("files", 0)),
    "source tree all zero": ("full", lambda r: r["build"]["stage_manifest"].__setitem__("source_tree", "0" * 40)),
    "manifest SHA-256 all zero": ("full", lambda r: r["build"].__setitem__("stage_manifest_sha256", "0" * 64)),
    "report text SHA-256 all zero": ("full", lambda r: r["sky_case"].__setitem__("report_text_sha256", "0" * 64)),
    "report text SHA-256 another well-formed hash": ("full", lambda r: r["sky_case"].__setitem__("report_text_sha256", "a" * 64)),
    "manifest tree hash another well-formed hash": ("full", lambda r: r["build"]["stage_manifest"].__setitem__("tree_sha256", "b" * 64)),
    "EXE name changed": ("base", lambda r: r["build"].__setitem__("executable_name", "Other.exe")),
    "build field added": ("base", lambda r: r["build"].__setitem__("note", "x")),
    "exit code false": ("none", lambda r: r.__setitem__("exit_code", False)),
    "an evidence count true instead of 1": ("full", lambda r: r["sky_case"]["dates"][0]["evidence"].__setitem__(
        next(iter(r["sky_case"]["dates"][0]["evidence"])), True)),
}


@pytest.mark.parametrize("what", list(SIX))
def test_each_single_edit_of_a_real_report_fails(what):
    case, edit = SIX[what]
    name = _named(case)
    rep = copy.deepcopy(_rep(name))
    edit(rep)
    problems, _ = _judge(name, rep)
    assert problems, what


@pytest.mark.parametrize("what", ["manifest file count 205 -> 0", "source tree all zero", "manifest SHA-256 all zero",
                                  "report text SHA-256 another well-formed hash", "none: satellite count false"])
def test_the_replay_cli_with_the_evidence_file_exits_1_on_the_edit(tmp_path, what):
    case, edit = SIX[what]
    name = _named(case)
    m = META[name]
    args = ["--case", case, "--commit", m["commit"], "--nonce", m["nonce"], "--expected", str(R4 / f"{name}.expected.json")]
    assert ca.main(["--replay", str(R4 / f"{name}.json"), *args]) == 0
    rep = copy.deepcopy(_rep(name))
    edit(rep)
    f = tmp_path / "edited.json"
    f.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    assert ca.main(["--replay", str(f), *args]) == 1


def test_without_independent_evidence_nothing_passes(tmp_path):
    """A report can only be NOT_VERIFIED (exit 3) on its own word, even a real one; an identity edit that only the evidence
    could expose is not a PASS either."""
    name = _named("full")
    m = META[name]
    args = ["--case", "full", "--commit", m["commit"], "--nonce", m["nonce"], "--exe-sha256", m["exe_sha256"]]
    assert ca.main(["--replay", str(R4 / f"{name}.json"), *args]) == ca.EXIT_NOT_VERIFIED
    rep = copy.deepcopy(_rep(name))
    rep["build"]["stage_manifest_sha256"] = "0" * 64
    f = tmp_path / "edited.json"
    f.write_text(json.dumps(rep), encoding="utf-8")
    assert ca.main(["--replay", str(f), *args]) == ca.EXIT_NOT_VERIFIED
    assert ca.verify_expected(rep, None, "full") == ([], ["no independent evidence (give the package folder with --package, or --expected)"])
    assert ca.verdict_of([], ["x"]) == "NOT_VERIFIED" and ca.verdict_of(["p"], ["x"]) == "FAIL" and ca.verdict_of([], []) == "PASS"


def test_evidence_for_another_case_or_commit_or_with_gaps_does_not_pass(tmp_path):
    name = _named("base")
    rep, exp = _rep(name), _exp(name)
    assert ca.verify_expected(rep, dict(exp, case="full"), "base")[0]
    gap = dict(exp, not_verified=["the git tree of 1b38f89 is not available in this checkout (source_tree not verified)"])
    assert ca.verify_expected(rep, gap, "base") == ([], gap["not_verified"])
    no_sky = {k: v for k, v in exp.items() if k != "sky_case"}
    assert ca.verify_expected(rep, no_sky, "base")[1] == ["no recomputed sky_case"]
    f = tmp_path / "exp.json"
    f.write_text(json.dumps(dict(exp, commit="0" * 40)), encoding="utf-8")
    m = META[name]
    assert ca.main(["--replay", str(R4 / f"{name}.json"), "--case", "base", "--commit", m["commit"], "--nonce", m["nonce"],
                    "--expected", str(f)]) == 1
    changed = dict(exp, bundle_problems=["changed: assets/sky/s32_source_catalog.json"])
    assert any("differs from its STAGE_MANIFEST" in p for p in ca.verify_expected(rep, changed, "base")[0])


def test_the_pair_mismatch_evidence_allows_only_the_altered_pair():
    name = next(n for n in NORMAL if META[n]["case"] == "pair-mismatch")
    rep, exp = _rep(name), _exp(name)
    assert exp["bundle_problems"] == ["changed: assets/sky/s32_source_catalog.json"]
    assert ca.verify_expected(rep, exp, "pair-mismatch") == ([], [])
    assert ca.verify_expected(rep, dict(exp, bundle_problems=[]), "pair-mismatch")[0]  # the pair was not altered at all
    other = dict(exp, bundle_problems=exp["bundle_problems"] + ["changed: data/scenario_2035.json"])
    assert ca.verify_expected(rep, other, "pair-mismatch")[0]


# ================================================================== the evidence is computed, not copied
def _package(tmp_path: Path, files: list[dict] | None = None, commit: str | None = None, tree: str | None = None) -> Path:
    pkg = tmp_path / "pkg"
    (pkg / "_internal" / "assets" / "sky").mkdir(parents=True)
    (pkg / ca.exe_name()).write_bytes(b"the EXE bytes")
    for rel in ca.PAIR_RELS:
        (pkg / "_internal" / rel).write_bytes((ROOT / rel).read_bytes())
    head = ca.PC.git("rev-parse", "HEAD")
    files = files if files is not None else [{"path": rel, "sha256": ca.sha256_file(ROOT / rel), "bytes": (ROOT / rel).stat().st_size,
                                              "group": "s32"} for rel in ca.PAIR_RELS]
    m = {"source_commit": commit or head, "source_tree": tree or ca.git_tree(head), "tree_sha256": st.manifest_tree_hash(files),
         "totals": {"files": len(files)}, "files": files}
    (pkg / SM).write_text(json.dumps(m), encoding="utf-8")
    return pkg


def test_the_package_identity_is_read_from_the_folder_and_checked_against_git(tmp_path):
    head = ca.PC.git("rev-parse", "HEAD")
    pkg = _package(tmp_path)
    ident, problems, nv = ca.package_identity(pkg, head)
    assert problems == [] and nv == []
    assert ident == {"frozen": True, "executable_name": ca.exe_name(), "executable_sha256": ca.sha256_file(pkg / ca.exe_name()),
                     "stage_manifest": {"source_commit": head, "source_tree": ca.git_tree(head),
                                        "tree_sha256": json.loads((pkg / SM).read_text())["tree_sha256"], "files": 2},
                     "stage_manifest_sha256": ca.sha256_file(pkg / SM)}
    assert any("names commit" in p for p in ca.package_identity(pkg, "f" * 40)[1])
    bad_tree = _package(tmp_path / "t", tree="0" * 40)
    assert any("source tree" in p for p in ca.package_identity(bad_tree, head)[1])
    m = json.loads((pkg / SM).read_text())
    m["tree_sha256"] = "c" * 64
    (pkg / SM).write_text(json.dumps(m), encoding="utf-8")
    assert any("tree_sha256 does not match" in p for p in ca.package_identity(pkg, head)[1])
    empty = _package(tmp_path / "e", files=[])
    assert any("lists no file" in p for p in ca.package_identity(empty, head)[1])


def test_a_missing_git_tree_is_not_verified_rather_than_assumed(tmp_path, monkeypatch):
    head = ca.PC.git("rev-parse", "HEAD")
    pkg = _package(tmp_path)
    monkeypatch.setattr(ca, "git_tree", lambda commit: None)
    _ident, problems, nv = ca.package_identity(pkg, head)
    assert problems == [] and nv and "not verified" in nv[0]


def test_the_checker_compares_the_real_files_itself(tmp_path):
    pkg = _package(tmp_path)
    assert ca.bundle_problems(pkg) == []
    cat = pkg / "_internal" / ca.PAIR_RELS[0]
    cat.write_bytes(cat.read_bytes() + b"\n")
    assert "changed: assets/sky/s32_source_catalog.json" in ca.bundle_problems(pkg)


def test_the_source_recomputes_the_frozen_exe_sky_case_exactly_for_case_none(tmp_path):
    """The frozen EXE's no-kernel report (report_text_sha256 included) is reproduced by this checkout's source code in a
    separate process: the expected value is computed, not copied from any report."""
    pkg = _package(tmp_path)
    sc, why = ca.recompute_sky_case("none", pkg, {}, tmp_path / "rc")
    assert why == "" and ca.same(sc, _rep(_named("none"))["sky_case"]), ca.differences(sc, _rep(_named("none"))["sky_case"])


KDIR = os.environ.get("EARTHTOSPACE_SKY_KERNEL_DIR", "")
SDIR = os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")


@pytest.mark.skipif(not (KDIR and SDIR), reason="official kernels are external: set EARTHTOSPACE_SKY_KERNEL_DIR and ETS_TEST_SKY_SATELLITE_DIR")
@pytest.mark.parametrize("case", ["base", "full"])
def test_the_source_recomputes_the_frozen_exe_sky_case_with_the_official_kernels(tmp_path, case):
    pkg = _package(tmp_path)
    env = {"EARTHTOSPACE_SKY_KERNEL_DIR": KDIR} | ({"EARTHTOSPACE_SKY_SATELLITE_DIR": SDIR, "EARTHTOSPACE_SKY_SATELLITES": "1"}
                                                  if case == "full" else {"EARTHTOSPACE_SKY_SATELLITE_DIR": SDIR})
    sc, why = ca.recompute_sky_case(case, pkg, env, tmp_path / "rc")
    assert why == "" and ca.same(sc, _rep(_named(case))["sky_case"]), ca.differences(sc, _rep(_named(case))["sky_case"])


# ================================================================== M3: the layout is checked before anything else
LAYOUTS = {
    "twin-identical": ("STAGE_MANIFEST copy or alias: _internal/STAGE_MANIFEST.json",),
    "only-internal": ("not found next to the EXE", "_internal/STAGE_MANIFEST.json"),
    "twin-candidate-top-other-internal": ("_internal/STAGE_MANIFEST.json",),
    "twin-other-top-candidate-internal": ("_internal/STAGE_MANIFEST.json",),
    "lowercase-only": ("not found next to the EXE", "alias: stage_manifest.json"),
    "missing": ("not found next to the EXE",),
}


def _layout(tmp_path: Path, kind: str) -> Path:
    pkg = _package(tmp_path)
    if kind == "missing":
        (pkg / SM).unlink()
    else:
        ca._plant(kind, pkg)
    return pkg


_GATE = r"""
import os, runpy, sys
sys.frozen = True  # what PyInstaller sets in the packaged program
sys.executable = sys.argv[1]
sys.argv = [sys.argv[1]]
runpy.run_path(os.environ["ETS_M2_APP"], run_name="__main__")
"""


@pytest.mark.parametrize("kind", list(LAYOUTS))
def test_the_packaged_entry_refuses_the_layout_before_numba_and_writes_nothing(tmp_path, kind):
    """build/m2_app.py run as a packaged program (sys.frozen) in a separate process: exit 1, a report with exactly the bundle
    check (failed, naming the planted problem) and the early stop (Numba and the game modules never loaded), and every
    folder the start could write to - working folder, user data, LOCALAPPDATA, HOME, XDG cache, temp, the package - unchanged."""
    pkg = _layout(tmp_path, kind)
    box = ca.sandbox(tmp_path, kind)
    before = ca.snapshot(box, pkg)
    out = tmp_path / "out" / "report.json"
    env = ca.clean_env({"EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_SELFTEST_OUT": str(out), "SOLARIS_NO_ERROR_DIALOG": "1",
                        "EARTHTOSPACE_USER_DATA": str(box["ud"]), "LOCALAPPDATA": str(box["lad"]), "HOME": str(box["home"]),
                        "XDG_CACHE_HOME": str(box["xdg"]), "TMP": str(box["tmp"]), "TEMP": str(box["tmp"]), "TMPDIR": str(box["tmp"]),
                        "EARTHTOSPACE_SELFTEST_NONCE": "n1", "EARTHTOSPACE_SELFTEST_SKY_CASE": "none", "QT_QPA_PLATFORM": "offscreen",
                        "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "ETS_M2_APP": str(ROOT / "build" / "m2_app.py")})
    r = subprocess.run([sys.executable, "-c", _GATE, str(pkg / ca.exe_name())], cwd=str(box["cwd"]), env=env, capture_output=True,
                       text=True, timeout=300)
    assert r.returncode == 1, r.stderr[-1500:]
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert [c["name"] for c in rep["checks"]] == [st.BUNDLE_CHECK, st.EARLY_STOP_CHECK]
    assert rep["checks"][0]["ok"] is False and all(w in rep["checks"][0]["detail"] for w in LAYOUTS[kind])
    assert rep["checks"][1] == {"name": st.EARLY_STOP_CHECK, "ok": True, "detail": "loaded before the refusal: nothing"}
    assert rep["passed"] is False and rep["exit_code"] == 1 and rep["nonce"] == "n1" and rep["requested_sky_case"] == "none"
    assert ca.left_behind(before, ca.snapshot(box, pkg), ca.SANDBOX + ("package",)) == []
    exp = ca.expected_evidence(pkg, "none", ca.PC.git("rev-parse", "HEAD"), {}, tmp_path / "rc", recompute=False)
    assert ca.verify_expected(rep, exp, "none", refusal=True) == ([], [])  # the identity is the one computed from the folder


def test_the_gate_comes_before_the_cache_folder_and_every_game_import():
    text = (ROOT / "build" / "m2_app.py").read_text(encoding="utf-8")
    gate = text.index("_LAYOUT_REFUSAL = early_layout_refusal()")
    assert gate < text.index("        configure_numba_cache()\n    except CacheDirError") < text.index("from game.")
    assert text.index("raise SystemExit(_LAYOUT_REFUSAL)") < text.index("from game.")
    import ast

    before = []  # the module's statements up to the gate: none imports a game module or Numba itself
    for node in ast.parse(text).body:
        if isinstance(node, ast.If) and "early_layout_refusal" in ast.unparse(node):
            break
        before.append(node)
    names = [a.name for n in before if isinstance(n, ast.Import) for a in n.names] + \
            [n.module for n in before if isinstance(n, ast.ImportFrom)]
    assert names and not [m for m in names if m.split(".")[0] in ("game", "numba", "llvmlite")], names


@pytest.fixture
def frozen(monkeypatch, tmp_path):
    inst = tmp_path / "inst"
    (inst / "_internal").mkdir(parents=True)
    (inst / ca.exe_name()).write_bytes(b"exe")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(inst / ca.exe_name()))
    monkeypatch.setattr(st, "install_root", lambda: inst)
    return inst


def test_the_early_check_lets_a_canonical_layout_through_and_writes_nothing(frozen, tmp_path):
    (frozen / SM).write_text("{}", encoding="utf-8")
    out = tmp_path / "r.json"
    assert st.early_layout_refusal({st.ENV_OUT: str(out)}) is None and not out.exists()


def test_the_early_check_names_the_pair_mismatch_bundle_check_in_that_case(frozen, tmp_path):
    out = tmp_path / "r.json"
    assert st.early_layout_refusal({st.ENV_OUT: str(out), st.ENV_SKY_CASE: "pair-mismatch"}) == 1
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert [c["name"] for c in rep["checks"]] == [st.BUNDLE_ALTERED_CHECK, st.EARLY_STOP_CHECK]
    assert rep["checks"][1]["ok"] is False  # inside pytest Numba is loaded already: the check says so, it is not assumed


def test_the_early_check_does_nothing_in_a_source_run(tmp_path):
    assert st.early_layout_refusal({st.ENV_OUT: str(tmp_path / "r.json")}) is None and not (tmp_path / "r.json").exists()


@pytest.mark.parametrize("kind,stable", [("canonical", True), ("only-internal", True), ("lowercase-only", True),
                                         ("twin-identical", True), ("none", False)])
def test_a_damaged_stable_layout_still_gets_the_per_user_cache_in_normal_play(frozen, kind, stable):
    """build/numba_cache.is_stable_package decides only the cache place: any STAGE_MANIFEST copy means a stable package, so the
    packaged locator and the per-user cache folder are used - never Numba's own choice (the working folder). The legacy M2
    package has none and is unchanged."""
    if kind != "none":
        (frozen / SM).write_text("{}", encoding="utf-8")
        if kind != "canonical":
            ca._plant(kind, frozen)
    assert nc.is_stable_package() is stable


@pytest.mark.parametrize("name", ["STAGE_MANIFEST.json", "stage_manifest.json", "stage-manifest.JSON", "STAGE MANIFEST.json",
                                  "STAGE_MANIFEST.json.bak", "StageManifest", "stage_manifest", "manifest.json", "STAGE.json"])
def test_the_cache_rule_and_the_manifest_choice_see_the_same_names(name):
    assert nc._manifest_like(name) is st._manifest_alias(name)


# ================================================================== the refusal rule of the layout rows
def test_the_r3_m3_report_that_ran_on_after_the_refusal_fails_the_r4_rule():
    """The 66977f9 EXE refused the layout but ran every other step (Numba compiled, user data written): under R4 a refusal
    must stop at the layout, so that real report is no longer accepted."""
    name = "M3-stage-manifest-only-in-internal"
    m = R3META[name]
    rep = json.loads((R3 / f"{name}.json").read_text(encoding="utf-8"))
    kw = {"nonce": m["nonce"], "exe_sha256": m["exe_sha256"], "commit": m["commit"], "code": 1, "detail_has": (ca.NOT_NEXT,),
          "claims_commit": False}
    assert ca.evaluate_refusal(rep, "none", failed_checks=(ca.BUNDLE_OK, ca.NUMBA_CACHE_WROTE), **kw) == []  # R3 accepted it
    problems = ca.evaluate_refusal(rep, "none", failed_checks=(ca.BUNDLE_OK,), all_checks=ca.EARLY_CHECKS, **kw)
    assert any("expected exactly" in p and "stops at the layout" in p for p in problems)


@pytest.mark.parametrize("name", ["M3", "TWIN-candidate-top-old-internal"])
def test_the_real_r4_refusals_pass_the_rule_and_their_identity(name):
    m = META[name]
    rep, exp = _rep(name), _exp(name)
    has = (ca.NOT_NEXT, ca.TWIN_MSG) if name == "M3" else (ca.TWIN_MSG,)
    assert ca.evaluate_refusal(rep, "none", nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=1,
                               failed_checks=(ca.BUNDLE_OK,), all_checks=ca.EARLY_CHECKS, detail_has=has,
                               claims_commit=False if name == "M3" else True) == []
    assert ca.verify_expected(rep, exp, "none", refusal=True) == ([], [])
    assert rep["checks"][1]["detail"] == "loaded before the refusal: nothing"
    edited = copy.deepcopy(rep)
    edited["build"]["executable_sha256"] = "0" * 64
    assert ca.verify_expected(edited, exp, "none", refusal=True)[0]
    edited = copy.deepcopy(rep)
    edited["exit_code"] = True
    assert ca.evaluate_refusal(edited, "none", nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=1,
                               failed_checks=(ca.BUNDLE_OK,), all_checks=ca.EARLY_CHECKS, detail_has=(),
                               claims_commit=None)


def test_check_records_must_be_well_formed_and_unique():
    good = {"name": "a", "ok": True, "detail": ""}
    assert ca.check_list_problems([good, dict(good, name="b")]) == []
    assert ca.check_list_problems([good, good])  # the same name twice
    for bad in (dict(good, ok=1), dict(good, ok="true"), {"name": "a", "ok": True}, dict(good, extra=1), dict(good, name=3), "x"):
        assert ca.check_list_problems([bad]), bad


def test_left_behind_names_added_changed_removed_and_created_folders(tmp_path):
    box = ca.sandbox(tmp_path, "s")
    pkg = tmp_path / "p"
    pkg.mkdir()
    (pkg / "keep").write_bytes(b"1")
    (pkg / "gone").write_bytes(b"1")
    before = ca.snapshot(box, pkg)
    (box["cwd"] / "numba").mkdir()
    (box["cwd"] / "numba" / "k.nbi").write_bytes(b"i")
    (pkg / "keep").write_bytes(b"2")
    (pkg / "gone").unlink()
    box["ud"].mkdir()
    got = ca.left_behind(before, ca.snapshot(box, pkg), ca.SANDBOX + ("package",))
    assert got == ["cwd/numba/k.nbi added", "ud/ created (0 files)", "package/gone removed", "package/keep changed"]


# ================================================================== P2: the probe's summary must agree with its details
def _probe_report(start="1", layout="separate", frozen=True, **over):
    rep = {"passed": True, "exit_code": 0, "build": {"frozen": frozen},
           "checks": [{"name": n, "ok": True, "detail": ""} for n in probe.required_checks(start, layout, frozen)]}
    rep.update(over)
    return rep


def test_a_complete_consistent_packaged_report_is_accepted():
    assert probe.report_problems(_probe_report(), 0, "1", "separate") == []


@pytest.mark.parametrize("what", ["summary passed but a check failed", "passed as text", "exit code false", "exit code not the EXE's",
                                  "a check missing", "a name twice", "ok as text", "not a packaged EXE", "no checks"])
def test_the_probe_refuses_a_report_whose_summary_and_details_disagree(what):
    rep = _probe_report()
    code = 0
    if what == "summary passed but a check failed":
        rep["checks"][2]["ok"] = False
    elif what == "passed as text":
        rep["passed"] = "true"
    elif what == "exit code false":
        rep["exit_code"] = False
    elif what == "exit code not the EXE's":
        code = 1
    elif what == "a check missing":
        rep["checks"].pop(0)
    elif what == "a name twice":
        rep["checks"].append(dict(rep["checks"][0]))
    elif what == "ok as text":
        rep["checks"][0]["ok"] = "yes"
    elif what == "not a packaged EXE":
        rep["build"] = {"frozen": False}
    elif what == "no checks":
        rep["checks"] = []
    assert probe.report_problems(rep, code, "1", "separate"), what


class _FalsePassExe:
    """A pretend packaged EXE whose report says passed although one detailed check failed (the review's synthetic false pass)."""

    def run_exe(self, exe, cwd, env, timeout):
        rep = _probe_report(env["EARTHTOSPACE_SELFTEST"], env["EARTHTOSPACE_SELFTEST_LAYOUT"])
        rep["checks"][1].update(ok=False, detail="Numba used another folder")
        Path(env["EARTHTOSPACE_SELFTEST_OUT"]).write_text(json.dumps(rep), encoding="utf-8")
        return 0


def test_the_probe_turns_the_synthetic_false_pass_into_a_fail(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / probe.EXE_NAME).write_bytes(b"exe")
    p = probe.Probe(Path("none"), tmp_path / "work", lambda *a: 0, _FalsePassExe().run_exe, 5.0)
    results = p.execute_portable(dist)
    assert [r["verdict"] for r in results] == ["FAIL"] * 3
    assert "1 of 8 checks failed although the summary says passed=True" in results[0]["reason"]


def test_the_required_check_names_are_the_self_test_s_own():
    src = (ROOT / "build" / "installer_selftest.py").read_text(encoding="utf-8")
    for n in probe.BASE_CHECKS + probe.FROZEN_CHECKS:
        assert f'"{n}"' in src, n
    assert 'f"user data layout is \'{want}\' (user data vs install folder)"' in src
    assert 'f"start {start}: save and load round trip keeps the state hash"' in src
