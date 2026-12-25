"""Orders about treaties, peace agreements, customs unions and leased launch sites.

The treaty orders belong to an isolated test setting (ETS-M44; OFF: refused with M44A_OFF and nothing changes). One rule per
subject for every country, player or AI: the ``action_block`` of its module, with the codes the UI and the AI see.
"""

from __future__ import annotations

from game.content.orders.sheet import WeekOrders
from game.core.commands import (
    CustomsUnionActionCommand,
    NegotiateLeaseCommand,
    ProposeCustomsUnionCommand,
    ProposePeaceAgreementCommand,
    ProposeTreatyCommand,
    TreatyActionCommand,
)
from game.diplomacy import customs_union as _customs
from game.diplomacy import peace_civil as _peace
from game.diplomacy import treaties as _treaties
from game.space.leases import cancel_lease_treaty, sign_lease_treaty


def propose_treaty(sheet: WeekOrders, cmd: ProposeTreatyCommand) -> None:
    code, evs = _treaties.apply(sheet.st, int(cmd.country_id), "propose", partner=int(cmd.partner_country_id),
                                clause=str(cmd.clause_id), entry_delay=cmd.entry_delay_weeks, duration=cmd.duration_weeks)
    sheet.answer(cmd, code, _treaties.OK, evs)


def treaty_action(sheet: WeekOrders, cmd: TreatyActionCommand) -> None:
    code, evs = _treaties.apply(sheet.st, int(cmd.country_id), str(cmd.action), int(cmd.treaty_id))
    sheet.answer(cmd, code, _treaties.OK, evs)


def propose_peace(sheet: WeekOrders, cmd: ProposePeaceAgreementCommand) -> None:
    """The terms are checked first, then the one treaty rule."""
    rep = grant = admin = None
    if cmd.reparation_payer_id >= 0:
        rep = _peace.Reparation(int(cmd.reparation_payer_id), float(cmd.reparation_amount), int(cmd.reparation_count),
                                int(cmd.reparation_first_offset), int(cmd.reparation_interval_weeks))
    if cmd.grant_funder_id >= 0:
        grant = _peace.Reconstruction(int(cmd.grant_funder_id), tuple(int(r) for r in cmd.grant_region_ids),
                                      float(cmd.grant_weekly), int(cmd.grant_weeks))
    if cmd.admin_country_id >= 0:
        admin = _peace.CivilAdmin(int(cmd.admin_country_id), tuple(int(r) for r in cmd.admin_region_ids))
    code, evs = _peace.propose(sheet.st, int(cmd.country_id), int(cmd.partner_country_id), int(cmd.entry_delay_weeks),
                               int(cmd.duration_weeks), rep, grant, admin)
    sheet.answer(cmd, code, _treaties.OK, evs)


def propose_customs_union(sheet: WeekOrders, cmd: ProposeCustomsUnionCommand) -> None:
    code, evs = _customs.apply(sheet.st, int(cmd.country_id), "cu_propose", invitees=tuple(cmd.invitee_country_ids),
                               cet_rate=cmd.cet_rate, excluded_goods=tuple(cmd.excluded_goods),
                               excluded_regions=tuple(cmd.excluded_region_uids), entry_delay=cmd.entry_delay_weeks,
                               duration=cmd.duration_weeks)
    sheet.answer(cmd, code, _treaties.OK, evs)


def customs_union_action(sheet: WeekOrders, cmd: CustomsUnionActionCommand) -> None:
    code, evs = _customs.apply(sheet.st, int(cmd.country_id), str(cmd.action), int(cmd.union_id))
    sheet.answer(cmd, code, _treaties.OK, evs)


def negotiate_lease(sheet: WeekOrders, cmd: NegotiateLeaseCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    if cmd.action.upper() in ("SIGN", "PROPOSE"):
        entry = sign_lease_treaty(st, cid, int(cmd.host_country_id), int(cmd.host_region_id), float(cmd.weekly_fee))
        if entry is not None:
            sheet.events.append({"type": "LEASE_SIGNED", **entry})
            sheet.done(cmd)
        else:
            sheet.reject(cmd, "LEASE_CONSENT_DENIED")
    elif cmd.action.upper() == "CANCEL":
        if cancel_lease_treaty(st, cid, int(cmd.host_region_id)):
            sheet.done(cmd)
        else:
            sheet.reject(cmd, "LEASE_CANCEL_INVALID")
