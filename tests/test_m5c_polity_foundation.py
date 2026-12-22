"""ETS-M5C-POLITY-FOUNDATION-R1: definitions, permanent ids, safe lookups and "the preview changes nothing"."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.politics import polity_foundation as pf

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ("scenario_1836.json", "scenario_1957.json", "scenario_2035.json")
DOC = json.loads(pf.DATA_PATH.read_text(encoding="utf-8"))

# Permanent ids of version 1. An id may be added; it is never renamed or removed: a dropped one moves to retired_ids.
IDS_V1 = {
    "m5c.entity": "country settlement corporation federation labor_organization",
    "m5c.authority": "ownership operation use passage resource_extraction development jurisdiction sovereignty residency "
                     "citizenship suffrage",
    "m5c.form": "colony_governance internal_power chartered_government",
    "m5c.subject": "independent dominion puppet charter_corp",
    "m5c.formable": "lun mrs blt cis ven mer jov sat out sol",
    "m5c.labor": "association union_bargaining working_time safety freedom_from_bondage residence_contract "
                 "post_contract_stay return_passage life_support_floor automation remote_work codetermination",
    "m5c.gate": "corporate_ledger labor_law_effects elections world_integration resident_movement "
                "life_support_settlement station_rights user_decision save_schema",
}


def _core(name: str = "scenario_2035.json", seed: int = 42) -> SimulationCore:
    return SimulationCore.load_scenario(ROOT / "data" / name, seed=seed)


def _build(doc):
    return pf.build_registry(doc, pf.registry().tech_names)


def _facts(row) -> dict:
    return {f.label: f for f in row.facts}


# ------------------------------------------------------------------------------------------------------ definitions
def test_every_version_1_id_is_still_registered_or_retired():
    want = {f"{g}.{n}" for g, names in IDS_V1.items() for n in names.split()}
    have = set(pf.registry().definitions) | pf.registry().retired_ids
    assert want <= have
    assert len(want) == 54


def test_definitions_do_not_copy_the_law_registry_or_carry_numbers():
    text = pf.DATA_PATH.read_text(encoding="utf-8")
    assert '"law.' not in text  # options live in laws.json only; this file names categories

    def numbers(node):
        if isinstance(node, dict):
            return [x for v in node.values() for x in numbers(v)]
        if isinstance(node, list):
            return [x for v in node for x in numbers(v)]
        return [node] if isinstance(node, (int, float)) and not isinstance(node, bool) else []

    assert numbers(DOC) == [DOC["version"]]


def test_definitions_are_read_only():
    d = pf.lookup("m5c.labor.safety").definition
    with pytest.raises(TypeError):
        pf.registry().definitions["m5c.labor.safety"] = d
    with pytest.raises(TypeError):
        d.data["conditions"][0]["state"] = "available"
    with pytest.raises(AttributeError):
        d.name_ko = "x"


def test_runtime_status_comes_from_the_law_registry():
    status = {i: pf.runtime_status(d) for i, d in pf.registry().definitions.items() if d.section != "gates"}
    assert status["m5c.labor.safety"] == status["m5c.labor.union_bargaining"] == pf.STORED_ONLY
    assert status["m5c.authority.residency"] == pf.STORED_ONLY
    assert status["m5c.labor.life_support_floor"] == status["m5c.form.colony_governance"] == pf.LEGACY_EFFECT
    assert status["m5c.labor.return_passage"] == status["m5c.entity.federation"] == pf.NOT_IMPLEMENTED
    assert status["m5c.entity.corporation"] == pf.LEGACY_EFFECT  # a permanent id existing rules already pay by
    assert all(status[f"m5c.formable.{n}"] == pf.NOT_IMPLEMENTED for n in IDS_V1["m5c.formable"].split())


def _row(doc, did):
    return next(r for v in doc.values() if isinstance(v, list) for r in v if isinstance(r, dict) and r["id"] == did)


@pytest.mark.parametrize("change,word", [
    (lambda d: d["labor_rights"].append(copy.deepcopy(d["labor_rights"][0])), "중복 ID"),
    (lambda d: d["retired_ids"].append("m5c.labor.safety"), "폐기한 ID"),
    (lambda d: _row(d, "m5c.labor.safety").update(id="M5C.Labor.Safety"), "잘못된 ID"),
    (lambda d: _row(d, "m5c.labor.safety").update(id="m5c.gate.safety"), "둘 수 없는 ID 종류"),
    (lambda d: _row(d, "m5c.labor.safety").update(wage_bonus=5), "모르는 항목"),
    (lambda d: _row(d, "m5c.labor.safety").pop("conditions"), "없음"),
    (lambda d: _row(d, "m5c.labor.safety").update(undecided_ko=["임금 10% 인상"]), "수치"),
    (lambda d: _row(d, "m5c.labor.safety").update(undecided_ko=[10]), "숫자 값"),
    (lambda d: _row(d, "m5c.labor.safety").update(law_categories=["Z99"]), "없는 법률 카테고리"),
    (lambda d: _row(d, "m5c.labor.safety").update(gates=["m5c.gate.nothing"]), "없는 관문"),
    (lambda d: _row(d, "m5c.labor.safety").update(definition_status="approved"), "definition_status"),
    (lambda d: _row(d, "m5c.labor.safety").update(source=[]), "출처"),
    (lambda d: _row(d, "m5c.labor.safety")["conditions"][1].update(state="available"), "조건이 계약과"),
    (lambda d: _row(d, "m5c.labor.safety")["conditions"][0].update(evidence="no_such_array"), "SimState에 없는"),
    (lambda d: _row(d, "m5c.authority.ownership").update(state_field="no_such_array"), "SimState에 없는"),
    (lambda d: _row(d, "m5c.entity.corporation").update(identity="corp"), "identity"),
    (lambda d: _row(d, "m5c.subject.puppet").update(engine_ref="subject_type:VASSAL"), "없는 엔진 참조"),
    (lambda d: _row(d, "m5c.formable.lun").update(requires_tech="review.e9.x"), "없는 기술 참조"),
    (lambda d: d.update(schema="other"), "schema"),
    (lambda d: d.update(version="1"), "version"),
    (lambda d: d.update(effects=[]), "최상위"),
    (lambda d: d.update(gates=None), "gates"),
    (lambda d: d["polity_forms"].insert(0, "x"), "객체가 아닙니다"),
])
def test_a_document_that_breaks_the_contract_is_refused_whole(change, word):
    doc = copy.deepcopy(DOC)
    change(doc)
    with pytest.raises(pf.PolityDefinitionError, match=word):
        _build(doc)


@pytest.mark.parametrize("doc", [None, [], "x", 1, {}])
def test_a_document_that_is_no_document_is_refused(doc):
    with pytest.raises(pf.PolityDefinitionError):
        _build(doc)


# ---------------------------------------------------------------------------------------------------------- lookups
def test_lookup_separates_ok_bad_unknown_and_retired():
    assert pf.lookup("m5c.labor.safety").code == pf.OK
    for bad in (None, 7, "", "safety", "m5c.labor", "m5c.labor.safety ", "m5c.labor.safety\n", "M5C.LABOR.SAFETY",
                "law.d08_permanent", ["m5c.labor.safety"]):
        assert pf.lookup(bad).code == pf.BAD_ID and pf.lookup(bad).definition is None
    r = pf.lookup("m5c.labor.safty")
    assert (r.code, r.definition) == (pf.UNKNOWN_ID, None)  # no nearest-name guess
    doc = copy.deepcopy(DOC)
    doc["retired_ids"].append("m5c.labor.old_entry")
    assert pf.lookup("m5c.labor.old_entry", _build(doc)).code == pf.RETIRED


def test_state_references_are_uid_based_and_never_guess():
    st = _core().state
    for c in (0, 5):
        r = pf.resolve_ref(st, f"country:{int(st.country_uid[c])}")
        assert (r.code, r.index, r.permanent) == (pf.OK, c, True)
    row = st.region_code_to_idx["luna_shackleton"]
    r = pf.resolve_ref(st, f"region:{int(st.region_uid[row])}")
    assert (r.code, r.index, r.permanent) == (pf.OK, row, True)
    r = pf.resolve_ref(st, "corp:1")
    assert (r.code, r.index, r.permanent) == (pf.OK, 1, True)  # the saved corp_id
    for missing in ("corp:2", "country:0", "country:999999", "region:0", f"region:{10**17}"):
        assert (pf.resolve_ref(st, missing).code, pf.resolve_ref(st, missing).index) == (pf.UNKNOWN_ID, -1)
    for bad in ("country:-1", "country:", "country:1 ", "country:１", "fleet:1", "corp:1.0", f"region:{10**30}", 3, None):
        assert (pf.resolve_ref(st, bad).code, pf.resolve_ref(st, bad).index) == (pf.BAD_ID, -1)
    st.corp_id[1] = st.corp_id[0]
    assert pf.resolve_ref(st, "corp:0").code == pf.UNKNOWN_ID  # two holders of one number: refuse


# ------------------------------------------------------------------------------------------------- records in words
def test_unset_unknown_missing_and_real_zero_stay_apart():
    unset, unknown = pf.law_fact("D08", -1), pf.law_fact("D08", 99)
    known, absent = pf.law_fact("D08", 0), pf.law_fact("D08", None)
    assert [f.status for f in (unset, unknown, known, absent)] == [pf.UNSET, pf.UNKNOWN_VALUE, pf.KNOWN, pf.MISSING]
    assert "99" in unknown.text and known.text
    v = pf.view(_core().state, 0)
    corp = _facts(v.corporations[0])
    assert corp["소유 시설"].status == pf.KNOWN and "0곳" in corp["소유 시설"].text  # recorded: really none
    assert corp["운영하는 시설"].status == corp["이름"].status == pf.MISSING
    assert (corp["영구 번호"].status, corp["영구 번호"].text) == (pf.KNOWN, "corp:0")


def test_what_each_scenario_records():
    n = {}
    for s in SCENARIOS:
        v = pf.view(_core(s).state, 0)
        assert not v.error and v.subjects == ()
        n[s[9:13]] = (len(v.corporations), len(v.settlements), v.laws["C04"].status, v.laws["D08"].status)
    assert n == {"1836": (0, 0, pf.UNSET, pf.UNSET), "1957": (0, 2, pf.UNSET, pf.UNSET), "2035": (2, 7, pf.UNSET, pf.UNSET)}


def test_other_countries_unexplored_sites_are_not_listed():
    st = _core("scenario_1957.json").state
    usa, sov = pf.view(st, 0), pf.view(st, 1)
    assert {r.name for r in usa.settlements}.isdisjoint({r.name for r in sov.settlements})
    assert usa.hidden_settlements and sov.hidden_settlements
    assert all("탐사 전" in _facts(r)["탐사"].text for r in usa.settlements)


@pytest.mark.parametrize("overlord,kind,type_status,type_text,lord_status", [
    (0, 3, pf.KNOWN, "기업 특허령", pf.KNOWN),
    (0, 1, pf.KNOWN, "자치령", pf.KNOWN),
    (999, 1, pf.KNOWN, "자치령", pf.INVALID),  # the overlord row does not exist
    (-7, 1, pf.KNOWN, "자치령", pf.INVALID),
    (-1, 2, pf.KNOWN, "괴뢰국", pf.INVALID),  # a puppet of nobody
    (5, 1, pf.KNOWN, "자치령", pf.INVALID),  # its own overlord
    (0, 77, pf.UNKNOWN_VALUE, "저장된 값 77", pf.KNOWN),
    (0, 0, pf.INVALID, "독립국인데 종주국이 적혀 있음", pf.KNOWN),
])
def test_subject_records_and_broken_ones(overlord, kind, type_status, type_text, lord_status):
    st = _core().state
    st.country_subject_of[5], st.country_subject_type[5] = overlord, kind
    (row,) = pf.view(st, 0).subjects
    f = _facts(row)
    assert row.ref == f"country:{int(st.country_uid[5])}"
    assert (f["유형"].status, f["유형"].text, f["종주국"].status) == (type_status, type_text, lord_status)
    assert ("특허를 받은 기업" in f) == (kind == 3)  # which corporation holds the charter: no record


def test_broken_corporation_owner_and_region_records_are_said_not_hidden():
    from game.core.constants import OWNER_CORP, encode_owner_entity_id

    st = _core().state
    r = st.region_code_to_idx["luna_shackleton"]
    b = np.nonzero(st.bldg_region_id == r)[0]
    st.bldg_owner_entity_id[b[0]] = encode_owner_entity_id(OWNER_CORP, 1)
    st.bldg_owner_entity_id[b[1]] = encode_owner_entity_id(OWNER_CORP, 50)  # no such corporation
    st.bldg_owner_entity_id[b[2]] = 0x7F << 56  # no such owner kind
    st.corp_hq_country_id[0] = 500
    v = pf.view(st, 0)
    assert _facts(v.corporations[0])["본사국"].status == pf.INVALID
    assert _facts(v.corporations[1])["소유 시설"].text == "1곳"
    own = _facts(next(x for x in v.settlements if x.ref == f"region:{int(st.region_uid[r])}"))["시설 소유"]
    assert own.status == pf.INVALID and "기업 1곳" in own.text and "확인할 수 없는 시설 2곳" in own.text
    st.region_owner_country_id[r] = 700
    row = _facts(next(x for x in pf.view(st, 0).settlements if x.ref == f"region:{int(st.region_uid[r])}"))
    assert row["다스리는 나라"].status == pf.INVALID and row["D03 우주 식민지 통치"].status == pf.MISSING
    st.region_owner_country_id[r] = -1
    row = _facts(next(x for x in pf.view(st, 0).settlements if x.ref == f"region:{int(st.region_uid[r])}"))
    assert row["다스리는 나라"].text == "없음" and row["D03 우주 식민지 통치"].status == pf.MISSING


def test_a_regional_law_exception_is_shown_for_that_region_only():
    st = _core().state
    r = st.region_code_to_idx["luna_shackleton"]
    slot = 4
    national = int(st.country_laws[0, slot])
    other = next(o for o in pf._laws.registry().categories[slot].options if o.value != national)
    st.lawovr_region_uid = np.array([st.region_uid[r]], dtype=np.int64)
    st.lawovr_slot = np.array([slot], dtype=st.lawovr_slot.dtype)
    st.lawovr_value = np.array([other.value], dtype=st.lawovr_value.dtype)
    st.lawovr_since_week = np.array([0], dtype=st.lawovr_since_week.dtype)
    st.lawovr_until_week = np.array([-1], dtype=st.lawovr_until_week.dtype)
    texts = {x.ref: _facts(x)["D03 우주 식민지 통치"].text for x in pf.view(st, 0).settlements}
    mine = texts.pop(f"region:{int(st.region_uid[r])}")
    assert other.name_ko in mine and "예외" in mine and not any("예외" in t for t in texts.values())


def test_names_from_the_player_are_escaped():
    st = _core().state
    st.region_display_names[st.region_code_to_idx["luna_shackleton"]] = "<img src=x><b>기지"
    text = pf.page_html(pf.view(st, 0), "settlement")
    assert "<img" not in text and "&lt;img src=x&gt;" in text


def test_pages_say_not_applied_and_unknown_pages_are_safe():
    v = pf.view(_core().state, 0)
    for key, _title in pf.PAGES:
        assert pf.page_html(v, key)
    labor = pf.page_html(v, "labor")
    assert labor.count("<i>") == len(pf.registry().section("labor_rights")) + 1
    assert "승인되지 않" in labor and "실제 미적용" in labor
    assert "등록되지 않은" in pf.page_html(v, "nothing")
    assert pf.page_html(None, "labor") == ""


# --------------------------------------------------------------------------------------------- insufficient material
@pytest.fixture
def broken_file(monkeypatch):
    def use(path):
        monkeypatch.setattr(pf, "DATA_PATH", path)
        pf.registry.cache_clear()
    yield use
    monkeypatch.undo()
    pf.registry.cache_clear()


@pytest.mark.parametrize("content", [None, "", "{", "[]", '{"schema": "ets.m5c.polity_definitions.v1"}'])
def test_a_missing_or_broken_file_never_stops_the_week(tmp_path, monkeypatch, broken_file, content):
    p = tmp_path / "defs.json"
    if content is not None:
        p.write_text(content, encoding="utf-8")
    monkeypatch.setenv(pf.ENV_FLAG, "1")
    core = _core()
    broken_file(p)
    core.step_week()
    d = build_state_diff(core, player_country_id=0)
    assert d.polity.error and d.polity.corporations == ()
    assert "게임 진행에는 영향이 없습니다" in pf.page_html(d.polity, "labor")
    assert pf.lookup("m5c.labor.safety").code == pf.UNAVAILABLE


# --------------------------------------------------------------------------------------------- OFF, and ON = no effect
def test_the_switch_is_off_by_default_and_only_1_turns_it_on(monkeypatch):
    monkeypatch.delenv(pf.ENV_FLAG, raising=False)
    assert not pf.enabled()
    assert build_state_diff(_core(), player_country_id=0).polity is None
    for v in ("0", "", "true", "2"):
        monkeypatch.setenv(pf.ENV_FLAG, v)
        assert not pf.enabled()
    monkeypatch.setenv(pf.ENV_FLAG, "1")
    assert pf.enabled()


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_on_and_off_give_the_same_game_and_the_same_save(monkeypatch, tmp_path, scenario):
    from game.ai.controller import evaluate_all_ai_countries

    def run(on: bool):
        monkeypatch.setenv(pf.ENV_FLAG, "1" if on else "0")
        core, seen = _core(scenario), []
        for _ in range(8):
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(1, int(core.state.country_id.shape[0]))))
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
            before = core.state.compute_state_hash()
            d = build_state_diff(core, player_country_id=0)
            assert core.state.compute_state_hash() == before
            assert (d.polity is not None) == on and not (on and d.polity.error)
            seen.append(before)
        p = save_simulation(core, tmp_path / f"{on}.sgs")
        core2 = load_simulation(p)
        assert build_state_diff(core2, player_country_id=0).polity == (d.polity if on else None)
        return seen, hashlib.sha256(Path(p).read_bytes()).hexdigest()

    assert run(False) == run(True)


def test_the_simulation_and_the_ai_do_not_know_the_module():
    """Only the StateDiff builder and the two UI files may use it: no rule, AI, command, snapshot or save does."""
    users = {p.relative_to(ROOT).as_posix() for d in ("game", "build") for p in (ROOT / d).rglob("*.py")
             if "polity_foundation" in p.read_text(encoding="utf-8")}
    assert users == {"game/core/state_diff.py", "game/ui/panels/politics_panel.py",
                     "game/ui/panels/polity_tab.py"}
