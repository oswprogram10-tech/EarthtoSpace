"""The two kernels the staffing/cash experiment touches, exactly as main 7f7f2ba has them, for tests/test_m5b_staffing_cash.py only.

The pinned hashes of main hold on the machine type they were measured on. These copies let every machine compare "experiment OFF"
with main itself: the same game, once with these kernels and once with the current ones, must stay equal bit for bit. Never edit."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from game.core.constants import PROFESSION_COUNT, PROF_UNEMPLOYED
from game.population.qualifications import compute_weekly_qual_cap


@njit(fastmath=False, nogil=True, parallel=True, cache=True)
def _stage7_compute_pnl_parallel(
    n_buildings: int,
    bldg_region_id: np.ndarray,
    region_owner_country_id: np.ndarray,
    country_tax_level: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    bldg_max_reserve: np.ndarray,
    bldg_revenue: np.ndarray,
    bldg_input_cost: np.ndarray,
    bldg_wage_rate: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_job_slots: np.ndarray,
    bldg_employed_by_prof: np.ndarray,
    bldg_wages_paid: np.ndarray,
    bldg_taxes_paid: np.ndarray,
    bldg_dividend_out: np.ndarray,
    bldg_is_bankrupt: np.ndarray,
    bldg_deficit_streak: np.ndarray,
    bldg_insolvent_streak: np.ndarray,
    bldg_level: np.ndarray,
    bldg_throttle: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_prev_tick_actual_output: np.ndarray,
    bldg_lost_out: np.ndarray,
) -> None:
    """Parallel per-building PnL, reserve retention, and bankruptcy state transitions."""
    for b in prange(n_buildings):
        # Planned suspension / unbuilt facility: do not mark bankrupt or pay phantom wages
        if bldg_level[b] <= 0 or float(bldg_throttle[b]) <= 1e-6:
            bldg_wages_paid[b] = 0.0
            bldg_taxes_paid[b] = 0.0
            bldg_dividend_out[b] = 0.0
            bldg_deficit_streak[b] = 0
            bldg_insolvent_streak[b] = 0
            continue

        # Already bankrupt: remains closed with zero workforce & zero carryover output
        if bldg_is_bankrupt[b] != 0:
            for p in range(PROFESSION_COUNT):
                bldg_employed_by_prof[b, p] = 0
            bldg_employment_ratio[b] = np.float32(0.0)
            for slot in range(4):
                bldg_lost_out[b, slot] = bldg_prev_tick_actual_output[b, slot]
                bldg_prev_tick_actual_output[b, slot] = 0.0
            bldg_wages_paid[b] = 0.0
            bldg_taxes_paid[b] = 0.0
            bldg_dividend_out[b] = 0.0
            continue

        # Credit revenue to building cash reserve
        bldg_cash_reserve[b] += bldg_revenue[b]

        total_emp = 0
        total_slots = 0
        for p in range(PROFESSION_COUNT):
            total_emp += bldg_employed_by_prof[b, p]
            total_slots += bldg_job_slots[b, p]

        wages_due = float(total_emp) * bldg_wage_rate[b]
        # Pay wages capped by available cashReserve
        wages_paid = min(wages_due, max(0.0, bldg_cash_reserve[b]))
        bldg_cash_reserve[b] -= wages_paid
        bldg_wages_paid[b] = wages_paid

        net_before_tax = bldg_revenue[b] - bldg_input_cost[b] - wages_paid
        c_idx = region_owner_country_id[bldg_region_id[b]]
        t_lvl = int(country_tax_level[c_idx]) if 0 <= c_idx < country_tax_level.shape[0] else 2
        tax_rate = 0.05 * float(max(1, min(5, t_lvl)))
        tax_due = 0.0
        if net_before_tax > 0.0:
            tax_due = tax_rate * net_before_tax
        taxes_paid = min(tax_due, max(0.0, bldg_cash_reserve[b]))
        bldg_cash_reserve[b] -= taxes_paid
        bldg_taxes_paid[b] = taxes_paid

        net_profit = net_before_tax - taxes_paid
        dividend = 0.0

        # Require full wage coverage and positive profit to break deficit streak
        unpaid_wage_shortfall = wages_due > 1e-9 and wages_paid < wages_due * 0.99
        if net_profit > 0.0 and not unpaid_wage_shortfall:
            bldg_deficit_streak[b] = 0
            bldg_insolvent_streak[b] = 0
            retained = 0.0
            if bldg_cash_reserve[b] < bldg_max_reserve[b]:
                retained = min(0.50 * net_profit, bldg_max_reserve[b] - bldg_cash_reserve[b])
            # Dividend cannot exceed cashReserve beyond retained buffer
            avail_for_div = max(0.0, bldg_cash_reserve[b] - retained)
            dividend = min(net_profit - retained, avail_for_div)
            bldg_cash_reserve[b] -= dividend
            if float(bldg_employment_ratio[b]) < 1.0:
                bldg_wage_rate[b] *= 1.02
            bldg_is_bankrupt[b] = 0
        else:
            # Operating deficit check
            bldg_deficit_streak[b] += 1
            if bldg_cash_reserve[b] > 1e-9:
                # Cash-buffered temporary deficit: never trigger insolvency while solvent;
                # trim wage rate once streak persists or reserve buffer falls low.
                bldg_insolvent_streak[b] = 0
                low_buf = bldg_max_reserve[b] > 0.0 and bldg_cash_reserve[b] < 0.25 * bldg_max_reserve[b]
                if bldg_deficit_streak[b] >= 4 or (low_buf and bldg_deficit_streak[b] >= 2):
                    w_decay = 0.96 if low_buf else 0.98
                    bldg_wage_rate[b] = max(0.1, bldg_wage_rate[b] * w_decay)
            else:
                bldg_cash_reserve[b] = 0.0
                bldg_wage_rate[b] = max(0.1, bldg_wage_rate[b] * 0.85)
                if total_emp > 0:
                    new_emp_total = 0
                    for p in range(PROFESSION_COUNT):
                        cur = bldg_employed_by_prof[b, p]
                        if cur > 0:
                            cut = max(1, int(cur * 0.06))
                            nxt = max(0, cur - cut)
                            bldg_employed_by_prof[b, p] = nxt
                            new_emp_total += nxt
                    if total_slots > 0:
                        bldg_employment_ratio[b] = np.float32(float(new_emp_total) / float(total_slots))
                # Sustained insolvency after cash depletion
                bldg_insolvent_streak[b] += 1
                wage_insolvent = wages_due > 1e-9 and wages_paid < wages_due * 0.5 and bldg_insolvent_streak[b] >= 8
                operational_collapse = bldg_insolvent_streak[b] >= 12 and (
                    total_emp == 0
                    or float(bldg_min_input_ratio[b]) < 0.10
                    or bldg_revenue[b] < 0.5 * (wages_due + bldg_input_cost[b])
                )
                if wage_insolvent or operational_collapse:
                    bldg_is_bankrupt[b] = 1
                    for p in range(PROFESSION_COUNT):
                        bldg_employed_by_prof[b, p] = 0
                    bldg_employment_ratio[b] = np.float32(0.0)
                    for slot in range(4):
                        bldg_lost_out[b, slot] = bldg_prev_tick_actual_output[b, slot]
                        bldg_prev_tick_actual_output[b, slot] = 0.0

        bldg_dividend_out[b] = dividend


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
