# M5D · Celestial and orbital art review

Base `2c04037b7296a951dacea9d02a65afc5abd0fe1d`. This is a standalone inspection tool. There are no changes to the game, templates, asset folders, unlocks or saves. Keep all review ZIPs outside the checkout.

## Reproduce

Run with the project dependencies, Python 3.12, a desktop GL 3.3 context and a fresh output path. The menu probe calls the real `build.m2_app.main()` via Qt Test. The last command adds an independent station diagram to the lunar preview.

```sh
python -m tools.check_surface_data
python -m tools.check_surface_picks
python -m tools.check_surface_menu 2035
python -m tools.check_m5d_space moon.png
python -m tools.check_m5d_space review.png --kits ../m5d-input
```

## What is already on main

[Surface atlas](surface-atlas.md) documents the 9 terrain bodies (385,378 local IDs) and 27 additional solid-body maps (238,490). Use the existing `assets/maps/surfaces.json` and `assets/maps/provinces/catalog.json`. Keep their 623,868 IDs and [credits](../assets/maps/surface_credits) intact. Map-only bodies have no measured elevation layer.

The top row uses MoonRenderer and the existing lunar style at three camera heights above the 1,737.4 km reference sphere. The Apollo 11 centre stays at moon:10023. The first view loads the local NAC patch. The other two use global LOLA. Height is a camera parameter, independent of topographic relief. These are samples of a zoom, with no in-game orbital handoff. See [Moon attribution and processing](../assets/maps/surface_credits/Moon.md).

## Separate inputs for --kits

The command reads these six ZIPs in place. It executes no scripts from them. A mismatch stops the check.

| Archive | Evidence and limits |
|---|---|
| ETS-GFX-S10-41-ASSEMBLY-01-ALL.zip | 41 temporary names, three GLB hashes each. P and M use 1,000 km per unit. S uses 1 m. The Sun sits outside the 41. The name comparison excludes Earth and the four atmospheric or orbital views of Jupiter, Saturn, Uranus and Neptune from the off-world map set. No official ID mappings are supplied. Preserve CREDITS.html and each row's rights file, including modified illustration credits. |
| ETS-GFX-PILOT-C.zip | Original civilian station source. Its SHA-256 and 15 GLBs are checked against the revision manifest. |
| ETS-GFX-STATION-TEXTURE-01.zip | Revision with procedural maps. Check 15 output hashes. The lower row projects the assembly triangles without textures at 16 px/m. Amber indicates the Dock. This is a geometry review and omits material evaluation. |
| ETS-Orbital-Depot-v1.zip | Separate depot modules and default/custom layouts. The README describes original procedural geometry and materials. |
| EarthtoSpace-Orbital-Relay-v1.zip | Separate relay kit. Its README credits NASA Gateway as design reference and describes the review as private. |
| ETS-Structure-Crosscheck-v1.zip | Check relay and depot ZIP hashes against sources.json and the 19-part, 18-link orbital fixture size. The supplied review reports dock_4m, truss_2m and utility_1m fits. Its Blender interference tests were not rerun here. |

Station coordinates are right-handed, +Y up, metres. At each of three levels, compare Core mounts with Dock, Habitat and both Solar bases in assembly space. Require reciprocal roles, unit scale, coincident origins, equal up and opposite +Z. The station stays 26 × 5.56 × 14.20 m with 33,352 / 10,976 / 1,688 triangles. The last is the distant visual proxy. The station has no surface IDs. Pilot C sockets do not establish compatibility with the separate relay/depot standard.

This dry run is limited to the supplied layouts, one lunar renderer and one station at a time. No production scene budget or engine distance threshold was found on the base. The depot README suggests trying L0 at 220 px and an icon below 70 px for crowds. Those suggestions do not define a station policy. No physical docking, frame-rate, VRAM, Windows, hardware GPU, redistribution clearance or gameplay certification follows from these checks.
