"""The canonical 2100 weighted sum (master design v4.4 §8.5.7), and nothing more.

    Score = 0.30 x prestige + 0.30 x GDP + 0.25 x space population / self-sufficiency + 0.15 x milestones,
    each input already normalized to 0..1000.

This module does not normalize. How each raw value becomes 0..1000 is undecided in the canon (CONTENT-INTEGRATION-01
and a user decision); a caller must bring inputs that are already normalized and say where they came from. Any missing,
non-finite or out-of-range input is refused: there is no default, no clamp and no partial total.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# §8.5.7, unchanged by SF-U11 and DIP-30. Order is the canon's.
COMPONENTS: tuple[str, ...] = ("prestige", "gdp", "space", "milestone")
WEIGHTS: dict[str, float] = {"prestige": 0.30, "gdp": 0.30, "space": 0.25, "milestone": 0.15}
COMPONENT_MIN = 0.0
COMPONENT_MAX = 1000.0
CANON_REF = "master design v4.4 §8.5.7 (kept by SF-U11, DIP-30)"


class ScoreInputError(ValueError):
    """An input the weighted sum refuses."""


@dataclass(frozen=True, slots=True)
class NormalizedInput:
    """One component already normalized to 0..1000, with the rule that produced it (never blank)."""

    value: float
    rule: str


def validate_inputs(inputs: dict[str, NormalizedInput]) -> None:
    """Refuse missing, extra, non-finite or out-of-range components and inputs without a named rule."""
    missing = [k for k in COMPONENTS if k not in inputs]
    extra = sorted(k for k in inputs if k not in WEIGHTS)
    if missing or extra:
        raise ScoreInputError(f"components missing {missing}, unknown {extra}")
    for k in COMPONENTS:
        item = inputs[k]
        if not isinstance(item, NormalizedInput):
            raise ScoreInputError(f"{k}: not a NormalizedInput")
        if not isinstance(item.rule, str) or not item.rule.strip():
            raise ScoreInputError(f"{k}: the normalization rule must be named")
        v = item.value
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ScoreInputError(f"{k}: value must be a finite number, got {v!r}")
        if not COMPONENT_MIN <= float(v) <= COMPONENT_MAX:
            raise ScoreInputError(f"{k}: {v} is outside {COMPONENT_MIN:g}..{COMPONENT_MAX:g}")


def weighted_total(inputs: dict[str, NormalizedInput]) -> float:
    """0.30 P + 0.30 G + 0.25 S + 0.15 M of validated 0..1000 inputs (result 0..1000). Raises ScoreInputError."""
    validate_inputs(inputs)
    return sum(WEIGHTS[k] * float(inputs[k].value) for k in COMPONENTS)
