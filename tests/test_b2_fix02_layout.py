"""B2-FIX-02 Phase 2 (N01): pop model 2 results do not depend on the row layout.

Contract (game.core.layout): a pop model 2 world is run in its canonical layout, pop and building rows in
permanent-UID order. Loading (a scenario or a save), creating a SimulationCore and the start and end of
every tick restore that layout, rewriting every reference to a row and this week's ledgers. The checks
here compare whole states bit for bit after re-aligning rows by UID, not only semantic hashes.
"""

from __future__ import annotations

import copy
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.constants import MAX_POP_GROUPS_PER_REGION, OWNER_POP, PROF_LABORER, PROF_OFFICER_SOLDIER, PROF_UNEMPLOYED
from game.core.constants import encode_owner_entity_id
from game.core.engine import SimulationCore
from game.core.layout import align_to, canonicalize, is_canonical, permute_rows, state_differences
from game.core.persistence import load_simulation, save_simulation, validate_loaded_state
from game.core.semantic_hash import compute_semantic_hash, owner_uid_pairs
from game.population import movement_ledger as M
from game.population.lifecycle import _append_pop_cohort
from tools.verify_layout import run as verify_run

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")


def _core(seed=42):
    return SimulationCore.load_scenario(S1836, seed=seed)


def _step(core, ai=True):
    if ai:
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
    core.step_week()


def _same(a, b):
    bb = copy.deepcopy(b.state)
    align_to(bb, a.state)
    return state_differences(a.state, bb)


def test_permute_rows_keeps_every_reference():
    st = _core().state
    # give some buildings pop owners and put one in the construction queue, so all reference kinds exist
    pops = np.flatnonzero(st.pop_size > 0)[:5]
    for b, p in zip(range(3, 8), pops):
        st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_POP, int(p))
    st.construction_queue.append({"queue_id": 1, "building_id": 11, "module_key": st.bldg_idx_to_key[11]})
    def owners_by_uid(s):
        return {int(u): tuple(x) for u, x in zip(s.bldg_uid.tolist(), owner_uid_pairs(s).tolist())}

    before = (owners_by_uid(st), compute_semantic_hash(st), int(st.bldg_uid[11]))
    rng = np.random.default_rng(3)
    for g in ("pop", "bldg"):
        permute_rows(st, g, rng.permutation(int(getattr(st, f"{g}_id").shape[0])))
    assert not is_canonical(st)
    assert validate_loaded_state(st) == []
    assert owners_by_uid(st) == before[0]
    assert compute_semantic_hash(st) == before[1]
    q = st.construction_queue[-1]["building_id"]
    assert int(st.bldg_uid[q]) == before[2] and st.bldg_idx_to_key[q] == st.construction_queue[-1]["module_key"]
    for (r, key), b in st.bldg_code_to_idx.items():
        assert int(st.bldg_region_id[b]) == r and st.bldg_idx_to_key[b] == key
    assert canonicalize(st) and is_canonical(st)
    assert owners_by_uid(st) == before[0] and compute_semantic_hash(st) == before[1]


def test_symmetric_two_pops_swapped():
    """Codex counterexample: two cohorts identical except their UIDs, stored in either order."""
    a = _core()
    st = a.state
    r = 7
    p0 = _append_pop_cohort(st, r, PROF_LABORER, 901, 0, 0, 1001, 10.0, 500.0, 10.0, 0.4, 0.2, 0.3)
    p1 = _append_pop_cohort(st, r, PROF_LABORER, 902, 0, 0, 1001, 10.0, 500.0, 10.0, 0.4, 0.2, 0.3)
    a = SimulationCore(st)
    b = SimulationCore(copy.deepcopy(st))
    order = np.arange(b.state.pop_id.shape[0])
    order[p0], order[p1] = p1, p0
    permute_rows(b.state, "pop", order)
    b = SimulationCore(b.state)
    for _ in range(12):
        _step(a, ai=False)
        _step(b, ai=False)
        assert _same(a, b) == []


@pytest.mark.parametrize("entry", ["core", "save"])
def test_pop_and_building_permutation_runs_identically(entry, tmp_path):
    res = verify_run(S1836, 25, 42, True, ["pop", "bldg"], 11, 0, quiet=True, entry=entry, tmp_dir=str(tmp_path))
    assert res["identical"], res["first_divergence"]
    assert res["commands"] > 0


def _force_mid_reuse(st):
    """Region 2: an unemployed cohort with 20 open soldier jobs, the region at the 48-row cap, and the only
    free row an empty, unreferenced cohort in the middle of the array (so its re-use breaks UID order)."""
    r = 2
    owners = st.bldg_owner_entity_id.astype(np.int64)
    owned = set((owners[((owners >> 56) & 0xFF) == OWNER_POP] & 0xFFFFFFFF).tolist())
    rows = [p for p in np.flatnonzero(st.pop_region_id == r).tolist() if p not in owned]
    mid = int(rows[1])  # not the region's last row: the re-use puts a new UID mid-array
    st.pop_size[mid] = 0
    st.pop_cash[mid] = 0.0
    st.pop_profession[mid] = PROF_LABORER
    st.pop_culture[mid] = 990
    st.pop_size[(st.pop_region_id == r) & (st.pop_profession == PROF_OFFICER_SOLDIER)] = 0
    st.bldg_employed_by_prof[st.bldg_region_id == r, PROF_OFFICER_SOLDIER] = 0
    src = _append_pop_cohort(st, r, PROF_UNEMPLOYED, 61, 0, 0, 100, 10.0, 1000.0, 10.0, 0.4, 0.1, 0.2)
    c = 300
    while int((st.pop_region_id == r).sum()) < MAX_POP_GROUPS_PER_REGION:
        _append_pop_cohort(st, r, PROF_LABORER, c, 0, 0, 0, 10.0, 1.0, 10.0, 0.5, 0.3, 0.3)  # not reusable (cash)
        c += 1
    b = int(np.flatnonzero((st.bldg_region_id == r) & (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0))[0])
    st.bldg_job_slots[b, PROF_OFFICER_SOLDIER] = 20
    return r, mid, src


def test_mid_run_reuse_restores_the_canonical_layout():
    core = _core()
    st = core.state
    r, mid, _src = _force_mid_reuse(st)
    old_uid = int(st.pop_uid[mid])
    twin = SimulationCore(copy.deepcopy(st))
    rng = np.random.default_rng(5)
    permute_rows(twin.state, "pop", rng.permutation(int(twin.state.pop_id.shape[0])))
    twin = SimulationCore(twin.state)
    core.step_week()
    twin.step_week()
    assert M.check(st) == [] and M.check(twin.state) == []
    hires = M.current(st).arrays()
    hires = hires["kind"] == M.HIRE
    assert hires.any(), "the fixture hires into the re-used row"
    assert is_canonical(st)
    assert old_uid not in st.pop_uid.tolist()
    reused = int(st.pop_id.shape[0]) - 1  # the re-used cohort has the newest UID: last in the layout
    assert int(st.pop_uid[reused]) == int(st.pop_uid.max())
    assert int(st.pop_region_id[reused]) == r and int(st.pop_profession[reused]) == PROF_OFFICER_SOLDIER
    assert validate_loaded_state(st) == []
    for _ in range(8):
        assert _same(core, twin) == []
        _step(core)
        _step(twin)
    assert _same(core, twin) == []


def test_save_after_reuse_then_next_tick_is_identical(tmp_path):
    core = _core()
    _force_mid_reuse(core.state)
    core.step_week()
    f = tmp_path / "after_reuse.e2s"
    save_simulation(core, f)
    loaded = load_simulation(f)
    for _ in range(3):
        _step(core)
        _step(loaded)
        assert _same(core, loaded) == []
    assert core.state.compute_state_hash() == loaded.state.compute_state_hash()


def test_legacy_layout_is_left_alone():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=42)
    st = core.state
    order = np.arange(st.pop_id.shape[0])[::-1].copy()
    permute_rows(st, "pop", order)
    uids = st.pop_uid.copy()
    assert not canonicalize(st)
    core.step_week()
    np.testing.assert_array_equal(st.pop_uid, uids)


@pytest.mark.slow
@pytest.mark.parametrize("seed,ai", [(42, True), (777, False), (1000, True)])
def test_400_weeks_permuted_rows_identical(seed, ai, tmp_path):
    res = verify_run(S1836, 400, seed, ai, ["pop", "bldg"], seed + 1, 0, quiet=True, entry="save", tmp_dir=str(tmp_path))
    assert res["identical"], res["first_divergence"]
