r"""ETS-20-E01: checks the source evidence of the 241 backlog rows (docs/e01/backlog_241.csv).

    .venv\Scripts\python tools/backlog_map.py

Each row's evidence is ``path::text`` (the file holds that text) or ``!expression`` (no line of game/ or endgame/ matches it,
capitals ignored). A row whose evidence no longer holds has moved on: look at the code and correct the row.
"""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "docs" / "e01" / "backlog_241.csv"
STATES = ("기존", "부분", "이관", "후보")


def problems(rows: list[dict], root: Path = ROOT) -> list[str]:
    code = [(p.relative_to(root).as_posix(), p.read_text(encoding="utf-8")) for d in ("game", "endgame") for p in sorted((root / d).rglob("*.py"))]
    out = []
    ids = [r["ID"] for r in rows]
    if len(ids) != 241 or len(set(ids)) != 241:
        out.append(f"{len(ids)} rows, {len(set(ids))} ids: 241 of each expected")
    for r in rows:
        if r["상태"] not in STATES:
            out.append(f"{r['ID']}: unknown state {r['상태']!r}")
        proofs = [e for e in r["소스 근거"].split(" ; ") if e]
        if not proofs:
            out.append(f"{r['ID']}: no evidence")
        for e in proofs:
            if e.startswith("!"):
                hits = [name for name, text in code if re.search(e[1:], text, re.IGNORECASE)]
                if hits:
                    out.append(f"{r['ID']}: {e} is found in {hits[:3]}")
                continue
            path, _, text = e.partition("::")
            if not (root / path).is_file():
                out.append(f"{r['ID']}: no file {path}")
            elif text not in (root / path).read_text(encoding="utf-8"):
                out.append(f"{r['ID']}: {path} does not hold {text!r}")
    return out


def main() -> int:
    with TABLE.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    found = problems(rows)
    print("\n".join(found))
    print(f"{len(rows)} rows, {dict(Counter(r['상태'] for r in rows))}, {len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
