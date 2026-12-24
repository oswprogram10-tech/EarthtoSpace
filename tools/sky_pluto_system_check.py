"""DEVELOPER / REVIEW TOOL (no network). Check Pluto and Charon of the M5-D 1.0 dated-bodies slice P1 on the REAL files
and write the evidence as JSON. The files are private test inputs: this tool never copies, uploads or bundles them.

  python tools/sky_pluto_system_check.py --kernels D:\\kernels --plu-dir D:\\plu060 [--sat-dir D:\\s32] --out D:\\pluto.json

It records: plu060.bsp size / MD5 / SHA-256 against the catalogue, its pairs and coverage (TDB), the four check
instants (TDB, TT and UT-like time with Delta T), Pluto (999) and Charon (901) against Horizons (tests/data/sky/
horizons_pluto_charon_4dates.json) and Horizons' own closure (reported only, never used as a tolerance), the dated body
counts without / with each switch (10 / 12, and 29 / 31 with --sat-dir), and Charon's orbit period measured from the
file next to the separate value the path uses. Exit 0 when every check passes, 1 otherwise, 2 when a folder is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.engine1.adapters import dated_sky as D  # noqa: E402
from game.engine1.session import ExploreSession  # noqa: E402
from game.sky import source_catalog as SC  # noqa: E402
from game.sky.spk_ext import SpkFile  # noqa: E402
from game.sky.timescale import _iso, calendar_from_jd, instant_from_et  # noqa: E402

FIXTURE = ROOT / "tests" / "data" / "sky" / "horizons_pluto_charon_4dates.json"
TOL_KM = 1.0e-6  # same as tests/test_engine1_pluto_system.py: far below plu060's 1.7 m fit error, far above rounding


def et_of(jd: float) -> float:
    return (jd - 2451545.0) * 86400.0


def tdb_iso(et: float) -> str:
    return _iso(calendar_from_jd(2451545.0 + et / 86400.0), "TDB")


def file_identity(path: Path) -> dict:
    md5, sha = hashlib.md5(), hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            md5.update(chunk)
            sha.update(chunk)
    k = SC.load()["sources"]["spk_plu060"]["kernel"]
    out = {"bytes": path.stat().st_size, "md5": md5.hexdigest(), "sha256": sha.hexdigest(),
           "catalogue_bytes": k["bytes"], "catalogue_md5": k["md5"]}
    out["matches_catalogue"] = out["bytes"] == k["bytes"] and out["md5"] == k["md5"]
    with SpkFile(path) as spk:
        c = spk.daf.segments.cols
        pairs = {}
        for t, z, a, b in zip(c["target"].tolist(), c["center"].tolist(), c["start"].tolist(), c["end"].tolist()):
            lo, hi, n = pairs.get((t, z), (a, b, 0))
            pairs[(t, z)] = (min(lo, a), max(hi, b), n + 1)
        out["types"] = sorted(spk.segment_types())
        out["frames"] = sorted(spk.segment_frames())
    out["pairs"] = [{"target": t, "center": z, "segments": n, "from": tdb_iso(lo), "to": tdb_iso(hi)}
                    for (t, z), (lo, hi, n) in sorted(pairs.items())]
    return out


def charon_period_d(sky, et0: float, days: float = 64.0, step_d: float = 0.02) -> float:
    """Mean motion of Charon around Pluto's centre from the file: the phase angle in the orbit plane, unwrapped, fitted
    with a straight line over ``days`` (about ten turns)."""
    ets = et0 + np.arange(0.0, days, step_d) * 86400.0
    r = np.array([sky.body_state("charon", e).offset_from_parent_km for e in ets])
    h = np.cross(r[0], r[1])
    e1 = r[0] / np.linalg.norm(r[0])
    e2 = np.cross(h / np.linalg.norm(h), e1)
    ang = np.unwrap(np.arctan2(r @ e2, r @ e1))
    slope = np.polyfit((ets - et0) / 86400.0, ang, 1)[0]
    return 2.0 * math.pi / slope


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernels", required=True, help="folder with the DE440 set (4 files)")
    ap.add_argument("--plu-dir", required=True, help="folder with the official plu060.bsp")
    ap.add_argument("--sat-dir", default="", help="optional: the five satellite kernels, for the 29 / 31 counts")
    ap.add_argument("--out", required=True, help="JSON report path (outside the repository)")
    a = ap.parse_args()
    for p in (a.kernels, a.plu_dir, *([a.sat_dir] if a.sat_dir else [])):
        if not Path(p).is_dir():
            print(f"not a folder: {p}", file=sys.stderr)
            return 2
    plu = Path(a.plu_dir) / "plu060.bsp"
    if not plu.is_file():
        print("plu060.bsp is not in --plu-dir (NOT_RUN)", file=sys.stderr)
        return 2
    H = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rep: dict = {"tool": "tools/sky_pluto_system_check.py", "file": file_identity(plu), "instants": [], "counts": {},
                 "tolerance_km": TOL_KM, "checks": {}}
    src = D.load_source(a.kernels, satellites=False, pluto=True, pluto_dir=a.plu_dir)
    try:
        rep["state"] = {"base": "ok" if src.provider is not None else src.reason, "pluto": src.pluto.state,
                        "files": {n: f.status for n, f in (src.pluto.sky.files.items() if src.pluto.sky else [])}}
        ok = src.provider is not None and src.pluto.state == D.SAT_OPEN and rep["state"]["files"].get("plu060.bsp") == "ok"
        rep["checks"]["opened_and_file_ok"] = bool(ok)
        if not ok:
            raise SystemExit(1)
        sky, worst = src.pluto.sky, 0.0
        for i, (label, jd) in enumerate(H["instants_tdb"].items()):
            et = et_of(jd)
            inst = instant_from_et(et)
            p, c = sky.body_state("pluto", et), sky.body_state("charon", et)
            hv = {k: np.array(H["vectors"][k]["rows"][i][1:4]) for k in H["vectors"]}
            bary = src.provider.spk.state(9, 0, et)[0]
            d = {"999@9": float(np.max(np.abs(p.offset_from_center_km - hv["999@9"]))),
                 "901@9": float(np.max(np.abs(c.offset_from_center_km - hv["901@9"]))),
                 "901@999": float(np.max(np.abs(c.offset_from_parent_km - hv["901@999"])))}
            worst = float(max(worst, *d.values()))
            rep["instants"].append({
                "label": label, "jd_tdb": jd, "tdb": inst.iso_tdb(), "tt": inst.iso_tt(),
                "ut_like": _iso(calendar_from_jd(inst.ut_like_jd), "UT (TT - Delta T)"), "delta_t_s": inst.delta_t_s,
                "max_abs_diff_vs_horizons_km": d,
                "horizons_closure_km (reported only)": float(np.linalg.norm(hv["901@9"] - hv["999@9"] - hv["901@999"])),
                "barycentre_9_de440_vs_horizons_de441_km": float(np.linalg.norm(bary - hv["9@0"])),
                "pluto_from_9_km": float(np.linalg.norm(p.offset_from_center_km)),
                "charon_from_9_km": float(np.linalg.norm(c.offset_from_center_km)),
                "charon_from_pluto_km": float(np.linalg.norm(c.offset_from_parent_km)),
                "evidence": [p.position_evidence, c.position_evidence],
                "rotation": [p.rotation_evidence, c.rotation_evidence, p.rotation_source]})
        rep["checks"]["four_dates_within_tolerance"] = bool(worst < TOL_KM)
        rep["worst_diff_km"] = worst
        measured = charon_period_d(sky, et_of(H["instants_tdb"]["2035-01-01T00:00 TDB"]))
        rep["charon_period"] = {"measured_from_file_d": float(measured),
                                "path_value_d": D.PLUTO_ORBIT_INFO["charon"]["period_d"],
                                "spin_360_over_W1_d (not used for the orbit)": 360.0 / 56.3625225}
        rep["checks"]["charon_period_path_value_within_0.001_d"] = bool(abs(measured - D.PLUTO_ORBIT_INFO["charon"]["period_d"]) < 1e-3)
        for name, sat, on in (("sat_off_plu_off", False, False), ("sat_off_plu_on", False, True),
                              *((("sat_on_plu_off", True, False), ("sat_on_plu_on", True, True)) if a.sat_dir else ())):
            s = src if (not sat and on) else D.load_source(a.kernels, satellites=sat, satellite_dir=a.sat_dir or None,
                                                           pluto=on, pluto_dir=a.plu_dir)
            try:
                got = []
                for label, jd in H["instants_tdb"].items():
                    ses = ExploreSession(week=0, source=s, start_year=int(label[:4]))
                    t = et_of(jd) - ses.scene.epoch_et
                    got.append(sum(1 for k in ses.scene.bodies if ses.scene.drawn(k, t)))
                rep["counts"][name] = got
            finally:
                if s is not src:
                    D.release_source(s)
        want = {"sat_off_plu_off": 10, "sat_off_plu_on": 12, "sat_on_plu_off": 29, "sat_on_plu_on": 31}
        rep["checks"]["counts"] = all(set(v) == {want[k]} for k, v in rep["counts"].items())
    except SystemExit:
        pass
    finally:
        D.release_source(src)
    rep["result"] = "PASS" if rep["checks"] and all(rep["checks"].values()) else "FAIL"
    Path(a.out).write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"result": rep["result"], "checks": rep["checks"], "counts": rep["counts"]}, ensure_ascii=False))
    return 0 if rep["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
