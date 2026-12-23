"""ETS-M5C-TECH-EFFECT-DESCRIPTION-R2: the research table's launch success (+4 %p) and rocket reliability (+3 / +5 %p) are
bonuses added BEFORE the game's 99 % ceiling; the text says so. Measured on the game's own functions; nothing is changed
(no value, calculation or rule): the tests only fix what the text may claim."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import game.core.engine  # noqa: F401
from game.core.engine import SimulationCore
from game.space.missions import SafetyMode, preview_launch
from game.space.tech import TECH_SPECS, advance_research_week

ROOT = Path(__file__).resolve().parents[1]
CAP = 0.99


def _core():
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    core.state.country_tech_owned[0, :] = 0
    return core.state


def _rel(st, mission="mission.geo_comms_sat"):
    site = next(r for r in range(st.region_id.shape[0]) if st.region_owner_country_id[r] == 0)
    return preview_launch(st, 0, mission, SafetyMode.STANDARD, site).reliability


def _gain(st, tech):
    on = copy.deepcopy(st)
    on.country_tech_owned[0, tech] = 1
    return _rel(on) - _rel(st)


def test_the_launch_bonus_is_the_full_four_points_below_the_ceiling_and_smaller_or_nothing_at_it():
    st = _core()
    st.country_launch_experience[0] = 5  # some experience (+5 points), so the ceiling is reached within the reliability range
    st.country_mission_exp[0, :] = 0
    seen = {}
    for c_rel in [0.60 + 0.01 * k for k in range(40)]:  # 0.60 .. 0.99
        st.country_rocket_reliability[0] = c_rel
        seen[c_rel] = (_rel(st), _gain(st, 1))
    low = [g for r, g in seen.values() if r <= CAP - 0.04 - 1e-9]
    assert low and all(g == pytest.approx(0.04, abs=1e-6) for g in low)  # a standard launch that stays below: +4 points whole
    near = [(r, g) for r, g in seen.values() if CAP - 0.04 < r < CAP - 1e-9]
    assert near and all(0.0 < g < 0.04 for _r, g in near)  # the ceiling cuts the increase
    top = [g for r, g in seen.values() if r >= CAP - 1e-9]
    assert top and all(g == pytest.approx(0.0, abs=1e-9) for g in top)  # already at 99 %: 99 -> 99


def test_the_first_satellite_never_gets_the_bonus():
    st = _core()
    st.country_rocket_reliability[0] = 0.6
    on = copy.deepcopy(st)
    on.country_tech_owned[0, 1] = 1
    assert _rel(on, "mission.first_satellite") == _rel(st, "mission.first_satellite")


@pytest.mark.parametrize("tech, plus", [(4, 0.03), (8, 0.05)])
def test_the_rocket_reliability_bonus_of_a_finished_tech_stops_at_the_ceiling(tech, plus):
    for start in (0.60, 0.90, 0.99 - plus, 0.99 - plus / 2, 0.99):
        st = _core()
        for p in TECH_SPECS[tech].prerequisites:
            st.country_tech_owned[0, p] = 1
        st.country_rocket_reliability[0] = start
        st.country_active_tech_id[0], st.country_tech_progress[0, tech] = tech, 1e12
        advance_research_week(st)
        got = float(st.country_rocket_reliability[0]) - start
        assert got == pytest.approx(min(plus, CAP - start), abs=1e-6)  # the full bonus below, less (or none) against the ceiling


@pytest.mark.parametrize("tech", [1, 4, 8])
def test_the_text_names_the_ceiling_without_changing_the_numbers(tech):
    text = TECH_SPECS[tech].effect_summary
    assert "99%" in text and "상한" in text
    if tech == 1:
        assert "발사 성공률 +4%p" in text and "상한 99% 적용 전 보너스" in text and "줄거나 없을 수" in text
    else:
        assert "99% 상한까지만 늘어남" in text and "절반 반영" in text
    assert "미구현" not in text.split("99%")[0]  # the ceiling note is not inside a "not built" clause


def test_no_other_text_mentions_a_ceiling():
    assert [t.idx for t in TECH_SPECS if "상한" in t.effect_summary] == [1, 4, 8]
