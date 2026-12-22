"""ETS-M5B-SETTLEMENT-ROUTE-COVERAGE-R1: the coverage table and the read-only probe behind the report
(docs/m5b_settlement_route_coverage_r1_report.md). They pin what the shipped data holds; no game rule is tested or changed."""

from __future__ import annotations

import pytest

from tools import m5b_settlement_coverage_probe as C  # first: it loads the engine before game.space (import order)
from game.space import settlement as S


def test_the_41_bodies_and_which_have_a_region():
    t = C.table()
    by = {b["id"]: b for b in t["bodies"]}
    assert t["count"] == len(by) == 41 and t["edges_without_region"] == []
    with_region = {b for b, r in by.items() if r["regions_2035"]}
    assert with_region == {"earth", "moon", "mars", "ceres", "psyche", "bennu"}
    assert sum(1 for r in by.values() if r["class"] == "NO_REGION") == 35
    assert by["titan"]["class"] == "NO_REGION" and by["titan"]["surface"] > 0 and not by["titan"]["missions"]
    bennu = by["bennu"]["regions_2035"][0]
    assert (bennu["owner"], bennu["explored"], bennu["residents"]) == ("BRZ", False, 200)
    assert [r["code"] for r in t["orbital"]] == list(C.ORBITAL)


@pytest.mark.parametrize("site,weeks,arrived", [("neo_bennu", 20, 40), ("asteroid_psyche", 45, 20)])
def test_the_existing_passenger_rules_run_on_the_existing_route(site, weeks, arrived):
    names = {n: getattr(S, n, None) for n in ("SITE_CODE", "SITES", "prioritize_life_support", "prioritize_habitation")}
    r = C.flow(site, 42, weeks)
    assert r["errors"] == []  # money, movement ledger, capacity, cargo and arrivals once, reopened saves equal
    assert r["totals"]["arrived"] == arrived and all(r["resumed"].values()) and r["resumed"]
    assert r["boarding_week"]["same_cargo"] and r["boarding_week"]["boarded"] == C.GROUP
    assert r["other_country_orders"] == ["M5B_NOT_OWNER"] and r["foreign_origin"] == ["M5B_BAD_ORIGIN"]
    assert r["plant_level"] == [2, 3] and r["plant_projects_left"] == 0
    assert {n: getattr(S, n, None) for n in names} == names  # the module is as it was


def test_the_probe_leaves_the_normal_game_alone():
    def two_weeks():
        core = C.SimulationCore.load_scenario(C.SCENARIO, seed=42, m5b_power=False)
        for _ in range(2):
            core.step_week()
        return core.get_state_hash()

    before = two_weeks()
    with C.on_site("neo_bennu"):
        C.new_core("neo_bennu", 42).step_week()
    assert two_weeks() == before


def test_each_test_save_opens_only_in_its_own_game():
    r = C.saves()
    assert r["start_both"].startswith("PowerRulesError")
    assert r["start_settlement_with_power_flag"] == {"settlement": True, "power": False}
    for pair, answer in r["opens"].items():
        file, game = pair.split(" -> ")
        if "both" not in (file, game):
            assert (answer == "OK") == (file in ("normal", game)), pair
    assert not any(a == "OK" for p, a in r["opens"].items() if p.startswith("both ->"))  # no session opens the forced pair
    assert r["files_unchanged"] and r["both_payload_roundtrip_20_weeks_same"]
