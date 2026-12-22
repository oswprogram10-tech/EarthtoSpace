"""M5-C tech effect description + UI-ACC R3 together (main #53): the research table shows the 999999-sentinel start grants as "not
recorded" (never as 3,000 / 2,500), real completion costs, the 160 px progress column, the effect tooltip and the 99 % ceiling
wording at 100 / 125 / 150 % fonts, and none of it touches a game state or a save byte. Display only."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QHeaderView

import game.core.engine  # noqa: F401
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import START_GRANT_PROGRESS, build_state_diff
from game.space.tech import TECH_SPECS
from game.ui.panels.space_agency_panel import TECH_PROGRESS_COL_FLOOR, SpaceAgencyPanel

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _core(name="scenario_2035", seed=1000):
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=seed)


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_the_header_the_grant_text_the_research_cost_and_both_tooltips_agree(app, scale):
    core = _core()
    st = core.state
    c = 0
    t_grant = next(t for t in range(len(TECH_SPECS)) if st.country_tech_owned[c, t])
    assert float(st.country_tech_progress[c, t_grant]) == START_GRANT_PROGRESS  # the loader's 999999, kept as it is
    base = float(TECH_SPECS[1].cost)
    assert base == 3000.0
    # a tech research completed in play (progress above its cost, below the sentinel): shown at its base cost; start grants never are
    t_done = next(t for t in range(len(TECH_SPECS)) if not st.country_tech_owned[c, t])
    st.country_tech_owned[c, t_done] = 1
    st.country_tech_progress[c, t_done] = float(TECH_SPECS[t_done].cost) + 5.0
    d = build_state_diff(core, c)
    panel = SpaceAgencyPanel()
    panel.update_state(d)
    t = panel._tech_table
    f = QFont(t.font())
    f.setPointSizeF(f.pointSizeF() * scale)
    for w in (panel, t, t.horizontalHeader()):
        w.setFont(f)
    panel.resize(380, 700)
    panel.show()
    QApplication.processEvents()
    t._column_fit.refit()
    by = {t.item(i, 0).data(256): i for i in range(t.rowCount())}
    fm = QFontMetrics(t.font())
    for e in d.space_agency.techs:
        row = by[e.tech_id]
        prog, eff = t.item(row, 3), t.item(row, 4)
        if e.owned and e.idx == t_done:
            assert prog.text() == f"완료 · 당시 {TECH_SPECS[t_done].cost:,.0f}"
        elif e.owned:
            assert prog.text() == "완료 · 당시 비용 미기록" and "기록되지 않음" in prog.toolTip()  # not 3,000, not 2,500
            assert "3,000" not in prog.text() and "2,500" not in prog.text()
        assert eff.toolTip() == e.effect_summary == TECH_SPECS[e.idx].effect_summary  # the effect tooltip of the description change
        assert fm.horizontalAdvance(prog.text()) + 20 <= t.columnWidth(3)  # the progress text is never cut
    assert t.columnWidth(3) >= TECH_PROGRESS_COL_FLOOR == 160
    assert t.horizontalHeader().sectionResizeMode(3) == QHeaderView.ResizeMode.Fixed
    assert t.horizontalHeader().stretchLastSection()  # the effect column keeps the rest of the width
    for idx in (1, 4, 8):  # the 99 % ceiling wording is on the screen
        assert "99%" in t.item(by[TECH_SPECS[idx].tech_id], 4).toolTip()
    panel.close()


def test_a_1957_recorded_completion_is_kept_next_to_the_new_texts(app):
    core = _core("scenario_1957")
    st = core.state
    st.country_tech_owned[0, 1] = 1
    st.country_tech_progress[0, 1] = 36000.0
    panel = SpaceAgencyPanel()
    panel.update_state(build_state_diff(core, 0))
    t = panel._tech_table
    row = next(i for i in range(t.rowCount()) if t.item(i, 0).data(256) == TECH_SPECS[1].tech_id)
    assert t.item(row, 3).text() == "완료 · 당시 36,000" and "99%" in t.item(row, 4).toolTip()


def test_the_screen_changes_no_state_and_no_save_byte(app, tmp_path):
    core = _core()
    h0 = core.get_state_hash()
    b0 = save_simulation(core, tmp_path / "a.sav").read_bytes()
    panel = SpaceAgencyPanel()
    for _ in range(3):
        panel.update_state(build_state_diff(core, 0))
    assert core.get_state_hash() == h0
    b1 = save_simulation(core, tmp_path / "b.sav").read_bytes()
    assert hashlib.sha256(b0).hexdigest() == hashlib.sha256(b1).hexdigest()
    again = load_simulation(tmp_path / "b.sav")
    assert again.get_state_hash() == h0
    p2 = SpaceAgencyPanel()
    p2.update_state(build_state_diff(again, 0))
    assert [panel._tech_table.item(i, 3).text() for i in range(panel._tech_table.rowCount())] == \
           [p2._tech_table.item(i, 3).text() for i in range(p2._tech_table.rowCount())]
