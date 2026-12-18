"""B2-FIX-03 B202-06: one ideology axis contract at every entry point.

Codex: the registry refused a half axis value without an axis_basis record, but the direct D+ compile API
(compile_dplus, and the static compile CLI on top of it) accepted it. Both now use
ideology_registry.axis_vector_errors. Ideology axis provenance (E-AXIS-BASIS) is kept apart from the law
categories' common axis basis (E-BASIS). No axis_basis is invented: the shipped data has none. Nothing of this
is saved (persistence writes only POLITICS_MODEL_VERSION), so there is no save / load entry point to check.
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from game.politics.ideology_compiler import DplusCompileError, compile_dplus, compile_from_dir, load_dplus_inputs
from game.politics.ideology_registry import (
    AXES,
    DPLUS_DIR,
    IdeologyRegistryError,
    axis_vector_errors,
    build_ideology_registry,
    ideology_registry,
)
from game.politics.registry import DATA_DIR

ROOT = Path(__file__).resolve().parents[1]
BASIS = {"basis": "test fixture: documented half position", "source": "pytest"}


def _docs():
    rd = lambda n: json.loads((DATA_DIR / n).read_text(encoding="utf-8"))
    return [rd("ideologies.json"), rd("ig_ideology_affinity.json"), rd("profession_politics.json"),
            rd("interest_groups.json"), json.loads((DPLUS_DIR / "alaw_dplus_source.json").read_text(encoding="utf-8"))]


def _whole_axis():
    """(ordinal 0-based, axis, value) of a whole non-zero axis value of the approved data."""
    src = _docs()[4]
    for i in sorted(src["ideologies"], key=lambda i: i["ordinal"]):
        for n, ax in enumerate(AXES):
            v = i["vector"][n]
            if v not in (None, 0):
                return i["ordinal"] - 1, ax, v
    raise AssertionError


def _other_axis(axis):
    return AXES[(AXES.index(axis) + 1) % len(AXES)]


# each case: what the half value's row carries as axis_basis -> accepted?
CASES = {
    "no_basis": (None, False),
    "own_axis_basis": (lambda ax: {ax: dict(BASIS)}, True),
    "other_axis_basis_only": (lambda ax: {_other_axis(ax): dict(BASIS)}, False),
    "empty_basis_text": (lambda ax: {ax: {"basis": " ", "source": "pytest"}}, False),
    "empty_source_text": (lambda ax: {ax: {"basis": "x", "source": ""}}, False),
    "basis_not_text": (lambda ax: {ax: {"basis": 1, "source": "pytest"}}, False),
    "record_with_extra_key": (lambda ax: {ax: {**BASIS, "value": 0.5}}, False),
    "record_missing_source": (lambda ax: {ax: {"basis": "x"}}, False),
    "basis_is_a_list": (lambda ax: [ax], False),
    "unknown_axis_key": (lambda ax: {ax: dict(BASIS), "nope": dict(BASIS)}, False),
}


def _apply(case):
    ideo, aff, prof, igs, dsrc = _docs()
    ordinal, axis, v = _whole_axis()
    half = v - 0.5 if v > 0 else v + 0.5
    make, _ok = CASES[case]
    a = AXES.index(axis)
    row = next(r for r in ideo["ideologies"] if r["ordinal"] == ordinal)
    srow = next(r for r in dsrc["ideologies"] if r["ordinal"] == ordinal + 1)
    row["vector"][a] = srow["vector"][a] = half
    row.pop("axis_basis", None)  # synthetic fixture must not inherit shipped notes
    if make is not None:
        row["axis_basis"] = make(axis)
        srow["axis_basis"] = copy.deepcopy(row["axis_basis"])
    return (ideo, aff, prof, igs, dsrc), dsrc


@pytest.mark.parametrize("case", sorted(CASES))
def test_registry_and_direct_compile_give_the_same_verdict(case):
    docs, dsrc = _apply(case)
    want_ok = CASES[case][1]
    x = load_dplus_inputs()
    try:
        build_ideology_registry(*docs)
        reg_ok = True
    except IdeologyRegistryError:
        reg_ok = False
    try:
        compile_dplus(dsrc, x["exceptions"], x["constraints"])
        comp_ok = True
    except DplusCompileError as e:
        comp_ok = False
        assert "E-AXIS-BASIS" in str(e) and "E-BASIS " not in str(e), str(e)[:300]
    assert reg_ok == comp_ok == want_ok, (reg_ok, comp_ok)


def test_shared_function_is_the_one_contract():
    ordinal, axis, v = _whole_axis()
    vec = [0] * len(AXES)
    vec[AXES.index(axis)] = 0.5
    assert any("axis_basis 근거가 없습니다" in e for e in axis_vector_errors("x", vec, None))
    assert axis_vector_errors("x", vec, {axis: dict(BASIS)}) == []
    assert axis_vector_errors("x", [None] * len(AXES), None) == []  # null axes need nothing
    assert axis_vector_errors("x", [0] * len(AXES), {}) == []  # a valid 0 is a whole value
    assert axis_vector_errors("x", [True] + [0] * (len(AXES) - 1), None)  # bool is not an axis value
    assert axis_vector_errors("x", [0] * (len(AXES) - 1), None)  # wrong length


def test_null_and_valid_zero_survive_the_compile():
    x = load_dplus_inputs()
    src = x["source"]
    has_null = any(v is None for i in src["ideologies"] for v in i["vector"])
    has_zero = any(v == 0 and v is not None for i in src["ideologies"] for v in i["vector"])
    assert has_null and has_zero
    m = compile_dplus(src, x["exceptions"], x["constraints"])
    base = compile_from_dir()
    np.testing.assert_array_equal(m.score, base.score)


def test_approved_integer_data_result_is_unchanged():
    """A 1,656 cells equal the approved long CSV byte for byte (the static compile CLI)."""
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "compile_dplus.py")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT)
    assert r.returncode == 0, r.stdout[-2000:]
    assert "cells 1656" in r.stdout and "differences 0" in r.stdout


def test_static_compile_cli_refuses_a_half_without_basis(tmp_path):
    d = tmp_path / "dplus"
    shutil.copytree(DPLUS_DIR, d)
    _docs_, dsrc = _apply("no_basis")
    (d / "alaw_dplus_source.json").write_text(json.dumps(dsrc, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "compile_dplus.py"), "--dir", str(d)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
    assert r.returncode == 1 and "E-AXIS-BASIS" in r.stdout, r.stdout[-1500:]


def test_axis_basis_source_release_not_changed_by_registry_annotation():
    reg = ideology_registry()
    assert len(reg.axis_basis_missing()) == 0
    src = _docs()[4]
    assert not any("axis_basis" in i for i in src["ideologies"])


def test_approved_axis_projection_and_provenance_dispositions():
    import hashlib
    from collections import Counter

    reg = ideology_registry()
    keys = [(i.id, i.ordinal, list(i.vector)) for i in reg.ideologies]
    payload = json.dumps(keys, ensure_ascii=False, separators=(",", ":")).encode()
    assert hashlib.sha256(payload).hexdigest() == "0772496d39201c0057d57db65b2281ceb89771836dcd869e7932e25449e8970f"
    counts = Counter()
    for row in reg.ideologies:
        for value, note in zip(row.vector, row.axis_basis, strict=True):
            assert note is not None
            kind, sep, detail = note.basis.partition("] ")
            assert sep and detail and note.source.startswith("EarthtoSpace master design v4.4")
            category = kind.removeprefix("[")
            counts[category] += 1
            if category in ("CANONICAL_NO_STANCE", "ADOPTED_DISPUTED_NULL"):
                assert value is None
    assert counts == {
        "ORIGINAL_DESIGN_REASON": 34, "MASTER_DOCTRINE_DIRECTION": 78,
        "CANONICAL_NO_STANCE": 167, "OWNER_RATIFIED_GAME_DESIGN": 67, "ADOPTED_DISPUTED_NULL": 14,
    }
