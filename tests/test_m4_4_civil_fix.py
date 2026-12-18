"""ETS-M44-CIVIL-FIX: regressions of the Windows review HOLD of the civil transition test path.

P1a  an agreement made after an amendment was submitted froze the amendment's clauses, yet the amendment was voted
     and implemented (FRA W36 amendment -> W37 agreement A03/A05 -> W40 approved -> W41 implemented).
P1b  the freeze lived in the movement: when the movement declined during its agreement the freeze vanished and a
     frozen clause was amended (W36 agreement until W88 -> W68 decline -> W69 resubmitted -> W74 implemented).
Plus: a repeated call in the same week never advances deliberation; an approval rule changed after the vote is
re-checked before the commit; every failed amendment starts the documented 26-week limit; '100% against' and
'no position' are told apart.

Every profile here is SYNTHETIC (tmp_path). The real 1836 ideology distribution is unknown and is not filled in.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

from game.ai.civil_ai import evaluate_civil_responses
from game.core.commands import RespondMovementCommand
from game.core.constants import LAW_SLOT_LEGISLATURE, LAW_SLOT_PRESS
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.politics import civil_transition as CT
from game.politics import pol21 as P21
from game.politics.registry import registry
from tests.test_m4_4_civil_transition import (  # noqa: F401  (frozen_spread is a fixture)
    FRA,
    GBR,
    LIB,
    NAT,
    PRU,
    _civ,
    _core,
    _organized,
    _profile,
    _rejected,
    _until_organized,
    _week,
    frozen_spread,
)


def _two(tmp_path, player=FRA):
    """FRA with a liberal and a nationalist movement (SYNTHETIC shares), both organised."""
    core = _core(_profile(tmp_path, {"FRA": ([LIB, NAT], {"*": {LIB: 0.45, NAT: 0.40}})}, "fra2"), player=player)
    _until_organized(core, (FRA,), ai=False)
    _until_organized(core, (FRA,), ai=False, ideology=NAT)
    return core


def _latest(core, ideology, c=FRA) -> dict:
    return [m for m in _civ(core)["movements"] if int(m["country"]) == c and m["ideology"] == ideology][-1]


def _nat_cats(core) -> set:
    return {cl["category"] for cl in _latest(core, NAT)["package"]}


def _frozen_touching_ok(core, mid, cats) -> tuple:
    v = core.create_snapshot().civil
    return next(k for (m, k), code in sorted(v.subset_codes.items()) if m == mid and code == CT.OK and set(k) & cats)


def _no_frozen_implementation(core) -> None:
    """Invariant on the ledger: no clause was implemented while an agreement of another movement froze it."""
    blk = _civ(core)
    for a in blk["amendments"]:
        if a["stage"] != CT.IMPLEMENTED:
            continue
        wk = int(a["stage_week"])
        g = CT.freezing_agreement(blk, int(a["country"]), [cl["slot"] for cl in a["clauses"]], wk,
                                  int(a["movement_id"]))
        assert g is None, (a["id"], wk, g)
    assert _ledger_violations(core) == []


def _ledger_violations(core) -> list:
    """The same invariant read from the ledger only (works on block 1 and 2): an IMPLEMENTED amendment whose clauses
    an agreement with another movement of the same country froze in that week (agreed week <= week < expiry)."""
    blk = _civ(core)
    movs = {int(m["id"]): m for m in blk["movements"]}
    amends = {int(a["id"]): a for a in blk["amendments"]}
    deals = [e for e in blk["ledger"] if e["event"] == "RESPONSE_AGREEMENT"]
    out = []
    for e in blk["ledger"]:
        if e["event"] != "IMPLEMENTED":
            continue
        a = amends[int(e["amendment_id"])]
        cats = {cl["category"] for cl in a["clauses"]}
        for d in deals:
            if int(d["movement_id"]) != int(a["movement_id"]) and \
                    int(movs[int(d["movement_id"])]["country"]) == int(a["country"]) and \
                    int(d["week"]) <= int(e["week"]) < int(d["detail"]["until"]) and cats & set(d["detail"]["frozen"]):
                out.append((int(a["id"]), int(e["week"]), int(d["week"]), sorted(cats & set(d["detail"]["frozen"]))))
    return out


def _zero_support(core, c, ideology) -> None:
    """SYNTHETIC: the ideology loses every supporter in country c (the movement then declines on its own rules)."""
    st, d = core.state, core.state.pol21
    pos = np.searchsorted(d["region_uid"], np.asarray(st.region_uid, dtype=np.int64))
    rows = pos[st.region_owner_country_id == c]
    i = P21.ideology_ids().index(ideology)
    d["share"][rows, :, P21.NEUTRAL] += d["share"][rows, :, i]  # the lost supporters become 'unknown' (sum 1)
    d["share"][rows, :, i] = 0.0


# ------------------------------------------------------------------------------------------------ P1a
def test_p1a_agreement_over_a_pending_amendment_is_refused_and_changes_nothing(tmp_path, frozen_spread):
    core = _two(tmp_path)
    ml, mn = _latest(core, LIB), _latest(core, NAT)
    pick = _frozen_touching_ok(core, ml["id"], _nat_cats(core))
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=ml["id"], response="AMENDMENT",
                                        categories=pick)], ai=False)
    assert _rejected(core) == []
    st = core.state
    snap = core.create_snapshot().civil
    assert snap.codes[(mn["id"], CT.AGREE)] == "AMENDMENT_CONFLICT"  # the same code for the UI and the AI
    before = (float(st.country_treasury[FRA]), st.country_laws.copy(), copy.deepcopy(_civ(core)))
    code, ev = CT.respond(st, FRA, mn["id"], CT.AGREE)
    assert code == "AMENDMENT_CONFLICT" and ev == []
    assert float(st.country_treasury[FRA]) == before[0] and np.array_equal(st.country_laws, before[1])
    assert _civ(core) == before[2]  # refusal: no record, no cost, no law
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    assert _rejected(core) == ["AMENDMENT_CONFLICT"]
    assert _civ(core)["agreements"] == [] and _latest(core, NAT)["status"] == CT.ORGANIZED
    for _ in range(6):
        _week(core, ai=False)
    assert _civ(core)["amendments"][0]["stage"] == CT.IMPLEMENTED  # no freeze was made, so it is legal
    _no_frozen_implementation(core)
    # once the amendment is over, the agreement may be made (it freezes from now on)
    nat_after = _latest(core, NAT)
    assert nat_after["status"] == CT.ORGANIZED and nat_after["awaiting"]
    assert core.create_snapshot().civil.codes[(nat_after["id"], CT.AGREE)] == CT.OK
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=nat_after["id"], response="AGREEMENT")], ai=False)
    assert _rejected(core) == [] and len(_civ(core)["agreements"]) == 1


def _v1_block_with_agreement_after_amendment(core) -> dict:
    """What block 1 (6c761b2) held after the P1a sequence: an amendment in deliberation and, one week later, an
    agreement with the other movement freezing its clauses (that code accepted it). Built from the live block."""
    blk = copy.deepcopy(_civ(core))
    mn = next(m for m in blk["movements"] if m["ideology"] == NAT)
    wk = int(core.state.current_week) - 1
    until = wk + int(CT.rules()["response"]["agreement_weeks"])
    mn.update(status=CT.AGREEMENT, agreement_until=until, awaiting=False, next_round_week=-1, failures=0)
    blk["ledger"].append({"seq": len(blk["ledger"]) + 1, "week": wk, "movement_id": int(mn["id"]), "amendment_id": 0,
                          "event": "RESPONSE_AGREEMENT",
                          "detail": {"until": until, "frozen": [cl["category"] for cl in mn["package"]],
                                     "cost": 2000.0}})
    for k in ("agreements", "next_agreement_id", "processed_week"):
        blk.pop(k)
    blk["version"] = 1
    return blk


@pytest.mark.parametrize("stage_at_load", ["DELIBERATION", "APPROVED"])
def test_p1a_saved_conflict_is_refused_before_the_vote_and_before_the_commit(tmp_path, frozen_spread, stage_at_load,
                                                                             monkeypatch):
    """Resume of a candidate-1 save that already holds the conflict: the single freeze rule is checked again on the
    day of the vote and before the commit. FAILED with the reason; no law, no cost; the 26-week limit starts."""
    core = _two(tmp_path)
    ml = _latest(core, LIB)
    pick = _frozen_touching_ok(core, ml["id"], _nat_cats(core))
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=ml["id"], response="AMENDMENT",
                                        categories=pick)], ai=False)
    _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    if stage_at_load == "APPROVED":
        while a["stage"] == CT.DELIBERATION:
            _week(core, ai=False)
            a = _civ(core)["amendments"][0]
        assert a["stage"] == CT.APPROVED
    core.state.pol21["civil"] = CT.decode(_v1_block_with_agreement_after_amendment(core),
                                          int(core.state.current_week))  # the load path
    blk = _civ(core)
    assert len(blk["agreements"]) == 1 and blk["agreements"][0]["status"] == CT.AGREEMENT_ACTIVE
    assert CT.errors(core.state) == []
    paid = []
    real_pay = CT._pay
    monkeypatch.setattr(CT, "_pay", lambda st, c, amount: (paid.append((c, amount)), real_pay(st, c, amount)))
    laws0, fails0 = core.state.country_laws.copy(), int(_latest(core, LIB)["failures"])
    while _civ(core)["amendments"][0]["stage"] in CT.AMENDMENT_ACTIVE:
        _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.FAILED and CT.REASON_KO["FROZEN"] in a["result"]
    if stage_at_load == "DELIBERATION":
        assert a["vote"] is None  # refused before the vote: no vote was held
    else:
        assert a["vote"]["outcome"] == CT.APPROVED  # the vote stays recorded; the commit was refused
    assert np.array_equal(core.state.country_laws, laws0) and paid == []  # no law, no civil cost
    led = [e for e in _civ(core)["ledger"] if e["event"] == "AMENDMENT_FAILED"]
    assert len(led) == 1 and led[0]["detail"]["reason"] == "FROZEN"
    assert led[0]["detail"]["when"] == ("VOTE" if stage_at_load == "DELIBERATION" else "IMPLEMENTATION")
    assert led[0]["detail"]["agreement_id"] == 1 and led[0]["detail"]["frozen"]
    assert not [e for e in _civ(core)["ledger"] if e["event"] == "IMPLEMENTED" and e["amendment_id"] == a["id"]]
    assert [FRA, sorted(int(cl["slot"]) for cl in a["clauses"]), int(a["stage_week"]) + 26] in _civ(core)["cooldown"]
    assert int(_latest(core, LIB)["failures"]) == fails0 + 1  # one failed negotiation
    _no_frozen_implementation(core)


def test_p1a_ai_never_implements_a_frozen_clause(tmp_path):
    """FRA is AI (player GBR), natural spread, 140 weeks: whatever the AI answers, the ledger never shows a frozen
    clause implemented, and every AI answer was accepted with the engine's code. (Candidate 6c761b2, same seed: the
    AI submitted A01/A03/A04/A05/A10 at W32, agreed with the nationalists freezing A03/A05 at W36 and implemented
    the frozen clauses at W37; this test then fails on its ledger invariant.)"""
    core = _core(_profile(tmp_path, {"FRA": ([LIB, NAT], {"*": {LIB: 0.45, NAT: 0.40}})}, "fra_ai"), player=GBR)
    for _ in range(140):
        _week(core)
        assert _rejected(core) == []
        assert _ledger_violations(core) == []
    events = {e["event"] for e in _civ(core)["ledger"]}
    assert {"AMENDMENT_SUBMITTED", "IMPLEMENTED", "RESPONSE_AGREEMENT"} <= events  # both answers were exercised
    _no_frozen_implementation(core)


# ------------------------------------------------------------------------------------------------ P1b
def test_p1b_agreement_outlives_its_declined_movement_until_its_expiry_week(tmp_path, frozen_spread):
    core = _two(tmp_path)
    ml, mn = _latest(core, LIB), _latest(core, NAT)
    nat = _nat_cats(core)
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    g = _civ(core)["agreements"][0]
    until = int(g["until"])
    assert g["status"] == CT.AGREEMENT_ACTIVE and set(g["categories"]) == nat
    _zero_support(core, FRA, NAT)
    while _latest(core, NAT)["status"] != CT.DECLINED:
        _week(core, ai=False)
    declined_week = int(core.state.current_week) - 1
    assert declined_week < until
    ml = _latest(core, LIB)
    frozen_cats = sorted(nat & {cl["category"] for cl in CT._unresolved(core.state, ml)})
    assert frozen_cats
    assert CT.response_block(core.state, FRA, ml["id"], CT.AMEND, frozen_cats[:1])[0] == "FROZEN"
    # save / resume keeps the freeze
    path = save_simulation(core, tmp_path / "p1b.sav")
    c2 = load_simulation(path, context_of(core))
    c2.set_player_country(FRA)
    assert CT.response_block(c2.state, FRA, ml["id"], CT.AMEND, frozen_cats[:1])[0] == "FROZEN"
    assert c2.state.compute_state_hash() == core.state.compute_state_hash()
    for k in (core, c2):
        while int(k.state.current_week) < until:
            assert CT.response_block(k.state, FRA, ml["id"], CT.AMEND, frozen_cats[:1])[0] in (
                "FROZEN", "NOT_AWAITING")
            _week(k, ai=False)
        # boundary: the expiry week processes the expiry first; from this week on the clause is free
        _week(k, ai=False)
        exp = [e for e in _civ(k)["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
        assert len(exp) == 1 and exp[0]["week"] == until and _civ(k)["agreements"][0]["status"] == CT.AGREEMENT_EXPIRED
        m = _latest(k, LIB)
        assert m["awaiting"] and CT.response_block(k.state, FRA, m["id"], CT.AMEND, frozen_cats[:1])[0] != "FROZEN"
        assert CT.freezing_agreement(_civ(k), FRA, [registry().category(frozen_cats[0]).slot], until, m["id"]) is None
        assert CT.freezing_agreement(_civ(k), FRA, [registry().category(frozen_cats[0]).slot], until - 1,
                                     m["id"]) is not None
        _no_frozen_implementation(k)
    assert c2.state.compute_state_hash() == core.state.compute_state_hash()


def test_p1b_a_new_movement_of_the_same_ideology_is_frozen_too(tmp_path, frozen_spread):
    """After the declined movement, the same ideology regains support and forms a NEW movement (new id). The
    agreement was made with the old movement, so it freezes the new movement's amendments until expiry."""
    core = _two(tmp_path)
    mn = _latest(core, NAT)
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    until = int(_civ(core)["agreements"][0]["until"])
    shares = core.state.pol21["share"].copy()
    _zero_support(core, FRA, NAT)
    while _latest(core, NAT)["status"] != CT.DECLINED:
        _week(core, ai=False)
    core.state.pol21["share"][...] = shares  # SYNTHETIC: support comes back
    _week(core, ai=False)
    new = _latest(core, NAT)
    assert new["id"] != mn["id"] and new["status"] == CT.FORMING
    while _latest(core, NAT)["status"] == CT.FORMING and int(core.state.current_week) < until:
        _week(core, ai=False)
    new = _latest(core, NAT)
    slots = [int(cl["slot"]) for cl in CT._unresolved(core.state, new)]
    assert int(core.state.current_week) < until and new["status"] == CT.ORGANIZED and new["awaiting"]
    g = CT.freezing_agreement(_civ(core), FRA, slots, int(core.state.current_week), new["id"])
    assert g is not None and int(g["movement_id"]) == int(mn["id"])
    v = core.create_snapshot().civil
    assert all(code in ("FROZEN", "RESULT_UNGOVERNABLE", "RESULT_INVALID")
               for (m, _k), code in v.subset_codes.items() if m == new["id"])
    assert any(code == "FROZEN" for (m, _k), code in v.subset_codes.items() if m == new["id"])
    _no_frozen_implementation(core)


def test_v1_block_is_migrated_with_agreements_rebuilt_from_the_ledger(tmp_path, frozen_spread):
    core = _two(tmp_path)
    mn = _latest(core, NAT)
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    live = copy.deepcopy(_civ(core))
    v1 = copy.deepcopy(live)
    for k in ("agreements", "next_agreement_id", "processed_week"):
        v1.pop(k)
    for m in v1["movements"]:
        m.pop("agreement_id", None)
    for e in v1["ledger"]:
        e["detail"].pop("agreement_id", None)
    v1["version"] = 1
    v1["movements"][[m["id"] for m in v1["movements"]].index(mn["id"])]["status"] = CT.DECLINED  # declined since
    got = CT.decode(v1, int(core.state.current_week))
    # ETS-M44-CIVIL-EXPIRY: the saved session processed every week before the current one
    assert got["version"] == CT.BLOCK_VERSION and got["processed_week"] == int(core.state.current_week) - 1
    assert [g["status"] for g in got["agreements"]] == [CT.AGREEMENT_ACTIVE]  # its expiry week is still ahead
    assert [(g["movement_id"], g["week"], g["until"], g["slots"]) for g in got["agreements"]] == \
        [(g["movement_id"], g["week"], g["until"], g["slots"]) for g in live["agreements"]]
    bad = copy.deepcopy(v1)
    next(e for e in bad["ledger"] if e["event"] == "RESPONSE_AGREEMENT")["detail"]["frozen"] = ["A99"]
    with pytest.raises(CT.CivilError):
        CT.decode(bad, int(core.state.current_week))


# ------------------------------------------------------------------------------------------------ extra
def test_a_repeated_call_in_the_same_week_never_advances_anything(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _civ(core)["movements"][0]
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A09",))], ai=False)
    _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["progress"] == 1
    st = core.state
    st.current_week -= 1  # the engine's week that was just processed, called again
    h = st.compute_state_hash()
    for _ in range(5):
        assert CT.advance_week(st) == []
    assert a["progress"] == 1 and st.compute_state_hash() == h
    st.current_week += 1
    _week(core, ai=False)
    assert _civ(core)["amendments"][0]["progress"] == 2  # the next week advances exactly once


def test_approval_rule_changed_after_the_vote_is_rechecked_before_the_commit(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _civ(core)["movements"][0]
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A09",))], ai=False)
    while _civ(core)["amendments"][0]["stage"] == CT.DELIBERATION:
        _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.APPROVED and a["rule"]["a03"] == "law.a03_estates"
    st = core.state
    st.country_laws[PRU, LAW_SLOT_LEGISLATURE] = registry().option("law.a03_unicameral").value  # outside path
    press0 = int(st.country_laws[PRU, LAW_SLOT_PRESS])
    _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.FAILED and a["result"] == CT.REASON_KO["AUTHORITY_CHANGED"]
    assert int(st.country_laws[PRU, LAW_SLOT_PRESS]) == press0
    e = [x for x in _civ(core)["ledger"] if x["event"] == "AMENDMENT_FAILED"][-1]
    assert e["detail"]["reason"] == "AUTHORITY_CHANGED"
    assert e["detail"]["approved_under"] == [a["rule"]["a02"], "law.a03_estates"]
    assert e["detail"]["now_under"] == [a["rule"]["a02"], "law.a03_unicameral"]
    assert _civ(core)["cooldown"][-1] == [PRU, [LAW_SLOT_PRESS], a["stage_week"] + 26]


def test_implementation_failure_starts_the_documented_26_week_limit(tmp_path, monkeypatch):
    core = _organized(tmp_path, ai=False)
    m = _civ(core)["movements"][0]
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A09",))], ai=False)
    monkeypatch.setattr(CT, "_post_checks", [lambda trial, c, clauses: "주입된 사후 검증 실패"])
    while _civ(core)["amendments"][0]["stage"] in CT.AMENDMENT_ACTIVE:
        _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.FAILED and a["result"] == "주입된 사후 검증 실패"
    fail_week = int(a["stage_week"])
    assert _civ(core)["cooldown"] == [[PRU, [LAW_SLOT_PRESS], fail_week + 26]]
    assert "시행 실패" in CT.REASON_KO["RESUBMIT_COOLDOWN"]
    monkeypatch.setattr(CT, "_post_checks", [])
    mm = _civ(core)["movements"][0]
    refused = 0
    while int(core.state.current_week) < fail_week + 26:
        if mm["awaiting"]:  # the government may answer this round: the same clause set is still refused
            assert CT.response_block(core.state, PRU, mm["id"], CT.AMEND, ["A09"])[0] == "RESUBMIT_COOLDOWN"
            refused += 1
        _week(core, ai=False)
        mm = _civ(core)["movements"][0]
    assert refused > 0 and int(core.state.current_week) == fail_week + 26
    assert mm["status"] in (CT.ORGANIZED, CT.DEADLOCK) and mm["awaiting"]
    assert CT.response_block(core.state, PRU, mm["id"], CT.AMEND, ["A09"])[0] == CT.OK


def test_all_against_is_not_shown_as_no_position():
    rule = {"quorum": 0.5, "majority": 0.6667}
    none = CT.vote_text({"yes": 0.0, "no": 0.0, "positioned": 0.0}, rule)
    against = CT.vote_text({"yes": 0.0, "no": 0.8, "positioned": 0.8}, rule)
    assert "입장 표명 없음" in none and "반대 100.0%" not in none
    assert "반대 100.0%" in against and "입장 표명 없음" not in against


def test_real_1836_vote_text_says_no_position(tmp_path):
    """REAL 1836 (no profile): no interest group takes a position on a constitutional clause."""
    core = _core(None)
    _week(core)
    from game.politics import bills as BL

    opt = registry().option("law.a02_parliamentary")
    vote = CT.package_vote(core.state, PRU, [{"category": "A02", "slot": int(opt.slot), "value": int(opt.value),
                                              "law_id": opt.id}], BL.pref_source())
    assert "입장 표명 없음" in CT.vote_text(vote, CT.approval_rule(core.state, PRU))


def test_ai_reads_the_conflict_code_and_answers_otherwise(tmp_path, frozen_spread):
    core = _two(tmp_path, player=GBR)  # FRA is AI here; its answers were held back by ai=False above
    ml, mn = _latest(core, LIB), _latest(core, NAT)
    pick = _frozen_touching_ok(core, ml["id"], _nat_cats(core))
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=ml["id"], response="AMENDMENT",
                                        categories=pick)], ai=False)
    snap = core.create_snapshot()
    assert snap.civil.codes[(mn["id"], CT.AGREE)] == "AMENDMENT_CONFLICT"
    cmds = evaluate_civil_responses(snap, FRA)
    assert all(c.response != CT.AGREE for c in cmds if c.movement_id == mn["id"])
