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

Usage (repository root; at most 52 weeks):
    python tools/livelihood_account_audit.py --weeks 52 --seed 42 --out <file.json>
    python tools/livelihood_account_audit.py --weeks 52 --seed 42 --no-ai --compare --out <file.json>
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from game.core.constants import PROF_FARMER, PROF_NAME_BY_ID, PROFESSION_COUNT  # noqa: E402
from game.population import income_ledger as il  # noqa: E402

MAX_WEEKS = 52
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
        if not _close(to_pops, g["ledger_income"][name] + no_row):
            bad.append(f"{name}: ledger rows to pops {to_pops!r} != current rows {g['ledger_income'][name]!r} "
                       f"+ rows without a current pop {no_row!r}")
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


def run(scenario: str, weeks: int, seed: int, all_ai: bool, audit: bool, detail_weeks: set[int] | None = None,
        save_to: str | None = None, reverse_countries: bool = False) -> dict:
    """Play ``weeks`` weeks. With ``audit`` the account is read after every week (and at week 0)."""
    if not 1 <= int(weeks) <= MAX_WEEKS:
        raise ValueError(f"weeks must be 1..{MAX_WEEKS} (targeted diagnostic)")
    from game.ai import evaluate_all_ai_countries
    from game.core.engine import SimulationCore

    with tempfile.TemporaryDirectory() as td:
        path = _reversed_scenario(scenario, Path(td)) if reverse_countries else scenario
        core = SimulationCore.load_scenario(path, seed=seed)
    st = core.state
    detail_weeks = set(detail_weeks or {0, 1, int(weeks)})
    res: dict = {"scenario": Path(scenario).name, "seed": int(seed), "all_ai": bool(all_ai), "audit": bool(audit),
                 "weeks": int(weeks), "reverse_countries": bool(reverse_countries),
                 "hash": [st.compute_state_hash()], "reports": {}}
    if audit:
        res["reports"]["0"] = measure(st, detail=0 in detail_weeks)
    n_c = int(st.country_id.shape[0])
    for _w in range(int(weeks)):
        if all_ai:
            core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n_c))))
        core.step_week()
        if audit:
            wk = int(st.current_week)
            res["reports"][str(wk)] = measure(st, detail=wk in detail_weeks)
        res["hash"].append(st.compute_state_hash())
    if save_to:
        from game.core.persistence import save_simulation

        save_simulation(core, save_to)
    return res


def compare(scenario: str, weeks: int, seed: int, all_ai: bool) -> dict:
    """Same game with and without the audit: hashes every week and the final save bytes must be identical."""
    with tempfile.TemporaryDirectory() as td:
        off_p, on_p = os.path.join(td, "off.sgs"), os.path.join(td, "on.sgs")
        off = run(scenario, weeks, seed, all_ai, audit=False, save_to=off_p)
        on = run(scenario, weeks, seed, all_ai, audit=True, save_to=on_p)
        b_off, b_on = Path(off_p).read_bytes(), Path(on_p).read_bytes()
    import hashlib

    diff = [i for i, (a, b) in enumerate(zip(off["hash"], on["hash"])) if a != b]
    return {"weeks_compared": len(off["hash"]), "hash_first_diff_week": diff[0] if diff else None,
            "hash_final": on["hash"][-1], "save_sha256_off": hashlib.sha256(b_off).hexdigest(),
            "save_sha256_on": hashlib.sha256(b_on).hexdigest(), "save_identical": b_off == b_on,
            "hash_identical": not diff and len(off["hash"]) == len(on["hash"]), "audited": on}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", default="data/scenario_1836.json")
    ap.add_argument("--weeks", type=int, default=52)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-ai", action="store_true", help="no AI commands (every country idle)")
    ap.add_argument("--compare", action="store_true", help="also run without the audit; compare hashes and save")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.compare:
        res = compare(a.scenario, a.weeks, a.seed, not a.no_ai)
        rep = res.pop("audited")
        rep["compare"] = res
    else:
        rep = run(a.scenario, a.weeks, a.seed, not a.no_ai, audit=True)
    failed = {w: r["checks"] for w, r in rep["reports"].items() if r["checks"]}
    rep["checks_failed_weeks"] = failed
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, sort_keys=True, indent=1), encoding="utf-8")
    c = rep.get("compare", {})
    print(f"weeks={a.weeks} seed={a.seed} ai={not a.no_ai} checks_failed_weeks={len(failed)}"
          + (f" hash_identical={c['hash_identical']} save_identical={c['save_identical']}" if c else ""))
    return 0 if not failed and (not c or (c["hash_identical"] and c["save_identical"])) else 1


if __name__ == "__main__":
    raise SystemExit(main())
