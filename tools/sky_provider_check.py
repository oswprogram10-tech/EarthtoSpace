"""Developer entry point for the dated sky provider (game/sky). No network; no screen.

Prints the sky at the real game start dates (1836, 1957, 2035, week 0) and at the end of 2100, then compares
with the stored JPL Horizons fixtures (tests/data/sky/horizons_vectors.json) and, when ``spiceypy`` is installed
(dev oracle only), with SPICE itself.

    python tools/sky_provider_check.py --kernels <dir>      (or set EARTHTOSPACE_SKY_KERNEL_DIR)
    python tools/sky_provider_check.py --kernels <dir> --json out.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.sky import contract as C  # noqa: E402
from game.sky.provider import BODIES, SkyDataUnavailable, SkyProvider  # noqa: E402
from game.sky.timescale import (REFERENCE_POLICY, instant_from_game_week,  # noqa: E402
                                instant_from_tdb_calendar, instant_from_tt_calendar, last_week_on_or_before,
                                week_of_hud_label)

FIXTURE = ROOT / "tests" / "data" / "sky" / "horizons_vectors.json"
HZ_KEYS = {"10": "sun", "199": "mercury", "299": "venus", "399": "earth", "301": "moon", "3": "emb",
           "4": "mars_bary", "5": "jupiter_bary", "6": "saturn_bary", "7": "uranus_bary", "8": "neptune_bary"}


def helio_ecl_lon_lat(pv: SkyProvider, body: str, t) -> tuple[float, float, float]:
    p = C.ICRF_TO_ECLIPJ2000 @ (pv.state(body, t, "sun")[0])
    r = float(np.linalg.norm(p))
    return math.degrees(math.atan2(p[1], p[0])) % 360.0, math.degrees(math.asin(p[2] / r)), r / C.AU_KM


def moon_elongation_deg(pv: SkyProvider, t) -> float:
    """Sun-Earth-Moon angle: 0 = new moon, 180 = full moon (geocentric, geometric)."""
    m = pv.state("moon", t, "earth")[0]
    s = pv.state("sun", t, "earth")[0]
    return math.degrees(math.acos(float(np.dot(m, s) / np.linalg.norm(m) / np.linalg.norm(s))))


def sky_instants():
    out = [(f"{sy} W01 (start, week 0)", instant_from_game_week(sy, 0)) for sy in (1836, 1957, 2035)]
    w = week_of_hud_label(2035, 2100, 1)
    out.append((f"start 2035, HUD 2100 W01 (week {w})", instant_from_game_week(2035, w)))
    for sy in (1836, 1957, 2035):
        w = last_week_on_or_before(sy, 2100, 12, 31.0)
        out.append((f"start {sy}, last week by 2100-12-31 (week {w})", instant_from_game_week(sy, w)))
    return out


def describe(pv: SkyProvider, label: str, t) -> dict:
    snap = pv.snapshot(t)
    row = {"label": label, "tdb": t.iso_tdb(), "tt": t.iso_tt(), "et_tdb_s": t.et, "delta_t_s": round(t.delta_t_s, 3),
           "moon_elongation_deg": moon_elongation_deg(pv, t), "moon_libration_lon_lat_deg": pv.moon_libration(t),
           "bodies": {}}
    for k, b in snap.bodies.items():
        d = {"pos_km": b.position_km.tolist(), "center_kind": b.center_kind,
             "irradiance_w_m2": b.irradiance_w_m2, "flattening": b.flattening}
        if k != "sun":
            lon, lat, r = helio_ecl_lon_lat(pv, k, t)
            d.update(helio_ecl_lon_deg=lon, helio_ecl_lat_deg=lat, r_au=r)
        row["bodies"][k] = d
    return row


def compare_horizons(pv: SkyProvider) -> dict:
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    out = {}
    for tgt, rows in doc["ssb_states"].items():
        dp = dv = 0.0
        by_jd = {r[0]: r for r in rows}  # Horizons sorts the time list
        for ins in doc["instants"]:
            r = by_jd[ins["jd_tdb"]]
            p, v = pv.state(HZ_KEYS[tgt], ins["et_tdb_s"])
            dp = max(dp, float(np.linalg.norm(p - np.array(r[1:4]))))
            dv = max(dv, float(np.linalg.norm(v - np.array(r[4:7]))))
        out[tgt] = {"max_pos_km": dp, "max_vel_km_s": dv}
    for key, rows in doc.get("relative_states", {}).items():
        tgt, ctr = key.split("@")
        names = {"301": "moon", "399": "earth"}
        by_jd = {r[0]: r for r in rows}
        dp = max(float(np.linalg.norm(pv.state(names[tgt], ins["et_tdb_s"], names[ctr])[0] - np.array(by_jd[ins["jd_tdb"]][1:4])))
                 for ins in doc["instants"])
        out[key] = {"max_pos_km": dp, "max_pos_m": dp * 1000.0}
    return out


def compare_spice(pv: SkyProvider, kdir: Path) -> dict | None:
    try:
        import spiceypy as sp
    except ImportError:
        return None
    for f in ("naif0012.tls", "pck00011.tpc", "de440.bsp", "moon_pa_de440_200625.bpc", "moon_de440_250416.tf"):
        sp.furnsh(str(kdir / f))
    ets = np.linspace(pv._et(instant_from_game_week(1836, 0)), pv._et(instant_from_tdb_calendar(2100, 12, 31.0)), 200)
    pos = 0.0
    for et in ets:
        for k, b in BODIES.items():
            s, _ = sp.spkgeo(b.spk_id, float(et), "J2000", 0)
            pos = max(pos, float(np.abs(pv.state(k, float(et))[0] - s[:3]).max()))
    frames = {}
    for k in BODIES:
        if k in ("earth", "moon"):
            continue
        frames[k] = max(float(np.abs(pv.icrf_to_body(k, float(et)) - sp.pxform("J2000", f"IAU_{k.upper()}", float(et))).max())
                        for et in ets)
    me = max(float(np.abs(pv.icrf_to_body("moon", float(et)) - sp.pxform("J2000", "MOON_ME_DE440_ME421", float(et))).max())
             for et in ets)
    out = {"spk_max_abs_km": pos, "iau_frame_max_abs": frames, "moon_me_max_abs": me}
    itrf = kdir / "earth_1962_260806_2126_combined.bpc"
    if itrf.is_file() and (kdir / "earth_assoc_itrf93.tf").is_file():
        sp.furnsh(str(itrf))
        sp.furnsh(str(kdir / "earth_assoc_itrf93.tf"))
        pt = SkyProvider(kdir, earth_policy="iau_tdb", verify="none")
        rows = []
        for y in (1962, 1980, 2000, 2020, 2026, 2035, 2060, 2100):
            t = instant_from_tt_calendar(y, 7 if y == 1962 else 1, 1.0)
            ref = sp.pxform("J2000", "ITRF93", t.et)
            ang = lambda m: math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(m @ ref.T) - 1) / 2))))  # noqa: E731
            rows.append({"year": y, "gmst_ut_policy_deg": ang(pv.icrf_to_body("earth", t)),
                         "iau_tdb_policy_deg": ang(pt.icrf_to_body("earth", t)),
                         "itrf93_kind": "measured EOP" if y <= 2026 else "NAIF long-term prediction"})
        out["earth_vs_itrf93"] = rows
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kernels", default=None, help="kernel directory (default: EARTHTOSPACE_SKY_KERNEL_DIR)")
    ap.add_argument("--verify", default="sha256", choices=("none", "size", "sha256"))
    ap.add_argument("--json", default=None, help="write the full result as JSON here")
    a = ap.parse_args()
    try:
        pv = SkyProvider(a.kernels, verify=a.verify)
    except SkyDataUnavailable as e:
        print(f"SKY DATA UNAVAILABLE: {e}")
        print("The game does not download anything; the dated sky stays off without local kernels.")
        return 2
    result = {"kernel_dir": str(pv.kernel_dir), "earth_policy": pv.earth_policy.value, "instants": []}
    print(f"kernels: {pv.kernel_dir}  (verify={a.verify}, Earth spin policy={pv.earth_policy.value})")
    print(f"time: {REFERENCE_POLICY}")
    for label, t in sky_instants():
        row = describe(pv, label, t)
        result["instants"].append(row)
        print(f"\n== {label}: {row['tdb']}  ET={t.et:.3f} s  DeltaT={t.delta_t_s:.1f} s")
        print(f"   Moon elongation {row['moon_elongation_deg']:6.1f} deg   libration lon/lat "
              f"{row['moon_libration_lon_lat_deg'][0]:+.2f}/{row['moon_libration_lon_lat_deg'][1]:+.2f} deg")
        for k, d in row["bodies"].items():
            if k == "sun":
                continue
            print(f"   {k:8s} helio ecl lon {d['helio_ecl_lon_deg']:7.2f}  lat {d['helio_ecl_lat_deg']:+6.2f}  "
                  f"r {d['r_au']:8.4f} au  E {d['irradiance_w_m2']:8.2f} W/m2  [{d['center_kind']}]")
    hz = compare_horizons(pv)
    result["horizons"] = hz
    print("\nvs JPL Horizons (DE441, geometric, stored fixtures):")
    for k, v in hz.items():
        if "max_vel_km_s" in v:
            print(f"   {k:>7s}  max |dr| {v['max_pos_km']:.2e} km ({v['max_pos_km'] * 1000:.2f} m)   max |dv| {v['max_vel_km_s']:.1e} km/s")
        else:
            print(f"   {k:>7s}  max |dr| {v['max_pos_m']:.2f} m (Moon relative to Earth)")
    sp_res = compare_spice(pv, pv.kernel_dir)
    result["spice"] = sp_res
    if sp_res is None:
        print("\nspiceypy not installed: SPICE comparison skipped (미검증 in this run)")
    else:
        print(f"\nvs SPICE: SPK max {sp_res['spk_max_abs_km']:.2e} km; Moon ME max matrix diff {sp_res['moon_me_max_abs']:.1e}")
        print("   IAU frames max matrix diff: " + ", ".join(f"{k} {v:.1e}" for k, v in sp_res["iau_frame_max_abs"].items()))
        for r in sp_res.get("earth_vs_itrf93", []):
            print(f"   Earth {r['year']}: GMST/UT (default) {r['gmst_ut_policy_deg']:.4f} deg, IAU/TDB {r['iau_tdb_policy_deg']:.4f} deg "
                  f"vs ITRF93 ({r['itrf93_kind']})")
    if a.json:
        Path(a.json).write_text(json.dumps(result, indent=1, default=float) + "\n", encoding="utf-8")
        print(f"\nwrote {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
