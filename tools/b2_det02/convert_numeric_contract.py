"""Explicit numeric-contract conversion of one save file (B2-DET-02). Never run automatically.

    python tools/b2_det02/convert_numeric_contract.py SOURCE.sav TARGET.sav [--to DETERMINISTIC_B_COS]

The source file is never changed; TARGET must not exist. Prints the conversion record as JSON; exit code 1 and a
Korean reason on refusal (TARGET is then not created).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from game.core.numeric_contract_migration import ConversionError, convert_save_numeric_contract  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("target")
    ap.add_argument("--to", default="DETERMINISTIC_B_COS", choices=["DETERMINISTIC_B_COS"])
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        rec = convert_save_numeric_contract(a.source, a.target, a.to)
    except ConversionError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **rec}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
