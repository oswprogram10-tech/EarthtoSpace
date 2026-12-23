"""ETS-M4 1836 livelihood account audit R1: developer diagnostic, read-only, OFF unless this script is run.

Shows, from the game's own arrays and its own stage-7 income ledger, how each group of people in a scenario using
pop model v2 lives. That scenario is 1836.

* **People vs jobs.** For each profession, the whole cohort head count is shown next to the facility job slots and
  the jobs actually filled. The cohort is everyone the profession's income supports, so it is not a count of
  workers. Building-side employment (``bldg_employed_by_prof``) is the only employment the game records.
  - People outside a filled facility job get the status ``UNKNOWN_INACTIVE_OR_UNEMPLOYED``. The game has no data
    to tell the economically inactive from the unemployed, so this tool never splits them.
  - It never adds a participation rate, an age split, a worker/dependent split or own consumption.
* **Real income.** Income comes from the ledger rows this week's stage 7 actually wrote, by kind: wages, net
  dividends, public pay, public transfers and the savings levy paid. Nothing is estimated.
* **Need before the cash cap.** This is the game's own basket target cost for the week (``pop_basket_target_cost``,
  stage 3). The game computes it before it cuts each order to the cohort's cash. It is shown next to what was
  actually bought (``pop_basket_spent``). It depends on the cohort's current SoL tier, so it is the game's basket
  rule, not a historical subsistence need. It is valued at the previous week's market price, while purchases are
  made at this week's buyer price, so spent can exceed it. Before the first week it is not computed (null).
* **Cash concentration.** Person-weighted: the share of cash held by the top 10 % and top 1 % of people, and the
  share of people whose cash is below their own need before the cap. Farmers and everyone else are shown apart.
* **Week-0 capacity.** Job slots times wage rate, shown for all professions (the total wage bill) and for farmer
  jobs alone. The two are never mixed.

Nothing in the game is changed. The tool reads copies of the arrays after a week has finished. It reads the
ledger's raw row lists, not its cached views, so it does not even fill the ledger's cache. ``--compare`` checks
this by running the same game with and without the audit and comparing the state hash every week and the save
bytes at the end. The game, its saves, its rules and its data never import or call this module.

R2 (optional, bounded long run; the default limit stays 52 weeks):

* ``--long`` allows up to 2600 weeks. The R1 account is then read only at the checkpoints (default 0/52/260/520/1040/
  2600), and a compact weekly global series is kept. Definitions are written into every output (``definitions``).
* **Per-tick capture.** While an audited game runs, the engine's own stage-3 and stage-4 functions are wrapped. They
  are called unchanged, and the pop rows are only copied after them. The wrappers are removed afterwards.
* **Staple chain, physical, per 1000 people.** The staple is the game's basket 1 (grain, packaged food, fish). For it
  the tool shows:
  - the target now, i.e. before the cash cap (base 10 x the SoL tier multiplier);
  - each initial cohort's own week-1 target, held fixed as a benchmark;
  - the order after the cash cap;
  - the quantity actually delivered in stage 4;
  - the pre-market cash/order shortfall (target - order) and the order quantity not delivered after the order
    (order - delivered). Its cause is not split: it is not a measure of supply shortage or sufficiency.
* **Stage 7 and stage 8.** The tool also shows the stage-7 ledger income of the same tick and the stage-8 nominal
  fulfilment (money).
* **Groups.** All of this is population-weighted for global, farm/other, country, profession and country x
  profession, both for all cohorts and for the cohorts whose UID existed at week 0. ``--track-uid`` traces single
  cohorts (default UID 3678).
* **Mass balance.** The engine's money and goods identities are checked every week.
* **Parity.** ``--no-audit`` and ``--parity`` compare a run with the audit and one without it, run in separate
  processes: every weekly hash, the final save and the checkpoint saves. ``--parity`` passes only when the first
  file is an audit-OFF run and the second an audit-ON run of the same scenario, seed, AI setting, weeks and
  checkpoints, each with exactly weeks + 1 non-empty hashes, a final save SHA-256 and one checkpoint save SHA-256
  per checkpoint (long runs; none in short runs), all identical.

The tool adds no simulation rule, makes no policy decision and resets no baseline. It only reads.

Usage (repository root; at most 52 weeks unless --long):
    python tools/livelihood_account_audit.py --weeks 52 --seed 42 --out <file.json>
    python tools/livelihood_account_audit.py --weeks 52 --seed 42 --no-ai --compare --out <file.json>
    python tools/livelihood_account_audit.py --long --weeks 2600 --seed 42 --out on.json
    python tools/livelihood_account_audit.py --long --weeks 2600 --seed 42 --no-audit --out off.json
    python tools/livelihood_account_audit.py --parity off.json on.json
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from game.core.constants import PROF_FARMER, PROF_NAME_BY_ID, PROFESSION_COUNT  # noqa: E402
from game.population import income_ledger as il  # noqa: E402

MAX_WEEKS = 52
LONG_MAX_WEEKS = 2600  # only with allow_long / --long (R2)
STATUS_OUTSIDE_JOBS = "UNKNOWN_INACTIVE_OR_UNEMPLOYED"
STATUS_NO_JOB_SLOTS = "NO_FACILITY_JOBS_FOR_PROFESSION"
NEED_SOURCE = ("pop_basket_target_cost: game basket target at the current SoL tier, valued at the previous week's "
               "market price, before the cash cap; purchases are at this week's buyer price, so spent/need can exceed 1")
INCOME_KINDS = {
    "wage": (il.WAGE,),
    "dividend": (il.DIVIDEND,),
    "public_pay": (il.ADMIN_SALARY, il.MILITARY_PAY, il.EDUCATION_PAY, il.RELIGION_PUBLIC),
    "public_transfer": (il.PUBLIC_TRANSFER,),
}
PAID_KINDS = {"savings_levy": (il.SAVINGS_LEVY,)}
GROUP_FARM, GROUP_OTHER = "FARMER", "OTHER"


def _copy(a) -> np.ndarray:
    return np.array(a, copy=True)


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))


# ---------------------------------------------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------------------------------------------
def _ledger_rows(state) -> dict[str, np.ndarray] | None:
    """This week's stage-7 ledger rows, payer/payee mapped to the CURRENT pop rows (-1: no current row).

    Built from the raw row lists, so the ledger object (and its cache) is left exactly as the engine left it."""
    led = il.current(state)
    if led is None:
        return None

    def cat(parts, dt):
        return np.concatenate([np.asarray(p) for p in parts]).astype(dt) if parts else np.zeros(0, dtype=dt)

    a = {"kind": cat(led.kind, np.int8), "payer_type": cat(led.payer_type, np.int8), "payer": cat(led.payer, np.int64),
         "payee_type": cat(led.payee_type, np.int8), "payee": cat(led.payee, np.int64),
         "amount": cat(led.amount, np.float64)}
    fu = _copy(led.frame_uid.get("pop", np.zeros(0, dtype=np.int64)))
    pos = il.rows_of_uids(_copy(state.pop_uid), fu) if fu.shape[0] else np.zeros(0, dtype=np.int64)
    for col, tcol in (("payer", "payer_type"), ("payee", "payee_type")):
        m = a[tcol] == il.ENT_POP
        idx = a[col].copy()
        if m.any():
            idx[m] = pos[a[col][m]]
        a[col + "_now"] = idx
    a["week"] = np.array([int(led.week)])
    a["closed"] = np.array([1 if led.frame_end is not None else 0])
    return a


def _pop_flows(state, rows: dict[str, np.ndarray] | None, n_p: int) -> dict[str, np.ndarray]:
    out = {k: np.zeros(n_p, dtype=np.float64) for k in (*INCOME_KINDS, *PAID_KINDS)}
    if rows is None:
        return out
    for name, kinds in INCOME_KINDS.items():
        m = (rows["payee_type"] == il.ENT_POP) & (rows["payee_now"] >= 0) & np.isin(rows["kind"], kinds)
        out[name] = np.bincount(rows["payee_now"][m], weights=rows["amount"][m], minlength=n_p)[:n_p]
    for name, kinds in PAID_KINDS.items():
        m = (rows["payer_type"] == il.ENT_POP) & (rows["payer_now"] >= 0) & np.isin(rows["kind"], kinds)
        out[name] = np.bincount(rows["payer_now"][m], weights=rows["amount"][m], minlength=n_p)[:n_p]
    return out


def capacity(state) -> dict:
    """Facility job slots, filled jobs and weekly wage capacity (slots x wage rate), all professions vs farmer.

    Capacity is not a payment: the ledger shows what was paid."""
    slots = _copy(state.bldg_job_slots).astype(np.int64)
    filled = _copy(state.bldg_employed_by_prof).astype(np.int64)
    lvl = _copy(state.bldg_level)
    live = lvl > 0
    rate = _copy(state.bldg_wage_rate).astype(np.float64)
    slots[~live] = 0
    filled[~live] = 0
    return {
        "job_slots_all": int(slots.sum()), "job_slots_farmer": int(slots[:, PROF_FARMER].sum()),
        "jobs_filled_all": int(filled.sum()), "jobs_filled_farmer": int(filled[:, PROF_FARMER].sum()),
        "wage_capacity_all_per_week": float((slots.sum(axis=1) * rate).sum()),
        "wage_capacity_farmer_per_week": float((slots[:, PROF_FARMER] * rate).sum()),
        "wage_at_filled_all_per_week": float((filled.sum(axis=1) * rate).sum()),
        "wage_at_filled_farmer_per_week": float((filled[:, PROF_FARMER] * rate).sum()),
        "farm_levels_with_farmer_jobs": int(lvl[live & (slots[:, PROF_FARMER] > 0)].sum()),
    }


def _top_share(cash_pp: np.ndarray, people: np.ndarray, frac: float) -> float:
    """Share of all cash held by the richest ``frac`` of people (cohorts split at the boundary)."""
    tot_people = float(people.sum())
    tot_cash = float((cash_pp * people).sum())
    if tot_people <= 0.0 or tot_cash <= 0.0:
        return 0.0
    order = np.lexsort((np.arange(cash_pp.shape[0]), -cash_pp))  # richest first, ties by row (stable)
    want = frac * tot_people
    held = 0.0
    for i in order.tolist():
        take = min(float(people[i]), want)
        if take <= 0.0:
            break
        held += take * float(cash_pp[i])
        want -= take
    return held / tot_cash


def _concentration(cash: np.ndarray, need: np.ndarray, people: np.ndarray, need_ok: bool = True) -> dict:
    n = people.astype(np.float64)
    ok = n > 0
    cash_pp = np.where(ok, cash / np.where(ok, n, 1.0), 0.0)
    tot = float(n.sum())
    below = ok & (cash < need)
    return {
        "people": int(people.sum()),
        "cash": float(cash.sum()),
        "top10pct_people_cash_share": _top_share(cash_pp[ok], n[ok], 0.10),
        "top1pct_people_cash_share": _top_share(cash_pp[ok], n[ok], 0.01),
        "people_share_cash_below_need_before_cap": ((float(n[below].sum()) / tot) if tot > 0 else 0.0) if need_ok else None,
    }


def _group_row(mask_p: np.ndarray, size, cash, need, spent, flows, slots_q, filled_q, need_ok: bool = True) -> dict:
    people = int(size[mask_p].sum())
    filled = int(filled_q)
    inc = {k: float(flows[k][mask_p].sum()) for k in INCOME_KINDS}
    paid = {k: float(flows[k][mask_p].sum()) for k in PAID_KINDS}
    received = float(sum(inc.values()))
    nd = float(need[mask_p].sum())
    sp = float(spent[mask_p].sum())
    row = {
        "people": people,
        "cohorts": int(mask_p.sum()),
        "job_slots": int(slots_q),
        "jobs_filled": filled,
        "people_outside_filled_jobs": max(people - filled, 0),
        "outside_status": STATUS_OUTSIDE_JOBS if int(slots_q) > 0 else STATUS_NO_JOB_SLOTS,
        "ledger_income": inc,
        "ledger_paid": paid,
        "ledger_received_total": received,
        "ledger_net": received - float(sum(paid.values())),
        "need_before_cash_cap": nd if need_ok else None,
        "basket_spent": sp,
        "cash": float(cash[mask_p].sum()),
        "per_person_week": {
            "ledger_received": received / people if people else 0.0,
            "need_before_cash_cap": (nd / people if people else 0.0) if need_ok else None,
            "basket_spent": sp / people if people else 0.0,
        },
        "received_over_need": received / nd if need_ok and nd > 0 else None,
        "spent_over_need": sp / nd if need_ok and nd > 0 else None,
    }
    if people < filled:
        row["warning"] = "jobs_filled exceeds people"
    return row


def measure(state, detail: bool = True) -> dict:
    """One week's livelihood account (read-only). ``detail`` adds the per-region rows."""
    n_p = int(state.pop_size.shape[0])
    size = _copy(state.pop_size).astype(np.int64)
    prof = _copy(state.pop_profession).astype(np.int64)
    preg = _copy(state.pop_region_id).astype(np.int64)
    cash = _copy(state.pop_cash).astype(np.float64)
    need = _copy(state.pop_basket_target_cost).astype(np.float64)
    spent = _copy(state.pop_basket_spent).astype(np.float64)
    own = _copy(state.region_owner_country_id).astype(np.int64)
    codes = list(state.country_idx_to_code)
    rcodes = list(state.region_idx_to_code) if len(state.region_idx_to_code) == int(own.shape[0]) else \
        [f"R{int(r)}" for r in range(int(own.shape[0]))]
    n_c, n_r = len(codes), int(own.shape[0])
    alive = size > 0
    rows = _ledger_rows(state)
    flows = _pop_flows(state, rows, n_p)

    slots = _copy(state.bldg_job_slots).astype(np.int64)
    filled = _copy(state.bldg_employed_by_prof).astype(np.int64)
    live = _copy(state.bldg_level) > 0
    slots[~live] = 0
    filled[~live] = 0
    breg = _copy(state.bldg_region_id).astype(np.int64)
    slots_rq = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int64)
    filled_rq = np.zeros((n_r, PROFESSION_COUNT), dtype=np.int64)
    np.add.at(slots_rq, breg, slots)
    np.add.at(filled_rq, breg, filled)
    slots_cq = np.zeros((n_c, PROFESSION_COUNT), dtype=np.int64)
    filled_cq = np.zeros((n_c, PROFESSION_COUNT), dtype=np.int64)
    np.add.at(slots_cq, own, slots_rq)
    np.add.at(filled_cq, own, filled_rq)
    pc = own[preg]
    farm_p = prof == PROF_FARMER
    need_ok = int(state.current_week) > 0  # stage 3 has not run before the first week: no need computed yet

    def row(mask, s_vec, f_vec, q_sel):
        return _group_row(mask & alive, size, cash, need, spent, flows, int(s_vec[q_sel].sum()), int(f_vec[q_sel].sum()),
                          need_ok)

    def conc(mask):
        m = alive & mask
        return _concentration(cash[m], need[m], size[m], need_ok)

    all_q = np.ones(PROFESSION_COUNT, dtype=bool)
    farm_q = np.zeros(PROFESSION_COUNT, dtype=bool)
    farm_q[PROF_FARMER] = True
    other_q = ~farm_q
    g_slots, g_filled = slots_cq.sum(axis=0), filled_cq.sum(axis=0)

    out: dict = {
        "week": int(state.current_week),
        "ledger_week": int(rows["week"][0]) if rows is not None else None,
        "ledger_present": rows is not None,
        "need_source": NEED_SOURCE,
        "need_computed": need_ok,
        # ledger money paid to cohort rows that have 0 people at the end of the tick (kept apart, never dropped)
        "ledger_income_to_empty_cohorts": {k: float(flows[k][~alive].sum()) for k in (*INCOME_KINDS, *PAID_KINDS)},
        "empty_cohort_rows": int((~alive).sum()),
        "capacity": capacity(state),
        "global": row(np.ones(n_p, dtype=bool), g_slots, g_filled, all_q),
        "farm_vs_other": {GROUP_FARM: row(farm_p, g_slots, g_filled, farm_q),
                          GROUP_OTHER: row(~farm_p, g_slots, g_filled, other_q)},
        "by_profession": {},
        "by_country": {},
        "concentration": {
            "global": conc(np.ones(n_p, dtype=bool)),
            GROUP_FARM: conc(farm_p),
            GROUP_OTHER: conc(~farm_p),
        },
    }
    for q in range(PROFESSION_COUNT):
        sel = np.zeros(PROFESSION_COUNT, dtype=bool)
        sel[q] = True
        out["by_profession"][PROF_NAME_BY_ID[q]] = row(prof == q, g_slots, g_filled, sel)
    for c in sorted(range(n_c), key=lambda i: codes[i]):
        cm = pc == c
        out["by_country"][codes[c]] = {
            "all": row(cm, slots_cq[c], filled_cq[c], all_q),
            GROUP_FARM: row(cm & farm_p, slots_cq[c], filled_cq[c], farm_q),
            GROUP_OTHER: row(cm & ~farm_p, slots_cq[c], filled_cq[c], other_q),
            "concentration": conc(cm),
        }
    if detail:
        out["by_region"] = {}
        for r in sorted(range(n_r), key=lambda i: rcodes[i]):
            rm = preg == r
            out["by_region"][rcodes[r]] = {
                "country": codes[own[r]] if 0 <= own[r] < n_c else None,
                GROUP_FARM: row(rm & farm_p, slots_rq[r], filled_rq[r], farm_q),
                GROUP_OTHER: row(rm & ~farm_p, slots_rq[r], filled_rq[r], other_q),
            }
    out["checks"] = checks(state, out, rows)
    return out


def checks(state, rep: dict, rows: dict[str, np.ndarray] | None) -> list[str]:
    """Reconciliation. An empty list means every check passed."""
    bad: list[str] = []
    g = rep["global"]
    for key in ("people", "cash", "need_before_cash_cap", "basket_spent", "ledger_received_total", "jobs_filled"):
        if g[key] is None:
            continue
        by_c = sum(v["all"][key] for v in rep["by_country"].values())
        by_q = sum(v[key] for v in rep["by_profession"].values())
        by_fo = rep["farm_vs_other"][GROUP_FARM][key] + rep["farm_vs_other"][GROUP_OTHER][key]
        for name, val in (("countries", by_c), ("professions", by_q), ("farm+other", by_fo)):
            if not _close(float(val), float(g[key])):
                bad.append(f"{key}: sum over {name} {val!r} != global {g[key]!r}")
    cap = rep["capacity"]
    if cap["jobs_filled_all"] != g["jobs_filled"]:
        bad.append("capacity jobs_filled_all != global jobs_filled")
    if rows is None:
        return bad
    if int(rows["closed"][0]) != 1:
        bad.append("income ledger not closed")
    else:
        errs = il.check(state, copy.deepcopy(il.current(state)))  # a copy: check() fills the ledger's cache
        bad.extend(f"income_ledger.check: {e}" for e in errs)
    amt, kind = rows["amount"], rows["kind"]
    wage_rows = float(amt[np.isin(kind, (il.WAGE, il.WAGE_UNPLACED))].sum())
    paid = float(_copy(state.bldg_wages_paid).sum())
    if not _close(wage_rows, paid):
        bad.append(f"ledger WAGE+WAGE_UNPLACED {wage_rows!r} != sum bldg_wages_paid {paid!r}")
    for name, kinds in INCOME_KINDS.items():
        m = (rows["payee_type"] == il.ENT_POP) & np.isin(kind, kinds)
        to_pops = float(amt[m].sum())
        no_row = float(amt[m & (rows["payee_now"] < 0)].sum())
        empty = rep["ledger_income_to_empty_cohorts"][name]
        if not _close(to_pops, g["ledger_income"][name] + empty + no_row):
            bad.append(f"{name}: ledger rows to pops {to_pops!r} != current rows {g['ledger_income'][name]!r} "
                       f"+ cohorts with 0 people {empty!r} + rows without a current pop {no_row!r}")
    return bad


# ---------------------------------------------------------------------------------------------------------------
# running
# ---------------------------------------------------------------------------------------------------------------
def _reversed_scenario(path: str, tmp: Path) -> str:
    root = Path(__file__).resolve().parents[1]
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    raw["countries"] = list(reversed(raw["countries"]))
    if "geography" in raw:
        raw["geography"] = dict(raw["geography"])
        raw["geography"]["geo_dir"] = str(root / "assets" / "maps" / "earth")
    out = tmp / ("rev_" + Path(path).name)
    out.write_text(json.dumps(raw), encoding="utf-8")
    return str(out)


# ---------------------------------------------------------------------------------------------------------------
# R2: per-tick capture (stages 3/4) and the livelihood block (long runs)
# ---------------------------------------------------------------------------------------------------------------
STAPLE_BASKET = 0  # the game's basket 1 "basic staple" (grain, packaged food, fish); these goods are in no other basket


def staple_good_ids() -> np.ndarray:
    from game.population.baskets import BASKET_GOOD_IDS

    g = np.asarray(BASKET_GOOD_IDS[STAPLE_BASKET], dtype=np.int64)
    return g[g >= 0]


def staple_target_qty(size: np.ndarray, sol: np.ndarray) -> np.ndarray:
    """The game's own staple quantity before the cash cap: base qty x size/1000 x SoL tier multiplier."""
    from game.population.baskets import BASKET_BASE_QTY, BASKET_MIN_SOL, sol_tier_multiplier

    mult = np.array([sol_tier_multiplier(float(x)) for x in sol.tolist()], dtype=np.float64)
    q = float(BASKET_BASE_QTY[STAPLE_BASKET]) * size.astype(np.float64) / 1000.0 * mult
    return np.where(sol.astype(np.float64) >= float(BASKET_MIN_SOL[STAPLE_BASKET]), q, 0.0)


class TickCapture:
    """Copies of the pop rows right after stage 3 (orders) and stage 4 (market) of every tick.

    Installed only while an audited game runs: the engine's own stage-3 and stage-4 functions are called unchanged and
    their results are only copied. Nothing is written to the state; --compare proves it (hashes and save bytes)."""

    def __init__(self, state):
        self.state = state
        self.s3: dict[str, np.ndarray] | None = None
        self.s4: dict[str, np.ndarray] | None = None
        self._saved: tuple | None = None
        self._staple = staple_good_ids()

    def _after_s3(self) -> None:
        st = self.state
        self.s3 = {"uid": _copy(st.pop_uid).astype(np.int64), "size": _copy(st.pop_size).astype(np.int64),
                   "sol": _copy(st.pop_sol).astype(np.float64), "cash": _copy(st.pop_cash).astype(np.float64),
                   "region": _copy(st.pop_region_id).astype(np.int64),
                   "prof": _copy(st.pop_profession).astype(np.int64),
                   "target_cost": _copy(st.pop_basket_target_cost).astype(np.float64),
                   "staple_order": _copy(st.pop_order_good_qty[:, self._staple]).sum(axis=1)}
        self.s4 = None

    def _after_s4(self) -> None:
        st = self.state
        self.s4 = {"uid": _copy(st.pop_uid).astype(np.int64),
                   "staple_alloc": _copy(st.pop_alloc_good_qty[:, self._staple]).sum(axis=1),
                   "spent": _copy(st.pop_basket_spent).astype(np.float64)}

    def __enter__(self):
        import game.core.engine as eng

        o3, o4 = eng.stage3_compute_pop_orders, eng.stage4_clear_markets_and_trade

        def s3(state, *a, **k):
            r = o3(state, *a, **k)
            if state is self.state:
                self._after_s3()
            return r

        def s4(state, *a, **k):
            r = o4(state, *a, **k)
            if state is self.state:
                self._after_s4()
            return r

        self._saved = (o3, o4)
        eng.stage3_compute_pop_orders, eng.stage4_clear_markets_and_trade = s3, s4
        return self

    def __exit__(self, *exc):
        import game.core.engine as eng

        eng.stage3_compute_pop_orders, eng.stage4_clear_markets_and_trade = self._saved
        return False


def _tick_rows(state, cap: TickCapture, init_bench: dict[int, float]) -> dict[str, np.ndarray] | None:
    """Per stage-3 row of the tick just played: the staple chain, stage-7 ledger income and stage-8 fulfilment."""
    s3, s4 = cap.s3, cap.s4
    if s3 is None or s4 is None:
        return None
    n = s3["uid"].shape[0]
    bad: list[str] = []
    if not np.array_equal(s4["uid"], s3["uid"]):
        bad.append("pop rows moved between stage 3 and stage 4")
    target = staple_target_qty(s3["size"], s3["sol"])
    tc, cash = s3["target_cost"], s3["cash"]
    scale = np.where((tc > cash) & (tc > 0.0), np.maximum(0.0, cash / np.where(tc > 0.0, tc, 1.0)), 1.0)
    ordered = s3["staple_order"]
    chk = (scale > 1e-9) & (target > 0.0)
    if chk.any():  # the game's scaled order divided by its scale must give back the game's unscaled staple quantity
        rel = np.abs(ordered[chk] / scale[chk] - target[chk]) / np.maximum(1e-12, target[chk])
        if float(rel.max()) > 1e-6:
            bad.append(f"staple target formula differs from the game's order by {float(rel.max()):.3e}")
    delivered = s4["staple_alloc"]
    # stage 7 (frame rows are the stage-3 rows of the same tick)
    led = il.current(state)
    inc = {k: np.zeros(n, dtype=np.float64) for k in (*INCOME_KINDS, *PAID_KINDS)}
    if led is not None:
        rows = _ledger_rows(state)
        fu = np.asarray(led.frame_uid.get("pop", np.zeros(0)), dtype=np.int64)
        if not np.array_equal(fu, s3["uid"]):
            bad.append("stage-7 frame rows differ from the stage-3 rows")
        for name, kinds in INCOME_KINDS.items():
            m = (rows["payee_type"] == il.ENT_POP) & np.isin(rows["kind"], kinds)
            inc[name] = np.bincount(rows["payee"][m], weights=rows["amount"][m], minlength=n)[:n]
        for name, kinds in PAID_KINDS.items():
            m = (rows["payer_type"] == il.ENT_POP) & np.isin(rows["kind"], kinds)
            inc[name] = np.bincount(rows["payer"][m], weights=rows["amount"][m], minlength=n)[:n]
    else:
        bad.append("no stage-7 ledger")
    # stage 8 (end of tick), matched by UID
    now = il.rows_of_uids(_copy(state.pop_uid), s3["uid"])
    has = now >= 0
    ful = np.full(n, np.nan)
    ful[has] = _copy(state.pop_basket_fulfillment)[now[has]]
    cash_end = np.full(n, np.nan)
    cash_end[has] = _copy(state.pop_cash)[now[has]]
    sol_end = np.full(n, np.nan)
    sol_end[has] = _copy(state.pop_sol)[now[has]].astype(np.float64)
    bench = np.array([init_bench.get(int(u), np.nan) for u in s3["uid"].tolist()], dtype=np.float64)
    return {"uid": s3["uid"], "size": s3["size"], "region": s3["region"], "prof": s3["prof"], "sol": s3["sol"],
            "cash_premarket": cash, "target_cost": tc, "spent": s4["spent"], "cash_scale": scale,
            "staple_target": target, "staple_ordered": ordered, "staple_delivered": delivered,
            "bench_per1000": bench, "fulfillment_s8": ful, "cash_end": cash_end, "sol_end": sol_end,
            "has_end_row": has, "inc": inc, "problems": bad}


def _agg(t: dict, m: np.ndarray) -> dict:
    """Population-weighted group of stage-3 rows ``m`` (per 1000 people per week)."""
    sz = t["size"].astype(np.float64)
    m = m & (t["size"] > 0)
    ppl = float(sz[m].sum())
    if ppl <= 0.0:
        return {"people": 0, "cohorts": 0}
    k = 1000.0 / ppl

    def s(a):
        return float(a[m].sum())

    mb = m & np.isfinite(t["bench_per1000"])
    pb = float(sz[mb].sum())
    me = m & t["has_end_row"]
    pe = float(sz[me].sum())
    target, ordered, deliv = s(t["staple_target"]), s(t["staple_ordered"]), s(t["staple_delivered"])
    out = {
        "people": int(ppl), "cohorts": int(m.sum()),
        "staple_per1000": {
            "target_now": target * k,
            "ordered_after_cash_cap": ordered * k,
            "delivered_physical": deliv * k,
            "premarket_cash_order_shortfall": (target - ordered) * k,
            "postorder_undelivered_cause_unsplit": (ordered - deliv) * k,
            "initial_fixed_benchmark": (float((t["bench_per1000"][mb] * sz[mb]).sum()) / pb) if pb > 0 else None,
            "delivered_matched_initial": (float(t["staple_delivered"][mb].sum()) * 1000.0 / pb) if pb > 0 else None,
            "people_with_initial_benchmark": int(pb),
        },
        "nominal_per1000": {
            "need_before_cash_cap": s(t["target_cost"]) * k,
            "cash_premarket": s(t["cash_premarket"]) * k,
            "basket_spent": s(t["spent"]) * k,
            "cash_end_of_tick": (float(t["cash_end"][me].sum()) * 1000.0 / pe) if pe > 0 else None,
        },
        "stage7_per1000": {name: s(t["inc"][name]) * k for name in (*INCOME_KINDS, *PAID_KINDS)},
        "stage8_nominal_fulfillment_popweighted": (float((t["fulfillment_s8"][me] * sz[me]).sum()) / pe) if pe > 0 else None,
        "sol_premarket_popweighted": float((t["sol"][m] * sz[m]).sum()) / ppl,
        "share_people_order_cut_by_cash": float(sz[m & (t["cash_scale"] < 1.0)].sum()) / ppl,
    }
    sp = out["staple_per1000"]
    sp["delivered_over_target_now"] = sp["delivered_physical"] / sp["target_now"] if sp["target_now"] > 0 else None
    b, dm = sp["initial_fixed_benchmark"], sp["delivered_matched_initial"]
    sp["delivered_over_initial_benchmark"] = dm / b if b else None
    return out


def livelihood(state, t: dict, init_uids: np.ndarray, track: list[int]) -> dict:
    """The livelihood block of one tick: global, farm/other, country, profession, country x profession, matched UIDs."""
    own = _copy(state.region_owner_country_id).astype(np.int64)
    codes = list(state.country_idx_to_code)
    rcodes = list(state.region_idx_to_code) if len(state.region_idx_to_code) == int(own.shape[0]) else \
        [f"R{int(r)}" for r in range(int(own.shape[0]))]
    n = t["uid"].shape[0]
    allm = np.ones(n, dtype=bool)
    matched = np.isin(t["uid"], init_uids)
    farm = t["prof"] == PROF_FARMER
    pc = own[t["region"]]
    out: dict = {"global": _agg(t, allm), "matched_initial_uids": _agg(t, matched),
                 "farm_vs_other": {GROUP_FARM: _agg(t, farm), GROUP_OTHER: _agg(t, ~farm)},
                 "farm_vs_other_matched": {GROUP_FARM: _agg(t, farm & matched), GROUP_OTHER: _agg(t, ~farm & matched)},
                 "by_country": {}, "by_profession": {}, "by_country_profession_matched": {}, "tracked_uids": {},
                 # stage-7 money to rows with 0 people at stage 3 (not in any per-1000 figure; shown, never dropped)
                 "stage7_to_cohorts_empty_at_stage3": {k: float(t["inc"][k][t["size"] <= 0].sum())
                                                       for k in (*INCOME_KINDS, *PAID_KINDS)},
                 "cohorts_empty_at_stage3": int((t["size"] <= 0).sum()),
                 "problems": list(t["problems"])}
    for c in sorted(range(len(codes)), key=lambda i: codes[i]):
        cm = pc == c
        if not cm.any():
            continue
        out["by_country"][codes[c]] = _agg(t, cm)
        for q in range(PROFESSION_COUNT):
            mm = cm & (t["prof"] == q) & matched
            if mm.any():
                out["by_country_profession_matched"][f"{codes[c]}:{PROF_NAME_BY_ID[q]}"] = _agg(t, mm)
    for q in range(PROFESSION_COUNT):
        qm = t["prof"] == q
        if qm.any():
            out["by_profession"][PROF_NAME_BY_ID[q]] = _agg(t, qm)
    for u in track:
        i = np.nonzero(t["uid"] == int(u))[0]
        if i.shape[0] == 0:
            out["tracked_uids"][str(u)] = None
            continue
        i = int(i[0])
        row = _agg(t, np.arange(n) == i)
        row.update({"region": rcodes[int(t["region"][i])], "country": codes[int(own[t["region"][i]])],
                    "profession": PROF_NAME_BY_ID[int(t["prof"][i])],
                    "sol_end": float(t["sol_end"][i]) if np.isfinite(t["sol_end"][i]) else None})
        out["tracked_uids"][str(u)] = row
    return out


def _mass_balance(state, goods_start: np.ndarray, money_start: float) -> dict:
    """The engine's own conservation identities for one tick (read-only; not raised, recorded)."""
    from game.core.constants import GOOD_CODE_BY_ID

    end = state.snapshot_all_goods()
    exp = goods_start + state.tick_goods_produced - state.tick_goods_consumed - state.tick_goods_lost
    err = end - exp
    g = int(np.argmax(np.abs(err)))
    money_end = state.total_system_money()
    m_exp = money_start + float(state.tick_money_minted) - float(state.tick_money_burned)
    st_ids = staple_good_ids()
    return {"goods_max_abs_err": float(np.abs(err).max()), "goods_worst": GOOD_CODE_BY_ID[g],
            "goods_max_rel_err": float((np.abs(err) / np.maximum(1.0, np.abs(exp))).max()),
            "staple_max_abs_err": float(np.abs(err[st_ids]).max()),
            "money_abs_err": float(abs(money_end - m_exp)),
            "money_rel_err": float(abs(money_end - m_exp) / max(1.0, abs(m_exp))),
            "money_total": float(money_end)}


DEFAULT_CHECKPOINTS = (0, 52, 260, 520, 1040, 2600)


def run(scenario: str, weeks: int, seed: int, all_ai: bool, audit: bool, detail_weeks: set[int] | None = None,
        save_to: str | None = None, reverse_countries: bool = False, allow_long: bool = False,
        checkpoints: tuple[int, ...] | None = None, track_uids: list[int] | None = None,
        save_checkpoints_dir: str | None = None) -> dict:
    """Play ``weeks`` weeks (1..52; with ``allow_long`` 1..2600).

    With ``audit``, the R1 account is read after every week of a short run, or at the checkpoints of a long run. The
    per-tick stage-3/4 capture feeds the R2 livelihood block at the checkpoints and a small weekly global series.
    The engine's money and goods identities are checked every week. ``save_checkpoints_dir`` also saves the game at
    each checkpoint (audit or not), so the save bytes can be compared."""
    limit = LONG_MAX_WEEKS if allow_long else MAX_WEEKS
    if not 1 <= int(weeks) <= limit:
        raise ValueError(f"weeks must be 1..{limit}" + ("" if allow_long else " (targeted diagnostic; --long allows more)"))
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore

    with tempfile.TemporaryDirectory() as td:
        path = _reversed_scenario(scenario, Path(td)) if reverse_countries else scenario
        core = SimulationCore.load_scenario(path, seed=seed)
    st = core.state
    weeks = int(weeks)
    cps = sorted({int(c) for c in (checkpoints or DEFAULT_CHECKPOINTS) if 0 <= int(c) <= weeks} | {weeks})
    long_run = weeks > MAX_WEEKS
    report_weeks = set(cps) if long_run else set(range(weeks + 1))
    detail_weeks = set(detail_weeks or ({0, 1, weeks} | (set(cps) if long_run else set())))
    track = [int(u) for u in (track_uids if track_uids is not None else [3678])]
    res: dict = {"scenario": Path(scenario).name, "seed": int(seed), "all_ai": bool(all_ai), "audit": bool(audit),
                 "weeks": weeks, "reverse_countries": bool(reverse_countries), "checkpoints": cps,
                 "hash": [st.compute_state_hash()], "reports": {}, "livelihood": {}, "weekly": [],
                 "checkpoint_save_sha256": {}, "definitions": DEFINITIONS}
    init_uids = _copy(st.pop_uid).astype(np.int64)
    init_bench: dict[int, float] = {}
    if audit:
        res["reports"]["0"] = measure(st, detail=0 in detail_weeks)
        res["initial_uids"] = int(init_uids.shape[0])
    n_c = int(st.country_id.shape[0])

    def save_cp(wk: int) -> None:
        if save_checkpoints_dir is None or wk not in cps:
            return
        import hashlib

        from game.core.persistence import save_simulation

        p = Path(save_checkpoints_dir) / f"w{wk:04d}.sgs"
        save_simulation(core, p)
        res["checkpoint_save_sha256"][str(wk)] = hashlib.sha256(p.read_bytes()).hexdigest()
        p.unlink()

    save_cp(0)
    mb_worst: dict = {}
    cap = TickCapture(st) if audit else None
    ctx = cap if cap is not None else _Null()
    with ctx:
        for _w in range(weeks):
            if all_ai:
                core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
            if audit:
                goods0, money0 = st.snapshot_all_goods(), st.total_system_money()
            core.step_week()
            wk = int(st.current_week)
            if audit:
                mb = _mass_balance(st, goods0, money0)
                for k in ("goods_max_abs_err", "goods_max_rel_err", "staple_max_abs_err", "money_abs_err", "money_rel_err"):
                    if mb[k] > mb_worst.get(k, (-1.0, 0))[0]:
                        mb_worst[k] = (mb[k], wk) if k != "goods_max_abs_err" else (mb[k], wk, mb["goods_worst"])
                t = _tick_rows(st, cap, init_bench)
                if t is not None:
                    if wk == 1:  # initial fixed benchmark: each initial cohort's own staple target per 1000 at week 1
                        ok = (t["size"] > 0) & np.isin(t["uid"], init_uids)
                        per = np.where(ok, t["staple_target"] * 1000.0 / np.maximum(1, t["size"]), np.nan)
                        init_bench.update({int(u): float(x) for u, x, o in zip(t["uid"].tolist(), per.tolist(), ok.tolist()) if o})
                        t["bench_per1000"] = np.array([init_bench.get(int(u), np.nan) for u in t["uid"].tolist()])
                    g = _agg(t, np.ones(t["uid"].shape[0], dtype=bool))
                    fo = (_agg(t, t["prof"] == PROF_FARMER))
                    res["weekly"].append(_weekly_row(wk, g, fo, mb, t))
                    if wk in cps:
                        res["livelihood"][str(wk)] = livelihood(st, t, init_uids, track)
                if wk in report_weeks:
                    res["reports"][str(wk)] = measure(st, detail=wk in detail_weeks)
            res["hash"].append(st.compute_state_hash())
            save_cp(wk)
    if audit:
        res["mass_balance_worst"] = {k: list(v) for k, v in mb_worst.items()}
    if save_to:
        from game.core.persistence import save_simulation

        save_simulation(core, save_to)
    return res


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _r(x):
    return None if x is None else round(float(x), 6)


def _weekly_row(wk: int, g: dict, fo: dict, mb: dict, t: dict) -> list:
    """One compact weekly row (see WEEKLY_COLUMNS)."""
    sp, fsp = g["staple_per1000"], fo.get("staple_per1000", {})
    return [wk, g["people"], _r(sp["target_now"]), _r(sp["ordered_after_cash_cap"]), _r(sp["delivered_physical"]),
            _r(fsp.get("target_now")), _r(fsp.get("delivered_physical")), _r(fsp.get("delivered_over_initial_benchmark")),
            _r(g["stage8_nominal_fulfillment_popweighted"]), _r(g["stage7_per1000"]["wage"]),
            _r(g["stage7_per1000"]["public_transfer"]), _r(fo.get("nominal_per1000", {}).get("cash_premarket")),
            _r(g["share_people_order_cut_by_cash"]), _r(mb["goods_max_abs_err"]), _r(mb["money_abs_err"]),
            len(t["problems"])]


WEEKLY_COLUMNS = ["week", "people", "staple_target_per1000", "staple_ordered_per1000", "staple_delivered_per1000",
                  "farmer_staple_target_per1000", "farmer_staple_delivered_per1000",
                  "farmer_matched_delivered_over_initial_benchmark", "stage8_nominal_fulfillment",
                  "stage7_wage_per1000", "stage7_public_transfer_per1000", "farmer_cash_premarket_per1000",
                  "share_people_order_cut_by_cash", "goods_max_abs_err", "money_abs_err", "problems"]

DEFINITIONS = {
    "unit": "per 1000 people per week, population-weighted by the stage-3 cohort size of the same tick",
    "staple": "the game's basket 1 (grain, packaged food, fish); these goods are ordered by no other basket",
    "staple_target_now": "base 10 x size/1000 x the game's SoL tier multiplier at stage 3 (before the cash cap)",
    "initial_fixed_benchmark": "each initial cohort's own staple target per 1000 at week 1, held fixed (UID-matched)",
    "ordered_after_cash_cap": "the game's stage-3 staple order after scaling to the cohort's cash",
    "delivered_physical": "staple quantity allocated to the cohort in stage 4 (pop_alloc_good_qty)",
    "premarket_cash_order_shortfall": "target_now - ordered (cut by cash before the market)",
    "postorder_undelivered_cause_unsplit": ("ordered - delivered: the stage-3 order quantity not delivered in stage 4. "
                                            "The cause is NOT split (supply, the cohort's cash when the market clears, "
                                            "the allocation, or anything else); not a supply shortage or sufficiency "
                                            "measure"),
    "stage7": "ledger rows of the same tick paid to (wage, dividend, public pay, public transfer) or by (savings levy) the cohort",
    "stage8_nominal_fulfillment": "pop_basket_fulfillment after stage 8 (money spent / basket target cost, capped at 1), matched by UID",
    "matched_initial_uids": "cohorts whose UID existed at week 0",
    "outside_filled_jobs": "UNKNOWN_INACTIVE_OR_UNEMPLOYED: never split, never assumed",
    "mass_balance": "engine identities each tick: goods end = start + produced - consumed - lost; money end = start + minted - burned",
}


def compare(scenario: str, weeks: int, seed: int, all_ai: bool, allow_long: bool = False,
            checkpoints: tuple[int, ...] | None = None, track_uids: list[int] | None = None) -> dict:
    """Same game with and without the audit: hashes every week and the save bytes (final, and at each checkpoint of
    a long run) must be identical."""
    with tempfile.TemporaryDirectory() as td:
        off_p, on_p = os.path.join(td, "off.sgs"), os.path.join(td, "on.sgs")
        cd_off, cd_on = os.path.join(td, "cpoff"), os.path.join(td, "cpon")
        os.makedirs(cd_off)
        os.makedirs(cd_on)
        kw = dict(allow_long=allow_long, checkpoints=checkpoints, track_uids=track_uids)
        off = run(scenario, weeks, seed, all_ai, audit=False, save_to=off_p,
                  save_checkpoints_dir=cd_off if weeks > MAX_WEEKS else None, **kw)
        on = run(scenario, weeks, seed, all_ai, audit=True, save_to=on_p,
                 save_checkpoints_dir=cd_on if weeks > MAX_WEEKS else None, **kw)
        b_off, b_on = Path(off_p).read_bytes(), Path(on_p).read_bytes()
    return _parity(off, on, b_off, b_on) | {"audited": on}


def _parity(off: dict, on: dict, b_off: bytes | None = None, b_on: bytes | None = None) -> dict:
    import hashlib

    diff = [i for i, (a, b) in enumerate(zip(off["hash"], on["hash"])) if a != b]
    out = {"weeks_compared": len(off["hash"]), "hash_first_diff_week": diff[0] if diff else None,
           "hash_final": on["hash"][-1], "hash_identical": not diff and len(off["hash"]) == len(on["hash"]),
           "checkpoint_saves_identical": off.get("checkpoint_save_sha256", {}) == on.get("checkpoint_save_sha256", {}),
           "checkpoint_save_sha256": on.get("checkpoint_save_sha256", {})}
    if b_off is not None:
        out.update({"save_sha256_off": hashlib.sha256(b_off).hexdigest(), "save_sha256_on": hashlib.sha256(b_on).hexdigest(),
                    "save_identical": b_off == b_on})
    else:
        out.update({"save_sha256_off": off.get("final_save_sha256"), "save_sha256_on": on.get("final_save_sha256"),
                    "save_identical": off.get("final_save_sha256") == on.get("final_save_sha256")})
    return out


_SETTINGS = ("scenario", "seed", "all_ai", "weeks", "checkpoints", "reverse_countries")
_HEX = frozenset("0123456789abcdef")


def _is_sha256(x) -> bool:
    """A SHA-256 hex digest exactly as this tool writes it: 64 lowercase hex characters."""
    return isinstance(x, str) and len(x) == 64 and set(x) <= _HEX


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def run_problems(rep, role: str) -> list[str]:
    """Why one finished run file is not a well-formed run of this tool for ``role`` ("OFF" or "ON"); empty if it is.

    Checked on each file alone, so two files carrying the same invalid data can never match each other:
    * ``audit`` is exactly ``false`` for OFF and ``true`` for ON;
    * settings have their own types: ``scenario`` a non-empty file name, ``seed`` and ``weeks`` integers (weeks
      1..2600), ``all_ai`` and ``reverse_countries`` booleans;
    * ``checkpoints`` is a non-empty, strictly increasing list of integer weeks within 0..weeks whose last entry is
      the final week (the tool always adds it). Other entries, week 0 included, are whatever the run declared;
    * ``hash`` holds exactly weeks + 1 state hashes, each a SHA-256 digest, all different (every state hash covers
      its own week number, so a repeated hash is copied data);
    * ``final_save_sha256`` is a SHA-256 digest;
    * ``checkpoint_save_sha256``: a long run (more than 52 weeks) has exactly one digest per declared checkpoint, keyed
      by the week written as a plain integer, all different, and the final week's digest equals the final save
      (both are the same game state); a short run has none;
    * ``reports``: ON has one per audited week (every week of a short run; week 0 and the checkpoints of a long run);
      OFF has none;
    * R5: the evidence itself (``evidence_problems``): every report, livelihood block and weekly row is complete,
      finite and agrees with its key and with the rest of the file. This shows a file is well formed and
      consistent, not that a real run made it.
    """
    if not isinstance(rep, dict):
        return [f"{role}: not a run report (got {type(rep).__name__})"]
    want_audit = role == "ON"
    probs: list[str] = []
    if rep.get("audit") is not want_audit:
        probs.append(f"{role}: 'audit' must be {want_audit} (got {rep.get('audit')!r})")
    sc = rep.get("scenario")
    if not (isinstance(sc, str) and sc.strip() == sc and sc and "/" not in sc and "\\" not in sc):
        probs.append(f"{role}: 'scenario' must be a non-empty file name (got {sc!r})")
    if not _is_int(rep.get("seed")):
        probs.append(f"{role}: 'seed' must be an integer (got {rep.get('seed')!r})")
    for k in ("all_ai", "reverse_countries"):
        if not isinstance(rep.get(k), bool):
            probs.append(f"{role}: {k!r} must be true or false (got {rep.get(k)!r})")
    weeks = rep.get("weeks")
    if not (_is_int(weeks) and 1 <= weeks <= LONG_MAX_WEEKS):
        return probs + [f"{role}: 'weeks' must be an integer 1..{LONG_MAX_WEEKS} (got {weeks!r})"]
    cps = rep.get("checkpoints")
    cps_ok = (isinstance(cps, list) and cps and all(_is_int(c) and 0 <= c <= weeks for c in cps)
              and all(a < b for a, b in zip(cps, cps[1:])) and cps[-1] == weeks)
    if not cps_ok:
        probs.append(f"{role}: 'checkpoints' must be a non-empty increasing list of integer weeks 0..{weeks} "
                     f"ending with the final week {weeks} (got {cps!r})")
    h = rep.get("hash")
    if not isinstance(h, list) or len(h) != weeks + 1:
        probs.append(f"{role}: need exactly {weeks + 1} weekly state hashes "
                     f"(got {len(h) if isinstance(h, list) else type(h).__name__})")
    else:
        bad = [i for i, x in enumerate(h) if not _is_sha256(x)]
        if bad:
            probs.append(f"{role}: malformed or blank state hash at weeks {bad[:10]}")
        elif len(set(h)) != len(h):
            dup = next(i for i, x in enumerate(h) if h.index(x) != i)
            probs.append(f"{role}: state hash of week {dup} repeats an earlier week (copied data)")
    fin = rep.get("final_save_sha256")
    if not _is_sha256(fin):
        probs.append(f"{role}: no well-formed final save SHA-256 (got {fin!r})")
    got = rep.get("checkpoint_save_sha256")
    if not isinstance(got, dict):
        probs.append(f"{role}: 'checkpoint_save_sha256' must be a map (got {type(got).__name__})")
    elif cps_ok:
        want = [str(c) for c in cps] if weeks > MAX_WEEKS else []
        if sorted(got) != sorted(want):
            probs.append(f"{role}: checkpoint saves must be keyed exactly {want} (got {sorted(got)})")
        elif not all(_is_sha256(v) for v in got.values()):
            probs.append(f"{role}: malformed checkpoint save SHA-256")
        elif len(set(got.values())) != len(got):
            probs.append(f"{role}: two checkpoints carry the same save SHA-256 (copied data)")
        elif want and got[str(weeks)] != fin:
            probs.append(f"{role}: the final week's checkpoint save differs from the final save")
    reps = rep.get("reports")
    if not isinstance(reps, dict):
        probs.append(f"{role}: 'reports' must be a map (got {type(reps).__name__})")
    elif cps_ok:
        want_r = (sorted({0, *cps} if weeks > MAX_WEEKS else range(weeks + 1)) if want_audit else [])
        if sorted(reps) != sorted(str(w) for w in want_r):
            probs.append(f"{role}: audited week reports must be exactly weeks {want_r[:8]}{'...' if len(want_r) > 8 else ''}"
                         f" (got {len(reps)} keys)")
    if not probs:
        probs += evidence_problems(rep, role)  # R5: the content of the evidence, not only its keys
    return probs


# ---- R5/R6: the evidence objects of a run file ----------------------------------------------------------------
# A run file is checked against what this tool writes and against the identities that tie its own objects together
# (a week's report, the next week's weekly row, the checkpoint's livelihood block, the worst errors). That shows a file
# is well formed, complete and agrees with itself - structural plausibility. It cannot prove that a real run made the
# file: a careful forger who recomputes every dependent number can write a consistent file. No cryptographic
# authenticity is claimed; only the hashes and save SHA-256 that both files share are compared as run identity.

_TOP_KEYS_OFF = frozenset({"all_ai", "audit", "checkpoint_save_sha256", "checkpoints", "checks_failed_weeks",
                           "definitions", "final_save_sha256", "hash", "livelihood", "livelihood_problem_checkpoints",
                           "reports", "reverse_countries", "scenario", "seed", "weekly", "weekly_columns",
                           "weekly_problem_weeks", "weeks"})
_TOP_KEYS_ON = _TOP_KEYS_OFF | {"initial_uids", "mass_balance_worst"}
_LEDGER_KINDS = (*INCOME_KINDS, *PAID_KINDS)
# the R2 tool wrote ``postorder_undelivered_cause_unsplit`` under its earlier name (renamed in R3, same number)
_LEGACY_UNDELIVERED = "postorder_supply_shortfall"
_MB_KEYS = ("goods_max_abs_err", "goods_max_rel_err", "staple_max_abs_err", "money_abs_err", "money_rel_err")
_ROUND = 5.1e-7  # a weekly value is rounded to 6 decimals: at most half a unit of 1e-6 (plus float noise)


class _StrictJSONError(ValueError):
    pass


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise _StrictJSONError(f"duplicate key {k!r}")
        out[k] = v
    return out


def _no_constant(name):
    raise _StrictJSONError(f"non-finite number {name}")


def load_run_json(text: str):
    """Strict reading of a run file: a repeated key in one object, or NaN / Infinity, is an error (not last-wins)."""
    return json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_no_constant)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _nonneg_int(x) -> bool:
    return _is_int(x) and x >= 0


def _canon_week(k, weeks: int) -> bool:
    return isinstance(k, str) and k.isdigit() and str(int(k)) == k and 0 <= int(k) <= weeks


def _nonfinite(obj, path: str = "file", out: list | None = None) -> list:
    """Paths of NaN / Infinity anywhere in the file (a file read in memory, not through ``load_run_json``)."""
    out = [] if out is None else out
    if isinstance(obj, float) and not math.isfinite(obj):
        out.append(path)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _nonfinite(v, f"{path}.{k}", out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _nonfinite(v, f"{path}[{i}]", out)
    return out


class _Ev:
    """Collects at most a few problems per file, each with the path of the value."""

    def __init__(self, role: str):
        self.role, self.probs, self.nv = role, [], []

    def not_verified(self, what: str) -> None:
        """A statement the file makes that nothing else in the file can confirm or contradict (R7)."""
        self.nv.append(what)

    def bad(self, path: str, what: str) -> None:
        if len(self.probs) < 20:
            self.probs.append(f"{self.role}: {path}: {what}")

    def keys(self, obj, path: str, need: set, optional: set = frozenset()) -> bool:
        if not isinstance(obj, dict):
            self.bad(path, f"must be an object (got {type(obj).__name__})")
            return False
        miss, extra = need - set(obj), set(obj) - need - set(optional)
        if miss or extra:
            self.bad(path, f"keys missing {sorted(miss)[:6]} / unexpected {sorted(map(str, extra))[:6]}")
            return False
        return True

    def num(self, obj: dict, key: str, path: str, nullable: bool = False) -> None:
        v = obj.get(key)
        if v is None and nullable:
            return
        if not _num(v):
            self.bad(f"{path}.{key}", f"must be a finite number (got {v!r})")

    def nnint(self, obj: dict, key: str, path: str) -> None:
        if not _nonneg_int(obj.get(key)):
            self.bad(f"{path}.{key}", f"must be a non-negative integer (got {obj.get(key)!r})")

    def strlist(self, obj: dict, key: str, path: str) -> None:
        v = obj.get(key)
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            self.bad(f"{path}.{key}", "must be a list of texts")

    def close(self, a, b, path: str, what: str, rel: float = 1e-6) -> None:
        if not (_num(a) and _num(b)):
            self.bad(path, f"{what}: {a!r} / {b!r} are not both numbers")
        elif abs(a - b) > rel * max(1.0, abs(a), abs(b)):
            self.bad(path, f"{what}: {a!r} != {b!r}")


# -- the week report (measure) -----------------------------------------------------------------------------------
_ROW_SUMS = ("people", "cohorts", "job_slots", "jobs_filled", "cash", "basket_spent", "ledger_received_total",
             "ledger_net", "need_before_cash_cap")


def _row_values(r: dict) -> dict:
    """The additive figures of a group row (ledger kinds by name)."""
    out = {k: r[k] for k in _ROW_SUMS if r[k] is not None}
    out.update({f"ledger_income.{k}": v for k, v in r["ledger_income"].items()})
    out.update({f"ledger_paid.{k}": v for k, v in r["ledger_paid"].items()})
    return out


def _sum_ev(ev: _Ev, parts: list, whole: dict, path: str, name: str) -> None:
    w = _row_values(whole)
    for k, v in w.items():
        ev.close(sum(_row_values(p)[k] for p in parts), v, f"{path}.{k}", f"sum over {name} differs")


def _group_row_ev(ev: _Ev, r, path: str, need_ok: bool, ledger: bool) -> None:
    need = {"people", "cohorts", "job_slots", "jobs_filled", "people_outside_filled_jobs", "outside_status",
            "ledger_income", "ledger_paid", "ledger_received_total", "ledger_net", "need_before_cash_cap",
            "basket_spent", "cash", "per_person_week", "received_over_need", "spent_over_need"}
    if not ev.keys(r, path, need, {"warning"}):
        return
    n0 = len(ev.probs)
    for k in ("people", "cohorts", "job_slots", "jobs_filled", "people_outside_filled_jobs"):
        ev.nnint(r, k, path)
    if r["outside_status"] not in (STATUS_OUTSIDE_JOBS, STATUS_NO_JOB_SLOTS):
        ev.bad(f"{path}.outside_status", f"unknown status {r['outside_status']!r}")
    for k in ("ledger_received_total", "ledger_net", "basket_spent", "cash"):
        ev.num(r, k, path)
    for k in ("basket_spent", "need_before_cash_cap"):  # R8: never negative (cash may be anything: not bounded)
        if _num(r.get(k)) and r[k] < 0:
            ev.bad(f"{path}.{k}", f"{r[k]!r}: a basket cost or spending is never negative")
    for k, kinds in (("ledger_income", INCOME_KINDS), ("ledger_paid", PAID_KINDS)):
        if ev.keys(r[k], f"{path}.{k}", set(kinds)):
            for kk in kinds:
                ev.num(r[k], kk, f"{path}.{k}")
                if _num(r[k][kk]) and r[k][kk] < 0:
                    ev.bad(f"{path}.{k}.{kk}", "a ledger payment is never negative")
    nd = r["need_before_cash_cap"]
    if need_ok:
        ev.num(r, "need_before_cash_cap", path)
    elif nd is not None:
        ev.bad(f"{path}.need_before_cash_cap", "must be null before week 1")
    for k in ("received_over_need", "spent_over_need"):
        if need_ok and _num(nd) and nd > 0:
            ev.num(r, k, path)
        elif r[k] is not None:
            ev.bad(f"{path}.{k}", "must be null when the need is missing or 0")
    pp = r["per_person_week"]
    if ev.keys(pp, f"{path}.per_person_week", {"ledger_received", "need_before_cash_cap", "basket_spent"}):
        ev.num(pp, "ledger_received", f"{path}.per_person_week")
        ev.num(pp, "basket_spent", f"{path}.per_person_week")
        if need_ok:
            ev.num(pp, "need_before_cash_cap", f"{path}.per_person_week")
        elif pp["need_before_cash_cap"] is not None:
            ev.bad(f"{path}.per_person_week.need_before_cash_cap", "must be null before week 1")
    if len(ev.probs) > n0:
        return
    # identities of one row (the tool computes each of these from the same sums)
    ev.close(sum(r["ledger_income"].values()), r["ledger_received_total"], path,
             "ledger_received_total is not the sum of ledger_income")
    ev.close(r["ledger_received_total"] - sum(r["ledger_paid"].values()), r["ledger_net"], path,
             "ledger_net is not received minus paid")
    ppl = r["people"]
    for k, src in (("ledger_received", "ledger_received_total"), ("basket_spent", "basket_spent"),
                   ("need_before_cash_cap", "need_before_cash_cap")):
        if r[src] is not None:
            ev.close(pp[k], r[src] / ppl if ppl else 0.0, f"{path}.per_person_week.{k}", "is not the total per person")
    if need_ok and nd > 0:
        ev.close(r["received_over_need"], r["ledger_received_total"] / nd, f"{path}.received_over_need", "ratio")
        ev.close(r["spent_over_need"], r["basket_spent"] / nd, f"{path}.spent_over_need", "ratio")
    if r["people_outside_filled_jobs"] != max(ppl - r["jobs_filled"], 0):
        ev.bad(f"{path}.people_outside_filled_jobs", "is not people minus jobs filled")
    if ("warning" in r) != (ppl < r["jobs_filled"]):
        ev.bad(f"{path}.warning", "present exactly when jobs filled exceed people")
    if r["cohorts"] == 0 and (ppl or r["cash"] or r["basket_spent"] or (nd or 0.0)):
        ev.bad(path, "a group with no cohort holds no people, cash, need or spending")
    if not ledger and (r["ledger_received_total"] or r["ledger_net"] or any(r["ledger_income"].values())
                       or any(r["ledger_paid"].values())):
        ev.bad(path, "holds ledger money although the report says no ledger is present")


def _concentration_ev(ev: _Ev, c, path: str, need_ok: bool, group: dict | None) -> None:
    if not ev.keys(c, path, {"people", "cash", "top10pct_people_cash_share", "top1pct_people_cash_share",
                             "people_share_cash_below_need_before_cap"}):
        return
    ev.nnint(c, "people", path)
    ev.num(c, "cash", path)
    shares = ["top10pct_people_cash_share", "top1pct_people_cash_share"]
    if need_ok:
        shares.append("people_share_cash_below_need_before_cap")
    elif c["people_share_cash_below_need_before_cap"] is not None:
        ev.bad(f"{path}.people_share_cash_below_need_before_cap", "must be null before week 1")
    for k in shares:
        ev.num(c, k, path)
        if _num(c[k]) and not 0.0 <= c[k] <= 1.0 + 1e-9:
            ev.bad(f"{path}.{k}", "must be a share within 0..1")
    if _num(c["top10pct_people_cash_share"]) and _num(c["top1pct_people_cash_share"]) \
            and c["top1pct_people_cash_share"] > c["top10pct_people_cash_share"] + 1e-12:
        ev.bad(path, "the richest 1 % cannot hold more than the richest 10 %")
    if isinstance(group, dict) and _nonneg_int(group.get("people")) and _num(group.get("cash")):
        if c["people"] != group["people"]:
            ev.bad(f"{path}.people", "differs from the people of its group row")
        ev.close(c["cash"], group["cash"], f"{path}.cash", "differs from the cash of its group row")


def _week_report_ev(ev: _Ev, key: str, r) -> None:
    path = f"reports[{key}]"
    need = {"week", "ledger_week", "ledger_present", "need_source", "need_computed", "ledger_income_to_empty_cohorts",
            "empty_cohort_rows", "capacity", "global", "farm_vs_other", "by_profession", "by_country", "concentration",
            "checks"}
    if not ev.keys(r, path, need, {"by_region"}):
        return
    wk = int(key)
    if r["week"] != wk or not _is_int(r["week"]):
        ev.bad(f"{path}.week", f"is {r['week']!r}, not the week of its key")
        return
    need_ok = wk > 0
    if r["need_computed"] is not need_ok:
        ev.bad(f"{path}.need_computed", f"must be {need_ok} at week {wk}")
    ledger = r["ledger_present"]
    if not isinstance(ledger, bool):
        ev.bad(f"{path}.ledger_present", "must be true or false")
        return
    if ledger:
        if r["ledger_week"] != wk - 1 or not _is_int(r["ledger_week"]):  # the ledger of the tick that ended at wk
            ev.bad(f"{path}.ledger_week", f"must be {wk - 1} (got {r['ledger_week']!r})")
    elif r["ledger_week"] is not None:
        ev.bad(f"{path}.ledger_week", "must be null when no ledger is present")
    if r["need_source"] != NEED_SOURCE:
        ev.bad(f"{path}.need_source", "differs from this tool's text")
    emp, p = r["ledger_income_to_empty_cohorts"], f"{path}.ledger_income_to_empty_cohorts"
    if ev.keys(emp, p, set(_LEDGER_KINDS)):
        for k in _LEDGER_KINDS:
            ev.num(emp, k, p)
            if _num(emp[k]) and (emp[k] < 0 or (not ledger and emp[k] != 0)):
                ev.bad(f"{p}.{k}", "must be 0 or more, and 0 without a ledger")
    ev.nnint(r, "empty_cohort_rows", path)
    cap = r["capacity"]
    cap_ints = {"job_slots_all", "job_slots_farmer", "jobs_filled_all", "jobs_filled_farmer",
                "farm_levels_with_farmer_jobs"}
    cap_nums = {"wage_capacity_all_per_week", "wage_capacity_farmer_per_week", "wage_at_filled_all_per_week",
                "wage_at_filled_farmer_per_week"}
    if ev.keys(cap, f"{path}.capacity", cap_ints | cap_nums):
        for k in sorted(cap_ints):
            ev.nnint(cap, k, f"{path}.capacity")
        for k in sorted(cap_nums):
            ev.num(cap, k, f"{path}.capacity")

    def grp(v, p):
        _group_row_ev(ev, v, p, need_ok, ledger)

    grp(r["global"], f"{path}.global")
    if ev.keys(r["farm_vs_other"], f"{path}.farm_vs_other", {GROUP_FARM, GROUP_OTHER}):
        for g in (GROUP_FARM, GROUP_OTHER):
            grp(r["farm_vs_other"][g], f"{path}.farm_vs_other.{g}")
    if ev.keys(r["by_profession"], f"{path}.by_profession", set(PROF_NAME_BY_ID[:PROFESSION_COUNT])):
        for q, v in sorted(r["by_profession"].items()):
            grp(v, f"{path}.by_profession.{q}")
    if not isinstance(r["by_country"], dict) or not r["by_country"]:
        ev.bad(f"{path}.by_country", "must be a non-empty object")
    else:
        for c, v in sorted(r["by_country"].items()):
            p = f"{path}.by_country.{c}"
            if ev.keys(v, p, {"all", GROUP_FARM, GROUP_OTHER, "concentration"}):
                for g in ("all", GROUP_FARM, GROUP_OTHER):
                    grp(v[g], f"{p}.{g}")
                _concentration_ev(ev, v["concentration"], f"{p}.concentration", need_ok, v["all"])
    if ev.keys(r["concentration"], f"{path}.concentration", {"global", GROUP_FARM, GROUP_OTHER}):
        fo = r["farm_vs_other"] if isinstance(r["farm_vs_other"], dict) else {}
        for g, row in (("global", r["global"]), (GROUP_FARM, fo.get(GROUP_FARM)), (GROUP_OTHER, fo.get(GROUP_OTHER))):
            _concentration_ev(ev, r["concentration"][g], f"{path}.concentration.{g}", need_ok, row)
    if "by_region" in r:
        if not isinstance(r["by_region"], dict) or not r["by_region"]:
            ev.bad(f"{path}.by_region", "must be a non-empty object when present")
        else:
            for reg, v in sorted(r["by_region"].items()):
                p = f"{path}.by_region.{reg}"
                if ev.keys(v, p, {"country", GROUP_FARM, GROUP_OTHER}):
                    if v["country"] is not None and not (isinstance(v["country"], str)
                                                         and isinstance(r["by_country"], dict)
                                                         and v["country"] in r["by_country"]):
                        ev.bad(f"{p}.country", "must be a country of this report or null (unowned region)")
                    for g in (GROUP_FARM, GROUP_OTHER):
                        grp(v[g], f"{p}.{g}")
    ev.strlist(r, "checks", path)
    if ev.probs:
        return
    # the tool's own reconciliation, and more identities of the same report, recomputed from the file's numbers
    g, fo, bq = r["global"], r["farm_vs_other"], r["by_profession"]
    _sum_ev(ev, [v["all"] for v in r["by_country"].values()], g, f"{path}.global", "countries")
    _sum_ev(ev, list(bq.values()), g, f"{path}.global", "professions")
    _sum_ev(ev, [fo[GROUP_FARM], fo[GROUP_OTHER]], g, f"{path}.global", "farm+other")
    _sum_ev(ev, [v for q, v in bq.items() if q != PROF_NAME_BY_ID[PROF_FARMER]], fo[GROUP_OTHER],
            f"{path}.farm_vs_other.OTHER", "non-farmer professions")
    if bq[PROF_NAME_BY_ID[PROF_FARMER]] != fo[GROUP_FARM]:
        ev.bad(f"{path}.by_profession.{PROF_NAME_BY_ID[PROF_FARMER]}", "differs from farm_vs_other.FARMER")
    for c, v in sorted(r["by_country"].items()):
        _sum_ev(ev, [v[GROUP_FARM], v[GROUP_OTHER]], v["all"], f"{path}.by_country.{c}.all", "farm+other")
    _sum_ev(ev, [v[GROUP_FARM] for v in r["by_country"].values()], fo[GROUP_FARM], f"{path}.farm_vs_other.FARMER",
            "country farmer rows")
    if "by_region" in r:
        _sum_ev(ev, [v[x] for v in r["by_region"].values() for x in (GROUP_FARM, GROUP_OTHER)], g,
                f"{path}.global", "regions")
        for c, v in sorted(r["by_country"].items()):  # R7: a country's rows are the rows of the regions it owns
            for x in (GROUP_FARM, GROUP_OTHER):
                _sum_ev(ev, [rv[x] for rv in r["by_region"].values() if rv["country"] == c], v[x],
                        f"{path}.by_country.{c}.{x}", f"regions owned by {c}")
    cap = r["capacity"]
    for ck, row, rk in (("jobs_filled_all", g, "jobs_filled"), ("job_slots_all", g, "job_slots"),
                        ("jobs_filled_farmer", fo[GROUP_FARM], "jobs_filled"),
                        ("job_slots_farmer", fo[GROUP_FARM], "job_slots")):
        if cap[ck] != row[rk]:
            ev.bad(f"{path}.capacity.{ck}", f"differs from the group row's {rk}")
    if g["cohorts"] == 0 or g["people"] == 0:
        ev.bad(f"{path}.global", "a report of a live game has people")


# -- the livelihood block (stage-3 rows of one tick) -------------------------------------------------------------
_AGG_STAPLE = ("target_now", "ordered_after_cash_cap", "delivered_physical", "premarket_cash_order_shortfall",
               "initial_fixed_benchmark", "delivered_matched_initial", "people_with_initial_benchmark",
               "delivered_over_target_now", "delivered_over_initial_benchmark")
_AGG_KEYS = {"people", "cohorts", "staple_per1000", "nominal_per1000", "stage7_per1000",
             "stage8_nominal_fulfillment_popweighted", "sol_premarket_popweighted", "share_people_order_cut_by_cash"}
_TRACK_EXTRA = {"region", "country", "profession", "sol_end"}


def _staple_per1000_max() -> float:
    """The game's largest staple target per 1000 people: basket-1 base quantity x the top SoL tier multiplier (the
    multiplier only rises with SoL). Both the current target and the fixed week-1 benchmark are such targets."""
    from game.population.baskets import BASKET_BASE_QTY, sol_tier_multiplier

    return float(BASKET_BASE_QTY[STAPLE_BASKET]) * max(sol_tier_multiplier(x) for x in (1.0, 9.99, 19.99, 40.0, 1e9))


def _undelivered_key(sp: dict) -> str | None:
    have = [k for k in ("postorder_undelivered_cause_unsplit", _LEGACY_UNDELIVERED) if k in sp]
    return have[0] if len(have) == 1 else None


def _is_empty_agg(a, extra: set = frozenset()) -> bool:
    return isinstance(a, dict) and set(a) - set(extra) == {"people", "cohorts"}


def _agg_ev(ev: _Ev, a, path: str, extra: set = frozenset()) -> None:
    """A population-weighted group: either empty (exactly 0 people and 0 cohorts) or complete."""
    if _is_empty_agg(a, extra) and (set(extra) & set(a)) in (set(), set(extra)):  # a traced row may be empty too
        if a["people"] != 0 or a["cohorts"] != 0 or not _is_int(a["people"]) or not _is_int(a["cohorts"]):
            ev.bad(path, "an empty group has exactly 0 people and 0 cohorts")
        return
    if not ev.keys(a, path, _AGG_KEYS | set(extra)):
        return
    n0 = len(ev.probs)
    ev.nnint(a, "people", path)
    ev.nnint(a, "cohorts", path)
    if not (_nonneg_int(a["people"]) and a["people"] > 0 and _nonneg_int(a["cohorts"]) and a["cohorts"] > 0):
        ev.bad(path, "a complete group has people and cohorts")
    sp, p = a["staple_per1000"], f"{path}.staple_per1000"
    uk = _undelivered_key(sp) if isinstance(sp, dict) else None
    if uk is None:
        ev.bad(p, "needs exactly one of postorder_undelivered_cause_unsplit / (R2 name) postorder_supply_shortfall")
    elif ev.keys(sp, p, set(_AGG_STAPLE) | {uk}):
        for k in ("target_now", "ordered_after_cash_cap", "delivered_physical", "premarket_cash_order_shortfall", uk):
            ev.num(sp, k, p)
        ev.nnint(sp, "people_with_initial_benchmark", p)
        has_b = _nonneg_int(sp["people_with_initial_benchmark"]) and sp["people_with_initial_benchmark"] > 0
        for k in ("initial_fixed_benchmark", "delivered_matched_initial"):
            if has_b:
                ev.num(sp, k, p)
            elif sp[k] is not None:
                ev.bad(f"{p}.{k}", "must be null when no person has an initial benchmark")
        if _num(sp["target_now"]) and sp["target_now"] > 0:
            ev.num(sp, "delivered_over_target_now", p)
        elif sp["delivered_over_target_now"] is not None:
            ev.bad(f"{p}.delivered_over_target_now", "must be null when the target is 0")
        b = sp["initial_fixed_benchmark"]
        if has_b and _num(b) and b != 0:
            ev.num(sp, "delivered_over_initial_benchmark", p)
        elif sp["delivered_over_initial_benchmark"] is not None:
            ev.bad(f"{p}.delivered_over_initial_benchmark", "must be null without a benchmark")
        if len(ev.probs) == n0:
            t, o, d = sp["target_now"], sp["ordered_after_cash_cap"], sp["delivered_physical"]
            ev.close(t - o, sp["premarket_cash_order_shortfall"], p, "premarket_cash_order_shortfall is not target minus order")
            ev.close(o - d, sp[uk], p, f"{uk} is not order minus delivery")
            if not (0.0 <= d <= o * (1 + 1e-9) + 1e-9 and o <= t * (1 + 1e-9) + 1e-9):
                ev.bad(p, "needs 0 <= delivered <= ordered <= target (the cash cap only lowers an order; the market "
                          "fills at most the order)")
            if t > 0:
                ev.close(sp["delivered_over_target_now"], d / t, p, "delivered_over_target_now is not delivered / target")
            if has_b and b:
                ev.close(sp["delivered_over_initial_benchmark"], sp["delivered_matched_initial"] / b, p,
                         "delivered_over_initial_benchmark is not matched delivery / benchmark")
            if has_b and _nonneg_int(a["people"]) and sp["people_with_initial_benchmark"] > a["people"]:
                ev.bad(f"{p}.people_with_initial_benchmark", "exceeds the group's people")
            # R8: the game's own ranges, and what one cohort can show
            top = _staple_per1000_max() * (1 + 1e-9)
            if t > top:
                ev.bad(f"{p}.target_now", f"{t!r} is above the game's largest staple target per 1000 ({top:.6g})")
            if has_b:
                if not 0.0 <= b <= top:
                    ev.bad(f"{p}.initial_fixed_benchmark", f"{b!r} is outside the game's staple target range 0..{top:.6g}")
                if sp["delivered_matched_initial"] < 0 or \
                        sp["delivered_matched_initial"] * sp["people_with_initial_benchmark"] > d * a["people"] * (1 + 1e-9) + 1e-6:
                    ev.bad(f"{p}.delivered_matched_initial", "the benchmark rows cannot receive more staple than the "
                                                             "whole group (or less than 0)")
            if a["cohorts"] == 1 and _nonneg_int(a["people"]):  # one cohort: all its people have the benchmark, or none
                if sp["people_with_initial_benchmark"] not in (0, a["people"]):
                    ev.bad(f"{p}.people_with_initial_benchmark", f"{sp['people_with_initial_benchmark']} of "
                                                                 f"{a['people']}: one cohort has a benchmark for all its "
                                                                 "people or for none")
                elif has_b:
                    ev.close(sp["delivered_matched_initial"], d, p, "one benchmarked cohort: matched delivery is its "
                                                                   "delivery", rel=1e-9)
    nm, p = a["nominal_per1000"], f"{path}.nominal_per1000"
    if ev.keys(nm, p, {"need_before_cash_cap", "cash_premarket", "basket_spent", "cash_end_of_tick"}):
        for k in ("need_before_cash_cap", "cash_premarket", "basket_spent"):
            ev.num(nm, k, p)
        ev.num(nm, "cash_end_of_tick", p, nullable=True)  # null when no row of the group is left after the tick
        for k in ("need_before_cash_cap", "basket_spent"):  # a basket cost and a spent amount are never negative
            if _num(nm.get(k)) and nm[k] < 0:
                ev.bad(f"{p}.{k}", f"{nm[k]!r}: a basket cost or spending is never negative")
    s7, p = a["stage7_per1000"], f"{path}.stage7_per1000"
    if ev.keys(s7, p, set(_LEDGER_KINDS)):
        for k in _LEDGER_KINDS:
            ev.num(s7, k, p)
            if _num(s7[k]) and s7[k] < 0:
                ev.bad(f"{p}.{k}", "a ledger payment is never negative")
    ev.num(a, "stage8_nominal_fulfillment_popweighted", path,
           nullable=nm.get("cash_end_of_tick") is None if isinstance(nm, dict) else True)
    f8 = a.get("stage8_nominal_fulfillment_popweighted")
    if _num(f8) and f8 < 0:
        ev.bad(f"{path}.stage8_nominal_fulfillment_popweighted", "a fulfilment ratio is never negative")
    ev.num(a, "sol_premarket_popweighted", path)
    ev.num(a, "share_people_order_cut_by_cash", path)
    s = a.get("share_people_order_cut_by_cash")
    if _num(s) and not 0.0 <= s <= 1.0 + 1e-9:
        ev.bad(f"{path}.share_people_order_cut_by_cash", "must be a share within 0..1")


def _agg_values(a: dict) -> dict:
    """The additive (people-weighted) totals of a complete group: per-1000 figure x people / 1000."""
    if a["people"] == 0:
        return {}
    k = a["people"] / 1000.0
    sp = a["staple_per1000"]
    uk = _undelivered_key(sp)
    out = {"people": a["people"], "cohorts": a["cohorts"],
           "people_with_initial_benchmark": sp["people_with_initial_benchmark"],
           "sol_premarket": a["sol_premarket_popweighted"] * a["people"],
           "people_order_cut": a["share_people_order_cut_by_cash"] * a["people"]}
    for f in ("target_now", "ordered_after_cash_cap", "delivered_physical", "premarket_cash_order_shortfall"):
        out[f"staple.{f}"] = sp[f] * k
    out["staple.undelivered"] = sp[uk] * k
    for f in ("need_before_cash_cap", "cash_premarket", "basket_spent"):
        out[f"nominal.{f}"] = a["nominal_per1000"][f] * k
    for f in _LEDGER_KINDS:
        out[f"stage7.{f}"] = a["stage7_per1000"][f] * k
    pb = sp["people_with_initial_benchmark"]  # R8: the benchmark rows' own totals (they add up like the others)
    out["bench.target"] = (sp["initial_fixed_benchmark"] or 0.0) * pb / 1000.0
    out["bench.delivered"] = (sp["delivered_matched_initial"] or 0.0) * pb / 1000.0
    return out


_BENCH = ("people_with_initial_benchmark", "bench.target", "bench.delivered")


def _agg_sum_ev(ev: _Ev, parts: list, whole: dict, path: str, name: str) -> None:
    w = _agg_values(whole)
    vals = [_agg_values(p) for p in parts]
    for k, v in w.items():
        ev.close(sum(x.get(k, 0) for x in vals), v, f"{path}.{k}", f"sum over {name} differs", rel=1e-7)


# additive totals that cannot be negative (sizes, staple quantities, need, spending, ledger payments); cash and SoL
# are left out: nothing in the tool bounds them
_NONNEG = ("people", "cohorts", "people_with_initial_benchmark", "people_order_cut", "staple.target_now",
           "staple.ordered_after_cash_cap", "staple.delivered_physical", "staple.premarket_cash_order_shortfall",
           "staple.undelivered", "nominal.need_before_cash_cap", "nominal.basket_spent",
           *(f"stage7.{k}" for k in _LEDGER_KINDS), "bench.target", "bench.delivered")


def _within_ev(ev: _Ev, parts: list, whole, path: str, what: str) -> None:
    """A subset (or the sum of disjoint subsets) holds no more of any non-negative total than its whole group."""
    w = _agg_values(whole) if isinstance(whole, dict) and whole.get("people") else {}
    vals = [_agg_values(p) for p in parts if p.get("people")]
    if not vals:
        return
    for k in _NONNEG:
        got = sum(v[k] for v in vals)
        cap = w.get(k, 0)
        if (got > cap) if isinstance(got, int) and isinstance(cap, int) else got > cap + 1e-9 * max(1.0, abs(cap)):
            ev.bad(path, f"{what}: {k} {got!r} exceeds {cap!r}")
            return


def _cap_ev(ev: _Ev, parts: list, plus: list, minus: list, path: str, what: str) -> None:
    """R9: disjoint traced rows hold no more of a non-negative total than (sum of `plus` groups - sum of `minus` groups),
    where `minus` are known parts of the `plus` groups. Integers exactly; floats within rounding of the `plus` sizes."""
    vals = [_agg_values(x) for x in parts if x.get("people")]
    if not vals:
        return
    pv = [_agg_values(x) for x in plus if isinstance(x, dict) and x.get("people")]
    mv = [_agg_values(x) for x in minus if isinstance(x, dict) and x.get("people")]
    for k in _NONNEG:
        got = sum(v[k] for v in vals)
        cap = sum(v[k] for v in pv) - sum(v[k] for v in mv)
        scale = sum(abs(v[k]) for v in pv)
        if (got > cap) if isinstance(got, int) and isinstance(cap, int) else got > cap + 1e-9 * max(1.0, scale):
            ev.bad(path, f"{what}: {k} {got!r} exceeds {cap!r}")
            return


def _bench_eq_ev(ev: _Ev, parts: list, whole, path: str, what: str) -> None:
    """Benchmark rows are initial cohorts only, so a group's benchmark totals are exactly those of its matched part."""
    w = _agg_values(whole) if isinstance(whole, dict) and whole.get("people") else {}
    vals = [_agg_values(x) for x in parts if x.get("people")]
    for k in _BENCH:
        ev.close(sum(v[k] for v in vals), w.get(k, 0), f"{path}.{k}", what, rel=1e-9)


def _stage3_split(b: dict, prev) -> tuple[dict | None, str]:
    """R10: the people and cohorts of each country x {FARMER, OTHER} at stage 3 of a tick, from the report of the week
    before. Stages 1-2 do not touch pop rows; only the week's commands (applied before stage 1, e.g. a region split)
    and end-of-tick ownership (used by the livelihood block) can make the stage-3 rows differ from that report's rows.
    The split is used only if every country has the same people and cohorts in both, and the farmer total too;
    otherwise it is not identified. (A same-size exchange between countries cannot be excluded: see the report.)"""
    if not isinstance(prev, dict) or not isinstance(prev.get("by_country"), dict):
        return None, "no report for the week before (long runs report only checkpoints)"
    pc = prev["by_country"]
    live = {c for c, v in b["by_country"].items() if v.get("people")}
    plive = {c for c, v in pc.items() if isinstance(v, dict) and isinstance(v.get("all"), dict) and v["all"].get("people")}
    if live != plive:
        return None, "its countries with people differ from the report of the week before (ownership changed)"
    split = {}
    for c in sorted(live):
        v, r = b["by_country"][c], pc[c]
        if (r["all"].get("people"), r["all"].get("cohorts")) != (v["people"], v["cohorts"]):
            return None, f"country {c} has other people or cohorts than in the report of the week before"
        split[c] = {}
        for grp in (GROUP_FARM, GROUP_OTHER):
            x = r.get(grp)
            if not (isinstance(x, dict) and _nonneg_int(x.get("people")) and _nonneg_int(x.get("cohorts"))):
                return None, f"the report of the week before has no {grp} row for {c}"
            split[c][grp] = (x["people"], x["cohorts"])
    farm = b["farm_vs_other"][GROUP_FARM]
    if sum(split[c][GROUP_FARM][0] for c in split) != farm["people"] \
            or sum(split[c][GROUP_FARM][1] for c in split) != farm["cohorts"]:
        return None, "the farmer total differs from the report of the week before"
    return split, ""


def _livelihood_ev(ev: _Ev, key: str, b, tracked: list, report, initial_uids=None, traces=None,
                   prev_report=None) -> None:
    path = f"livelihood[{key}]"
    need = {"global", "matched_initial_uids", "farm_vs_other", "farm_vs_other_matched", "by_country", "by_profession",
            "by_country_profession_matched", "tracked_uids", "stage7_to_cohorts_empty_at_stage3",
            "cohorts_empty_at_stage3", "problems"}
    if not ev.keys(b, path, need):
        return
    n0 = len(ev.probs)
    _agg_ev(ev, b["global"], f"{path}.global")
    _agg_ev(ev, b["matched_initial_uids"], f"{path}.matched_initial_uids")
    for k in ("farm_vs_other", "farm_vs_other_matched"):
        if ev.keys(b[k], f"{path}.{k}", {GROUP_FARM, GROUP_OTHER}):
            for g in (GROUP_FARM, GROUP_OTHER):
                _agg_ev(ev, b[k][g], f"{path}.{k}.{g}")
    profs = set(PROF_NAME_BY_ID[:PROFESSION_COUNT])
    countries = set(report["by_country"]) if isinstance(report, dict) and isinstance(report.get("by_country"), dict) \
        else set()
    for k in ("by_country", "by_profession", "by_country_profession_matched"):
        if not isinstance(b[k], dict):
            ev.bad(f"{path}.{k}", "must be an object")
            continue
        for name, v in sorted(b[k].items()):
            if k == "by_profession" and name not in profs:
                ev.bad(f"{path}.{k}.{name}", "unknown profession")
            if k == "by_country" and name not in countries:
                ev.bad(f"{path}.{k}.{name}", "is not a country of the same week's report")
            if k == "by_country_profession_matched" and (name.count(":") != 1 or name.split(":")[1] not in profs
                                                         or name.split(":")[0] not in countries):
                ev.bad(f"{path}.{k}.{name}", "key must be COUNTRY:PROFESSION of this week")
            _agg_ev(ev, v, f"{path}.{k}.{name}")
    tu = b["tracked_uids"]
    rows, zrows = [], []
    if not isinstance(tu, dict) or not tu or not all(isinstance(u, str) and u.isdigit() and str(int(u)) == u
                                                     for u in tu):
        ev.bad(f"{path}.tracked_uids", "must map at least one UID (written as a plain integer) to its row or null")
    else:
        tracked.append(sorted(tu, key=int))
        for u, v in sorted(tu.items()):
            if v is None:
                continue  # the UID has no stage-3 row in that tick: a real absence, not a zero
            p = f"{path}.tracked_uids.{u}"
            zero = isinstance(v, dict) and _is_int(v.get("people")) and v.get("people") == 0
            # R9: a row with 0 people at stage 3 is written as {people: 0, cohorts: 0} plus its codes and nothing else
            # (no per-1000 figure exists for 0 people; its stage-7 money is in stage7_to_cohorts_empty_at_stage3)
            if not ev.keys(v, p, ({"people", "cohorts"} | _TRACK_EXTRA) if zero else (_AGG_KEYS | _TRACK_EXTRA)):
                continue
            _agg_ev(ev, v, p, _TRACK_EXTRA)
            for k in ("region", "country", "profession"):
                if not (isinstance(v[k], str) and v[k]):
                    ev.bad(f"{p}.{k}", f"must be a code (got {v[k]!r})")
            if isinstance(v["profession"], str) and v["profession"] not in profs:
                ev.bad(f"{p}.profession", "unknown profession")
            ev.num(v, "sol_end", p, nullable=True)  # null when the row is gone after the tick
            if v.get("cohorts") != (1 if v.get("people") else 0):
                ev.bad(f"{p}.cohorts", "a traced UID is one cohort (none when it has 0 people at stage 3)")
            if v.get("people"):
                rows.append((p, v))
            else:
                zrows.append((p, v))
            if traces is not None:
                traces.setdefault(u, []).append((key, v))
    s7, p = b["stage7_to_cohorts_empty_at_stage3"], f"{path}.stage7_to_cohorts_empty_at_stage3"
    if ev.keys(s7, p, set(_LEDGER_KINDS)):
        for k in _LEDGER_KINDS:
            ev.num(s7, k, p)
            if _num(s7[k]) and s7[k] < 0:
                ev.bad(f"{p}.{k}", "a ledger payment is never negative")
    ev.nnint(b, "cohorts_empty_at_stage3", path)
    if _nonneg_int(b.get("cohorts_empty_at_stage3")) and len(zrows) > b["cohorts_empty_at_stage3"]:
        ev.bad(f"{path}.tracked_uids", f"{len(zrows)} traced rows have 0 people at stage 3, but the block counts "
                                       f"{b['cohorts_empty_at_stage3']} such rows")
    ev.strlist(b, "problems", path)
    if len(ev.probs) > n0:
        return
    # identities of the block: every breakdown adds up to its whole (an empty breakdown cannot carry a population)
    g, m = b["global"], b["matched_initial_uids"]
    if g["people"] == 0:
        ev.bad(f"{path}.global", "a tick of a live game has people")
        return
    _agg_sum_ev(ev, list(b["by_country"].values()), g, f"{path}.global", "countries")
    _agg_sum_ev(ev, list(b["by_profession"].values()), g, f"{path}.global", "professions")
    _agg_sum_ev(ev, list(b["farm_vs_other"].values()), g, f"{path}.global", "farm+other")
    _agg_sum_ev(ev, list(b["farm_vs_other_matched"].values()), m, f"{path}.matched_initial_uids", "farm+other")
    _agg_sum_ev(ev, list(b["by_country_profession_matched"].values()), m, f"{path}.matched_initial_uids",
                "country x profession")
    fn = PROF_NAME_BY_ID[PROF_FARMER]
    if b["by_profession"].get(fn, {"people": 0, "cohorts": 0}) != b["farm_vs_other"][GROUP_FARM]:
        ev.bad(f"{path}.by_profession.{fn}", "differs from farm_vs_other.FARMER")
    if m["people"] > g["people"]:
        ev.bad(f"{path}.matched_initial_uids", "has more people than the whole")
    if m["people"]:  # the initial benchmark exists only for initial cohorts: the same figures in both
        for f in ("people_with_initial_benchmark", "initial_fixed_benchmark", "delivered_matched_initial"):
            if g["staple_per1000"][f] != m["staple_per1000"][f]:
                ev.bad(f"{path}.global.staple_per1000.{f}", "differs from matched_initial_uids (benchmarks belong to "
                                                            "initial cohorts only)")
    # R7: the country x profession table (matched initial cohorts) against the independent groups of the same rows
    cpm = b["by_country_profession_matched"]
    _agg_sum_ev(ev, [v for k, v in cpm.items() if k.split(":")[1] == fn], b["farm_vs_other_matched"][GROUP_FARM],
                f"{path}.farm_vs_other_matched.{GROUP_FARM}", "farmer column of country x profession")
    for c, whole in sorted(b["by_country"].items()):
        _within_ev(ev, [v for k, v in cpm.items() if k.split(":")[0] == c], whole,
                   f"{path}.by_country_profession_matched[{c}:*]", f"row total of {c} against by_country.{c}")
    for q, whole in sorted(b["by_profession"].items()):
        _within_ev(ev, [v for k, v in cpm.items() if k.split(":")[1] == q], whole,
                   f"{path}.by_country_profession_matched[*:{q}]", f"column total of {q} against by_profession.{q}")
    for k, v in sorted(cpm.items()):
        c, q = k.split(":")
        if c not in b["by_country"] or q not in b["by_profession"]:
            ev.bad(f"{path}.by_country_profession_matched.{k}", "its country and profession must be groups of this block")
    _within_ev(ev, [m], g, f"{path}.matched_initial_uids", "matched initial cohorts against the whole")
    for grp in (GROUP_FARM, GROUP_OTHER):
        _within_ev(ev, [b["farm_vs_other_matched"][grp]], b["farm_vs_other"][grp],
                   f"{path}.farm_vs_other_matched.{grp}", f"matched {grp} against all {grp}")
    if _nonneg_int(initial_uids) and m["cohorts"] > initial_uids:
        ev.bad(f"{path}.matched_initial_uids.cohorts", f"{m['cohorts']} matched cohorts but only {initial_uids} "
                                                       "initial UIDs (one row per UID)")
    # R8: the benchmark rows of every group are its matched initial rows (the same cohorts, counted in both tables)
    for c, whole in sorted(b["by_country"].items()):
        _bench_eq_ev(ev, [v for k, v in cpm.items() if k.split(":")[0] == c], whole, f"{path}.by_country.{c}",
                     "benchmark totals differ from its matched country x profession rows")
    for q, whole in sorted(b["by_profession"].items()):
        _bench_eq_ev(ev, [v for k, v in cpm.items() if k.split(":")[1] == q], whole, f"{path}.by_profession.{q}",
                     "benchmark totals differ from its matched country x profession rows")
    for grp in (GROUP_FARM, GROUP_OTHER):
        _bench_eq_ev(ev, [b["farm_vs_other_matched"][grp]], b["farm_vs_other"][grp], f"{path}.farm_vs_other.{grp}",
                     "benchmark totals differ from the matched group")
    # R8: traced cohorts are distinct rows (one per UID key), so together they fit inside every group that holds them;
    # the country x profession row (matched initial cohorts) is used only for a cohort proven initial by its benchmark
    regions = report.get("by_region") if isinstance(report, dict) else None
    ok_rows = [(p, v) for p, v in rows if isinstance(b["by_country"].get(v["country"]), dict)
               and isinstance(b["by_profession"].get(v["profession"]), dict)]
    for p, v in rows:
        if (p, v) not in ok_rows:
            ev.bad(p, "its country and profession must be groups of this block that contain it")
    tr = [v for _, v in ok_rows]
    tp = f"{path}.tracked_uids"

    def within(part, whole, name):
        if part:
            lab = "one traced cohort" if len(part) == 1 else f"{len(part)} traced cohorts together"
            _within_ev(ev, part, whole, tp, f"{lab} against {name}")

    within(tr, g, "global")
    for c in sorted({v["country"] for v in tr}):
        within([v for v in tr if v["country"] == c], b["by_country"][c], f"by_country.{c}")
    for q in sorted({v["profession"] for v in tr}):
        within([v for v in tr if v["profession"] == q], b["by_profession"][q], f"by_profession.{q}")
    for grp in (GROUP_FARM, GROUP_OTHER):
        within([v for v in tr if (v["profession"] == fn) == (grp == GROUP_FARM)], b["farm_vs_other"][grp],
               f"farm_vs_other.{grp}")
    initial = [v for v in tr if v["staple_per1000"]["people_with_initial_benchmark"] > 0]
    within(initial, m, "matched_initial_uids (initial: it has an initial benchmark)")
    for grp in (GROUP_FARM, GROUP_OTHER):
        within([v for v in initial if (v["profession"] == fn) == (grp == GROUP_FARM)], b["farm_vs_other_matched"][grp],
               f"farm_vs_other_matched.{grp}")
    for cq in sorted({f"{v['country']}:{v['profession']}" for v in initial}):
        if cq not in cpm:
            ev.bad(tp, f"a traced cohort with an initial benchmark is an initial cohort, but there is no matched row {cq}")
        else:
            within([v for v in initial if f"{v['country']}:{v['profession']}" == cq], cpm[cq],
                   f"by_country_profession_matched.{cq} (its matched country x profession row)")
    # R9: traced cohorts without a benchmark. A row without a benchmark is either an unmatched row or a matched row
    # whose week-1 size was 0; so in a group G it lies in G's people without a benchmark (people - benchmark people),
    # and if every matched person of G has a benchmark, in G's unmatched part (G minus its matched rows) exactly.
    def matched_of(kind, name):
        if kind == "global":
            return [m]
        if kind == "farm_vs_other":
            return [b["farm_vs_other_matched"][name]]
        j = 0 if kind == "by_country" else 1
        return [x for k, x in sorted(cpm.items()) if k.split(":")[j] == name]

    def pb_of(x):
        return x["staple_per1000"]["people_with_initial_benchmark"] if x.get("people") else 0

    nobase = [v for v in tr if v["staple_per1000"]["people_with_initial_benchmark"] == 0]

    # R11: country x profession c:q exactly, from the same block. If country c has no unmatched people (its people =
    # the people of its matched rows c:*), every row of c is a matched row, so the rows of c with profession q are
    # exactly matched row c:q; likewise if profession q has no unmatched people. Either one is a proof; otherwise c:q
    # is not identified (the matched row is only a part of it).
    def unmatched_people(kind, name):
        return b[kind][name]["people"] - sum(x["people"] for x in matched_of(kind, name))

    exact = {}
    for cq in sorted({f"{v['country']}:{v['profession']}" for v in tr}):
        c, q = cq.split(":")
        uc, uq = unmatched_people("by_country", c), unmatched_people("by_profession", q)
        if uc == 0 or uq == 0:
            exact[cq] = f"by_country.{c} has no unmatched people" if uc == 0 else \
                f"by_profession.{q} has no unmatched people"

    def settled(v):
        return f"{v['country']}:{v['profession']}" in exact

    groups = [("global", "global", g, nobase)]
    groups += [("farm_vs_other", grp, b["farm_vs_other"][grp],
                [v for v in nobase if (v["profession"] == fn) == (grp == GROUP_FARM)]) for grp in (GROUP_FARM, GROUP_OTHER)]
    groups += [("by_country", c, b["by_country"][c], [v for v in nobase if v["country"] == c])
               for c in sorted({v["country"] for v in nobase})]
    groups += [("by_profession", q, b["by_profession"][q], [v for v in nobase if v["profession"] == q])
               for q in sorted({v["profession"] for v in nobase})]
    for kind, name, whole, part in groups:
        if not part:
            continue
        gname = "global" if kind == "global" else f"{kind}.{name}"
        free = whole["people"] - pb_of(whole)
        got = sum(v["people"] for v in part)
        if got > free:
            ev.bad(tp, f"{len(part)} traced cohort(s) without an initial benchmark hold {got} people, but {gname} has "
                       f"only {free} people without one ({whole['people']} - {pb_of(whole)})")
            continue
        mrows = matched_of(kind, name)
        if sum(x["people"] for x in mrows) == pb_of(whole):  # every matched person has a benchmark: no benchmark = unmatched
            _cap_ev(ev, part, [whole], mrows, tp, f"traced cohorts without an initial benchmark (so unmatched: every "
                                                  f"matched person of {gname} has one) against {gname} minus its matched rows")
        elif not all(settled(v) for v in part):  # R11: a row whose c:q is exact is bounded there instead (below)
            ev.not_verified(f"{tp}: {gname} has matched people without an initial benchmark, so a traced cohort without "
                            "one may be matched or not; it is bounded by people without a benchmark and the whole group")
    # R10: the same bound for the country x {FARMER, OTHER} groups (people and cohorts at stage 3 from the report of the
    # week before, when identified): their matched rows fit in them, and traced rows without a benchmark fit in their
    # people without one (people - benchmark people of its matched rows; benchmark rows are matched rows only)
    split, why = _stage3_split(b, prev_report)
    for cq, proof in sorted(exact.items()):
        row = cpm.get(cq)
        part = [v for v in tr if f"{v['country']}:{v['profession']}" == cq]
        _cap_ev(ev, part, [row] if row else [], [], tp, f"traced cohorts of {cq} against the whole of {cq}, which is "
                                                        f"its matched row ({proof})")
        nb = [v for v in part if v["staple_per1000"]["people_with_initial_benchmark"] == 0]
        got, free = sum(v["people"] for v in nb), ((row["people"] - pb_of(row)) if row and row.get("people") else 0)
        if nb and got > free:
            ev.bad(tp, f"{len(nb)} traced cohort(s) without an initial benchmark hold {got} people, but {cq} (= its "
                       f"matched row: {proof}) has only {free} people without one")
        elif nb:
            ev.not_verified(f"{tp}: {len(nb)} traced cohort(s) of {cq} without an initial benchmark fit in its matched "
                            f"row ({proof}); why they have none (e.g. size 0 at week 1) is not in the file")
    unsettled = [v for v in nobase if not settled(v)]
    if split is None and unsettled:
        ev.not_verified(f"livelihood[{key}]: country x farmer/other groups at stage 3 not identified ({why}), and "
                        f"country x profession {sorted({v['country'] + ':' + v['profession'] for v in unsettled})} has "
                        "unmatched people in both its country and its profession; traced rows without a benchmark there "
                        "are bounded by their country, profession and matched row only")
    if split is not None:
        for c in sorted(split):
            for grp in (GROUP_FARM, GROUP_OTHER):
                gname = f"{c} x {grp} (stage 3, from report week {int(key) - 1})"
                ppl, coh = split[c][grp]
                mrows = [x for k, x in sorted(cpm.items()) if k.split(":")[0] == c
                         and (k.split(":")[1] == fn) == (grp == GROUP_FARM) and x.get("people")]
                mp, mc, mb = (sum(x["people"] for x in mrows), sum(x["cohorts"] for x in mrows),
                              sum(pb_of(x) for x in mrows))
                if mp > ppl or mc > coh:
                    ev.bad(f"{path}.by_country_profession_matched", f"matched rows of {gname} hold {mp} people in {mc} "
                                                                    f"cohorts, more than the group ({ppl}, {coh})")
                    continue
                part = [v for v in nobase if v["country"] == c and (v["profession"] == fn) == (grp == GROUP_FARM)]
                got = sum(v["people"] for v in part)
                if part and got > ppl - mb:
                    ev.bad(tp, f"{len(part)} traced cohort(s) without an initial benchmark hold {got} people, but "
                               f"{gname} has only {ppl - mb} people without one ({ppl} - {mb})")
    # R9: every traced cohort of country c and profession q is in the matched row c:q or in the unmatched part of c
    # (and of q); this holds whether or not its benchmark is known
    for cq in sorted({f"{v['country']}:{v['profession']}" for v in tr}):
        c, q = cq.split(":")
        part = [v for v in tr if v["country"] == c and v["profession"] == q]
        row = [cpm[cq]] if cq in cpm else []
        _cap_ev(ev, part, row + [b["by_country"][c]], matched_of("by_country", c), tp,
                f"traced cohorts of {cq} against matched row {cq} plus the unmatched part of by_country.{c}")
        _cap_ev(ev, part, row + [b["by_profession"][q]], matched_of("by_profession", q), tp,
                f"traced cohorts of {cq} against matched row {cq} plus the unmatched part of by_profession.{q}")
    for p, v in zrows:
        ev.not_verified(f"{p}: 0 people at stage 3; whether it is an initial cohort and what it received are not in "
                        "the row (stage-7 money of such rows is only in stage7_to_cohorts_empty_at_stage3)")
    for p, v in ok_rows + [(p, v) for p, v in zrows if isinstance(v.get("region"), str)]:
        if isinstance(regions, dict):  # the same end-of-tick ownership as the livelihood block uses
            reg = regions.get(v["region"])
            if not isinstance(reg, dict):
                ev.bad(f"{p}.region", f"{v['region']!r} is not a region of report week {key}")
            elif reg.get("country") != v["country"]:
                ev.bad(f"{p}.country", f"{v['country']!r}, but report week {key} gives region {v['region']} to "
                                       f"{reg.get('country')!r}")
        else:
            ev.not_verified(f"livelihood[{key}].tracked_uids: region/country of a traced row (report week {key} "
                            "has no region table)")


# -- the weekly rows ----------------------------------------------------------------------------------------------
_WEEKLY_NULLABLE = frozenset({5, 6, 7, 8, 11})  # farmer columns (no farmer row) and stage-8 fulfilment (no end row)


def _weekly_ev(ev: _Ev, rows, weeks: int) -> None:
    if not isinstance(rows, list) or len(rows) != weeks:
        ev.bad("weekly", f"needs exactly one row per played week ({weeks}), got "
                         f"{len(rows) if isinstance(rows, list) else type(rows).__name__}")
        return
    n = len(WEEKLY_COLUMNS)
    for i, row in enumerate(rows):
        p = f"weekly[{i}]"
        if not isinstance(row, list) or len(row) != n:
            ev.bad(p, f"must be a row of {n} values")
            continue
        if row[0] != i + 1 or not _is_int(row[0]):
            ev.bad(f"{p}.week", f"must be week {i + 1} (got {row[0]!r}; rows are one per week, in order)")
        if not _nonneg_int(row[n - 1]):
            ev.bad(f"{p}.problems", "must be a non-negative integer")
        if not (_nonneg_int(row[1]) and row[1] > 0):
            ev.bad(f"{p}.people", f"a live game has people (got {row[1]!r})")
        bad = [WEEKLY_COLUMNS[j] for j in range(2, n - 1)
               if not (_num(row[j]) or (row[j] is None and j in _WEEKLY_NULLABLE))]
        if bad:
            ev.bad(p, f"must hold finite numbers in {bad[:5]}")
            continue
        farm = [row[5], row[6], row[11]]
        if any(x is None for x in farm) and not all(x is None for x in farm):
            ev.bad(p, "farmer columns are all null (no farmer row) or all numbers")
        if row[5] is None and row[7] is not None:
            ev.bad(p, "farmer benchmark ratio without farmers")
        neg = [WEEKLY_COLUMNS[j] for j in (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14) if row[j] is not None and row[j] < 0]
        if neg:
            ev.bad(p, f"cannot be negative: {neg[:5]}")
            continue
        t, o, d, s = row[2], row[3], row[4], row[12]
        if t <= 0:
            ev.bad(p, "the staple target of a live population is positive")
        if not (d <= o + 2e-6 and o <= t + 2e-6):
            ev.bad(p, "needs delivered <= ordered <= target (the cash cap only lowers an order; the market fills at "
                      "most the order)")
        if s > 1.0 + 1e-9:
            ev.bad(p, "share of people cut by cash is above 1")
        if s == 0 and abs(t - o) > 2e-6:  # nobody's order was cut: the order is the target
            ev.bad(p, "order below target although no order was cut by cash")
        if row[5] is not None and row[6] > row[5] + 2e-6:
            ev.bad(p, "farmer delivery above the farmer target")


def _weekly_vs_livelihood(ev: _Ev, key: str, b: dict, row: list) -> None:
    """The weekly row of a checkpoint week is the same tick as its livelihood block (rounded to 6 decimals)."""
    g, fo = b["global"], b["farm_vs_other"][GROUP_FARM]
    gs, fs = g.get("staple_per1000", {}), fo.get("staple_per1000", {})
    want = [int(key), g.get("people"), _r(gs.get("target_now")), _r(gs.get("ordered_after_cash_cap")),
            _r(gs.get("delivered_physical")), _r(fs.get("target_now")), _r(fs.get("delivered_physical")),
            _r(fs.get("delivered_over_initial_benchmark")), _r(g.get("stage8_nominal_fulfillment_popweighted")),
            _r(g.get("stage7_per1000", {}).get("wage")), _r(g.get("stage7_per1000", {}).get("public_transfer")),
            _r(fo.get("nominal_per1000", {}).get("cash_premarket")), _r(g.get("share_people_order_cut_by_cash"))]
    bad = [WEEKLY_COLUMNS[j] for j, w in enumerate(want) if row[j] != w]
    if row[-1] != len(b["problems"]):
        bad.append("problems")
    if bad:
        ev.bad(f"livelihood[{key}]", f"disagrees with weekly row {key} in {bad[:5]}")


def _ledger_total(r: dict, k: str) -> float:
    g = r["global"]
    return (g["ledger_income"] if k in INCOME_KINDS else g["ledger_paid"])[k] + r["ledger_income_to_empty_cohorts"][k]


def _cross_ev(ev: _Ev, rep: dict) -> None:
    """Identities between objects that the tool computes separately from the same tick.

    * weekly row of week w (stage-3 rows of tick w) has the people of the report of week w-1 (the rows the tick
      started from), and farmer columns exactly when that report has farmers;
    * at a checkpoint w, the livelihood block's stage-7 money (rows with people + rows empty at stage 3) is the report's
      ledger money (rows with people + rows empty at the end) - the same ledger of the same tick; its need and
      spending are the report's when no row became empty during the tick;
    * a report week's ledger money is at least what the weekly row shows for the rows with people (wage, transfer);
    * a report without a ledger after week 0 means the tick recorded 'no stage-7 ledger';
    * the worst errors are the largest weekly errors, at their week."""
    R, L, W = rep["reports"], rep["livelihood"], rep["weekly"]
    for wk in range(1, rep["weeks"] + 1):
        row, prev, cur = W[wk - 1], R.get(str(wk - 1)), R.get(str(wk))
        if prev is not None:
            if row[1] != prev["global"]["people"]:
                ev.bad(f"weekly[{wk - 1}].people", f"is not the people of report week {wk - 1} "
                                                   f"({prev['global']['people']})")
            if (row[5] is None) != (prev["farm_vs_other"][GROUP_FARM]["people"] == 0):
                ev.bad(f"weekly[{wk - 1}]", f"farmer columns must be null exactly when report week {wk - 1} has no "
                                            "farmers (0 is a value, null is no farmer row)")
        if cur is not None:
            if not cur["ledger_present"] and row[-1] == 0:
                ev.bad(f"reports[{wk}].ledger_present", "false, but the tick recorded no problem (no stage-7 ledger)")
            for j, k in ((9, "wage"), (10, "public_transfer")):
                tot = _ledger_total(cur, k)
                if row[j] * row[1] / 1000.0 > tot + _ROUND * row[1] / 1000.0 + 1e-9 * max(1.0, tot):
                    ev.bad(f"reports[{wk}].global.ledger_income.{k}",
                           f"{tot!r} is below what weekly row {wk} shows for rows with people")
        b = L.get(str(wk))
        if b is None or cur is None:
            continue
        p = f"livelihood[{wk}]"
        gl = b["global"]
        if cur["ledger_present"] is False and "no stage-7 ledger" not in b["problems"]:
            ev.bad(p, "the report has no ledger but the tick's problems do not say so")
        for k in _LEDGER_KINDS:
            mine = gl["stage7_per1000"][k] * gl["people"] / 1000.0 + b["stage7_to_cohorts_empty_at_stage3"][k]
            ev.close(mine, _ledger_total(cur, k), f"{p}.stage7.{k}",
                     f"differs from the ledger money in report week {wk}", rel=1e-9)
        same_rows = cur["empty_cohort_rows"] == b["cohorts_empty_at_stage3"]
        for f, rk in (("need_before_cash_cap", "need_before_cash_cap"), ("basket_spent", "basket_spent")):
            mine, theirs = gl["nominal_per1000"][f] * gl["people"] / 1000.0, cur["global"][rk]
            tol = 1e-9 * max(1.0, abs(mine), abs(theirs))
            if theirs > mine + tol or (same_rows and theirs < mine - tol):
                ev.bad(f"{p}.nominal.{f}", f"{mine!r} differs from report week {wk} ({theirs!r})")
        if prev is not None:
            if gl["people"] != prev["global"]["people"] \
                    or b["farm_vs_other"][GROUP_FARM]["people"] != prev["farm_vs_other"][GROUP_FARM]["people"]:
                ev.bad(f"{p}.global.people", f"is not the people of report week {wk - 1}")
    mbw = rep["mass_balance_worst"]
    for k, j in (("goods_max_abs_err", 13), ("money_abs_err", 14)):
        v, w = mbw[k][0], mbw[k][1]
        col = [r[j] for r in W]
        if _r(v) != max(col) or W[w - 1][j] != _r(v):
            ev.bad(f"mass_balance_worst.{k}", f"is not the largest weekly {k} at its week")
    for small, big in (("goods_max_rel_err", "goods_max_abs_err"), ("staple_max_abs_err", "goods_max_abs_err"),
                       ("money_rel_err", "money_abs_err")):
        if mbw[small][0] > mbw[big][0] * (1 + 1e-12):
            ev.bad(f"mass_balance_worst.{small}", f"cannot exceed {big}")


def _trace_over_time_ev(ev: _Ev, traces: dict) -> None:
    """R8: a traced cohort's initial benchmark is fixed at week 1 for the life of the UID: the same at every checkpoint
    where it has people (and present at all of them, or at none)."""
    for u, seq in sorted(traces.items(), key=lambda kv: int(kv[0])):
        live = [(w, v) for w, v in seq if v is not None and v.get("people")]
        with_b = [(w, v) for w, v in live if v["staple_per1000"]["people_with_initial_benchmark"] > 0]
        if with_b and len(with_b) != len(live):
            ev.bad(f"tracked_uids.{u}", f"has an initial benchmark at weeks {[w for w, _ in with_b]} but not at "
                                        f"{[w for w, v in live if (w, v) not in with_b]}: it is fixed for the UID's life")
            continue
        if len(with_b) >= 2:
            w0, v0 = with_b[0]
            for w, v in with_b[1:]:
                ev.close(v["staple_per1000"]["initial_fixed_benchmark"], v0["staple_per1000"]["initial_fixed_benchmark"],
                         f"livelihood[{w}].tracked_uids.{u}.staple_per1000.initial_fixed_benchmark",
                         f"the fixed week-1 benchmark differs from week {w0}", rel=1e-9)
        elif len(with_b) == 1:
            ev.not_verified(f"tracked_uids.{u}: initial benchmark seen at one checkpoint only (week {with_b[0][0]}); "
                            "not compared over time, only against the game's range and its groups")


def _standing_not_verified(ev: _Ev, rep: dict) -> None:
    """Statements of a well-formed ON file that no other evidence in it can establish (listed, never assumed)."""
    ev.not_verified("initial UID set: the file lists no UIDs; only the count (week-0 pop rows) and the matched cohort "
                    "counts are checked")
    for w, b in sorted(rep["livelihood"].items(), key=lambda kv: int(kv[0])):
        absent = sorted((u for u, v in b["tracked_uids"].items() if v is None), key=int)
        if absent:
            ev.not_verified(f"livelihood[{w}].tracked_uids {absent}: null (no row) is not cross-checked")
    cps = set(rep["checkpoints"])
    loose = [wk for wk in range(1, rep["weeks"] + 1) if str(wk - 1) not in rep["reports"] and wk not in cps]
    if loose:
        ev.not_verified(f"weekly rows of {len(loose)} weeks with no report before them and no livelihood block: "
                        "plausibility only (people, target, order, delivery, nulls, worst errors)")
    ev.not_verified("livelihood country/profession rows against the report's country rows: different moments of the "
                    "tick (stage 3 vs end); only their own sums and bounds are checked")
    ev.not_verified("cash and SoL per 1000 in livelihood groups: sums only, no bound")
    ev.not_verified("a traced row's profession and size: bounded by its country, profession and global groups only "
                    "(no other per-UID record)")
    ev.not_verified("how a group's money and goods are split among its cohorts: only group totals and the joint bounds "
                    "of the traced cohorts are checked; an individual cohort's wage is not identifiable when group "
                    "totals are unchanged")
    ev.not_verified("a group's initial benchmark per 1000: within the game's staple target range and equal to its "
                    "matched rows; it is not fixed over time (cohorts leave), so it is not compared between weeks")


def evidence_problems(rep: dict, role: str) -> list[str]:
    """The audit evidence of one run file (called by ``run_problems`` once the settings are well formed).

    ON: a report object for every audited week whose own ``week`` is its key; a livelihood block for every
    checkpoint after week 0; one weekly row per played week, in order; finite numbers; nulls only where this tool
    writes them (the need before week 1, empty groups, a traced UID with no row, farmer columns without farmers);
    every breakdown adds up to its whole; the report, weekly row and livelihood block of the same tick agree; the
    summaries are the ones derived from the evidence. OFF: no audit evidence at all.

    Structural plausibility only: a file that passes is complete and consistent, not proven to come from a real run."""
    return _evidence(rep, role).probs


def evidence_not_verified(rep: dict) -> list[str]:
    """What an audit-ON file states that nothing else in it can confirm or contradict (empty list if it has problems:
    then it is rejected, not partly verified). R7."""
    ev = _evidence(rep, "ON")
    return [] if ev.probs else ev.nv


def _evidence(rep: dict, role: str) -> _Ev:
    ev = _Ev(role)
    weeks, cps = rep["weeks"], rep["checkpoints"]
    nf = _nonfinite(rep)
    if nf:
        ev.bad(nf[0], f"is not a finite number ({len(nf)} such value(s) in the file)")
        return ev
    keys = _TOP_KEYS_ON if role == "ON" else _TOP_KEYS_OFF
    if set(rep) != keys:
        ev.bad("file", f"keys missing {sorted(keys - set(rep))} / unexpected {sorted(map(str, set(rep) - keys))[:6]}")
        return ev
    if rep["weekly_columns"] != WEEKLY_COLUMNS:
        ev.bad("weekly_columns", "differ from this tool's columns")
    if not (isinstance(rep["definitions"], dict) and rep["definitions"]
            and all(isinstance(k, str) and isinstance(v, str) for k, v in rep["definitions"].items())):
        ev.bad("definitions", "must be an object of texts")
    if role == "OFF":
        for k, empty in (("reports", {}), ("livelihood", {}), ("weekly", []), ("checks_failed_weeks", {}),
                         ("livelihood_problem_checkpoints", {})):
            if rep[k] != empty:
                ev.bad(k, "an audit-OFF run carries no audit evidence")
        if rep["weekly_problem_weeks"] != 0 or not _is_int(rep["weekly_problem_weeks"]):
            ev.bad("weekly_problem_weeks", "an audit-OFF run carries no audit evidence (must be 0)")
        return ev
    if not (_nonneg_int(rep["initial_uids"]) and rep["initial_uids"] > 0):
        ev.bad("initial_uids", "must be a positive integer")
    else:  # R7: the initial UIDs are every pop row at week 0 (rows with people + rows with none)
        r0 = rep["reports"].get("0")
        if isinstance(r0, dict) and isinstance(r0.get("global"), dict) and _nonneg_int(r0["global"].get("cohorts")) \
                and _nonneg_int(r0.get("empty_cohort_rows")):
            n0 = r0["global"]["cohorts"] + r0["empty_cohort_rows"]
            if rep["initial_uids"] != n0:
                ev.bad("initial_uids", f"{rep['initial_uids']}, but report week 0 has {n0} pop rows")
        else:
            ev.not_verified("initial_uids: no well-formed week-0 report to count the week-0 pop rows")
    mbw = rep["mass_balance_worst"]
    if not (isinstance(mbw, dict) and set(mbw) == set(_MB_KEYS)):
        ev.bad("mass_balance_worst", f"must hold exactly {list(_MB_KEYS)}")
    else:
        for k in _MB_KEYS:
            v = mbw[k]
            n = 3 if k == "goods_max_abs_err" else 2
            if not (isinstance(v, list) and len(v) == n and _num(v[0]) and v[0] >= 0 and _is_int(v[1])
                    and 1 <= v[1] <= weeks and (n == 2 or (isinstance(v[2], str) and v[2].startswith("goods.")))):
                ev.bad(f"mass_balance_worst.{k}", "must be [worst error >= 0, week 1..weeks"
                                                  + (", good code]" if n == 3 else "]"))
    for k, v in sorted(rep["reports"].items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else -1):
        if not _canon_week(k, weeks):
            ev.bad(f"reports[{k!r}]", "key must be a played week written as a plain integer")
        else:
            _week_report_ev(ev, k, v)
    want_l = [str(c) for c in cps if c > 0]
    lv = rep["livelihood"]
    if not isinstance(lv, dict) or sorted(lv, key=str) != sorted(want_l):
        ev.bad("livelihood", f"needs exactly the checkpoints after week 0: {want_l}")
    else:
        tracked: list = []
        traces: dict = {}
        for k in want_l:
            _livelihood_ev(ev, k, lv[k], tracked, rep["reports"].get(k), rep["initial_uids"], traces,
                           rep["reports"].get(str(int(k) - 1)) if k.isdigit() and int(k) > 0 else None)
        if any(t != tracked[0] for t in tracked):
            ev.bad("livelihood", "tracked UIDs differ between checkpoints")
        if not ev.probs:
            _trace_over_time_ev(ev, traces)
    _weekly_ev(ev, rep["weekly"], weeks)
    if ev.probs:
        return ev
    for k in want_l:
        _weekly_vs_livelihood(ev, k, lv[k], rep["weekly"][int(k) - 1])
    _cross_ev(ev, rep)
    if ev.probs:
        return ev
    _standing_not_verified(ev, rep)
    # the summaries written next to the evidence must be the ones derived from it
    derived = {w: r["checks"] for w, r in rep["reports"].items() if r["checks"]}
    if rep["checks_failed_weeks"] != derived:
        ev.bad("checks_failed_weeks", "differs from the checks in the week reports")
    derived_l = {w: b["problems"] for w, b in rep["livelihood"].items() if b["problems"]}
    if rep["livelihood_problem_checkpoints"] != derived_l:
        ev.bad("livelihood_problem_checkpoints", "differs from the problems in the livelihood blocks")
    if rep["weekly_problem_weeks"] != sum(1 for row in rep["weekly"] if row[-1]) or not _is_int(rep["weekly_problem_weeks"]):
        ev.bad("weekly_problem_weeks", "differs from the weekly rows")
    return ev


def parity_problems(off, on) -> list[str]:
    """Why two finished run files (``--parity OFF ON``) are not a valid audit-OFF / audit-ON match; empty if they are.

    Each file must first pass ``run_problems`` on its own; nothing is assumed from a missing or malformed field. Then
    the settings must be equal and every weekly hash, the final save and each checkpoint save must be the same."""
    probs = []
    for rep, role in ((off, "OFF"), (on, "ON")):
        try:
            probs += run_problems(rep, role)
        except Exception as e:  # R6: a value of an unexpected type is a malformed file, reported, not a crash
            probs.append(f"{role}: malformed run file ({type(e).__name__}: {str(e)[:80]})")
    if probs:
        return probs
    for k in _SETTINGS:
        if off[k] != on[k]:
            probs.append(f"setting {k!r} differs: OFF {off[k]!r} ON {on[k]!r}")
    if probs:
        return probs
    if off["hash"] != on["hash"]:
        first = next(i for i, (a, b) in enumerate(zip(off["hash"], on["hash"])) if a != b)
        probs.append(f"weekly hashes differ from week {first}")
    if off["hash"][-1] != on["hash"][-1]:
        probs.append("final hash differs")
    if off["final_save_sha256"] != on["final_save_sha256"]:
        probs.append("final save differs")
    if off["checkpoint_save_sha256"] != on["checkpoint_save_sha256"]:
        bad = sorted((k for k in off["checkpoint_save_sha256"]
                      if off["checkpoint_save_sha256"][k] != on["checkpoint_save_sha256"][k]), key=int)
        probs.append(f"checkpoint saves differ at weeks {bad}")
    return probs


def _write(rep: dict, out: str) -> None:
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(rep, ensure_ascii=False, sort_keys=True, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", default="data/scenario_1836.json")
    ap.add_argument("--weeks", type=int, default=52)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-ai", action="store_true", help="no AI commands (every country idle)")
    ap.add_argument("--long", action="store_true", help=f"allow up to {LONG_MAX_WEEKS} weeks (default limit {MAX_WEEKS})")
    ap.add_argument("--checkpoints", default=",".join(str(c) for c in DEFAULT_CHECKPOINTS))
    ap.add_argument("--track-uid", type=int, action="append", default=None, help="cohort UID to trace (default 3678)")
    ap.add_argument("--compare", action="store_true", help="also run without the audit in this process; compare")
    ap.add_argument("--no-audit", action="store_true",
                    help="play without the audit and write only hashes and save SHA-256 (for a parallel parity run)")
    ap.add_argument("--parity", nargs=2, metavar=("OFF_JSON", "ON_JSON"), help="compare two finished runs and exit")
    ap.add_argument("--out", required=False)
    a = ap.parse_args(argv)
    if a.parity:
        files, probs = [], []
        for role, x in zip(("OFF", "ON"), a.parity):
            try:
                files.append(load_run_json(Path(x).read_text(encoding="utf-8")))
            except _StrictJSONError as e:
                files.append(None)
                probs.append(f"{role}: not strict JSON ({e})")
            except (OSError, ValueError) as e:
                files.append(None)
                probs.append(f"{role}: cannot read a JSON run file ({type(e).__name__})")
        off, on = files
        probs = probs or parity_problems(off, on)
        res = {"pass": not probs, "problems": probs,
               "weeks_compared": len(on["hash"]) if not probs else None,
               "hash_final": on["hash"][-1] if not probs else None,
               "final_save_sha256": on["final_save_sha256"] if not probs else None,
               "checkpoint_save_sha256": on["checkpoint_save_sha256"] if not probs else None,
               # R7: what the pass does not cover (NOT_VERIFIED); a pass is consistency, not authenticity
               "not_verified": evidence_not_verified(on) if not probs else None}
        print(json.dumps(res, indent=1, sort_keys=True))
        if a.out:
            _write(res, a.out)
        return 0 if not probs else 1
    if not a.out:
        ap.error("--out is required")
    cps = tuple(int(x) for x in a.checkpoints.split(",") if x.strip())
    kw = dict(allow_long=a.long, checkpoints=cps, track_uids=a.track_uid)
    if a.compare:
        res = compare(a.scenario, a.weeks, a.seed, not a.no_ai, **kw)
        rep = res.pop("audited")
        rep["compare"] = res
    else:
        import hashlib

        with tempfile.TemporaryDirectory() as td:
            fin = os.path.join(td, "final.sgs")
            cpd = os.path.join(td, "cp")
            os.makedirs(cpd)
            rep = run(a.scenario, a.weeks, a.seed, not a.no_ai, audit=not a.no_audit, save_to=fin,
                      save_checkpoints_dir=cpd if a.weeks > MAX_WEEKS else None, **kw)
            rep["final_save_sha256"] = hashlib.sha256(Path(fin).read_bytes()).hexdigest()
    failed = {w: r["checks"] for w, r in rep["reports"].items() if r["checks"]}
    rep["checks_failed_weeks"] = failed
    probs = {w: b["problems"] for w, b in rep.get("livelihood", {}).items() if b["problems"]}
    weekly_probs = sum(1 for row in rep.get("weekly", []) if row[-1])
    rep["livelihood_problem_checkpoints"] = probs
    rep["weekly_problem_weeks"] = weekly_probs
    rep["weekly_columns"] = WEEKLY_COLUMNS
    _write(rep, a.out)
    c = rep.get("compare", {})
    mbw = rep.get("mass_balance_worst", {})
    print(f"weeks={a.weeks} seed={a.seed} ai={not a.no_ai} audit={not a.no_audit} checks_failed_weeks={len(failed)} "
          f"problem_weeks={weekly_probs}" + (f" mass_worst={mbw}" if mbw else "")
          + (f" hash_identical={c['hash_identical']} save_identical={c['save_identical']}"
             f" checkpoint_saves_identical={c['checkpoint_saves_identical']}" if c else ""))
    ok = not failed and not probs and weekly_probs == 0
    if c:
        ok = ok and c["hash_identical"] and c["save_identical"] and c["checkpoint_saves_identical"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
