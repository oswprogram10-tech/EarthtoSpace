"""Canonical building registry, key normalization, and construction cost/material specs."""

from __future__ import annotations

from dataclasses import dataclass

from game.core.constants import (
    GOOD_BASE_PRICES,
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    GOOD_ID_BY_CODE,
    MARKET_GOOD_COUNT,
)


@dataclass(frozen=True, slots=True)
class BuildingConstructionSpec:
    """Construction requirements and canonical metadata for one building type."""

    canonical_key: str
    required_points: float
    min_weeks: int
    cash_cost: float
    materials: dict[int, float]
    space_only: bool = False
    earth_only: bool = False
    required_tech_idx: int = -1
    ai_buildable: bool = True


# Map every legacy M1 short key and scenario M2/M3 key onto one canonical `building.*` ID
_KEY_TO_CANONICAL: dict[str, str] = {
    # Farm
    "grain_farm": "building.earth_farm",
    "building.earth_farm": "building.earth_farm",
    # Mine
    "earth_mine": "building.earth_mine",
    "building.earth_mine": "building.earth_mine",
    # Steel mill
    "steel_mill": "building.earth_steel_mill",
    "building.earth_steel_mill": "building.earth_steel_mill",
    # Hi-tech / semiconductors / consumer works
    "alloy_semiconductor_fab": "building.earth_hitech_fab",
    "earth_consumer_works": "building.earth_hitech_fab",
    "building.earth_hitech_fab": "building.earth_hitech_fab",
    # Earth power
    "earth_power_plant": "building.earth_power_plant",
    "building.earth_power_plant": "building.earth_power_plant",
    # Spaceport
    "earth_spaceport": "building.spaceport",
    "building.spaceport": "building.spaceport",
    # Construction sector
    "building.construction_sector": "building.construction_sector",
    # Civic services
    "earth_civic_services": "building.earth_civic_services",
    "building.earth_civic_services": "building.earth_civic_services",
    # Space life support
    "life_support": "building.life_support_plant",
    "building.life_support_plant": "building.life_support_plant",
    # Radiator
    "radiator": "building.radiator_array",
    "building.radiator_array": "building.radiator_array",
    # Space power / solar / reactor
    "solar_array": "building.space_reactor",
    "space_reactor": "building.space_reactor",
    "building.space_reactor": "building.space_reactor",
    # Habitation
    "space_hab_module": "building.space_hab_module",
    "building.space_hab_module": "building.space_hab_module",
    # Shielding
    "radiation_shield_dome": "building.radiation_shield_dome",
    "building.radiation_shield_dome": "building.radiation_shield_dome",
    # Space ISRU / Asteroid mining
    "space_isru_plant": "building.space_isru_plant",
    "asteroid_metal_mine": "building.space_isru_plant",
    "building.space_isru_plant": "building.space_isru_plant",
    # Hydroponic farm
    "building.hydroponic_farm": "building.hydroponic_farm",
    # Orbital shipyard
    "orbital_shipyard": "building.orbital_shipyard",
    "building.orbital_shipyard": "building.orbital_shipyard",
}

BUILDING_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "life_support": ("building.life_support_plant", "life_support"),
    "building.life_support_plant": ("building.life_support_plant", "life_support"),
    "radiator": ("building.radiator_array", "radiator"),
    "building.radiator_array": ("building.radiator_array", "radiator"),
    "solar_array": ("building.space_reactor", "solar_array", "space_reactor"),
    "space_reactor": ("building.space_reactor", "space_reactor", "solar_array"),
    "building.space_reactor": ("building.space_reactor", "space_reactor", "solar_array"),
    "space_hab_module": ("building.space_hab_module", "space_hab_module"),
    "building.space_hab_module": ("building.space_hab_module", "space_hab_module"),
    "radiation_shield_dome": ("building.radiation_shield_dome", "radiation_shield_dome"),
    "building.radiation_shield_dome": ("building.radiation_shield_dome", "radiation_shield_dome"),
    "space_isru_plant": ("building.space_isru_plant", "space_isru_plant", "asteroid_metal_mine"),
    "asteroid_metal_mine": ("building.space_isru_plant", "asteroid_metal_mine", "space_isru_plant", "building.earth_mine"),
    "building.space_isru_plant": ("building.space_isru_plant", "space_isru_plant", "asteroid_metal_mine"),
    "building.hydroponic_farm": ("building.hydroponic_farm",),
    "orbital_shipyard": ("building.orbital_shipyard", "orbital_shipyard"),
    "building.orbital_shipyard": ("building.orbital_shipyard", "orbital_shipyard"),
    "grain_farm": ("building.earth_farm", "grain_farm"),
    "building.earth_farm": ("building.earth_farm", "grain_farm"),
    "earth_mine": ("building.earth_mine", "earth_mine"),
    "building.earth_mine": ("building.earth_mine", "earth_mine"),
    "steel_mill": ("building.earth_steel_mill", "steel_mill"),
    "building.earth_steel_mill": ("building.earth_steel_mill", "steel_mill"),
    "alloy_semiconductor_fab": ("building.earth_hitech_fab", "alloy_semiconductor_fab", "earth_consumer_works"),
    "building.earth_hitech_fab": ("building.earth_hitech_fab", "alloy_semiconductor_fab", "earth_consumer_works"),
    "earth_consumer_works": ("building.earth_hitech_fab", "earth_consumer_works", "alloy_semiconductor_fab"),
    "earth_power_plant": ("building.earth_power_plant", "earth_power_plant"),
    "building.earth_power_plant": ("building.earth_power_plant", "earth_power_plant"),
    "earth_spaceport": ("building.spaceport", "earth_spaceport"),
    "building.spaceport": ("building.spaceport", "earth_spaceport"),
    "building.construction_sector": ("building.construction_sector",),
    "earth_civic_services": ("earth_civic_services", "building.earth_civic_services"),
    "building.earth_civic_services": ("building.earth_civic_services", "earth_civic_services"),
}


def canonical_building_key(key: str) -> str:
    """Return canonical `building.*` key for any M1 short key or scenario key."""
    return _KEY_TO_CANONICAL.get(key, key)


def candidate_building_keys(key: str) -> tuple[str, ...]:
    """Return ordered lookup candidates matching scenario keys for a requested building key."""
    if key in BUILDING_KEY_ALIASES:
        return BUILDING_KEY_ALIASES[key]
    canon = canonical_building_key(key)
    if canon in BUILDING_KEY_ALIASES:
        return BUILDING_KEY_ALIASES[canon]
    return (key, canon)


_GID_STEEL = GOOD_ID_BY_CODE["goods.steel"]
_GID_ALLOYS = GOOD_ID_BY_CODE["goods.alloys"]
_GID_PROP = GOOD_ID_BY_CODE["goods.propellants"]
_GID_MODULES = GOOD_ID_BY_CODE["goods.spacecraft_modules"]

# TODO(balance): Temporary construction point/time/cash/material parameters where not numerically fixed in P0 Spec 2
BUILDING_CONSTRUCTION_SPECS: dict[str, BuildingConstructionSpec] = {
    "building.earth_farm": BuildingConstructionSpec(
        "building.earth_farm", required_points=120.0, min_weeks=2, cash_cost=800.0,
        materials={_GID_STEEL: 8.0}, earth_only=True,
    ),
    "building.earth_mine": BuildingConstructionSpec(
        "building.earth_mine", required_points=180.0, min_weeks=2, cash_cost=1200.0,
        materials={_GID_STEEL: 12.0}, earth_only=True,
    ),
    "building.earth_steel_mill": BuildingConstructionSpec(
        "building.earth_steel_mill", required_points=240.0, min_weeks=3, cash_cost=1500.0,
        materials={_GID_STEEL: 15.0}, earth_only=True,
    ),
    "building.earth_hitech_fab": BuildingConstructionSpec(
        "building.earth_hitech_fab", required_points=300.0, min_weeks=3, cash_cost=2000.0,
        materials={_GID_STEEL: 12.0, _GID_ALLOYS: 8.0}, earth_only=True,
    ),
    "building.earth_power_plant": BuildingConstructionSpec(
        "building.earth_power_plant", required_points=260.0, min_weeks=3, cash_cost=1800.0,
        materials={_GID_STEEL: 16.0, _GID_ALLOYS: 6.0}, earth_only=True,
    ),
    "building.construction_sector": BuildingConstructionSpec(
        "building.construction_sector", required_points=200.0, min_weeks=2, cash_cost=1400.0,
        materials={_GID_STEEL: 15.0}, earth_only=True,
    ),
    "building.earth_civic_services": BuildingConstructionSpec(
        "building.earth_civic_services", required_points=140.0, min_weeks=2, cash_cost=900.0,
        materials={_GID_STEEL: 8.0}, earth_only=True, ai_buildable=False,
    ),
    "building.spaceport": BuildingConstructionSpec(
        "building.spaceport", required_points=360.0, min_weeks=4, cash_cost=3000.0,
        materials={_GID_STEEL: 20.0, _GID_ALLOYS: 10.0, _GID_PROP: 20.0, _GID_MODULES: 2.0}, earth_only=True,
    ),
    "building.life_support_plant": BuildingConstructionSpec(
        "building.life_support_plant", required_points=200.0, min_weeks=3, cash_cost=2200.0,
        materials={_GID_MODULES: 2.0, _GID_ALLOYS: 6.0, _GID_PROP: 15.0}, space_only=True,
    ),
    "building.radiator_array": BuildingConstructionSpec(
        "building.radiator_array", required_points=150.0, min_weeks=2, cash_cost=1600.0,
        materials={_GID_MODULES: 1.5, _GID_ALLOYS: 5.0, _GID_PROP: 10.0}, space_only=True,
    ),
    "building.space_reactor": BuildingConstructionSpec(
        "building.space_reactor", required_points=240.0, min_weeks=3, cash_cost=2400.0,
        materials={_GID_MODULES: 2.5, _GID_ALLOYS: 8.0, _GID_PROP: 15.0}, space_only=True,
    ),
    "building.space_hab_module": BuildingConstructionSpec(
        "building.space_hab_module", required_points=220.0, min_weeks=3, cash_cost=2000.0,
        materials={_GID_MODULES: 2.0, _GID_ALLOYS: 6.0, _GID_PROP: 12.0}, space_only=True,
    ),
    "building.radiation_shield_dome": BuildingConstructionSpec(
        "building.radiation_shield_dome", required_points=180.0, min_weeks=2, cash_cost=1800.0,
        materials={_GID_MODULES: 1.5, _GID_ALLOYS: 5.0, _GID_PROP: 10.0}, space_only=True,
    ),
    "building.space_isru_plant": BuildingConstructionSpec(
        "building.space_isru_plant", required_points=320.0, min_weeks=4, cash_cost=2800.0,
        materials={_GID_MODULES: 3.0, _GID_ALLOYS: 10.0, _GID_PROP: 20.0}, space_only=True,
    ),
    "building.hydroponic_farm": BuildingConstructionSpec(
        "building.hydroponic_farm", required_points=240.0, min_weeks=3, cash_cost=2100.0,
        materials={_GID_MODULES: 2.0, _GID_ALLOYS: 6.0, _GID_PROP: 12.0}, space_only=True,
    ),
    "building.orbital_shipyard": BuildingConstructionSpec(
        "building.orbital_shipyard", required_points=420.0, min_weeks=5, cash_cost=4000.0,
        materials={_GID_MODULES: 4.0, _GID_ALLOYS: 12.0, _GID_PROP: 25.0}, space_only=True,
    ),
}


def get_construction_spec(module_key: str) -> BuildingConstructionSpec | None:
    """Look up construction cost spec by raw or canonical building key."""
    return BUILDING_CONSTRUCTION_SPECS.get(canonical_building_key(module_key))


# Unlock era of every good used as a construction material: the master design's goods table (6.2, the same rows in
# v4.1 and v4.4). Approved values only; a new material needs its row here (tests/test_m4_construction_era.py).
MATERIAL_UNLOCK_ERA: dict[int, int] = {_GID_STEEL: 1, _GID_ALLOYS: 3, _GID_PROP: 3, _GID_MODULES: 4}
if not {g for s in BUILDING_CONSTRUCTION_SPECS.values() for g in s.materials} <= MATERIAL_UNLOCK_ERA.keys():
    raise RuntimeError("every construction material needs its unlock era")
_LAST_MATERIAL_ERA = max(MATERIAL_UNLOCK_ERA.values())


def material_era_lock(spec: BuildingConstructionSpec, era: int) -> tuple[int, int] | None:
    """(good, its unlock era) of the first material this era does not have yet, or None.

    Such a project can never be supplied: it would keep its deposit and hold construction capacity for good.
    The engine refuses the order before any money moves, and the AI does not propose it.
    """
    if era >= _LAST_MATERIAL_ERA:  # 1957 and later: nothing to look up (the AI asks for every candidate building)
        return None
    for gid in sorted(spec.materials):
        if spec.materials[gid] > 0.0 and MATERIAL_UNLOCK_ERA[gid] > int(era):
            return gid, MATERIAL_UNLOCK_ERA[gid]
    return None


BUILD_REJECT_REASON_TEXT: dict[str, str] = {
    "INVALID_REGION_ID": "없는 지역입니다",
    "UNAUTHORIZED_REGION": "우리 나라 지역이 아닙니다",
    "CONSTRUCTION_PAUSED": "건설이 일시 중지되어 있습니다",
    "UNKNOWN_BUILDING_TYPE": "알 수 없는 건물입니다",
    "SPACE_ONLY_MODULE": "우주 거점에만 지을 수 있습니다",
    "EARTH_ONLY_MODULE": "지구에만 지을 수 있습니다",
    "TECH_LOCKED": "필요한 기술이 없습니다",
    "BUILDING_NOT_FOUND": "이 지역에는 이 시설이 없습니다. 지금은 이미 있는 시설만 증설할 수 있습니다",
    "BUILDING_BANKRUPT": "파산한 시설입니다",
    "INSUFFICIENT_TREASURY": "국고가 부족합니다",
}
MATERIAL_ERA_LOCKED = "MATERIAL_ERA_LOCKED"


def build_reject_text(reason: str) -> str:
    """Korean text of a refused construction order (unknown reasons stay as they are)."""
    parts = str(reason).split(":")
    if parts[0] == MATERIAL_ERA_LOCKED and len(parts) == 3:
        return (f"건설에 필요한 '{GOOD_DISPLAY_NAMES.get(parts[1], parts[1])}' 재화는 Era {parts[2]}부터 나옵니다. "
                "지금 시대에는 증설할 수 없습니다")
    return BUILD_REJECT_REASON_TEXT.get(str(reason), str(reason))


_STALL_TEXT = {"PAUSED": "건설 일시 중지", "INSUFFICIENT_ESCROW": "공사비 부족", "NO_MATERIALS": "자재 부족"}


def projects_waiting_for_capacity(queue: list[dict], country_id: int, capacity: float, paused: bool) -> set[int]:
    """Queue ids of one country's projects that earlier ones leave no construction capacity (the engine hands it out
    in this order). They buy nothing yet, and the engine still records a missing material for them."""
    left, waiting = float(capacity), set()
    mine = [q for q in queue if int(q["country_id"]) == country_id]
    for q in sorted(mine, key=lambda x: (int(x.get("priority_slot", 1)), int(x.get("queue_id", 0)))):
        if paused and int(q.get("priority_slot", 1)) > 0:
            continue
        need = max(0.0, float(q["required_points"]) - float(q["points_done"]))
        if need > 1e-6 and left <= 0.0:
            waiting.add(int(q.get("queue_id", 0)))
        left = max(0.0, left - need)
    return waiting


def construction_note(projects: list[dict], spec: BuildingConstructionSpec | None, era: int,
                      waiting: set[int] = frozenset()) -> str:
    """What the player should know about one building's expansion ("" = nothing): the orders waiting in the queue,
    their progress and the last recorded reason they stand still, and whether this era can supply it at all."""
    lock = "" if spec is None else (material_era_reject(spec, era) or "")
    lines = []
    for q in projects:
        why = str(q.get("stalled_reason", ""))
        if int(q.get("queue_id", -1)) in waiting:
            why = "앞선 공사가 건설 능력을 모두 쓰는 중"
        elif why.startswith("MISSING_"):
            code = why[len("MISSING_"):]
            why = f"'{GOOD_DISPLAY_NAMES.get(code, code)}' 재화 부족"
        why = _STALL_TEXT.get(why, why)
        pct = 100.0 * float(q["points_done"]) / max(1e-9, float(q["required_points"]))
        lines.append(f"증설 공사 {min(100.0, pct):.0f}%" + (f" — 멈춤: {why}" if why else ""))
    if lock:
        lines.append(("이 공사는 끝날 수 없습니다. " if projects else "") + build_reject_text(lock))
    return "\n".join(lines)


def material_era_reject(spec: BuildingConstructionSpec, era: int) -> str | None:
    lock = material_era_lock(spec, era)
    return None if lock is None else f"{MATERIAL_ERA_LOCKED}:{GOOD_CODE_BY_ID[lock[0]]}:{lock[1]}"


def estimate_construction_deposit(spec: BuildingConstructionSpec, market_prices=None) -> float:
    """Compute required upfront construction escrow covering base service fee + local market materials."""
    mat_est = 0.0
    n_p = len(market_prices) if market_prices is not None else 0
    for gid, qty in spec.materials.items():
        if 0 <= gid < MARKET_GOOD_COUNT:
            if market_prices is not None and gid < n_p:
                p_m = float(market_prices[gid])
            else:
                p_m = float(GOOD_BASE_PRICES[gid])
            mat_est += float(qty) * max(1.0, p_m)
    return max(float(spec.cash_cost), mat_est * 1.10 + 0.25 * float(spec.cash_cost))
