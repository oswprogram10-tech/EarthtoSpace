"""ETS-20-E01: every module of the game can be imported first, and importing one does not start the others.

Before, ``game/core/__init__.py`` pulled in the engine, the loader and the snapshot whatever was asked for, and the engine
pulls in every rule module. A program or test that began with ``import game.economy`` therefore failed with a circular import (35
of 232 modules), and it worked only where ``game.core`` happened to come first.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import module_map  # noqa: E402


def test_no_module_needs_itself_to_be_imported():
    assert module_map.cycles(module_map.import_graph(ROOT)) == []


def test_the_cycle_finder_finds_one():
    assert module_map.cycles({"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}}) == [["a", "b", "c"]]
    assert module_map.cycles({"a": {"b"}, "b": {"c"}, "c": set()}) == []


@pytest.mark.parametrize("module", ["game.economy", "game.population", "game.space", "game.geo.regions", "game.politics",
                                    "game.diplomacy.treaties", "game.core.state", "game.core.persistence"])
def test_a_module_can_be_the_first_one_imported(module):
    r = subprocess.run([sys.executable, "-c", f"import {module}"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]


def test_the_data_model_does_not_start_the_engine():
    code = ("import sys, game.core.state, game.core.commands, game.core.constants\n"
            "print([m for m in ('game.core.engine', 'game.economy.market', 'PySide6', 'moderngl') if m in sys.modules])")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip() == "[]"


def test_the_package_offers_the_same_names_as_before():
    import game.core as core

    assert sorted(core.__all__) == [
        "BuildModuleCommand", "ChangePMCommand", "CloseTradeRouteCommand", "Command", "GOOD_BASE_PRICES", "GOOD_CODE_BY_ID",
        "GOOD_COUNT", "GOOD_ID_BY_CODE", "GOOD_IS_LOCAL", "GOOD_IS_STOCKPILE", "LaunchMissionCommand", "OWNER_CORP",
        "OWNER_COUNTRY", "OWNER_POP", "OpenTradeRouteCommand", "PRIORITY_L1", "PRIORITY_L2", "PRIORITY_L3", "PRIORITY_L4",
        "PROFESSION_COUNT", "PhasePenalty", "ReserveLimits", "SafetyMode", "SelectTechCommand", "SetTaxRateCommand", "SimState",
        "SimulationCore", "StartLawCommand", "StateSnapshot", "decode_owner_entity_id", "encode_owner_entity_id",
        "hash_command_log", "load_scenario_into_state", "sort_commands"]
    for name in core.__all__:
        assert getattr(core, name) is not None, name
    with pytest.raises(AttributeError):
        core.nothing_of_that_name  # noqa: B018
