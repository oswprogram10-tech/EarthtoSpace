"""M4-2.1A consumer contract R1-R4 (design 8.3.42) on the compiled D+ matrix.

Counts and worked examples are the ones in the approved release's validation.log (CONSUMER and SELFTEST R6 dS).
"""

from __future__ import annotations

import random

import numpy as np

import game.core  # noqa: F401  (import order: core before politics)
from game.politics.ideology_compiler import TIER_NAMES, DplusMatrix, dplus_matrix
from game.politics.political_preferences import (
    ABSTAIN,
    ACTIVE_SUPPORT,
    NO_CHANGE,
    OPPOSITION_RELIEF,
    PREFERS_CURRENT,
    REFORM_KINDS,
    active_support,
    consumer_order,
    contribution,
    reform_kind_counts,
    reform_stance,
    reform_stance_for,
    valid_mean,
)

NS = (0.0, False)


def V(x):
    return (float(x), True)


def rs(new, cur):
    return reform_stance(new[0], new[1], cur[0], cur[1])


def test_reform_kind_counts_over_all_ordered_pairs():
    counts = reform_kind_counts(dplus_matrix())
    assert counts == {ACTIVE_SUPPORT: 1256, OPPOSITION_RELIEF: 344, NO_CHANGE: 524, PREFERS_CURRENT: 1600,
                      ABSTAIN: 1892}
    assert sum(counts.values()) == 5616
    assert REFORM_KINDS == ("active_support", "opposition_relief", "no_change", "prefers_current", "abstain")


def test_worked_examples_synthetic():
    assert rs(NS, NS) == (0.0, ABSTAIN)
    assert rs(V(2), NS) == (2.0, ACTIVE_SUPPORT)
    assert rs(NS, V(-2)) == (2.0, OPPOSITION_RELIEF)
    assert rs(V(0), V(-2)) == (2.0, OPPOSITION_RELIEF)
    assert rs(V(-1), V(-2)) == (1.0, OPPOSITION_RELIEF)
    assert rs(V(1), V(-1)) == (2.0, ACTIVE_SUPPORT)
    assert rs(NS, V(1)) == (-1.0, PREFERS_CURRENT)
    assert rs(V(0), NS) == (0.0, NO_CHANGE)
    assert rs(NS, V(0)) == (0.0, NO_CHANGE)
    assert rs(V(-2), NS) == (-2.0, PREFERS_CURRENT)
    assert contribution(1.5, True) == 1.5 and contribution(1.5, False) == 0.0


def test_valid_mean_and_coverage():
    assert valid_mean([(1, 2.0, True), (1, 0.0, False)]) == (2.0, 0.5)
    assert valid_mean([(1, 0.0, False), (2, 0.0, False)]) == (None, 0.0)  # undetermined, not 0
    assert valid_mean([]) == (None, 0.0)
    assert valid_mean([(3, 0.0, True), (1, 0.0, False)]) == (0.0, 0.75)  # a valid neutral 0 is a real 0
    assert valid_mean([(1, 2.0, True), (3, -2.0, True)]) == (-1.0, 1.0)


def test_worked_examples_on_the_matrix():
    m = dplus_matrix()
    f = lambda o, new, cur: reform_stance_for(m, "ideo." + o, "law.a01_" + new, "law.a01_" + cur)
    assert f("social_democracy", "hereditary_monarchy", "theocracy") == (2.0, OPPOSITION_RELIEF)
    assert f("social_democracy", "theocracy", "hereditary_monarchy") == (-2.0, PREFERS_CURRENT)
    assert f("solar_integrationism", "hereditary_monarchy", "theocracy") == (0.0, ABSTAIN)
    assert f("nazism", "chartered_company_rule", "theocracy") == (1.0, OPPOSITION_RELIEF)
    assert f("republicanism", "republic", "hereditary_monarchy") == (4.0, ACTIVE_SUPPORT)


def test_active_support_list_excludes_no_stance_zero_and_negative():
    m = dplus_matrix()
    for iid in m.ideology_ids:
        r = m.ideology_index(iid)
        for cat in m.categories:
            got = active_support(m, iid, cat)
            for lid in got:
                c = m.law_index(lid)
                assert m.valid[r, c] and m.score[r, c] > 0
            want = [m.law_ids[c] for c in m.category_columns(cat) if m.valid[r, c] and m.score[r, c] > 0]
            assert got == want
    # social_democracy has no valid A01 option above 0
    assert active_support(m, "ideo.social_democracy", "A01") == []


def _with_shuffled_tiers(m: DplusMatrix, seed: int) -> DplusMatrix:
    rnd = random.Random(seed)
    tier = np.array([[rnd.randrange(1, 5) if v else 0 for v in row] for row in m.valid], dtype=np.int8)
    return DplusMatrix(m.ideology_ids, m.law_ids, m.law_category, m.categories, m.score, tier, m.valid)


def test_order_is_score_only_ties_by_canonical_position_and_tier_is_never_read():
    m = dplus_matrix()
    shuffled = _with_shuffled_tiers(m, 7)
    ties_seen = 0
    for iid in m.ideology_ids:
        r = m.ideology_index(iid)
        for cat in m.categories:
            order = consumer_order(m, iid, cat)
            assert order == consumer_order(shuffled, iid, cat)
            cols = m.category_columns(cat)
            assert all(m.valid[r, m.law_index(l)] for l in order)  # R3: NO_STANCE out
            assert len(order) == sum(bool(m.valid[r, c]) for c in cols)
            keys = [(-float(m.score[r, m.law_index(l)]), cols.index(m.law_index(l))) for l in order]
            assert keys == sorted(keys)
            for a, b in zip(order, order[1:]):
                ca, cb = m.law_index(a), m.law_index(b)
                if m.score[r, ca] == m.score[r, cb]:
                    ties_seen += 1
                    assert ca < cb
    assert ties_seen > 0
    assert reform_kind_counts(shuffled) == reform_kind_counts(m)


def test_tie_examples_of_different_tier_are_equal():
    """classical_liberalism A01: chartered company -1 tag ties hereditary monarchy -1 vector; canonical order wins."""
    m = dplus_matrix()
    r = m.ideology_index("ideo.classical_liberalism")
    a, b = m.law_index("law.a01_hereditary_monarchy"), m.law_index("law.a01_chartered_company_rule")
    assert m.score[r, a] == m.score[r, b] == -1.0
    assert (TIER_NAMES[int(m.tier[r, a])], TIER_NAMES[int(m.tier[r, b])]) == ("vector", "tag")
    order = consumer_order(m, "ideo.classical_liberalism", "A01")
    assert order.index("law.a01_hereditary_monarchy") < order.index("law.a01_chartered_company_rule")
    assert reform_stance_for(m, "ideo.classical_liberalism", "law.a01_hereditary_monarchy",
                             "law.a01_chartered_company_rule") == (0.0, NO_CHANGE)


def test_no_stance_never_reads_as_zero():
    """democratic_socialism A01: hereditary monarchy is NO_STANCE; ranking NS as 0 would put it on top."""
    m = dplus_matrix()
    order = consumer_order(m, "ideo.democratic_socialism", "A01")
    assert "law.a01_hereditary_monarchy" not in order
    # best valid option is -2 (theocracy -2 explicit ties chartered company rule -2 tag; canonical order first)
    assert order[:2] == ["law.a01_theocracy", "law.a01_chartered_company_rule"]
    r = m.ideology_index("ideo.democratic_socialism")
    assert m.score[r, m.law_index(order[0])] == -2.0
    assert active_support(m, "ideo.democratic_socialism", "A01") == []
