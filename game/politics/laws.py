"""M2 3 Core Law Groups x 3 Options (P0 Spec 2 §3.6.2) enactment and effects."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.constants import (
    LAW_SLOT_TRADE,
    TRADE_LAW_FREE_TRADE,
    TRADE_LAW_ISOLATIONISM,
    TRADE_LAW_MERCANTILISM,
    TRADE_LAW_PROTECTIONISM,
)
from game.core.state import SimState
from game.politics.law_gate import start_block
from game.politics.interest_groups import (
    IG_BELTER_UNIONS,
    IG_EARTH_WELFARE,
    IG_ECOLOGISTS,
    IG_SOL_CORPORATIONS,
    IG_SPACE_FORCES,
    IG_TECHNOCRATS,
    IG_TERRESTRIAL_BUREAUCRATS,
)


# The texts say what the game really does today (ETS-M5C-POLICY-UI-TRUTH-R1); a contract of the design that has no rule
# yet is named "미구현", without a number. The life-support texts (D04) are corrected in their own change (PR #40).
_FUND = "경제 체제법이 허용하면 건설 보증금의 최대 절반을 투자 기금으로 냄"
_MONOPOLY = "발사비 -30%, 건설에 투자 기금을 쓸 수 없음, 우리 발사장을 빌리는 나라의 최저 조차료 1.5배"
_PPP = f"발사비 -15%, {_FUND}"
_MARKET = f"발사비 할인 없음, {_FUND}. 기업의 거점 소유와 면허 제도는 미구현"
_MOOD = "이해집단 승인도와 혁명 위험만 변함"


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


# D04: only what the game really does (game.economy.life_support_account). The options' payment and rationing contracts
# (design v4.4 D04, UD-01) are not built, so the texts must not promise them.
_LS_SAME = "산소·정제수 배분과 지급은 세 선택이 같음"

LAW_GROUPS: tuple[LawGroupSpec, ...] = (
    LawGroupSpec(
        0,
        "space_development",
        "우주 개발 주체법",
        (
            LawOptionSpec(
                "law.space_state_monopoly", 0, 0, "국가 주도 독점 체제",
                _MONOPOLY,
                (IG_TERRESTRIAL_BUREAUCRATS,), (IG_SOL_CORPORATIONS,),
            ),
            LawOptionSpec(
                "law.space_ppp", 0, 1, "민·관 공조 인센티브제",
                _PPP,
                (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (),
            ),
            LawOptionSpec(
                "law.space_privatization", 0, 2, "완전 민영화 및 자유 면허",
                _MARKET,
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
                f"거점 착취도 +25(독립 의지 상승), 이해집단 승인도 변화. {_LS_SAME}",
                (IG_SOL_CORPORATIONS,), (IG_BELTER_UNIONS,),
            ),
            LawOptionSpec(
                "law.ls_public_guarantee", 1, 1, "기본 공공재 보장령",
                f"이해집단 승인도 변화. 국가 예산 대납은 미구현. {_LS_SAME}",
                (IG_BELTER_UNIONS,), (IG_SOL_CORPORATIONS, IG_TERRESTRIAL_BUREAUCRATS),
            ),
            LawOptionSpec(
                "law.ls_rationing", 1, 2, "계량 배급 및 쿼터제",
                f"이해집단 승인도 변화. 할당 규칙은 미구현. {_LS_SAME}",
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
                f"{_MOOD}. 자동화 제한은 미구현",
                (IG_BELTER_UNIONS, IG_TERRESTRIAL_BUREAUCRATS), (IG_SOL_CORPORATIONS, IG_TECHNOCRATS),
            ),
            LawOptionSpec(
                "law.ai_licensed_agents", 2, 1, "자율 에이전트 인가제",
                f"{_MOOD}. 자동화 인가제는 미구현",
                (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (IG_BELTER_UNIONS,),
            ),
            LawOptionSpec(
                "law.ai_agi_governance", 2, 2, "AGI 통합 거버넌스",
                "연구 효율 +30%. 자동화 확대와 고용 변화는 미구현",
                (IG_TECHNOCRATS,), (IG_BELTER_UNIONS, IG_TERRESTRIAL_BUREAUCRATS),
            ),
        ),
    ),
)

TRADE_LAW_GROUP = LawGroupSpec(
    LAW_SLOT_TRADE,
    "trade_law",
    "우주·국제 교역법",
    (
        LawOptionSpec(
            "law.trade_isolationism", LAW_SLOT_TRADE, TRADE_LAW_ISOLATIONISM, "고립주의 (교역 중단)",
            "모든 수출입 교역로 중단",
            (IG_TERRESTRIAL_BUREAUCRATS,), (IG_SOL_CORPORATIONS,),
        ),
        LawOptionSpec(
            "law.trade_mercantilism", LAW_SLOT_TRADE, TRADE_LAW_MERCANTILISM, "중상주의 (수출 5% · 수입 15%)",
            "수출 관세 5%와 수입 관세 15%를 국고로 걷음",
            (IG_TERRESTRIAL_BUREAUCRATS, IG_SPACE_FORCES), (IG_SOL_CORPORATIONS,),
        ),
        LawOptionSpec(
            "law.trade_protectionism", LAW_SLOT_TRADE, TRADE_LAW_PROTECTIONISM, "보호무역 (수출 5% · 수입 25%)",
            "수출 관세 5%와 수입 관세 25%를 국고로 걷음",
            (IG_EARTH_WELFARE, IG_BELTER_UNIONS), (IG_SOL_CORPORATIONS,),
        ),
        LawOptionSpec(
            "law.trade_free_trade", LAW_SLOT_TRADE, TRADE_LAW_FREE_TRADE, "자유무역 (관세 0%)",
            "수출입 관세 없음",
            (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (IG_EARTH_WELFARE,),
        ),
    ),
)

M3_LAW_GROUPS: tuple[LawGroupSpec, ...] = (
    LawGroupSpec(
        0,
        "space_development",
        "1. 우주 개발 주체법",
        (
            LawOptionSpec(
                "law.space_state_monopoly", 0, 0, "국가 독점 우주국",
                _MONOPOLY,
                (IG_TERRESTRIAL_BUREAUCRATS, IG_SPACE_FORCES), (IG_SOL_CORPORATIONS,),
            ),
            LawOptionSpec(
                "law.space_ppp", 0, 1, "민관 합작 컨소시엄",
                _PPP,
                (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (),
            ),
            LawOptionSpec(
                "law.space_privatization", 0, 2, "자유 상업 우주 시장",
                _MARKET,
                (IG_SOL_CORPORATIONS,), (IG_TERRESTRIAL_BUREAUCRATS, IG_BELTER_UNIONS),
            ),
            LawOptionSpec(
                "law.space_charter_monopoly", 0, 3, "초국가 기업 특허령",
                "지금은 자유 상업 우주 시장과 효과가 같음. 기업 특허 규칙은 미구현",
                (IG_SOL_CORPORATIONS,), (IG_EARTH_WELFARE, IG_BELTER_UNIONS),
            ),
        ),
    ),
    LawGroupSpec(
        4,
        "colony_governance",
        "2. 우주 식민지 통치법",
        (
            LawOptionSpec(
                "law.col_direct_exploitation", 4, 0, "본국 직할 착취령",
                "거점 자치도 10(독립 의지가 가장 높음). 본국 세수 변화는 미구현",
                (IG_TERRESTRIAL_BUREAUCRATS, IG_SPACE_FORCES), (IG_BELTER_UNIONS,),
            ),
            LawOptionSpec(
                "law.col_governor", 4, 1, "총독부 통치",
                "거점 자치도 35",
                (IG_TERRESTRIAL_BUREAUCRATS,), (),
            ),
            LawOptionSpec(
                "law.col_autonomy", 4, 2, "식민지 자치제 (관세 자율)",
                "거점 자치도 70(독립 의지 낮아짐). 관세 자율은 미구현",
                (IG_BELTER_UNIONS, IG_SOL_CORPORATIONS), (IG_TERRESTRIAL_BUREAUCRATS,),
            ),
            LawOptionSpec(
                "law.col_federation", 4, 3, "행성 연방 (평등 참정권)",
                "거점 자치도 90(독립 의지가 가장 낮음, 위기가 사라지는 것은 아님). 평등 참정권은 미구현",
                (IG_BELTER_UNIONS, IG_TECHNOCRATS), (IG_TERRESTRIAL_BUREAUCRATS, IG_SPACE_FORCES),
            ),
        ),
    ),
    LAW_GROUPS[1],  # slot 1: 생명유지 보장법
    LawGroupSpec(
        2,
        "ai_automation",
        "4. AI·자동화 규제법",
        (
            LawOptionSpec(
                "law.ai_human_licensed", 2, 0, "인간 노동 보호 (자동화 금지)",
                f"{_MOOD}. 자동화 금지는 미구현",
                (IG_BELTER_UNIONS, IG_EARTH_WELFARE), (IG_SOL_CORPORATIONS, IG_TECHNOCRATS),
            ),
            LawOptionSpec(
                "law.ai_licensed_agents", 2, 1, "제한적 자동화 (인가제)",
                f"{_MOOD}. 자동화 인가제는 미구현",
                (IG_SOL_CORPORATIONS, IG_TECHNOCRATS), (IG_BELTER_UNIONS,),
            ),
            LawOptionSpec(
                "law.ai_agi_governance", 2, 2, "무제한 완전 자동화",
                "연구 효율 +30%. 자동화 확대와 고용 변화는 미구현",
                (IG_TECHNOCRATS, IG_SOL_CORPORATIONS), (IG_BELTER_UNIONS, IG_EARTH_WELFARE),
            ),
            LawOptionSpec(
                "law.ai_ubi_dividend", 2, 3, "자동화 배당 · 보편 기본소득(UBI)",
                f"{_MOOD}. 기본소득 지급은 미구현",
                (IG_EARTH_WELFARE, IG_TECHNOCRATS), (IG_SOL_CORPORATIONS,),
            ),
        ),
    ),
    LawGroupSpec(
        5,
        "planetary_environment",
        "5. 행성 환경·테라포밍법",
        (
            LawOptionSpec(
                "law.env_unrestricted", 5, 0, "무제한 개발 (채굴 우선)",
                f"{_MOOD}. 개발·오염 규칙은 미구현",
                (IG_SOL_CORPORATIONS,), (IG_ECOLOGISTS,),
            ),
            LawOptionSpec(
                "law.env_terraforming", 5, 1, "가속 테라포밍",
                f"{_MOOD}. 행성 개조 사업은 미구현",
                (IG_TECHNOCRATS, IG_BELTER_UNIONS), (IG_ECOLOGISTS,),
            ),
            LawOptionSpec(
                "law.env_conservation", 5, 2, "행성 생태 보존",
                f"{_MOOD}(생태주의자 지지). 환경 보존 규칙은 미구현",
                (IG_ECOLOGISTS,), (IG_SOL_CORPORATIONS,),
            ),
        ),
    ),
    TRADE_LAW_GROUP,
)

LAW_OPTION_BY_ID: dict[str, LawOptionSpec] = {}
LAW_OPTION_LIST: list[LawOptionSpec] = []
for _grp in (*LAW_GROUPS, *M3_LAW_GROUPS, TRADE_LAW_GROUP):
    for _opt in _grp.options:
        if _opt.option_id not in LAW_OPTION_BY_ID:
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
    pool = M3_LAW_GROUPS if state.m3_politics_enabled else (*LAW_GROUPS, TRADE_LAW_GROUP)
    for grp in pool:
        if grp.group_idx == group_idx:
            for opt in grp.options:
                if opt.value == val:
                    return opt
            return grp.options[0]
    return LAW_GROUPS[0].options[0]


def law_weekly_step(chance: float) -> float:
    """Percent points an enactment advances a week. A law started never fails: ``chance`` sets its speed only."""
    return 15.0 + 35.0 * chance


def compute_law_pass_chance(state: SimState, country_idx: int, law_id: str) -> float:
    """Weight (0.10 .. 0.95) of the supporting and opposing IGs' clout; see ``law_weekly_step`` for what it does."""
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


def end_law_enactment(state: SimState, country_idx: int) -> None:
    """End the country's enactment: nothing is being enacted and the progress counter is back at 0 (the reset that
    follows every enactment; no cost is charged or refunded, and no progress is carried to another law)."""
    state.country_enacting_law_id[country_idx] = -1
    state.country_enacting_law_option[country_idx] = -1
    state.country_law_progress[country_idx] = np.float32(0.0)


def advance_laws_week(state: SimState) -> list[tuple[int, str]]:
    """Advance weekly law enactment progress; enact on 100% progress."""
    if not (state.m2_politics_enabled or state.m3_politics_enabled):
        return []
    enacted: list[tuple[int, str]] = []
    n_c = state.country_id.shape[0]
    for c in range(n_c):
        opt_idx = int(state.country_enacting_law_option[c])
        if not (0 <= opt_idx < len(LAW_OPTION_LIST)):
            continue
        opt = LAW_OPTION_LIST[opt_idx]
        if start_block(state, c, opt.option_id) is not None:
            # ETS-M5C-APPROVED-ERA-COMMAND-GATE: never enact a law this world could not start (only a state edited
            # outside the commands gets here: the command refuses it and loading a save stops it first); no slot is
            # written, the enactment just ends as it does after enacting
            end_law_enactment(state, c)
            continue
        chance = compute_law_pass_chance(state, c, opt.option_id)
        weekly_step = law_weekly_step(chance)
        state.country_law_progress[c] = np.float32(float(state.country_law_progress[c]) + weekly_step)
        if float(state.country_law_progress[c]) >= 100.0:
            state.country_laws[c, opt.group_idx] = np.int16(opt.value)
            _mirror_legacy_composite(state, c, opt.option_id)
            end_law_enactment(state, c)
            enacted.append((c, opt.option_id))
    return enacted


def _mirror_legacy_composite(state: SimState, country_idx: int, law_id: str) -> None:
    """Enacting a legacy composite (UBI, terraforming) also sets the v4.2 categories it splits into."""
    from game.politics.registry import registry

    if state.country_laws.shape[1] <= LAW_SLOT_TRADE:
        return
    for comp in registry().composites:
        if comp.id == law_id:
            for opt in comp.maps_to:
                if opt.slot != comp.slot:
                    state.country_laws[country_idx, opt.slot] = np.int16(opt.value)
