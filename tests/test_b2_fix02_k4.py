"""B2-FIX-02 K4: pop rows are appended into spare-capacity buffers (no full copy per row).

The arrays the state exposes are views of the first n rows of the buffers. These tests pin what must not
change: the values (same as copying), the logical row count, UIDs, and that anything replacing an array or
copying the state never shares or loses rows.
"""

from __future__ import annotations

import copy
from pathlib import Path

import numpy as np

import game.core  # noqa: F401
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.population import lifecycle as L
from game.population.lifecycle import _append_pop_cohort

ROOT = Path(__file__).resolve().parents[1]
FIELDS = L._POP_APPEND_FIELDS + L._POP_APPEND_FIELDS_2D


def _core():
    return SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=1)


def _row(st, j):
    return {n: np.asarray(getattr(st, n)[j]).copy() for n in FIELDS}


def test_appends_reuse_the_buffer_and_keep_values():
    st = _core().state
    n0 = int(st.pop_id.shape[0])
    L.POP_BUFFER_STATS.update(reallocations=0, bytes=0)
    rows = [_append_pop_cohort(st, i % 50, 2, 700 + i, 0, 0, 5 + i, 1.0 * i, 2.0 * i, 3.0, 0.25, 0.5, 0.75)
            for i in range(300)]
    assert rows == list(range(n0, n0 + 300))
    assert L.POP_BUFFER_STATS["reallocations"] == len(FIELDS)  # one buffer build, then no copy per row
    for name in FIELDS:
        assert getattr(st, name).shape[0] == n0 + 300, name
    assert st.pop_uid[n0:].tolist() == list(range(int(st.pop_uid[n0]), int(st.pop_uid[n0]) + 300))
    assert int(st.pop_size[n0 + 7]) == 12 and float(st.pop_cash[n0 + 7]) == 14.0
    assert float(st.pop_basket_fulfillment[n0 + 7]) == 1.0 and not st.pop_order_good_qty[n0 + 7].any()


def test_replaced_array_is_never_overwritten_by_a_stale_buffer():
    st = _core().state
    _append_pop_cohort(st, 0, 2, 701, 0, 0, 5, 1.0, 2.0, 3.0, 0.25, 0.5, 0.75)
    st.pop_cash = st.pop_cash.copy()  # some code replaces one array (not a view any more)
    st.pop_cash[3] = 1234.5
    j = _append_pop_cohort(st, 0, 2, 702, 0, 0, 5, 1.0, 9.0, 3.0, 0.25, 0.5, 0.75)
    assert float(st.pop_cash[3]) == 1234.5 and float(st.pop_cash[j]) == 9.0


def test_deep_copies_do_not_share_rows():
    core = _core()
    st = core.state
    _append_pop_cohort(st, 0, 2, 701, 0, 0, 5, 1.0, 2.0, 3.0, 0.25, 0.5, 0.75)
    twin = copy.deepcopy(st)
    a = _append_pop_cohort(st, 1, 2, 800, 0, 0, 6, 1.0, 2.0, 3.0, 0.25, 0.5, 0.75)
    b = _append_pop_cohort(twin, 2, 2, 900, 0, 0, 7, 1.0, 2.0, 3.0, 0.25, 0.5, 0.75)
    assert a == b
    assert int(st.pop_culture[a]) == 800 and int(twin.pop_culture[b]) == 900
    st.pop_size[0] = 4242
    assert int(twin.pop_size[0]) != 4242


def test_deep_copy_changed_before_append_keeps_its_change():
    st = _core().state
    _append_pop_cohort(st, 0, 2, 701, 0, 0, 5, 1.0, 2.0, 3.0, 0.25, 0.5, 0.75)
    twin = copy.deepcopy(st)
    twin.pop_size[0] = 4242  # changed in the copy before its next append
    twin.pop_cash[1] = 77.0
    _append_pop_cohort(twin, 2, 2, 900, 0, 0, 7, 1.0, 2.0, 3.0, 0.25, 0.5, 0.75)
    assert int(twin.pop_size[0]) == 4242 and float(twin.pop_cash[1]) == 77.0
    assert int(st.pop_size[0]) != 4242


def test_save_load_after_appends_and_next_ticks_match(tmp_path):
    core = _core()
    for i in range(40):
        _append_pop_cohort(core.state, i, 2, 700 + i, 0, 0, 0, 1.0, 0.0, 3.0, 0.25, 0.5, 0.75)
    core.step_week()
    back = load_simulation(save_simulation(core, tmp_path / "k4.sav"))
    for _ in range(3):
        core.step_week()
        back.step_week()
    assert core.state.compute_state_hash() == back.state.compute_state_hash()
