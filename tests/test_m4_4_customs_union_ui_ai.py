"""ETS-M44 customs union: the screen, the AI and the engine use one rule (customs_union.action_block); the AI answers
from the measured record only; alerts; and the real window (offscreen Qt) through the worker, with save/resume."""

from __future__ import annotations

import itertools
import time

import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.ai.treaty_ai import evaluate_treaty_responses
from game.core.commands import CustomsUnionActionCommand, ProposeCustomsUnionCommand
from game.core.constants import LAW_SLOT_TRADE, TRADE_LAW_ISOLATIONISM
from game.core.engine import SimulationCore
from game.diplomacy import customs_union as CU
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F

S1836 = "data/scenario_1836.json"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def _idx(st, code: str) -> int:
    return list(st.country_idx_to_code).index(code)


def _on(seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, treaty_pilot=True)
    core.set_player_country(_idx(core.state, "PRU"))
    return core


def _week(core, cmds=(), ai: bool = True):
    st = core.state
    p = core.player_country_id
    core.enqueue_commands(list(cmds))
    if ai:
        n = int(st.country_id.shape[0])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c != p]))
    core.step_week()
    assert T.errors(st) == []
    return [r for c, r in core.last_command_rejections
            if isinstance(c, (ProposeCustomsUnionCommand, CustomsUnionActionCommand))]


def _all_subsets_agree(st) -> int:
    cv = CU.view(st)
    n = int(st.country_id.shape[0])
    checked = 0
    for c in range(n):
        others = [q for q in range(n) if q != c]
        for k in range(0, len(others) + 1):
            for inv in itertools.combinations(others, k):
                want = CU.action_block(st, c, "cu_propose", invitees=inv) or T.OK
                assert cv.propose_code(c, inv) == want, (c, inv)
                checked += 1
    return checked


def test_screen_proposal_verdict_equals_the_engine_rule_for_every_invitee_set():
    core = _on()
    st = core.state
    assert _all_subsets_agree(st) == 6 * 32
    _week(core, [ProposeCustomsUnionCommand(_idx(st, "PRU"), (_idx(st, "FRA"), _idx(st, "GBR")), 0.125, (), (), 2,
                                            20)], ai=False)
    _all_subsets_agree(st)  # PRU, FRA, GBR are now in an open union
    st.country_laws[_idx(st, "USA"), LAW_SLOT_TRADE] = TRADE_LAW_ISOLATIONISM
    _all_subsets_agree(st)
    assert CU.view(st).propose_code(_idx(st, "BRZ"), (_idx(st, "USA"),)) == "M44A_TRADE_CLOSED"


def test_snapshot_and_diff_carry_the_customs_view_only_when_on():
    off = SimulationCore.load_scenario(S1836, seed=1000)
    assert off.create_snapshot().treaty is None
    core = _on()
    snap = core.create_snapshot()
    assert snap.treaty.customs is not None and snap.treaty.customs.unions == ()
    assert snap.treaty.customs.history_lines[0].startswith("역사 기록(읽기 전용")


def _ai_formula(view, cid: int, uid: int):
    u = next(x for x in view.customs.unions if x.union_id == uid)
    others = [m.country_row for m in u.members if m.country_row != cid and m.status in
              (CU.M_INVITED, CU.M_SIGNED, CU.M_RATIFIED, CU.M_IN_FORCE)]
    pays = sum(view.law_duty(q, cid) for q in others)
    collects = sum(view.law_duty(cid, q) for q in others)
    return "cu_sign" if pays >= collects else "cu_decline"


@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_ai_answers_invitations_from_the_measured_record_and_ratifies(seed):
    core = _on(seed)
    st = core.state
    pru, fra, gbr, usa = (_idx(st, c) for c in ("PRU", "FRA", "GBR", "USA"))
    _week(core)  # one measured week
    assert _week(core, [ProposeCustomsUnionCommand(pru, (fra, gbr, usa), 0.125, (), (), 1, 20)]) == []
    snap = core.create_snapshot()
    expect = {c: _ai_formula(snap.treaty, c, 1) for c in (fra, gbr, usa)}
    for c in (fra, gbr, usa):
        cmds = [x for x in evaluate_treaty_responses(snap, c) if isinstance(x, CustomsUnionActionCommand)]
        assert [(x.union_id, x.action) for x in cmds] == [(1, expect[c])]
    _week(core)
    u = st.m44_treaty[CU.KEY]["unions"][0]
    got = {m["code"]: m["status"] for m in u["members"]}
    for c in (fra, gbr, usa):
        assert got[st.country_idx_to_code[c]] == (CU.M_SIGNED if expect[c] == "cu_sign" else CU.M_DECLINED)
    signed = [c for c in (fra, gbr, usa) if expect[c] == "cu_sign"]
    if signed:
        assert u["status"] == CU.SIGNED
        _week(core)  # the AI ratifies what it signed; the player has not
        assert all(m["status"] == CU.M_RATIFIED for m in u["members"] if m["code"] in
                   {st.country_idx_to_code[c] for c in signed})
        assert _week(core, [CustomsUnionActionCommand(pru, 1, "cu_ratify")]) == []
        assert u["status"] == CU.RATIFIED
    else:
        assert u["status"] == CU.REJECTED


def test_ai_does_not_answer_without_a_measured_week():
    core = _on()
    st = core.state
    core.enqueue_commands([ProposeCustomsUnionCommand(_idx(st, "PRU"), (_idx(st, "FRA"),), 0.125, (), (), 1, 20)])
    core.step_week()
    snap = core.create_snapshot()
    snap.treaty.measured_duty.clear()
    object.__setattr__(snap.treaty, "measured_week", -1)
    assert [x for x in evaluate_treaty_responses(snap, _idx(st, "FRA"))
            if isinstance(x, CustomsUnionActionCommand)] == []


def test_all_ai_never_proposes_or_leaves_a_union():
    core = _on()
    for _ in range(20):
        _week(core)
    assert CU.KEY not in core.state.m44_treaty


def test_player_alerts_for_union_steps():
    from game.core.state_diff import build_state_diff

    core = _on()
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    core.enqueue_commands([ProposeCustomsUnionCommand(pru, (fra,), 0.125, (), (), 1, 20)])
    core.step_week()
    diff = build_state_diff(core, pru)
    assert any(a.message.startswith("관세동맹 1: PRU 관세동맹 제안") for a in diff.alerts)
    core.enqueue_commands([CustomsUnionActionCommand(fra, 1, "cu_sign")])
    core.step_week()
    assert any("FRA 서명" in a.message for a in build_state_diff(core, pru).alerts)
    assert not any("관세동맹" in a.message for a in build_state_diff(core, _idx(st, "USA")).alerts)


# ----------------------------------------------------------------------------------------------- real window
def _window(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv(T.ENV_FLAG, "1")
    from game.ui.main_window import MainWindow

    return MainWindow(S1836, player_country_id=4, start_worker=False)


def _wait(app, cond, secs=60.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


def _select_union(pp, uid: int) -> None:
    for r in range(pp._cu_table.rowCount()):
        if pp._cu_table.item(r, 0).data(256) == uid:
            pp._cu_table.selectRow(r)
            pp._cu_table.setCurrentCell(r, 0)
            return
    raise AssertionError(f"union {uid} not in the table")


def test_real_window_customs_union_propose_answer_ratify_in_force_save_resume_leave(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch)
    app = QApplication.instance()
    try:
        worker, pp = w.worker, w.politics_panel
        st = worker._core.state
        pru = 4
        assert st.country_idx_to_code[pru] == "PRU"
        gbr = _idx(st, "GBR")

        def week():
            diff = worker._execute_one_week(True, 1, pru)
            w._on_state_diff(diff)
            return diff

        diff = week()
        pp._tabs.setCurrentIndex(pp._treaty_tab_index)
        tv = diff.politics.treaties
        # invite the countries whose AI prefers to join by the measured record shown in the tab (GBR, whose own
        # export duty to PRU is larger, would decline: that branch is covered by the AI test)
        picks = [q for q in range(6) if q != pru and tv.law_duty(q, pru) >= tv.law_duty(pru, q)][:2]
        assert len(picks) == 2 and gbr not in picks
        assert not pp._cu_box.isHidden() and pp._cu_table.rowCount() == 0
        texts = " ".join(x.text() for x in pp._cu_box.findChildren(type(pp._cu_propose_lbl)))
        assert CU.CET_SYNTHETIC_LABEL in texts and "전략 물자" in texts and "합치지 않으며" in texts
        assert "졸페라인" in pp._cu_history_lbl.text() and "강제 안 함" in pp._cu_history_lbl.text()
        assert not pp._cu_propose_btn.isEnabled() and "하나 이상" in pp._cu_propose_lbl.text()
        for q in picks:
            pp._cu_invitees[q].setChecked(True)
        assert pp._cu_propose_btn.isEnabled()
        pp._cu_delay_spin.setValue(1)
        pp._cu_duration_spin.setValue(20)
        pp._cu_propose_btn.click()
        diff = week()  # proposed; the AI answers in the next week
        u = st.m44_treaty[CU.KEY]["unions"][0]
        assert u["status"] == CU.PROPOSED and u["cet_rate"] == 0.125 and u["entry_delay"] == 1
        assert any(a.message.startswith("관세동맹 1: PRU 관세동맹 제안") for a in diff.alerts)
        assert "초청" in pp._cu_table.item(0, 1).text()
        assert pp._cu_invitees[picks[0]].text().endswith("(불가)")  # now in an open union
        assert not pp._cu_invitees[gbr].text().endswith("(불가)")
        assert not pp._cu_propose_btn.isEnabled() and "이미 다른 관세동맹" in pp._cu_propose_lbl.text()
        week()  # the AI members answer with the engine's codes
        u = st.m44_treaty[CU.KEY]["unions"][0]
        assert [m["status"] for m in u["members"]] == [CU.M_SIGNED] * 3 and u["status"] == CU.SIGNED
        _select_union(pp, 1)
        assert pp._cu_buttons["cu_ratify"].isEnabled() and not pp._cu_buttons["cu_sign"].isEnabled()
        # ETS-M44-CUSTOMS-FIX P2: not yet measured is not shown as a measured 0
        assert pp._cu_table.item(0, 5).text() == "미발효 · 측정 없음"
        pru_line = next(x for x in pp._cu_detail_lbl.text().split("<br>") if x.startswith("PRU:"))
        assert "실측: 미측정(" in pru_line and "실제 0" not in pru_line
        pp._cu_buttons["cu_ratify"].click()
        week()  # AI members ratified last week or this week
        week()
        u = st.m44_treaty[CU.KEY]["unions"][0]
        assert u["status"] in (CU.RATIFIED, CU.IN_FORCE)
        while u["status"] != CU.IN_FORCE:
            week()
        for _ in range(2):
            week()
        _select_union(pp, 1)
        assert pp._cu_table.item(0, 2).text() == "발효 중"
        detail = pp._cu_detail_lbl.text()
        assert CU.CET_SYNTHETIC_LABEL in detail and "PRU: 발효 중" in detail and "실측" in detail
        assert "전략 물자: 기존 규칙" in detail
        pru_line = next(x for x in detail.split("<br>") if x.startswith("PRU:"))
        assert "주 실측: 대외관세 0.0, 역내 유통분 도착 0.0, 면제 수출세 0.0 (측정함: 실제 0)" in pru_line
        assert "주 실측)" in pp._cu_table.item(0, 5).text()
        n_applied = u["weeks_applied"]
        # save and load through the worker's own thread loop
        path = tmp_path / "cu.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        h = worker._core.state.compute_state_hash()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        st = worker._core.state
        assert st.compute_state_hash() == h and T.errors(st) == []
        week()
        u = st.m44_treaty[CU.KEY]["unions"][0]
        assert u["weeks_applied"] == n_applied + 1  # continued, not booked twice
        _select_union(pp, 1)
        assert pp._cu_buttons["cu_leave"].isEnabled()
        pp._cu_buttons["cu_leave"].click()
        week()
        me = next(m for m in u["members"] if m["code"] == "PRU")
        assert me["notice_week"] >= 0
        _select_union(pp, 1)
        assert not pp._cu_buttons["cu_leave"].isEnabled() and "이미" in pp._cu_reason_lbl.text()
    finally:
        w.close()
