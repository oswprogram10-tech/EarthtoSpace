"""M2 Era 4-5 20-technology tree, prerequisites, modifiers, and weekly research progression.

Single source for the 20 runtime techs (ETS-M43-B): ``TECH_SPECS`` is the only table of ids, order, era, cost and
prerequisites; ``research_block_reason`` is the only research-eligibility rule. The engine's research command
(``select_tech_block``), both weekly research paths (``advance_research_week`` for M2/M3 scenarios and
``advance_research_week_legacy`` for the older M1 path), the UI state diff and the AI tech choice all read these.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from game.core.constants import LAW_SLOT_AI, TECH_SLOT_COUNT
from game.core.state import SimState


@dataclass(frozen=True, slots=True)
class TechDefinition:
    """Canonical M2 technology metadata (P0 Spec 2 §3.5)."""

    idx: int
    tech_id: str
    name: str
    era: int
    cost: float
    prerequisites: tuple[int, ...]
    track: str
    effect_summary: str


# effect_summary is what the player reads in the research table: only what the game does, with the game's own
# numbers; an effect that is planned or was once promised is called "미구현", without a number
# (the rule of the law texts, docs/m5c_policy_ui_truth_r1_report.md; checked by tests/test_m5c_tech_ui_truth.py).
# A bonus that is added before the game's 99 % ceiling (launch success, rocket reliability) is named as such: the real increase
# is smaller where the ceiling cuts it. Text only: no value or calculation changes.
TECH_SPECS: tuple[TechDefinition, ...] = (
    TechDefinition(0, "tech.multistage_rockets", "다단 로켓", 4, 2500.0, (), "LAUNCH", "1957 우주 경쟁의 '최초' 임무 5종 모두에 필요"),
    TechDefinition(1, "tech.solid_state_semiconductors", "고체 반도체", 4, 3000.0, (), "COMPUTE", "고급 생산 방식 사용 가능, 발사 성공률 +4%p(최초 인공위성 제외. 상한 99% 적용 전 보너스라 실제 증가는 상한에서 줄거나 없을 수 있음), 1957 최초 유인 궤도 비행·달 유인 착륙에 필요. 파운드리 생산성 향상은 미구현"),
    TechDefinition(2, "tech.commercial_fission", "상용 핵분열", 4, 3500.0, (), "ENERGY", "1957 최초 달 유인 착륙에 필요. 원자력 발전 해금은 미구현(발전소는 이 기술 없이도 지을 수 있음)"),
    TechDefinition(3, "tech.pv_and_rtg", "태양전지 및 RTG", 4, 2800.0, (), "ENERGY", "1957 최초 심우주 무인 탐사·궤도 정거장·달 유인 착륙에 필요. 우주 전원 효과는 미구현"),
    TechDefinition(4, "tech.rendezvous_docking", "궤도 랑데부·도킹", 4, 3200.0, (0,), "SPACE_OPS", "완료 때 로켓 신뢰도 +3%p(99% 상한까지만 늘어남. 발사 성공률에는 절반 반영), 1957 최초 궤도 정거장·달 유인 착륙에 필요"),
    TechDefinition(5, "tech.deep_space_probes", "심우주 탐사선", 4, 4000.0, (4,), "SPACE_OPS", "1957 최초 심우주 무인 탐사·달 유인 착륙에 필요. 베누 탐사선은 이 기술 없이도 보낼 수 있음"),
    TechDefinition(6, "tech.equatorial_launch_leases", "적도 발사장 조차", 4, 3000.0, (), "LAUNCH", "발사비 -10%. 적도 발사장 조차 협상은 이 기술 없이도 할 수 있음"),
    TechDefinition(7, "tech.global_reserve_currency", "글로벌 기축 통화", 4, 3500.0, (), "INDUSTRY", "상업 우주 특허령의 선행 기술. 국채·세수 효과는 미구현"),
    TechDefinition(8, "tech.reusable_launch_vehicles", "재사용 발사체(RLV)", 5, 8000.0, (0, 1), "LAUNCH", "발사비 -30%, 완료 때 로켓 신뢰도 +5%p(99% 상한까지만 늘어남. 발사 성공률에는 절반 반영)"),
    TechDefinition(9, "tech.nuclear_thermal_propulsion", "핵열 추진(NTP)", 5, 10000.0, (2, 4), "LAUNCH", "물류 화면의 추진 단계 표시만 바뀜. 실제 운송비 절감은 미구현"),
    TechDefinition(10, "tech.orbital_propellant_depots", "궤도 추진제 저장소", 5, 9000.0, (8,), "SPACE_OPS", "발사비 -10%. 궤도 비축·수송 용량 효과는 미구현"),
    TechDefinition(11, "tech.orbital_shipyard_complexes", "궤도 조선소 단지", 5, 12000.0, (10,), "INDUSTRY", "원심 인공중력의 선행 기술. 조선소 효율 향상은 미구현"),
    TechDefinition(12, "tech.lunar_regolith_3d_printing", "달 표토 3D 프린팅", 5, 8500.0, (5,), "INDUSTRY", "완료 위신 +15(모든 기술 공통) 말고는 효과 없음. 기지 건설비 절감은 미구현"),
    TechDefinition(13, "tech.centrifugal_artificial_gravity", "원심 인공중력", 5, 11000.0, (11,), "SPACE_OPS", "물류 화면의 추진 단계 표시만 바뀜. 인공중력과 생활수준 개선은 미구현"),
    TechDefinition(14, "tech.agentic_ai_automation", "에이전틱 AI 자동화", 5, 13000.0, (1,), "COMPUTE", "연구 속도 +15%"),
    TechDefinition(15, "tech.early_agi_systems", "초기 AGI 시스템", 5, 20000.0, (14,), "COMPUTE", "연구 속도 +25%"),
    TechDefinition(16, "tech.dt_fusion_breakthrough", "D-T 핵융합 돌파", 5, 25000.0, (9,), "ENERGY", "물류 화면의 추진 단계 표시만 바뀜. 실제 운송비 절감은 미구현"),
    TechDefinition(17, "tech.commercial_space_charters", "상업 우주 특허령", 5, 7500.0, (7,), "INDUSTRY", "소행성 노동 협약의 선행 기술. 민간 투자 효과는 미구현"),
    TechDefinition(18, "tech.belter_labor_unions", "소행성 노동 협약", 5, 9500.0, (17,), "SPACE_OPS", "노사정 AI 대타협의 선행 기술. 벨터 급진화 완화는 미구현"),
    TechDefinition(19, "tech.ai_tripartite_compact", "노사정 AI 대타협", 5, 16000.0, (14, 18), "COMPUTE", "완료 위신 +15(모든 기술 공통) 말고는 효과 없음. 자동화 반발 완화는 미구현"),
)

TECH_INDEX_BY_ID: dict[str, int] = {t.tech_id: t.idx for t in TECH_SPECS}
TECH_COUNT = len(TECH_SPECS)
if TECH_COUNT != TECH_SLOT_COUNT or [t.idx for t in TECH_SPECS] != list(range(TECH_COUNT)):
    raise RuntimeError("TECH_SPECS must fill slots 0..TECH_SLOT_COUNT-1 in order (save format 6 width)")


# Reasons a research order is refused; shown to the player (D01/D06).
TECH_REJECT_REASON_TEXT: dict[str, str] = {
    "UNKNOWN_TECH": "알 수 없는 기술입니다",
    "INVALID_TECH": "잘못된 기술 번호입니다",
    "TECH_ALREADY_OWNED": "이미 보유한 기술입니다",
    "TECH_ERA_LOCKED": "아직 이 시대의 기술이 아닙니다",
    "TECH_PREREQ_MISSING": "선행 기술이 부족합니다",
}


def research_block_reason(owned_row: np.ndarray, era: int, tech_idx: int) -> str | None:
    """The research rule on one country's ownership row: why it cannot start this tech now, or None.

    Reads only arrays and scalars, so the engine (SimState) and the AI (StateSnapshot) apply the same rule:
    the tech must exist, be unowned, belong to the scenario's era or earlier, and have every prerequisite.
    """
    if not (0 <= tech_idx < TECH_COUNT):
        return "INVALID_TECH"
    spec = TECH_SPECS[tech_idx]
    return spec_block_reason(int(owned_row[tech_idx]) != 0, era, spec.era,
                             (int(owned_row[p]) != 0 for p in spec.prerequisites))


def spec_block_reason(owned: bool, era: int, spec_era: int, prereqs_owned: Iterable[bool]) -> str | None:
    """The rule itself, for one tech described by its era and its prerequisites' ownership.

    Shared by the 20 runtime techs (above) and the isolated M4-3C pilot tech (game.economy.farm_pilot), so a
    pilot tech is judged by exactly the same order of checks: owned, then era, then prerequisites.
    """
    if owned:
        return "TECH_ALREADY_OWNED"
    if int(spec_era) > int(era):
        return "TECH_ERA_LOCKED"
    for ok in prereqs_owned:
        if not ok:
            return "TECH_PREREQ_MISSING"
    return None


def tech_research_block_reason(state: SimState, country_idx: int, tech_idx: int) -> str | None:
    """Return why a country cannot start this tech now, or None if it can.

    The one canonical research rule for player commands, AI, active research, loaded saves and the UI.
    """
    if not (0 <= country_idx < state.country_id.shape[0]) or not (0 <= tech_idx < TECH_COUNT):
        return "INVALID_TECH"
    return research_block_reason(state.country_tech_owned[country_idx], int(state.era), tech_idx)


def select_tech_block(state: SimState, country_idx: int, tech_id: object) -> tuple[int, str | None]:
    """A research order by tech id: (tech index or -1, refusal reason or None).

    An id that is not one of the 20 runtime ids (unknown text, a design review key, a non-text value) is
    ``UNKNOWN_TECH``; otherwise the canonical rule decides. Refusals change nothing (the caller keeps the
    current research and its progress).
    """
    tid = TECH_INDEX_BY_ID.get(tech_id, -1) if isinstance(tech_id, str) else -1
    if tid < 0:
        return -1, "UNKNOWN_TECH"
    return tid, tech_research_block_reason(state, country_idx, tid)


def can_research_tech(state: SimState, country_idx: int, tech_idx: int) -> bool:
    """Return True if tech is unowned, within the era, and all prerequisites are already researched."""
    return tech_research_block_reason(state, country_idx, tech_idx) is None


def missing_tech_prerequisites(state: SimState, country_idx: int, tech_idx: int) -> list[str]:
    """Names of the prerequisites a country still lacks for a tech (for the refusal message)."""
    if not (0 <= tech_idx < len(TECH_SPECS)):
        return []
    return [
        TECH_SPECS[p].name
        for p in TECH_SPECS[tech_idx].prerequisites
        if int(state.country_tech_owned[country_idx, p]) == 0
    ]


def clear_invalid_active_research(state: SimState) -> list[tuple[int, int, str]]:
    """Stop active research that breaks the research rule (bad id, era, missing prerequisite).

    Progress already made is kept. A tech that is already owned is left to the weekly step, which
    clears it as before. Returns (country, tech, reason) for each cleared entry.
    """
    cleared: list[tuple[int, int, str]] = []
    n_c = int(state.country_id.shape[0])
    for c in range(min(n_c, int(state.country_active_tech_id.shape[0]))):
        tid = int(state.country_active_tech_id[c])
        if tid < 0:
            continue
        reason = tech_research_block_reason(state, c, tid)
        if reason is None or reason == "TECH_ALREADY_OWNED":
            continue
        state.country_active_tech_id[c] = -1
        cleared.append((c, tid, reason))
    return cleared


# Share of the frontier research cost saved when every other country already owns the tech. Below 1 so
# laggards still research it themselves: at 1 the last countries got a tech within weeks of the leader and
# 1957 milestones bunched up again (TODO(balance)).
TECH_CATCH_UP_DISCOUNT = 0.5


def effective_tech_cost(state: SimState, country_idx: int, tech_idx: int, owned: np.ndarray | None = None) -> float:
    """Research cost of a tech for one country: frontier research is dearer than catching up.

    With research_frontier_cost_mult = M, a tech no other country owns costs M x base; each other owner
    lowers it, down to M x base x (1 - TECH_CATCH_UP_DISCOUNT) when all others own it, never below base
    (design §5.2 tech spread: laggards learn from leaders). M = 1 (2035, M1) leaves every cost at base. `owned` lets the weekly
    update use start-of-week ownership, so a tech finished by a lower-index country does not discount
    the others in the same week.
    """
    base = float(TECH_SPECS[tech_idx].cost)
    m = float(state.research_frontier_cost_mult)
    if m <= 1.0:
        return base
    n_c = int(state.country_id.shape[0])
    others = n_c - 1
    if others <= 0:
        return base * m
    own = state.country_tech_owned if owned is None else owned
    holders = 0
    for o in range(n_c):
        if o != country_idx and int(own[o, tech_idx]) != 0:
            holders += 1
    share = holders / float(others)
    return max(base, base * m * (1.0 - TECH_CATCH_UP_DISCOUNT * share))


def get_country_launch_cost_mult(state: SimState, country_idx: int) -> float:
    """Compute launch cost multiplier from owned M2 space technologies."""
    mult = 1.0
    if int(state.country_tech_owned[country_idx, 6]) != 0:  # equatorial_launch_leases
        mult *= 0.90
    if int(state.country_tech_owned[country_idx, 8]) != 0:  # reusable_launch_vehicles
        mult *= 0.70
    if int(state.country_tech_owned[country_idx, 10]) != 0:  # orbital_propellant_depots
        mult *= 0.90
    return mult


def get_country_transfer_mult(state: SimState, country_idx: int) -> float:
    """Compute orbital transfer delta-V surcharge multiplier from propulsion tech."""
    mult = 1.0
    if int(state.country_tech_owned[country_idx, 9]) != 0:  # nuclear_thermal_propulsion
        mult *= 0.60
    if int(state.country_tech_owned[country_idx, 16]) != 0:  # dt_fusion_breakthrough
        mult *= 0.65
    return mult


def get_country_research_mult(state: SimState, country_idx: int) -> float:
    """Compute weekly innovation rate multiplier from tech & M2 laws."""
    mult = 1.0
    if int(state.country_tech_owned[country_idx, 14]) != 0:  # agentic_ai_automation
        mult *= 1.15
    if int(state.country_tech_owned[country_idx, 15]) != 0:  # early_agi_systems
        mult *= 1.25
    # AI Automation Law group (slot 2): 2 -> AGI governance (+30%) or M3 unlimited automation
    if state.m2_politics_enabled and int(state.country_laws[country_idx, LAW_SLOT_AI]) == 2:
        mult *= 1.30
    if state.country_milestone_research_bonus_weeks.shape[0] > country_idx and int(state.country_milestone_research_bonus_weeks[country_idx]) > 0:
        mult *= 1.05
    return mult


def advance_research_week_legacy(state: SimState) -> None:
    """Weekly research for scenarios without the M2/M3 space layer (M1): moved here unchanged from the engine.

    Deliberately different from ``advance_research_week`` (kept as it was): plain innovation (no research
    multiplier), base cost (no frontier multiplier or catch-up discount), progress not capped at the cost, no
    prestige or reliability bonus, no completion event, and an already-owned active tech still accrues once
    before it is cleared.
    """
    for c in range(state.country_id.shape[0]):
        tid = int(state.country_active_tech_id[c])
        if 0 <= tid < TECH_COUNT:
            state.country_tech_progress[c, tid] += float(state.country_innovation_per_week[c])
            if state.country_tech_progress[c, tid] >= TECH_SPECS[tid].cost:
                state.country_tech_owned[c, tid] = 1
                state.country_active_tech_id[c] = -1


def advance_research_week(state: SimState) -> list[tuple[int, str]]:
    """Advance weekly tech research for all countries and return completed (country_idx, tech_id)."""
    completed: list[tuple[int, str]] = []
    n_c = state.country_id.shape[0]
    owned_start = state.country_tech_owned.copy() if state.research_frontier_cost_mult > 1.0 else None
    for c in range(n_c):
        if state.country_milestone_research_bonus_weeks.shape[0] > c and int(state.country_milestone_research_bonus_weeks[c]) > 0:
            state.country_milestone_research_bonus_weeks[c] -= 1
        tid = int(state.country_active_tech_id[c])
        if not (0 <= tid < len(TECH_SPECS)):
            continue
        if int(state.country_tech_owned[c, tid]) != 0:
            state.country_active_tech_id[c] = -1
            continue
        gain = float(state.country_innovation_per_week[c]) * get_country_research_mult(state, c)
        state.country_tech_progress[c, tid] += gain
        spec = TECH_SPECS[tid]
        eff_cost = effective_tech_cost(state, c, tid, owned_start)
        if float(state.country_tech_progress[c, tid]) >= eff_cost:
            state.country_tech_owned[c, tid] = 1
            state.country_tech_progress[c, tid] = eff_cost
            state.country_active_tech_id[c] = -1
            state.country_prestige[c] += 15.0
            if tid == 4:  # rendezvous_docking
                state.country_rocket_reliability[c] = np.float32(
                    min(0.99, float(state.country_rocket_reliability[c]) + 0.03)
                )
            elif tid == 8:  # reusable_launch_vehicles
                state.country_rocket_reliability[c] = np.float32(
                    min(0.99, float(state.country_rocket_reliability[c]) + 0.05)
                )
            completed.append((c, spec.tech_id))
    return completed
