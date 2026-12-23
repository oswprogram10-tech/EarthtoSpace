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
    u = next((u for u in sorted(tu, key=int) if tu[u] is not None), None)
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
                except LookupError as e:
                    out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "rejected",
                                "ok": False, "result": "not applicable", "first_problem": [str(e)]})
                    continue
                rc, probs = parity_of(a, b, work)
                out.append({"pair": pn, "case": name, "origin": origin, "role": role, "expect": "rejected",
                            "ok": rc != 0 and bool(probs), "result": "pass" if rc == 0 else "rejected",
                            "first_problem": probs[:1]})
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
    print(f"cases {len(res)}  ok {len(res) - len(bad)}  wrong {len(bad)}")
    if a.out:
        Path(a.out).write_text(json.dumps({"results": res, "wrong": len(bad)}, indent=1), encoding="utf-8")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
