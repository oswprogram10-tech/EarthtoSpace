"""ETS-M5C-POLICY-EFFECT-COVERAGE-R1: what each policy really does, and where the screen says something else.

The normal tests pin facts of the engine as it is. The ``xfail(strict)`` tests ask for a screen that tells the truth and
fail today: that failure is the reproduction. When a text is corrected its test passes, strict makes that an error, and
the entry must be taken out of the list. The texts of D04 are left out: they are corrected in
m5c/d04-lifesupport-effects-r1 (4b32d5f).
"""

from __future__ import annotations

import re
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import m5c_policy_coverage as T  # noqa: E402

from game.ai.profiles import RLV_TECH_IDX  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core.commands import BuildModuleCommand, ReleaseRegionCommand, StartLawCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.politics.independence import compute_region_independence_metrics  # noqa: E402
from game.politics.laws import M3_LAW_GROUPS, compute_law_pass_chance  # noqa: E402
from game.politics.registry import registry, set_region_law  # noqa: E402

WEEKS = 16
INERT = [c for c, d in T.DESIGN.items() if d[0] == T.STORED]
MONEY_AND_PEOPLE = {"country_treasury", "country_investment_pool", "country_prestige", "country_ig_clout", "region_turmoil",
                    "bldg_taxes_paid", "bldg_wages_paid", "bldg_employed_by_prof", "bldg_job_slots", "bldg_active_pms",
                    "bldg_prev_tick_actual_output", "pop_cash", "pop_size", "pop_sol", "pop_radical_ratio",
                    "region_local_goods", "region_stockpile", "country_tech_progress"}


def _core(name: str = "scenario_2035") -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)


@lru_cache(maxsize=None)
def _orders(name: str):
    return T.without_law_orders(T.record_orders(name, WEEKS))


@lru_cache(maxsize=None)
def _end(name: str, category: str, value: int, orders: bool) -> dict:
    change = T.set_law(registry().category(category).slot, value) if category else None
    return T.play(name, WEEKS, change, _orders(name) if orders else None)


def _changed(name: str, category: str, a: int, b: int, orders: bool) -> set[str]:
    return T.different(_end(name, category, a, orders), _end(name, category, b, orders))


# ---------------------------------------------------------------------------------------------------- the whole table
def test_the_table_covers_every_category_and_every_reader_was_reviewed():
    reg = registry()
    assert set(T.DESIGN) == {c.id for c in reg.categories} and len(reg.options) == 157
    assert set(T.readers()) == set(T.REVIEWED), "new or removed law reader: look at it, then update REVIEWED and DESIGN"
    assert len(INERT) == 32
    used = {T.slot_names()[n] for where, names in T.readers().items() if T.REVIEWED[where] == T.EFFECT
            for n in names if n.startswith("LAW_SLOT_")}
    assert used == set(T.DESIGN) - set(INERT)


@pytest.mark.parametrize("orders", [False, True])
@pytest.mark.parametrize("name", T.SCENARIOS)
def test_every_option_of_the_32_stored_categories_changes_nothing(name, orders):
    """All 32 at once, round by round until each option was in force: the world stays that of the untouched scenario."""
    cats = [registry().category(c) for c in INERT]
    for k in range(max(len(c.options) for c in cats)):
        def change(st, k=k):
            for c in cats:
                st.country_laws[:, c.slot] = c.options[k % len(c.options)].value

        end = T.play(name, WEEKS, change, _orders(name) if orders else None)
        assert T.different(_end(name, "", 0, orders), end) == set()


@pytest.mark.parametrize("category", ["D03", "D04", "D06"])
@pytest.mark.parametrize("orders", [False, True])
def test_three_space_laws_move_only_approval_and_the_will_for_independence(category, orders):
    values = T.values_of(registry().category(category))
    for v in values[1:]:
        assert _changed("scenario_2035", category, values[0], v, orders) <= T.POLITICAL


@pytest.mark.parametrize("name", T.SCENARIOS)
@pytest.mark.parametrize("category", ["D02", "D05"])
def test_space_and_automation_laws_leave_taxes_jobs_output_and_people_alone(name, category):
    """Nobody gives orders: no tax cut, no licence fee, no saved labour, no radicals, no basic income."""
    values = T.values_of(registry().category(category))
    for v in values[1:]:
        assert _changed(name, category, values[0], v, False) <= T.POLITICAL
    assert not T.POLITICAL & MONEY_AND_PEOPLE


@pytest.mark.parametrize("name", T.SCENARIOS)
def test_licensed_automation_and_ubi_equal_the_ban_even_with_orders(name):
    for v in (1, 3):
        assert _changed(name, "D05", 0, v, True) <= T.POLITICAL


@pytest.mark.parametrize("name", T.SCENARIOS)
def test_free_market_and_charter_monopoly_are_the_same_world(name):
    for orders in (False, True):
        assert _changed(name, "D02", 2, 3, orders) == set()


# --------------------------------------------------------------------------------------------------- what does work
def test_the_effects_that_exist():
    from game.economy.income_v2 import clergy_support_by_value
    from game.economy.market import _trade_law_tariffs
    from game.space.missions import SafetyMode, preview_launch
    from game.space.tech import get_country_research_mult

    st = _core("scenario_1957").state
    site = next(r for r in range(st.region_id.shape[0]) if st.region_owner_country_id[r] == 0)
    cost = []
    for v in range(4):
        st.country_laws[0, K.LAW_SLOT_SPACE] = v
        cost.append(preview_launch(st, 0, "mission.first_satellite", SafetyMode.STANDARD, site).cash_cost)
    assert [round(c / cost[2], 2) for c in cost] == [0.70, 0.85, 1.0, 1.0]
    mult = []
    for v in range(4):
        st.country_laws[0, K.LAW_SLOT_AI] = v
        mult.append(get_country_research_mult(st, 0))
    assert [round(m / mult[0], 2) for m in mult] == [1.0, 1.0, 1.30, 1.0]
    assert [_trade_law_tariffs(v) for v in range(4)] == [(False, 0.0, 0.0), (True, 0.05, 0.15), (True, 0.05, 0.25),
                                                         (True, 0.0, 0.0)]
    assert len(set(clergy_support_by_value().tolist())) > 1
    assert "pop_cash" in _changed("scenario_1836", "A11", 0, 3, False)


@pytest.mark.parametrize("name", T.SCENARIOS)
def test_the_private_space_fund_has_none_of_its_design_conditions(name):
    """Design Era 5: the fund opens with a law above the state monopoly, the reusable launcher and a stable base
    (SoL >= 10, life support in surplus, market access >= 0.5). The game asks for the law only, in every era and for any
    building, on Earth too."""
    c = 4  # in 1836 a country whose economic system (B01) lets the state use the fund
    share = []
    for law in range(4):
        core = _core(name)
        st = core.state
        st.country_laws[c, K.LAW_SLOT_SPACE] = law
        assert int(st.country_tech_owned[c, RLV_TECH_IDX]) == 0
        st.country_treasury[c] += 1e7
        core.enqueue_commands([
            BuildModuleCommand(country_id=c, site_id=int(st.bldg_region_id[b]), module_type_id=st.bldg_idx_to_key[b])
            for b in range(st.bldg_region_id.shape[0])
            if st.region_owner_country_id[st.bldg_region_id[b]] == c and st.region_has_atmosphere[st.bldg_region_id[b]] == 1])
        core.apply_pending_commands()
        job = core.state.construction_queue[0]
        share.append(job["funded_investment_pool"] / job["escrow_cash"])
    assert share[0] == 0.0 and share[1] == share[2] == share[3] == pytest.approx(0.5)


def test_ten_of_the_sixteen_economic_permissions_have_no_command():
    from game.politics.permissions import matrix

    source = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "game").rglob("*.py"))
    named = {p for p in matrix() if f'"{p}"' in source}
    assert named == {"perm.new_construction", "perm.private_investment_funds", "perm.public_investment",
                     "perm.private_production_method", "perm.production_targets", "perm.import_export_decisions"}
    assert len(matrix()) == 16


def test_the_six_institutions_do_nothing():
    def change(st):
        st.country_institution_levels[:] = K.INSTITUTION_MAX_LEVEL

    for name in ("scenario_1836", "scenario_2035"):
        assert T.different(_end(name, "", 0, True), T.play(name, WEEKS, change, _orders(name))) == {
            "country_institution_levels"}


def test_only_two_categories_listen_to_a_regions_own_law():
    table = {"lawovr_region_uid", "lawovr_slot", "lawovr_value", "lawovr_authority", "lawovr_basis", "lawovr_since_week",
             "lawovr_until_week"}
    for name in ("scenario_1836", "scenario_2035"):
        plain = _end(name, "", 0, True)
        for deaf in (True, False):
            def change(st, deaf=deaf):
                for r in range(st.region_id.shape[0]):
                    for c in registry().categories:
                        if (c.id not in ("D03", "D04")) is deaf:
                            now = int(st.country_laws[st.region_owner_country_id[r], c.slot])
                            other = next(o.value for o in c.options if o.value != now)
                            set_region_law(st, r, c.slot, other, "regional_autonomy", "statute")

            changed = T.different(plain, T.play(name, WEEKS, change, _orders(name))) - table
            assert changed == (set() if deaf or name == "scenario_1836" else {"region_independence_will"})


def test_the_kinds_of_subject_differ_only_in_the_will_for_independence():
    """Design 8.4 2): tribute, customs and administration differ by kind. In the game only the autonomy A does."""
    ends = {}
    for kind in ("INDEPENDENT", "DOMINION", "PUPPET", "CHARTER_CORP"):
        core = _core()
        r = core.state.region_code_to_idx["luna_shackleton"]
        core.enqueue_commands([ReleaseRegionCommand(country_id=int(core.state.region_owner_country_id[r]), region_ids=(r,),
                                                    release_type=kind, custom_name="", play_as=False)])
        for _ in range(WEEKS):
            core.step_week()
        ends[kind] = T.fields(core.state)
    for kind in ("PUPPET", "CHARTER_CORP"):
        assert T.different(ends["DOMINION"], ends[kind]) <= T.POLITICAL | {"country_subject_type"}
        assert np.array_equal(ends["DOMINION"]["country_treasury"], ends[kind]["country_treasury"])


def test_a_federation_can_still_reach_the_crisis_line():
    core = _core()
    st = core.state
    r = st.region_code_to_idx["luna_shackleton"]
    c = int(st.region_owner_country_id[r])
    st.country_laws[c, K.LAW_SLOT_COLONY], st.country_laws[c, K.LAW_SLOT_LIFE_SUPPORT] = 3, 0
    st.country_tax_level[c] = 5
    here = st.pop_region_id == r
    st.pop_generation[here], st.pop_residency_years[here] = 2, 30.0
    m = compute_region_independence_metrics(st, r, advance_residency=False)
    assert m.autonomy_a == 90.0 and m.will_w >= 65.0


# ------------------------------------------------------------------------------------- player, AI, save
def test_a_player_can_enact_only_the_six_old_categories():
    shown = {o.option_id for g in M3_LAW_GROUPS for o in g.options}
    assert {registry().option(o).category_id for o in shown if o in registry().options} == {
        "D02", "D03", "D04", "D05", "D06", "B06"}
    core = _core("scenario_1836")
    laws = core.state.country_laws.copy()
    hidden = [o for o in registry().options if o not in shown]
    assert len(hidden) == 137
    for law_id in hidden:
        core.enqueue_commands([StartLawCommand(country_id=0, law_id=law_id)])
        assert core.apply_pending_commands() == []
        assert int(core.state.country_enacting_law_option[0]) == -1
    assert np.array_equal(core.state.country_laws, laws)


def test_every_law_passes_whatever_chance_is_shown():
    """The number on the screen sets the speed only: the least popular law is in force after a few weeks as well."""
    seen = []
    for g in M3_LAW_GROUPS:
        for o in g.options:
            core = _core()
            if int(core.state.country_laws[0, o.group_idx]) == o.value:
                continue
            chance = compute_law_pass_chance(core.state, 0, o.option_id)
            core.enqueue_commands([StartLawCommand(country_id=0, law_id=o.option_id)])
            weeks = 0
            while int(core.state.country_laws[0, o.group_idx]) != o.value:
                core.step_week()
                weeks += 1
                assert weeks <= 5
            seen.append((chance, weeks))
    assert len(seen) == 16 and min(seen)[0] < 0.5


def test_every_option_and_a_regional_exception_survive_a_save(tmp_path):
    for k in range(6):
        core = _core("scenario_1836" if k % 2 else "scenario_2035")
        st = core.state
        for c in registry().categories:
            st.country_laws[:, c.slot] = c.options[k % len(c.options)].value
            set_region_law(st, 0, c.slot, c.options[(k + 1) % len(c.options)].value, "special_zone", "charter")
        core.step_week()
        back = load_simulation(save_simulation(core, tmp_path / f"{k}.sgs"))
        assert T.different(T.fields(st), T.fields(back.state), ()) == set()
        assert back.state.compute_state_hash() == st.compute_state_hash()


# ------------------------------------------------------------------------------------------------------- ideologies
def test_the_36_ideologies_act_in_no_normal_game(monkeypatch):
    from game.politics import pol21

    monkeypatch.delenv(pol21.ENV_FLAG, raising=False)
    for name in T.SCENARIOS:
        core = _core(name)
        core.step_week()
        assert core.state.pol21 == {}
    rows = T.ideology_rows()
    assert len(rows) == 36 and sum(r["묶음"] == "미래" for r in rows) == 10


def test_even_the_trial_switch_gives_no_ideology_a_follower_and_only_1836_has_it():
    from game.politics import pol21

    path = ROOT / "data" / "scenario_1836.json"
    core = SimulationCore.load_scenario(path, seed=42, pol21=True)
    for _ in range(8):
        core.step_week()
    share = np.asarray(core.state.pol21["share"])
    assert share.shape[-1] == 37 and float(share[..., :36].sum()) == 0.0 and float(share[..., 36].min()) == 1.0
    for name in ("scenario_1957", "scenario_2035"):
        with pytest.raises(pol21.Pol21Error):
            SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42, pol21=True)


# ---------------------------------------------------------- the screen says something else (each failure = reproduced)
def _shown(name: str = "scenario_2035") -> dict[str, str]:
    groups = build_state_diff(_core(name), player_country_id=0).politics.law_groups
    return {o.option_id: f"{o.name} {o.effect_summary}" for g in groups for o in g.options}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="the law text promises an effect the game does not have")
@pytest.mark.parametrize("law_id, words, truth", T.FALSE_CLAIMS, ids=[f"{a[4:]}-{i}" for i, (a, _, _) in enumerate(T.FALSE_CLAIMS)])
def test_law_text_promises_only_real_effects(law_id, words, truth):
    assert words not in _shown()[law_id], truth


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="the 5% export duty of the approved rule is collected but not mentioned")
def test_the_protectionism_text_names_its_export_duty():
    assert re.search(r"수출\s*5%", _shown()["law.trade_protectionism"])


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="a law never fails, so the number is no chance of passing")
def test_the_screen_does_not_call_the_speed_a_chance():
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.politics_panel import PoliticsPanel

    app = QApplication.instance() or QApplication([])
    panel = PoliticsPanel()
    panel.update_state(build_state_diff(_core(), player_country_id=0))
    text = panel._law_summary_lbl.text()
    panel.deleteLater()
    app.processEvents()
    assert "통과확률" not in text


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="design 8.3.5: options without a subject are hidden by default")
def test_terraforming_is_not_offered_in_1836():
    assert "law.env_terraforming" not in _shown("scenario_1836")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="D06 value 3 (licensed) has no entry in the law list and is shown as unrestricted")
def test_the_licensed_environment_law_is_shown_by_its_name():
    core = _core()
    core.state.country_laws[0, K.LAW_SLOT_ENV] = 3
    group = next(g for g in build_state_diff(core, player_country_id=0).politics.law_groups if g.group_idx == K.LAW_SLOT_ENV)
    assert group.enacted_id != "law.env_unrestricted"
