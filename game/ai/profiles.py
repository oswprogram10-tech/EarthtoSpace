"""Static M2 Great Power strategy profiles, module/PM/tech/law/mission catalogs (P0 Spec 2 & 3)."""

from __future__ import annotations

from dataclasses import dataclass

from game.core.buildings import canonical_building_key
from game.core.constants import (
    GOOD_ID_BY_CODE,
    PROF_CLERK,
    PROF_ENGINEER,
    PROF_FARMER,
    PROF_LABORER,
    PROF_MACHINIST,
    PROF_MINER,
    TIER_INDUSTRY,
    TIER_LIFE_SUPPORT,
    TIER_POWER,
    TIER_RADIATOR,
)


@dataclass(frozen=True, slots=True)
class CountryAIProfile:
    """Country strategic track and module multiplier weights."""

    code: str
    track_weights: dict[str, float]
    module_weights: dict[str, float]
    # Week offset of the 4-week mission review. Countries with the same profile still review in the same
    # week (identical nations must tie, P0-05); different national programmes do not all launch on the
    # same week (HANDOFF §2 #4, #5: 1957 first_satellite was won by 4 countries in week 13).
    mission_cadence_offset: int = 0  # TODO(balance)


DEFAULT_PROFILE = CountryAIProfile(
    code="DEFAULT",
    track_weights={"LAUNCH": 1.0, "INDUSTRY": 1.0, "COMPUTE": 1.0, "ENERGY": 1.0, "SPACE_OPS": 1.0},
    module_weights={},
)

# P0 Spec 3 §3.4: 6 Great Powers (+ 1957 SOV) with 1.2x - 1.4x specialized strategic weights
GREAT_POWER_PROFILES: dict[str, CountryAIProfile] = {
    "USA": CountryAIProfile(
        code="USA",
        mission_cadence_offset=0,  # TODO(balance)
        track_weights={"LAUNCH": 1.3, "INDUSTRY": 1.2, "COMPUTE": 1.2, "ENERGY": 1.1, "SPACE_OPS": 1.3},
        module_weights={
            "building.orbital_shipyard": 1.3, "building.spaceport": 1.3, "building.earth_hitech_fab": 1.2,
            "orbital_shipyard": 1.3, "earth_spaceport": 1.3, "alloy_semiconductor_fab": 1.2,
        },
    ),
    "SOV": CountryAIProfile(
        code="SOV",
        mission_cadence_offset=2,  # TODO(balance)
        track_weights={"LAUNCH": 1.4, "INDUSTRY": 1.2, "COMPUTE": 1.1, "ENERGY": 1.2, "SPACE_OPS": 1.3},
        module_weights={
            "building.spaceport": 1.4, "building.earth_steel_mill": 1.3, "building.space_reactor": 1.3,
        },
    ),
    "CHI": CountryAIProfile(
        code="CHI",
        mission_cadence_offset=1,  # TODO(balance)
        track_weights={"LAUNCH": 1.2, "INDUSTRY": 1.3, "COMPUTE": 1.1, "ENERGY": 1.3, "SPACE_OPS": 1.2},
        module_weights={
            "building.earth_steel_mill": 1.3, "building.space_reactor": 1.3, "building.earth_power_plant": 1.3,
            "steel_mill": 1.3, "solar_array": 1.3, "space_reactor": 1.3, "earth_power_plant": 1.3,
        },
    ),
    "EUR": CountryAIProfile(
        code="EUR",
        mission_cadence_offset=3,  # TODO(balance)
        track_weights={"LAUNCH": 1.2, "INDUSTRY": 1.1, "COMPUTE": 1.3, "ENERGY": 1.2, "SPACE_OPS": 1.3},
        module_weights={
            "building.earth_hitech_fab": 1.3, "building.spaceport": 1.3, "building.life_support_plant": 1.2,
            "alloy_semiconductor_fab": 1.3, "earth_spaceport": 1.3, "life_support": 1.2,
        },
    ),
    "INI": CountryAIProfile(
        code="INI",
        mission_cadence_offset=2,  # TODO(balance)
        track_weights={"LAUNCH": 1.2, "INDUSTRY": 1.2, "COMPUTE": 1.1, "ENERGY": 1.1, "SPACE_OPS": 1.2},
        module_weights={
            "building.spaceport": 1.2, "building.earth_steel_mill": 1.2, "building.space_isru_plant": 1.2,
            "earth_spaceport": 1.2, "steel_mill": 1.2, "asteroid_metal_mine": 1.2, "space_isru_plant": 1.2,
        },
    ),
    "BRZ": CountryAIProfile(
        code="BRZ",
        mission_cadence_offset=3,  # TODO(balance)
        track_weights={"LAUNCH": 1.4, "INDUSTRY": 1.1, "COMPUTE": 1.0, "ENERGY": 1.2, "SPACE_OPS": 1.1},
        module_weights={
            "building.spaceport": 1.4, "building.earth_mine": 1.4, "building.earth_farm": 1.4,
            "earth_spaceport": 1.4, "earth_mine": 1.4, "grain_farm": 1.4,
        },
    ),
    "IDN": CountryAIProfile(
        code="IDN",
        mission_cadence_offset=1,  # TODO(balance)
        track_weights={"LAUNCH": 1.4, "INDUSTRY": 1.1, "COMPUTE": 1.1, "ENERGY": 1.2, "SPACE_OPS": 1.3},
        module_weights={
            "building.spaceport": 1.4, "building.earth_mine": 1.4, "building.space_isru_plant": 1.4,
            "earth_spaceport": 1.4, "earth_mine": 1.4, "space_isru_plant": 1.4,
        },
    ),
}


# TODO(balance): preferred 2035 mission order per country (HANDOFF #4). The 2035 missions have no
# prerequisites on each other, and with one shared catalog order every country that could pay flew the
# same sequence in lockstep (top three finishing each mission 4 weeks apart in the same order). Countries
# without an entry use the catalog order, so identical countries still tie (P0-05).
MISSION_PREFERENCES: dict[str, tuple[str, ...]] = {
    "USA": ("mission.geo_comms_sat", "mission.lunar_crewed_landing", "mission.lunar_polar_probe",
            "mission.mars_crewed_outpost", "mission.neo_survey_probe"),
    "CHI": ("mission.lunar_polar_probe", "mission.lunar_crewed_landing", "mission.geo_comms_sat",
            "mission.mars_crewed_outpost", "mission.neo_survey_probe"),
    "EUR": ("mission.geo_comms_sat", "mission.neo_survey_probe", "mission.lunar_polar_probe",
            "mission.lunar_crewed_landing", "mission.mars_crewed_outpost"),
    "INI": ("mission.lunar_polar_probe", "mission.neo_survey_probe", "mission.geo_comms_sat",
            "mission.lunar_crewed_landing", "mission.mars_crewed_outpost"),
    "BRZ": ("mission.geo_comms_sat", "mission.lunar_polar_probe", "mission.neo_survey_probe",
            "mission.lunar_crewed_landing", "mission.mars_crewed_outpost"),
    "IDN": ("mission.neo_survey_probe", "mission.geo_comms_sat", "mission.lunar_polar_probe",
            "mission.lunar_crewed_landing", "mission.mars_crewed_outpost"),
}


def get_mission_order(country_code: str) -> tuple[str, ...]:
    """2035 mission order for a country: its preference list, then any catalog mission it leaves out."""
    pref = MISSION_PREFERENCES.get(country_code, ())
    return tuple(pref) + tuple(m.mission_id for m in MISSION_CATALOG if m.mission_id not in pref)


def get_country_profile(country_code: str) -> CountryAIProfile:
    """Lookup profile for a country code, falling back to neutral DEFAULT_PROFILE."""
    return GREAT_POWER_PROFILES.get(country_code, DEFAULT_PROFILE)


@dataclass(frozen=True, slots=True)
class ModuleSpec:
    """Economic & construction metadata for AI build_score evaluation."""

    module_type_id: str
    primary_good_id: int
    tier: int
    base_expected_profit: float
    weekly_construction_cost: float
    required_jobs: dict[int, int]
    space_only: bool = False
    earth_only: bool = False


MODULE_SPECS: dict[str, ModuleSpec] = {
    "building.life_support_plant": ModuleSpec(
        "building.life_support_plant", GOOD_ID_BY_CODE["local.oxygen"], TIER_LIFE_SUPPORT, 180.0, 200.0,
        {PROF_ENGINEER: 40, PROF_MACHINIST: 40, PROF_LABORER: 20}, space_only=True,
    ),
    "building.radiator_array": ModuleSpec(
        "building.radiator_array", GOOD_ID_BY_CODE["local.thermal"], TIER_RADIATOR, 120.0, 150.0,
        {PROF_ENGINEER: 40, PROF_MACHINIST: 40, PROF_LABORER: 20}, space_only=True,
    ),
    "building.space_reactor": ModuleSpec(
        "building.space_reactor", GOOD_ID_BY_CODE["local.electricity"], TIER_POWER, 220.0, 320.0,
        {PROF_ENGINEER: 40, PROF_MACHINIST: 40, PROF_LABORER: 20}, space_only=True,
    ),
    "building.space_hab_module": ModuleSpec(
        "building.space_hab_module", GOOD_ID_BY_CODE["local.habitation"], TIER_LIFE_SUPPORT, 140.0, 220.0,
        {PROF_ENGINEER: 40, PROF_MACHINIST: 40, PROF_LABORER: 20}, space_only=True,
    ),
    "building.radiation_shield_dome": ModuleSpec(
        "building.radiation_shield_dome", GOOD_ID_BY_CODE["local.shielding"], TIER_LIFE_SUPPORT, 110.0, 180.0,
        {PROF_ENGINEER: 50, PROF_MACHINIST: 50}, space_only=True,
    ),
    "building.space_isru_plant": ModuleSpec(
        "building.space_isru_plant", GOOD_ID_BY_CODE["goods.water_ice"], TIER_INDUSTRY, 320.0, 400.0,
        {PROF_MINER: 60, PROF_ENGINEER: 25, PROF_MACHINIST: 15}, space_only=True,
    ),
    "building.hydroponic_farm": ModuleSpec(
        "building.hydroponic_farm", GOOD_ID_BY_CODE["goods.packaged_food"], TIER_INDUSTRY, 260.0, 240.0,
        {PROF_FARMER: 60, PROF_ENGINEER: 20, PROF_LABORER: 20}, space_only=True,
    ),
    "building.orbital_shipyard": ModuleSpec(
        "building.orbital_shipyard", GOOD_ID_BY_CODE["goods.spacecraft_modules"], TIER_INDUSTRY, 550.0, 600.0,
        {PROF_MACHINIST: 50, PROF_ENGINEER: 30, PROF_LABORER: 15, PROF_CLERK: 5}, space_only=True,
    ),
    "building.earth_farm": ModuleSpec(
        "building.earth_farm", GOOD_ID_BY_CODE["goods.grain"], TIER_INDUSTRY, 260.0, 120.0,
        {PROF_FARMER: 90, PROF_LABORER: 10}, earth_only=True,
    ),
    "building.earth_mine": ModuleSpec(
        "building.earth_mine", GOOD_ID_BY_CODE["goods.iron"], TIER_INDUSTRY, 240.0, 200.0,
        {PROF_MINER: 85, PROF_MACHINIST: 15}, earth_only=True,
    ),
    "building.earth_steel_mill": ModuleSpec(
        "building.earth_steel_mill", GOOD_ID_BY_CODE["goods.steel"], TIER_INDUSTRY, 300.0, 300.0,
        {PROF_MACHINIST: 35, PROF_ENGINEER: 15, PROF_CLERK: 5, PROF_LABORER: 45}, earth_only=True,
    ),
    "building.earth_hitech_fab": ModuleSpec(
        "building.earth_hitech_fab", GOOD_ID_BY_CODE["goods.semiconductors"], TIER_INDUSTRY, 450.0, 450.0,
        {PROF_MACHINIST: 35, PROF_ENGINEER: 15, PROF_CLERK: 5, PROF_LABORER: 45}, earth_only=True,
    ),
    "building.earth_power_plant": ModuleSpec(
        "building.earth_power_plant", GOOD_ID_BY_CODE["local.electricity"], TIER_POWER, 300.0, 350.0,
        {PROF_MACHINIST: 40, PROF_ENGINEER: 40, PROF_CLERK: 20}, earth_only=True,
    ),
    "building.spaceport": ModuleSpec(
        "building.spaceport", GOOD_ID_BY_CODE["goods.propellants"], TIER_INDUSTRY, 420.0, 500.0,
        {PROF_MACHINIST: 40, PROF_ENGINEER: 40, PROF_CLERK: 20}, earth_only=True,
    ),
    "building.construction_sector": ModuleSpec(
        "building.construction_sector", GOOD_ID_BY_CODE["goods.steel"], TIER_INDUSTRY, 220.0, 250.0,
        {PROF_LABORER: 60, PROF_MACHINIST: 30, PROF_CLERK: 10}, earth_only=True,
    ),
}

NON_AI_BUILD_KEYS: frozenset[str] = frozenset({"building.earth_civic_services"})


def get_module_spec(key: str) -> ModuleSpec | None:
    """Resolve ModuleSpec using canonical building key normalization."""
    return MODULE_SPECS.get(canonical_building_key(key))


def get_module_weight(profile: CountryAIProfile, key: str) -> float:
    """Resolve strategic multiplier weight using raw or canonical building key."""
    if key in profile.module_weights:
        return float(profile.module_weights[key])
    canon = canonical_building_key(key)
    return float(profile.module_weights.get(canon, 1.0))


@dataclass(frozen=True, slots=True)
class TechSpec:
    """M2 20-tech tree definition (P0 Spec 2 §3.5 & Spec 3 §3.4)."""

    idx: int
    tech_id: str
    era: int
    cost: float
    prerequisites: tuple[int, ...]
    track: str
    unblocks_pm: bool = False


TECH_CATALOG: tuple[TechSpec, ...] = (
    TechSpec(0, "tech.multistage_rockets", 4, 2500.0, (), "LAUNCH", False),
    TechSpec(1, "tech.solid_state_semiconductors", 4, 3000.0, (), "COMPUTE", True),
    TechSpec(2, "tech.commercial_fission", 4, 3500.0, (), "ENERGY", False),
    TechSpec(3, "tech.pv_and_rtg", 4, 2800.0, (), "ENERGY", False),
    TechSpec(4, "tech.rendezvous_docking", 4, 3200.0, (0,), "SPACE_OPS", False),
    TechSpec(5, "tech.deep_space_probes", 4, 4000.0, (4,), "SPACE_OPS", False),
    TechSpec(6, "tech.equatorial_launch_leases", 4, 3000.0, (), "LAUNCH", False),
    TechSpec(7, "tech.global_reserve_currency", 4, 3500.0, (), "INDUSTRY", False),
    TechSpec(8, "tech.reusable_launch_vehicles", 5, 8000.0, (0, 1), "LAUNCH", True),
    TechSpec(9, "tech.nuclear_thermal_propulsion", 5, 10000.0, (2, 4), "LAUNCH", False),
    TechSpec(10, "tech.orbital_propellant_depots", 5, 9000.0, (8,), "SPACE_OPS", False),
    TechSpec(11, "tech.orbital_shipyard_complexes", 5, 12000.0, (10,), "INDUSTRY", True),
    TechSpec(12, "tech.lunar_regolith_3d_printing", 5, 8500.0, (5,), "INDUSTRY", True),
    TechSpec(13, "tech.centrifugal_artificial_gravity", 5, 11000.0, (11,), "SPACE_OPS", False),
    TechSpec(14, "tech.agentic_ai_automation", 5, 13000.0, (1,), "COMPUTE", True),
    TechSpec(15, "tech.early_agi_systems", 5, 20000.0, (14,), "COMPUTE", False),
    TechSpec(16, "tech.dt_fusion_breakthrough", 5, 25000.0, (9,), "ENERGY", False),
    TechSpec(17, "tech.commercial_space_charters", 5, 7500.0, (7,), "INDUSTRY", False),
    TechSpec(18, "tech.belter_labor_unions", 5, 9500.0, (17,), "SPACE_OPS", False),
    TechSpec(19, "tech.ai_tripartite_compact", 5, 16000.0, (14, 18), "COMPUTE", False),
)

RLV_TECH_IDX = 8


@dataclass(frozen=True, slots=True)
class MissionSpec:
    """M2 space mission definitions for L4 launch control."""

    mission_id: str
    cost: float
    is_manned: bool
    min_era: int = 4


MISSION_CATALOG: tuple[MissionSpec, ...] = (
    MissionSpec("mission.geo_comms_sat", 2000.0, False, 4),
    MissionSpec("mission.lunar_polar_probe", 3500.0, False, 4),
    MissionSpec("mission.lunar_crewed_landing", 8000.0, True, 4),
    MissionSpec("mission.neo_survey_probe", 5000.0, False, 5),
    MissionSpec("mission.mars_crewed_outpost", 15000.0, True, 5),
)
