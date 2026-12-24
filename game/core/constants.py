"""Static domain constants, 66-good catalog, 13 professions, and 64-bit owner encoding."""

from __future__ import annotations

import math

import numpy as np

# Good category bounds (contiguous 0..65)
GOOD_COUNT = 66
# Runtime tech slots: width of country_tech_owned / country_tech_progress (save format 6). The 20 techs
# themselves are defined once in game/space/tech.py TECH_SPECS, which checks its length against this.
TECH_SLOT_COUNT = 20
MAX_ROUTE_HOPS = 6
GENERAL_GOOD_START = 0
GENERAL_GOOD_END = 47
STRATEGIC_MARKET_START = 47
STRATEGIC_MARKET_END = 57
LOCAL_TANK_START = 57
LOCAL_TANK_END = 59
LOCAL_INFRA_START = 59
LOCAL_INFRA_END = 66

# Trade routes for these goods look at the destination's store only, not at cargo already on its way: food (47, 48), ice (49),
# propellants (50) and nuclear fuel (52), what a base cannot do without. A caution, not a proven need: in 48 runs counting it
# for them too made no measurable difference to the bases lost (docs/cargo_table_full_r1_report.md, 7). TODO(balance)
ROUTE_IGNORES_IN_FLIGHT_GOODS = (47, 48, 49, 50, 52)

MARKET_GOOD_COUNT = 57  # 0..56 (47 general + 10 strategic)
STOCKPILE_COUNT = 12    # 47..58 (10 strategic + 2 life-support tanks)
STOCKPILE_OFFSET = 47
LOCAL_GOOD_COUNT = 9    # 57..65
LOCAL_GOOD_OFFSET = 57

# Local good indices (0..8 inside region_local_goods)
LOCAL_OXYGEN = 0
LOCAL_WATER = 1
LOCAL_ELECTRICITY = 2
LOCAL_TRANSPORTATION = 3
LOCAL_SERVICES = 4
LOCAL_COMMS = 5
LOCAL_THERMAL = 6
LOCAL_HABITATION = 7
LOCAL_SHIELDING = 8

# Ordered catalog: (good_code, base_price, is_stockpile, is_local)
GOODS_CATALOG: tuple[tuple[str, float, bool, bool], ...] = (
    # --- 47 General Market Goods (0..46) ---
    ("goods.meat", 30.0, False, False),
    ("goods.fish", 20.0, False, False),
    ("goods.fruit", 30.0, False, False),
    ("goods.fabric", 20.0, False, False),
    ("goods.wood", 20.0, False, False),
    ("goods.hardwood", 40.0, False, False),
    ("goods.sugar", 30.0, False, False),
    ("goods.tea_coffee", 50.0, False, False),
    ("goods.tobacco", 40.0, False, False),
    ("goods.silk_dye", 45.0, False, False),
    ("goods.rubber", 45.0, False, False),
    ("goods.coal", 30.0, False, False),
    ("goods.iron", 40.0, False, False),
    ("goods.copper", 40.0, False, False),
    ("goods.lead", 40.0, False, False),
    ("goods.sulfur", 50.0, False, False),
    ("goods.oil", 40.0, False, False),
    ("goods.bauxite_titanium", 50.0, False, False),
    ("goods.silicon", 55.0, False, False),
    ("goods.rare_earths", 70.0, False, False),
    ("goods.uranium", 80.0, False, False),
    ("goods.pgm", 110.0, False, False),
    ("goods.steel", 50.0, False, False),
    ("goods.glass", 40.0, False, False),
    ("goods.paper", 30.0, False, False),
    ("goods.tools", 40.0, False, False),
    ("goods.fertilizer", 40.0, False, False),
    ("goods.explosives", 50.0, False, False),
    ("goods.engines", 60.0, False, False),
    ("goods.ships", 70.0, False, False),
    ("goods.munitions", 65.0, False, False),
    ("goods.alloys", 70.0, False, False),
    ("goods.composites", 55.0, False, False),
    ("goods.chemicals", 60.0, False, False),
    ("goods.semiconductors", 85.0, False, False),
    ("goods.aircraft", 100.0, False, False),
    ("goods.clothes", 30.0, False, False),
    ("goods.furniture", 30.0, False, False),
    ("goods.liquor", 30.0, False, False),
    ("goods.pharmaceuticals", 50.0, False, False),
    ("goods.luxury_clothes", 60.0, False, False),
    ("goods.luxury_furniture", 60.0, False, False),
    ("goods.porcelain", 70.0, False, False),
    ("goods.automobiles", 100.0, False, False),
    ("goods.electronics", 85.0, False, False),
    ("goods.zerog_bio", 160.0, False, False),
    ("goods.orbital_tourism", 180.0, False, False),
    # --- 10 Strategic Market Goods (47..56) ---
    ("goods.grain", 20.0, True, False),
    ("goods.packaged_food", 30.0, True, False),
    ("goods.water_ice", 50.0, True, False),
    ("goods.propellants", 75.0, True, False),
    ("goods.spacecraft_modules", 130.0, True, False),
    ("goods.nuclear_fuel", 95.0, True, False),
    ("goods.dt_fuel", 115.0, True, False),
    ("goods.fusion_cells", 140.0, True, False),
    ("goods.helium3", 130.0, True, False),
    ("goods.drones", 110.0, True, False),
    # --- 2 Life-Support Tank Local Goods (57..58) ---
    ("local.oxygen", 10.0, True, True),
    ("local.water", 10.0, True, True),
    # --- 7 Non-Stockpilable Local Infra Goods (59..65) ---
    ("local.electricity", 25.0, False, True),
    ("local.transportation", 25.0, False, True),
    ("local.services", 25.0, False, True),
    ("local.comms", 30.0, False, True),
    ("local.thermal", 20.0, False, True),
    ("local.habitation", 20.0, False, True),
    ("local.shielding", 20.0, False, True),
)

assert len(GOODS_CATALOG) == GOOD_COUNT

GOOD_CODE_BY_ID: list[str] = [item[0] for item in GOODS_CATALOG]
GOOD_ID_BY_CODE: dict[str, int] = {item[0]: idx for idx, item in enumerate(GOODS_CATALOG)}
GOOD_BASE_PRICES: np.ndarray = np.array([item[1] for item in GOODS_CATALOG], dtype=np.float64)
GOOD_IS_STOCKPILE: np.ndarray = np.array([1 if item[2] else 0 for item in GOODS_CATALOG], dtype=np.int8)
GOOD_IS_LOCAL: np.ndarray = np.array([1 if item[3] else 0 for item in GOODS_CATALOG], dtype=np.int8)

# 13 Professions (0..12)
PROFESSION_COUNT = 13
PROF_UNEMPLOYED = 0
MAX_POP_GROUPS_PER_REGION = 48  # cohort cap per region (lifecycle merges, hiring targets)
PROF_FARMER = 1
PROF_LABORER = 2
PROF_MINER = 3
PROF_MACHINIST = 4
PROF_CLERK = 5
PROF_ENGINEER = 6
PROF_ACADEMIC = 7
PROF_BUREAUCRAT = 8
PROF_CAPITALIST = 9
PROF_OFFICER_SOLDIER = 10
PROF_ARISTOCRAT = 11
PROF_CLERGYMAN = 12

PROF_NAME_BY_ID: list[str] = [
    "UNEMPLOYED",
    "FARMER",
    "LABORER",
    "MINER",
    "MACHINIST",
    "CLERK",
    "ENGINEER",
    "ACADEMIC",
    "BUREAUCRAT",
    "CAPITALIST",
    "OFFICER_SOLDIER",
    "ARISTOCRAT",
    "CLERGYMAN",
]
PROF_ID_BY_NAME: dict[str, int] = {name: idx for idx, name in enumerate(PROF_NAME_BY_ID)}

# Qualification difficulty multipliers (P0 Spec 1 §5.3)
PROF_QUAL_MULT: np.ndarray = np.array(
    [
        1.00,  # UNEMPLOYED
        1.00,  # FARMER
        1.00,  # LABORER
        1.00,  # MINER
        0.90,  # MACHINIST
        1.00,  # CLERK
        0.45,  # ENGINEER
        0.30,  # ACADEMIC
        0.70,  # BUREAUCRAT
        0.15,  # CAPITALIST
        0.70,  # OFFICER_SOLDIER
        0.15,  # ARISTOCRAT
        0.70,  # CLERGYMAN
    ],
    dtype=np.float64,
)

# Canonical 6-slot country_laws layout (0..5)
LAW_SLOT_SPACE = 0
LAW_SLOT_LIFE_SUPPORT = 1
LAW_SLOT_AI = 2
LAW_SLOT_TRADE = 3
LAW_SLOT_COLONY = 4
LAW_SLOT_ENV = 5

# v4.2 law categories appended after the M3 slots (design 8.3.10); data/politics/laws.json must agree
# (tests/test_m4_2_politics_registry.py). country_laws value -1 = unset.
LAW_SLOT_GOVERNMENT_FORM = 6  # A01 정부 형태
LAW_SLOT_EXECUTIVE = 7  # A02 행정부 구성 및 책임
LAW_SLOT_LEGISLATURE = 8  # A03 입법기관 구성
LAW_SLOT_SUFFRAGE = 9  # A04 참정권
LAW_SLOT_PARTIES = 10  # A05 정당 활동
LAW_SLOT_POWER_DISTRIBUTION = 11  # A06 중앙·지방 권력 구조
LAW_SLOT_JUDICIARY = 12  # A07 사법제도
LAW_SLOT_CITIZENSHIP = 13  # A08 시민권
LAW_SLOT_PRESS = 14  # A09 언론·표현의 자유
LAW_SLOT_ASSEMBLY = 15  # A10 집회·결사의 자유
LAW_SLOT_RELIGION = 16  # A11 종교 정책
LAW_SLOT_ECONOMIC_SYSTEM = 17  # B01 경제 운영 체제
LAW_SLOT_INDUSTRY_OWNERSHIP = 18  # B02 산업 소유권
LAW_SLOT_LAND_OWNERSHIP = 19  # B03 토지 소유권
LAW_SLOT_RESOURCE_RIGHTS = 20  # B04 천연자원 채굴권
LAW_SLOT_TAXATION = 21  # B05 조세 체계
LAW_SLOT_FINANCE = 22  # B07 금융·통화 체계
LAW_SLOT_CORPORATE_REGULATION = 23  # B08 기업·독점 규제
LAW_SLOT_SLAVERY = 24  # C01 노예제
LAW_SLOT_AGRARIAN_LABOR = 25  # C02 농업 노동 및 예속
LAW_SLOT_WORKING_HOURS = 26  # C03 노동시간·연령 규제
LAW_SLOT_INDUSTRIAL_SAFETY = 27  # C04 산업 안전
LAW_SLOT_UNIONS = 28  # C05 노동조합 및 단체교섭
LAW_SLOT_EDUCATION = 29  # C06 교육 체계
LAW_SLOT_HEALTH = 30  # C07 의료·공중보건
LAW_SLOT_SOCIAL_SECURITY = 31  # C08 사회보장
LAW_SLOT_IMMIGRATION = 32  # C09 이민 및 국경 관리
LAW_SLOT_POLICING = 33  # C10 경찰·치안 체계
LAW_SLOT_MILITARY_SERVICE = 34  # C11 병역·군사 동원
LAW_SLOT_EARTH_COLONIAL_DEVELOPMENT = 35  # D01 지구 식민지 개발
LAW_SLOT_TERRAFORMING = 36  # D07 테라포밍 정책
LAW_SLOT_SPACE_RESIDENCY = 37  # D08 우주 거주·이주 권리
LAW_SLOT_AUGMENTATION = 38  # D09 인간 증강·생명공학
LAW_SLOT_AI_LEGAL_STATUS = 39  # D10 AI의 법적 지위
LAW_CATEGORY_COUNT = 40
LAW_VALUE_UNSET = -1
LEGACY_LAW_SLOT_COUNT = 6  # slots the M3 engine reads
IG_COUNT = 18  # 0-6 M3 groups, 7-17 v4.2 groups (data/politics/interest_groups.json)
LEGACY_IG_COUNT = 7
INSTITUTION_COUNT = 6  # data/politics/institutions.json, levels 0-5
INSTITUTION_MAX_LEVEL = 5
# M4-2 geographic anchors (design 9.8.2): the province a building or pop cohort actually sits in.
ANCHOR_UID_NONE = -1
ANCHOR_NONE = 0  # no anchor: a split falls back (building stays with the parent, pops by area share)
ANCHOR_STATE_CENTROID = 1  # no real site known: the state's central province
ANCHOR_COASTAL_PROVINCE = 2
ANCHOR_SITE = 3  # a real site (city, mine, port) position
ANCHOR_KIND_CODES = {"none": ANCHOR_NONE, "state_centroid": ANCHOR_STATE_CENTROID,
                     "coastal_province": ANCHOR_COASTAL_PROVINCE, "site": ANCHOR_SITE}

# Trade laws (Country.laws[LAW_SLOT_TRADE])
TRADE_LAW_ISOLATIONISM = 0
TRADE_LAW_MERCANTILISM = 1
TRADE_LAW_PROTECTIONISM = 2
TRADE_LAW_FREE_TRADE = 3

TRADE_LAW_BY_NAME: dict[str, int] = {
    "ISOLATIONISM": TRADE_LAW_ISOLATIONISM,
    "MERCANTILISM": TRADE_LAW_MERCANTILISM,
    "PROTECTIONISM": TRADE_LAW_PROTECTIONISM,
    "FREE_TRADE": TRADE_LAW_FREE_TRADE,
}

# Node layers and types
LAYER_EARTH = 0
LAYER_LEO = 1
LAYER_GEO = 2
LAYER_DEEP_SPACE = 3

LAYER_BY_NAME: dict[str, int] = {
    "EARTH": LAYER_EARTH,
    "LEO": LAYER_LEO,
    "ORBIT": LAYER_LEO,
    "GEO": LAYER_GEO,
    "DEEP_SPACE": LAYER_DEEP_SPACE,
    "SOLAR_SYSTEM": LAYER_DEEP_SPACE,
}

NODE_TYPE_EARTH_STATE = 0
NODE_TYPE_ORBITAL_STATION = 1
NODE_TYPE_ASTEROID_BASE = 2
NODE_TYPE_LOGISTICS_HUB = 3
NODE_TYPE_SURFACE_OUTPOST = 4
NODE_TYPE_COLONY_STAGE_1 = 5
NODE_TYPE_DEEP_MINE_OUTPOST = 6
NODE_TYPE_EXPLORATION_SITE = 7
NODE_TYPE_SEA_NODE = 8  # M4-1: ocean region node (design 9.2), no people or buildings

NODE_TYPE_BY_NAME: dict[str, int] = {
    "EARTH_STATE": NODE_TYPE_EARTH_STATE,
    "ORBITAL_STATION": NODE_TYPE_ORBITAL_STATION,
    "ASTEROID_BASE": NODE_TYPE_ASTEROID_BASE,
    "LOGISTICS_HUB": NODE_TYPE_LOGISTICS_HUB,
    "SURFACE_OUTPOST": NODE_TYPE_SURFACE_OUTPOST,
    "COLONY_STAGE_1": NODE_TYPE_COLONY_STAGE_1,
    "DEEP_MINE_OUTPOST": NODE_TYPE_DEEP_MINE_OUTPOST,
    "EXPLORATION_SITE": NODE_TYPE_EXPLORATION_SITE,
    "SEA_NODE": NODE_TYPE_SEA_NODE,
}

# Building 4-tier infrastructure classification
TIER_RADIATOR = 0
TIER_POWER = 1
TIER_LIFE_SUPPORT = 2
TIER_INDUSTRY = 3

TIER_BY_NAME: dict[str, int] = {
    "RADIATOR": TIER_RADIATOR,
    "POWER": TIER_POWER,
    "LIFE_SUPPORT": TIER_LIFE_SUPPORT,
    "INDUSTRY": TIER_INDUSTRY,
}

# Logistics route types
ROUTE_TYPE_LAND_RAIL = 0
ROUTE_TYPE_SEA_CONVOY = 1
ROUTE_TYPE_LAUNCH_WELL = 2
ROUTE_TYPE_ORBITAL_TRANSFER = 3

ROUTE_TYPE_BY_NAME: dict[str, int] = {
    "LAND_RAIL": ROUTE_TYPE_LAND_RAIL,
    "SEA_CONVOY": ROUTE_TYPE_SEA_CONVOY,
    "LAUNCH_WELL": ROUTE_TYPE_LAUNCH_WELL,
    "LAUNCH_WINDOW": ROUTE_TYPE_LAUNCH_WELL,
    "ORBITAL_TRANSFER": ROUTE_TYPE_ORBITAL_TRANSFER,
}

# M2 2035 Core 15 Market Goods (P0 Spec 2 §3.3.1)
M2_CORE_GOOD_CODES: tuple[str, ...] = (
    "goods.grain",
    "goods.iron",
    "goods.rare_earths",
    "goods.uranium",
    "goods.water_ice",
    "goods.steel",
    "goods.alloys",
    "goods.chemicals",
    "goods.semiconductors",
    "goods.propellants",
    "goods.spacecraft_modules",
    "goods.nuclear_fuel",
    "goods.packaged_food",
    "goods.electronics",
    "goods.drones",
)
M2_CORE_GOOD_IDS: tuple[int, ...] = tuple(GOOD_ID_BY_CODE[c] for c in M2_CORE_GOOD_CODES)

GOOD_DISPLAY_NAMES: dict[str, str] = {
    "goods.grain": "곡물",
    "goods.iron": "철광석",
    "goods.rare_earths": "희토류",
    "goods.uranium": "우라늄",
    "goods.water_ice": "우주 얼음",
    "goods.steel": "철강",
    "goods.alloys": "우주 합금",
    "goods.chemicals": "기초 화학재",
    "goods.semiconductors": "반도체",
    "goods.propellants": "추진제",
    "goods.spacecraft_modules": "우주선 모듈",
    "goods.nuclear_fuel": "핵연료",
    "goods.packaged_food": "가공 식품",
    "goods.electronics": "전자기기",
    "goods.drones": "자율 드론",
    # Outside the core list but made or used by scenario buildings: names of the master design (6.1-6.3)
    "goods.meat": "육류",
    "goods.coal": "석탄",
    "goods.tools": "도구",
    "goods.engines": "엔진·기계류",
    "goods.clothes": "일반 의류",
    "goods.furniture": "일반 가구",
    "goods.liquor": "주류",
    "goods.pharmaceuticals": "의약품",
}

LOCAL_GOOD_DISPLAY_NAMES: dict[int, str] = {
    LOCAL_OXYGEN: "산소 (O2)",
    LOCAL_WATER: "정제수 (H2O)",
    LOCAL_ELECTRICITY: "전력 (MW)",
    LOCAL_TRANSPORTATION: "내부 수송",
    LOCAL_SERVICES: "행정·서비스",
    LOCAL_COMMS: "통신 대역폭",
    LOCAL_THERMAL: "방열 (MWth)",
    LOCAL_HABITATION: "가압 거주",
    LOCAL_SHIELDING: "방사선 차폐",
}

# Escrow statuses
ESCROW_EMPTY = -1
ESCROW_IN_TRANSIT = 0
ESCROW_DELIVERED = 1
ESCROW_LOST = 2

# Country split space mission experience categories (P0-03)
MISSION_EXP_COUNT = 6
EXP_LAUNCH = 0
EXP_SATELLITE = 1
EXP_CREWED = 2
EXP_DOCKING = 3
EXP_DEEP_SPACE = 4
EXP_LANDING = 5

# 64-bit ownerEntityId types
OWNER_COUNTRY = 0x01
OWNER_POP = 0x02
OWNER_CORP = 0x03


class PhasePenalty:
    """Orbital launch window phase penalty thresholds."""

    WINDOW_THRESHOLD: float = 0.35


class ReserveLimits:
    """Strategic physical stockpile reserve ratios."""

    REORDER_RATIO: float = 0.50
    EMERGENCY_RATIO: float = 0.20


def encode_owner_entity_id(entity_type: int, entity_index: int) -> int:
    """Encode 8-bit entity type and 32-bit entity index into a single int64 key."""
    if entity_type not in (OWNER_COUNTRY, OWNER_POP, OWNER_CORP):
        raise ValueError(f"Unsupported owner entity type: {entity_type}")
    if entity_index < 0:
        raise ValueError(f"Entity index must be non-negative: {entity_index}")
    return ((entity_type & 0xFF) << 56) | (entity_index & 0xFFFFFFFF)


def decode_owner_entity_id(owner_id: int) -> tuple[int, int]:
    """Decode a 64-bit ownerEntityId into (entity_type, entity_index)."""
    entity_type = (int(owner_id) >> 56) & 0xFF
    entity_index = int(owner_id) & 0xFFFFFFFF
    return entity_type, entity_index


def compute_latitude_multiplier_rad(latitude_rad: float) -> float:
    """Master Plan §8.1 launch latitude multiplier: 1.0 + 0.4 * sin^2(|lat_rad|)."""
    s = math.sin(abs(float(latitude_rad)))
    return 1.0 + 0.4 * s * s


def compute_latitude_multiplier_deg(latitude_deg: float) -> float:
    """Compute unified launch latitude multiplier from latitude in degrees."""
    return compute_latitude_multiplier_rad(math.radians(float(latitude_deg)))
