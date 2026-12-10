"""M4-2.1A consumer contract R1-R4 for compiled law preferences (design 8.3.42), static helpers only.

Same names and edge cases as the approved reference (r2a_dplus_release.py):
  R1 preference strength and order use the score only.
  R2 the tier is provenance: no function here reads it. Equal scores are equal preferences (+, 0 and - alike);
     where one option must be picked, the tie key is the option's canonical position in its category.
  R3 NO_STANCE (valid False) never enters an order, a best/worst pick or an active support list, and is left out
     of the valid mean; the mean is always reported with its coverage (valid member weight / total weight), and
     with no valid member the mean is undetermined (None).
  R4 contribution = score if valid else 0; dS = contribution(new) - contribution(cur).
     active_support    new cell valid, score > 0 and dS > 0
     opposition_relief any other dS > 0 (never recorded as support for the new law)
     no_change         dS == 0 with at least one valid cell
     prefers_current   dS < 0
     abstain           both cells NO_STANCE (dS 0)
dS is not a vote probability and does not start a bill: votes and proposals follow constitutional powers,
interests, cost and AI contracts (2.1C, locked). Nothing here is wired into the engine or AI.
"""

from __future__ import annotations

from typing import Iterable

from game.politics.ideology_compiler import DplusMatrix

ACTIVE_SUPPORT = "active_support"
OPPOSITION_RELIEF = "opposition_relief"
NO_CHANGE = "no_change"
PREFERS_CURRENT = "prefers_current"
ABSTAIN = "abstain"
REFORM_KINDS: tuple[str, ...] = (ACTIVE_SUPPORT, OPPOSITION_RELIEF, NO_CHANGE, PREFERS_CURRENT, ABSTAIN)


def contribution(score: float, valid: bool) -> float:
    """R4: a valid cell contributes its score, a NO_STANCE cell contributes 0."""
    return float(score) if valid else 0.0


def reform_stance(new_score: float, new_valid: bool, cur_score: float, cur_valid: bool) -> tuple[float, str]:
    """R4 for one ideology and a change cur -> new: (dS, kind). Tier is not an argument."""
    if not new_valid and not cur_valid:
        return 0.0, ABSTAIN
    d = contribution(new_score, new_valid) - contribution(cur_score, cur_valid)
    if d > 0:
        return d, (ACTIVE_SUPPORT if new_valid and new_score > 0 else OPPOSITION_RELIEF)
    return d, (PREFERS_CURRENT if d < 0 else NO_CHANGE)


def valid_mean(members: Iterable[tuple[float, float, bool]]) -> tuple[float | None, float]:
    """R3: members = (weight, score, valid). Returns (mean over valid members or None, coverage by weight)."""
    ms = list(members)
    tw = sum(w for w, _s, _v in ms)
    vw = sum(w for w, _s, v in ms if v)
    mean = sum(w * s for w, s, v in ms if v) / vw if vw else None
    return mean, (vw / tw if tw else 0.0)


def _row(matrix: DplusMatrix, ideology_id: str, category: str) -> tuple[int, tuple[int, ...]]:
    cols = matrix.category_columns(category)
    if not cols:
        raise KeyError(category)
    return matrix.ideology_index(ideology_id), cols


def consumer_order(matrix: DplusMatrix, ideology_id: str, category: str) -> list[str]:
    """R1-R3: valid options of one category, score descending, ties by canonical option order; NO_STANCE out."""
    r, cols = _row(matrix, ideology_id, category)
    valid = [(n, c) for n, c in enumerate(cols) if matrix.valid[r, c]]
    return [matrix.law_ids[c] for n, c in sorted(valid, key=lambda x: (-float(matrix.score[r, x[1]]), x[0]))]


def active_support(matrix: DplusMatrix, ideology_id: str, category: str) -> list[str]:
    """R3: options this ideology actively supports - valid and score > 0 only (canonical order)."""
    r, cols = _row(matrix, ideology_id, category)
    return [matrix.law_ids[c] for c in cols if matrix.valid[r, c] and float(matrix.score[r, c]) > 0]


def reform_stance_for(matrix: DplusMatrix, ideology_id: str, new_law: str, cur_law: str) -> tuple[float, str]:
    """R4 on the compiled matrix for a change of one law slot (both options of the same category)."""
    n, c = matrix.law_index(new_law), matrix.law_index(cur_law)
    if matrix.law_category[n] != matrix.law_category[c]:
        raise ValueError(f"{new_law}와 {cur_law}는 같은 법 범주가 아닙니다")
    r = matrix.ideology_index(ideology_id)
    return reform_stance(float(matrix.score[r, n]), bool(matrix.valid[r, n]),
                         float(matrix.score[r, c]), bool(matrix.valid[r, c]))


def reform_kind_counts(matrix: DplusMatrix) -> dict[str, int]:
    """R4 kinds over every ideology and every ordered option pair (cur != new) inside each category."""
    out = {k: 0 for k in REFORM_KINDS}
    for iid in matrix.ideology_ids:
        for cat in matrix.categories:
            ids = [matrix.law_ids[c] for c in matrix.category_columns(cat)]
            for new in ids:
                for cur in ids:
                    if new != cur:
                        out[reform_stance_for(matrix, iid, new, cur)[1]] += 1
    return out
