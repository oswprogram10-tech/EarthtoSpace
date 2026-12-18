"""ETS-M44-INTEGRATION-REVIEW-FIX (C): Windows Codex P2 on the local integration candidate.

A block-1 save (6c761b2) opened in candidate ebf4da7 at week 102 and saved again at once, before any step, is a
version-2 block whose agreements are all ACTIVE and whose processed week is -1 (ebf4da7's conversion). The fixed code
read version-2 blocks as they were, so the first week after the load wrote AGREEMENT_EXPIRED for the agreement that
had ended at week 88 in the saved history: a new false row at week 102. Opening the original block-1 save directly
was already correct (week 88, the second agreement at week 141).

The version-2 reader now recognises exactly that signature (``processed_week == -1`` with an ACTIVE agreement
whose expiry week is before the saved week; this code never writes -1 with an agreement) and restores those
agreements as the block-1 reader does: no row is written, the processed weeks are recorded. Without such an
agreement the block is kept as saved, -1 included (ETS-M44-ROUNDTRIP-FIX). A block 2 written by this code always has
``processed_week == current_week - 1`` and is read unchanged; any other block is read as saved (no guess). Rows
already in a file (also a wrong row written by a stepped ebf4da7 session) stay as they are.

The ebf4da7 files are rebuilt here from block-1 saves with ebf4da7's own conversion (copied in
``test_m4_4_civil_expiry_audit``). Outside the tests the same comparison ran on real files that ebf4da7 itself
re-saved without a step (the real week-102 save and the 8 real block-1 saves): identical to the direct block-1 load
(report). Every profile is SYNTHETIC; the real 1836 ideology data stays unmeasured.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

import game.core  # noqa: F401
from game.core.persistence import SaveLoadError, load_simulation
from game.politics import civil_transition as CT
from tests import test_m4_4_civil_expiry as X
from tests import test_m4_4_civil_transition as H
from tests.test_m4_4_civil_expiry import base  # noqa: F401  (module fixture: SYNTHETIC runs and their saves)
from tests.test_m4_4_civil_expiry_audit import _ebf4da7_migrate_v1


def _ebf4da7_no_step(b, variant: str, k: int):
    """The block-1 save of week until + k, opened in ebf4da7 and saved again before any step."""
    env = X._env(X._v1_save(b, variant, k))
    env["state"]["pol21"]["civil"] = _ebf4da7_migrate_v1(env["state"]["pol21"]["civil"])
    p = b[variant]["dir"] / f"ebf0_{variant}_{k}_{id(env)}.sav"
    X._write(p, env)
    return p


def _view(core) -> tuple:
    blk = core.state.pol21["civil"]
    return ([(g["id"], g["until"], g["status"], g.get("restored_expiry")) for g in blk["agreements"]],
            blk["processed_week"])


def _expired_rows(blk) -> list:
    return [(int(e["week"]), int(e["detail"]["agreement_id"])) for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]


@pytest.mark.parametrize("variant", X.VARIANTS)
@pytest.mark.parametrize("k", X.OFFSETS)
def test_ebf4da7_no_step_copy_equals_the_direct_block1_load(base, variant, k):  # noqa: F811
    """Saved just before (k=-1), in (0), just after (1) and long after (14) the expiry week.

    After the expiry week (k >= 1) the ebf4da7 copy holds an ACTIVE agreement that already ended: it is restored and
    opens exactly like the block-1 save itself (same block, same hash). Before or in the expiry week (k <= 0) there
    is nothing to restore: the version-2 block is kept exactly as saved (processed week -1, ETS-M44-ROUNDTRIP-FIX),
    so at the load it differs from the block-1 load only in the processed week; from the first week on, rows, freeze,
    balances, laws and hash are the same."""
    b = base[variant]
    until = b["until"]
    v1 = X._v1_save(base, variant, k)
    e0 = _ebf4da7_no_step(base, variant, k)
    raw_v1, raw_e0 = v1.read_bytes(), e0.read_bytes()
    file_block = X._env(e0)["state"]["pol21"]["civil"]
    assert file_block["version"] == CT.BLOCK_VERSION and file_block["processed_week"] == -1
    assert [g["status"] for g in file_block["agreements"]] == [CT.AGREEMENT_ACTIVE]  # what ebf4da7 wrote
    ref, got = load_simulation(v1, b["ctx"]), load_simulation(e0, b["ctx"])
    blk = got.state.pol21["civil"]
    assert CT.errors(got.state) == []
    assert blk["ledger"] == file_block["ledger"]  # nothing written on load: the old records are kept as they are
    g = blk["agreements"][0]
    if k >= 1:
        assert _view(got) == _view(ref)
        assert got.state.compute_state_hash() == ref.state.compute_state_hash()
        assert blk["processed_week"] == until + k - 1
        seq = X._review_seq(blk, until) if variant == "keep" else -1
        assert g["status"] == CT.AGREEMENT_EXPIRED and g["restored_expiry"] == {"week": until, "record_seq": seq}
    else:
        assert blk == file_block  # the version-2 block as saved, processed week -1 included
        assert g["status"] == CT.AGREEMENT_ACTIVE and "restored_expiry" not in g
        refb = ref.state.pol21["civil"]
        assert refb["processed_week"] == until + k - 1
        assert {x: v for x, v in blk.items() if x != "processed_week"} == \
            {x: v for x, v in refb.items() if x != "processed_week"}
    for wk in (until - 1, until, until + k + 2):  # the freeze is the same rule on the same records
        for core in (ref, got):
            hit = CT.freezing_agreement(core.state.pol21["civil"], H.FRA, X._nat_slots(base, variant), wk, -1)
            assert (hit is not None) == (wk < until)
    evs, ref_evs = X._step(got, 1), X._step(ref, 1)  # the first week: the same week in both, also k <= 0
    assert evs == ref_evs and _view(got) == _view(ref)
    assert np.array_equal(got.state.country_treasury, ref.state.country_treasury)
    assert got.state.compute_state_hash() == ref.state.compute_state_hash()
    evs, ref_evs = X._step(got, 2), X._step(ref, 2)
    assert evs == ref_evs
    assert _expired_rows(blk) == _expired_rows(ref.state.pol21["civil"])
    # once in its own week when the save was before it, never when the save was after it
    assert _expired_rows(blk) == ([(until, 1)] if k <= 0 else [])
    assert blk["ledger"][:len(file_block["ledger"])] == file_block["ledger"]
    assert np.array_equal(got.state.country_treasury, ref.state.country_treasury)
    assert np.array_equal(got.state.country_laws, ref.state.country_laws)
    assert got.state.compute_state_hash() == ref.state.compute_state_hash()
    assert CT.errors(got.state) == [] and (v1.read_bytes(), e0.read_bytes()) == (raw_v1, raw_e0)


@pytest.mark.parametrize("variant", X.VARIANTS)
@pytest.mark.parametrize("k", X.OFFSETS)
def test_block2_of_this_code_is_read_unchanged(base, variant, k):  # noqa: F811
    """processed_week == current_week - 1: nothing to restore, the decoded block is the file's block."""
    path = base[variant]["v2"][k]
    file_block = X._env(path)["state"]["pol21"]["civil"]
    assert file_block["processed_week"] == base[variant]["until"] + k - 1
    assert CT.decode(copy.deepcopy(file_block), base[variant]["until"] + k) == file_block


def test_row_already_written_by_a_stepped_ebf4da7_session_is_kept(base, tmp_path):  # noqa: F811
    """The other case (ebf4da7 stepped, then saved): the wrong row is in the file and is never changed or removed."""
    from tests.test_m4_4_civil_expiry_audit import _ebf4da7_resave
    path, week = _ebf4da7_resave(base, "keep", tmp_path)
    raw = path.read_bytes()
    file_block = X._env(path)["state"]["pol21"]["civil"]
    core = load_simulation(path, base["keep"]["ctx"])
    blk = core.state.pol21["civil"]
    assert blk == file_block and _expired_rows(blk) == [(week, 1)]
    X._step(core, 3)
    assert _expired_rows(blk) == [(week, 1)] and blk["ledger"][:len(file_block["ledger"])] == file_block["ledger"]
    assert path.read_bytes() == raw


def test_ebf4da7_signature_restores_only_agreements_ended_before_the_saved_week():
    """Unit rule on one block: an agreement ending before the saved week is restored, one ending in the saved week or
    later stays ACTIVE, an already EXPIRED one and its rows are not touched. Without the exact signature (processed
    week -1 after week 0) nothing is changed."""
    blk = {"version": CT.BLOCK_VERSION, "next_movement_id": 2, "next_amendment_id": 1, "next_agreement_id": 4,
           "movements": [], "amendments": [], "cooldown": [], "processed_week": -1,
           "ledger": [{"seq": 1, "week": 88, "kind": "m", "movement_id": 1, "amendment_id": 0,
                       "event": "AGREEMENT_EXPIRED_REVIEW", "detail": {}}],
           "agreements": [
               {"id": 1, "movement_id": 1, "until": 88, "status": CT.AGREEMENT_ACTIVE},
               {"id": 2, "movement_id": 1, "until": 102, "status": CT.AGREEMENT_ACTIVE},
               {"id": 3, "movement_id": 1, "until": 90, "status": CT.AGREEMENT_EXPIRED}]}
    led = copy.deepcopy(blk["ledger"])
    out = CT.decode(blk, 102)
    assert [(g["id"], g["status"], g.get("restored_expiry")) for g in out["agreements"]] == [
        (1, CT.AGREEMENT_EXPIRED, {"week": 88, "record_seq": 1}), (2, CT.AGREEMENT_ACTIVE, None),
        (3, CT.AGREEMENT_EXPIRED, None)]
    assert out["processed_week"] == 101 and out["ledger"] == led
    # not the signature: a week-0 save, or a processed week other than -1 (unknown origin) is read as saved
    for pw, wk in ((-1, 0), (50, 102), (100, 102)):
        other = copy.deepcopy(blk)
        for g, st in zip(other["agreements"], (CT.AGREEMENT_ACTIVE, CT.AGREEMENT_ACTIVE, CT.AGREEMENT_EXPIRED)):
            g["status"] = st
            g.pop("restored_expiry", None)
        other["processed_week"] = pw
        assert CT.decode(copy.deepcopy(other), wk) == other


def test_active_agreement_after_its_processed_expiry_is_refused(base, tmp_path):  # noqa: F811
    """A block that processed the expiry week but still says ACTIVE is not a state this code writes: refused."""
    b = base["keep"]
    env = X._env(b["v2"][14])
    blk = env["state"]["pol21"]["civil"]
    assert blk["agreements"][0]["status"] == CT.AGREEMENT_EXPIRED
    blk["agreements"][0]["status"] = CT.AGREEMENT_ACTIVE
    blk["ledger"] = [e for e in blk["ledger"] if e["event"] != "AGREEMENT_EXPIRED"]
    for i, e in enumerate(blk["ledger"], 1):
        e["seq"] = i
    p = tmp_path / "active_after_expiry.sav"
    X._write(p, env)
    raw = p.read_bytes()
    with pytest.raises(SaveLoadError, match="만료 주를 이미 처리했는데 유효"):
        load_simulation(p, b["ctx"])
    assert p.read_bytes() == raw
