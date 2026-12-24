"""DEVELOPER TOOL ONLY (needs network). Fetch the small JPL Horizons vector fixture for Pluto and Charon at the four
check instants of the Pluto-system slice (M5-D 1.0 dated bodies P1).

Numbers only (geometric, ICRF, km, km/s, TDB), straight from the Horizons API (an independent route: Horizons reads
its own merged Pluto-system ephemeris, not the game's files): Pluto (999) and Charon (901) against the Pluto system
barycentre (9), Charon against Pluto's own centre (999), and the barycentre 9 against the Solar System Barycentre (0).
No kernel is downloaded. The game never runs this. Usage:

  python tools/sky_pluto_fetch_horizons.py [--out tests/data/sky/horizons_pluto_charon_4dates.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from sky_fetch_horizons import API, BASE, header_lines, parse_rows, query  # noqa: E402

# 1836-01-01 12:00, 1957-10-04 00:00, 2035-01-01 00:00, 2100-12-31 00:00 (all TDB)
INSTANTS = {"1836-01-01T12:00 TDB": 2391645.0, "1957-10-04T00:00 TDB": 2436115.5, "2035-01-01T00:00 TDB": 2464328.5,
            "2100-12-31T00:00 TDB": 2488433.5}
PAIRS = (("999", "500@9"), ("901", "500@9"), ("901", "500@999"), ("9", "500@0"))


def fetch(command: str, center: str, jds: list[float]) -> dict:
    res = query({**BASE, "COMMAND": command, "CENTER": center, "TLIST": " ".join(map(str, jds))})["result"]
    rows = parse_rows(res)
    if [r[0] for r in rows] != jds:
        raise RuntimeError(f"{command} wrt {center}: unexpected dates")
    return {"header": header_lines(res)[1:3], "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "tests" / "data" / "sky" / "horizons_pluto_charon_4dates.json"))
    a = ap.parse_args()
    jds = list(INSTANTS.values())
    doc = {"generated_by": "tools/sky_pluto_fetch_horizons.py", "api": API, "query_common": BASE,
           "row": "JD TDB, x, y, z (km), vx, vy, vz (km/s)", "instants_tdb": INSTANTS, "vectors": {}}
    for cmd, center in PAIRS:
        doc["vectors"][f"{cmd}@{center.split('@')[1]}"] = got = fetch(cmd, center, jds)
        print(cmd, center, got["header"], flush=True)
    Path(a.out).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
