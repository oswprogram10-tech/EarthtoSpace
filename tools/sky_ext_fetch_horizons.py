"""DEVELOPER TOOL ONLY (needs network). Fetch the small JPL Horizons vector fixture for the 32 extended bodies.

Numbers only (geometric, ICRF, km, km/s, TDB): each body against its orbit centre and against the Solar System
Barycentre, plus the Sun and the system barycentres 4..9 against the SSB. No kernel is downloaded. The game never runs
this. Usage:  python tools/sky_ext_fetch_horizons.py  [--out tests/data/sky/horizons_ext_vectors.json]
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

from game.sky.source_catalog import load  # noqa: E402

JD_TDB = [2391644.5, 2391684.75, 2415123.5, 2464328.5, 2488433.5]  # 1836-01-01, 1836-02-10 06h, 1900-04-14, 2035-01-01, 2100-12-31


def fetch(command: str, center: str, jds: list[float]) -> dict:
    res = query({**BASE, "COMMAND": command, "CENTER": center, "TLIST": " ".join(map(str, jds))})["result"]
    rows = parse_rows(res)
    if [r[0] for r in rows] != jds:
        raise RuntimeError(f"{command} wrt {center}: unexpected dates")
    return {"header": header_lines(res)[1:3], "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "tests" / "data" / "sky" / "horizons_ext_vectors.json"))
    a = ap.parse_args()
    doc = {"generated_by": "tools/sky_ext_fetch_horizons.py", "api": API, "query_common": BASE,
           "row": "JD TDB, x, y, z (km), vx, vy, vz (km/s)", "centers": {}, "bodies": {}}
    for c in (10, 4, 5, 6, 7, 8, 9):
        doc["centers"][str(c)] = fetch(str(c), "500@0", JD_TDB)
    for b in load()["bodies"]:
        n, c = b["naif_id"], b["orbit"]["center_naif_id"]
        cmd = str(n) if n < 1000 else f"{n - 2000000};"
        jds = JD_TDB[2:] if b["orbit"]["gaps"] else JD_TDB  # Bennu: Horizons has nothing before 1900
        doc["bodies"][b["body_id"]] = {"naif_id": n, "center": c, "wrt_center": fetch(cmd, f"500@{c}", jds),
                                       "wrt_ssb": fetch(cmd, "500@0", jds)}
        print(b["body_id"], doc["bodies"][b["body_id"]]["wrt_center"]["header"], flush=True)
    Path(a.out).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
