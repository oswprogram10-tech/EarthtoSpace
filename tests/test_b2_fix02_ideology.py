"""B2-FIX-02 Phase 4: M4-2.1A static registry contract (Codex A-N01, A-N02).

A-N01  axis values follow design 8.3.24: int8 x 2 storage + validity mask. Integers, halves (only with a
       recorded axis_basis), null and an explicit neutral 0 are all distinct and round-trip through
       encode/decode, the registry and the D+ compile. axis_basis records are checked and kept, never invented:
       the shipped data has none (all 360 axes reported as missing). The approved D+ files and the long CSV
       stay byte for byte identical, and so do the compiled results.
A-N02  the static modules import on their own in a fresh process, in every order.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from game.politics.ideology_compiler import compile_dplus, compile_from_dir, load_dplus_inputs, long_rows
from game.politics.ideology_registry import (
    AXES,
    DPLUS_DIR,
    IdeologyRegistryError,
    build_ideology_registry,
    decode_axis_value,
    encode_axis_value,
    ideology_registry,
)
from game.politics.registry import DATA_DIR, PoliticsRegistryError

ROOT = Path(__file__).resolve().parents[1]


def _docs():
    rd = lambda n: json.loads((DATA_DIR / n).read_text(encoding="utf-8"))
    return [rd("ideologies.json"), rd("ig_ideology_affinity.json"), rd("profession_politics.json"),
            rd("interest_groups.json"), json.loads((DPLUS_DIR / "alaw_dplus_source.json").read_text(encoding="utf-8"))]


@pytest.mark.parametrize("v,code,valid", [(-2, -4, True), (-1, -2, True), (0, 0, True), (1, 2, True), (2, 4, True),
                                          (-1.5, -3, True), (-0.5, -1, True), (0.5, 1, True), (1.5, 3, True),
                                          (None, 0, False)])
def test_axis_codec_round_trip(v, code, valid):
    assert encode_axis_value(v) == (code, valid)
    back = decode_axis_value(code, valid)
    assert back == v and type(back) is type(v)  # whole values come back as int, halves as float, null as None


def test_null_and_valid_zero_share_a_code_but_not_a_meaning():
    assert encode_axis_value(None)[0] == encode_axis_value(0)[0] == 0
    assert decode_axis_value(0, False) is None and decode_axis_value(0, True) == 0


@pytest.mark.parametrize("bad", [0.25, 2.5, -3, True, float("nan"), "1"])
def test_axis_codec_refuses_off_contract_values(bad):
    with pytest.raises(IdeologyRegistryError):
        encode_axis_value(bad)


def test_decode_refuses_codes_outside_int8x2_range():
    with pytest.raises(IdeologyRegistryError):
        decode_axis_value(5, True)


def test_shipped_registry_preserves_vectors_and_records_basis():
    reg = ideology_registry()
    assert reg.vectors_x2.dtype == np.int8 and int(np.abs(reg.vectors_x2).max()) <= 4
    assert not (reg.vectors_x2 % 2).any(), "the approved data is whole-valued"
    src = {"ideo." + i["id"]: i["vector"] for i in _docs()[4]["ideologies"]}
    for i in reg.ideologies:
        assert list(i.vector) == src[i.id]  # decoded values equal the approved source exactly
        assert all(b is not None for b in i.axis_basis)
    assert len(reg.axis_basis_missing()) == 0


def _vector_axis():
    """(ordinal, axis, value) of a whole, non-zero axis value that decides at least one vector-tier cell."""
    m = compile_from_dir()
    src = _docs()[4]
    laws = {l["id"]: l for l in src["laws"]}
    for i in sorted(src["ideologies"], key=lambda i: i["ordinal"]):
        r = i["ordinal"] - 1
        for c, lid in enumerate(m.law_ids):
            if int(m.tier[r, c]) != 1:
                continue
            for n, ax in enumerate(AXES):
                v = i["vector"][n]
                if v not in (None, 0) and laws[lid]["axes"].get(ax) is not None:
                    return r, ax, v
    raise AssertionError("no vector-tier axis")


def _with_half(ideo_doc, dsrc, ordinal, axis, value, basis=True):
    a = AXES.index(axis)
    row = next(r for r in ideo_doc["ideologies"] if r["ordinal"] == ordinal)
    row["vector"][a] = value
    row.pop("axis_basis", None)  # synthetic fixture must not inherit shipped notes
    if basis:
        row["axis_basis"] = {axis: {"basis": "test fixture: documented half position", "source": "pytest"}}
    srow = next(r for r in dsrc["ideologies"] if r["ordinal"] == ordinal + 1)
    srow["vector"][a] = value
    if basis:  # B2-FIX-03 B202-06: the direct compile API needs the same provenance as the registry
        srow["axis_basis"] = copy.deepcopy(row["axis_basis"])
    return row["id"], srow


def test_half_value_with_basis_goes_through_registry_and_compile():
    ideo, aff, prof, igs, dsrc = _docs()
    ordinal, axis, v = _vector_axis()
    half = v - 0.5 if v > 0 else v + 0.5
    iid, srow = _with_half(ideo, dsrc, ordinal, axis, half)
    reg = build_ideology_registry(ideo, aff, prof, igs, dsrc)
    r, a = reg.index(iid), AXES.index(axis)
    assert int(reg.vectors_x2[r, a]) == int(half * 2) and bool(reg.vector_valid[r, a])
    assert float(reg.vectors[r, a]) == half
    assert reg.axis_value(iid, axis) == half and reg.ideologies[r].vector[a] == half
    assert reg.ideologies[r].axis_basis[a].source == "pytest"
    assert len(reg.axis_basis_missing()) == 9

    x = load_dplus_inputs()
    base = compile_dplus(x["source"], x["exceptions"], x["constraints"])
    m = compile_dplus(dsrc, x["exceptions"], x["constraints"])
    laws = {l["id"]: l for l in dsrc["laws"]}
    changed = 0
    for c, lid in enumerate(m.law_ids):
        if int(m.tier[r, c]) != 1:  # vector tier only
            continue
        k = [n for n, ax in enumerate(AXES) if srow["vector"][n] is not None and laws[lid]["axes"].get(ax) is not None]
        want = 2.0 - sum(abs(srow["vector"][n] - laws[lid]["axes"][AXES[n]]) for n in k) / len(k)
        assert float(m.score[r, c]) == pytest.approx(want, abs=1e-6)
        changed += float(m.score[r, c]) != float(base.score[r, c])
    assert changed > 0, "the half value reaches the compiled vector scores"
    # nothing else moved: every other ideology row is identical
    others = np.arange(36) != r
    np.testing.assert_array_equal(m.score[others], base.score[others])
    np.testing.assert_array_equal(m.tier, base.tier)


def test_half_value_without_basis_and_off_grid_compile_input_are_refused():
    ideo, aff, prof, igs, dsrc = _docs()
    ordinal, axis, v = _vector_axis()
    _with_half(ideo, dsrc, ordinal, axis, v - 0.5 if v > 0 else v + 0.5, basis=False)
    with pytest.raises(IdeologyRegistryError, match="axis_basis"):
        build_ideology_registry(ideo, aff, prof, igs, dsrc)
    x = load_dplus_inputs()
    bad = copy.deepcopy(x["source"])
    bad["ideologies"][0]["vector"][0] = 0.3
    with pytest.raises(PoliticsRegistryError, match="E-RANGE"):
        compile_dplus(bad, x["exceptions"], x["constraints"])


@pytest.mark.parametrize("basis,why", [
    ({"nope": {"basis": "x", "source": "y"}}, "없는 축"),
    ({"power": {"basis": "", "source": "y"}}, "basis, source"),
    ({"power": {"basis": "x"}}, "basis, source"),
    ({"power": {"basis": "x", "source": "y", "value": 1}}, "basis, source"),
    (["power"], "객체"),
])
def test_axis_basis_records_are_checked(basis, why):
    ideo, aff, prof, igs, dsrc = _docs()
    ideo["ideologies"][0]["axis_basis"] = basis
    with pytest.raises(IdeologyRegistryError, match=why):
        build_ideology_registry(ideo, aff, prof, igs, dsrc)


def test_approved_dplus_files_and_compiled_csv_are_byte_identical():
    sums = {}
    for line in (DPLUS_DIR / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        h, name = line.split()
        sums[name] = h
    assert len(sums) == 5
    for name, h in sums.items():
        assert hashlib.sha256((DPLUS_DIR / name).read_bytes()).hexdigest() == h, name
    buf = io.StringIO()
    csv.writer(buf).writerows(long_rows(compile_from_dir()))
    assert buf.getvalue().encode("utf-8") == (DPLUS_DIR / "alaw_dplus_matrix_long.csv").read_bytes()


def test_compiled_tier_counts_unchanged():
    m = compile_from_dir()
    counts = {int(t): int((m.tier == t).sum()) for t in range(5)}
    assert counts == {4: 31, 3: 39, 2: 22, 1: 985, 0: 579}
    assert int(m.valid.sum()) == 1077 and int(((m.score == 0) & m.valid).sum()) == 190


IMPORTS = [
    "import game.politics.ideology_compiler as c; c.dplus_matrix()",
    "import game.politics.ideology_registry as r; r.ideology_registry()",
    "import game.politics.political_preferences",
    "import game.politics; game.politics.IG_SPECS; from game.politics import release_region_as_subject",
    "import game.core.engine; import game.politics.ideology_compiler as c; c.dplus_matrix()",
    "import game.core; import game.ai; from game.politics import LAW_GROUPS",
    "from game.politics.ideology_compiler import compile_from_dir; compile_from_dir()",
]


@pytest.mark.parametrize("code", IMPORTS)
def test_static_modules_import_in_a_fresh_process(code):
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]


def test_official_compile_cli_in_a_fresh_process(tmp_path):
    out = tmp_path / "long.csv"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "compile_dplus.py"), "--write", str(out)], cwd=ROOT,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert out.read_bytes() == (DPLUS_DIR / "alaw_dplus_matrix_long.csv").read_bytes()
