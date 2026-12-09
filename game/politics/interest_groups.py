"""M2 4 Interest Groups (P0 Spec 2 §3.6.1) clout & approval model."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from game.core.constants import LAYER_EARTH, PROF_ENGINEER, PROF_ACADEMIC
from game.core.state import SimState


@dataclass(frozen=True, slots=True)
class InterestGroupSpec:
    """Canonical M2 Interest Group definition."""

    idx: int
    ig_id: str
    name: str
    stance: str


IG_TERRESTRIAL_BUREAUCRATS = 0
IG_SOL_CORPORATIONS = 1
IG_BELTER_UNIONS = 2
IG_TECHNOCRATS = 3

IG_SPECS: tuple[InterestGroupSpec, ...] = (
    InterestGroupSpec(
        0,
        "ig_terrestrial_bureaucrats",
        "행성 본국 관료",
        "지구 중심주의, 지상 세수 극대화, 관세 보호주의 선호",
    ),
    InterestGroupSpec(
        1,
        "ig_sol_corporations",
        "태양계 거대기업",
        "우주 자원 사유화, 발사 규제 철폐, 법인세 인하 지지",
    ),
    InterestGroupSpec(
        2,
        "ig_belter_unions",
        "궤도·소행성 노조",
        "생명유지권 보장, 위험 수당 현실화, 궤도 자치권 확대",
    ),
    InterestGroupSpec(
        3,
        "ig_technocrats",
        "테크노크라트",
        "AI 자율화 전면 허용, R&D 예산 증액, 기술 실력주의 옹호",
    ),
)

IG_INDEX_BY_ID: dict[str, int] = {ig.ig_id: ig.idx for ig in IG_SPECS}


def update_interest_groups_week(state: SimState) -> None:
    """Update normalized IG clout, approval, ruling clout, and revolution risk per country."""
    if not state.m2_politics_enabled:
        return

    n_c = state.country_id.shape[0]
    n_p = state.pop_id.shape[0]
    for c in range(n_c):
        earth_pop = 0.0
        space_pop = 0.0
        tech_pop = 0.0
        space_rad_sum = 0.0

        for p in range(n_p):
            r = int(state.pop_region_id[p])
            if int(state.region_owner_country_id[r]) != c:
                continue
            sz = float(state.pop_size[p])
            prof = int(state.pop_profession[p])
            if int(state.region_layer[r]) == LAYER_EARTH:
                earth_pop += sz
            else:
                space_pop += sz
                space_rad_sum += sz * float(state.pop_radical_ratio[p])
            if prof in (PROF_ENGINEER, PROF_ACADEMIC):
                tech_pop += sz

        total_pop = max(1.0, earth_pop + space_pop)
        w_bureau = 0.25 + 0.45 * (earth_pop / total_pop)
        w_corp = 0.25 + 0.20 * float(state.country_investment_pool[c] / max(1000.0, state.country_treasury[c] + 1000.0))
        w_belter = 0.10 + 0.65 * (space_pop / total_pop)
        w_tech = 0.15 + 0.55 * (tech_pop / total_pop)

        weights = np.array([w_bureau, w_corp, w_belter, w_tech], dtype=np.float64)
        # Blend slowly with existing clout for smooth political transitions
        prev = state.country_ig_clout[c].astype(np.float64)
        if np.sum(prev) > 0.0:
            blended = 0.90 * prev + 0.10 * (weights / np.sum(weights))
        else:
            blended = weights / np.sum(weights)
        blended /= np.sum(blended)
        state.country_ig_clout[c] = blended.astype(np.float32)

        # Approval from 3 core M2 law slots: slot 0 Space, slot 1 Life Support, slot 2 AI
        s_law = int(state.country_laws[c, 0])
        ls_law = int(state.country_laws[c, 1])
        ai_law = int(state.country_laws[c, 2])
        space_rad_ratio = space_rad_sum / max(1.0, space_pop)

        app = np.zeros(4, dtype=np.float32)
        # Bureaucrats
        app[0] = (4.0 if s_law == 0 else (-4.0 if s_law == 2 else 0.0)) + (-2.0 if ls_law == 1 else 0.0) + (-3.0 if ai_law == 2 else 1.0)
        # Sol Corps
        app[1] = (5.0 if s_law == 2 else (2.0 if s_law == 1 else -4.0)) + (3.0 if ai_law >= 1 else -2.0) + (-2.0 if ls_law == 1 else 2.0)
        # Belter Unions
        app[2] = (5.0 if ls_law == 1 else (-4.0 if ls_law == 0 else -2.0)) + (-4.0 if ai_law == 2 else 1.0) - float(space_rad_ratio * 10.0)
        # Technocrats
        app[3] = (5.0 if ai_law == 2 else (3.0 if ai_law == 1 else -3.0)) + (2.0 if ls_law == 2 else 0.0) + 1.0
        state.country_ig_approval[c] = np.clip(app, -10.0, 10.0)

        # Ruling coalition is top-2 clout IGs
        top2 = np.sort(blended)[-2:]
        state.country_ruling_ig_clout[c] = np.float32(np.sum(top2))
        unhappy_clout = float(np.sum(blended[app < -2.0]))
        state.country_revolution_risk[c] = np.float32(min(1.0, max(0.0, unhappy_clout * 0.6 + space_rad_ratio * 0.5)))
