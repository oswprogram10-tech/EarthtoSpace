"""Which function handles which order (ETS-20-E01).

The orders of the player's windows and of the AI arrive as the same immutable commands (``game.core.commands``), wait in one
queue, are sorted by one rule and meet the one handler listed here. A handler checks everything first and changes the state only
when nothing refuses the order, so a refused order leaves no trace but its reason.

    economy    buildings, production methods, trade routes, relief, delivery contracts
    politics   taxes, laws, bills, movements, independence, releases, region edits
    diplomacy  treaties, peace agreements, customs unions, launch-site leases
    space      research, missions, settlement voyages, journal
    modules    whatever a content module that is on accepts
"""

from __future__ import annotations

from game.content.orders import diplomacy, economy, modules, politics, space
from game.core.commands import (
    AckJournalCommand,
    BuildModuleCommand,
    CancelReliefOrderCommand,
    ChangePMCommand,
    CloseTradeRouteCommand,
    CustomsUnionActionCommand,
    DeliveryContractCommand,
    LaunchMissionCommand,
    ModuleCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    PlaceReliefOrderCommand,
    ProposeBillCommand,
    ProposeCustomsUnionCommand,
    ProposePeaceAgreementCommand,
    ProposeTreatyCommand,
    ReleaseRegionCommand,
    RenameRegionCommand,
    ResolveIndependenceCommand,
    RespondMovementCommand,
    SelectTechCommand,
    SetTaxRateCommand,
    SettlementCommand,
    SplitRegionCommand,
    StartLawCommand,
    TreatyActionCommand,
    WithdrawBillCommand,
)
from game.kernel.orders import OrderDesk

DESK = OrderDesk((
    (BuildModuleCommand, economy.build_module),
    (ChangePMCommand, economy.change_method),
    (OpenTradeRouteCommand, economy.open_trade_route),
    (CloseTradeRouteCommand, economy.close_trade_route),
    (PlaceReliefOrderCommand, economy.place_relief_order),
    (CancelReliefOrderCommand, economy.cancel_relief_order),
    (DeliveryContractCommand, economy.delivery_contract),
    (SetTaxRateCommand, politics.set_tax_rate),
    (StartLawCommand, politics.start_law),
    (ProposeBillCommand, politics.propose_bill),
    (WithdrawBillCommand, politics.withdraw_bill),
    (RespondMovementCommand, politics.respond_movement),
    (ResolveIndependenceCommand, politics.resolve_independence),
    (ReleaseRegionCommand, politics.release_region),
    (SplitRegionCommand, politics.split_region),
    (RenameRegionCommand, politics.rename_region),
    (ProposeTreatyCommand, diplomacy.propose_treaty),
    (TreatyActionCommand, diplomacy.treaty_action),
    (ProposePeaceAgreementCommand, diplomacy.propose_peace),
    (ProposeCustomsUnionCommand, diplomacy.propose_customs_union),
    (CustomsUnionActionCommand, diplomacy.customs_union_action),
    (NegotiateLeaseCommand, diplomacy.negotiate_lease),
    (SelectTechCommand, space.select_tech),
    (LaunchMissionCommand, space.launch_mission),
    (SettlementCommand, space.settlement),
    (AckJournalCommand, space.acknowledge_journal),
    (ModuleCommand, modules.module_order),
))
