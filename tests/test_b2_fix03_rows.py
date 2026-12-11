"""B2-FIX-03 B202-04: row identity under permutation.

pop_id / bldg_id (the scenario's external ids, see game.core.layout) stayed in place when rows were permuted, so
they ended up on other entities, and the old test compared a product permutation with the same product function.
Here rows are permuted by tools/b2_fix03/indep_model.indep_permute (written apart from layout.permute_rows) and
states are compared in UID form (uid_form: rows sorted by UID, references as UIDs): every per-row array, the
external ids, building owners, cargo buyers / sellers, the construction queue, the building key tables, the
week's ledgers and the stage-7 building payout cache.
"""

from __future__ import annotations

import copy
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.engine import SimulationCore
from game.core.layout import canonicalize, permute_rows
from game.core.persistence import load_simulation, save_simulation, validate_loaded_state
from game.core.state import SimState
from tools.b2_fix03.indep_model import _step, _with_references, form_diff, indep_permute, ledger_form, uid_form

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")


# --- B202-04: permutation --------------------------------------------------------------------------------
def test_independent_permutation_equals_the_product_one():
    core = _with_references(SimulationCore.load_scenario(S1836, seed=42))
    st = core.state
    base_form, base_led = uid_form(st), ledger_form(st)
    ids_before = (dict(zip(st.pop_uid.tolist(), st.pop_id.tolist())), dict(zip(st.bldg_uid.tolist(), st.bldg_id.tolist())))
    rng = np.random.default_rng(17)
    orders = {g: rng.permutation(int(getattr(st, f"{g}_uid").shape[0])) for g in ("pop", "bldg")}
    a, b = copy.deepcopy(st), copy.deepcopy(st)
    for g in ("pop", "bldg"):
        permute_rows(a, g, orders[g])  # product
        indep_permute(b, g, orders[g])  # model
    # same physical layout, field for field
    for f in fields(SimState):
        va, vb = getattr(a, f.name), getattr(b, f.name)
        if isinstance(va, np.ndarray):
            assert va.dtype == vb.dtype and np.array_equal(va, vb), f.name
        else:
            assert va == vb, f.name
    # nothing of any entity changed: the UID form of the whole state and of the ledgers is the original one
    assert form_diff(base_form, uid_form(a)) == []
    assert ledger_form(a) == base_led
    assert (dict(zip(a.pop_uid.tolist(), a.pop_id.tolist())), dict(zip(a.bldg_uid.tolist(), a.bldg_id.tolist()))) == ids_before
    assert validate_loaded_state(a) == []
    # and back to the canonical layout
    assert canonicalize(a)
    assert form_diff(base_form, uid_form(a)) == [] and ledger_form(a) == base_led


def test_independently_permuted_world_saves_and_runs_like_the_original(tmp_path):
    base = _with_references(SimulationCore.load_scenario(S1836, seed=42))
    st = copy.deepcopy(base.state)
    rng = np.random.default_rng(5)
    for g in ("pop", "bldg"):
        indep_permute(st, g, rng.permutation(int(getattr(st, f"{g}_uid").shape[0])))
    other = SimulationCore(st)
    loaded = load_simulation(save_simulation(other, tmp_path / "perm.sav"))
    assert form_diff(uid_form(base.state), uid_form(other.state)) == []
    assert form_diff(uid_form(base.state), uid_form(loaded.state)) == []
    for w in range(52):
        ca, cb, cc = _step(base), _step(other), _step(loaded)
        assert ca == cb == cc, w
        if w % 13 == 12:
            fa = uid_form(base.state)
            assert form_diff(fa, uid_form(other.state)) == [] and form_diff(fa, uid_form(loaded.state)) == []
            assert ledger_form(base.state) == ledger_form(other.state)


@pytest.mark.slow
def test_independently_permuted_world_400_weeks():
    base = SimulationCore.load_scenario(S1836, seed=42)
    st = copy.deepcopy(base.state)
    rng = np.random.default_rng(23)
    for g in ("pop", "bldg"):
        indep_permute(st, g, rng.permutation(int(getattr(st, f"{g}_uid").shape[0])))
    other = SimulationCore(st)
    for w in range(400):
        assert _step(base) == _step(other), w
        if w % 50 == 49:
            assert form_diff(uid_form(base.state), uid_form(other.state)) == [], w
    assert base.state.compute_state_hash() == other.state.compute_state_hash()
