# Earth map credits
EarthtoSpace combined, sampled and adapted the sources below for historical scenario cells, state boundaries and display. Historical proxies are game approximations.

- Datenquelle: BEV VGD 2024-10-01, CC BY 4.0. © GeoBasis-DE / BKG (2025), dl-de/by-2-0, https://www.govdata.de/dl-de/by-2-0. Administrative geometry adapted for the game.
- Landeshauptstadt Stuttgart and ČÚZK RÚIAN, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Istat, administrative boundaries 2018, adapted to the game grid. Attribution references [CC BY 3.0 IT](https://creativecommons.org/licenses/by/3.0/it/) and [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- GeoNames geographical database, DE, AT, SI, HR, KR and cities500, https://www.geonames.org/, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Used for approximate historical locality anchors and regional assignments.
- Aral Sea historical lake, Natural Earth 1:10m, feature 1159110427, public domain. Terrain Tiles by Mapzen and Tilezen on AWS, zoom 8. Sampled for a conservative pre-retreat water model. Only the 1836 view uses the additional uncertain-water rule.
- Earlier research references include David Rumsey Map Collection, David Rumsey Map Center, Stanford Libraries, Tanner (1836) and Dower (1835). No plate images or sampled colors are used in the rebuilt South Asia partitions. No BnF shoreline digitisation or Esri comparison vector is used in the Aral model.

## Sources whose data or geometry the files are derived from

1. **Natural Earth** (1:10m admin-0 map units, admin-1 states/provinces, land, minor islands, rivers, lakes, glaciers; version 5.1.1).
   - Licence: public domain. Terms: https://www.naturalearthdata.com/about/terms-of-use/
   - Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.
   - Used for: the base province grid (already in `assets/maps/earth/`), the land mask, the 2035 country assignment by land area, and the Alaska-Yukon pieces of 1957.

2. **Cliopatria v0.2.2.** Seshat: Global History Databank, *Cliopatria* v0.2.2 (Chalstrey, Bennett et al.), https://doi.org/10.5281/zenodo.24518977 (archive), https://github.com/Seshat-Global-History-Databank/cliopatria/tree/v0.2.2.
   - Licence: Creative Commons Attribution 4.0 International (CC BY 4.0), https://creativecommons.org/licenses/by/4.0/
   - **Changes made:**
     - polities filtered to the years 1836 and 1957;
     - polygons sampled onto the game's 4096x2048 cell grid;
     - provinces assigned to the polity with the largest cell area;
     - overlapping aggregate shapes removed;
     - some labels renamed to their 1836/1957 form and translated to Korean;
     - colours added;
     - dated corrections applied (listed in the project's review reports).
   - No geometry of the original is redistributed.
   - Seshat and the Cliopatria authors do not endorse this game. The licence's disclaimer of warranties applies.

3. **Terrain Tiles** (Mapzen / AWS Open Data, Terrarium encoding), https://registry.opendata.aws/terrain-tiles/.
   - Used as a slope/elevation cost surface when drawing some 1836 partitions, and for a few physical re-checks. No elevation data is included here.
   - Tiles actually fetched: zoom 4-6 nearly everywhere, zoom 7 (Outer Manchuria), zoom 8 (Aral Sea area, some African coast re-checks) and zoom 9 (middle Syr Darya; Manchuria/Liaodong coast re-check). The per-packet list, areas and affected provinces are in `docs/sb05/terrain_inputs.tsv`.
   - At those zooms and places the tiles come only from (https://github.com/tilezen/joerd/blob/master/docs/data-sources.md):
     - GMTED2010 (land, zoom 4-6, and above 60°N): public domain, https://www.usgs.gov/centers/eros/science/usgs-eros-archive-digital-elevation-global-multi-resolution-terrain-elevation
     - SRTM (land, zoom 7-9): public domain;
     - ETOPO1 (water): NOAA, not subject to copyright in the United States. Amante, C. and B.W. Eakins, 2009. ETOPO1 1 Arc-Minute Global Relief Model. NOAA Technical Memorandum NESDIS NGDC-24. doi:10.7289/V5C8276M
   - GMTED2010 and SRTM data courtesy of the U.S. Geological Survey. Terrain tiles by Mapzen / Tilezen joerd on AWS Open Data.
   - No zoom-10+ regional source (3DEP, ArcticDEM, Austria, Australia, INEGI, LINZ, Kartverket, UK EA) was fetched, and no zoom-8/9 tile lies in Canada (NRCAN) or, at zoom 9, in Europe (EU-DEM).

4. **GeoNames** (https://www.geonames.org/).
   - Licence: Creative Commons Attribution 4.0 (CC BY 4.0).
   - Modern locality coordinates were used as anchor points when drawing some Central Asian 1836 partitions. No GeoNames records are included.

## Coastal screening and historical references

- **GSHHG v2.3.7** (NOAA/SOEST, GNU LGPL): coastline samples compared with Natural Earth; agreement with GSHHG was required before about 106 coastal provinces were kept as land. No GSHHG data is included.
- **United Nations** maps, resolutions and documents, **historical atlases, laws, yearbooks and archives**: cited as evidence for dates and status decisions. No maps, images or vector data from them are included.
- **International Boundary Commission** (US-Canada boundary v1.3): not used by this data. The 14 Alaska-Yukon pieces of 1957 are assigned from Natural Earth (the 1903 award line is unchanged since).
- **CShapes** (CC BY-NC-SA) and other non-commercial datasets (e.g. Newberry Atlas of Historical County Boundaries): not used.
- RGI 7.0 Consortium, 2023. Randolph Glacier Inventory - A Dataset of Global Glacier Outlines, Version 7.0. Boulder, Colorado USA. NSIDC, National Snow and Ice Data Center. https://doi.org/10.5067/F6JMOVY5NAVZ . RGI2000-v7.0-G-09 Russian Arctic, region 09, used for a modern coastal ice screen on a game grid. No historical ice extent is inferred. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) under the [data distribution policy](https://www.glims.org/rgi_user_guide/01_introduction.html#data-distribution-policy).
- Rijksdienst voor het Cultureel Erfgoed, [Paleogeografische kaarten, Atlas van Nederland in het Holoceen](https://data.overheid.nl/dataset/1a9d40b7-3bae-4a08-933c-c3a01af0140f), Paleogeografie1850nc, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Cropped, sampled and classified as game water cells.
- Source: EC JRC/Google. [Global Surface Water](https://global-surface-water.appspot.com/download), game lake and impoundment screening. ESA WorldCover 2021, [CC BY 4.0](https://esa-worldcover.org/en/data-access), adapted for a wetland screen.
