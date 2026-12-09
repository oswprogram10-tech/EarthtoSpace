"""L5 Long-Term Planner interface hook reserved for M3+ (P0 Spec 3 §4)."""

from __future__ import annotations

from enum import Enum

from game.core.commands import Command
from game.core.snapshot import StateSnapshot


class ColonialResolutionType(str, Enum):
    """Colonial independence 2-axis (W x K) resolution options (M4+)."""

    STATUS_QUO = "STATUS_QUO"
    COMPROMISE = "COMPROMISE"
    AUTONOMY = "AUTONOMY"
    CRACKDOWN = "CRACKDOWN"


class DiplomaticStance(str, Enum):
    """Diplomatic play stance options (M3+)."""

    NEUTRAL = "NEUTRAL"
    SUPPORT = "SUPPORT"
    OPPOSE = "OPPOSE"


class IL5LongTermPlanner:
    """M3~M5 long-term planning & megaproject/diplomacy interface hook (M2 stub)."""

    def evaluate_megaproject_budget(self, snapshot: StateSnapshot, country_id: int) -> list[Command]:
        """Evaluate planetary terraforming, orbital ring, and skyhook budgets (M3+)."""
        return []

    def evaluate_colonial_independence_crisis(
        self,
        snapshot: StateSnapshot,
        country_id: int,
        colony_id: int,
        willingness: float,
        leverage: float,
    ) -> ColonialResolutionType:
        """Evaluate colonial independence 2-axis crisis response (M4+)."""
        return ColonialResolutionType.STATUS_QUO

    def evaluate_diplomatic_play_involvement(
        self,
        snapshot: StateSnapshot,
        country_id: int,
        play_id: int,
    ) -> DiplomaticStance:
        """Evaluate diplomatic play intervention and equatorial launch leases (M3+)."""
        return DiplomaticStance.NEUTRAL
