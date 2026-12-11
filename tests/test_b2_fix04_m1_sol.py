"""B2-FIX-04 B203-ID02: the M1 verification tool compares SoL per permanent pop UID.

Codex B2-AUDIT-03 counterexample (scripts/external_id_consumer_exception.py): a valid M1-based scenario whose first
two pops share external id 42 (SoL 5 and 10). The old tool keyed the initial SoL by that id, reported a 50 % drift
before any week ran, and after 100 weeks PASS with 9.52 % while the per-pop drift was 114 %.

The reference below (tools/b2_fix04/repro_b203_id02.independent_uid_drift) is NumPy over rows sorted by UID with a
set intersection; the tool (build/sol_drift.py) uses a dict per UID. The two share no code.
"""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import numpy as np
import pytest

from build.m1_app import run_m1_headless_verification
from build.sol_drift import capture_sol, sol_drift
from game.core.engine import SimulationCore
from game.core.layout import permute_rows
from game.core.persistence import load_simulation, save_simulation
from tools.b2_fix03.repro_b202_01 import build
from tools.b2_fix04.repro_b203_id02 import independent_uid_drift, make_fixture

ROOT = Path(__file__).resolve().parents[1]
M1 = ROOT / "data" / "m1_scenario.json"


@pytest.fixture(scope="module")
def dup_fixture():
    with tempfile.TemporaryDirectory() as d:
        yield make_fixture(Path(d) / "m1-duplicate-id-sol.json")


def _independent_after(path, weeks=100):
    core = SimulationCore.load_scenario(path, seed=42)
    st = core.state
    uid0, sol0 = st.pop_uid.copy(), st.pop_sol.copy()
    for _ in range(weeks):
        core.step_week()
    return independent_uid_drift(uid0, sol0, st.pop_uid, st.pop_sol)


def test_codex_counterexample_is_reported_per_uid_and_fails(dup_fixture):
    core = SimulationCore.load_scenario(dup_fixture, seed=42)
    assert core.state.pop_id[0] == core.state.pop_id[1] == 42, "the fixture really has a duplicate external id"
    res = run_m1_headless_verification(dup_fixture)
    ind, compared, new, retired = _independent_after(dup_fixture)
    assert res.max_sol_drift == pytest.approx(ind, rel=0, abs=1e-12)
    assert ind > 0.15 and not res.passed, "the existing 15 % limit now catches the drift"
    assert res.sol_compared == compared == 14 and res.new_pop_uids == () and res.retired_pop_uids == ()
    assert "SoL Compared Per Pop UID: 14 (new 0, retired 0)" in res.summary


def test_no_drift_before_any_week_with_duplicate_ids(dup_fixture):
    st = SimulationCore.load_scenario(dup_fixture, seed=42).state
    d = sol_drift(capture_sol(st), st)
    assert d.max_drift == 0.0 and d.compared == 14 and d.complete


def test_normal_m1_result_is_unchanged():
    """Unique external ids: the UID comparison gives exactly what the id comparison gave."""
    res = run_m1_headless_verification(M1)
    core = SimulationCore.load_scenario(M1, seed=42)
    by_id = {p.id: p.standard_of_living for p in core.pops}
    assert len(by_id) == 14, "M1 external ids are unique"
    for _ in range(100):
        core.step_week()
    old_way = max(abs(p.standard_of_living - by_id[p.id]) / by_id[p.id] for p in core.pops)
    assert res.max_sol_drift == old_way
    assert res.max_sol_drift == pytest.approx(_independent_after(M1)[0], rel=0, abs=1e-12)
    assert res.max_sol_drift <= 0.15 and res.bankrupt_count == 0 and res.deterministic_match
    assert res.sol_compared == 14 and res.retired_pop_uids == () and res.new_pop_uids == ()


def test_row_permutation_does_not_change_the_drift():
    core = SimulationCore.load_scenario(M1, seed=42)
    st = core.state
    initial = capture_sol(st)
    permuted_initial = copy.deepcopy(st)
    permute_rows(permuted_initial, "pop", np.random.default_rng(3).permutation(st.pop_uid.shape[0]))
    assert capture_sol(permuted_initial) == initial
    for _ in range(30):
        core.step_week()
    late = copy.deepcopy(st)
    permute_rows(late, "pop", np.random.default_rng(5).permutation(st.pop_uid.shape[0]))
    assert not np.array_equal(late.pop_uid, st.pop_uid)
    assert sol_drift(initial, late).by_uid == sol_drift(initial, st).by_uid


def test_reused_rows_and_new_cohorts_are_reported_not_compared():
    """1836 with a stage-8 row re-use and an append in the same week: the re-used row's old UID is retired, the
    new UIDs are listed, and neither is compared with another pop's initial SoL."""
    core, _info = build(n_reuse=1, n_append=1)
    st = core.state
    uid0, sol0 = st.pop_uid.copy(), st.pop_sol.copy()
    initial = capture_sol(st)
    core.step_week()
    d = sol_drift(initial, st)
    ind, compared, new, retired = independent_uid_drift(uid0, sol0, st.pop_uid, st.pop_sol)
    assert d.retired_uids and d.new_uids, "the fixture re-used a row and appended a cohort"
    assert list(d.new_uids) == new and list(d.retired_uids) == retired and d.compared == compared
    assert not d.complete
    assert not set(d.by_uid) & set(d.new_uids)
    assert d.max_drift == pytest.approx(ind, rel=0, abs=1e-12)


def test_drift_survives_save_and_load(tmp_path):
    a = SimulationCore.load_scenario(M1, seed=42)
    initial = capture_sol(a.state)
    for _ in range(10):
        a.step_week()
    b = load_simulation(save_simulation(a, tmp_path / "m1.sav"))
    assert capture_sol(b.state) == capture_sol(a.state)
    for _ in range(10):
        a.step_week()
        b.step_week()
    assert sol_drift(initial, b.state).by_uid == sol_drift(initial, a.state).by_uid


def test_duplicate_uids_are_refused():
    st = copy.deepcopy(SimulationCore.load_scenario(M1, seed=42).state)
    st.pop_uid[1] = st.pop_uid[0]
    with pytest.raises(ValueError, match="pop_uid is not unique"):
        capture_sol(st)
