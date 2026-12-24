"""ETS-M5B-CIRCULATION-COMPARISON-R1: comparison trial of three links of the money cycle. OFF by default.

An experiment, not an adopted rule. It is switched on only by handing options to ``SimulationCore.load_scenario``
(``circulation_trial={"A": {}, "B": {}, "C": {}}``, any subset); there is no environment flag and no screen. OFF,
``SimState.m5b_circulation`` is an empty dict: nothing is computed, saved or hashed. No money or goods are created: A only
makes fewer goods, B only changes who is taken on and the wage rate, C only moves people with their own cash. Taxes, transfers,
prices, starting data, ownership and construction rules are not touched, and the rules are the same for player and AI.

A  production plan. A facility makes no more than can be used: a stored good, what fits into the region's store after a normal
   week's outflow (the store itself stays full); any other good, what is ordered and exported plus what people need but
   cannot pay, over ``price_margin``. The scale of work falls by ``step`` a week at most, never under ``floor``, and rises
   at once. Staff and wages are not cut. Never planned: space, power, heat and life support, the construction sector,
   facilities with a local service among their outputs, and goods the tier 0-2 facilities burn.
B  jobs and pay. ``hire_payable``: a facility fills a vacancy only when its cash and last week's net sales cover next week's
   whole wage bill (the game laid people off for lack of cash and took them back in the same week). Nobody is dismissed.
   ``wage_recovery``: the game cuts the wage rate in a deficit and raises it only while jobs are open, which they never
   are. Here a rate that was cut comes back by the same step while the facility still keeps a real margin after it, never above the rate
   it started with. Tier 0-2 facilities are left alone.
C  trades. Every ``every`` weeks people without a job in the trade that earns least per head go over to a better paid trade of
   their region, within the game's weekly qualification cap and only until both earn the same. They take their cash along.
   Pop model 2 on Earth only: the older model pays every trade the same per head, so there is nothing to follow.

Building more facilities out of the investment pool is not part of C (HOLD): every order backed by money is already
delivered in full, so there is no demand to build for.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import numpy as np

from game.core.constants import (
    GENERAL_GOOD_END,
    GOOD_COUNT,
    MARKET_GOOD_COUNT,
    PROF_ENGINEER,
    PROF_FARMER,
    PROF_QUAL_MULT,
    PROFESSION_COUNT,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
    TIER_LIFE_SUPPORT,
)
from game.population import income_ledger as IL
from game.population.baskets import BASKET_GOOD_IDS

VERSION = 1
EXPERIMENT_SAVE_FORMAT = 5306  # never a normal format number
EXPERIMENT_TAG = "ets.experiment.m5b.circulation_trial"
CONTEXT_KIND = "m5b_circulation"
BASE_FORMAT = 6
SCENARIOS = ("scenario_1836", "scenario_1957", "scenario_2035")
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power", "m5c_delivery",
                "m46_resources")

# TODO(balance): trial numbers. Each repeats a number the game already uses for the same kind of decision.
DEFAULTS = {
    "A": {"floor": 0.5,  # the existing half-throttle setting (pm.tier3_throttle_50)
          "step": 0.02,  # the existing weekly wage step
          "price_margin": 0.9},  # AI_EXPAND_PRICE_RATIO: the price at which the AI calls a good short
    "B": {"hire_payable": True, "wage_recovery": True, "step": 0.02,
          "margin": 0.15},  # AI_EXPAND_MIN_MARGIN: a "real margin"
    "C": {"every": 4,  # the four weeks of the AI's investment and production decisions (L2)
          "pace": 1.0,  # share of the weekly qualification cap that is used
          "gap": 1.15},  # the existing "15 % better" test of an upgrade
}
_BASKET = [g for g in np.unique(BASKET_GOOD_IDS).tolist() if 0 <= g < GENERAL_GOOD_END]  # what people buy each week
ARRAYS = ("uid", "plan", "rate0", "demand", "outflow")

MSG_NEEDS = "경제 순환 비교 실험 저장입니다. 같은 실험 설정으로 시작한 게임에서만 열 수 있습니다(현재 게임은 그대로)"
MSG_PLAIN = "경제 순환 비교 실험 표시(m5b_circulation)가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_DAMAGED = "경제 순환 비교 실험 저장이 손상되었거나 다른 판입니다. 열지 않고 파일도 바꾸지 않습니다"


class CirculationTrialError(ValueError):
    """The options cannot run here, or a saved block is damaged."""


# ------------------------------------------------------------------------------------------------ switch
def _options(raw: Any, pop_model: int) -> dict:
    if not isinstance(raw, dict) or not raw or set(raw) - set(DEFAULTS):
        raise CirculationTrialError("실험 설정은 A, B, C 가운데 하나 이상이어야 합니다")
    if "C" in raw and pop_model != 2:
        raise CirculationTrialError("C(직종 이동)는 직업별 임금이 나뉘는 인구 모델 2(1836)에서만 켤 수 있습니다")
    out = {}
    for k in sorted(raw):
        given = raw[k]
        if not isinstance(given, dict) or set(given) - set(DEFAULTS[k]):
            raise CirculationTrialError(f"{k}: 알 수 없는 항목입니다")
        o = {**DEFAULTS[k], **given}
        for name, x in o.items():
            low, high = {"floor": (0.1, 1), "step": (0, 1), "price_margin": (0.1, 1), "margin": (0, 1), "every": (1, 520), "gap": (1, 100)}.get(name, (0, 1))
            flag = isinstance(DEFAULTS[k][name], bool)
            if isinstance(x, bool) != flag or not isinstance(x, (int, float)) or not low <= x <= high or (name == "every" and x != int(x)):
                raise CirculationTrialError(f"{k}.{name}: 수치가 맞지 않습니다")
        out[k] = o
    return out


def maybe_enable(state, options: dict | None, scenario_id: str) -> None:
    """Loader hook; None = OFF."""
    if options is None:
        return
    if scenario_id not in SCENARIOS:
        raise CirculationTrialError(f"경제 순환 비교 실험은 1836, 1957, 2035에서만 켤 수 있습니다(현재 {scenario_id or '?'})")
    if any(getattr(state, n, None) for n in OTHER_BLOCKS):
        raise CirculationTrialError("경제 순환 비교 실험은 다른 시험 설정과 함께 켤 수 없습니다")
    n_b = int(state.bldg_id.shape[0])
    state.m5b_circulation = {
        "version": VERSION, "scenario_id": scenario_id, "options": _options(options, int(state.pop_model_version)),
        "uid": state.bldg_uid.astype(np.int64).copy(), "plan": np.ones(n_b), "rate0": state.bldg_wage_rate.astype(np.float64).copy(),
        # what one week could use of each good; inf = not observed yet, nothing is cut
        "demand": np.full((int(state.market_id.shape[0]), MARKET_GOOD_COUNT), np.inf),
        "outflow": np.full((int(state.region_id.shape[0]), STOCKPILE_COUNT), np.inf),
    }


def _align(state) -> dict:
    """The block with its building rows in the state's present order; a new facility starts at full work and its own rate."""
    blk = state.m5b_circulation
    if not np.array_equal(blk["uid"], state.bldg_uid):
        row = {int(u): i for i, u in enumerate(blk["uid"].tolist())}
        old = np.asarray([row.get(int(u), -1) for u in state.bldg_uid.tolist()], dtype=np.int64)
        blk["plan"] = np.where(old >= 0, blk["plan"][old], 1.0)
        blk["rate0"] = np.where(old >= 0, blk["rate0"][old], state.bldg_wage_rate.astype(np.float64))
        blk["uid"] = state.bldg_uid.astype(np.int64).copy()
    for name, rows in (("demand", int(state.market_id.shape[0])), ("outflow", int(state.region_id.shape[0]))):
        a = blk[name]
        if a.shape[0] != rows:
            new = np.full((rows, a.shape[1]), np.inf)
            k = min(rows, a.shape[0])
            new[:k] = a[:k]
            blk[name] = new
    return blk


def _open(state) -> np.ndarray:
    return (state.bldg_level > 0) & (state.bldg_is_bankrupt == 0) & (state.bldg_throttle.astype(np.float64) > 1e-6)


def _industry(state) -> np.ndarray:
    return _open(state) & (state.bldg_tier > TIER_LIFE_SUPPORT)


# ------------------------------------------------------------------------------------------------ A: production plan
def plan_production(state) -> None:
    """After stage 2 wrote this week's efficiency, before inputs are ordered."""
    o = state.m5b_circulation["options"].get("A")
    state._circulation_week = {}
    if o is None:
        return
    from game.core.buildings import canonical_building_key

    blk = _align(state)
    r = state.bldg_region_id.astype(np.int64)
    out, qty = state.bldg_out_good_ids.astype(np.int64), state.bldg_out_qty_per_lvl
    full = qty * (state.bldg_level * state.bldg_employment_ratio.astype(np.float64) * state.bldg_efficiency.astype(np.float64))[:, None]
    full = np.where((out >= 0) & _open(state)[:, None], np.maximum(full, 0.0), 0.0)
    m = state.region_market_id[r].astype(np.int64)
    general, stored = (out >= 0) & (out < GENERAL_GOOD_END), (out >= STOCKPILE_OFFSET) & (out < MARKET_GOOD_COUNT)
    use = np.ones(out.shape)  # share of full work the good of each slot can use
    made = np.zeros((int(state.market_id.shape[0]), GOOD_COUNT))
    b, s = np.nonzero(general)
    np.add.at(made, (m[b], out[b, s]), full[b, s])
    room_for = blk["demand"][m[b], out[b, s]] / o["price_margin"]
    use[b, s] = np.where(made[m[b], out[b, s]] > 0, room_for / np.maximum(made[m[b], out[b, s]], 1e-300), 1.0)
    essential = np.unique(state.bldg_in_good_ids[state.bldg_tier <= TIER_LIFE_SUPPORT])
    use[np.isin(out, essential[essential >= 0])] = 1.0
    b, s = np.nonzero(stored)
    into = np.zeros((r.max(initial=0) + 1, STOCKPILE_COUNT))
    sp = out[b, s] - STOCKPILE_OFFSET
    np.add.at(into, (r[b], sp), full[b, s])
    cap = state.region_stockpile_max[r[b], sp]
    room = cap - np.maximum(0.0, state.region_stockpile[r[b], sp] - blk["outflow"][r[b], sp])
    use[b, s] = np.where((cap > 0) & (into[r[b], sp] > 0), np.maximum(room, 0.0) / np.maximum(into[r[b], sp], 1e-300), 1.0)
    want = np.where(out >= 0, use, 0.0).max(axis=1)
    sector = np.asarray([canonical_building_key(str(k)) == "building.construction_sector" for k in state.bldg_idx_to_key[: r.shape[0]]], dtype=bool)
    planned = (_industry(state) & (state.region_has_atmosphere[r] == 1) & (out >= 0).any(axis=1)
               & ~(out >= MARKET_GOOD_COUNT).any(axis=1) & ~sector)
    want = np.where(planned, np.clip(want, o["floor"], 1.0), 1.0)
    blk["plan"] = np.where(want >= blk["plan"], want, np.maximum(want, blk["plan"] - o["step"]))
    state.bldg_efficiency[:] = (state.bldg_efficiency.astype(np.float64) * blk["plan"]).astype(np.float32)
    state._circulation_week["store_before"] = state.region_stockpile.copy()


def observe_market(state) -> None:
    """After stage 4: what this week could have used, for next week's plan."""
    before = state._circulation_week.pop("store_before", None)
    if before is None:
        return
    blk = state.m5b_circulation
    blk["outflow"] = np.maximum(0.0, before - state.region_stockpile)
    goods = slice(0, MARKET_GOOD_COUNT)
    m = state.region_market_id[state.pop_region_id].astype(np.int64)
    target = state.pop_basket_target_cost
    funded = np.where(target > 0, np.minimum(1.0, (state.pop_cash + state.pop_basket_spent) / np.maximum(target, 1e-300)), 1.0)
    n_m = int(state.market_id.shape[0])
    can = funded > 1e-6  # a cohort without any cash ordered nothing: its need follows the baskets of its market
    cost = np.bincount(m[can], weights=target[can], minlength=n_m)
    whole = np.bincount(m, weights=target, minlength=n_m) / np.where(cost > 0, cost, 1.0)
    demand = state.market_buy_orders[:, goods].astype(np.float64)
    for g in _BASKET:
        orders = state.pop_order_good_qty[:, g]
        need = np.bincount(m[can], weights=orders[can] / funded[can], minlength=n_m) * whole
        demand[:, g] += np.maximum(0.0, need - np.bincount(m, weights=orders, minlength=n_m))
    tr = np.nonzero(state.route_active == 1)[0]
    np.add.at(demand, (state.route_exporter_market[tr].astype(np.int64), state.route_good_id[tr].astype(np.int64)), state.route_volume[tr])
    blk["demand"] = demand


# ------------------------------------------------------------------------------------------------ B: jobs and pay
def after_wages(state) -> None:
    """After stage 7 paid wages, taxes and dividends."""
    o = state.m5b_circulation["options"].get("B")
    if o is None or not o["wage_recovery"]:
        return
    blk = _align(state)
    jobs = state.bldg_employed_by_prof.sum(axis=1).astype(np.float64)
    rate = state.bldg_wage_rate.astype(np.float64)
    net_sales = state.bldg_revenue - state.bldg_input_cost
    can_pay = ((1.0 - o["margin"]) * state.bldg_revenue - state.bldg_input_cost) / np.maximum(jobs, 1.0)
    new = np.minimum(np.minimum(rate * (1.0 + o["step"]), blk["rate0"]), can_pay)
    ok = (_industry(state) & (jobs > 0) & (state.bldg_employment_ratio.astype(np.float64) >= 1.0) & (new > rate)
          & (state.bldg_wages_paid >= 0.99 * state.bldg_expected_wages) & (net_sales > state.bldg_wages_paid))
    state.bldg_wage_rate[ok] = new[ok]
    state._circulation_week["raised"] = int(ok.sum())


def before_hiring(state) -> np.ndarray | None:
    """The job slots stage 8 may fill this week stand in for the real ones; returns the real ones (None: unchanged)."""
    o = state.m5b_circulation["options"].get("B")
    if o is None or not o["hire_payable"]:
        return None
    slots, held = state.bldg_job_slots, state.bldg_employed_by_prof
    money = np.maximum(0.0, state.bldg_cash_reserve + np.maximum(0.0, state.bldg_revenue - state.bldg_input_cost))
    total = slots.sum(axis=1).astype(np.float64)
    share = np.minimum(1.0, money / np.maximum(state.bldg_wage_rate.astype(np.float64) * total, 1e-300))
    payable = np.floor(slots * share[:, None] + 1e-9).astype(slots.dtype)
    short = _industry(state) & (share < 1.0) & (held < slots).any(axis=1)
    if not short.any():
        return None
    state.bldg_job_slots = np.where(short[:, None], np.maximum(payable, np.minimum(held, slots)), slots).astype(slots.dtype)
    state._circulation_week["held_open"] = int((slots - state.bldg_job_slots).sum())
    return slots


def after_hiring(state, slots: np.ndarray | None) -> None:
    if slots is None:
        return
    b = np.nonzero((state.bldg_job_slots != slots).any(axis=1))[0]
    state.bldg_job_slots = slots
    jobs = state.bldg_employed_by_prof[b, 1:].sum(axis=1)
    state.bldg_employment_ratio[b] = np.minimum(1.0, jobs / np.maximum(slots[b, 1:].sum(axis=1), 1)).astype(np.float32)


# ------------------------------------------------------------------------------------------------ C: trades
def change_trades(state) -> None:
    """After stage 8: people without a job follow the pay of the other trades of their region."""
    o = state.m5b_circulation["options"].get("C")
    if o is None or int(state.current_week) % int(o["every"]) != 0:
        return
    from game.population import movement_ledger as moves
    from game.population.lifecycle import _merge_or_create_pop_v2
    from game.population.qualifications import compute_weekly_qual_cap

    led = IL.current(state)
    a = led.arrays()
    n_p, n_r, q = int(state.pop_id.shape[0]), int(state.region_id.shape[0]), PROFESSION_COUNT
    reg, prof, size = state.pop_region_id.astype(np.int64), state.pop_profession.astype(np.int64), np.maximum(state.pop_size, 0).astype(np.float64)
    paid = (a["kind"] == IL.WAGE) & (a["payee_type"] == IL.ENT_POP) & (a["payee"] >= 0)
    wage = np.bincount(a["payee"][paid], weights=a["amount"][paid], minlength=n_p)
    cell = reg * q + prof
    people, pay = (np.bincount(cell, weights=x, minlength=n_r * q).reshape(n_r, q) for x in (size, wage))
    jobs = np.zeros((n_r, q))
    np.add.at(jobs, state.bldg_region_id.astype(np.int64), state.bldg_employed_by_prof)
    everyone = np.maximum(np.bincount(reg, weights=size, minlength=n_r), 1.0)
    literacy = np.bincount(reg, weights=size * state.pop_literacy, minlength=n_r) / everyone
    trades = range(PROF_FARMER, PROF_ENGINEER + 1)
    rows: dict[int, list[int]] = {}
    index: dict[tuple, int] = {}
    count: dict[int, int] = {}
    keys = list(zip(reg.tolist(), prof.tolist(), state.pop_culture.tolist(), state.pop_religion.tolist(), state.pop_generation.tolist()))
    for p, key in enumerate(keys):
        index.setdefault(key, p)
        count[key[0]] = count.get(key[0], 0) + 1
        if size[p] > 0:
            rows.setdefault(key[0] * q + key[1], []).append(p)
    moved, shared = 0, 0.0
    for r in np.nonzero((state.region_has_atmosphere == 1) & (jobs.sum(axis=1) > 0))[0].tolist():
        here = [t for t in trades if people[r, t] > 0]
        head = {t: pay[r, t] / people[r, t] for t in here}
        for to in sorted((t for t in here if jobs[r, t] > 0), key=lambda t: (-head[t], t)):
            free = {t: people[r, t] - jobs[r, t] for t in here if t != to}
            src = min((t for t in free if free[t] >= 1.0), key=lambda t: (pay[r, t] / people[r, t], t), default=None)
            if src is None or pay[r, to] * people[r, src] <= o["gap"] * pay[r, src] * people[r, to]:
                continue
            cap = compute_weekly_qual_cap(free[src], float(literacy[r]), int(state.region_edu_inst_lvl[r]), int(state.region_uni_levels[r]), to, PROF_QUAL_MULT)
            even = (pay[r, to] * people[r, src] - pay[r, src] * people[r, to]) / (pay[r, to] + pay[r, src])
            n = int(min(free[src], o["pace"] * o["every"] * cap, even))
            if n <= 0:
                continue
            left = n
            for p in rows[r * q + src]:
                have = int(state.pop_size[p])
                k = min(left, have, int(np.ceil(n * have / people[r, src])))
                if k <= 0:
                    continue
                cash = float(state.pop_cash[p]) * (k / have)
                key = (r, to, *keys[p][2:])
                old = index.get(key)
                held = (float(state.pop_cash[old]), int(state.pop_size[old])) if old is not None else (0.0, 0)
                dst = _merge_or_create_pop_v2(
                    state, index, count, r, to, *keys[p][2:], k, cash, float(state.pop_wealth[p]), float(state.pop_sol[p]),
                    float(state.pop_literacy[p]), float(state.pop_radical_ratio[p]), float(state.pop_loyalist_ratio[p]))
                if dst < 0:
                    moves.record(state, moves.HOLD, p, -1, k)
                    continue
                state.pop_size[p] = have - k
                state.pop_cash[p] = float(state.pop_cash[p]) - cash
                moves.record(state, moves.RETRAIN, p, dst, k, cash)
                # a cohort has one purse: what the newcomers gain because those already there held more
                shared += max(0.0, k * (held[0] + cash) / (held[1] + k) - cash)
                left -= k
            done = n - left
            moved += done
            people[r, src] -= done
            people[r, to] += done
    state._circulation_week.update(moved=moved, shared_cash=shared)


# ------------------------------------------------------------------------------------------------ hash, save
def _canonical(d: Any) -> bytes:
    return json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8")


def hash_update(h, state) -> None:
    blk = state.m5b_circulation
    h.update(b"m5b_circulation")
    h.update(_canonical({k: v for k, v in blk.items() if k not in ARRAYS}))
    for k in ARRAYS:
        h.update(np.ascontiguousarray(blk[k]).tobytes())


def options_digest(options: Any) -> str:
    return hashlib.sha256(_canonical(options)).hexdigest()


def encode(state) -> dict:
    return {k: v.tolist() if k in ARRAYS else copy.deepcopy(v) for k, v in state.m5b_circulation.items()}


def decode(raw: Any, state) -> dict:
    """The block of a save, checked like new options."""
    if not isinstance(raw, dict) or set(raw) != {"version", "scenario_id", "options", *ARRAYS} or raw["version"] != VERSION \
            or raw["scenario_id"] not in SCENARIOS or raw["options"] != _options(raw["options"], int(state.pop_model_version)):
        raise CirculationTrialError("블록의 판/시나리오/설정이 맞지 않습니다")
    blk = {**copy.deepcopy(raw), "uid": np.asarray(raw["uid"], dtype=np.int64),
           **{k: np.asarray(raw[k], dtype=np.float64) for k in ARRAYS[1:]}}
    n = blk["uid"].shape[0]
    if blk["uid"].ndim != 1 or np.unique(blk["uid"]).shape[0] != n or blk["plan"].shape != (n,) or blk["rate0"].shape != (n,) \
            or not ((blk["plan"] > 0) & (blk["plan"] <= 1)).all() or not (np.isfinite(blk["rate0"]) & (blk["rate0"] >= 0)).all() \
            or blk["demand"].ndim != 2 or blk["demand"].shape[1] != MARKET_GOOD_COUNT or blk["outflow"].ndim != 2 \
            or blk["outflow"].shape[1] != STOCKPILE_COUNT or not (blk["demand"] >= 0).all() or not (blk["outflow"] >= 0).all():
        raise CirculationTrialError("시설 계획 기록이 맞지 않습니다")
    return blk


def context(state):
    from game.core.experiment_save import ExperimentContext

    blk = state.m5b_circulation
    return ExperimentContext(True, str(blk["scenario_id"]), str(state.geo_map_id), CONTEXT_KIND, options_digest(blk["options"]))


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st, p = core.state, int(getattr(core, "player_country_id", -1))
    if any(getattr(st, n, None) for n in OTHER_BLOCKS):
        raise SaveLoadError("경제 순환 비교 실험이 다른 시험 설정과 함께 들어 있습니다")
    if not 0 <= p < int(st.country_id.shape[0]):
        raise SaveLoadError("조작국이 정해지지 않아 경제 순환 비교 실험 저장을 쓸 수 없습니다")
    blk = st.m5b_circulation
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG, "__experiment_version__": VERSION,
            "scenario_id": blk["scenario_id"], "geo_map_id": str(st.geo_map_id), "options_sha256": options_digest(blk["options"]),
            "player_uid": int(st.country_uid[p]), "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, int]:
    from game.core.persistence import SaveLoadError

    inner = env.get("state")
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT \
            or env.get("__experiment_version__") != VERSION or not isinstance(inner, dict) or inner.get("__save_format__") != BASE_FORMAT \
            or not isinstance(inner.get("m5b_circulation"), dict) or any(inner.get(n) for n in OTHER_BLOCKS) or not isinstance(env.get("player_uid"), int):
        raise SaveLoadError(MSG_DAMAGED)
    want = (env.get("scenario_id"), env.get("geo_map_id"), env.get("options_sha256"))
    if ctx is None or not ctx.opt_in or ctx.kind != CONTEXT_KIND or (ctx.scenario_id, ctx.geo_map_id, ctx.data_sha256) != want:
        raise SaveLoadError(MSG_NEEDS)
    if options_digest(inner["m5b_circulation"].get("options")) != env["options_sha256"]:
        raise SaveLoadError(MSG_DAMAGED)
    return inner, env["player_uid"]


def resolve_player(state, uid: int) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(state.country_uid == uid)[0].tolist()
    if len(rows) != 1:
        raise SaveLoadError(f"경제 순환 비교 실험 저장의 조작국 UID {uid}를 찾을 수 없습니다")
    return rows[0]
