"""ETS-M5B-B05-C08-R1: comparison trial of tax systems (law B05) and social security (law C08). OFF by default.

An experiment, not an adopted policy. It is switched on only by handing a fixture to ``SimulationCore.load_scenario``
(``fiscal_trial={...}``); there is no environment flag and no screen. OFF, ``SimState.m5b_fiscal`` is an empty dict:
nothing is computed, saved or hashed. The laws in ``country_laws`` are never changed: what the fixture sets is an
override recorded in the trial's own block, per country (permanent UID).

One week, inside stage 7, after wages, dividends and public pay reached the cohorts (all money moves are transfers
between accounts ``total_system_money`` counts, and rows of the income ledger where the game keeps one):

1. ``collect``: insurance premiums, then the B05 tax, from cohort cash to the insurance fund / the treasury.
   * The base is this week's actual income: wages, public pay and dividends received. Never cash held.
   * Dividends already bore the facility profit tax. They enter with that tax added back and the tax is credited, so profit
     is taxed once, up to the personal rate; the 30 % that goes to the investment pool is no income of the cohort. A premium
     is deducted before tax. Public transfers and benefits are not taxed.
   * Nothing is taken beyond the cash there is. What could not be collected is reported, it is no debt.
2. ``pay``: C08 benefits. Poor relief, the universal floor and the UBI replace the automatic public transfer (stage 7b) in that
   country and get exactly the money that transfer may spend: PUBLIC_SPEND_RATE of the treasury above the upkeep reserve.
   Insurance pays from its fund only and the automatic transfer goes on beside it. Pro rata when short, the rest is reported.

Not in the data, so not filled in: land values or a cadastre (land tax: HOLD unless a fixture brings a synthetic cadastre),
ages (the UBI counts residents), contributions before the trial (insurance starts at zero, per cohort UID), and how many people
one official can serve (only their presence in the region is checked unless a fixture gives a synthetic number).
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import numpy as np

from game.core.constants import OWNER_POP, PROF_BUREAUCRAT, PROF_UNEMPLOYED, TIER_LIFE_SUPPORT, TIER_POWER, TIER_RADIATOR
from game.economy import accounting as acc
from game.population import income_ledger as IL

VERSION = 1
EXPERIMENT_SAVE_FORMAT = 5305  # never a normal format number
EXPERIMENT_TAG = "ets.experiment.m5b.fiscal_trial"
CONTEXT_KIND = "m5b_fiscal"
BASE_FORMAT = 6
SCENARIOS = ("scenario_1836", "scenario_2035")
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power", "m5c_delivery",
                "m46_resources")

# B05 (registry option ids) and C08
POLL, LAND, PROPORTIONAL, PROGRESSIVE = "law.b05_poll_tax", "law.b05_land_tax", "law.b05_proportional_income", "law.b05_progressive_income"
NONE, RELIEF, INSURANCE, UNIVERSAL, UBI = ("law.c08_none", "law.c08_poor_relief", "law.c08_worker_insurance", "law.c08_universal",
                                           "law.c08_ubi")
TREASURY_SCHEMES = (RELIEF, UNIVERSAL, UBI)  # paid from the automatic transfer's money, in its place

# Income tax rates (the highest rate of the system) the user approved for the trial, by B01 value, and with a universal floor.
RATE_RANGE = {0: (0.0, 0.25), 1: (0.05, 0.25), 2: (0.10, 0.50), 3: (0.15, 0.60), 4: (0.0, 0.60)}
UNIVERSAL_RATE_RANGE = (0.15, 0.50)

# TODO(balance): trial numbers, no design values. A fixture may replace each of them.
DEFAULTS = {
    "poll_per_head": 0.06,  # money per resident and week; about 15 % of the mean 1836 income of week 1
    "rate": 0.15,  # proportional
    "bands": [[0.0, 0.0], [1.0, 0.15], [3.0, 0.25]],  # progressive: from (country mean basket cost per head) x ..., marginal rate
    "premium_rate": 0.05,  # of wages
    "replacement": 0.5,  # insurance: share of the lost wage paid
    "min_weeks": 26,  # insurance: weeks with a premium before a benefit
    "reference_weeks": 52,  # insurance: how slowly the insured wage follows the actual one
    "floor": 1.0,  # universal floor per head / country mean basket cost per head
    "ubi": 0.5,  # UBI per head / the same
}
RULE_KEYS = {"b05", "c08", "officials", "people_per_official", "b01_assumed", "cadastre", "land_rate", *DEFAULTS}

MSG_NEEDS = "조세·사회보장 비교 실험 저장입니다. 같은 실험 설정으로 시작한 게임에서만 열 수 있습니다(현재 게임은 그대로)"
MSG_PLAIN = "조세·사회보장 비교 실험 표시(m5b_fiscal)가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"


class FiscalTrialError(ValueError):
    """The fixture cannot run here, or a saved block is damaged."""


# ------------------------------------------------------------------------------------------------ fixture
def _num(x, low: float, high: float) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and np.isfinite(x) and low <= x <= high


def _law(state, c: int, code: str) -> int:
    from game.politics.registry import registry

    slot = registry().category(code).slot
    return int(state.country_laws[c, slot]) if state.country_laws.shape[1] > slot else -1


def _rule(state, c: int, code: str, raw: dict) -> dict:
    """The complete rule of one country, or FiscalTrialError."""
    if not isinstance(raw, dict) or set(raw) - RULE_KEYS:
        raise FiscalTrialError(f"{code}: 알 수 없는 항목 {sorted(set(raw) - RULE_KEYS) if isinstance(raw, dict) else raw!r}")
    r = {"b05": None, "c08": None, "officials": "present", "people_per_official": None, "b01_assumed": None, "cadastre": None,
         "land_rate": None, **copy.deepcopy(DEFAULTS), **copy.deepcopy(raw)}
    if r["b05"] not in (None, POLL, LAND, PROPORTIONAL, PROGRESSIVE) or r["c08"] not in (None, NONE, *TREASURY_SCHEMES, INSURANCE):
        raise FiscalTrialError(f"{code}: 알 수 없는 법안 {r['b05']!r} / {r['c08']!r}")
    if r["officials"] not in ("present", "not_checked"):
        raise FiscalTrialError(f"{code}: officials는 present 또는 not_checked입니다")
    ok = (_num(r["poll_per_head"], 0, 1e6) and _num(r["rate"], 0, 1) and _num(r["premium_rate"], 0, 0.5) and _num(r["replacement"], 0, 1)
          and _num(r["min_weeks"], 0, 1e4) and _num(r["reference_weeks"], 1, 1e4) and _num(r["floor"], 0, 10) and _num(r["ubi"], 0, 10)
          and (r["people_per_official"] is None or _num(r["people_per_official"], 0, 1e9)))
    b = r["bands"]
    ok = (ok and isinstance(b, list) and bool(b) and all(isinstance(x, (list, tuple)) and len(x) == 2 and _num(x[0], 0, 1e6) and _num(x[1], 0, 1) for x in b))
    if not ok or b[0][0] != 0 or any(x[0] >= y[0] or x[1] > y[1] for x, y in zip(b, b[1:])):
        raise FiscalTrialError(f"{code}: 세율·지급 수치가 맞지 않습니다")
    r["bands"] = [[float(x), float(y)] for x, y in b]
    if (r["cadastre"] is None) != (r["land_rate"] is None) or (r["cadastre"] is not None and r["b05"] != LAND):
        raise FiscalTrialError(f"{code}: 토지 대장과 단위 세액은 토지세와 함께 둘 다 있어야 합니다")
    if r["cadastre"] is not None:
        if not isinstance(r["cadastre"], dict) or not _num(r["land_rate"], 0, 1e9) or not all(_num(v, 0, 1e12) for v in r["cadastre"].values()):
            raise FiscalTrialError(f"{code}: 합성 토지 대장이 맞지 않습니다")
        r["cadastre"] = {str(int(k)): float(v) for k, v in sorted(r["cadastre"].items(), key=lambda kv: int(kv[0]))}
    if r["b05"] in (PROPORTIONAL, PROGRESSIVE):
        b01 = _law(state, c, "B01")
        if b01 < 0:
            b01 = r["b01_assumed"]
            if b01 not in RATE_RANGE:
                raise FiscalTrialError(f"{code}: 경제 체제(B01)가 정해지지 않은 나라입니다. b01_assumed로 가정을 밝혀야 합니다")
        elif r["b01_assumed"] is not None:
            raise FiscalTrialError(f"{code}: 경제 체제(B01)가 이미 있어 가정할 수 없습니다")
        low, high = RATE_RANGE[b01]
        if r["c08"] == UNIVERSAL:
            low, high = max(low, UNIVERSAL_RATE_RANGE[0]), min(high, UNIVERSAL_RATE_RANGE[1])
        top = r["rate"] if r["b05"] == PROPORTIONAL else b[-1][1]
        if not low - 1e-12 <= top <= high + 1e-12:
            raise FiscalTrialError(f"{code}: 최고 세율 {top:.0%}가 승인된 범위 {low:.0%}~{high:.0%} 밖입니다")
    return r


def maybe_enable(state, fixture: dict | None, scenario_id: str) -> None:
    """Loader hook. ``fixture``: {"all": rule, <country code>: rule, ...}; None = OFF."""
    if fixture is None:
        return
    if scenario_id not in SCENARIOS:
        raise FiscalTrialError(f"조세·사회보장 비교 실험은 1836과 2035에서만 켤 수 있습니다(현재 {scenario_id or '?'})")
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        raise FiscalTrialError("조세·사회보장 비교 실험은 다른 시험 설정과 함께 켤 수 없습니다")
    codes = state.country_code_to_idx
    if not isinstance(fixture, dict) or not fixture or set(fixture) - {"all", *codes}:
        raise FiscalTrialError("실험 설정에 알 수 없는 나라가 있거나 비어 있습니다")
    rules = {}
    for code, c in sorted(codes.items(), key=lambda kv: kv[1]):
        if code in fixture or "all" in fixture:
            rules[str(int(state.country_uid[c]))] = _rule(state, c, code, fixture.get(code, fixture.get("all")))
    state.m5b_fiscal = {"version": VERSION, "scenario_id": scenario_id, "rules": rules, "fund": {}, "insured": {"uid": [], "weeks": [], "wage": []}}


def is_on(state) -> bool:
    return bool(getattr(state, "m5b_fiscal", None))


def _rules_by_row(state) -> dict[int, dict]:
    """Country row -> rule. A country founded during the game has no rule and stays as it is today."""
    rules = state.m5b_fiscal["rules"]
    return {c: rules[str(u)] for c, u in enumerate(state.country_uid.tolist()) if str(u) in rules}


# ------------------------------------------------------------------------------------------------ this week's income
class Week:
    """What the week did, for reports; an audit record like the income ledger, never saved or hashed."""

    def __init__(self, state):
        n_p, n_c = int(state.pop_id.shape[0]), int(state.country_id.shape[0])
        self.week = int(state.current_week)
        self.uid, self.size = state.pop_uid.copy(), np.maximum(state.pop_size, 0).astype(np.float64)  # as they were in stage 7
        for k in ("wage", "public", "dividend", "credit", "tax", "tax_due", "premium", "benefit", "benefit_due"):
            setattr(self, k, np.zeros(n_p))
        # by country: due - done, split by why
        self.unpaid = {k: np.zeros(n_c) for k in ("tax_no_cash", "tax_no_officials", "benefit_no_money", "benefit_no_officials")}
        self.hold = [False] * n_c  # a land tax without a cadastre: nothing is levied


def before_income(state) -> tuple[np.ndarray, np.ndarray]:
    return state.pop_cash.copy(), state.bldg_cash_reserve.copy()


def _income(state, w: Week, before: tuple[np.ndarray, np.ndarray]) -> None:
    n_p = int(state.pop_id.shape[0])
    led = IL.current(state)
    v2 = int(state.pop_model_version) == 2
    if v2:
        a = led.frame_arrays()
        to_pop = a["payee_type"] == IL.ENT_POP

        def got(*kinds):
            m = to_pop & np.isin(a["kind"], kinds)
            return np.bincount(a["payee"][m], weights=a["amount"][m], minlength=n_p)

        w.wage, w.dividend = got(IL.WAGE), got(IL.DIVIDEND)
        w.public = got(IL.ADMIN_SALARY, IL.MILITARY_PAY, IL.EDUCATION_PAY, IL.RELIGION_PUBLIC)
        paid = led.frame_bldg_paid["dividends"]
    else:  # no ledger: what stage 7 did to each building's and cohort's cash
        paid = np.maximum(0.0, before[1] + state.bldg_revenue - state.bldg_wages_paid - state.bldg_taxes_paid - state.bldg_cash_reserve)
        paid = np.where((state.bldg_wages_paid > 0) | (state.bldg_taxes_paid > 0), paid, 0.0)
        paid[paid < 1e-6] = 0.0  # rounding of the subtraction
    owner = state.bldg_owner_entity_id
    row = (owner & np.int64(0xFFFFFFFF)).astype(np.int64)
    mine = (((owner >> np.int64(56)) & np.int64(0xFF)) == OWNER_POP) & (row < n_p) & (paid > 0.0)
    if not v2:
        w.dividend = np.bincount(row[mine], weights=0.7 * paid[mine], minlength=n_p)
        w.wage = np.maximum(0.0, state.pop_cash - before[0] - w.dividend)
        w.wage[(state.pop_size <= 0) | (state.pop_profession == PROF_UNEMPLOYED)] = 0.0
    # the profit tax behind one unit of after-tax profit, on the 70 % the owner received
    net = state.bldg_revenue - state.bldg_input_cost - state.bldg_wages_paid - state.bldg_taxes_paid
    share = np.where(net > 0.0, state.bldg_taxes_paid / np.where(net > 0.0, net, 1.0), 0.0)
    w.credit = np.bincount(row[mine], weights=0.7 * paid[mine] * share[mine], minlength=n_p)


def _coverage(state, rule: dict, own: np.ndarray, c: int) -> np.ndarray:
    """Share of each cohort's due the officials of its region can handle."""
    if rule["officials"] == "not_checked":
        return np.ones(own.shape[0])
    n_r = int(state.region_id.shape[0])
    size = np.maximum(state.pop_size, 0).astype(np.float64)
    staff = np.bincount(state.pop_region_id, weights=size * (state.pop_profession == PROF_BUREAUCRAT), minlength=n_r)
    if rule["people_per_official"] is None:
        cov = (staff > 0).astype(np.float64)
    else:
        people = np.bincount(state.pop_region_id, weights=size, minlength=n_r)
        cov = np.minimum(1.0, staff * float(rule["people_per_official"]) / np.maximum(people, 1.0))
    return cov[state.pop_region_id]


def _mean_basket(state, m: np.ndarray) -> float:
    """The country's mean basket cost per head: the common yardstick of bands, floor and UBI."""
    return float(np.sum(state.pop_basket_target_cost[m])) / max(1.0, float(np.sum(state.pop_size[m])))


def _tax_due(state, rule: dict, w: Week, m: np.ndarray, c: int) -> np.ndarray:
    due = np.zeros(m.shape[0])
    size = state.pop_size[m].astype(np.float64)
    if rule["b05"] == POLL:
        due[m] = rule["poll_per_head"] * size
    elif rule["b05"] == LAND:
        if rule["cadastre"] is None:
            w.hold[c] = True
        else:
            units = rule["cadastre"]
            due[m] = [rule["land_rate"] * units.get(str(u), 0.0) for u in state.pop_uid[m].tolist()]
    elif rule["b05"] in (PROPORTIONAL, PROGRESSIVE):
        base = (w.wage + w.public + w.dividend + w.credit - w.premium)[m]
        if rule["b05"] == PROPORTIONAL:
            gross = rule["rate"] * base
        else:
            unit, head, gross, last = _mean_basket(state, m), base / size, np.zeros(size.shape[0]), 0.0
            for start, rate in rule["bands"]:
                gross += (rate - last) * np.maximum(0.0, head - start * unit) * size
                last = rate
        due[m] = np.maximum(0.0, gross - w.credit[m])
    return due


# ------------------------------------------------------------------------------------------------ stage 7
def _by_country(state, own: np.ndarray, x: np.ndarray) -> np.ndarray:
    ok = own >= 0
    return np.bincount(own[ok], weights=x[ok], minlength=int(state.country_id.shape[0]))


def collect(state, before: tuple[np.ndarray, np.ndarray]) -> None:
    w = Week(state)
    object.__setattr__(state, "_fiscal_week", w)
    _income(state, w, before)
    own, led = state.region_owner_country_id[state.pop_region_id].astype(np.int64), IL.current(state)
    fund = state.m5b_fiscal["fund"]
    for c, rule in _rules_by_row(state).items():
        m = (own == c) & (state.pop_size > 0)
        if not m.any():
            continue
        cov = _coverage(state, rule, own, c)
        if rule["c08"] == INSURANCE:
            due = np.where(m, rule["premium_rate"] * w.wage, 0.0)
            pay = np.minimum(due * cov, np.maximum(0.0, state.pop_cash))
            w.premium += pay
            state.pop_cash -= pay
            uid = str(int(state.country_uid[c]))
            fund[uid] = fund.get(uid, 0.0) + float(np.sum(pay))
            if led is not None:
                p = np.nonzero(pay)[0]
                led.add(IL.INSURANCE_PREMIUM, IL.ENT_POP, p, IL.ENT_INSURANCE, np.full(p.size, c), pay[p])
        if rule["b05"] is None:
            continue
        due = _tax_due(state, rule, w, m, c)
        reach = due * cov
        tax = np.minimum(reach, np.maximum(0.0, state.pop_cash))
        w.tax_due += due
        w.tax += tax
        w.unpaid["tax_no_officials"][c] = np.sum(due - reach)
        w.unpaid["tax_no_cash"][c] = np.sum(reach - tax)
        state.pop_cash -= tax
        state.country_treasury[c] += np.sum(tax)
        if led is not None:
            p = np.nonzero(tax)[0]
            led.add(IL.PERSONAL_TAX, IL.ENT_POP, p, IL.ENT_COUNTRY, np.full(p.size, c), tax[p])


def _upkeep(state) -> np.ndarray:
    """Weekly infrastructure upkeep of each treasury, the same sum the automatic transfer keeps back."""
    out = np.zeros(int(state.country_id.shape[0]))
    on = (state.bldg_is_bankrupt == 0) & (state.bldg_level > 0) & (state.bldg_efficiency > 0) \
        & np.isin(state.bldg_tier, (TIER_POWER, TIER_RADIATOR, TIER_LIFE_SUPPORT))
    for b in np.nonzero(on)[0].tolist():
        r = int(state.bldg_region_id[b])
        c, tier, eff = int(state.region_owner_country_id[r]), state.bldg_tier[b], float(state.bldg_efficiency[b])
        if c < 0:
            continue
        if state.region_has_atmosphere[r] == 0:
            out[c] += acc.space_upkeep_contract_value(b, r, tier, eff, state.bldg_level, state.bldg_employment_ratio, state.bldg_out_good_ids,
                                                      state.bldg_out_qty_per_lvl, state.region_local_goods)
        elif tier == TIER_POWER:
            out[c] += acc.earth_grid_contract_value(b, eff, state.bldg_level, state.bldg_employment_ratio)
    return out


def _insurance(state, rule: dict, w: Week, m: np.ndarray, c: int) -> np.ndarray:
    """Benefit due for wages below the cohort's own insured wage; then this week's premium week is written down."""
    d = state.m5b_fiscal["insured"]
    known = {u: (k, x) for u, k, x in zip(d["uid"], d["weeks"], d["wage"])}
    due = np.zeros(m.shape[0])
    alpha = 1.0 / float(rule["reference_weeks"])
    for p in np.nonzero(m)[0].tolist():
        u, head = int(state.pop_uid[p]), float(w.wage[p]) / float(state.pop_size[p])
        weeks, ref = known.get(u, (0, head))
        if weeks >= rule["min_weeks"] and head < ref:
            due[p] = rule["replacement"] * (ref - head) * float(state.pop_size[p])
        if w.premium[p] > 0.0:
            known[u] = (weeks + 1, ref + alpha * (head - ref) if weeks else head)
    alive = set(state.pop_uid[state.pop_size > 0].tolist())
    rows = sorted((u, k, x) for u, (k, x) in known.items() if u in alive)
    state.m5b_fiscal["insured"] = {"uid": [r[0] for r in rows], "weeks": [r[1] for r in rows], "wage": [r[2] for r in rows]}
    return due


def pay(state) -> np.ndarray:
    """C08 benefits; returns the countries whose automatic transfer (stage 7b) the scheme replaces."""
    w: Week = state._fiscal_week
    own, led = state.region_owner_country_id[state.pop_region_id].astype(np.int64), IL.current(state)
    replaced = np.zeros(int(state.country_id.shape[0]), dtype=bool)
    upkeep = None
    for c, rule in _rules_by_row(state).items():
        if rule["c08"] in (None, NONE):
            continue
        replaced[c] = rule["c08"] in TREASURY_SCHEMES
        m = (own == c) & (state.pop_size > 0)
        if not m.any():
            continue
        size, basket = state.pop_size.astype(np.float64), state.pop_basket_target_cost
        net = w.wage + w.public + w.dividend - w.premium - w.tax
        unit = _mean_basket(state, m)
        if rule["c08"] == RELIEF:  # the income gap of cohorts that also hold less than the automatic transfer's cash target
            due = np.minimum(basket - net, acc.PUBLIC_CASH_TARGET_WEEKS * basket - state.pop_cash)
        elif rule["c08"] == UNIVERSAL:
            due = rule["floor"] * unit * size - net
        elif rule["c08"] == UBI:
            due = rule["ubi"] * unit * size
        else:
            due = _insurance(state, rule, w, m, c)
        due = np.where(m, np.maximum(0.0, due), 0.0)
        reach = due * _coverage(state, rule, own, c)
        want = float(np.sum(reach))
        uid = str(int(state.country_uid[c]))
        if rule["c08"] == INSURANCE:
            money = state.m5b_fiscal["fund"].get(uid, 0.0)
        else:
            upkeep = _upkeep(state) if upkeep is None else upkeep
            money = acc.PUBLIC_SPEND_RATE * (float(state.country_treasury[c]) - acc.PUBLIC_RESERVE_WEEKS * float(upkeep[c]))
        paid = reach * (min(1.0, max(0.0, money) / want) if want > 0.0 else 0.0)
        total = float(np.sum(paid))
        if rule["c08"] == INSURANCE:
            total = min(total, money)  # the fund never goes below zero through rounding
            state.m5b_fiscal["fund"][uid] = money - total
        else:
            state.country_treasury[c] -= total
        state.pop_cash += paid
        w.benefit += paid
        w.benefit_due += due
        w.unpaid["benefit_no_officials"][c] = np.sum(due - reach)
        w.unpaid["benefit_no_money"][c] = want - total
        if led is not None:
            p = np.nonzero(paid)[0]
            payer = IL.ENT_INSURANCE if rule["c08"] == INSURANCE else IL.ENT_COUNTRY
            led.add(IL.SOCIAL_BENEFIT, payer, np.full(p.size, c), IL.ENT_POP, p, paid[p])
    return replaced


def fund_money(state) -> float:
    return float(sum(state.m5b_fiscal["fund"].values()))


# ------------------------------------------------------------------------------------------------ hash, save
def _canonical(d: Any) -> bytes:
    return json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8")


def hash_update(h, state) -> None:
    h.update(b"m5b_fiscal")
    h.update(_canonical(state.m5b_fiscal))


def rules_digest(state) -> str:
    return hashlib.sha256(_canonical(state.m5b_fiscal["rules"])).hexdigest()


def encode(state) -> dict:
    return copy.deepcopy(state.m5b_fiscal)


def decode(raw: Any, state) -> dict:
    """The block of a save, every rule checked again like a fixture."""
    if not isinstance(raw, dict) or set(raw) != {"version", "scenario_id", "rules", "fund", "insured"} or raw["version"] != VERSION \
            or raw["scenario_id"] not in SCENARIOS:
        raise FiscalTrialError("블록의 판/시나리오 표시가 맞지 않습니다")
    row = {str(u): c for c, u in enumerate(state.country_uid.tolist())}
    for uid, rule in raw["rules"].items():
        if uid not in row or rule != _rule(state, row[uid], uid, rule):
            raise FiscalTrialError(f"나라 UID {uid}의 설정이 맞지 않습니다")
    if any(u not in raw["rules"] or not _num(x, 0, 1e300) for u, x in raw["fund"].items()):
        raise FiscalTrialError("보험 기금이 맞지 않습니다")
    ins = raw["insured"]
    if set(ins) != {"uid", "weeks", "wage"} or len({len(v) for v in ins.values()}) != 1 or ins["uid"] != sorted(set(ins["uid"])) \
            or not all(isinstance(k, int) and k > 0 for k in ins["weeks"]) or not all(_num(x, 0, 1e300) for x in ins["wage"]):
        raise FiscalTrialError("보험 가입 기록이 맞지 않습니다")
    return copy.deepcopy(raw)


def context(state):
    from game.core.experiment_save import ExperimentContext

    return ExperimentContext(True, str(state.m5b_fiscal["scenario_id"]), str(state.geo_map_id), CONTEXT_KIND, rules_digest(state))


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st, p = core.state, int(getattr(core, "player_country_id", -1))
    if any(getattr(st, n, None) for n in OTHER_BLOCKS):
        raise SaveLoadError("조세·사회보장 비교 실험이 다른 시험 설정과 함께 들어 있습니다")
    if not 0 <= p < int(st.country_id.shape[0]):
        raise SaveLoadError("조작국이 정해지지 않아 조세·사회보장 비교 실험 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG, "__experiment_version__": VERSION,
            "scenario_id": st.m5b_fiscal["scenario_id"], "geo_map_id": str(st.geo_map_id), "rules_sha256": rules_digest(st),
            "player_uid": int(st.country_uid[p]), "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, int]:
    from game.core.persistence import SaveLoadError

    inner = env.get("state")
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT \
            or env.get("__experiment_version__") != VERSION or not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT \
            or not isinstance(inner.get("m5b_fiscal"), dict) or any(inner.get(n) for n in OTHER_BLOCKS) or not isinstance(env.get("player_uid"), int):
        raise SaveLoadError("조세·사회보장 비교 실험 저장이 손상되었거나 다른 판입니다. 열지 않고 파일도 바꾸지 않습니다")
    want = (env.get("scenario_id"), env.get("geo_map_id"), env.get("rules_sha256"))
    if ctx is None or not ctx.opt_in or ctx.kind != CONTEXT_KIND or (ctx.scenario_id, ctx.geo_map_id, ctx.data_sha256) != want:
        raise SaveLoadError(MSG_NEEDS)
    if hashlib.sha256(_canonical(inner["m5b_fiscal"].get("rules"))).hexdigest() != env["rules_sha256"]:
        raise SaveLoadError("조세·사회보장 비교 실험 저장의 설정이 표지와 다릅니다(손상)")
    return inner, env["player_uid"]


def resolve_player(state, uid: int) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(state.country_uid == uid)[0].tolist()
    if len(rows) != 1:
        raise SaveLoadError(f"조세·사회보장 비교 실험 저장의 조작국 UID {uid}를 찾을 수 없습니다")
    return rows[0]
