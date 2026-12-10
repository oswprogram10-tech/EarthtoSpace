"""M4-2.1A product D+ compiler (design 8.3.28, 8.3.37, 8.3.42) against the approved release.

The approved expected output data/politics/r2a_dplus/alaw_dplus_matrix_long.csv and the previous release matrix
tests/data/m4_2_1a/r5_release_matrix.csv are the references; the reference script itself is not run here.
"""

from __future__ import annotations

import copy
import csv
import random
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

import game.core  # noqa: F401  (import order: core before politics)
from game.politics.ideology_compiler import (
    TIER_CODE,
    TIER_NAMES,
    DplusCompileError,
    compile_dplus,
    dplus_matrix,
    load_dplus_inputs,
    long_rows,
    ranking_constraint_results,
)
from game.politics.ideology_registry import DPLUS_DIR, ideology_registry
from game.politics.registry import PoliticsRegistryError, registry

ROOT = Path(__file__).resolve().parents[1]
R5 = ROOT / "tests" / "data" / "m4_2_1a" / "r5_release_matrix.csv"
SUF = {"core": "C", "explicit": "E", "tag": "T", "vector": "V"}

CHARTER_NS = sorted(["aristocratic_elitism", "automationism", "digital_rights", "ecologism", "humanocentrism",
                     "reactionary", "religious_politics", "technocracy", "terracentrism", "traditional_conservatism",
                     "transhumanism"])


def _csv(path: Path) -> list[list[str]]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def _compile(x: dict):
    return compile_dplus(x["source"], x["exceptions"], x["constraints"], x["changes"].get("expected_counts"))


# --- the approved output, cell by cell -----------------------------------------------------------------------

def test_compiled_cells_equal_approved_long_csv():
    m = dplus_matrix()
    want = _csv(DPLUS_DIR / "alaw_dplus_matrix_long.csv")
    got = long_rows(m)
    assert len(want) == len(got) == 1657
    assert got[0] == want[0] == ["ideology", "law", "score", "tier", "valid"]
    for g, w in zip(got[1:], want[1:]):
        assert g == w
        r, c = m.ideology_index(w[0]), m.law_index(w[1])
        assert abs(float(m.score[r, c]) - float(w[2])) < 5e-3
        assert TIER_NAMES[int(m.tier[r, c])] == w[3] and bool(m.valid[r, c]) == (w[4] == "1")


def test_matrix_shape_dtypes_and_no_stance_encoding():
    m = dplus_matrix()
    assert m.score.shape == m.tier.shape == m.valid.shape == (36, 46)
    assert m.score.dtype == np.float32 and m.tier.dtype == np.int8 and m.valid.dtype == np.bool_
    ns = ~m.valid
    assert np.all(m.score[ns] == 0) and np.all(m.tier[ns] == TIER_CODE["none"])
    assert np.all(m.tier[m.valid] != TIER_CODE["none"])
    assert float(m.score.min()) >= -2.0 and float(m.score.max()) <= 2.0
    for a in (m.score, m.tier, m.valid):
        assert not a.flags.writeable


def test_tier_and_valid_counts():
    m = dplus_matrix()
    counts = Counter(TIER_NAMES[int(t)] for t in m.tier.ravel())
    assert counts == {"core": 31, "explicit": 39, "tag": 22, "vector": 985, "none": 579}
    assert int(m.valid.sum()) == 1077
    zeros = m.valid & (m.score == 0)
    assert int(zeros.sum()) == 190
    assert Counter(TIER_NAMES[int(t)] for t in m.tier[zeros]) == {"vector": 187, "explicit": 3}


def test_ids_match_registries_and_only_a_group_is_compiled():
    m = dplus_matrix()
    assert m.ideology_ids == tuple(i.id for i in ideology_registry().ideologies)
    reg = registry()
    a_laws = [o.id for c in reg.categories if c.group == "A" for o in sorted(c.options, key=lambda o: o.value)]
    assert list(m.law_ids) == a_laws and len(a_laws) == 46
    assert all(lid in reg.options for lid in m.law_ids)
    assert m.categories == tuple(f"A{n:02d}" for n in range(1, 12))
    # source file order equals the canonical order, so the reference's tie key and ours are the same
    assert [l["id"] for l in load_dplus_inputs()["source"]["laws"]] == a_laws
    # B-D groups are not generated
    assert not any(lid.startswith(("law.b", "law.c", "law.d")) for lid in m.law_ids)


def test_vector_cells_follow_the_raw_formula_no_scaling():
    """Independent recompute from the ideology registry's int8 vectors + valid mask (null != 0)."""
    m, ireg = dplus_matrix(), ideology_registry()
    laws = {l["id"]: l for l in load_dplus_inputs()["source"]["laws"]}
    n_vec = 0
    for r in range(36):
        for c, lid in enumerate(m.law_ids):
            if m.tier[r, c] != TIER_CODE["vector"]:
                continue
            k = [a for a, ax in enumerate(ireg.axes) if ireg.vector_valid[r, a] and ax in laws[lid]["axes"]]
            raw = 2.0 - sum(abs(int(ireg.vectors[r, a]) - laws[lid]["axes"][ireg.axes[a]]) for a in k) / len(k)
            assert float(m.score[r, c]) == np.float32(raw)
            n_vec += 1
    assert n_vec == 985


def test_ranking_constraints_16_of_16():
    x = load_dplus_inputs()
    res = ranking_constraint_results(dplus_matrix(), x["constraints"])
    assert len(x["constraints"]["ranking_constraints"]) == 13
    assert len(res) == 16 and all(ok for *_r, ok in res)


def test_corporate_charter_exception_no_stance_list():
    m = dplus_matrix()
    c = m.law_index("law.a01_chartered_company_rule")
    ns = sorted(m.ideology_ids[r][5:] for r in range(36) if not m.valid[r, c])
    assert ns == CHARTER_NS and len(ns) == 11
    # no ideology gets a vector cell for it: vector fallback is off, only explicit/tag cells are valid
    assert not np.any(m.tier[:, c] == TIER_CODE["vector"])


def test_release_changes_against_r5():
    m = dplus_matrix()
    head, *rows = _csv(R5)
    before = {(row[1], law): cell for row in rows for law, cell in zip(head[2:], row[2:])}
    after = {}
    for r, iid in enumerate(m.ideology_ids):
        for c, lid in enumerate(m.law_ids):
            t = TIER_NAMES[int(m.tier[r, c])]
            after[(iid[5:], lid)] = f"{float(m.score[r, c]):.2f}{SUF[t]}" if m.valid[r, c] else "NS"
    assert set(before) == set(after) and len(after) == 1656
    changed = sorted(k for k in after if before[k] != after[k])
    declared = load_dplus_inputs()["changes"]["changes"]
    assert changed == sorted((d["ideology"], d["law"]) for d in declared)
    assert len(changed) == 3 and len(after) - len(changed) == 1653
    for d in declared:
        assert (before[(d["ideology"], d["law"])], after[(d["ideology"], d["law"])]) == (d["before"], d["after"])
    assert after[("solar_integrationism", "law.a01_theocracy")] == "NS"


def test_compile_is_deterministic_and_input_order_independent():
    x = load_dplus_inputs()
    base = _compile(x)
    for seed in range(5):
        rnd = random.Random(seed)
        y = copy.deepcopy(x)
        for k in ("ideologies", "laws", "stances", "tag_stances"):
            rnd.shuffle(y["source"][k])
        rnd.shuffle(y["constraints"]["ranking_constraints"])
        m = _compile(y)
        assert m.ideology_ids == base.ideology_ids and m.law_ids == base.law_ids
        assert np.array_equal(m.score, base.score) and np.array_equal(m.tier, base.tier)
        assert np.array_equal(m.valid, base.valid)


# --- deliberately broken inputs ---------------------------------------------------------------------------

def _stance(x, o, l):
    return next(s for s in x["source"]["stances"] if s["ideology"] == o and s["law"] == l)


def _law(x, lid):
    return next(l for l in x["source"]["laws"] if l["id"] == lid)


BROKEN = {
    "duplicate ideology id": (lambda x: x["source"]["ideologies"][1].update(id=x["source"]["ideologies"][0]["id"]),
                              "E-ID"),
    "same-tier conflict on one cell": (lambda x: x["source"]["stances"].append(
        dict(x["source"]["stances"][0], value=-x["source"]["stances"][0]["value"] or 1)), "E-DUP"),
    "tag stances of one law disagree": (lambda x: (_law(x, "law.a01_chartered_company_rule")["tags"].append("t2"),
                                                   x["source"]["tag_stances"].append(
                                                       {"ideology": "marxism", "tag": "t2", "value": -1})), "E-TAG"),
    "ranking violation": (lambda x: _stance(x, "corporatism", "law.a03_advisory").update(value=2), "E-RC"),
    "ranking constraint on NO_STANCE": (lambda x: x["constraints"]["ranking_constraints"].append(
        {"id": "T1", "ideology": "transhumanism", "better": ["law.a04_property"], "worse": ["law.a04_none"],
         "op": ">"}), "E-RC-NS"),
    "unknown law id": (lambda x: _law(x, "law.a09_limited").update(id="law.a09_unknown"), "E-LAWID"),
    "law in the wrong category": (lambda x: _law(x, "law.a09_limited").update(category="A10"), "E-LAWID"),
    "core tied by a non-core cell": (lambda x: _stance(x, "fascism", "law.a02_military_council").update(value=2),
                                     "E-CORE"),
    "core value not +-2": (lambda x: x["source"]["stances"].append(
        {"ideology": "marxism", "law": "law.a09_limited", "value": 1, "tier": "core"}), "E-TIER"),
    "axis basis mismatch": (lambda x: _law(x, "law.a09_limited")["axes"].update(power=1), "E-BASIS"),
    "vector fallback off without approval": (lambda x: _law(x, "law.a09_limited").update(vector_fallback=False),
                                             "E-FALLBACK"),
    "approved exception on a law that falls back": (
        lambda x: _law(x, "law.a01_chartered_company_rule").update(vector_fallback=True), "E-FALLBACK"),
    "NO_STANCE list mismatch": (lambda x: x["exceptions"][0]["no_stance_ideologies"].pop(), "E-COVER"),
    "score out of range": (lambda x: _stance(x, "fascism", "law.a02_military_council").update(value=3), "E-RANGE"),
    "expected counts differ": (lambda x: x["changes"]["expected_counts"].update(explicit=38), "E-COUNT"),
}


@pytest.mark.parametrize("label", sorted(BROKEN))
def test_broken_input_raises(label):
    mutate, code = BROKEN[label]
    x = copy.deepcopy(load_dplus_inputs())
    mutate(x)
    with pytest.raises(DplusCompileError) as exc:
        _compile(x)
    assert f"{code} " in str(exc.value)
    assert isinstance(exc.value, PoliticsRegistryError)
