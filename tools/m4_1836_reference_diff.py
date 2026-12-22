"""ETS-M4-ECONOMY-1836-INTEGRATION-R2: every value in which the 1836 comparison changed with integration R2.

The proposal was adopted as the recorded comparison (``review/m46_1836_*``) with the user's approval of 2026-12-23. The
values recorded before that (main up to 854da49) are kept as ``<name>_before.json``; the tests and tolerances did not
change. This tool reruns both comparisons with their own tools.

    python tools/m4_1836_reference_diff.py --write        # rerun, write the values and the table of changes since before
    python tools/m4_1836_reference_diff.py --platform P    # rerun here, write the differences from the record to P

The second form is for another machine or operating system. ``kind`` says what a row is: ``hash`` (a digest of the whole
state, changed by the last bit of any number), ``within`` (a number inside the tests' tolerance, relative 1e-9 or
absolute 1e-6), ``beyond`` (a number outside it), ``other`` (text, whole number, yes/no, missing key).
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import m46_1836_closeout_ab as closeout  # noqa: E402
from tools import m46_1836_pop_candidate_ab as pop  # noqa: E402

OUT = ROOT / "review" / "m4_economy_1836_integration_r2"
SETS = {"pop_candidate": pop, "closeout": closeout}
HASH_KEY = re.compile(r"hash", re.I)


def leaves(x, path: str = ""):
    if isinstance(x, dict):
        for k in x:
            yield from leaves(x[k], f"{path}/{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from leaves(v, f"{path}[{i}]")
    else:
        yield path, x


def kind(path: str, a, b) -> str:
    number = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
    if number and (isinstance(a, float) or isinstance(b, float)):
        return "within" if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6) else "beyond"
    return "hash" if isinstance(a, str) and isinstance(b, str) and HASH_KEY.search(path) else "other"


def rows(old: dict, new: dict) -> list[tuple]:
    a, b = dict(leaves(old)), dict(leaves(new))
    out = []
    for p in sorted(a.keys() | b.keys()):
        va, vb = a.get(p, "(없음)"), b.get(p, "(없음)")
        if va == vb and type(va) is type(vb):
            continue
        k = kind(p, va, vb)
        num = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (va, vb))
        out.append((p, k, repr(va) if isinstance(va, float) else va, repr(vb) if isinstance(vb, float) else vb,
                    f"{vb - va:.6g}" if num else "", f"{(vb - va) / abs(va):.6g}" if num and va else ""))
    return out


def write_csv(path: Path, table: list[tuple]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(("path", "kind", "recorded", "new", "difference", "relative"))
        w.writerows(table)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true")
    g.add_argument("--platform", metavar="FOLDER", type=Path)
    args = ap.parse_args(argv)
    folder = OUT if args.write else args.platform
    folder.mkdir(parents=True, exist_ok=True)
    for name, mod in SETS.items():
        text = mod.dumps(json.loads(mod.dumps(mod.build(ROOT))))  # text keys: the order the recorded files have
        (folder / f"{name}_proposal.json" if args.write else folder / f"{name}_here.json").write_bytes(text.encode("utf-8"))
        old = OUT / f"{name}_before.json" if args.write else ROOT / mod.OUT_JSON
        diff = rows(json.loads(old.read_text(encoding="utf-8")), json.loads(text))
        write_csv(folder / (f"{name}_raw_diff.csv" if args.write else f"{name}_platform_diff.csv"), diff)
        modes = collections.Counter(("ai_on" if "ai_on" in r[0] else "ai_off" if "ai_off" in r[0] else "-", r[1]) for r in diff)
        print(name, len(diff), {" ".join(k): v for k, v in sorted(modes.items())})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
