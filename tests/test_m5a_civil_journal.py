"""ETS-M5A-CIVIL-JOURNAL-R1: one optional civilian journal entry for the 1957 start (OFF by default).

The entry opens only in the week the player's country actually finishes the existing runtime public-finance research
"글로벌 기축 통화" (persisted ``country_tech_owned``). Every check drives the real engine, the real save files and,
for the window, the real MainWindow / SimWorker / politics panel.
"""

from __future__ import annotations

import copy
import glob
import time

import msgpack
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: game.core before game.space)
from game.core.commands import AckJournalCommand, SelectTechCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, ExperimentContext, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.history import civil_journal as J

S1836, S1957, S2035, SM1 = ("data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json",
                            "data/m1_scenario.json")
USA = 0
OCC = 123  # measured: USA alone, from week 0, finishes the research in the step that runs with current_week 123


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (J.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_M43C_FARM_PILOT", "ETS_M44A_TREATY_PILOT",
              "ETS_M45_RELIEF_PILOT"):
        monkeypatch.delenv(k, raising=False)


def _core(on: bool = True, research: bool = True) -> SimulationCore:
    core = SimulationCore.load_scenario(S1957, civil_journal=on)
    core.set_player_country(USA)
    if research:
        core.enqueue_commands([SelectTechCommand(country_id=USA, tech_id=J.TECH_ID)])
    return core


def _run_to(core: SimulationCore, week: int) -> list[dict]:
    evs: list[dict] = []
    while core.state.current_week < week:
        core.step_week()
        evs.extend(e for e in core.last_week_events if str(e.get("type", "")).startswith("M5A_"))
    return evs


def _rec(st, c: int = USA) -> dict:
    return st.m5a_journal["entries"][str(int(st.country_uid[c]))]


def _hash_without_journal(st) -> str:
    keep = st.m5a_journal
    st.m5a_journal = {}
    try:
        return st.compute_state_hash()
    finally:
        st.m5a_journal = keep


def _journal_alerts(diff) -> list[str]:
    return [a.message for a in diff.alerts if a.category == "JOURNAL"]


# ------------------------------------------------------------------------------------------- switching on / OFF
def test_off_by_default_and_only_1957():
    assert SimulationCore.load_scenario(S1957).state.m5a_journal == {}
    for path in (S1836, S2035, SM1):
        with pytest.raises(J.JournalPilotError):
            SimulationCore.load_scenario(path, civil_journal=True)
    st = SimulationCore.load_scenario(S1957).state
    for sid in ("scenario_2100", "sandbox", "scenario_2035", ""):  # no other start (2100/sandbox included) opens it
        with pytest.raises(J.JournalPilotError):
            J.maybe_enable(st, True, sid)
    assert st.m5a_journal == {}


def test_environment_switch_only_on_1957(monkeypatch):
    monkeypatch.setenv(J.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(S2035).state.m5a_journal == {}
    assert SimulationCore.load_scenario(S1836).state.m5a_journal == {}
    st = SimulationCore.load_scenario(S1957).state
    assert [r["code"] for r in st.m5a_journal["entries"].values()] == list(st.country_idx_to_code)
    assert all(r["status"] == J.PENDING for r in st.m5a_journal["entries"].values())


def test_journal_changes_no_game_state_and_off_hash_is_unchanged():
    """ON vs OFF, same commands, 130 weeks: everything but the journal block is byte-identical (no cost, no effect),
    and the OFF hash does not include any journal data."""
    on, off = _core(True), _core(False)
    _run_to(on, 130)
    _run_to(off, 130)
    assert _rec(on.state)["status"] == J.OCCURRED
    assert _hash_without_journal(on.state) == off.state.compute_state_hash()
    assert on.state.compute_state_hash() != off.state.compute_state_hash()
    assert on.state.total_system_money() == off.state.total_system_money()


# ------------------------------------------------------------------------------------------- condition
def test_opens_once_in_the_actual_research_week():
    core = _core()
    assert _run_to(core, OCC) == []
    st = core.state
    assert _rec(st)["status"] == J.PENDING and int(st.country_tech_owned[USA, J.tech_idx()]) == 0
    core.step_week()
    evs = [e for e in core.last_week_events if str(e.get("type", "")).startswith("M5A_")]
    assert evs == [{"type": "M5A_JOURNAL_OCCURRED", "country_id": USA, "country_uid": int(st.country_uid[USA]),
                    "entry_id": J.ENTRY_ID, "week": OCC}]
    assert any(e.get("type") == "TECH" and e.get("tech_id") == J.TECH_ID for e in core.last_week_events)
    assert _rec(st) == {"code": "USA", "status": J.OCCURRED, "occurred_week": OCC, "acked_week": -1}
    d = build_state_diff(core, player_country_id=USA)
    assert len(_journal_alerts(d)) == 1
    assert d.journal.status == J.OCCURRED and d.journal.occurred_label.startswith("1959년 W20 (시뮬레이션 123주차)")
    assert "양력 날짜가 아닙니다" in d.journal.occurred_label and "1950–2000" in d.journal.reference_text
    assert "특정 연·월·일이 아님" in d.journal.reference_text
    assert _run_to(core, OCC + 30) == []  # never again
    assert _journal_alerts(build_state_diff(core, player_country_id=USA)) == []
    for c in range(1, 6):  # other countries did not finish it: still pending
        assert _rec(st, c)["status"] == J.PENDING


def test_same_week_without_the_condition_does_not_open_and_says_why():
    core = _core(research=False)
    assert _run_to(core, OCC + 5) == []
    st = core.state
    assert _rec(st)["status"] == J.PENDING
    d = build_state_diff(core, player_country_id=USA)
    assert _journal_alerts(d) == [] and d.journal.status == J.PENDING and d.journal.occurred_week == -1
    assert "연구를 아직 시작하지 않았습니다" in d.journal.cause_text and "주가 지나는 것만으로는" in d.journal.condition_text
    assert d.journal.ack_code == "M5A_NOT_OCCURRED"
    # research started and then replaced by another tech: progress is kept, the entry stays closed and says so
    core2 = _core()
    _run_to(core2, 40)
    core2.enqueue_commands([SelectTechCommand(country_id=USA, tech_id="tech.solid_state_semiconductors")])
    assert _run_to(core2, OCC + 5) == []
    v = build_state_diff(core2, player_country_id=USA).journal
    assert v.status == J.PENDING and "연구가 멈춰 있습니다" in v.cause_text
    core3 = _core()
    _run_to(core3, 10)
    assert "연구 진행 중" in build_state_diff(core3, player_country_id=USA).journal.cause_text


def test_met_at_start_never_alerts():
    st = SimulationCore.load_scenario(S1957).state
    st.country_tech_owned[USA, J.tech_idx()] = 1  # synthetic: a start where the player already owns it
    J.enable(st)
    core = SimulationCore(st)
    core.set_player_country(USA)
    assert _rec(st)["status"] == J.MET_AT_START and _run_to(core, 5) == []
    v = build_state_diff(core, player_country_id=USA).journal
    assert v.status == J.MET_AT_START and v.ack_code == "M5A_NOT_OCCURRED"


# ------------------------------------------------------------------------------------------- save A / save B
def test_save_a_before_save_b_after_reopen_and_uninterrupted_run(tmp_path):
    core = _core()
    _run_to(core, OCC)  # one week before the occurrence tick
    a = tmp_path / "a.sav"
    save_simulation(core, a)
    ctx = context_of(core)
    assert ctx == ExperimentContext(True, "scenario_1957", "", J.CONTEXT_KIND)
    ra = load_simulation(a, experiment=ctx)
    st = ra.state
    # reopened A: pending, no alert, no effect; the load validator's trial week ran on a copy only
    assert ra.player_country_id == USA and _rec(st)["status"] == J.PENDING and st.current_week == OCC
    assert int(st.country_tech_owned[USA, J.tech_idx()]) == 0
    assert ra.last_week_events == [] and _journal_alerts(build_state_diff(ra, player_country_id=USA)) == []
    assert st.compute_state_hash() == core.state.compute_state_hash()
    # the actual tick emits once
    ra.step_week()
    assert [e["type"] for e in ra.last_week_events if e["type"].startswith("M5A_")] == ["M5A_JOURNAL_OCCURRED"]
    assert len(_journal_alerts(build_state_diff(ra, player_country_id=USA))) == 1
    b = tmp_path / "b.sav"
    save_simulation(ra, b)
    rb = load_simulation(b, experiment=context_of(ra))
    assert _rec(rb.state) == {"code": "USA", "status": J.OCCURRED, "occurred_week": OCC, "acked_week": -1}
    assert rb.last_week_events == [] and _journal_alerts(build_state_diff(rb, player_country_id=USA)) == []
    assert build_state_diff(rb, player_country_id=USA).journal.status == J.OCCURRED
    assert _run_to(rb, OCC + 6) == []  # retains state without re-emitting
    _run_to(ra, OCC + 6)
    # identical to the uninterrupted run
    core.step_week()
    _run_to(core, OCC + 6)
    h = core.state.compute_state_hash()
    assert ra.state.compute_state_hash() == h and rb.state.compute_state_hash() == h
    assert ra.state.m5a_journal == rb.state.m5a_journal == core.state.m5a_journal


def test_envelope_is_refused_outside_an_opted_in_1957_session(tmp_path):
    core = _core()
    _run_to(core, 3)
    p = tmp_path / "j.sav"
    save_simulation(core, p)
    for ctx in (None, NO_CONTEXT, ExperimentContext(True, "scenario_1836", "", "m45_relief"),
                ExperimentContext(True, "scenario_1957", "", "m45_relief")):
        with pytest.raises(SaveLoadError, match="역사 저널"):
            load_simulation(p, experiment=ctx)
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert env["__save_format__"] == J.EXPERIMENT_SAVE_FORMAT and env["state"]["__save_format__"] == 6
    # the block inside a normal format-6 save is never opened
    plain = tmp_path / "plain.sav"
    plain.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env["state"], use_bin_type=True)))
    with pytest.raises(SaveLoadError, match="역사 저널"):
        load_simulation(plain, experiment=context_of(core))
    # a damaged record (pending although the research is owned) is refused, never guessed
    bad = copy.deepcopy(env)
    rec = bad["state"]["m5a_journal"]["entries"][str(int(core.state.country_uid[USA]))]
    rec["status"], rec["occurred_week"] = J.OCCURRED, 1
    badp = tmp_path / "bad.sav"
    badp.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(bad, use_bin_type=True)))
    with pytest.raises(SaveLoadError, match="역사 저널"):
        load_simulation(badp, experiment=context_of(core))
    # OFF 1957 saves stay plain format 6 and carry no journal key
    off = _core(False)
    _run_to(off, 3)
    q = tmp_path / "off.sav"
    save_simulation(off, q)
    raw = msgpack.unpackb(zstd.ZstdDecompressor().decompress(q.read_bytes()), raw=False)
    assert raw["__save_format__"] == 6 and "m5a_journal" not in raw


# ------------------------------------------------------------------------------------------- acknowledge
def test_ack_retry_double_and_other_country():
    core = _core()
    _run_to(core, OCC)
    core.enqueue_commands([AckJournalCommand(USA, J.ENTRY_ID)])  # before it opened
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M5A_NOT_OCCURRED"]
    assert _rec(core.state)["acked_week"] == -1
    single = copy.deepcopy(core)
    single.enqueue_commands([AckJournalCommand(USA, J.ENTRY_ID)])
    single.step_week()
    # double click / retry in the same week, another country's command, a research retry
    core.enqueue_commands([AckJournalCommand(USA, J.ENTRY_ID), AckJournalCommand(USA, J.ENTRY_ID),
                           AckJournalCommand(1, J.ENTRY_ID), AckJournalCommand(USA, "other.entry"),
                           SelectTechCommand(country_id=USA, tech_id=J.TECH_ID)])
    core.step_week()
    assert sorted(r for _c, r in core.last_command_rejections) == sorted(
        ["M5A_ALREADY_ACKED", "M5A_NOT_PLAYER", "M5A_UNKNOWN_ENTRY", "TECH_ALREADY_OWNED"])
    assert [e["type"] for e in core.last_week_events if e["type"].startswith("M5A_")] == ["M5A_JOURNAL_ACKED"]
    assert _rec(core.state)["acked_week"] == OCC + 1
    assert core.state.compute_state_hash() == single.state.compute_state_hash()
    v = build_state_diff(core, player_country_id=USA).journal
    assert v.ack_code == "M5A_ALREADY_ACKED" and "확인함" in v.cause_text
    core.enqueue_commands([AckJournalCommand(USA, J.ENTRY_ID)])
    core.step_week()
    assert [r for _c, r in core.last_command_rejections] == ["M5A_ALREADY_ACKED"]
    off = _core(False)
    off.enqueue_commands([AckJournalCommand(USA, J.ENTRY_ID)])
    off.step_week()
    assert [r for _c, r in off.last_command_rejections] == ["M5A_OFF"]


def test_no_other_start_file_exists_to_change():
    """2100 and sandbox starts do not exist in this tree; the journal adds none and touches no start data."""
    names = sorted(p.replace("\\", "/") for p in glob.glob("data/*scenario*.json"))
    # M4-6 adds exactly one opt-in start (ETS_M46_BELGIUM_PILOT=1); the journal still adds none and
    # refuses that start (tests/test_m4_6_belgium_pilot.py::test_other_experiments_refuse_the_pilot).
    assert names == ["data/m1_scenario.json", "data/scenario_1836.json",
                     "data/scenario_1836_belgium_pilot.json", "data/scenario_1957.json",
                     "data/scenario_2035.json"]


# ------------------------------------------------------------------------------------------- real window
def _window(monkeypatch, path: str = S1957, on: bool = True, player: int = USA):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if on:
        monkeypatch.setenv(J.ENV_FLAG, "1")
    from game.ui.main_window import MainWindow

    return MainWindow(path, player_country_id=player, start_worker=False)


def _wait(app, cond, secs=120.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


def _warnings(w) -> list[str]:
    return [w._out_warnings.item(i).text() for i in range(w._out_warnings.count())]


def test_real_window_research_save_a_tick_save_b(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch)
    app = QApplication.instance()
    try:
        worker, pp, sp = w.worker, w.politics_panel, w.space_agency_panel
        w._on_state_diff(worker.request_initial_snapshot())
        assert pp._tabs.isTabVisible(pp._journal_tab_index)
        assert not pp._journal_ack_btn.isEnabled() and "연구를 아직 시작하지 않았습니다" in pp._journal_status_lbl.text()
        # the player selects the existing research in the research window (normal command path)
        row = next(i for i in range(sp._tech_table.rowCount()) if sp._tech_table.item(i, 0).data(256) == J.TECH_ID)
        sp._tech_table.setCurrentCell(row, 0)
        assert sp._tech_btn.isEnabled()
        sp._tech_btn.click()
        w._on_state_diff(worker._execute_one_week(True, 1, USA))
        assert "연구 진행 중" in pp._journal_status_lbl.text()
        # weeks 1..121 on the same core without AI orders (speed only; the AI never picks this research, see the
        # report); the last weeks before and after the occurrence go through the worker with the AI on
        while worker._core.state.current_week < OCC - 1:
            worker._core.step_week()
        w._on_state_diff(worker._execute_one_week(True, 1, USA))
        assert worker._core.state.current_week == OCC and not any("역사 저널" in m for m in _warnings(w))
        a, b = tmp_path / "a.sav", tmp_path / "b.sav"
        saved, loaded, msgs = [], [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.status_message.connect(msgs.append)
        worker.start()  # the worker thread (paused) handles save/load; weeks are run through the same worker object
        worker.request_save(a)
        _wait(app, lambda: len(saved) == 1)
        h_a = worker._core.state.compute_state_hash()
        worker.request_load(a)
        _wait(app, lambda: len(loaded) == 1)
        app.processEvents()
        w._on_state_diff(loaded[-1])
        assert worker._core.state.compute_state_hash() == h_a and worker.player_country_id == USA
        assert _rec(worker._core.state)["status"] == J.PENDING
        assert not any("역사 저널" in m for m in _warnings(w)) and "역사 저널" not in w._lbl_status.text()
        assert "미발생" in pp._journal_status_lbl.text() and not pp._journal_ack_btn.isEnabled()
        # the actual tick: one alert in the status line and the outliner list, the tab shows the occurrence
        w._on_state_diff(worker._execute_one_week(True, 1, USA))
        assert [m for m in _warnings(w) if "역사 저널" in m] == [
            f"역사 저널: {J.ENTRY_TITLE} — 새 기록이 열렸습니다(정치 화면 '역사 저널' 탭)"]
        assert "역사 저널" in w._lbl_status.text()
        assert "상태: 발생" in pp._journal_status_lbl.text() and "1959년 W20" in pp._journal_when_lbl.text()
        assert "양력 날짜가 아닙니다" in pp._journal_when_lbl.text() and "1950–2000" in pp._journal_ref_lbl.text()
        # double click on "확인": one command only, the button turns off at once
        assert pp._journal_ack_btn.isEnabled()
        pp._journal_ack_btn.click()
        pp._journal_ack_btn.click()
        assert worker._cmd_queue.qsize() == 1 and not pp._journal_ack_btn.isEnabled()
        w._on_state_diff(worker._execute_one_week(True, 1, USA))
        assert not any("역사 저널" in m for m in _warnings(w))  # the alert was for one week only
        assert _rec(worker._core.state)["acked_week"] == OCC + 1 and not any("역사 저널 확인 거부" in m for m in msgs)
        assert "확인함" in pp._journal_status_lbl.text() and not pp._journal_ack_btn.isEnabled()
        # save B, reopen: state kept, nothing emitted again
        worker.request_save(b)
        _wait(app, lambda: len(saved) == 2)
        h_b = worker._core.state.compute_state_hash()
        worker.request_load(b)
        _wait(app, lambda: len(loaded) == 2)
        app.processEvents()
        w._on_state_diff(loaded[-1])
        assert worker._core.state.compute_state_hash() == h_b
        assert _rec(worker._core.state) == {"code": "USA", "status": J.OCCURRED, "occurred_week": OCC,
                                            "acked_week": OCC + 1}
        assert not any("역사 저널" in m for m in _warnings(w)) and "역사 저널" not in w._lbl_status.text()
        assert "상태: 발생" in pp._journal_status_lbl.text() and "확인함" in pp._journal_status_lbl.text()
        w._on_state_diff(worker._execute_one_week(True, 1, USA))
        assert not any("역사 저널" in m for m in _warnings(w))
    finally:
        w.worker.stop()
        w.close()


def test_real_window_off_and_other_starts_show_no_journal(monkeypatch):
    for path, on in ((S1957, False), (S2035, True)):
        w = _window(monkeypatch, path=path, on=on)
        try:
            assert w.worker._core.state.m5a_journal == {}
            d = w.worker._execute_one_week(True, 1, USA)
            w._on_state_diff(d)
            pp = w.politics_panel
            assert d.journal is None and not pp._tabs.isTabVisible(pp._journal_tab_index)
        finally:
            w.close()
        monkeypatch.delenv(J.ENV_FLAG, raising=False)
