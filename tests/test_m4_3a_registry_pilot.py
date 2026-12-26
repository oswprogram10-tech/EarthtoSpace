"""ETS-M43-A registry pilot: the offline 124-row design registry, the 20-tech runtime crosswalk and per-scenario
records, plus isolated checks for what later bundles will change (mask words, saves, new countries, UI/AI rule).

Nothing here changes the runtime: the 20 slots, ids, costs, prerequisites, effects and save arrays stay as they are.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401  (import order: game.space imports back into game.core)
from game import tech_design_registry as R
from game.core.commands import ReleaseRegionCommand, SelectTechCommand
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.space.tech import TECH_CATCH_UP_DISCOUNT, TECH_INDEX_BY_ID, TECH_SPECS, effective_tech_cost, tech_research_block_reason

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]

# The canon transcription given with the task (design v4.4 5.3-5.5), ';' between names. The data file must match it.
CANON = {
    (1, "production"): "인클로저·집약농업; 수직갱 채굴; 베세머 제강; 대기압 증기기관; 철도·기관차; 통조림·기계공구",
    (1, "military"): "상비군·전열보병; 후장식 포병; 건선거·증기선; 강선·뇌관; 참모본부; 군수 보급",
    (1, "society"): "합리주의·대학; 관료제·중앙집권; 주식거래소·은행; 민주주의·평등주의; 식민지화; 전신망",
    (2, "production"): "평로 제강·철근콘크리트; 다이너마이트; 발전·교류송전; 유정(펌프잭); 내연기관; 컨베이어·질소고정",
    (2, "military"): "철갑선·어뢰; 연발총·기관총; 전신 지휘; 참호전·잠수함; 드레드노트; 군용 항공 기초",
    (2, "society"): "중앙은행·주식회사; 민족주의·범민족주의; 노동운동·사회주의; 퀴닌·근대의학; 철골 건물; 다자 동맹",
    (3, "production"): "홀-에루 알루미늄 제련; 석유화학·플라스틱; 자동차 대량생산; 진공관·초기 전자; 항생제·정밀제약; 아크 용접",
    (3, "military"): "동력 항공기; 제트 추진; 기갑·전술; 레이더·원격 유도; 액체연료 로켓 공학(발사장·궤도 개방); 핵분열 기초; "
                     "해군 항공·상륙 교리; 통합 방공·대전차 체계",
    (3, "society"): "국가 R&D·우주국; 대중매체·라디오; 복지국가; 중앙계획·거시경제; 국제 기구; 대중 고등교육",
    (4, "production"): "트랜지스터·반도체; 티타늄·내열복합재; 상업 원자력; 태양광·RTG; 디지털 통신·데이터센터; 고속철도",
    (4, "military"): "다단 로켓·궤도 역학(태양계 개방); 유인 캡슐·ECLSS; 랑데부·도킹; 달 착륙·심우주 탐사선; 통신·정찰 위성망; "
                     "궤도 조기경보; 복합장갑·주력전차; 정밀유도·미사일 체계; 원자력 해군 추진; 초음속·다목적 항공기; "
                     "회전익·수직이착륙; 조기경보·전자전",
    (4, "society"): "외기권 우주 조약; 적도 발사장 조차 외교; 글로벌 금융·다국적 기업; 환경 보호(생태주의자); 인터넷·정보화; "
                    "지식재산권·안보 기밀",
    (5, "production"): "에이전트 AI (Agentic AI); 초기 AGI 및 자율 연구소; 오류 내성 양자컴퓨팅 (FTQC); 달 표토 소결 3D 프린팅; "
                       "회전 인공중력 정거장 (0.67G+); 상업 핵융합 (D-T 방식)",
    (5, "military"): "재사용 발사체 (RLV); 핵열 추진 (NTP / DRACO); 궤도 추진제 저장소·급유망; 궤도 조선소 (무중력 건조); "
                     "우주 태양광 발전 (SBSP); 궤도 방위망 및 우주군 독트린; 스텔스·유무인 복합전; 자율 무인 전투체계; "
                     "행성 표면전·우주 보병 장비; 궤도 점방어·근거리 초계; 궤도 원정 보급·수리 함대",
    (5, "society"): "상업 우주법 및 민간 채굴권; 우주 노조 및 벨터 정체성; 무중력 바이오 및 우주 관광; AI·자동화 노사 합의제; "
                    "행성 식민지 총독부 체계; 심우주 장기 체류 의료",
    (6, "production"): "생물재생형 폐쇄 생태계 (BLSS); 액적 방열판 (Liquid Droplet Radiator); 능동 자기장 방사선 차폐; "
                       "달 표토·외행성 헬륨-3 채집; D-He3 무중성자 핵융합; 행성 대기·온도 테라포밍",
    (6, "military"): "MW급 핵전기·MPD 추진; 달·화성 매스 드라이버; 회전 스카이훅 (Rotating Skyhook); 버치 궤도 링 (Birch Orbital Ring); "
                     "CNT 우주 엘리베이터; 핵융합 토치 드라이브 및 궤도 함대; 전자기·지향성 에너지 무장; 심우주 원정 함대 교리; "
                     "행성 표면 기갑·강하 체계",
    (6, "society"): "보편 기본소득 (UBI) 및 AI 배당; 식민지 자치 헌장; 행성 연방제; 행성 생태 보존 윤리법; "
                    "AI 거버넌스 및 정렬(Alignment) 법; 태양계 중앙은행 및 단일 통화",
}


def _reg():
    return copy.deepcopy(R.load_registry())


def _cw():
    return copy.deepcopy(R.load_crosswalk())


# ----------------------------------------------------------------------------------------- registry
def test_registry_matches_canon_transcription_and_counts():
    reg = _reg()
    assert R.validate_registry(reg) == []
    for (era, track), text in CANON.items():
        got = [r["name_ko"] for r in reg["rows"] if r["era"] == era and r["track"] == track]
        assert got == [n.strip() for n in text.split(";")], (era, track)
    rows = reg["rows"]
    assert len(rows) == 124
    assert [sum(r["era"] == e for r in rows) for e in range(1, 7)] == [18, 18, 20, 24, 23, 21]
    assert {t: sum(r["track"] == t for r in rows) for t in R.TRACKS} == {"production": 36, "military": 52, "society": 36}
    adds = {r["v36_military_addition"]: r["name_ko"] for r in rows if r["v36_military_addition"]}
    assert sorted(adds) == list(range(1, 17))
    assert adds[1] == "해군 항공·상륙 교리" and adds[8] == "조기경보·전자전" and adds[16] == "행성 표면 기갑·강하 체계"


def test_review_keys_are_temporary_and_never_play_or_save_ids(tmp_path):
    keys = [r["review_key"] for r in R.load_registry()["rows"]]
    assert not set(keys) & set(TECH_INDEX_BY_ID) and all(k.startswith("review.") for k in keys)
    # a review key in a scenario's owned list is not a tech: the real loader ignores it
    raw = json.loads((ROOT / "data/scenario_2035.json").read_text(encoding="utf-8"))
    raw["countries"][0]["unlocked_techs"] = ["review.e4.mil.01", "review.e5.mil.01"]
    p = tmp_path / "s.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    core = SimulationCore.load_scenario(str(p), seed=1000)
    assert int(core.state.country_tech_owned[0].sum()) == 0
    # and an order naming one is refused without touching research
    h = core.state.compute_state_hash()
    core.enqueue_commands([SelectTechCommand(country_id=0, tech_id="review.e5.mil.01")])
    core.apply_pending_commands()
    assert [r for _c, r in core.last_command_rejections] == ["UNKNOWN_TECH"]
    assert core.state.compute_state_hash() == h


@pytest.mark.parametrize("mutate,needle", [
    (lambda d: d["rows"].pop(), "124"),
    (lambda d: d["rows"][1].update(review_key=d["rows"][0]["review_key"]), "review_key 중복"),
    (lambda d: d["rows"][0].update(permanent_id="tech.enclosure"), "미확정 필드"),
    (lambda d: d["rows"][0].update(cost=6000), "미확정 필드"),
    (lambda d: d["rows"][0].update(review_key="tech.enclosure"), "임시 검토키"),
    (lambda d: d["rows"][-1].update(is_speculative=False), "is_speculative"),
    (lambda d: d["rows"][0].update(name_ko=d["rows"][1]["name_ko"]), "표시명 중복"),
    (lambda d: next(r for r in d["rows"] if r["v36_military_addition"] == 1).update(source_section="5.5"), "중복 등록"),
])
def test_registry_validator_rejects(mutate, needle):
    d = _reg()
    mutate(d)
    assert any(needle in e for e in R.validate_registry(d)), R.validate_registry(d)


# ----------------------------------------------------------------------------------------- crosswalk
def test_crosswalk_valid_and_no_confirmed_identity_without_evidence():
    cw, reg = _cw(), _reg()
    assert R.validate_crosswalk(cw, reg) == []
    c = R.summary_counts(cw, reg)
    assert c["runtime_by_class"]["CONFIRMED_SAME"] == 0  # no permanent ids / exact prereqs in the canon yet
    assert sum(c["runtime_by_class"].values()) == 20 and sum(c["design_by_class"].values()) == 124
    assert c["design_by_class"]["DESIGN_ONLY"] == 124 - sum(len(e["design_candidates"]) for e in cw["runtime"])


@pytest.mark.parametrize("mutate,needle", [
    (lambda d: d["runtime"][8].update(cost=4000.0), "고정값"),
    (lambda d: d["runtime"][0].update(**{"class": "CONFIRMED_SAME"}), "확정 동일"),
    (lambda d: d["runtime"][2].update(**{"class": "RUNTIME_ONLY"}), "기존 전용"),
    (lambda d: d["runtime"][3]["design_candidates"].append(dict(d["runtime"][2]["design_candidates"][0])), "N:1"),
    (lambda d: d["runtime"][4]["design_candidates"][0].update(review_key="review.e9.mil.01"), "없는 설계 행"),
    (lambda d: d["runtime"][5].update(runtime_effects=["free_bonus"]), "효과"),
    (lambda d: d["runtime"][9]["runtime_effects"].append("transfer_mult"), "효과 상태/종류"),
    (lambda d: d["runtime"][9]["unwired_helpers"][0].update(function="get_country_launch_cost_mult"), "미연결 보조 계산"),
    (lambda d: d["effect_kind_paths"].pop("research_mult"), "작동 경로"),
    (lambda d: d["effect_kind_paths"]["propulsion_tier"].update(settlement="CONFIRMED"), "정산 효과"),
])
def test_crosswalk_validator_rejects(mutate, needle):
    d = _cw()
    mutate(d)
    assert any(needle in e for e in R.validate_crosswalk(d, _reg())), R.validate_crosswalk(d, _reg())


def test_claimed_effects_match_the_measured_runtime():
    probe, unwired = R.runtime_effect_probe(), R.unwired_helper_probe()
    for e in R.load_crosswalk()["runtime"]:
        assert set(e["runtime_effects"]) == probe[e["slot"]], e["runtime_id"]
        assert (e["runtime_effect_status"] == "NONE") == (not probe[e["slot"]])
        assert {h["kind"]: h["value_when_owned"] for h in e["unwired_helpers"]} == unwired[e["slot"]], e["runtime_id"]


def test_transfer_helper_is_an_unconnected_side_calculation_not_an_effect():
    """ETS-M43-A-FIX: get_country_transfer_mult changes with techs 9/16 but no game code calls it."""
    from game.space.tech import get_country_transfer_mult

    assert R.game_call_sites("get_country_transfer_mult") == []
    st = SimulationCore.load_scenario(str(ROOT / "data/scenario_2035.json"), seed=1000).state
    vals = []
    for techs in ((), (9,), (9, 16)):
        st.country_tech_owned[0, 9] = st.country_tech_owned[0, 16] = 0
        for t in techs:
            st.country_tech_owned[0, t] = 1
        vals.append(round(get_country_transfer_mult(st, 0), 4))
    assert vals == [1.0, 0.6, 0.39]  # the helper's own numbers, recorded but not counted
    cw = R.load_crosswalk()
    assert all("transfer_mult" not in e["runtime_effects"] for e in cw["runtime"])
    assert {e["slot"]: [(h["kind"], h["value_when_owned"]) for h in e["unwired_helpers"]]
            for e in cw["runtime"] if e["unwired_helpers"]} == {9: [("transfer_mult", 0.6)], 16: [("transfer_mult", 0.65)]}
    # the confirmed propulsion-tier effect stays
    assert [e["runtime_effect_status"] for e in cw["runtime"] if e["slot"] in (9, 13, 16)] == ["ACTIVE"] * 3
    assert all("propulsion_tier" in cw["runtime"][s]["runtime_effects"] for s in (9, 13, 16))


def test_propulsion_tier_reaches_the_screen_but_not_the_weekly_settlement():
    """The tier (base multiplier + synodic swing amplitude) is read by the UI diff; settlement uses fixed numbers."""
    from game.economy.logistics import PROPULSION_TIERS

    paths = R.propulsion_paths()
    assert [x.split(":")[0] for x in paths["ui_display"]] == ["game/core/state_diff.py"]
    assert paths["path_helper"]["game_callers"] == []
    # 5 call sites with the fixed numbers (was 4): cargo R1 (e62669b) added _freight_path_surcharge, the dispatch-time freight sum over a
    # rerouted path, which calls compute_effective_surcharge with the same fixed 0.05 / 1.0. It reads no technology (checked below).
    assert len(paths["settlement"]) == 5 and not paths["settlement_reads_tech"]
    assert {(c["base_mult"], c["swing_amp"]) for c in paths["settlement"]} == {("0.05", "1.0")}
    assert R.load_crosswalk()["effect_kind_paths"]["propulsion_tier"]["scope"] == "UI_DISPLAY"

    core = SimulationCore.load_scenario(str(ROOT / "data/scenario_2035.json"), seed=1000)
    base = copy.deepcopy(core.state)
    first, tiers = [], []
    for techs, tier in (((), 0), ((9,), 1), ((9, 13), 2), ((9, 16), 3)):
        st = copy.deepcopy(base)
        st.country_tech_owned[0, [9, 13, 16]] = 0
        for t in techs:
            st.country_tech_owned[0, t] = 1
        core.state = st
        d = build_state_diff(core, player_country_id=0)
        assert d.markets.propulsion_tier == PROPULSION_TIERS[tier][0]
        _, b, amp = PROPULSION_TIERS[tier]
        prop = float(st.market_current_price[0, 50]) / 100.0
        for e in d.markets.edges:  # screen cost = dv * price * base * (1 + swing amplitude * phase)
            assert e.effective_surcharge == pytest.approx(e.delta_v * prop * b * (1.0 + amp * e.phase_penalty), rel=1e-9)
        first.append(round(next(e.effective_surcharge for e in d.markets.edges if e.effective_surcharge > 0), 4))
        tiers.append((b, amp))
    assert first == [10.34, 6.204, 3.619, 1.551]  # reviewer's 10.34 / 6.204 / 1.551 (none / 9 / 9+16)
    assert tiers == [(1.0, 3.0), (0.6, 1.8), (0.35, 1.0), (0.15, 0.4)]

    out = {}  # one real week from the same state, techs 9/13/16 off or on for every country
    for on in (0, 1):
        st = copy.deepcopy(base)
        st.country_tech_owned[:, [9, 13, 16]] = on
        core.state = st
        core.step_week()
        out[on] = (st.route_transport_cost.copy(), st.route_volume.copy())
    assert int((out[0][0] > 0).sum()) > 0
    assert np.array_equal(out[0][0], out[1][0]) and np.array_equal(out[0][1], out[1][1])


def test_every_literal_tech_slot_in_code_is_documented():
    """A new hard-coded tech slot anywhere in game/ must be added to the crosswalk (and this list) first."""
    assert R._literal_gate_indices()["all"] == {1, 6, 8, 9, 10, 13, 14, 15, 16}


def test_runtime_duplicates_of_the_20_definitions_agree():
    """Isolated check: the AI catalogue equals TECH_SPECS, and (ETS-M43-B) the engine keeps no copy of its own.

    Until M4-3B the engine held a literal id map and two cost tables that this test compared with TECH_SPECS;
    they were removed so the engine reads game/space/tech.py, and the check became "no copy left".
    """
    from game.ai.profiles import TECH_CATALOG

    assert [(t.idx, t.tech_id, t.era, t.cost, tuple(t.prerequisites), t.track) for t in TECH_CATALOG] == \
           [(t.idx, t.tech_id, t.era, t.cost, tuple(t.prerequisites), t.track) for t in TECH_SPECS]
    src = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "game/core/engine.py", *(ROOT / "game/content").rglob("*.py")))
    assert re.findall(r'"(tech\.[a-z0-9_]+)": (\d+),', src) == []
    assert re.findall(r"tech_costs = \(", src) == []


def test_engine_never_imports_the_registry():
    code = ("import sys; from game.core.engine import SimulationCore; "
            "c = SimulationCore.load_scenario('data/scenario_1957.json', seed=1); c.step_week(); "
            "print('game.tech_design_registry' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == "False"


# ----------------------------------------------------------------------------------------- scenarios
@pytest.fixture(scope="module")
def reports():
    return {s: R.scenario_report(s) for s in R.SCENARIOS}


@pytest.mark.parametrize("scenario", R.SCENARIOS)
def test_records_follow_the_real_loader_and_rule(reports, scenario):
    rep = reports[scenario]
    raw = json.loads((ROOT / scenario).read_text(encoding="utf-8"))
    core = SimulationCore.load_scenario(str(ROOT / scenario), seed=1000)
    st = core.state
    assert [c["code"] for c in rep["countries"]] == [c.get("tag") for c in raw["countries"]]
    for c, rc in zip(rep["countries"], raw["countries"]):
        assert set(c["owned"]) == set(rc.get("unlocked_techs", []))
        rule = {t.tech_id for t in TECH_SPECS if tech_research_block_reason(st, c["row"], t.idx) is None}
        assert set(c["researchable_now"]) == rule
        assert c["ai_would_select"] is None or c["ai_would_select"] in rule  # AI: the same eligibility
        diff = build_state_diff(core, player_country_id=c["row"])  # UI: the same eligibility
        assert {t.tech_id for t in diff.space_agency.techs if t.available} == rule


def test_1836_research_gap_is_recorded_not_filled(reports):
    rep = reports["data/scenario_1836.json"]
    assert rep["era"] == 1 and rep["design_rows_up_to_era"] == 18 and rep["design_rows_up_to_era_unsupported"] == 18
    for c in rep["countries"]:
        assert c["owned"] == [] and c["researchable_now"] == [] and c["ai_would_select"] is None
        assert c["blocked"] == {"TECH_ERA_LOCKED": [t.tech_id for t in sorted(TECH_SPECS, key=lambda t: t.tech_id)]}
        assert c["innovation_per_week"] > 0  # innovation exists, nothing to spend it on: the gap


def test_1957_space_race_contract_is_preserved(reports):
    from game.space.missions import M3_MILESTONE_DEFS, M3_MISSION_SPECS

    rep = reports["data/scenario_1957.json"]
    assert rep["frontier_cost_mult"] == 12.0 and TECH_CATCH_UP_DISCOUNT == 0.5
    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=1000)
    st = core.state
    usa = st.country_code_to_idx["USA"]
    semi = TECH_INDEX_BY_ID["tech.solid_state_semiconductors"]
    assert effective_tech_cost(st, usa, semi) == 12.0 * 3000.0  # nobody owns it yet: frontier cost
    st.country_tech_owned[:, semi] = 1
    st.country_tech_owned[usa, semi] = 0
    assert effective_tech_cost(st, usa, semi) == 12.0 * 3000.0 * 0.5  # spread from the others
    land = M3_MISSION_SPECS["mission.first_lunar_landing"]
    assert "milestone.first_orbital_station" in land.required_milestones  # station before the landing
    assert {k: v.required_techs for k, v in M3_MISSION_SPECS.items()} == {
        "mission.first_satellite": (0,), "mission.first_crewed_orbit": (0, 1), "mission.first_deep_space_probe": (0, 3, 5),
        "mission.first_orbital_station": (0, 3, 4), "mission.first_lunar_landing": (0, 1, 2, 3, 4, 5)}
    assert [m[0] for m in M3_MILESTONE_DEFS] == ["milestone.first_satellite", "milestone.first_crewed_orbit",
                                                "milestone.first_lunar_landing", "milestone.first_deep_space_probe",
                                                "milestone.first_orbital_station"]


def test_2035_shows_plan_links_only_and_opens_no_facility(reports):
    from game.core.buildings import BUILDING_CONSTRUCTION_SPECS

    rep = reports["data/scenario_2035.json"]
    assert rep["era"] == 5 and rep["design_rows_later_eras_plan_only"] == 21
    assert all(s.required_tech_idx == -1 for s in BUILDING_CONSTRUCTION_SPECS.values())  # no tech-gated building
    assert all(r["effects"] is None for r in R.load_registry()["rows"])


# ----------------------------------------------------------------------------------------- isolated checks
@pytest.mark.parametrize("n_tech,bits,words", [
    (124, [0, 63, 64, 123], [(1 << 63) | 1, (1 << 59) | 1]),
    (124, [62, 65], [1 << 62, 1 << 1]),
    (20, [0, 19], [(1 << 19) | 1]),
])
def test_mask_word_boundaries_63_64_123_isolated(n_tech, bits, words):
    m = R.pack_mask(bits, n_tech)
    assert m.dtype == np.uint64 and m.shape == ((n_tech + 63) // 64,)
    assert [int(x) for x in m] == words and R.unpack_mask(m, n_tech) == sorted(bits)


def test_mask_rejects_bit_outside_the_table():
    with pytest.raises(ValueError):
        R.pack_mask([124], 124)
    with pytest.raises(ValueError):
        R.pack_mask([-1], 124)


def test_native_save_keeps_20_slot_ownership_progress_and_active_research(tmp_path):
    from game.ai import evaluate_all_ai_countries

    core = SimulationCore.load_scenario("data/scenario_1957.json", seed=42)
    for _ in range(30):
        n = int(core.state.country_id.shape[0])
        cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n)))
        if cmds:
            core.enqueue_commands(cmds)
        core.step_week()
    st = core.state
    assert (st.country_active_tech_id >= 0).any() and (st.country_tech_progress > 0).any()
    back = load_simulation(save_simulation(core, tmp_path / "t.sav")).state
    for name in ("country_tech_owned", "country_tech_progress", "country_active_tech_id"):
        a, b = getattr(st, name), getattr(back, name)
        assert a.dtype == b.dtype and a.shape == b.shape and np.array_equal(a, b), name
    assert back.country_tech_owned.shape[1] == 20
    assert back.compute_state_hash() == st.compute_state_hash()


def test_new_country_gets_the_overlord_tech_row_isolated():
    from game.politics.independence import release_region_as_subject

    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=7)
    st = core.state
    usa = st.country_code_to_idx["USA"]
    regions = [r for r in range(st.region_id.shape[0]) if int(st.region_owner_country_id[r]) == usa]
    assert len(regions) >= 2
    st.country_active_tech_id[usa] = TECH_INDEX_BY_ID["tech.reusable_launch_vehicles"]
    res = release_region_as_subject(st, ReleaseRegionCommand(country_id=usa, region_ids=(regions[-1],),
                                                             release_type="INDEPENDENT"))
    assert res is not None
    new = int(st.country_id.shape[0]) - 1
    assert np.array_equal(st.country_tech_owned[new], st.country_tech_owned[usa])
    assert np.array_equal(st.country_tech_progress[new], st.country_tech_progress[usa])
    assert int(st.country_active_tech_id[new]) == -1  # the new country starts with no research under way
    rule = [t.idx for t in TECH_SPECS if tech_research_block_reason(st, new, t.idx) is None]
    assert rule == [t.idx for t in TECH_SPECS if tech_research_block_reason(st, usa, t.idx) in (None, "TECH_ALREADY_OWNED")
                    and int(st.country_tech_owned[usa, t.idx]) == 0]


def test_main_window_1836_shows_every_tech_locked_with_the_era_reason():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    w = MainWindow("data/scenario_1836.json", player_country_id=4, start_worker=False)  # PRU
    try:
        diff = w.worker._execute_one_week(True, 1, 4)
        w.space_agency_panel.update_state(diff)
        t = w.space_agency_panel._tech_table
        assert t.rowCount() == 20
        states = {t.item(r, 2).text() for r in range(20)}
        tips = {t.item(r, 0).toolTip() for r in range(20)}
        assert states == {"잠김"} and tips == {"아직 이 시대의 기술이 아닙니다"}
    finally:
        w.close()
