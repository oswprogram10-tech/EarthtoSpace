"""M2 4 Interest Groups (P0 Spec 2 §3.6.1) clout & approval model."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit

from game.core.constants import (
    LAW_SLOT_AI,
    LAW_SLOT_COLONY,
    LAW_SLOT_ENV,
    LAW_SLOT_LIFE_SUPPORT,
    LAW_SLOT_SPACE,
    LAYER_EARTH,
    PROF_ACADEMIC,
    PROF_ENGINEER,
)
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
IG_ECOLOGISTS = 4
IG_EARTH_WELFARE = 5
IG_SPACE_FORCES = 6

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

M3_IG_SPECS: tuple[InterestGroupSpec, ...] = (
    *IG_SPECS,
    InterestGroupSpec(
        4,
        "ig_ecologists",
        "생태·보존주의자",
        "행성 생태 보존·폐쇄형 친환경 생태계 찬성 / 무제한 채굴 반대",
    ),
    InterestGroupSpec(
        5,
        "ig_earth_welfare",
        "지구 복지·내치파",
        "지구 복지·보편 기본소득(UBI) 찬성 / 초기 우주 적자·독점 반대",
    ),
    InterestGroupSpec(
        6,
        "ig_space_forces",
        "우주군·안보 파벌",
        "궤도 방위망·전략 자원 군사 통제·발사장 확보 찬성",
    ),
)

IG_INDEX_BY_ID: dict[str, int] = {ig.ig_id: ig.idx for ig in M3_IG_SPECS}


@njit(cache=True, nogil=True)
def _country_pop_sums(
    n_c: int,
    n_p: int,
    pop_region_id: np.ndarray,
    pop_size: np.ndarray,
    pop_profession: np.ndarray,
    pop_radical_ratio: np.ndarray,
    region_owner_country_id: np.ndarray,
    region_layer: np.ndarray,
) -> np.ndarray:
    """[country, (earth_pop, space_pop, tech_pop, space_radical_sum)] in ascending pop order per country."""
    out = np.zeros((n_c, 4), dtype=np.float64)
    for p in range(n_p):
        r = int(pop_region_id[p])
        c = int(region_owner_country_id[r])
        if c < 0 or c >= n_c:
            continue
        sz = float(pop_size[p])
        prof = int(pop_profession[p])
        if int(region_layer[r]) == LAYER_EARTH:
            out[c, 0] += sz
        else:
            out[c, 1] += sz
            out[c, 3] += sz * float(pop_radical_ratio[p])
        if prof == PROF_ENGINEER or prof == PROF_ACADEMIC:
            out[c, 2] += sz
    return out


def update_interest_groups_week(state: SimState) -> None:
    """Update normalized IG clout, approval, ruling clout, and revolution risk per country."""
    if not (state.m2_politics_enabled or state.m3_politics_enabled):
        return

    n_c = state.country_id.shape[0]
    n_p = state.pop_id.shape[0]
    # M4-0: one pass over pops for every country (was countries x pops); per country the pops are still
    # added in ascending index order, so the sums are bit-identical.
    pop_sums = _country_pop_sums(
        int(n_c), int(n_p), state.pop_region_id, state.pop_size, state.pop_profession, state.pop_radical_ratio,
        state.region_owner_country_id, state.region_layer,
    )
    for c in range(n_c):
        earth_pop = float(pop_sums[c, 0])
        space_pop = float(pop_sums[c, 1])
        tech_pop = float(pop_sums[c, 2])
        space_rad_sum = float(pop_sums[c, 3])

        total_pop = max(1.0, earth_pop + space_pop)
        w_bureau = 0.25 + 0.45 * (earth_pop / total_pop)
        w_corp = 0.25 + 0.20 * float(state.country_investment_pool[c] / max(1000.0, state.country_treasury[c] + 1000.0))
        w_belter = 0.10 + 0.65 * (space_pop / total_pop)
        w_tech = 0.15 + 0.55 * (tech_pop / total_pop)

        s_law = int(state.country_laws[c, LAW_SLOT_SPACE])
        ls_law = int(state.country_laws[c, LAW_SLOT_LIFE_SUPPORT])
        ai_law = int(state.country_laws[c, LAW_SLOT_AI])
        space_rad_ratio = space_rad_sum / max(1.0, space_pop)

        if state.m3_politics_enabled:
            w_eco = 0.10 + 0.15 * float(tech_pop / total_pop)
            w_welfare = 0.18 + 0.30 * (earth_pop / total_pop)
            w_forces = 0.10 + 0.04 * float(state.country_missions_launched[c])
            weights = np.array([w_bureau, w_corp, w_belter, w_tech, w_eco, w_welfare, w_forces], dtype=np.float64)
            prev = state.country_ig_clout[c, :7].astype(np.float64)
            blended = (0.90 * prev + 0.10 * (weights / np.sum(weights))) if np.sum(prev) > 0.0 else (weights / np.sum(weights))
            blended /= np.sum(blended)
            state.country_ig_clout[c, :7] = blended.astype(np.float32)

            col_law = int(state.country_laws[c, LAW_SLOT_COLONY])
            env_law = int(state.country_laws[c, LAW_SLOT_ENV])
            app = np.zeros(7, dtype=np.float32)
            app[0] = (4.0 if s_law == 0 else (-4.0 if s_law >= 2 else 0.0)) + (3.0 if col_law == 0 else (-3.0 if col_law >= 2 else 0.0))
            app[1] = (5.0 if s_law >= 2 else (2.0 if s_law == 1 else -4.0)) + (3.0 if ai_law >= 1 else -2.0) + (-2.0 if ls_law == 1 else 2.0)
            app[2] = (5.0 if ls_law == 1 else (-4.0 if ls_law == 0 else -2.0)) + (3.0 if col_law >= 2 else -2.0) + (-4.0 if ai_law == 2 else 1.0) - float(space_rad_ratio * 10.0)
            app[3] = (5.0 if ai_law >= 2 else (3.0 if ai_law == 1 else -3.0)) + (2.0 if env_law == 1 else 0.0) + 1.0
            app[4] = (6.0 if env_law == 2 else (-4.0 if env_law == 0 else -1.0)) + (1.0 if ls_law == 1 else 0.0)
            app[5] = (5.0 if ai_law == 3 else (-3.0 if ai_law == 2 else 0.0)) + (2.0 if ls_law == 1 else -2.0)
            app[6] = (4.0 if s_law == 0 else 1.0) + (3.0 if col_law <= 1 else -2.0) + min(3.0, float(state.country_missions_launched[c]) * 0.5)
            state.country_ig_approval[c, :7] = np.clip(app, -10.0, 10.0)

            top2 = np.sort(blended)[-2:]
            state.country_ruling_ig_clout[c] = np.float32(np.sum(top2))
            unhappy_clout = float(np.sum(blended[app < -2.0]))
            state.country_revolution_risk[c] = np.float32(min(1.0, max(0.0, unhappy_clout * 0.6 + space_rad_ratio * 0.5)))
        else:
            weights = np.array([w_bureau, w_corp, w_belter, w_tech], dtype=np.float64)
            prev = state.country_ig_clout[c, :4].astype(np.float64)
            if np.sum(prev) > 0.0:
                blended = 0.90 * prev + 0.10 * (weights / np.sum(weights))
            else:
                blended = weights / np.sum(weights)
            blended /= np.sum(blended)
            state.country_ig_clout[c, :4] = blended.astype(np.float32)
            state.country_ig_clout[c, 4:] = 0.0

            app = np.zeros(4, dtype=np.float32)
            app[0] = (4.0 if s_law == 0 else (-4.0 if s_law == 2 else 0.0)) + (-2.0 if ls_law == 1 else 0.0) + (-3.0 if ai_law == 2 else 1.0)
            app[1] = (5.0 if s_law == 2 else (2.0 if s_law == 1 else -4.0)) + (3.0 if ai_law >= 1 else -2.0) + (-2.0 if ls_law == 1 else 2.0)
            app[2] = (5.0 if ls_law == 1 else (-4.0 if ls_law == 0 else -2.0)) + (-4.0 if ai_law == 2 else 1.0) - float(space_rad_ratio * 10.0)
            app[3] = (5.0 if ai_law == 2 else (3.0 if ai_law == 1 else -3.0)) + (2.0 if ls_law == 2 else 0.0) + 1.0
            state.country_ig_approval[c, :4] = np.clip(app, -10.0, 10.0)

            top2 = np.sort(blended)[-2:]
            state.country_ruling_ig_clout[c] = np.float32(np.sum(top2))
            unhappy_clout = float(np.sum(blended[app < -2.0]))
            state.country_revolution_risk[c] = np.float32(min(1.0, max(0.0, unhappy_clout * 0.6 + space_rad_ratio * 0.5)))
