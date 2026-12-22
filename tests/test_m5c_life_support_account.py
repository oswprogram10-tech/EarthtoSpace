"""ETS-M5C-D04-LIFESUPPORT-R1: the life-support law's texts and the region window say what the game really does.

The first half measures the game itself (who gets oxygen and water, who pays), so the texts cannot drift from it: if a
later rule makes a law option change the shares or the payer, these tests fail and the texts must change with it."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

import game.core.engine as engine
from game.core.constants import (GOOD_ID_BY_CODE, LAW_SLOT_LIFE_SUPPORT, LAYER_EARTH, LOCAL_GOOD_OFFSET, LOCAL_OXYGEN,
                                 LOCAL_WATER, STOCKPILE_OFFSET)
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.semantic_hash import compute_semantic_hash
from game.core.state_diff import build_state_diff
from game.economy import life_support_account as LS
from game.economy.accounting import space_upkeep_contract_value
from game.politics.independence import compute_region_independence_metrics as metrics
from game.politics.laws import LAW_OPTION_BY_ID
from game.politics.registry import LAWOVR_COLUMNS, effective_law, set_region_law

ROOT = Path(__file__).resolve().parents[1]
O2, H2O = LOCAL_GOOD_OFFSET + LOCAL_OXYGEN, LOCAL_GOOD_OFFSET + LOCAL_WATER
TANK_O2, TANK_H2O = O2 - STOCKPILE_OFFSET, H2O - STOCKPILE_OFFSET


def _core(name: str = "scenario_2035", **kw):
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42, **kw)


def _at(st, code: str) -> int:
    return st.region_code_to_idx[code]


def _plants(st, r: int) -> np.ndarray:
    return np.flatnonzero((st.bldg_region_id == r) & (st.bldg_out_good_ids == O2).any(axis=1))


def _stop_making(st, r: int) -> None:
    """Test input: the base's plants have no jobs and nobody in them, so only the tank is left."""
    b = _plants(st, r)
    st.bldg_job_slots[b] = 0
    st.bldg_employed_by_prof[b] = 0
    st.bldg_employment_ratio[b] = 0.0


def _set_tank(st, r: int, share: float) -> None:
    people = float(st.pop_size[st.pop_region_id == r].sum())
    st.region_stockpile[r, TANK_O2] = st.region_stockpile[r, TANK_H2O] = share * people


# ------------------------------------------------------------------------------------------------------- the game itself
def test_no_option_changes_who_gets_or_who_pays():
    """The same 12 weeks under each option, one base short of oxygen: the same people, goods and money everywhere."""
    seen, approval, extraction = [], [], []
    for value in (0, 1, 2):
        core = _core()
        st = core.state
        st.country_laws[:, LAW_SLOT_LIFE_SUPPORT] = value
        luna = _at(st, "luna_shackleton")
        for w in range(12):
            if w == 6:
                _set_tank(st, luna, 0.4)
                _stop_making(st, luna)
            core.step_week()
        assert st.region_local_goods[luna, LOCAL_OXYGEN, 3] > 0.5
        seen.append([a.copy() for a in (st.region_local_goods, st.region_stockpile, st.pop_size, st.pop_cash, st.pop_sol,
                                        st.pop_radical_ratio, st.country_treasury, st.bldg_revenue, st.bldg_cash_reserve,
                                        st.bldg_efficiency, st.bldg_prev_tick_actual_output, st.region_weekly_deaths)])
        approval.append(st.country_ig_approval[0].copy())
        extraction.append(metrics(st, luna).taxation_t)
    for other in seen[1:]:
        assert all(np.array_equal(a, b) for a, b in zip(seen[0], other))
    # what the options do change, as their texts say
    assert extraction[0] - extraction[1] == 25.0 and extraction[1] == extraction[2]
    assert not np.array_equal(approval[0], approval[1]) and not np.array_equal(approval[1], approval[2])


@pytest.mark.parametrize("share", [0.0, 0.3, 1.0])
def test_a_short_tank_is_shared_and_money_plays_no_part(share):
    """Nothing, a part or all of the need in the tank, half the residents without any cash."""
    core = _core()
    st = core.state
    luna = _at(st, "luna_shackleton")
    core.step_week()
    _stop_making(st, luna)
    _set_tank(st, luna, share)
    here = np.flatnonzero(st.pop_region_id == luna)
    st.pop_cash[here[::2]] = 0.0
    people, tank = float(st.pop_size[here].sum()), float(st.region_stockpile[luna, TANK_O2])
    core.step_week()
    a = LS.account(st, luna)
    assert a.need == (people, people) and a.delivered == (tank, tank) and a.stock == (0.0, 0.0)
    assert st.region_local_goods[luna, LOCAL_OXYGEN, 3] == pytest.approx(1.0 - share)
    assert a.residents_paid == 0.0 and not st.pop_order_good_qty[:, [O2, H2O]].any()
    text = LS.panel_text(a)
    assert ("부족" in text) is (share < 1.0) and "주민 요금 없음" in text
    if share < 1.0:
        assert f"필요량의 {100 * (1 - share):.1f}%" in text and "거점 주민 모두 같은 비율" in text


def _watch_contracts(monkeypatch, core) -> dict:
    """Independent count of stage 4's contracts: the formula on the state stage 4 sees, paid in building order."""
    due, stage4 = {}, engine.stage4_clear_markets_and_trade

    def watched(st, *args, **kwargs):
        out = stage4(st, *args, **kwargs)
        due.clear()
        for b in np.flatnonzero((st.bldg_out_good_ids == O2).any(axis=1)).tolist():
            r = int(st.bldg_region_id[b])
            if st.region_has_atmosphere[r] or st.bldg_is_bankrupt[b] or st.bldg_level[b] <= 0:
                continue
            due[r] = due.get(r, 0.0) + space_upkeep_contract_value(
                b, r, int(st.bldg_tier[b]), float(st.bldg_efficiency[b]), st.bldg_level, st.bldg_employment_ratio,
                st.bldg_out_good_ids, st.bldg_out_qty_per_lvl, st.region_local_goods)
        return out

    monkeypatch.setattr(engine, "stage4_clear_markets_and_trade", watched)
    return due


def test_the_treasury_amount_is_the_contract_really_paid(monkeypatch):
    core = _core()
    st, due = core.state, _watch_contracts(monkeypatch, core)
    for _ in range(6):
        core.step_week()
        shown = LS.accounts(st, 0)
        assert shown and all(a.treasury_paid == pytest.approx(due[r]) and a.treasury_paid > 0 for r, a in shown.items())
    money = st.total_system_money()
    core.step_week()
    assert st.total_system_money() == pytest.approx(money, rel=1e-12)


def test_a_treasury_that_cannot_pay_pays_what_it_has_and_the_tank_still_serves(monkeypatch):
    core = _core()
    st = core.state
    core.step_week()
    luna = _at(st, "luna_shackleton")
    owner = int(st.region_owner_country_id[luna])
    st.region_local_goods[luna, [LOCAL_OXYGEN, LOCAL_WATER], 2] = 1e9  # test input: contracts far above the treasury
    due, money = _watch_contracts(monkeypatch, core), st.total_system_money()
    core.step_week()
    a = LS.account(st, luna)
    assert 0.0 < a.treasury_paid < 0.01 * due[luna] and st.country_treasury[owner] >= 0.0
    assert a.delivered == a.need and a.residents_paid == 0.0
    assert st.total_system_money() == pytest.approx(money, rel=1e-9)


def test_the_contract_is_paid_for_capacity_even_when_nothing_is_made():
    """Today's rule, said on the screen as "not by delivery": no ice, no oxygen made, the same contract."""
    core = _core()
    st = core.state
    core.step_week()
    luna = _at(st, "luna_shackleton")
    full = LS.account(st, luna).treasury_paid
    st.region_stockpile[luna, GOOD_ID_BY_CODE["goods.water_ice"] - STOCKPILE_OFFSET] = 0.0
    tank = float(st.region_stockpile[luna, TANK_O2])
    core.step_week()
    a = LS.account(st, luna)
    assert a.stock[0] == tank - a.delivered[0]  # nothing came in
    assert a.treasury_paid == pytest.approx(full, rel=0.05) and "인도량이 아니라 설비 가동 능력" in LS.panel_text(a)


# ------------------------------------------------------------------------------------------------ the law in force there
def test_a_base_with_its_own_law_and_the_week_it_ends(tmp_path):
    core = _core()
    st = core.state
    for _ in range(2):
        core.step_week()
    luna, leo = _at(st, "luna_shackleton"), _at(st, "earth_leo_hub")
    assert st.region_owner_country_id[luna] == st.region_owner_country_id[leo] and st.country_laws[0, LAW_SLOT_LIFE_SUPPORT] == 0
    set_region_law(st, luna, LAW_SLOT_LIFE_SUPPORT, 1, "regional_autonomy", "charter")
    public, market = (LAW_OPTION_BY_ID[x].name for x in ("law.ls_public_guarantee", "law.ls_market"))
    a, b = LS.account(st, luna), LS.account(st, leo)
    assert (a.law, a.own_law, a.own_law_until) == (public, True, -1) and "기한 없음" in LS.panel_text(a)
    assert (b.law, b.own_law, b.own_law_until) == (market, False, -1) and "본국 법" in LS.panel_text(b)
    end = int(st.current_week) + 2
    assert end == 4  # tick 4 is the screen's 2035 W05 (the top bar counts weeks from 1)
    st.lawovr_until_week[-1] = end
    core = load_simulation(save_simulation(core, tmp_path / "a.sgs"))
    st = core.state
    for _ in range(3):
        a, own = LS.account(st, luna), int(st.current_week) < end
        assert (a.law, a.own_law, a.own_law_until) == ((public, True, end) if own else (market, False, -1))
        # R1 showed the 0-based tick ("4주부터"), one week early on the screen; it is the top bar's date now
        assert ("2035년 W05부터는 본국 법" in LS.panel_text(a)) is own and "4주부터" not in LS.panel_text(a)
        assert metrics(st, luna).taxation_t - metrics(st, leo).taxation_t == (-25.0 if own else 0.0)
        if not own:  # the first week under the country's law is the week the panel named
            assert build_state_diff(core, player_country_id=0).tick.date_str == "2035년 W05"
        core.step_week()
    assert int(st.current_week) > end


def _end_at_year_boundary(tmp_path, name: str, r: int, until: int, weeks_before: int):
    """Shared check: an exception that ends at tick ``until``, saved and resumed ``weeks_before`` weeks earlier.
    The panel must name the same date the top bar shows in the first week the country's law is in force."""
    core = _core(name)
    st = core.state
    while int(st.current_week) < until - weeks_before:
        core.step_week()
    national = int(st.country_laws[int(st.region_owner_country_id[r]), LAW_SLOT_LIFE_SUPPORT])
    own_value = 1 if national != 1 else 2
    set_region_law(st, r, LAW_SLOT_LIFE_SUPPORT, own_value, "regional_autonomy", "charter")
    st.lawovr_until_week[-1] = until
    core = load_simulation(save_simulation(core, tmp_path / f"{name}.sgs"))
    st = core.state
    seen = []
    named = LS.account(st, r).own_law_until_date
    for _ in range(weeks_before + 2):
        a = LS.account(st, r)
        in_force = int(effective_law(st, r, LAW_SLOT_LIFE_SUPPORT))  # what this week's step reads
        date = build_state_diff(core, player_country_id=0).tick.date_str
        seen.append((date, a.own_law, in_force == own_value))
        assert a.own_law == (in_force == own_value) == (int(st.current_week) < until)
        if a.own_law:
            assert a.own_law_until_date == named and f"{named}부터는 본국 법" in LS.panel_text(a)
        core.step_week()
    first_national = next(d for d, own, _ in seen if not own)
    return named, first_national, seen


THREE_STARTS = [("scenario_2035", "luna_shackleton", 2035), ("scenario_1957", None, 1957), ("scenario_1836", None, 1836)]


def _region(name: str, code: str | None) -> int:
    """2035: the Moon base. 1957 and 1836 have no inhabited space base, so region 0 (first country) carries the
    exception; the panel rule does not depend on the layer."""
    return 0 if code is None else int(_core(name).state.region_code_to_idx[code])


@pytest.mark.parametrize("name, code, year", THREE_STARTS)
def test_the_end_week_across_the_new_year_matches_the_top_bar(tmp_path, name, code, year):
    """W52 -> next year's W01: tick 52 is the next year's first week, saved and resumed two weeks before."""
    named, first_national, seen = _end_at_year_boundary(tmp_path, name, _region(name, code), 52, 2)
    assert named == first_national == f"{year + 1}년 W01"
    assert [d for d, _, _ in seen] == [f"{year}년 W51", f"{year}년 W52", f"{year + 1}년 W01", f"{year + 1}년 W02"]
    assert [own for _, own, _ in seen] == [True, True, False, False]


@pytest.mark.parametrize("name, code, year", THREE_STARTS)
def test_the_end_week_inside_the_first_year(tmp_path, name, code, year):
    """The case found on Windows: a screen at W03 must name W04 for an exception that ends at tick 3."""
    named, first_national, seen = _end_at_year_boundary(tmp_path, name, _region(name, code), 3, 1)
    assert named == first_national == f"{year}년 W04"
    assert [d for d, _, _ in seen] == [f"{year}년 W03", f"{year}년 W04", f"{year}년 W05"]


def test_an_exception_that_has_not_started_or_is_about_another_law_is_not_shown():
    st = _core().state
    luna = _at(st, "luna_shackleton")
    set_region_law(st, luna, LAW_SLOT_LIFE_SUPPORT, 1, "regional_autonomy", "charter")
    st.lawovr_since_week[-1] = int(st.current_week) + 5
    assert not LS.account(st, luna).own_law
    st.lawovr_since_week[-1] = int(st.current_week)
    st.lawovr_slot[-1] = LAW_SLOT_LIFE_SUPPORT + 1
    assert not LS.account(st, luna).own_law and len(LAWOVR_COLUMNS) == 7


# ------------------------------------------------------------------------------------------------------------ the screen
def test_the_view_reads_only_and_survives_a_save(tmp_path):
    core = _core()
    assert not build_state_diff(core, player_country_id=0).life_support  # nothing has happened yet
    for _ in range(3):
        core.step_week()
    before = core.get_state_hash(), compute_semantic_hash(core.state)
    d = build_state_diff(core, player_country_id=0)
    assert (core.get_state_hash(), compute_semantic_hash(core.state)) == before
    bases = {r.region_id for r in d.regions if r.is_space and r.total_pop > 0 and (r.explored or r.owner_country_id == 0)}
    assert set(d.life_support) == bases and len(bases) >= 7
    again = build_state_diff(load_simulation(save_simulation(core, tmp_path / "s.sgs")), player_country_id=0)
    for r, a in d.life_support.items():
        assert LS.panel_text(again.life_support[r]) == LS.panel_text(a)


def test_an_unexplored_foreign_base_is_left_out():
    core = _core()
    st = core.state
    core.step_week()
    mars = _at(st, "mars_arcadia")
    assert mars in LS.accounts(st, 0) and st.region_owner_country_id[mars] != 0
    st.region_explored[mars] = 0
    assert mars not in LS.accounts(st, 0) and mars in LS.accounts(st, int(st.region_owner_country_id[mars]))


def test_a_plant_that_also_sells_something_else_is_not_guessed():
    core = _core()
    st = core.state
    core.step_week()
    luna = _at(st, "luna_shackleton")
    st.bldg_out_good_ids[_plants(st, luna)[0], 2] = 3
    a = LS.account(st, luna)
    assert a.treasury_paid is None and "구분할 수 없음" in LS.panel_text(a)


def test_the_law_texts_promise_nothing_the_game_does_not_do():
    for x in ("law.ls_market", "law.ls_public_guarantee", "law.ls_rationing"):
        text = LAW_OPTION_BY_ID[x].effect_summary
        assert "배분과 지급은 세 선택이 같음" in text and "이해집단 승인도" in text
        assert not any(word in text for word in ("무상", "무료", "-40%", "15%", "-5%", "저소득층"))
        assert ("+25" in text) is (x == "law.ls_market")
        assert ("미구현" in text) is (x != "law.ls_market")


def test_the_region_window_shows_the_lines_for_inhabited_bases_only():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.ui.panels.region_inspector import RegionInspectorPanel

    app = QApplication.instance() or QApplication([])
    core = _core()
    core.step_week()
    diff, panel = build_state_diff(core, player_country_id=0), RegionInspectorPanel()
    panel.update_state(diff)
    for r in diff.regions:
        panel.set_selected_region(r.region_id)
        text = panel._overview_lbl.text()
        assert ("국고 운영 계약금" in text) is (r.region_id in diff.life_support), r.name
        if r.layer == LAYER_EARTH:
            assert "생명유지 법" not in text
    assert app is not None
