"""The optional state blocks of the game, in the order of the state hash, the error texts and the money count (ETS-20-E01).

Each entry replaces the hand-written branch the block had in the hash, the save, the load, the load checks, the snapshot and the
system totals. The order is the order those branches had; changing it changes the hash of every game that has two blocks on.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from game.kernel.blocks import BlockSet, StateBlock
from game.kernel.records import RecordRules, freeze

DAMAGED = (KeyError, TypeError, ValueError)  # the error of every module below is a ValueError


# The rules are fetched by ordinary imports inside functions: a setting that is off costs no import, and the packaging tool,
# which follows import statements only, still finds every module.
def _pol21():
    from game.politics import pol21

    return pol21


def _farm():
    from game.economy import farm_pilot

    return farm_pilot


def _treaty():
    from game.diplomacy import treaties

    return treaties


def _relief():
    from game.economy import relief_pilot

    return relief_pilot


def _journal():
    from game.history import civil_journal

    return civil_journal


def _settlement():
    from game.space import settlement

    return settlement


def _power():
    from game.economy import power_rules

    return power_rules


def _delivery():
    from game.economy import delivery_settlement

    return delivery_settlement


def _resources():
    from game.history import resource_discovery

    return resource_discovery


def _bills_view(state: Any) -> Any:
    if "bills" not in state.pol21:
        return None
    from game.politics.bills import view

    return view(state)


def _civil_view(state: Any) -> Any:
    if "civil" not in state.pol21:
        return None
    from game.politics.civil_transition import view

    return view(state)


def _relief_goods(state: Any) -> Iterator[tuple[int, float]]:
    """Delivered relief grain that is held for the relief service."""
    from game.economy.relief_pilot import _good, relief_stock

    yield _good(), relief_stock(state)


def _settlers_cash(state: Any) -> float:
    """Cash travelling with settlers who left their cohort and have not landed."""
    from game.space.settlement import cash_in_transit

    return cash_in_transit(state)


MODULES = RecordRules("module_blocks")

BLOCKS = BlockSet((
    StateBlock("politics.pol21", "pol21", _pol21, "정치 런타임(2.1B/C)", DAMAGED,
               views={"pol21": lambda st: _pol21().view(st), "bills": _bills_view, "civil": _civil_view}),
    StateBlock("economy.farm_pilot", "m43_farm", _farm, "농업 시험판(M4-3C)", DAMAGED,
               views={"farm_pilot": lambda st: _farm().view(st)}),
    StateBlock("diplomacy.treaty_pilot", "m44_treaty", _treaty, "조약 시험판(M4-4A)", DAMAGED,
               views={"treaty": lambda st: _treaty().view(st)}),
    StateBlock("economy.relief_pilot", "m45_relief", _relief, "구호 조달 시험판(M4-5)", DAMAGED, goods=_relief_goods,
               views={"relief": lambda st: _relief().view(st)}),
    StateBlock("history.civil_journal", "m5a_journal", _journal, "역사 저널 시험판(M5-A)", DAMAGED),
    StateBlock("space.settlement", "m5b_settlement", _settlement, lambda raw: f"{_settlement().block_name(raw)}(M5-B)", DAMAGED,
               money=_settlers_cash),
    StateBlock("economy.power_rules", "m5b_power", _power, "[잘못된 저장] 전력 규칙 시험(M5-B)", DAMAGED),
    StateBlock("economy.delivery_settlement", "m5c_delivery", _delivery, "[잘못된 저장] 생명유지 실인도 정산 시험(M5-C)",
               (*DAMAGED, OverflowError)),
    StateBlock("history.resource_discovery", "m46_resources", _resources, "자원 발견 시험판(M4-6)", DAMAGED,
               views={"resources": lambda st: _resources().view(st)}),
    # every module that came after 1.0, one record each (game.content.modules); last, so it moves no older hash
    StateBlock("kernel.modules", "module_blocks", lambda: MODULES, "추가 모듈", DAMAGED, money=MODULES.money, goods=MODULES.goods,
               views={"modules": lambda st: freeze(st.module_blocks)}),
))
