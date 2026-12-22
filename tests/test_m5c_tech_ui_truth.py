"""ETS-M5C-APPROVED-EFFECT-COVERAGE-R1: the research table says what a tech does in the game, with the engine's own
numbers, and calls every other promise not built ("미구현", without a number). Display only."""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

from game.core.commands import SelectTechCommand
from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff
from game.space.leases import evaluate_lease_consent
from game.space.missions import M3_MISSION_SPECS, MISSION_SPECS, SafetyMode, can_country_launch_mission, preview_launch
from game.space.tech import TECH_SPECS, advance_research_week
from game.tech_design_registry import load_crosswalk, runtime_effect_probe

ROOT = Path(__file__).resolve().parents[1]
TEXT = [t.effect_summary for t in TECH_SPECS]
# the words of each 1957 "first" mission in the texts
MISSION_WORDS = {"mission.first_crewed_orbit": "유인 궤도 비행", "mission.first_deep_space_probe": "심우주 무인 탐사",
                 "mission.first_orbital_station": "궤도 정거장", "mission.first_lunar_landing": "달 유인 착륙"}


def _core(name: str = "scenario_2035") -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)


def _promised(text: str) -> str:
    """The text without what it calls not built."""
    return ". ".join(p for p in text.split(". ") if "미구현" not in p)


def _launch(st, mission_id: str = "mission.geo_comms_sat"):
    site = next(r for r in range(st.region_id.shape[0]) if st.region_owner_country_id[r] == 0)
    return preview_launch(st, 0, mission_id, SafetyMode.STANDARD, site)


@pytest.mark.parametrize("t", TECH_SPECS, ids=lambda t: t.tech_id)
def test_no_text_promises_an_effect_the_game_does_not_have(t):
    gone = ("파운드리", "원자력", "국채", "세수", "수송비", "물류비", "비축 효율", "조선소 효율", "건설비", "SoL", "생활수준",
            "투자", "급진화", "반발")
    promised = _promised(t.effect_summary)
    assert not [w for w in gone if w in promised]
    for part in t.effect_summary.split(". "):
        if "미구현" in part:
            assert not re.search(r"\d", part), "a number for a rule not built"


def test_the_named_missions_are_the_ones_that_need_the_tech():
    for t in TECH_SPECS:
        need = {m for m, s in M3_MISSION_SPECS.items() if t.idx in s.required_techs}
        assert not any(t.idx in s.required_techs for s in MISSION_SPECS.values())  # 2035 missions need no tech
        if t.idx == 0:
            assert need == set(M3_MISSION_SPECS) and len(need) == 5 and "'최초' 임무 5종 모두" in TEXT[0]
            continue
        head = _promised(t.effect_summary)
        assert {m for m, w in MISSION_WORDS.items() if w in head} == need, t.tech_id
        assert ("에 필요" in head) == bool(need)
    st = _core().state
    st.country_tech_owned[0, 5] = 0
    assert can_country_launch_mission(st, 0, "mission.neo_survey_probe") == (True, "OK")  # tech 5: Bennu needs none


def test_the_numbers_shown_are_the_engines():
    base = _core().state
    base.country_tech_owned[0, :] = 0
    base.country_rocket_reliability[0] = 0.6
    ref, first = _launch(base), _launch(base, "mission.first_satellite")
    for t in TECH_SPECS:
        st = copy.deepcopy(base)
        st.country_tech_owned[0, t.idx] = 1
        cost = round(100 * (_launch(st).cash_cost / ref.cash_cost - 1))
        gain = round(100 * (_launch(st).reliability - ref.reliability), 1)
        assert ([int(x) for x in re.findall(r"발사비 (-\d+)%", TEXT[t.idx])] or [0]) == [cost], t.tech_id
        assert ([float(x) for x in re.findall(r"발사 성공률 \+(\d+)%p", TEXT[t.idx])] or [0.0]) == [gain], t.tech_id
        assert _launch(st, "mission.first_satellite").reliability == first.reliability

        st = copy.deepcopy(base)  # what finishing it adds
        for p in t.prerequisites:
            st.country_tech_owned[0, p] = 1
        before = _launch(st).reliability
        st.country_active_tech_id[0], st.country_tech_progress[0, t.idx] = t.idx, 1e12
        prestige, rel = float(st.country_prestige[0]), float(st.country_rocket_reliability[0])
        advance_research_week(st)
        assert float(st.country_prestige[0]) - prestige == pytest.approx(15.0)
        up = round(100 * (float(st.country_rocket_reliability[0]) - rel), 1)
        assert ([float(x) for x in re.findall(r"로켓 신뢰도 \+(\d+)%p", TEXT[t.idx])] or [0.0]) == [up], t.tech_id
        if up:
            assert 100 * (_launch(st).reliability - before) == pytest.approx(up / 2, abs=0.01)
            assert "절반 반영" in TEXT[t.idx]


def test_research_speed_and_measured_kinds():
    from game.space.tech import get_country_research_mult

    st = _core().state
    st.country_tech_owned[0, :] = 0
    ref = get_country_research_mult(st, 0)
    probe = runtime_effect_probe()
    for t in TECH_SPECS:
        st.country_tech_owned[0, t.idx] = 1
        speed = round(100 * (get_country_research_mult(st, 0) / ref - 1))
        st.country_tech_owned[0, t.idx] = 0
        assert ([int(x) for x in re.findall(r"연구 속도 \+(\d+)%", TEXT[t.idx])] or [0]) == [speed]
        kinds = probe[t.idx]
        assert ("물류 화면의 추진 단계 표시만" in TEXT[t.idx]) == ("propulsion_tier" in kinds)
        assert ("완료 위신 +15(모든 기술 공통) 말고는 효과 없음" in TEXT[t.idx]) == (not kinds)
        assert ("고급 생산 방식" in TEXT[t.idx]) == ("advanced_pm_gate" in kinds)
        if kinds == {"prereq_of"}:
            nexts = [n.name for n in TECH_SPECS if t.idx in n.prerequisites]
            assert TEXT[t.idx].startswith(f"{nexts[0]}의 선행 기술") and len(nexts) == 1


def test_a_lease_needs_no_tech():
    st = _core().state
    hosts = [(int(st.region_owner_country_id[r]), r) for r in range(st.region_id.shape[0])
             if st.region_has_atmosphere[r] == 1 and st.region_owner_country_id[r] not in (0, -1)]
    seen = []
    for on in (0, 1):
        st.country_tech_owned[0, 6] = on
        seen.append([evaluate_lease_consent(st, 0, c, r, 5000.0) for c, r in hosts])
    assert seen[0] == seen[1] and any(ok for ok, _ in seen[0])


def test_the_screen_and_the_offline_table_show_this_text():
    core = _core()
    assert [t.effect_summary for t in build_state_diff(core, player_country_id=0).space_agency.techs[:20]] == TEXT
    assert [e["effect_summary"] for e in load_crosswalk()["runtime"]] == TEXT


def test_the_table_cell_shows_the_whole_text_on_hover():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.space_agency_panel import SpaceAgencyPanel

    app = QApplication.instance() or QApplication([])
    panel = SpaceAgencyPanel()
    panel.update_state(build_state_diff(_core(), player_country_id=0))
    table = panel._tech_table
    assert [table.item(r, 4).toolTip() for r in range(20)] == TEXT == [table.item(r, 4).text() for r in range(20)]
    assert table.horizontalHeader().stretchLastSection()
    panel.deleteLater()
    app.processEvents()


def test_the_text_is_not_part_of_the_game_state():
    """The same research order gives the same hash with other texts."""
    import dataclasses

    from game.space import tech

    got, keep = [], tech.TECH_SPECS
    try:
        for specs in (keep, tuple(dataclasses.replace(t, effect_summary="") for t in keep)):
            tech.TECH_SPECS = specs
            core = _core()
            core.enqueue_commands([SelectTechCommand(country_id=0, tech_id="tech.pv_and_rtg")])
            for _ in range(3):
                core.step_week()
            got.append(core.state.compute_state_hash())
    finally:
        tech.TECH_SPECS = keep
    assert got[0] == got[1]
