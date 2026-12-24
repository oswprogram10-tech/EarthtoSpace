"""The hiring kernel as main 7f7f2ba had it, frozen for tests/test_m5b_eligible_sites.py only (the game never imports it).

It hands the people the proportional share left over to the first building in index order; the game now gives them to the
building with the largest open share of its jobs (docs/bennu_long_staffing_r1_report.md). With this one kernel put back, the
newest code must still write the old pinned saves byte for byte: that proves the hiring rule is the only thing that moved them."""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import PROFESSION_COUNT, PROF_UNEMPLOYED  # noqa: F401
from game.population.qualifications import compute_weekly_qual_cap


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
    reg_wage_ptr: np.ndarray,
    reg_wage_idx: np.ndarray,
    reg_bldg_ptr: np.ndarray,
    reg_bldg_idx: np.ndarray,
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
    pop_v2: int,
    hire_tgt: np.ndarray,
    pop_cash: np.ndarray,
    pop_wealth: np.ndarray,
    pop_sol: np.ndarray,
    pop_radical_ratio: np.ndarray,
    pop_loyalist_ratio: np.ndarray,
    mv_src: np.ndarray,
    mv_dst: np.ndarray,
    mv_n: np.ndarray,
    mv_cash: np.ndarray,
    mv_count: np.ndarray,
) -> None:
    """Strictly serial RegionNode.id barrier for qualification transitions & descending-wage hiring.

    reg_wage_*: buildings of each region by descending wage_rate, ties by ascending building index
    (built by wage_order_by_region). reg_bldg_* / reg_pop_*: members of each region in index order.

    Every hire is written to mv_* (source unemployed cohort, destination cohort, people, cash moved) for the
    B2 movement ledger. Pop model 1 moves people into the profession's first cohort and leaves their cash
    behind (legacy). Pop model 2 (pop_v2=1) moves each source cohort only into hire_tgt[source, profession]
    (same culture, religion and generation; -1 = none, the hire waits) and carries cash with the people.
    """

    for r in range(n_regions):
        edu_lvl = region_edu_inst_lvl[r]
        uni_lvl = region_uni_levels[r]

        # Find total unemployed & average literacy in region r
        unemp_pop = 0
        unemp_idx = -1
        lit_sum = 0.0
        pop_total = 0
        for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
            p = reg_pop_idx[_ix]
            if pop_region_id[p] == r and pop_size[p] > 0:
                pop_total += pop_size[p]
                lit_sum += float(pop_size[p]) * float(pop_literacy[p])
                if pop_profession[p] == PROF_UNEMPLOYED and unemp_idx == -1:
                    unemp_idx = p
                    unemp_pop += pop_size[p]
                elif pop_profession[p] == PROF_UNEMPLOYED:
                    unemp_pop += pop_size[p]

        if pop_total <= 0:
            for idx_b in range(reg_wage_ptr[r], reg_wage_ptr[r + 1]):
                b = reg_wage_idx[idx_b]
                if bldg_region_id[b] == r:
                    for prof in range(1, PROFESSION_COUNT):
                        bldg_employed_by_prof[b, prof] = 0
                    bldg_employment_ratio[b] = np.float32(0.0)
            continue

        # Prune excess employment if headcount exceeds regional population (prune Tier 3 industry before Tier 0..2 LS)
        reg_employed = 0
        tier3_employed = 0
        for idx_b in range(reg_wage_ptr[r], reg_wage_ptr[r + 1]):
            b = reg_wage_idx[idx_b]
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
                for idx_b in range(reg_wage_ptr[r], reg_wage_ptr[r + 1]):
                    b = reg_wage_idx[idx_b]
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
                for idx_b in range(reg_wage_ptr[r], reg_wage_ptr[r + 1]):
                    b = reg_wage_idx[idx_b]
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

        # Idle workers (a profession's pops beyond the jobs it holds here, e.g. from population growth) fill
        # vacancies of that profession, split in proportion to each building's vacancy so a region short of
        # workers keeps its even staffing. Weekly hiring otherwise only drew on unemployed pops (almost always
        # 0), so a growing colony never staffed more jobs and outgrew its life support (Bennu, ~1,000 pops on
        # 16% staffing, lost 40% to oxygen shortfalls near week 960). Never above the region's headcount.
        room = pop_total
        have_p = np.zeros(PROFESSION_COUNT, dtype=np.int64)
        held_p = np.zeros(PROFESSION_COUNT, dtype=np.int64)
        vac_p = np.zeros(PROFESSION_COUNT, dtype=np.int64)
        for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):  # M4-0 CSR: same members, same order
            p = reg_pop_idx[_ix]
            if pop_region_id[p] == r and pop_size[p] > 0:
                pf = pop_profession[p]
                if 0 < pf < PROFESSION_COUNT:
                    have_p[pf] += pop_size[p]
        for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
            b = reg_bldg_idx[_ix]
            if bldg_region_id[b] != r or bldg_level[b] <= 0:
                continue
            open_b = bldg_is_bankrupt[b] == 0 and float(bldg_throttle[b]) > 1e-6
            for q in range(1, PROFESSION_COUNT):
                e_q = bldg_employed_by_prof[b, q]
                held_p[q] += e_q
                room -= e_q
                if open_b and bldg_job_slots[b, q] > e_q:
                    vac_p[q] += bldg_job_slots[b, q] - e_q
        any_hire = False
        for prof in range(1, PROFESSION_COUNT):
            if room <= 0:
                break
            idle = have_p[prof] - held_p[prof]
            tot_vac = vac_p[prof]
            if idle <= 0 or tot_vac <= 0:
                continue
            take = min(min(idle, tot_vac), room)
            room -= take
            left = take
            for pass_i in range(2):
                for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                    b = reg_bldg_idx[_ix]
                    if left <= 0:
                        break
                    if bldg_region_id[b] != r or bldg_level[b] <= 0 or bldg_is_bankrupt[b] != 0 or float(bldg_throttle[b]) <= 1e-6:
                        continue
                    v = bldg_job_slots[b, prof] - bldg_employed_by_prof[b, prof]
                    if v <= 0:
                        continue
                    if pass_i == 0:
                        h = (take * v) // tot_vac
                    else:
                        h = 1
                    h = min(h, min(v, left))
                    if h > 0:
                        bldg_employed_by_prof[b, prof] += h
                        left -= h
                        any_hire = True
            room += left
        if any_hire:
            for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                b = reg_bldg_idx[_ix]
                if bldg_region_id[b] != r or bldg_level[b] <= 0:
                    continue
                ts = 0
                te = 0
                for q in range(1, PROFESSION_COUNT):
                    ts += bldg_job_slots[b, q]
                    te += bldg_employed_by_prof[b, q]
                if ts > 0:
                    bldg_employment_ratio[b] = np.float32(min(1.0, float(te) / float(ts)))

        if unemp_pop <= 0:
            continue
        avg_lit = lit_sum / float(pop_total)

        # Weekly qualification pool per target profession
        qual_pool = np.zeros(PROFESSION_COUNT, dtype=np.int32)
        for prof in range(1, PROFESSION_COUNT):
            cap = compute_weekly_qual_cap(float(unemp_pop), avg_lit, edu_lvl, uni_lvl, prof, prof_qual_mult)
            qual_pool[prof] = int(cap)

        # Hire into buildings in descending wage order
        for idx in range(reg_wage_ptr[r], reg_wage_ptr[r + 1]):
            b = reg_wage_idx[idx]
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
                if vacancy > 0 and unemp_pop > 0 and pop_v2 == 1:
                    avail = qual_pool[prof] if prof in (4, 5, 6, 7, 8, 9, 11) else unemp_pop
                    left = min(vacancy, min(avail, unemp_pop))
                    for _ix3 in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
                        if left <= 0:
                            break
                        p3 = reg_pop_idx[_ix3]
                        if pop_region_id[p3] != r or pop_profession[p3] != PROF_UNEMPLOYED or pop_size[p3] <= 0:
                            continue
                        tg = hire_tgt[p3, prof]
                        if tg < 0:
                            continue
                        s3 = int(pop_size[p3])
                        t = min(s3, left)
                        cm = pop_cash[p3] * (float(t) / float(s3))
                        old_t = float(pop_size[tg])
                        tot_t = old_t + float(t)
                        pop_wealth[tg] = np.float32((float(pop_wealth[tg]) * old_t + float(pop_wealth[p3]) * t) / tot_t)
                        pop_sol[tg] = np.float32((float(pop_sol[tg]) * old_t + float(pop_sol[p3]) * t) / tot_t)
                        # B2-K1: literacy and the radical / loyalist ratios follow the people (weighted mean)
                        w_o = old_t / tot_t
                        w_n = float(t) / tot_t
                        pop_literacy[tg] = np.float32(float(pop_literacy[tg]) * w_o + float(pop_literacy[p3]) * w_n)
                        pop_radical_ratio[tg] = np.float32(float(pop_radical_ratio[tg]) * w_o + float(pop_radical_ratio[p3]) * w_n)
                        pop_loyalist_ratio[tg] = np.float32(float(pop_loyalist_ratio[tg]) * w_o + float(pop_loyalist_ratio[p3]) * w_n)
                        pop_size[p3] -= t
                        pop_cash[p3] -= cm
                        pop_size[tg] += t
                        pop_cash[tg] += cm
                        left -= t
                        bldg_employed_by_prof[b, prof] += t
                        unemp_pop -= t
                        if prof in (4, 5, 6, 7, 8, 9, 11):
                            qual_pool[prof] -= t
                        k = mv_count[0]
                        mv_src[k] = p3
                        mv_dst[k] = tg
                        mv_n[k] = t
                        mv_cash[k] = cm
                        mv_count[0] = k + 1
                elif vacancy > 0 and unemp_pop > 0:
                    # M42-001: a hire is a person moving from an unemployed cohort into the profession's
                    # cohort. Find that cohort first (ensure_hiring_targets prepares it); without one the
                    # hire is refused, never counted with nobody moved (people used to vanish here).
                    tgt = -1
                    for _ix2 in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
                        p2 = reg_pop_idx[_ix2]
                        if pop_region_id[p2] == r and pop_profession[p2] == prof:
                            tgt = p2
                            break
                    # Basic labor/farmer/miner hire directly; skilled professions capped by qual_pool
                    avail = qual_pool[prof] if prof in (4, 5, 6, 7, 8, 9, 11) else unemp_pop
                    hire = min(vacancy, min(avail, unemp_pop))
                    if hire > 0 and tgt >= 0:
                        left = hire  # draw from every unemployed cohort in index order, not just the first
                        for _ix3 in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
                            if left <= 0:
                                break
                            p3 = reg_pop_idx[_ix3]
                            if pop_region_id[p3] == r and pop_profession[p3] == PROF_UNEMPLOYED and pop_size[p3] > 0:
                                t = min(int(pop_size[p3]), left)
                                pop_size[p3] -= t
                                left -= t
                                if t > 0:
                                    k = mv_count[0]
                                    mv_src[k] = p3
                                    mv_dst[k] = tgt
                                    mv_n[k] = t
                                    mv_cash[k] = 0.0
                                    mv_count[0] = k + 1
                        moved = hire - left
                        pop_size[tgt] += moved
                        bldg_employed_by_prof[b, prof] += moved
                        unemp_pop -= moved
                        if prof in (4, 5, 6, 7, 8, 9, 11):
                            qual_pool[prof] -= moved
                total_slots += slots
                total_emp += bldg_employed_by_prof[b, prof]

            if total_slots > 0:
                bldg_employment_ratio[b] = np.float32(min(1.0, float(total_emp) / float(total_slots)))
