"""ETS-M5C-CORP-OWNER-IDENTITY-R1: a corporation is its saved id, not its row; ownership, operation, jurisdiction and
delegation are separate records; nothing here changes a hash, a save or a rule."""

from __future__ import annotations

import copy
import re
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest

from game.core.constants import (
    ESCROW_IN_TRANSIT, LAW_SLOT_COLONY, OWNER_CORP, OWNER_COUNTRY, OWNER_POP, encode_owner_entity_id)
from game.core.engine import SimulationCore
from game.core.layout import _CORP_COLUMNS, permute_corporations, state_differences
from game.core.owners import OwnerRef, corp_uids, entity_id_of, owner_ref
from game.core.persistence import load_simulation, save_simulation, validate_loaded_state
from game.core.semantic_hash import compute_semantic_hash, owner_uid_pairs
from game.core.state import SimState
from game.politics import facility_rights as fr
from game.politics import permissions
from game.politics import polity_foundation as pf
from game.politics.registry import AUTHORITY_CODES, set_region_law
from game.population import income_ledger as IL

ROOT = Path(__file__).resolve().parents[1]


def _core(name: str = "scenario_2035") -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)


def _corp(row: int) -> int:
    return encode_owner_entity_id(OWNER_CORP, row)


def _owned_core(ids=(0, 1)) -> SimulationCore:
    """2035 with test owners: corporation row 0 (HQ USA) owns facilities at home and abroad, row 1 (HQ CHI) one."""
    core = _core()
    st = core.state
    st.corp_id[:] = ids
    luna, tranq = (np.flatnonzero(st.bldg_region_id == st.region_code_to_idx[c]) for c in ("luna_shackleton", "luna_tranquillitatis"))
    st.bldg_owner_entity_id[[luna[0], tranq[0]]] = _corp(0)
    st.bldg_owner_entity_id[luna[1]] = _corp(1)
    return core


def _uid(st, code: str, n: int) -> int:
    return int(st.bldg_uid[np.flatnonzero(st.bldg_region_id == st.region_code_to_idx[code])[n]])


# ------------------------------------------------------------------------------------------------ shipped data unchanged
def test_shipped_corporations_keep_their_ids_capital_and_owned_facilities():
    for name, ids, hq, capital in (("scenario_2035", [0, 1], ["USA", "CHI"], [300000.0, 250000.0]),
                                   ("m1_scenario", [0], ["SOL"], [100000.0]), ("scenario_1836", [], [], []),
                                   ("scenario_1957", [], [], [])):
        st = _core(name).state
        assert corp_uids(st).tolist() == st.corp_id.tolist() == ids and st.corp_capital.tolist() == capital
        assert [st.country_idx_to_code[c] for c in st.corp_hq_country_id] == hq
        assert not np.any((st.bldg_owner_entity_id >> 56) == OWNER_CORP)


def test_no_save_field_was_added_and_every_corporation_column_moves_with_its_row():
    assert {f.name for f in fields(SimState) if f.name.startswith("corp_")} == set(_CORP_COLUMNS) == {
        "corp_id", "corp_hq_country_id", "corp_capital"}


def test_nothing_in_the_game_rewrites_a_corporation_id():
    """corp_id is permanent only while this holds. Founding corporations needs an approved way to issue numbers first."""
    write = re.compile(r"corp_id(\[[^\]]*\])?\s*=[^=]|[\"']corp_id[\"']")
    found = {p.relative_to(ROOT / "game").as_posix() for p in (ROOT / "game").rglob("*.py")
             if any(write.search(x.split("#", 1)[0]) for x in p.read_text(encoding="utf-8").splitlines())}
    assert found == {"core/state.py", "core/loader.py", "core/layout.py", "core/persistence.py"}


# -------------------------------------------------------------------------------------------------- permanent references
def test_references_go_both_ways_and_never_guess():
    st = _owned_core(ids=(70, 4)).state
    for eid, ref in ((_corp(0), "corp:70"), (_corp(1), "corp:4"),
                     (encode_owner_entity_id(OWNER_COUNTRY, 2), f"country:{int(st.country_uid[2])}"),
                     (encode_owner_entity_id(OWNER_POP, 9), f"pop:{int(st.pop_uid[9])}")):
        assert str(owner_ref(st, eid)) == ref and entity_id_of(st, owner_ref(st, eid)) == eid
    for eid in (_corp(2), encode_owner_entity_id(OWNER_COUNTRY, 500), 0x7F << 56, 0):
        assert owner_ref(st, eid) is None
    for ref in (OwnerRef("corp", 0), OwnerRef("corp", -1), OwnerRef("fleet", 1), OwnerRef("country", 0)):
        assert entity_id_of(st, ref) is None


@pytest.mark.parametrize("ids", [(3, 3), (-1, 5), (-1, -1)])
def test_a_shared_or_negative_number_names_nobody_but_owners_stay_distinct_and_the_save_still_loads(ids, tmp_path):
    core = _owned_core(ids=ids)
    st = core.state
    assert owner_ref(st, _corp(0)) is None and pf.resolve_ref(st, "corp:3").code == pf.UNKNOWN_ID
    assert fr.facility_rights(st, _uid(st, "luna_shackleton", 0)).owner == fr.Party(fr.INVALID)
    before = compute_semantic_hash(st)
    b = np.flatnonzero(st.bldg_uid == _uid(st, "luna_shackleton", 0))
    st.bldg_owner_entity_id[b] = _corp(1)
    assert compute_semantic_hash(st) != before  # two unusable corporations never look like one owner
    assert validate_loaded_state(load_simulation(save_simulation(core, tmp_path / "x.sgs")).state) == []


def test_semantic_hash_follows_the_id_and_is_unchanged_for_existing_numbers():
    st = _owned_core().state
    rows = np.flatnonzero((st.bldg_owner_entity_id >> 56) == OWNER_CORP)
    assert owner_uid_pairs(st)[rows, 1].tolist() == (st.bldg_owner_entity_id[rows] & 0xFFFFFFFF).tolist()  # as before
    sem = compute_semantic_hash(st)
    permute_corporations(st, [1, 0])
    assert st.corp_id.tolist() == [1, 0] and compute_semantic_hash(st) == sem
    st.bldg_owner_entity_id[rows[0]] = _corp(int(np.flatnonzero(st.corp_id == 1)[0]))
    assert compute_semantic_hash(st) != sem


# ----------------------------------------------------------------------------------------- moved rows, same payees
def _capital(st) -> dict[int, float]:
    return dict(zip(st.corp_id.tolist(), st.corp_capital.tolist()))


@pytest.mark.parametrize("order", [[1, 0]])
def test_moved_rows_pay_the_same_corporation_through_dividends_cargo_and_saves(order, tmp_path):
    a = _owned_core()
    st = a.state
    # two shipments in transit are sold by a corporation, so the escrow payee is covered as well
    for _ in range(30):
        a.step_week()
        cargo = np.flatnonzero(st.escrow_status == ESCROW_IN_TRANSIT)
        if cargo.size >= 2:
            break
    assert cargo.size >= 2
    st.escrow_seller_entity_id[cargo[0]], st.escrow_seller_entity_id[cargo[1]] = _corp(0), _corp(1)
    b = load_simulation(save_simulation(a, tmp_path / "a.sgs"))
    permute_corporations(b.state, order)
    start = _capital(a.state)
    assert _capital(b.state) == start
    for w in range(40):
        a.step_week()
        b.step_week()
        assert _capital(a.state) == _capital(b.state)
        if w == 15:  # save and resume with moved rows
            b = load_simulation(save_simulation(b, tmp_path / "b.sgs"))
    assert all(_capital(a.state)[k] > v for k, v in start.items())  # both really were paid
    assert compute_semantic_hash(a.state) == compute_semantic_hash(b.state)
    assert a.state.total_system_money() == pytest.approx(b.state.total_system_money(), abs=1e-6)
    permute_corporations(b.state, order)  # back: the whole world is bit for bit the same
    assert state_differences(a.state, b.state) == [] and a.state.compute_state_hash() == b.state.compute_state_hash()


def test_the_income_ledger_names_the_same_real_payee_after_rows_move():
    """The payment ledger exists only for the 1836 population model, which ships no corporation: two are put in."""
    a = _core("scenario_1836")
    st = a.state
    st.corp_id = np.array([12, 5], dtype=st.corp_id.dtype)
    st.corp_hq_country_id = np.array([0, 1], dtype=st.corp_hq_country_id.dtype)
    st.corp_capital = np.zeros(2, dtype=np.float64)
    private = np.flatnonzero((st.bldg_owner_entity_id >> 56) == OWNER_POP)
    st.bldg_owner_entity_id[private[::2]], st.bldg_owner_entity_id[private[1::2]] = _corp(0), _corp(1)
    b = copy.deepcopy(a)
    permute_corporations(b.state, [1, 0])

    def paid(core) -> dict:
        out: dict = {}
        led = IL.current(core.state).arrays()
        for i in np.flatnonzero(led["payee_type"] == OWNER_CORP).tolist():
            key = (str(owner_ref(core.state, _corp(int(led["payee"][i])))), int(led["payer_uid"][i]))
            out[key] = out.get(key, 0.0) + float(led["amount"][i])
        return out

    seen: set[str] = set()
    for _ in range(4):
        a.step_week()
        b.step_week()
        assert paid(a) == paid(b) and IL.check(a.state) == IL.check(b.state) == []
        seen |= {k[0] for k in paid(a)}
    assert seen == {"corp:12", "corp:5"} and _capital(a.state) == _capital(b.state)


def test_a_wrong_order_is_refused_without_change():
    st = _owned_core().state
    before = compute_semantic_hash(st), st.compute_state_hash()
    for order in ([0], [0, 0], [0, 2], [1, 0, 2]):
        with pytest.raises(ValueError):
            permute_corporations(st, order)
    assert (compute_semantic_hash(st), st.compute_state_hash()) == before


# --------------------------------------------------------------------------------------------------- separate rights
def test_owner_operator_jurisdiction_and_delegation_are_separate_answers():
    st = _owned_core().state
    usa, chi = (f"country:{int(st.country_uid[st.country_code_to_idx[c]])}" for c in ("USA", "CHI"))
    home = fr.facility_rights(st, _uid(st, "luna_shackleton", 0))
    abroad = fr.facility_rights(st, _uid(st, "luna_tranquillitatis", 0))
    assert home.owner == abroad.owner == fr.Party(fr.KNOWN, "corp:0") and home.owner_home.ref == abroad.owner_home.ref == usa
    assert (home.jurisdiction.ref, home.foreign_owned) == (usa, False)
    assert (abroad.jurisdiction.ref, abroad.foreign_owned) == (chi, True)
    for x in (home, abroad):  # unknown stays unknown: the owner is not assumed to operate or rule
        assert x.operator == x.sovereignty == fr.Party(fr.MISSING) and x.delegations == ()
    assert fr.facility_rights(st, 10**9) is None


def test_foreign_state_and_foreign_pop_owners_and_places_without_a_government():
    st = _core().state
    uid = _uid(st, "luna_shackleton", 0)
    b, r = int(np.flatnonzero(st.bldg_uid == uid)[0]), st.region_code_to_idx["luna_shackleton"]
    chi = st.country_code_to_idx["CHI"]
    chi_pop = int(np.flatnonzero(st.region_owner_country_id[st.pop_region_id] == chi)[0])
    for eid in (encode_owner_entity_id(OWNER_COUNTRY, chi), encode_owner_entity_id(OWNER_POP, chi_pop)):
        st.bldg_owner_entity_id[b] = eid
        x = fr.facility_rights(st, uid)
        assert x.foreign_owned is True and x.owner.ref == str(owner_ref(st, eid))
    st.region_owner_country_id[r] = -1
    x = fr.facility_rights(st, uid)
    assert x.jurisdiction == fr.Party(fr.NONE) and x.foreign_owned is None and x.owner.status == fr.KNOWN
    st.region_owner_country_id[r] = 900
    assert fr.facility_rights(st, uid).jurisdiction == fr.Party(fr.INVALID)
    st.bldg_owner_entity_id[b] = _corp(50)
    assert fr.facility_rights(st, uid).owner == fr.facility_rights(st, uid).owner_home == fr.Party(fr.INVALID)


def test_delegation_none_active_expired_and_not_started():
    st = _core().state
    r, other = st.region_code_to_idx["luna_shackleton"], st.region_code_to_idx["earth_leo_hub"]
    st.current_week = 10
    assert fr.delegations(st, r) == ()
    set_region_law(st, r, LAW_SLOT_COLONY, 2, "regional_autonomy", "charter")
    (d,) = fr.delegations(st, r)
    assert (d.law_category, d.law_value, d.authority, d.basis, d.since_week, d.until_week, d.status) == (
        "D03", 2, "regional_autonomy", "charter", 10, -1, fr.ACTIVE)
    assert d.region == f"region:{int(st.region_uid[r])}" and d.delegator == d.delegatee == fr.Party(fr.MISSING)
    assert fr.delegations(st, other) == ()  # this region only
    st.lawovr_until_week[:] = 12
    got = []
    for week in (9, 10, 11, 12):
        st.current_week = week
        got.append(fr.delegations(st, r)[0].status)
    assert got == [fr.NOT_STARTED, fr.ACTIVE, fr.ACTIVE, fr.EXPIRED]
    st.lawovr_authority[:] = AUTHORITY_CODES["national"]
    assert fr.delegations(st, r) == ()  # the country's own exception is not a delegation
    st.lawovr_authority[:] = 77
    assert fr.delegations(st, r)[0].status == fr.INVALID
    st.lawovr_authority = st.lawovr_authority[:0]  # a record that lost its authority
    assert fr.delegations(st, r)[0].status == fr.INVALID


def test_owning_facilities_gives_a_corporation_no_other_right():
    """Every facility of a base goes to a foreign corporation: government, law, delegation, permissions stay put."""
    core = _core()
    st = core.state
    r, usa = st.region_code_to_idx["luna_shackleton"], st.country_code_to_idx["USA"]
    names = ("region_owner_country_id", "country_laws", "country_subject_of", "country_subject_type", "lawovr_region_uid",
             "region_market_id", "pop_region_id", "country_tech_owned")
    rows = np.flatnonzero(st.bldg_region_id == r)
    pop = int(np.flatnonzero(st.pop_region_id == r)[0])
    st.bldg_owner_entity_id[rows] = encode_owner_entity_id(OWNER_POP, pop)
    private = [permissions.building_action(st, usa, int(b), permissions.PERM_PRODUCTION_TARGETS) for b in rows]
    before = [getattr(st, n).copy() for n in names]
    st.bldg_owner_entity_id[rows] = _corp(1)
    assert [permissions.building_action(st, usa, int(b), permissions.PERM_PRODUCTION_TARGETS) for b in rows] == private
    for b in rows:
        fr.facility_rights(st, int(st.bldg_uid[b]))
    pf.view(st, 0)
    assert all(np.array_equal(getattr(st, n), v) for n, v in zip(names, before))
    core.step_week()
    assert int(st.region_owner_country_id[r]) == usa and st.lawovr_region_uid.shape[0] == 0
    assert np.array_equal(st.country_laws, before[1]) and np.array_equal(st.country_subject_type, before[3])


def test_two_nameless_corporations_of_one_country_stay_apart_and_reading_changes_nothing():
    """Corporations have no name record, so look-alikes (same HQ, same capital) can only be told apart by their id."""
    core = _owned_core()
    st = core.state
    st.corp_hq_country_id[:], st.corp_capital[:] = 0, 1000.0
    before = st.compute_state_hash(), compute_semantic_hash(st)
    v = pf.view(st, 0)
    facts = [{f.label: f for f in row.facts} for row in v.corporations]
    assert [f["영구 번호"].text for f in facts] == ["corp:0", "corp:1"] and all(f["이름"].status == pf.MISSING for f in facts)
    assert [f["소유 시설"].text for f in facts] == ["2곳", "1곳"]
    assert "곳" in facts[0]["그 시설이 있는 곳을 다스리는 나라"].text and facts[0]["운영하는 시설"].status == pf.MISSING
    assert (st.compute_state_hash(), compute_semantic_hash(st)) == before


def test_the_settlement_page_says_none_active_and_ended_delegations():
    st = _core().state
    r = st.region_code_to_idx["luna_shackleton"]

    def said() -> pf.Fact:
        row = next(x for x in pf.view(st, 0).settlements if x.ref == f"region:{int(st.region_uid[r])}")
        return next(f for f in row.facts if f.label == "통치 위임")

    assert said() == pf.Fact("통치 위임", pf.KNOWN, "지금 유효한 위임 없음")
    st.current_week = 10
    set_region_law(st, r, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")
    assert "연방 위임" in said().text and "기록 없음" in said().text and "기한 없음" in said().text
    st.lawovr_until_week[:] = 20
    st.current_week = 20
    assert said().text == "지금 유효한 위임 없음, 끝난 기록 1건"
