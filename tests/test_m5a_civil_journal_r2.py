"""ETS-M5A-CIVIL-JOURNAL-R2: the two blockers found in R1 by an independent Windows review.

(1) A journal save opens only if its block holds exactly the complete set of the original 1957 country UIDs (taken
    from the authoritative 1957 scenario file with the loader's own UID rule, never from labels in the save), its
    game state is the 1957 start's timeline (start year), every version number is a plain integer and the recorded
    state is possible. A refused load changes neither the running game nor the file.
(2) A journal "확인" clicked before a successful load of another save is never applied to the loaded game; a failed
    load keeps it, a fresh click after the load works, other queued commands keep their existing behaviour.
"""

from __future__ import annotations

import copy
import time

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: game.core before game.space)
from game.core.commands import AckJournalCommand, ReleaseRegionCommand, SelectTechCommand, SetTaxRateCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.history import civil_journal as J

S1957, S2035 = "data/scenario_1957.json", "data/scenario_2035.json"
USA = 0
OCC = 123  # R1: USA alone finishes the research in the step that runs with current_week 123
ORIGINAL_1957_UIDS = {2: "USA", 3: "SOV", 4: "EUR", 5: "CHI", 6: "BRZ", 7: "IDN"}  # data/country_uids.json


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


def _run_to(core: SimulationCore, week: int) -> None:
    while core.state.current_week < week:
        core.step_week()


def _read(p) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)


def _write(p, env: dict) -> None:
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))


def _uid_key(st, c: int = USA) -> str:
    return str(int(st.country_uid[c]))


@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    """Valid journal saves: week 3 (pending) and week OCC + 1 (occurred, research owned)."""
    d = tmp_path_factory.mktemp("j2")
    core = _core()
    _run_to(core, 3)
    early = d / "early.sav"
    save_simulation(core, early)
    _run_to(core, OCC + 1)
    late = d / "late.sav"
    save_simulation(core, late)
    off = _core(False)
    _run_to(off, 3)
    off_p = d / "off.sav"
    save_simulation(off, off_p)
    c35 = SimulationCore.load_scenario(S2035)
    c35.set_player_country(USA)
    p35 = d / "s2035.sav"
    save_simulation(c35, p35)
    return {"early": early, "late": late, "off": off_p, "s2035": p35, "ctx": context_of(core),
            "late_hash": core.state.compute_state_hash()}


# ------------------------------------------------------------------------------------------- (1) canonical set
def test_canonical_start_comes_from_the_scenario_file():
    year, by_uid, owned = J.canonical_start()
    assert year == 1957 and by_uid == ORIGINAL_1957_UIDS and owned == frozenset()


def _mutations():
    def drop(env):
        env["state"]["m5a_journal"]["entries"].pop("7")

    def extra(env):
        e = env["state"]["m5a_journal"]["entries"]
        e["13"] = copy.deepcopy(e["7"])

    def leading_zero(env):
        e = env["state"]["m5a_journal"]["entries"]
        e["02"] = e.pop("2")

    def both_forms(env):
        e = env["state"]["m5a_journal"]["entries"]
        e["02"] = copy.deepcopy(e["2"])

    def signed(env):
        e = env["state"]["m5a_journal"]["entries"]
        e["+2"] = e.pop("2")

    def text_key(env):
        e = env["state"]["m5a_journal"]["entries"]
        e["USA"] = e.pop("2")

    def empty(env):
        env["state"]["m5a_journal"]["entries"] = {}

    def block_version_bool(env):
        env["state"]["m5a_journal"]["version"] = True

    def block_version_float(env):
        env["state"]["m5a_journal"]["version"] = 1.0

    def env_version_bool(env):
        env["__experiment_version__"] = True

    def base_format_float(env):
        env["base_format"] = 6.0

    def inner_format_float(env):
        env["state"]["__save_format__"] = 6.0

    def start_year_2035(env):
        env["state"]["start_year"] = 2035

    def start_year_float(env):
        env["state"]["start_year"] = 1957.0

    def relabelled(env):  # labels changed consistently in the block and the state: identity is the UID
        env["state"]["m5a_journal"]["entries"]["2"]["code"] = "SOV"

    def state_label(env):
        codes = env["state"]["country_idx_to_code"]
        codes[0], codes[1] = codes[1], codes[0]

    def block_scenario(env):
        env["state"]["m5a_journal"]["scenario_id"] = "scenario_2035"

    def acked_while_pending(env):
        env["state"]["m5a_journal"]["entries"]["2"]["acked_week"] = 1

    def occurred_future(env):
        rec = env["state"]["m5a_journal"]["entries"]["2"]
        if rec["status"] == J.OCCURRED:
            rec["occurred_week"] = 10_000
        else:
            rec["status"], rec["occurred_week"] = J.OCCURRED, 1

    def player_uid_bool(env):
        env["player"]["uid"] = True

    def duplicate_state_uid(env):
        raw = env["state"]["country_uid"]
        arr = np.frombuffer(raw["data"], dtype=np.dtype(raw["dtype"])).copy()
        arr[1] = arr[0]
        raw["data"] = arr.tobytes()

    return [drop, extra, leading_zero, both_forms, signed, text_key, empty, block_version_bool, block_version_float,
            env_version_bool, base_format_float, inner_format_float, start_year_2035, start_year_float, relabelled,
            state_label, block_scenario, acked_while_pending, occurred_future, player_uid_bool, duplicate_state_uid]


@pytest.mark.parametrize("mutate", _mutations(), ids=lambda f: f.__name__)
def test_damaged_identity_or_state_is_refused(saves, tmp_path, mutate):
    env = _read(saves["early"])
    mutate(env)
    p = tmp_path / "bad.sav"
    _write(p, env)
    before = p.read_bytes()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=saves["ctx"])
    assert p.read_bytes() == before  # the file is never rewritten


def test_met_at_start_is_impossible_for_the_1957_start(saves, tmp_path):
    """The occurred save owns the research; claiming it was already owned at the 1957 start is refused."""
    env = _read(saves["late"])
    rec = env["state"]["m5a_journal"]["entries"]["2"]
    assert rec["status"] == J.OCCURRED
    rec.update(status=J.MET_AT_START, occurred_week=-1, acked_week=-1)
    p = tmp_path / "met.sav"
    _write(p, env)
    with pytest.raises(SaveLoadError, match="시작 시 충족"):
        load_simulation(p, experiment=saves["ctx"])
    # the synthetic in-memory state of the R1 test is flagged the same way
    st = SimulationCore.load_scenario(S1957).state
    st.country_tech_owned[USA, J.tech_idx()] = 1
    J.enable(st)
    assert any("시작 시 충족" in e for e in J.errors(st))


def test_a_2035_game_inside_a_1957_journal_envelope_is_refused(saves, tmp_path):
    env = _read(saves["early"])
    inner35 = _read(saves["s2035"])
    inner35["m5a_journal"] = copy.deepcopy(env["state"]["m5a_journal"])
    env["state"] = inner35
    p = tmp_path / "mixed.sav"
    _write(p, env)
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=saves["ctx"])


def test_valid_roundtrips_still_open(saves, tmp_path):
    for key in ("early", "late"):
        core = load_simulation(saves[key], experiment=saves["ctx"])
        assert sorted(int(k) for k in core.state.m5a_journal["entries"]) == sorted(ORIGINAL_1957_UIDS)
    late = load_simulation(saves["late"], experiment=saves["ctx"])
    assert late.state.compute_state_hash() == saves["late_hash"]
    p = tmp_path / "again.sav"
    save_simulation(late, p)  # save -> load -> save is byte-identical
    assert p.read_bytes() == saves["late"].read_bytes()
    off = load_simulation(saves["off"], experiment=NO_CONTEXT)
    assert off.state.m5a_journal == {} and "m5a_journal" not in _read(saves["off"])


def test_released_country_stays_not_tracked_and_saves(tmp_path):
    core = _core()
    _run_to(core, 2)
    st = core.state
    n = int(st.country_id.shape[0])
    core.enqueue_commands([ReleaseRegionCommand(country_id=USA, region_ids=(8,), play_as=True)])
    core.step_week()
    assert int(st.country_id.shape[0]) == n + 1
    new_c = n
    new_uid = int(st.country_uid[new_c])
    assert new_uid not in ORIGINAL_1957_UIDS
    rel = [e for e in core.last_week_events if e.get("type") == "SUBJECT_RELEASED"]
    assert rel and int(rel[0]["new_country_id"]) == new_c
    core.set_player_country(new_c)
    p = tmp_path / "released.sav"
    save_simulation(core, p)
    back = load_simulation(p, experiment=context_of(core))
    assert back.player_country_id == new_c
    assert sorted(int(k) for k in back.state.m5a_journal["entries"]) == sorted(ORIGINAL_1957_UIDS)
    v = build_state_diff(back, player_country_id=new_c).journal
    assert v.status == "NOT_TRACKED" and v.ack_code == "M5A_UNKNOWN_ENTRY"
    assert build_state_diff(back, player_country_id=USA).journal.status == J.PENDING
    # a block that adds the released country is not the original set
    env = _read(p)
    env["state"]["m5a_journal"]["entries"][str(new_uid)] = {"code": "X", "status": J.PENDING, "occurred_week": -1,
                                                            "acked_week": -1}
    bad = tmp_path / "released_bad.sav"
    _write(bad, env)
    with pytest.raises(SaveLoadError, match="UID 집합"):
        load_simulation(bad, experiment=context_of(core))


# ------------------------------------------------------------------------------------------- real window
def _window(monkeypatch, on: bool = True):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if on:
        monkeypatch.setenv(J.ENV_FLAG, "1")
    else:
        monkeypatch.delenv(J.ENV_FLAG, raising=False)
    from game.ui.main_window import MainWindow

    return MainWindow(S1957, player_country_id=USA, start_worker=False)


def _wait(app, cond, secs=120.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


class _Rig:
    """A real window at the occurrence (week OCC + 1, opened, not confirmed) with its worker thread running paused."""

    def __init__(self, monkeypatch, tmp_path):
        from PySide6.QtWidgets import QApplication

        self.w = w = _window(monkeypatch)
        self.app = QApplication.instance()
        self.worker, self.pp = w.worker, w.politics_panel
        self.worker.enqueue_command(SelectTechCommand(country_id=USA, tech_id=J.TECH_ID))
        w._on_state_diff(self.worker._execute_one_week(True, 1, USA))
        while self.worker._core.state.current_week < OCC - 1:  # speed only; the AI never picks this research
            self.worker._core.step_week()
        for _ in range(2):
            w._on_state_diff(self.worker._execute_one_week(True, 1, USA))
        assert self._rec()["status"] == J.OCCURRED and self._rec()["acked_week"] == -1
        self.saved, self.loaded, self.failed, self.msgs, self.diffs = [], [], [], [], []
        self.worker.save_finished.connect(self.saved.append)
        self.worker.load_finished.connect(self.loaded.append)
        self.worker.load_failed.connect(self.failed.append)
        self.worker.status_message.connect(self.msgs.append)
        self.worker.state_diff_ready.connect(self.diffs.append)
        self.worker.start()
        self.occurred = tmp_path / "occurred.sav"
        self.save(self.occurred)

    def _rec(self):
        st = self.worker._core.state
        return st.m5a_journal["entries"][_uid_key(st)]

    def save(self, p):
        n = len(self.saved)
        self.worker.request_save(p)
        _wait(self.app, lambda: len(self.saved) == n + 1)

    def load(self, p):
        n = len(self.loaded)
        self.worker.request_load(p)
        _wait(self.app, lambda: len(self.loaded) == n + 1)
        self.app.processEvents()

    def week(self):
        self.w._on_state_diff(self.worker._execute_one_week(True, 1, USA))

    def acks_queued(self) -> int:
        return sum(isinstance(c, AckJournalCommand) for c in list(self.worker._cmd_queue.queue))

    def close(self):
        self.worker.stop()
        self.w.close()


def test_click_then_successful_load_never_confirms_the_loaded_game(monkeypatch, tmp_path):
    """The independently reproduced case: 확인 pending, load an occurred-but-unconfirmed save, next tick."""
    r = _Rig(monkeypatch, tmp_path)
    try:
        btn = r.pp._journal_ack_btn
        assert btn.isEnabled() and r.worker.timeline == 0
        btn.click()
        assert r.acks_queued() == 1 and not btn.isEnabled() and "확인 요청함" in r.pp._journal_ack_lbl.text()
        r.load(r.occurred)
        assert r.worker.timeline == 1 and r.loaded[-1].journal.timeline == 1
        # the loaded game: opened, not confirmed; the old click is no longer shown as waiting
        assert btn.isEnabled() and "확인 요청함" not in r.pp._journal_ack_lbl.text()
        r.week()
        assert r._rec()["acked_week"] == -1
        assert any("적용하지 않았습니다" in m for m in r.msgs) and not any("확인 거부" in m for m in r.msgs)
        assert btn.isEnabled()
        # a fresh click on the loaded game works
        btn.click()
        week = r.worker._core.state.current_week
        r.week()
        assert r._rec()["acked_week"] == week and "확인함" in r.pp._journal_status_lbl.text()
        assert not btn.isEnabled()
    finally:
        r.close()


def test_failed_load_keeps_the_game_the_file_and_the_click(monkeypatch, tmp_path):
    import game.ui.main_window as mw

    warned = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))  # the real dialog is modal
    r = _Rig(monkeypatch, tmp_path)
    try:
        env = _read(r.occurred)
        env["state"]["m5a_journal"]["entries"].pop("7")
        bad = tmp_path / "corrupt.sav"
        _write(bad, env)
        before = bad.read_bytes()
        core_before, h = r.worker._core, r.worker._core.state.compute_state_hash()
        r.pp._journal_ack_btn.click()
        r.worker.request_load(bad)
        _wait(r.app, lambda: bool(r.failed) and bool(warned))
        assert "UID" in r.failed[0] and "현재 게임은 그대로" in warned[0]
        assert r.worker._core is core_before and core_before.state.compute_state_hash() == h
        assert bad.read_bytes() == before and r.worker.timeline == 0 and r.loaded == []
        assert r.acks_queued() == 1 and not r.pp._journal_ack_btn.isEnabled()
        week = r.worker._core.state.current_week
        r.week()
        assert r._rec()["acked_week"] == week and not any("적용하지 않았습니다" in m for m in r.msgs)
    finally:
        r.close()


def test_double_click_and_same_week_diffs_send_one_confirm(monkeypatch, tmp_path):
    r = _Rig(monkeypatch, tmp_path)
    try:
        btn = r.pp._journal_ack_btn
        btn.click()
        btn.click()
        # a running game shows a diff of the same week before the click is taken: the button stays waiting
        r.w._on_state_diff(r.worker.request_initial_snapshot())
        assert not btn.isEnabled() and "확인 요청함" in r.pp._journal_ack_lbl.text()
        btn.click()
        assert r.acks_queued() == 1
        r.week()
        assert r._rec()["acked_week"] >= 0 and not any("거부" in m for m in r.msgs)
        # a click the engine never took (taken out of the queue here) is released after two weeks
        r2 = r.pp
        r.load(r.occurred)
        btn.click()
        r.worker._drain_commands()
        r.week()
        assert not btn.isEnabled()
        r.week()
        assert btn.isEnabled() and r2._journal_pending is None
    finally:
        r.close()


def test_running_worker_drops_the_stale_click_keeps_other_commands(monkeypatch, tmp_path):
    """The worker thread itself steps the game (running): a stale 확인 is dropped, a queued tax order is kept."""
    r = _Rig(monkeypatch, tmp_path)
    try:
        r.pp._journal_ack_btn.click()
        r.worker.enqueue_command(SetTaxRateCommand(country_id=USA, new_tax_level=4))
        r.load(r.occurred)
        assert int(r.worker._core.state.country_tax_level[USA]) != 4
        n = len(r.diffs)
        r.worker.set_speed(3)  # running
        _wait(r.app, lambda: len(r.diffs) > n)
        r.worker.set_paused(True)
        st = r.worker._core.state
        assert r._rec()["acked_week"] == -1 and int(st.country_tax_level[USA]) == 4
        assert any("적용하지 않았습니다" in m for m in r.msgs)
    finally:
        r.close()


def test_off_game_keeps_queued_commands_across_a_load(monkeypatch, tmp_path):
    """Legacy OFF behaviour is unchanged: commands queued before a load are applied to the loaded game."""
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=False)
    app = QApplication.instance()
    worker = w.worker
    try:
        assert worker._core.state.m5a_journal == {}
        p = tmp_path / "off.sav"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.start()
        worker.request_save(p)
        _wait(app, lambda: bool(saved))
        worker.enqueue_command(SetTaxRateCommand(country_id=USA, new_tax_level=4))
        worker.request_load(p)
        _wait(app, lambda: bool(loaded))
        assert loaded[-1].journal is None
        w._on_state_diff(worker._execute_one_week(True, 1, USA))
        assert int(worker._core.state.country_tax_level[USA]) == 4
    finally:
        worker.stop()
        w.close()
