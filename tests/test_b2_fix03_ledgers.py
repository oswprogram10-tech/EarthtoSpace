"""B2-FIX-03 B202-01: the weekly ledgers keep identities when stage 8 appends or re-uses rows.

Codex (1836 seed 42 week 1): stage 8 appended a cohort in one region and re-used an empty middle row of a
48-cohort region in the same tick (rows 2274 -> 2275). The canonical reordering then skipped the income ledger's
start balances because their length no longer matched: 2,056 rows showed another pop's start (UID 174:
22,883.51 shown as 0). Expected values come from tools/b2_fix03/repro_b202_01 (stage-7 start / end cash recorded
by UID at the engine's own hook points) and the UID forms of tools/b2_fix03/indep_model.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.constants import OWNER_POP
from game.core.engine import SimulationCore
from game.core.layout import canonicalize
from game.core.persistence import load_simulation, save_simulation, validate_loaded_state
from game.population import income_ledger as IL
from game.population import movement_ledger as M
from game.population.lifecycle import _init_cohort_row
from tools.b2_fix03.indep_model import _step, form_diff, ledger_form, uid_form
from tools.b2_fix03.repro_b202_01 import Probe, build, check_tick

ROOT = Path(__file__).resolve().parents[1]
S1836 = str(ROOT / "data" / "scenario_1836.json")


# --- B202-01: real ticks that append and re-use rows -----------------------------------------------------
@pytest.mark.parametrize("n_reuse,n_append", [(0, 1), (1, 0), (1, 1), (4, 4)],
                         ids=["append_only", "reuse_only", "both_same_tick", "many_of_both"])
def test_stage8_rows_keep_their_stage7_ledger(n_reuse, n_append):
    core, info = build(n_reuse=n_reuse, n_append=n_append)
    st = core.state
    with Probe() as probe:
        core.step_week()
    res = check_tick(core, probe)
    assert res["ok"], res
    assert len(res["retired_uids"]) == n_reuse and len(res["new_uids"]) == n_reuse + n_append
    assert res["rows_after"] - res["rows_at_stage7"] == n_append
    ledger_form(st)  # the current-row views agree with the UID records


def test_ledgers_and_building_references_together():
    core, info = build(n_reuse=2, n_append=2)
    st = core.state
    # pop owners on buildings: rows after the re-used rows move at the end of the tick
    owners = np.flatnonzero(st.pop_size > 0)[-5:]
    for b, p in zip(range(20, 25), owners):
        st.bldg_owner_entity_id[b] = (np.int64(OWNER_POP) << np.int64(56)) | np.int64(p)
    before = uid_form(st)["bldg_owner_entity_id"]
    with Probe() as probe:
        core.step_week()
    assert check_tick(core, probe)["ok"]
    assert uid_form(st)["bldg_owner_entity_id"] == before
    led = IL.current(st)
    assert led.bldg_paid is not None and led.bldg_paid["wages"].shape[0] == st.bldg_uid.shape[0]
    ledger_form(st)
    assert validate_loaded_state(st) == []


def test_save_right_after_the_relayout_then_next_ticks_are_identical(tmp_path):
    core, _info = build(n_reuse=2, n_append=2)
    core.step_week()
    assert IL.check(core.state) == [] and M.check(core.state) == []
    loaded = load_simulation(save_simulation(core, tmp_path / "after.sav"))
    assert form_diff(uid_form(core.state), uid_form(loaded.state)) == []
    for _ in range(4):
        assert _step(core) == _step(loaded)
        assert IL.check(core.state) == [] and IL.check(loaded.state) == []
        assert M.check(core.state) == [] and M.check(loaded.state) == []
        assert ledger_form(core.state) == ledger_form(loaded.state)
    assert core.state.compute_state_hash() == loaded.state.compute_state_hash()


def test_a_reused_away_uid_keeps_its_stage7_records():
    """The re-used row's old cohort was paid in stage 7 and emptied in stage 8 (its people and cash moved on)
    before its row became a new cohort. Its stage-7 audit stays with its own UID; the new UID starts at 0."""
    core = SimulationCore.load_scenario(S1836, seed=42)
    st = core.state
    j, k = 40, 41
    old_uid = int(st.pop_uid[j])
    st.pop_cash[j] = 0.0
    il = IL.begin(st, 0)
    M.begin(st, 0)
    il.add(IL.PUBLIC_TRANSFER, IL.ENT_COUNTRY, 0, IL.ENT_POP, j, 125.0)
    st.country_treasury[0] -= 125.0
    st.pop_cash[j] += 125.0
    IL.close(st)
    # stage 8: everyone in row j moves to row k with all the cash, then row j becomes a new cohort
    n_j, cash_j = int(st.pop_size[j]), float(st.pop_cash[j])
    M.record(st, M.MIGRATION, j, k, n_j, cash_j)
    st.pop_size[k] += n_j
    st.pop_cash[k] += cash_j
    st.pop_size[j] = 0
    st.pop_cash[j] = 0.0
    _init_cohort_row(st, j, profession=int(st.pop_profession[j]), culture=777, religion=0, generation=0, wealth=1.0,
                     sol=1.0, literacy=0.5, radical_ratio=0.1, loyalist_ratio=0.1)
    new_uid = int(st.pop_uid[j])
    M.record(st, M.HIRE, k, j, 3)
    st.pop_size[k] -= 3
    st.pop_size[j] += 3
    canonicalize(st)
    assert IL.check(st) == [] and M.check(st) == []
    assert il.net_by_uid()[old_uid] == 125.0 and new_uid not in il.net_by_uid()
    assert old_uid in il.retired_uids().tolist()
    row_new = int(np.flatnonzero(st.pop_uid == new_uid)[0])
    assert il.start["pop"][row_new] == 0.0 and il.end["pop"][row_new] == 0.0
    a = il.arrays()
    assert a["payee"][a["payee_uid"] == old_uid].tolist() == [-1], "no current row: not passed to the new cohort"
    mv = M.current(st).arrays()
    assert mv["src_uid"][mv["kind"] == M.MIGRATION].tolist() == [old_uid]
    assert mv["dst_uid"][mv["kind"] == M.HIRE].tolist() == [new_uid]
    assert M.current(st).start_size[row_new] == 0
    ledger_form(st)


def test_income_check_uses_the_stage7_time_point():
    """Stage 8 moves cash with hired people; the income ledger is checked at the end of stage 7, the movement
    ledger over the whole tick. A hire's cash move does not show as an income error."""
    core, _info = build(n_reuse=1, n_append=1)
    core.step_week()
    st = core.state
    hires = M.current(st).recorded()
    assert (hires["cash"][hires["kind"] == M.HIRE] > 0).any()
    assert IL.check(st) == []
    # but a change to a stage-7 end balance is caught
    led = IL.current(st)
    led.frame_end["pop"][int(np.flatnonzero(led.frame_end["pop"] > 0)[0])] += 1.0
    assert any("원장으로 계산" in e for e in IL.check(st))
