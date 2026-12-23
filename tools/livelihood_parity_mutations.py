"""Reproduce the --parity rejection cases of the livelihood account audit on real run files (developer tool).

Each case takes a real audit-OFF / audit-ON pair, breaks one thing (the hashes and saves stay the real ones) and runs
``livelihood_account_audit.py --parity`` on the result through its own command line, strict JSON reading included.
The unchanged pair must pass and every broken pair must be rejected. A pass only shows that a file is complete and
consistent (structural plausibility); it is not a proof that a real run made it.

    python tools/livelihood_parity_mutations.py --pair 52w_ai OFF.json ON.json [--pair NAME OFF ON ...] [--out R.json]

Exit 0 when every unchanged pair passes and every case is rejected."""
from __future__ import annotations

import argparse
import contextlib
import copy
import io
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import livelihood_account_audit as la  # noqa: E402


# -- where to break a file (the same rule on a 52-week short run and a 2600-week long run) -------------------------
def first_cp(rep: dict) -> str:
    """The first checkpoint after week 0 (it has a report, a livelihood block and a weekly row)."""
    return str(min(c for c in rep["checkpoints"] if c > 0))


def other_week(rep: dict, w: str) -> str:
    """The audited week nearest to ``w`` (not 0, not ``w``): a real report of a different week."""
    ks = [int(k) for k in rep["reports"] if k not in ("0", w)]
    return str(min(ks, key=lambda k: (abs(k - int(w)), k)))


def anchored_week(rep: dict) -> int:
    """The first non-checkpoint week whose previous week has a report (its weekly row is tied to that report)."""
    cps = set(rep["checkpoints"])
    return next(w for w in range(1, rep["weeks"] + 1) if str(w - 1) in rep["reports"] and w not in cps)


def tracked_row(rep: dict, w: str) -> str:
    tu = rep["livelihood"][w]["tracked_uids"]
    live = [u for u in sorted(tu, key=int) if tu[u] is not None and tu[u].get("people")]

    def seen(u):  # prefer the UID with people at the most checkpoints, then the largest (a case needs a real row)
        return (sum(1 for b in rep["livelihood"].values() if (b["tracked_uids"].get(u) or {}).get("people")),
                tu[u]["people"])
    u = max(live, key=seen) if live else None
    if u is None:
        raise LookupError("no traced UID has a row at the first checkpoint")
    return u


def _aggs(b: dict):
    """Every population-weighted group of a livelihood block."""
    yield b["global"]
    yield b["matched_initial_uids"]
    for k in ("farm_vs_other", "farm_vs_other_matched", "by_country", "by_profession", "by_country_profession_matched",
              "tracked_uids"):
        yield from (v for v in b[k].values() if v is not None)


# -- the cases ----------------------------------------------------------------------------------------------------
def _on(f):
    def g(off, on):
        f(on)
        return off, on
    return g


def _off(f):
    def g(off, on):
        f(off, on)
        return off, on
    return g


def _report_null(r):
    r["reports"][first_cp(r)] = None


def _report_copied(r):
    w = first_cp(r)
    r["reports"][w] = copy.deepcopy(r["reports"][other_week(r, w)])


def _report_copied_relabelled(r):
    w = first_cp(r)
    _report_copied(r)
    r["reports"][w]["week"] = int(w)


def _reports_null_weekly_removed(r):
    r["reports"] = {k: None for k in r["reports"]}
    r["weekly"] = []


def _cash_nan(r):
    r["reports"][first_cp(r)]["global"]["cash"] = float("nan")


def _off_as_on(with_reports: bool):
    def g(off, on):
        fake = copy.deepcopy(off)
        fake["audit"] = True
        fake["reports"] = copy.deepcopy(on["reports"]) if with_reports else {k: None for k in on["reports"]}
        return off, fake
    return g


def _livelihood_null(r):
    r["livelihood"][first_cp(r)] = None


def _weekly_dup(r):
    r["weekly"][10] = list(r["weekly"][9])


def _tracked_removed(r):
    r["livelihood"][first_cp(r)]["tracked_uids"] = {}


def _need_null(r):
    r["reports"][first_cp(r)]["global"]["need_before_cash_cap"] = None


def _weekly_inf(r):
    r["weekly"][3][4] = float("inf")


# R6 (Windows R5 review)
def _ledger_absent_income_kept(r):
    rep = r["reports"][first_cp(r)]
    rep["ledger_present"], rep["ledger_week"] = False, None


def _weekly_non_cp_zeroed(r):
    cps = set(r["checkpoints"])
    for i, row in enumerate(r["weekly"]):
        if i + 1 not in cps:
            r["weekly"][i] = [row[0]] + [0] * (len(row) - 1)


def _breakdowns_emptied(r):
    b = r["livelihood"][first_cp(r)]
    b["by_country"], b["by_profession"], b["by_country_profession_matched"] = {}, {}, {}


def _tracked_profession_list(r):
    w = first_cp(r)
    r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["profession"] = []


def _jointly_misdated(r):
    w = first_cp(r)
    _report_copied(r)
    r["reports"][w]["week"], r["reports"][w]["ledger_week"] = int(w), int(w) - 1


def _mb_third_entry_nan(r):  # the third worst-error entry as the file writes them (keys sorted)
    k = sorted(r["mass_balance_worst"])[2]
    r["mass_balance_worst"][k][0] = float("nan")


def _mb_third_element_nan(r):  # the third field of the goods entry (the good's code)
    r["mass_balance_worst"]["goods_max_abs_err"][2] = float("nan")


def _dup_top(role: str):
    """A repeated top-level key placed first: a last-wins reader would see only the real value."""
    def g(off, on):
        rep = on if role == "ON" else off
        text = json.dumps(rep, sort_keys=True)
        text = '{"seed": -1, ' + text[1:]
        return (off, text) if role == "ON" else (text, on)
    return g


def _dup_nested(off, on):
    w = first_cp(on)
    real = on["reports"][w]
    on["reports"][w] = "__R6_PLACEHOLDER__"
    text = json.dumps(on, sort_keys=True).replace('"__R6_PLACEHOLDER__"',
                                                  '{"week": ' + str(int(w) + 1) + ", " + json.dumps(real, sort_keys=True)[1:])
    return off, text


def _off_seed_nan(off, on):
    off["seed"] = float("nan")


def _off_weekly(off, on):
    off["weekly"] = copy.deepcopy(on["weekly"])


def _off_reports(off, on):
    off["reports"] = copy.deepcopy(on["reports"])


def _weekly_people_changed(r):
    r["weekly"][anchored_week(r) - 1][1] += 1


def _weekly_farmer_nulled(r):
    row = r["weekly"][anchored_week(r) - 1]
    row[5] = row[6] = row[7] = row[11] = None


def _wage_scaled_with_weekly(r):
    w = first_cp(r)
    for a in _aggs(r["livelihood"][w]):
        if a.get("people"):
            a["stage7_per1000"]["wage"] *= 1.01
    r["weekly"][int(w) - 1][9] = la._r(r["livelihood"][w]["global"]["stage7_per1000"]["wage"])


def _report_country_removed(r):
    bc = r["reports"][first_cp(r)]["by_country"]
    del bc[max(bc, key=lambda c: bc[c]["all"]["people"])]


def _need_zero_at_w0(r):
    r["reports"]["0"]["global"]["need_before_cash_cap"] = 0.0


def _ledger_absent_money_zeroed(r):
    rep = r["reports"][first_cp(r)]
    rep["ledger_present"], rep["ledger_week"] = False, None

    def zero(row):
        for k in row["ledger_income"]:
            row["ledger_income"][k] = 0.0
        for k in row["ledger_paid"]:
            row["ledger_paid"][k] = 0.0
        row["ledger_received_total"] = row["ledger_net"] = 0.0
        row["per_person_week"]["ledger_received"] = 0.0
        nd = row["need_before_cash_cap"]
        if nd:
            row["received_over_need"] = 0.0
    zero(rep["global"])
    for v in rep["farm_vs_other"].values():
        zero(v)
    for v in rep["by_profession"].values():
        zero(v)
    for c in rep["by_country"].values():
        for g in ("all", la.GROUP_FARM, la.GROUP_OTHER):
            zero(c[g])
    for reg in rep.get("by_region", {}).values():
        for g in (la.GROUP_FARM, la.GROUP_OTHER):
            zero(reg[g])
    for k in rep["ledger_income_to_empty_cohorts"]:
        rep["ledger_income_to_empty_cohorts"][k] = 0.0


# R7 (Windows R6 review): coherent swaps and contradictions that keep every total unchanged
def _cp_countries(b: dict, q: str) -> list[str]:
    """Countries with a matched ``q`` row, largest first (ties by code)."""
    cpm = b["by_country_profession_matched"]
    return sorted((k.split(":")[0] for k in cpm if k.endswith(":" + q)), key=lambda c: (-cpm[f"{c}:{q}"]["people"], c))


def _swap(d: dict, a: str, b: str) -> None:
    d[a], d[b] = d[b], d[a]


def _farmer_rows_swapped(r):
    b = r["livelihood"][first_cp(r)]
    cs = _cp_countries(b, "FARMER")
    _swap(b["by_country_profession_matched"], f"{cs[0]}:FARMER", f"{cs[-1]}:FARMER")


def _uid_country_changed(r):
    w = first_cp(r)
    v = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]
    v["country"] = next(c for c in sorted(r["livelihood"][w]["by_country"], key=lambda c: (c != "USA", c))
                        if c != v["country"])


def _uid_region_unknown(r):
    w = first_cp(r)
    r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["region"] = "hist1836.NO_SUCH_REGION"


def _uid_wage_above_whole(r):
    w = first_cp(r)
    b = r["livelihood"][w]
    v = b["tracked_uids"][tracked_row(r, w)]
    whole = b["global"]["stage7_per1000"]["wage"] * b["global"]["people"] / 1000.0
    v["stage7_per1000"]["wage"] = 2.0 * whole * 1000.0 / v["people"]


def _initial_uids_one(r):
    r["initial_uids"] = 1


def _farmer_academic_cross_swapped(r):
    b = r["livelihood"][first_cp(r)]
    f, a = _cp_countries(b, "FARMER")[0], _cp_countries(b, "ACADEMIC")[-1]
    _swap(b["by_country_profession_matched"], f"{f}:FARMER", f"{a}:ACADEMIC")


def _livelihood_countries_swapped(r):
    b = r["livelihood"][first_cp(r)]
    cs = sorted(b["by_country"], key=lambda c: (-b["by_country"][c]["people"], c))
    _swap(b["by_country"], cs[0], cs[-1])


def _report_countries_swapped(r):
    bc = r["reports"][first_cp(r)]["by_country"]
    cs = sorted(bc, key=lambda c: (-bc[c]["all"]["people"], c))
    _swap(bc, cs[0], cs[-1])


def _same_country_professions_swapped(r):
    b = r["livelihood"][first_cp(r)]
    c = _cp_countries(b, "FARMER")[0]
    q = next(k.split(":")[1] for k in sorted(b["by_country_profession_matched"])
             if k.startswith(c + ":") and not k.endswith(":FARMER"))
    _swap(b["by_country_profession_matched"], f"{c}:FARMER", f"{c}:{q}")


# R8 (Windows R7 review): traced cohorts against the joint (matched country x profession) rows, benchmarks, domains
class NotApplicable(Exception):
    """The case needs evidence this pair does not have (e.g. a second checkpoint); reported as n/a, not as a pass."""


def _total(a: dict, kind: str) -> float:
    return a["stage7_per1000"][kind] * a["people"] / 1000.0


def _set_total(a: dict, kind: str, value: float) -> None:
    a["stage7_per1000"][kind] = value * 1000.0 / a["people"]


def _uid_wage_between_joint_and_groups(r):
    """One traced cohort's wage above its matched country x profession row but below its country and profession."""
    w = first_cp(r)
    b = r["livelihood"][w]
    v = b["tracked_uids"][tracked_row(r, w)]
    joint = _total(b["by_country_profession_matched"][f"{v['country']}:{v['profession']}"], "wage")
    single = min(_total(b["by_country"][v["country"]], "wage"), _total(b["by_profession"][v["profession"]], "wage"))
    _set_total(v, "wage", 2_000_000.0 if joint < 2_000_000.0 < single else (joint + single) / 2.0)


def _second_trace(r, u2: str = "2758"):
    """A second traced UID key at every checkpoint, holding a copy of the first traced row."""
    for b in r["livelihood"].values():
        u = next(k for k in sorted(b["tracked_uids"], key=int))
        b["tracked_uids"][u2] = copy.deepcopy(b["tracked_uids"][u])


def _two_uids_each(value: float):
    def g(r):
        w = first_cp(r)
        u = tracked_row(r, w)
        _second_trace(r)
        for k in (u, "2758"):
            _set_total(r["livelihood"][w]["tracked_uids"][k], "wage", value)
    return g


def _two_uids_unproven_each(value: float):
    """As above, but neither cohort shows an initial benchmark (so no country x profession bound applies)."""
    def g(r):
        _two_uids_each(value)(r)
        w = first_cp(r)
        for k in (tracked_row(r, w), "2758"):
            sp = r["livelihood"][w]["tracked_uids"][k]["staple_per1000"]
            sp["people_with_initial_benchmark"] = 0
            sp["initial_fixed_benchmark"] = sp["delivered_matched_initial"] = None
            sp["delivered_over_initial_benchmark"] = None
    return g


def _uid_benchmark_count_one(r):
    w = first_cp(r)
    r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["staple_per1000"]["people_with_initial_benchmark"] = 1


def _matched_quantities_doubled(r):
    """Every group's matched delivery and its ratio doubled together (all sums stay consistent)."""
    for a in _aggs(r["livelihood"][first_cp(r)]):
        sp = a.get("staple_per1000")
        if sp and sp["delivered_matched_initial"] is not None:
            sp["delivered_matched_initial"] *= 2.0
            if sp["delivered_over_initial_benchmark"] is not None:
                sp["delivered_over_initial_benchmark"] *= 2.0
    w = first_cp(r)
    fs = r["livelihood"][w]["farm_vs_other"]["FARMER"].get("staple_per1000", {})
    r["weekly"][int(w) - 1][7] = la._r(fs.get("delivered_over_initial_benchmark"))


def _uid_matched_doubled(r):
    w = first_cp(r)
    sp = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["staple_per1000"]
    sp["delivered_matched_initial"] *= 2.0
    sp["delivered_over_initial_benchmark"] *= 2.0


def _uid_benchmark_moved_at_one_checkpoint(r):
    """The traced cohort's fixed week-1 benchmark doubled at the first checkpoint only, its ratio adjusted."""
    if sum(1 for c in r["checkpoints"] if c > 0) < 2:
        raise NotApplicable("needs two checkpoints after week 0 (a fixed benchmark is compared over time)")
    w = first_cp(r)
    sp = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["staple_per1000"]
    sp["initial_fixed_benchmark"] *= 2.0
    sp["delivered_over_initial_benchmark"] = sp["delivered_matched_initial"] / sp["initial_fixed_benchmark"]


def _uid_need_and_spent_negative(r):
    w = first_cp(r)
    nm = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["nominal_per1000"]
    nm["need_before_cash_cap"] = nm["basket_spent"] = -1.0


def _uid_target_above_game_range(r):
    w = first_cp(r)
    sp = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]["staple_per1000"]
    sp["target_now"] += 100.0
    sp["premarket_cash_order_shortfall"] += 100.0
    sp["delivered_over_target_now"] = sp["delivered_physical"] / sp["target_now"]


# R9 (Windows R8 review): traced rows without an initial benchmark, and rows with 0 people at stage 3
def _drop_basis(sp: dict) -> None:
    sp["people_with_initial_benchmark"] = 0
    sp["initial_fixed_benchmark"] = sp["delivered_matched_initial"] = sp["delivered_over_initial_benchmark"] = None


def _uid_basis_removed(wage: float | None = None, second: bool = False):
    """The traced cohort's benchmark removed (count 0, fields null) and nothing else; optionally a wage and a second UID."""
    def g(r):
        w = first_cp(r)
        u = tracked_row(r, w)
        if second:
            _second_trace(r)
        for k in ([u, "2758"] if second else [u]):
            v = r["livelihood"][w]["tracked_uids"][k]
            _drop_basis(v["staple_per1000"])
            if wage is not None:
                _set_total(v, "wage", wage)
    return g


def _containing_groups(b: dict, v: dict):
    farm = v["profession"] == la.PROF_NAME_BY_ID[la.PROF_FARMER]
    grp = la.GROUP_FARM if farm else la.GROUP_OTHER
    return [b["global"], b["matched_initial_uids"], b["farm_vs_other"][grp], b["farm_vs_other_matched"][grp],
            b["by_country"][v["country"]], b["by_profession"][v["profession"]],
            b["by_country_profession_matched"][f"{v['country']}:{v['profession']}"]]


def coherent_partial_basis(r, wage: float | None = None):
    """A coherent world where the traced initial cohort had no week-1 benchmark (e.g. size 0 at week 1): its benchmark
    is taken out of the row and, consistently, out of every group that holds it, at every checkpoint, together with the
    weekly farmer benchmark ratio. Valid data (expected to pass) unless a wage is also set."""
    w0 = first_cp(r)
    u = tracked_row(r, w0)
    for w, b in r["livelihood"].items():
        v = b["tracked_uids"].get(u)
        if not v or not v.get("people"):
            continue
        su = v["staple_per1000"]
        pu, bu, du = su["people_with_initial_benchmark"], su["initial_fixed_benchmark"], su["delivered_matched_initial"]
        for a in _containing_groups(b, v):
            sp = a["staple_per1000"]
            pb = sp["people_with_initial_benchmark"] - pu
            if pb > 0:
                bt = sp["initial_fixed_benchmark"] * sp["people_with_initial_benchmark"] - bu * pu
                dt = sp["delivered_matched_initial"] * sp["people_with_initial_benchmark"] - du * pu
                sp["people_with_initial_benchmark"] = pb
                sp["initial_fixed_benchmark"], sp["delivered_matched_initial"] = bt / pb, dt / pb
                sp["delivered_over_initial_benchmark"] = sp["delivered_matched_initial"] / sp["initial_fixed_benchmark"]
            else:
                _drop_basis(sp)
        _drop_basis(su)
        fs = b["farm_vs_other"]["FARMER"].get("staple_per1000", {})
        r["weekly"][int(w) - 1][7] = la._r(fs.get("delivered_over_initial_benchmark"))
    if wage is not None:
        _set_total(r["livelihood"][w0]["tracked_uids"][u], "wage", wage)


def _zero_row(r):
    """(week, UID) of a genuine traced row with 0 people at stage 3, or NotApplicable."""
    for w in sorted(r["livelihood"], key=int):
        for u, v in sorted(r["livelihood"][w]["tracked_uids"].items(), key=lambda kv: int(kv[0])):
            if v is not None and v.get("people") == 0:
                return w, u
    raise NotApplicable("needs a traced UID with 0 people at stage 3 (a real one: the 260-week AI-off run, UID 2682)")


def _zero_row_one_cohort(r):
    w, u = _zero_row(r)
    r["livelihood"][w]["tracked_uids"][u]["cohorts"] = 1


def _zero_row_with_holdings(r):
    """The 0-person row given the per-1000 figures of another traced row (holdings with no people)."""
    w, u = _zero_row(r)
    src = next(v for v in r["livelihood"][w]["tracked_uids"].values() if v and v.get("people"))
    v = r["livelihood"][w]["tracked_uids"][u]
    for k in la._AGG_KEYS - {"people", "cohorts"}:
        v[k] = copy.deepcopy(src[k])


def _zero_row_other_country(r):
    w, u = _zero_row(r)
    v = r["livelihood"][w]["tracked_uids"][u]
    v["country"] = next(c for c in sorted(r["livelihood"][w]["by_country"]) if c != v["country"])


def _zero_rows_beyond_count(r):
    w, u = _zero_row(r)
    r["livelihood"][w]["cohorts_empty_at_stage3"] = 0


def _live_row_as_zero_row(r):
    """A traced row with people kept but only the 0-person keys (the six figures missing)."""
    w = first_cp(r)
    v = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]
    for k in la._AGG_KEYS - {"people", "cohorts"}:
        del v[k]


def _live_row_emptied(r):
    """A live traced row rewritten as a 0-person row (the groups still hold its people)."""
    w = first_cp(r)
    v = r["livelihood"][w]["tracked_uids"][tracked_row(r, w)]
    for k in la._AGG_KEYS - {"people", "cohorts"}:
        del v[k]
    v["people"] = v["cohorts"] = 0


def coherent_partial_basis_pair(off, on):
    """The coherent partial-basis world on copies (the inputs are left unchanged)."""
    return _on(coherent_partial_basis)(copy.deepcopy(off), copy.deepcopy(on))


# R10 (Windows R9 review): unmatched capacity placed in chosen groups, coherently, and traced rows without a benchmark.
# A "slice" is an anonymous unmatched part taken from a matched country x profession row (proportional values, one
# cohort); a "move" makes a traced row itself unmatched (its values leave the matched groups, its benchmark every
# group), at every checkpoint. Both keep every table consistent; they change only who is matched.
def _reduce(a: dict, sv: dict, full: bool) -> None:
    """Take the totals `sv` out of group `a`: everything (a matched group) or only the benchmark (a whole group)."""
    sp, nm, s7 = a["staple_per1000"], a["nominal_per1000"], a["stage7_per1000"]
    old = la._agg_values(a)
    pb = sp["people_with_initial_benchmark"] - sv["people_with_initial_benchmark"]
    if full:
        ppl, coh = a["people"] - sv["people"], a["cohorts"] - sv["cohorts"]
        if ppl <= 0 or coh <= 0:
            raise NotApplicable("the matched group would be left empty")
        k = 1000.0 / ppl
        uk = la._undelivered_key(sp)
        for f in ("target_now", "ordered_after_cash_cap", "delivered_physical", "premarket_cash_order_shortfall"):
            sp[f] = (old[f"staple.{f}"] - sv[f"staple.{f}"]) * k
        sp[uk] = (old["staple.undelivered"] - sv["staple.undelivered"]) * k
        sp["delivered_over_target_now"] = sp["delivered_physical"] / sp["target_now"] if sp["target_now"] > 0 else None
        for f in ("need_before_cash_cap", "cash_premarket", "basket_spent"):
            nm[f] = (old[f"nominal.{f}"] - sv[f"nominal.{f}"]) * k
        for f in la._LEDGER_KINDS:
            s7[f] = max(0.0, (old[f"stage7.{f}"] - sv[f"stage7.{f}"]) * k)
        a["sol_premarket_popweighted"] = (old["sol_premarket"] - sv["sol_premarket"]) / ppl
        a["share_people_order_cut_by_cash"] = min(1.0, max(0.0, (old["people_order_cut"] - sv["people_order_cut"]) / ppl))
        a["people"], a["cohorts"] = ppl, coh
    if pb > 0:
        bt, bd = old["bench.target"] - sv["bench.target"], old["bench.delivered"] - sv["bench.delivered"]
        sp["people_with_initial_benchmark"] = pb
        sp["initial_fixed_benchmark"], sp["delivered_matched_initial"] = bt * 1000.0 / pb, bd * 1000.0 / pb
        sp["delivered_over_initial_benchmark"] = sp["delivered_matched_initial"] / sp["initial_fixed_benchmark"]
    else:
        _drop_basis(sp)


def _unmatch(r: dict, w: str, c: str, q: str, sv: dict) -> None:
    """Make the part `sv` of country c, profession q unmatched in block w (and keep the weekly farmer ratio)."""
    b = r["livelihood"][w]
    farm = q == la.PROF_NAME_BY_ID[la.PROF_FARMER]
    grp = la.GROUP_FARM if farm else la.GROUP_OTHER
    for a in (b["by_country_profession_matched"][f"{c}:{q}"], b["matched_initial_uids"], b["farm_vs_other_matched"][grp]):
        _reduce(a, sv, full=True)
    for a in (b["global"], b["by_country"][c], b["by_profession"][q], b["farm_vs_other"][grp]):
        _reduce(a, sv, full=False)
    fs = b["farm_vs_other"]["FARMER"].get("staple_per1000", {})
    r["weekly"][int(w) - 1][7] = la._r(fs.get("delivered_over_initial_benchmark"))


def _slice_values(row: dict, people: int, like: dict | None, cohorts: int) -> dict | None:
    """Totals of an unmatched part of `people` people in `cohorts` cohorts of matched row `row`, per person like row
    `like` (so only the people capacity can tell it from the traced row) or like `row`; None if `row` cannot hold it."""
    if row["staple_per1000"]["people_with_initial_benchmark"] != row["people"] or row["cohorts"] <= cohorts \
            or row["people"] <= people:
        return None
    src = like if like is not None else row
    f = people / src["people"]
    sv = {k: v * f for k, v in la._agg_values(src).items()}
    sv.update({"people": people, "cohorts": cohorts, "people_with_initial_benchmark": people})
    rv = la._agg_values(row)
    return None if any(sv[k] > rv[k] + 1e-9 * max(1.0, abs(rv[k])) for k in sv) else sv


def slice_unmatched(r: dict, w: str, cq: str, people: int, like: dict | None = None, cohorts: int = 1) -> None:
    sv = _slice_values(r["livelihood"][w]["by_country_profession_matched"][cq], people, like, cohorts)
    if sv is None:
        raise NotApplicable(f"matched row {cq} cannot give an unmatched part of {people} people")
    _unmatch(r, w, *cq.split(":"), sv)


def move_unmatched(r: dict, u: str) -> None:
    """The traced UID becomes an unmatched cohort at every checkpoint where it has people (coherent)."""
    for w, b in r["livelihood"].items():
        v = b["tracked_uids"].get(u)
        if not v or not v.get("people"):
            continue
        sv = la._agg_values(v)
        _unmatch(r, w, v["country"], v["profession"], sv)
        _drop_basis(v["staple_per1000"])


def _capacity_row(r: dict, w: str, v: dict, where: str, people: int, units: int = 1) -> str:
    """A matched row to slice from: in the traced row's own row ('in_group'), in its country but the other farm/other
    group ('country_outside'), or in its profession in another country ('profession_outside')."""
    b = r["livelihood"][w]
    fn = la.PROF_NAME_BY_ID[la.PROF_FARMER]
    c, q = v["country"], v["profession"]
    if where == "in_group":
        cand = [f"{c}:{q}"]
    elif where == "country_outside":
        cand = [k for k in b["by_country_profession_matched"] if k.split(":")[0] == c and (k.split(":")[1] == fn) != (q == fn)]
    else:
        cand = [k for k in b["by_country_profession_matched"] if k.split(":")[1] == q and k.split(":")[0] != c]
    cpm = b["by_country_profession_matched"]
    cand = sorted((k for k in cand if _slice_values(cpm[k], people, v, units) is not None),
                  key=lambda k: (-cpm[k]["people"], k))
    if not cand:
        raise NotApplicable(f"no matched row '{where}' can give an unmatched part like the traced row ({people} people)")
    return cand[0]


def _copy_trace(r: dict, w: str, u: str, u2: str = "2758") -> None:
    """A second traced UID key at every checkpoint: a copy of traced row u (only for cases that must be rejected)."""
    for b in r["livelihood"].values():
        if u2 in b["tracked_uids"]:
            raise NotApplicable(f"UID {u2} is already traced")
        b["tracked_uids"][u2] = copy.deepcopy(b["tracked_uids"].get(u))


def needs_stage3_split(r: dict, w: str) -> None:
    if str(int(w) - 1) not in r["reports"]:
        raise NotApplicable("the country x farmer/other split at stage 3 needs the report of the week before; this pair "
                            "has none at the first checkpoint, so the intersection bound is NOT_VERIFIED there")


def joint_case(placement: tuple, joint: bool, intersection_only: bool, every: bool = False):
    """Grid case: unmatched capacity placed per `placement` (each (where, units of one traced row's people)), then
    the traced row (and, if joint, a copy as a second UID) stripped of its benchmark in the row only; at the first
    checkpoint, or (every=True) at every checkpoint where the row has people, so that no other week contradicts it."""
    def g(r):
        w0 = first_cp(r)
        if intersection_only:
            needs_stage3_split(r, w0)
        u = tracked_row(r, w0)
        if joint:
            _copy_trace(r, w0, u)
        for w in (sorted(r["livelihood"], key=int) if every else [w0]):
            v = r["livelihood"][w]["tracked_uids"].get(u)
            if not v or not v.get("people"):
                continue
            n = v["people"]
            for where, units in placement:
                slice_unmatched(r, w, _capacity_row(r, w, v, where, n * units, units), n * units, like=v, cohorts=units)
            for k in ([u, "2758"] if joint else [u]):
                _drop_basis(r["livelihood"][w]["tracked_uids"][k]["staple_per1000"])
    return g


# (level whose capacity is short, placement, joint, only the intersection is short)
JOINT_GRID = {
    "world_zero_single": ((), False, False),
    "world_zero_joint": ((), True, False),
    "country_zero_single": ((("profession_outside", 1),), False, False),
    "profession_zero_single": ((("country_outside", 1),), False, False),
    "intersection_zero_single": ((("profession_outside", 1), ("country_outside", 1)), False, True),
    "intersection_zero_joint": ((("profession_outside", 2), ("country_outside", 2)), True, True),
    "intersection_short_joint": ((("in_group", 1), ("profession_outside", 1), ("country_outside", 1)), True, True),
    "country_short_joint": ((("in_group", 1), ("profession_outside", 1)), True, False),
    "profession_short_joint": ((("in_group", 1), ("country_outside", 1)), True, False),
}


def _moved(extra: tuple = (), all_traces: bool = False):
    def g(r):
        w = first_cp(r)
        u = tracked_row(r, w)
        v = r["livelihood"][w]["tracked_uids"][u]
        for where, units in extra:
            n = v["people"] * units
            slice_unmatched(r, w, _capacity_row(r, w, v, where, n, units), n, like=v, cohorts=units)
        us = [k for k, x in sorted(r["livelihood"][w]["tracked_uids"].items()) if x and x.get("people")] if all_traces \
            else [u]
        if all_traces and len(us) < 2:
            raise NotApplicable("needs two traced UIDs with people")
        for k in us:
            move_unmatched(r, k)
    return g


# R11 (Windows R10 review): country x profession c:q is exactly its matched row when its country, or its profession,
# has no unmatched people (true at every checkpoint of the real files, with or without a report for the week before).
def drop_basis_slice(r: dict, w: str, cq: str, people: int, like: dict) -> None:
    """`people` matched people of row cq lose their week-1 benchmark (they stay matched), per person like row `like`;
    taken out of every group that holds them, so the file stays consistent."""
    b = r["livelihood"][w]
    row = b["by_country_profession_matched"].get(cq)
    if not row or row["staple_per1000"]["people_with_initial_benchmark"] < people or people <= 0:
        raise NotApplicable(f"matched row {cq} has fewer than {people} people with a benchmark")
    sl = like["staple_per1000"]
    sv = {"people_with_initial_benchmark": people, "bench.target": sl["initial_fixed_benchmark"] * people / 1000.0,
          "bench.delivered": sl["delivered_matched_initial"] / like["people"] * people
          if like["people"] else 0.0}
    sv["bench.delivered"] = min(sv["bench.delivered"], la._agg_values(row)["bench.delivered"])
    c, q = cq.split(":")
    farm = q == la.PROF_NAME_BY_ID[la.PROF_FARMER]
    grp = la.GROUP_FARM if farm else la.GROUP_OTHER
    for a in (row, b["matched_initial_uids"], b["farm_vs_other_matched"][grp], b["global"], b["by_country"][c],
              b["by_profession"][q], b["farm_vs_other"][grp]):
        _reduce(a, sv, full=False)
    fs = b["farm_vs_other"]["FARMER"].get("staple_per1000", {})
    r["weekly"][int(w) - 1][7] = la._r(fs.get("delivered_over_initial_benchmark"))


def _basis_row(r: dict, w: str, v: dict, where: str, people: int) -> str:
    b = r["livelihood"][w]
    cpm = b["by_country_profession_matched"]
    fn = la.PROF_NAME_BY_ID[la.PROF_FARMER]
    c, q = v["country"], v["profession"]
    if where == "country_outside":
        cand = [k for k in cpm if k.split(":")[0] == c and (k.split(":")[1] == fn) != (q == fn)]
    else:
        cand = [k for k in cpm if k.split(":")[1] == q and k.split(":")[0] != c]
    cand = sorted((k for k in cand if cpm[k]["staple_per1000"]["people_with_initial_benchmark"] > people),
                  key=lambda k: (-cpm[k]["people"], k))
    if not cand:
        raise NotApplicable(f"no matched row '{where}' has {people} people with a benchmark")
    return cand[0]


def exact_case(delta: int, side: str, joint: bool = False, last_only: bool = False):
    """At every checkpoint: matched people without a benchmark in the traced row's own row c:q (as many as needed +
    `delta`), and as many in its country's other group and in its profession elsewhere (so the country, profession
    and world levels have room); then the traced row (and, if joint, a copy) without its benchmark in the row.
    side: 'both_zero' (c and q fully matched), 'country_zero_only' (q gets unmatched people elsewhere),
    'profession_zero_only' (c gets unmatched people in its other group), 'neither' (both get some).
    last_only: only the last checkpoint is changed (e.g. week 2600 of a long run, with no report for the week before)."""
    def g(r):
        w0 = first_cp(r)
        u = tracked_row(r, w0)
        if joint:
            _copy_trace(r, w0, u)
        weeks = sorted(r["livelihood"], key=int)
        if last_only:
            weeks = [w for w in weeks if (r["livelihood"][w]["tracked_uids"].get(u) or {}).get("people")][-1:]
            if not weeks or weeks[0] == w0:
                raise NotApplicable("the traced row has people at one checkpoint only")
        for w in weeks:
            v = r["livelihood"][w]["tracked_uids"].get(u)
            if not v or not v.get("people"):
                continue
            n = v["people"]
            need = n * (2 if joint else 1)
            cq = f"{v['country']}:{v['profession']}"
            for where in ("country_outside", "profession_outside"):
                drop_basis_slice(r, w, _basis_row(r, w, v, where, need), need, v)
            if side in ("country_zero_only", "neither"):  # unmatched people in the profession, outside the country
                slice_unmatched(r, w, _capacity_row(r, w, v, "profession_outside", n), n, like=v)
            if side in ("profession_zero_only", "neither"):  # unmatched people in the country, outside the profession
                slice_unmatched(r, w, _capacity_row(r, w, v, "country_outside", n), n, like=v)
            vv = r["livelihood"][w]["tracked_uids"][u]
            drop_basis_slice(r, w, cq, need + delta, vv)
            for k in ([u, "2758"] if joint else [u]):
                _drop_basis(r["livelihood"][w]["tracked_uids"][k]["staple_per1000"])
    return g


EXACT_SIDES = ("both_zero", "country_zero_only", "profession_zero_only")


# name: expected-to-pass transformation (genuine-shaped data the checks must not reject)
VALID = {
    "V9_coherent_partial_basis": ("R9 valid", "ON", _on(coherent_partial_basis)),
    "V10_moved_single": ("R10 valid", "ON", _on(_moved())),
    "V10_moved_single_with_capacity_elsewhere": ("R10 valid", "ON",
                                                 _on(_moved((("profession_outside", 1), ("country_outside", 1))))),
    "V10_moved_every_trace": ("R10 valid", "ON", _on(_moved(all_traces=True))),
    **{f"V11_boundary_{side}": ("R11 valid", "ON", _on(exact_case(0, side))) for side in EXACT_SIDES + ("neither",)},
}


# name: (origin, role broken, function)
CATALOG = {
    "R5W1_report_null": ("R5 Windows", "ON", _on(_report_null)),
    "R5W2_report_copied_from_other_week": ("R5 Windows", "ON", _on(_report_copied)),
    "R5W3_reports_null_weekly_removed": ("R5 Windows", "ON", _on(_reports_null_weekly_removed)),
    "R5W4_cash_NaN": ("R5 Windows", "ON", _on(_cash_nan)),
    "R5W5_OFF_relabelled_ON_null_reports": ("R5 Windows", "ON", _off_as_on(False)),
    "R5X1_OFF_relabelled_ON_with_ON_reports": ("R5 extra", "ON", _off_as_on(True)),
    "R5X2_copied_report_week_relabelled": ("R5 extra", "ON", _on(_report_copied_relabelled)),
    "R5X3_livelihood_null": ("R5 extra", "ON", _on(_livelihood_null)),
    "R5X4_weekly_row_duplicated": ("R5 extra", "ON", _on(_weekly_dup)),
    "R5X5_tracked_uids_removed": ("R5 extra", "ON", _on(_tracked_removed)),
    "R5X6_need_null_after_week_0": ("R5 extra", "ON", _on(_need_null)),
    "R5X7_weekly_value_infinite": ("R5 extra", "ON", _on(_weekly_inf)),
    "R6W1_ledger_absent_income_kept": ("R6 Windows", "ON", _on(_ledger_absent_income_kept)),
    "R6W2_non_checkpoint_weekly_rows_zeroed": ("R6 Windows", "ON", _on(_weekly_non_cp_zeroed)),
    "R6W3_livelihood_breakdowns_emptied": ("R6 Windows", "ON", _on(_breakdowns_emptied)),
    "R6W4_tracked_uid_profession_list": ("R6 Windows", "ON", _on(_tracked_profession_list)),
    "R6W5_report_and_ledger_jointly_misdated": ("R6 Windows", "ON", _on(_jointly_misdated)),
    "R6W6_worst_error_third_entry_NaN": ("R6 Windows", "ON", _on(_mb_third_entry_nan)),
    "R6W6b_worst_error_third_field_NaN": ("R6 Windows", "ON", _on(_mb_third_element_nan)),
    "R6W7_duplicate_top_level_key_ON": ("R6 Windows", "ON", _dup_top("ON")),
    "R6X1_duplicate_top_level_key_OFF": ("R6 extra", "OFF", _dup_top("OFF")),
    "R6X2_duplicate_key_inside_report": ("R6 extra", "ON", _dup_nested),
    "R6X3_OFF_seed_NaN": ("R6 extra", "OFF", _off(_off_seed_nan)),
    "R6X4_OFF_carries_weekly_rows": ("R6 extra", "OFF", _off(_off_weekly)),
    "R6X5_OFF_carries_reports": ("R6 extra", "OFF", _off(_off_reports)),
    "R6X6_weekly_people_changed": ("R6 extra", "ON", _on(_weekly_people_changed)),
    "R6X7_weekly_farmer_columns_nulled": ("R6 extra", "ON", _on(_weekly_farmer_nulled)),
    "R6X8_livelihood_wage_and_weekly_row_scaled": ("R6 extra", "ON", _on(_wage_scaled_with_weekly)),
    "R6X9_report_country_removed": ("R6 extra", "ON", _on(_report_country_removed)),
    "R6X10_need_zero_instead_of_null_at_week_0": ("R6 extra", "ON", _on(_need_zero_at_w0)),
    "R6X11_ledger_absent_and_money_zeroed": ("R6 extra", "ON", _on(_ledger_absent_money_zeroed)),
    "R7W1_same_profession_farmer_rows_swapped": ("R7 Windows", "ON", _on(_farmer_rows_swapped)),
    "R7W2_tracked_uid_country_changed": ("R7 Windows", "ON", _on(_uid_country_changed)),
    "R7W3_tracked_uid_region_unknown": ("R7 Windows", "ON", _on(_uid_region_unknown)),
    "R7W4_tracked_uid_wage_above_whole": ("R7 Windows", "ON", _on(_uid_wage_above_whole)),
    "R7W5_initial_uid_count_1": ("R7 Windows", "ON", _on(_initial_uids_one)),
    "R7W6_farmer_and_academic_rows_cross_swapped": ("R7 Windows", "ON", _on(_farmer_academic_cross_swapped)),
    "R7X1_livelihood_whole_countries_swapped": ("R7 extra", "ON", _on(_livelihood_countries_swapped)),
    "R7X2_report_whole_countries_swapped": ("R7 extra", "ON", _on(_report_countries_swapped)),
    "R7X3_same_country_professions_swapped": ("R7 extra", "ON", _on(_same_country_professions_swapped)),
    "R8W1_uid_wage_above_its_matched_country_profession_row": ("R8 Windows", "ON", _on(_uid_wage_between_joint_and_groups)),
    "R8W2_two_uids_900k_each_above_joint_row": ("R8 Windows", "ON", _on(_two_uids_each(900_000.0))),
    "R8W3_two_uids_1400k_each_above_world_farmer": ("R8 Windows", "ON", _on(_two_uids_each(1_400_000.0))),
    "R8W4_uid_benchmark_people_count_1": ("R8 Windows", "ON", _on(_uid_benchmark_count_one)),
    "R8W5_matched_quantities_and_ratios_doubled": ("R8 Windows", "ON", _on(_matched_quantities_doubled)),
    "R8W6_uid_fixed_benchmark_moved_at_one_checkpoint": ("R8 Windows", "ON", _on(_uid_benchmark_moved_at_one_checkpoint)),
    "R8W7_uid_need_and_spent_minus_1": ("R8 Windows", "ON", _on(_uid_need_and_spent_negative)),
    "R8X1_two_unproven_uids_1400k_each_above_world_farmer": ("R8 extra", "ON",
                                                              _on(_two_uids_unproven_each(1_400_000.0))),
    "R8X2_uid_matched_delivery_and_ratio_doubled": ("R8 extra", "ON", _on(_uid_matched_doubled)),
    "R8X3_uid_target_above_game_range": ("R8 extra", "ON", _on(_uid_target_above_game_range)),
    "R9W1_uid_basis_removed": ("R9 Windows", "ON", _on(_uid_basis_removed())),
    "R9W2_uid_basis_removed_wage_2m": ("R9 Windows", "ON", _on(_uid_basis_removed(2_000_000.0))),
    "R9W3_two_uids_basis_removed_900k_each": ("R9 Windows", "ON", _on(_uid_basis_removed(900_000.0, second=True))),
    "R9W4_live_row_missing_its_six_figures": ("R9 Windows", "ON", _on(_live_row_as_zero_row)),
    "R9X1_partial_basis_world_wage_2m": ("R9 extra", "ON", _on(lambda r: coherent_partial_basis(r, 2_000_000.0))),
    "R9X2_live_row_emptied": ("R9 extra", "ON", _on(_live_row_emptied)),
    "R9X3_zero_row_one_cohort": ("R9 extra", "ON", _on(_zero_row_one_cohort)),
    "R9X4_zero_row_with_holdings": ("R9 extra", "ON", _on(_zero_row_with_holdings)),
    "R9X5_zero_row_other_country": ("R9 extra", "ON", _on(_zero_row_other_country)),
    "R9X6_zero_rows_beyond_empty_count": ("R9 extra", "ON", _on(_zero_rows_beyond_count)),
    **{f"R10G_{k}": ("R10 grid", "ON", _on(joint_case(*v))) for k, v in JOINT_GRID.items()},
    **{f"R11E_short_{side}_{'joint' if j else 'single'}": ("R11 exact", "ON", _on(exact_case(-1, side, j)))
       for side in EXACT_SIDES for j in (False, True)},
    "R11E_short_both_zero_single_last_checkpoint": ("R11 exact", "ON", _on(exact_case(-1, "both_zero", last_only=True))),
}


def _text(x) -> str:
    return x if isinstance(x, str) else json.dumps(x, sort_keys=True)  # NaN / Infinity are written as such


def parity_of(off, on, work: Path) -> tuple[int, list[str]]:
    """The --parity command line on two files (objects, or text for cases that break the JSON itself)."""
    a, b, r = work / "off.json", work / "on.json", work / "parity.json"
    a.write_text(_text(off), encoding="utf-8")
    b.write_text(_text(on), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        rc = la.main(["--parity", str(a), str(b), "--out", str(r)])
    return rc, json.loads(r.read_text(encoding="utf-8"))["problems"]


def run_cases(pairs: dict, names: list[str] | None = None) -> list[dict]:
    out = []
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        for pn, (off, on) in pairs.items():
            rc, probs = parity_of(off, on, work)
            out.append({"pair": pn, "case": "unchanged", "origin": "", "role": "", "expect": "pass",
                        "ok": rc == 0, "result": "pass" if rc == 0 else "rejected", "first_problem": probs[:1]})
            for name in names or list(CATALOG):
                origin, role, f = CATALOG[name]
                try:
                    a, b = f(copy.deepcopy(off), copy.deepcopy(on))
                except NotApplicable as e:  # stated, never counted as a rejection
                    out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "n/a",
                                "ok": True, "result": "n/a", "first_problem": [str(e)]})
                    continue
                except LookupError as e:
                    out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "rejected",
                                "ok": False, "result": "not applicable", "first_problem": [str(e)]})
                    continue
                rc, probs = parity_of(a, b, work)
                out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "rejected",
                            "ok": rc != 0 and bool(probs), "result": "pass" if rc == 0 else "rejected",
                            "first_problem": probs[:1]})
            if names is None:
                for name, (origin, role, f) in VALID.items():
                    try:
                        a, b = f(copy.deepcopy(off), copy.deepcopy(on))
                    except NotApplicable as e:
                        out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "n/a",
                                    "ok": True, "result": "n/a", "first_problem": [str(e)]})
                        continue
                    rc, probs = parity_of(a, b, work)
                    out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "pass",
                                "ok": rc == 0, "result": "pass" if rc == 0 else "rejected", "first_problem": probs[:1]})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pair", nargs=3, action="append", required=True, metavar=("NAME", "OFF_JSON", "ON_JSON"))
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    pairs = {n: tuple(json.loads(Path(p).read_text(encoding="utf-8")) for p in (off, on)) for n, off, on in a.pair}
    res = run_cases(pairs)
    for r in res:
        fp = r["first_problem"][0][:110] if r["first_problem"] else ""
        print(f"{r['pair']:<12} {r['case']:<44} {r['role']:<3} {r['result']:<9} {'ok' if r['ok'] else 'WRONG'}  {fp}")
    bad = [r for r in res if not r["ok"]]
    na = sum(1 for r in res if r["result"] == "n/a")
    print(f"cases {len(res)}  ok {len(res) - len(bad)}  wrong {len(bad)}  n/a {na}")
    if a.out:
        Path(a.out).write_text(json.dumps({"results": res, "wrong": len(bad)}, indent=1), encoding="utf-8")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
