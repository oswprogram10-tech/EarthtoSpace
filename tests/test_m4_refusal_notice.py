"""A refusal on the status line goes away when the player sends or gets through another order (Windows review P2).

Brazil, Paraíba: the manufactory is refused for want of alloys, then a farm is ordered and built. The old refusal used
to stay on the status line under the finished farm.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from game.core.commands import BuildModuleCommand  # noqa: E402

FAB, FARM = "building.earth_hitech_fab", "building.earth_farm"


@pytest.fixture
def win():
    from PySide6.QtWidgets import QApplication

    from game.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    w = MainWindow("data/scenario_1836.json", player_country_id=0, start_worker=False)
    st = w.worker._core.state
    bra = st.country_code_to_idx["BRZ"]
    w.worker.set_player_country(bra)
    w.site = next(r for r in range(st.region_id.shape[0])
                  if int(st.region_owner_country_id[r]) == bra and {(r, FAB), (r, FARM)} <= set(st.bldg_code_to_idx))
    w.bra = bra
    st.country_treasury[bra] += 1e6
    yield w
    w.close()


def _order(w, key):
    w._enqueue_ui_command(BuildModuleCommand(country_id=w.bra, site_id=w.site, module_type_id=key))


def _week(w):
    w._on_state_diff(w.worker._execute_one_week(True, 1, w.bra))


def test_the_refusal_is_gone_after_the_next_order_and_its_completion(win):
    st = win.worker._core.state
    farm = st.bldg_code_to_idx[(win.site, FARM)]
    level = int(st.bldg_level[farm])
    _order(win, FAB)
    _week(win)
    assert "증설 거부" in win._lbl_status.text() and "우주 합금" in win._lbl_status.text()
    _week(win)
    assert "증설 거부" in win._lbl_status.text()  # nothing else was ordered: the player can still read it
    _order(win, FARM)
    assert "거부" not in win._lbl_status.text()
    for _ in range(4):
        _week(win)
        assert "거부" not in win._lbl_status.text()
    assert int(st.bldg_level[farm]) == level + 1


def test_an_order_taken_after_a_late_refusal_clears_it_and_a_new_refusal_shows(win):
    _order(win, FAB)
    _week(win)
    old = win._lbl_status.text()
    win.worker.enqueue_command(BuildModuleCommand(country_id=win.bra, site_id=win.site, module_type_id=FARM))
    assert win._lbl_status.text() == old  # sent without the window (as if clicked while the refusal was on its way)
    _week(win)
    assert "거부" not in win._lbl_status.text()
    _order(win, FAB)
    _order(win, FARM)
    _week(win)
    assert "증설 거부" in win._lbl_status.text()  # one of this week's orders was refused: the player is told


def test_other_messages_are_not_touched(win):
    _order(win, FAB)
    _week(win)
    win._on_status_message("저장 완료: a.sgs")
    _order(win, FARM)
    _week(win)
    assert win._lbl_status.text() == "저장 완료: a.sgs"
