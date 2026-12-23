"""ETS-M5B-GIANT-R2: the giant-orbit adapter by itself (its data, and that it cannot touch anything else).

The played tests are in test_m5b_giant_frontier.py; they need the shared rules of the solid-worlds branch."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

import game.core.engine  # noqa: F401  (engine before game.space)
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.space import giant_orbital as G
from game.space import settlement as S

ROOT = Path(__file__).resolve().parents[1]
SCEN = str(ROOT / "data" / "scenario_2035.json")


def _raw() -> dict:
    return json.loads(G.DATA_PATH.read_text(encoding="utf-8"))


def test_catalog_is_four_orbits_and_gives_nothing_away():
    rows = G.load_catalog()
    assert tuple(r["body_id"] for r in rows) == G.BODIES and _raw()["status"] == "CANDIDATE_OFF"
    assert [r["leg_from_leo"]["synodic_weeks"] for r in rows][0] == 57  # design 9.5
    for r in rows:
        assert not {"owner", "owner_country", "pops", "buildings", "stockpiles", "provinces", "market", "surface_map"} & set(r)
        assert {"outer_moon_hub", "orbital_technology", "station_orbit"} <= set(r["design_conditions"])
    assert [("active_magnetic_shielding" in r["design_conditions"]) for r in rows] == [True, False, False, False]


@pytest.mark.parametrize("change", [
    lambda b: b[0].update(owner_country="USA"), lambda b: b[0].update(gravity_g=2.5), lambda b: b[0].pop("parent_id"),
    lambda b: b[0].update(design_conditions=[]), lambda b: b[0].update(design_conditions=["nothing"]),
    lambda b: b[0].update(body_class="planet"), lambda b: b[0]["leg_from_leo"].update(window_offset=57),
    lambda b: b[0]["leg_from_leo"].update(transit_weeks=True), lambda b: b[0].update(solar_flux=float("nan")),
    lambda b: b.pop(), lambda b: b.reverse(), lambda b: b[1].update(body_id="titan")])
def test_catalog_refuses_other_shapes(tmp_path, change):
    raw = _raw()
    change(raw["bodies"])
    f = tmp_path / "x.json"
    f.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(G.GiantOrbitalError):
        G.load_catalog(f)


def test_the_module_has_no_copy_of_a_shared_rule():
    """R1's defects: a process-wide SITES extension, rows a plain save could carry, its own founding without staff rules."""
    tree = ast.parse(Path(G.__file__).read_text(encoding="utf-8"))
    names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    assert names == {"GiantOrbitalError", "_typed", "load_catalog", "world_adapter", "orbit_errors"}
    stores = [n for n in ast.walk(tree) if isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(n.ctx, ast.Store)]
    assert stores == []  # nothing outside its own locals is ever assigned: no state row, no other module's table


def test_importing_and_using_it_changes_no_other_game(tmp_path):
    plain = SimulationCore.load_scenario(SCEN, seed=1000)
    plain.set_player_country(0)
    sites, h, data = S.SITES, plain.get_state_hash(), save_simulation(plain, tmp_path / "a.sav").read_bytes()
    G.load_catalog()
    try:
        G.world_adapter()
    except G.GiantOrbitalError:
        pass
    assert S.SITES is sites and [s.kind for s in sites] == [s.kind for s in (S.SHACKLETON, S.ARCADIA, S.TRANQUILLITATIS, S.BENNU)]
    assert plain.get_state_hash() == h and save_simulation(plain, tmp_path / "b.sav").read_bytes() == data
    back = load_simulation(tmp_path / "b.sav").state
    assert not any("jupiter" in c or "saturn" in c or "uranus" in c or "neptune" in c for c in back.region_idx_to_code)


def test_a_normal_game_does_not_load_it_or_know_a_giant():
    code = ("import sys, game.core.engine as e; c = e.SimulationCore.load_scenario('data/scenario_2035.json', seed=1); "
            "assert c.state.region_id.shape[0] == 14; from game.space import settlement as S; assert len(S.SITES) == 4")
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=120)
    for name in ("scenario_1836", "scenario_1957", "scenario_2035", "m1_scenario"):
        text = (ROOT / "data" / f"{name}.json").read_text(encoding="utf-8")
        assert not any(b in text for b in G.BODIES)


def test_it_refuses_a_core_that_does_not_know_orbits():
    """Never registered as solid ground: without the shared change there is no adapter at all."""
    try:
        from game.space.frontier import WorldAdapter
    except ImportError:
        WorldAdapter = None
    if WorldAdapter is not None and "orbit" in WorldAdapter.__dataclass_fields__:
        a = G.world_adapter()
        assert (a.kind, a.solid, a.orbit, a.plots) == (G.KIND, False, True, G.PLOTS)
    else:
        with pytest.raises(G.GiantOrbitalError):
            G.world_adapter()
