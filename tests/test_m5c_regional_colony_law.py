"""ETS-M5C-REGIONAL-COLONY-LAW-R1: autonomy / federation answers limited to one region (design v4.4 R2D-APP-11), and
independence metrics that read a region's own law. OFF (default) keeps the M3 national behaviour bit for bit."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.ai.layers import evaluate_l1_emergency
from game.core.commands import ReleaseRegionCommand, ResolveIndependenceCommand
from game.core.constants import LAW_SLOT_COLONY, LAW_SLOT_LIFE_SUPPORT
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation, validate_loaded_state
from game.politics import independence as ind
from game.politics.registry import effective_law, set_region_law

ROOT = Path(__file__).resolve().parents[1]


def _core(crises=("luna_shackleton",), week: int = 5, cap: float = 70.0) -> SimulationCore:
    core = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42)
    st = core.state
    st.current_week = week
    for code in crises:
        r = st.region_code_to_idx[code]
        st.region_crisis_weeks[r] = 26
        st.independence_crises.append({
            "region_id": r, "region_name": code, "country_id": int(st.region_owner_country_id[r]), "country_tag": "USA",
            "will_w": 80.0, "capability_k": cap, "opened_week": week - 3, "stage": 1})
    return core


def _a(st, r) -> float:
    return ind.compute_region_independence_metrics(st, r).autonomy_a


def _answer(core, choice, scope="REGION", code="luna_shackleton"):
    r = core.state.region_code_to_idx[code]
    return ind.resolve_independence_crisis(core.state, ResolveIndependenceCommand(
        country_id=int(core.state.region_owner_country_id[r]), region_id=r, choice=choice, scope=scope))


@pytest.mark.parametrize("choice,value,a", [("GRANT_AUTONOMY", 2, 70.0), ("FEDERAL_COMPACT", 3, 90.0)])
def test_a_regional_answer_changes_that_region_only(choice, value, a):
    core = _core()
    st = core.state
    luna, leo = st.region_code_to_idx["luna_shackleton"], st.region_code_to_idx["earth_leo_hub"]
    assert int(st.region_owner_country_id[luna]) == int(st.region_owner_country_id[leo]) == 0
    laws, will_leo, will_luna = st.country_laws.copy(), ind.compute_region_independence_metrics(st, leo).will_w, \
        ind.compute_region_independence_metrics(st, luna).will_w
    assert _answer(core, choice)["type"] == "INDEPENDENCE_RESOLVED"
    assert np.array_equal(st.country_laws, laws)  # no national law moved
    assert (effective_law(st, luna, LAW_SLOT_COLONY), _a(st, luna)) == (value, a)
    assert (effective_law(st, leo, LAW_SLOT_COLONY), _a(st, leo)) == (1, 35.0)
    assert ind.compute_region_independence_metrics(st, luna).will_w < will_luna
    assert ind.compute_region_independence_metrics(st, leo).will_w == will_leo
    assert int(st.region_crisis_weeks[luna]) == 0 and not st.independence_crises


def test_the_default_answer_is_still_national():
    core = _core()
    st = core.state
    assert _answer(core, "GRANT_AUTONOMY", scope="NATIONAL")
    assert int(st.country_laws[0, LAW_SLOT_COLONY]) == 2 and st.lawovr_region_uid.shape[0] == 0
    assert _a(st, st.region_code_to_idx["earth_leo_hub"]) == 70.0
    assert ResolveIndependenceCommand(country_id=0, region_id=1).scope == "NATIONAL"
    assert ResolveIndependenceCommand(country_id=0, region_id=1).to_log_key() == "INDEP:0:1:GRANT_AUTONOMY"


def test_a_second_answer_replaces_the_first_and_never_lowers_autonomy():
    core = _core()
    st = core.state
    r = st.region_code_to_idx["luna_shackleton"]
    crisis = dict(st.independence_crises[0])
    _answer(core, "GRANT_AUTONOMY")
    st.current_week += 30
    st.independence_crises.append(dict(crisis))
    _answer(core, "FEDERAL_COMPACT")
    assert effective_law(st, r, LAW_SLOT_COLONY) == 3
    assert st.lawovr_until_week.tolist() == [35, -1]  # the first law is closed, kept as history
    st.independence_crises.append(dict(crisis))
    _answer(core, "GRANT_AUTONOMY")
    assert effective_law(st, r, LAW_SLOT_COLONY) == 3 and st.lawovr_region_uid.shape[0] == 2
    assert validate_loaded_state(st) == []


def test_two_answers_in_one_week_leave_one_valid_row():
    core = _core()
    st = core.state
    r = st.region_code_to_idx["luna_shackleton"]
    set_region_law(st, r, LAW_SLOT_COLONY, 2, "regional_autonomy", "charter")
    set_region_law(st, r, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")
    assert st.lawovr_value.tolist() == [3] and validate_loaded_state(st) == []


def test_a_national_answer_is_not_hidden_by_the_regions_own_lower_law():
    core = _core()
    st = core.state
    r = st.region_code_to_idx["luna_shackleton"]
    set_region_law(st, r, LAW_SLOT_COLONY, 0, "national", "statute")
    _answer(core, "GRANT_AUTONOMY", scope="NATIONAL")
    assert effective_law(st, r, LAW_SLOT_COLONY) == 2


@pytest.mark.parametrize("scope", ["", "region", "GLOBAL", None])
def test_an_unknown_scope_is_refused_without_any_change(scope):
    core = _core()
    before = core.state.compute_state_hash()
    assert _answer(core, "GRANT_AUTONOMY", scope=scope) is None
    assert core.state.compute_state_hash() == before and len(core.state.independence_crises) == 1


def test_metrics_read_the_regions_own_laws_with_their_period():
    core = _core(crises=())
    st = core.state
    r, other = st.region_code_to_idx["luna_shackleton"], st.region_code_to_idx["earth_leo_hub"]
    base, base_other = ind.compute_region_independence_metrics(st, r), ind.compute_region_independence_metrics(st, other)
    set_region_law(st, r, LAW_SLOT_COLONY, 0, "national", "statute")
    m = ind.compute_region_independence_metrics(st, r)
    assert (m.autonomy_a, m.taxation_t) == (10.0, base.taxation_t) and m.will_w > base.will_w
    assert int(st.country_laws[0, LAW_SLOT_LIFE_SUPPORT]) == 0  # 2035: the market law carries the oxygen charge
    set_region_law(st, r, LAW_SLOT_LIFE_SUPPORT, 1, "national", "statute")
    m = ind.compute_region_independence_metrics(st, r)
    assert (m.autonomy_a, m.taxation_t) == (10.0, base.taxation_t - 25.0)
    assert ind.compute_region_independence_metrics(st, other) == base_other
    st.lawovr_until_week[:] = 8
    st.current_week = 8  # over
    assert ind.compute_region_independence_metrics(st, r) == base
    st.lawovr_since_week[:], st.lawovr_until_week[:] = 9, -1  # not yet
    assert ind.compute_region_independence_metrics(st, r) == base


def test_released_region_leaves_the_former_overlords_law_behind():
    core = _core()
    st = core.state
    r = st.region_code_to_idx["luna_shackleton"]
    _answer(core, "FEDERAL_COMPACT")
    st.current_week += 1
    set_region_law(st, r, LAW_SLOT_LIFE_SUPPORT, 2, "special_zone", "statute")  # another law of the region stays
    new = ind.release_region_as_subject(st, ReleaseRegionCommand(country_id=0, region_ids=(r,), release_type="DOMINION"))
    assert int(st.region_owner_country_id[r]) == new["new_country_id"]
    assert effective_law(st, r, LAW_SLOT_COLONY) == 2 and effective_law(st, r, LAW_SLOT_LIFE_SUPPORT) == 2
    assert validate_loaded_state(st) == []


def test_save_and_load_keep_the_regional_law_and_the_course(tmp_path):
    core = _core()
    _answer(core, "GRANT_AUTONOMY")
    again = load_simulation(save_simulation(core, tmp_path / "a.sgs"))
    r = again.state.region_code_to_idx["luna_shackleton"]
    assert effective_law(again.state, r, LAW_SLOT_COLONY) == 2
    assert again.state.compute_state_hash() == core.state.compute_state_hash()
    for _ in range(6):
        core.step_week()
        again.step_week()
    assert again.state.compute_state_hash() == core.state.compute_state_hash()


def test_the_switch_only_chooses_the_scope_of_new_commands(monkeypatch):
    monkeypatch.delenv(ind.REGIONAL_AUTONOMY_FLAG, raising=False)
    assert ind.crisis_scope() == "NATIONAL"
    for v in ("0", "", "true"):
        monkeypatch.setenv(ind.REGIONAL_AUTONOMY_FLAG, v)
        assert ind.crisis_scope() == "NATIONAL"
    monkeypatch.setenv(ind.REGIONAL_AUTONOMY_FLAG, "1")
    assert ind.crisis_scope() == "REGION"
    core = _core()
    _answer(core, "GRANT_AUTONOMY", scope="NATIONAL")  # the engine follows the command, never the switch
    assert int(core.state.country_laws[0, LAW_SLOT_COLONY]) == 2


@pytest.mark.parametrize("on", [False, True])
def test_the_ai_judges_each_region_by_its_own_law(monkeypatch, on):
    monkeypatch.setenv(ind.REGIONAL_AUTONOMY_FLAG, "1" if on else "0")
    core = _core(crises=("luna_shackleton", "earth_leo_hub"), cap=80.0)
    st = core.state
    luna, leo = st.region_code_to_idx["luna_shackleton"], st.region_code_to_idx["earth_leo_hub"]
    set_region_law(st, luna, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")
    cmds = [c for c in evaluate_l1_emergency(core.create_snapshot(), 0) if isinstance(c, ResolveIndependenceCommand)]
    assert {c.region_id: c.choice for c in cmds} == {luna: "GRANT_AUTONOMY", leo: "FEDERAL_COMPACT"}
    assert {c.scope for c in cmds} == {"REGION" if on else "NATIONAL"}


@pytest.mark.parametrize("on", [False, True])
def test_the_politics_screen_sends_the_scope_and_says_so(monkeypatch, on):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QGroupBox

    monkeypatch.setenv(ind.REGIONAL_AUTONOMY_FLAG, "1" if on else "0")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    from game.core.state_diff import build_state_diff
    from game.ui.panels.politics_panel import PoliticsPanel

    core = _core()
    panel = PoliticsPanel()
    try:
        panel.update_state(build_state_diff(core, player_country_id=0))
        sent = []
        panel.command_emitted.connect(sent.append)
        luna = core.state.region_code_to_idx["luna_shackleton"]
        row = next(i for i in range(panel._colony_table.rowCount()) if panel._colony_table.item(i, 0).data(256) == luna)
        panel._colony_table.setCurrentCell(row, 0)
        panel._on_resolve_crisis("FEDERAL_COMPACT")
        assert [(c.region_id, c.choice, c.scope) for c in sent] == [(luna, "FEDERAL_COMPACT", "REGION" if on else "NATIONAL")]
        assert any("선택한 거점에만" in b.title() for b in panel.findChildren(QGroupBox)) == on
        core.enqueue_commands(sent)
        core.step_week()
        panel.update_state(build_state_diff(core, player_country_id=0))
        shown = {panel._colony_table.item(i, 0).data(256): panel._colony_table.item(i, 1).text()
                 for i in range(panel._colony_table.rowCount())}
        others = [t for r, t in shown.items() if r != luna]
        assert "A=90" in shown[luna] and others and all(("A=90" in t) != on for t in others)
    finally:
        panel.close()
        app.processEvents()
