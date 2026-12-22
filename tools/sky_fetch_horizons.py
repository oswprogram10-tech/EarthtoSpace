"""DEVELOPER TOOL ONLY (needs network). Fetch small JPL Horizons vector fixtures for tests/data/sky/.

The game never runs this and never needs the network. The fixtures are geometric states (VEC_CORR=NONE,
ICRF, km, km/s, TDB) for the R1 instants, plus planet-centre-minus-barycentre samples used to bound the
"system barycentre as centre" approximation for Mars..Neptune.

Usage:  python tools/sky_fetch_horizons.py  [--out tests/data/sky/horizons_vectors.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.sky.timescale import (REFERENCE_POLICY, instant_from_game_week, last_week_on_or_before,  # noqa: E402
                                week_of_hud_label)

API = "https://ssd.jpl.nasa.gov/api/horizons.api"
BASE = {
    "format": "json", "MAKE_EPHEM": "YES", "EPHEM_TYPE": "VECTORS", "VEC_CORR": "NONE", "REF_PLANE": "FRAME",
    "REF_SYSTEM": "ICRF", "OUT_UNITS": "KM-S", "VEC_TABLE": "2", "CSV_FORMAT": "YES", "TIME_TYPE": "TDB",
    "VEC_LABELS": "NO", "OBJ_DATA": "NO",
}
SSB_TARGETS = ["10", "199", "299", "399", "301", "3", "4", "5", "6", "7", "8"]
CENTRE_PAIRS = [("499", "4"), ("599", "5"), ("699", "6"), ("799", "7"), ("899", "8")]


def instants():
    """Game-week instants under the test reference (Jan 1 00:00 TDB + 604800 s x week); all are exact JD .5."""
    out = []
    for sy in (1836, 1957, 2035):
        out.append((f"start_{sy}_w0", sy, 0))
    for sy in (1836, 1957, 2035):
        out.append((f"start_{sy}_w26", sy, 26))
    out.append(("start_2035_hud_2100_W01", 2035, week_of_hud_label(2035, 2100, 1)))
    for sy in (1836, 1957, 2035):
        out.append((f"start_{sy}_last_week_by_2100_12_31", sy, last_week_on_or_before(sy, 2100, 12, 31.0)))
    return [(lab, sy, w, instant_from_game_week(sy, w)) for lab, sy, w in out]


def query(params: dict) -> dict:
    url = API + "?" + urllib.parse.urlencode({k: (f"'{v}'" if k in ("COMMAND", "CENTER", "TLIST", "START_TIME",
                                                                      "STOP_TIME", "STEP_SIZE") else v)
                                              for k, v in params.items()})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return json.load(r)
        except Exception:  # noqa: BLE001 - dev tool retry
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def parse_rows(result: str) -> list[list[float]]:
    if "$$SOE" not in result:
        raise RuntimeError(result[-800:])
    body = result.split("$$SOE")[1].split("$$EOE")[0]
    rows = []
    for line in body.strip().splitlines():
        parts = [p.strip() for p in line.split(",") if p.strip()]
        rows.append([float(parts[0])] + [float(p) for p in parts[2:8]])
    return rows


def header_lines(result: str) -> list[str]:
    keep = ("Ephemeris /", "Target body name", "Center body name", "Output type", "Reference frame", "Output units")
    return [ln.strip() for ln in result.splitlines() if ln.strip().startswith(keep)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "tests" / "data" / "sky" / "horizons_vectors.json"))
    a = ap.parse_args()
    ins = instants()
    tlist = " ".join(f"{i.jd_tdb:.1f}" for *_, i in ins)
    assert all(abs(i.jd_tdb * 2 - round(i.jd_tdb * 2)) < 1e-9 for *_, i in ins)  # exact JD .5 values
    doc = {"generated_by": "tools/sky_fetch_horizons.py", "api": API, "query_common": BASE,
           "time_reference": REFERENCE_POLICY,
           "instants": [{"label": lab, "start_year": sy, "week": w, "jd_tdb": i.jd_tdb, "et_tdb_s": i.et,
                         "tdb": i.iso_tdb()} for lab, sy, w, i in ins],
           "ssb_states": {}, "relative_states": {}, "centre_offsets": {}, "headers": {}}
    for tgt in SSB_TARGETS:
        res = query({**BASE, "COMMAND": tgt, "CENTER": "500@0", "TLIST": tlist})
        doc["ssb_states"][tgt] = parse_rows(res["result"])
        doc["headers"][f"{tgt}@0"] = header_lines(res["result"])
        doc["api_version"] = res.get("signature", {})
    for tgt, ctr in (("301", "399"),):
        res = query({**BASE, "COMMAND": tgt, "CENTER": f"500@{ctr}", "TLIST": tlist})
        doc["relative_states"][f"{tgt}@{ctr}"] = parse_rows(res["result"])
        doc["headers"][f"{tgt}@{ctr}"] = header_lines(res["result"])
    # Planet centre minus system barycentre: at the R1 instants and a dense 1-year sample per era.
    for body, bary in CENTRE_PAIRS:
        rows = parse_rows(query({**BASE, "COMMAND": body, "CENTER": f"500@{bary}", "TLIST": tlist})["result"])
        dense = []
        for start, stop in (("1836-01-01", "1837-01-01"), ("1957-01-01", "1958-01-01"),
                            ("2035-01-01", "2036-01-01"), ("2100-01-01", "2101-01-01")):
            res = query({**BASE, "COMMAND": body, "CENTER": f"500@{bary}", "START_TIME": start,
                         "STOP_TIME": stop, "STEP_SIZE": "3 h"})
            r = parse_rows(res["result"])
            dense.append({"start": start, "stop": stop, "step": "3 h", "n": len(r),
                          "max_norm_km": max((x[1] ** 2 + x[2] ** 2 + x[3] ** 2) ** 0.5 for x in r)})
            doc["headers"][f"{body}@{bary}"] = header_lines(res["result"])
        doc["centre_offsets"][f"{body}-{bary}"] = {"at_instants": rows, "dense": dense}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
