"""Population package: 8 consumption baskets, 13 professions, qualifications, and lifecycle."""

from game.population.baskets import stage3_compute_pop_orders
from game.population.lifecycle import stage6_life_support_judgment, stage8_pops_lifecycle
from game.population.qualifications import compute_weekly_qual_cap, stage8_qualifications_and_hiring

__all__ = [
    "compute_weekly_qual_cap",
    "stage3_compute_pop_orders",
    "stage6_life_support_judgment",
    "stage8_pops_lifecycle",
    "stage8_qualifications_and_hiring",
]
