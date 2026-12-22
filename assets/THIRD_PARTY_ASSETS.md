# Third-party assets

Map data: **Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.**
Natural Earth data is in the public domain (https://www.naturalearthdata.com/about/terms-of-use/).
Machine-readable ledger: `assets/manifest/earth_assets.json`. Build: `tools/build_earth_map.py`.

| Source | Version | Download | SHA-256 (zip) | Used |
|---|---|---|---|---|
| ne_10m_admin_1_states_provinces | 5.1.1 | https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_1_states_provinces.zip | `efc59726337323058f9446210adc96673179cd344e053666ee3d28cb58ba2b05` | yes |
| ne_10m_coastline | 5.0.0-pre9 | https://naciscdn.org/naturalearth/10m/physical/ne_10m_coastline.zip | `bfa04cdbcbef07ef90dfca1dabb48062eca29900a113df0f389303e255484017` | reference only |
| ne_10m_lakes | 5.0.0 | https://naciscdn.org/naturalearth/10m/physical/ne_10m_lakes.zip | `0803a06f9c3cb4671d89b68c48b142aad9366ba40f665245e12a913fbc61722a` | yes |
| ne_10m_rivers_lake_centerlines | 5.0.0 | https://naciscdn.org/naturalearth/10m/physical/ne_10m_rivers_lake_centerlines.zip | `ded71b01870855ccfe19b51f2ec14c9bb48fae23c0e9f3c11974d426433b5c38` | yes |

| Output | SHA-256 | Bytes |
|---|---|---|
| `assets/maps/earth/earth_geo.json` | `70f5d315c77f9940cfb1d488e73516be554f48ab9cafe25bc2dfe64ea29b0d6b` | 1,914,735 |
| `assets/maps/earth/earth_provinces.png` | `191464c2ea44c6b42af0384a84cc285acb1867ad5f30b62c9c917ed8b47209e3` | 308,427 |
| `assets/maps/earth/earth_coast_mask.png` | `fce3c47c5a0dab9e6c94c9e6bfa7e404005b609a15d976e757f975e7bbb8e2cb` | 86,579 |
| `assets/maps/earth/earth_rivers_mask.png` | `32c78f7de6c86dceb8edeb9255b2e58f33addda2a389157741e344463b1538ac` | 51,494 |

Changes: rasterized to a 4096x2048 equirectangular province ID map, admin-1 regions grouped into
states by a modern automatic rule, oceans split into named sea nodes, small lakes merged (see the tool).

## Giant planet observation view (M5-D, default OFF)

No third-party file is used. `game/giants_view/` draws Jupiter, Saturn, Uranus and Neptune with a procedural
shader written for this game (self-made candidate; it does not replace the four-planet concept). Its only
asset is the text file `assets/giants/giants_spec.json`. Physical,
ring and presentation values are copied from the project's own contract
`tools/m5d_preview/gas_giants_contract.json` (commit `1960e8e`, SHA-256
`4fd30c92ae403fa33fd3503aa07b7f350220002a13fc5f014ef2abc2825d2ab3`), whose physical values are recorded there
as NASA NSSDCA fact-sheet values to re-check before shipping. The concept textures (Solar System Scope,
CC BY 4.0) and `M5D-Giants-Source.zip` are not in this repository and were not used.

## External body models ETS-GFX-S10-41-ASSEMBLY-01 (M5-D, default OFF, not in this repository)

`game/body_assets/` can register three GLB levels for each of the 41 bodies and the Sun. **No model, texture, link or
rights text of that assembly is in this repository or in the installer.** `assets/bodies/body_asset_ids.json` holds
only main's own body IDs and radii, and size and SHA-256 of four files. Redistribution: **NOT_APPROVED**.

The assembly keeps one third-party document per pack in the user's local folder. A pack is used only when a person has
confirmed it in the local manifest and the document there has the registered SHA-256.

| Pack | Document seen in this work | What it states | Rights status here |
|---|---|---|---|
| P (Sun, eight planets, Moon) | yes, SHA-256 `1cba2cd25e1491ac955661c42de36319c1536af07612df0c5148d1137958e50a` | 12 textures by Solar System Scope (INOVE), CC BY 4.0; geometry generated from reference values; it says this is not a release approval | not confirmed |
| M | no | - | not confirmed |
| S | no | - | not confirmed |
