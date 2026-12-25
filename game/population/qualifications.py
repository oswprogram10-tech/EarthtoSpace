"""Stage 8: 13-profession qualification caps and wage-ordered hiring (P0 Spec 1 §5.3)."""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import (
    MAX_POP_GROUPS_PER_REGION,
    PROFESSION_COUNT,
    PROF_QUAL_MULT,
    PROF_UNEMPLOYED,
)
from game.core.indexes import SpatialIndex, build_csr
from game.core.state import SimState
from game.economy import staffing_cash as _staffing_cash
from game.population import movement_ledger as _moves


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
    even_hiring: int,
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
            for pass_i in range(1 if even_hiring != 0 else 2):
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
            # Experiment (game.economy.staffing_cash, OFF = 0; the rule of candidate 0669c2a): whoever the rounding left over
            # goes, one at a time, where the largest share of this profession's jobs is open (ties: lowest building index)
            # instead of to the first building in index order.
            while even_hiring != 0 and left > 0:
                best = -1
                best_v = 0
                best_s = 1
                for _ix in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):  # M4-0 CSR: same members, same order
                    b = reg_bldg_idx[_ix]
                    if bldg_region_id[b] != r or bldg_level[b] <= 0 or bldg_is_bankrupt[b] != 0 or float(bldg_throttle[b]) <= 1e-6:
                        continue
                    s = int(bldg_job_slots[b, prof])
                    v = s - int(bldg_employed_by_prof[b, prof])
                    if v > 0 and (best < 0 or v * best_s > best_v * s):  # v / s > best_v / best_s, in integers
                        best = b
                        best_v = v
                        best_s = s
                if best < 0:
                    break
                bldg_employed_by_prof[best, prof] += 1
                left -= 1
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


def wage_order_by_region(state: SimState) -> tuple[np.ndarray, np.ndarray]:
    """CSR of each region's buildings by descending wage_rate, ties by ascending building index.

    M4-0: replaces the O(n^2) exchange sort that ran over every building each week. That sort did not
    keep the documented tie rule (equal wages could come out in reverse index order); a stable sort does.
    """
    n_b = int(state.bldg_id.shape[0])
    order = np.argsort(-state.bldg_wage_rate[:n_b].astype(np.float64), kind="stable")
    keys = state.bldg_region_id[order]
    ptr, pos = build_csr(keys, int(state.region_id.shape[0]))
    return ptr, order[pos].astype(np.int64)


def ensure_hiring_targets(state: SimState) -> int:
    """M42-001: give every profession that can hire in a region a cohort to move hires into.

    For each (region, profession) with unemployed people, an open vacancy and no cohort of that
    profession, append an empty cohort (size 0) that copies the region's first unemployed cohort
    (culture, religion, generation, literacy, wealth, SoL, ratios; cash 0). Regions already at the
    cohort cap get none and the kernel refuses those hires. Order: ascending (region, profession).
    Returns the number of cohorts created (0 in the shipped scenarios' normal weeks).
    """
    n_p = int(state.pop_id.shape[0])
    n_r = int(state.region_id.shape[0])
    if n_p == 0 or n_r == 0:
        return 0
    reg = state.pop_region_id[:n_p].astype(np.int64)
    prof = state.pop_profession[:n_p].astype(np.int64)
    size = state.pop_size[:n_p].astype(np.int64)
    ok = (reg >= 0) & (reg < n_r)
    unemp_mask = ok & (prof == PROF_UNEMPLOYED) & (size > 0)
    unemp = np.bincount(reg[unemp_mask], weights=size[unemp_mask], minlength=n_r)
    if not (unemp > 0).any():
        return 0
    exists = np.zeros((n_r, PROFESSION_COUNT), dtype=bool)
    pm = ok & (prof >= 0) & (prof < PROFESSION_COUNT)
    exists[reg[pm], prof[pm]] = True
    n_b = int(state.bldg_id.shape[0])
    br = state.bldg_region_id[:n_b].astype(np.int64)
    open_b = ((br >= 0) & (br < n_r) & (state.bldg_level[:n_b] > 0) & (state.bldg_is_bankrupt[:n_b] == 0)
              & (state.bldg_throttle[:n_b].astype(np.float64) > 1e-6))
    vac = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int64)
    gap = np.maximum(state.bldg_job_slots[:n_b].astype(np.int64) - state.bldg_employed_by_prof[:n_b].astype(np.int64), 0)
    np.add.at(vac, br[open_b], gap[open_b])
    need = (unemp[:, None] > 0) & (vac > 0) & ~exists
    need[:, PROF_UNEMPLOYED] = False
    if not need.any():
        return 0
    from game.population.lifecycle import _append_pop_cohort  # lifecycle imports this module

    counts = np.bincount(reg[ok], minlength=n_r)
    first_unemp = np.full(n_r, -1, dtype=np.int64)
    for p in np.flatnonzero(unemp_mask)[::-1].tolist():  # lowest index wins
        first_unemp[reg[p]] = p
    made = 0
    for r, q in np.argwhere(need).tolist():  # row-major: ascending (region, profession)
        if counts[r] >= MAX_POP_GROUPS_PER_REGION:
            continue
        s = int(first_unemp[r])
        _append_pop_cohort(
            state, region_id=int(r), profession=int(q), culture=int(state.pop_culture[s]),
            religion=int(state.pop_religion[s]), generation=int(state.pop_generation[s]), size=0,
            wealth=float(state.pop_wealth[s]), cash=0.0, sol=float(state.pop_sol[s]),
            literacy=float(state.pop_literacy[s]), radical_ratio=float(state.pop_radical_ratio[s]),
            loyalist_ratio=float(state.pop_loyalist_ratio[s]), residency_years=float(state.pop_residency_years[s]),
            anchor_uid=int(state.pop_anchor_uid[s]), anchor_kind=int(state.pop_anchor_kind[s]),
        )
        counts[r] += 1
        made += 1
    return made


def hiring_targets_v2(state: SimState) -> np.ndarray:
    """Pop model 2: for each unemployed cohort and each profession with an open job in its region, the
    cohort with the same (region, profession, culture, religion, generation) that hires move into.

    A missing one is appended (size 0, attributes copied from the source, cash 0) or, at the 48-row cap,
    made from an unreferenced empty row; if neither is possible the entry stays -1 and those people are
    not hired this week. Order: ascending (source row, profession). Returns int64[n_pops, PROFESSION_COUNT].
    """
    from game.population.lifecycle import _append_pop_cohort, _init_cohort_row, _recyclable_row  # (circular)

    n_p = int(state.pop_id.shape[0])
    n_r = int(state.region_id.shape[0])
    tgt = np.full((n_p, PROFESSION_COUNT), -1, dtype=np.int64)
    if n_p == 0 or n_r == 0:
        return tgt
    src_rows = np.flatnonzero((state.pop_profession[:n_p] == PROF_UNEMPLOYED) & (state.pop_size[:n_p] > 0))
    if src_rows.size == 0:
        return tgt
    n_b = int(state.bldg_id.shape[0])
    br = state.bldg_region_id[:n_b].astype(np.int64)
    open_b = ((br >= 0) & (br < n_r) & (state.bldg_level[:n_b] > 0) & (state.bldg_is_bankrupt[:n_b] == 0)
              & (state.bldg_throttle[:n_b].astype(np.float64) > 1e-6))
    vac = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int64)
    gap = np.maximum(state.bldg_job_slots[:n_b].astype(np.int64) - state.bldg_employed_by_prof[:n_b].astype(np.int64), 0)
    np.add.at(vac, br[open_b], gap[open_b])
    vac[:, PROF_UNEMPLOYED] = 0
    keys: dict[tuple[int, int, int, int, int], int] = {}
    for p, k in enumerate(zip(state.pop_region_id.tolist(), state.pop_profession.tolist(), state.pop_culture.tolist(),
                              state.pop_religion.tolist(), state.pop_generation.tolist())):
        keys.setdefault(k, p)
    counts = np.bincount(state.pop_region_id, minlength=n_r)
    grow = 0
    for s in src_rows.tolist():
        r = int(state.pop_region_id[s])
        for q in np.flatnonzero(vac[r] > 0).tolist():
            key = (r, q, int(state.pop_culture[s]), int(state.pop_religion[s]), int(state.pop_generation[s]))
            t = keys.get(key, -1)
            if t < 0:
                if counts[r] < MAX_POP_GROUPS_PER_REGION:
                    t = _append_pop_cohort(
                        state, region_id=r, profession=q, culture=key[2], religion=key[3], generation=key[4], size=0,
                        wealth=float(state.pop_wealth[s]), cash=0.0, sol=float(state.pop_sol[s]),
                        literacy=float(state.pop_literacy[s]), radical_ratio=float(state.pop_radical_ratio[s]),
                        loyalist_ratio=float(state.pop_loyalist_ratio[s]),
                        residency_years=float(state.pop_residency_years[s]),
                        anchor_uid=int(state.pop_anchor_uid[s]), anchor_kind=int(state.pop_anchor_kind[s]),
                    )
                    counts[r] += 1
                    grow += 1
                else:
                    t = _recyclable_row(state, r)
                    if t >= 0:
                        old = (r, int(state.pop_profession[t]), int(state.pop_culture[t]), int(state.pop_religion[t]),
                               int(state.pop_generation[t]))
                        if keys.get(old) == t:
                            del keys[old]
                        # B2-K2: the same new cohort an append would make (new UID, every row state reset)
                        _init_cohort_row(
                            state, t, profession=q, culture=key[2], religion=key[3], generation=key[4],
                            wealth=float(state.pop_wealth[s]), sol=float(state.pop_sol[s]),
                            literacy=float(state.pop_literacy[s]), radical_ratio=float(state.pop_radical_ratio[s]),
                            loyalist_ratio=float(state.pop_loyalist_ratio[s]),
                            residency_years=float(state.pop_residency_years[s]),
                            anchor_uid=int(state.pop_anchor_uid[s]), anchor_kind=int(state.pop_anchor_kind[s]),
                        )
                if t >= 0:
                    keys[key] = t
            if t >= 0:
                if t >= tgt.shape[0]:
                    tgt = np.vstack([tgt, np.full((t + 1 - tgt.shape[0], PROFESSION_COUNT), -1, dtype=np.int64)])
                tgt[s, q] = t
    if tgt.shape[0] < int(state.pop_id.shape[0]):
        tgt = np.vstack([tgt, np.full((int(state.pop_id.shape[0]) - tgt.shape[0], PROFESSION_COUNT), -1, dtype=np.int64)])
    return tgt


def _hire_record_capacity(state: SimState) -> int:
    n_r = int(state.region_id.shape[0])
    n_p = int(state.pop_id.shape[0])
    if n_p == 0 or state.bldg_id.shape[0] == 0:
        return 1
    m = (state.pop_profession == PROF_UNEMPLOYED) & (state.pop_size > 0)
    unemp_rows = np.bincount(state.pop_region_id[m], minlength=n_r)
    return int(PROFESSION_COUNT * unemp_rows[state.bldg_region_id].sum()) + 1


def stage8_qualifications_and_hiring(state: SimState) -> None:
    """Execute qualification transitions and descending-wage hiring."""
    pop_v2 = int(state.pop_model_version) == 2
    if pop_v2:
        hire_tgt = hiring_targets_v2(state)
    else:
        ensure_hiring_targets(state)
        hire_tgt = np.full((1, 1), -1, dtype=np.int64)
    cap = _hire_record_capacity(state)
    mv_src = np.zeros(cap, dtype=np.int64)
    mv_dst = np.zeros(cap, dtype=np.int64)
    mv_n = np.zeros(cap, dtype=np.int64)
    mv_cash = np.zeros(cap, dtype=np.float64)
    mv_count = np.zeros(1, dtype=np.int64)
    wage_ptr, wage_idx = wage_order_by_region(state)
    six = SpatialIndex(state)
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
        wage_ptr,
        wage_idx,
        six.reg_bldg_ptr,
        six.reg_bldg_idx,
        six.reg_pop_ptr,
        six.reg_pop_idx,
        1 if pop_v2 else 0,
        hire_tgt,
        state.pop_cash,
        state.pop_wealth,
        state.pop_sol,
        state.pop_radical_ratio,
        state.pop_loyalist_ratio,
        mv_src,
        mv_dst,
        mv_n,
        mv_cash,
        mv_count,
        _staffing_cash.even_hiring(state),
    )
    led = _moves.current(state)
    if led is not None:
        k = int(mv_count[0])
        n_now = int(state.pop_id.shape[0])
        src, dst = mv_src[:k], mv_dst[:k]
        bad = np.zeros(k, dtype=bool)
        if not pop_v2 and k:
            ok = (dst >= 0) & (dst < n_now)
            s_, d_ = src[ok], dst[ok]
            bad[ok] = ((state.pop_culture[s_] != state.pop_culture[d_]) | (state.pop_religion[s_] != state.pop_religion[d_])
                       | (state.pop_generation[s_] != state.pop_generation[d_]))
        _moves.record_many(state, _moves.HIRE, src, dst, mv_n[:k], mv_cash[:k], bad)
