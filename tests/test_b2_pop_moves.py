"""B2 movement ledger and the 48-cohort edges (design 8.3.31, 8.3.38).

Every real head-count change is one ledger row (birth, death, hire, migration, region split); the
ledger rebuilds each cohort's size exactly. Pop model 2 never merges people into a cohort of another
profession, culture, religion or generation: at the 48-row cap it re-keys an unreferenced empty row,
and if there is none the movement is held (people and cash stay at the source).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.constants import (
    MAX_POP_GROUPS_PER_REGION,
    OWNER_POP,
    PROF_OFFICER_SOLDIER,
    PROF_UNEMPLOYED,
    encode_owner_entity_id,
)
from game.core.engine import SimulationCore
from game.population import movement_ledger as M
from game.population.lifecycle import (
    _append_pop_cohort,
    _merge_or_create_pop_v2,
    _stage8_apply_generations_and_migration_serial,
)
from game.population.qualifications import stage8_qualifications_and_hiring

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name,ai", [("m1_scenario.json", False), ("scenario_1957.json", True),
                                     ("scenario_2035.json", True), ("scenario_2035.json", False),
                                     ("scenario_1836.json", True)])
def test_ledger_rebuilds_every_cohort_every_week(name, ai):
    core = SimulationCore.load_scenario(str(ROOT / "data" / name), seed=42)
    st = core.state
    seen: dict[str, int] = {}
    for _ in range(30):
        if ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(st.country_id)))))
        core.step_week()
        assert M.check(st) == []
        led = M.current(st)
        for k, v in led.totals().items():
            seen[k] = seen.get(k, 0) + v
        # a movement is never recorded twice: no (kind, src, dst) pair repeats except hires per building
        a = led.arrays()
        for kind in (M.BIRTH, M.DEATH):
            m = a["kind"] == kind
            pairs = list(zip(a["src"][m].tolist(), a["dst"][m].tolist()))
            assert len(pairs) == len(set(pairs)), kind
    assert seen.get("BIRTH", 0) > 0 and seen.get("DEATH", 0) > 0
    if name == "scenario_2035.json":
        assert seen.get("MIGRATION", 0) > 0


def _fill_region(st, r: int, culture0: int = 100, cash: float = 5.0) -> list[int]:
    """Append non-empty cohorts of new cultures until region r has 48 rows; returns the new rows."""
    rows = []
    c = culture0
    while int((st.pop_region_id == r).sum()) < MAX_POP_GROUPS_PER_REGION:
        rows.append(_append_pop_cohort(st, r, 2, c, 0, 0, 10, 10.0, cash, 10.0, 0.5, 0.0, 0.0))
        c += 1
    return rows


def _maps(st):
    index_map, counts = {}, {}
    for p, key in enumerate(zip(st.pop_region_id.tolist(), st.pop_profession.tolist(), st.pop_culture.tolist(),
                                st.pop_religion.tolist(), st.pop_generation.tolist())):
        counts[key[0]] = counts.get(key[0], 0) + 1
        index_map.setdefault(key, p)
    return index_map, counts


def _kw(r, culture, size=7, cash=3.5):
    return dict(region_id=r, profession=2, culture=culture, religion=0, generation=0, add_size=size, add_cash=cash,
                ref_wealth=10.0, ref_sol=10.0, ref_lit=0.5, ref_rad=0.0, ref_loy=0.0)


@pytest.fixture()
def st1836():
    return SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=1).state


def test_v2_full_region_holds_then_recycles_an_empty_row(st1836):
    st = st1836
    r = 0
    extra = _fill_region(st, r)
    before = (st.pop_size.copy(), st.pop_cash.copy())
    assert _merge_or_create_pop_v2(st, *_maps(st), **_kw(r, culture=999)) == -1
    np.testing.assert_array_equal(st.pop_size, before[0])
    np.testing.assert_array_equal(st.pop_cash, before[1])
    # an empty row nothing refers to takes the new key; no other row changes
    j = extra[3]
    st.pop_size[j] = 0
    st.pop_cash[j] = 0.0
    got = _merge_or_create_pop_v2(st, *_maps(st), **_kw(r, culture=999))
    assert got == j
    assert (int(st.pop_culture[j]), int(st.pop_size[j]), float(st.pop_cash[j])) == (999, 7, 3.5)
    assert int((st.pop_region_id == r).sum()) == MAX_POP_GROUPS_PER_REGION


def test_v2_never_recycles_a_row_that_owns_a_building(st1836):
    st = st1836
    r = 0
    extra = _fill_region(st, r)
    j = extra[0]
    st.pop_size[j] = 0
    st.pop_cash[j] = 0.0
    b = int(np.flatnonzero(st.bldg_region_id == r)[0])
    st.bldg_owner_entity_id[b] = encode_owner_entity_id(OWNER_POP, j)
    assert _merge_or_create_pop_v2(st, *_maps(st), **_kw(r, culture=999)) == -1


def test_v2_merges_only_into_the_same_key_even_with_many_cultures(st1836):
    st = st1836
    r = 1
    for c in range(1, 8):  # more than three culture/religion combinations in one region
        tgt = _merge_or_create_pop_v2(st, *_maps(st), **_kw(r, culture=c))
        assert int(st.pop_culture[tgt]) == c and int(st.pop_profession[tgt]) == 2
        again = _merge_or_create_pop_v2(st, *_maps(st), **_kw(r, culture=c))
        assert again == tgt and int(st.pop_size[tgt]) == 14


def _hiring_setup(st, n_cultures: int = 5):
    """Region r with no soldiers, n_cultures unemployed cohorts of 100 and 300 open soldier jobs."""
    r = 2
    st.pop_size[(st.pop_region_id == r) & (st.pop_profession == PROF_OFFICER_SOLDIER)] = 0
    src = [_append_pop_cohort(st, r, PROF_UNEMPLOYED, c, 0, 0, 100, 10.0, 1000.0, 10.0, 0.5, 0.0, 0.0)
           for c in range(1, n_cultures + 1)]
    b = int(np.flatnonzero((st.bldg_region_id == r) & (st.bldg_level > 0) & (st.bldg_is_bankrupt == 0))[0])
    st.bldg_throttle[b] = 1.0
    st.bldg_job_slots[b, PROF_OFFICER_SOLDIER] = st.bldg_employed_by_prof[b, PROF_OFFICER_SOLDIER] + 300
    return r, src


def _by_culture(st, r):
    m = st.pop_region_id == r
    return {int(c): int(st.pop_size[m & (st.pop_culture == c)].sum()) for c in np.unique(st.pop_culture[m])}


def test_v2_hiring_keeps_culture_and_moves_cash(st1836):
    st = st1836
    r, src = _hiring_setup(st)
    cult0, cash0 = _by_culture(st, r), float(st.pop_cash.sum())
    led = M.begin(st, 0)
    stage8_qualifications_and_hiring(st)
    assert M.check(st) == []
    assert _by_culture(st, r) == cult0, "hiring moves people between professions, never between cultures"
    assert float(st.pop_cash.sum()) == pytest.approx(cash0, rel=1e-12)
    a = led.arrays()
    hires = a["kind"] == M.HIRE
    assert a["n"][hires].sum() == 300
    for s, d, n, cm in zip(a["src"][hires], a["dst"][hires], a["n"][hires], a["cash"][hires]):
        assert st.pop_culture[s] == st.pop_culture[d] and st.pop_profession[d] == PROF_OFFICER_SOLDIER
        assert cm == pytest.approx(1000.0 * n / 100.0)
    assert not a["merged_incompatible"].any()
    assert [int(st.pop_size[p]) for p in src] == [0, 0, 0, 100, 100]


def test_v2_hiring_waits_when_no_matching_cohort_can_exist(st1836):
    st = st1836
    r, src = _hiring_setup(st)
    _fill_region(st, r)
    led = M.begin(st, 0)
    sizes, cash = st.pop_size.copy(), st.pop_cash.copy()
    stage8_qualifications_and_hiring(st)
    assert M.check(st) == []
    assert (led.arrays()["kind"] == M.HIRE).sum() == 0
    np.testing.assert_array_equal(st.pop_size[src], sizes[src])
    np.testing.assert_array_equal(st.pop_cash[src], cash[src])


def test_legacy_hiring_merges_cultures_and_the_ledger_says_so(st1836):
    st = st1836
    st.pop_model_version = 1
    r, _src = _hiring_setup(st)
    led = M.begin(st, 0)
    stage8_qualifications_and_hiring(st)
    assert M.check(st) == []
    a = led.arrays()
    hires = a["kind"] == M.HIRE
    assert a["n"][hires].sum() == 300
    # all three go into the region's first soldier cohort (culture 0, emptied by the setup)
    assert a["merged_incompatible"][hires].sum() == 3
    assert len(set(a["dst"][hires].tolist())) == 1


def test_v2_space_births_stay_with_parents_when_no_child_cohort_fits():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=3)
    st = core.state
    st.pop_model_version = 2
    st.current_week = 1  # no migration week
    airless = np.flatnonzero(st.region_has_atmosphere == 0)
    p = int(next(q for q in range(st.pop_id.shape[0]) if st.pop_region_id[q] in airless and st.pop_size[q] > 0))
    r = int(st.pop_region_id[p])
    _fill_region(st, r)
    st.pop_weekly_births[:] = 0
    st.pop_weekly_births[p] = 7
    size0 = int(st.pop_size[p])
    led = M.begin(st, 1)
    _stage8_apply_generations_and_migration_serial(st)
    assert int(st.pop_size[p]) == size0 + 7
    a = led.arrays()
    assert list(zip(a["kind"].tolist(), a["src"].tolist(), a["dst"].tolist(), a["n"].tolist())) == [
        (M.BIRTH, -1, p, 7), (M.HOLD, p, -1, 7)]
    assert M.check(st) == []


def test_v2_migration_is_held_when_the_colony_is_full():
    def fresh():
        core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=42)
        core.state.pop_model_version = 2
        return core

    core = fresh()
    first = None
    for w in range(40):
        core.step_week()
        a = M.current(core.state).arrays()
        mig = a["kind"] == M.MIGRATION
        if mig.any():
            first = (w, sorted({int(core.state.pop_region_id[d]) for d in a["dst"][mig]}))
            break
    assert first is not None, "2035 AI-off has a migration within 40 weeks"
    week, dst_regions = first
    core = fresh()
    for _ in range(week):
        core.step_week()
    st = core.state
    for r in dst_regions:
        # no cohort there may share the migrants' key and no empty row may be re-keyed: only then is a
        # movement into a full region impossible without merging into another culture
        m = st.pop_region_id == r
        st.pop_culture[m] = 500
        st.pop_cash[m & (st.pop_size == 0)] = 0.01
        _fill_region(st, r)
    n_before = int(st.pop_id.shape[0])
    core.step_week()
    a = M.current(st).arrays()
    assert M.check(st) == []
    holds = a["kind"] == M.HOLD
    assert holds.any()
    mig = a["kind"] == M.MIGRATION
    assert not (mig & np.isin(st.pop_region_id[np.maximum(a["dst"], 0)], dst_regions)).any()
    # a held source moved nobody: it has no migration row this week, and the full regions got no new row
    for s in a["src"][holds].tolist():
        assert not (mig & (a["src"] == s)).any()
    new_rows = np.arange(n_before, int(st.pop_id.shape[0]))
    assert not np.isin(st.pop_region_id[new_rows], dst_regions).any()
