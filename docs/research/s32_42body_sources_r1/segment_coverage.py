"""RESEARCH ONLY (needs network; not product code, not run by the game or the tests).

Per-body coverage of the official orbit kernels, from their segment lists: for every (target, centre) the catalogue
uses, the time spans of its segments, the SEGMENT NAMES (which say which solution a merged file took each piece from),
and whether [1836-01-01, 2101-01-01) TDB is covered without a hole. A file's header range is a union over all its
targets and says nothing about one body; this reads the summary and name records only (1 KB each, HTTP range).
Bennu's file (172 210 segments, about 7 000 records) is left out: its first and last segments are in the catalogue.

Usage (repository root):  python docs/research/s32_42body_sources_r1/segment_coverage.py
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import sky_spk_range_compare as R  # noqa: E402

from game.sky.timescale import RANGE_END_ET, RANGE_START_ET, calendar_from_jd  # noqa: E402

NAIF = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/satellites"
FILES = {
    "mar099.bsp": f"{NAIF}/mar099.bsp",
    "jup365.bsp": f"{NAIF}/jup365.bsp",
    "sat441.bsp": f"{NAIF}/sat441.bsp",
    "ura184_part-3.bsp": f"{NAIF}/ura184_part-3.bsp",
    "nep098_part-1.bsp": f"{NAIF}/nep098_part-1.bsp",
    "plu060.bsp": f"{NAIF}/plu060.bsp",
    "sb441-n16.bsp": "https://ssd.jpl.nasa.gov/ftp/eph/small_bodies/asteroids_de441/sb441-n16.bsp",
}
CAT = json.loads((ROOT / "assets" / "sky" / "s32_source_catalog.json").read_text(encoding="utf-8"))


def day(et: float) -> str:
    y, m, d = calendar_from_jd(et / 86400.0 + 2451545.0)
    return f"{y:04d}-{m:02d}-{d:09.6f}"


def segments_with_names(url: str) -> list[dict]:
    fr = R._get(url, 0, 1024)
    nd, ni = struct.unpack("<ii", fr[8:16])
    ss = nd + (ni + 1) // 2
    nc = 8 * ss
    rec, out = struct.unpack("<i", fr[76:80])[0], []
    while rec:
        r = R._get(url, (rec - 1) * 1024, 2048)  # summary record + its name record
        nxt, _prev, count = struct.unpack("<3d", r[:24])
        for i in range(int(count)):
            b = r[24 + i * ss * 8: 24 + (i + 1) * ss * 8]
            et0, et1 = struct.unpack("<2d", b[:16])
            target, center, frame, dtype, first, last = struct.unpack("<6i", b[16:40])
            name = r[1024 + i * nc: 1024 + (i + 1) * nc].decode("latin1").strip()
            out.append(dict(et=(et0, et1), target=target, center=center, frame=frame, type=dtype, name=name))
        rec = int(nxt)
    return out


def holes(spans: list[tuple[float, float]], lo: float, hi: float) -> list[tuple[str, str]]:
    """Parts of [lo, hi) no segment covers."""
    out, t = [], lo
    for a, z in sorted(spans):
        if a > t and t < hi:
            out.append((day(t), day(min(a, hi))))
        t = max(t, z)
    if t < hi:
        out.append((day(t), day(hi)))
    return out


def main() -> int:
    want: dict[str, set] = {}
    for b in CAT["bodies"]:
        s = b["orbit"]["source"]
        if s != "horizons":
            want.setdefault(CAT["sources"][s]["title"], set()).add((b["naif_id"], b["orbit"]["center_naif_id"], b["body_id"]))
    for n in (2000001, 2000002, 2000004, 2000010, 2000016):  # the catalogue bodies sb441-n16 also holds
        body = next(b["body_id"] for b in CAT["bodies"] if b["naif_id"] == n)
        want.setdefault("sb441-n16.bsp", set()).add((n, 10, body))
    out: dict = {"window_tdb": ["1836-01-01", "2101-01-01 (exclusive)"], "files": {}}
    for title, url in FILES.items():
        segs = segments_with_names(url)
        rows = {}
        for target, center, body in sorted(want.get(title, ())):
            mine = [s for s in segs if (s["target"], s["center"]) == (target, center)]
            names = sorted({s["name"] for s in mine})
            in_window = sorted({s["name"] for s in mine if s["et"][1] > RANGE_START_ET and s["et"][0] < RANGE_END_ET})
            rows[body] = {"pair": [target, center], "segments": len(mine), "segment_names": names[:20],
                          "segment_names_in_window": in_window[:20],
                          "first": day(min(s["et"][0] for s in mine)) if mine else None,
                          "last": day(max(s["et"][1] for s in mine)) if mine else None,
                          "holes_in_window": holes([s["et"] for s in mine], RANGE_START_ET, RANGE_END_ET),
                          "types_frames": sorted({(s["type"], s["frame"]) for s in mine})}
        out["files"][title] = {"url": url, "segments_total": len(segs), "bodies": rows}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
