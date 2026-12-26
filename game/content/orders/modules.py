"""Orders of content modules. The player and the AI give the same ``ModuleCommand``; both meet the same questions in the same order."""

from __future__ import annotations

from typing import TYPE_CHECKING

from game.content.modules import OFF, PLAYER_ONLY
from game.politics import permissions as _perm

if TYPE_CHECKING:
    from game.content.orders.sheet import WeekOrders
    from game.core.commands import ModuleCommand


def module_order(w: "WeekOrders", cmd: "ModuleCommand") -> None:
    c, args = int(cmd.country_id), dict(cmd.args)
    found = OFF if w.modules is None else w.modules.find_order(cmd.module_id, cmd.action)
    if isinstance(found, str):
        w.reject(cmd, found)
        return
    spec, order = found
    if order.player_only and c != w.player:
        w.reject(cmd, PLAYER_ONLY)
        return
    if order.permission and w.forbidden(cmd, _perm.decide(w.st, c, order.permission)):
        return
    why = w.modules.why_not(spec, order, c, args) or w.modules.carry_out(spec, order, c, args, w.events)
    if why is not None:
        w.reject(cmd, why)
        return
    w.done(cmd)
