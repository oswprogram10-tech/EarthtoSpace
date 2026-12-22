"""DEVELOPER TOOL ONLY (needs network). Compare a moon's official SPK solution with JPL Horizons at the test instants.

Reads only the few records it needs from the remote kernels by HTTP range requests (a few KB each): no kernel is
downloaded, stored or handed to the game. Chebyshev positions (SPK type 2, J2000/ICRF) are evaluated here in NumPy,
independently of ``game/sky/daf.py``. Horizons vectors use the same query as ``tools/sky_fetch_horizons.py``
(geometric, ICRF, km, TDB) at the reference instants of ``tests/data/sky/horizons_vectors.json``.

Default: Triton (801) and Neptune (899) relative to the Neptune barycentre (8) from NAIF ``nep098_part-1.bsp`` and
``nep097.bsp``, against Horizons (which names its source ``nep098_merged``), plus the barycentre 8 itself from
``nep098_part-1.bsp`` (DE442) and ``de440.bsp``.

R1.3: it also compares absolute positions, 801@0 and 899@0 as Horizons itself gives them, with both ways of anchoring
the relative part (DE442's barycentre 8 from ``nep098_part-1.bsp``, or DE440's), and Horizons' own 8@0 with both. A
match of the relative parts says nothing about the anchor. Prints one JSON document; observation only, nothing is
written.

Usage:  python tools/sky_spk_range_compare.py
"""

from __future__ import annotations

import json
import struct
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import sky_fetch_horizons as H  # noqa: E402

NAIF = "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk"
KERNELS = {
    "nep098_part-1": f"{NAIF}/satellites/nep098_part-1.bsp",
    "nep097": f"{NAIF}/satellites/nep097.bsp",
    "de440": f"{NAIF}/planets/de440.bsp",
}
J2000_JD = 2451545.0


def _get(url: str, first: int, n: int) -> bytes:
    req = urllib.request.Request(url, headers={"Range": f"bytes={first}-{first + n - 1}"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if r.status != 206:
                    raise OSError(f"{url}: HTTP {r.status}, not a range answer")
                data = r.read()
            if len(data) != n:
                raise OSError(f"{url}: {len(data)} bytes for {n}")
            return data
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


class RemoteSpk:
    """The segment list and single records of a remote little-endian SPK, type 2 only."""

    def __init__(self, url: str):
        self.url = url
        fr = _get(url, 0, 1024)
        if fr[:8] not in (b"DAF/SPK ", b"NAIF/DAF") or fr[88:96] != b"LTL-IEEE":
            raise ValueError(f"{url}: not a little-endian SPK ({fr[:8]!r}, {fr[88:96]!r})")
        nd, ni = struct.unpack("<ii", fr[8:16])
        if (nd, ni) != (2, 6):
            raise ValueError(f"{url}: ND/NI {nd}/{ni}")
        rec, size, self.segments, seen = struct.unpack("<i", fr[76:80])[0], 5, [], set()
        while rec:
            if rec in seen:
                raise ValueError(f"{url}: summary records loop")
            seen.add(rec)
            r = _get(url, (rec - 1) * 1024, 1024)
            nxt, _prev, count = struct.unpack("<3d", r[:24])
            for i in range(int(count)):
                b = r[24 + i * size * 8: 24 + (i + 1) * size * 8]
                et0, et1 = struct.unpack("<2d", b[:16])
                target, center, frame, dtype, first, last = struct.unpack("<6i", b[16:40])
                self.segments.append(dict(et=(et0, et1), target=target, center=center, frame=frame, type=dtype,
                                          first=first, last=last))
            rec = int(nxt)

    def _words(self, first_word: int, n: int) -> np.ndarray:
        return np.frombuffer(_get(self.url, (first_word - 1) * 8, n * 8), "<f8")

    def position(self, target: int, center: int, et: float) -> list[float]:
        for s in self.segments:
            if (s["target"], s["center"]) == (target, center) and s["et"][0] <= et <= s["et"][1]:
                if s["type"] != 2 or s["frame"] != 1:
                    raise ValueError(f"{self.url}: segment {s} is not type 2 / J2000")
                init, intlen, rsize, n = self._words(s["last"] - 3, 4)
                k = min(int((et - init) // intlen), int(n) - 1)
                rec = self._words(s["first"] + k * int(rsize), int(rsize))
                deg = (int(rsize) - 2) // 3
                x = (et - rec[0]) / rec[1]
                if not -1.0 <= x <= 1.0:
                    raise ValueError(f"{self.url}: record {k} does not cover {et}")
                return [float(np.polynomial.chebyshev.chebval(x, rec[2 + c * deg: 2 + (c + 1) * deg])) for c in range(3)]
        raise KeyError(f"{self.url}: no segment {target} wrt {center} at {et}")


def _horizons(target: str, center: str, jds: list[float]) -> tuple[dict, list[str]]:
    res = H.query({**H.BASE, "COMMAND": target, "CENTER": f"500@{center}", "TLIST": " ".join(map(str, jds))})
    text = res["result"]
    return ({r[0]: np.array(r[1:4]) for r in H.parse_rows(text)},
            [line.strip() for line in text.splitlines() if "source:" in line or line.startswith("Ephemeris /")])


def absolute_rows(inst, ets, spk, hz) -> list[dict]:
    """Per instant, km: how far each chain ends from Horizons' own absolute vector, and the barycentre 8 that its
    vectors for 801 and 899 stand on (X@0 - X@8), next to the one it gives when asked for 8@0."""
    anchors = {"de442": spk["nep098_part-1"], "de440": spk["de440"]}
    rows = []
    for (label, jd), et in zip(inst, ets):
        at = {p: hz[p][0][jd] for p in ("801@8", "899@8", "801@0", "899@0", "8@0")}
        row = {"label": label, "jd_tdb": jd}
        for name, k in anchors.items():
            b = np.array(k.position(8, 0, et))
            row[f"8@0 - {name}"] = float(np.linalg.norm(b - at["8@0"]))
            for body in (801, 899):
                x = b + np.array(spk["nep098_part-1"].position(body, 8, et))
                row[f"{body}@0 - {name} anchor"] = float(np.linalg.norm(x - at[f"{body}@0"]))
                row[f"anchor of {body}@0 - {name}"] = float(np.linalg.norm(at[f"{body}@0"] - at[f"{body}@8"] - b))
        rows.append(row)
    return rows


def main() -> int:
    ref = json.loads((ROOT / "tests" / "data" / "sky" / "horizons_vectors.json").read_text(encoding="utf-8"))
    inst = [(i["label"], i["jd_tdb"]) for i in ref["instants"]]
    jds = [j for _, j in inst]
    ets = [(j - J2000_JD) * 86400.0 for j in jds]
    spk = {k: RemoteSpk(u) for k, u in KERNELS.items()}
    hz = {p: _horizons(*p.split("@"), jds) for p in ("801@8", "899@8", "801@899", "801@0", "899@0", "8@0")}
    out: dict = {"instants": inst, "horizons_headers": {p: h for p, (_, h) in hz.items()}, "kernels": KERNELS,
                 "segments": {k: sorted({(s["target"], s["center"], s["type"], s["frame"]) for s in v.segments})
                              for k, v in spk.items()},
                 "compare": {}}
    for name in ("nep098_part-1", "nep097"):
        k = spk[name]
        rows = []
        for (label, jd), et in zip(inst, ets):
            t, n = np.array(k.position(801, 8, et)), np.array(k.position(899, 8, et))
            rel = t - n
            rows.append({"label": label, "jd_tdb": jd,
                         "801@8_max_abs_component_km": float(np.abs(t - hz["801@8"][0][jd]).max()),
                         "801@8_distance_km": float(np.linalg.norm(t - hz["801@8"][0][jd])),
                         "899@8_max_abs_component_km": float(np.abs(n - hz["899@8"][0][jd]).max()),
                         "801@899_max_abs_component_km": float(np.abs(rel - hz["801@899"][0][jd]).max()),
                         "801@899_distance_km": float(np.linalg.norm(rel - hz["801@899"][0][jd]))})
        out["compare"][f"{name} - Horizons"] = rows
    bary = []
    for (label, jd), et in zip(inst, ets):
        a, b = np.array(spk["nep098_part-1"].position(8, 0, et)), np.array(spk["de440"].position(8, 0, et))
        bary.append({"label": label, "jd_tdb": jd, "distance_km": float(np.linalg.norm(a - b))})
    out["compare"]["barycentre 8: nep098_part-1 (DE442) - de440"] = bary
    out["compare"]["absolute positions wrt 0: distance to Horizons"] = absolute_rows(inst, ets, spk, hz)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
