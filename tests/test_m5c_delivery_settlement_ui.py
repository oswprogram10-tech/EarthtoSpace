"""ETS-M5C-D04-SETTLEMENT-A: the region window's button and the contract window (own values only, stale clicks dropped)."""

from __future__ import annotations

import dataclasses
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from game.core.persistence import save_simulation
from game.core.state_diff import build_state_diff
from game.economy import delivery_settlement as D
from game.ui.panels.region_inspector import RegionInspectorPanel
from game.ui.worker import SimWorker, _stamp_timeline
from tests.test_m5c_delivery_settlement import EUR, ROOT, _core, _rows


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _panel(core, timeline: int = 0):
    p = RegionInspectorPanel()
    p.resize(520, 760)
    p.show()
    p.update_state(_stamp_timeline(build_state_diff(core, player_country_id=EUR), timeline))
    p.set_selected_region(_rows(core)[0])
    return p


def _fill(dlg, price="11", qty="1,000,000", budget="60000", weeks="20") -> None:
    for w, t in ((dlg.price, price), (dlg.qty, qty), (dlg.budget, budget), (dlg.weeks, weeks)):
        w.setText(t)


def test_the_button_is_only_there_with_the_setting_and_on_own_space_bases(app):
    off = _panel(_core(False))
    assert off._btn_delivery.isHidden() and off.open_delivery_dialog() is None
    core = _core()
    p = _panel(core)
    assert not p._btn_delivery.isHidden() and "실인도 정산" in p._overview_lbl.text()
    for r in (0, core.state.region_code_to_idx["luna_shackleton"]):  # Earth, another country's base
        p.set_selected_region(r)
        assert p._btn_delivery.isHidden() and "실인도 정산" not in p._overview_lbl.text()


def test_nothing_is_preset_and_one_click_sends_one_order(app):
    core = _core()
    p = _panel(core)
    sent = []
    p.command_emitted.connect(sent.append)
    QTest.mouseClick(p._btn_delivery, Qt.MouseButton.LeftButton)
    dlg = p.delivery_dialog
    assert [w.text() for w in (dlg.price, dlg.qty, dlg.budget, dlg.weeks)] == [""] * 4 and not dlg.sign_button.isEnabled()
    for bad in (dict(price="0"), dict(price="abc"), dict(budget="nan"), dict(weeks="1.5"), dict(weeks="inf"), dict(qty="-3")):
        _fill(dlg, **bad)
        assert not dlg.sign_button.isEnabled() and dlg.message.text() == D.REASON_KO[D.R_VALUES], bad
    _fill(dlg)
    QTest.mouseClick(dlg.sign_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(dlg.sign_button, Qt.MouseButton.LeftButton)
    assert len(sent) == 1 and (sent[0].unit_price, sent[0].budget, sent[0].weeks) == (11.0, 60000.0, 20)
    core.enqueue_commands(sent)
    core.step_week()
    assert core.last_command_rejections == []
    p.update_state(_stamp_timeline(build_state_diff(core, player_country_id=EUR), 0))
    assert dlg.price.text() == "11" and not dlg.sign_button.isEnabled()  # same plant and good: already signed
    assert dlg.message.text() == D.REASON_KO[D.R_DUPLICATE] and dlg.end_button.isEnabled()
    assert "계약 1 산소" in p._overview_lbl.text()
    dlg.close()
    assert p.delivery_dialog is None


def test_no_law_is_said_and_a_loaded_game_closes_the_window(app):
    core = _core()
    p = _panel(core)
    dlg = p.open_delivery_dialog()
    from game.core.constants import LAW_SLOT_LIFE_SUPPORT

    core.state.country_laws[EUR, LAW_SLOT_LIFE_SUPPORT] = 0
    p.update_state(_stamp_timeline(build_state_diff(core, player_country_id=EUR), 0))
    _fill(dlg)
    assert dlg.message.text() == D.REASON_KO[D.H_LAW] and not dlg.sign_button.isEnabled()
    p.update_state(_stamp_timeline(build_state_diff(core, player_country_id=EUR), 1))
    assert p.delivery_dialog is None and not dlg.isVisible()


def test_the_worker_drops_a_click_from_before_a_load_and_explains_a_refusal(app, tmp_path, monkeypatch):
    monkeypatch.setenv(D.ENV_FLAG, "1")
    w = SimWorker(ROOT / "data" / "scenario_2035.json", player_country_id=EUR)
    core = w._core
    core.set_player_country(EUR)
    p = _panel(core)
    sent = []
    p.command_emitted.connect(sent.append)
    dlg = p.open_delivery_dialog()
    _fill(dlg)
    dlg.sign_button.click()
    said = []
    w.status_message.connect(said.append)
    path = save_simulation(core, tmp_path / "a.sgs")
    assert w._try_load(str(path), EUR, 1) == EUR
    w.enqueue_command(sent[0])
    w._execute_one_week(True, 1, EUR)
    assert w._core.state.m5c_delivery["contracts"] == [] and any("공급 계약 명령 1건" in s for s in said)
    w.enqueue_command(dataclasses.replace(sent[0], timeline=w.timeline, budget=-1.0))
    w._execute_one_week(True, 1, EUR)
    assert "공급 계약 명령 거부" in w.last_refusal and D.REASON_KO[D.R_VALUES] in w.last_refusal
