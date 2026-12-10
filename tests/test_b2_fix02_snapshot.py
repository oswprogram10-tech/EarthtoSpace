"""B2-FIX-02 phase 5: the snapshot's pop sums (compiled loop) equal the former Python loop bit for bit."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.constants import PROF_UNEMPLOYED, PROFESSION_COUNT
from game.core.engine import SimulationCore

ROOT = Path(__file__).resolve().parents[1]


def _python_reference(state):
    """The pre-FIX-02 loop of StateSnapshot.from_state, verbatim."""
    n_c = state.country_id.shape[0]
    n_r = state.region_id.shape[0]
    c_rad = np.zeros(n_c, dtype=np.float64)
    c_pop = np.zeros(n_c, dtype=np.float64)
    c_space_rad = np.zeros(n_c, dtype=np.float64)
    c_space_pop = np.zeros(n_c, dtype=np.float64)
    reg_pop = np.zeros(n_r, dtype=np.int64)
    reg_labor = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int32)
    reg_has_atmo = state.region_has_atmosphere
    reg_owner = state.region_owner_country_id
    for sz, r, prof, rad in zip(state.pop_size.tolist(), state.pop_region_id.tolist(), state.pop_profession.tolist(),
                                state.pop_radical_ratio.tolist()):
        if sz <= 0:
            continue
        reg_pop[r] += int(sz)
        c = int(reg_owner[r])
        if 0 <= prof < PROFESSION_COUNT:
            reg_labor[r, prof] += sz
        if prof == PROF_UNEMPLOYED:
            reg_labor[r, 2] += sz
        if 0 <= c < n_c:
            c_pop[c] += sz
            c_rad[c] += sz * rad
            if reg_has_atmo[r] == 0:
                c_space_pop[c] += sz
                c_space_rad[c] += sz * rad
    for c in range(n_c):
        c_rad[c] = (c_rad[c] / c_pop[c]) if c_pop[c] > 0.0 else 0.0
        c_space_rad[c] = (c_space_rad[c] / c_space_pop[c]) if c_space_pop[c] > 0.0 else 0.0
    return c_rad, c_space_rad, reg_pop, reg_labor


@pytest.mark.parametrize("scenario,pm", [("scenario_1836.json", None), ("scenario_2035.json", None),
                                         ("scenario_2035.json", 2), ("scenario_1957.json", None)])
def test_snapshot_pop_sums_match_the_python_loop(scenario, pm):
    core = SimulationCore.load_scenario(str(ROOT / "data" / scenario), seed=777)
    if pm:
        core.state.pop_model_version = pm
    ids = list(range(len(core.state.country_id)))
    checked = 0
    for w in range(40):
        snap = core.create_snapshot()
        if w % 13 == 0:
            want = _python_reference(core.state)
            got = (snap.country_radical_ratio, snap.country_space_radical_ratio, snap.region_pop,
                   snap.region_qualified_labor)
            for a, b in zip(want, got):
                assert a.dtype == b.dtype and a.shape == b.shape
                assert a.tobytes() == b.tobytes()
            checked += 1
        core.enqueue_commands(evaluate_all_ai_countries(snap, ids))
        core.step_week()
    assert checked == 4
