"""M5-D Pluto/Charon P1 R2: explicit Pluto-system rows of the installed-EXE acceptance matrix.

The rows none / base / full / sat-missing / sat-rejected / base-missing / base-bad / pair-mismatch keep their numbers (0 / 10 /
29 / 25..27 / 0 / 10) and their checks; they now FAIL when the Pluto switch is on (the 29 is never silently replaced by 31).
New rows: pluto-base 12, pluto-full 31, pluto-sat-missing|rejected:<file> 31 minus that file's moons (jup365.bsp: 27),
pluto-missing / pluto-rejected 29 with no empty orbit line and no Pluto target in the overview.

tests/data/pluto_r2_sky_cases.json holds the sky_case sections of the six new rows, written by the self-test step from this
checkout's source with the official files on a developer machine (counts, states and texts only; no file bytes, no folder
path). They are replayed here through tools/ci_celestial_acceptance.py inside a real frozen "full" report of the R2 set
(its build identity is kept; only the case and the sky section change). Rows on the official files themselves need them and
are skipped without (NOT_RUN in CI).
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from build import installer_selftest as st
from game.engine1.adapters import dated_sky as D
from game.sky import source_catalog as SC
from game.sky.provider import ENV_KERNEL_DIR
from tools import ci_celestial_acceptance as ca

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests" / "data" / "pluto_r2_sky_cases.json").read_text(encoding="utf-8"))["cases"]
R2 = ROOT / "tests" / "data" / "acceptance_r2_reports"
META = json.loads((R2 / "meta.json").read_text(encoding="utf-8"))
FULL = next(n for n in sorted(META) if not n.startswith("_") and META[n]["case"] == "full")
EXPECT = {"pluto-base": 12, "pluto-full": 31, "pluto-sat-missing:jup365.bsp": 27, "pluto-sat-rejected:jup365.bsp": 27,
          "pluto-missing": 29, "pluto-rejected": 29}


@pytest.fixture
def clean_sky_env(monkeypatch):
    for k in (ENV_KERNEL_DIR, D.ENV_SATELLITES, D.ENV_SATELLITE_DIR, D.ENV_PLUTO, D.ENV_PLUTO_DIR):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _case(case: str):
    rep = st._Report()
    return rep, st._step_sky_case(rep, os.environ, case)


def _report(case: str, sky: dict) -> tuple[dict, dict]:
    """The frozen full report of the R2 set, turned into a report of ``case`` with the given sky section."""
    rep = json.loads((R2 / f"{FULL}.json").read_text(encoding="utf-8"))
    rep["requested_sky_case"] = case
    rep["sky_case"] = sky
    for c in rep["checks"]:
        if c["name"] == "sky acceptance case full":
            c["name"] = f"sky acceptance case {case}"
    return rep, META[FULL]


def _eval(case: str, sky: dict) -> list[str]:
    rep, m = _report(case, sky)
    problems, _ = ca.evaluate(rep, case, nonce=m["nonce"], exe_sha256=m["exe_sha256"], commit=m["commit"], code=m.get("exit", 0))
    return problems


# ------------------------------------------------------------------------------------------------- the case list
def test_the_old_rows_are_all_still_there_and_the_pluto_rows_are_separate():
    old = ("none", "base", "full", "sat-missing:<file>", "sat-rejected:<file>", "base-missing:<file>", "base-bad:<file>",
           "pair-mismatch")
    assert st.SKY_CASES[:8] == old
    assert set(st.SKY_CASES[8:]) == {"pluto-base", "pluto-full", "pluto-sat-missing:<file>", "pluto-sat-rejected:<file>",
                                     "pluto-missing", "pluto-rejected"}
    assert st.BASE_BODIES == 10 and len(D.SATELLITES) == 19 and st.PLUTO_BODIES == len(D.PLUTO_SYSTEM) == 2


def test_the_pinned_pluto_words_are_the_committed_catalogue():
    cat = SC.load()
    for b in D.PLUTO_SYSTEM:
        body = SC.body(cat, b)
        for i, day in enumerate(st.SKY_DATE_LABELS):
            assert SC.position_evidence(body, day) == st.SKY_EXPECTED_PLUTO[b][i]
            first_fit = min(s["from"] for s in body["orbit"]["spans"] if s["evidence"] in ("observed", "fitted_unsplit"))
            assert (day < first_fit) == (st.SKY_PLUTO_WORDING[i] == "backward")


@pytest.mark.parametrize("case", ["pluto-base:jup365.bsp", "pluto-missing:plu060.bsp", "pluto-sat-missing",
                                  "pluto-sat-missing:plu060.bsp", "pluto-anything"])
def test_malformed_pluto_cases_fail_with_the_list(clean_sky_env, case):
    rep, _ = _case(case)
    assert not rep.passed and "pluto-full" in rep.checks[-1]["detail"]


# --------------------------------------------------------------------- the 29 path stays: no silent 29 -> 31
@pytest.mark.parametrize("case", ["none", "pair-mismatch"])
def test_an_old_row_refuses_the_pluto_switch_on(clean_sky_env, case):
    clean_sky_env.setenv(D.ENV_PLUTO, "1")
    if case == "pair-mismatch":
        clean_sky_env.setenv(D.ENV_SATELLITES, "1")
    rep, info = _case(case)
    assert not rep.passed and f"{D.ENV_PLUTO} is on: case {case}" in rep.checks[-1]["detail"]
    assert "pluto" not in info  # the old rows' report fields are the same as before


def test_an_old_row_without_the_switch_has_the_same_fields_as_before(clean_sky_env):
    rep, info = _case("none")
    assert rep.passed, rep.checks
    assert set(info) == ca.SKY_CASE_KEYS


def test_a_pluto_row_without_kernels_or_switch_fails(clean_sky_env):
    rep, info = _case("pluto-full")
    every = " ".join(info["problems"])  # the check detail is cut at 600 characters; the list is whole
    assert not rep.passed and f"{D.ENV_PLUTO} is off" in every and "no verified base set" in every
    assert info["pluto"]["state"] == D.SAT_OFF and [d["dated_bodies"] for d in info["dates"]] == [0] * 4


# ------------------------------------------------------------- the six rows recorded on the official files, replayed
@pytest.mark.parametrize("case", sorted(EXPECT))
def test_each_recorded_pluto_row_replays_as_valid_evidence(case):
    sky = CASES[case]
    assert sky["case"] == case and [d["dated_bodies"] for d in sky["dates"]] == [EXPECT[case]] * 4
    assert _eval(case, sky) == []


def test_the_recorded_rows_show_the_r2_overview_and_wording():
    for case, sky in CASES.items():
        ok = case not in ("pluto-missing", "pluto-rejected")
        for i, r in enumerate(sky["pluto"]["dates"]):
            assert r["overview"]["orbit_lines"] == 8 + ok and r["overview"]["shortest_line"] >= 2
            assert r["overview"]["pluto_target"] is ok and r["overview"]["pluto_marker"] is ok
            assert r["wording"] == ({b: st.SKY_PLUTO_WORDING[i] for b in D.PLUTO_SYSTEM} if ok else {})


def _set(path):
    def f(sky):
        *head, last = path
        x = sky
        for k in head:
            x = x[k]
        x[last] = f.value
    return f


MUTATIONS = {
    "31 reported as 29": ("pluto-full", ("dates", 0, "dated_bodies"), 29),
    "29 reported as 31 on a missing file": ("pluto-missing", ("dates", 2, "dated_bodies"), 31),
    "an empty orbit line": ("pluto-missing", ("pluto", "dates", 1, "overview", "shortest_line"), 0),
    "an extra orbit line": ("pluto-missing", ("pluto", "dates", 1, "overview", "orbit_lines"), 9),
    "Pluto a target without a place": ("pluto-missing", ("pluto", "dates", 3, "overview", "pluto_target"), True),
    "1836 called a forecast": ("pluto-full", ("pluto", "dates", 0, "wording", "pluto"), "forecast"),
    "2035 called backward": ("pluto-base", ("pluto", "dates", 2, "wording", "charon"), "backward"),
    "plu060 state other": ("pluto-full", ("pluto", "state"), D.SAT_FAILED),
    "plu060 file missing in a full row": ("pluto-full", ("pluto", "files", "plu060.bsp"), "missing"),
    "a wrong reason": ("pluto-rejected", ("pluto", "dates", 0, "reasons", "charon"), "plu060 파일 없음"),
    "switch off": ("pluto-base", ("pluto", "switch"), False),
}


@pytest.mark.parametrize("what", sorted(MUTATIONS))
def test_any_altered_field_of_a_recorded_pluto_row_is_refused(what):
    case, path, value = MUTATIONS[what]
    sky = copy.deepcopy(CASES[case])
    f = _set(path)
    f.value = value
    f(sky)
    assert _eval(case, sky) != [], what


def test_a_pluto_row_without_its_section_or_with_an_extra_field_is_refused():
    sky = copy.deepcopy(CASES["pluto-full"])
    del sky["pluto"]
    assert any("sky_case fields" in p or "pluto section" in p for p in _eval("pluto-full", sky))
    sky = copy.deepcopy(CASES["pluto-full"])
    sky["pluto"]["extra"] = 1
    assert _eval("pluto-full", sky) != []
    assert _eval("full", copy.deepcopy(CASES["pluto-full"])) != []  # a 31 row never passes as the 29 row


# ------------------------------------------------------------------------- on the official files (NOT_RUN in CI)
KDIR, SDIR = os.environ.get(ENV_KERNEL_DIR, ""), os.environ.get("ETS_TEST_SKY_SATELLITE_DIR", "")
PDIR = os.environ.get("ETS_TEST_SKY_PLUTO_DIR", "")
real = pytest.mark.skipif(not (KDIR and SDIR and PDIR), reason="the official DE440 set, the five satellite kernels and "
                          "plu060.bsp are not in the repository: the pluto rows on the real files are NOT checked here (NOT_RUN)")


@real
@pytest.mark.parametrize("case, sats, pdir", [("pluto-base", False, True), ("pluto-full", True, True),
                                              ("pluto-missing", True, False)])
def test_real_files_pluto_rows(clean_sky_env, tmp_path, case, sats, pdir):
    clean_sky_env.setenv(ENV_KERNEL_DIR, KDIR)
    clean_sky_env.setenv(D.ENV_PLUTO, "1")
    clean_sky_env.setenv(D.ENV_PLUTO_DIR, PDIR if pdir else str(tmp_path))  # an empty folder: plu060.bsp missing
    if sats:
        clean_sky_env.setenv(D.ENV_SATELLITES, "1")
        clean_sky_env.setenv(D.ENV_SATELLITE_DIR, SDIR)
    rep, info = _case(case)
    assert rep.passed, rep.checks
    assert [d["dated_bodies"] for d in info["dates"]] == [EXPECT[case]] * 4
    assert _eval(case, info) == []
