"""What the handlers of one week write their answers on."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from game.economy.farm_pilot import owner_change_events
from game.kernel.orders import OrderSheet

if TYPE_CHECKING:
    from game.content.modules import ModuleRuntime
    from game.core.commands import Command
    from game.core.state import SimState
    from game.politics.permissions import Decision


class WeekOrders(OrderSheet):
    def __init__(self, state: "SimState", player: int, modules: "ModuleRuntime | None" = None) -> None:
        super().__init__()
        self.st = state
        self.player = int(player)  # row of the country a human plays, -1 = none
        self.modules = modules  # content modules of this game, None = the game has none
        self.events: list[dict] = []
        self.notes: list[tuple[Command, str, str]] = []  # permissions of the kinds "induce" and "conditional" that were used
        self.region_edits: list[tuple[Command, Any]] = []  # refused region edits with their full verdict, for the window
        self.host_credits: list[tuple[int, float]] = []  # paid to the host of a launch site after every order of the week

    def forbidden(self, cmd: "Command", decision: "Decision | None") -> bool:
        """The one permission gate (design 8.3.15): True = the order is refused; "induce" and "conditional" are noted."""
        if decision is None:
            return False
        if not decision.allowed:
            self.reject(cmd, decision.reason)
            return True
        if decision.level in ("induce", "conditional"):
            self.notes.append((cmd, decision.permission, decision.level))
        return False

    def answer(self, cmd: "Command", code: str, ok: str, events: list[dict]) -> None:
        """For rules that answer with a code of their own: ``ok`` applies the order, anything else is the reason it is refused."""
        if code != ok:
            self.reject(cmd, code)
            return
        self.events.extend(events)
        self.done(cmd)

    def event(self, ev: dict) -> None:
        """An event of an owner change; pilot farms it restored (ETS-M43-C) become events of their own."""
        self.events.extend(owner_change_events(ev))

    def close(self) -> None:
        for host, amount in self.host_credits:
            self.st.country_treasury[host] += amount
        # keep notes only for orders that were actually applied (a later check may still refuse one)
        applied = {id(c) for c in self.applied}
        self.notes = [n for n in self.notes if id(n[0]) in applied]
