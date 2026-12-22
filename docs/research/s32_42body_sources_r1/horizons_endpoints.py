"""RESEARCH ONLY (needs network; not product code, not run by the game or the tests).

Asks JPL Horizons, for each of the 32 catalogue bodies, for a geometric state at both ends of the game window
(1836-01-01 and 2100-12-31 00:00 TDB) relative to the catalogue's orbit centre, and records what Horizons itself says:
the source of the target and centre, the orbit solution, its observation arc, 1-sigma position uncertainties (small
bodies only: Horizons gives none for satellites) or the refusal text. Two instants per body, small text answers only.

Usage (repository root):  python docs/research/s32_42body_sources_r1/horizons_endpoints.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))

import sky_fetch_horizons as H  # noqa: E402

CAT = json.loads((ROOT / "assets" / "sky" / "s32_source_catalog.json").read_text(encoding="utf-8"))
ENDS = (2391644.5, 2488433.5)  # 1836-01-01, 2100-12-31 00:00 TDB
KEEP = ("Target body name", "Center body name", "Small perturbers", "Rec #", "EPOCH", "Soln.date")


def command(b: dict) -> str:
    n = b["naif_id"]
    return f"{n - 2_000_000};" if n > 2_000_000 else str(n)


def ask(cmd: str, center: int, small: bool, jds=ENDS) -> dict:
    res = H.query({**H.BASE, "VEC_TABLE": "2x" if small else "2", "OBJ_DATA": "YES", "COMMAND": cmd,
                   "CENTER": f"500@{center}", "TLIST": " ".join(map(str, jds))})
    text = res.get("result", "") or json.dumps(res)
    head = [ln.strip() for ln in text.splitlines() if ln.strip().startswith(KEEP)]
    if "$$SOE" not in text:
        return {"answered": False, "header": head, "text": text[-1500:].strip()}
    rows = []
    for line in text.split("$$SOE")[1].split("$$EOE")[0].strip().splitlines():
        p = [x.strip() for x in line.split(",") if x.strip()]
        row = {"jd_tdb": float(p[0]), "distance_km": float(np.linalg.norm([float(x) for x in p[2:5]]))}
        if small and len(p) >= 14:  # "n.a." when the solution has no covariance: recorded as None, not guessed
            sig = p[8:11]
            row["sigma_pos_km"] = (None if any(x == "n.a." for x in sig)
                                   else float(np.linalg.norm([float(x) for x in sig])))
        rows.append(row)
    return {"answered": True, "header": head, "rows": rows}


def main() -> int:
    out: dict = {"instants_jd_tdb": ENDS, "note": "geometric, ICRF, km, TDB; centre = catalogue orbit centre",
                 "bodies": {}}
    for b in CAT["bodies"]:
        small = b["naif_id"] > 2_000_000
        out["bodies"][b["body_id"]] = {"naif_id": b["naif_id"], "center": b["orbit"]["center_naif_id"],
                                       "catalogue_orbit_source": b["orbit"]["source"],
                                       **ask(command(b), b["orbit"]["center_naif_id"], small)}
    # Bennu: where exactly Horizons stops before 1900
    out["bennu_before_1900"] = {str(jd): ask("101955;", 10, True, (jd,)) for jd in (2415019.5, 2415021.5, 2414000.5)}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
