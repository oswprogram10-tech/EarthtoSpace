"""ETS-M5B-1957-PROCUREMENT-GUARD-R1: read-only notice about strategic materials of a construction order.

The facts it pins (measured on main 622a0b8): in the 1957 start the four unbuilt space sites (Moon, Mars, low Earth orbit,
Ceres) have stockpile cap 0 for propellants and spacecraft modules, the automatic strategic reorder skips cap-0 goods
(orders.py), so an accepted order there stays 0/200 with its deposit held. The notice only says so; no rule, number, cap,
route, deposit or save is changed (the state hash and the saved bytes are compared below).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

from game.core.commands import BuildModuleCommand
from game.core.engine import SimulationCore
from game.core.persistence import save_simulation
from game.core.state_diff import build_state_diff
from game.economy import procurement_check as pc

ROOT = Path(__file__).resolve().parents[1]
S1957 = ROOT / "data" / "scenario_1957.json"
S2035 = ROOT / "data" / "scenario_2035.json"
SITES = ("earth_leo_hub", "luna_shackleton", "mars_arcadia", "asteroid_ceres")
KEY = "building.life_support_plant"
PROP, MODS = 50 - 47, 51 - 47  # stockpile columns of propellants and spacecraft modules


def _core(path=S1957, seed=1000) -> SimulationCore:
    return SimulationCore.load_scenario(path, seed=seed)


def _region(st, code: str) -> int:
    return int(st.region_code_to_idx[code])


def _order_all(core) -> None:
    st = core.state
    core.enqueue_commands(
        [BuildModuleCommand(country_id=int(st.region_owner_country_id[_region(st, c)]), site_id=_region(st, c), module_type_id=KEY) for c in SITES]
    )


# ------------------------------------------------------------------------------------------------------- the check
@pytest.mark.parametrize("code", SITES)
def test_1957_unbuilt_space_sites_are_blocked_with_exact_numbers(code):
    st = _core().state
    chk = pc.check_build_procurement(st, _region(st, code), KEY)
    assert chk is not None and chk.blocked
    blocked = {m.name: (m.need, m.on_hand, m.cap) for m in chk.lines if m.blocked}
    assert blocked == {"추진제": (15.0, 0.0, 0.0), "우주선 모듈": (2.0, 0.0, 0.0)}
    assert "자동 요청이 생기지 않습니다" in chk.text and "추진제 필요 15 / 보유 0" in chk.text and "우주선 모듈 필요 2 / 보유 0" in chk.text
    assert chk.deposit_cash > 0.0 and "$" in chk.text


def test_nothing_is_blocked_where_the_stock_cap_is_positive_or_no_strategic_material_is_needed():
    st = _core().state
    ksc = pc.check_build_procurement(st, _region(st, "earth_usa_ksc"), KEY)  # Earth port: cap > 0 and stock held
    assert ksc is not None and not ksc.blocked and ksc.text == ""
    assert pc.check_build_procurement(st, _region(st, "earth_usa_ksc"), "building.earth_farm") is None  # no strategic material
    st35 = _core(S2035).state
    for code in SITES:  # 2035 gives these sites stock and cap: same order, no warning
        c35 = pc.check_build_procurement(st35, _region(st35, code), KEY)
        assert c35 is not None and not c35.blocked and c35.text == ""
    assert pc.check_build_procurement(st, 0, "building.not_a_building") is None


def test_premise_cap_zero_means_no_automatic_reorder_and_cap_positive_does():
    """The sentence the notice prints ('no automatic request') is the existing rule, measured here, not assumed."""
    core = _core()
    _order_all(core)
    st = core.state
    moon = _region(st, "luna_shackleton")
    for _ in range(3):
        core.step_week()
    assert float(st.region_reorder_req[moon, PROP]) == 0.0 and float(st.region_reorder_req[moon, MODS]) == 0.0
    # a throw-away game where ONLY the cap differs (test-only edit of a copy, never of the data): the same rule now asks
    # for the goods in week 1 and the order is finished within 20 weeks, so cap 0 is the whole cause
    core2 = _core()
    s2 = core2.state
    m2 = _region(s2, "luna_shackleton")
    s2.region_stockpile_max[m2, PROP] = 2000.0
    s2.region_stockpile_max[m2, MODS] = 300.0
    core2.enqueue_commands([BuildModuleCommand(country_id=0, site_id=m2, module_type_id=KEY)])
    core2.step_week()
    assert float(s2.region_reorder_req[m2, PROP]) > 0.0
    for _ in range(19):
        core2.step_week()
    assert not any(int(x["region_id"]) == m2 for x in s2.construction_queue)


# --------------------------------------------------------------------------------------- the order and its status
def test_queued_orders_stay_unstarted_and_the_status_text_shows_the_engines_own_fields():
    core = _core()
    _order_all(core)
    core.step_week()
    st = core.state
    q = {int(x["region_id"]): x for x in st.construction_queue}
    assert len(q) == 4
    for code in SITES:
        r = _region(st, code)
        assert q[r]["points_done"] == 0.0 and q[r]["required_points"] == 200.0
        txt = pc.build_note(st, r, KEY, int(st.region_owner_country_id[r]))
        assert "주문 1건 접수됨" in txt and "진행 0 / 200" in txt and "예치금 합계 $" in txt
        assert f"${float(q[r]['escrow_cash']):,.3f}" in txt  # the held deposit, shown as it is
    moon, mars = _region(st, "luna_shackleton"), _region(st, "mars_arcadia")
    assert float(q[moon]["escrow_cash"]) == pytest.approx(6106.375) and q[moon]["materials_buffered"] == {"31": 3.0}
    assert float(q[mars]["escrow_cash"]) == pytest.approx(6457.0) and q[mars]["materials_buffered"] == {}
    assert "대기: 추진제 부족" in pc.build_note(st, moon, KEY, 0) and "확보한 일반 자재: 우주 합금 3" in pc.build_note(st, moon, KEY, 0)
    assert "대기: 우주 합금 부족" in pc.build_note(st, mars, KEY, 0)
    for _ in range(52):
        core.step_week()
    for code in SITES:
        item = next(x for x in st.construction_queue if int(x["region_id"]) == _region(st, code))
        assert item["points_done"] == 0.0 and float(item["escrow_cash"]) == pytest.approx(float(q[int(item["region_id"])]["escrow_cash"]))


@pytest.mark.slow
def test_260_weeks_later_nothing_has_changed():
    core = _core()
    _order_all(core)
    for _ in range(260):
        core.step_week()
    st = core.state
    assert all(float(x["points_done"]) == 0.0 for x in st.construction_queue) and len(st.construction_queue) == 4
    assert float(st.region_reorder_req[_region(st, "luna_shackleton"), PROP]) == 0.0


# --------------------------------------------------------------------------------------- it changes nothing
def _fingerprint(core) -> tuple[str, str]:
    p = ROOT / ".pytest_tmp_procurement.sgs"
    try:
        save_simulation(core, str(p))
        raw = hashlib.sha256(p.read_bytes()).hexdigest()
    finally:
        p.unlink(missing_ok=True)
    return core.state.compute_state_hash(), raw


def test_building_the_screen_data_changes_nothing_in_the_game():
    a, b = _core(), _core()
    for c in (a, b):
        _order_all(c)
    for _ in range(8):
        a.step_week()
        b.step_week()
        build_state_diff(a)  # only a is looked at every week
    assert _fingerprint(a) == _fingerprint(b)


def test_notes_are_only_on_the_players_own_sites():
    core = _core()
    _order_all(core)
    core.step_week()
    d = build_state_diff(core, player_country_id=0)
    notes = {r.code: [b.build_note for b in r.buildings] for r in d.regions if r.code in SITES}
    assert any("주문 1건 접수됨" in n for n in notes["luna_shackleton"]) and any("주문 1건 접수됨" in n for n in notes["mars_arcadia"])
    # SOV's LEO hub and EUR's Ceres are other countries' sites for player 0: nothing about their orders or materials
    assert not any(notes["earth_leo_hub"]) and not any(notes["asteroid_ceres"])
    d1 = build_state_diff(_core(), player_country_id=0)
    other = [b.build_note for r in d1.regions if r.code == "asteroid_ceres" for b in r.buildings]
    assert not any(other)


# ----------------------------------------------------------------------------------------------------------- screen
@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _panel(app, core, code):
    from game.ui.panels.region_inspector import RegionInspectorPanel

    p = RegionInspectorPanel()
    p.resize(520, 700)
    d = build_state_diff(core)
    p.update_state(d)
    p.set_selected_region(_region(core.state, code))
    p.update_state(d)
    p._tabs.setCurrentIndex(1)
    p._bldg_table.setCurrentCell(2, 0)  # life support plant (3rd row)
    app.processEvents()
    return p


def test_screen_shows_the_warning_before_the_order_and_the_status_after_it_and_still_orders(app):
    core = _core()
    p = _panel(app, core, "luna_shackleton")
    assert p._selected_building()[1].key == KEY
    assert p.build_note_shown() and "자동 요청이 생기지 않습니다" in p.build_note_text()
    sent = []
    p.command_emitted.connect(sent.append)
    assert p._btn_upgrade.isEnabled()
    p._on_upgrade_building()  # the order is NOT blocked: the notice is information only
    assert len(sent) == 1 and isinstance(sent[0], BuildModuleCommand) and sent[0].module_type_id == KEY
    core.enqueue_commands(sent)
    core.step_week()
    p2 = _panel(app, core, "luna_shackleton")
    assert p2.build_note_shown() and "주문 1건 접수됨" in p2.build_note_text() and "대기: 추진제 부족" in p2.build_note_text()
    assert "자재 조달 안내" in p2.build_note_text()  # the pre-order warning stays beside the status


def test_screen_hides_the_line_where_there_is_nothing_to_say(app):
    for core, code in ((_core(), "earth_usa_ksc"), (_core(S2035), "luna_shackleton")):
        p = _panel(app, core, code)
        assert not p.build_note_shown() and p.build_note_text() == ""


# ------------------------------------------------------------------- R2: several orders, scope, true status, cancel
def _two_orders(core):
    st = core.state
    moon = _region(st, "luna_shackleton")
    for _ in range(2):
        core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=moon, module_type_id=KEY)])
        core.step_week()
    return moon


def test_two_orders_on_the_moon_are_counted_summed_and_each_shown_with_its_own_reason():
    core = _core()
    moon = _two_orders(core)
    st = core.state
    q = [x for x in st.construction_queue if int(x["region_id"]) == moon]
    assert [round(float(x["escrow_cash"]), 3) for x in q] == [6106.375, 5144.599]
    assert sum(float(x["escrow_cash"]) for x in q) == pytest.approx(11250.9736842, abs=1e-6)
    txt = pc.build_note(st, moon, KEY, 0)
    lines = txt.split("\n")
    assert lines[0] == "주문 2건 접수됨 · 예치금 합계 $11,250.974"  # the real total held, not the first order's
    assert lines[1].startswith("1) 진행 0 / 200 · 대기: 추진제 부족 · 예치금 $6,106.375")
    assert lines[2].startswith("2) 진행 0 / 200 · 대기: 우주 합금 부족 · 예치금 $5,144.599")  # the second order's own shortage
    assert "우주 합금 3/6" in lines[1] and "우주 합금 0/6" in lines[2]
    assert "자재 조달 안내" in txt  # the pre-order warning stays after the status lines


def test_the_text_is_the_same_after_a_save_and_reload():
    from game.core.persistence import load_simulation

    core = _core()
    moon = _two_orders(core)
    path = ROOT / ".pytest_tmp_procurement_r2.sgs"
    try:
        save_simulation(core, str(path))
        loaded = load_simulation(str(path))
    finally:
        path.unlink(missing_ok=True)
    assert pc.build_note(loaded.state, moon, KEY, 0) == pc.build_note(core.state, moon, KEY, 0)
    assert "합계 $11,250.974" in pc.build_note(loaded.state, moon, KEY, 0)


def test_the_screen_data_carries_the_same_text_for_the_selected_building():
    core = _core()
    moon = _two_orders(core)
    d = build_state_diff(core, player_country_id=0)
    notes = [b.build_note for r in d.regions if r.region_id == moon for b in r.buildings if b.key == KEY]
    assert notes == [pc.build_note(core.state, moon, KEY, 0)] and notes[0].startswith("주문 2건 접수됨")


def test_scope_is_only_the_four_sites_of_a_1957_game():
    """2035, 1836, the M1 start and the other 1957 sites say nothing, even with an order waiting on the queue."""
    for path in (S2035, ROOT / "data" / "scenario_1836.json", ROOT / "data" / "m1_scenario.json"):
        core = SimulationCore.load_scenario(path, seed=1000)
        st = core.state
        d = build_state_diff(core, player_country_id=0)
        assert not any(b.build_note for r in d.regions for b in r.buildings), path.name
    core = _core(S2035)
    st = core.state
    moon = _region(st, "luna_shackleton")
    core.enqueue_commands([BuildModuleCommand(country_id=int(st.region_owner_country_id[moon]), site_id=moon, module_type_id=KEY)])
    core.step_week()
    assert any(int(x["region_id"]) == moon for x in st.construction_queue)  # a real queued order ...
    assert pc.build_note(st, moon, KEY, int(st.region_owner_country_id[moon])) == ""  # ... still no notice outside 1957
    st57 = _core().state
    assert not pc.in_scope(st57, _region(st57, "earth_usa_ksc"))  # a 1957 Earth port is not one of the four sites
    st57.start_year = 2035
    assert not pc.in_scope(st57, _region(st57, "luna_shackleton"))  # a save without the 1957 start year: out of scope


def test_a_paused_country_shows_the_pause_in_words_and_never_the_raw_code():
    core = _core()
    _order_all(core)
    core.step_week()
    st = core.state
    moon = _region(st, "luna_shackleton")
    st.country_construction_paused[0] = 1
    core.step_week()
    txt = pc.build_note(st, moon, KEY, 0)
    assert "대기: 국가 건설 일시중지" in txt and "PAUSED" not in txt and "MISSING_" not in txt


def test_the_engines_own_cancellation_returns_the_exact_residual_once_and_the_screen_has_no_cancel_command():
    core = _core()
    moon = _two_orders(core)
    st = core.state
    second = [x for x in st.construction_queue if int(x["region_id"]) == moon][1]
    qid, escrow = int(second["queue_id"]), float(second["escrow_cash"])
    money = st.total_system_money()
    treasury = float(st.country_treasury[0]) + float(st.country_investment_pool[0])
    assert core.cancel_construction_project(qid) is True
    assert float(st.country_treasury[0]) + float(st.country_investment_pool[0]) == pytest.approx(treasury + escrow, abs=1e-9)
    assert st.total_system_money() == pytest.approx(money, abs=1e-6)  # the deposit only moved back: nothing created or lost
    assert core.cancel_construction_project(qid) is False  # once
    assert float(st.country_treasury[0]) + float(st.country_investment_pool[0]) == pytest.approx(treasury + escrow, abs=1e-9)
    assert pc.build_note(st, moon, KEY, 0).startswith("주문 1건 접수됨 · 예치금 합계 $6,106.375")
    for rel in ("game/ui/panels/region_inspector.py", "game/ui/worker.py", "game/ui/main_window.py", "game/core/commands.py"):
        assert "cancel_construction" not in (ROOT / rel).read_text(encoding="utf-8"), rel  # still no UI/command path
