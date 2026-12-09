"""Alpha Test 1 D01: research orders must follow the canonical research rule."""

from __future__ import annotations

import numpy as np

from game.ai import evaluate_all_ai_countries
from game.core.commands import SelectTechCommand
from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff
from game.space.tech import TECH_INDEX_BY_ID, TECH_SPECS, can_research_tech

AGI = TECH_INDEX_BY_ID["tech.early_agi_systems"]
AGENTIC = TECH_INDEX_BY_ID["tech.agentic_ai_automation"]
ROCKETS = TECH_INDEX_BY_ID["tech.multistage_rockets"]
DOCKING = TECH_INDEX_BY_ID["tech.rendezvous_docking"]


def _no_rockets_country(core: SimulationCore) -> int:
    st = core.state
    return next(c for c in range(st.country_id.shape[0]) if int(st.country_tech_owned[c, ROCKETS]) == 0)


def _select(core: SimulationCore, cid: int, tech_id: str) -> str | None:
    """Apply one research order now and return the refusal reason (None = accepted)."""
    core.enqueue_commands([SelectTechCommand(country_id=cid, tech_id=tech_id)])
    core.apply_pending_commands()
    reasons = [r for c, r in core.last_command_rejections if isinstance(c, SelectTechCommand)]
    return reasons[0] if reasons else None




def test_d01_1957_agi_order_is_refused_and_current_research_kept():
    """Repro: in 1957 a player could order early AGI on week 0 and research it."""
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    cid = _no_rockets_country(core)
    assert _select(core, cid, "tech.multistage_rockets") is None
    st.country_tech_progress[cid, ROCKETS] = 123.0
    progress_before = st.country_tech_progress.copy()

    reason = _select(core, cid, "tech.early_agi_systems")

    assert reason == "TECH_ERA_LOCKED"
    assert int(st.country_active_tech_id[cid]) == ROCKETS
    assert np.array_equal(st.country_tech_progress, progress_before)
    # And after a week of play AGI has not moved at all.
    core.step_week()
    assert float(st.country_tech_progress[cid, AGI]) == 0.0
    assert int(st.country_tech_owned[cid, AGI]) == 0


def test_d01_missing_prerequisite_is_refused_in_2035():
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    st = core.state
    cid = next(c for c in range(st.country_id.shape[0]) if int(st.country_tech_owned[c, AGENTIC]) == 0)
    active_before = int(st.country_active_tech_id[cid])

    assert _select(core, cid, "tech.early_agi_systems") == "TECH_PREREQ_MISSING"
    assert int(st.country_active_tech_id[cid]) == active_before


def test_d01_owned_unknown_and_valid_orders():
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    st.country_tech_owned[0, ROCKETS] = 1
    assert _select(core, 0, "tech.multistage_rockets") == "TECH_ALREADY_OWNED"
    assert _select(core, 0, "tech.does_not_exist") == "UNKNOWN_TECH"
    # Docking needs rockets, which country 0 now owns: accepted.
    assert _select(core, 0, "tech.rendezvous_docking") is None
    assert int(st.country_active_tech_id[0]) == DOCKING


def test_d01_invalid_active_research_stops_without_progress():
    """An active tech that breaks the rule (e.g. from an old save) is stopped before it advances."""
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    st = core.state
    st.country_active_tech_id[0] = AGI
    st.country_tech_progress[0, AGI] = 50.0

    core.step_week()

    assert int(st.country_active_tech_id[0]) == -1
    assert float(st.country_tech_progress[0, AGI]) == 50.0  # kept, not advanced
    assert int(st.country_tech_owned[0, AGI]) == 0
    assert any(e.get("type") == "TECH_RESEARCH_CANCELLED" and e["country_id"] == 0 for e in core.last_week_events)


def test_d01_ai_research_respects_the_rule_for_two_years():
    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=1000)
    st = core.state
    n_c = st.country_id.shape[0]
    refused: list[str] = []
    for _ in range(104):
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
        core.step_week()
        refused += [r for c, r in core.last_command_rejections if isinstance(c, SelectTechCommand)]
    assert refused == []
    for c in range(n_c):
        for t in range(len(TECH_SPECS)):
            if int(st.country_tech_owned[c, t]):
                assert all(int(st.country_tech_owned[c, p]) for p in TECH_SPECS[t].prerequisites)
                assert TECH_SPECS[t].era <= st.era
    assert int(st.country_tech_owned[:, ROCKETS].sum()) >= 1  # research still happens


def test_d01_ui_marks_locked_techs_with_a_reason():
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    cid = _no_rockets_country(core)
    diff = build_state_diff(core, player_country_id=cid)
    by_id = {t.tech_id: t for t in diff.space_agency.techs}
    agi = by_id["tech.early_agi_systems"]
    assert not agi.available and agi.lock_reason
    docking = by_id["tech.rendezvous_docking"]
    assert not docking.available and "다단 로켓" in docking.lock_reason
    rockets = by_id["tech.multistage_rockets"]
    assert rockets.available and can_research_tech(core.state, cid, ROCKETS) and rockets.lock_reason == ""
