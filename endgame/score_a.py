"""The 2100 score the user approved on 2026-12-24 ("A"): how raw values become 0..1000, the exact total and shared ranks.

    each component = 1000 x value / largest value among the countries taking part (all 0 when no value is above 0)
    milestones     = 1000 x unique achieved milestones / 11
    total          = 0.30 prestige + 0.30 GDP + 0.25 self-sufficient space population + 0.15 milestones (endgame.score)

Everything is computed as exact fractions of the stored numbers, so neither the order of the countries nor a rounding step
can make or break a tie: two countries share a rank only when their totals are exactly equal. Pure functions; nothing here
reads a game.
"""

from __future__ import annotations

from fractions import Fraction

from endgame.score import COMPONENT_MAX, COMPONENTS, WEIGHTS

RULE_ID = "ets.endgame.2100.score_a/1"
MILESTONE_COUNT = 11
FULL = Fraction(int(COMPONENT_MAX))
EXACT_WEIGHTS: dict[str, Fraction] = {k: Fraction(str(WEIGHTS[k])) for k in COMPONENTS}  # 3/10, 3/10, 1/4, 3/20
assert sum(EXACT_WEIGHTS.values()) == 1


def relative_to_largest(values: list[Fraction]) -> list[Fraction]:
    """0..1000 in proportion to the largest value; all 0 if none is above 0. A value below 0 counts as 0."""
    top = max(values, default=Fraction(0))
    if top <= 0:
        return [Fraction(0) for _ in values]
    return [max(Fraction(0), v) * FULL / top for v in values]


def milestone_points(count: int) -> Fraction:
    if not 0 <= int(count) <= MILESTONE_COUNT:
        raise ValueError(f"milestone count {count} is outside 0..{MILESTONE_COUNT}")
    return Fraction(int(count)) * FULL / MILESTONE_COUNT


def exact_total(points: dict[str, Fraction]) -> Fraction:
    if set(points) != set(COMPONENTS) or any(not 0 <= v <= FULL for v in points.values()):
        raise ValueError(f"four components of 0..1000 are needed, got {points}")
    return sum((EXACT_WEIGHTS[k] * points[k] for k in COMPONENTS), Fraction(0))


def shared_ranks(totals: list[Fraction]) -> list[int]:
    """1 + how many totals are larger: exactly equal totals share a rank and the next rank is skipped (1, 1, 3)."""
    return [1 + sum(1 for u in totals if u > t) for t in totals]


def distinct_labels(values: list[Fraction], decimals: int = 1) -> list[str]:
    """Texts of ``values`` in which different values never look equal and equal ones always do. Starts at ``decimals``
    digits; only texts shared by different values get more digits (exact integer arithmetic, so it always ends)."""
    digits = {v: decimals for v in values}
    while True:
        by_text: dict[str, list[Fraction]] = {}
        for v in digits:
            by_text.setdefault(_fixed(v, digits[v]), []).append(v)
        clash = [v for g in by_text.values() if len(g) > 1 for v in g]
        if not clash:
            return [_fixed(v, digits[v]) for v in values]
        for v in clash:
            digits[v] += 1


def _fixed(v: Fraction, decimals: int) -> str:
    scaled = round(v * 10**decimals)
    whole, frac = divmod(abs(scaled), 10**decimals)
    return f"{'-' if scaled < 0 else ''}{whole:,}" + (f".{frac:0{decimals}d}" if decimals else "")
