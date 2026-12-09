"""National AI package (M2 4-layer hierarchical controller + L5 hook)."""

from game.ai.controller import evaluate_all_ai_countries, evaluate_country_ai
from game.ai.determinism import hash_uint64, should_run_layer
from game.ai.l5_hook import ColonialResolutionType, DiplomaticStance, IL5LongTermPlanner
from game.ai.layers import (
    evaluate_l1_emergency,
    evaluate_l2_economy,
    evaluate_l3_policy,
    evaluate_l4_strategy,
)
from game.ai.profiles import (
    DEFAULT_PROFILE,
    GREAT_POWER_PROFILES,
    MISSION_CATALOG,
    MODULE_SPECS,
    TECH_CATALOG,
    CountryAIProfile,
    get_country_profile,
)

__all__ = [
    "ColonialResolutionType",
    "CountryAIProfile",
    "DEFAULT_PROFILE",
    "DiplomaticStance",
    "GREAT_POWER_PROFILES",
    "IL5LongTermPlanner",
    "MISSION_CATALOG",
    "MODULE_SPECS",
    "TECH_CATALOG",
    "evaluate_all_ai_countries",
    "evaluate_country_ai",
    "evaluate_l1_emergency",
    "evaluate_l2_economy",
    "evaluate_l3_policy",
    "evaluate_l4_strategy",
    "get_country_profile",
    "hash_uint64",
    "should_run_layer",
]
