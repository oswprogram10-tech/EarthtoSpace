"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: start dialog entry, worker start variant and the settlement tab."""

from __future__ import annotations

import os

import pytest

PySide6 = pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game.core.engine  # noqa: E402,F401  (engine before game.space)
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.core.commands import BuildModuleCommand, SettlementCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.space import settlement as S  # noqa: E402

SCEN = "data/scenario_2035.json"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _labels(d):
    return [d._scen_combo.itemText(i) for i in range(d._scen_combo.count())]


def test_start_dialog_offers_the_test_start_only_when_opted_in(app, monkeypatch):
    from game.ui.country_select import CountrySelectDialog

    monkeypatch.delenv(S.ENV_FLAG, raising=False)
    d = CountrySelectDialog(scenario_path=SCEN)
    assert S.START_LABEL not in _labels(d) and d.selected_start_variant == ""
    assert d._list.count() == 6
    monkeypatch.setenv(S.ENV_FLAG, "1")
    d = CountrySelectDialog(scenario_path=SCEN)
    assert d.selected_start_variant == "" and d._list.count() == 6  # the normal 2035 start stays the default
    i = _labels(d).index(S.START_LABEL)
    d._scen_combo.setCurrentIndex(i)
    assert d.selected_start_variant == S.START_VARIANT and d.selected_scenario_path.name == "scenario_2035.json"
    assert d._list.count() == 1 and d._list.item(0).text().startswith("[USA]")
    d._accept_selected()
    assert d.selected_country_id == 0
    d._scen_combo.setCurrentIndex(0)
    assert d.selected_start_variant == "" and d._list.count() == 6


def test_worker_loads_the_test_start_only_when_asked(app):
    from game.ui.worker import SimWorker

    w = SimWorker(SCEN, 0)
    assert w._core.state.m5b_settlement == {}
    w2 = SimWorker(SCEN, 0, start_variant=S.START_VARIANT)
    assert w2._core.state.m5b_settlement["start_variant"] == S.START_VARIANT
    with pytest.raises(ValueError):
        SimWorker(SCEN, 0, start_variant="other")


def test_tab_hidden_off_and_drives_the_flow_on(app):
    from game.ui.panels.space_agency_panel import SpaceAgencyPanel

    pnl = SpaceAgencyPanel()
    off = SimulationCore.load_scenario(SCEN)
    pnl.update_state(build_state_diff(off, player_country_id=0))
    assert not pnl._tabs.isTabVisible(pnl._settlement_tab_index)

    core = SimulationCore.load_scenario(SCEN, m5b_settlement=True)
    core.set_player_country(0)
    tab = pnl.settlement_tab
    got = []
    pnl.command_emitted.connect(got.append)
    pnl.update_state(build_state_diff(core, player_country_id=0))
    assert pnl._tabs.isTabVisible(pnl._settlement_tab_index)
    assert tab.gate_lbls["HAB"].text().startswith("부족 ✗ [거주 공간]")
    assert not tab.send_btn.isEnabled() and "거주 모듈이 없습니다" in tab.preview_lbl.text()
    assert tab.hab_btn.isEnabled()
    tab.hab_btn.click()
    assert isinstance(got[-1], BuildModuleCommand) and got[-1].module_type_id == S.HAB_KEY
    assert not tab.hab_btn.isEnabled()  # one click until the next week's result
    core.enqueue_commands([got[-1]])
    hb = next(b for b in range(core.state.bldg_id.shape[0])
              if core.state.bldg_idx_to_key[b] == S.HAB_KEY and core.state.bldg_region_id[b] == S.site_region(core.state))
    while int(core.state.bldg_level[hb]) == 0:
        core.step_week()
        pnl.update_state(build_state_diff(core, player_country_id=0))
        assert not tab.hab_btn.isEnabled()  # under construction: no second order
    assert all(lbl.text().startswith("충족") for lbl in tab.gate_lbls.values())
    tab.count_spin.setValue(25)
    tab.prof_combo.setCurrentIndex(tab.prof_combo.findData(6))
    assert tab.send_btn.isEnabled() and tab.preview_lbl.text().startswith("보낼 수 있음")
    tab.send_btn.click()
    cmd = got[-1]
    assert isinstance(cmd, SettlementCommand) and cmd.action == "dispatch" and cmd.count == 25 and cmd.request_id
    assert not tab.send_btn.isEnabled()
    core.enqueue_commands([cmd])
    core.step_week()
    pnl.update_state(build_state_diff(core, player_country_id=0))
    assert tab.voy_table.rowCount() == 1 and "이동 중" in tab.voy_table.item(0, 5).text()
    assert tab.send_btn.isEnabled()
    tab.count_spin.setValue(500)
    tab.origin_combo.setCurrentIndex(0)
    assert not tab.send_btn.isEnabled() or tab.preview_lbl.text().startswith("보낼 수 있음")
    # another country's view: read only
    pnl.update_state(build_state_diff(core, player_country_id=1))
    assert not tab.send_btn.isEnabled() and "소유국(USA)만" in tab.owner_lbl.text()


def test_main_window_passes_the_start_variant(app):
    from game.ui.main_window import MainWindow

    win = MainWindow(scenario_path=SCEN, player_country_id=0, start_worker=False, start_variant=S.START_VARIANT)
    try:
        assert win.worker._core.state.m5b_settlement
        assert win.space_agency_panel._tabs.isTabVisible(win.space_agency_panel._settlement_tab_index)
    finally:
        win.worker.stop()
        win.close()
        app.processEvents()
