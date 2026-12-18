# M4-2.1A static politics registration
The original approved E2S-R2E-STATIC-01 archive is verified offline by its pinned digest and is not stored in this repository. Its 5,652 entries and three regenerated CSV files match the approved bytes. The approved A r6 cells and payload are unchanged except for the registry provenance hash.

The existing 36 ideology IDs, ordinal positions, vectors and validity masks remain unchanged. The registry adds 360 traceable dispositions: 34 original Round 1B design reasons, 78 master-doctrine direction records, 14 reconciled disagreement nulls, 167 documented canonical no-stance entries, and 67 owner-ratified in-game design interpretations. A design value is not a historical measurement, and no-stance is not a statement about history or an explicit neutral zero. Sources are the EarthtoSpace master design v4.4 §§8.3.14/8.3.24, the approved Round 1B design, and the M4-2.1A game-design decisions of 2026-12-18 KST.

### Reproduce with the approved offline ZIP
- python tools/politics_r2e_static.py --zip APPROVED_INPUT.zip --verify-zip
- python tools/politics_r2e_static.py --zip APPROVED_INPUT.zip --write CHECK.etspol
- python tools/politics_r2e_static.py --zip APPROVED_INPUT.zip --check CHECK.etspol

The 1957/2035 save checks use isolated disposable saves. This work adds no gameplay, AI activation, actual policy effects or save-format changes.
