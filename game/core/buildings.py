"""Canonical building registry, key normalization, and construction cost/material specs."""

from __future__ import annotations

from dataclasses import dataclass

from game.core.constants import (
    GOOD_BASE_PRICES,
    GOOD_CODE_BY_ID,
    GOOD_DISPLAY_NAMES,
    GOOD_ID_BY_CODE,
    MARKET_GOOD_COUNT,
    STOCKPILE_COUNT,
    STOCKPILE_OFFSET,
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


def good_has_source(gid: int, bldg_out_good_ids, region_stockpile, in_transit) -> bool:
    """Whether this good exists anywhere in the game now: a building whose method makes it (closed or empty ones count,
    they can reopen), a regional stockpile, or cargo under way (``in_transit``: good ids).

    A fact about this week, not a ban and not an era rule: the answer turns by itself once a source appears.
    """
    if bool((bldg_out_good_ids == gid).any()) or gid in in_transit:
        return True
    slot = gid - STOCKPILE_OFFSET
    return 0 <= slot < STOCKPILE_COUNT and bool((region_stockpile[:, slot] > 0.0).any())


def material_without_source(spec: BuildingConstructionSpec, has_source) -> int | None:
    """First material (lowest good id) of the project that ``has_source(gid)`` cannot find, or None.

    Such a project takes its deposit, never moves and holds construction capacity. The engine refuses the order before
    any money moves and the AI does not propose it; projects already in the queue are left as they are.
    """
    for gid in sorted(spec.materials):
        if spec.materials[gid] > 0.0 and not has_source(gid):
            return gid
    return None


MATERIAL_NO_SOURCE = "MATERIAL_NO_SOURCE"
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


def material_reject_code(gid: int) -> str:
    return f"{MATERIAL_NO_SOURCE}:{GOOD_CODE_BY_ID[gid]}"


def build_reject_text(reason: str) -> str:
    """Korean text of a refused construction order (unknown reasons stay as they are)."""
    head, _, code = str(reason).partition(":")
    if head == MATERIAL_NO_SOURCE and code:
        return (f"지금 '{GOOD_DISPLAY_NAMES.get(code, code)}' 구할 곳 없음"  # first: a narrow status line cuts the end
                "(만드는 시설·재고·운송 중인 물량이 모두 없음). 공사비는 나가지 않았습니다")
    return BUILD_REJECT_REASON_TEXT.get(str(reason), str(reason))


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
