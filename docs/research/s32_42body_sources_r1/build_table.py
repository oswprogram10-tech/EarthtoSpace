"""RESEARCH ONLY (offline; not product code). Builds the 42-body table of the R1 research report from the shipped
source catalogue, the main sky provider's body list and the evidence JSON files next to this script. Every value is
copied from those files or from the FACTS block below (each with its official origin); nothing is estimated.

Usage (repository root):  python docs/research/s32_42body_sources_r1/build_table.py > docs/research/s32_42body_sources_r1/bodies_42.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from game.sky.provider import BODIES  # noqa: E402

CAT = json.loads((ROOT / "assets" / "sky" / "s32_source_catalog.json").read_text(encoding="utf-8"))
KM = json.loads((ROOT / "assets" / "sky" / "kernel_manifest.json").read_text(encoding="utf-8"))
SEG = json.loads((HERE / "segment_coverage.json").read_text(encoding="utf-8"))
HZ = json.loads((HERE / "horizons_endpoints.json").read_text(encoding="utf-8"))
SAT = json.loads((HERE / "satellites_vs_horizons.json").read_text(encoding="utf-8"))
SB = json.loads((HERE / "sb441_vs_horizons.json").read_text(encoding="utf-8"))
SBS = json.loads((HERE / "sb441n373s_vs_horizons.json").read_text(encoding="utf-8"))

# The 14 the independent Windows review counted as dated-position candidates (10 DE440 + Triton, Bennu, Pluto, Charon)
REVIEWED_14 = set(BODIES) | {"triton", "bennu", "pluto", "charon"}
SB441 = {"ceres", "pallas", "vesta", "hygiea", "psyche"}
SB441_DWARFS = {"haumea", "makemake", "eris"}  # in sb441-n373(s) only (IOM 392R-21-005 Table 1)

FACTS = {
    # official fixed kernels for part of the window only (segment lists read by HTTP range, R1 research)
    "apophis": "NAIF ORX sb-99942-220.bsp (JPL#220, 826 KB): 2021-01-01..2050-01-01 only",
    "ryugu": "longest official fixed kernel found: NAIF PDS4 hyb2_spice 2162173_ryugu_v02.bsp (Horizons_SPK:JPL#248, "
             "593 KB): 2014-01-01..2050-12-31 only; ryugu_v01 (JPL#102) 2014..2021",
    "bennu": "Horizons: trajectory sb-101955-118_long 1900-01-01..2135-10-01; 'No ephemeris ... prior to "
             "1900-JAN-02 00:00 TDB'; Horizons will not generate new Bennu SPK. NAIF ORX sb-101955-118.bsp: "
             "2015-01-01..2023-05-31 only",
    **{k: "official fixed kernel sb441-n373s.bsp (982,106,112 B, 1549-12-31..2650-01-25, one segment) and "
              "sb441-n373.bsp (15,174,420,480 B, -8000..9000); the catalogue uses Horizons instead"
       for k in ("haumea", "makemake", "eris")},
}
SOLUTION_FROM_SEGMENTS = {"URA182.21": "URA182 (Jacobson & Park 2025, AJ 169:65-82; JPL ref. 45)"}


def de440_row(key: str, info) -> dict:
    de = next(f for f in KM["files"] if f["file"] == "de440.bsp")
    centre = ("planet centre" if info.center_kind.endswith("body") or info.spk_id == info.naif_id
              else f"system barycentre {info.spk_id} (centre {info.naif_id} offset <= {info.center_offset_bound_km} km)")
    return {"body": key, "naif_id": info.naif_id, "position_of": centre, "group": "main (DE440)",
            "orbit_source": "de440.bsp (Park et al. 2021, AJ 161:105)", "coverage": de["coverage_tdb"],
            "window_1836_2101": "full", "file_check": f"{de['bytes']} B, SHA-256 {de['sha256'][:12]}.. (pinned)",
            "rotation": ("moon_pa_de440_200625.bpc (binary PCK, 1549..2650)" if key == "moon" else
                         "pck00011 IAU_EARTH: NAIF warns >= 150 arcsec meridian error (game policy GMST/UT; "
                         "ITRF93 binary PCK only 1962..2126, dev comparison)" if key == "earth" else
                         "pck00011 IAU model (claimed 0.1 deg)"),
            "uncertainty": "DE440: not given per instant", "reviewed_14": True}


def cat_row(b: dict) -> dict:
    key, o = b["body_id"], b["orbit"]
    src = CAT["sources"][o["source"]]
    row = {"body": key, "naif_id": b["naif_id"], "position_of": f"body centre wrt {o['center_naif_id']}",
           "group": ("satellite" if b["naif_id"] < 1000 and key not in ("pluto",) else
                     "dwarf planet" if key in ("ceres", "pluto", "haumea", "makemake", "eris") else "small body"),
           "reviewed_14": key in REVIEWED_14, "catalogue_orbit_source": src["title"],
           "rotation": CAT["sources"][b["rotation"]["source"]]["title"] if b.get("rotation") else None}
    for f in SEG["files"].values():
        if key in f["bodies"] and o["source"] != "horizons":
            s = f["bodies"][key]
            names = [SOLUTION_FROM_SEGMENTS.get(n, n) for n in s["segment_names_in_window"]]
            row.update(segments=s["segments"], segment_coverage=[s["first"][:10], s["last"][:10]],
                       holes_in_window=s["holes_in_window"], solution_by_segment_name=names)
    if key in SAT["bodies"]:
        row["kernel_minus_horizons_max_km"] = SAT["bodies"][key]["max_distance_km"]
    h = HZ["bodies"][key]
    row["horizons_answers_both_ends"] = h["answered"]
    rec = [x for x in h["header"] if x.startswith("Rec")]
    if rec:
        row["horizons_solution"] = rec[0].split("Soln.date:")[1].strip()
    sig = [r.get("sigma_pos_km") for r in h.get("rows", [])]
    if any(s is not None for s in sig):
        row["horizons_1sigma_km_1836_2100"] = sig
    if key in SB441:
        row["sb441_n16"] = {"coverage": ["-8000-12-21", "9000-01-01"], "fit_data": "astrometry 1950-01..2021-03 "
                            "(IOM 392R-21-005)", "minus_horizons_km": [round(r["distance_km"], 1) for r in
                                                                     SB["bodies"][key]["kernel_minus_horizons"]]}
    if key in SB441_DWARFS:
        row["sb441_n373s"] = {"coverage": ["1549-12-31", "2650-01-25"], "fit_data": "astrometry 1950-01..2021-03 "
                              "(IOM 392R-21-005)", "minus_horizons_km": [round(r["distance_km"], 1) for r in
                                                                       SBS["bodies"][key]["kernel_minus_horizons"]]}
    if key in FACTS:
        row["note"] = FACTS[key]
    # classification of the position source over [1836-01-01, 2101-01-01)
    if key == "bennu":
        row["window_1836_2101"] = "partial: 1900-01-01.. only (no official source before 1900)"
    elif key in SB441 or key in SB441_DWARFS or (o["source"] != "horizons" and not row.get("holes_in_window")):
        row["window_1836_2101"] = "full (official fixed kernel, per-body segments)"
    else:
        row["window_1836_2101"] = "partial (no fixed official kernel for the whole window; Horizons on request)"
    return row


def main() -> int:
    rows = [de440_row(k, v) for k, v in BODIES.items()] + [cat_row(b) for b in CAT["bodies"]]
    unconnected = [r for r in rows if not r["reviewed_14"]]
    summary = {"bodies": len(rows), "reviewed_14": sum(r["reviewed_14"] for r in rows),
               "unconnected_28": len(unconnected),
               "unconnected_full": sorted(r["body"] for r in unconnected if r["window_1836_2101"].startswith("full")),
               "unconnected_partial": sorted(r["body"] for r in unconnected
                                             if r["window_1836_2101"].startswith("partial")),
               "unconnected_none": sorted(r["body"] for r in unconnected if r["window_1836_2101"].startswith("none"))}
    print(json.dumps({"summary": summary, "rows": rows}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
