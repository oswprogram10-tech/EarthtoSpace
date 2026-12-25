"""ETS-20-E01: which layer may use which. The layers and the import reader are those of ``tools/module_map.py``.

A module uses its own layer and the ones below it. The pairs in ``UPWARD`` are the ones left over from 1.0, each with the reason it
is still there; the list may only get shorter. A new pair fails here, and so does a listed one that no longer exists.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import module_map  # noqa: E402

UPWARD = {
    ("game.core.blocks", "game.content.blocks"): "the one door from the data model to the registered parts (by design)",
    ("game.core.layout", "game.population.income_ledger"): "keeps the ledger rows in step when the row order changes",
    ("game.core.layout", "game.population.movement_ledger"): "the same for the movement ledger",
    ("game.core.map_markers", "game.core.engine"): "old saves without markers: reads them from a fresh start of the scenario",
    ("game.economy.relief_pilot", "game.core.engine"): "forecast: plays a copy of the game forward",
    ("game.economy.forecast_pair", "game.core.engine"): "the same, in a second process",
    ("game.economy.forecast_pair", "game.core.forecast_worker"): "the start file of that process",
    ("game.economy.forecast_pair", "build.numba_cache"): "compiled code for that process",
    ("game.economy.procurement_check", "game.core.construction_status"): "one shared text",
    ("game.space.supply_readiness", "game.core.engine"): "two constants of the 2035 lunar base rule",
    ("game.space.settlement_r1_convert", "game.core.persistence"): "converter of old test saves: opens and writes files",
    ("game.history.belgium_pilot", "game.core.experiment_save"): "session kind of its own save envelope",
    ("endgame.save", "game.core.experiment_save"): "marks of the 2100 record around a save",
    ("game.body_assets.contract", "build.numba_cache"): "folder of the program files",
    ("game.renderer.asteroids.surface", "build.numba_cache"): "folder of the program files",
    ("game.surface_hub", "game.ui.scenario_meta"): "opens the window that shows the surface",
}


def _pairs(edges):
    return {(e.user, e.used) for e in edges}


def test_every_module_belongs_to_a_layer():
    assert [m for m in module_map.modules(ROOT) if not module_map.layer_of(m) and m not in ("game",)] == []


def test_no_new_import_from_a_lower_layer_to_a_higher_one():
    found = _pairs(module_map.upward(ROOT))
    assert found - set(UPWARD) == set(), "a lower layer imports a higher one"
    assert set(UPWARD) - found == set(), "no longer there: take it off the list"


def test_the_engine_core_uses_nothing_of_the_game():
    allowed = set(sys.stdlib_module_names) | {"numpy", "numba", "msgpack", "zstandard"}
    for path in sorted((ROOT / "game" / "kernel").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert n.startswith("game.kernel") or n.split(".")[0] in allowed, f"{path.name}: {n}"


def test_the_engine_core_names_no_content():
    """No scenario, country, good, planet or data file of EarthtoSpace in the code of the core (comments may explain with them)."""
    words = ("1836", "1957", "2035", "scenario_", "goods.", "building.", "law.", "earth", "data/")
    for path in sorted((ROOT / "game" / "kernel").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))
                and n.body and isinstance(n.body[0], ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                assert not [w for w in words if w in node.value.lower()], f"{path.name}:{node.lineno}: {node.value!r}"


def test_the_ai_never_reaches_the_state_or_the_engine():
    """The AI sees a snapshot and answers with orders, like a player."""
    bad = {"game.core.state", "game.core.engine", "game.core.persistence", "game.core.loader", "game.content"}
    for e in module_map.edges(ROOT):
        if module_map.layer_of(e.user) == "ai":
            assert not any(e.used == b or e.used.startswith(b + ".") for b in bad), e


def test_drawing_code_never_reaches_the_engine():
    for e in module_map.edges(ROOT):
        if module_map.layer_of(e.user) == "render":
            assert e.used not in ("game.core.state", "game.core.engine", "game.core.persistence", "game.core.loader"), e


def test_only_the_worker_of_the_window_holds_a_running_game():
    """In the windows one module owns the running game; the others get the views it sends."""
    users = {e.user for e in module_map.edges(ROOT) if module_map.layer_of(e.user) == "ui"
             and e.used in ("game.core.engine", "game.core.state", "game.core.persistence", "game.core.loader")}
    assert users == {"game.ui.worker"}
