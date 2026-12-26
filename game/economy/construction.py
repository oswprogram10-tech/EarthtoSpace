"""Building projects: country construction capacity, their orders to the market, their weekly progress and payments.

The queue itself is ``SimState.construction_queue``. ETS-20-E01: moved here from ``game.core.engine``, where it was part of the
class that runs the week; the rules and their order of operations are unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numba import njit

from game.core.buildings import canonical_building_key, get_construction_spec, good_has_source
from game.core.constants import (
    ESCROW_IN_TRANSIT,
    GENERAL_GOOD_END,
    GOOD_CODE_BY_ID,
    PROFESSION_COUNT,
    PROF_UNEMPLOYED,
    STOCKPILE_OFFSET,
    STRATEGIC_MARKET_END,
    STRATEGIC_MARKET_START,
)

if TYPE_CHECKING:
    from game.core.state import SimState

# ETS-M5-B r3: where a new building is staffed only from real idle workers when it completes: the Shackleton lunar base
# (internal region code from the scenario data) of a game started from the 2035 scenario (start_year, also from the
# scenario data; both are saved with the game). Everywhere else nothing changes; see _advance_construction_queue.
M5B_LUNAR_BASE_START_YEAR = 2035
M5B_LUNAR_BASE_CODES: frozenset[str] = frozenset({"luna_shackleton"})

# stalled_reason of a queued project whose country's construction capacity went to the projects ahead of it this week
STALL_WAITING_CAPACITY = "WAITING_CAPACITY"


@njit(cache=True, nogil=True)
def _construction_capacity_kernel(
    cs_idx: np.ndarray,
    n_countries: int,
    bldg_is_bankrupt: np.ndarray,
    bldg_level: np.ndarray,
    bldg_region_id: np.ndarray,
    region_owner_country_id: np.ndarray,
    bldg_employment_ratio: np.ndarray,
    bldg_efficiency: np.ndarray,
    bldg_min_input_ratio: np.ndarray,
    bldg_throttle: np.ndarray,
) -> np.ndarray:
    """Country construction capacity from operating construction_sector buildings (P1-01), ascending b."""
    new_cap = np.full(n_countries, 10.0, dtype=np.float64)
    n_r = region_owner_country_id.shape[0]
    for k in range(cs_idx.shape[0]):
        b = cs_idx[k]
        if bldg_is_bankrupt[b] != 0 or bldg_level[b] <= 0:
            continue
        br = int(bldg_region_id[b])
        if not (0 <= br < n_r):
            continue
        cid = int(region_owner_country_id[br])
        if not (0 <= cid < n_countries):
            continue
        prod_factor = (
            float(bldg_employment_ratio[b])
            * float(bldg_efficiency[b])
            * float(bldg_min_input_ratio[b])
            * float(bldg_throttle[b])
        )
        clamped = prod_factor
        if clamped != clamped:  # NaN: the old max(0.0, min(1.0, x)) returned 1.0
            clamped = 1.0
        if clamped > 1.0:
            clamped = 1.0
        if clamped < 0.0:
            clamped = 0.0
        new_cap[cid] += 30.0 * float(bldg_level[b]) * clamped
    return new_cap


class ConstructionQueue:
    """The weekly work on ``SimState.construction_queue``. Holds nothing of the game: only which countries pass capacity on
    this week, and a cache of the construction sector rows that is checked against the state at every use."""

    def __init__(self) -> None:
        self.passing_countries: set[int] = set()  # this week's countries whose construction capacity is passed on
        self._cs_cache: tuple | None = None

    def sector_buildings(self, st: SimState) -> list[int]:
        """Ascending building indices whose canonical key is building.construction_sector (M4-0 cache).

        Derived from st.bldg_idx_to_key; recomputed whenever that list differs from the cached copy
        (new building, load, independence), checked with one C-level list comparison per call.
        """
        keys = st.bldg_idx_to_key
        cache = self._cs_cache
        if cache is None or cache[0] is not keys or cache[1] != keys:
            idx = [
                b for b in range(len(keys))
                if canonical_building_key(str(keys[b])) == "building.construction_sector"
            ]
            self._cs_cache = (keys, list(keys), idx)
            return idx
        return cache[2]

    def update_capacity(self, st: SimState) -> None:
        """Couple country_construction_capacity dynamically to operating construction_sector facilities (P1-01)."""
        n_bldgs = int(st.bldg_id.shape[0])
        cs_indices = [b for b in self.sector_buildings(st) if b < n_bldgs]
        if not cs_indices:
            return

        st.country_construction_capacity[:] = _construction_capacity_kernel(
            np.asarray(cs_indices, dtype=np.int64),
            int(st.country_id.shape[0]),
            st.bldg_is_bankrupt,
            st.bldg_level,
            st.bldg_region_id,
            st.region_owner_country_id,
            st.bldg_employment_ratio,
            st.bldg_efficiency,
            st.bldg_min_input_ratio,
            st.bldg_throttle,
        )

    def _countries_with_sourceless_projects(self, st: SimState, known: dict[int, bool], moving: list[int]) -> set[int]:
        """Countries with a queued project that lacks a material existing nowhere in the game: no building makes it, no
        store holds it, none is on its way (the rule new orders are refused by, so only older saves have such projects).

        Only there is capacity passed on. Every other queue, a shortage that ends by itself included, stays as it was."""
        return {int(q["country_id"]) for q in st.construction_queue
                if self._sourceless_material(st, q, known, moving) is not None}

    def _sourceless_material(self, st: SimState, item: dict, known: dict[int, bool], moving: list[int]) -> int | None:
        """First material this project still has to buy that exists nowhere, or None. ``known``: answers of this week."""
        held = item.get("materials_buffered", {})
        for gid_s, mq in sorted(item.get("materials_remaining", {}).items(), key=lambda x: int(x[0])):
            gid = int(gid_s)
            if float(mq) - float(held.get(gid_s, 0.0)) <= 1e-9:
                continue
            if gid not in known:
                known[gid] = good_has_source(gid, st.bldg_out_good_ids, st.region_stockpile, moving)
            if not known[gid]:
                return gid
        return None

    def prepare_orders(
        self, st: SimState,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict[int, tuple[int, float, float]]]:
        """Pack active construction projects' general-good demands into Stage 4 clearing buffers (P0-06)."""
        if not st.construction_queue:
            return (
                np.zeros(0, dtype=np.int32),
                np.full((0, 4), -1, dtype=np.int16),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros(0, dtype=np.float64),
                {},
            )

        ordered_items = sorted(
            st.construction_queue,
            key=lambda q: (int(q["country_id"]), int(q.get("priority_slot", 1)), int(q.get("queue_id", 0))),
        )
        rem_cap_by_country = {
            c: float(st.country_construction_capacity[c])
            for c in range(int(st.country_id.shape[0]))
        }

        cproj_market_l: list[int] = []
        cproj_good_ids_l: list[list[int]] = []
        cproj_order_qty_l: list[list[float]] = []
        cproj_escrow_l: list[float] = []
        prep_meta: dict[int, tuple[int, float, float]] = {}
        moving = st.escrow_good_id[(st.escrow_status == ESCROW_IN_TRANSIT) & (st.escrow_qty > 0.0)].tolist()
        known: dict[int, bool] = {}  # good -> does it exist anywhere (asked once a week)
        passing = self.passing_countries = self._countries_with_sourceless_projects(st, known, moving)
        wished_cap = dict(rem_cap_by_country)  # what is left if every project ahead got all the points it wishes for

        for item in ordered_items:
            cid = int(item["country_id"])
            if not (0 <= cid < st.country_id.shape[0]):
                continue
            r = int(item["region_id"])
            target_b = int(item["building_id"])
            if st.bldg_is_bankrupt[target_b] != 0:
                continue
            if st.country_construction_paused[cid] == 1 and int(item.get("priority_slot", 1)) > 0:
                continue
            cap_avail = rem_cap_by_country.get(cid, 0.0)
            req_pts = float(item["required_points"])
            pts_done = float(item["points_done"])
            rem_pts = max(0.0, req_pts - pts_done)
            if rem_pts <= 1e-6:
                continue
            if cap_avail <= 0.0:
                if cid in passing:
                    item["stalled_reason"] = STALL_WAITING_CAPACITY
                continue

            desired_pts = min(cap_avail, rem_pts)
            frac = min(1.0, desired_pts / rem_pts)
            idle = False
            if cid in passing:
                # A project that cannot make a point this week (a material that exists nowhere, or no deposit money left)
                # sets no capacity aside: it passes to the projects behind, as stage 6 does with the points really made.
                # Stage 6 still serves this one first, so the country's capacity is never spent twice.
                gone = self._sourceless_material(st, item, known, moving)
                idle = gone is not None or float(item.get("escrow_cash", 0.0)) <= 1e-9
                had_turn = wished_cap[cid] > 0.0
                wished_cap[cid] = max(0.0, wished_cap[cid] - rem_pts)
                if gone is not None and not had_turn:
                    # It never had a turn to buy: the capacity passed on is for the projects that can be built, not for
                    # piling up the other materials of one that cannot.
                    item["stalled_reason"] = f"MISSING_{GOOD_CODE_BY_ID[gone]}"
                    continue
            if not idle:
                rem_cap_by_country[cid] = max(0.0, cap_avail - desired_pts)

            mats_rem: dict[str, float] = item.get("materials_remaining", {})
            mats_buf: dict[str, float] = item.setdefault("materials_buffered", {})
            gids = [-1, -1, -1, -1]
            oqtys = [0.0, 0.0, 0.0, 0.0]
            slot = 0
            for gid_s in sorted(mats_rem.keys(), key=lambda x: int(x)):
                mq = float(mats_rem[gid_s])
                if mq <= 1e-9:
                    continue
                gid = int(gid_s)
                if 0 <= gid < GENERAL_GOOD_END and slot < 4:
                    need = max(0.0, mq * frac - float(mats_buf.get(gid_s, 0.0)))
                    if need > 1e-9:
                        gids[slot] = gid
                        oqtys[slot] = need
                        slot += 1

            qid = int(item.get("queue_id", 0))
            if slot > 0:
                row_idx = len(cproj_market_l)
                cproj_market_l.append(int(st.region_market_id[r]))
                cproj_good_ids_l.append(gids)
                cproj_order_qty_l.append(oqtys)
                cproj_escrow_l.append(float(item.get("escrow_cash", 0.0)))
                prep_meta[qid] = (row_idx, desired_pts, rem_pts)
            else:
                prep_meta[qid] = (-1, desired_pts, rem_pts)

        n_cproj = len(cproj_market_l)
        if n_cproj == 0:
            return (
                np.zeros(0, dtype=np.int32),
                np.full((0, 4), -1, dtype=np.int16),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros((0, 4), dtype=np.float64),
                np.zeros(0, dtype=np.float64),
                prep_meta,
            )

        return (
            np.asarray(cproj_market_l, dtype=np.int32),
            np.asarray(cproj_good_ids_l, dtype=np.int16),
            np.asarray(cproj_order_qty_l, dtype=np.float64),
            np.zeros((n_cproj, 4), dtype=np.float64),
            np.asarray(cproj_escrow_l, dtype=np.float64),
            prep_meta,
        )

    def _credit_service_fee(self, st: SimState, cid: int, fee: float) -> None:
        """Pay proportional construction service fee to country's construction_sector or treasury fallback."""
        if fee <= 0.0:
            return
        n_bldgs = int(st.bldg_id.shape[0])
        total_w = 0.0
        weights: list[tuple[int, float]] = []
        # M4-0: cached ascending construction_sector list, narrowed to this country's regions with one
        # vectorised owner lookup; the remaining checks and the float math are unchanged.
        cs_arr = np.asarray(self.sector_buildings(st), dtype=np.int64)
        cs_arr = cs_arr[cs_arr < n_bldgs]
        if cs_arr.size:
            cs_reg = st.bldg_region_id[cs_arr].astype(np.int64)
            ok = (cs_reg >= 0) & (cs_reg < st.region_id.shape[0])
            cs_arr = cs_arr[ok]
            cs_arr = cs_arr[st.region_owner_country_id[cs_reg[ok]] == cid]
        for b_np in cs_arr:
            b = int(b_np)
            if st.bldg_is_bankrupt[b] != 0 or st.bldg_level[b] <= 0:
                continue
            br = int(st.bldg_region_id[b])
            if 0 <= br < st.region_id.shape[0] and int(st.region_owner_country_id[br]) == cid:
                w = (
                    float(st.bldg_level[b])
                    * float(st.bldg_employment_ratio[b])
                    * float(st.bldg_efficiency[b])
                    * float(st.bldg_throttle[b])
                )
                if w > 0.0:
                    total_w += w
                    weights.append((b, w))
        if total_w > 0.0:
            for b, w in weights:
                st.bldg_revenue[b] += fee * (w / total_w)
        else:
            st.country_treasury[cid] += fee

    def _refund_escrow(self, st: SimState, cid: int, item: dict, amount: float) -> None:
        """Refund unused construction escrow proportionally back to original funding sources."""
        if amount <= 0.0:
            return
        if not (0 <= cid < st.country_id.shape[0]):
            return
        ft = max(0.0, float(item.get("funded_treasury", 0.0)))
        fi = max(0.0, float(item.get("funded_investment_pool", 0.0)))
        tot = ft + fi
        if tot > 1e-9 and fi > 0.0:
            inv_ret = amount * (fi / tot)
            treas_ret = amount - inv_ret
            st.country_investment_pool[cid] += inv_ret
            st.country_treasury[cid] += treas_ret
        else:
            st.country_treasury[cid] += amount

    def cancel(self, st: SimState, queue_id: int) -> bool:
        """Cancel an active construction project and refund remaining escrow proportionally to funding sources."""
        for idx, item in enumerate(st.construction_queue):
            if int(item.get("queue_id", -1)) == int(queue_id):
                cid = int(item.get("country_id", -1))
                rem = max(0.0, float(item.get("escrow_cash", 0.0)))
                self._refund_escrow(st, cid, item, rem)
                item["escrow_cash"] = 0.0
                st.construction_queue.pop(idx)
                return True
        return False

    def _pay_suppliers(self, st: SimState, region_id: int, gid: int, amount: float) -> None:
        """Credit strategic construction material purchase price from construction escrow to suppliers."""
        if amount <= 0.0:
            return
        prod_cap_r = 0.0
        contribs: list[tuple[int, float]] = []
        # M4-0: only this region's buildings, ascending (read from the live array, never stale)
        for b_np in np.flatnonzero(st.bldg_region_id == region_id):
            b = int(b_np)
            if st.bldg_is_bankrupt[b] != 0 or int(st.bldg_region_id[b]) != region_id:
                continue
            b_cap = 0.0
            for slot in range(4):
                if int(st.bldg_out_good_ids[b, slot]) == gid:
                    b_cap += (
                        float(st.bldg_out_qty_per_lvl[b, slot])
                        * float(st.bldg_level[b])
                        * float(st.bldg_employment_ratio[b])
                        * float(st.bldg_efficiency[b])
                    )
            if b_cap > 0.0:
                prod_cap_r += b_cap
                contribs.append((b, b_cap))
        if prod_cap_r > 0.0:
            for b, b_cap in contribs:
                st.bldg_revenue[b] += amount * (b_cap / prod_cap_r)
        else:
            r_owner = int(st.region_owner_country_id[region_id])
            st.country_treasury[r_owner] += amount

    def advance(
        self,
        st: SimState,
        cproj_good_ids: np.ndarray | None = None,
        cproj_alloc_qty: np.ndarray | None = None,
        cproj_escrow_cash: np.ndarray | None = None,
        prep_meta: dict[int, tuple[int, float, float]] | None = None,
    ) -> list[dict]:
        """Advance construction projects deterministically using real Stage 4 allocations, capacity & stockpiles; the week's
        completed buildings as events."""
        events: list[dict] = []
        if not st.construction_queue:
            return events

        n_markets = int(st.market_id.shape[0])
        ordered_items = sorted(
            st.construction_queue,
            key=lambda q: (int(q["country_id"]), int(q.get("priority_slot", 1)), int(q.get("queue_id", 0))),
        )
        rem_cap_by_country = {
            c: float(st.country_construction_capacity[c])
            for c in range(int(st.country_id.shape[0]))
        }

        # Apply Stage 4 general-good purchases into each project's delivered buffer
        if prep_meta and cproj_good_ids is not None and cproj_alloc_qty is not None and cproj_escrow_cash is not None:
            for item in ordered_items:
                qid = int(item.get("queue_id", 0))
                if qid not in prep_meta:
                    continue
                row_idx, _, _ = prep_meta[qid]
                if row_idx < 0:
                    continue
                item["escrow_cash"] = float(cproj_escrow_cash[row_idx])
                mats_buf: dict[str, float] = item.setdefault("materials_buffered", {})
                for slot in range(4):
                    gid = int(cproj_good_ids[row_idx, slot])
                    alloc = float(cproj_alloc_qty[row_idx, slot])
                    if 0 <= gid < GENERAL_GOOD_END and alloc > 0.0:
                        gid_s = str(gid)
                        mats_buf[gid_s] = float(mats_buf.get(gid_s, 0.0)) + alloc

        remaining_queue: list[dict] = []
        for item in ordered_items:
            cid = int(item["country_id"])
            if not (0 <= cid < st.country_id.shape[0]):
                continue
            r = int(item["region_id"])
            target_b = int(item["building_id"])
            if st.bldg_is_bankrupt[target_b] != 0 or int(st.region_owner_country_id[r]) != cid:
                # Refund unspent escrow cash proportionally to funding sources on bankrupt/ownership cancellation (BUG-05)
                self._refund_escrow(st, cid, item, max(0.0, float(item.get("escrow_cash", 0.0))))
                item["escrow_cash"] = 0.0
                continue

            if st.country_construction_paused[cid] == 1 and int(item.get("priority_slot", 1)) > 0:
                item["stalled_reason"] = "PAUSED"
                remaining_queue.append(item)
                continue

            req_pts = float(item["required_points"])
            pts_done = float(item["points_done"])
            rem_pts = max(0.0, req_pts - pts_done)

            if rem_pts <= 1e-6:
                item["stalled_reason"] = ""
                item["weeks_elapsed"] = int(item["weeks_elapsed"]) + 1
            else:
                cap_avail = rem_cap_by_country.get(cid, 0.0)
                if cap_avail <= 0.0:
                    if cid in self.passing_countries and prep_meta and int(item.get("queue_id", 0)) in prep_meta:
                        item["stalled_reason"] = STALL_WAITING_CAPACITY  # ordered, but the projects ahead used it all
                    remaining_queue.append(item)
                    continue

                qid = int(item.get("queue_id", 0))
                desired_pts = min(cap_avail, rem_pts)
                if prep_meta and qid in prep_meta:
                    desired_pts = min(desired_pts, float(prep_meta[qid][1]))
                if desired_pts <= 1e-9:
                    remaining_queue.append(item)
                    continue

                mats_rem: dict[str, float] = item.get("materials_remaining", {})
                mats_buf = item.setdefault("materials_buffered", {})
                frac = min(1.0, desired_pts / rem_pts)
                avail_ratio = 1.0
                missing_reason = ""
                mkt = int(st.region_market_id[r])
                strat_cost_desired = 0.0

                for gid_s in sorted(mats_rem.keys(), key=lambda x: int(x)):
                    mq = float(mats_rem[gid_s])
                    if mq <= 1e-9:
                        continue
                    gid = int(gid_s)
                    need = mq * frac
                    if need <= 1e-9:
                        continue
                    if STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END:
                        sp_idx = gid - STOCKPILE_OFFSET
                        avail = float(st.region_stockpile[r, sp_idx])
                        if avail <= 1e-9:
                            avail_ratio = 0.0
                            missing_reason = f"MISSING_{GOOD_CODE_BY_ID[gid]}"
                            break
                        avail_ratio = min(avail_ratio, avail / need)
                        p_unit = float(st.market_current_price[mkt, gid]) if 0 <= mkt < n_markets else 10.0
                        strat_cost_desired += need * max(0.0, p_unit)
                    elif 0 <= gid < GENERAL_GOOD_END:
                        avail = float(mats_buf.get(gid_s, 0.0))
                        if avail <= 1e-9:
                            avail_ratio = 0.0
                            missing_reason = f"MISSING_{GOOD_CODE_BY_ID[gid]}"
                            break
                        avail_ratio = min(avail_ratio, avail / need)

                init_cash = float(item.get("init_cash_cost", 0.0))
                if init_cash <= 0.0 and "init_cash_cost" not in item:
                    spec = get_construction_spec(str(item.get("canonical_key", item.get("module_key", ""))))
                    init_cash = float(spec.cash_cost) if spec is not None else float(item.get("escrow_cash", 0.0))
                svc_desired = max(0.0, 0.25 * init_cash * (desired_pts / max(1e-9, req_pts)))

                # Validate joint affordability across ALL strategic materials + service fee BEFORE advancing (BUG-04)
                escrow_avail = max(0.0, float(item.get("escrow_cash", 0.0)))
                total_cash_needed = strat_cost_desired + svc_desired
                if avail_ratio > 0.0 and total_cash_needed > escrow_avail + 1e-9:
                    if escrow_avail <= 1e-9:
                        avail_ratio = 0.0
                        missing_reason = "INSUFFICIENT_ESCROW"
                    else:
                        cash_ratio = escrow_avail / total_cash_needed
                        if cash_ratio < avail_ratio:
                            avail_ratio = cash_ratio
                            missing_reason = "INSUFFICIENT_ESCROW"

                actual_pts = desired_pts * avail_ratio
                if actual_pts <= 1e-9:
                    # Where capacity is passed on, one that had no turn keeps the reason the order stage gave it
                    if cid not in self.passing_countries or not prep_meta or qid in prep_meta:
                        item["stalled_reason"] = missing_reason or "NO_MATERIALS"
                    remaining_queue.append(item)
                    continue

                # Consume actually delivered general materials & affordable region strategic stockpiles
                item["stalled_reason"] = "" if avail_ratio >= 0.9999 else missing_reason
                use_frac = min(1.0, actual_pts / rem_pts)
                for gid_s in sorted(list(mats_rem.keys()), key=lambda x: int(x)):
                    mq = float(mats_rem[gid_s])
                    if mq <= 1e-9:
                        mats_rem[gid_s] = 0.0
                        continue
                    used = min(mq, mq * use_frac)
                    gid = int(gid_s)
                    if STRATEGIC_MARKET_START <= gid < STRATEGIC_MARKET_END:
                        sp_idx = gid - STOCKPILE_OFFSET
                        used = min(used, float(st.region_stockpile[r, sp_idx]))
                        p_unit = float(st.market_current_price[mkt, gid]) if 0 <= mkt < n_markets else 10.0
                        rem_escrow = max(0.0, float(item.get("escrow_cash", 0.0)))
                        if p_unit > 1e-9:
                            used = min(used, rem_escrow / p_unit)
                        st.region_stockpile[r, sp_idx] -= used
                        st.tick_goods_consumed[gid] += used
                        pay = min(rem_escrow, used * max(0.0, p_unit))
                        if pay > 0.0:
                            item["escrow_cash"] = rem_escrow - pay
                            self._pay_suppliers(st, r, gid, pay)
                    elif 0 <= gid < GENERAL_GOOD_END:
                        buf_amt = float(mats_buf.get(gid_s, 0.0))
                        used = min(used, buf_amt)
                        mats_buf[gid_s] = max(0.0, buf_amt - used)
                    mats_rem[gid_s] = max(0.0, mq - used)

                svc_fee = min(
                    max(0.0, float(item.get("escrow_cash", 0.0))),
                    0.25 * init_cash * (actual_pts / max(1e-9, req_pts)),
                )
                if svc_fee > 0.0:
                    item["escrow_cash"] = max(0.0, float(item.get("escrow_cash", 0.0)) - svc_fee)
                    self._credit_service_fee(st, cid, svc_fee)

                rem_cap_by_country[cid] = max(0.0, cap_avail - actual_pts)
                item["points_done"] = pts_done + actual_pts
                item["weeks_elapsed"] = int(item["weeks_elapsed"]) + 1

            if float(item["points_done"]) + 1e-6 >= req_pts and int(item["weeks_elapsed"]) >= int(item["min_weeks"]):
                old_lvl = int(st.bldg_level[target_b])
                new_lvl = old_lvl + 1
                st.bldg_level[target_b] = new_lvl
                tot_slots = 0
                tot_emp = 0
                # ETS-M5-B r3: only at the 2035 Shackleton lunar base (internal region code and scenario start year,
                # never a display name or array number) does a new building (level 0 -> 1) hire, before this week's
                # payroll, just the region's idle workers of the same profession, as an added level already does
                # everywhere. Everywhere else a new building still opens with its template jobs filled (unchanged).
                b_region = int(st.bldg_region_id[target_b])
                lunar_base = (int(st.start_year) == M5B_LUNAR_BASE_START_YEAR
                              and 0 <= b_region < len(st.region_idx_to_code)
                              and st.region_idx_to_code[b_region] in M5B_LUNAR_BASE_CODES)
                idle_by_prof = (self.idle_workers_by_profession(st, b_region)
                                if old_lvl > 0 or lunar_base else None)
                for p in range(PROFESSION_COUNT):
                    s_val = int(st.bldg_job_slots[target_b, p])
                    if old_lvl > 0:
                        new_s = (s_val * new_lvl) // old_lvl
                    else:
                        new_s = 20 if p in (4, 6) else (10 if p == 2 else 0)
                    st.bldg_job_slots[target_b, p] = new_s
                    if old_lvl == 0 and lunar_base:
                        hire = min(new_s, int(idle_by_prof[p]))
                        st.bldg_employed_by_prof[target_b, p] = hire
                        idle_by_prof[p] -= hire
                    elif old_lvl == 0:
                        st.bldg_employed_by_prof[target_b, p] = new_s
                    elif idle_by_prof is not None and new_s > s_val and idle_by_prof[p] > 0:
                        # Staff the added level from this region's idle workers of the same profession (a new
                        # building starts fully staffed too). Weekly hiring only draws on unemployed pops, so
                        # an added level otherwise stayed empty and its wage rate rose 2% a week until the
                        # building's profit, and the owner's dividends, were gone.
                        hire = min(new_s - s_val, int(idle_by_prof[p]))
                        st.bldg_employed_by_prof[target_b, p] += hire
                        idle_by_prof[p] -= hire
                    tot_slots += new_s
                    tot_emp += int(st.bldg_employed_by_prof[target_b, p])
                if tot_slots > 0:
                    st.bldg_employment_ratio[target_b] = np.float32(min(1.0, tot_emp / tot_slots))

                # Explicit bounded working-capital grant for new/cash-starved sites; refund remainder to treasury
                escrow_cash = float(item.get("escrow_cash", 0.0))
                init_cash = float(item.get("init_cash_cost", 0.0))
                if init_cash <= 0.0:
                    spec = get_construction_spec(str(item.get("canonical_key", item.get("module_key", ""))))
                    init_cash = float(spec.cash_cost) if spec is not None else escrow_cash
                wc_grant = 0.0
                if old_lvl == 0 or float(st.bldg_cash_reserve[target_b]) < 1000.0:
                    wc_grant = min(escrow_cash, 0.15 * init_cash)
                    st.bldg_cash_reserve[target_b] += wc_grant
                    escrow_cash -= wc_grant
                item["working_capital_grant"] = float(item.get("working_capital_grant", 0.0)) + wc_grant
                if escrow_cash > 0.0:
                    self._refund_escrow(st, cid, item, escrow_cash)
                item["escrow_cash"] = 0.0

                events.append(
                    {
                        "type": "CONSTRUCTION_COMPLETE",
                        "country_id": cid,
                        "region_id": r,
                        "building_id": target_b,
                        "module_key": item["module_key"],
                        "new_level": new_lvl,
                    }
                )
            else:
                remaining_queue.append(item)

        st.construction_queue = remaining_queue
        return events

    def idle_workers_by_profession(self, st: SimState, region: int) -> np.ndarray:
        """Workers of each profession in region not holding a job (pops minus jobs filled), never negative."""
        idle = np.zeros(PROFESSION_COUNT, dtype=np.int64)
        in_r = (st.pop_region_id == region) & (st.pop_size > 0)
        prof = st.pop_profession[in_r].astype(np.int64)
        ok = (prof >= 0) & (prof < PROFESSION_COUNT)
        np.add.at(idle, prof[ok], st.pop_size[in_r][ok].astype(np.int64))
        working = (st.bldg_region_id == region) & (st.bldg_level > 0)
        if np.any(working):
            idle -= st.bldg_employed_by_prof[working].astype(np.int64).sum(axis=0)
        idle[PROF_UNEMPLOYED] = 0
        np.maximum(idle, 0, out=idle)
        return idle
