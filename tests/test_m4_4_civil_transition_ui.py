"""ETS-M44-CIVIL-TRANSITION through the real game entry point (MainWindow + worker, offscreen Qt): the politics
screen's '정치운동 · 헌정 (시험)' tab shows the player's movement, enables each answer by the engine's own code,
emits the command, and the worker applies it; save -> load restores the transition. The tab is hidden when OFF and
never widens the panel. Profiles are SYNTHETIC and written to tmp_path."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys

import pytest

from game.core.commands import RespondMovementCommand
from game.core.constants import LAW_SLOT_EXECUTIVE, PROF_NAME_BY_ID
from game.core.persistence import save_simulation
from game.politics import civil_transition as CT
from game.politics.registry import registry

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PRU = 4
LIB = "ideo.classical_liberalism"


def _profile(path) -> str:
    prof = {"pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data", "available": {"PRU": [LIB]},
            "initial_share": [{"country": "PRU", "profession": p, "shares": {LIB: 0.45}} for p in PROF_NAME_BY_ID]}
    path.write_text(json.dumps(prof), encoding="utf-8")
    return str(path)


def _window(tmp_path, monkeypatch, civil=True):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    monkeypatch.setenv("ETS_POL21_PROFILE", _profile(tmp_path / "p.json"))
    if civil:
        monkeypatch.setenv("ETS_M44_CIVIL_TRANSITION", "1")
    else:
        monkeypatch.delenv("ETS_M44_CIVIL_TRANSITION", raising=False)
    from game.ui.main_window import MainWindow

    return MainWindow("data/scenario_1836.json", player_country_id=PRU, start_worker=False)


def test_main_window_answer_amend_implement_save_load(tmp_path, monkeypatch):
    w = _window(tmp_path, monkeypatch)
    try:
        worker, panel = w.worker, w.politics_panel
        diff = worker._execute_one_week(True, 1, PRU)
        panel.update_state(diff)
        assert "조직화 0%" in panel._civil_detail_lbl.text()  # forming: organisation grows with the organised share
        for _ in range(60):
            diff = worker._execute_one_week(True, 1, PRU)
            if worker._core.state.pol21["civil"]["movements"][0]["status"] != CT.FORMING:
                break
        panel.update_state(diff)
        assert panel._tabs.isTabVisible(panel._civil_tab_index)
        assert panel._civil_combo.count() == 1 and "조직된 요구" in panel._civil_combo.currentText()
        assert "측정함" in panel._civil_measure_lbl.text() and "입법기관 의결" in panel._civil_measure_lbl.text()
        assert "지지자(실제 인구)" in panel._civil_detail_lbl.text()
        btn = panel._civil_btns
        assert btn[CT.MAINTAIN].isEnabled() and btn[CT.AMEND].isEnabled()
        assert not btn[CT.AGREE].isEnabled() and CT.REASON_KO["HARD_EXISTENCE"] in panel._civil_reason_lbl.text()
        # choose A02 + A03 only (the same rule as the engine: the subset code)
        for ch in panel._civil_clause_chks:
            ch.setChecked(ch.property("cat") in ("A02", "A03"))
        assert btn[CT.AMEND].isEnabled()
        for ch in panel._civil_clause_chks:
            ch.setChecked(False)
        assert not btn[CT.AMEND].isEnabled()  # nothing chosen: BAD_CLAUSES, as the engine would answer
        for ch in panel._civil_clause_chks:
            ch.setChecked(ch.property("cat") in ("A02", "A03"))
        panel.update_state(diff)  # the weekly refresh keeps the player's choice
        assert sorted(panel._civil_picked()) == ["A02", "A03"]
        sent = []
        panel.command_emitted.connect(sent.append)
        btn[CT.AMEND].click()
        mid = int(panel._civil_combo.currentData())
        assert sent == [RespondMovementCommand(country_id=PRU, movement_id=mid, response="AMENDMENT",
                                               categories=("A02", "A03"))]
        worker.enqueue_command(sent[0])
        for _ in range(6):
            diff = worker._execute_one_week(True, 1, PRU)
            panel.update_state(diff)
        core = worker._core
        assert registry().option_at(LAW_SLOT_EXECUTIVE, int(core.state.country_laws[PRU, LAW_SLOT_EXECUTIVE])).id \
            == "law.a02_parliamentary"
        assert "시행" in panel._civil_amend_lbl.text() and "IMPLEMENTED" in panel._civil_ledger_lbl.text()
        path = save_simulation(core, tmp_path / "ui.sav")
        h = core.state.compute_state_hash()
        assert worker._try_load(str(path), 0, 1) == PRU
        assert worker._core.state.compute_state_hash() == h
        worker._execute_one_week(True, 1, PRU)
        led = [e["event"] for e in worker._core.state.pol21["civil"]["ledger"]]
        assert led.count("IMPLEMENTED") == 1
    finally:
        w.close()


def test_main_window_without_the_switch_has_no_civil_tab(tmp_path, monkeypatch):
    w = _window(tmp_path, monkeypatch, civil=False)
    try:
        diff = w.worker._execute_one_week(True, 1, PRU)
        w.politics_panel.update_state(diff)
        assert diff.politics.civil is None
        assert not w.politics_panel._tabs.isTabVisible(w.politics_panel._civil_tab_index)
    finally:
        w.close()


_LAYOUT_CHECK = r'''
import json, os, sys
import game.core  # noqa: F401
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QPushButton
app = QApplication.instance() or QApplication([])
from game.ui.main_window import MainWindow
w = MainWindow("data/scenario_1836.json", player_country_id=4, start_worker=False)
w.showMaximized() if sys.argv[1] == "max" else w.show()
for _ in range(60):
    d = w.worker._execute_one_week(True, 1, 4)
    if w.worker._core.state.pol21["civil"]["movements"][0]["status"] != "FORMING":
        break
w._on_state_diff(d)
w.switch_panel(3)
pp = w.politics_panel
tabs = pp._tabs
out = []
for scale in (1.0, 1.25, 1.5):
    pp.setStyleSheet("QWidget { font-size: %dpx; }" % round(12 * scale))
    for _ in range(3):
        app.processEvents()
    tabs.setTabVisible(pp._civil_tab_index, False)
    app.processEvents()
    without = pp.minimumSizeHint().width()
    tabs.setTabVisible(pp._civil_tab_index, True)
    tabs.setCurrentIndex(pp._civil_tab_index)
    for _ in range(3):
        app.processEvents()
    out.append((scale, "@civil_tab_adds_panel_width", pp.minimumSizeHint().width() - without, 0, True))
    area = pp._civil_scroll
    inner = area.widget()
    view = area.viewport().rect()
    for kind in (QComboBox, QPushButton, QLabel, QCheckBox):
        for x in inner.findChildren(kind):
            if not x.isVisibleTo(inner):
                continue
            need = x.sizeHint().width() if isinstance(x, (QPushButton, QCheckBox)) or (
                isinstance(x, QLabel) and not x.wordWrap()) else x.minimumSizeHint().width()
            g = QRect(x.mapTo(area.viewport(), QPoint(0, 0)), x.size())
            name = x.text() if isinstance(x, (QLabel, QPushButton, QCheckBox)) else type(x).__name__
            out.append((scale, name[:30], x.width(), need, g.left() >= 0 and g.right() <= view.right()))
    out.append((scale, "@inner_min_width", inner.minimumSizeHint().width(), view.width(), True))
print(repr((w.devicePixelRatioF(), w._panel_host.width(), out)))
w.close()
'''


@pytest.mark.parametrize("scale_factor,mode", [("1", "normal"), ("1.25", "normal"), ("1.25", "max")])
def test_civil_tab_fits_the_panel_at_every_text_size(tmp_path, scale_factor, mode):
    """Real window (offscreen Qt), politics screen, civil tab with an organised movement: the tab never widens the
    panel, nothing needs horizontal scrolling, and every button, checkbox, list and label is at least as wide as its
    own text needs and lies inside the visible width, at 100% / 125% display scale and 12/15/18px text."""
    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale_factor, ETS_POL21_EXPERIMENT="1",
               ETS_M44_CIVIL_TRANSITION="1", ETS_POL21_PROFILE=_profile(tmp_path / "p.json"))
    r = subprocess.run([sys.executable, "-c", _LAYOUT_CHECK, mode], capture_output=True, text=True, env=env,
                       timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    dpr, host, rows = ast.literal_eval(r.stdout.strip().splitlines()[-1])
    assert dpr == float(scale_factor) and host == 420
    names = {n for _s, n, *_ in rows}
    assert any(n.startswith("A0") for n in names) and CT.RESPONSE_KO[CT.AMEND] in names  # the real widgets
    for scale, name, width, need, inside in rows:
        if name == "@inner_min_width":
            assert width <= need, (scale, width, need)
        elif name == "@civil_tab_adds_panel_width":
            assert width <= need, (scale, width)
        else:
            assert width >= need and inside, (scale, name, width, need, inside)
