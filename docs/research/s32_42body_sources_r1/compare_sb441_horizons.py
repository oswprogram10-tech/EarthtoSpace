"""RESEARCH ONLY (needs network; not product code, not run by the game or the tests).

Official DE441 asteroid kernel ``sb441-n16.bsp`` (JPL SSD) against JPL Horizons' current orbit solutions for the five
catalogue bodies it holds (Ceres, Pallas, Vesta, Hygiea, Psyche), heliocentric (wrt the Sun, 10), ICRF, km, TDB.

The kernel is NOT downloaded: its segment list and the one Chebyshev record needed per instant are read by HTTP range
requests (a few KB each) with ``tools/sky_spk_range_compare.RemoteSpk``. Horizons vectors are geometric (VEC_CORR NONE)
from the same query as ``tools/sky_fetch_horizons.py``. Prints one JSON document; writes nothing.

``--kernel n373s`` reads the official ``sb441-n373s.bsp`` instead (same DE441 perturber solution, 373 bodies,
1549-12-31..2650-01-25) and adds the three dwarf planets it holds (Haumea, Makemake, Eris).

Usage (repository root):  python docs/research/s32_42body_sources_r1/compare_sb441_horizons.py [--kernel n16|n373s]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import sky_fetch_horizons as H  # noqa: E402
import sky_spk_range_compare as R  # noqa: E402

BASE_URL = "https://ssd.jpl.nasa.gov/ftp/eph/small_bodies/asteroids_de441/"
URL = BASE_URL + "sb441-n16.bsp"
BODIES = {"ceres": (2000001, "1;"), "pallas": (2000002, "2;"), "vesta": (2000004, "4;"),
          "hygiea": (2000010, "10;"), "psyche": (2000016, "16;")}
DWARFS = {"haumea": (2136108, "136108;"), "makemake": (2136472, "136472;"), "eris": (2136199, "136199;")}
LABELS = ("start_1836_w0", "start_1957_w0", "start_2035_w0", "start_1836_last_week_by_2100_12_31")


def main() -> int:
    ref = json.loads((ROOT / "tests" / "data" / "sky" / "horizons_vectors.json").read_text(encoding="utf-8"))
    inst = [(i["label"], i["jd_tdb"]) for i in ref["instants"] if i["label"] in LABELS]
    n373s = sys.argv[1:] == ["--kernel", "n373s"]
    if sys.argv[1:] and not n373s and sys.argv[1:] != ["--kernel", "n16"]:
        raise SystemExit("usage: compare_sb441_horizons.py [--kernel n16|n373s]")
    url = BASE_URL + "sb441-n373s.bsp" if n373s else URL
    bodies = {**BODIES, **DWARFS} if n373s else BODIES
    spk = R.RemoteSpk(url)
    out: dict = {"kernel": url, "center": "10 (Sun)", "frame": "ICRF/J2000", "instants": inst, "bodies": {}}
    for name, (naif, cmd) in bodies.items():
        res = H.query({**H.BASE, "COMMAND": cmd, "CENTER": "500@10", "TLIST": " ".join(str(j) for _, j in inst)})
        text = res["result"]
        rows = {r[0]: np.array(r[1:4]) for r in H.parse_rows(text)}
        head = [ln.strip() for ln in text.splitlines() if ln.strip().startswith(("Target body name", "Ephemeris /"))]
        per = []
        for label, jd in inst:
            k = np.array(spk.position(naif, 10, (jd - R.J2000_JD) * 86400.0))
            h = rows[jd]
            per.append({"label": label, "jd_tdb": jd, "distance_km": float(np.linalg.norm(k - h)),
                        "sun_distance_km": float(np.linalg.norm(h))})
        out["bodies"][name] = {"naif_id": naif, "horizons_header": head, "kernel_minus_horizons": per}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
