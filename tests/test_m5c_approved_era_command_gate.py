"""ETS-M5C-APPROVED-ERA-COMMAND-GATE-R1: the terraforming law is refused the same way on every path in a world without a
celestial body other than Earth (1836), and nothing changes where one exists (1957, 2035).

Found in the native review of #43: the screen hid "가속 테라포밍" in 1836, but a direct StartLawCommand was accepted
(progress W1 59.26, W2 93.36, enacted W3; slots 5 and 36 changed). Design v4.4 8.3.5 / 8.3.10: no subject -> hidden,
not an AI candidate, and every StartLawCommand path checks the same conditions.

R2 (native review of R1, P1/P2): a save an older build wrote while that bill was being enacted (old main 1836 W1
59.2567 %, W2 93.3620 %) is no longer refused as damaged: loading it stops only that bill, says why in Korean, and keeps
the laws in force and the rest of the save; damage checks are unchanged. The game window shows the Korean reason for a
refused command, not the code, and the check tool records the first week's refusal.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

import game.ai.layers as layers
from game.core.commands import StartLawCommand
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.politics import law_gate
from game.politics.laws import LAW_OPTION_BY_ID, LAW_OPTION_LIST, advance_laws_week
from game.politics.registry import registry

ROOT = Path(__file__).resolve().parents[1]
TERRA = "law.env_terraforming"
D06, D07 = 5, 36


def _core(name: str, seed: int = 42) -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=seed)


def _offered(core, c: int = 0) -> list[str]:
    return [o.option_id for g in build_state_diff(core, player_country_id=c).politics.law_groups for o in g.options]


# What the player reads never carries design or code references (they stay in the tool, the report and these tests).
INTERNAL = ("기획서", "v4.4", "8.3", "D06", "D07", "LAW_", "law.", "NO_SUBJECT")
PLAIN_REASON = "이 세계에는 지구 밖 천체가 없어 테라포밍 법을 제정할 수 없습니다"


def _plain(text: str) -> bool:
    return not any(mark in text for mark in INTERNAL)


def _start_pending(st, c: int, law_id: str = TERRA, progress: float = 59.26) -> None:
    """Test input: what an older build left in a save after accepting the command (a law being enacted)."""
    opt = LAW_OPTION_BY_ID[law_id]
    st.country_enacting_law_id[c] = np.int16(opt.group_idx)
    st.country_enacting_law_option[c] = np.int16(LAW_OPTION_LIST.index(opt))
    st.country_law_progress[c] = np.float32(progress)


# ------------------------------------------------------------------------------------------------ ids and values kept
def test_law_ids_values_and_the_composite_are_unchanged():
    opt = LAW_OPTION_BY_ID[TERRA]
    assert (opt.group_idx, opt.value, opt.name) == (D06, 1, "가속 테라포밍")
    comp = next(c for c in registry().composites if c.id == TERRA)
    assert (comp.slot, comp.value) == (D06, 1)
    assert sorted((o.id, o.slot, o.value) for o in comp.maps_to) == [("law.d07_active", D07, 2), ("law.env_unrestricted", D06, 0)]
    assert registry().category("D07").slot == D07


@pytest.mark.parametrize("name, subject", [("scenario_1836", False), ("scenario_1957", True), ("scenario_2035", True),
                                           ("m1_scenario", True)])
def test_the_subject_condition_per_start(name, subject):
    core = _core(name)
    st, snap = core.state, core.create_snapshot()
    assert law_gate.has_subject(st) is subject and law_gate.has_subject(snap) is subject  # the AI reads the snapshot
    want = None if subject else law_gate.NO_SUBJECT
    for c in range(int(st.country_id.shape[0])):
        assert law_gate.start_block(st, c, TERRA) == want and law_gate.start_block(snap, c, TERRA) == want
    # no other law of the game is touched by this condition, in any start
    for law_id in LAW_OPTION_BY_ID:
        if law_id != TERRA:
            assert law_gate.start_block(st, 0, law_id) is None, law_id


# ------------------------------------------------------------------------------------------------------- 1836: refused
def test_1836_direct_command_is_refused_and_changes_nothing():
    """The #43 reproduction, every country: refused at once with the code, and the world goes on exactly as without it."""
    a, b = _core("scenario_1836"), _core("scenario_1836")
    n = int(a.state.country_id.shape[0])
    for week in range(4):
        a.enqueue_commands([StartLawCommand(country_id=c, law_id=TERRA) for c in range(n)])
        a.step_week()
        b.step_week()
        assert [r for _, r in a.last_command_rejections] == ([law_gate.NO_SUBJECT] * n), week
        assert a.get_state_hash() == b.get_state_hash(), week
        assert (a.state.country_enacting_law_option == -1).all() and (a.state.country_law_progress == 0).all()
        assert (a.state.country_laws[:, D06] == 0).all() and (a.state.country_laws[:, D07] == -1).all()


def test_1836_replayed_command_log_is_inert():
    """A recorded log that repeats the command each week (and its alias-free AI priority) replays to the same world."""
    log = {w: [StartLawCommand(country_id=w % 6, law_id=TERRA, priority=3)] for w in range(8)}
    a, b = _core("scenario_1836", 7), _core("scenario_1836", 7)
    for w in range(8):
        a.enqueue_commands(log[w])
        a.step_week()
        b.step_week()
        assert a.get_state_hash() == b.get_state_hash() and a.last_command_rejections[0][1] == law_gate.NO_SUBJECT


def test_1836_screen_list_leaves_it_out_and_keeps_the_rest():
    core = _core("scenario_1836")
    ids = _offered(core)
    assert TERRA not in ids
    assert {"law.env_unrestricted", "law.env_conservation"} <= set(ids)  # the group itself is still there
    full = sum(len(g.options) for g in build_state_diff(_core("scenario_1957"), player_country_id=0).politics.law_groups)
    assert len(ids) == full - 1  # exactly one option is left out


def test_1836_a_law_already_in_force_stays_and_is_still_listed():
    """8.3.5: losing an unlock does not repeal a law. A save where it is in force keeps it, and the list shows it."""
    core = _core("scenario_1836")
    st = core.state
    st.country_laws[0, D06], st.country_laws[0, D07] = 1, 2  # test input: in force before this gate existed
    assert TERRA in _offered(core)
    core.step_week()
    assert (int(st.country_laws[0, D06]), int(st.country_laws[0, D07])) == (1, 2)


def test_the_enactment_step_never_enacts_it(monkeypatch):
    """A pending enactment put into the state outside the commands is dropped, not enacted; no slot is written."""
    st = _core("scenario_1836").state
    _start_pending(st, 0, progress=99.0)
    before = st.country_laws.copy()
    assert advance_laws_week(st) == []
    assert (st.country_laws == before).all() and int(st.country_enacting_law_option[0]) == -1
    assert float(st.country_law_progress[0]) == 0.0


# ------------------------------------------------------------------------------------------------------------- the AI
def _ai_wants_a_law(core) -> object:
    """Test input: the snapshot of a country whose L3 law rule fires (ruling clout 0.5, space radicals 0.5)."""
    snap = core.create_snapshot()
    n = snap.country_ruling_ig_clout.shape[0]
    return dataclasses.replace(snap, country_ruling_ig_clout=np.full(n, 0.5), country_revolution_risk=np.zeros(n),
                               country_space_radical_ratio=np.full(n, 0.5),
                               country_enacting_law_id=np.full(n, -1, dtype=snap.country_enacting_law_id.dtype))


def test_the_ai_asks_the_same_validator(monkeypatch):
    snap = _ai_wants_a_law(_core("scenario_2035"))
    assert int(snap.country_laws[3, 1]) != 1  # country 3 has not got the life-support guarantee yet
    laws = [c.law_id for c in layers.evaluate_l3_policy(snap, 3) if isinstance(c, StartLawCommand)]
    assert laws == ["law.public_life_support"]
    asked = []

    def refuse(s, c, law_id):
        asked.append((c, law_id))
        return "TEST_REFUSED"

    monkeypatch.setattr(layers, "start_law_block", refuse)
    assert not [c for c in layers.evaluate_l3_policy(snap, 3) if isinstance(c, StartLawCommand)]
    assert asked == [(3, "law.public_life_support")]


def test_an_ai_country_command_is_refused_like_the_players():
    core = _core("scenario_1836")
    before = core.get_state_hash()
    core.enqueue_commands([StartLawCommand(country_id=3, law_id=TERRA, priority=3)])  # PRIORITY_L3, an AI country
    core.step_week()
    assert core.last_command_rejections[0][1] == law_gate.NO_SUBJECT
    assert (core.state.country_laws[:, D06] == 0).all() and before != core.get_state_hash()  # the week itself ran


# ---------------------------------------------------------------------------------------------------- saves
def _old_build(monkeypatch, weeks: int) -> SimulationCore:
    """Test input: the 1836 game an older build (main 8ba1a35, no validator) left after the player started terraforming
    in week 1 and played ``weeks`` weeks (the validator is switched off for exactly those weeks)."""
    import game.politics.laws as laws_mod

    with monkeypatch.context() as m:
        m.setattr(law_gate, "start_block", lambda *a, **k: None)
        m.setattr(laws_mod, "start_block", lambda *a, **k: None)
        core = _core("scenario_1836")
        core.enqueue_commands([StartLawCommand(country_id=0, law_id=TERRA)])
        for _ in range(weeks):
            core.step_week()
            assert not core.last_command_rejections
    return core


def _expected_after_stop(core, c: int = 0) -> str:
    """The saved game with only country c's enactment ended (the reset that follows an enactment)."""
    import copy

    from game.politics.laws import end_law_enactment

    st = copy.deepcopy(core.state)
    end_law_enactment(st, c)
    return st.compute_state_hash()


# The native review's numbers on old main 8ba1a35 (1836, seed 42, country 0): week 1 59.2567 %, week 2 93.3620 %.
@pytest.mark.parametrize("weeks,progress", [(1, 59.2567), (2, 93.3620)])
def test_an_old_build_save_with_it_pending_loads_and_only_that_bill_stops(monkeypatch, tmp_path, weeks, progress):
    old = _old_build(monkeypatch, weeks)
    assert round(float(old.state.country_law_progress[0]), 4) == progress
    assert int(old.state.country_enacting_law_option[0]) == LAW_OPTION_LIST.index(LAW_OPTION_BY_ID[TERRA])
    path = save_simulation(old, tmp_path / "old_main.sgs")
    raw = Path(path).read_bytes()
    expected = _expected_after_stop(old)
    loaded = load_simulation(path)
    st = loaded.state
    # only that bill: nothing is being enacted, the counter is back at 0 (no progress carried), no slot written
    assert (int(st.country_enacting_law_id[0]), int(st.country_enacting_law_option[0])) == (-1, -1)
    assert float(st.country_law_progress[0]) == 0.0
    assert (int(st.country_laws[0, D06]), int(st.country_laws[0, D07])) == (0, -1)
    # everything else in the save is kept exactly; the file is not touched
    assert st.compute_state_hash() == expected and Path(path).read_bytes() == raw
    # the reason is the first load note, in Korean, with the law's name and how far it had got
    note = loaded.load_warnings[0]
    assert "가속 테라포밍" in note and f"{progress:.1f}%" in note and law_gate.reason_text(law_gate.NO_SUBJECT) in note
    assert law_gate.NO_SUBJECT not in note and _plain(note) and PLAIN_REASON in note
    # it stays stopped: weeks run, nothing is enacted, and starting it again is refused with the same code
    loaded.enqueue_commands([StartLawCommand(country_id=0, law_id=TERRA)])
    loaded.step_week()
    assert [code for _, code in loaded.last_command_rejections] == [law_gate.NO_SUBJECT]
    for _ in range(3):
        loaded.step_week()
    assert (int(st.country_laws[0, D06]), int(st.country_laws[0, D07])) == (0, -1)


def test_an_old_build_save_after_week_3_keeps_the_law_in_force(monkeypatch, tmp_path):
    """Week 3 on old main: already enacted. A law in force is not repealed (8.3.5); the save loads unchanged."""
    old = _old_build(monkeypatch, 3)
    assert (int(old.state.country_laws[0, D06]), int(old.state.country_laws[0, D07])) == (1, 2)
    assert int(old.state.country_enacting_law_option[0]) == -1
    loaded = load_simulation(save_simulation(old, tmp_path / "old_main_w3.sgs"))
    assert loaded.state.compute_state_hash() == old.state.compute_state_hash()
    assert not [w for w in loaded.load_warnings if "테라포밍" in w]


def test_other_bills_and_countries_are_kept(monkeypatch, tmp_path):
    """Two countries enacting: the terraforming bill stops, another country's allowed bill keeps its progress."""
    old = _old_build(monkeypatch, 1)
    other = next(o for o in LAW_OPTION_LIST if law_gate.start_block(old.state, 1, o.option_id) is None
                 and int(old.state.country_laws[1, o.group_idx]) != o.value)
    _start_pending(old.state, 1, other.option_id, progress=40.0)
    expected = _expected_after_stop(old, 0)
    loaded = load_simulation(save_simulation(old, tmp_path / "two.sgs"))
    assert loaded.state.compute_state_hash() == expected
    assert int(loaded.state.country_enacting_law_option[1]) == LAW_OPTION_LIST.index(other)
    assert float(loaded.state.country_law_progress[1]) == 40.0
    assert len([w for w in loaded.load_warnings if "테라포밍" in w]) == 1


def test_a_damaged_old_build_save_is_still_refused_and_nothing_changes(monkeypatch, tmp_path):
    """The existing damage checks are kept: a cut file and a law slot value outside the registry are refused."""
    old = _old_build(monkeypatch, 1)
    path = save_simulation(old, tmp_path / "old_main.sgs")
    cut = tmp_path / "cut.sgs"
    cut.write_bytes(Path(path).read_bytes()[:-200])
    old.state.country_laws[0, D06] = 99
    bad_value = save_simulation(old, tmp_path / "bad_value.sgs")
    current = _core("scenario_1836")
    before = current.get_state_hash()
    for p in (cut, bad_value):
        raw = Path(p).read_bytes()
        with pytest.raises(SaveLoadError):
            load_simulation(p)
        assert Path(p).read_bytes() == raw
    assert current.get_state_hash() == before


def _worker():
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.worker import SimWorker

    return SimWorker(str(ROOT / "data" / "scenario_1836.json"), player_country_id=0)


def test_the_game_window_opens_that_save_and_says_why_the_bill_stopped(monkeypatch, tmp_path):
    old = _old_build(monkeypatch, 2)
    path = save_simulation(old, tmp_path / "old_main_w2.sgs")
    raw = Path(path).read_bytes()
    worker = _worker()
    failed: list[str] = []
    said: list[str] = []
    worker.load_failed.connect(failed.append)
    worker.status_message.connect(said.append)
    assert worker._try_load(str(path), 0, 1) == 0
    assert not failed and worker._paused and Path(path).read_bytes() == raw
    assert int(worker._core.state.country_enacting_law_option[0]) == -1
    assert worker._core.state.compute_state_hash() == _expected_after_stop(old)
    done = [m for m in said if m.startswith("불러오기 완료")]
    assert len(done) == 1 and "가속 테라포밍" in done[0] and "93.4%" in done[0]
    assert law_gate.reason_text(law_gate.NO_SUBJECT) in done[0] and law_gate.NO_SUBJECT not in done[0]
    assert _plain(done[0]) and PLAIN_REASON in done[0]


def test_the_game_window_shows_the_refusal_in_korean_not_the_code():
    worker = _worker()
    said: list[str] = []
    worker.status_message.connect(said.append)
    worker._core.enqueue_commands([StartLawCommand(country_id=0, law_id=TERRA)])
    worker._core.step_week()
    worker._report_player_rejections(0)
    assert said == [f"법 제정 거부 — 가속 테라포밍: {law_gate.reason_text(law_gate.NO_SUBJECT)}"]
    assert law_gate.NO_SUBJECT not in said[0]
    assert said == [f"법 제정 거부 — 가속 테라포밍: {PLAIN_REASON}"] and _plain(said[0])


def test_the_check_tool_records_the_first_weeks_refusal():
    import importlib.util

    spec = importlib.util.spec_from_file_location("m5c_law_gate_check", ROOT / "tools" / "m5c_law_gate_check.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    rows = tool.rows("scenario_1836", None)
    assert rows and all(r["ok"] for r in rows)
    assert all(r["rejection"] == [law_gate.NO_SUBJECT] for r in rows)
    assert all(r["rejection_ko"] == [law_gate.reason_text(law_gate.NO_SUBJECT)] for r in rows)
    # the diagnostic keeps the code and the design basis the screen leaves out
    assert all(r["basis"] == ["기획서 v4.4 8.3.5, 8.3.4 D07"] and _plain(r["rejection_ko"][0]) for r in rows)


@pytest.mark.parametrize("name", ["scenario_1957", "scenario_2035"])
def test_a_save_with_it_pending_where_it_is_allowed_loads_and_enacts(tmp_path, name):
    core = _core(name)
    core.enqueue_commands([StartLawCommand(country_id=0, law_id=TERRA)])
    core.step_week()
    assert not core.last_command_rejections and int(core.state.country_enacting_law_option[0]) >= 0
    again = load_simulation(save_simulation(core, tmp_path / "ok.sgs"))
    for _ in range(3):
        again.step_week()
    assert (int(again.state.country_laws[0, D06]), int(again.state.country_laws[0, D07])) == (1, 2)


def test_a_1836_save_with_it_in_force_still_loads(tmp_path):
    core = _core("scenario_1836")
    core.state.country_laws[0, D06], core.state.country_laws[0, D07] = 1, 2
    again = load_simulation(save_simulation(core, tmp_path / "in_force.sgs"))
    assert (int(again.state.country_laws[0, D06]), int(again.state.country_laws[0, D07])) == (1, 2)


# -------------------------------------------------------------------------------------- 1957 / 2035: the normal bill
@pytest.mark.parametrize("name", ["scenario_1957", "scenario_2035"])
def test_where_a_body_exists_it_is_offered_and_enacted_as_before(name):
    core = _core(name)
    st = core.state
    assert TERRA in _offered(core)
    core.enqueue_commands([StartLawCommand(country_id=0, law_id=TERRA)])
    progress = []
    for _ in range(4):
        core.step_week()
        progress.append(round(float(st.country_law_progress[0]), 2))
        assert not core.last_command_rejections
    assert (int(st.country_laws[0, D06]), int(st.country_laws[0, D07])) == (1, 2)
    assert progress[-1] == 0.0 and progress[0] > 25.0  # started (25 + a week's step), then enacted
