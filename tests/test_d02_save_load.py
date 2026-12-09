"""Alpha Test 1 D02: a bad save file must never replace or damage the running game."""

from __future__ import annotations

import os
from pathlib import Path

import msgpack
import pytest
import zstandard as zstd

from game.core.engine import SimulationCore
from game.core.persistence import (
    SaveLoadError,
    _encode_state,
    load_simulation,
    save_simulation,
)
from game.space.tech import TECH_INDEX_BY_ID

AGI = TECH_INDEX_BY_ID["tech.early_agi_systems"]


def _write_payload(path: Path, payload) -> Path:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _played_core(weeks: int = 20) -> SimulationCore:
    core = SimulationCore.load_scenario("data/scenario_2035.json")
    for _ in range(weeks):
        core.step_week()
    return core


def test_d02_empty_dict_is_refused(tmp_path: Path):
    with pytest.raises(SaveLoadError, match="비어"):
        load_simulation(_write_payload(tmp_path / "empty.sgs", {}))


def test_d02_missing_required_field_is_refused(tmp_path: Path):
    payload = _encode_state(_played_core(1).state)
    del payload["country_id"]
    with pytest.raises(SaveLoadError, match="country_id"):
        load_simulation(_write_payload(tmp_path / "missing.sgs", payload))


def test_d02_wrong_array_size_is_refused(tmp_path: Path):
    state = _played_core(1).state
    state.country_treasury = state.country_treasury[:-1].copy()
    with pytest.raises(SaveLoadError, match="country_treasury"):
        load_simulation(_write_payload(tmp_path / "size.sgs", _encode_state(state)))


def test_d02_broken_reference_is_refused(tmp_path: Path):
    state = _played_core(1).state
    state.pop_region_id[0] = 999
    with pytest.raises(SaveLoadError, match="pop_region_id"):
        load_simulation(_write_payload(tmp_path / "ref.sgs", _encode_state(state)))


def test_d02_truncated_and_garbage_files_are_refused(tmp_path: Path):
    good = save_simulation(_played_core(1), tmp_path / "good.sgs")
    data = good.read_bytes()
    (tmp_path / "cut.sgs").write_bytes(data[: len(data) // 2])
    (tmp_path / "junk.sgs").write_bytes(b"not a save file at all")
    (tmp_path / "zero.sgs").write_bytes(b"")
    for name in ("cut.sgs", "junk.sgs", "zero.sgs", "absent.sgs"):
        with pytest.raises(SaveLoadError):
            load_simulation(tmp_path / name)


def test_d02_newer_format_is_refused(tmp_path: Path):
    payload = _encode_state(_played_core(1).state)
    payload["__save_format__"] = 999
    with pytest.raises(SaveLoadError, match="새로운"):
        load_simulation(_write_payload(tmp_path / "future.sgs", payload))


def test_d02_old_save_without_version_still_loads(tmp_path: Path):
    core = _played_core(5)
    payload = _encode_state(core.state)
    del payload["__save_format__"]
    loaded = load_simulation(_write_payload(tmp_path / "v0.sgs", payload))
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


def test_d02_good_save_round_trip_stays_deterministic(tmp_path: Path):
    core = _played_core(30)
    path = save_simulation(core, tmp_path / "good.sgs")
    loaded = load_simulation(path)
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()
    for _ in range(40):
        core.step_week()
        loaded.step_week()
    assert loaded.state.compute_state_hash() == core.state.compute_state_hash()


def test_d02_worker_keeps_running_game_when_load_fails(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    _app = QApplication.instance() or QApplication([])
    worker = SimWorker("data/scenario_2035.json", player_country_id=0)
    worker.set_speed(2)  # running
    for _ in range(12):
        worker._core.step_week()
    core_before = worker._core
    hash_before = core_before.state.compute_state_hash()
    week_before = core_before.state.current_week
    failures: list[str] = []
    worker.load_failed.connect(failures.append)

    for name, payload in (("empty.sgs", {}), ("nocountry.sgs", {"current_week": 3})):
        assert worker._try_load(str(_write_payload(tmp_path / name, payload)), 0, 2) is None
    (tmp_path / "cut.sgs").write_bytes(b"\x28\xb5\x2f\xfd")
    assert worker._try_load(str(tmp_path / "cut.sgs"), 0, 2) is None

    assert worker._core is core_before
    assert worker._core.state.compute_state_hash() == hash_before
    assert worker._core.state.current_week == week_before
    assert worker._paused is False  # still running as before
    assert len(failures) == 3 and all(failures)

    good = save_simulation(_played_core(3), tmp_path / "good.sgs")
    assert worker._try_load(str(good), 0, 2) == 0
    assert worker._core is not core_before
    assert worker._core.state.current_week == 3
    assert worker._paused is True


def test_d02_old_save_with_bypassed_research_is_repaired_on_load(tmp_path: Path):
    core = SimulationCore.load_scenario("data/scenario_1957.json")
    core.state.country_active_tech_id[1] = AGI
    path = save_simulation(core, tmp_path / "bypass.sgs")

    loaded = load_simulation(path)

    assert int(loaded.state.country_active_tech_id[1]) == -1
    assert any("초기 AGI" in w for w in loaded.load_warnings)
