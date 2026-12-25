"""Orders about research, missions, settlement voyages and the civilian journal."""

from __future__ import annotations

import numpy as np

from game.content.orders.sheet import WeekOrders
from game.core.commands import AckJournalCommand, LaunchMissionCommand, SelectTechCommand, SettlementCommand
from game.economy import farm_pilot as _farm
from game.history import civil_journal as _journal
from game.space import settlement as _settle
from game.space.missions import start_mission
from game.space.tech import select_tech_block


def select_tech(sheet: WeekOrders, cmd: SelectTechCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    # D01: the canonical research rule (prerequisites, era, ownership) from game/space/tech.py.
    # A refused order leaves the current research and all progress untouched.
    if st.m43_farm and cmd.tech_id == _farm.PILOT_TECH.tech_id:
        # ETS-M43-C pilot tech (OFF: an unknown id, refused below as before)
        block = _farm.select_research(st, cid, sheet.player)
        if block is not None:
            sheet.reject(cmd, block)
        else:
            sheet.done(cmd)
        return
    tid, block = select_tech_block(st, cid, cmd.tech_id)
    if block is not None:
        sheet.reject(cmd, block)
    else:
        st.country_active_tech_id[cid] = np.int16(tid)
        if st.m43_farm:
            _farm.on_runtime_tech_selected(st, cid)
        sheet.done(cmd)


def launch_mission(sheet: WeekOrders, cmd: LaunchMissionCommand) -> None:
    st, cid = sheet.st, int(cmd.country_id)
    if st.m2_space_enabled or st.m3_space_race_enabled:
        if start_mission(st, cmd, sheet.host_credits) is not None:
            sheet.done(cmd)
    elif st.country_launchpad_free_slots[cid] > 0:
        st.country_launchpad_free_slots[cid] -= 1
        st.country_missions_launched[cid] += 1
        sheet.done(cmd)


def settlement(sheet: WeekOrders, cmd: SettlementCommand) -> None:
    """ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1 (2035 test start only; OFF: refused with M5B_OFF, nothing changes). The base owner's
    passenger orders; one rule (game.space.settlement) the screen shows."""
    code, evs = _settle.apply_command(sheet.st, int(cmd.country_id), sheet.player, cmd)
    sheet.answer(cmd, code, _settle.OK, evs)


def acknowledge_journal(sheet: WeekOrders, cmd: AckJournalCommand) -> None:
    """ETS-M5A-CIVIL-JOURNAL-R1 (isolated 1957 test setting, OFF: refused with M5A_OFF, nothing changes). The player's "확인" of its
    own journal entry; only the entry's record changes (no money, goods, effect)."""
    code, evs = _journal.ack(sheet.st, int(cmd.country_id), sheet.player, str(cmd.entry_id))
    sheet.answer(cmd, code, _journal.OK, evs)
