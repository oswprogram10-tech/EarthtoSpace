"""Independent reference values for the extended sky, computed with NAIF CSPICE (spiceypy). Developer tool only.

Runs under a Python that has ``spiceypy`` (CSPICE); the game and its virtual environment do not need it, and this script
imports nothing from ``game``. It never downloads. Give it the folder with the official DE440 set and the folder with the
official satellite kernels (the user's own copies; they must stay out of the repository and of any package):

    python tools/sky_ext_cspice_reference.py --kernels <DE440 folder> --ext <folder> --out tests/data/sky/cspice_ext_reference.json

For every catalogue body whose orbit file (listed as a source in ``assets/sky/s32_ext_manifest.json``) is present and
has the published size and MD5, at the game instants of ``tests/data/sky/horizons_vectors.json`` and at every segment
boundary of the used pair inside the game window (the boundary, one second before and one second after), it records:

* ``relative``: the state of the body wrt its orbit centre with ONLY the satellite file loaded (the file's own pair);
* ``anchor``: the state of that centre wrt the solar system barycentre with ONLY ``de440.bsp`` loaded (the game's
  anchor; a centre carried inside the satellite file is not used for it);
* ``file_anchor_minus_de440_km``: how far the centre that the satellite file itself carries (DE442 for Uranus and
  Neptune) lies from DE440's, for information: the game never uses it;
* ``icrf_to_body``: ``pxform("J2000", "IAU_<body>")`` with ONLY ``pck00011.tpc`` loaded.

All values are geometric (no light time), J2000 = ICRF as SPICE uses it, km, km/s, TDB seconds past J2000.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import spiceypy as sp

ROOT = Path(__file__).resolve().parents[1]
# [1836-01-01 00:00, 2101-01-01 00:00) TDB, half-open: game.sky.timescale RANGE_START_ET / RANGE_END_ET (tested equal)
WINDOW_ET = ((2391644.5 - 2451545.0) * 86400.0, (2488434.5 - 2451545.0) * 86400.0)
INSTANTS = ("start_1836_w0", "start_1957_w0", "start_2035_w0", "start_1836_last_week_by_2100_12_31")


def digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def segments(path: Path) -> list[dict]:
    """Every segment of an SPK file in file order, read with the CSPICE DAF routines (not with the game's reader)."""
    out = []
    handle = sp.dafopr(str(path))
    try:
        sp.dafbfs(handle)
        while sp.daffna():
            dc, ic = sp.dafus(sp.dafgs(), 2, 6)
            out.append({"start": float(dc[0]), "end": float(dc[1]), "target": int(ic[0]), "center": int(ic[1]),
                        "frame": int(ic[2]), "type": int(ic[3]), "name": sp.dafgn().strip()})
    finally:
        sp.dafcls(handle)
    return out


def state(target: int, center: int, et: float) -> list[float]:
    return [float(v) for v in sp.spkgeo(target, et, "J2000", center)[0]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernels", required=True, help="folder with de440.bsp and pck00011.tpc")
    ap.add_argument("--ext", required=True, help="folder with the official satellite kernels")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    kdir, xdir = Path(a.kernels), Path(a.ext)
    cat = json.loads((ROOT / "assets/sky/s32_source_catalog.json").read_text(encoding="utf-8"))
    man = json.loads((ROOT / "assets/sky/s32_ext_manifest.json").read_text(encoding="utf-8"))
    ref = json.loads((ROOT / "tests/data/sky/horizons_vectors.json").read_text(encoding="utf-8"))
    game_ets = {i["label"]: (i["jd_tdb"] - 2451545.0) * 86400.0 for i in ref["instants"] if i["label"] in INSTANTS}
    de440, pck = kdir / "de440.bsp", kdir / "pck00011.tpc"
    out: dict = {"tool": "tools/sky_ext_cspice_reference.py", "cspice": sp.tkvrsn("TOOLKIT"),
                 "frame": "J2000 (ICRF), geometric", "units": "km, km/s, TDB s past J2000",
                 "catalogue_sha256": man["catalogue"]["sha256"],
                 "base": {f.name: {"bytes": f.stat().st_size, "sha256": digest(f, "sha256")} for f in (de440, pck)},
                 "game_instants": game_ets, "files": {}, "not_run": {}, "bodies": {}}
    for name, f in man["files"].items():
        if f["role"] != "source":
            continue
        path = xdir / name
        if not path.is_file():
            out["not_run"][name] = "file not present"
            continue
        size, md5 = path.stat().st_size, digest(path, "md5")
        if (size, md5) != (f["bytes"], f["md5"]) or f["md5"] is None:
            out["not_run"][name] = f"not the published file (size {size}, md5 {md5})" if f["md5"] else "no published MD5"
            continue
        segs = segments(path)
        out["files"][name] = {"bytes": size, "md5": md5, "sha256": digest(path, "sha256"),
                              "segment_names": sorted({s["name"] for s in segs})}
        for b in cat["bodies"]:
            if cat["sources"][b["orbit"]["source"]]["title"] != name:
                continue
            n, c = b["naif_id"], b["orbit"]["center_naif_id"]
            own = [s for s in segs if s["target"] == n]
            edges = sorted({e for s in own for e in (s["start"], s["end"]) if WINDOW_ET[0] < e < WINDOW_ET[1]})
            ets = sorted({*game_ets.values(), WINDOW_ET[0], WINDOW_ET[1] - 1.0, *edges,
                          *(e - 1.0 for e in edges), *(e + 1.0 for e in edges)})
            out["bodies"][b["body_id"]] = {
                "naif_id": n, "center": c, "file": name, "frame": f"IAU_{sp.bodc2n(n)}",
                "segments": [{k: s[k] for k in ("start", "end", "center", "type", "frame", "name")} for s in own],
                "boundaries_in_window": edges, "ets": ets}
    # pass 1: the anchor, DE440 alone
    sp.kclear()
    sp.furnsh(str(de440))
    for row in out["bodies"].values():
        row["anchor"] = [state(row["center"], 0, et) for et in row["ets"]]
    # pass 2: each satellite file alone (relative part); pass 3: DE440 then the file, the file's own centre
    for name in out["files"]:
        rows = [r for r in out["bodies"].values() if r["file"] == name]
        sp.kclear()
        sp.furnsh(str(xdir / name))
        for row in rows:
            row["relative"] = [state(row["naif_id"], row["center"], et) for et in row["ets"]]
            row["file_has_own_center"] = bool(sp.spkcov(str(xdir / name), row["center"]).card)
        sp.kclear()
        sp.furnsh(str(de440))
        sp.furnsh(str(xdir / name))
        for row in rows:
            if row["file_has_own_center"]:
                row["file_anchor_minus_de440_km"] = max(
                    sum((x - y) ** 2 for x, y in zip(state(row["center"], 0, et)[:3], a[:3])) ** 0.5
                    for et, a in zip(row["ets"], row["anchor"]))
    # pass 4: rotation, pck00011 alone
    sp.kclear()
    sp.furnsh(str(pck))
    for row in out["bodies"].values():
        row["icrf_to_body"] = [[list(map(float, r)) for r in sp.pxform("J2000", row["frame"], et)] for et in row["ets"]]
    sp.kclear()
    Path(a.out).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"{len(out['bodies'])} bodies, {sum(len(r['ets']) for r in out['bodies'].values())} instants; "
          f"not run: {sorted(out['not_run'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
