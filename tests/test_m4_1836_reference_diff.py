"""The committed list of 1836 comparison differences is complete: made from the values recorded before
integration R2 and the adopted ones (user approval of 2026-12-23)."""

from __future__ import annotations

import csv
import json

import pytest

from tools import m4_1836_reference_diff as rd


@pytest.mark.parametrize("name", sorted(rd.SETS))
def test_raw_difference_table_is_the_difference_of_the_two_files(name):
    old = json.loads((rd.OUT / f"{name}_before.json").read_text(encoding="utf-8"))
    new = json.loads((rd.OUT / f"{name}_proposal.json").read_text(encoding="utf-8"))
    want = [[str(c) for c in row] for row in rd.rows(old, new)]
    with (rd.OUT / f"{name}_raw_diff.csv").open(encoding="utf-8", newline="") as f:
        assert list(csv.reader(f))[1:] == want
    assert want and all("ai_on" in row[0] for row in want)  # with the AI off not one value differs


@pytest.mark.parametrize("name", sorted(rd.SETS))
def test_the_recorded_comparison_is_the_approved_proposal(name):
    recorded = (rd.ROOT / rd.SETS[name].OUT_JSON).read_text(encoding="utf-8")
    assert recorded == (rd.OUT / f"{name}_proposal.json").read_text(encoding="utf-8")


def test_a_difference_is_named_by_the_tests_own_tolerance():
    assert rd.kind("/x", 1.0, 1.0 + 5e-10) == "within" and rd.kind("/x", 1.0, 1.0 + 2e-6) == "beyond"
    assert rd.kind("/x/state_hash", "ab", "cd") == "hash" and rd.kind("/x", 3, 4) == "other"
    assert rd.rows({"a": 1, "b": [1.0]}, {"a": 1, "b": [1.0, 2.0]})[0][:2] == ("/b[1]", "other")
