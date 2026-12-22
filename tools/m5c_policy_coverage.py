"""ETS-M5C-POLICY-EFFECT-COVERAGE-R1: which policy of the design really does something in the game, by measurement.

Read-only: nothing in the game is changed and no save is written. Three things are put side by side for all 40 law
categories / 157 options:

* code     every place in ``game/`` that names a law slot (``readers``), sorted by hand in ``REVIEWED``;
* measure  the same game is played once per option (every country gets it at the start; test input) and the end states
           are compared field by field. ``engine`` = nobody gives orders. ``orders`` = the orders the AI gave under the
           scenario's own laws are replayed in every world, so a difference is the engine's, not an AI choice;
* design   ``DESIGN``: what master design v4.4 asks for, what is missing, and whether the rule itself is decided.

    .venv\\Scripts\\python tools/m5c_policy_coverage.py --out docs/m5c_policy_effect_coverage_r1

writes laws_157.csv and ideologies_36.csv there. Without --out it only prints. Exit code 0 = the measurement agrees with
the table in ``DESIGN``.
"""

from __future__ import annotations

import argparse
import ast
import csv
import dataclasses
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.ai.controller import evaluate_all_ai_countries  # noqa: E402
from game.core import constants as K  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.politics.registry import registry  # noqa: E402

SCENARIOS = ("scenario_1836", "scenario_1957", "scenario_2035")
WORKS, MOOD, STORED = "실제 효과", "정치 반응만", "저장만"
# approval and unrest of the interest groups, the independence will of a base: numbers no other rule turns into money,
# goods, people or research within the compared weeks
POLITICAL = frozenset({"country_ig_approval", "country_revolution_risk", "region_independence_will"})

# Rule state: 결정 = the rule and its numbers are in the design and in the game; 일부 = part of the contract works;
# 자료 = the contract is approved, the ledger or records it needs do not exist (design 8.3.9: lock it);
# 미확정 = numbers or conditions are not decided (a user decision comes first).
# category -> (measured class, rule state, what works today, what is missing or undecided)
DESIGN: dict[str, tuple[str, str, str, str]] = {
    "A01": (STORED, "자료", "없음(시험 스위치의 법안·정치운동 화면만 읽음)", "헌정 규칙 자료, 승계, 기업 주권 원장"),
    "A02": (STORED, "자료", "없음(시험 스위치의 법안·정치운동만 읽음)", "정부 구성·임면·신임 규칙"),
    "A03": (STORED, "자료", "없음(시험 스위치의 법안·정치운동만 읽음)", "정당·의석·정족수(M4-6)"),
    "A04": (STORED, "미확정", "없음", "선거, 유권자·재산·성별 자료; 적격률은 기획상 실험값"),
    "A05": (STORED, "자료", "없음", "정당·선거(M4-6)"),
    "A06": (STORED, "미확정", "없음", "지방 권한·세무 배분 기록과 비율"),
    "A07": (STORED, "자료", "없음", "사법 심사(M4-6)"),
    "A08": (STORED, "미확정", "없음", "주민별 국적·신분 기록; 권리 격차 산식은 기획상 실험값"),
    "A09": (STORED, "미확정", "없음", "정보 공개·관측 정책과 계수"),
    "A10": (STORED, "미확정", "없음(시험 스위치의 정치운동 조직 속도만, 시험값)", "조직·집회 자료와 계수"),
    "A11": (WORKS, "일부", "1836 성직자 급여의 국고 지원 비율", "종교 교육, 법적 차별, 종교 조직 자료"),
    "B01": (WORKS, "일부", "권한표 16행 중 6행이 명령을 허용·거부", "나머지 10행은 해당 명령이 게임에 없음"),
    "B02": (STORED, "자료", "없음", "지분·운영권·보상 원장"),
    "B03": (STORED, "자료", "없음", "토지 보유·임대·지대 원장"),
    "B04": (STORED, "자료", "없음", "채굴 특허·로열티 기록"),
    "B05": (STORED, "미확정", "없음(세율 단계만 작동)", "세목별 과세표준과 세율"),
    "B06": (WORKS, "결정", "수출입 관세와 교역 허용", "자국 시장끼리의 교역도 막거나 과세함(기획 F09의 정정 검토 대상)"),
    "B07": (STORED, "자료", "없음", "은행·예금·대출 원장"),
    "B08": (STORED, "자료", "없음", "기업 집중도·감독 자료"),
    "C01": (STORED, "자료", "없음", "주민별 법적 신분"),
    "C02": (STORED, "자료", "없음", "신분, 이동 제한, 의무 노동 기록"),
    "C03": (STORED, "자료", "없음", "나이, 근로시간 자료"),
    "C04": (STORED, "자료", "없음", "산업재해·안전 비용 모델"),
    "C05": (STORED, "미확정", "없음", "조합·교섭 상대 자료, 교섭이 임금에 닿는 방식"),
    "C06": (STORED, "미확정", "없음(교육 시설 수준만 작동)", "교육부 예산·인력 계수"),
    "C07": (STORED, "미확정", "없음", "의료 서비스와 보건부 계수"),
    "C08": (STORED, "미확정", "없음", "지급 대상·금액·재원"),
    "C09": (STORED, "미확정", "없음", "이민 허용량과 자격 심사"),
    "C10": (STORED, "미확정", "없음", "치안본부 예산·인력 계수"),
    "C11": (STORED, "자료", "없음", "군사 인력 원장(M4-5)"),
    "D01": (STORED, "자료", "없음", "지구 개척 기능"),
    "D02": (WORKS, "일부", "발사비, 투자 기금 사용, 발사장 조차료", "투자 기금의 기술·거점 안정 조건, 자유 시장과 특허령의 차이, 특허·면허 기록"),
    "D03": (MOOD, "일부", "자치도 A(독립 의지)", "과세·관세 자치, 참정권, 거점 세수"),
    "D04": (MOOD, "미확정", "시장형의 착취도 +25(독립 의지)", "공공 대납 책임·단가, 할당 규칙(사용자 결정 전 보류)"),
    "D05": (WORKS, "일부", "완전 자동화의 연구 +30%", "자동화 허용 범위, 고용·소비 변화"),
    "D06": (MOOD, "자료", "없음(이해집단 승인도만)", "오염·개발 허가 모델"),
    "D07": (STORED, "자료", "없음", "행성 개조 사업"),
    "D08": (STORED, "미확정", "없음", "거주 허가·계약 기록, 유예 기간"),
    "D09": (STORED, "미확정", "없음", "시술별 허가·의료 자료"),
    "D10": (STORED, "자료", "없음", "디지털 주체 원장"),
}

# (file, function) -> what it does with a law slot. A new reader is an error until someone has looked at it.
EFFECT, TRIAL, OTHER = "효과", "시험 스위치에서만", "읽기·저장·초기값"
REVIEWED: dict[tuple[str, str], str] = {
    ("ai/layers.py", "evaluate_l1_emergency"): EFFECT,
    ("ai/layers.py", "_select_lease_command"): EFFECT,
    ("ai/layers.py", "evaluate_l3_policy"): EFFECT,
    ("core/engine.py", "SimulationCore.apply_pending_commands"): EFFECT,
    ("core/snapshot.py", "StateSnapshot"): OTHER,
    ("core/snapshot.py", "StateSnapshot.from_state"): OTHER,
    ("core/state.py", "SimState"): OTHER,
    ("core/state.py", "SimState.compute_state_hash"): OTHER,
    ("core/state_diff.py", "_bills_summary"): TRIAL,
    ("core/loader.py", "load_scenario_into_state"): OTHER,
    ("core/state.py", "SimState.allocate"): OTHER,
    ("diplomacy/treaties.py", "_trade_closed"): TRIAL,
    ("economy/income_v2.py", "stage7_public_payroll"): EFFECT,
    ("economy/market.py", "stage4_clear_markets_and_trade"): OTHER,
    ("economy/market.py", "stage4_clear_markets_and_trade_kernel"): EFFECT,
    ("politics/bills.py", "authority_table"): TRIAL,
    ("politics/bills.py", "institution_of"): TRIAL,
    ("politics/bills.py", "_eligibility_core"): TRIAL,
    ("politics/bills.py", "_implement"): TRIAL,
    ("politics/bills.py", "propose"): TRIAL,
    ("politics/bills.py", "view"): TRIAL,
    ("politics/civil_transition.py", "rules"): TRIAL,
    ("politics/civil_transition.py", "approval_rule"): TRIAL,
    ("politics/civil_transition.py", "_org_factor"): TRIAL,
    ("politics/civil_transition.py", "_advance_amendments"): TRIAL,
    ("politics/civil_transition.py", "_demand_package"): TRIAL,
    ("politics/civil_transition.py", "_final_laws"): TRIAL,
    ("politics/civil_transition.py", "_opt_id"): TRIAL,
    ("politics/civil_transition.py", "_unresolved"): TRIAL,
    ("politics/civil_transition.py", "apply_constitutional_change"): TRIAL,
    ("politics/civil_transition.py", "hash_update"): TRIAL,
    ("politics/civil_transition.py", "package_vote"): TRIAL,
    ("politics/civil_transition.py", "response_block"): TRIAL,
    ("politics/independence.py", "compute_region_independence_metrics"): EFFECT,
    ("politics/independence.py", "_apply_colony_law"): EFFECT,
    ("politics/independence.py", "release_region_as_subject"): EFFECT,
    ("politics/interest_groups.py", "update_interest_groups_week"): EFFECT,
    ("politics/laws.py", "<module>"): OTHER,
    ("politics/laws.py", "_mirror_legacy_composite"): OTHER,
    ("politics/laws.py", "advance_laws_week"): OTHER,
    ("politics/laws.py", "compute_law_pass_chance"): OTHER,
    ("politics/laws.py", "get_enacted_law_option"): OTHER,
    ("politics/permissions.py", "matrix"): OTHER,
    ("politics/permissions.py", "decide"): EFFECT,
    ("politics/polity_foundation.py", "_national_law"): OTHER,
    ("politics/polity_foundation.py", "_region_law"): OTHER,
    ("politics/registry.py", "build_registry"): OTHER,
    ("politics/registry.py", "effective_law"): OTHER,
    ("politics/registry.py", "load_country_politics"): OTHER,
    ("politics/registry.py", "politics_errors"): OTHER,
    ("population/lifecycle.py", "_stage8_apply_generations_and_migration_serial"): EFFECT,
    ("space/leases.py", "evaluate_lease_consent"): EFFECT,
    ("space/missions.py", "preview_launch"): EFFECT,
    ("space/tech.py", "get_country_research_mult"): EFFECT,
}

# Reviewed readers of a candidate that is not in main yet: m5c/d04-lifesupport-effects-r1 (4b32d5f), display figures only.
CANDIDATE: dict[tuple[str, str], str] = {
    ("economy/life_support_account.py", "_own_law"): OTHER,
    ("economy/life_support_account.py", "account"): OTHER,
}

# What the politics screen says about an option and the game does not do: (option, words on the screen, what is so)
FALSE_CLAIMS: tuple[tuple[str, str, str], ...] = (
    ("law.space_state_monopoly", "위신·안정성 높음", "위신도 안정도도 바뀌지 않는다"),
    ("law.space_privatization", "면허세 폐지", "면허세가 없다"),
    ("law.space_privatization", "본국 세수 -25%", "세금은 그대로다"),
    ("law.space_charter_monopoly", "초대형 투자 기금 유입", "기금은 자유 상업 우주 시장과 같다"),
    ("law.space_charter_monopoly", "거대기업 정치력 독점", "정치력은 자유 상업 우주 시장과 같다"),
    ("law.col_direct_exploitation", "본국 세수 극대화", "세금은 그대로다"),
    ("law.col_federation", "독립 반란 종식", "독립 의지가 위기 기준 65를 넘을 수 있다"),
    ("law.ai_human_licensed", "드론 투입 제한", "생산 방식과 투입이 그대로다"),
    ("law.ai_human_licensed", "일자리 보존", "고용이 그대로다"),
    ("law.ai_licensed_agents", "요구 인력 50% 절감", "일자리 수가 그대로다"),
    ("law.ai_agi_governance", "급진파 증가", "급진파가 그대로다"),
    ("law.ai_ubi_dividend", "소비 시장 방어", "소비가 그대로다"),
    ("law.ai_ubi_dividend", "급진파 완화", "급진파가 그대로다"),
    ("law.ai_ubi_dividend", "막대한 세수 소모", "국고에서 나가는 돈이 없다"),
    ("law.env_unrestricted", "자원 산출 극대화", "산출이 그대로다"),
    ("law.env_terraforming", "거주·경작 상한 점진적 확대", "상한이 그대로다"),
    ("law.env_conservation", "과학력·생태 관광 수익 상승", "연구와 수입이 그대로다"),
)


def readers() -> dict[tuple[str, str], set[str]]:
    """(file under game/, function) -> the LAW_SLOT_* names it uses, and country_laws / effective_law, from the source."""
    out: dict[tuple[str, str], set[str]] = {}
    game = ROOT / "game"
    for path in sorted(game.rglob("*.py")):
        rel = path.relative_to(game).as_posix()
        if rel == "core/constants.py":
            continue

        def walk(node, where: tuple[str, ...]) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.Import, ast.ImportFrom)):
                    continue
                name = child.id if isinstance(child, ast.Name) else child.attr if isinstance(child, ast.Attribute) else ""
                if name.startswith("LAW_SLOT_") or name in ("country_laws", "effective_law"):
                    out.setdefault((rel, ".".join(where) or "<module>"), set()).add(name)
                scope = isinstance(child, (ast.FunctionDef, ast.ClassDef))
                walk(child, (*where, child.name) if scope else where)

        walk(ast.parse(path.read_text(encoding="utf-8")), ())
    return out


def unreviewed() -> set[tuple[str, str]]:
    """Readers nobody has looked at, and reviewed ones that are gone (a candidate's may be there or not)."""
    return (set(readers()) ^ set(REVIEWED)) - set(CANDIDATE)


def slot_names() -> dict[str, str]:
    """LAW_SLOT_* name -> category id."""
    by_slot = {c.slot: c.id for c in registry().categories}
    return {n: by_slot[getattr(K, n)] for n in dir(K) if n.startswith("LAW_SLOT_")}


def fields(state) -> dict[str, np.ndarray]:
    return {f.name: v.copy() for f in dataclasses.fields(state)
            if isinstance(v := getattr(state, f.name), np.ndarray)}


def different(a: dict, b: dict, ignore: tuple[str, ...] = ("country_laws",)) -> set[str]:
    return {k for k in a if k not in ignore and not (
        a[k].shape == b[k].shape and np.array_equal(a[k], b[k], equal_nan=a[k].dtype.kind == "f"))}


def record_orders(scenario: str, weeks: int, seed: int = 42) -> list[list]:
    """The orders the AI gives for every country under the scenario's own laws, week by week."""
    core, out = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed), []
    for _ in range(weeks):
        out.append(evaluate_all_ai_countries(core.create_snapshot(), list(range(len(core.state.country_id)))))
        core.enqueue_commands(out[-1])
        core.step_week()
    return out


def play(scenario: str, weeks: int, change=None, orders: list[list] | None = None, seed: int = 42) -> dict:
    """The end state after ``weeks``; ``change(state)`` is the test input made at the start."""
    core = SimulationCore.load_scenario(ROOT / "data" / f"{scenario}.json", seed=seed)
    if change is not None:
        change(core.state)
    for w in range(weeks):
        if orders:
            core.enqueue_commands(orders[w])
        core.step_week()
    return fields(core.state)


def set_law(slot: int, value: int):
    def change(st) -> None:
        st.country_laws[:, slot] = value
    return change


def values_of(cat) -> list[int]:
    """Option values, then the values only the old composite laws hold (UBI, terraforming)."""
    return [o.value for o in cat.options] + [c.value for c in registry().composites if c.slot == cat.slot]


def without_law_orders(orders: list[list]) -> list[list]:
    """Law orders are left out: they would overwrite the option under test."""
    return [[c for c in week if type(c).__name__ != "StartLawCommand"] for week in orders]


def measure(scenario: str, weeks: int, cats: list[str]) -> dict[str, dict[tuple[int, int], set[str]]]:
    """category -> (value, value) -> fields that end differently, engine and orders runs together."""
    orders = without_law_orders(record_orders(scenario, weeks))
    out: dict[str, dict[tuple[int, int], set[str]]] = {}
    for cid in cats:
        cat = registry().category(cid)
        pairs: dict[tuple[int, int], set[str]] = {}
        for given in (None, orders):
            ends = {v: play(scenario, weeks, set_law(cat.slot, v), given) for v in values_of(cat)}
            for i, v in enumerate(ends):
                for u in list(ends)[i + 1:]:
                    pairs.setdefault((v, u), set()).update(different(ends[v], ends[u]))
        out[cid] = pairs
    return out


def _measure(job):
    return measure(*job)


def class_of(changed: set[str]) -> str:
    return STORED if not changed else MOOD if changed <= POLITICAL else WORKS


def measure_all(weeks: int, jobs: int) -> dict[str, dict[tuple[int, int], set[str]]]:
    ids = [c.id for c in registry().categories]
    work = [(s, weeks, ids[k::4]) for s in SCENARIOS for k in range(4)]
    total: dict[str, dict[tuple[int, int], set[str]]] = {c: {} for c in ids}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for part in pool.map(_measure, work):
            for cid, pairs in part.items():
                for pair, changed in pairs.items():
                    total[cid].setdefault(pair, set()).update(changed)
    return total


def law_rows(found: dict[str, dict[tuple[int, int], set[str]]]) -> list[dict]:
    from game.politics.laws import M3_LAW_GROUPS

    on_screen = {o.option_id for g in M3_LAW_GROUPS for o in g.options}
    claims: dict[str, list[str]] = {}
    for law_id, words, _ in FALSE_CLAIMS:
        claims.setdefault(law_id, []).append(words)
    names, code = slot_names(), readers()
    rows = []
    for cat in registry().categories:
        _, rule, works, missing = DESIGN[cat.id]
        where = {kind: sorted({f"{f}:{fn}" for (f, fn), used in code.items() if REVIEWED.get((f, fn)) == kind
                               and cat.id in {names.get(n) for n in used}}) for kind in (EFFECT, TRIAL)}
        for o in cat.options:
            mine = {p: ch for p, ch in found[cat.id].items() if o.value in p}
            twin = sorted({a if b == o.value else b for (a, b), ch in mine.items() if not ch - {"country_ig_approval", "country_revolution_risk"}})
            rows.append({
                "분야": cat.id, "분야 이름": cat.name_ko, "선택지": o.id, "값": o.value, "선택지 이름": o.name_ko,
                "기획 단계": cat.stage, "규칙 상태": rule,
                "측정": class_of(set().union(*mine.values()) if mine else set()),
                "이 측정에서 결과가 같은 값": " ".join(map(str, twin)) if class_of(set().union(*mine.values())) != STORED else "모두",
                "지금 작동하는 것": works, "없거나 미확정인 것": missing,
                "효과 코드": " / ".join(where[EFFECT]), "시험 스위치 코드": " / ".join(where[TRIAL]),
                "일반 화면에서 제정": "예" if o.id in on_screen else "아니오",
                "사실과 다른 화면 문구": " / ".join(claims.get(o.id, [])),
                "AI가 고름": {"law.space_ppp": "예(12주 판단)", "law.ls_public_guarantee": "예(12주 판단)",
                           "law.col_autonomy": "독립 위기 답변", "law.col_federation": "독립 위기 답변"}.get(o.id, "아니오"),
                "저장": "예"})
    return rows


def ideology_rows() -> list[dict]:
    from game.politics.ideology_registry import ideology_registry
    from game.politics.pol21 import ideology_ids

    reg = ideology_registry()
    with open(ROOT / "data/politics/r2a_dplus/alaw_dplus_matrix_long.csv", encoding="utf-8") as fh:
        cells = [r for r in csv.DictReader(fh) if r["valid"] == "1"]
    import json

    doc = json.loads((ROOT / "data/politics/ideologies.json").read_text(encoding="utf-8"))
    aff = json.loads((ROOT / "data/politics/ig_ideology_affinity.json").read_text(encoding="utf-8"))
    rows = []
    for i in doc["ideologies"]:
        reg.index(i["id"])
        rows.append({
            "번호": i["ordinal"] + 1, "이념": i["id"], "이름": i["name_ko"], "묶음": "미래" if i["ordinal"] >= 26 else "역사·근현대",
            "계열": i["family"], "값이 있는 정책 축": sum(v is not None for v in i["vector"]),
            "연결된 이해집단": sum(i["id"] in (*r["primary"], *r["secondary"]) for r in aff["rows"]),
            "A군 법 입장(46칸 중)": sum("ideo." + r["ideology"] == i["id"] for r in cells),
            "일반 게임": "없음", "1836 시험 스위치": "예" if i["id"] in ideology_ids() else "아니오",
            "1957·2035": "켤 수 없음", "발현 조건": "글로만 있음(규칙 아님)"})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=20)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--out")
    a = ap.parse_args()
    found = measure_all(a.weeks, a.jobs)
    ok = True
    for cat in registry().categories:
        got = class_of(set().union(*found[cat.id].values()))
        ok = ok and got == DESIGN[cat.id][0]
        print(f"{'OK  ' if got == DESIGN[cat.id][0] else 'DIFF'} {cat.id} {cat.name_ko}: {got} | 규칙 {DESIGN[cat.id][1]}")
    unknown = unreviewed()
    print("검토하지 않은 코드:", sorted(unknown) or "없음")
    if a.out:
        out = ROOT / a.out
        out.mkdir(parents=True, exist_ok=True)
        for name, rows in (("laws_157.csv", law_rows(found)), ("ideologies_36.csv", ideology_rows())):
            with open(out / name, "w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, list(rows[0]), lineterminator="\n")
                w.writeheader()
                w.writerows(rows)
            print(name, len(rows))
    return 0 if ok and not unknown else 1


if __name__ == "__main__":
    raise SystemExit(main())
