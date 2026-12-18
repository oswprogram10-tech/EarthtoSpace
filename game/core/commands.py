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


@dataclass(frozen=True, slots=True)
class SplitRegionCommand(Command):
    """M4-1-REGION-EDIT-01: the player splits provinces of one of its own land regions into a new region.

    Separate from ReleaseRegionCommand: nothing is released, owner and market stay. ``region_uid`` and
    ``province_uids`` are permanent ids (never array indexes), so a command built from an old snapshot is
    refused as stale instead of hitting a different region. ``expected_province_uids`` is every province
    the region held when the player chose (the stale-selection check). Names are optional display names
    (empty = keep the current name / derive one for the new region).
    """

    country_id: int
    region_uid: int
    province_uids: tuple[int, ...]
    expected_province_uids: tuple[int, ...]
    new_region_name: str = ""
    parent_region_name: str = ""
    priority: int = PRIORITY_L3
    type_id: int = 12

    def to_log_key(self) -> str:
        moved = ",".join(str(u) for u in sorted(self.province_uids))
        return f"SPLITREGION:{self.country_id}:{self.region_uid}:{moved}"


@dataclass(frozen=True, slots=True)
class RenameRegionCommand(Command):
    """M4-1-REGION-EDIT-01: the player changes the display name of one of its own land regions.

    Only ``SimState.region_display_names`` changes; region uid, internal code and history data stay.
    ``expected_name`` is the name the player saw (stale check).
    """

    country_id: int
    region_uid: int
    new_name: str
    expected_name: str = ""
    priority: int = PRIORITY_L3
    type_id: int = 13

    def to_log_key(self) -> str:
        return f"RENAMEREGION:{self.country_id}:{self.region_uid}"


@dataclass(frozen=True, slots=True)
class ProposeBillCommand(Command):
    """M4-2.1C (experimental, OFF by default): the player's country proposes one law option of the 23 priority
    categories as a bill (game.politics.bills). Refused unless country_id is the engine's player country."""

    country_id: int
    law_id: str
    priority: int = PRIORITY_L3
    type_id: int = 14

    def to_log_key(self) -> str:
        return f"BILL:{self.country_id}:{self.law_id}"


@dataclass(frozen=True, slots=True)
class WithdrawBillCommand(Command):
    """M4-2.1C: the player withdraws its own bill (permanent bill_id) before it is implemented."""

    country_id: int
    bill_id: int
    priority: int = PRIORITY_L3
    type_id: int = 15

    def to_log_key(self) -> str:
        return f"BILLWD:{self.country_id}:{self.bill_id}"


def country_order_ranks(codes: Sequence[str]) -> list[int]:
    """Rank of each country index when ordered by a stable key of its code, never its array position.

    M42-006: commands were applied (and same-route conflicts resolved) in country-index order, so only
    reordering the scenario's country list changed the 1836 economy. The key is a SplitMix hash of
    crc32(code) (not the alphabet, so no country is first by its name); ties fall back to the code.
    """
    from game.ai.determinism import country_key

    order = sorted(range(len(codes)), key=lambda i: (country_key(codes[i]), str(codes[i])))
    ranks = [0] * len(codes)
    for rank, i in enumerate(order):
        ranks[i] = rank
    return ranks


def sort_commands(commands: Iterable[Command], country_ranks: Sequence[int] | None = None) -> list[Command]:
    """Deterministic sort: country, priority desc, type_id asc, log_key asc (P0 Spec 3 §1.3).

    The country part is ``country_ranks[country_id]`` when given (country_order_ranks of the country
    codes), else the index itself (callers without codes, unit tests).
    """
    def _country(c: Command) -> int:
        cid = int(c.country_id)
        if country_ranks is not None and 0 <= cid < len(country_ranks):
            return int(country_ranks[cid])
        return cid

    return sorted(
        commands,
        key=lambda c: (_country(c), -int(c.priority), int(c.type_id), c.to_log_key()),
    )


def hash_command_log(commands: Sequence[Command]) -> str:
    """Compute SHA-256 digest over ordered command log keys."""
    joined = "\n".join(c.to_log_key() for c in commands)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
