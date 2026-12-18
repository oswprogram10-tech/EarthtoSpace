"""ETS-M44 multilateral customs union on the common treaty flow (isolated 1836 treaty pilot, OFF by default):
members, territory and exceptions, separate signature/ratification/entry dates, calendar, scope of the duty
effect, save/resume without double booking, and damaged-save refusal. Kernel settlement: see
tests/test_m4_4_customs_union_kernel.py."""

from __future__ import annotations

import copy
import json

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order)
from game.core.commands import CustomsUnionActionCommand, ProposeCustomsUnionCommand
from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    LAW_SLOT_TRADE,
    STRATEGIC_MARKET_START,
    TRADE_LAW_ISOLATIONISM,
)
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.diplomacy import customs_union as CU
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F

S1836 = "data/scenario_1836.json"
SEED = 1000


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def _idx(st, code: str) -> int:
    return list(st.country_idx_to_code).index(code)


def _on(seed: int = SEED) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, treaty_pilot=True)
    core.set_player_country(_idx(core.state, "PRU"))
    return core


def _rej(core) -> list[str]:
    return [r for c, r in core.last_command_rejections
            if isinstance(c, (ProposeCustomsUnionCommand, CustomsUnionActionCommand))]


def _week(core, cmds=()) -> list[str]:
    st = core.state
    core.enqueue_commands(list(cmds))
    m0 = st.total_system_money()
    core.step_week()
    assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned,
                                                    rel=1e-9, abs=1e-3)
    assert T.errors(st) == []
    return _rej(core)


def _u(st, uid: int = 1) -> dict:
    return next(u for u in st.m44_treaty[CU.KEY]["unions"] if u["id"] == uid)


def _m(st, code: str, uid: int = 1) -> dict:
    return next(m for m in _u(st, uid)["members"] if m["code"] == code)


def _act(st, code: str, action: str, uid: int = 1) -> CustomsUnionActionCommand:
    return CustomsUnionActionCommand(_idx(st, code), uid, action)


def _propose(st, by: str, to: tuple[str, ...], **kw) -> ProposeCustomsUnionCommand:
    kw.setdefault("cet_rate", CU.CET_DEFAULT)
    kw.setdefault("entry_delay_weeks", 2)
    kw.setdefault("duration_weeks", 20)
    return ProposeCustomsUnionCommand(_idx(st, by), tuple(_idx(st, c) for c in to), **kw)


def _in_force(seed: int = SEED, **kw) -> SimulationCore:
    """PRU proposes to FRA and GBR in week 0, both sign in week 1, PRU and FRA ratify in week 2 (entry week 4),
    GBR has signed but not ratified. Returns the core at the start of week 4 (before the entry week runs)."""
    core = _on(seed)
    st = core.state
    assert _week(core, [_propose(st, "PRU", ("FRA", "GBR"), **kw)]) == []
    assert _week(core, [_act(st, "FRA", "cu_sign"), _act(st, "GBR", "cu_sign")]) == []
    assert _week(core, [_act(st, "PRU", "cu_ratify"), _act(st, "FRA", "cu_ratify")]) == []
    assert _week(core) == []
    return core


# ----------------------------------------------------------------------------------------------- OFF default
def test_off_by_default_refused_and_nothing_changes():
    core = SimulationCore.load_scenario(S1836, seed=SEED)
    st = core.state
    h = st.compute_state_hash()
    core.enqueue_commands([ProposeCustomsUnionCommand(4, (2, 3), 0.125)])
    core.step_week()
    assert _rej(core) == ["M44A_OFF"] and not st.m44_treaty
    assert CU.view(st) is None and CU.market_arrays(st) is None
    assert h != st.compute_state_hash()  # the week ran


def test_on_without_a_union_has_no_customs_key():
    core = _on()
    for _ in range(3):
        _week(core)
    assert CU.KEY not in core.state.m44_treaty and CU.market_arrays(core.state) is None
    v = CU.view(core.state)
    assert v is not None and v.unions == () and v.propose_all[core.player_country_id] == T.OK


# ---------------------------------------------------------------------------------------------- life cycle
def test_multilateral_life_cycle_with_separate_member_dates():
    core = _in_force()
    st = core.state
    u = _u(st)
    assert u["status"] == CU.RATIFIED and u["entry_week"] == 4 and u["end_week"] == 24
    assert u["type"] == CU.TREATY_TYPE_CU and u["cet_rate"] == 0.125
    pru, fra, gbr = _m(st, "PRU"), _m(st, "FRA"), _m(st, "GBR")
    assert (pru["signed_week"], fra["signed_week"], gbr["signed_week"]) == (0, 1, 1)
    assert (pru["ratified_week"], fra["ratified_week"], gbr["ratified_week"]) == (2, 2, -1)
    assert (pru["entry_week"], fra["entry_week"], gbr["entry_week"]) == (4, 4, -1)
    assert gbr["status"] == CU.M_SIGNED
    _week(core)  # week 4: entry into force for PRU and FRA only
    u = _u(st)
    assert u["status"] == CU.IN_FORCE
    assert [m["status"] for m in u["members"]] == [CU.M_IN_FORCE, CU.M_IN_FORCE, CU.M_SIGNED]
    assert _week(core, [_act(st, "GBR", "cu_ratify")]) == []  # week 5: GBR's own entry is week 7
    assert _m(st, "GBR")["entry_week"] == 7 and _m(st, "GBR")["status"] == CU.M_RATIFIED
    _week(core)
    assert _m(st, "GBR")["status"] == CU.M_RATIFIED
    _week(core)  # week 7
    assert _m(st, "GBR")["status"] == CU.M_IN_FORCE
    assert _week(core, [_act(st, "FRA", "cu_leave")]) == []  # week 8: notice
    fra = _m(st, "FRA")
    assert fra["notice_week"] == 8 and fra["leave_week"] == 8 + CU.NOTICE_WEEKS
    while st.current_week <= fra["leave_week"]:
        _week(core)
    assert _m(st, "FRA")["status"] == CU.M_LEFT and _u(st)["status"] == CU.IN_FORCE  # PRU + GBR remain
    assert _week(core, [_act(st, "GBR", "cu_leave")]) == []
    leave = _m(st, "GBR")["leave_week"]
    while st.current_week <= leave:
        _week(core)
    u = _u(st)
    assert u["status"] == CU.TERMINATED and u["closed_week"] == leave
    impl = [r["week"] for r in st.m44_treaty[CU.KEY]["ledger"] if r["event"] == "IMPLEMENTED"]
    assert impl == list(range(4, leave)) and u["weeks_applied"] == leave - 4
    assert [r["event"] for r in st.m44_treaty[CU.KEY]["ledger"] if r["event"] not in ("IMPLEMENTED",)] == [
        "PROPOSED", "SIGNED", "SIGNED", "RATIFIED", "RATIFIED", "IN_FORCE", "RATIFIED", "MEMBER_IN_FORCE",
        "NOTICE", "LEFT", "NOTICE", "LEFT"]


def test_expiry_at_end_week():
    core = _in_force(duration_weeks=12)
    st = core.state
    while st.current_week <= 16:
        _week(core)
    u = _u(st)
    assert u["status"] == CU.EXPIRED and u["closed_week"] == 16 and u["weeks_applied"] == 12
    assert all(m["status"] == CU.M_ENDED for m in u["members"])


def test_too_few_signatures_rejected_and_decline_recorded():
    core = _on()
    st = core.state
    _week(core, [_propose(st, "PRU", ("FRA", "GBR"))])
    _week(core, [_act(st, "FRA", "cu_decline"), _act(st, "GBR", "cu_decline")])
    u = _u(st)
    assert u["status"] == CU.REJECTED
    assert [m["status"] for m in u["members"]] == [CU.M_ENDED, CU.M_DECLINED, CU.M_DECLINED]


def test_one_decline_still_leaves_a_union_of_the_others():
    core = _on()
    st = core.state
    _week(core, [_propose(st, "PRU", ("FRA", "GBR"))])
    _week(core, [_act(st, "FRA", "cu_sign"), _act(st, "GBR", "cu_decline")])
    assert _u(st)["status"] == CU.SIGNED and _m(st, "GBR")["status"] == CU.M_DECLINED


def test_one_ratification_alone_never_schedules_entry():
    core = _on()
    st = core.state
    _week(core, [_propose(st, "PRU", ("FRA",))])
    _week(core, [_act(st, "FRA", "cu_sign")])
    _week(core, [_act(st, "PRU", "cu_ratify")])
    for _ in range(4):
        _week(core)
    assert _u(st)["status"] == CU.SIGNED and _u(st)["entry_week"] == -1


@pytest.mark.parametrize("cmd,code", [
    (lambda st: _propose(st, "PRU", ("FRA",), cet_rate=0.6), "M44CU_BAD_CET"),
    (lambda st: _propose(st, "PRU", ("FRA",), excluded_goods=(STRATEGIC_MARKET_START,)), "M44CU_BAD_GOODS"),
    (lambda st: _propose(st, "PRU", ("FRA",), excluded_region_uids=(987654,)), "M44CU_BAD_REGIONS"),
    (lambda st: _propose(st, "PRU", ("PRU",)), "M44CU_BAD_PARTIES"),
    (lambda st: _propose(st, "PRU", ()), "M44CU_BAD_PARTIES"),
    (lambda st: _propose(st, "PRU", ("FRA",), entry_delay_weeks=0), "M44A_BAD_TERMS"),
    (lambda st: _act(st, "FRA", "cu_sign", uid=9), "M44A_UNKNOWN_TREATY"),
])
def test_bad_proposals_refused(cmd, code):
    core = _on()
    st = core.state
    assert _week(core, [cmd(st)]) == [code]
    assert CU.KEY not in st.m44_treaty


def test_a_country_in_one_union_cannot_join_another_and_wrong_stage_refused():
    core = _in_force()
    st = core.state
    assert _week(core, [_propose(st, "USA", ("GBR",))]) == ["M44CU_ALREADY_MEMBER"]  # GBR signed union 1
    assert _week(core, [_act(st, "FRA", "cu_sign")]) == ["M44A_WRONG_STAGE"]
    assert _week(core, [_act(st, "USA", "cu_ratify")]) == ["M44A_NOT_PARTY"]
    assert _week(core, [_propose(st, "USA", ("BRZ",))]) == []  # a second, separate union of others is fine
    assert [u["id"] for u in st.m44_treaty[CU.KEY]["unions"]] == [1, 2]


def test_withdrawal_before_entry_keeps_or_closes_the_union():
    core = _on()
    st = core.state
    _week(core, [_propose(st, "PRU", ("FRA", "GBR"))])
    _week(core, [_act(st, "FRA", "cu_sign"), _act(st, "GBR", "cu_sign")])
    _week(core, [_act(st, "GBR", "cu_withdraw")])
    assert _u(st)["status"] == CU.SIGNED and _m(st, "GBR")["status"] == CU.M_WITHDRAWN
    _week(core, [_act(st, "FRA", "cu_withdraw")])
    assert _u(st)["status"] == CU.WITHDRAWN


# ------------------------------------------------------------------------------------- scope of the effect
def test_scope_general_goods_only_excluded_goods_and_regions():
    st0 = _on().state
    pru = _idx(st0, "PRU")
    regs = np.nonzero(st0.region_owner_country_id == pru)[0]
    ex_region = int(st0.region_uid[int(regs[-1])])
    core = _in_force(excluded_goods=(3, 5), excluded_region_uids=(ex_region,))
    st = core.state
    _week(core)
    arr, ids, covered = CU.market_arrays(st)
    assert ids == [1]
    assert arr.union_scope[0, :GENERAL_GOOD_END].sum() == GENERAL_GOOD_END - 2
    assert arr.union_scope[0, 3] == 0 and arr.union_scope[0, 5] == 0
    assert arr.union_scope[0, STRATEGIC_MARKET_START:].sum() == 0  # strategic goods: technical exclusion
    assert ex_region not in _m(st, "PRU")["territory"] and len(_m(st, "PRU")["territory"]) == len(regs) - 1
    mk_pru = int(st.region_market_id[int(regs[0])])
    mk_fra = int(st.region_market_id[int(np.nonzero(st.region_owner_country_id == _idx(st, "FRA"))[0][0])])
    assert arr.market_union[mk_pru] == -1  # part of PRU's market is outside the treaty's territory: no effect
    assert arr.market_union[mk_fra] == 0 and covered == {mk_fra: _idx(st, "FRA")}
    v = CU.view(st)
    rows = {m.code: m for m in v.unions[0].members}
    assert not rows["PRU"].market_covered and "적용 영토 밖" in rows["PRU"].why_not_covered
    assert rows["PRU"].excluded_own and rows["FRA"].market_covered
    assert v.unions[0].cet_label == CU.CET_SYNTHETIC_LABEL and v.unions[0].excluded_goods


def test_isolationist_member_has_no_effect_and_the_law_is_untouched():
    core = _in_force()
    st = core.state
    _week(core)
    fra = _idx(st, "FRA")
    st.country_laws[fra, LAW_SLOT_TRADE] = TRADE_LAW_ISOLATIONISM
    arr, _ids, covered = CU.market_arrays(st)
    assert fra not in covered.values()
    assert {m.code: m.why_not_covered for m in CU.view(st).unions[0].members}["FRA"] == "교역법 고립주의"


def test_real_1836_weeks_book_exact_zeros_when_no_general_goods_cross_borders():
    """1836 has no general-goods trade between countries (only strategic stocks): the union books zeros, never a
    made-up amount, and every week in force has its one implementation row and its measured record."""
    core = _in_force()
    st = core.state
    for _ in range(6):
        _week(core)
    u = _u(st)
    assert u["weeks_applied"] == 6 and (u["cet_total"], u["waived_total"], u["union_qty_total"]) == (0.0, 0.0, 0.0)
    meas = st.m44_treaty[CU.KEY][CU.MEASURED]
    assert meas["week"] == 9 and [r[:2] for r in meas["rows"]] == [[1, int(st.country_uid[_idx(st, "FRA")])],
                                                                    [1, int(st.country_uid[_idx(st, "PRU")])]]


# ---------------------------------------------------------------------------------------------- save / load
def _scripted(core, weeks: int, script: dict) -> list[str]:
    out = []
    for _ in range(weeks):
        _week(core, [f(core.state) for f in script.get(int(core.state.current_week), [])])
        out.append(core.state.compute_state_hash())
    return out


SCRIPT = {0: [lambda st: _propose(st, "PRU", ("FRA", "GBR"))],
          1: [lambda st: _act(st, "FRA", "cu_sign"), lambda st: _act(st, "GBR", "cu_sign")],
          2: [lambda st: _act(st, "PRU", "cu_ratify"), lambda st: _act(st, "FRA", "cu_ratify")],
          5: [lambda st: _act(st, "GBR", "cu_ratify")],
          9: [lambda st: _act(st, "FRA", "cu_leave")]}


@pytest.mark.parametrize("stop", [1, 3, 4, 6, 10, 15])
def test_save_resume_matches_uninterrupted_run(tmp_path, stop):
    a = _on()
    full = _scripted(copy.deepcopy(a), 18, SCRIPT)
    _scripted(a, stop, SCRIPT)
    p = save_simulation(a, tmp_path / f"s{stop}.sav")
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert env["state"]["m44_treaty"] == a.state.m44_treaty
    b = load_simulation(p, experiment=context_of(a))
    assert b.state.compute_state_hash() == a.state.compute_state_hash()
    assert _scripted(b, 18 - stop, SCRIPT) == full[stop:]
    led = b.state.m44_treaty[CU.KEY]["ledger"]
    assert [r["week"] for r in led if r["event"] == "IMPLEMENTED"] == list(range(4, 18))


def _cargo_in_transit(core):
    st = core.state
    slots = np.nonzero(st.escrow_status == ESCROW_IN_TRANSIT)[0]
    assert slots.shape[0] > 0
    s0 = int(slots[0])
    return int(st.escrow_cargo_id[s0]), float(st.escrow_qty[s0]), int(st.escrow_eta_week[s0])


def test_customs_status_record_survives_resume_and_leaves_on_arrival(tmp_path):
    """A cargo's customs composition (free part, external part not cleared) is kept across a real save file until
    it arrives, never re-applied after a reload."""
    core = _in_force()
    _week(core)
    cid, q, eta = _cargo_in_transit(core)
    row = [cid, 1, q * 0.25, q - q * 0.25]  # the record an internal-leg dispatch from a mixed pool writes
    core.state.m44_treaty[CU.KEY]["cargo"] = [row]
    assert T.errors(core.state) == []
    p = save_simulation(core, tmp_path / "c.sav")
    b = load_simulation(p, experiment=context_of(core))
    assert b.state.m44_treaty[CU.KEY]["cargo"] == [row]
    assert b.state.compute_state_hash() == core.state.compute_state_hash()
    while int(b.state.current_week) <= eta:
        _week(b)
    assert b.state.m44_treaty[CU.KEY]["cargo"] == []


def test_first_candidate_save_with_two_field_cargo_rows_loads(tmp_path):
    """ETS-M44-CUSTOMS-FIX: a save of the first candidate ([cargo id, union] = wholly free) loads as
    [id, union, qty, 0.0]; the file itself is not rewritten."""
    core = _in_force()
    _week(core)
    cid, q, _eta = _cargo_in_transit(core)
    p = save_simulation(core, tmp_path / "new.sav")
    old = _tamper(p, tmp_path / "old.sav", lambda d: d.__setitem__("cargo", [[cid, 1]]))
    before = old.read_bytes()
    b = load_simulation(old, experiment=context_of(core))
    assert b.state.m44_treaty[CU.KEY]["cargo"] == [[cid, 1, q, 0.0]]
    assert old.read_bytes() == before


# ------------------------------------------------------------------------------------------- damaged saves
def _tamper(path, out, fn):
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    fn(env["state"]["m44_treaty"][CU.KEY])
    out.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return out


def _impl(d) -> dict:
    return next(r for r in reversed(d["ledger"]) if r["event"] == "IMPLEMENTED")


def _set_u(k, v):
    return lambda d: d["unions"][0].__setitem__(k, v)


TAMPER = {
    "cet_edited": _set_u("cet_rate", 0.0),
    "status_revived": _set_u("status", CU.RATIFIED),
    "weeks_applied_reset": _set_u("weeks_applied", 0),
    "entry_moved": _set_u("entry_week", 2),
    "territory_widened": lambda d: d["unions"][0]["members"][0]["territory"].append(10 ** 9),
    "member_uid_swapped": lambda d: d["unions"][0]["members"][1].__setitem__("uid", 999),
    "double_implementation": lambda d: d["ledger"].append(dict(_impl(d))),
    "implementation_dropped": lambda d: d["ledger"].remove(_impl(d)),
    "in_force_row_dropped": lambda d: d["ledger"].remove(next(r for r in d["ledger"] if r["event"] == "IN_FORCE")),
    "negative_amount": lambda d: _impl(d)["data"].__setitem__("cet", -1.0),
    "nan_amount": lambda d: _impl(d)["data"].__setitem__("waived", float("nan")),
    "future_row": lambda d: d["ledger"][-1].__setitem__("week", 99),
    "unknown_event": lambda d: d["ledger"][-1].__setitem__("event", "MERGED_TREASURY"),
    "cargo_not_in_transit": lambda d: d.__setitem__("cargo", [[10 ** 9, 1]]),
    "cargo_unknown_union": lambda d: d.__setitem__("cargo", [[1, 7]]),
    "next_id_behind": lambda d: d.__setitem__("next_id", 1),
    "extra_key": lambda d: d.__setitem__("common_treasury", 0.0),
    "measured_edited": lambda d: d[CU.MEASURED]["rows"][0].__setitem__(2, 5.0),
    "measured_stale": lambda d: d[CU.MEASURED].__setitem__("week", 1),
    "cet_out_of_range_in_proposal": lambda d: d["ledger"][0]["data"].__setitem__("cet_rate", 0.9),
}


@pytest.mark.parametrize("name", sorted(TAMPER))
def test_damaged_customs_block_is_refused_and_file_unchanged(tmp_path, name):
    core = _in_force()
    for _ in range(3):
        _week(core)
    p = save_simulation(core, tmp_path / "ok.sav")
    assert load_simulation(p, experiment=context_of(core)).state.compute_state_hash() == \
        core.state.compute_state_hash()
    bad = _tamper(p, tmp_path / f"{name}.sav", TAMPER[name])
    raw = bad.read_bytes()
    with pytest.raises(SaveLoadError, match="관세동맹|조약"):
        load_simulation(bad, experiment=context_of(core))
    assert bad.read_bytes() == raw


def test_treaty_block_save_without_customs_key_still_loads(tmp_path):
    """A 4401 save from before this slice (bilateral block, no customs key) loads unchanged."""
    core = _on()
    _week(core)
    assert CU.KEY not in core.state.m44_treaty
    p = save_simulation(core, tmp_path / "old.sav")
    b = load_simulation(p, experiment=context_of(core))
    assert b.state.compute_state_hash() == core.state.compute_state_hash()
    assert json.dumps(b.state.m44_treaty, sort_keys=True) == json.dumps(core.state.m44_treaty, sort_keys=True)


def test_a_new_country_during_the_union_keeps_members_by_uid(tmp_path):
    """A Prussian region released as a new country while the union is in force: members stay by UID, the released
    region leaves PRU's union territory in effect (its owner changed), the new country is no member and may form or
    be invited to another union, and save/resume stays exact."""
    from game.core.commands import ReleaseRegionCommand

    core = _in_force()
    st = core.state
    pru = core.player_country_id
    _week(core)
    regions = [r for r in range(st.region_owner_country_id.shape[0]) if int(st.region_owner_country_id[r]) == pru]
    n0 = int(st.country_id.shape[0])
    for r in reversed(regions):
        core.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(r,), release_type="INDEPENDENT")])
        _week(core)
        if int(st.country_id.shape[0]) == n0 + 1:
            break
    assert int(st.country_id.shape[0]) == n0 + 1
    new = n0
    u = _u(st)
    assert u["status"] == CU.IN_FORCE and [m["code"] for m in u["members"]] == ["PRU", "FRA", "GBR"]
    assert int(st.country_uid[new]) not in {m["uid"] for m in u["members"]}
    arr, ids, covered = CU.market_arrays(st)
    assert new not in covered.values() and arr.market_union.shape[0] == int(st.market_id.shape[0])
    assert arr.waived_export.shape == (n0 + 1, n0 + 1)
    v = CU.view(st)
    assert v.party[new] == T.OK and CU.action_block(st, new, "cu_leave", 1) == "M44A_NOT_PARTY"
    p = save_simulation(core, tmp_path / "after_release.sav")
    b = load_simulation(p, experiment=context_of(core))
    assert b.state.compute_state_hash() == st.compute_state_hash()
    for _ in range(3):
        _week(core)
        _week(b)
    assert b.state.compute_state_hash() == st.compute_state_hash()
    assert _u(st)["weeks_applied"] == int(st.current_week) - _u(st)["entry_week"]
