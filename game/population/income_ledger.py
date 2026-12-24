"""B2 income ledger (design 8.3.38): every stage-7 payment to or from a pop, with payer, payee, amount,
funding source and settlement path. Pop model 2 only (1836 v2); legacy scenarios keep their old path.

Like the movement ledger it is rebuilt every week and never saved or hashed (an audit record, not state).

Row contract (B2-FIX-03 B202-01, B202-04). The ledger is the audit of ONE time span: stage 7, from ``begin`` (its
start balances) to ``close`` (its end balances). Everything it records is kept in the stage-7 frame: the pop and
building rows as they were when stage 7 started, named by ``frame_uid`` (their permanent UIDs). Each payer and
payee that is a pop or a building also carries that UID (``payer_uid`` / ``payee_uid``). Nothing in the frame is
ever rewritten, so a later change of rows (stage 8 appending a cohort or re-using an empty row for a new cohort,
the canonical reordering at the end of the tick, a save layout) cannot move a payment or a start balance to
another entity:

- a UID that existed at stage 7 keeps its start balance, its end balance and every row naming it, also when its
  row is later re-used for a new cohort (the old UID then has no current row: ``retired_uids``);
- a UID created after stage 7 has start balance 0 and no ledger row.

``sync(state)`` (called by game.core.layout whenever rows move) only records the current layout. The dense
columns (``arrays()["payer"]``, ``["payee"]``) and ``start`` / ``end`` / ``bldg_paid`` are then a view of the frame
in the current rows: row i holds the value of the UID now stored in row i (0 for a UID created after stage 7),
and a payment to or from a UID that no longer has a row shows -1 there (its UID column still names it).

The movement ledger (game.population.movement_ledger) audits another time span, the whole tick; the two are
never checked against each other's balances.

Entity types: the owner codes (1 country treasury, 2 pop, 3 corporation) plus 4 building cash and
5 a country's investment pool.

``check()`` rebuilds, from the stage-7 start values and the ledger, the balances of four kinds of entity:
each pop's cash, each country treasury, each investment pool and each corporation's capital. It returns the
ones that do not match: for them there is no payment without a ledger row, no ledger row without a payment and
no money created.

Building cash is NOT checked by ``check()`` (B2-FIX-04 B203-DOC01). Inside stage 7 a building's cash also moves
through its profit and loss, which is not a ledger transfer: its sales revenue comes in (``bldg_revenue``) and
its wages, taxes and dividends go out as ledger rows. So "start + ledger" is not its end balance. The relation
that does hold over ``stage7_accounting_and_dividends``, and that an audit can check on its own, is

    building end cash = building start cash + bldg_revenue + (ledger rows paid to the building
                                                               - ledger rows paid by the building)

Codex B2-AUDIT-03 checked it independently (scripts/boundary_income.py, 52 weeks of 1836, largest residual
4.7e-10); it is not part of ``check()``. Building rows are still recorded here (entity type 4), and their
stage-7 start / end balances are kept in the frame (``start`` / ``end`` "bldg", ``bldg_paid``).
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
# only in the B05/C08 comparison trial (game.economy.fiscal_trial, OFF by default)
ENT_INSURANCE = 6  # a country's insurance fund
PERSONAL_TAX, INSURANCE_PREMIUM, SOCIAL_BENEFIT = 14, 15, 16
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
    PERSONAL_TAX: ("PERSONAL_TAX", "POP 현금(실험 B05)", "s7 POP→지역 소유국 국고"),
    INSURANCE_PREMIUM: ("INSURANCE_PREMIUM", "POP 현금(실험 C08)", "s7 POP→지역 소유국 보험 기금"),
    SOCIAL_BENEFIT: ("SOCIAL_BENEFIT", "국고 또는 보험 기금(실험 C08)", "s7b 국고·보험 기금→POP"),
}


@dataclass
class IncomeLedger:
    week: int = 0
    kind: list[np.ndarray] = field(default_factory=list)
    payer_type: list[np.ndarray] = field(default_factory=list)
    payer: list[np.ndarray] = field(default_factory=list)  # stage-7 frame rows
    payee_type: list[np.ndarray] = field(default_factory=list)
    payee: list[np.ndarray] = field(default_factory=list)  # stage-7 frame rows
    amount: list[np.ndarray] = field(default_factory=list)
    payer_uid: list[np.ndarray] = field(default_factory=list)  # pop / building UID, -1 for other entities
    payee_uid: list[np.ndarray] = field(default_factory=list)
    frame_uid: dict[str, np.ndarray] = field(default_factory=dict)  # "pop" / "bldg" UIDs at stage-7 start
    frame_start: dict[str, np.ndarray] = field(default_factory=dict)  # balances at stage-7 start (frame rows)
    frame_end: dict[str, np.ndarray] | None = None  # balances at stage-7 end (close)
    frame_bldg_paid: dict[str, np.ndarray] | None = None
    close_errors: list[str] = field(default_factory=list)
    _now_uid: dict[str, np.ndarray] | None = None  # current layout when it is not the stage-7 frame
    _cache: dict = field(default_factory=dict)

    # --- recording (stage 7, frame rows) ----------------------------------------------------------------
    def _uids(self, etype: np.ndarray, idx: np.ndarray) -> np.ndarray:
        out = np.full(idx.shape[0], -1, dtype=np.int64)
        for ent, group in ((ENT_POP, "pop"), (ENT_BUILDING, "bldg")):
            fu = self.frame_uid.get(group)
            m = etype == ent
            if fu is None or not m.any():
                continue
            rows = idx[m]
            if (rows < 0).any() or (rows >= fu.shape[0]).any():
                raise IndexError(f"income ledger: {group} row outside the stage-7 frame ({fu.shape[0]} rows)")
            out[m] = fu[rows]
        return out

    def add(self, kind, payer_type, payer, payee_type, payee, amount) -> None:
        amount = np.asarray(amount, dtype=np.float64).reshape(-1)
        keep = amount != 0.0
        if not keep.any():
            return
        n = amount.shape[0]

        def col(v, dt):
            a = np.asarray(v, dtype=dt).reshape(-1)
            return (np.full(n, a[0], dtype=dt) if a.shape[0] == 1 else a)[keep]

        pt, pr, et, er = col(payer_type, np.int8), col(payer, np.int64), col(payee_type, np.int8), col(payee, np.int64)
        self.kind.append(col(kind, np.int8))
        self.payer_type.append(pt)
        self.payer.append(pr)
        self.payee_type.append(et)
        self.payee.append(er)
        self.amount.append(amount[keep])
        self.payer_uid.append(self._uids(pt, pr))
        self.payee_uid.append(self._uids(et, er))
        self._cache.clear()

    # --- layout -----------------------------------------------------------------------------------------
    def sync(self, state) -> None:
        """Record the current pop / building layout (rows moved, appended or re-used since stage 7)."""
        now = {"pop": np.asarray(state.pop_uid, dtype=np.int64).copy(),
               "bldg": np.asarray(state.bldg_uid, dtype=np.int64).copy()}
        same = all(g in self.frame_uid and np.array_equal(now[g], self.frame_uid[g]) for g in now)
        self._now_uid = None if same else now
        self._cache.clear()

    def _pos(self, group: str) -> np.ndarray | None:
        """Current row of every frame row's UID (-1: the UID has no row now); None while the layout is the frame."""
        if self._now_uid is None or group not in self.frame_uid:
            return None
        key = ("pos", group)
        if key not in self._cache:
            self._cache[key] = rows_of_uids(self._now_uid[group], self.frame_uid[group])
        return self._cache[key]

    def _view(self, arr: np.ndarray, group: str) -> np.ndarray:
        pos = self._pos(group)
        if pos is None:
            return arr
        out = np.zeros(self._now_uid[group].shape[0], dtype=arr.dtype)
        ok = pos >= 0
        out[pos[ok]] = arr[ok]
        return out

    def _views(self, d: dict[str, np.ndarray] | None, groups: dict[str, str]) -> dict[str, np.ndarray] | None:
        if d is None:
            return None
        return {k: (self._view(v, groups[k]) if k in groups else v) for k, v in d.items()}

    @property
    def start(self) -> dict[str, np.ndarray]:
        """Stage-7 start balances; "pop" / "bldg" in the current rows (0 for a UID created after stage 7)."""
        if "start" not in self._cache:
            self._cache["start"] = self._views(self.frame_start, {"pop": "pop", "bldg": "bldg"})
        return self._cache["start"]

    @property
    def end(self) -> dict[str, np.ndarray] | None:
        """Stage-7 end balances (after close), in the current rows like ``start``."""
        if "end" not in self._cache:
            self._cache["end"] = self._views(self.frame_end, {"pop": "pop", "bldg": "bldg"})
        return self._cache["end"]

    @property
    def bldg_paid(self) -> dict[str, np.ndarray] | None:
        """Stage-7 building payouts (wages, taxes, dividends) in the current building rows."""
        if "bldg_paid" not in self._cache:
            d = self.frame_bldg_paid
            self._cache["bldg_paid"] = None if d is None else {k: self._view(v, "bldg") for k, v in d.items()}
        return self._cache["bldg_paid"]

    @bldg_paid.setter
    def bldg_paid(self, value: dict[str, np.ndarray]) -> None:
        self.frame_bldg_paid = {k: np.asarray(v).copy() for k, v in value.items()}
        self._cache.pop("bldg_paid", None)

    @property
    def closed(self) -> bool:
        return self.frame_end is not None

    def retired_uids(self, group: str = "pop") -> np.ndarray:
        """Stage-7 UIDs that no longer have a row (their row was re-used for a new cohort)."""
        pos = self._pos(group)
        if pos is None:
            return np.zeros(0, dtype=np.int64)
        return self.frame_uid[group][pos < 0]

    # --- reading ----------------------------------------------------------------------------------------
    def frame_arrays(self) -> dict[str, np.ndarray]:
        """The recorded rows exactly as written in stage 7 (payer / payee are stage-7 frame rows)."""
        if "frame" not in self._cache:
            def cat(parts, dt):
                return np.concatenate(parts).astype(dt) if parts else np.zeros(0, dtype=dt)

            self._cache["frame"] = {
                "kind": cat(self.kind, np.int8), "payer_type": cat(self.payer_type, np.int8),
                "payer": cat(self.payer, np.int64), "payee_type": cat(self.payee_type, np.int8),
                "payee": cat(self.payee, np.int64), "amount": cat(self.amount, np.float64),
                "payer_uid": cat(self.payer_uid, np.int64), "payee_uid": cat(self.payee_uid, np.int64)}
        return self._cache["frame"]

    def arrays(self) -> dict[str, np.ndarray]:
        """Ledger rows with payer / payee in the CURRENT rows (-1: the UID no longer has a row); the UID
        columns name the entity either way."""
        a = dict(self.frame_arrays())
        for col, tcol in (("payer", "payer_type"), ("payee", "payee_type")):
            idx = a[col]
            for ent, group in ((ENT_POP, "pop"), (ENT_BUILDING, "bldg")):
                pos = self._pos(group)
                if pos is None:
                    continue
                m = a[tcol] == ent
                if m.any():
                    idx = idx.copy() if idx is a[col] else idx
                    idx[m] = pos[a[col][m]]
            a[col] = idx
        return a

    def totals(self) -> dict[str, float]:
        a = self.frame_arrays()
        return {KINDS[int(k)][0]: float(a["amount"][a["kind"] == k].sum()) for k in np.unique(a["kind"]).tolist()}

    def received_by_pop(self, n_pops: int, kinds: tuple[int, ...] | None = None) -> np.ndarray:
        """Amount received per CURRENT pop row (payments to a UID without a row are not in it)."""
        a = self.arrays()
        m = (a["payee_type"] == ENT_POP) & (a["payee"] >= 0)
        if kinds is not None:
            m &= np.isin(a["kind"], kinds)
        return np.bincount(a["payee"][m], weights=a["amount"][m], minlength=n_pops)

    def net_by_uid(self, ent: int = ENT_POP) -> dict[int, float]:
        """Net stage-7 change per pop (or building) UID: received minus paid."""
        a = self.frame_arrays()
        out: dict[int, float] = {}
        for ucol, tcol, sign in (("payee_uid", "payee_type", 1.0), ("payer_uid", "payer_type", -1.0)):
            m = a[tcol] == ent
            for u, x in zip(a[ucol][m].tolist(), a["amount"][m].tolist()):
                out[u] = out.get(u, 0.0) + sign * x
        return out


def rows_of_uids(now_uid: np.ndarray, uids: np.ndarray) -> np.ndarray:
    """Row of each UID in the layout ``now_uid`` (-1 where the UID has no row)."""
    now_uid = np.asarray(now_uid, dtype=np.int64)
    uids = np.asarray(uids, dtype=np.int64)
    if now_uid.shape[0] == 0:
        return np.full(uids.shape[0], -1, dtype=np.int64)
    order = np.argsort(now_uid, kind="stable")
    srt = now_uid[order]
    i = np.searchsorted(srt, uids)
    i_c = np.minimum(i, srt.shape[0] - 1)
    found = (i < srt.shape[0]) & (srt[i_c] == uids)
    return np.where(found, order[i_c], -1).astype(np.int64)


def _balances(state) -> dict[str, np.ndarray]:
    return {"pop": state.pop_cash.copy(), "country": state.country_treasury.copy(),
            "pool": state.country_investment_pool.copy(), "corp": state.corp_capital.copy(),
            "bldg": state.bldg_cash_reserve.copy()}


def begin(state, week: int) -> IncomeLedger:
    """Start this week's income ledger: the stage-7 frame (row UIDs) and its start balances."""
    led = IncomeLedger(week=int(week))
    led.frame_uid = {"pop": np.asarray(state.pop_uid, dtype=np.int64).copy(),
                     "bldg": np.asarray(state.bldg_uid, dtype=np.int64).copy()}
    led.frame_start = _balances(state)
    object.__setattr__(state, "_income_ledger", led)
    return led


def close(state, ledger: IncomeLedger | None = None) -> None:
    """End of stage 7: record the end balances the ledger is checked against (stage 8 may move cash and rows
    afterwards; that is the movement ledger's span, not this one)."""
    led = ledger if ledger is not None else current(state)
    if led is None:
        return
    for g in ("pop", "bldg"):
        if not np.array_equal(np.asarray(getattr(state, f"{g}_uid")), led.frame_uid.get(g)):
            led.close_errors.append(f"{g}: 7단계 중에 행 배치가 바뀌었습니다")
    led.frame_end = _balances(state)
    led._cache.clear()


def current(state) -> IncomeLedger | None:
    return getattr(state, "_income_ledger", None)


def _net(a: dict[str, np.ndarray], ent: int, n: int) -> np.ndarray:
    inc = a["payee_type"] == ent
    out = a["payer_type"] == ent
    return (np.bincount(a["payee"][inc], weights=a["amount"][inc], minlength=n)[:n]
            - np.bincount(a["payer"][out], weights=a["amount"][out], minlength=n)[:n])


def check(state, ledger: IncomeLedger | None = None, rtol: float = 1e-9, atol: float = 1e-6) -> list[str]:
    """Entities whose stage-7 balance change is not what the ledger says.

    Checked in the stage-7 frame: start (``begin``) + ledger == end (``close``). Before ``close`` (a caller
    running stage-7 parts by hand) the end is the state's current balances, which must still be in the frame
    layout. Later row changes (stage 8, reordering) cannot affect the result."""
    led = ledger if ledger is not None else current(state)
    if led is None:
        return ["이번 주 소득 원장이 없습니다"]
    a = led.frame_arrays()
    errors: list[str] = list(led.close_errors)
    if (a["amount"] < 0.0).any() or not np.isfinite(a["amount"]).all():
        errors.append("소득 원장에 음수 또는 비정상 금액이 있습니다")
    if led.frame_end is not None:
        ends = led.frame_end
    else:
        for g in ("pop", "bldg"):
            if not np.array_equal(np.asarray(getattr(state, f"{g}_uid")), led.frame_uid.get(g)):
                errors.append(f"{g}: 원장을 닫기 전에 행 배치가 바뀌었습니다")
        ends = _balances(state)
    # Building cash also moves inside the stage-7 PnL (revenue in, wages/taxes/dividends out); only the
    # dividends kept for a missing owner come back to it through the ledger, so buildings are left out.
    for name, ent in (("pop", ENT_POP), ("country", ENT_COUNTRY), ("pool", ENT_INVEST_POOL), ("corp", ENT_CORP)):
        start = led.frame_start[name]
        n = start.shape[0]
        want = start + _net(a, ent, n)
        arr = ends[name]
        got = arr[:n]
        if got.shape[0] == n:
            bad = np.nonzero(np.abs(got - want) > atol + rtol * np.abs(want))[0]
            fu = led.frame_uid.get(name)
            for i in bad[:5].tolist():
                who = f"{name} {i}" + (f" (UID {int(fu[i])})" if fu is not None else "")
                errors.append(f"{who}: 원장으로 계산 {want[i]:.6f}, 실제 {got[i]:.6f}")
        if arr.shape[0] != n:
            errors.append(f"{name}: 소득 원장 중 행 수가 바뀌었습니다 ({n}->{arr.shape[0]})")
    return errors
