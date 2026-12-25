"""Core simulation container, constants, deterministic RNG, loader, and engine.

ETS-20-E01: the names below are imported when they are first used (PEP 562), not when any ``game.core`` submodule is.
Importing this package used to run engine -> economy / politics / space / ... -> game.core again, so a fresh interpreter that
started from a content package (``import game.economy``) met half-initialised modules and failed. Now a content module gets
only the submodule it names, and the order of the first imports no longer matters. ``from game.core import SimState`` and the
other public names work as before.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the same names for type checkers and for packaging tools that read the bytecode (PyInstaller)
    from game.core.commands import (
        PRIORITY_L1,
        PRIORITY_L2,
        PRIORITY_L3,
        PRIORITY_L4,
        BuildModuleCommand,
        ChangePMCommand,
        CloseTradeRouteCommand,
        Command,
        LaunchMissionCommand,
        OpenTradeRouteCommand,
        SafetyMode,
        SelectTechCommand,
        SetTaxRateCommand,
        StartLawCommand,
        hash_command_log,
        sort_commands,
    )
    from game.core.constants import (
        GOOD_BASE_PRICES,
        GOOD_CODE_BY_ID,
        GOOD_COUNT,
        GOOD_ID_BY_CODE,
        GOOD_IS_LOCAL,
        GOOD_IS_STOCKPILE,
        OWNER_CORP,
        OWNER_COUNTRY,
        OWNER_POP,
        PROFESSION_COUNT,
        PhasePenalty,
        ReserveLimits,
        decode_owner_entity_id,
        encode_owner_entity_id,
    )
    from game.core.engine import SimulationCore
    from game.core.loader import load_scenario_into_state
    from game.core.snapshot import StateSnapshot
    from game.core.state import SimState

_HOME = {
    "game.core.commands": (
        "PRIORITY_L1", "PRIORITY_L2", "PRIORITY_L3", "PRIORITY_L4", "BuildModuleCommand", "ChangePMCommand",
        "CloseTradeRouteCommand", "Command", "LaunchMissionCommand", "OpenTradeRouteCommand", "SafetyMode",
        "SelectTechCommand", "SetTaxRateCommand", "StartLawCommand", "hash_command_log", "sort_commands"),
    "game.core.constants": (
        "GOOD_BASE_PRICES", "GOOD_CODE_BY_ID", "GOOD_COUNT", "GOOD_ID_BY_CODE", "GOOD_IS_LOCAL", "GOOD_IS_STOCKPILE",
        "OWNER_CORP", "OWNER_COUNTRY", "OWNER_POP", "PROFESSION_COUNT", "PhasePenalty", "ReserveLimits",
        "decode_owner_entity_id", "encode_owner_entity_id"),
    "game.core.engine": ("SimulationCore",),
    "game.core.loader": ("load_scenario_into_state",),
    "game.core.snapshot": ("StateSnapshot",),
    "game.core.state": ("SimState",),
}
_MODULE_OF = {name: module for module, names in _HOME.items() for name in names}

__all__ = sorted(_MODULE_OF)


def __getattr__(name: str):
    module = _MODULE_OF.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
