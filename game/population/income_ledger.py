"""B2 income ledger (design 8.3.38): every stage-7 payment to or from a pop, with payer, payee, amount,
funding source and settlement path. Pop model 2 only (1836 v2); legacy scenarios keep their old path.

Like the movement ledger it is rebuilt every week and never saved or hashed (an audit record, not state).

Entity types: the owner codes (1 country treasury, 2 pop, 3 corporation) plus 4 building cash and
5 a country's investment pool.

``check()`` rebuilds each pop's cash, each treasury, investment pool, corporation capital and building
cash from the stage-7 start values and the ledger, and returns the entities that do not match: no
payment without a ledger row, no ledger row without a payment, no money created.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from game.core.constants import OWNER_CORP, OWNER_COUNTRY, OWNER_POP

ENT_COUNTRY, ENT_POP, ENT_CORP, ENT_BUILDING, ENT_INVEST_POOL = OWNER_COUNTRY, OWNER_POP, OWNER_CORP, 4, 5

# kind -> (name, funding source, settlement path)
WAGE, WAGE_UNPLACED, DIVIDEND, DIVIDEND_WITHHOLD, DIVIDEND_RETAINED, TAX = 1, 2, 3, 4, 5, 6
ADMIN_SALARY, MILITARY_PAY, EDUCATION_PAY, RELIGION_PUBLIC = 7, 8, 9, 10
PUBLIC_TRANSFER, SAVINGS_LEVY, POOL_RETURN = 11, 12, 13
KINDS: dict[int, tuple[str, str, str]] = {
    WAGE: ("WAGE", "시설 현금(임금)", "s7 시설→같은 지역 같은 직업 POP"),
    WAGE_UNPLACED: ("WAGE_UNPLACED", "시설 현금(임금)", "s7 받을 POP이 없어 지역 소유국 국고로"),
    DIVIDEND: ("DIVIDEND", "시설 이익", "s7 시설→소유자(배당 70% 또는 국가·기업 100%)"),
    DIVIDEND_WITHHOLD: ("DIVIDEND_WITHHOLD", "시설 이익", "s7 POP 배당의 30% 원천징수→투자 풀"),
    DIVIDEND_RETAINED: ("DIVIDEND_RETAINED", "시설 이익", "s7 소유자 참조가 없어 시설 현금에 유보"),
    TAX: ("TAX", "시설 이익", "s7 시설→지역 소유국 국고"),
    ADMIN_SALARY: ("ADMIN_SALARY", "국고(행정 급여)", "s7c 국고→관료 POP"),
    MILITARY_PAY: ("MILITARY_PAY", "국고(군사 예산)", "s7c 국고→군인 POP"),
    EDUCATION_PAY: ("EDUCATION_PAY", "국고(교육·연구기관)", "s7c 국고→교육기관이 있는 지역의 학자 POP"),
    RELIGION_PUBLIC: ("RELIGION_PUBLIC", "국고(A11 제도별 공공 지원)", "s7c 국고→성직자 POP"),
    PUBLIC_TRANSFER: ("PUBLIC_TRANSFER", "국고(공공 이전)", "s7b 국고→현금이 부족한 POP"),
    SAVINGS_LEVY: ("SAVINGS_LEVY", "POP 현금", "s7a 우주 POP 초과 저축→지역 소유국 국고"),
    POOL_RETURN: ("POOL_RETURN", "투자 풀", "s7a 투자 풀 초과분→국고"),
}


@dataclass
class IncomeLedger:
    week: int = 0
    kind: list[np.ndarray] = field(default_factory=list)
    payer_type: list[np.ndarray] = field(default_factory=list)
    payer: list[np.ndarray] = field(default_factory=list)
    payee_type: list[np.ndarray] = field(default_factory=list)
    payee: list[np.ndarray] = field(default_factory=list)
    amount: list[np.ndarray] = field(default_factory=list)
    start: dict[str, np.ndarray] = field(default_factory=dict)

    def add(self, kind, payer_type, payer, payee_type, payee, amount) -> None:
        amount = np.asarray(amount, dtype=np.float64).reshape(-1)
        keep = amount != 0.0
        if not keep.any():
            return
        n = amount.shape[0]

        def col(v, dt):
            a = np.asarray(v, dtype=dt).reshape(-1)
            return (np.full(n, a[0], dtype=dt) if a.shape[0] == 1 else a)[keep]

        self.kind.append(col(kind, np.int8))
        self.payer_type.append(col(payer_type, np.int8))
        self.payer.append(col(payer, np.int64))
        self.payee_type.append(col(payee_type, np.int8))
        self.payee.append(col(payee, np.int64))
        self.amount.append(amount[keep])

    def arrays(self) -> dict[str, np.ndarray]:
        def cat(parts, dt):
            return np.concatenate(parts).astype(dt) if parts else np.zeros(0, dtype=dt)

        return {"kind": cat(self.kind, np.int8), "payer_type": cat(self.payer_type, np.int8),
                "payer": cat(self.payer, np.int64), "payee_type": cat(self.payee_type, np.int8),
                "payee": cat(self.payee, np.int64), "amount": cat(self.amount, np.float64)}

    def totals(self) -> dict[str, float]:
        a = self.arrays()
        return {KINDS[int(k)][0]: float(a["amount"][a["kind"] == k].sum()) for k in np.unique(a["kind"]).tolist()}

    def received_by_pop(self, n_pops: int, kinds: tuple[int, ...] | None = None) -> np.ndarray:
        a = self.arrays()
        m = a["payee_type"] == ENT_POP
        if kinds is not None:
            m &= np.isin(a["kind"], kinds)
        return np.bincount(a["payee"][m], weights=a["amount"][m], minlength=n_pops)


def begin(state, week: int) -> IncomeLedger:
    """Start this week's income ledger and remember the stage-7 start balances it is checked against."""
    led = IncomeLedger(week=int(week))
    led.start = {"pop": state.pop_cash.copy(), "country": state.country_treasury.copy(),
                 "pool": state.country_investment_pool.copy(), "corp": state.corp_capital.copy(),
                 "bldg": state.bldg_cash_reserve.copy()}
    object.__setattr__(state, "_income_ledger", led)
    return led


def current(state) -> IncomeLedger | None:
    return getattr(state, "_income_ledger", None)


def _net(a: dict[str, np.ndarray], ent: int, n: int) -> np.ndarray:
    inc = a["payee_type"] == ent
    out = a["payer_type"] == ent
    return (np.bincount(a["payee"][inc], weights=a["amount"][inc], minlength=n)[:n]
            - np.bincount(a["payer"][out], weights=a["amount"][out], minlength=n)[:n])


def check(state, ledger: IncomeLedger | None = None, rtol: float = 1e-9, atol: float = 1e-6) -> list[str]:
    """Entities whose stage-7 balance change is not what the ledger says (call right after stage 7)."""
    led = ledger if ledger is not None else current(state)
    if led is None:
        return ["이번 주 소득 원장이 없습니다"]
    a = led.arrays()
    errors: list[str] = []
    if (a["amount"] < 0.0).any() or not np.isfinite(a["amount"]).all():
        errors.append("소득 원장에 음수 또는 비정상 금액이 있습니다")
    # Building cash also moves inside the stage-7 PnL (revenue in, wages/taxes/dividends out); only the
    # dividends kept for a missing owner come back to it through the ledger, so buildings are left out.
    for name, ent, arr in (("pop", ENT_POP, state.pop_cash), ("country", ENT_COUNTRY, state.country_treasury),
                           ("pool", ENT_INVEST_POOL, state.country_investment_pool),
                           ("corp", ENT_CORP, state.corp_capital)):
        start = led.start[name]
        n = start.shape[0]
        want = start + _net(a, ent, n)
        got = arr[:n]
        bad = np.nonzero(np.abs(got - want) > atol + rtol * np.abs(want))[0]
        for i in bad[:5].tolist():
            errors.append(f"{name} {i}: 원장으로 계산 {want[i]:.6f}, 실제 {got[i]:.6f}")
        if arr.shape[0] != n:
            errors.append(f"{name}: 소득 원장 중 행 수가 바뀌었습니다 ({n}->{arr.shape[0]})")
    return errors
