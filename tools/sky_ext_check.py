"""Developer check of the external sky files for the 32 bodies outside DE440. No screen; never uses the network.

    python tools/sky_ext_check.py --list                          which files are needed, for which bodies, from where
    python tools/sky_ext_check.py --kernels <DE440 folder> --ext <folder> [--date 1836-01-01 --date 2035-01-01]

The second form verifies the files and prints, for each body and date, what is real and what stays schematic and why.
Exit code 1 when a file that is present was rejected. The files are the user's own copies of official NASA/JPL (and
JAXA) data: redistribution is not approved, so they must stay out of the repository and of any package.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.parse
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.sky import source_catalog as SC  # noqa: E402
from game.sky.ext_provider import REASONS, ExtendedSky, file_name, rotation_decided  # noqa: E402
from game.sky.timescale import instant_from_tdb_calendar  # noqa: E402


def horizons_request(b: dict) -> str:
    """The official request that makes the file for one small body over the whole window (answer: base64 in "spk")."""
    q = {"format": "json", "COMMAND": f"'{b['naif_id'] - 2_000_000};'", "OBJ_DATA": "'NO'", "MAKE_EPHEM": "'YES'",
         "EPHEM_TYPE": "'SPK'", "START_TIME": "'1835-12-31'", "STOP_TIME": "'2101-01-02'"}
    return "https://ssd.jpl.nasa.gov/api/horizons.api?" + urllib.parse.urlencode(q)


def needed_files(cat: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for b in cat["bodies"]:
        w = b["with_external_files"]
        for key in w["kernels"]:
            s = cat["sources"][key]
            row = out.setdefault(file_name(cat, b, key), {
                "bytes": s.get("kernel", {}).get("bytes"), "md5": s.get("kernel", {}).get("md5"), "bodies": [],
                "url": horizons_request(b) if key == "horizons" else s["url"]})
            row["bodies"].append(b["body_id"])
            if key == b["rotation"]["source"] and not rotation_decided(b):
                row["note"] = "listed rotation candidate; not opened until the catalogue adopts a rotation source"
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--kernels")
    ap.add_argument("--ext")
    ap.add_argument("--date", action="append", help="TDB calendar date YYYY-MM-DD, 00:00 (repeatable)")
    a = ap.parse_args()
    if a.list:
        for name, r in needed_files(SC.load()).items():
            size = f"{r['bytes'] / 1e6:.1f} MB" if r["bytes"] else "size not fixed"
            note = f"\n  note: {r['note']}" if r.get("note") else ""
            print(f"{name}  [{size}; md5 {r['md5'] or '-'}]\n  bodies: {', '.join(r['bodies'])}\n  {r['url']}{note}")
        return 0
    if not a.kernels or not a.ext:
        ap.error("--kernels and --ext are needed (or --list)")
    from game.sky.provider import SkyProvider
    base = SkyProvider(a.kernels)
    t0 = time.perf_counter()
    with ExtendedSky(a.ext, base) as sky:  # every external file is released when this ends
        print(f"external files checked in {time.perf_counter() - t0:.1f} s")
        for f in sky.files.values():
            print(f"  {f.status:8} {f.name}  {f'({f.check}) ' if f.check else ''}{f.detail}")
        for day in a.date or ["1836-01-01", "2035-01-01", "2100-12-31"]:
            d = date.fromisoformat(day)
            t = instant_from_tdb_calendar(d.year, d.month, float(d.day))
            print(f"\n{t.iso_tdb()}")
            for s in sky.snapshot(t).values():
                pos = f"{s.position_evidence} {s.position_source}" if not s.position_reason else "SCHEMATIC: " + REASONS[s.position_reason]
                rot = f"{s.rotation_evidence} {s.rotation_source}" if not s.rotation_reason else "SCHEMATIC: " + REASONS[s.rotation_reason]
                print(f"  {s.body_id:10} position {pos} | rotation {rot}")
        return int(any(f.status == "rejected" for f in sky.files.values()))


if __name__ == "__main__":
    raise SystemExit(main())
