"""M42-012: rewrite legacy POP building owners {"index": n} as stable {"pop_id": id}.

The 1957, 2035 and M1 files come from one template in which a POP owner number is
``region id * 10 + position of the pop in that region's list`` (farm -> 1st pop FARMER, mine -> 2nd
LABORER, steel mill -> 3rd MINER). The loader read the number as a row of the global pop list sorted
by id, so in 1957/2035 (pop ids start at 1, not 0) it pointed at another country's pop, the wrong
profession, or past the end of the list (1957: 6 owners).

Each owner is converted only when it fits that rule exactly: number // 10 is the building's own region
id and number % 10 is a position in that region's pop list. Anything else is refused, never guessed
(a deliberately foreign owner must be written as {"pop_id": ...} of that pop). Only the owner lines
change; the rest of the file is kept byte for byte.

    .venv\\Scripts\\python tools/migrate_pop_owner_refs.py data/scenario_1957.json data/scenario_2035.json data/m1_scenario.json
    ... --check   # exit 1 if a file still has legacy POP owners
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TEMPLATE_STRIDE = 10  # owner number = region id * 10 + position (the M1 template's pop numbering)


class MigrationError(Exception):
    pass


def plan(raw: dict) -> list[dict]:
    """Every legacy POP owner of the scenario, in file order, with its stable pop_id."""
    out = []
    for r in raw.get("regions", []):
        pops = r.get("pops", [])
        for b in r.get("buildings", []):
            o = b.get("owner")
            if not (isinstance(o, dict) and str(o.get("type", "")).upper() == "POP" and "index" in o):
                continue
            n = int(o["index"])
            rid, pos = divmod(n, TEMPLATE_STRIDE)
            if rid != int(r["id"]) or pos >= len(pops):
                raise MigrationError(f"{r['code']} {b.get('key')}: owner number {n} is not region {r['id']} * "
                                     f"{TEMPLATE_STRIDE} + a position < {len(pops)}; write its pop_id by hand")
            p = pops[pos]
            out.append({"region": r["code"], "building": b.get("key"), "index": n, "pop_id": int(p["id"]),
                        "profession": p.get("profession")})
    return out


def migrate_text(text: str, rows: list[dict]) -> str:
    """Replace the legacy owner lines in file order ('"index": n' occurs only inside POP owners)."""
    hits = list(re.finditer(r'"index":\s*(\d+)', text))
    if len(hits) != len(rows):
        raise MigrationError(f'found {len(hits)} "index" keys but {len(rows)} legacy POP owners')
    parts, last = [], 0
    for m, row in zip(hits, rows):
        if int(m.group(1)) != row["index"]:
            raise MigrationError(f"file order differs at {row['region']} {row['building']}")
        parts.append(text[last:m.start()])
        parts.append(f'"pop_id": {row["pop_id"]}')
        last = m.end()
    parts.append(text[last:])
    return "".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--check", action="store_true", help="only report; exit 1 if legacy owners remain")
    args = ap.parse_args()
    left = 0
    for path in args.files:
        text = path.read_text(encoding="utf-8")
        rows = plan(json.loads(text))
        for row in rows:
            print(f"{path.name}: {row['region']} {row['building']} index {row['index']} -> pop_id {row['pop_id']} "
                  f"({row['profession']})")
        left += len(rows)
        if rows and not args.check:
            new = migrate_text(text, rows)
            if plan(json.loads(new)):
                raise MigrationError(f"{path}: legacy owners left after migration")
            path.write_text(new, encoding="utf-8")
            print(f"{path}: {len(rows)} owners rewritten")
    if args.check:
        print("legacy POP owners:", left)
        return 1 if left else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
