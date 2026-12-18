"""ETS-M44-CIVIL-TRANSITION: non-violent political movements and the legal constitutional transition path
(game.politics.civil_transition, isolated, OFF by default).

Two kinds of evidence are kept apart:

* REAL 1836 (no test profile): the real population, laws, treasury and interest-group power, and no historical
  ideology data. No movement can form; every country is shown as "unmeasured", never as "0 movements". The approval
  rules of the real 1836 constitutions and the real interest-group proxy vote (no IG takes a position) are checked.
* SYNTHETIC profiles (tmp_path, marked SYNTHETIC): available ideologies and initial shares on top of the real 1836
  state. Where a vote outcome needs a fixed distribution (inquorate, rejected), ideology spread is frozen for the
  test (lambda 0) and that is stated in the test.

Every profile is written to tmp_path; no real player save is touched.
"""

from __future__ import annotations

import copy
import json
import os

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.commands import ProposeBillCommand, RespondMovementCommand
from game.core.constants import (
    LAW_SLOT_EXECUTIVE,
    LAW_SLOT_LEGISLATURE,
    LAW_SLOT_PRESS,
    PROF_BUREAUCRAT,
    PROF_NAME_BY_ID,
)
from game.core.engine import SimulationCore
from game.core.experiment_save import (
    EXPERIMENT_VERSION,
    EXPERIMENT_VERSION_CIVIL,
    MSG_CIVIL_MISMATCH,
    MSG_NEEDS_OPT_IN,
    MSG_PLAIN_IN_CIVIL,
    context_of,
)
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.politics import civil_transition as CT
from game.politics import pol21 as P21
from game.politics.registry import registry

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

S1836 = "data/scenario_1836.json"
BRZ, DEI, FRA, GBR, PRU, USA = 0, 1, 2, 3, 4, 5
LIB, NAT = "ideo.classical_liberalism", "ideo.nationalism"
FARMER = PROF_NAME_BY_ID.index("FARMER")


def _profile(tmp_path, rows: dict, name="p") -> str:
    """SYNTHETIC profile. rows: tag -> (available ideologies, {profession or '*': {ideology: share}})."""
    prof = {"pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data", "available": {},
            "initial_share": []}
    for tag, (avail, shares) in rows.items():
        prof["available"][tag] = list(avail)
        for pn in PROF_NAME_BY_ID:
            sh = shares.get(pn, shares.get("*", {}))
            if sh:
                prof["initial_share"].append({"country": tag, "profession": pn, "shares": sh})
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(prof), encoding="utf-8")
    return str(p)


def _core(profile=None, player=PRU, seed=42, civil=True):
    core = SimulationCore.load_scenario(S1836, seed=seed, pol21=True, pol21_profile=profile, civil=civil)
    core.set_player_country(player)
    return core


def _week(core, cmds=(), ai=True):
    n = int(core.state.country_id.shape[0])
    if ai:
        cmds = list(cmds) + evaluate_all_ai_countries(core.create_snapshot(),
                                                      [c for c in range(n) if c != core.player_country_id])
    if cmds:
        core.enqueue_commands(list(cmds))
    m0 = core.state.total_system_money()
    core.step_week()
    assert abs(core.state.total_system_money() - m0) <= 1e-6 * max(1.0, m0)
    assert CT.errors(core.state) == [] if CT.is_on(core.state) else True
    return core


def _civ(core) -> dict:
    return core.state.pol21["civil"]


def _mov(core, c, ideology=LIB) -> dict:
    return next(m for m in _civ(core)["movements"] if int(m["country"]) == c and m["ideology"] == ideology
                and m["status"] in CT.ACTIVE)


def _events(core, kind) -> list:
    return [e for e in _civ(core)["ledger"] if e["event"] == kind]


def _laws(core, c, slots=(6, 7, 8, 9, 10, 14, 15)) -> tuple:
    return tuple(int(core.state.country_laws[c, s]) for s in slots)


def _rejected(core, cmd_type=RespondMovementCommand) -> list:
    return [r for c, r in core.last_command_rejections if isinstance(c, cmd_type)]


def _uniform(tmp_path, tags=("PRU",), share=0.45, name="uni"):
    return _profile(tmp_path, {t: ([LIB], {"*": {LIB: share}}) for t in tags}, name)


def _until_organized(core, tags=(PRU,), ai=True, ideology=LIB, limit=80):
    """Step until every listed country's movement is organised, checking the organisation rule each week exactly:
    a FORMING movement grows by min(1, organised share / full share) / organise weeks and is ORGANIZED in the week
    it reaches 1, never earlier. Returns right after that week (the government answers from the next week)."""
    tags = tuple(tags)
    for _ in range(limit):
        prev = {m["id"]: float(m["organization"]) for m in _civ(core)["movements"] if m["status"] == CT.FORMING}
        _week(core, ai=ai)
        mv = CT.rules()["movement"]
        for m in _civ(core)["movements"]:
            if m["id"] in prev and m["status"] in (CT.FORMING, CT.ORGANIZED):
                meas = m["measure"]
                met = meas["supporter_share"] >= mv["min_supporter_share"] and \
                    meas["organized_share"] >= mv["min_organized_share"]
                grown = min(1.0, prev[m["id"]] + (CT.organization_gain(meas["organized_share"]) if met else 0.0))
                assert float(m["organization"]) == pytest.approx(grown, abs=1e-12)
                assert (m["status"] == CT.ORGANIZED) == (grown >= 1.0 - 1e-12)
        latest = {}
        for m in _civ(core)["movements"]:  # the newest movement of (country, ideology), whatever its status now
            latest[(int(m["country"]), m["ideology"])] = m
        if all((c, ideology) in latest and latest[(c, ideology)]["status"] != CT.FORMING for c in tags):
            assert all(latest[(c, ideology)]["status"] != CT.DECLINED for c in tags)
            return core
    raise AssertionError(f"not organised within {limit} weeks")


def _organized(tmp_path, tags=("PRU",), player=PRU, ai=True, **kw):
    core = _core(_uniform(tmp_path, tags, **kw), player=player)
    codes = list(core.state.country_idx_to_code)
    return _until_organized(core, [codes.index(t) for t in tags], ai=ai)


@pytest.fixture
def frozen_spread(monkeypatch):
    """SYNTHETIC fixed distribution: ideology spread off (lambda 0) so a vote sees exactly the profile's shares."""
    bal = copy.deepcopy(P21.balance())
    bal["spread"]["lambda_base"] = 0.0
    bal["spread"]["lambda_crisis"] = 0.0
    monkeypatch.setattr(P21, "balance", lambda: bal)
    return bal


# ------------------------------------------------------------------------------------------- rules / OFF
def test_rules_cover_the_registry_and_every_number_is_marked_experimental():
    r = CT.rules()
    assert "TODO(balance)" in r["status"] and "Non-violent" in r["status"]
    assert r["tension"]["threshold"] == 0.75 and r["tension"]["max_failures"] == 3  # 8.3.29 initial values
    assert (r["tension"]["decay"], r["tension"]["gain"], r["tension"]["update_weeks"]) == (0.9, 0.1, 4)
    assert r["response"]["deliberation_weeks"] == 4 and r["response"]["resubmit_cooldown_weeks"] == 26
    reg = registry()
    a03 = [o.id for o in reg.category(LAW_SLOT_LEGISLATURE).options]
    a02 = [o.id for o in reg.category(LAW_SLOT_EXECUTIVE).options]
    table = {(x, y): CT.approval_rule_for(x, y) for x in a02 for y in a03}
    # a binding legislature votes; without one only a decree executive may enact; the rest has no rule
    for (x, y), rule in table.items():
        binding = r["approval"]["legislatures"][y]["binding"]
        if binding:
            assert rule["kind"] == "vote"
        elif x in r["approval"]["decree_executives"]:
            assert rule["kind"] == "decree"
        else:
            assert rule is None
    assert table[("law.a02_parliamentary", "law.a03_none")] is None


def test_off_has_no_block_and_the_command_is_refused():
    core = SimulationCore.load_scenario(S1836, seed=42, pol21=True)
    core.set_player_country(PRU)
    assert "civil" not in core.state.pol21 and core.create_snapshot().civil is None
    laws = core.state.country_laws.copy()
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=1, response="MAINTAIN")])
    assert _rejected(core) == ["CIVIL_OFF"] and np.array_equal(core.state.country_laws, laws)
    plain = SimulationCore.load_scenario(S1836, seed=42)
    plain.set_player_country(PRU)
    plain.enqueue_commands([RespondMovementCommand(country_id=PRU, movement_id=1, response="MAINTAIN")])
    plain.step_week()
    assert [r for c, r in plain.last_command_rejections if isinstance(c, RespondMovementCommand)] == ["CIVIL_OFF"]
    with pytest.raises(CT.CivilError):
        SimulationCore.load_scenario(S1836, seed=42, civil=True)  # needs the 2.1B/C runtime


# ------------------------------------------------------------------------------------------- REAL 1836
def test_real_1836_no_movement_forms_and_every_country_is_unmeasured_not_zero():
    """Real 1836 (no profile), all AI, 30 weeks: no ideology is available anywhere, so no movement forms. That is
    shown as unmeasured (no data), never as a measured zero; nothing in the law table changes."""
    core = _core()
    laws = core.state.country_laws.copy()
    for _ in range(30):
        _week(core)
    assert _civ(core)["movements"] == [] and _civ(core)["amendments"] == [] and _civ(core)["ledger"] == []
    v = core.create_snapshot().civil
    assert v.measure == (CT.UNMEASURED_NO_IDEOLOGY,) * 6
    assert np.array_equal(core.state.country_laws, laws)


def test_real_1836_constitutions_and_the_real_proxy_vote_on_a_reform():
    """What the real data can carry: the approval rule of each real 1836 constitution, and the real interest-group
    proxy vote on a reform (PRU A02 -> parliamentary). Without ideology data no IG takes a position: positioned 0,
    INQUORATE, never approved by bypassing the quorum. Only DEI (personal autocracy, no legislature) enacts by
    decree."""
    core = _core()
    _week(core)
    kinds = {c: (CT.approval_rule(core.state, c) or {}).get("kind") for c in range(6)}
    assert kinds == {BRZ: "vote", DEI: "decree", FRA: "vote", GBR: "vote", PRU: "vote", USA: "vote"}
    assert CT.approval_rule(core.state, GBR)["bodies"] == 2 and CT.approval_rule(core.state, PRU)["bodies"] == 1
    from game.politics import bills as BL

    opt = registry().option("law.a02_parliamentary")
    cl = [{"category": "A02", "slot": int(opt.slot), "value": int(opt.value), "law_id": opt.id}]
    vote = CT.package_vote(core.state, PRU, cl, BL.pref_source())
    assert vote["positioned"] == 0.0 and vote["rows"] and all(r["s"] is None for r in vote["rows"])
    assert CT._judge(vote, CT.approval_rule(core.state, PRU)) == CT.INQUORATE


# ------------------------------------------------------------------------------------------- SYNTHETIC path
def test_measured_zero_is_told_apart_from_unmeasured(tmp_path):
    core = _core(_profile(tmp_path, {"PRU": ([LIB], {"*": {LIB: 0.03}})}))
    for _ in range(10):
        _week(core)
    v = core.create_snapshot().civil
    assert v.measure[PRU] == "측정함: 발현 이념 1개, 기록된 운동 0개"
    assert v.measure[FRA] == CT.UNMEASURED_NO_IDEOLOGY


def test_organised_demand_is_real_people_with_regions_and_interest_groups(tmp_path):
    core = _core(_uniform(tmp_path))
    _week(core)
    m = _mov(core, PRU)
    assert m["status"] == CT.FORMING and m["formed_week"] == 0 and m["organization"] == 0.0  # first week is 0
    _until_organized(core)
    m = _mov(core, PRU)
    # PRU's real organised share (~4%) is below the 10% full share: slower than the 8-week minimum
    assert m["measure"]["organized_share"] < CT.rules()["movement"]["full_organization_share"]
    assert m["status"] == CT.ORGANIZED and m["organized_week"] > 8 and m["awaiting"]
    assert m["deadline_week"] == m["organized_week"] + 4 and m["organization"] == pytest.approx(1.0)
    meas = m["measure"]
    pop = int(core.state.pop_size[core.state.region_owner_country_id[core.state.pop_region_id] == PRU].sum())
    assert meas["population"] == pop and 0 < meas["supporters"] < pop and meas["organized"] < meas["supporters"]
    assert meas["regions_with_supporters"] > 1 and len(meas["top_regions"]) == 5
    assert m["participating_igs"] and m["ig_support"] > 0.5
    assert [cl["category"] for cl in m["package"]] == ["A01", "A02", "A03", "A04", "A05", "A09", "A10"]
    assert m["resources"] == 0.0  # organisation funds are not implemented: shown as 0, not invented
    assert [e["event"] for e in _civ(core)["ledger"]] == ["MOVEMENT_FORMING", "MOVEMENT_ORGANIZED"]


def test_movements_organise_at_different_weeks_by_their_real_organised_share(tmp_path):
    """Same SYNTHETIC share (45% liberals) in PRU and USA: the real participation and assembly law differ, so the
    organised shares differ and the movements organise at different weeks (no common date, no row order)."""
    core = _core(_uniform(tmp_path, ("PRU", "USA")))
    _until_organized(core, (PRU, USA))
    mp, mu = (next(m for m in _civ(core)["movements"] if int(m["country"]) == c) for c in (PRU, USA))
    assert mp["formed_week"] == mu["formed_week"] == 0
    assert mu["measure"]["organized_share"] > mp["measure"]["organized_share"]
    assert mu["organized_week"] < mp["organized_week"]
    assert mu["organized_week"] == 8  # at or above the full share: the 8-week minimum


def test_pass_flow_amendment_is_voted_then_implemented_atomically_and_changes_the_procedure(tmp_path):
    """Player PRU answers its organised movement with a legal amendment of A02/A03/A09: 4 weeks of deliberation,
    the estates' proxy vote (quorum and constitutional majority), next week one atomic commit. The next approval
    procedure follows the new constitution."""
    core = _organized(tmp_path)
    m = _mov(core, PRU)
    before = _laws(core, PRU)
    rule0 = CT.approval_rule(core.state, PRU)
    assert rule0["a02"] == "law.a02_personal_autocracy" and rule0["a03"] == "law.a03_estates"
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A09", "A02", "A03"))])
    assert _rejected(core) == []
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.DELIBERATION and [cl["category"] for cl in a["clauses"]] == ["A02", "A03", "A09"]
    for k in range(4):
        _week(core)
        assert _laws(core, PRU) == before  # nothing changes before the implementation week
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.APPROVED and a["vote"]["kind"] == "vote" and a["vote"]["outcome"] == CT.APPROVED
    assert a["vote"]["positioned"] >= 0.5 and a["vote"]["yes"] / a["vote"]["positioned"] >= 0.6667
    assert _laws(core, PRU) == before
    _week(core)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.IMPLEMENTED
    reg = registry()
    assert reg.option_at(LAW_SLOT_EXECUTIVE, int(core.state.country_laws[PRU, LAW_SLOT_EXECUTIVE])).id == \
        "law.a02_parliamentary"
    assert reg.option_at(LAW_SLOT_LEGISLATURE, int(core.state.country_laws[PRU, LAW_SLOT_LEGISLATURE])).id == \
        "law.a03_unicameral"
    assert reg.option_at(LAW_SLOT_PRESS, int(core.state.country_laws[PRU, LAW_SLOT_PRESS])).id == "law.a09_limited"
    changed = [i for i, (x, y) in enumerate(zip(before, _laws(core, PRU))) if x != y]
    assert changed == [1, 2, 5]  # exactly the three clauses (A02, A03, A09)
    rule1 = CT.approval_rule(core.state, PRU)
    assert (rule1["a02"], rule1["a03"]) == ("law.a02_parliamentary", "law.a03_unicameral")
    m = _mov(core, PRU)
    assert m["failures"] == 0 and set(m["package"][i]["category"] for i in range(7)) >= {"A01", "A04"}
    assert [cl["category"] for cl in CT._unresolved(core.state, m)] == ["A01", "A04", "A05", "A10"]
    assert len(_events(core, "IMPLEMENTED")) == 1 and len(_events(core, "VOTE")) == 1


def test_administrative_cost_moves_from_treasury_to_real_staff_exactly(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    st = core.state
    staff = CT._admin_staff(st, PRU)
    assert staff.size > 0 and np.all(st.pop_profession[staff] == PROF_BUREAUCRAT)
    t0, cash0, m0 = float(st.country_treasury[PRU]), st.pop_cash.copy(), st.total_system_money()
    code, ev = CT.respond(st, PRU, m["id"], CT.AMEND, ["A09"])
    assert code == CT.OK and ev[0]["cost"] == 5000.0
    assert float(st.country_treasury[PRU]) == pytest.approx(t0 - 5000.0, abs=1e-6)
    gained = st.pop_cash - cash0
    assert gained[staff].sum() == pytest.approx(5000.0, abs=1e-6)
    assert np.count_nonzero(np.delete(gained, staff)) == 0
    assert st.total_system_money() == pytest.approx(m0, abs=1e-6)


def test_refusals_change_nothing_and_give_the_same_code_to_ui_ai_and_engine(tmp_path):
    core = _organized(tmp_path, tags=("PRU", "FRA"), ai=False)
    st = core.state
    m = _mov(core, PRU)
    mf = _mov(core, FRA)
    v = core.create_snapshot().civil
    cases = [
        ((PRU, m["id"], "AGREEMENT", ()), "HARD_EXISTENCE"),  # the demand includes a republic (A01)
        ((FRA, m["id"], "MAINTAIN", ()), "NOT_OWN"),
        ((PRU, 999, "MAINTAIN", ()), "NO_SUCH_MOVEMENT"),
        ((PRU, m["id"], "SURRENDER", ()), "BAD_RESPONSE"),
        ((PRU, m["id"], "AMENDMENT", ("A11",)), "BAD_CLAUSES"),
    ]
    assert v.codes[(m["id"], "AGREEMENT")] == "HARD_EXISTENCE" and v.codes[(mf["id"], "MAINTAIN")] == "OK"
    blk = json.dumps(_civ(core), sort_keys=True)
    laws, treas = st.country_laws.copy(), st.country_treasury.copy()
    for (c, mid, resp, cats), want in cases:
        assert CT.response_block(st, c, mid, resp, list(cats) if cats else None)[0] == want
        assert CT.respond(st, c, mid, resp, list(cats) if cats else None) == (want, [])
    assert json.dumps(_civ(core), sort_keys=True) == blk
    assert np.array_equal(st.country_laws, laws) and np.array_equal(st.country_treasury, treas)
    # budget: below the cost -> refused; the engine rejects the command with the very code
    st.country_treasury[PRU] = 4999.0
    assert CT.response_block(st, PRU, m["id"], "AMENDMENT")[0] == "BUDGET"
    assert core.create_snapshot().civil.codes[(m["id"], "AMENDMENT")] == "BUDGET"
    assert core.create_snapshot().civil.codes[(m["id"], "MAINTAIN")] == "OK"  # maintaining costs nothing


def test_no_admin_staff_is_refused(tmp_path, monkeypatch):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    monkeypatch.setattr(CT, "_admin_staff", lambda state, c: np.zeros(0, dtype=np.int64))
    assert CT.response_block(core.state, PRU, m["id"], "AMENDMENT")[0] == "NO_ADMIN_STAFF"
    assert CT.response_block(core.state, PRU, m["id"], "MAINTAIN")[0] == "OK"


def test_one_answer_per_round_and_one_amendment_at_a_time(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A09",)),
                 RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="MAINTAIN")], ai=False)
    assert _rejected(core) == ["NOT_AWAITING"]  # the second answer of the same round
    assert len(_civ(core)["amendments"]) == 1


def test_result_must_be_governable_and_dei_enacts_by_decree(tmp_path, frozen_spread):
    """DEI (personal autocracy, no legislature): A02 -> parliamentary alone would leave a parliamentary executive
    without a legislature (no approval rule): refused. With A03 it is accepted and enacted by decree. SYNTHETIC
    fixed distribution: DEI's low participation organises slowly and natural spread would let it decline first."""
    core = _organized(tmp_path, tags=("DEI",), player=DEI, ai=False, share=0.9)  # DEI: low participation
    m = _mov(core, DEI)
    v = core.create_snapshot().civil
    assert v.subset_codes[(m["id"], ("A02",))] == "RESULT_UNGOVERNABLE"
    assert v.subset_codes[(m["id"], ("A02", "A03"))] == "OK"
    assert CT.response_block(core.state, DEI, m["id"], "AMENDMENT", ["A02"])[0] == "RESULT_UNGOVERNABLE"
    _week(core, [RespondMovementCommand(country_id=DEI, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A02", "A03"))], ai=False)
    for _ in range(5):
        _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.IMPLEMENTED and a["vote"]["kind"] == "decree" and a["vote"]["binding"] is False
    assert (CT.approval_rule(core.state, DEI) or {}).get("kind") == "vote"  # the new legislature votes from now on


def test_constitution_without_a_rule_is_fail_closed(tmp_path):
    core = _organized(tmp_path, ai=False)
    reg = registry()
    st = core.state
    st.country_laws[PRU, LAW_SLOT_EXECUTIVE] = reg.option("law.a02_parliamentary").value
    st.country_laws[PRU, LAW_SLOT_LEGISLATURE] = reg.option("law.a03_none").value
    m = _mov(core, PRU)
    assert CT.approval_rule(st, PRU) is None
    assert CT.response_block(st, PRU, m["id"], "AMENDMENT", ["A09"])[0] == "AUTHORITY_UNDEFINED"


def test_inquorate_is_never_bypassed_and_counts_as_a_failed_negotiation(tmp_path, frozen_spread):
    """SYNTHETIC fixed distribution: the farmers (rural producers, ~59% of PRU's interest-group power) hold no
    ideology, the rest 90% classical liberals. Their proxy vote is inquorate: nothing is implemented, the package
    may not be resubmitted for 26 weeks, the round counts as a failed negotiation."""
    rows = {"PRU": ([LIB], {**{pn: {LIB: 0.9} for pn in PROF_NAME_BY_ID if pn != "FARMER"}, "FARMER": {}})}
    core = _until_organized(_core(_profile(tmp_path, rows, "inq")), ai=False)
    m = _mov(core, PRU)
    before = _laws(core, PRU)
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A09",))], ai=False)
    for _ in range(5):
        _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.INQUORATE and a["vote"]["positioned"] < 0.5 and "정족수 미달" in a["result"]
    assert _laws(core, PRU) == before
    m = _mov(core, PRU)
    assert m["failures"] == 1 and m["failures_total"] == 1
    assert _civ(core)["cooldown"] == [[PRU, [LAW_SLOT_PRESS], a["stage_week"] + 26]]
    for _ in range(4):
        _week(core, ai=False)
    m = _mov(core, PRU)
    assert m["awaiting"]
    assert CT.response_block(core.state, PRU, m["id"], "AMENDMENT", ["A09"])[0] == "RESUBMIT_COOLDOWN"
    assert CT.response_block(core.state, PRU, m["id"], "AMENDMENT", ["A02", "A09"])[0] == "OK"  # another package


def test_rejected_by_the_opposing_majority(tmp_path, frozen_spread):
    """SYNTHETIC fixed distribution: farmers hold nationalism (prefers the estates; not available, so no movement of
    its own), the rest classical liberals. The proxy vote on A03 -> unicameral is quorate and rejected."""
    rows = {"PRU": ([LIB], {**{pn: {LIB: 0.9} for pn in PROF_NAME_BY_ID if pn != "FARMER"}, "FARMER": {NAT: 0.9}})}
    core = _until_organized(_core(_profile(tmp_path, rows, "rej")), ai=False)
    m = _mov(core, PRU)
    v = core.create_snapshot().civil
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A03",))], ai=False)
    for _ in range(5):
        _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.REJECTED and a["vote"]["positioned"] >= 0.5
    assert a["vote"]["yes"] / a["vote"]["positioned"] < 0.6667 and "부결" in a["result"]
    assert _mov(core, PRU)["failures"] == 1 and v.projected[m["id"]]["outcome"] in (CT.APPROVED, CT.REJECTED)


def test_deadlock_needs_failures_and_tension_together(tmp_path):
    """No answer for many rounds: failures reach 3 twelve weeks after organisation but tension is far below .75
    (still ORGANIZED). Tension T' = .9T + .1 Friction every 4 weeks reaches .75 only at the 18th update (organised
    week + 72): DEADLOCK then, with both conditions recorded. The week follows the movement's organisation, not a
    calendar date."""
    core = _organized(tmp_path, ai=False)
    org = int(_mov(core, PRU)["organized_week"])
    for _ in range(12):
        _week(core, ai=False)
    m = _mov(core, PRU)
    assert m["failures"] >= 3 and m["tension"] < 0.75 and m["status"] == CT.ORGANIZED
    while int(core.state.current_week) < org + 72:
        _week(core, ai=False)
        assert _mov(core, PRU)["status"] == CT.ORGANIZED
    _week(core, ai=False)
    m = _mov(core, PRU)
    assert m["status"] == CT.DEADLOCK and m["deadlock_week"] == org + 72
    f = m["friction"]
    assert f["d_source"] == "fallback_unresolved_share" and f["D_core"] == 1.0 and f["D_soft"] == 1.0
    assert f["friction"] == pytest.approx(0.90)
    assert m["tension"] == pytest.approx(0.9 * (1 - 0.9 ** 18))
    ev = _events(core, "DEADLOCK")
    assert len(ev) == 1 and ev[0]["detail"]["failures"] >= 3 and ev[0]["detail"]["tension"] >= 0.75


def test_each_condition_alone_does_not_deadlock(tmp_path):
    """Condition isolation on the real weekly code (block values set by hand, SYNTHETIC): high tension with too few
    failures, and many failures with low tension, both stay ORGANIZED."""
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    m["tension"], m["failures"], m["failures_total"] = 0.95, 0, 0  # deadline: one no-answer -> 1 failure
    for _ in range(4):
        _week(core, ai=False)
    m = _mov(core, PRU)
    assert m["failures"] == 1 and m["tension"] >= 0.75 and m["status"] == CT.ORGANIZED
    m["tension"], m["failures"], m["failures_total"] = 0.0, 9, 9
    for _ in range(4):
        _week(core, ai=False)
    m = _mov(core, PRU)
    assert m["failures"] == 10 and m["tension"] < 0.75 and m["status"] == CT.ORGANIZED


def test_deadlock_pauses_bills_and_a_legal_amendment_ends_it(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    m["tension"], m["failures"], m["failures_total"] = 0.95, 2, 2
    for _ in range(4):
        _week(core, ai=False)  # first deadline: third failure + tension update -> DEADLOCK
    m = _mov(core, PRU)
    assert m["status"] == CT.DEADLOCK
    from game.politics import bills as BL

    law = next(o.id for o in registry().category("A11").options
               if BL.eligibility(core.state, PRU, o.id, True)[0] == BL.OK)
    _week(core, [ProposeBillCommand(country_id=PRU, law_id=law)], ai=False)
    bill = core.state.pol21["bills"]["bills"][0]
    for _ in range(6):
        _week(core, ai=False)
    assert bill["stage"] == "PROPOSED" and bill["paused"] == "CIVIL_DEADLOCK" and bill["progress"] == 0
    m = _mov(core, PRU)
    assert m["awaiting"]
    cats = tuple(cl["category"] for cl in CT._unresolved(core.state, m))
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=cats)], ai=False)
    for _ in range(6):
        _week(core, ai=False)
    mm = next(x for x in _civ(core)["movements"] if x["id"] == m["id"])
    assert mm["status"] == CT.RESOLVED and _civ(core)["amendments"][0]["stage"] == CT.IMPLEMENTED
    assert bill["paused"] == "" and bill["stage"] != "PROPOSED"  # resumed where it stopped
    led = [e["event"] for e in core.state.pol21["bills"]["ledger"] if e["bill_id"] == bill["bill_id"]]
    assert led.count("PAUSED") == 1 and led.count("RESUMED") == 1


def test_agreement_freezes_other_amendments_and_is_reviewed_at_expiry(tmp_path, frozen_spread):
    """FRA: a nationalist movement (no regime-existence demand) and a liberal one. A temporary agreement with the
    nationalists freezes their demanded slots for the liberals' amendments; tension pauses; at expiry the demand is
    reviewed and a new round starts. SYNTHETIC fixed distribution: the shares stay as profiled for the whole 52-week
    agreement, so the test is about the agreement and not about natural ideology spread."""
    rows = {"FRA": ([LIB, NAT], {"*": {LIB: 0.45, NAT: 0.40}})}
    core = _core(_profile(tmp_path, rows, "fra2"), player=FRA)
    _until_organized(core, (FRA,), ai=False)
    _until_organized(core, (FRA,), ai=False, ideology=NAT)
    ml, mn = _mov(core, FRA, LIB), _mov(core, FRA, NAT)
    wk = int(core.state.current_week)
    nat_slots = {cl["category"] for cl in mn["package"]}
    assert mn["status"] == CT.ORGANIZED and "A01" not in nat_slots
    _week(core, [RespondMovementCommand(country_id=FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    mn = _mov(core, FRA, NAT)
    until = int(mn["agreement_until"])
    assert mn["status"] == CT.AGREEMENT and until == wk + 52
    v = core.create_snapshot().civil
    shared = sorted(nat_slots & {cl["category"] for cl in CT._unresolved(core.state, ml)})
    assert shared
    assert CT.response_block(core.state, FRA, ml["id"], "AMENDMENT", shared[:1])[0] == "FROZEN"
    other = [c for c in (cl["category"] for cl in CT._unresolved(core.state, ml)) if c not in nat_slots and c != "A01"]
    assert CT.response_block(core.state, FRA, ml["id"], "AMENDMENT", other[:1])[0] in ("OK", "RESULT_UNGOVERNABLE")
    t0 = mn["tension"]
    while int(core.state.current_week) < until:
        _week(core, ai=False)
        assert _mov(core, FRA, NAT)["tension"] == t0 and _mov(core, FRA, NAT)["status"] == CT.AGREEMENT
    _week(core, ai=False)
    mn = _mov(core, FRA, NAT)
    assert mn["status"] == CT.ORGANIZED and mn["awaiting"] and len(_events(core, "AGREEMENT_EXPIRED_REVIEW")) == 1
    assert v.codes[(mn["id"], "MAINTAIN")] == "NOT_AWAITING"  # the snapshot taken during the agreement


def test_atomic_failure_injection_changes_nothing(tmp_path, monkeypatch):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    before = core.state.country_laws.copy()
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A02", "A03", "A09"))], ai=False)
    for _ in range(4):
        _week(core, ai=False)
    assert _civ(core)["amendments"][0]["stage"] == CT.APPROVED
    seen = []

    def inject(trial, c, clauses):
        seen.append(int(trial.country_laws[c, LAW_SLOT_LEGISLATURE]))  # the staged table had every clause
        return "주입한 후속 검증 실패"

    monkeypatch.setattr(CT, "_post_checks", [inject])
    _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert seen and a["stage"] == CT.FAILED and a["result"] == "주입한 후속 검증 실패"
    assert np.array_equal(core.state.country_laws, before)
    assert _mov(core, PRU)["failures"] == 1


def test_changed_law_between_approval_and_implementation_fails_without_writing(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A02", "A09"))], ai=False)
    for _ in range(4):
        _week(core, ai=False)
    reg = registry()
    core.state.country_laws[PRU, LAW_SLOT_PRESS] = reg.option("law.a09_guaranteed").value
    before = core.state.country_laws.copy()
    _week(core, ai=False)
    a = _civ(core)["amendments"][0]
    assert a["stage"] == CT.FAILED and "A09" in a["result"]
    assert np.array_equal(core.state.country_laws, before)  # A02 was not written either


# ------------------------------------------------------------------------------------------- save / resume
def test_save_resume_never_votes_or_implements_twice(tmp_path):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    _week(core, [RespondMovementCommand(country_id=PRU, movement_id=m["id"], response="AMENDMENT",
                                        categories=("A02", "A03", "A09"))], ai=False)
    for _ in range(3):
        _week(core, ai=False)
    p_delib = save_simulation(core, tmp_path / "delib.sav")  # 3/4 weeks of deliberation
    _week(core, ai=False)
    p_appr = save_simulation(core, tmp_path / "appr.sav")  # approved, not yet implemented
    _week(core, ai=False)
    p_impl = save_simulation(core, tmp_path / "impl.sav")
    ref_hash = core.state.compute_state_hash()
    ctx = context_of(core)
    for p in (p_delib, p_appr, p_impl):
        c2 = load_simulation(p, ctx)
        assert c2.player_country_id == PRU and CT.errors(c2.state) == []
        while int(c2.state.current_week) < int(core.state.current_week):
            _week(c2, ai=False)
        for _ in range(2):
            _week(c2, ai=False)
        led = [e["event"] for e in c2.state.pol21["civil"]["ledger"]]
        assert led.count("VOTE") == 1 and led.count("IMPLEMENTED") == 1
    c3 = load_simulation(p_impl, ctx)
    assert c3.state.compute_state_hash() == ref_hash


def test_resumed_runs_are_identical_and_deterministic(tmp_path):
    core = _organized(tmp_path, tags=("PRU", "FRA"))
    path = save_simulation(core, tmp_path / "w9.sav")
    a = load_simulation(path, context_of(core))
    b = load_simulation(path, context_of(core))
    for _ in range(12):
        _week(a)
        _week(b)
    assert a.state.compute_state_hash() == b.state.compute_state_hash()
    assert a.state.pol21["civil"] == b.state.pol21["civil"]


def test_save_envelope_and_session_kinds(tmp_path):
    core = _organized(tmp_path, ai=False)
    path = save_simulation(core, tmp_path / "civil.sav")
    import msgpack
    import zstandard as zstd

    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    assert env["__experiment_version__"] == EXPERIMENT_VERSION_CIVIL and "civil" in env["state"]["pol21"]
    plain = SimulationCore.load_scenario(S1836, seed=42, pol21=True)
    plain.set_player_country(PRU)
    with pytest.raises(SaveLoadError, match="정치운동·헌정 전환 시험 저장"):
        load_simulation(path, context_of(plain))
    plain_path = save_simulation(plain, tmp_path / "plain.sav")
    env2 = msgpack.unpackb(zstd.ZstdDecompressor().decompress(plain_path.read_bytes()), raw=False)
    assert env2["__experiment_version__"] == EXPERIMENT_VERSION and "civil" not in env2["state"]["pol21"]
    with pytest.raises(SaveLoadError) as e:
        load_simulation(plain_path, context_of(core))
    assert str(e.value) == MSG_PLAIN_IN_CIVIL
    off = SimulationCore.load_scenario(S1836, seed=42)
    with pytest.raises(SaveLoadError) as e:
        load_simulation(path, context_of(off))
    assert str(e.value) == MSG_NEEDS_OPT_IN
    assert MSG_CIVIL_MISMATCH.startswith("정치운동·헌정 전환 시험 저장")
    # a plain 2.1B/C save still opens in a plain session
    assert load_simulation(plain_path, context_of(plain)).state.compute_state_hash() == \
        plain.state.compute_state_hash()


@pytest.mark.parametrize("tamper", ["dup_id", "tension", "stage", "uid", "missing", "seq", "two_active"])
def test_corrupt_civil_block_is_refused(tmp_path, tamper):
    core = _organized(tmp_path, ai=False)
    m = _mov(core, PRU)
    CT.respond(core.state, PRU, m["id"], CT.AMEND, ["A09"])
    blk = core.state.pol21["civil"]
    if tamper == "dup_id":
        blk["movements"].append(copy.deepcopy(blk["movements"][0]))
    elif tamper == "tension":
        blk["movements"][0]["tension"] = float("nan")
    elif tamper == "stage":
        blk["amendments"][0]["stage"] = "ENACTED_BY_FORCE"
    elif tamper == "uid":
        blk["movements"][0]["country_uid"] = 123456
    elif tamper == "missing":
        del blk["amendments"]
    elif tamper == "seq":
        blk["ledger"][0]["seq"] = 7
    elif tamper == "two_active":
        a2 = copy.deepcopy(blk["amendments"][0])
        a2["id"] = 2
        blk["next_amendment_id"] = 3
        blk["amendments"].append(a2)
    with pytest.raises(SaveLoadError):
        path = save_simulation(core, tmp_path / "bad.sav")
        load_simulation(path, context_of(core))


# ------------------------------------------------------------------------------------------- AI
def test_ai_answers_with_the_same_codes_and_never_for_the_player(tmp_path):
    """FRA and PRU are AI here (player GBR): each AI answers only its own awaiting movement, through the command
    path, once per round, in the week after its own movement organised (their organisation weeks differ); a
    projected passing vote -> amendment."""
    from game.ai.civil_ai import evaluate_civil_responses

    core = _core(_uniform(tmp_path, ("PRU", "FRA")), player=GBR)
    first = {}
    for _ in range(80):
        snap = core.create_snapshot()
        assert evaluate_civil_responses(snap, GBR) == []
        for c in (PRU, FRA):
            cmds = evaluate_civil_responses(snap, c)
            if cmds and c not in first:
                assert len(cmds) == 1 and cmds[0].country_id == c and cmds[0].response == "AMENDMENT"
                assert snap.civil.codes[(cmds[0].movement_id, "AMENDMENT")] == "OK"
                first[c] = int(core.state.current_week)
            elif c in first:
                assert cmds == []  # answered: nothing more while its amendment is pending
        _week(core)
        assert _rejected(core) == []
        if len(first) == 2:
            break
    for c in (PRU, FRA):
        m = next(x for x in _civ(core)["movements"] if int(x["country"]) == c)
        assert first[c] == int(m["organized_week"]) + 1
        a = [x for x in _civ(core)["amendments"] if int(x["country"]) == c]
        assert len(a) == 1 and int(a[0]["submitted_week"]) == first[c]
    assert first[PRU] != first[FRA]  # different organised shares -> different weeks, not row order
