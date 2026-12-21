"""ETS-M46-1836-APPLY-PREVIEW-R2-POP-ONLY: population-only offline preview (tools/m46_1836_apply_preview_r2.py).

Pins: A is the stock scenario of main; B changes only the named POP cohort sizes (largest remainder, IDs and shares
kept, exact sums) and every other scenario and SimState field is identical; the existing generator ("naive B")
breaks facilities, IDs, stockpiles, treasury and target sums; facilities and resources (C) are compared, never
applied; outputs rebuild byte for byte (line endings ignored) and nothing in the game reads them.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from game.core.engine import SimulationCore  # noqa: F401  (load the engine first: avoids the tech import cycle)

ROOT = Path(__file__).resolve().parents[1]
MAIN_SHA = "076abb03adca877be5f9eaeb99dd3d5925be3b62"
RUNTIME = ("data/scenario_1836.json", "data/history/1836/countries.json", "data/history/1836/resource_deposits.json")


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ap2 = _load("m46_1836_apply_preview_r2", "tools/m46_1836_apply_preview_r2.py")


def _sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def built():
    before = {r: _sha(r) for r in RUNTIME}
    summary, details = ap2.build_summary(ROOT)
    after = {r: _sha(r) for r in RUNTIME}
    return summary, details, before, after


@pytest.fixture(scope="module")
def summary(built):
    return built[0]


# ------------------------------------------------------------------------------------------------ rebuild / line endings
def test_committed_summary_and_table_are_rebuilt(built):
    summary, details, _, _ = built
    assert ap2._norm((ROOT / ap2.SUMMARY_PATH).read_bytes().decode("utf-8")) == ap2.dumps(summary)
    assert ap2._norm((ROOT / ap2.TABLE_PATH).read_bytes().decode("utf-8")) == ap2.table(summary, details)


def test_rebuild_is_deterministic(built):
    summary, details, _, _ = built
    again, again_d = ap2.build_summary(ROOT)
    assert ap2.dumps(again) == ap2.dumps(summary) and ap2.table(again, again_d) == ap2.table(summary, details)
    wda = _load("wda_t", "tools/m46_world_data_audit.py")
    assert summary["summary_sha256"] == wda.canonical_sha({k: v for k, v in summary.items() if k != "summary_sha256"})


def test_check_passes_and_accepts_windows_line_endings(monkeypatch):
    assert ap2.check(ROOT) == []
    real = Path.read_bytes
    crlf = {ROOT / ap2.SUMMARY_PATH, ROOT / ap2.TABLE_PATH}

    def read_bytes(self):
        data = real(self)
        return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") if self in crlf else data

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert b"\r\n" in (ROOT / ap2.TABLE_PATH).read_bytes()
    assert ap2.check(ROOT) == []


def test_check_reports_hand_edits(monkeypatch):
    real = Path.read_bytes

    def edited(target, old, new):
        def read_bytes(self):
            data = real(self)
            return data.replace(old, new, 1) if self == ROOT / target else data
        return read_bytes

    monkeypatch.setattr(Path, "read_bytes", edited(ap2.SUMMARY_PATH, b"374099", b"374100"))
    assert any("R2 요약" in p for p in ap2.check(ROOT))
    monkeypatch.setattr(Path, "read_bytes", edited(ap2.TABLE_PATH, "사료 대기".encode(), "적용".encode()))
    assert any("R2 표" in p for p in ap2.check(ROOT))


def test_runtime_hashes_ignore_line_endings(built):
    wda = _load("wda_t2", "tools/m46_world_data_audit.py")
    base = json.loads((ROOT / "data/history/1836/apply_preview/baseline.json").read_text(encoding="utf-8"))
    for rel in RUNTIME:
        text = (ROOT / rel).read_bytes().decode("utf-8")
        assert wda.canonical_sha(json.loads(text.replace("\n", "\r\n"))) == base["runtime_files"][rel]


def test_outputs_are_written_with_lf_and_utf8():
    for rel in (ap2.SUMMARY_PATH, ap2.TABLE_PATH):
        data = (ROOT / rel).read_bytes()
        if b"\r\n" in data:  # a Windows autocrlf checkout: the check above normalizes it
            data = data.replace(b"\r\n", b"\n")
        assert data.endswith(b"\n") and b"\r" not in data
        data.decode("utf-8")


# ------------------------------------------------------------------------------------------------ no application
def test_build_writes_nothing_and_runtime_equals_main(built, summary):
    _, _, before, after = built
    assert before == after
    wda = _load("wda_t3", "tools/m46_world_data_audit.py")
    for rel, want in summary["baseline"]["runtime_files"].items():
        assert wda.canonical_sha(json.loads((ROOT / rel).read_text(encoding="utf-8"))) == want
    assert summary["baseline"]["main_sha"] == MAIN_SHA


def _git_diff(base: str, paths: list[str]) -> str:
    if shutil.which("git") is None:
        pytest.skip("git 없음")
    if subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=ROOT, capture_output=True).returncode:
        pytest.skip(f"{base[:7]} 커밋이 이 체크아웃에 없음")
    res = subprocess.run(["git", "diff", "--name-only", base, "--", *paths], cwd=ROOT, capture_output=True, text=True)
    assert res.returncode == 0
    return res.stdout.strip()


def test_runtime_and_game_code_unchanged_from_main_in_git():
    """Working tree vs main: game code, entry points, operating initial values and the generator are main's."""
    assert _git_diff(MAIN_SHA, ["game", "build", "data/scenario_1836.json", "data/scenario_1957.json",
                                "data/scenario_2035.json", "data/m1_scenario.json", "data/history/1836/countries.json",
                                "data/history/1836/resource_deposits.json", "data/history/1836/owners.json",
                                "data/history/1836/pop_v2.json", "tools/build_scenario_1836.py",
                                "tools/run_headless.py"]) == ""


def test_audit_join_inputs_and_gitattributes_unchanged_from_r4_in_git():
    """Working tree vs the reviewed audit R4: the join, its inputs and .gitattributes are R4's."""
    assert _git_diff("e0640cdb48be4880dc0aecb8818f453c3a2f380c",
                     ["data/history/1836/world_audit", ".gitattributes", "tools/m46_world_data_audit.py"]) == ""


def test_summary_holds_no_applicable_scenario_data(summary):
    text = ap2.dumps(summary)
    for key in ('"regions"', '"pops"', '"buildings"', '"stockpiles"', '"countries"'):
        assert key not in text, key
    assert all("cohorts" not in v for v in summary["memory_b"]["per_state"].values())


def test_game_does_not_read_r2_outputs():
    for base in ("game", "build"):
        for p in (ROOT / base).rglob("*.py"):
            text = p.read_text(encoding="utf-8")
            assert "apply_preview" not in text and "m46_1836_apply_preview_r2" not in text, p


# ------------------------------------------------------------------------------------------------ rules
def test_redistribute_exact_sum_ties_and_holds():
    sizes, hold = ap2.redistribute([(5, 1), (3, 1), (9, 1)], 105, 100)  # 105 over 3 equal cohorts
    assert hold is None and sum(sizes) == 105 and sizes == [35, 35, 35]
    sizes, _ = ap2.redistribute([(5, 1), (3, 1), (9, 1)], 101, 100)  # 101 = 33*3 + 2: ties to the two smallest ids
    assert sizes == [34, 34, 33]
    # order of the input does not change who gets what
    a, _ = ap2.redistribute([(1, 7), (2, 13), (3, 80)], 1000 + 7, 100)
    b, _ = ap2.redistribute([(3, 80), (1, 7), (2, 13)], 1000 + 7, 100)
    assert dict(zip((1, 2, 3), a)) == dict(zip((3, 1, 2), b))
    assert ap2.redistribute([(1, 1), (2, 999)], 150, 100) == (None, "min_cohort")
    assert ap2.redistribute([(1, 50), (2, 50)], 99, 100) == (None, "below_min_units")
    assert ap2.redistribute([(1, 50), (1, 50)], 200, 100) == (None, "duplicate_pop_id")
    assert ap2.redistribute([], 200, 100) == (None, "no_cohorts")
    assert ap2.redistribute([(1, 0), (2, 0)], 200, 100) == (None, "no_people")
    sizes, _ = ap2.redistribute([(1, 0), (2, 100)], 150, 100)  # an empty cohort stays empty
    assert sizes == [0, 150]


def test_rounding_records_keep_every_rule_apart():
    nf = ap2.rounding_record(73705, 10, 7000)
    assert (nf["units_floor"], nf["units_half_up"], nf["units_generator_rule"]) == (7370, 7371, 7370)
    assert nf["half_up_differs_from_generator"] is True and nf["target_people"] == 73710 and nf["rounding_people"] == 5
    assert nf["thousands"] == "73.705"
    uc = ap2.rounding_record(374099, 10, 37000)
    assert (uc["units_floor"], uc["units_half_up"], uc["units_generator_rule"]) == (37409, 37410, 37410)
    assert uc["target_people"] == 374100 and uc["rounding_people"] == 1
    bo = ap2.rounding_record(108538, 10, 10000)
    assert (bo["units_floor"], bo["units_half_up"], bo["target_people"]) == (10853, 10854, 108540)


def test_population_policy(summary):
    rows = {r["state_code"]: r for r in summary["population_policy"]}
    dec = {c: r["decision"] for c, r in rows.items()}
    assert dec == {"hist1836.FRA_BOURBON": ap2.MEMORY_B, "hist1836.GBR_UPPER_CANADA": ap2.MEMORY_B,
                   "hist1836.GBR_NEWFOUNDLAND": ap2.MEMORY_B, "hist1836.GBR_MALACCA": ap2.SOURCE_PENDING,
                   "hist1836.GBR_MAURITIUS": ap2.SOURCE_PENDING, "hist1836.GBR_SINGAPORE": ap2.NO_CHANGE}
    assert rows["hist1836.FRA_BOURBON"]["rounding"]["people"] == 108538
    assert rows["hist1836.FRA_BOURBON"]["basis"] == "approved_year_end_proxy"
    assert rows["hist1836.GBR_UPPER_CANADA"]["raw_minus_r1_candidate"] == 99
    assert rows["hist1836.GBR_NEWFOUNDLAND"]["raw_minus_r1_candidate"] == 5
    assert rows["hist1836.GBR_UPPER_CANADA"]["r2_minus_r1_target_people"] == 100
    assert rows["hist1836.GBR_NEWFOUNDLAND"]["r2_minus_r1_target_people"] == 10
    for c in ("hist1836.GBR_MALACCA", "hist1836.GBR_MAURITIUS", "hist1836.GBR_SINGAPORE"):
        assert "raw_minus_r1_candidate" not in rows[c]
    assert rows["hist1836.GBR_SINGAPORE"]["r1_candidate"] == rows["hist1836.GBR_SINGAPORE"]["stock_people"]
    for r in rows.values():
        assert r["source_url"].startswith("https://")


def test_status_counts_india_and_holds(summary, built):
    details = built[1]
    assert summary["population_status_counts"] == {"memory_b": 3, "no_change_equals_stock": 1,
                                                   "no_expansion_recommendation": 135, "source_pending": 2,
                                                   "user_judgment": 37}
    assert summary["population_holds_in_table"] == 0 and summary["population_holds_world"] == 42
    ig = summary["india_grid"]
    assert ig["states"] == 15 and ig["all_grid"] is True
    assert ig["recommendation"] == "none_without_raw_cell_and_region_total_check"
    for r in details["status_rows"]:
        if r["india"]:
            assert r["r2_status"] == ap2.NO_RECOMMENDATION
    assert len(details["status_rows"]) == 178


# ------------------------------------------------------------------------------------------------ memory B
def test_memory_b_changes_only_named_pop_sizes(summary):
    mb = summary["memory_b"]
    assert mb["a_equals_stock"] is True
    assert mb["a_canonical_sha256"] == summary["baseline"]["runtime_files"]["data/scenario_1836.json"]
    assert mb["stock_state_hash"] == mb["a_state_hash"] != mb["b_state_hash"]
    assert mb["states_applied"] == ["hist1836.FRA_BOURBON", "hist1836.GBR_NEWFOUNDLAND", "hist1836.GBR_UPPER_CANADA"]
    assert mb["states_held"] == {}
    assert mb["scenario_only_expected_paths"] is True and mb["scenario_paths_changed"] == mb["scenario_paths_expected"] == 37
    assert mb["simstate_fields_changed"] == ["pop_size"]
    assert mb["simstate_pop_ids_changed"] == mb["simstate_pop_ids_expected"] and len(mb["simstate_pop_ids_changed"]) == 37
    assert all(mb["named_fields_unchanged"].values()) and set(mb["named_fields_unchanged"]) == set(ap2.NAMED_STATE_FIELDS)
    assert mb["money_a"] == mb["money_b"]
    e = mb["effects"]
    assert e["facility_count_changes"] == [] and e["states_facility_ids_changed"] == 0
    assert e["states_facility_owner_or_level_changed"] == 0 and e["states_stockpiles_changed"] == []
    assert e["states_pop_ids_changed"] == [] and e["states_pop_cash_changed"] == [] and e["country_fields_changed"] == []
    assert e["target_sum_mismatch"] == {} and e["paths_changed_outside_target_pop_sizes"] == 0
    assert mb["region_units"] == {"hist1836.FRA_BOURBON": {"a_units": 10000, "b_units": 10854},
                                  "hist1836.GBR_NEWFOUNDLAND": {"a_units": 7000, "b_units": 7371},
                                  "hist1836.GBR_UPPER_CANADA": {"a_units": 37000, "b_units": 37410}}


def test_memory_b_cohorts_keep_ids_and_shares(built):
    details = built[1]
    stock = json.loads((ROOT / "data/scenario_1836.json").read_text(encoding="utf-8"))
    by_code = {r["code"]: r for r in stock["regions"]}
    for code, res in details["cohorts"].items():
        assert [c["pop_id"] for c in res["cohorts"]] == [p["id"] for p in by_code[code]["pops"]]
        assert [c["before"] for c in res["cohorts"]] == [p["size"] for p in by_code[code]["pops"]]
        assert sum(c["after"] for c in res["cohorts"]) == res["target_units"] == res["after_units"]
        assert all(c["after"] >= 1 for c in res["cohorts"])
        for c in res["cohorts"]:  # largest remainder: each cohort within one unit of its exact quota
            assert abs(c["after"] - res["target_units"] * c["share_before"]) < 1
        assert res["max_share_shift"] < 1 / res["target_units"]
        assert res["cash_total_unchanged"] == pytest.approx(sum(p["cash"] for p in by_code[code]["pops"]))


def test_hold_when_minimum_cohort_cannot_be_kept():
    stock = json.loads((ROOT / "data/scenario_1836.json").read_text(encoding="utf-8"))
    b, res = ap2.apply_cohorts(stock, {"hist1836.GBR_NEWFOUNDLAND": 105}, 100)  # 11 cohorts, one of 21 units in 7,000
    assert res["hist1836.GBR_NEWFOUNDLAND"]["hold"] == "min_cohort"
    assert ap2.deep_diff(stock, b) == []  # a held state is left as it was
    b, res = ap2.apply_cohorts(stock, {"hist1836.GBR_NEWFOUNDLAND": 50}, 100)
    assert res["hist1836.GBR_NEWFOUNDLAND"]["hold"] == "below_min_units" and ap2.deep_diff(stock, b) == []


def test_state_field_diff_sees_any_field():
    from types import SimpleNamespace

    import numpy as np

    a = SimpleNamespace(x=np.array([1.0, np.nan]), d={"k": [1, 2]}, s="a")
    b = SimpleNamespace(x=np.array([1.0, np.nan]), d={"k": [1, 2]}, s="a")
    assert ap2.state_field_diff(a, b) == []
    b.d["k"][1] = 3
    b.x = np.array([1.0, 2.0])
    assert ap2.state_field_diff(a, b) == ["d", "x"]
    b2 = SimpleNamespace(x=a.x.astype(np.float32), d=a.d, s="a")
    assert ap2.state_field_diff(a, b2) == ["x"]


# ------------------------------------------------------------------------------------------------ naive B contrast
def test_naive_generator_reproduces_the_reviewed_breakage(summary):
    n = summary["naive_contrast"]["r1_minimal_set"]["naive_generator"]
    assert n["facility_count_changes"] == [{"state_code": "hist1836.GBR_MAURITIUS", "before": 5, "after": 3}]
    assert n["states_facility_ids_changed"] == 75
    assert n["states_stockpiles_changed"] == sorted("hist1836." + c for c in (
        "FRA_BOURBON", "GBR_MALACCA", "GBR_MAURITIUS", "GBR_NEWFOUNDLAND", "GBR_UPPER_CANADA"))
    assert n["target_sum_mismatch"] == {"hist1836.GBR_MALACCA": 1, "hist1836.GBR_NEWFOUNDLAND": -1}
    assert n["country_fields_changed"] == ["FRA.investment_pool", "FRA.treasury", "GBR.investment_pool", "GBR.treasury"]
    assert n["paths_changed_outside_target_pop_sizes"] > 0
    r2n = summary["naive_contrast"]["r2_memory_b_set"]["naive_generator"]
    assert r2n["target_sum_mismatch"] and r2n["country_fields_changed"] and r2n["states_stockpiles_changed"]


def test_cohort_method_on_the_same_inputs_changes_nothing_else(summary):
    for name in ("r1_minimal_set", "r2_memory_b_set"):
        c = summary["naive_contrast"][name]["cohort_method"]
        assert c["facility_count_changes"] == [] and c["states_facility_ids_changed"] == 0
        assert c["states_stockpiles_changed"] == [] and c["country_fields_changed"] == []
        assert c["target_sum_mismatch"] == {} and c["paths_changed_outside_target_pop_sizes"] == 0
        assert c["states_pop_ids_changed"] == [] and c["states_pop_cash_changed"] == [] and c["held"] == {}


# ------------------------------------------------------------------------------------------------ C
def test_facilities_and_resources_are_compared_not_applied(summary):
    c = summary["facilities_resources_c"]
    assert c["approved_range"] is False
    pairs = {(f["state_code"], f["key"]): f for f in c["new_facility_pairs"]}
    de = pairs[("hist1836.USA_DELAWARE", "building.earth_hitech_fab")]
    assert de["r1_tier"] == "minimal" and de["r2_status"] == "pending" and de["r2_reason"] == "facility_type_unconfirmed"
    assert de["gdp_basis"] == "gdp_1836" and de["gdp_role"] == "quantity_auxiliary_only" and de["after"] == 0
    d = de["runtime_definition"]
    assert len(d) == 1 and set(d[0]["inputs_per_level"]) == {"goods.coal", "goods.iron"}
    assert set(d[0]["outputs_per_level"]) == {"goods.clothes", "goods.pharmaceuticals"}
    assert {e["date"] for e in de["evidence"]} >= {"1831", "1840"}
    vdl = pairs[("hist1836.GBR_VAN_DIEMENS_LAND", "building.earth_mine")]
    assert vdl["r2_status"] == "hold" and vdl["r2_reason"] == "insufficient_basis" and vdl["after"] == 0
    assert c["new_facilities_auto_selected"] == 0
    assert c["legacy_over_cap_pairs_untouched"] == 169 and c["legacy_over_cap_levels_untouched"] == 5056
    assert len(c["resources_in_scope"]) == 7 and c["resources_new_application"] == 0
    assert c["resources_pr19_overlap"]["new_rows_added_by_preview"] == 0
    assert c["resources_pr19_overlap"]["preview_rows_differing_from_pr19"] == []
