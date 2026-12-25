"""Orders about taxes, laws, bills, political movements, independence and the shape of regions."""

from __future__ import annotations

import numpy as np

from game.content.orders.sheet import WeekOrders
from game.core.commands import (
    ProposeBillCommand,
    ReleaseRegionCommand,
    RenameRegionCommand,
    ResolveIndependenceCommand,
    RespondMovementCommand,
    SetTaxRateCommand,
    SplitRegionCommand,
    StartLawCommand,
    WithdrawBillCommand,
)
from game.core.constants import LAW_SLOT_AI, LAW_SLOT_LIFE_SUPPORT, LAW_SLOT_SPACE
from game.politics.independence import release_region_as_subject, resolve_independence_crisis
from game.politics.laws import start_law_enactment

# M1 only (no politics model): law -> (number of the law being enacted, slot, value it sets at once)
_M1_LAWS = {
    "law.ppp_space_consortium": (0, LAW_SLOT_SPACE, 1),
    "law.public_life_support": (1, LAW_SLOT_LIFE_SUPPORT, 1),
    "law.agentic_ai_charter": (2, LAW_SLOT_AI, 2),
}


def _region_index_of_uid(st, region_uid: int) -> int:
    hit = np.flatnonzero(st.region_uid == int(region_uid))
    return int(hit[0]) if hit.size else -1


def set_tax_rate(sheet: WeekOrders, cmd: SetTaxRateCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    st.country_tax_level[cid] = np.int8(max(1, min(5, int(cmd.new_tax_level))))
    if cmd.pause_construction is not None:
        st.country_construction_paused[cid] = 1 if cmd.pause_construction else 0
    sheet.done(cmd)


def start_law(sheet: WeekOrders, cmd: StartLawCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    # ETS-M5C-APPROVED-ERA-COMMAND-GATE-R1: the same validator as the screen list, the AI, the weekly
    # enactment step and loading a save (a hidden option is not the guarantee); a refusal changes nothing
    from game.politics.law_gate import start_block

    gate = start_block(st, cid, cmd.law_id)
    if gate is not None:
        sheet.reject(cmd, gate)
        return
    if st.pol21:
        # R01 (11.8.6): while M4-2.1C is on, the 23 priority slots change only through bills; the old
        # immediate path (and its progress carry-over) is closed for every country, player or AI.
        from game.politics.bills import legacy_command_block

        blk = legacy_command_block(st, cmd.law_id)
        if blk is not None:
            sheet.reject(cmd, blk)
            return
    if st.m2_politics_enabled or st.m3_politics_enabled:
        if start_law_enactment(st, cid, cmd.law_id):
            sheet.done(cmd)
    elif cmd.law_id in _M1_LAWS:
        lid_num, slot, val = _M1_LAWS[cmd.law_id]
        st.country_enacting_law_id[cid] = np.int16(lid_num)
        st.country_laws[cid, slot] = np.int16(val)
        sheet.done(cmd)


def propose_bill(sheet: WeekOrders, cmd: ProposeBillCommand) -> None:
    """M4-2.1C (experimental): only the player's own country; the same codes the UI and AI see."""
    from game.politics import bills

    cid = int(cmd.country_id)
    code, _why, bill = bills.propose(sheet.st, cid, cmd.law_id, cid == sheet.player)
    sheet.answer(cmd, code, bills.OK, [{"type": "BILL_PROPOSED", "country_id": cid, "bill_id": bill}])


def withdraw_bill(sheet: WeekOrders, cmd: WithdrawBillCommand) -> None:
    from game.politics import bills

    cid = int(cmd.country_id)
    code, _why = bills.withdraw(sheet.st, cid, int(cmd.bill_id), cid == sheet.player)
    sheet.answer(cmd, code, bills.OK, [{"type": "BILL_WITHDRAWN", "country_id": cid, "bill_id": int(cmd.bill_id)}])


def respond_movement(sheet: WeekOrders, cmd: RespondMovementCommand) -> None:
    """ETS-M44-CIVIL-TRANSITION (OFF: refused with CIVIL_OFF and nothing changes). Any government, player or AI, answers its own
    movements through the same rule the UI and the AI read."""
    from game.politics import civil_transition as civil

    code, evs = civil.respond(sheet.st, int(cmd.country_id), int(cmd.movement_id), str(cmd.response),
                              list(cmd.categories) if cmd.categories else None)
    sheet.answer(cmd, code, civil.OK, evs)


def resolve_independence(sheet: WeekOrders, cmd: ResolveIndependenceCommand) -> None:
    res = resolve_independence_crisis(sheet.st, cmd)
    if res is not None:
        sheet.event(res)
        sheet.done(cmd)
    else:
        sheet.reject(cmd, "INVALID_INDEPENDENCE_RESOLUTION")


def release_region(sheet: WeekOrders, cmd: ReleaseRegionCommand) -> None:
    res = release_region_as_subject(sheet.st, cmd)
    if res is not None:
        sheet.event(res)
        sheet.done(cmd)
    else:
        sheet.reject(cmd, "INVALID_REGION_RELEASE")


def split_region(sheet: WeekOrders, cmd: SplitRegionCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    # region_edit imports game.core.constants, which initializes this package.
    from game.geo.region_edit import apply_split

    verdict, new_r = apply_split(st, cmd, sheet.player)
    if verdict.ok:
        r_old = _region_index_of_uid(st, int(cmd.region_uid))
        sheet.events.append({
            "type": "REGION_SPLIT", "country_id": cid, "region_uid": int(cmd.region_uid),
            "region_id": r_old, "new_region_uid": int(st.region_uid[new_r]), "new_region_id": int(new_r),
            "new_region_name": str(st.region_display_names[new_r]),
            "region_name": str(st.region_display_names[r_old]),
            "provinces_moved": len({int(u) for u in cmd.province_uids}),
        })
        sheet.done(cmd)
    else:
        sheet.region_edits.append((cmd, verdict))
        sheet.reject(cmd, f"REGION_EDIT_{verdict.code}")


def rename_region(sheet: WeekOrders, cmd: RenameRegionCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    from game.geo.region_edit import apply_rename

    verdict = apply_rename(st, cmd, sheet.player)
    if verdict.ok:
        r_idx = _region_index_of_uid(st, int(cmd.region_uid))
        sheet.events.append({
            "type": "REGION_RENAMED", "country_id": cid, "region_uid": int(cmd.region_uid),
            "region_id": r_idx, "new_name": str(st.region_display_names[r_idx]),
        })
        sheet.done(cmd)
    else:
        sheet.region_edits.append((cmd, verdict))
        sheet.reject(cmd, f"REGION_EDIT_{verdict.code}")
