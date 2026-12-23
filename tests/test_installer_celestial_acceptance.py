"""Celestial metadata acceptance (installed-EXE matrix preparation): the self-test cases, the raw-pair proof, the external
file check and the CI driver. Kernel rows run only with the official files in two folders named by
EARTHTOSPACE_SKY_KERNEL_DIR and ETS_TEST_SKY_SATELLITE_DIR; the kernels are never in the repository."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import game.core  # noqa: F401 - import order (game.core before game.space/sky users)
from build import installer_selftest as st
from game.engine1.adapters import dated_sky as D
from game.sky import source_catalog as SC
from game.sky.provider import ENV_KERNEL_DIR, REQUIRED_FILES
from tools import ci_celestial_acceptance as ca
from tools import installed_metadata_pair_check as pc
from tools import sky_external_files_check as ef

ROOT = Path(__file__).resolve().parents[1]
KDIR, SDIR = os.environ.get(ENV_KERNEL_DIR, ""), os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")
needs_kernels = pytest.mark.skipif(not (KDIR and SDIR), reason="official kernels are external: set EARTHTOSPACE_SKY_KERNEL_DIR and ETS_TEST_SKY_SATELLITE_DIR")
DOC = ROOT / "docs/installer_celestial_acceptance_matrix.md"
PAIR = ("assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json")


@pytest.fixture
def clean_sky_env(monkeypatch):
    for k in (ENV_KERNEL_DIR, D.ENV_SATELLITES, D.ENV_SATELLITE_DIR):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _case(case: str):
    rep = st._Report()
    info = st._step_sky_case(rep, os.environ, case)
    return rep, info


# ------------------------------------------------------------------------------------------------ families and counts
def test_the_satellite_families_come_from_the_shipped_pair_and_place_each_moon_once():
    fam = st.satellite_families()
    assert {k: len(v) for k, v in fam.items()} == {"mar099.bsp": 2, "jup365.bsp": 4, "sat441.bsp": 7, "ura184_part-3.bsp": 5,
                                                   "nep098_part-1.bsp": 1}
    assert sorted(sum(fam.values(), ())) == sorted(D.SATELLITES)
    assert fam["nep098_part-1.bsp"] == ("triton",)


def test_base_count_is_the_providers_ten_bodies_and_full_is_twenty_nine():
    from game.sky.provider import BODIES

    assert st.BASE_BODIES == len(BODIES) == 10
    assert st.BASE_BODIES + len(D.SATELLITES) == 29


# ------------------------------------------------------------------------------------------------ cases without kernels
def test_case_none_shows_the_schematic_sky_the_setup_text_and_nothing_dated(clean_sky_env):
    rep, info = _case("none")
    assert rep.passed, rep.checks
    assert [d["dated_bodies"] for d in info["dates"]] == [0, 0, 0, 0]
    assert info["satellite_state"] == D.SAT_OFF and info["kernel_status"]["code"] == "DIR_NOT_SET"
    assert info["base_reason"] == "천체력 자료(JPL 커널) 폴더가 지정되지 않음"


def test_case_none_refuses_an_environment_with_a_kernel_folder(clean_sky_env, tmp_path):
    clean_sky_env.setenv(ENV_KERNEL_DIR, str(tmp_path))
    rep, info = _case("none")
    assert not rep.passed and "case none needs a clean environment" in rep.checks[-1]["detail"]


def test_an_empty_kernel_folder_names_all_four_files_and_never_dates_anything(clean_sky_env, tmp_path):
    clean_sky_env.setenv(ENV_KERNEL_DIR, str(tmp_path))
    rep, info = _case("base-missing:de440.bsp")
    assert not rep.passed  # all four are missing, not exactly de440.bsp: the case must say so
    assert info["kernel_status"]["files"] == {n: "MISSING" for n in REQUIRED_FILES}
    assert [d["dated_bodies"] for d in info["dates"]] == [0, 0, 0, 0]


@pytest.mark.parametrize("case", ["base:x", "full:x", "sat-missing:de440.bsp", "base-bad:jup365.bsp", "sat-missing", "pair-mismatch:x", "bogus"])
def test_unknown_or_malformed_cases_fail_with_the_list(clean_sky_env, case):
    rep = st._Report()
    st._step_sky_case(rep, os.environ, case)
    assert not rep.passed and "unknown case" in rep.checks[-1]["detail"]


def test_case_base_refuses_a_switched_on_environment(clean_sky_env, tmp_path):
    clean_sky_env.setenv(ENV_KERNEL_DIR, str(tmp_path))
    clean_sky_env.setenv(D.ENV_SATELLITES, "1")
    rep, _ = _case("base")
    assert not rep.passed and "checks the default (off)" in rep.checks[-1]["detail"]


def _altered_catalogue(tmp_path, monkeypatch):
    alt = tmp_path / "s32_source_catalog.json"
    alt.write_bytes(Path(SC.CATALOG_PATH).read_bytes() + b"\n")  # valid JSON, other SHA-256
    monkeypatch.setattr(SC, "CATALOG_PATH", alt)
    return alt


def test_an_altered_pair_is_refused_and_only_the_mismatch_case_accepts_that(clean_sky_env, tmp_path):
    _altered_catalogue(tmp_path, clean_sky_env)
    rep = st._Report()
    st._step_sky_metadata(rep)
    assert not rep.passed  # the normal check fails
    rep = st._Report()
    info = st._step_sky_metadata(rep, expect_pair=False)
    assert rep.passed and rep.checks[-1]["name"] == st.MISMATCH_CHECK and info["refused"]


def test_the_mismatch_case_fails_when_the_pair_is_intact(clean_sky_env):
    rep = st._Report()
    st._step_sky_metadata(rep, expect_pair=False)
    assert not rep.passed and "accepted the pair" in rep.checks[-1]["detail"]


def test_pair_mismatch_without_kernels_dates_nothing_and_needs_the_switch(clean_sky_env, tmp_path):
    _altered_catalogue(tmp_path, clean_sky_env)
    rep, info = _case("pair-mismatch")
    assert not rep.passed and "checks the switched-on path" in rep.checks[-1]["detail"]
    clean_sky_env.setenv(D.ENV_SATELLITES, "1")
    rep, info = _case("pair-mismatch")
    assert rep.passed, rep.checks
    assert info["base_present"] is False and [d["dated_bodies"] for d in info["dates"]] == [0, 0, 0, 0]


def test_the_bundle_check_of_the_mismatch_case_allows_only_the_pair(monkeypatch, tmp_path):
    (tmp_path / "STAGE_MANIFEST.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("build.numba_cache.resolve_app_root", lambda: tmp_path)
    monkeypatch.setattr(st, "install_root", lambda: tmp_path)  # R3: the manifest counts only next to the EXE (the install folder)
    for problems, ok in ((["changed: assets/sky/s32_source_catalog.json"], True), ([], False),
                         (["changed: assets/sky/s32_source_catalog.json", "changed: data/scenario_2035.json"], False),
                         (["missing: assets/sky/s32_ext_manifest.json"], False)):
        monkeypatch.setattr(st, "verify_bundle", lambda root, man, install_dir=None, p=problems: list(p))  # R2: + install_dir
        rep = st._Report()
        st._step_bundle(rep, altered_pair=True)
        assert rep.passed is ok, problems


# ------------------------------------------------------------------------------------------------ cases with real kernels
def _links(dst: Path, src: str, drop: str | None = None) -> Path:
    dst.mkdir()
    for p in Path(src).iterdir():
        if p.name != drop:
            (dst / p.name).symlink_to(p)
    return dst


@needs_kernels
def test_kernels_base_is_ten_on_four_dates_and_the_satellite_folder_alone_activates_nothing(clean_sky_env):
    clean_sky_env.setenv(ENV_KERNEL_DIR, KDIR)
    clean_sky_env.setenv(D.ENV_SATELLITE_DIR, SDIR)  # folder named, switch not set: default off
    rep, info = _case("base")
    assert rep.passed, rep.checks
    assert [d["dated_bodies"] for d in info["dates"]] == [10] * 4 and info["satellite_state"] == D.SAT_OFF


@needs_kernels
def test_kernels_full_is_twenty_nine_with_no_observed_label_and_is_the_same_on_reopen(clean_sky_env):
    for k, v in ((ENV_KERNEL_DIR, KDIR), (D.ENV_SATELLITE_DIR, SDIR), (D.ENV_SATELLITES, "1")):
        clean_sky_env.setenv(k, v)
    rep, a = _case("full")
    assert rep.passed, rep.checks
    assert [d["dated_bodies"] for d in a["dates"]] == [29] * 4
    assert all(set(d["evidence"]) <= {"fitted_unsplit", "predicted"} for d in a["dates"])
    rep, b = _case("full")
    assert rep.passed and b["report_text_sha256"] == a["report_text_sha256"] and b["dates"] == a["dates"]


@needs_kernels
def test_kernels_one_missing_satellite_family_hides_exactly_its_moons_with_the_reason(clean_sky_env, tmp_path):
    for k, v in ((ENV_KERNEL_DIR, KDIR), (D.ENV_SATELLITE_DIR, str(_links(tmp_path / "s", SDIR, "mar099.bsp"))), (D.ENV_SATELLITES, "1")):
        clean_sky_env.setenv(k, v)
    rep, info = _case("sat-missing:mar099.bsp")
    assert rep.passed, rep.checks
    assert [d["dated_bodies"] for d in info["dates"]] == [27] * 4
    assert set(info["dates"][0]["moon_reasons"]) == {"phobos", "deimos"}
    rep, _ = _case("sat-missing:sat441.bsp")  # a wrong expectation is not passed
    assert not rep.passed


@needs_kernels
def test_kernels_one_missing_base_file_names_exactly_that_file(clean_sky_env, tmp_path):
    clean_sky_env.setenv(ENV_KERNEL_DIR, str(_links(tmp_path / "k", KDIR, "moon_de440_250416.tf")))
    rep, info = _case("base-missing:moon_de440_250416.tf")
    assert rep.passed, rep.checks
    assert "moon_de440_250416.tf" in info["base_reason"] and [d["dated_bodies"] for d in info["dates"]] == [0] * 4


@needs_kernels
def test_kernels_pair_mismatch_keeps_the_ten_base_bodies_and_refuses_every_moon(clean_sky_env, tmp_path):
    _altered_catalogue(tmp_path, clean_sky_env)
    for k, v in ((ENV_KERNEL_DIR, KDIR), (D.ENV_SATELLITE_DIR, SDIR), (D.ENV_SATELLITES, "1")):
        clean_sky_env.setenv(k, v)
    rep, info = _case("pair-mismatch")
    assert rep.passed, rep.checks
    assert info["satellite_state"] == D.SAT_FAILED and [d["dated_bodies"] for d in info["dates"]] == [10] * 4


# ------------------------------------------------------------------------------------------------ external files
def test_the_external_files_are_nine_with_the_exact_total_and_their_official_links():
    files = ef.needed()
    assert len(files) == ef.EXPECTED_COUNT == 9
    assert sum(f["bytes"] for f in files) == ef.EXPECTED_BYTES == 4_367_286_448
    assert [f["file"] for f in files if f["family"] == "base"] == list(REQUIRED_FILES)
    assert sorted(f["file"] for f in files if f["family"] == "satellite") == sorted(D.SATELLITE_FILES)
    assert all(f["url"].startswith(("https://naif.jpl.nasa.gov/", "https://ssd.jpl.nasa.gov/")) for f in files)
    assert sum(f["bytes"] for f in files if f["family"] == "base") == 132_814_000


def test_the_external_file_check_reports_missing_and_wrong_size_without_a_folder_path(tmp_path, capsys):
    base, sat = tmp_path / "기본 base", tmp_path / "sat"
    base.mkdir()
    sat.mkdir()
    (base / "de440.bsp").write_bytes(b"short")
    assert ef.main(["--base", str(base), "--satellites", str(sat), "--json", str(tmp_path / "r.json")]) == 1
    out = capsys.readouterr().out
    assert str(tmp_path) not in out and "정상 0/9개" in out
    rows = {r["file"]: r["state"] for r in json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["files"]}
    assert rows["de440.bsp"] == "wrong_size" and rows["jup365.bsp"] == "missing"


@needs_kernels
def test_the_external_file_check_passes_all_nine_on_the_official_files():
    assert ef.main(["--base", KDIR, "--satellites", SDIR]) == 0


# ------------------------------------------------------------------------------------------------ raw pair proof
def _git(*a: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True, check=True).stdout.strip()


def _fake_install(tmp_path: Path, commit: str = "HEAD") -> Path:
    """An install-shaped folder built by the real stager from the commit (acceptance R2: the pair proof also checks the whole
    STAGE_MANIFEST: totals, tree hash, source_tree and the exact expected file set)."""
    from tools import stage_release_assets as sa

    sha = _git("rev-parse", commit)
    inst = tmp_path / "설치 install"
    stage = tmp_path / "stage"
    sa.stage(stage, sha, sa.POLICY_PATH, strict=True)
    shutil.copytree(stage, inst / "_internal")
    (inst / "_internal" / "STAGE_MANIFEST.json").replace(inst / "STAGE_MANIFEST.json")
    return inst


def test_the_pair_proof_accepts_the_exact_committed_bytes(tmp_path):
    res = pc.check(_fake_install(tmp_path))
    assert res["problems"] == [], res
    for rel in PAIR:
        r = res["files"][rel]
        assert r["blob"] == r["committed_blob"] == _git("rev-parse", f"HEAD:{rel}")
        assert r["sha256"] == r["policy_pin"] == r["stage_manifest_sha256"]


@pytest.mark.parametrize("mutate, expect", [
    ("crlf", "installed bytes are not the committed blob"),
    ("reserialise", "installed bytes are not the committed blob"),
    ("bom", "CRLF 0 / BOM True"),
    ("stage_commit", "is not the commit"),
    ("no_stage", "STAGE_MANIFEST.json not found"),
])
def test_the_pair_proof_refuses_any_other_bytes_or_record(tmp_path, mutate, expect):
    inst = _fake_install(tmp_path)
    cat, man = inst / "_internal" / PAIR[0], inst / "_internal" / PAIR[1]
    if mutate == "crlf":
        man.write_bytes(man.read_bytes().replace(b"\n", b"\r\n"))
    elif mutate == "reserialise":  # the same JSON value, other bytes
        cat.write_text(json.dumps(json.loads(cat.read_bytes()), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    elif mutate == "bom":
        man.write_bytes(b"\xef\xbb\xbf" + man.read_bytes())
    elif mutate == "stage_commit":
        sm = json.loads((inst / "STAGE_MANIFEST.json").read_text(encoding="utf-8"))
        sm["source_commit"] = "0" * 40
        (inst / "STAGE_MANIFEST.json").write_text(json.dumps(sm), encoding="utf-8")
    elif mutate == "no_stage":
        (inst / "STAGE_MANIFEST.json").unlink()
    res = pc.check(inst)
    assert any(expect in p for p in res["problems"]), res["problems"]


def test_the_pair_proof_cli_exit_codes(tmp_path):
    inst = _fake_install(tmp_path)
    assert pc.main([str(inst)]) == 0
    assert pc.main([str(tmp_path / "nothing")]) == 2
    (inst / "_internal" / PAIR[0]).write_bytes(b"{}")
    assert pc.main([str(inst)]) == 1


# ------------------------------------------------------------------------------------------------ CI and documents
def test_the_ci_driver_strips_every_dated_sky_variable(monkeypatch):
    monkeypatch.setenv(ENV_KERNEL_DIR, "x")
    monkeypatch.setenv(D.ENV_SATELLITES, "1")
    monkeypatch.setenv("NUMBA_CACHE_DIR", "y")
    env = ca.clean_env({"A": "1"})
    assert not any(k.startswith("EARTHTOSPACE_SKY_") for k in env) and "NUMBA_CACHE_DIR" not in env and env["A"] == "1"
    assert len(ca.KERNEL_NAMES) == 9 and set(ca.KERNEL_NAMES) == {f["file"] for f in ef.needed()}


def test_the_installer_ci_runs_the_acceptance_rows_on_the_package_and_the_installer():
    ci = (ROOT / ".github/workflows/installer-foundation.yml").read_text(encoding="utf-8")
    assert "tools/ci_celestial_acceptance.py --dist dist/stable_app --out reports" in ci
    assert "tools/ci_celestial_acceptance.py --setup dist/EarthtoSpace_Setup_1.0.0-candidate.0.exe --out reports" in ci
    assert "tools/installed_metadata_pair_check.py dist/stable_app" in ci
    assert ci.count("tests/test_installer_celestial_acceptance.py") == 2


def test_the_new_tools_never_download():
    for rel in ("tools/sky_external_files_check.py", "tools/installed_metadata_pair_check.py", "tools/ci_celestial_acceptance.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for bad in ("urllib.request", "urlopen", "requests", "http.client", "socket", "curl ", "Invoke-WebRequest"):
            assert bad not in text, (rel, bad)


def test_the_matrix_document_lists_every_case_and_the_numbers():
    text = DOC.read_text(encoding="utf-8")
    for must in ("none", "base", "full", "sat-missing:", "sat-rejected:", "base-missing:", "base-bad:", "pair-mismatch",
                 "4,367,286,448", "132,814,000", "4,234,472,448", "10", "29", "D:\\", "EARTHTOSPACE_SKY_KERNEL_DIR",
                 "EARTHTOSPACE_SKY_SATELLITE_DIR", "EARTHTOSPACE_SKY_SATELLITES", "git hash-object --no-filters",
                 "unins000.exe", "NOT_RUN"):
        assert must in text, must
    assert "C:\\" not in text  # D: only
