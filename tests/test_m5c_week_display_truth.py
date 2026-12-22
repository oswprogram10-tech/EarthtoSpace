"""ETS-M5C-WEEK-DISPLAY-TRUTH-R1: weeks on screen read like the top bar, and cargo says only what is known.

Windows review (native, 125 %) found two display defects, both reproduced here from real runs:
* the polity page's delegation line gave internal week numbers ("0주부터", "52주 전까지") while the top bar says
  "2035년 W01"; the delegation itself (in force since <= week < until) was right and stays as it is;
* the cargo table printed the stored week raw ("W1" in 2035 W02, "W60" in 2036 W09) and, for cargo waiting at a hub
  for its next launch window, an arrival week already in the past ("W48" in 2035 W52).
Nothing in the simulation, the ledgers, the RNG or the save changes: checked by state hash and save bytes.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.constants import ESCROW_IN_TRANSIT, LAW_SLOT_COLONY
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import _format_week_date, build_state_diff
from game.core.week_label import week_date
from game.economy import cargo_eta as CE
from game.politics import polity_foundation as pf
from game.politics import registry as laws
from game.politics.registry import set_region_law

ROOT = Path(__file__).resolve().parents[1]
STARTS = {2035: "scenario_2035.json", 1957: "scenario_1957.json", 1836: "scenario_1836.json"}
DATE = re.compile(r"(\d{4})년 W(\d{2})")


def _core(year: int = 2035) -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / STARTS[year], seed=42)


def _step_with_ai(core: SimulationCore, player: int = 0) -> None:
    ids = [c for c in range(int(core.state.country_id.shape[0])) if c != player]  # as the game's worker does
    core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), ids))
    core.step_week()


def _dates_ok(text: str, start: int) -> bool:
    """Every week in ``text`` is a top-bar date (W01..W52, a year not before the start); no bare "W60"."""
    if re.search(r"(?<!\d{4}년 )W\d+", text):
        return False
    return all(int(y) >= start and 1 <= int(w) <= 52 for y, w in DATE.findall(text))


# ---------------------------------------------------------------------- the shared date words
@pytest.mark.parametrize("start", list(STARTS))
def test_one_date_rule_for_every_screen(start):
    for week in range(0, 400, 7):
        assert week_date(week, start) == _format_week_date(week, start)  # the top bar's own function
    assert week_date(0, start) == f"{start}년 W01" and week_date(51, start) == f"{start}년 W52"
    assert week_date(52, start) == f"{start + 1}년 W01" and week_date(103, start) == f"{start + 1}년 W52"


# ---------------------------------------------------------------------- (1) delegation line
def _delegation_text(st, r) -> str:
    return pf._delegation_fact(st, r).text


def test_delegation_line_uses_top_bar_dates_on_the_settlement_page():
    """The case of docs/m5c_delegation_week_followup.md (#40): in force from tick 10 to tick 52."""
    st = _core().state
    r = st.region_code_to_idx["luna_shackleton"]

    def said() -> str:
        row = next(x for x in pf.view(st, 0).settlements if x.ref == f"region:{int(st.region_uid[r])}")
        return next(f for f in row.facts if f.label == "통치 위임").text

    st.current_week = 10  # top bar: 2035 W11
    set_region_law(st, r, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")  # since tick 10
    st.lawovr_until_week[:] = 53  # in force for ticks 10..52; tick 52 = 2036 W01 is its last week
    text = said()
    assert "2035년 W11부터" in text and "2036년 W01까지" in text, text
    assert "10주부터" not in text and "53주 전까지" not in text, text
    st.current_week = 52  # 2036 W01: still in force, the line names this very week as the last
    assert "2036년 W01까지" in said()
    st.current_week = 53  # 2036 W02: ended
    assert said() == "지금 유효한 위임 없음, 끝난 기록 1건"


def test_windows_case_a_year_long_delegation_and_the_return_of_national_law():
    """Windows: set in 2035 W01 (tick 0) until tick 52 -> "0주부터 … 52주 전까지"; national law back in 2036 W01."""
    st = _core().state
    r = st.region_code_to_idx["luna_shackleton"]
    base = laws.effective_law(st, r, LAW_SLOT_COLONY)
    value = 3 if base != 3 else 2
    st.current_week = 0
    set_region_law(st, r, LAW_SLOT_COLONY, value, "federal_delegation", "charter")
    st.lawovr_until_week[:] = 52
    text = _delegation_text(st, r)
    assert "2035년 W01부터, 2035년 W52까지" in text and "0주부터" not in text and "52주 전까지" not in text, text
    st.current_week = 51  # 2035 W52: the last week in force
    assert laws.effective_law(st, r, LAW_SLOT_COLONY) == value and "2035년 W52까지" in _delegation_text(st, r)
    st.current_week = 52  # 2036 W01: the country's own law again (unchanged behaviour)
    assert laws.effective_law(st, r, LAW_SLOT_COLONY) == base
    assert _delegation_text(st, r) == "지금 유효한 위임 없음, 끝난 기록 1건"


def test_windows_case_a_delegation_set_in_week_52():
    """Windows: set in 2035 W52 (tick 51) -> "51주부터"; open-ended."""
    st = _core().state
    r = st.region_code_to_idx["luna_shackleton"]
    st.current_week = 51
    set_region_law(st, r, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")
    text = _delegation_text(st, r)
    assert "2035년 W52부터, 기한 없음" in text and "51주부터" not in text, text


@pytest.mark.parametrize("start", [1957, 1836])
def test_delegation_dates_follow_the_start_year(start):
    st = _core(start).state
    r = int(np.flatnonzero(st.region_owner_country_id == 0)[0])
    st.current_week = 50
    set_region_law(st, r, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")
    st.lawovr_until_week[:] = 55  # ticks 50..54: across the new year
    text = _delegation_text(st, r)
    assert f"{start}년 W51부터, {start + 1}년 W03까지" in text, text
    assert _dates_ok(text, start)


# ---------------------------------------------------------------------- (2) cargo: rules on hand-made rows
def _edge(st, periodic: bool) -> int:
    for e in range(int(st.edge_capacity_max.shape[0])):
        if float(st.edge_capacity_max[e]) > 0 and (int(st.edge_synodic_weeks[e]) > 1) == periodic:
            return e
    pytest.skip("no such edge in this scenario")


def _row(st, *, path, hop=0, eta=0, waiting=0) -> int:
    i = int(np.flatnonzero(st.escrow_status != ESCROW_IN_TRANSIT)[0])
    st.escrow_status[i] = ESCROW_IN_TRANSIT
    st.escrow_path_edges[i, :] = -1
    st.escrow_path_edges[i, :len(path)] = path
    st.escrow_path_len[i] = len(path)
    st.escrow_current_hop[i] = hop
    st.escrow_edge_id[i] = path[hop]
    st.escrow_eta_week[i] = eta
    st.escrow_waiting_window[i] = waiting
    return i


def test_moving_cargo_names_its_leg_arrival_in_top_bar_dates():
    st = _core().state
    e = _edge(st, True)
    st.current_week = 60  # 2036 W09
    last = CE.cargo_eta(st, _row(st, path=[e], eta=62))
    assert last.state == CE.MOVING and last.leg_arrival_week == 62
    assert last.text.startswith("구간 1/1 2036년 W11 목적지 도착 예정") and "W62" not in last.text
    mid = CE.cargo_eta(st, _row(st, path=[e, e], eta=62))
    assert "중계지" in mid.text and "최종 도착 주 미정" in mid.text
    now = CE.cargo_eta(st, _row(st, path=[e], eta=60))
    assert "이번 주(2036년 W09) 목적지 도착 처리" in now.text
    # the narrow cell keeps the leading fact and the unknown
    assert last.short == "2036년 W11 도착 예정"
    assert mid.short == "2036년 W11 중계지 도착 예정 · 최종 미정"
    assert now.short == "이번 주 도착 처리"


def test_waiting_cargo_never_shows_its_old_week_as_an_eta():
    st = _core().state
    e = _edge(st, True)
    st.current_week = 51  # 2035 W52; the stale week 47 is 2035 W48
    c = CE.cargo_eta(st, _row(st, path=[e, e], hop=1, eta=47, waiting=1))
    assert c.state == CE.WAITING and "창 대기" in c.text and "도착 주 미정" in c.text
    assert week_date(47, 2035) not in c.text and "W48" not in c.text
    from game.economy.logistics import compute_next_window_weeks

    is_open, wait = compute_next_window_weeks(51, int(st.edge_window_offset[e]), int(st.edge_synodic_weeks[e]))
    assert c.window_week == (51 if is_open else 51 + wait)
    assert week_date(c.window_week, 2035) in c.text and "수송 용량이 남아야 출발" in c.text
    assert c.short.startswith("창 대기 · ") and "W48" not in c.short
    assert c.short == ("창 대기 · 지금 출발 가능(용량 조건)" if is_open else f"창 대기 · 다음 창 {week_date(c.window_week, 2035)}")


def test_waiting_without_periodic_window_and_a_closed_leg():
    st = _core().state
    e = _edge(st, False)
    st.current_week = 5
    c = CE.cargo_eta(st, _row(st, path=[e, e], hop=1, eta=2, waiting=1))
    assert "창 열림" in c.text and "용량이 남아야" in c.text and c.short == "창 대기 · 지금 출발 가능(용량 조건)"
    st.edge_capacity_max[e] = 0.0
    b = CE.cargo_eta(st, _row(st, path=[e, e], hop=1, eta=2, waiting=1))
    assert b.state == CE.BLOCKED and "손실" in b.text and b.short == "경로 막힘 · 다음 주 손실"


# ---------------------------------------------------------------------- (2) cargo: a real 2035 game with AI
@pytest.fixture(scope="module")
def run2035():
    """62 weeks of the 2035 start, player country 0, AI for the rest (as the game window runs it). Records the
    table at the Windows weeks and checks every statement against what the next tick actually did."""
    core = _core(2035)
    st = core.state
    seen, wrong, checked, tables, hashes = {}, [], {"waiting": 0, "moving": 0}, {}, {}
    for _ in range(62):
        for i in np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT).tolist():
            c = CE.cargo_eta(st, i)
            key = (int(st.escrow_cargo_id[i]), c.hop, c.state)
            seen.setdefault(key, c.window_week if c.state == CE.WAITING else c.leg_arrival_week)
        before = {int(st.escrow_cargo_id[i]): (int(st.escrow_current_hop[i]), int(st.escrow_waiting_window[i]))
                  for i in np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT).tolist()}
        now = int(st.current_week)
        _step_with_ai(core)
        for i in range(int(st.escrow_status.shape[0])):
            cid = int(st.escrow_cargo_id[i])
            if cid not in before:
                continue
            hop0, wait0 = before[cid]
            gone = int(st.escrow_status[i]) != ESCROW_IN_TRANSIT
            if wait0 == 1 and (gone or int(st.escrow_waiting_window[i]) == 0):
                checked["waiting"] += 1
                if now < seen[(cid, hop0 + 1, CE.WAITING)]:
                    wrong.append(("left before the stated window", cid, now))
            elif wait0 == 0 and (gone or int(st.escrow_current_hop[i]) != hop0):
                checked["moving"] += 1
                if now != seen[(cid, hop0 + 1, CE.MOVING)]:
                    wrong.append(("leg ended in another week", cid, now))
        if st.current_week in (1, 51, 52, 60):
            hashes[st.current_week] = st.compute_state_hash()
            tables[st.current_week] = build_state_diff(core, player_country_id=0)
            assert st.compute_state_hash() == hashes[st.current_week]  # the table changes nothing
    return core, tables, checked, wrong


def test_every_statement_matched_what_the_simulation_then_did(run2035):
    _, _, checked, wrong = run2035
    assert checked["waiting"] > 20 and checked["moving"] > 200, checked
    assert wrong == []


def test_windows_case_week_2_and_week_60(run2035):
    _, tables, _, _ = run2035
    d1 = tables[1]
    assert d1.tick.date_str == "2035년 W02"
    rows = [e for e in d1.markets.in_transit if e.eta_week == 1]
    assert rows and all("2035년 W02" in e.status and e.status != "W1" for e in rows)  # was "W1"
    d60 = tables[60]
    assert d60.tick.date_str == "2036년 W09"
    for e in d60.markets.in_transit:
        assert _dates_ok(e.status, 2035), e.status  # was "W60" and the like
        if e.state == CE.MOVING:
            assert week_date(e.eta_week, 2035) in e.status


def test_windows_case_waiting_cargo_in_week_52(run2035):
    _, tables, _, _ = run2035
    d = tables[51]
    assert d.tick.date_str == "2035년 W52"
    waiting = [e for e in d.markets.in_transit if e.state == CE.WAITING]
    assert waiting and all(e.eta_week < 51 for e in waiting)  # the stored week is in the past, as on Windows
    for e in waiting:
        assert "창 대기" in e.status and week_date(e.eta_week, 2035) not in e.status, e.status
        assert _dates_ok(e.status, 2035)
        assert e.status_short.startswith("창 대기 · ") and week_date(e.eta_week, 2035) not in e.status_short
    assert all(_dates_ok(e.status, 2035) for e in tables[52].markets.in_transit)  # 2036 W01


def test_the_table_after_save_and_load_is_the_same(run2035, tmp_path):
    core, _, _, _ = run2035
    before = build_state_diff(core, player_country_id=0).markets.in_transit
    path = save_simulation(core, tmp_path / "w.sav")
    loaded = load_simulation(path)
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    after = build_state_diff(loaded, player_country_id=0).markets.in_transit
    assert [(e.cargo_id, e.eta_week, e.state, e.status, e.status_short) for e in after] == \
        [(e.cargo_id, e.eta_week, e.state, e.status, e.status_short) for e in before]
    assert any(e.state == CE.WAITING for e in after) or any(e.state == CE.MOVING for e in after)


# ---------------------------------------------------------------------- three starts, ON/OFF, nothing changes
@pytest.mark.parametrize("start", list(STARTS))
def test_three_starts_show_only_top_bar_dates(start, monkeypatch):
    monkeypatch.setenv(pf.ENV_FLAG, "1")
    core = _core(start)
    for _ in range(6):
        _step_with_ai(core)
    d = build_state_diff(core, player_country_id=0)
    assert d.tick.date_str == week_date(6, start)
    for e in d.markets.in_transit:
        assert e.status and _dates_ok(e.status, start), e.status
    for row in (d.polity.settlements if d.polity is not None else ()):
        for f in row.facts:
            if f.label == "통치 위임":
                assert _dates_ok(f.text, start), f.text


@pytest.mark.parametrize("polity_on", [False, True])
def test_the_display_changes_no_state_and_no_save(polity_on, monkeypatch, tmp_path):
    """The same 12 weeks with the screens read every week and without: equal hash and equal save bytes."""
    if polity_on:
        monkeypatch.setenv(pf.ENV_FLAG, "1")
    else:
        monkeypatch.delenv(pf.ENV_FLAG, raising=False)
    plain, watched = _core(), _core()
    for _ in range(12):
        _step_with_ai(plain)
        _step_with_ai(watched)
        build_state_diff(watched, player_country_id=0)
    assert plain.state.compute_state_hash() == watched.state.compute_state_hash()
    a = save_simulation(plain, tmp_path / "a.sav").read_bytes()
    b = save_simulation(watched, tmp_path / "b.sav").read_bytes()
    assert a == b


# ---------------------------------------------------------------------- route names are the public route table's
def test_places_named_in_the_cargo_text_are_the_public_route_tables(run2035):
    """Hubs and stopovers are named exactly as the launch-window table (``markets.edges``, shown to every player)
    names that route's ends; "(미탐사)" in a name is the scenario's own name, not a hidden fact."""
    _, tables, _, _ = run2035
    pats = (re.compile(r"^(.+)에서 구간 \d+/\d+ 창 대기"), re.compile(r"중계지 (.+?) 도착"))
    named = 0
    for d in tables.values():
        public = {e.from_name for e in d.markets.edges} | {e.to_name for e in d.markets.edges}
        for e in d.markets.in_transit:
            for p in pats:
                m = p.search(e.status)
                if m:
                    named += 1
                    assert m.group(1) in public, e.status
    assert named > 20


def test_an_unexplored_foreign_hub_is_named_as_the_route_table_names_it():
    st = _core().state
    e = _edge(st, True)
    hub = int(st.edge_from_region[e])
    st.region_explored[hub] = 0
    st.region_owner_country_id[hub] = 1  # another country's site, unexplored by player 0
    st.current_week = 3
    c = CE.cargo_eta(st, _row(st, path=[e, e], hop=1, eta=2, waiting=1))
    assert c.text.startswith(f"{st.region_display_names[hub]}에서 구간 2/2 창 대기")
    assert "소유" not in c.text and "주민" not in c.text  # a route place only: no owner, people or goods


# ---------------------------------------------------------------------- the cargo table on screen (offscreen Qt)
def test_the_narrow_cargo_table_shows_the_short_status_whole_and_the_sentence_as_tooltip(run2035):
    """In the window the panel is 420 px wide (main_window ``_panel_host``) and each column 100 px. The status column
    takes the width its short text needs, so no short status is cut; the whole sentence is the row's tooltip."""
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

    app = QApplication.instance() or QApplication([])
    from game.ui.panels.market_logistics_panel import MarketLogisticsPanel

    _, tables, _, _ = run2035
    host = QWidget()
    host.setFixedWidth(420)
    QVBoxLayout(host).addWidget(panel := MarketLogisticsPanel())
    host.resize(420, 760)
    host.show()
    t = panel._cargo_table
    for week in (1, 51, 60):
        d = tables[week]
        panel.update_state(d)
        app.processEvents()
        assert t.rowCount() == len(d.markets.in_transit) > 0
        shown = [t.item(row, 4).text() for row in range(t.rowCount())]
        assert shown == [e.status_short for e in d.markets.in_transit]
        assert all(_dates_ok(x, 2035) and not re.fullmatch(r"W\d+", x) for x in shown)
        for row, e in enumerate(d.markets.in_transit):
            assert all(t.item(row, col).toolTip() == e.status for col in range(5))
        fm = t.fontMetrics()
        assert t.columnWidth(4) >= max(fm.horizontalAdvance(x) for x in shown)  # the cell text is not cut
        assert [t.columnWidth(k) for k in range(4)] == [t.horizontalHeader().defaultSectionSize()] * 4  # others as before
    assert t.horizontalHeaderItem(4).text() == "지금 상태" and "마우스" in t.horizontalHeaderItem(4).toolTip()
    host.close()
    host.deleteLater()


# ---------------------------------------------------------------------- the right end stays in view when a week widens
def _year_end_tables():
    """The real 2035 tables of 2035 W51, W52, 2036 W01 and W02 (internal weeks 50..53), as the window gets them."""
    core = _core(2035)
    out = {}
    while core.state.current_week < 53:
        _step_with_ai(core)
        if core.state.current_week >= 50:
            out[int(core.state.current_week)] = build_state_diff(core, player_country_id=0)
    return [out[w] for w in (50, 51, 52, 53)]


def test_a_table_at_its_right_end_stays_there_when_a_new_week_widens_the_status():
    """Windows 125 %: scrolled fully right in 2035 W51, the W52 status widened column 5 (171 -> 199 px) and its right
    27 px were cut until the user scrolled again. Scrolled a column at a time, the right end was a column number: it
    grew with the column while the value stayed, and when the number stayed the same the last column was not aligned
    again (here 2036 W01 -> W02, 195 -> 204 px, 9 px cut). Font widths differ between machines, so the transition where
    the column grows is measured and the viewport set between the two widths, as it was on Windows."""
    import os

    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QTabWidget, QVBoxLayout, QWidget

    app = QApplication.instance() or QApplication([])
    from game.ui.panels.market_logistics_panel import MarketLogisticsPanel

    tables = _year_end_tables()
    assert [d.tick.date_str for d in tables] == ["2035년 W51", "2035년 W52", "2036년 W01", "2036년 W02"]
    host = QWidget()
    lay = QVBoxLayout(host)
    lay.setContentsMargins(4, 4, 4, 4)
    lay.addWidget(panel := MarketLogisticsPanel())
    tabs = panel.findChildren(QTabWidget)[0]
    tabs.setCurrentIndex(tabs.count() - 1)
    t, bar = panel._cargo_table, panel._cargo_table.horizontalScrollBar()
    expect = os.environ.get("ETS_EXPECT_SCALE")
    if expect:
        assert host.devicePixelRatioF() == pytest.approx(float(expect))

    def at(width: int) -> None:
        host.setFixedWidth(width)
        host.resize(width, 760)
        for _ in range(5):
            app.processEvents()

    def show(d) -> None:
        panel.update_state(d)
        for _ in range(5):
            app.processEvents()

    def cut() -> int:
        return max(0, t.columnViewportPosition(4) + t.columnWidth(4) - t.viewport().width())

    host.show()
    at(420)  # the window's side panel
    widths = []
    for d in tables:
        show(d)
        widths.append(t.columnWidth(4))
        assert [t.item(r, 4).text() for r in range(t.rowCount())] == [e.status_short for e in d.markets.in_transit]
        assert all(t.item(r, 4).toolTip() == e.status for r, e in enumerate(d.markets.in_transit))
    grow = next(k for k in range(3) if widths[k + 1] > widths[k])  # on Windows: W51 -> W52
    lo, hi = widths[grow], widths[grow + 1]
    show(tables[0])
    at(420 - t.viewport().width() + 100 + (lo + hi) // 2)  # columns 4+5 fit before the change, not after it
    assert 100 + lo <= t.viewport().width() < 100 + hi

    # scrolled to the right end: after every week (the widening one too) the right end is still in view
    show(tables[0])
    bar.setValue(bar.maximum())
    crossed = False
    for k in range(1, 4):
        before = bar.maximum()
        show(tables[k])
        crossed |= k == grow + 1 and bar.maximum() > before  # the range grew: the old code kept the old value
        assert bar.value() == bar.maximum() and cut() == 0, (k, bar.value(), bar.maximum(), cut())
    assert crossed

    # any other position is not moved: the left end and the middle
    for start in (0, None):
        show(tables[0])
        start = bar.maximum() // 2 if start is None else start
        bar.setValue(start)
        for k in range(1, 4):
            show(tables[k])
            assert bar.value() == start
    host.close()
    host.deleteLater()


def test_the_right_end_at_125_percent_in_its_own_process():
    """QT_SCALE_FACTOR must be set before Qt starts: the same check in a fresh process at 125 %."""
    import os
    import subprocess
    import sys

    pytest.importorskip("PySide6")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="1.25", ETS_EXPECT_SCALE="1.25")
    test = "tests/test_m5c_week_display_truth.py::test_a_table_at_its_right_end_stays_there_when_a_new_week_widens_the_status"
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=600)
    assert res.returncode == 0 and "1 passed" in res.stdout, res.stdout[-3000:] + res.stderr[-2000:]
