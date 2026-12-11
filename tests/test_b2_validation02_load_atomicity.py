"""B2-VALIDATION-02: a save refused for damaged SoL (B204-01) leaves the running game untouched in the real UI
controller path (game.ui.worker.SimWorker._try_load), not only in load_simulation (design 11.8.7 B2-U05).

Checked after every refused load: the same core object, the same state hash and week, still running (not paused),
one load_failed reason naming pop_sol; afterwards the running game can still be saved and that save loads with the
same hash, and a normal save is still accepted by the same worker.
"""

from __future__ import annotations

import os
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
BAD = {"zero": 0.0, "neg_zero": -0.0, "negative": -2.0, "nan": float("nan"), "pos_inf": float("inf"),
       "neg_inf": float("-inf")}


def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> Path:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _with_sol(payload: dict, values: np.ndarray) -> dict:
    out = dict(payload)
    meta = dict(payload["pop_sol"])
    meta["data"] = np.ascontiguousarray(values, dtype=np.dtype(meta["dtype"])).tobytes()
    meta["shape"] = [int(values.shape[0])]
    out["pop_sol"] = meta
    return out


@pytest.mark.parametrize("scenario", ["data/m1_scenario.json", "data/scenario_1836.json"])
def test_worker_keeps_running_game_when_sol_damaged_save_is_refused(tmp_path: Path, scenario: str):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    _app = QApplication.instance() or QApplication([])
    src_core = SimulationCore.load_scenario(str(ROOT / scenario), seed=42)
    for _ in range(3):
        src_core.step_week()
    normal = save_simulation(src_core, tmp_path / "normal.sgs")
    base = _payload(normal)
    sol = np.frombuffer(base["pop_sol"]["data"], dtype=np.dtype(base["pop_sol"]["dtype"])).copy()
    assert sol.size >= 2 and np.all(np.isfinite(sol)) and np.all(sol > 0)

    bad_files = []
    for name, v in BAD.items():
        s = sol.copy()
        s[1] = v
        bad_files.append(_write(tmp_path / f"{name}.sgs", _with_sol(base, s)))
    bad_files.append(_write(tmp_path / "short.sgs", _with_sol(base, sol[:-1])))  # length damage

    worker = SimWorker(str(ROOT / scenario), player_country_id=0)
    worker.set_speed(2)  # running
    for _ in range(5):
        worker._core.step_week()
    core_before = worker._core
    hash_before = core_before.state.compute_state_hash()
    week_before = int(core_before.state.current_week)
    failures: list[str] = []
    worker.load_failed.connect(failures.append)

    for p in bad_files:
        assert worker._try_load(str(p), 0, 2) is None, p.name
        assert worker._core is core_before
        assert worker._core.state.compute_state_hash() == hash_before
        assert int(worker._core.state.current_week) == week_before
        assert worker._paused is False
    assert len(failures) == len(bad_files)
    assert all("pop_sol" in r for r in failures[: len(BAD)]), failures
    assert "pop_sol" in failures[-1]  # the size check names the array

    # the running game is still a normal game: it saves, and the save loads with the same hash
    keep = save_simulation(worker._core, tmp_path / "running_after_failures.sgs")
    assert load_simulation(keep).state.compute_state_hash() == hash_before
    # a normal save is still accepted by the same worker
    assert worker._try_load(str(normal), 0, 2) == 0
    assert worker._core is not core_before
    assert worker._core.state.compute_state_hash() == src_core.state.compute_state_hash()
    assert worker._paused is True
