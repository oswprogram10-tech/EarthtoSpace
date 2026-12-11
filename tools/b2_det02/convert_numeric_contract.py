"""Explicit numeric-contract conversion of one save file (B2-DET-02/03/04). Never run automatically.

    python tools/b2_det02/convert_numeric_contract.py SOURCE.sav TARGET.sav [--to DETERMINISTIC_B_COS]
    python tools/b2_det02/convert_numeric_contract.py --list-temps DIR

The source file is never changed; nothing at TARGET is ever replaced, and only the file this run created and
validated can appear at TARGET (handle-based publication, see game/core/numeric_contract_migration.py). Prints one
JSON object ("ok", "status", "published", ...). Exit codes (B2-DET-04 POST_PUBLICATION_STATUS_CONTRACT):
  0  published: TARGET is the converted, validated save
  4  published with warnings: TARGET is the converted, validated save, but a check after publication had a
     problem (listed in "post_publication_problems"); do not retry, TARGET already exists
  1  not published (refused or failed with a reason: bad input, existing TARGET, I/O error, unsupported file
     system, ...); this run left nothing at TARGET
  5  publication state unknown: check TARGET yourself (the reason says why); nothing was deleted
  2  bad command line (argparse)
--list-temps only LISTS files named like conversion temporary files (B2-U17: there is no automatic deletion).
--remove-stale-temps is kept only to explain that: it deletes nothing, lists the files and exits with 1.
Exit code changes from DET-03: 4 used to mean "converted, temporary file not removed" (no longer possible: the
temporary file is removed by its handle or never had a name); 5 is new.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from game.core.numeric_contract_migration import (  # noqa: E402
    STATUS_PUBLISHED,
    ConversionError,
    PublicationUncertainError,
    convert_save_numeric_contract,
    stale_conversion_temps,
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", nargs="?")
    ap.add_argument("target", nargs="?")
    ap.add_argument("--to", default="DETERMINISTIC_B_COS", choices=["DETERMINISTIC_B_COS"])
    ap.add_argument("--list-temps", metavar="DIR")
    ap.add_argument("--remove-stale-temps", metavar="DIR", help="deletes nothing any more (B2-U17); lists and exits 1")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.list_temps or a.remove_stale_temps:
        try:
            rows = stale_conversion_temps(a.list_temps or a.remove_stale_temps)
        except OSError as exc:
            print(json.dumps({"ok": False, "reason": f"폴더를 읽을 수 없습니다 ({exc})"}, ensure_ascii=False))
            return 1
        if a.remove_stale_temps:
            print(json.dumps({"ok": False, "temps": rows,
                              "reason": "임시 파일 자동 삭제 기능은 안전을 위해 없앴습니다(B2-U17). 아래 목록을 확인한 뒤 "
                                        "필요하면 직접 지우세요. 이 파일들은 게임 저장(*.sgs)이 아닙니다."},
                             ensure_ascii=False, indent=1))
            return 1
        print(json.dumps({"ok": True, "temps": rows}, ensure_ascii=False, indent=1))
        return 0
    if not (a.source and a.target):
        ap.error("SOURCE and TARGET are required")
    try:
        rec = convert_save_numeric_contract(a.source, a.target, a.to)
    except PublicationUncertainError as exc:
        print(json.dumps({"ok": False, "published": None, "status": "unknown", "reason": str(exc)}, ensure_ascii=False))
        return 5
    except ConversionError as exc:
        print(json.dumps({"ok": False, "published": False, "status": "not_published", "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **rec}, ensure_ascii=False, indent=1))
    return 0 if rec["status"] == STATUS_PUBLISHED else 4


if __name__ == "__main__":
    raise SystemExit(main())
