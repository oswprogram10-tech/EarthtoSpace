"""B2-DET-03 test driver: one conversion in its own process, stopped at a controllable point.

    python -I tools/b2_det03/conv_child.py ROOT TAG SRC DST CTRL_DIR [--stop before|after] [--fail ERRNO]

--stop before: just before the publication call, create CTRL_DIR/ready-TAG and wait until CTRL_DIR/go exists
               (the parent can then create something at DST, start a second converter, or kill this process).
--stop after:  right after the publication call returned, create CTRL_DIR/published-TAG and wait for CTRL_DIR/go.
--fail ERRNO:  the publication call raises OSError(ERRNO) instead (failure after the temporary file is complete).
Only the test wraps the module's publication function; the product code is unchanged.
Prints one JSON line: {"ok": ..., "reason"/"target_sha256": ...}; exit 0 on success, 1 on ConversionError.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root"); ap.add_argument("tag"); ap.add_argument("src"); ap.add_argument("dst"); ap.add_argument("ctrl")
    ap.add_argument("--stop", choices=["before", "after"])
    ap.add_argument("--fail", type=int)
    a = ap.parse_args()
    sys.path.insert(0, a.root)
    from game.core import numeric_contract_migration as m

    ctrl = Path(a.ctrl)
    real = m._publish_no_clobber

    def wait_go():
        end = time.monotonic() + 120
        while not (ctrl / "go").exists():
            if time.monotonic() > end:
                raise TimeoutError("go")
            time.sleep(0.01)

    def publish(tmp, dst):
        if a.fail is not None:
            raise OSError(a.fail, os.strerror(a.fail))
        if a.stop == "before":
            (ctrl / f"ready-{a.tag}").write_text(json.dumps({"pid": os.getpid(), "tmp": str(tmp)}))
            wait_go()
        real(tmp, dst)
        if a.stop == "after":
            (ctrl / f"published-{a.tag}").write_text(json.dumps({"pid": os.getpid(), "tmp": str(tmp)}))
            wait_go()

    m._publish_no_clobber = publish
    try:
        rec = m.convert_save_numeric_contract(a.src, a.dst, "DETERMINISTIC_B_COS", utc="2026-12-11T00:00:00+00:00")
    except m.ConversionError as exc:
        print(json.dumps({"ok": False, "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "target_sha256": rec["target_sha256"]}))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
