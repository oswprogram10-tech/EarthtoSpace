"""ETS-M5B-1957-PROCUREMENT-GUARD-R3: the whole window stays inside the free desktop and the notice / order button stay reachable.

Windows review of R2 (150 % desktop: 1280 x 680 free): the window's smallest size was 1298 x 781 (the largest minimum of any
panel in the stack, the politics panel's 672 px once its lists are filled), so the window did not fit, its bottom with the
order button lay below the screen, and a saved game that was opened made it 1305 x 781. The panels now sit in scrolled pages
(``PanelPage``), the map's minimum width no longer exceeds the lens bar's, and the window's smallest size is far inside
every free desktop. Measured here in logical pixels (the offscreen platform does not scale); real DPI stays a Windows check.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from test_m5b_arcadia_ui import game_font  # noqa: E402,F401

KEY = "building.life_support_plant"
# free desktop (logical px) of 1920x1080 at 100 %, 125 %, 150 % without the task bar, and the title bar the window needs
DESKTOPS = {"100%": (1920, 1040), "125%": (1536, 816), "150%": (1280, 680)}
TITLE_BAR = 32


def _window(app_scenario: str):
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import game.core.engine  # noqa: F401
    from game.ui.main_window import MainWindow

    w = MainWindow(app_scenario, player_country_id=0, start_worker=False)
    return app, w


def _settle(app, n: int = 6) -> None:
    for _ in range(n):
        app.processEvents()


def _two_moon_orders(w):
    from game.core.commands import BuildModuleCommand

    core = w.worker._core
    moon = int(core.state.region_code_to_idx["luna_shackleton"])
    d = None
    for _ in range(2):
        core.enqueue_commands([BuildModuleCommand(country_id=0, site_id=moon, module_type_id=KEY)])
        d = w.worker._execute_one_week(True, 1, 0)
    return moon, d


def _inside(widget, viewport) -> bool:
    """The widget's whole rectangle lies inside the viewport (both mapped to the viewport's coordinates)."""
    from PySide6.QtCore import QRect

    top_left = widget.mapTo(viewport, widget.rect().topLeft())
    return viewport.rect().contains(QRect(top_left, widget.size()))


def _reach(page, widget) -> bool:
    """Scroll the page as far as the mouse wheel / scroll bar / Tab key would, then the widget is wholly visible."""
    page.ensureWidgetVisible(widget, 0, 0)
    return _inside(widget, page.viewport())


@pytest.mark.parametrize("desk", sorted(DESKTOPS))
def test_window_fits_the_free_desktop_before_and_after_a_load(game_font, desk):
    from game.ui.window_fit import fitted

    app, w = _window(str(ROOT / "data" / "scenario_1957.json"))
    free_w, free_h = DESKTOPS[desk]
    try:
        for step in ("new_game", "loaded"):
            moon, d = _two_moon_orders(w) if step == "new_game" else (int(w.worker._core.state.region_code_to_idx["luna_shackleton"]), None)
            w._on_state_diff(d if d is not None else w.worker._execute_one_week(True, 1, 0))  # a state, as a load delivers it
            _settle(app)
            m = w.minimumSizeHint()
            assert m.width() <= free_w - 24 and m.height() <= free_h - TITLE_BAR - 24, (desk, step, m)  # inside, with slack
            r = fitted((1460, 900), (m.width(), m.height()), (0, 0, free_w, free_h))
            if r is not None:  # the start size the game gives on this desktop
                w.resize(r[2], r[3])
            w.show()
            _settle(app)
            assert w.width() <= free_w and w.height() + TITLE_BAR <= free_h, (desk, step, w.width(), w.height())
            assert w.minimumSizeHint().width() <= w.width() and w.minimumSizeHint().height() <= w.height()
    finally:
        w.close()


@pytest.mark.parametrize("desk", sorted(DESKTOPS))
def test_warning_status_and_order_button_are_reachable_after_a_load(game_font, desk):
    from game.ui.window_fit import fitted

    app, w = _window(str(ROOT / "data" / "scenario_1957.json"))
    free_w, free_h = DESKTOPS[desk]
    try:
        moon, d = _two_moon_orders(w)
        w._on_state_diff(d)
        m = w.minimumSizeHint()
        r = fitted((1460, 900), (m.width(), m.height()), (0, 0, free_w, free_h))
        w.resize(*( (r[2], r[3]) if r is not None else (1460, 900) ))
        w.show()
        w.activateWindow()
        _settle(app)
        for step in ("first", "after_reload"):
            if step == "after_reload":
                w._on_state_diff(w.worker._execute_one_week(True, 1, 0))  # the screen data is rebuilt and shown again
            w.region_inspector.set_selected_region(moon)
            w.switch_panel(0)
            ins = w.region_inspector
            ins._tabs.setCurrentIndex(1)
            ins._bldg_table.setCurrentCell(2, 0)  # the life support plant
            _settle(app)
            page = w._panel_stack.currentWidget()
            assert page.panel is ins
            assert ins.build_note_shown() and "주문 2건 접수됨" in ins.build_note_text() and "자재 조달 안내" in ins.build_note_text()
            # mouse / wheel: the page scrolls the whole panel into view; the button is then wholly visible
            assert _reach(page, ins._btn_upgrade), (desk, step)
            # the notice's own scroll area: its last line can be scrolled into view and it is not squeezed
            sc = ins.build_note_scroll()
            assert sc.height() >= 64 and ins.build_note_fit().needed_height_now() > 0
            sc.verticalScrollBar().setValue(sc.verticalScrollBar().maximum())
            assert sc.verticalScrollBar().maximum() + sc.verticalScrollBar().pageStep() >= ins._build_note_lbl.height()
            assert _reach(page, sc), (desk, step)
            # keyboard: Tab from the table reaches the order button and the page scrolls it into view
            ins._bldg_table.setFocus()
            for _ in range(12):
                if ins._btn_upgrade.hasFocus():
                    break
                w.focusNextPrevChild(True)  # what the Tab key does
                _settle(app, 2)
            assert ins._btn_upgrade.hasFocus(), (desk, step, type(w.focusWidget()).__name__)
            assert _inside(ins._btn_upgrade, page.viewport()), (desk, step)
    finally:
        w.close()


def test_the_orders_text_is_the_same_in_a_short_and_in_a_tall_window(game_font):
    app, w = _window(str(ROOT / "data" / "scenario_1957.json"))
    try:
        moon, d = _two_moon_orders(w)
        w._on_state_diff(d)
        w.show()
        texts = []
        for size in ((1280, 648), (1460, 900), (1280, 648)):
            w.resize(*size)
            w.region_inspector.set_selected_region(moon)
            w.region_inspector._tabs.setCurrentIndex(1)
            w.region_inspector._bldg_table.setCurrentCell(2, 0)
            _settle(app)
            texts.append(w.region_inspector.build_note_text())
        assert texts[0] == texts[1] == texts[2] and texts[0].startswith("주문 2건 접수됨 · 예치금 합계 $11,250.974")
    finally:
        w.close()


# ------------------------------------------------- the panel itself (moved here from the headless file: it needs Qt/EGL)
from game.core.commands import BuildModuleCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402

S1957 = ROOT / "data" / "scenario_1957.json"
S2035 = ROOT / "data" / "scenario_2035.json"


def _core(path=S1957, seed=1000):
    return SimulationCore.load_scenario(path, seed=seed)


def _region(st, code: str) -> int:
    return int(st.region_code_to_idx[code])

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


