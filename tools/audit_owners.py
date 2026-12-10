"""M42-012: list what every building owner of each scenario points at.

Loads each scenario (the loader resolves {"pop_id": id} owners and refuses ones that point at nothing),
then counts owners by relation to the building: own country, foreign country, pop of the same region,
pop of the same country elsewhere, pop of a foreign country, corporation. Foreign owners are listed one
by one so a deliberate foreign owner can be told from a broken reference.

    .venv\\Scripts\\python tools/audit_owners.py                      # the four scenarios in data/
    .venv\\Scripts\\python tools/audit_owners.py data/scenario_1957.json --json out.json

Exit 1 if a scenario cannot be loaded or has an owner that points at nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT = ["data/m1_scenario.json", "data/scenario_1957.json", "data/scenario_2035.json", "data/scenario_1836.json"]
NOT_LOCAL = ("foreign_country", "pop_same_country_other_region", "pop_foreign_country", "invalid")


def audit(path: str) -> dict:
    import game.core  # noqa: F401
    from game.core.engine import SimulationCore
    from game.core.owners import classify_owners

    try:
        st = SimulationCore.load_scenario(str(path), seed=1).state
    except Exception as exc:  # noqa: BLE001 - reported, exit 1
        return {"scenario": str(path), "error": f"{type(exc).__name__}: {exc}"}
    rows = classify_owners(st)
    return {"scenario": str(path), "buildings": len(rows),
            "by_type": dict(Counter(r["owner_type"] for r in rows)),
            "by_relation": dict(Counter(r["relation"] for r in rows)),
            "not_local": [r for r in rows if r["relation"] in NOT_LOCAL]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", default=DEFAULT)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    results = [audit(str(ROOT / f) if not Path(f).is_absolute() else f) for f in args.files]
    bad = 0
    for res in results:
        if "error" in res:
            bad += 1
            print(f"{res['scenario']}: LOAD REFUSED - {res['error']}")
            continue
        print(f"{Path(res['scenario']).name}: {res['buildings']} buildings, owners {res['by_type']}, {res['by_relation']}")
        for r in res["not_local"]:
            print(f"    {r['relation']:30s} {r['region']} {r['building']} -> {r['owner_type']} {r.get('owner', r['owner_index'])}")
        bad += sum(1 for r in res["not_local"] if r["relation"] == "invalid")
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
