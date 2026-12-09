"""1957 space-race pacing: frontier research cost (design §5.2 tech spread) and long-run milestone timing."""

from __future__ import annotations

import pytest

from game.ai import evaluate_all_ai_countries
from game.core.engine import SimulationCore
from game.space.tech import TECH_CATCH_UP_DISCOUNT, TECH_SPECS, effective_tech_cost


def test_frontier_cost_falls_as_other_countries_own_the_tech():
    st = SimulationCore.load_scenario("data/scenario_1957.json").state
    m = st.research_frontier_cost_mult
    assert m > 1.0
    semis = 1  # solid_state_semiconductors: nobody owns it in 1957
    base = TECH_SPECS[semis].cost
    assert not st.country_tech_owned[:, semis].any()
    assert effective_tech_cost(st, 0, semis) == pytest.approx(base * m)

    # One of five other countries owns it -> 10% cheaper; all five -> TECH_CATCH_UP_DISCOUNT cheaper
    st.country_tech_owned[1, semis] = 1
    assert effective_tech_cost(st, 0, semis) == pytest.approx(base * m * (1.0 - TECH_CATCH_UP_DISCOUNT / 5.0))
    st.country_tech_owned[1:, semis] = 1
    assert effective_tech_cost(st, 0, semis) == pytest.approx(base * m * (1.0 - TECH_CATCH_UP_DISCOUNT))
    # The owners' own count is not used for themselves: a laggard never pays less than base
    assert effective_tech_cost(st, 0, semis) >= base


def test_2035_research_costs_unchanged():
    st = SimulationCore.load_scenario("data/scenario_2035.json").state
    assert st.research_frontier_cost_mult == 1.0
    for t in TECH_SPECS:
        for c in range(st.country_id.shape[0]):
            assert effective_tech_cost(st, c, t.idx) == t.cost


@pytest.mark.slow
def test_1957_milestones_follow_historical_band_over_1000_weeks():
    """Targets (balance goals, not forced dates): satellite 1957-58, crewed orbit 1959-61,
    Mars probe 1963-67, lunar landing 1965-69. Week 0 is January 1957."""
    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=42)
    st = core.state
    n = len(st.country_idx_to_code)
    first: dict[str, int] = {}
    for w in range(1000):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n))))
        core.step_week()
        for done in st.country_completed_missions.values():
            for mid in done:
                first.setdefault(mid, w)

    def year(mid: str) -> int:
        assert mid in first, f"{mid} never achieved in 1,000 weeks"
        return 1957 + first[mid] // 52

    assert year("mission.first_satellite") <= 1958
    assert 1959 <= year("mission.first_crewed_orbit") <= 1961
    assert 1963 <= year("mission.first_deep_space_probe") <= 1967
    assert 1965 <= year("mission.first_lunar_landing") <= 1969
    assert min(float(x) for x in st.country_treasury) > 0.0
