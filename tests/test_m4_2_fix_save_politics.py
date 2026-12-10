"""M42-003: format-4 politics data in a save is checked for meaning, not only for shape.

Codex audit: a save with B01=999, an institution at 99, an IG clout NaN, a law override on a region
uid that does not exist, an override value 99 or two overrides for the same region and slot all
loaded (B01=999 then crashed the permission check). Each must be refused, and normal saves of every
scenario must still load.
"""

from __future__ import annotations

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.constants import LAW_SLOT_AI, LAW_SLOT_ECONOMIC_SYSTEM, LAW_SLOT_SLAVERY, LAW_VALUE_UNSET
from game.core.engine import SimulationCore
from game.core.persistence import SaveLoadError, load_simulation, save_simulation

S1836 = "data/scenario_1836.json"


def _b01_999(st):
    st.country_laws[0, LAW_SLOT_ECONOMIC_SYSTEM] = 999


def _institution_99(st):
    st.country_institution_levels[0, 0] = 99


def _ig_nan(st):
    st.country_ig_clout[0, 0] = np.nan


def _override_unknown_uid(st):
    st.lawovr_region_uid[0] = int(st.region_uid.max()) + 12345


def _override_value_99(st):
    st.lawovr_value[0] = 99


def _override_duplicate(st):
    for name in ("lawovr_region_uid", "lawovr_slot", "lawovr_value", "lawovr_authority", "lawovr_basis",
                 "lawovr_since_week", "lawovr_until_week"):
        arr = getattr(st, name)
        setattr(st, name, np.concatenate([arr, arr[:1]]))


CORRUPTIONS = [_b01_999, _institution_99, _ig_nan, _override_unknown_uid, _override_value_99, _override_duplicate]


@pytest.mark.parametrize("corrupt", CORRUPTIONS, ids=[f.__name__ for f in CORRUPTIONS])
def test_corrupt_politics_save_is_refused(tmp_path, corrupt):
    core = SimulationCore.load_scenario(S1836, seed=42)
    assert core.state.lawovr_region_uid.shape[0] == 14  # the US free-state overrides
    corrupt(core.state)
    p = tmp_path / "bad.sgs"
    save_simulation(core, p)
    with pytest.raises(SaveLoadError):
        load_simulation(p)


@pytest.mark.parametrize("scenario", ["data/m1_scenario.json", "data/scenario_1957.json",
                                      "data/scenario_2035.json", S1836])
def test_normal_saves_still_load_and_continue(tmp_path, scenario):
    core = SimulationCore.load_scenario(scenario, seed=7)
    for _ in range(3):
        core.step_week()
    p = tmp_path / "ok.sgs"
    save_simulation(core, p)
    other = load_simulation(p)
    core.step_week()
    other.step_week()
    assert other.state.compute_state_hash() == core.state.compute_state_hash()


def test_legacy_composite_and_unset_values_are_legal(tmp_path):
    from game.politics.registry import registry

    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state
    ubi = next(c for c in registry().composites if c.id == "law.ai_ubi_dividend")
    assert ubi.slot == LAW_SLOT_AI
    st.country_laws[0, LAW_SLOT_AI] = ubi.value  # an old 1957/2035 save may hold it
    st.country_laws[1, LAW_SLOT_SLAVERY] = LAW_VALUE_UNSET
    p = tmp_path / "legacy.sgs"
    save_simulation(core, p)
    assert int(load_simulation(p).state.country_laws[0, LAW_SLOT_AI]) == ubi.value
    # but "unset" is not a value of the six M3 slots
    st.country_laws[0, LAW_SLOT_AI] = LAW_VALUE_UNSET
    save_simulation(core, p)
    with pytest.raises(SaveLoadError):
        load_simulation(p)


def test_overlapping_and_back_to_back_periods(tmp_path):
    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state

    def add_row(since, until):
        for name, val in (("lawovr_region_uid", st.lawovr_region_uid[0]), ("lawovr_slot", st.lawovr_slot[0]),
                          ("lawovr_value", st.lawovr_value[0]), ("lawovr_authority", st.lawovr_authority[0]),
                          ("lawovr_basis", st.lawovr_basis[0]), ("lawovr_since_week", since), ("lawovr_until_week", until)):
            arr = getattr(st, name)
            setattr(st, name, np.concatenate([arr, np.array([val], dtype=arr.dtype)]))

    st.lawovr_until_week[0] = 100  # row 0 covers weeks 0..99
    add_row(100, -1)  # back to back: fine
    p = tmp_path / "periods.sgs"
    save_simulation(core, p)
    load_simulation(p)
    add_row(150, 200)  # overlaps the open-ended row
    save_simulation(core, p)
    with pytest.raises(SaveLoadError):
        load_simulation(p)


def test_refused_load_keeps_the_running_game(tmp_path):
    """The worker swaps the core only after a successful load (week, speed and state unchanged)."""
    pytest.importorskip("PySide6")
    from game.ui.worker import SimWorker

    w = SimWorker(S1836)
    running = w._core
    before = running.state.compute_state_hash()
    week = int(running.state.current_week)
    core = SimulationCore.load_scenario(S1836, seed=42)
    _b01_999(core.state)
    p = tmp_path / "bad.sgs"
    save_simulation(core, p)
    reasons = []
    w.load_failed.connect(reasons.append)
    assert w._try_load(str(p), 0, 1) is None
    assert w._core is running and running.state.compute_state_hash() == before
    assert int(running.state.current_week) == week
    assert reasons and "법" in reasons[0]
