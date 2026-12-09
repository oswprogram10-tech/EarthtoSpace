"""M2 minimal Politics package: 4 Interest Groups & 3 core Law Groups."""

from game.politics.interest_groups import IG_SPECS, InterestGroupSpec, update_interest_groups_week
from game.politics.laws import (
    LAW_GROUPS,
    LAW_OPTION_BY_ID,
    LawGroupSpec,
    LawOptionSpec,
    advance_laws_week,
    compute_law_pass_chance,
    get_enacted_law_option,
    start_law_enactment,
)

__all__ = [
    "IG_SPECS",
    "InterestGroupSpec",
    "LAW_GROUPS",
    "LAW_OPTION_BY_ID",
    "LawGroupSpec",
    "LawOptionSpec",
    "advance_laws_week",
    "compute_law_pass_chance",
    "get_enacted_law_option",
    "start_law_enactment",
    "update_interest_groups_week",
]
