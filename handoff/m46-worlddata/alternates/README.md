# Saxony first, Baden for comparison · 1836

Read-only handoff for EarthtoSpace M4-6. Base `2c04037b7296a951dacea9d02a65afc5abd0fe1d`, prior audit `64d232eebe0d937c78bbce2fa890990d04880cc1`. No country IDs allocated or ownership changes. Both entities are absent from the active six-country scenario. Coverage is two of 1,117 read-only states, 118 of 56,631 read-only land pieces and zero newly simulated states.

## Map and implementation decision

Filter pieces.csv where target equals entity. The remaining 214 rows show neighbors on the same base UIDs. Every touched parent is mixed and unassigned in the simulation. Counts measure pieces only. Modern names describe the base layer. These overlaps cannot establish historic sovereignty, area shares or population weights.

|Display state and permanent UID|Modern parent UID × target pieces|Adjacent active display regions|
|---|---|---|
|hist1836.EUR.ONE_SAXONY · 504919516|831 × 64, 823 × 7, 804 × 7, 810 × 3, 815 × 2|hist1836.PRU_BRANDENBURG, hist1836.PRU_SAXONY, hist1836.PRU_SILESIA|
|hist1836.EUR.ONE_BADEN · 1104741332|819 × 28, 579 × 3, 588 × 2, 590 × 1, 598 × 1|hist1836.FRA_ALSACE, hist1836.PRU_RHINELAND|

1. **Kingdom of Saxony.** Retain the existing SAX proposal for review only. Modern Sachsen 831 includes 64 of 83 target pieces, omits 19 and adds 9. Never reuse the active Prussian province UID 677020898. Specify an approved approximation or finer ownership before integrating.
2. **Grand Duchy of Baden.** Hold for finer boundaries. Modern Baden-Württemberg 819 includes 28 of 35, omits seven and adds 86, including all 69 Württemberg pieces. No whole-parent implementation recommended. Display adjacency alone establishes no route.

## Population and sources

population.csv transcribes [HGIS Saxony](https://www.hgisg-ekompendium.ieg-mainz.de/Dokumentation_Datensaetze/Zeitreihen/Bevoelkerung/Gesamt/Html/BevSAC-gesamt.htm) and [HGIS Baden](https://www.hgisg-ekompendium.ieg-mainz.de/Dokumentation_Datensaetze/Zeitreihen/Bevoelkerung/Gesamt/Html/BevBAD-gesamt.htm), Quelle 1 (Köllmann/Kraus). Saxony’s 1,625,500 in 1836 is an official calculation or estimate (Wert 2, medium confidence). Baden’s 1,244,171 is an official figure (Wert 1, high confidence in the annual entry). Neither establishes January 1 counts. Use 1834 and 1837 only for comparison. Totals apply to historical polities. No allocation to modern parents or districts is supported.

## Resources and markets

- **Saxony.** Chemnitz machinery since 1826, Zollverein membership from 1834 and Leipzig trade fairs support machinery and textile market research. The completed Leipzig–Dresden railway dates to 1839. Zwickau coal and Erzgebirge ores are location leads. The cited 652,374 tonnes of hard coal and 24,143 tonnes of iron ore are 1850 output only. [HGIS Saxony, pp. 4–6](https://www.hgisg-ekompendium.ieg-mainz.de/Dokumentation_Datensaetze/Multimedia/Staaten/Sachsen.pdf#page=4)
- **Local check.** A worsted spinning mill near Zwickau existed by 1835. Marcus Semler’s cloth factory dates to 1836, with no January opening established. High confidence in local textile activity, unknown volume. [Zwickau City Archives, Cygnea 4, p. 6](https://www.stadtarchiv-zwickau.de/media/download/04_Cygnea_reduzierte_Groesse.pdf#page=5)
- **Baden.** State saltworks at Dürrheim and Rappenau followed successful drilling in 1822–23. Mannheim developed as a grain market in the 1830s. Grain and livestock were leading first-half-century exports. Zollverein membership dates to 1836. Black Forest iron ore is a location lead. The 7,320 tonnes reported for 1850 are a later comparator. [HGIS Baden, pp. 5–8](https://www.hgisg-ekompendium.ieg-mainz.de/Dokumentation_Datensaetze/Multimedia/Staaten/Baden.pdf#page=5)

Confidence is medium for regional market direction and low for transfer to individual pieces. No inference of common in-game market, reserves or building levels. Missing for both are approved geometry and stable simulation IDs, district allocation, literacy, occupational shares, laws, prestige, treasury, stockpiles, 1836 extraction and production volumes, prices, trade partners by volume, transport capacity and game-unit calibration. Preserve unknowns.

## Verification

Linux production loaders on earth_ne10m_v2, ets_1836_world_layer/1 and approved EUR bindings. From repository root run python tools/check_public_maps.py and python handoff/m46-worlddata/alternates/verify.py. The check compares every CSV piece to the loaded tables. No native GUI, Windows, GPU or gameplay validation.
