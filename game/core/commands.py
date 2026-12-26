"""CQRS deterministic Command definitions for National AI and player inputs (P0 Spec 3 §1.2)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable, Sequence

from game.kernel.rng import code_key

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
    # ETS-M5B-LOAD-CONSTRUCTION-R4: the UI worker's load generation of the game the click was made on (the window
    # stamps it; game.ui.worker.SimWorker drops the order once a successful load replaced that game). The engine does
    # not read it and the log key does not include it. -1 = not from the window (AI, tools): handled as before.
    timeline: int = -1

    def to_log_key(self) -> str:
        return f"BUILD:{self.country_id}:{self.site_id}:{self.module_type_id}:{self.priority_slot}"


@dataclass(frozen=True, slots=True)
class ChangePMCommand(Command):
    country_id: int
    facility_id: int
    target_pm_id: str
    priority: int = PRIORITY_L2
    type_id: int = 2
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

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
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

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
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return f"CLOSE_TRADE:{self.country_id}:{self.route_id}"


@dataclass(frozen=True, slots=True)
class SetTaxRateCommand(Command):
    country_id: int
    new_tax_level: int
    pause_construction: bool | None = None
    priority: int = PRIORITY_L3
    type_id: int = 5
    timeline: int = -1  # E02-SESSION-TAX-R1: as BuildModuleCommand.timeline (not read by the engine)

    def to_log_key(self) -> str:
        pause_s = "-" if self.pause_construction is None else str(int(self.pause_construction))
        return f"TAX:{self.country_id}:{self.new_tax_level}:{pause_s}"


@dataclass(frozen=True, slots=True)
class StartLawCommand(Command):
    country_id: int
    law_id: str
    priority: int = PRIORITY_L3
    type_id: int = 6
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return f"LAW:{self.country_id}:{self.law_id}"


@dataclass(frozen=True, slots=True)
class SelectTechCommand(Command):
    country_id: int
    tech_id: str
    priority: int = PRIORITY_L4
    type_id: int = 7
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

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
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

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
    timeline: int = -1  # ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R1: as BuildModuleCommand.timeline (not read by the engine)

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
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return f"LEASE:{self.country_id}:{self.host_country_id}:{self.host_region_id}:{self.action}:{self.weekly_fee:.0f}"


@dataclass(frozen=True, slots=True)
class ResolveIndependenceCommand(Command):
    country_id: int
    region_id: int
    choice: str = "GRANT_AUTONOMY"
    priority: int = PRIORITY_L1
    type_id: int = 11
    # ETS-M5C-REGIONAL-COLONY-LAW-R1: whose D03 law an autonomy / federation answer changes. "NATIONAL" = the owner's
    # national law (M3 behaviour, default); "REGION" = this region only (design v4.4 R2D-APP-11). Others are refused.
    scope: str = "NATIONAL"
    timeline: int = -1  # ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R1: as BuildModuleCommand.timeline (not read by the engine)

    def to_log_key(self) -> str:
        tail = "" if self.scope == "NATIONAL" else f":{self.scope}"
        return f"INDEP:{self.country_id}:{self.region_id}:{self.choice}{tail}"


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
    # ETS-M45-R7-LOAD-BOUNDARY: the UI worker's load generation of the screen the split window was opened on
    # (game.ui.worker.SimWorker drops the command when a different save was loaded since); the engine does not read
    # it. -1 = not from the window (kept as before).
    timeline: int = -1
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
    timeline: int = -1  # ETS-M45-R7-LOAD-BOUNDARY: as SplitRegionCommand.timeline (not read by the engine)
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
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return f"BILL:{self.country_id}:{self.law_id}"


@dataclass(frozen=True, slots=True)
class WithdrawBillCommand(Command):
    """M4-2.1C: the player withdraws its own bill (permanent bill_id) before it is implemented."""

    country_id: int
    bill_id: int
    priority: int = PRIORITY_L3
    type_id: int = 15
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return f"BILLWD:{self.country_id}:{self.bill_id}"


@dataclass(frozen=True, slots=True)
class ProposeTreatyCommand(Command):
    """ETS-M44-A (isolated test setting, OFF by default): propose a peacetime treaty with one clause to another
    country (row index). The offer is the proposer's signature. Judged by game.diplomacy.treaties.action_block."""

    country_id: int
    partner_country_id: int
    clause_id: str
    entry_delay_weeks: int
    duration_weeks: int
    priority: int = PRIORITY_L3
    type_id: int = 16
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return (f"TREATYPROP:{self.country_id}:{self.partner_country_id}:{self.clause_id}:"
                f"{self.entry_delay_weeks}:{self.duration_weeks}")


@dataclass(frozen=True, slots=True)
class TreatyActionCommand(Command):
    """ETS-M44-A: a party acts on a treaty (permanent treaty_id): sign, decline, ratify, withdraw or terminate."""

    country_id: int
    treaty_id: int
    action: str
    priority: int = PRIORITY_L3
    type_id: int = 17
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        order = {"sign": 0, "decline": 1, "ratify": 2, "withdraw": 3, "terminate": 4}.get(self.action, 9)
        return f"TREATYACT:{self.country_id}:{self.treaty_id}:{order}:{self.action}"


@dataclass(frozen=True, slots=True)
class ProposePeaceAgreementCommand(Command):
    """ETS-M44 (isolated test setting, OFF by default): propose a peace agreement with civil implementation terms
    (rows of the current state). The offer is the proposer's signature; the other treaty steps use
    TreatyActionCommand. Judged by game.diplomacy.peace_civil.terms_block, then treaties.action_block.
    A payer / funder / administrator of -1 leaves that part out."""

    country_id: int
    partner_country_id: int
    entry_delay_weeks: int = 4
    duration_weeks: int = 52
    reparation_payer_id: int = -1
    reparation_amount: float = 0.0
    reparation_count: int = 0
    reparation_first_offset: int = 0
    reparation_interval_weeks: int = 4
    grant_funder_id: int = -1
    grant_region_ids: tuple[int, ...] = ()
    grant_weekly: float = 0.0
    grant_weeks: int = 0
    admin_country_id: int = -1
    admin_region_ids: tuple[int, ...] = ()
    priority: int = PRIORITY_L3
    type_id: int = 20

    def to_log_key(self) -> str:
        return (f"PEACEPROP:{self.country_id}:{self.partner_country_id}:{self.entry_delay_weeks}:"
                f"{self.duration_weeks}:{self.reparation_payer_id}:{self.reparation_amount!r}:"
                f"{self.reparation_count}:{self.reparation_first_offset}:{self.reparation_interval_weeks}:"
                f"{self.grant_funder_id}:{','.join(str(r) for r in self.grant_region_ids)}:{self.grant_weekly!r}:"
                f"{self.grant_weeks}:{self.admin_country_id}:{','.join(str(r) for r in self.admin_region_ids)}")


@dataclass(frozen=True, slots=True)
class ProposeCustomsUnionCommand(Command):
    """ETS-M44 (isolated test setting, OFF by default): propose a multilateral customs union to other countries
    (row indexes). The offer is the proposer's signature. Judged by game.diplomacy.customs_union.action_block."""

    country_id: int
    invitee_country_ids: tuple[int, ...]
    cet_rate: float
    excluded_goods: tuple[int, ...] = ()
    excluded_region_uids: tuple[int, ...] = ()
    entry_delay_weeks: int = 4
    duration_weeks: int = 52
    priority: int = PRIORITY_L3
    type_id: int = 18
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return (f"CUPROP:{self.country_id}:{','.join(map(str, self.invitee_country_ids))}:{self.cet_rate!r}:"
                f"{','.join(map(str, self.excluded_goods))}:{','.join(map(str, self.excluded_region_uids))}:"
                f"{self.entry_delay_weeks}:{self.duration_weeks}")


@dataclass(frozen=True, slots=True)
class CustomsUnionActionCommand(Command):
    """ETS-M44: a member acts on a customs union (permanent union id): cu_sign, cu_decline, cu_ratify,
    cu_withdraw (before its entry into force) or cu_leave (notice of withdrawal while in force)."""

    country_id: int
    union_id: int
    action: str
    priority: int = PRIORITY_L3
    type_id: int = 19
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        order = {"cu_sign": 0, "cu_decline": 1, "cu_ratify": 2, "cu_withdraw": 3, "cu_leave": 4}.get(self.action, 9)
        return f"CUACT:{self.country_id}:{self.union_id}:{order}:{self.action}"


@dataclass(frozen=True, slots=True)
class RespondMovementCommand(Command):
    """ETS-M44-CIVIL-TRANSITION (isolated test setting, OFF by default): a country's government answers one of its
    own political movements (permanent movement id): MAINTAIN, AGREEMENT or AMENDMENT (with the demanded A-group
    category ids to amend; empty = every unresolved clause). Judged by game.politics.civil_transition.response_block."""

    country_id: int
    movement_id: int
    response: str
    categories: tuple[str, ...] = ()
    priority: int = PRIORITY_L3
    type_id: int = 20
    timeline: int = -1  # E02-SESSION-TAX-R1: as SetTaxRateCommand.timeline

    def to_log_key(self) -> str:
        return f"CIVIL:{self.country_id}:{self.movement_id}:{self.response}:{','.join(self.categories)}"


@dataclass(frozen=True, slots=True)
class PlaceReliefOrderCommand(Command):
    """ETS-M45-CIVIL-SLICE (isolated 1836 test setting, OFF by default): the player's state orders relief grain for a
    stricken region it governs (row index), reserving a weekly relief distribution capacity once. Judged by
    game.economy.relief_pilot.place_block, the rule the UI shows."""

    country_id: int
    region_id: int
    qty: float
    capacity: float
    # ETS-M45-CIVIL-CLOSEOUT-R3: the UI worker's load generation the click was made on (game.ui.worker.SimWorker
    # drops the command when a different save was loaded since); the engine itself does not read it. -1 = not from
    # the window (kept as before).
    timeline: int = -1
    priority: int = PRIORITY_L3
    type_id: int = 21

    def to_log_key(self) -> str:
        return f"RELIEFORDER:{self.country_id}:{self.region_id}:{self.qty!r}:{self.capacity!r}"


@dataclass(frozen=True, slots=True)
class CancelReliefOrderCommand(Command):
    """ETS-M45-CIVIL-SLICE: cancel the rest of an open relief order (permanent order id). Unspent budget is released;
    cargo already on the way still arrives (paid once) or is refunded if lost. Judged by relief_pilot.cancel_block."""

    country_id: int
    order_id: int
    timeline: int = -1  # ETS-M45-CIVIL-CLOSEOUT-R3: as PlaceReliefOrderCommand.timeline (not read by the engine)
    priority: int = PRIORITY_L3
    type_id: int = 22

    def to_log_key(self) -> str:
        return f"RELIEFCANCEL:{self.country_id}:{self.order_id}"


@dataclass(frozen=True, slots=True)
class AckJournalCommand(Command):
    """ETS-M5A-CIVIL-JOURNAL-R1 (isolated 1957 test setting, OFF by default): the player acknowledges ("확인") its own
    opened journal entry. Changes only the entry's record; judged by game.history.civil_journal.ack_block."""

    country_id: int
    entry_id: str
    # R2: the UI worker's load generation the click was made on (game.ui.worker.SimWorker drops the command when a
    # different save was loaded since); the engine itself does not read it. -1 = not from the window.
    timeline: int = -1
    priority: int = PRIORITY_L4
    type_id: int = 23

    def to_log_key(self) -> str:
        return f"JOURNALACK:{self.country_id}:{self.entry_id}"


@dataclass(frozen=True, slots=True)
class SettlementCommand(Command):
    """ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1 (2035 Shackleton test start only, OFF by default): the base owner sends
    real people of one profession from its Earth region over the real route ("dispatch"), brings residents home
    ("withdraw", region_id = home region) or stops a group ("cancel", voyage_id). ``request_id`` makes a retried order
    count once. Judged by game.space.settlement.apply_command; a refusal changes nothing."""

    country_id: int
    action: str
    region_id: int = -1
    profession: int = -1
    count: int = 0
    voyage_id: int = -1
    request_id: str = ""
    # R2: the UI worker's load generation the click was made on (game.ui.worker.SimWorker drops it once another save
    # was loaded); the engine itself does not read it. -1 = not from the window.
    timeline: int = -1
    priority: int = PRIORITY_L4
    type_id: int = 51

    def to_log_key(self) -> str:
        return (f"M5BSETTLE:{self.country_id}:{self.action}:{self.region_id}:{self.profession}:{self.count}:"
                f"{self.voyage_id}:{self.request_id}")


@dataclass(frozen=True, slots=True)
class DeliveryContractCommand(Command):
    """ETS-M5C-D04-SETTLEMENT-A (opt-in test setting, OFF by default): the country that governs a space base signs
    ("sign") a supply contract for oxygen or water with its life-support plant, or ends one ("end", contract_id). Region
    and plant are permanent UIDs. Every value is the player's own: there are no defaults. Judged by
    game.economy.delivery_settlement.apply_command; a refusal changes nothing."""

    country_id: int
    action: str
    region_uid: int = -1
    plant_uid: int = -1
    good_id: int = -1
    unit_price: float = 0.0
    qty_limit: float = 0.0
    budget: float = 0.0
    weeks: int = 0
    contract_id: int = -1
    timeline: int = -1  # the load generation of the screen it was sent from (game.ui.worker drops a stale one)
    priority: int = PRIORITY_L3
    type_id: int = 53

    def to_log_key(self) -> str:
        return (f"DELIVERY:{self.country_id}:{self.action}:{self.region_uid}:{self.plant_uid}:{self.good_id}:"
                f"{self.unit_price!r}:{self.qty_limit!r}:{self.budget!r}:{self.weeks}:{self.contract_id}")


@dataclass(frozen=True, slots=True)
class ModuleCommand(Command):
    """ETS-20-E01: an order of a content module that is on in the game. ``args`` are the fields the module declared, as sorted
    (name, value) pairs; ``ModuleCommand.of`` makes them. Player and AI give the same command (game.content.orders.modules)."""

    country_id: int
    module_id: str
    action: str
    args: tuple[tuple[str, int | float | str | bool], ...] = ()
    priority: int = PRIORITY_L2
    type_id: int = 60

    def __post_init__(self) -> None:
        names = [a[0] for a in self.args]
        if names != sorted(set(names)) or any(type(n) is not str or type(v) not in (int, float, str, bool) for n, v in self.args):
            raise ValueError(f"args are sorted pairs of a name and a number, text or bool, not {self.args!r}")

    @classmethod
    def of(cls, country_id: int, module_id: str, action: str, **args: int | float | str | bool) -> "ModuleCommand":
        return cls(int(country_id), module_id, action, tuple(sorted(args.items())))

    def to_log_key(self) -> str:
        return f"MODULE:{self.country_id}:{self.module_id}:{self.action}:" + ",".join(f"{k}={v!r}" for k, v in self.args)


def country_order_ranks(codes: Sequence[str]) -> list[int]:
    """Rank of each country index when ordered by a stable key of its code, never its array position.

    M42-006: commands were applied (and same-route conflicts resolved) in country-index order, so only
    reordering the scenario's country list changed the 1836 economy. The key is a SplitMix hash of
    crc32(code) (not the alphabet, so no country is first by its name); ties fall back to the code.
    """
    order = sorted(range(len(codes)), key=lambda i: (code_key(codes[i]), str(codes[i])))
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
