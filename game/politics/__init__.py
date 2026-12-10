"""M2 minimal Politics package: 4 Interest Groups & 3 core Law Groups."""

# B2-FIX-02 A-N02: initialise game.core before any politics module. Every politics module imports a game.core
# submodule, which runs game/core/__init__ -> engine -> loader / independence -> back into politics; started
# from a politics module (e.g. ``import game.politics.ideology_compiler`` in a fresh process) that cycle met a
# half-initialised module and failed. With core first the cycle closes the same way as from the game itself.
import game.core  # noqa: F401  (import order contract, see above)

from game.politics.independence import (
    QUAD_COMPLIANT,
    QUAD_CRISIS,
    QUAD_PARTNER,
    QUAD_UNREST,
    QUADRANT_NAMES,
    IndependenceMetrics,
    compute_region_independence_metrics,
    release_region_as_subject,
    resolve_independence_crisis,
    update_independence_week,
)
from game.politics.interest_groups import IG_SPECS, M3_IG_SPECS, InterestGroupSpec, update_interest_groups_week
from game.politics.laws import (
    LAW_GROUPS,
    LAW_OPTION_BY_ID,
    M3_LAW_GROUPS,
    LawGroupSpec,
    LawOptionSpec,
    advance_laws_week,
    compute_law_pass_chance,
    get_enacted_law_option,
    start_law_enactment,
)

__all__ = [
    "IG_SPECS",
    "M3_IG_SPECS",
    "InterestGroupSpec",
    "LAW_GROUPS",
    "M3_LAW_GROUPS",
    "LAW_OPTION_BY_ID",
    "LawGroupSpec",
    "LawOptionSpec",
    "QUAD_COMPLIANT",
    "QUAD_CRISIS",
    "QUAD_PARTNER",
    "QUAD_UNREST",
    "QUADRANT_NAMES",
    "IndependenceMetrics",
    "advance_laws_week",
    "compute_law_pass_chance",
    "compute_region_independence_metrics",
    "get_enacted_law_option",
    "release_region_as_subject",
    "resolve_independence_crisis",
    "start_law_enactment",
    "update_independence_week",
    "update_interest_groups_week",
]
