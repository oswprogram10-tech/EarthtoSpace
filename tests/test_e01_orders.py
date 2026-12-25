"""ETS-20-E01: one desk for every order."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path

from game.content.orders import DESK
from game.content.orders.sheet import WeekOrders
from game.core import commands as C
from game.core.engine import SimulationCore
from game.kernel.orders import UNKNOWN_ORDER

ROOT = Path(__file__).resolve().parents[1]


def test_every_order_of_the_game_has_exactly_one_handler():
    orders = {v for v in vars(C).values() if isinstance(v, type) and issubclass(v, C.Command) and v is not C.Command}
    assert DESK.types == orders and len(orders) == 27  # the 26 of 1.0 and ModuleCommand (refused while no module is on)


def test_an_order_nobody_registered_is_refused_and_told():
    @dataclass(frozen=True)
    class Strange(C.Command):  # of no kind the game knows
        country_id: int = 0
        priority: int = 0
        type_id: int = 9999

        def to_log_key(self):
            return "strange"

    core = SimulationCore.load_scenario(ROOT / "data/scenario_2035.json", seed=42)
    before, order = core.get_state_hash(), Strange()
    core.enqueue_commands([order])
    assert core.apply_pending_commands() == []
    assert core.last_command_rejections == [(order, UNKNOWN_ORDER)] and core.get_state_hash() == before


def test_the_sheet_answers_in_one_of_two_ways():
    assert [n for n, _ in inspect.getmembers(WeekOrders, inspect.isfunction) if not n.startswith("_")] == [
        "answer", "close", "done", "event", "forbidden", "reject"]
