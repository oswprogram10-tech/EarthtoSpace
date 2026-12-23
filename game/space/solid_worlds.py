"""ETS-M5B-SOLID-WORLD-EXPANSION-R1: the 31 solid bodies that so far had only a surface map, for ``game.space.frontier``.

Data: ``data/m5b/solid_worlds.json`` (built by ``tools/m5b_solid_catalog.py`` from public JPL numbers). A new base gets a
level-0 plot for each facility whose recipe is the same at every existing space base; ice, metal or gas extraction is not
among them, because what a body yields has not been decided."""

from __future__ import annotations

from game.space.frontier import ROOT, WorldAdapter

WORLD_ADAPTER = WorldAdapter(
    kind="solid",
    catalog=ROOT / "data" / "m5b" / "solid_worlds.json",
    solid=True,
    plots=("building.radiator_array", "building.space_reactor", "building.life_support_plant",
           "building.space_hab_module", "building.radiation_shield_dome"),
)
