"""ETS-ENDGAME-FOUNDATION-R1: read-only foundation for the 2100 settlement (master design v4.4 §8.5.7, SF-U11, DIP-30).

What is here, and only this:
- ``calendar``: the 2100 boundary week of each scenario on the game's fixed 52-week year.
- ``raw_metrics``: a pure collector of the raw values the canonical score names (prestige, GDP, non-Earth population,
  self-sufficiency, the 11 mission milestones and their stored records). It never writes to the state.
- ``score``: the canonical weighted sum 0.30/0.30/0.25/0.15 of four inputs that are already normalized to 0..1000.
  It validates the inputs and refuses anything missing; it does not normalize.
- ``preview``: a truthful preview that shows the raw values and marks every undecided part as unknown.

Not here, on purpose (undecided in the canon, CONTENT-INTEGRATION-01 / user decision): normalization denominators, the
split inside the space component, milestone normalization / double prestige / co-rank, the settlement week, ties,
which countries take part, and the SOL early-victory conditions. Nothing decides a winner automatically.

The package lives outside ``game/`` and nothing in ``game/`` imports it: game state, economy, RNG and save bytes are
unchanged, and the M4-6 / PR 32 scope gate over ``game/`` stays exactly as it is.
"""

FOUNDATION_ID = "ETS-ENDGAME-FOUNDATION-R1"
