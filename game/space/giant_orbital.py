"""ETS-M5B-GIANT-R2: civilian stations in orbit around Jupiter, Saturn, Uranus and Neptune (candidate, OFF).

Only what is different about the four giants lives here: their catalogue and one ``WorldAdapter`` for the shared rules of
``game.space.frontier`` (branch m5b/solid-world-expansion-r1). Survey, founding, staffing, cargo, crews, saves and the
answer to every open question are those shared rules; this module founds nothing, writes no state, registers nothing in a
process-wide table and has no save format. R1 (066528f) had copies of these and all its defects came from the copies.

Until a world is founded there is no region for it (design 4.4: an undeveloped body is catalogue and survey state only).

The shared module must know what an orbit is (``SHARED_REQUEST``). On a core that does not, ``world_adapter`` refuses
instead of passing the planets off as solid ground.

Approved scope (docs/design/master_design_v4.1.md 4.4, 4.5, 9.5, 9.6): stations made of the existing modules. No ground, no
province, no floating atmospheric facility (6.6 has their names only: no recipe, cost or place to build them).
"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

from game.core import constants as K

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "space" / "giant_orbital_sites.json"
SCHEMA = "ets.m5b.giant_orbits/2"
KIND = "giant_orbit"
BODIES = ("jupiter_orbit", "saturn_orbit", "uranus_orbit", "neptune_orbit")
PLOTS = ("building.radiator_array", "building.space_reactor", "building.life_support_plant", "building.space_hab_module",
         "building.radiation_shield_dome")
# Named in the design before a station may stand there; the shared policy ("conditions") has to call each one settled.
CONDITIONS = {
    "outer_moon_hub": "외곽 위성(칼리스토·타이탄 등)의 보급·정제 거점을 먼저 지어야 하는지와 그 판정 기준(기획서 9.5, 1단계)",
    "orbital_technology": "궤도 개발의 '가설적 기술 조건'(기획서 9.6)이 어떤 기술인지",
    "station_orbit": "정거장이 도는 궤도(행성 중력권 진입 비용과 방사선이 달라짐)",
    "active_magnetic_shielding": "목성의 능동 자기장 차폐(기획서 9.5, 대기 채집 단계에 적힘). 궤도에도 필요한지 미정, 기술·시설 없음",
}
SHARED_REQUEST = "docs/m5b_giant_orbit_shared_request.patch"

_ROW = {"body_id": str, "name_ko": str, "parent_id": str, "body_class": str, "design_era": int, "design_uncrewed": bool,
        "design_conditions": list, "gravity_g": float, "sun_distance_au": float, "solar_flux": float, "leg_from_leo": dict}
_LEG = {"delta_v_km_s": float, "transit_weeks": int, "synodic_weeks": int, "window_offset": int}


class GiantOrbitalError(ValueError):
    """The catalogue is not acceptable, or the shared rules of this game do not know orbits yet."""


def _typed(row, want: dict) -> bool:
    return isinstance(row, dict) and set(row) == set(want) and all(type(row[k]) is t for k, t in want.items())


def load_catalog(path: str | Path = DATA_PATH) -> tuple[dict, ...]:
    """The four rows. Anything else is refused: another key (an owner, a stock, people), a missing or a wrong value."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = raw["bodies"]
        if raw["schema"] != SCHEMA or tuple(r["body_id"] for r in rows) != BODIES:
            raise GiantOrbitalError("거대 행성 궤도 자료는 목성·토성·천왕성·해왕성 네 줄이어야 합니다")
        for r in rows:
            leg = r["leg_from_leo"]
            if not _typed(r, _ROW) or not _typed(leg, _LEG) or r["body_class"] != "giant_orbit" or r["gravity_g"] != 0.0 \
                    or r["body_id"] != r["parent_id"] + "_orbit" or not 1.0 < r["sun_distance_au"] < 100.0 \
                    or not 0.0 < r["solar_flux"] < 1.0 or not 0.0 < leg["delta_v_km_s"] < 100.0 \
                    or not (leg["transit_weeks"] > 0 and 0 <= leg["window_offset"] < leg["synodic_weeks"]) \
                    or not r["design_conditions"] or not set(r["design_conditions"]) <= set(CONDITIONS):
                raise GiantOrbitalError(f"{r['body_id']}: 거대 행성 궤도 자료의 항목이나 값이 맞지 않습니다")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, GiantOrbitalError):
            raise
        raise GiantOrbitalError(f"거대 행성 궤도 자료를 읽을 수 없습니다 ({type(exc).__name__}: {exc})") from exc
    return tuple(rows)


def world_adapter():
    """The line ``frontier.adapters()`` adds for this family."""
    try:
        from game.space.frontier import WorldAdapter
    except ImportError as exc:
        raise GiantOrbitalError("공용 개척 규칙(game.space.frontier)이 이 게임에 없습니다") from exc
    if "orbit" not in {f.name for f in fields(WorldAdapter)}:
        raise GiantOrbitalError(f"공용 개척 규칙이 궤도 거점을 아직 모릅니다({SHARED_REQUEST})")
    load_catalog()
    return WorldAdapter(kind=KIND, catalog=DATA_PATH, solid=False, plots=PLOTS, orbit=True)


def orbit_errors(state) -> list[str]:
    """What is wrong with the founded giant stations of a game against the shared contract (empty = fine). Reads only."""
    from game.space import frontier as F
    from game.space import settlement as S

    out = []
    for body in F.site_bodies(state):
        if body not in BODIES:
            continue
        r = F.site_region(state, body)
        bs = S._site_buildings(state, r)
        uid = int(state.m5b_frontier["sites"][body]["site_uid"])
        people = S.residents(state, r)
        for key, ok in (
                ("UID", int(state.region_uid[r]) == uid and int((state.region_uid == uid).sum()) == 1),
                ("NODE_TYPE", int(state.region_node_type[r]) == K.NODE_TYPE_ORBITAL_STATION),
                ("LAYER", int(state.region_layer[r]) == K.LAYER_DEEP_SPACE),
                # the engine's "open air, Earth rules" switch, not the planet's atmosphere: never 1 for an orbit
                ("OPEN_AIR", int(state.region_has_atmosphere[r]) == 0),
                ("PROVINCE", not (state.province_region_id == r).any()),
                ("PLOTS", sorted(state.bldg_idx_to_key[b] for b in bs) == sorted(PLOTS)),
                ("STAFF", int(state.bldg_employed_by_prof[bs].sum()) <= people),
                ("WAGES", people > 0 or float(state.bldg_wages_paid[bs].sum()) == 0.0)):
            if not ok:
                out.append(f"{body}: {key}")
    return out
