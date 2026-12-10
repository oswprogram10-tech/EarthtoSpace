"""CQRS deterministic Command definitions for National AI and player inputs (P0 Spec 3 §1.2)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable, Sequence

PRIORITY_L1 = 100
PRIORITY_L2 = 50
PRIORITY_L3 = 30
PRIORITY_L4 = 10


class SafetyMode:
    """Launch mission safety modes (P0 Spec 3 §3.4)."""

    SAFETY_FIRST = "SAFETY_FIRST"
    STANDARD = "STANDARD"
    RUSH = "RUSH"


class Command:
    """Base protocol/marker for immutable CQRS simulation commands."""

    country_id: int
    priority: int
    type_id: int

    def to_log_key(self) -> str:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class BuildModuleCommand(Command):
    country_id: int
    site_id: int
    module_type_id: str
    priority_slot: int = 1
    priority: int = PRIORITY_L2
    type_id: int = 1

    def to_log_key(self) -> str:
        return f"BUILD:{self.country_id}:{self.site_id}:{self.module_type_id}:{self.priority_slot}"


@dataclass(frozen=True, slots=True)
class ChangePMCommand(Command):
    country_id: int
    facility_id: int
    target_pm_id: str
    priority: int = PRIORITY_L2
    type_id: int = 2

    def to_log_key(self) -> str:
        return f"PM:{self.country_id}:{self.facility_id}:{self.target_pm_id}"


@dataclass(frozen=True, slots=True)
class OpenTradeRouteCommand(Command):
    country_id: int
    source_market: int
    target_market: int
    good_id: int
    is_import: bool
    is_emergency: bool = False
    priority: int = PRIORITY_L2
    type_id: int = 3

    def to_log_key(self) -> str:
        return (
            f"OPEN_TRADE:{self.country_id}:{self.source_market}:{self.target_market}:"
            f"{self.good_id}:{int(self.is_import)}:{int(self.is_emergency)}"
        )


@dataclass(frozen=True, slots=True)
class CloseTradeRouteCommand(Command):
    country_id: int
    route_id: int
    priority: int = PRIORITY_L2
    type_id: int = 4

    def to_log_key(self) -> str:
        return f"CLOSE_TRADE:{self.country_id}:{self.route_id}"


@dataclass(frozen=True, slots=True)
class SetTaxRateCommand(Command):
    country_id: int
    new_tax_level: int
    pause_construction: bool | None = None
    priority: int = PRIORITY_L3
    type_id: int = 5

    def to_log_key(self) -> str:
        pause_s = "-" if self.pause_construction is None else str(int(self.pause_construction))
        return f"TAX:{self.country_id}:{self.new_tax_level}:{pause_s}"


@dataclass(frozen=True, slots=True)
class StartLawCommand(Command):
    country_id: int
    law_id: str
    priority: int = PRIORITY_L3
    type_id: int = 6

    def to_log_key(self) -> str:
        return f"LAW:{self.country_id}:{self.law_id}"


@dataclass(frozen=True, slots=True)
class SelectTechCommand(Command):
    country_id: int
    tech_id: str
    priority: int = PRIORITY_L4
    type_id: int = 7

    def to_log_key(self) -> str:
        return f"TECH:{self.country_id}:{self.tech_id}"


@dataclass(frozen=True, slots=True)
class LaunchMissionCommand(Command):
    country_id: int
    mission_id: str
    safety_mode: str = SafetyMode.STANDARD
    launch_site_id: int = -1
    target_region_id: int = -1
    priority: int = PRIORITY_L4
    type_id: int = 8

    def to_log_key(self) -> str:
        if self.launch_site_id == -1 and self.target_region_id == -1:
            return f"MISSION:{self.country_id}:{self.mission_id}:{self.safety_mode}"
        return (
            f"MISSION:{self.country_id}:{self.mission_id}:{self.safety_mode}:"
            f"{self.launch_site_id}:{self.target_region_id}"
        )


@dataclass(frozen=True, slots=True)
class ReleaseRegionCommand(Command):
    country_id: int
    region_ids: tuple[int, ...]
    release_type: str = "DOMINION"
    custom_name: str = ""
    play_as: bool = False
    # M4-1: permanent province uids to release; parts of a region are split off first (design 9.2)
    province_ids: tuple[int, ...] = ()
    priority: int = PRIORITY_L3
    type_id: int = 9

    def to_log_key(self) -> str:
        r_str = ",".join(str(r) for r in self.region_ids)
        return f"RELEASE:{self.country_id}:{r_str}:{self.release_type}:{int(self.play_as)}"


@dataclass(frozen=True, slots=True)
class NegotiateLeaseCommand(Command):
    country_id: int
    host_country_id: int
    host_region_id: int
    weekly_fee: float = 1500.0
    action: str = "SIGN"
    priority: int = PRIORITY_L3
    type_id: int = 10

    def to_log_key(self) -> str:
        return f"LEASE:{self.country_id}:{self.host_country_id}:{self.host_region_id}:{self.action}:{self.weekly_fee:.0f}"


@dataclass(frozen=True, slots=True)
class ResolveIndependenceCommand(Command):
    country_id: int
    region_id: int
    choice: str = "GRANT_AUTONOMY"
    priority: int = PRIORITY_L1
    type_id: int = 11

    def to_log_key(self) -> str:
        return f"INDEP:{self.country_id}:{self.region_id}:{self.choice}"


def sort_commands(commands: Iterable[Command]) -> list[Command]:
    """Deterministic sort: Country.id asc, priority desc, type_id asc, log_key asc (P0 Spec 3 §1.3)."""
    return sorted(
        commands,
        key=lambda c: (int(c.country_id), -int(c.priority), int(c.type_id), c.to_log_key()),
    )


def hash_command_log(commands: Sequence[Command]) -> str:
    """Compute SHA-256 digest over ordered command log keys."""
    joined = "\n".join(c.to_log_key() for c in commands)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
