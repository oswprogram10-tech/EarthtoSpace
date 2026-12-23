"""ETS-M5B-SOLID-WORLD-EXPANSION-R1: build data/m5b/solid_worlds.json (the 31 map-only solid bodies) from public JPL
numbers, and check that the shipped file still equals this formula.

    .venv\\Scripts\\python tools/m5b_solid_catalog.py --check
    .venv\\Scripts\\python tools/m5b_solid_catalog.py --write

Only physical facts and what follows from them: gravity, sunlight, and the least-energy (Hohmann) trip from low Earth
orbit. Nothing here is a game balance number: cargo capacity, store sizes, rights, missions and resources are policy and
live, unanswered, in data/m5b/solid_worlds_policy.json.

Sources (read 2026-12-23): JPL Horizons osculating ecliptic elements at 2035-01-01 TDB (heliocentric for planets as system
barycentres and for asteroids and dwarf planets, planetocentric semi-major axis for moons); JPL SSD "Planetary Satellite
Physical Parameters" and "Planetary Physical Parameters" (GM or mass); Horizons small-body GM. Radii: the repository's
own assets/bodies/body_asset_ids.json.

Simplifications, stated so nobody takes them for more: circular coplanar orbits, no propulsion technology, no gravity
assist, no aerobraking, arrival on the surface from a hyperbolic approach.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "m5b" / "solid_worlds.json"
IDS = ROOT / "assets" / "bodies" / "body_asset_ids.json"
AU_KM = 149597870.7
GM_SUN = 132712440041.279  # km^3/s^2 (DE440)
G_KM = 6.67430e-20  # km^3/(kg s^2)
G0 = 9.80665
LEO_KM = 400.0  # parking orbit height for the departure burn
GM_EARTH, R_EARTH = 398600.436, 6378.1366

# heliocentric: semi-major axis (au), sidereal period (d), mean longitude at 2035-01-01 (deg)
HELIO = {
    "earth": (1.0000, 365.256, 101.0), "mercury": (0.3871, 87.97, 10.8), "venus": (0.7233, 224.70, 144.4),
    "mars": (1.5238, 686.98, 214.9), "jupiter": (5.2024, 4332.04, 16.6), "saturn": (9.5470, 10773.05, 117.8),
    "uranus": (19.2470, 30841.31, 103.0), "neptune": (30.2674, 60820.39, 21.4), "pluto": (39.5598, 90882.21, 290.0),
    "pallas": (2.7686, 1682.67, 327.5), "hygiea": (3.1460, 2038.13, 319.9), "vesta": (2.3607, 1324.79, 106.2),
    "ryugu": (1.1927, 475.77, 17.4), "apophis": (1.1030, 423.13, 200.8), "haumea": (42.9302, 102740.91, 237.0),
    "makemake": (45.3213, 111442.84, 196.6), "eris": (68.1188, 205352.10, 43.7),
}
# window cycles design 9.5 states in so many words ("about 112 / 83 / 72 / 57 weeks"); the formula gives 111 / 83 / 72 / 57
DESIGN_SYNODIC_WEEKS = {"mars": 112, "venus": 83, "vesta": 72, "jupiter": 57}
GM_PARENT = {"mars": 42828.37362, "jupiter": 126686531.9, "saturn": 37931206.23, "uranus": 5793951.3,
             "neptune": 6835099.97, "pluto": 869.3}

# body: (parent, class, GM km^3/s^2 or None, orbit about the parent in km or 0, era of design 9.6, role of design 9.6)
_M = "moon"
BODIES = {
    "mercury": ("sun", "planet", 22031.86855, 0, 5, "극지·태양광·금속"),
    "venus": ("sun", "planet", 324858.592, 0, 5, "상층대기 부유 시설, 후기 무인 표면 개발 후보"),
    "phobos": ("mars", _M, 0.0007087, 9376, 5, "화성 근접 물류·정비"),
    "deimos": ("mars", _M, 0.0000962, 23458, 5, "화성권 외곽 중계·보급"),
    "vesta": ("sun", "asteroid", 17.28828, 0, 5, "규산염·중공업"),
    "pallas": ("sun", "asteroid", 13.63, 0, 5, "고경사 궤도·산업"),
    "hygiea": ("sun", "asteroid", 7.0, 0, 5, "탄소질 자원 후보"),
    "ryugu": ("sun", "near_earth", 3.0e-8, 0, 5, "근지구 자원 탐사·무인 채굴"),
    "apophis": ("sun", "near_earth", None, 0, 5, "근지구 탐사·개발"),
    "io": ("jupiter", _M, 5959.91547, 421800, 6, "화산·지열"),
    "europa": ("jupiter", _M, 3202.71210, 671100, 6, "얼음·해양 연구 및 생태 보호"),
    "ganymede": ("jupiter", _M, 9887.83275, 1070400, 6, "거주·행정"),
    "callisto": ("jupiter", _M, 7179.28340, 1882700, 6, "전진 물류·조선"),
    "titan": ("saturn", _M, 8978.13710, 1221900, 6, "화학·거주"),
    "enceladus": ("saturn", _M, 7.21037, 238400, 6, "얼음·플룸 채집"),
    "rhea": ("saturn", _M, 153.94175, 527200, 6, "정제·물류"),
    "iapetus": ("saturn", _M, 120.51511, 3561700, 6, "외곽 중계"),
    "mimas": ("saturn", _M, 2.50349, 186000, 6, "소형 얼음 거점"),
    "tethys": ("saturn", _M, 41.21353, 295000, 6, "얼음 개발"),
    "dione": ("saturn", _M, 73.11607, 377700, 6, "정제·보급"),
    "miranda": ("uranus", _M, 4.3, 129800, 6, "저중력 채굴"),
    "ariel": ("uranus", _M, 83.5, 190900, 6, "얼음 산업"),
    "umbriel": ("uranus", _M, 85.1, 266000, 6, "무인 자원 개발"),
    "titania": ("uranus", _M, 226.9, 436300, 6, "거주·행정"),
    "oberon": ("uranus", _M, 205.3, 583400, 6, "외곽 물류·정비"),
    "triton": ("neptune", _M, 1428.49546, 354800, 6, "극저온 연구·외곽 진출 관문"),
    "pluto": ("sun", "dwarf_planet", 869.3, 0, 6, "외곽 거주·행정"),
    "charon": ("pluto", _M, 106.1, 19600, 6, "물류·정비"),
    "haumea": ("sun", "dwarf_planet", 4006e18 * G_KM, 0, 6, "자전·환경 제약을 고려한 무인 개발"),
    "makemake": ("sun", "dwarf_planet", 3100e18 * G_KM, 0, 6, "극저온 연구·휘발성 물질 개발 후보"),
    "eris": ("sun", "dwarf_planet", 16600e18 * G_KM, 0, 6, "최외곽 자급·장거리 보급 실증"),
}


def _synodic_days(p: float) -> float:
    return 1.0 / abs(1.0 / HELIO["earth"][1] - 1.0 / p)


def leg(body: str) -> dict:
    """The least-energy trip from low Earth orbit to the surface: delta-v (km/s), weeks, launch-window cycle and offset."""
    parent, _cls, gm, orbit_km, _era, _role = BODIES[body]
    a2, p2, l2 = HELIO[body if parent == "sun" else parent]
    _a, p1, l1 = HELIO["earth"]
    r1, r2 = AU_KM, a2 * AU_KM
    at = 0.5 * (r1 + r2)
    v1, v2 = math.sqrt(GM_SUN / r1), math.sqrt(GM_SUN / r2)
    dep = abs(math.sqrt(GM_SUN * (2.0 / r1 - 1.0 / at)) - v1)
    arr = abs(v2 - math.sqrt(GM_SUN * (2.0 / r2 - 1.0 / at)))
    rp = R_EARTH + LEO_KM
    burn1 = math.sqrt(dep ** 2 + 2.0 * GM_EARTH / rp) - math.sqrt(GM_EARTH / rp)
    if parent != "sun":  # fall to the moon's orbit about the planet, then meet the moon there
        gmp = GM_PARENT[parent]
        arr = abs(math.sqrt(arr ** 2 + 2.0 * gmp / orbit_km) - math.sqrt(gmp / orbit_km))
    esc2 = 0.0 if gm is None else 2.0 * gm / _radius_km(body)
    burn2 = math.sqrt(arr ** 2 + esc2)
    days = math.pi * math.sqrt(at ** 3 / GM_SUN) / 86400.0
    # window: Earth must lead or trail the target so that both meet after the trip (first one after week 0)
    n1, n2 = 360.0 / p1, 360.0 / p2
    want = (180.0 - n2 * days) % 360.0  # target's longitude minus Earth's at departure
    now, rate = (l2 - l1) % 360.0, n2 - n1
    wait = ((want - now) % 360.0) / rate if rate > 0.0 else ((now - want) % 360.0) / -rate
    syn = DESIGN_SYNODIC_WEEKS.get(body if parent == "sun" else parent) or max(1, round(_synodic_days(p2) / 7.0))
    return {"delta_v_km_s": round(burn1 + burn2, 2), "transit_weeks": max(1, math.ceil(days / 7.0)),
            "synodic_weeks": syn, "window_offset": round(wait / 7.0) % syn}


def _radius_km(body: str) -> float:
    rows = json.loads(IDS.read_text(encoding="utf-8"))["bodies"]
    return next(float(r["radius_m"]) for r in rows if r["body_id"] == body) / 1000.0


def build() -> dict:
    ids = {r["body_id"]: r for r in json.loads(IDS.read_text(encoding="utf-8"))["bodies"]}
    prov = json.loads((ROOT / "assets/maps/provinces/catalog.json").read_text(encoding="utf-8"))
    surf = json.loads((ROOT / "assets/maps/surfaces.json").read_text(encoding="utf-8"))
    out = []
    for body, (parent, cls, gm, orbit_km, era, role) in BODIES.items():
        r_km = _radius_km(body)
        cat, src = (surf, "assets/maps/surfaces.json") if body in surf else (prov, "assets/maps/provinces/catalog.json")
        a_au = HELIO[body if parent == "sun" else parent][0]
        out.append({
            "body_id": body, "name_ko": ids[body]["name_ko"], "parent_id": parent, "body_class": cls,
            "design_era": era, "design_role_ko": role, "design_uncrewed": "무인" in role,
            "radius_km": round(r_km, 3), "gm_km3_s2": gm,
            "gravity_g": None if gm is None else float(f"{gm * 1000.0 / r_km ** 2 / G0:.4g}"),
            "sun_distance_au": a_au, "solar_flux": float(f"{1.0 / a_au ** 2:.4g}"),
            "surface_map": {"catalog": src, "zones": int(cat[body]["count"]), "sha256": cat[body]["sha256"]},
            "leg_from_leo": leg(body),
        })
    return {"schema": "ets.m5b.solid_worlds/1", "epoch": "2035-01-01",
            "note": "31 solid bodies that so far had only a surface map. Physical facts and the least-energy trip derived "
                    "from them (tools/m5b_solid_catalog.py: sources, formula, simplifications). No game balance number, no "
                    "owner, no resource, no facility.",
            "bodies": out}


def text(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    t = text(build())
    if a.write:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(t, encoding="utf-8", newline="\n")
    same = OUT.exists() and OUT.read_text(encoding="utf-8") == t
    print(f"{OUT.name}: {'same as the formula' if same else 'DIFFERENT'} ({len(BODIES)} bodies)")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
