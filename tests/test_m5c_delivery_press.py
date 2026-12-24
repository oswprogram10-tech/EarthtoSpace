"""ETS-M5C-D04-SETTLEMENT-A R2: a press in the contract window orders only what it was pressed on (base, contract, load)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from game.core.persistence import save_simulation
from game.core.state_diff import build_state_diff
from game.economy import delivery_settlement as D
from game.ui.panels.region_inspector import RegionInspectorPanel
from game.ui.worker import SimWorker, _stamp_timeline
from tests.test_m5c_delivery_settlement import EUR, H2O, O2, ROOT, _core, _refusals, _rows, _sign, _week

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class Game:
    """Codex's case: at Arcadia oxygen contract 1 for 3 weeks and water contract 2 for 51, both signed in week 0."""

    def __init__(self, first: int = 3, second: int = 51):
        self.core, self.timeline, self.sent = _core(), 1, []
        _week(self.core, _sign(self.core, O2, weeks=first), _sign(self.core, H2O, weeks=second))
        assert _refusals(self.core) == []
        self.panel = RegionInspectorPanel()
        self.panel.command_emitted.connect(self.sent.append)
        self.panel.set_load_generation(1)
        self.panel.show()
        self.show_now()
        self.panel.set_selected_region(_rows(self.core)[0])
        self.dlg = self.panel.open_delivery_dialog()

    def show_now(self) -> None:
        self.panel.update_state(_stamp_timeline(build_state_diff(self.core, player_country_id=EUR), self.timeline))

    def week(self, *cmds, n: int = 1) -> None:
        for _ in range(n):
            _week(self.core, *cmds)
            cmds = ()
            self.show_now()

    def fill(self, **kw) -> None:
        for k, v in (dict(price="11", qty="1000", budget="60000", weeks="20") | kw).items():
            getattr(self.dlg, k).setText(v)

    def press(self, b) -> None:
        QTest.mousePress(b, LEFT)

    def release(self, b) -> None:
        QTest.mouseRelease(b, LEFT)

    def wiggle(self, b) -> None:
        """The held mouse leaves the button and comes back."""
        for q in (QPointF(-40.0, -40.0), QPointF(b.rect().center())):
            QApplication.sendEvent(b, QMouseEvent(QEvent.Type.MouseMove, q, QPointF(b.mapToGlobal(q.toPoint())),
                                                  Qt.MouseButton.NoButton, LEFT, Qt.KeyboardModifier.NoModifier))


@pytest.fixture
def g(app):
    x = Game()
    yield x
    x.panel.close()


def _ends(g) -> list[int]:
    return [c.contract_id for c in g.sent if c.action == "end"]


# ------------------------------------------------------------------------------------------------ ending
@pytest.mark.parametrize("wiggle", [False, True])
def test_a_press_on_an_expiring_contract_never_ends_the_next_one(g, wiggle):
    g.week()  # W2: contract 1 is in its last week
    assert g.dlg.contract.currentData() == 1
    g.press(g.dlg.end_button)
    g.week()  # contract 1 expires
    if wiggle:
        g.wiggle(g.dlg.end_button)
    g.release(g.dlg.end_button)
    assert g.sent == []
    assert g.dlg.contract.currentIndex() == -1 and not g.dlg.end_button.isEnabled()  # nothing is chosen for the player
    assert "계약 1" in g.dlg.message.text()
    g.week()
    assert g.dlg.contract.currentIndex() == -1
    g.dlg.contract.setCurrentIndex(g.dlg.contract.findData(2))  # chosen again: ends as before
    QTest.mouseClick(g.dlg.end_button, LEFT)
    assert _ends(g) == [2] and g.sent[0].region_uid == g.dlg.region_uid and g.sent[0].timeline == 1
    g.week(*g.sent)
    assert _refusals(g.core) == [] and g.core.state.m5c_delivery["contracts"][1]["end"] == 4


def test_a_click_that_comes_after_the_expiry_ends_nothing(g):
    g.week(n=2)
    QTest.mouseClick(g.dlg.end_button, LEFT)
    g.dlg.end_button.setFocus()
    QTest.keyClick(g.dlg, Qt.Key.Key_Return)
    assert _ends(g) == []


def test_a_choice_changed_during_the_press_cancels_it_also_when_changed_back(g):
    for back in (False, True):
        g.dlg.contract.setCurrentIndex(0)
        g.press(g.dlg.end_button)
        g.dlg.contract.setCurrentIndex(1)
        if back:
            g.dlg.contract.setCurrentIndex(0)
        g.wiggle(g.dlg.end_button)
        g.release(g.dlg.end_button)
        assert g.sent == []


def test_a_press_that_nothing_happened_to_ends_its_own_contract(g):
    g.dlg.contract.setCurrentIndex(1)
    g.press(g.dlg.end_button)
    g.week()  # a week passes and contract 2 goes on
    g.wiggle(g.dlg.end_button)
    g.release(g.dlg.end_button)
    assert _ends(g) == [2]


def test_the_space_key_is_a_press_too(g):
    g.week()
    b = g.dlg.end_button
    b.setFocus()
    QTest.keyPress(b, Qt.Key.Key_Space)
    g.week()
    QTest.keyRelease(b, Qt.Key.Key_Space)
    assert g.sent == []
    g.dlg.contract.setCurrentIndex(0)
    QTest.keyClick(b, Qt.Key.Key_Space)
    assert _ends(g) == [2]
    g.week(n=1)
    b.setFocus()
    QTest.keyClick(b, Qt.Key.Key_Return)
    assert _ends(g) == [2, 2]


def test_the_open_list_closes_when_its_rows_change(g):
    g.week()
    g.dlg.contract.showPopup()
    assert g.dlg.contract.view().isVisible()
    g.week()
    assert not g.dlg.contract.view().isVisible() and g.dlg.contract.currentIndex() == -1


# ------------------------------------------------------------------------------------------------ signing

def test_a_press_to_sign_never_signs_for_another_plant(app):
    g = Game(1, 1)
    st, (r, b) = g.core.state, _rows(g.core)
    # a second plant of the same kind at this base (test input: the row of another base's plant moved here)
    other = _rows(g.core, "earth_geo_station")[1]
    st.bldg_region_id[other] = r
    g.show_now()
    g.fill()
    first = int(st.bldg_uid[b])
    g.dlg.plant.setCurrentIndex(g.dlg.plant.findData((first, O2)))
    g.press(g.dlg.sign_button)
    st.bldg_level[b] = 0
    g.show_now()
    g.wiggle(g.dlg.sign_button)
    g.release(g.dlg.sign_button)
    assert g.sent == [] and g.dlg.plant.currentIndex() == -1 and not g.dlg.sign_button.isEnabled()
    g.dlg.plant.setCurrentIndex(0)
    QTest.mouseClick(g.dlg.sign_button, LEFT)
    assert [c.plant_uid for c in g.sent] == [int(st.bldg_uid[other])]
    g.panel.close()


def test_values_typed_during_the_press_cancel_it(app):
    g = Game(1, 1)
    g.fill()
    g.press(g.dlg.sign_button)
    g.dlg.budget.setText("600000")
    g.release(g.dlg.sign_button)
    assert g.sent == []
    QTest.mouseClick(g.dlg.sign_button, LEFT)
    assert [c.budget for c in g.sent] == [600_000.0]
    g.panel.close()


def test_signing_with_the_keyboard_alone(app):
    g = Game(1, 1)
    for box, v in ((g.dlg.price, "11"), (g.dlg.qty, "1000"), (g.dlg.budget, "60000"), (g.dlg.weeks, "20")):
        QTest.keyClicks(box, v)
    QTest.keyClick(g.dlg.weeks, Qt.Key.Key_Return)
    assert [(c.action, c.unit_price, c.qty_limit, c.budget, c.weeks) for c in g.sent] == [("sign", 11.0, 1000.0, 60000.0, 20)]
    g.week(*g.sent)
    assert _refusals(g.core) == [] and g.dlg.contract.currentData() == 3 and g.dlg.end_button.isEnabled()
    g.panel.close()


# ------------------------------------------------------------------------------------------------ loads
@pytest.mark.parametrize("which", ["end_button", "sign_button"])
def test_a_load_cancels_the_press_and_closes_the_window_at_once(g, which):
    g.fill()
    if which == "sign_button":
        g.week(n=3)
        g.fill()
    b, dlg = getattr(g.dlg, which), g.dlg
    if which == "end_button" or b.isEnabled():
        g.press(b)
    g.panel.set_load_generation(2)  # announced; the loaded game's screen has not come yet
    assert g.panel.delivery_dialog is None and not dlg.isVisible()
    g.wiggle(b)
    g.release(b)
    b.click()
    assert g.sent == []
    g.timeline = 2
    g.show_now()
    new = g.panel.open_delivery_dialog()
    assert new is not dlg
    new.contract.setCurrentIndex(0)
    QTest.mouseClick(new.end_button, LEFT)
    assert len(g.sent) == 1 and g.sent[0].timeline == 2


def test_a_failed_or_cancelled_load_leaves_the_window_and_its_buttons_as_they_were(app, tmp_path, monkeypatch):
    monkeypatch.setenv(D.ENV_FLAG, "1")
    w = SimWorker(ROOT / "data" / "scenario_2035.json", player_country_id=EUR)
    w._core.set_player_country(EUR)
    g = Game.__new__(Game)
    g.core, g.timeline, g.sent = w._core, w.timeline, []
    _week(g.core, _sign(g.core, O2, weeks=30))
    g.panel = RegionInspectorPanel()
    g.panel.command_emitted.connect(g.sent.append)
    w.timeline_changed.connect(g.panel.set_load_generation)
    g.panel.set_load_generation(w.timeline)
    g.panel.show()
    g.show_now()
    g.panel.set_selected_region(_rows(g.core)[0])
    g.dlg = g.panel.open_delivery_dialog()
    bad = tmp_path / "bad.sgs"
    bad.write_bytes(b"not a save")
    assert w._try_load(str(bad), EUR, 1) is None
    assert g.panel.delivery_dialog is g.dlg
    QTest.mouseClick(g.dlg.end_button, LEFT)
    assert _ends(g) == [1]
    # that order still waits in the worker when a load succeeds: dropped, the loaded game's contract 1 goes on
    said = []
    w.status_message.connect(said.append)
    path = save_simulation(g.core, tmp_path / "a.sgs")
    w.enqueue_command(g.sent[0])
    assert w._try_load(str(path), EUR, 1) == EUR
    assert g.panel.delivery_dialog is None
    w._execute_one_week(True, 1, EUR)
    assert w._core.state.m5c_delivery["contracts"][0]["end"] == 30 and any("공급 계약 명령 1건" in s for s in said)
    g.panel.close()


def test_the_engine_refuses_an_end_order_that_names_another_base():
    import dataclasses

    core = _core()
    _week(core, _sign(core, O2, weeks=30))
    cmd = dataclasses.replace(_sign(core), action="end", contract_id=1)
    _week(core, dataclasses.replace(cmd, region_uid=cmd.region_uid + 1))
    assert _refusals(core) == [D.R_CONTRACT] and core.state.m5c_delivery["contracts"][0]["end"] == 30
    _week(core, cmd)
    assert _refusals(core) == [] and core.state.m5c_delivery["contracts"][0]["end"] == 2


def test_the_buttons_stay_where_they_are_whatever_the_window_says(g):
    """A click aimed at "계약 끝내기" must not find "계약 맺기" under it because a longer text moved the rows."""
    g.fill()
    g.week()
    QApplication.processEvents()

    def places():
        QApplication.processEvents()
        return [(b.y(), b.height()) for b in (g.dlg.sign_button, g.dlg.end_button)], g.dlg.size()

    before = places()
    for text in ("", *D.REASON_KO.values()):
        g.dlg.message.setText(text)
        assert places() == before, text
    g.week()  # contract 1 expires: the longest text, and oxygen can be signed for again
    assert "계약 1" in g.dlg.message.text() and g.dlg.sign_button.isEnabled() and places() == before
    assert g.dlg.message.heightForWidth(g.dlg.message.width()) <= g.dlg.message.height()
