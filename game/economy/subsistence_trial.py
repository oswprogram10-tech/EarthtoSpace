"""ETS-M5B-SUBSISTENCE-COMPARISON-R1: 1836 comparison trial of household groups and self-supply farming. OFF by default.

An experiment, not an adopted rule. ON only through ``SimulationCore.load_scenario(subsistence_trial={...})`` or the developer
flag ``ETS_M5B_SUBSISTENCE=split|farm|both``; 1836 only. OFF, ``SimState.m5b_subsistence`` is an empty dict: nothing is
computed, saved or hashed. Taxes, transfers, prices, starting people, ownership, wage and lay-off rules are not touched.

split  Every producer cohort (farmer .. engineer) is kept as up to three rows with a purse each: JOB (jobs held x ``h`` people),
       LOST (lost a job inside the game and has no new one; starts at 0) and OUT (everybody else, make-up UNKNOWN: dependants,
       self-supplying peasants, the self-employed; never counted as unemployed). Wages go to JOB rows only. People take their
       share of the cash along; every move is in the movement ledger.
farm   Farmer households outside market jobs work land nobody else uses:
           harvest = min(people x feeds, land the region has a right to - land the market farms already use)
       in the staple basket's own unit (10 a week per 1,000). They eat it first, buy only the rest, and only what is left over goes
       to the region's grain store, where it is paid for when a buyer really takes it. No money or goods are made up, no wage is
       booked. A farmer job is taken only when its wage beats the harvest the household would give up.

Where the land and the household sizes come from, and that most of the world is unknown (= no land), is written in
``data/history/1836/subsistence_evidence_r1.json``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

import numpy as np

from game.core.constants import (
    GOOD_ID_BY_CODE,
    MAX_POP_GROUPS_PER_REGION,
    PROF_ENGINEER,
    PROF_FARMER,
    PROFESSION_COUNT,
    STOCKPILE_OFFSET,
)

log = logging.getLogger(__name__)

VERSION = 1
SCENARIO = "scenario_1836"
ENV_FLAG = "ETS_M5B_SUBSISTENCE"
ENV_CASES = {"split": {"split": True, "farm": False}, "farm": {"split": False, "farm": True}, "both": {"split": True, "farm": True}}
EXPERIMENT_SAVE_FORMAT = 5307  # never a normal format number
EXPERIMENT_TAG = "ets.experiment.m5b.subsistence_trial"
CONTEXT_KIND = "m5b_subsistence"
BASE_FORMAT = 6
OTHER_BLOCKS = ("pol21", "m43_farm", "m44_treaty", "m45_relief", "m5a_journal", "m5b_settlement", "m5b_power", "m5c_delivery",
                "m46_resources")
DATA = Path(__file__).resolve().parents[2] / "data" / "history" / "1836" / "subsistence_evidence_r1.json"

NONE, JOB, LOST, OUT = 0, 1, 2, 3
GROUP_KO = {JOB: ("취업", "시장 일자리로 사는 가구(가구원 포함)"), LOST: ("실업", "게임 안에서 일자리를 잃고 아직 새 일자리가 없는 가구"),
            OUT: ("밖", "시장 일자리 밖의 사람들. 구성은 미상이며 실업자로 세지 않습니다")}
GRAIN = GOOD_ID_BY_CODE["goods.grain"]
STAPLES = np.array([GRAIN, GOOD_ID_BY_CODE["goods.packaged_food"], GOOD_ID_BY_CODE["goods.fish"]])
FARM_FOOD = (GRAIN, GOOD_ID_BY_CODE["goods.packaged_food"])
UNITS_PER_HEAD = 10.0 / 1000.0  # the staple basket of one person at the starting standard of living (baskets.py)
TRADES = range(PROF_FARMER, PROF_ENGINEER + 1)

# TODO(balance): trial inputs for a sensitivity comparison, none of them an adopted historical figure.
DEFAULTS = {
    "split": False, "farm": False,
    "h": 0.0,  # people living on one job; 0 = the average household of the evidence file (an upper bound)
    "h_unknown": 3.95,  # the same where the file has nothing: the smallest known average
    "feeds": 1.0,  # people one self-supplying person can feed given land; 1 = self-supply by definition
    "land": 1.0, "rights": 1.0,  # share of the evidence land that is usable / open to these households
    "unknown_land": 0.0,  # land of regions without evidence, as a share of what their own people eat
}
_RANGE = {"h": (0.0, 20.0), "h_unknown": (1.0, 20.0), "feeds": (0.0, 10.0), "land": (0.0, 2.0), "rights": (0.0, 1.0), "unknown_land": (0.0, 2.0)}
ARRAYS = {"uid": np.int64, "status": np.int8, "claim": np.float64, "buid": np.int64, "jobs": np.int64, "prov_food": np.float64, "prov_h": np.float64}

MSG_NEEDS = "가구·자급 비교 실험 저장입니다. 같은 실험 설정으로 시작한 게임에서만 열 수 있습니다(현재 게임은 그대로)"
MSG_PLAIN = "가구·자급 비교 실험 표시(m5b_subsistence)가 다른 저장에 들어 있습니다. 열지 않고 파일도 바꾸지 않습니다"
MSG_DAMAGED = "가구·자급 비교 실험 저장이 손상되었거나 다른 판입니다. 열지 않고 파일도 바꾸지 않습니다"


class SubsistenceTrialError(ValueError):
    """The options cannot run here, or a saved block is damaged."""


# ------------------------------------------------------------------------------------------------ switch
def _options(raw: Any) -> dict:
    if not isinstance(raw, dict) or set(raw) - set(DEFAULTS):
        raise SubsistenceTrialError("알 수 없는 실험 설정입니다")
    o = {**DEFAULTS, **raw}
    for k, (low, high) in _RANGE.items():
        if isinstance(o[k], bool) or not isinstance(o[k], (int, float)) or not low <= o[k] <= high or (k == "h" and 0 < o[k] < 1):
            raise SubsistenceTrialError(f"{k}: 수치가 맞지 않습니다")
        o[k] = float(o[k])
    if not isinstance(o["split"], bool) or not isinstance(o["farm"], bool) or not (o["split"] or o["farm"]):
        raise SubsistenceTrialError("split 또는 farm 가운데 하나는 켜야 합니다")
    return o


def maybe_enable(state, options: dict | None, scenario_id: str) -> None:
    """Loader hook. ``options`` None reads the developer flag; without it the trial stays OFF."""
    explicit = options is not None
    if not explicit:
        name = os.environ.get(ENV_FLAG, "")
        if not name:
            return
        options = ENV_CASES.get(name)
    try:
        if options is None:
            raise SubsistenceTrialError(f"{ENV_FLAG}는 {', '.join(ENV_CASES)} 가운데 하나여야 합니다")
        if scenario_id != SCENARIO:
            raise SubsistenceTrialError(f"가구·자급 비교 실험은 1836에서만 켤 수 있습니다(현재 {scenario_id or '?'})")
        if any(getattr(state, n, None) for n in OTHER_BLOCKS):
            raise SubsistenceTrialError("가구·자급 비교 실험은 다른 시험 설정과 함께 켤 수 없습니다")
        _enable(state, _options(options), json.loads(DATA.read_text(encoding="utf-8")))
    except SubsistenceTrialError as exc:
        if explicit:
            raise
        log.warning("%s ignored: %s", ENV_FLAG, exc)


def _enable(state, o: dict, data: dict) -> None:
    n_r, n_p = int(state.region_id.shape[0]), int(state.pop_id.shape[0])
    prov, area = state.province_region_id.astype(np.int64), state.province_area_km2
    people = np.bincount(state.pop_region_id, weights=state.pop_size, minlength=n_r)
    region_area = np.bincount(prov[prov >= 0], weights=area[prov >= 0], minlength=n_r)
    code = state.region_code_to_idx
    named = [c for item in data["land"] + data["household"] for c in item["regions"]]
    if any(c not in code for c in named):
        raise SubsistenceTrialError(f"근거 자료의 지역이 시나리오에 없습니다: {[c for c in named if c not in code][:3]}")
    food, size = o["unknown_land"] * people * UNITS_PER_HEAD, np.full(n_r, o["h_unknown"])
    fed: dict[str, float] = {}
    hectares: dict[str, float] = {}
    for item in data["land"]:
        rows = [code[c] for c in item["regions"]]
        fed[item["group"]] = fed.get(item["group"], 0.0) + float(people[rows].sum()) * UNITS_PER_HEAD
        hectares[item["group"]] = hectares.get(item["group"], 0.0) + float(item["hectares"])
    for item in data["land"]:
        rows = np.asarray([code[c] for c in item["regions"]])
        per_ha = fed[item["group"]] / hectares[item["group"]]
        food[rows] = per_ha * item["hectares"] * item["rights"] * region_area[rows] / region_area[rows].sum()
    for item in data["household"]:
        size[[code[c] for c in item["regions"]]] = item["persons"]
    if o["h"] > 0:
        size[:] = o["h"]
    inside = prov >= 0
    r = np.where(inside, prov, 0)
    state._subsistence_week = {}
    state.m5b_subsistence = {
        "version": VERSION, "scenario_id": SCENARIO, "options": o,
        "evidence_sha256": hashlib.sha256(_canonical(data)).hexdigest(),
        "uid": state.pop_uid.astype(np.int64).copy(), "status": np.zeros(n_p, dtype=np.int8), "claim": np.zeros(n_p),
        "buid": state.bldg_uid.astype(np.int64).copy(), "jobs": state.bldg_employed_by_prof.astype(np.int64).copy(),
        # by map province, so a split or ceded region carries its land and its household size along
        "prov_food": np.where(inside, food[r] * o["land"] * o["rights"] * area / np.maximum(region_area[r], 1e-300), 0.0),
        "prov_h": np.where(inside, size[r], 0.0),
    }
    if o["split"]:
        state.m5b_subsistence["status"][_producer_rows(state)] = OUT
        regroup(state)


def _producer_rows(state) -> np.ndarray:
    prof = state.pop_profession
    return (prof >= PROF_FARMER) & (prof <= PROF_ENGINEER) & (state.region_has_atmosphere[state.pop_region_id] == 1)


def _map(old_uid: np.ndarray, new_uid: np.ndarray) -> np.ndarray:
    """Row of each new uid in the old order, -1 when it is new."""
    order = np.argsort(old_uid, kind="stable")
    if order.size == 0:
        return np.full(new_uid.shape[0], -1, dtype=np.int64)
    at = np.minimum(np.searchsorted(old_uid[order], new_uid), order.size - 1)
    return np.where(old_uid[order[at]] == new_uid, order[at], -1)


def align(state) -> dict:
    """The block with its rows in the state's present order. A cohort cut off by a region split keeps the group of the cohort
    it came from and its share of the grain in store."""
    b = state.m5b_subsistence
    if not np.array_equal(b["uid"], state.pop_uid):
        at = _map(b["uid"], state.pop_uid)
        claim = np.where(at >= 0, b["claim"][at], 0.0)
        status = np.where(at >= 0, b["status"][at], NONE).astype(np.int8)
        new = np.nonzero(at < 0)[0]
        if new.size:
            from game.population import movement_ledger as moves

            if b["options"]["split"]:
                status[new] = np.where(_producer_rows(state)[new], OUT, NONE)
            led = moves.current(state)
            a = led.recorded() if led is not None else None
            row = {int(u): i for i, u in enumerate(state.pop_uid.tolist())}
            for p in new.tolist():
                hit = np.nonzero((a["kind"] == moves.REGION_SPLIT) & (a["dst_uid"] == int(state.pop_uid[p])))[0] if a is not None else []
                src = row.get(int(a["src_uid"][hit[0]]), -1) if len(hit) else -1
                if src >= 0:
                    status[p] = status[src]
                    part = claim[src] * (int(state.pop_size[p]) / max(1, int(state.pop_size[p]) + int(state.pop_size[src])))
                    claim[p], claim[src] = part, claim[src] - part
        b["uid"], b["status"], b["claim"] = state.pop_uid.astype(np.int64).copy(), status, claim
    if not np.array_equal(b["buid"], state.bldg_uid):
        at = _map(b["buid"], state.bldg_uid)
        b["jobs"] = np.where((at >= 0)[:, None], b["jobs"][at], 0)
        b["buid"] = state.bldg_uid.astype(np.int64).copy()
    return b


def group_label(state, p: int) -> tuple[str, str] | None:
    """What the region screen puts before the trade of row ``p``, and the explanation behind it."""
    b = state.m5b_subsistence
    return GROUP_KO.get(int(b["status"][p])) if p < b["status"].shape[0] and int(b["uid"][p]) == int(state.pop_uid[p]) else None


def _household(state) -> np.ndarray:
    b, n_r = state.m5b_subsistence, int(state.region_id.shape[0])
    prov = state.province_region_id
    on = prov >= 0
    count = np.bincount(prov[on], minlength=n_r)
    return np.where(count > 0, np.bincount(prov[on], weights=b["prov_h"][on], minlength=n_r) / np.maximum(count, 1), b["options"]["h_unknown"])


def _jobs(state, held: np.ndarray) -> np.ndarray:
    out = np.zeros((int(state.region_id.shape[0]), PROFESSION_COUNT), dtype=np.int64)
    np.add.at(out, state.bldg_region_id.astype(np.int64), held.astype(np.int64))
    return out


# ------------------------------------------------------------------------------------------------ split
def wage_sizes(state) -> np.ndarray:
    """Head counts the wage bill is shared by: people outside jobs count as 0."""
    b = state.m5b_subsistence
    if not b["options"]["split"]:
        return state.pop_size
    return np.where(align(state)["status"] >= LOST, 0, state.pop_size).astype(state.pop_size.dtype)


def _new_row(state, src: int, status: int) -> int:
    """An empty row with the identity of row ``src``; -1 when the region is at its row limit and none can be re-used."""
    from game.population.lifecycle import _append_pop_cohort, _init_cohort_row, _recyclable_row

    kw = {k: int(getattr(state, f"pop_{k}")[src]) for k in ("profession", "culture", "religion", "generation", "anchor_uid", "anchor_kind")}
    kw.update({k: float(getattr(state, f"pop_{k}")[src]) for k in ("wealth", "sol", "literacy", "radical_ratio", "loyalist_ratio", "residency_years")})
    r, b = int(state.pop_region_id[src]), state.m5b_subsistence
    if int((state.pop_region_id == r).sum()) < MAX_POP_GROUPS_PER_REGION:
        p = _append_pop_cohort(state, region_id=r, size=0, cash=0.0, **kw)
        b["status"], b["claim"] = np.append(b["status"], np.int8(status)), np.append(b["claim"], 0.0)
        week = state._subsistence_week  # a facility finished in mid-week can need a new group before the week is over
        for k in ("harvest", "region", "eaten", "own_value", "staple_need", "surplus", "sales"):
            if k in week:
                week[k] = np.append(week[k], r if k == "region" else 0)
    else:
        p = _recyclable_row(state, r)
        if p < 0:
            return -1
        _init_cohort_row(state, p, **kw)
        b["status"][p], b["claim"][p] = status, 0.0
    b["uid"] = state.pop_uid.astype(np.int64).copy()
    return p


def _move(state, src: np.ndarray, dst: np.ndarray, n: np.ndarray) -> None:
    """People with their share of the cash; averages follow the people. Each row at most once on either side."""
    from game.population import movement_ledger as moves

    ok = (src >= 0) & (n > 0)
    held = ok & (dst < 0)
    if held.any():
        moves.record_many(state, moves.HOLD, src[held], np.full(int(held.sum()), -1), n[held])
    ok &= dst >= 0
    s, d, n = src[ok], dst[ok], n[ok]
    if s.size == 0:
        return
    had, there = state.pop_size[s].astype(np.float64), state.pop_size[d].astype(np.float64)
    cash = state.pop_cash[s] * (n / had)
    w = n / (there + n)
    for name in ("pop_wealth", "pop_sol", "pop_literacy", "pop_radical_ratio", "pop_loyalist_ratio", "pop_residency_years"):
        x = getattr(state, name)
        x[d] = x[d] * (1.0 - w) + x[s] * w
    state.pop_size[s] -= n.astype(state.pop_size.dtype)
    state.pop_size[d] += n.astype(state.pop_size.dtype)
    state.pop_cash[s] -= cash
    state.pop_cash[d] += cash
    moves.record_many(state, moves.HOUSEHOLD, s, d, n, cash)


def regroup(state) -> None:
    """JOB rows hold jobs x h people. Who lost a job goes to LOST; a filled job is taken from LOST first, then from OUT."""
    b = align(state)
    now = state.bldg_employed_by_prof.astype(np.int64)
    if b["options"]["split"]:
        h = _household(state)[:, None]
        jobs = _jobs(state, now)
        lost_jobs = np.maximum(0, _jobs(state, b["jobs"]) - jobs)
        rows = np.nonzero(b["status"] != NONE)[0]
        key = np.stack([state.pop_region_id[rows], state.pop_profession[rows], state.pop_culture[rows], state.pop_religion[rows],
                        state.pop_generation[rows]], axis=1).astype(np.int64)
        flat = np.ravel_multi_index(tuple((key - key.min(axis=0)).T), tuple(key.max(axis=0) - key.min(axis=0) + 1))
        _u, first, g = np.unique(flat, return_index=True, return_inverse=True)
        at = np.full((first.size, 4), -1, dtype=np.int64)
        at[g[::-1], b["status"][rows][::-1]] = rows[::-1]  # the lowest row of each kind
        r, q = key[first, 0], key[first, 1]

        def size(k):
            return np.where(at[:, k] >= 0, state.pop_size[at[:, k]], 0).astype(np.int64)

        people = size(JOB) + size(LOST) + size(OUT)
        cell = r * PROFESSION_COUNT + q
        whole = np.bincount(cell, weights=people, minlength=jobs.size)[cell]
        want = np.minimum(np.floor(jobs * h + 1e-9), 2.0 ** 31).ravel()[cell]
        want = np.minimum(want, whole)
        part = people / np.maximum(whole, 1.0)
        target = np.minimum(np.floor(want * part + 1e-9), people).astype(np.int64)
        rest = np.rint(want - np.bincount(cell, weights=target, minlength=jobs.size)[cell]).astype(np.int64)
        for i in np.nonzero(rest > 0)[0].tolist():  # only where one trade of a region has several cultures or generations
            more = min(int(rest[i]), int(people[i] - target[i]))
            target[i] += more
            rest[cell == cell[i]] -= more
        fell = np.ceil((lost_jobs * h).ravel()[cell] * part - 1e-9).astype(np.int64)
        leave = np.maximum(0, size(JOB) - target)
        to_lost = np.minimum(leave, fell)
        join = np.maximum(0, target - size(JOB))
        from_lost = np.minimum(join, size(LOST))
        for k, n in ((JOB, join), (LOST, to_lost), (OUT, leave - to_lost)):
            for i in np.nonzero((n > 0) & (at[:, k] < 0))[0].tolist():
                at[i, k] = _new_row(state, int(at[i][at[i] >= 0][0]), k)
        _move(state, at[:, JOB], at[:, LOST], to_lost)
        _move(state, at[:, JOB], at[:, OUT], leave - to_lost)
        _move(state, at[:, LOST], at[:, JOB], from_lost)
        _move(state, at[:, OUT], at[:, JOB], join - from_lost)
    b["jobs"] = now.copy()


# ------------------------------------------------------------------------------------------------ farm
def _capacity(state) -> np.ndarray:
    """What each facility makes of grain in a week at its present staffing (the share the market pays its sales out by)."""
    return _working(state, (GRAIN,)) * state.bldg_efficiency.astype(np.float64)


def _working(state, goods) -> np.ndarray:
    qty = np.where(np.isin(state.bldg_out_good_ids, goods), state.bldg_out_qty_per_lvl, 0.0).sum(axis=1)
    on = (state.bldg_is_bankrupt == 0) & (state.bldg_level > 0)
    return np.where(on, qty * state.bldg_level * state.bldg_employment_ratio.astype(np.float64), 0.0)


def market_land(state) -> np.ndarray:
    """Land under the market farms, by the food it can bear: every staffed level counts in full, also when its food is not sold,
    does not fit in the store or a missing input lowers the output. Nobody else may work it."""
    return np.bincount(state.bldg_region_id, weights=_working(state, FARM_FOOD), minlength=int(state.region_id.shape[0]))


def harvest(state) -> None:
    """After stage 2, before anything is ordered: this week's harvest of the farmer households outside market jobs."""
    b = align(state)
    w = state._subsistence_week = {}
    if not b["options"]["farm"]:
        return
    n_r = int(state.region_id.shape[0])
    prov = state.province_region_id
    on = prov >= 0
    land = np.bincount(prov[on], weights=b["prov_food"][on], minlength=n_r)
    w["land"], w["land_market"] = land, market_land(state)
    w["land_free"] = np.maximum(0.0, land - w["land_market"])
    reg, farmer = state.pop_region_id, (state.pop_profession == PROF_FARMER) & (state.pop_size > 0)
    size = np.where(farmer, state.pop_size, 0).astype(np.float64)
    if b["options"]["split"]:
        hands = np.where(b["status"] == OUT, size, 0.0)
    else:  # one shared row: the same people are taken off for the market jobs
        everyone = np.bincount(reg, weights=size, minlength=n_r)
        busy = np.minimum(everyone, _jobs(state, state.bldg_employed_by_prof)[:, PROF_FARMER] * _household(state))
        hands = size * (1.0 - busy / np.maximum(everyone, 1.0))[reg]
    there = np.bincount(reg, weights=hands, minlength=n_r)
    crop = np.minimum(there * b["options"]["feeds"] * UNITS_PER_HEAD, w["land_free"])
    w["per_head"] = crop / np.maximum(there, 1e-300)
    w["harvest"] = hands * w["per_head"][reg]
    w["region"] = reg.copy()


def order_cash(state) -> np.ndarray:
    """Cash the weekly basket is planned with: no limit for a household that harvests (its limit follows in ``eat_own``)."""
    got = state._subsistence_week.get("harvest")
    return state.pop_cash if got is None else np.where(got > 0, np.inf, state.pop_cash)


def eat_own(state) -> None:
    """Own food first: only the rest of the staples is ordered, within the cash at hand. The need keeps its full value."""
    w = state._subsistence_week
    if "harvest" not in w:
        return
    p = np.nonzero(w["harvest"] > 0)[0]
    price = state.market_prev_price[state.region_market_id[state.pop_region_id[p]]][:, STAPLES]
    price = np.where(price <= 0, 1.0, price)
    want = state.pop_order_good_qty[np.ix_(p, STAPLES)]
    need = want.sum(axis=1)
    eaten = np.minimum(w["harvest"][p], need)
    own = eaten / np.maximum(need, 1e-300)
    value = own * (want * price).sum(axis=1)
    to_pay = state.pop_basket_target_cost[p] - value
    scale = np.where(to_pay > state.pop_cash[p], np.maximum(0.0, state.pop_cash[p]) / np.maximum(to_pay, 1e-300), 1.0)
    state.pop_order_good_qty[p] *= scale[:, None]
    state.pop_order_good_qty[np.ix_(p, STAPLES)] *= (1.0 - own)[:, None]
    n_p = int(state.pop_id.shape[0])
    for name, x in (("eaten", eaten), ("own_value", value), ("staple_need", need)):
        w[name] = np.zeros(n_p)
        w[name][p] = x
    w["surplus"] = w["harvest"] - w["eaten"]
    state.tick_goods_produced[GRAIN] += float(w["harvest"].sum())
    state.tick_goods_consumed[GRAIN] += float(w["eaten"].sum())
    w["store"] = state.region_stockpile[:, GRAIN - STOCKPILE_OFFSET].copy()


def pay_for_grain(state) -> None:
    """After stage 4: the households' part of the grain that buyers took out of the region's store. The market booked the whole
    payment to the farms (or, without a farm, to the region's owner); the households' part is handed on, nothing is added."""
    w, b = state._subsistence_week, state.m5b_subsistence
    if "store" not in w:
        return
    n_r, reg = int(state.region_id.shape[0]), state.pop_region_id
    mine = np.bincount(reg, weights=b["claim"], minlength=n_r)
    if mine.any():
        taken = np.where(state.bldg_in_good_ids == GRAIN, state.bldg_alloc_in_qty, 0.0).sum(axis=1)
        sold = (np.bincount(reg, weights=state.pop_alloc_good_qty[:, GRAIN], minlength=n_r)
                + np.bincount(state.bldg_region_id, weights=taken, minlength=n_r))
        share = np.minimum(1.0, mine / np.maximum(w["store"], 1e-300))
        pay = share * sold * state.market_current_price[state.region_market_id, GRAIN]
        cap = _capacity(state)
        farms = np.bincount(state.bldg_region_id, weights=cap, minlength=n_r)
        state.bldg_revenue -= np.where(farms > 0, pay / np.maximum(farms, 1e-300), 0.0)[state.bldg_region_id] * cap
        np.subtract.at(state.country_treasury, state.region_owner_country_id, np.where(farms > 0, 0.0, pay))
        each = (b["claim"] / np.maximum(mine[reg], 1e-300))
        income = pay[reg] * each
        state.pop_cash += income
        b["claim"] = np.maximum(0.0, b["claim"] - (share * sold)[reg] * each)
        w["sales"], w["sold"] = income, share * sold
    _trim(state)


def _trim(state) -> None:
    """Grain that left the store unsold (export, reorder) is taken off the farms first; the households never own more than is there."""
    b, reg = state.m5b_subsistence, state.pop_region_id
    n_r = int(state.region_id.shape[0])
    b["claim"][state.pop_size <= 0] = 0.0  # nobody is left to be paid
    mine = np.bincount(reg, weights=b["claim"], minlength=n_r)
    b["claim"] *= np.minimum(1.0, state.region_stockpile[:, GRAIN - STOCKPILE_OFFSET] / np.maximum(mine, 1e-300))[reg]


def before_production(state) -> None:
    w = state._subsistence_week
    if "surplus" in w:
        w["before"] = state.region_stockpile[:, GRAIN - STOCKPILE_OFFSET].copy()


def store_surplus(state) -> None:
    """After stage 5: the surplus competes with the farms' grain for the room in the store; what does not fit is lost, like theirs."""
    w, b = state._subsistence_week, state.m5b_subsistence
    if "before" not in w:
        return
    n_r, reg, sp = int(state.region_id.shape[0]), state.pop_region_id, GRAIN - STOCKPILE_OFFSET
    into = np.maximum(0.0, state.region_stockpile[:, sp] - w["before"])
    offered = np.bincount(reg, weights=w["surplus"], minlength=n_r)
    cap = state.region_stockpile_max[:, sp]
    more = np.where(cap > 0, np.minimum(offered, np.maximum(0.0, cap - state.region_stockpile[:, sp])), offered)
    state.region_stockpile[:, sp] += more
    farms = np.bincount(state.bldg_region_id, weights=_capacity(state), minlength=n_r)
    stored = np.minimum(offered, (into + more) * offered / np.maximum(offered + farms, 1e-300))
    b["claim"] += np.where(offered > 0, stored / np.maximum(offered, 1e-300), 0.0)[reg] * w["surplus"]
    state.tick_goods_consumed[GRAIN] += float(offered.sum() - more.sum())
    w["stored"] = stored


def refuse_low_pay(state) -> None:
    """A farmer household keeps its land unless the job pays more than the harvest it gives up; who lost a job takes any."""
    b = align(state)
    w = state._subsistence_week
    if "per_head" not in w:
        return
    held = state.bldg_employed_by_prof[:, PROF_FARMER].astype(np.int64)
    new = np.maximum(0, held - b["jobs"][:, PROF_FARMER])
    if not new.any():
        return
    r, h = state.bldg_region_id, _household(state)
    price = state.market_current_price[state.region_market_id, GRAIN]
    keep = (h * w["per_head"] * price)[r]
    no = np.nonzero((new > 0) & (state.bldg_wage_rate.astype(np.float64) <= keep) & (keep > 0))[0]
    idle = np.bincount(state.pop_region_id, weights=np.where((b["status"] == LOST) & (state.pop_profession == PROF_FARMER), state.pop_size, 0),
                       minlength=h.size) // np.maximum(h, 1.0)
    for i in no.tolist():
        take = min(int(new[i]), int(idle[r[i]]))
        idle[r[i]] -= take
        state.bldg_employed_by_prof[i, PROF_FARMER] -= int(new[i]) - take
        slots = int(state.bldg_job_slots[i, 1:].sum())
        state.bldg_employment_ratio[i] = np.float32(min(1.0, int(state.bldg_employed_by_prof[i, 1:].sum()) / max(slots, 1)))
        w["refused"] = w.get("refused", 0) + int(new[i]) - take


def living_standard(state, step) -> None:
    """Stage 8 with the food a household grew itself counted at the price it did not have to pay; the money spent stays as it was."""
    own = state._subsistence_week.get("own_value")
    if own is None:
        step(state)
        return
    paid = state.pop_basket_spent.copy()
    state.pop_basket_spent += own
    step(state)
    state.pop_basket_spent[: paid.shape[0]] = paid


def after_stage8(state) -> None:
    refuse_low_pay(state)
    regroup(state)


# ------------------------------------------------------------------------------------------------ hash, save
def _canonical(d: Any) -> bytes:
    return json.dumps(d, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def hash_update(h, state) -> None:
    b = state.m5b_subsistence
    h.update(b"m5b_subsistence")
    h.update(_canonical({k: v for k, v in b.items() if k not in ARRAYS}))
    for k in ARRAYS:
        h.update(np.ascontiguousarray(b[k]).tobytes())


def options_digest(block: dict) -> str:
    return hashlib.sha256(_canonical([block["options"], block["evidence_sha256"]])).hexdigest()


def encode(state) -> dict:
    return {k: v.tolist() if k in ARRAYS else copy.deepcopy(v) for k, v in state.m5b_subsistence.items()}


def decode(raw: Any, state) -> dict:
    if not isinstance(raw, dict) or set(raw) != {"version", "scenario_id", "options", "evidence_sha256", *ARRAYS} \
            or raw["version"] != VERSION or raw["scenario_id"] != SCENARIO or raw["options"] != _options(raw["options"]):
        raise SubsistenceTrialError("블록의 판/시나리오/설정이 맞지 않습니다")
    b = {**copy.deepcopy(raw), **{k: np.asarray(raw[k], dtype=t) for k, t in ARRAYS.items()}}
    n_p, n_b, n_v = (int(x.shape[0]) for x in (state.pop_uid, state.bldg_uid, state.province_uid))
    shapes = {"uid": (n_p,), "status": (n_p,), "claim": (n_p,), "buid": (n_b,), "jobs": (n_b, PROFESSION_COUNT), "prov_food": (n_v,), "prov_h": (n_v,)}
    if any(b[k].shape != s for k, s in shapes.items()) or not np.array_equal(b["uid"], state.pop_uid) or not np.array_equal(b["buid"], state.bldg_uid):
        raise SubsistenceTrialError("집단 기록이 인구·시설·지역과 맞지 않습니다")
    split = b["options"]["split"]
    if not np.isin(b["status"], (NONE, JOB, LOST, OUT)).all() or not np.array_equal(b["status"] != NONE, split & _producer_rows(state)) \
            or any(not (np.isfinite(b[k]) & (b[k] >= 0)).all() for k in ("claim", "prov_food", "prov_h")) \
            or not np.array_equal(b["jobs"], state.bldg_employed_by_prof):
        raise SubsistenceTrialError("집단 기록의 값이 맞지 않습니다")
    return b


def context(state):
    from game.core.experiment_save import ExperimentContext

    return ExperimentContext(True, SCENARIO, str(state.geo_map_id), CONTEXT_KIND, options_digest(state.m5b_subsistence))


def is_payload(payload: Any) -> bool:
    return isinstance(payload, dict) and (payload.get("__experiment__") == EXPERIMENT_TAG or payload.get("__save_format__") == EXPERIMENT_SAVE_FORMAT)


def wrap(core, inner: dict) -> dict:
    from game.core.persistence import SaveLoadError

    st, p = core.state, int(getattr(core, "player_country_id", -1))
    if any(getattr(st, n, None) for n in OTHER_BLOCKS):
        raise SaveLoadError("가구·자급 비교 실험이 다른 시험 설정과 함께 들어 있습니다")
    if not 0 <= p < int(st.country_id.shape[0]):
        raise SaveLoadError("조작국이 정해지지 않아 가구·자급 비교 실험 저장을 쓸 수 없습니다")
    return {"__save_format__": EXPERIMENT_SAVE_FORMAT, "__experiment__": EXPERIMENT_TAG, "__experiment_version__": VERSION,
            "scenario_id": SCENARIO, "geo_map_id": str(st.geo_map_id), "options_sha256": options_digest(st.m5b_subsistence),
            "player_uid": int(st.country_uid[p]), "state": inner}


def unwrap(env: dict, ctx) -> tuple[dict, int]:
    from game.core.persistence import SaveLoadError

    inner = env.get("state")
    block = inner.get("m5b_subsistence") if isinstance(inner, dict) else None
    if env.get("__experiment__") != EXPERIMENT_TAG or env.get("__save_format__") != EXPERIMENT_SAVE_FORMAT \
            or env.get("__experiment_version__") != VERSION or not isinstance(block, dict) or inner.get("__save_format__") != BASE_FORMAT \
            or any(inner.get(n) for n in OTHER_BLOCKS) or type(env.get("player_uid")) is not int:
        raise SaveLoadError(MSG_DAMAGED)
    want = (env.get("scenario_id"), env.get("geo_map_id"), env.get("options_sha256"))
    if ctx is None or not ctx.opt_in or ctx.kind != CONTEXT_KIND or (ctx.scenario_id, ctx.geo_map_id, ctx.data_sha256) != want:
        raise SaveLoadError(MSG_NEEDS)
    if "options" not in block or "evidence_sha256" not in block or options_digest(block) != env["options_sha256"]:
        raise SaveLoadError(MSG_DAMAGED)
    return inner, env["player_uid"]


def resolve_player(state, uid: int) -> int:
    from game.core.persistence import SaveLoadError

    rows = np.nonzero(state.country_uid == uid)[0].tolist()
    if len(rows) != 1:
        raise SaveLoadError(f"가구·자급 비교 실험 저장의 조작국 UID {uid}를 찾을 수 없습니다")
    return rows[0]
