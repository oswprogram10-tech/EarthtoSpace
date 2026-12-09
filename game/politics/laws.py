"""M2 3 Core Law Groups x 3 Options (P0 Spec 2 §3.6.2) enactment and effects."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.state import SimState
from game.politics.interest_groups import (
    IG_BELTER_UNIONS,
    IG_SOL_CORPORATIONS,
    IG_TECHNOCRATS,
    IG_TERRESTRIAL_BUREAUCRATS,
)


@dataclass(frozen=True, slots=True)
class LawOptionSpec:
    """Single enactable law option within one of the 3 M2 law groups."""

    option_id: str
    group_idx: int
    value: int
    name: str
    effect_summary: str
    support_igs: tuple[int, ...]
    oppose_igs: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class LawGroupSpec:
    """One of the 3 M2 core law categories."""

    group_idx: int
    group_id: str
    name: str
    options: tuple[LawOptionSpec, ...]


LAW_GROUPS: tuple[LawGroupSpec, ...] = (
    LawGroupSpec(
        0,
        "space_development",
        "우주 개발 주체법",
        (
            LawOptionSpec(
                "law.space_state_monopoly", 0, 0, "국가 주도 독점 체제",
                "국가 위탁 발사비 -30%, 민간 투자 풀 형성 -50%",
                (IG_TERRESTRIAL_BUREAUCRATS,), (IG_SOL_CORPORATIONS,),
            ),
            LawOptionSpec(
                "law.space_ppp", 0, 1, "민·관 공조 인센티브제",
                "민간 궤도 건설 투입 허용, 발사 보조금 15%",
                (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (),
            ),
            LawOptionSpec(
                "law.space_privatization", 0, 2, "완전 민영화 및 자유 면허",
                "기업 자유 거점·발사 면허세 폐지, 본국 세수 -25%",
                (IG_SOL_CORPORATIONS,), (IG_TERRESTRIAL_BUREAUCRATS, IG_BELTER_UNIONS),
            ),
        ),
    ),
    LawGroupSpec(
        1,
        "life_support",
        "생명유지 보장법",
        (
            LawOptionSpec(
                "law.ls_market", 1, 0, "시장 원리 자율 구매",
                "생명유지 재화 시장가 반영. 부족 시 저소득층 우선 타격",
                (IG_SOL_CORPORATIONS,), (IG_BELTER_UNIONS,),
            ),
            LawOptionSpec(
                "law.ls_public_guarantee", 1, 1, "기본 공공재 보장령",
                "산소·정제수 무상 배급, 우주 급진파 -40%",
                (IG_BELTER_UNIONS,), (IG_SOL_CORPORATIONS, IG_TERRESTRIAL_BUREAUCRATS),
            ),
            LawOptionSpec(
                "law.ls_rationing", 1, 2, "계량 배급 및 쿼터제",
                "생명유지 소비 15% 감축, 생산성 -5%",
                (IG_TECHNOCRATS,), (IG_BELTER_UNIONS,),
            ),
        ),
    ),
    LawGroupSpec(
        2,
        "ai_automation",
        "AI·자동화 규제법",
        (
            LawOptionSpec(
                "law.ai_human_licensed", 2, 0, "전면 인간 면허 노동제",
                "드론 투입 상한(30%), 일자리 보존, 생산성 정체",
                (IG_BELTER_UNIONS, IG_TERRESTRIAL_BUREAUCRATS), (IG_SOL_CORPORATIONS, IG_TECHNOCRATS),
            ),
            LawOptionSpec(
                "law.ai_licensed_agents", 2, 1, "자율 에이전트 인가제",
                "반도체·드론 투입 시 요구 인력 50% 절감",
                (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (IG_BELTER_UNIONS,),
            ),
            LawOptionSpec(
                "law.ai_agi_governance", 2, 2, "AGI 통합 거버넌스",
                "연구 효율 +30%, 고자동화, 인간 소외 급진파 증가",
                (IG_TECHNOCRATS,), (IG_BELTER_UNIONS, IG_TERRESTRIAL_BUREAUCRATS),
            ),
        ),
    ),
)

LAW_OPTION_BY_ID: dict[str, LawOptionSpec] = {}
LAW_OPTION_LIST: list[LawOptionSpec] = []
for _grp in LAW_GROUPS:
    for _opt in _grp.options:
        LAW_OPTION_BY_ID[_opt.option_id] = _opt
        LAW_OPTION_LIST.append(_opt)

# Legacy AI aliases matching P0 Spec 3 names
LAW_ID_ALIASES: dict[str, str] = {
    "law.ppp_space_consortium": "law.space_ppp",
    "law.public_life_support": "law.ls_public_guarantee",
    "law.agentic_ai_charter": "law.ai_licensed_agents",
}


def resolve_law_option(law_id: str) -> LawOptionSpec | None:
    canonical = LAW_ID_ALIASES.get(law_id, law_id)
    return LAW_OPTION_BY_ID.get(canonical)


def get_enacted_law_option(state: SimState, country_idx: int, group_idx: int) -> LawOptionSpec:
    val = int(state.country_laws[country_idx, group_idx])
    grp = LAW_GROUPS[group_idx]
    for opt in grp.options:
        if opt.value == val:
            return opt
    return grp.options[0]


def compute_law_pass_chance(state: SimState, country_idx: int, law_id: str) -> float:
    """Compute estimated enactment success probability (0.10 .. 0.95) from IG clout."""
    opt = resolve_law_option(law_id)
    if opt is None:
        return 0.0
    clout = state.country_ig_clout[country_idx]
    support = float(sum(float(clout[i]) for i in opt.support_igs))
    oppose = float(sum(float(clout[i]) for i in opt.oppose_igs))
    base = 0.45 + (support - oppose) * 0.70
    if int(state.country_laws[country_idx, opt.group_idx]) == opt.value:
        return 1.0
    return float(min(0.95, max(0.10, base)))


def start_law_enactment(state: SimState, country_idx: int, law_id: str) -> bool:
    """Begin or execute M2 law enactment for a country."""
    opt = resolve_law_option(law_id)
    if opt is None or not (0 <= country_idx < state.country_id.shape[0]):
        return False
    opt_global_idx = LAW_OPTION_LIST.index(opt)
    state.country_enacting_law_id[country_idx] = np.int16(opt.group_idx)
    state.country_enacting_law_option[country_idx] = np.int16(opt_global_idx)
    state.country_law_progress[country_idx] = np.float32(max(25.0, float(state.country_law_progress[country_idx])))
    return True


def advance_laws_week(state: SimState) -> list[tuple[int, str]]:
    """Advance weekly law enactment progress; enact on 100% progress."""
    if not state.m2_politics_enabled:
        return []
    enacted: list[tuple[int, str]] = []
    n_c = state.country_id.shape[0]
    for c in range(n_c):
        opt_idx = int(state.country_enacting_law_option[c])
        if not (0 <= opt_idx < len(LAW_OPTION_LIST)):
            continue
        opt = LAW_OPTION_LIST[opt_idx]
        chance = compute_law_pass_chance(state, c, opt.option_id)
        weekly_step = 15.0 + 35.0 * chance
        state.country_law_progress[c] = np.float32(float(state.country_law_progress[c]) + weekly_step)
        if float(state.country_law_progress[c]) >= 100.0:
            state.country_laws[c, opt.group_idx] = np.int16(opt.value)
            state.country_enacting_law_id[c] = -1
            state.country_enacting_law_option[c] = -1
            state.country_law_progress[c] = np.float32(0.0)
            enacted.append((c, opt.option_id))
    return enacted
