"""B2 pop model 2 (1836 v2) stage-7 income: wages by actual employment and the public payroll.

Design 8.3.38: producers live on wages, aristocrats on their farms' income, capitalists on facility
dividends, bureaucrats on the administrative payroll, soldiers on the military budget, academics on
education/research institutions, clergy on religious institutions and institution-dependent public
support. Every payment is a ledger row (game.population.income_ledger); no money is created.

Wages (F-07): a building's wage bill is split by the jobs each profession actually holds there
(bldg_employed_by_prof before stage 7 cut any jobs) and paid to the region's cohorts of that
profession by size. Nobody without a job of that profession in the region is paid from it, so adding
elites (or the unemployed) never changes a worker's wage (elite-0 control test). Wages with no cohort of
the profession in the region go to the region owner's treasury, as the legacy path does for a region
with no workers, and are recorded as WAGE_UNPLACED.

Public payroll: each cohort is owed PAY_WEEKS_OF_BASKET[profession] weeks of its own basket cost; a
country pays at most PAYROLL_TREASURY_SHARE of its positive treasury a week, pro rata when short, so pay
never exceeds the budget and the treasury never goes below zero through it.
  bureaucrats  ADMIN_SALARY      everywhere the country rules
  soldiers     MILITARY_PAY      everywhere (no separate military ledger before M4-5: the treasury line)
  academics    EDUCATION_PAY     only in regions with an education institution or university
  clergy       RELIGION_PUBLIC   share by the country's A11 law (CLERGY_PUBLIC_SUPPORT); the religious
                                 institutions' own revenue is LOCKED: 1836 has no religion data (all
                                 cohorts carry the unknown religion 0) and no institution ledger.
"""

from __future__ import annotations

import numpy as np
from numba import njit

from game.core.constants import (
    GENERAL_GOOD_END,
    LAW_SLOT_RELIGION,
    LAW_VALUE_UNSET,
    OWNER_CORP,
    OWNER_COUNTRY,
    OWNER_POP,
    PROF_ACADEMIC,
    PROF_BUREAUCRAT,
    PROF_CLERGYMAN,
    PROF_OFFICER_SOLDIER,
    PROFESSION_COUNT,
)
from game.core.indexes import build_csr
from game.population import income_ledger as IL

POP_MODEL_LEGACY = 1
POP_MODEL_V2 = 2

# TODO(balance) B2 public payroll: weeks of the cohort's own weekly basket cost paid per week.
PAY_WEEKS_OF_BASKET = {PROF_BUREAUCRAT: 1.6, PROF_OFFICER_SOLDIER: 1.1, PROF_ACADEMIC: 1.4, PROF_CLERGYMAN: 1.2}
# TODO(balance) share of a positive treasury a country may spend on the payroll in one week.
PAYROLL_TREASURY_SHARE = 0.02
# TODO(balance) A11 religion law -> share of the clergy pay the state carries (institution-based support).
CLERGY_PUBLIC_SUPPORT = {
    "law.a11_state_religion": 1.0,
    "law.a11_tolerance": 0.5,
    "law.a11_freedom": 0.0,
    "law.a11_separation": 0.0,
}
LINE_ADMIN, LINE_MILITARY, LINE_EDUCATION, LINE_RELIGION = 0, 1, 2, 3
LINE_KIND = (IL.ADMIN_SALARY, IL.MILITARY_PAY, IL.EDUCATION_PAY, IL.RELIGION_PUBLIC)


def _ledger_capacity(state) -> int:
    n_r = int(state.region_id.shape[0])
    if state.bldg_id.shape[0] == 0:
        return 1
    pops_in = np.bincount(state.pop_region_id, minlength=n_r) if state.pop_id.shape[0] else np.zeros(n_r, dtype=np.int64)
    return int(state.bldg_id.shape[0]) * (4 + PROFESSION_COUNT) + int(pops_in[state.bldg_region_id].sum()) + 1


@njit(fastmath=False, nogil=True, cache=True)
def _stage7_distribute_v2_serial(
    n_regions: int,
    region_owner_country_id: np.ndarray,
    bldg_region_id: np.ndarray,
    bldg_owner_entity_id: np.ndarray,
    emp_at_pay: np.ndarray,
    bldg_wages_paid: np.ndarray,
    bldg_taxes_paid: np.ndarray,
    bldg_dividend_out: np.ndarray,
    bldg_cash_reserve: np.ndarray,
    pop_region_id: np.ndarray,
    pop_profession: np.ndarray,
    pop_size: np.ndarray,
    pop_cash: np.ndarray,
    country_treasury: np.ndarray,
    country_investment_pool: np.ndarray,
    corp_capital: np.ndarray,
    bldg_out_good_ids: np.ndarray,
    bldg_lost_out: np.ndarray,
    tick_goods_lost: np.ndarray,
    reg_bldg_ptr: np.ndarray,
    reg_bldg_idx: np.ndarray,
    reg_pop_ptr: np.ndarray,
    reg_pop_idx: np.ndarray,
    rk: np.ndarray,
    rpt: np.ndarray,
    rp: np.ndarray,
    ret: np.ndarray,
    re: np.ndarray,
    ra: np.ndarray,
) -> int:
    """Taxes, lost goods and dividends as the legacy kernel; wages by profession; every payment logged.

    B2-FIX-02 stage 7: the region's paid pops are bucketed by profession once per region (a stable counting
    sort over the region's pop list), instead of two scans of the whole region per building and profession.
    Recipients, amounts, the arithmetic order and the order of ledger rows are unchanged."""
    n = 0
    prof_size = np.zeros(PROFESSION_COUNT, dtype=np.float64)
    prof_cnt = np.zeros(PROFESSION_COUNT + 1, dtype=np.int64)
    prof_ptr = np.zeros(PROFESSION_COUNT + 1, dtype=np.int64)
    max_r = 0
    for r in range(n_regions):
        if reg_pop_ptr[r + 1] - reg_pop_ptr[r] > max_r:
            max_r = reg_pop_ptr[r + 1] - reg_pop_ptr[r]
    prof_list = np.empty(max_r, dtype=np.int64)
    for r in range(n_regions):
        r_owner = region_owner_country_id[r]
        for q in range(PROFESSION_COUNT):
            prof_size[q] = 0.0
            prof_cnt[q] = 0
        for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
            p = reg_pop_idx[_ix]
            if pop_region_id[p] == r and pop_size[p] > 0:
                prof_size[pop_profession[p]] += float(pop_size[p])
                prof_cnt[pop_profession[p]] += 1
        prof_ptr[0] = 0
        for q in range(PROFESSION_COUNT):
            prof_ptr[q + 1] = prof_ptr[q] + prof_cnt[q]
            prof_cnt[q] = prof_ptr[q]  # fill cursor
        for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
            p = reg_pop_idx[_ix]
            if pop_region_id[p] == r and pop_size[p] > 0:
                prof_list[prof_cnt[pop_profession[p]]] = p
                prof_cnt[pop_profession[p]] += 1
        for _ixb in range(reg_bldg_ptr[r], reg_bldg_ptr[r + 1]):
            b = reg_bldg_idx[_ixb]
            if bldg_region_id[b] != r:
                continue
            tax = bldg_taxes_paid[b]
            if tax > 0.0:
                country_treasury[r_owner] += tax
                rk[n] = 6; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_COUNTRY; re[n] = r_owner; ra[n] = tax; n += 1
            for slot in range(4):
                lq = bldg_lost_out[b, slot]
                if lq > 0.0:
                    ogid = int(bldg_out_good_ids[b, slot])
                    if 0 <= ogid < GENERAL_GOOD_END:
                        tick_goods_lost[ogid] += lq

            # Wages: the bill split by the jobs each profession held when it was paid
            w = bldg_wages_paid[b]
            if w > 0.0:
                tot_e = 0
                for q in range(PROFESSION_COUNT):
                    tot_e += emp_at_pay[b, q]
                left_b = w
                last_q = -1
                for q in range(PROFESSION_COUNT):
                    if emp_at_pay[b, q] > 0:
                        last_q = q
                for q in range(PROFESSION_COUNT):
                    if tot_e <= 0 or emp_at_pay[b, q] <= 0:
                        continue
                    wq = left_b if q == last_q else w * (float(emp_at_pay[b, q]) / float(tot_e))
                    left_b -= wq
                    if prof_size[q] <= 0.0:
                        country_treasury[r_owner] += wq
                        rk[n] = 2; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_COUNTRY; re[n] = r_owner; ra[n] = wq; n += 1
                        continue
                    last_p = prof_list[prof_ptr[q + 1] - 1]  # prof_size[q] > 0: the bucket is not empty
                    left_q = wq
                    for _ix in range(prof_ptr[q], prof_ptr[q + 1]):
                        p = prof_list[_ix]
                        pay = left_q if p == last_p else wq * (float(pop_size[p]) / prof_size[q])
                        left_q -= pay
                        pop_cash[p] += pay
                        rk[n] = 1; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_POP; re[n] = p; ra[n] = pay; n += 1
                if tot_e <= 0:
                    # Paid with no job on record (cannot happen: wages are jobs x rate): treasury, logged
                    country_treasury[r_owner] += w
                    rk[n] = 2; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_COUNTRY; re[n] = r_owner; ra[n] = w; n += 1

            div = bldg_dividend_out[b]
            if div > 0.0:
                oeid = bldg_owner_entity_id[b]
                etype = int((oeid >> np.int64(56)) & np.int64(0xFF))
                eidx = int(oeid & np.int64(0xFFFFFFFF))
                if etype == OWNER_COUNTRY and 0 <= eidx < country_treasury.shape[0]:
                    country_treasury[eidx] += div
                    rk[n] = 3; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_COUNTRY; re[n] = eidx; ra[n] = div; n += 1
                elif etype == OWNER_POP and 0 <= eidx < pop_cash.shape[0]:
                    inv = 0.30 * div
                    pop_cash[eidx] += div - inv
                    p_country = region_owner_country_id[pop_region_id[eidx]]
                    country_investment_pool[p_country] += inv
                    rk[n] = 3; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_POP; re[n] = eidx; ra[n] = div - inv; n += 1
                    rk[n] = 4; rpt[n] = 4; rp[n] = b; ret[n] = 5; re[n] = p_country; ra[n] = inv; n += 1
                elif etype == OWNER_CORP and 0 <= eidx < corp_capital.shape[0]:
                    corp_capital[eidx] += div
                    rk[n] = 3; rpt[n] = 4; rp[n] = b; ret[n] = OWNER_CORP; re[n] = eidx; ra[n] = div; n += 1
                else:
                    bldg_cash_reserve[b] += div
                    rk[n] = 5; rpt[n] = 4; rp[n] = b; ret[n] = 4; re[n] = b; ra[n] = div; n += 1
    return n


def stage7_distribute_v2(state, emp_at_pay: np.ndarray, bldg_dividend_out: np.ndarray, bldg_lost_out: np.ndarray) -> None:
    led = IL.current(state)
    cap = _ledger_capacity(state)
    # the kernel writes rows 0..n-1 before anything reads them and only [:n] is used: no zero fill needed
    rk = np.empty(cap, dtype=np.int8)
    rpt = np.empty(cap, dtype=np.int8)
    rp = np.empty(cap, dtype=np.int64)
    ret = np.empty(cap, dtype=np.int8)
    re = np.empty(cap, dtype=np.int64)
    ra = np.empty(cap, dtype=np.float64)
    n_r = int(state.region_id.shape[0])
    paid_size = state.pop_size
    if state.m5b_subsistence:  # ETS-M5B-SUBSISTENCE trial, ON only: people outside jobs have a purse of their own
        from game.economy.subsistence_trial import wage_sizes

        paid_size = wage_sizes(state)
    reg_bldg_ptr, reg_bldg_idx = build_csr(state.bldg_region_id, n_r)  # region lists only (no market lists)
    reg_pop_ptr, reg_pop_idx = build_csr(state.pop_region_id, n_r)
    n = _stage7_distribute_v2_serial(
        int(state.region_id.shape[0]), state.region_owner_country_id, state.bldg_region_id, state.bldg_owner_entity_id,
        emp_at_pay, state.bldg_wages_paid, state.bldg_taxes_paid, bldg_dividend_out, state.bldg_cash_reserve,
        state.pop_region_id, state.pop_profession, paid_size, state.pop_cash, state.country_treasury,
        state.country_investment_pool, state.corp_capital, state.bldg_out_good_ids, bldg_lost_out, state.tick_goods_lost,
        reg_bldg_ptr, reg_bldg_idx, reg_pop_ptr, reg_pop_idx, rk, rpt, rp, ret, re, ra,
    )
    if led is not None:
        led.add(rk[:n], rpt[:n], rp[:n], ret[:n], re[:n], ra[:n])
        led.bldg_paid = {"wages": state.bldg_wages_paid.copy(), "taxes": state.bldg_taxes_paid.copy(),
                         "dividends": bldg_dividend_out.copy()}


def clergy_support_by_value() -> np.ndarray:
    """A11 law value -> state share of the clergy pay (index = law value; unknown values carry 0)."""
    from game.politics.registry import registry

    reg = registry()
    vals = [reg.option(law_id).value for law_id in CLERGY_PUBLIC_SUPPORT]
    out = np.zeros(max(vals) + 1, dtype=np.float64)
    for law_id, share in CLERGY_PUBLIC_SUPPORT.items():
        out[reg.option(law_id).value] = share
    return out


@njit(fastmath=False, nogil=True, cache=True)
def _public_payroll_serial(
    n_pops: int,
    n_countries: int,
    pop_region_id: np.ndarray,
    pop_profession: np.ndarray,
    pop_size: np.ndarray,
    pop_cash: np.ndarray,
    pop_basket_target_cost: np.ndarray,
    region_owner_country_id: np.ndarray,
    region_has_institution: np.ndarray,
    country_religion_law: np.ndarray,
    clergy_support: np.ndarray,
    pay_weeks: np.ndarray,
    treasury_share: float,
    country_treasury: np.ndarray,
    pay_out: np.ndarray,
    line_of: np.ndarray,
    line_due: np.ndarray,
    line_paid: np.ndarray,
) -> None:
    due = np.zeros(n_pops, dtype=np.float64)
    due_c = np.zeros(n_countries, dtype=np.float64)
    for p in range(n_pops):
        line_of[p] = -1
        if pop_size[p] <= 0:
            continue
        q = pop_profession[p]
        r = pop_region_id[p]
        c = region_owner_country_id[r]
        if c < 0 or c >= n_countries:
            continue
        frac = 1.0
        if q == PROF_BUREAUCRAT:
            line = 0
        elif q == PROF_OFFICER_SOLDIER:
            line = 1
        elif q == PROF_ACADEMIC:
            line = 2
            if region_has_institution[r] == 0:
                continue
        elif q == PROF_CLERGYMAN:
            line = 3
            v = country_religion_law[c]
            frac = clergy_support[v] if 0 <= v < clergy_support.shape[0] else 0.0
        else:
            continue
        d = frac * pay_weeks[q] * max(0.0, pop_basket_target_cost[p])
        if d <= 0.0:
            continue
        due[p] = d
        line_of[p] = line
        due_c[c] += d
        line_due[c, line] += d
    pay_frac = np.zeros(n_countries, dtype=np.float64)
    for c in range(n_countries):
        if due_c[c] > 0.0 and country_treasury[c] > 0.0:
            pay_frac[c] = min(due_c[c], treasury_share * country_treasury[c]) / due_c[c]
    for p in range(n_pops):
        if due[p] <= 0.0:
            continue
        c = region_owner_country_id[pop_region_id[p]]
        if pay_frac[c] <= 0.0:
            continue
        pay = due[p] * pay_frac[c]
        pop_cash[p] += pay
        country_treasury[c] -= pay
        pay_out[p] = pay
        line_paid[c, line_of[p]] += pay


def stage7_public_payroll(state) -> np.ndarray:
    """Stage 7c (pop model 2): public pay of bureaucrats, soldiers, academics and clergy. Returns paid[C, 4]."""
    n_p = int(state.pop_id.shape[0])
    n_c = int(state.country_treasury.shape[0])
    pay_weeks = np.zeros(PROFESSION_COUNT, dtype=np.float64)
    for q, wk in PAY_WEEKS_OF_BASKET.items():
        pay_weeks[q] = wk
    if state.country_laws.shape[1] > LAW_SLOT_RELIGION:
        rel = state.country_laws[:, LAW_SLOT_RELIGION].astype(np.int64)
    else:
        rel = np.full(n_c, LAW_VALUE_UNSET, dtype=np.int64)
    has_inst = ((state.region_edu_inst_lvl > 0) | (state.region_uni_levels > 0)).astype(np.int8)
    pay_out = np.zeros(n_p, dtype=np.float64)
    line_of = np.full(n_p, -1, dtype=np.int64)
    line_due = np.zeros((n_c, 4), dtype=np.float64)
    line_paid = np.zeros((n_c, 4), dtype=np.float64)
    _public_payroll_serial(
        n_p, n_c, state.pop_region_id, state.pop_profession, state.pop_size, state.pop_cash,
        state.pop_basket_target_cost, state.region_owner_country_id, has_inst, rel, clergy_support_by_value(),
        pay_weeks, PAYROLL_TREASURY_SHARE, state.country_treasury, pay_out, line_of, line_due, line_paid,
    )
    led = IL.current(state)
    if led is not None:
        paid = np.nonzero(pay_out > 0.0)[0]
        if paid.size:
            kinds = np.asarray(LINE_KIND, dtype=np.int8)[line_of[paid]]
            payer = state.region_owner_country_id[state.pop_region_id[paid]]
            led.add(kinds, IL.ENT_COUNTRY, payer, IL.ENT_POP, paid, pay_out[paid])
        led.payroll_due = line_due
        led.payroll_paid = line_paid
    return line_paid
