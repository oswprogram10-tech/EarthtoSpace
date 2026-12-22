"""RESEARCH ONLY (needs network; not product code, not run by the game or the tests).

Do the official NAIF satellite kernels named in the catalogue hold the same orbit as JPL Horizons today? For every
catalogue body whose orbit comes from a NAIF satellite kernel, the position relative to its orbit centre at four game
instants (1836, 1957, 2035, 2100) is read from the kernel by HTTP range (one Chebyshev record each, a few KB; the
kernel is not downloaded) and compared with Horizons (geometric, ICRF, km, TDB). Equal values mean the same solution
version; they do not measure how right that solution is. Prints one JSON document; writes nothing.

Usage (repository root):  python docs/research/s32_42body_sources_r1/compare_satellites_horizons.py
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

CAT = json.loads((ROOT / "assets" / "sky" / "s32_source_catalog.json").read_text(encoding="utf-8"))
LABELS = ("start_1836_w0", "start_1957_w0", "start_2035_w0", "start_1836_last_week_by_2100_12_31")


def main() -> int:
    ref = json.loads((ROOT / "tests" / "data" / "sky" / "horizons_vectors.json").read_text(encoding="utf-8"))
    inst = [(i["label"], i["jd_tdb"]) for i in ref["instants"] if i["label"] in LABELS]
    kernels: dict[str, R.RemoteSpk] = {}
    out: dict = {"instants": inst, "bodies": {}}
    for b in CAT["bodies"]:
        key = b["orbit"]["source"]
        if key in ("horizons", "spk_bennu_long"):
            continue
        url = CAT["sources"][key]["url"]
        spk = kernels.setdefault(url, R.RemoteSpk(url))
        n, c = b["naif_id"], b["orbit"]["center_naif_id"]
        res = H.query({**H.BASE, "COMMAND": str(n), "CENTER": f"500@{c}", "TLIST": " ".join(str(j) for _, j in inst)})
        text = res["result"]
        rows = {r[0]: np.array(r[1:4]) for r in H.parse_rows(text)}
        src = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("Target body name")]
        d = [float(np.linalg.norm(np.array(spk.position(n, c, (jd - R.J2000_JD) * 86400.0)) - rows[jd]))
             for _, jd in inst]
        out["bodies"][b["body_id"]] = {"pair": [n, c], "kernel": CAT["sources"][key]["title"],
                                       "horizons_target": src, "distance_km": d, "max_distance_km": max(d)}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
