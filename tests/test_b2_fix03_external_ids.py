"""B2-FIX-03 follow-up: the external ids (pop_id / bldg_id) are metadata, not identities.

Cohorts made during play get a pop_id by the legacy rules (append: the row count at that moment; region split:
max + 1) and a re-used row keeps the old pop_id, so pop_id values collide (2035: from week 2). These tests pin
down that such collisions cannot reach the simulation:

- the permanent UIDs stay unique (the identity of every pop and building);
- with EVERY pop_id and bldg_id set to the same value, the official and semantic hashes, the AI commands,
  the building owners (as owner UIDs), the income and movement ledger checks and a save / load round trip are
  exactly those of the untouched world, week by week (so no code reads the values: determinism and the
  official hashes do not depend on them);
- a pre-UID save whose ids collide gets unique UIDs (row + 1 fallback);
- the only code that reads the values is on a reviewed list (scenario load, display labels, save fields,
  numbering of new entities, row moves); a new reader fails test_no_new_code_reads_external_id_values.

The follow-up task (unique numbering for new entities) is in docs/b2_audit/fix03/EXTERNAL_ID_FOLLOWUP.md.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.core.engine import SimulationCore
from game.core.persistence import _add_uids, load_simulation, save_simulation
from game.core.semantic_hash import compute_semantic_hash, owner_uid_pairs
from game.core.uids import uid_errors
from game.population import income_ledger as IL
from game.population import movement_ledger as M
from tools.b2_fix03.repro_b202_01 import build

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _week(core, ai: bool):
    st = core.state
    cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(int(st.country_id.shape[0])))) if ai else []
    core.enqueue_commands(cmds)
    core.step_week()
    return [c.to_log_key() for c in cmds]


def _trace(core, weeks: int, ai: bool, ledgers: bool = False):
    st = core.state
    out = []
    for _ in range(weeks):
        keys = _week(core, ai)
        errs = (IL.check(st) + M.check(st)) if ledgers else []
        out.append((st.compute_state_hash(), compute_semantic_hash(st), keys, owner_uid_pairs(st).tobytes(),
                    st.pop_uid.tobytes(), st.bldg_uid.tobytes(), tuple(errs)))
    return out


def _collide(st):
    st.pop_id[:] = 1
    st.bldg_id[:] = 1


def test_runtime_pop_ids_collide_but_uids_stay_unique():
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=42)
    st = core.state
    assert np.unique(st.pop_id).size == st.pop_id.size, "scenario ids are unique at load"
    for _ in range(30):
        _week(core, True)
    _vals, counts = np.unique(st.pop_id, return_counts=True)
    assert (counts > 1).any(), "2035 makes cohorts whose pop_id collides (the documented behaviour)"
    assert np.unique(st.pop_uid).size == st.pop_uid.size and np.unique(st.bldg_uid).size == st.bldg_uid.size
    assert uid_errors(st) == []


@pytest.mark.parametrize("scenario,seed,ai", [("scenario_2035", 42, True), ("scenario_2035", 777, False),
                                              ("scenario_1957", 1000, True)])
def test_external_ids_do_not_reach_the_simulation(scenario, seed, ai):
    a = SimulationCore.load_scenario(str(DATA / f"{scenario}.json"), seed=seed)
    b = SimulationCore.load_scenario(str(DATA / f"{scenario}.json"), seed=seed)
    _collide(b.state)
    assert _trace(a, 40, ai) == _trace(b, 40, ai)


def test_colliding_ids_with_stage8_append_and_reuse_keep_uids_owners_and_ledgers():
    """1836 (pop model 2) with forced stage-8 row re-use and append in the same tick, every id collided."""
    a, _ = build(n_reuse=2, n_append=2)
    b, _ = build(n_reuse=2, n_append=2)
    _collide(b.state)
    ta, tb = _trace(a, 6, True, ledgers=True), _trace(b, 6, True, ledgers=True)
    assert ta == tb
    assert all(not w[-1] for w in tb), "income and movement ledger checks stay clean"
    assert b.state.pop_id.shape[0] > 2238, "rows were appended"


def test_colliding_ids_survive_save_and_load(tmp_path):
    a, _ = build(n_reuse=1, n_append=1)
    _collide(a.state)
    _trace(a, 2, True)
    p = save_simulation(a, tmp_path / "ids.sav")
    b = load_simulation(p)
    for name in ("pop_uid", "bldg_uid", "pop_id", "bldg_id", "bldg_owner_entity_id"):
        np.testing.assert_array_equal(getattr(a.state, name), getattr(b.state, name))
    assert b.state.compute_state_hash() == a.state.compute_state_hash()
    assert _trace(a, 4, True, ledgers=True) == _trace(b, 4, True, ledgers=True)


def test_pre_uid_save_with_colliding_ids_gets_unique_uids():
    core = SimulationCore.load_scenario(str(DATA / "scenario_2035.json"), seed=42)
    st = core.state
    for _ in range(30):
        _week(core, True)
    assert np.unique(st.pop_id).size < st.pop_id.size
    _add_uids(st, {"country_uid": True})  # a save written before UIDs existed: pop / building UIDs derived
    assert np.unique(st.pop_uid).size == st.pop_uid.size and np.unique(st.bldg_uid).size == st.bldg_uid.size
    assert uid_errors(st) == []


# code that reads pop_id / bldg_id values (not only their length), each reviewed in EXTERNAL_ID_FOLLOWUP.md
REVIEWED_READERS = {
    "game/core/loader.py": "scenario load: owner {pop_id} -> row (scenario ids checked unique); writes the ids",
    "game/core/owners.py": "audit label 'pop <pop_id>' (tools/audit_owners.py report)",
    "game/core/persistence.py": "saved field names; pre-UID saves derive UIDs (row + 1 when ids collide)",
    "game/core/layout.py": "the id moves with its entity under row permutation",
    "game/core/engine.py": "PopView.id / BuildingView.id (no tool keys on them since B2-FIX-04 B203-ID02: build/m1_app.py uses pop_uid)",
    "game/core/snapshot.py": "read-only copy for the snapshot (the AI reads only its length)",
    "game/core/state.py": "empty-state allocation: ids 0..n-1",
    "game/geo/regions.py": "region split numbers the new cohort max + 1",
    "game/space/frontier.py": "a base founded in play numbers its facilities max + 1; nothing looks a facility up by it",
    "game/population/lifecycle.py": "append numbers the new cohort with the row count; growth buffers",
    "game/ui/panels/region_inspector.py": "facility_id = state_diff row index (BuildingSummary.bldg_id), not the external id",
}
_READ = re.compile(r"""(\.(pop_id|bldg_id)\b(?!\.shape)|\[["'](pop_id|bldg_id)["']\]|["'](pop_id|bldg_id)["']\s*[:,)])""")


def test_no_new_code_reads_external_id_values():
    found: dict[str, list[str]] = {}
    for p in sorted((ROOT / "game").rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if _READ.search(code) and "len(" not in code and not code.strip().startswith(('"', "-")):
                found.setdefault(rel, []).append(f"{n}: {line.strip()}")
    new = {k: v for k, v in found.items() if k not in REVIEWED_READERS}
    assert not new, f"new code reads pop_id / bldg_id values; review it (EXTERNAL_ID_FOLLOWUP.md): {new}"
