"""Compare a local SPKSUB subset with its official source file, bit for bit, and print what the manifest must pin.

    python tools/sky_ext_subset_check.py --source <dir>/plu060.bsp --derivative <dir>/plu060_901_999.bsp [--epochs 273]

Both files are opened with the extended-sky reader. For every (target, centre) pair the manifest lists for the
derivative, position and velocity are taken from both files at ``--epochs`` evenly spaced TDB instants over the game
window, which is HALF-OPEN [1836-01-01, 2101-01-01) TDB, plus its start, the instant just after it and the last instant
before its end; they must be EQUAL (same float64 bits, no tolerance). The end instant itself is outside the game and is
not required. It also checks that the derivative holds exactly those pairs, only SPK type 2 in frame 1, and covers the
window without a hole; what it holds before or at the end of the window is recorded, not compared.

The output (JSON) gives the derivative's size, MD5 and SHA-256. Pinning it in assets/sky/s32_ext_manifest.json also
needs the SPKSUB begin/end used to make the file, which this tool cannot read back: it never changes the manifest.
Nothing is downloaded. Exit status 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from game.sky import ext_manifest as M  # noqa: E402
from game.sky.daf import DafError  # noqa: E402
from game.sky.spk_ext import SpkFile  # noqa: E402
from game.sky.timescale import RANGE_END_ET, RANGE_START_ET  # noqa: E402


def _digest(path: Path, name: str) -> str:
    h = hashlib.new(name, usedforsecurity=False) if name == "md5" else hashlib.new(name)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def window_et() -> tuple[float, float]:
    return RANGE_START_ET, RANGE_END_ET  # M.WINDOW: 1836-01-01 .. 2101-01-01 TDB


def compare(source: Path, derivative: Path, pairs: set[tuple[int, int]], epochs: int) -> dict:
    with SpkFile(source) as src, SpkFile(derivative) as der:  # both released before returning, also on errors
        return _compare(src, der, pairs, epochs)


def edges(lo: float, hi: float) -> dict[str, float]:
    """The instants where a half-open window [lo, hi) is decided."""
    return {"start": lo, "just_after_start": float(np.nextafter(lo, np.inf)),
            "just_before_end": float(np.nextafter(hi, -np.inf))}


def _compare(src: SpkFile, der: SpkFile, pairs: set[tuple[int, int]], epochs: int) -> dict:
    lo, hi = window_et()  # half-open: hi itself is outside the game (timescale refuses it)
    last = float(np.nextafter(hi, -np.inf))
    out: dict = {"pairs": sorted(pairs), "epochs": epochs, "window_et": [lo, hi], "window": "half_open",
                 "edges": edges(lo, hi), "mismatch": [], "problems": [], "coverage_et": {}, "outside_window": {}}
    if der.pairs() != pairs:
        out["problems"].append(f"derivative holds {sorted(der.pairs())}, expected exactly {sorted(pairs)}")
    if der.segment_types() != {2} or der.segment_frames() != {1}:
        out["problems"].append(f"derivative types {sorted(der.segment_types())}, frames {sorted(der.segment_frames())}")
    times = [*np.linspace(lo, hi, epochs, endpoint=False).tolist(), *out["edges"].values()]
    for target, center in sorted(pairs):
        if target not in der.targets():
            continue
        cov = der.coverage(target)
        out["coverage_et"][str(target)] = cov
        if not any(a <= lo and last <= z for a, z in cov):
            out["problems"].append(f"{target}: derivative coverage {cov} does not hold [{lo}, {hi}) without a hole")
        # beyond the window nothing is required; it is recorded, not compared
        out["outside_window"][str(target)] = {"before_start": der.covers(target, float(np.nextafter(lo, -np.inf))),
                                              "at_end": der.covers(target, hi)}
        for et in times:
            try:
                a, b = src.state(target, center, et), der.state(target, center, et)
            except DafError as e:
                out["problems"].append(f"{target} at ET {et!r}: {e}")
                break
            if not (np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])):
                out["mismatch"].append({"target": target, "et": et, "max_km": float(np.max(np.abs(a[0] - b[0])))})
    out["compared_states"] = len(times) * len(out["coverage_et"])
    out["identical"] = not out["mismatch"] and not out["problems"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--derivative", required=True, type=Path)
    ap.add_argument("--entry", help="derivative name in the manifest (default: the derivative's file name)")
    ap.add_argument("--epochs", type=int, default=273)
    a = ap.parse_args(argv)
    man = M.load()
    name = a.entry or a.derivative.name
    entry = man["files"].get(name)
    if not entry or entry["role"] != "derivative" or entry["derived_from"] != a.source.name:
        print(json.dumps({"error": f"{name!r} is not listed as a derivative of {a.source.name!r}"}))
        return 2
    parent = man["files"][a.source.name]
    result = {"source": {"name": a.source.name, "bytes": a.source.stat().st_size, "md5": _digest(a.source, "md5"),
                         "manifest_bytes": parent["bytes"], "manifest_md5": parent["md5"]},
              "derivative": {"name": name, "bytes": a.derivative.stat().st_size, "md5": _digest(a.derivative, "md5"),
                             "sha256": _digest(a.derivative, "sha256"), "status_in_manifest": entry["status"]}}
    result["source"]["is_the_published_file"] = (result["source"]["bytes"], result["source"]["md5"]) == (
        parent["bytes"], parent["md5"])
    result["compare"] = compare(a.source, a.derivative, {tuple(p) for p in entry["header_pairs"]}, a.epochs)
    print(json.dumps(result, indent=1))
    return 0 if result["source"]["is_the_published_file"] and result["compare"]["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
