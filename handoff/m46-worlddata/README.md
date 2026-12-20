# M46 world data evidence and Saxony handoff

GitHub main and isolated Linux HEAD verified at 2c04037b7296a951dacea9d02a65afc5abd0fe1d before changes. All outputs stay in this directory. No runtime activation.

|Year|Active Earth states|Game links|Read-only states|Status areas|Display polity keys lacking game links|
|---|---:|---:|---:|---:|---:|
|1836|178|178|1,117|296|207 of 213|
|1957|6|5|2,514|4|135 of 140|
|2035|6|6|4,002|15|190 of 196|

## Reading the crosswalk

Use states.csv by year and code or UID. Blank active_owner means no direct simulation link. Areas represent explicit statuses. In entities.csv active_countries comes from validated game links and scenario owners. same_code_country is a literal match only. Filter kind=polity and blank active_countries for the full missing-link inventory. These totals cannot count unique missing sovereigns. For example PRUSSIA has seven read-only entries alongside nine GAME_PRU game states. Group fields preserve split and outside_game distinctions. A display entity may have both linked and unlinked states.

summary.json lists active country UIDs and reverse gaps. In 1836 all 79,988 shown land pieces have bindings. 11,778 match active states across 841 base provinces, 56,631 belong to read-only states and 11,579 to areas. All six countries have links. The later scenarios load zero assigned base provinces, so parent-match counts there measure absent geography. Their direct game links still validate. In 1957 IDN exists in simulation but earth_idn_biak lacks a game link. Do not assign it by matching names. Non-Earth nodes are excluded.

## Representative implementation

Start with pilot.json and owners.candidate.json. The latter passes game.geo.history.resolve_ownership alone and in memory alongside all six original owners with all original results preserved. SAX is a proposed code only. The one-region hub follows display granularity. Keep the Kingdom separate from PRU_SAXONY. Saxony borders three active Prussian states on the shown layer (saxony-fit.json). This does not demonstrate a transport edge.

Base 831 includes 64 of 83 Saxon pieces, omits 19 and adds nine foreign pieces. See saxony-pieces.csv by fit. Counts do not measure area or population. Review the approximation before any use. Whole-kingdom figures cannot be downscaled by piece count. The [HGIS Germany source and key](https://www.hgisg-ekompendium.ieg-mainz.de/Dokumentation_Datensaetze/Zeitreihen/Bevoelkerung/Gesamt/Html/BevSAC-gesamt.htm) identify 1836 as an official estimate or calculation. The 1837 figure is comparison only. Display color comes from the shipped map. The population fragment is incomplete by design. No missing input is assumed zero. No seven-country build or gameplay claim.

## Linux reproduction from repository root

Python 3.12 via the existing environment, isolated local game imports and Numba cache. No feature overrides. The evidence script regenerates only this directory's derived tables and summaries. It loads scenario state, approved world layer, annual display and five teams per year through the production loaders, checking game codes against runtime region UIDs and owners against runtime country IDs.

- `python tools/check_public_maps.py` passed, 23 files and zero problems.
- `python tools/build_scenario_1836.py --check` returned up to date.
- `python tools/run_headless.py --scenario data/scenario_1836.json --weeks 2` exited 0 with default seed 183601 and state hash 4556db08fbed6a0049621518d70a7094cc128fee6010ec4aad69685e9ed4a0fa.
- `python -m pytest -q tests/test_m4_2_history_1836.py tests/test_m4_2_scenario_1836.py` passed 39 tests.
- `python handoff/m46-worlddata/audit.py` exited 0 for all three years and the ownership candidate.

No Windows, native GUI or GPU validation.
