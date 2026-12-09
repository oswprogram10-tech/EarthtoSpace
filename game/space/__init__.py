"""M2 minimal Space package: 20-tech tree, launch preview/execution, exploration, and milestones."""

from game.space.missions import (
    MILESTONE_DEFS,
    MISSION_SPECS,
    LaunchPreview,
    advance_missions_week,
    preview_launch,
    start_mission,
)
from game.space.tech import (
    TECH_INDEX_BY_ID,
    TECH_SPECS,
    TechDefinition,
    advance_research_week,
    can_research_tech,
    get_country_launch_cost_mult,
    get_country_transfer_mult,
)

__all__ = [
    "MILESTONE_DEFS",
    "MISSION_SPECS",
    "LaunchPreview",
    "TECH_INDEX_BY_ID",
    "TECH_SPECS",
    "TechDefinition",
    "advance_missions_week",
    "advance_research_week",
    "can_research_tech",
    "get_country_launch_cost_mult",
    "get_country_transfer_mult",
    "preview_launch",
    "start_mission",
]
