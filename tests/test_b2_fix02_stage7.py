"""B2-FIX-02 stage 7: the bucketed wage split pays exactly what the original region scans paid.

_reference_kernel below is the pre-FIX-02 kernel (commit 13b2ae6), kept verbatim as the oracle. Each case runs
both on copies of the same state and compares every ledger row (kind, payer, payee, amount, in order) and
every balance bit for bit.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest
from numba import njit

import game.core  # noqa: F401
from game.core.constants import GENERAL_GOOD_END, OWNER_CORP, OWNER_COUNTRY, OWNER_POP, PROFESSION_COUNT
from game.core.engine import SimulationCore
from game.core.indexes import build_csr
from game.economy import income_v2 as V

ROOT = Path(__file__).resolve().parents[1]


@njit(fastmath=False, nogil=True, cache=False)
def _reference_kernel(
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
    """Taxes, lost goods and dividends as the legacy kernel; wages by profession; every payment logged."""
    n = 0
    prof_size = np.zeros(PROFESSION_COUNT, dtype=np.float64)
    for r in range(n_regions):
        r_owner = region_owner_country_id[r]
        for q in range(PROFESSION_COUNT):
            prof_size[q] = 0.0
        for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
            p = reg_pop_idx[_ix]
            if pop_region_id[p] == r and pop_size[p] > 0:
                prof_size[pop_profession[p]] += float(pop_size[p])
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
                    last_p = -1
                    for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
                        p = reg_pop_idx[_ix]
                        if pop_region_id[p] == r and pop_size[p] > 0 and pop_profession[p] == q:
                            last_p = p
                    left_q = wq
                    for _ix in range(reg_pop_ptr[r], reg_pop_ptr[r + 1]):
                        p = reg_pop_idx[_ix]
                        if pop_region_id[p] != r or pop_size[p] <= 0 or pop_profession[p] != q:
                            continue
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


def _run(kernel, st, emp, div, lost):
    s = copy.deepcopy(st)
    cap = V._ledger_capacity(s)
    cols = [np.zeros(cap, dtype=d) for d in (np.int8, np.int8, np.int64, np.int8, np.int64, np.float64)]
    n_r = int(s.region_id.shape[0])
    bp, bi = build_csr(s.bldg_region_id, n_r)
    pp, pi = build_csr(s.pop_region_id, n_r)
    n = kernel(n_r, s.region_owner_country_id, s.bldg_region_id, s.bldg_owner_entity_id, emp, s.bldg_wages_paid,
               s.bldg_taxes_paid, div, s.bldg_cash_reserve, s.pop_region_id, s.pop_profession, s.pop_size, s.pop_cash,
               s.country_treasury, s.country_investment_pool, s.corp_capital, s.bldg_out_good_ids, lost,
               s.tick_goods_lost, bp, bi, pp, pi, *cols)
    return s, [c[:n] for c in cols]


def _states():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_1836.json"), seed=42)
    for w in range(30):
        core.step_week()
        if w in (0, 9, 29):
            yield f"1836 w{w}", core.state
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=777)
    core.state.pop_model_version = 2
    for w in range(20):
        core.step_week()
    yield "2035 pm2 w19", core.state


@pytest.mark.parametrize("shuffle", [False, True])
def test_bucketed_wages_match_the_original_scans(shuffle):
    rng = np.random.default_rng(7)
    cases = 0
    for name, st in _states():
        b = int(st.bldg_id.shape[0])
        emp = st.bldg_employed_by_prof.copy()
        div = np.abs(rng.normal(5.0, 3.0, b)) * (rng.random(b) < 0.6)
        lost = np.zeros((b, 4))
        st = copy.deepcopy(st)
        st.bldg_wages_paid = st.bldg_wages_paid + np.where(emp.sum(axis=1) > 0, rng.random(b) * 50.0, 0.0)
        st.bldg_taxes_paid = st.bldg_taxes_paid + rng.random(b)
        if shuffle:  # many cohorts per profession, mixed sizes, some empty
            st.pop_size = (st.pop_size * rng.integers(0, 3, st.pop_size.shape[0])).astype(st.pop_size.dtype)
            st.pop_profession = st.pop_profession[rng.permutation(st.pop_profession.shape[0])]
        a, la = _run(_reference_kernel, st, emp, div, lost)
        z, lz = _run(V._stage7_distribute_v2_serial, st, emp, div, lost)
        assert la[0].shape[0] > 0, name
        for x, y in zip(la, lz):
            np.testing.assert_array_equal(x, y, err_msg=name)
        for f in ("pop_cash", "country_treasury", "country_investment_pool", "corp_capital", "bldg_cash_reserve",
                  "tick_goods_lost"):
            np.testing.assert_array_equal(getattr(a, f), getattr(z, f), err_msg=f"{name} {f}")
        cases += 1
    assert cases == 4
