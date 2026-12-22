"""ETS-M5C-POLICY-UI-TRUTH-R1: the law list says what the game does, with the engine's own numbers, and promises nothing
else. The life-support law (D04) is corrected in its own change (PR #40) and left out here."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from game.core import constants as K
from game.core.commands import StartLawCommand
from game.core.engine import SimulationCore
from game.core.state_diff import build_state_diff
from game.economy.market import _trade_law_tariffs
from game.politics.independence import compute_region_independence_metrics
from game.politics.laws import LAW_GROUPS, M3_LAW_GROUPS, LawOptionSpec
from game.politics.registry import registry
from game.space.leases import evaluate_lease_consent
from game.space.missions import SafetyMode, preview_launch
from game.space.tech import get_country_research_mult

ROOT = Path(__file__).resolve().parents[1]
D04 = K.LAW_SLOT_LIFE_SUPPORT
OPTIONS: list[LawOptionSpec] = [o for g in (*LAW_GROUPS, *M3_LAW_GROUPS) for o in g.options if o.group_idx != D04]
NO_RULE_YET = ("law.space_privatization", "law.space_charter_monopoly", "law.col_direct_exploitation", "law.col_autonomy",
               "law.col_federation", "law.ai_human_licensed", "law.ai_licensed_agents", "law.ai_agi_governance",
               "law.ai_ubi_dividend", "law.env_unrestricted", "law.env_terraforming", "law.env_conservation")


def _core(name: str = "scenario_2035") -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)


def _groups(core) -> dict:
    return {g.group_idx: g for g in build_state_diff(core, player_country_id=0).politics.law_groups}


def _text(law_id: str) -> set[str]:
    return {f"{o.name} {o.effect_summary}" for o in OPTIONS if o.option_id == law_id}


def _promised(text: str) -> str:
    """The text without what it calls not built."""
    return ". ".join(p for p in text.split(". ") if "미구현" not in p)


@pytest.mark.parametrize("o", OPTIONS, ids=lambda o: f"{o.option_id}-{o.effect_summary[:6]}")
def test_no_text_promises_an_effect_the_game_does_not_have(o):
    gone = ("위신", "안정성", "세수", "면허세", "특허", "정치력", "종식", "드론", "일자리", "인력", "급진파", "소비", "산출",
            "상한", "과학력", "관광", "물류 비용", "생산성")
    promised = _promised(o.effect_summary)
    assert not [w for w in gone if w in promised]
    if o.option_id in NO_RULE_YET:
        assert "미구현" in o.effect_summary
        assert not re.search(r"\d", o.effect_summary.split("미구현")[0].split(". ")[-1]), "a number for a rule not decided"


def test_the_numbers_shown_are_the_engines():
    core = _core("scenario_1957")
    st = core.state
    site = next(r for r in range(st.region_id.shape[0]) if st.region_owner_country_id[r] == 0)
    cost, research = [], []
    for v in range(4):
        st.country_laws[0, K.LAW_SLOT_SPACE] = v
        cost.append(preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, site).cash_cost)
        st.country_laws[0, K.LAW_SLOT_AI] = v
        research.append(get_country_research_mult(st, 0))
    assert [round(100 * (c / cost[2] - 1)) for c in cost] == [-30, -15, 0, 0]
    assert all("발사비 -30%" in t for t in _text("law.space_state_monopoly"))
    assert all("발사비 -15%" in t for t in _text("law.space_ppp"))
    assert [round(100 * (m / research[0] - 1)) for m in research] == [0, 0, 30, 0]
    assert all("연구 효율 +30%" in t for t in _text("law.ai_agi_governance"))
    for v, law_id in ((1, "law.trade_mercantilism"), (2, "law.trade_protectionism")):
        _, out, into = _trade_law_tariffs(v)
        for t in _text(law_id):
            assert f"수출 {out * 100:.0f}% · 수입 {into * 100:.0f}%" in t
            assert f"수출 관세 {out * 100:.0f}%와 수입 관세 {into * 100:.0f}%" in t


def test_the_colony_texts_give_the_autonomy_the_rule_uses():
    core = _core()
    st = core.state
    r = st.region_code_to_idx["luna_shackleton"]
    c = int(st.region_owner_country_id[r])
    will = []
    for o in next(g for g in M3_LAW_GROUPS if g.group_idx == K.LAW_SLOT_COLONY).options:
        st.country_laws[c, K.LAW_SLOT_COLONY] = o.value
        m = compute_region_independence_metrics(st, r, advance_residency=False)
        assert f"거점 자치도 {m.autonomy_a:.0f}" in o.effect_summary
        will.append(m.will_w)
    assert will == sorted(will, reverse=True) and will[0] > will[-1]


def test_the_monopoly_text_on_leases_is_the_rule():
    st = _core().state
    found = False
    for r in np.flatnonzero(st.region_layer == K.LAYER_EARTH).tolist():
        host = int(st.region_owner_country_id[r])
        lessee = (host + 1) % st.country_id.shape[0]
        st.country_treasury[lessee] = 1e9
        for fee in np.arange(400.0, 15000.0, 50.0):
            st.country_laws[host, K.LAW_SLOT_SPACE] = 2
            if not evaluate_lease_consent(st, lessee, host, r, float(fee))[0]:
                continue
            st.country_laws[host, K.LAW_SLOT_SPACE] = 0
            assert evaluate_lease_consent(st, lessee, host, r, float(fee))[1] == "HOST_MONOPOLY_REFUSAL"
            assert evaluate_lease_consent(st, lessee, host, r, float(fee) * 1.5 + 100.0)[0]
            found = True
            break
        if found:
            break
    assert found


def test_the_speed_shown_is_the_progress_of_the_next_week():
    for law_id in ("law.space_state_monopoly", "law.ai_ubi_dividend", "law.trade_isolationism"):
        core = _core()
        slot = registry().options[law_id].slot if law_id in registry().options else K.LAW_SLOT_AI
        shown = next(o for o in _groups(core)[slot].options if o.option_id == law_id).weekly_step
        core.enqueue_commands([StartLawCommand(country_id=0, law_id=law_id)])
        core.step_week()
        # the clout the speed comes from moves a little within the week
        assert float(core.state.country_law_progress[0]) == pytest.approx(25.0 + shown, abs=1.0)


def test_the_panel_shows_a_speed_and_never_a_chance():
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.politics_panel import PoliticsPanel

    app = QApplication.instance() or QApplication([])
    panel = PoliticsPanel()
    panel.update_state(build_state_diff(_core(), player_country_id=0))
    text = panel._law_summary_lbl.text()
    combo = [panel._law_option_combo.itemText(i) for i in range(panel._law_option_combo.count())]
    panel.deleteLater()
    app.processEvents()
    assert "통과" not in text and text.count("시행 중") == 6 and "제정 속도 주당 +" in text
    assert combo and all("주당 +" in t for t in combo)


def test_terraforming_is_offered_only_where_there_is_a_celestial_body():
    def offered(core):
        return "law.env_terraforming" in {o.option_id for o in _groups(core)[K.LAW_SLOT_ENV].options}

    assert offered(_core()) and offered(_core("scenario_1957"))
    core = _core("scenario_1836")
    assert not offered(core)
    core.state.country_laws[0, K.LAW_SLOT_ENV] = 1  # already in force: shown as such
    assert offered(core) and _groups(core)[K.LAW_SLOT_ENV].enacted_id == "law.env_terraforming"


def test_a_law_outside_the_list_is_shown_by_its_registered_name():
    core = _core()
    core.state.country_laws[0, K.LAW_SLOT_ENV] = 3
    g = _groups(core)[K.LAW_SLOT_ENV]
    assert g.enacted_name == "인허가형 환경 규제" and not any(o.is_enacted for o in g.options)
    core.state.country_laws[0, K.LAW_SLOT_ENV] = -1
    assert _groups(core)[K.LAW_SLOT_ENV].enacted_name == "정해지지 않음"
