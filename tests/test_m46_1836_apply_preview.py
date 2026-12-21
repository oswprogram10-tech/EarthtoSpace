"""ETS-M46-1836-APPLY-PREVIEW-R1: the offline 1836 apply preview (tools/m46_1836_apply_preview.py).

The preview applies nothing. These tests pin that it is rebuilt from the reviewed audit R4 join and the runtime
files of main, that it covers exactly the 178 play states of the stock 1836 scenario, that the tiers follow the
approved rules (population / facilities / resources), and that nothing in the game reads it.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from game.core.engine import SimulationCore  # noqa: F401  (load the engine first: avoids the tech import cycle)

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ap = _load("m46_1836_apply_preview", "tools/m46_1836_apply_preview.py")


@pytest.fixture(scope="module")
def built():
    wda, inputs, join, baseline = ap.load(ROOT)
    return wda, inputs, join, baseline, ap.build_preview(wda, inputs, join, baseline)


@pytest.fixture(scope="module")
def preview(built):
    return built[4]


@pytest.fixture(scope="module")
def rows(preview):
    return {r["state_code"]: r for r in preview["rows"]}


# ------------------------------------------------------------------------------------------------ rebuild / baseline
def test_committed_preview_and_table_are_the_rebuilt_ones(preview):
    committed = (ROOT / ap.PREVIEW_PATH).read_text(encoding="utf-8")
    assert committed == ap.dumps(preview)
    assert (ROOT / ap.TABLE_PATH).read_text(encoding="utf-8") == ap.table(preview)
    assert ap.check(ROOT) == []


def test_rebuild_is_deterministic(built):
    wda, inputs, join, baseline, preview = built
    again = ap.build_preview(wda, inputs, join, baseline)
    assert ap.dumps(again) == ap.dumps(preview)
    body = {k: v for k, v in preview.items() if k != "preview_sha256"}
    assert preview["preview_sha256"] == wda.canonical_sha(body)


def test_baseline_names_main_and_audit_r4(preview):
    b = json.loads((ROOT / ap.BASELINE_PATH).read_text(encoding="utf-8"))
    assert b["schema"] == ap.BASELINE_SCHEMA
    assert b["main_sha"] == "076abb03adca877be5f9eaeb99dd3d5925be3b62"
    assert b["audit_sha"] == "e0640cdb48be4880dc0aecb8818f453c3a2f380c"
    assert b["audit_join_sha256"] == "98764f57a6f6688c9872ed1bf30c9385ae0782a208fa31c369b8348b038be6cd"
    assert set(b["runtime_files"]) == {"data/scenario_1836.json", "data/history/1836/countries.json",
                                       "data/history/1836/resource_deposits.json"}
    assert preview["baseline"]["runtime_files"] == b["runtime_files"]


def test_runtime_files_are_unchanged_from_baseline(built):
    wda, _, _, baseline, _ = built
    for rel, want in baseline["runtime_files"].items():
        assert wda.canonical_sha(json.loads((ROOT / rel).read_text(encoding="utf-8"))) == want, rel


def test_runtime_files_equal_main_in_git(built):
    """The pinned runtime files are the ones in the main commit itself (skipped where git or the commit is absent)."""
    wda, _, _, baseline, _ = built
    if shutil.which("git") is None:
        pytest.skip("git 없음")
    for rel, want in baseline["runtime_files"].items():
        res = subprocess.run(["git", "show", f"{baseline['main_sha']}:{rel}"], cwd=ROOT, capture_output=True)
        if res.returncode != 0:
            pytest.skip(f"main 커밋 {baseline['main_sha'][:7]}이 이 체크아웃에 없음")
        assert wda.canonical_sha(json.loads(res.stdout.decode("utf-8"))) == want, rel


def test_load_refuses_changed_runtime_file(tmp_path, monkeypatch, built):
    """A runtime value that is not main's is refused (the baseline hash is the guard)."""
    _, _, _, baseline, _ = built
    fake = dict(baseline, runtime_files=dict(baseline["runtime_files"], **{"data/scenario_1836.json": "0" * 64}))
    real = Path.read_text

    def read_text(self, *a, **k):
        if self == ROOT / ap.BASELINE_PATH:
            return json.dumps(fake)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    with pytest.raises(ap.PreviewError, match="scenario_1836"):
        ap.load(ROOT)


def test_load_refuses_other_join(monkeypatch, built):
    _, _, _, baseline, _ = built
    fake = dict(baseline, audit_join_sha256="f" * 64)
    real = Path.read_text

    def read_text(self, *a, **k):
        if self == ROOT / ap.BASELINE_PATH:
            return json.dumps(fake)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    with pytest.raises(ap.PreviewError, match="R4"):
        ap.load(ROOT)


# ------------------------------------------------------------------------------------------------ scope
def test_scope_is_the_178_play_states_matched_by_uid_and_code(built, preview):
    wda, inputs, join, _, _ = built
    assert len(preview["rows"]) == 178
    uids = [r["state_uid"] for r in preview["rows"]]
    assert uids == sorted(uids) and len(set(uids)) == 178
    by_uid = {r["state_uid"]: r for r in join["rows"]}
    for r in preview["rows"]:
        assert by_uid[r["state_uid"]]["link"] == wda.LINK_GAME
        assert by_uid[r["state_uid"]]["state_code"] == r["state_code"]
    assert {r["state_code"] for r in preview["rows"]} == {str(x["code"]) for x in inputs["scenario"]["regions"]}
    assert preview["scope"]["readonly_states_excluded"] == 1117
    assert preview["summary"]["world_states"] == 1295


def test_readonly_and_belgium_pilot_and_mixed_parents_are_outside(built, preview):
    wda, inputs, join, _, _ = built
    codes = {r["state_code"] for r in preview["rows"]}
    bel = preview["scope"]["belgium_pilot_states_excluded"]
    assert len(bel) == 8 and not codes & set(bel)
    assert not codes & {r["state_code"] for r in join["rows"] if r["link"] == wda.LINK_READONLY}
    sc = preview["scope"]
    assert sc["mixed_base_provinces_total"] == 1324
    assert sc["mixed_base_provinces_under_play_states"] == 0
    assert sc["mixed_base_provinces_claimed_by_stock_regions"] == []
    assert sc["belgium_mixed_bases"] == list(wda.BELGIUM_MIXED_BASES)


# ------------------------------------------------------------------------------------------------ population
def test_population_tier_rule():
    assert ap.population_tier("record_1836_year", False) == (ap.TIER_MIN, None)
    assert ap.population_tier("record_start_date", False) == (ap.TIER_MIN, None)
    assert ap.population_tier("approved_year_end_proxy", False) == (ap.TIER_MIN, None)
    assert ap.population_tier("record_1836_year", True) == (ap.TIER_JUDGE, "screen_fail")
    for c in ("off_date_record_proxy", "partial_estimate", "grid_estimate"):
        assert ap.population_tier(c, False) == (ap.TIER_JUDGE, c)
    assert ap.population_tier("hold_unknown", False) == (ap.TIER_HOLD, "hold_unknown")
    assert ap.population_tier("evidenced_zero", False)[0] == ap.TIER_HOLD
    with pytest.raises(ap.PreviewError):
        ap.population_tier("made_up", False)


def test_units_round_and_never_zero():
    assert ap.units_for(108538, 10) == 10854
    assert ap.units_for(108534, 10) == 10853
    assert ap.units_for(4, 10) == 1
    for bad in (0, -5):
        with pytest.raises(ValueError):
            ap.units_for(bad, 10)


def test_population_counts_and_minimal_set(preview, rows):
    s = preview["summary"]
    assert s["pop_tiers"] == {"minimal": 6, "user_judgment": 172, "hold": 0}
    assert s["pop_classes"] == {"approved_year_end_proxy": 1, "grid_estimate": 135, "off_date_record_proxy": 33,
                                "partial_estimate": 4, "record_1836_year": 5}
    minimal = sorted(c for c, r in rows.items() if r["population"]["tier"] == ap.TIER_MIN)
    assert minimal == sorted("hist1836." + c for c in ("FRA_BOURBON", "GBR_MALACCA", "GBR_UPPER_CANADA",
                                                       "GBR_NEWFOUNDLAND", "GBR_SINGAPORE", "GBR_MAURITIUS"))
    assert s["pop_before_total"] == 214_864_000
    assert s["pop_after_minimal_total"] - s["pop_before_total"] == 6_540
    assert s["pop_minimal_states_changed"] == 5
    b = rows["hist1836.FRA_BOURBON"]["population"]
    assert (b["before_people"], b["candidate"], b["after_minimal"], b["diff_minimal"]) == (100000, 108538, 108540, 8540)
    assert b["recorded_row"]["proxy_for_start"] is True


def test_unknown_states_are_counted_in_table_and_world_and_never_zero(built, preview):
    wda, _, join, _, _ = built
    s = preview["summary"]
    world = [r for r in join["rows"] if r["population"]["status"] == "hold_unknown"]
    assert s["pop_hold_world"] == len(world) == 42
    assert s["pop_hold_in_play"] == 0 == sum(r["population"]["class"] == "hold_unknown" for r in preview["rows"])
    assert preview["scope"]["world_population_holds_outside_play"] == sorted(r["state_code"] for r in world)
    assert all(r["link"] == wda.LINK_READONLY for r in world)
    assert s["pop_after_zero_states"] == 0
    for r in preview["rows"]:
        p = r["population"]
        assert p["after_minimal"] > 0 and p["after_expanded"] > 0


def test_population_layers_stay_separate_and_arithmetic_holds(built, preview):
    wda, inputs, join, _, _ = built
    ppu = inputs["countries"]["people_per_unit"]
    by_uid = {r["state_uid"]: r for r in join["rows"]}
    for r in preview["rows"]:
        p, j = r["population"], by_uid[r["state_uid"]]["population"]
        assert p["before_people"] == j["sim_activation"]["people"] == p["before_units"] * ppu
        assert p["legacy_estimate"] == j["legacy_estimate"]["value"]
        assert p["candidate"] == j["candidate"]["value"]
        assert p["diff_minimal"] == p["after_minimal"] - p["before_people"]
        assert p["diff_expanded"] == p["after_expanded"] - p["before_people"]
        if p["tier"] == ap.TIER_HOLD:
            assert p["after_minimal"] == p["after_expanded"] == p["before_people"]
        else:
            assert p["after_expanded"] == ap.units_for(p["candidate"], ppu) * ppu
            assert abs(p["rounding"]) <= ppu // 2
            assert p["after_minimal"] == (p["after_expanded"] if p["tier"] == ap.TIER_MIN else p["before_people"])
    s = preview["summary"]
    assert sum(s["pop_expanded_diff_by_class"].values()) == s["pop_after_expanded_total"] - s["pop_before_total"]


# ------------------------------------------------------------------------------------------------ facilities
def test_facility_rule_units():
    assert ap.facility_tier(0, 0, 1, "MPD_1836", 1836, False) == (ap.TIER_MIN, None)
    assert ap.facility_tier(3, 0, 2, "MPD_NEAR", 1850, False) == (ap.TIER_JUDGE, "gdp_adjacent_year_1850")
    assert ap.facility_tier(0, 0, 1, "MPD_1836", 1836, True) == (ap.TIER_HOLD, "documentary_first")
    assert ap.facility_tier(0, 0, 1, "POP_UID_SUBSET", None, False) == (ap.TIER_HOLD, "insufficient_basis")
    assert ap.facility_tier(0, 0, 1, "HOLD", 1836, False) == (ap.TIER_HOLD, "insufficient_basis")
    assert ap.facility_tier(0, 2, 0, "MPD_1836", 1836, False) == (ap.TIER_HOLD, "ledger_missing")
    # cap first: existing + new over 10 is listed apart whatever the basis
    assert ap.facility_tier(9, 0, 2, "MPD_1836", 1836, False) == ("new_over_cap", "legacy_plus_new_over_10")
    assert ap.facility_tier(10, 0, 1, "POP_ALTERNATIVE", None, True)[0] == "new_over_cap"
    assert ap.facility_tier(8, 0, 2, "MPD_1836", 1836, False) == (ap.TIER_MIN, None)  # exactly 10 is allowed
    with pytest.raises(ValueError):
        ap.facility_tier(0, 0, 0, "MPD_1836", 1836, False)


def test_facility_lists(preview, rows):
    fl = preview["facility_lists"]
    assert [(x["state_code"], x["key"]) for x in fl["minimal"]] == [("hist1836.USA_DELAWARE", "building.earth_hitech_fab")]
    assert [(x["state_code"], x["key"], x["reason"]) for x in fl["hold"]] == [
        ("hist1836.GBR_VAN_DIEMENS_LAND", "building.earth_mine", "insufficient_basis")]
    assert fl["user_judgment"] == [] and fl["new_over_cap"] == []
    for r in preview["rows"]:
        for x in r["facilities"]["new_pairs"]:
            if x["tier"] in (ap.TIER_MIN, ap.TIER_JUDGE):
                assert x["after_if_applied"] == x["legacy"] + x["new"] <= ap.FACILITY_CAP
            else:
                assert x["after_if_applied"] == x["legacy"]


def test_legacy_over_cap_pairs_are_untouched(preview, rows):
    s = preview["summary"]
    assert s["fac_legacy_over_cap_pairs_untouched"] == 169 == len(preview["legacy_over_cap_untouched"])
    assert s["fac_legacy_over_cap_levels_untouched"] == 5056
    for item in preview["legacy_over_cap_untouched"]:
        r = rows[item["state_code"]]
        assert item["legacy"] > ap.FACILITY_CAP
        assert r["facilities"]["legacy_levels"][item["key"]] == item["legacy"]
        assert all(x["key"] != item["key"] for x in r["facilities"]["new_pairs"])  # no new level stacked on top


def test_gdp_basis_separates_1836_and_adjacent_year(preview):
    assert preview["summary"]["fac_gdp_basis_states"] == {"gdp_1836": 49, "gdp_adjacent_1850": 19, "none": 110}
    assert ap.gdp_basis("MPD_1836", 1836) == "gdp_1836"
    assert ap.gdp_basis("MPD_NEAR", 1850) == "gdp_adjacent_1850"
    assert ap.gdp_basis("HOLD", 1836) == "none"


# ------------------------------------------------------------------------------------------------ resources
def test_resource_statuses_and_scope(preview, rows):
    res = preview["resources"]
    assert preview["summary"]["res_in_scope"] == {"hidden_post_start": 1, "known_undeveloped": 2, "producing": 4}
    assert preview["summary"]["res_unknown_play_states"] == 173
    assert len(res["out_of_scope_readonly"]) == 5
    codes = set(rows)
    for d in res["in_scope"]:
        assert set(d["state_codes"]) <= codes and d["amount"] is None
    for d in res["out_of_scope_readonly"]:
        assert not set(d["state_codes"]) & codes
    oignies = next(d for d in res["in_scope"] if d["deposit_id"] == "ets36_oignies")
    assert oignies["status"] == "hidden_post_start" and oignies["annual_probability"] == 0.1
    for r in preview["rows"]:
        for d in r["resources"]:
            assert d["creates_facility_stock_or_output"] is False
            assert d["display_at_start"] is (d["status"] in ("producing", "known_undeveloped"))


def test_resource_rows_are_pr19_rows_not_duplicates(preview):
    from game.history import resource_discovery as rd

    ov = preview["resources"]["pr19_overlap"]
    assert ov["pr19_data_rows"] == 12 and ov["pr19_normalized_deposits"] == 12
    assert ov["preview_rows_same_ids_as_pr19"] is True
    assert ov["preview_rows_differing_from_pr19"] == [] and ov["duplicate_deposit_ids"] == []
    assert ov["pr19_contract_errors"] == [] and ov["new_rows_added_by_preview"] == 0
    assert ov["scenario_resource_keys"] == []
    official = json.loads((ROOT / "data/history/1836/resource_deposits.json").read_text(encoding="utf-8"))
    ids = {d["deposit_id"] for d in official["deposits"]}
    assert {d["deposit_id"] for d in preview["resources"]["in_scope"] + preview["resources"]["out_of_scope_readonly"]} == ids
    assert rd.OFFICIAL_DATA.resolve() == (ROOT / "data/history/1836/resource_deposits.json").resolve()


def test_resource_contract_text_covers_the_rules(preview):
    text = " ".join(preview["resources"]["contract"])
    for must in ("표시만", "시설·재고·생산", "한 번만", "다시 뽑지 않는다", "null", "면적 비례", "합계를 보존", "중복 등록 금지",
                 "opt-in"):
        assert must in text, must


def test_area_split_conserves_and_keeps_null(built):
    wda = built[0]
    from game.history import resource_discovery as rd

    assert wda.split_by_land_area(None, [(1, 2), (2, 3)]) == [None, None]
    for amount in (0, 1, 7, 1001):
        parts = wda.split_by_land_area(amount, [(1, 1), (2, 2), (3, 4)])
        assert sum(parts) == amount
    assert rd.split_amount(None, [{"share": 0.5, "state_uid": 1}, {"share": 0.5, "state_uid": 2}]) == [None, None]
    thirds = [{"share": 1 / 3, "state_uid": u} for u in (1, 2, 3)]
    assert sum(rd.split_amount(7, thirds)) == 7


# ------------------------------------------------------------------------------------------------ isolation
def test_game_does_not_read_the_preview():
    for p in (ROOT / "game").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert "apply_preview" not in text, p
    for p in (ROOT / "build").rglob("*.py"):
        assert "apply_preview" not in p.read_text(encoding="utf-8"), p


def test_rollback_plan_present(preview):
    text = " ".join(preview["rollback"])
    for must in ("git revert", "runtime_files", "OFF 지문", "기존 저장"):
        assert must in text, must


def test_check_reports_a_hand_edited_preview_or_table(monkeypatch):
    real = Path.read_text

    def edited(target):
        def read_text(self, *a, **k):
            text = real(self, *a, **k)
            if self == ROOT / target:
                return text.replace("108540", "108550", 1) if target == ap.PREVIEW_PATH else text + "x\n"
            return text
        return read_text

    monkeypatch.setattr(Path, "read_text", edited(ap.PREVIEW_PATH))
    assert any("미리보기" in p for p in ap.check(ROOT))
    monkeypatch.setattr(Path, "read_text", edited(ap.TABLE_PATH))
    assert any("178주 표" in p for p in ap.check(ROOT))
