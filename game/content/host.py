"""What this game offers to a content module: the facts every ``ModuleSet`` is checked against (ETS-20-E01).

The catalogs here are an index of permanent ids, so that a module or a data pack that names a good, a law or a scenario which does
not exist is refused at registration. The values stay where the rules read them (``game.core.constants``, ``game.core.buildings``,
``game.space.tech``, ...); they are not repeated here. Goods, facilities, technologies, laws and missions are CLOSED: arrays and
rules hold them in tables of fixed size, so a definition alone would do nothing. The owner of the area opens such a kind when its
tables can grow (docs/dev/MODULES.md).
"""

from __future__ import annotations

import dataclasses
from functools import cache

from game.content.blocks import BLOCKS
from game.content.scenarios import SCENARIOS
from game.content.week import STAGES
from game.core.buildings import BUILDING_CONSTRUCTION_SPECS, BUILDING_KEY_ALIASES, canonical_building_key
from game.core.constants import GOOD_CODE_BY_ID
from game.core.state import SimState
from game.kernel.catalog import Catalog, Catalogs, Definition, Schema
from game.kernel.modules import HostFacts, ModuleSet, ModuleSpec
from game.politics.laws import LAW_OPTION_BY_ID
from game.politics.permissions import matrix
from game.space.missions import ALL_MISSION_SPECS
from game.space.tech import TECH_SPECS

CLOSED = frozenset({"good", "building", "tech", "law", "mission"})
MONEY = frozenset({"country_treasury", "country_investment_pool", "corp_capital", "bldg_cash_reserve", "bldg_reserved_cash", "pop_cash",
                   "escrow_amount_money", "construction_queue", "tick_money_minted", "tick_money_burned"})
GOODS = frozenset({"region_stockpile", "region_local_goods", "escrow_qty", "bldg_prev_tick_actual_output", "market_inbound_general_supply",
                   "tick_goods_produced", "tick_goods_consumed", "tick_goods_lost"})
PEOPLE = frozenset({"pop_size", "pop_region_id", "pop_profession", "bldg_employed_by_prof"})
TIME = frozenset({"current_week", "rng_state", "seed", "era", "start_year"})


def _numbers() -> frozenset[str]:
    """Permanent numbers and their counters: whoever changes one breaks every reference to it."""
    return frozenset(f.name for f in dataclasses.fields(SimState) if f.name.endswith(("_uid", "_id_by_code")) or f.name in (
        "pop_id", "bldg_id", "region_id", "country_id", "escrow_cargo_id", "escrow_next_cargo_id"))


@cache
def facts() -> HostFacts:
    def plain(kind: str, ids, aliases=None, numbered: bool = False) -> Catalog:
        return Catalog(Schema(kind), [Definition(kind, i, number=n if numbered else None) for n, i in enumerate(ids)], aliases)

    old_keys = {k: canonical_building_key(k) for k in BUILDING_KEY_ALIASES if canonical_building_key(k) != k}
    return HostFacts(
        steps=frozenset(s for _stage, steps in STAGES for s in steps),
        fields=frozenset(f.name for f in dataclasses.fields(SimState)),
        ledgers=MONEY | GOODS | PEOPLE | TIME | _numbers() | BLOCKS.fields,
        permissions=frozenset(matrix()),
        closed=CLOSED,
        catalogs=Catalogs.of(
            plain("good", GOOD_CODE_BY_ID, numbered=True),
            plain("building", BUILDING_CONSTRUCTION_SPECS, old_keys),
            plain("tech", [t.tech_id for t in TECH_SPECS], numbered=True),
            plain("law", LAW_OPTION_BY_ID),
            plain("mission", ALL_MISSION_SPECS),
            SCENARIOS))


def module_set(*specs: ModuleSpec) -> ModuleSet:
    """The modules checked against this game and against each other. Raises ``RegistrationError`` with what is wrong."""
    return ModuleSet(specs, facts())
