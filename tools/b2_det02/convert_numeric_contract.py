"""Explicit numeric-contract conversion of one save file (B2-DET-02 / B2-DET-03). Never run automatically.

    python tools/b2_det02/convert_numeric_contract.py SOURCE.sav TARGET.sav [--to DETERMINISTIC_B_COS]
    python tools/b2_det02/convert_numeric_contract.py --list-temps DIR
    python tools/b2_det02/convert_numeric_contract.py --remove-stale-temps DIR [--min-age SECONDS]

The source file is never changed; nothing at TARGET is ever replaced (atomic no-clobber publication, see
game/core/numeric_contract_migration.py). Prints one JSON object. Exit codes:
  0  converted (TARGET written and verified)
  1  refused or failed with a reason (ConversionError: bad input, existing TARGET, I/O error, ...); TARGET was not
     created by this run and the run's temporary file was removed (or the reason names it)
  4  converted, but this run's temporary file could not be removed (named in the output)
  2  bad command line (argparse)
--list-temps shows temporary files left by killed conversions; --remove-stale-temps deletes only those whose
process no longer runs and that are older than --min-age (default 600 s).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from game.core.numeric_contract_migration import (  # noqa: E402
    ConversionError,
    convert_save_numeric_contract,
    remove_stale_conversion_temps,
    stale_conversion_temps,
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", nargs="?")
    ap.add_argument("target", nargs="?")
    ap.add_argument("--to", default="DETERMINISTIC_B_COS", choices=["DETERMINISTIC_B_COS"])
    ap.add_argument("--list-temps", metavar="DIR")
    ap.add_argument("--remove-stale-temps", metavar="DIR")
    ap.add_argument("--min-age", type=float, default=600.0)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.list_temps or a.remove_stale_temps:
        try:
            rows = (stale_conversion_temps(a.list_temps) if a.list_temps
                    else remove_stale_conversion_temps(a.remove_stale_temps, min_age_s=a.min_age))
        except OSError as exc:
            print(json.dumps({"ok": False, "reason": f"폴더를 읽을 수 없습니다 ({exc})"}, ensure_ascii=False))
            return 1
        print(json.dumps({"ok": True, "temps": rows}, ensure_ascii=False, indent=1))
        return 0
    if not (a.source and a.target):
        ap.error("SOURCE and TARGET are required")
    try:
        rec = convert_save_numeric_contract(a.source, a.target, a.to)
    except ConversionError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **rec}, ensure_ascii=False, indent=1))
    return 4 if rec.get("temp_cleanup_problem") else 0


if __name__ == "__main__":
    raise SystemExit(main())
