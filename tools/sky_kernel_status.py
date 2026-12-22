"""State of the four dated-sky files, in the words of the game page's "날짜 정보" panel. Reads only, no network.

    python tools/sky_kernel_status.py [--kernels <folder>] [--start-year 2035] [--week 0] [--json <out>]

Default folder: EARTHTOSPACE_SKY_KERNEL_DIR. Exit code 0: that week shows the real-date sky; 1: the schematic.
Neither the text nor the JSON contains the folder's path.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.engine1.adapters import dated_sky as D  # noqa: E402
from game.engine1.session import ExploreSession  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kernels")
    ap.add_argument("--start-year", type=int, default=2035)
    ap.add_argument("--week", type=int, default=0)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    source = D.load_source(args.kernels)  # satellites: EARTHTOSPACE_SKY_SATELLITES / _SATELLITE_DIR, default off
    try:
        ses = ExploreSession(week=args.week, source=source, start_year=args.start_year)
        text = ses.sky_report()
        print(text)
        if args.json:
            doc = {"state": ses.sky_state, "data": dataclasses.asdict(source.status), "start_year": args.start_year,
                   "week": args.week, "dated_bodies": list(D.BODIES), "undated_bodies_ko": ses.unsupported(),
                   "satellites": source.satellites.state, "drawn_moons_ko": ses.drawn_moons()}
            args.json.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        return 0 if ses.dated else 1
    finally:
        D.release_source(source)


if __name__ == "__main__":
    raise SystemExit(main())
