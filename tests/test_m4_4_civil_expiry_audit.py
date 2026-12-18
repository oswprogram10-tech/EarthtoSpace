"""ETS-M44 local integration: inactive warning candidate for saves that candidate ebf4da7 already re-saved.

ebf4da7 migrated a block-1 save with every agreement ACTIVE and no processed week, so an agreement that had already
ended (e.g. expiry week 88, loaded at week 102) got an AGREEMENT_EXPIRED row in the first week after the load. A save
ebf4da7 wrote afterwards keeps that row. The fixed code restores such agreements without a row, but a file already
re-saved by ebf4da7 is a version-2 block and is read as it is.

The candidate (``civil_transition.late_expiry_records``, shown only with ETS_M44_CIVIL_EXPIRY_AUDIT=1) reports a row
only when the file's own records prove it is later than the agreement's expiry week; it never changes a record, a
save or the state, and it is not a decision on how such files are treated (that decision stays with the user).

The ebf4da7 file is rebuilt here from a block-1 save with ebf4da7's own migration (copied below) and the unchanged
expiry step. Outside the tests the same check ran on a real save written by ebf4da7 (report). Every profile is
SYNTHETIC; the real 1836 ideology data stays unmeasured.
"""

from __future__ import annotations

import copy

import pytest

import game.core  # noqa: F401
from game.core.persistence import load_simulation
from game.politics import civil_transition as CT
from game.ui.panels.politics_panel import _civil_late_expiry_lines
from tests import test_m4_4_civil_expiry as X
from tests import test_m4_4_civil_transition as H
from tests.test_m4_4_civil_expiry import base  # noqa: F401  (module fixture: SYNTHETIC runs and their saves)

K = 14  # saved 14 weeks after the expiry week


def _ebf4da7_migrate_v1(b: dict) -> dict:
    """Candidate ebf4da7's block-1 migration, as it was (every agreement ACTIVE, processed week -1)."""
    scope = {cat.id: int(cat.slot) for cat in CT._scope()}
    movs = {int(m["id"]): m for m in b["movements"]}
    agreements = []
    for e in b["ledger"]:
        if e.get("event") != "RESPONSE_AGREEMENT":
            continue
        m = movs[int(e["movement_id"])]
        d = e["detail"]
        gid = len(agreements) + 1
        agreements.append({"id": gid, "movement_id": int(m["id"]), "country": int(m["country"]),
                           "country_uid": int(m["country_uid"]), "week": int(e["week"]), "until": int(d["until"]),
                           "slots": sorted(scope[str(k)] for k in d["frozen"]),
                           "categories": [str(k) for k in d["frozen"]], "status": CT.AGREEMENT_ACTIVE})
        if m.get("status") == CT.AGREEMENT and int(m.get("agreement_until", -1)) == int(d["until"]):
            m["agreement_id"] = gid
    b.update(version=CT.BLOCK_VERSION, agreements=agreements, next_agreement_id=len(agreements) + 1,
             processed_week=-1)
    return b


def _ebf4da7_resave(b, variant: str, tmp_path, tamper=None):
    """A version-2 save as ebf4da7 would have written it: the block-1 save of week S migrated by ebf4da7 and its
    first processed week (S - 1 here, the save stays at week S) expiring the already ended agreement late."""
    env = X._env(X._v1_save(b, variant, K))
    week = int(env["state"]["current_week"]) - 1
    blk = _ebf4da7_migrate_v1(env["state"]["pol21"]["civil"])
    blk["processed_week"] = week
    CT._expire_agreements(blk, week, [])  # unchanged since ebf4da7: writes AGREEMENT_EXPIRED in that week
    if tamper is not None:
        tamper(blk)
    env["state"]["pol21"]["civil"] = blk
    p = tmp_path / f"ebf_{variant}.sav"
    X._write(p, env)
    return p, week


def _open(b, variant, path):
    return load_simulation(path, b[variant]["ctx"])


@pytest.mark.parametrize("variant", X.VARIANTS)
def test_late_row_is_reported_only_with_the_option_and_nothing_changes(base, variant, tmp_path,  # noqa: F811
                                                                       monkeypatch):
    until = base[variant]["until"]
    path, week = _ebf4da7_resave(base, variant, tmp_path)
    raw = path.read_bytes()
    monkeypatch.delenv(CT.ENV_EXPIRY_AUDIT, raising=False)
    core = _open(base, variant, path)
    st = core.state
    blk = st.pol21["civil"]
    assert CT.errors(st) == []  # the fixed code reads the file as it is (version-2 block, no migration)
    late = [e for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
    assert [(e["week"], e["detail"]["agreement_id"]) for e in late] == [(week, 1)] and week > until
    before = (st.compute_state_hash(), copy.deepcopy(blk))
    assert core.create_snapshot().civil.late_expiry == ()  # OFF: no warning
    monkeypatch.setenv(CT.ENV_EXPIRY_AUDIT, "1")
    cv = core.create_snapshot().civil
    review = next((int(e["seq"]) for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED_REVIEW"
                   and int(e["week"]) == until), -1)
    assert cv.late_expiry == ({"agreement_id": 1, "movement_id": cv.agreements[0]["movement_id"],
                               "country": H.FRA, "until": until, "ledger_week": week,
                               "ledger_seq": late[0]["seq"], "review_seq": review},)
    assert (review >= 0) == (variant == "keep")  # block 1 recorded the end only while the movement kept it
    text = _civil_late_expiry_lines(cv.late_expiry, H.FRA)
    assert len(text) == 1 and f"{until}주 만료" in text[0] and f"{week}주 만료로" in text[0]
    assert "바꾸지 않음" in text[0] and _civil_late_expiry_lines(cv.late_expiry, H.PRU) == []
    # reading changed nothing; weeks later the row is still the one row, the file is untouched
    assert (st.compute_state_hash(), blk) == before
    X._step(core, 3)
    assert [e["seq"] for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"] == [late[0]["seq"]]
    assert path.read_bytes() == raw


@pytest.mark.parametrize("variant", X.VARIANTS)
@pytest.mark.parametrize("k", X.OFFSETS)
def test_normal_and_restored_expiries_are_never_reported(base, variant, k, monkeypatch):  # noqa: F811
    monkeypatch.setenv(CT.ENV_EXPIRY_AUDIT, "1")
    for path in (base[variant]["v2"][k], X._v1_save(base, variant, k)):
        core = _open(base, variant, path)
        X._step(core, 2)
        assert core.create_snapshot().civil.late_expiry == ()
        assert CT.late_expiry_records(core.state.pol21["civil"]) == ()


def _dup(blk):
    row = next(e for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED")
    blk["ledger"].append(dict(copy.deepcopy(row), seq=len(blk["ledger"]) + 1))


def _other_movement(blk):
    row = next(e for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED")
    row["movement_id"] = int(row["movement_id"]) + 100


@pytest.mark.parametrize("tamper", [_dup, _other_movement])
def test_no_exact_basis_no_report(base, tmp_path, tamper):  # noqa: F811
    """Several rows for one agreement or a row of another movement: not exact, so nothing is reported (no guess)."""
    path, _w = _ebf4da7_resave(base, "keep", tmp_path, tamper)
    env = X._env(path)
    assert CT.late_expiry_records(env["state"]["pol21"]["civil"]) == ()
    control, _w = _ebf4da7_resave(base, "keep", tmp_path)  # the same file without the change is reported
    assert len(CT.late_expiry_records(X._env(control)["state"]["pol21"]["civil"])) == 1
