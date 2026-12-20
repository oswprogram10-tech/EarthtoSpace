# Belgium · 1836 source pack for implementation review

Read-only evidence on GitHub main `2c04037b7296a951dacea9d02a65afc5abd0fe1d`. The eight state codes, UIDs and counts match the [previous audit](https://github.com/oswprogram10-tech/EarthtoSpace/blob/64d232eebe0d937c78bbce2fa890990d04880cc1/handoff/m46-worlddata/states.csv). This branch starts directly at the base. It supplies no active IDs or scenario overrides.

## 1. Compare the implementation footprint first

Use [pieces.csv](pieces.csv) filtered to entity BELGIUM for the 86 target pieces. The other 30 rows expose spill if all 13 touched base UIDs are selected. Every row is read-only with no active simulation parent. Source map `earth_ne10m_v2`, layer `ets_1836_world_layer/1`, grid SHA-256 `21424f0311d928132df5b20b470ad3790f0f1da3056e71989d78e6cce169b2e8`, approved 1836 display and EUR state bindings in assets/maps/history. High confidence in shipped IDs. Display UIDs identify historical references only.

|Display suffix after hist1836.EUR.BEL_|Base UID × included pieces|Other pieces on those bases|
|---|---|---|
|ANTWERP|286 × 7|none|
|BRABANT|280 × 5, 281 × 8, 288 × 7|none. Keep Brussels inside Brabant|
|EAST_FLANDERS|284 × 6|none|
|HAINAUT|278 × 9|2 France|
|LIEGE|287 × 5, 2304 × 1|5 Prussia, 6 Luxembourg, 2 France|
|LIMBURG|279 × 6, 2962 × 11|1 Maastricht, 1 German Confederation|
|NAMUR|282 × 11, 283 × 1|3 France, 8 Luxembourg|
|WEST_FLANDERS|285 × 9|2 France|

Modern BEL alone retains 74 Belgian pieces, misses 12 and adds 23. Seven parents are mixed. Exact selection requires finer boundaries than whole base UIDs permit. For a proposed footprint compare piece sets and report extras and omissions independently. Never use piece counts as population weights.

[Limburg history](https://www.canonvannederland.nl/nl/limburg/limburg/venster-81-1839-limburg-verdeeld) supports pre-partition Limburg with Maastricht held by the Netherlands. [Luxembourg government history](https://luxembourg.public.lu/en/society-and-culture/history/renaissance-dun-pays.html) records Belgian participation outside the Dutch-held fortress before the 1839 division. The shipped layer separates LUXEMBOURG and gives BELGIUM no Luxembourg state. Distinguish that display decision from historical control. Preserve both exceptions for review.

## 2. Check demographic assumptions

[population.csv](population.csv) contains persons. Empty fields mean unavailable or inapplicable. No verified 1836 observation is provided. The comparison applies at province scale only.

- [P1 · Belgian Chamber, 12 January 1847, annex 5, pp. 32–34](https://www.lachambre.be/doc/flwb/pdf/digidoc/DPS/K2262/K22620914/K22620914.pdf#page=32) pairs the 1831 apportionment basis with the 15 October 1846 census return. The 1846 provincial rows sum to 4,335,319. The footnote flags Limburg and part of Luxembourg after partition. No complete 1831 pair for either.
- [P2 · Statbel, 1900 census, introduction XI, table IV](https://doc.statbel.fgov.be/publications/S210.B4/S210.B4F_Recensement_1900_Tome_1-a.pdf#page=13) gives a retrospective 1846 total of 4,337,196. Its rows sum to that figure. Both tables were read from scans. Keep the 1,877 difference visible. Its cause is unresolved.

High confidence in transcriptions, lower confidence in transfer. For the seven province_proxy rows compare proposed totals against both P1 endpoints. An optional sensitivity check is P1_1831 + (P1_1846 − P1_1831) × 5/15, assuming linear change by year. This is a model with low historical confidence. The endpoints impose no hard bounds. Use P2 to assess sensitivity to the later series. Neither national total represents this eight-state footprint. Limburg needs pre-partition district returns excluding Maastricht. Luxembourg has no Belgian display destination. Leave both unallocated pending reconciliation.

## 3. Check economy and resources

[evidence.csv](evidence.csv) distinguishes dates, scope, units and confidence. Blank upper means no interval supplied. Blank numeric fields on events mean qualitative evidence. Medium marks rounded or reconstructed magnitudes, high marks documented dates or presence.

- [C · Annales des Mines de Belgique, 1920, p. 929](https://biblio.naturalsciences.be/rbins-publications/annales-des-mines-de-belgiques/1920%20ADM/adm1920-3-0923.pdf#page=4) gives retrospective 1836 annual coal extraction. Production cannot establish reserves.
- [I · Fremdling, 1983, table A1, p. 171](https://www.ssoar.info/ssoar/bitstream/document/32941/1/ssoar-1983-fremdling-Foreign_trade_patterns_technical_change.pdf#page=21) estimates Belgian pig iron from furnaces in operation. The 1836 bar iron entry is blank. Do not convert pig iron directly to steel, ore or factory levels.
- [M · French coal market, table II, p. 147](https://www.kaowarsom.be/documents/PUBLICATIONS/BELGISCHE%20EXPANSIE%201831-1865.pdf#page=150) reports thousands of tonnes, converted here to tonnes. French imports establish a pre-start export relationship. No 1836 route volume follows from the comparison years.
- [S · Wallonia, John Cockerill](https://connaitrelawallonie.wallonie.be/wallons-marquants/dictionnaire-des-wallons/cockerill-john) locates mechanical and metallurgical activity at Seraing near Liège. National totals remain unallocated.
- [R · Train World, line 25, pp. 1–2](https://trainworld.be/wp-content/uploads/2025/03/Ligne-25_FR_V1.pdf#page=2) distinguishes the Brussels–Mechelen opening from the subsequent Antwerp extension. No opening-day Antwerp rail or inferred freight capacity.

Still missing verified provincial extraction, ore and coal stocks, crop yields, textile output, workforce shares, prices, trade margins, route capacities, treasury and game-unit conversions. Unknowns remain empty. No calibration or activation is implied.

## Reproduce

From the repository root run `python tools/check_public_maps.py` and `python handoff/belgium/check.py`. The latter reads the production scenario loader and approved layer, checks every crosswalk row and both population sums. Linux only. No GUI, GPU, Windows or representative implementation validation.
