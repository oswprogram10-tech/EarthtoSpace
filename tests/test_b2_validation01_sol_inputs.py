"""B2-VALIDATION-01 (Codex B2-AUDIT-04 B204-01): numeric input edges of the SoL drift check and of the save loader.

The drift |now - start| / start (build/sol_drift.py, 15 % limit in the M1 tool) is only defined for one finite,
positive SoL per UID on both sides. A zero start SoL used to raise ZeroDivisionError, a NaN was skipped by max()
(a wrong PASS), UID / SoL arrays of different lengths were cut by zip, and a save with NaN / Inf / 0 SoL loaded.
Now the helper raises SolInputError and the loader refuses the save (atomically); nothing is corrected.
"""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from build.sol_drift import SolInputError, capture_sol, sol_drift
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
M1 = ROOT / "data" / "m1_scenario.json"
S1836 = ROOT / "data" / "scenario_1836.json"


def _st(uids, sols):
    return SimpleNamespace(pop_uid=np.asarray(uids, dtype=np.int64), pop_sol=np.asarray(sols, dtype=np.float32))


# 1. normal input: unchanged result


def test_normal_input_gives_the_same_drift_as_before():
    init = capture_sol(_st([1, 2, 3], [10.0, 20.0, 5.0]))
    d = sol_drift(init, _st([1, 2, 3], [11.0, 20.0, 4.0]))
    assert d.compared == 3 and d.complete and not d.new_uids
    assert d.by_uid == {1: pytest.approx(0.1), 2: 0.0, 3: pytest.approx(0.2)}
    assert d.max_drift == pytest.approx(0.2) and d.worst_uid == 3


# 2-4. zero, NaN, +-Inf at the start or at the end


BAD = [0.0, -0.0, -3.0, float("nan"), float("inf"), float("-inf")]


@pytest.mark.parametrize("bad", BAD, ids=["zero", "neg_zero", "negative", "nan", "pos_inf", "neg_inf"])
def test_bad_start_sol_is_refused(bad):
    with pytest.raises(SolInputError, match=r"pop SoL must be finite and > 0 \(1 pops: UID 2"):
        capture_sol(_st([1, 2], [10.0, bad]))
    # an initial mapping built by hand is checked too (the zero start used to raise ZeroDivisionError)
    with pytest.raises(SolInputError, match=r"initial SoL must be finite and > 0"):
        sol_drift({1: 10.0, 2: bad}, _st([1, 2], [10.0, 10.0]))


@pytest.mark.parametrize("bad", BAD, ids=["zero", "neg_zero", "negative", "nan", "pos_inf", "neg_inf"])
def test_bad_end_sol_is_refused_not_skipped(bad):
    init = capture_sol(_st([1, 2], [10.0, 10.0]))
    with pytest.raises(SolInputError, match=r"pop SoL must be finite and > 0 \(1 pops: UID 2"):
        sol_drift(init, _st([1, 2], [10.5, bad]))  # a NaN used to be skipped by max(): 5 % and PASS


def test_bad_sol_of_a_new_pop_is_refused_too():
    init = capture_sol(_st([1], [10.0]))
    with pytest.raises(SolInputError):
        sol_drift(init, _st([1, 9], [10.0, float("nan")]))


# 5-6. lengths and duplicates


@pytest.mark.parametrize("uids,sols", [([1, 2, 3], [10.0, 10.0]), ([1, 2], [10.0, 10.0, 10.0])])
def test_uid_and_sol_lengths_must_match(uids, sols):
    with pytest.raises(SolInputError, match="pop_uid has .* entries but pop_sol has"):
        capture_sol(_st(uids, sols))
    with pytest.raises(SolInputError, match="pop_uid has"):
        sol_drift({1: 10.0, 2: 10.0}, _st(uids, sols))


def test_duplicate_uids_are_refused():
    with pytest.raises(SolInputError, match="not unique"):
        capture_sol(_st([4, 4], [10.0, 12.0]))
    assert issubclass(SolInputError, ValueError), "callers catching ValueError keep working"


# 7. new and retired UIDs: reported, not compared (B203-ID02 contract unchanged)


def test_new_and_retired_uids_are_still_reported():
    init = capture_sol(_st([1, 2, 3], [10.0, 10.0, 10.0]))
    d = sol_drift(init, _st([1, 3, 7], [10.0, 13.0, 50.0]))
    assert d.new_uids == (7,) and d.retired_uids == (2,) and not d.complete
    assert d.compared == 2 and d.max_drift == pytest.approx(0.3) and 7 not in d.by_uid


def test_real_m1_state_passes_the_contract():
    core = SimulationCore.load_scenario(str(M1), seed=42)
    init = capture_sol(core.state)
    for _ in range(20):
        core.step_week()
    d = sol_drift(init, core.state)
    assert d.compared == len(init) and d.complete and d.max_drift <= 0.15


# 8-10. saves


def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> Path:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _arr(pl: dict, name: str) -> np.ndarray:
    a = pl[name]
    return np.frombuffer(a["data"], dtype=np.dtype(a["dtype"])).reshape(a["shape"]).copy()


def _put(pl: dict, name: str, a: np.ndarray) -> None:
    pl[name] = {**pl[name], "data": a.tobytes()}


@pytest.fixture(scope="module", params=["m1", "1836"])
def running(request) -> SimulationCore:
    core = SimulationCore.load_scenario(str(M1 if request.param == "m1" else S1836), seed=42)
    for _ in range(6):
        core.step_week()
    return core


def test_normal_save_loads_with_the_same_hash(running, tmp_path):
    back = load_simulation(save_simulation(running, tmp_path / "ok.sav"))
    assert back.state.compute_state_hash() == running.state.compute_state_hash()
    fork = copy.deepcopy(running)
    fork.step_week()
    back.step_week()
    assert back.state.compute_state_hash() == fork.state.compute_state_hash()


def test_old_format_save_with_normal_sol_still_loads(running, tmp_path):
    pl = _payload(save_simulation(running, tmp_path / "s.sav"))
    pl["__save_format__"] = 5
    for k in ("pop_model_version", "country_uid", "pop_uid", "bldg_uid", "next_country_uid", "next_pop_uid",
              "next_bldg_uid", "__politics_model_version__"):
        pl.pop(k, None)
    core = load_simulation(_write(tmp_path / "v5.sav", pl))
    np.testing.assert_array_equal(core.state.pop_sol, running.state.pop_sol)


@pytest.mark.parametrize("bad", BAD, ids=["zero", "neg_zero", "negative", "nan", "pos_inf", "neg_inf"])
def test_damaged_sol_save_is_refused_atomically(running, tmp_path, bad):
    h = running.state.compute_state_hash()
    week = int(running.state.current_week)
    pl = _payload(save_simulation(running, tmp_path / "ok.sav"))
    sol = _arr(pl, "pop_sol")
    sol[1] = np.float32(bad)
    _put(pl, "pop_sol", sol)
    with pytest.raises(SaveLoadError, match=r"인구 생활수준\(pop_sol\)에 숫자가 아니거나 0 이하인 값이 1개 있습니다 \(첫 행 1"):
        load_simulation(_write(tmp_path / "bad.sav", pl))
    assert running.state.compute_state_hash() == h and int(running.state.current_week) == week, "a refused load changes nothing"
    running_copy = copy.deepcopy(running)
    running_copy.step_week()  # the running game goes on


def test_sol_length_mismatch_in_a_save_is_refused(running, tmp_path):
    pl = _payload(save_simulation(running, tmp_path / "ok.sav"))
    sol = _arr(pl, "pop_sol")
    pl["pop_sol"] = {**pl["pop_sol"], "data": sol[:-1].tobytes(), "shape": [sol.shape[0] - 1]}
    with pytest.raises(SaveLoadError, match="pop_sol: 크기"):
        load_simulation(_write(tmp_path / "short.sav", pl))
