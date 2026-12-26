"""ETS-20-E01, the part with windows: the start screen follows the scenario list, and a window plays a game with modules."""

from __future__ import annotations

import dataclasses
import os
import shutil
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from game.content.host import module_set  # noqa: E402
from game.content.scenarios import SCENARIOS, offered  # noqa: E402
from game.core.commands import ModuleCommand  # noqa: E402
from game.kernel.catalog import Definition  # noqa: E402
from tests.e01_modules import cooperative, households  # noqa: E402
from tests.e01_modules.example import SAVINGS  # noqa: E402
from tests.test_e01_modules import Files  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
COOP, S2035 = cooperative.ID, str(ROOT / "data/scenario_2035.json")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_the_start_screen_shows_a_scenario_that_was_added(app, tmp_path, monkeypatch):
    from game.ui import country_select

    monkeypatch.delenv("ETS_M46_BELGIUM_PILOT", raising=False)
    monkeypatch.delenv("ETS_M5B_SETTLEMENT", raising=False)
    more = SCENARIOS.plus([Definition("scenario", "mod.demo", {"order": 5, "file": "demo.json", "label": "시험용 시나리오"}, "mod.demo")])
    for name in ("scenario_2035.json", "demo.json"):
        shutil.copy(ROOT / "data/m1_scenario.json", tmp_path / name)
    monkeypatch.setattr(country_select, "offered", lambda folder: offered(folder, more))
    d = country_select.CountrySelectDialog(scenario_path=tmp_path / "scenario_2035.json")
    assert [d._scen_combo.itemText(i) for i in range(d._scen_combo.count())] == ["시험용 시나리오", "2035년 태양계 산업화 (M2/M3)"]


def test_the_window_plays_saves_and_opens_a_game_with_modules(app, tmp_path):
    from game.ui.worker import SimWorker

    log: list = []
    spec = dataclasses.replace(SAVINGS, open=lambda catalogs: log.append("open") or log, close=lambda handle: handle.append("close"))
    w = SimWorker(scenario_path=S2035, player_country_id=2, modules=module_set(households.spec(), cooperative.SPEC, spec))
    says: list = []
    w.status_message.connect(says.append)
    w._cmd_queue.put(ModuleCommand.of(2, COOP, "buy", shares=4))
    w._cmd_queue.put(ModuleCommand.of(2, COOP, "buy", shares=0))
    w._execute_one_week(paused=False, speed=1, p_cid=2)
    assert says == ["명령 거부 — economy.cooperative: 지분은 1주부터입니다"]
    code = str(w._core.state.country_idx_to_code[2])
    assert w._core.state.module_blocks[COOP]["data"]["shares"] == {code: 4}
    path, saved = str(tmp_path / "a.sgs"), w._core.get_state_hash()
    w._write_save(path, 2)
    w._execute_one_week(paused=False, speed=1, p_cid=2)
    assert w._try_load(path, 0, 1) == 2 and w._core.get_state_hash() == saved  # the player comes back from the file
    assert log == ["open", "open", "open", "close", "close"]  # the trial week and the game that was replaced are closed
    plain = SimWorker(scenario_path=S2035, player_country_id=2)
    before = plain._core.get_state_hash()
    assert plain._try_load(path, 2, 1) is None and plain._core.get_state_hash() == before
    w.start()
    w.stop()
    app.processEvents()
    assert log.count("open") == log.count("close")


def test_a_window_leaves_no_file_of_a_module_open(app, tmp_path, monkeypatch):
    from game.ui import worker

    files = Files(tmp_path)
    w = worker.SimWorker(scenario_path=S2035, player_country_id=2, modules=files.specs)
    says: list = []
    w.load_failed.connect(says.append)
    path = str(tmp_path / "a.sgs")
    w._write_save(path, 2)
    state = w._core.get_state_hash()
    for n in (1, 2, 3):
        files.no_open["b"] = 1 + n % 2  # the game itself, then its copy for the trial week
        assert w._try_load(path, 2, 1) is None
        with monkeypatch.context() as m:  # the file is good, but the window cannot show the game
            m.setattr(worker, "build_state_diff", lambda *_a, **_k: 1 / 0)
            assert w._try_load(path, 2, 1) is None
        assert files.left() == 3 and w._core.get_state_hash() == state and len(says) == 2 * n
    assert "b cannot open" in says[0] and "ZeroDivisionError" in says[1]
    monkeypatch.setattr(w._core, "close", lambda close=w._core.close: (close(), 1 / 0))
    assert w._try_load(path, 2, 1) == 2 and files.left() == 3  # the old game does not close cleanly: the new one is shown all the same
    w.stop()  # the thread never ran
    w.stop()
    assert files.left() == 0
    files.path.unlink()


def test_a_game_taken_up_again_after_a_refused_close_still_has_its_files(app, tmp_path, monkeypatch):
    from game.ui import worker

    files = Files(tmp_path)
    w = worker.SimWorker(scenario_path=S2035, player_country_id=2, modules=files.specs)

    def full(*_a, **_k):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(worker, "save_simulation", full)
        assert w.request_save(tmp_path / "a.sgs")
        w.request_stop()
        w.start()
        assert w.wait(60000)
    assert w.final_save_error and files.left() == 3  # the window asks now: close, try again or go on
    w.resume_after_refused_close()
    w.request_step_once()
    for _ in range(600):
        if int(w._core.state.current_week) == 1:
            break
        w.msleep(50)
    assert int(w._core.state.current_week) == 1 and w.isRunning() and files.left() == 3
    assert w.stop() and files.left() == 0
    files.path.unlink()
