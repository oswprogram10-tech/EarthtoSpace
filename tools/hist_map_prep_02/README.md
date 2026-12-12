# HIST-MAP-PREP-02 · 1836-01-01

Read-only historical candidates for EarthtoSpace. Use a clean Python 3.12 environment in the repository root and the original PREP-01 data ZIP from the review folder. Keep the ZIP unmodified. Both input checksums are pinned. No output goes into the repository.

```sh
T=tools/hist_map_prep_02
python -m pip install -r "$T/requirements.txt"
curl -fL https://upload.wikimedia.org/wikipedia/commons/e/e9/Deutscher_Bund.svg -o ../gb.svg
python "$T/build.py" ../hist_map_prep_01_data_part01.zip ../gb.svg ../atlas-a
python "$T/build.py" ../hist_map_prep_01_data_part01.zip ../gb.svg ../atlas-b
python "$T/verify.py" ../atlas-a ../atlas-b
python -m pip install playwright==1.62.0
python "$T/browser_test.py" ../atlas-a ../review/HISTORICAL_MAP_SCREENSHOTS
```

Requires system Chromium on PATH for screenshots. Interactive review works by opening the generated index.html. No server, API key or write access to the product is needed. Use the project environment separately for product contract tests. The builder reuses the PREP-01 overlay and comparison modules. Use ordinary Python with assertions enabled.

## Interpretation

- HISTORICAL_BOUNDARIES contains mixed-date proxies selected for review. Its validity fields select the snapshot, without certifying the date of a source. Only active footprints enter the coverage union. UNKNOWN leaves sovereignty and settlement eligibility undecided.
- Evidence grades on catalogue records are provisional. AREA_EVIDENCE and POINT_CHECKS separate independent area evidence from approximate modern city coordinates. The community map is a generalised historical illustration with edges cropped, especially in East Prussia. German path IDs follow the SVG painter order. Coordinates in controls.tsv are approximate marker positions at width 1300 and longitude/latitude, with a predefined ten-point validation subset. The projection fit does not model border uncertainty.
- PREP01_INTERSECTIONS retains all prior overlaps. CONTEXT_ONLY and QUARANTINE must stay outside any active layer. Multiple exclusive shares of at least 5% and 1 km² trigger review. All smaller records remain available for exceptional review. See the accompanying Korean reports for the issue list and evidence limits.
- Entity IDs and relationship edges are review records for DIP-03 and DIP-39 through DIP-43. No canonical UID, historical core, country registration, ownership or scenario change is authorized by a row.

## Attribution

Adapted [Deutscher Bund.svg](https://commons.wikimedia.org/wiki/File:Deutscher_Bund.svg) by ziegelbrenner under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/). Paths digitized, georeferenced, reclassified and intersected. The adapted map is offered under the same license. [Cliopatria](https://doi.org/10.1038/s41597-025-04516-9) by James S. Bennett et al., Seshat Global History Databank, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), selected years, component edits, exclusions and overlay. Made with Natural Earth. No source website text or scans included. No new license for the game or software is implied.
