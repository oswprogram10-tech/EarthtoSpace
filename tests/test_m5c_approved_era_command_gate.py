"""ETS-M5C-APPROVED-ERA-COMMAND-GATE-R1: the terraforming law is refused the same way on every path in a world without a
celestial body other than Earth (1836), and nothing changes where one exists (1957, 2035).

Found in the native review of #43: the screen hid "가속 테라포밍" in 1836, but a direct StartLawCommand was accepted
(progress W1 59.26, W2 93.36, enacted W3; slots 5 and 36 changed). Design v4.4 8.3.5 / 8.3.10: no subject -> hidden,
not an AI candidate, and every StartLawCommand path checks the same conditions.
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


# ---------------------------------------------------------------------------------------------------- saves (atomic)
def test_a_save_with_it_pending_in_1836_is_refused_and_nothing_changes(tmp_path):
    bad = _core("scenario_1836")
    bad.step_week()
    _start_pending(bad.state, 0)
    path = save_simulation(bad, tmp_path / "old_build.sgs")
    raw = Path(path).read_bytes()
    current = _core("scenario_1836")
    current.step_week()
    before = current.get_state_hash(), int(current.state.current_week)
    with pytest.raises(SaveLoadError) as err:
        load_simulation(path)
    assert "law.env_terraforming" in str(err.value) and law_gate.NO_SUBJECT in str(err.value)
    assert Path(path).read_bytes() == raw  # the file is not touched
    assert (current.get_state_hash(), int(current.state.current_week)) == before  # the game in memory is not touched


def test_the_game_window_keeps_the_game_when_that_save_is_refused(tmp_path):
    pytest.importorskip("PySide6")
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.worker import SimWorker

    bad = _core("scenario_1836")
    _start_pending(bad.state, 0)
    path = save_simulation(bad, tmp_path / "old_build.sgs")
    raw = Path(path).read_bytes()
    worker = SimWorker(str(ROOT / "data" / "scenario_1836.json"), player_country_id=0)
    for _ in range(2):
        worker._core.step_week()
    before = (worker._core, worker._core.get_state_hash(), int(worker._core.state.current_week), worker._paused,
              worker._player_country_id)
    failed: list[str] = []
    worker.load_failed.connect(failed.append)
    assert worker._try_load(str(path), 0, 1) is None
    after = (worker._core, worker._core.get_state_hash(), int(worker._core.state.current_week), worker._paused,
             worker._player_country_id)
    assert after == before and Path(path).read_bytes() == raw
    assert len(failed) == 1 and law_gate.NO_SUBJECT in failed[0]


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
