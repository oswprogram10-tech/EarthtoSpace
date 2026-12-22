"""Compare the extended sky (``game.sky.ext_provider``) with the CSPICE reference values. Developer tool; no network.

    python tools/sky_ext_cspice_compare.py --kernels <DE440 folder> --ext <folder> [--reference tests/data/sky/cspice_ext_reference.json] [--out result.json]

The reference comes from ``tools/sky_ext_cspice_reference.py`` (NAIF CSPICE, run on the same official files). For every
body and instant in it, the adapter must give a real state (no schematic fallback: every file of those bodies is
present) and its parts are compared separately:

* relative part: ``offset_from_center_km`` / velocity against CSPICE with only the satellite file loaded;
* absolute position: ``position_km`` / velocity against CSPICE's DE440 centre plus that relative part;
* rotation: ``icrf_to_body`` against ``pxform("J2000", "IAU_<body>")`` with pck00011, when the adapter gives one.

Bodies whose files the reference could not use are listed as NOT_RUN with the reason, never compared or filled in.
Exit code 1 when a compared instant has no real state or a difference exceeds the rounding limits below.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

REFERENCE = ROOT / "tests" / "data" / "sky" / "cspice_ext_reference.json"
# Both sides evaluate the same Chebyshev data and the same IAU formulas in double precision, so the limit is rounding,
# not physical accuracy: at most ULPS units in the last place of the value compared (of the largest component of the
# reference vector; for a rotation matrix, of the prime meridian angle W in radians, which reaches 7e7 degrees for
# Phobos in 1836). Measured on the official files in R5: 3 ULPs at most. A velocity is the time derivative of the
# polynomial, so its rounding follows the position's last place divided by the record's half span, not the velocity's
# own last place: it gets a fixed limit instead, 1e-12 km/s (1 nm/s); measured in R5: 8e-15 km/s at most.
ULPS = 4.0
VELOCITY_KM_S = 1e-12


def _ulps(diff, ref) -> float:
    return float(np.max(np.abs(diff)) / np.spacing(np.max(np.abs(ref))))


def compare(sky, ref: dict) -> dict:
    """Largest differences per body between the adapter ``sky`` and the reference (km, km/s, matrix elements, and in
    ULPs of the value compared), and every instant that failed."""
    out: dict = {"cspice": ref["cspice"], "limit_ulps": ULPS, "limit_velocity_km_s": VELOCITY_KM_S, "not_run": ref["not_run"], "bodies": {}, "failures": []}
    for body, r in ref["bodies"].items():
        pm = sky.bodies[body]["rotation"]["prime_meridian"]
        worst: dict[str, float] = {}
        for et, rel, anchor, m in zip(r["ets"], r["relative"], r["anchor"], r["icrf_to_body"]):
            s = sky.body_state(body, et)
            if s.position_km is None:
                out["failures"].append(f"{body} at ET {et}: no position ({s.position_reason})")
                continue
            rel, anchor = np.array(rel), np.array(anchor)
            absolute = anchor + rel
            # the state carries no relative velocity of its own: its velocity is DE440's centre plus the file's part
            parts = {"relative_position": (s.offset_from_center_km - rel[:3], rel[:3]),
                     "relative_velocity": (s.velocity_km_s - anchor[3:] - rel[3:], rel[3:]),
                     "absolute_position": (s.position_km - absolute[:3], absolute[:3]),
                     "absolute_velocity": (s.velocity_km_s - absolute[3:], absolute[3:])}
            if s.icrf_to_body is not None:
                d = et / 86400.0
                w_rad = np.radians(abs(pm[0] + pm[1] * d + pm[2] * d * d))
                parts["matrix"] = (s.icrf_to_body - np.array(m), np.array([w_rad, 1.0]))
            elif s.rotation_reason:
                out["failures"].append(f"{body} at ET {et}: no rotation ({s.rotation_reason})")
            for k, (diff, scale) in parts.items():
                worst[k] = max(worst.get(k, 0.0), float(np.max(np.abs(diff))))
                worst[k + "_ulps"] = max(worst.get(k + "_ulps", 0.0), _ulps(diff, scale))
        out["bodies"][body] = {"instants": len(r["ets"]), "file": r["file"], **worst}
        out["failures"] += [f"{body}: {k} {v:.2f} > {ULPS}" for k, v in worst.items()
                            if k.endswith("_ulps") and "velocity" not in k and v > ULPS]
        out["failures"] += [f"{body}: {k} {v:.1e} > {VELOCITY_KM_S}" for k, v in worst.items()
                            if k.endswith("_velocity") and v > VELOCITY_KM_S]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernels", required=True)
    ap.add_argument("--ext", required=True)
    ap.add_argument("--reference", default=str(REFERENCE))
    ap.add_argument("--out")
    a = ap.parse_args()
    from game.sky.ext_provider import ExtendedSky
    from game.sky.provider import SkyProvider
    ref = json.loads(Path(a.reference).read_text(encoding="utf-8"))
    with ExtendedSky(a.ext, SkyProvider(a.kernels)) as sky:
        res = compare(sky, ref)
        res["files"] = {f.name: f.status for f in sky.files.values()}
    text = json.dumps(res, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return int(bool(res["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
