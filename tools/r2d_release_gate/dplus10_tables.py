"""R2D-DPLUS-10 result tables, from the test outputs of this package and of the DPLUS-09 package.

Usage: python -I dplus10_tables.py --pkg PKG10 --dplus09 PKG09_FOLDER_OR_ZIP_ROOT --out PKG10
Writes:
  REGRESSION_PER_ID.csv   every id of every result CSV that DPLUS-09 also has (same relative path under tests/):
                          DPLUS-09 result, DPLUS-10 result, same / changed / only one side
  REGRESSION_SUMMARY.csv  per suite file: ids compared, same, changed, only in one run
  FIX10_RESULTS.csv       the FIX10 suite per platform, gate 3.4 and (Phase A) the unmodified DPLUS-09 gate 3.3
  D10_FINDINGS_REGRESSION.csv  each R2D-AUDIT-10 finding: the FIX10 ids that reproduce it, Phase A (3.3) and 3.4
A result column is "result", else "this_run_result", else "this_run". Repeated ids in one file are numbered (#2, #3).
Nothing is judged here beyond equality: a changed row is listed with both values for review.
"""
import argparse
import csv
import io
import os

FIX10_RUNS = [  # (platform, gate, path under tests/)
    ("windows", "3.4", "windows/fix10_suite/tests/FIX10_TESTS.csv"),
    ("linux_root", "3.4", "linux/pass1/fix10/tests/FIX10_TESTS.csv"),
    ("linux_uid1000", "3.4", "linux/pass1b_uid1000/fix10/tests/FIX10_TESTS.csv"),
    ("windows", "3.3 (Phase A)", "phaseA_dplus09/windows/fix10_suite/tests/FIX10_TESTS.csv"),
    ("linux_root", "3.3 (Phase A)", "phaseA_dplus09/linux_root/fix10/tests/FIX10_TESTS.csv"),
    ("linux_uid1000", "3.3 (Phase A)", "phaseA_dplus09/linux_uid1000/fix10/tests/FIX10_TESTS.csv"),
    ("windows_symlink_privileged", "3.4", "windows_symlink/fix10_N7s_gate34/tests/FIX10_TESTS.csv"),
    ("windows_symlink_privileged", "3.3 (Phase A)", "windows_symlink/fix10_N7s_gate33_phaseA/tests/FIX10_TESTS.csv"),
]
FINDINGS = [
    ("D10-F01", "a stopped label's alias staging moved (cases 1, 2, 4, 5, 8)", ["N1", "N2", "N4", "N5", "N8", "N8b"]),
    ("D10-F02", "false CURRENT/journal removal, exit 10 (cases 3, 5b, 6)", ["N3", "N5b", "N6"]),
    ("D10-F03", "no change recorded without ROOT/releases", ["F03-missing", "F03-registered", "ACL-diag"]),
    ("D09-O02", "collision set held as a whole; build refuses a held label", ["N7", "N7j", "N7s", "B-release",
                                                                               "B-staging", "B-diagnostics",
                                                                               "B-diagnostic-mode", "CS-distinct"]),
    ("D09-O01", "diagnostic report write failure", ["O01"]),
    ("controls", "no hold where nothing collides; output as before", ["F03-empty", "B-control", "H-control",
                                                                      "NL-control"]),
]


def read_csv(path):
    with open(path, "rb") as f:
        text = f.read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def result_of(row):
    for k in ("result", "this_run_result", "this_run"):
        if k in row:
            return row[k]
    return None


def keyed(rows):
    out, seen = {}, {}
    for r in rows:
        i = r.get("id") or r.get("﻿id")
        if i is None:
            return None
        seen[i] = seen.get(i, 0) + 1
        out[i if seen[i] == 1 else f"{i}#{seen[i]}"] = r
    return out


def csvs(base):
    for dp, dn, fn in os.walk(base):
        dn.sort()
        for n in sorted(fn):
            if n.endswith(".csv"):
                yield os.path.relpath(os.path.join(dp, n), base).replace(os.sep, "/")


def write(path, cols, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cols)
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--dplus09", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    t10, t09 = os.path.join(a.pkg, "tests"), os.path.join(a.dplus09, "tests")
    per, summ = [], []
    for rel in csvs(t09):
        if rel.startswith(("fix09_first_final_run/", "phaseA_dplus08/")) or rel.endswith("COMPARISON_WITH_CODEX.csv"):
            continue
        p10 = os.path.join(t10, rel)
        k09 = keyed(read_csv(os.path.join(t09, rel)))
        if k09 is None or not k09 or result_of(next(iter(k09.values()))) is None:
            continue
        if not os.path.exists(p10):
            summ.append([rel, len(k09), 0, 0, 0, "MISSING in DPLUS-10"])
            continue
        k10 = keyed(read_csv(p10)) or {}
        same = changed = only = 0
        for i in sorted(set(k09) | set(k10)):
            r9 = result_of(k09[i]) if i in k09 else ""
            r10 = result_of(k10[i]) if i in k10 else ""
            if i not in k09 or i not in k10:
                st, only = "ONLY_" + ("DPLUS10" if i in k10 else "DPLUS09"), only + 1
            elif r9 == r10:
                st, same = "SAME", same + 1
            else:
                st, changed = "CHANGED", changed + 1
            per.append([rel, i, r9, r10, st])
        summ.append([rel, len(set(k09) | set(k10)), same, changed, only, ""])
    write(os.path.join(a.out, "REGRESSION_PER_ID.csv"), ["file", "id", "dplus09_result", "dplus10_result", "status"],
          per)
    write(os.path.join(a.out, "REGRESSION_SUMMARY.csv"), ["file", "ids", "same", "changed", "only_one_side", "note"],
          summ)
    fx, by = [], {}
    for plat, gate, rel in FIX10_RUNS:
        p = os.path.join(t10, rel)
        if not os.path.exists(p):
            continue
        for r in read_csv(p):
            fx.append([plat, gate, r["id"], r["group"], r["exit"], r["state_ok"], r["report_ok"], r["result"],
                       r["expected"], r["observed"][:600]])
            by[(plat, gate, r["id"])] = r["result"] + (f" (exit {r['exit']})" if r["exit"] != "" else "")
    write(os.path.join(a.out, "FIX10_RESULTS.csv"), ["platform", "gate", "id", "group", "exit", "state_ok",
                                                      "report_ok", "result", "expected", "observed"], fx)
    plats = sorted(set((p, g) for p, g, _ in by), key=lambda x: (x[0], x[1]))
    fr = []
    for fid, what, ids in FINDINGS:
        for i in ids:
            fr.append([fid, what, i] + [by.get((p, g, i), "") for p, g in plats])
    write(os.path.join(a.out, "D10_FINDINGS_REGRESSION.csv"),
          ["finding", "what", "test"] + [f"{p} gate {g}" for p, g in plats], fr)
    tot = {}
    for r in summ:
        tot["same"] = tot.get("same", 0) + r[2]
        tot["changed"] = tot.get("changed", 0) + r[3]
        tot["only"] = tot.get("only", 0) + r[4]
    print(f"RESULT regression files {len(summ)}; ids same {tot.get('same', 0)} changed {tot.get('changed', 0)} only "
          f"one side {tot.get('only', 0)}; missing files {sum(1 for r in summ if r[5])}; FIX10 rows {len(fx)}")


if __name__ == "__main__":
    main()
