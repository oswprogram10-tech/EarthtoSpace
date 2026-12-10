"""B2-FIX-02 Phase 1: cohort attributes follow the people (Codex B2-AUDIT-01 K1 / K2 / K3).

K1  merging people into an existing pop model 2 cohort (births into a child cohort, migration, hiring)
    gives the head-count-weighted literacy / radical / loyalist ratios; the sums N x attribute are kept.
K2  an empty row re-keyed for a new cohort carries nothing of the old cohort: it is the same cohort an
    append would have made (only the row index differs), with a new permanent UID.
K3  pop model 2 migrants keep their own radical ratio (no fixed 0.05); the legacy model is unchanged.

The attribute arrays are float32: N x attribute sums are compared with a relative tolerance of 1e-6
(storage rounding), never forced equal.
"""

from __future__ import annotations

import copy
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest

from game.core.constants import MAX_POP_GROUPS_PER_REGION, PROF_LABORER, PROF_OFFICER_SOLDIER, PROF_UNEMPLOYED
from game.core.engine import SimulationCore
from game.core.state import SimState
from game.population import movement_ledger as M
from game.population.lifecycle import (
    _append_pop_cohort,
    _merge_or_create_pop_v2,
    _stage8_apply_generations_and_migration_serial,
)
from game.population.qualifications import stage8_qualifications_and_hiring

ROOT = Path(__file__).resolve().parents[1]
ATTRS = ("pop_literacy", "pop_radical_ratio", "pop_loyalist_ratio")
POP_ARRAYS = [f.name for f in fields(SimState) if f.name.startswith("pop_") and isinstance(getattr(SimState(), f.name), np.ndarray)]


def _mass(st, rows=None):
    n = st.pop_size.astype(np.float64)
    m = slice(None) if rows is None else rows
    return {a: float((n[m] * getattr(st, a)[m].astype(np.float64)).sum()) for a in ATTRS}


def _close(a, b):
    for k in a:
        assert b[k] == pytest.approx(a[k], rel=1e-6, abs=1e-6), k


@pytest.fixture()
def st1836():
    return SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=1).state


def _maps(st):
    index_map, counts = {}, {}
    for p, key in enumerate(zip(st.pop_region_id.tolist(), st.pop_profession.tolist(), st.pop_culture.tolist(),
                                st.pop_religion.tolist(), st.pop_generation.tolist())):
        counts[key[0]] = counts.get(key[0], 0) + 1
        index_map.setdefault(key, p)
    return index_map, counts


def test_k1_merge_into_an_existing_cohort_weights_the_attributes(st1836):
    st = st1836
    r = 3
    t = _append_pop_cohort(st, r, PROF_LABORER, 41, 0, 0, 100, 10.0, 400.0, 10.0, 0.8, 0.7, 0.6)
    before = _mass(st)
    got = _merge_or_create_pop_v2(
        st, *_maps(st), region_id=r, profession=PROF_LABORER, culture=41, religion=0, generation=0, add_size=100,
        add_cash=400.0, ref_wealth=10.0, ref_sol=10.0, ref_lit=0.2, ref_rad=0.1, ref_loy=0.2)
    assert got == t and int(st.pop_size[t]) == 200 and float(st.pop_cash[t]) == 800.0
    assert [round(float(getattr(st, a)[t]), 6) for a in ATTRS] == [0.5, 0.4, 0.4]
    after = _mass(st)
    for a in ATTRS:  # the 100 newcomers brought 100 x attribute with them
        assert after[a] - before[a] == pytest.approx(100 * {"pop_literacy": 0.2, "pop_radical_ratio": 0.1,
                                                             "pop_loyalist_ratio": 0.2}[a], rel=1e-5)


def _hire_setup(st, src_attrs, tgt_attrs=None, tgt_size=100, slots=100, src_size=100):
    """Region 2: one unemployed cohort (culture 61) and, optionally, an existing soldier cohort of the same key."""
    r = 2
    st.pop_size[(st.pop_region_id == r) & (st.pop_profession == PROF_OFFICER_SOLDIER)] = 0
    s = _append_pop_cohort(st, r, PROF_UNEMPLOYED, 61, 0, 0, src_size, 10.0, 1000.0, 10.0, *src_attrs)
    t = None
    if tgt_attrs is not None:
        t = _append_pop_cohort(st, r, PROF_OFFICER_SOLDIER, 61, 0, 0, tgt_size, 10.0, 500.0, 10.0, *tgt_attrs)
    # nobody holds a soldier job in the region; the existing soldier cohort (idle) takes its own jobs first,
    # so `slots` vacancies are left for the unemployed cohort
    st.bldg_employed_by_prof[st.bldg_region_id == r, PROF_OFFICER_SOLDIER] = 0
    b = int(np.flatnonzero((st.bldg_region_id == r) & (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0))[0])
    st.bldg_throttle[b] = 1.0
    st.bldg_job_slots[b, PROF_OFFICER_SOLDIER] = slots + (tgt_size if tgt_attrs is not None else 0)
    return r, s, t


def test_k1_real_hire_into_an_existing_cohort(st1836):
    st = st1836
    _r, s, t = _hire_setup(st, (0.2, 0.1, 0.2), (0.8, 0.7, 0.6))
    before, cash0 = _mass(st), float(st.pop_cash.sum())
    M.begin(st, 0)
    stage8_qualifications_and_hiring(st)
    assert M.check(st) == []
    assert int(st.pop_size[t]) == 200 and int(st.pop_size[s]) == 0
    assert [round(float(getattr(st, a)[t]), 6) for a in ATTRS] == [0.5, 0.4, 0.4]
    _close(before, _mass(st))
    assert float(st.pop_cash.sum()) == pytest.approx(cash0, rel=1e-12)


def test_k1_partial_hire_keeps_the_source_and_moves_only_the_hired_mass(st1836):
    st = st1836
    _r, s, t = _hire_setup(st, (0.2, 0.1, 0.2), (0.8, 0.7, 0.6), slots=50)
    before = _mass(st)
    src_attrs = [float(getattr(st, a)[s]) for a in ATTRS]
    M.begin(st, 0)
    stage8_qualifications_and_hiring(st)
    assert int(st.pop_size[t]) == 150 and int(st.pop_size[s]) == 50
    assert [float(getattr(st, a)[s]) for a in ATTRS] == src_attrs, "leaving people do not change who stays"
    want = [(100 * x + 50 * y) / 150 for x, y in ((0.8, 0.2), (0.7, 0.1), (0.6, 0.2))]
    assert [float(getattr(st, a)[t]) for a in ATTRS] == pytest.approx(want, rel=1e-6)
    _close(before, _mass(st))


def test_k1_hire_into_a_new_cohort_copies_the_source(st1836):
    st = st1836
    _r, s, _t = _hire_setup(st, (0.4, 0.1, 0.2))
    n0 = int(st.pop_id.shape[0])
    before = _mass(st)
    M.begin(st, 0)
    stage8_qualifications_and_hiring(st)
    new = n0 + np.flatnonzero(st.pop_profession[n0:] == PROF_OFFICER_SOLDIER)
    assert new.size == 1 and int(st.pop_size[new[0]]) == 100
    assert [round(float(getattr(st, a)[new[0]]), 6) for a in ATTRS] == [0.4, 0.1, 0.2]
    _close(before, _mass(st))


def _fill(st, r, keep_free: int, size: int = 10):
    """Fill region r up to 48 - keep_free rows. size=0 rows keep a little cash, so they are not reusable
    (used in colonies, where extra people would use up the habitation room migration needs)."""
    c = 300
    while int((st.pop_region_id == r).sum()) < MAX_POP_GROUPS_PER_REGION - keep_free:
        _append_pop_cohort(st, r, PROF_LABORER, c, 0, 0, size, 10.0, 5.0, 10.0, 0.5, 0.3, 0.3)
        c += 1


def _dirty_empty_row(st, r):
    """The region's 48th row: an empty, unreferenced cohort whose every other state is non-zero."""
    j = _append_pop_cohort(st, r, PROF_LABORER, 999, 3, 1, 0, 77.0, 0.0, 3.0, 0.7, 0.9, 0.8,
                           residency_years=12.0, anchor_uid=123, anchor_kind=1)
    st.pop_weekly_deaths[j] = 4
    st.pop_weekly_births[j] = 5
    st.pop_basket_target_cost[j] = 9.0
    st.pop_basket_spent[j] = 8.0
    st.pop_basket_fulfillment[j] = 0.3
    st.pop_order_good_qty[j] = 2.5
    st.pop_alloc_good_qty[j] = 1.5
    return j


def _row(st, j):
    return {n: np.asarray(getattr(st, n)[j]).copy() for n in POP_ARRAYS if n not in ("pop_id", "pop_uid")}


def test_k2_hiring_reuses_an_empty_row_as_a_clean_new_cohort(st1836):
    base = st1836
    r, s, _t = _hire_setup(base, (0.4, 0.1, 0.2), slots=20)
    a = copy.deepcopy(base)  # append path: one row free
    _fill(a, r, keep_free=1)
    b = copy.deepcopy(base)  # reuse path: the last row is a dirty empty cohort
    _fill(b, r, keep_free=1)
    j = _dirty_empty_row(b, r)
    old_uid = int(b.pop_uid[j])
    before = _mass(b)
    for st in (a, b):
        M.begin(st, 0)
        stage8_qualifications_and_hiring(st)
        assert M.check(st) == []
    new_a = int(np.flatnonzero((a.pop_region_id == r) & (a.pop_profession == PROF_OFFICER_SOLDIER) & (a.pop_culture == 61))[0])
    assert int(b.pop_culture[j]) == 61 and int(b.pop_size[j]) == 20
    assert int(b.pop_uid[j]) > old_uid and int(b.pop_uid[j]) not in np.delete(b.pop_uid, j)
    ra, rb = _row(a, new_a), _row(b, j)
    for name in ra:
        np.testing.assert_array_equal(ra[name], rb[name], err_msg=name)
    assert [round(float(getattr(b, x)[j]), 6) for x in ATTRS] == [0.4, 0.1, 0.2]
    _close(before, _mass(b))  # the empty row carried no people, so no attribute mass appears or vanishes


def test_k2_lifecycle_reuse_is_the_same_clean_cohort(st1836):
    st = st1836
    r = 4
    _fill(st, r, keep_free=1)
    j = _dirty_empty_row(st, r)
    ref = copy.deepcopy(st)
    ref.pop_size[j] = 1  # not reusable in the reference: the new cohort must be appended there
    kw = dict(region_id=r, profession=PROF_LABORER, culture=555, religion=0, generation=0, add_size=30,
              add_cash=60.0, ref_wealth=4.0, ref_sol=6.0, ref_lit=0.35, ref_rad=0.15, ref_loy=0.25)
    assert _merge_or_create_pop_v2(st, *_maps(st), **kw) == j
    ref.pop_region_id[j] = 10_000  # free one slot in the reference region (row j no longer counts)
    k = _merge_or_create_pop_v2(ref, *_maps(ref), **kw)
    assert k == ref.pop_id.shape[0] - 1
    ra, rb = _row(ref, k), _row(st, j)
    ra["pop_region_id"] = rb["pop_region_id"]
    for name in ra:
        np.testing.assert_array_equal(ra[name], rb[name], err_msg=name)


def _migration_state():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=42)
    st = core.state
    st.pop_model_version = 2
    for _ in range(3):
        core.step_week()
    st.current_week = 4
    st.pop_weekly_births[:] = 0
    return st


def _migrations(led):
    a = led.arrays()
    m = a["kind"] == M.MIGRATION
    return list(zip(a["src"][m].tolist(), a["dst"][m].tolist(), a["n"][m].tolist()))


def test_k3_migrants_keep_their_radical_ratio_new_and_existing_targets():
    probe = _migration_state()
    led = M.begin(probe, 4)
    _stage8_apply_generations_and_migration_serial(probe)
    (s, d, n), *_ = _migrations(led)
    # existing destination: weighted mean, mass kept
    st = _migration_state()
    st.pop_radical_ratio[s] = 0.6
    st.pop_radical_ratio[d] = 0.2
    before = _mass(st)
    M.begin(st, 4)
    _stage8_apply_generations_and_migration_serial(st)
    _close(before, _mass(st))
    # new destination: a culture nobody in the colony has
    st = _migration_state()
    st.pop_radical_ratio[s] = 0.6
    st.pop_culture[s] = 77
    n0 = int(st.pop_id.shape[0])
    before = _mass(st)
    led = M.begin(st, 4)
    _stage8_apply_generations_and_migration_serial(st)
    new = [dd for ss, dd, _n in _migrations(led) if ss == s and dd >= n0]
    assert new and all(float(st.pop_radical_ratio[x]) == pytest.approx(0.6) for x in new)
    _close(before, _mass(st))


def test_k3_reused_and_held_destinations():
    probe = _migration_state()
    led = M.begin(probe, 4)
    _stage8_apply_generations_and_migration_serial(probe)
    (s, d, _n), *_ = _migrations(led)
    r = int(probe.pop_region_id[d])
    # reused destination: the colony is full except one dirty empty row
    st = _migration_state()
    st.pop_radical_ratio[s] = 0.6
    st.pop_culture[s] = 77
    _fill(st, r, keep_free=1, size=0)
    j = _dirty_empty_row(st, r)
    st.pop_weekly_births[j] = 0  # this pass reads births (stage 8 just set them); an empty row has none
    before = _mass(st)
    led = M.begin(st, 4)
    _stage8_apply_generations_and_migration_serial(st)
    assert any(dd == j for ss, dd, _n in _migrations(led) if ss == s)
    assert float(st.pop_radical_ratio[j]) == pytest.approx(0.6) and float(st.pop_loyalist_ratio[j]) == pytest.approx(
        float(st.pop_loyalist_ratio[s]))
    _close(before, _mass(st))
    # held: the colony is full and nothing is reusable -> nobody moves, nothing changes
    st = _migration_state()
    st.pop_radical_ratio[s] = 0.6
    st.pop_culture[s] = 77
    _fill(st, r, keep_free=0, size=0)
    snap = {a: getattr(st, a).copy() for a in ATTRS + ("pop_size", "pop_cash")}
    led = M.begin(st, 4)
    _stage8_apply_generations_and_migration_serial(st)
    held = led.arrays()
    assert ((held["kind"] == M.HOLD) & (held["src"] == s)).any()
    in_r = np.flatnonzero(st.pop_region_id[: snap["pop_size"].shape[0]] == r)
    for a, v in snap.items():
        np.testing.assert_array_equal(getattr(st, a)[in_r], v[in_r], err_msg=a)
    # the source may still send people to other colonies; it lost exactly what the ledger moved elsewhere
    moved = sum(n for ss, dd, n in _migrations(led) if ss == s)
    assert all(int(st.pop_region_id[dd]) != r for ss, dd, _n in _migrations(led) if ss == s)
    assert int(st.pop_size[s]) == int(snap["pop_size"][s]) - moved


def test_k3_legacy_migration_keeps_the_settler_value():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=42)
    st = core.state
    for _ in range(3):
        core.step_week()
    st.current_week = 4
    st.pop_weekly_births[:] = 0
    s0 = 1
    st.pop_radical_ratio[s0] = 0.6
    n0 = int(st.pop_id.shape[0])
    st.pop_culture[s0] = 77  # force a new cohort so its starting value is visible
    led = M.begin(st, 4)
    _stage8_apply_generations_and_migration_serial(st)
    new = [d for s, d, _n in _migrations(led) if s == s0 and d >= n0]
    assert new and all(float(st.pop_radical_ratio[x]) == pytest.approx(0.05) for x in new)


def test_births_are_a_source_not_a_move():
    """Space births add people with their parents' attributes: the child cohort's mass grows by
    births x parent attribute and the parent is unchanged (a birth is not a movement)."""
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=3)
    st = core.state
    st.pop_model_version = 2
    st.current_week = 1  # no migration week
    airless = np.flatnonzero(st.region_has_atmosphere == 0)
    p = int(next(q for q in range(st.pop_id.shape[0]) if st.pop_region_id[q] in airless and st.pop_size[q] > 0))
    r = int(st.pop_region_id[p])
    st.pop_literacy[p], st.pop_radical_ratio[p], st.pop_loyalist_ratio[p] = 0.8, 0.7, 0.6
    child = _append_pop_cohort(st, r, int(st.pop_profession[p]), int(st.pop_culture[p]), int(st.pop_religion[p]),
                               min(2, int(st.pop_generation[p]) + 1), 100, 10.0, 0.0, 10.0, 0.2, 0.1, 0.2)
    st.pop_weekly_births[:] = 0
    st.pop_weekly_births[p] = 100
    parent = [float(getattr(st, a)[p]) for a in ATTRS] + [int(st.pop_size[p])]
    before = _mass(st)
    led = M.begin(st, 1)
    _stage8_apply_generations_and_migration_serial(st)
    assert M.check(st) == []
    assert int(st.pop_size[child]) == 200
    assert [round(float(getattr(st, a)[child]), 6) for a in ATTRS] == [0.5, 0.4, 0.4]
    assert [float(getattr(st, a)[p]) for a in ATTRS] + [int(st.pop_size[p])] == parent
    after = _mass(st)
    for a, v in zip(ATTRS, (0.8, 0.7, 0.6)):
        assert after[a] - before[a] == pytest.approx(100 * v, rel=1e-5)
    assert led.totals().get("BIRTH") == 100
