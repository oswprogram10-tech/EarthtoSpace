"""Stage 8: 13-profession qualification caps and wage-ordered hiring (P0 Spec 1 §5.3)."""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import (
    PROFESSION_COUNT,
    PROF_QUAL_MULT,
    PROF_UNEMPLOYED,
)
from game.core.state import SimState


@njit(fastmath=False, nogil=True, cache=True)
def compute_weekly_qual_cap(
    eligible_pop: float,
    literacy: float,
    edu_inst_lvl: int,
    uni_levels: int,
    prof_id: int,
    prof_qual_mult: np.ndarray,
) -> float:
    """Exact P0 Spec 1 §5.3 weekly qualification transition cap."""
    uni_term = min(1.0, float(uni_levels) / 10.0)
    rate = 0.002 + 0.008 * literacy + 0.003 * float(edu_inst_lvl) + 0.005 * uni_term
    return eligible_pop * rate * prof_qual_mult[prof_id]


@njit(fastmath=False, nogil=True, cache=True)
def stage8_qualifications_and_hiring_kernel(
    n_regions: int,
    n_buildings: int,
    n_pops: int,
    region_edu_inst_lvl: np.ndarray,
    region_uni_levels: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_tier: np.ndarray,
    bldg_wage_rate: np.ndarray,
    bldg_job_slots: np.ndarray,
    bldg_employed_by_prof: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_level: np.ndarray,
    bldg_throttle: np.ndarray,
    pop_region_id: np.ndarray,
    pop_profession: np.ndarray,
    pop_size: np.ndarray,
    pop_literacy: np.ndarray,
    prof_qual_mult: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id barrier for qualification transitions & descending-wage hiring."""
    # Sort building indices per region by descending wage_rate (tie-break ascending b_idx)
    order = np.arange(n_buildings, dtype=np.int32)
    for i in range(n_buildings):
        for j in range(i + 1, n_buildings):
            bi = order[i]
            bj = order[j]
            if bldg_wage_rate[bj] > bldg_wage_rate[bi]:
                order[i] = bj
                order[j] = bi

    for r in range(n_regions):
        edu_lvl = region_edu_inst_lvl[r]
        uni_lvl = region_uni_levels[r]

        # Find total unemployed & average literacy in region r
        unemp_pop = 0
        unemp_idx = -1
        lit_sum = 0.0
        pop_total = 0
        for p in range(n_pops):
            if pop_region_id[p] == r and pop_size[p] > 0:
                pop_total += pop_size[p]
                lit_sum += float(pop_size[p]) * float(pop_literacy[p])
                if pop_profession[p] == PROF_UNEMPLOYED and unemp_idx == -1:
                    unemp_idx = p
                    unemp_pop += pop_size[p]
                elif pop_profession[p] == PROF_UNEMPLOYED:
                    unemp_pop += pop_size[p]

        if pop_total <= 0:
            for idx_b in range(n_buildings):
                b = order[idx_b]
                if bldg_region_id[b] == r:
                    for prof in range(1, PROFESSION_COUNT):
                        bldg_employed_by_prof[b, prof] = 0
                    bldg_employment_ratio[b] = np.float32(0.0)
            continue

        # Prune excess employment if headcount exceeds regional population (prune Tier 3 industry before Tier 0..2 LS)
        reg_employed = 0
        tier3_employed = 0
        for idx_b in range(n_buildings):
            b = order[idx_b]
            if bldg_region_id[b] != r or bldg_level[b] <= 0:
                continue
            b_emp = 0
            for prof in range(1, PROFESSION_COUNT):
                b_emp += bldg_employed_by_prof[b, prof]
            reg_employed += b_emp
            if bldg_tier[b] > 2:
                tier3_employed += b_emp

        if reg_employed > pop_total and reg_employed > 0:
            excess = reg_employed - pop_total
            # Pass 1: scale down Tier 3 (INDUSTRY) workforce first so survival Tier 0..2 stay intact
            if tier3_employed > 0:
                t3_keep = max(0, tier3_employed - excess)
                t3_scale = float(t3_keep) / float(tier3_employed)
                new_t3_tot = 0
                for idx_b in range(n_buildings):
                    b = order[idx_b]
                    if bldg_region_id[b] != r or bldg_level[b] <= 0 or bldg_tier[b] <= 2:
                        continue
                    tot_s = 0
                    tot_e = 0
                    for prof in range(1, PROFESSION_COUNT):
                        tot_s += bldg_job_slots[b, prof]
                        cur_e = bldg_employed_by_prof[b, prof]
                        if cur_e > 0:
                            new_e = int(float(cur_e) * t3_scale)
                            bldg_employed_by_prof[b, prof] = new_e
                            tot_e += new_e
                    new_t3_tot += tot_e
                    if tot_s > 0:
                        bldg_employment_ratio[b] = np.float32(min(1.0, float(tot_e) / float(tot_s)))
                reg_employed = (reg_employed - tier3_employed) + new_t3_tot

            # Pass 2: only if survival Tier 0..2 alone still exceeds pop_total, scale Tier 0..2 proportionally
            if reg_employed > pop_total and reg_employed > 0:
                ls_scale = float(pop_total) / float(reg_employed)
                for idx_b in range(n_buildings):
                    b = order[idx_b]
                    if bldg_region_id[b] != r or bldg_level[b] <= 0:
                        continue
                    tot_s = 0
                    tot_e = 0
                    for prof in range(1, PROFESSION_COUNT):
                        tot_s += bldg_job_slots[b, prof]
                        cur_e = bldg_employed_by_prof[b, prof]
                        if cur_e > 0:
                            new_e = int(float(cur_e) * ls_scale)
                            bldg_employed_by_prof[b, prof] = new_e
                            tot_e += new_e
                    if tot_s > 0:
                        bldg_employment_ratio[b] = np.float32(min(1.0, float(tot_e) / float(tot_s)))

        if unemp_pop <= 0:
            continue
        avg_lit = lit_sum / float(pop_total)

        # Weekly qualification pool per target profession
        qual_pool = np.zeros(PROFESSION_COUNT, dtype=np.int32)
        for prof in range(1, PROFESSION_COUNT):
            cap = compute_weekly_qual_cap(float(unemp_pop), avg_lit, edu_lvl, uni_lvl, prof, prof_qual_mult)
            qual_pool[prof] = int(cap)

        # Hire into buildings in descending wage order
        for idx in range(n_buildings):
            b = order[idx]
            if bldg_region_id[b] != r or bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0 or float(bldg_throttle[b]) <= 1e-6:
                continue
            if unemp_pop <= 0:
                break

            total_slots = 0
            total_emp = 0
            for prof in range(1, PROFESSION_COUNT):
                slots = bldg_job_slots[b, prof]
                emp = bldg_employed_by_prof[b, prof]
                vacancy = slots - emp
                if vacancy > 0 and unemp_pop > 0:
                    # Basic labor/farmer/miner hire directly; skilled professions capped by qual_pool
                    avail = qual_pool[prof] if prof in (4, 5, 6, 7, 8, 9, 11) else unemp_pop
                    hire = min(vacancy, min(avail, unemp_pop))
                    if hire > 0:
                        bldg_employed_by_prof[b, prof] += hire
                        unemp_pop -= hire
                        if prof in (4, 5, 6, 7, 8, 9, 11):
                            qual_pool[prof] -= hire
                        if unemp_idx >= 0:
                            take_from_unemp = min(pop_size[unemp_idx], hire)
                            pop_size[unemp_idx] -= take_from_unemp
                            # Add hired workers to matching profession pop in region r if exists
                            for p2 in range(n_pops):
                                if pop_region_id[p2] == r and pop_profession[p2] == prof:
                                    pop_size[p2] += take_from_unemp
                                    break
                total_slots += slots
                total_emp += bldg_employed_by_prof[b, prof]

            if total_slots > 0:
                bldg_employment_ratio[b] = np.float32(min(1.0, float(total_emp) / float(total_slots)))


def stage8_qualifications_and_hiring(state: SimState) -> None:
    """Execute qualification transitions and descending-wage hiring."""
    stage8_qualifications_and_hiring_kernel(
        state.region_id.shape[0],
        state.bldg_id.shape[0],
        state.pop_id.shape[0],
        state.region_edu_inst_lvl,
        state.region_uni_levels,
        state.bldg_region_id,
        state.bldg_tier,
        state.bldg_wage_rate,
        state.bldg_job_slots,
        state.bldg_employed_by_prof,
        state.bldg_employment_ratio,
        state.bldg_is_bankrupt,
        state.bldg_level,
        state.bldg_throttle,
        state.pop_region_id,
        state.pop_profession,
        state.pop_size,
        state.pop_literacy,
        PROF_QUAL_MULT,
    )
