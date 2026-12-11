"""B2-DET-02: DETERMINISTIC_B_COS numeric contract (product candidate) - kernel, contract, domain, save, conversion.

The golden vectors (tests/data/b2_det02_golden_cos.npz) are the 88,512 inputs of B2-DET-01 (counterexamples and
their neighbours, every real scenario phase angle for weeks 0..5200, range-reduction boundaries, near zero, domain
edge, special values, seeded random) with the B2-DET-01 experiment kernel's output; the SHA-256 of that output is
the value Codex B2-AUDIT-05 and the B2-DET-01 bit runs recorded.
"""

from __future__ import annotations

import copy
import hashlib
import math
import struct
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.core import detmath as D
from game.core.engine import SimulationCore
from game.core.numeric_contract import (
    B_COS_SAFE_WEEK_DISTANCE,
    NUMERIC_CONTRACT_DET_B_COS,
    NUMERIC_CONTRACT_LEGACY_A0,
    NumericContractError,
    NumericDomainError,
    parse_numeric_contract,
    phase_domain_errors,
    phase_penalty_b_cos,
    phase_penalty_b_cos_py,
)
from game.core.numeric_contract_migration import ConversionError, convert_save_numeric_contract
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.economy.escrow import _phase_penalty_escrow, _phase_penalty_escrow_c
from game.economy.market import compute_phase_penalty, compute_phase_penalty_c

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "data" / "b2_det02_golden_cos.npz"
GOLDEN_SHA256 = "50447c2a1afc96bc753d573bb9d650e65882cf8e2c26c471ff0e81645f899b2a"
M1 = str(ROOT / "data" / "m1_scenario.json")
# A week far outside the det_cos domain for M1's synodic-67 edges (2*pi*2^30/67 ~ 1.0e8 rad)
OUT_WEEK = 2 ** 30


def _bits(a: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(a, dtype=np.float64).view(np.int64)


# --- kernel ---------------------------------------------------------------------------------------------------
def test_constants_match_freebsd_hex_words():
    for name, hexword in D.FREEBSD_HEX.items():
        assert struct.pack(">d", getattr(D, name)).hex().upper() == hexword, name
    assert D.TOINT == 1.5 * 2.0 ** 52
    assert D.MEDIUM_LIMIT == 1647099.3291652855 and D.MEDIUM_LIMIT <= 2.0 ** 20 * (math.pi / 2)


def test_golden_vectors_numba_and_python_bit_identical():
    g = np.load(GOLDEN)
    x, exp = g["x"], g["expected_b_cos"]
    assert x.shape == (88512,)
    assert hashlib.sha256(exp.tobytes()).hexdigest() == GOLDEN_SHA256
    got = D.det_cos_array(x)
    diff = np.nonzero(_bits(got) != _bits(exp))[0]
    assert diff.size == 0, f"first mismatch at {diff[:5]}: x={x[diff[:5]]}"
    assert hashlib.sha256(got.tobytes()).hexdigest() == GOLDEN_SHA256
    py = np.array([D.det_cos_py(float(v)) for v in x.tolist()])
    assert np.array_equal(_bits(py), _bits(exp))


@pytest.mark.parametrize("x", [0.0, -0.0])
def test_signed_zero(x):
    assert D.det_cos(x) == 1.0 and D.det_cos_py(x) == 1.0


@pytest.mark.parametrize("x", [math.nan, math.inf, -math.inf, D.MEDIUM_LIMIT, -D.MEDIUM_LIMIT, 1e7, -1e300])
def test_outside_domain_returns_nan_never_platform_cos(x):
    assert math.isnan(D.det_cos(x)) and math.isnan(D.det_cos_py(x))


def test_domain_edges_inside():
    inside = math.nextafter(D.MEDIUM_LIMIT, 0.0)
    for v in (inside, -inside):
        a, b = D.det_cos(v), D.det_cos_py(v)
        assert math.isfinite(a) and abs(a) <= 1.0 and struct.pack("<d", a) == struct.pack("<d", b)


# --- phase under a contract --------------------------------------------------------------------------------------
def test_phase_contract_dispatch_bits():
    rng = np.random.default_rng(5)
    weeks = rng.integers(0, 60000, 3000)
    offs = rng.integers(-32768, 32767, 3000)
    syns = rng.integers(-3, 400, 3000)
    for w, o, s in zip(weeks.tolist(), offs.tolist(), syns.tolist()):
        a0 = compute_phase_penalty(w, o, s)
        assert struct.pack("<d", compute_phase_penalty_c(w, o, s, 0)) == struct.pack("<d", a0)
        assert struct.pack("<d", _phase_penalty_escrow_c(w, o, s, 0)) == struct.pack("<d", _phase_penalty_escrow(w, o, s))
        b = phase_penalty_b_cos(w, o, s)
        assert struct.pack("<d", compute_phase_penalty_c(w, o, s, 1)) == struct.pack("<d", b)
        assert struct.pack("<d", _phase_penalty_escrow_c(w, o, s, 1)) == struct.pack("<d", b)
        assert struct.pack("<d", phase_penalty_b_cos_py(w, o, s)) == struct.pack("<d", b)
        if s <= 1:
            assert b == 0.0
        else:
            assert 0.0 <= b <= 1.0


def test_phase_domain_errors_boundary():
    d = B_COS_SAFE_WEEK_DISTANCE
    off = np.array([0, 0, 0, 0, 0, 0], dtype=np.int16)
    syn = np.array([2, 2, 3, 1, 0, -5], dtype=np.int16)
    assert phase_domain_errors(d, off, syn, NUMERIC_CONTRACT_DET_B_COS) == []
    assert phase_domain_errors(-d, off, syn, NUMERIC_CONTRACT_DET_B_COS) == []
    errs = phase_domain_errors(d + 1, off, syn, NUMERIC_CONTRACT_DET_B_COS)
    # the two synodic-2 edges leave (the angle rounds to MEDIUM_LIMIT itself), synodic 3 stays inside, <= 1 unused
    assert len(errs) == 2 and errs[0].startswith("연결 0:") and errs[1].startswith("연결 1:")
    assert len(phase_domain_errors(-(d + 1), off, syn, NUMERIC_CONTRACT_DET_B_COS)) == 2
    assert phase_domain_errors(10 ** 9, off, syn, NUMERIC_CONTRACT_LEGACY_A0) == []  # A0 is not restricted
    # every week 0..491519 is inside for every int16 offset and synodic >= 2
    w = d - 32768
    off2 = np.array([-32768, 32767], dtype=np.int16)
    syn2 = np.array([2, 2], dtype=np.int16)
    assert phase_domain_errors(w, off2, syn2, 1) == [] and phase_domain_errors(0, off2, syn2, 1) == []
    with pytest.raises(NumericDomainError):
        phase_penalty_b_cos_py(d + 1, 0, 2)


@pytest.mark.parametrize("bad", [2, -1, "A0", "legacy_a0", None, True, 1.0, "DETERMINISTIC_B_COS "])
def test_unknown_contract_refused(bad):
    with pytest.raises(NumericContractError):
        parse_numeric_contract(bad)


def test_known_contracts():
    assert parse_numeric_contract("LEGACY_A0") == 0 and parse_numeric_contract(np.int8(1)) == 1


# --- simulation ----------------------------------------------------------------------------------------------------
def test_default_load_is_legacy_and_hash_unchanged():
    a = SimulationCore.load_scenario(M1, seed=42)
    b = SimulationCore.load_scenario(M1, seed=42, numeric_contract="LEGACY_A0")
    assert a.state.numeric_contract == 0 and a.state.numeric_contract_history == []
    assert a.state.compute_state_hash() == b.state.compute_state_hash()
    assert a.state.compute_state_hash() == a.state.compute_state_hash(include_numeric_contract=False)
    c = SimulationCore.load_scenario(M1, seed=42, numeric_contract="DETERMINISTIC_B_COS")
    assert c.state.compute_state_hash(include_numeric_contract=False) == a.state.compute_state_hash()
    assert c.state.compute_state_hash() != a.state.compute_state_hash()


def _arrays(st):
    return {k: v.copy() for k, v in vars(st).items() if isinstance(v, np.ndarray)}


def test_out_of_domain_week_refused_before_any_state_change():
    core = SimulationCore.load_scenario(M1, seed=42, numeric_contract="DETERMINISTIC_B_COS")
    st = core.state
    assert (st.edge_synodic_weeks > 1).any()
    st.current_week = OUT_WEEK
    before_hash, before = st.compute_state_hash(), _arrays(st)
    before_scalars = (st.rng_state, st.escrow_next_cargo_id, st.tick_money_minted)
    with pytest.raises(NumericDomainError):
        core.step_week()
    assert st.compute_state_hash() == before_hash
    for k, v in before.items():
        assert np.array_equal(getattr(st, k), v, equal_nan=True), k
    assert (st.rng_state, st.escrow_next_cargo_id, st.tick_money_minted) == before_scalars
    assert int(st.current_week) == OUT_WEEK


# --- saves -----------------------------------------------------------------------------------------------------
def _payload(path: Path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, payload: dict) -> None:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))


def _run(core, n):
    for _ in range(n):
        core.step_week()


def test_legacy_save_layout_unchanged(tmp_path):
    core = SimulationCore.load_scenario(M1, seed=42)
    _run(core, 3)
    p = save_simulation(core, tmp_path / "a0.sav")
    pl = _payload(p)
    assert pl["__save_format__"] == 6
    assert not any(k in pl for k in ("__numeric_contract__", "__numeric_contract_history__", "numeric_contract",
                                     "numeric_contract_history"))
    back = load_simulation(p)
    assert back.state.numeric_contract == 0 and back.state.compute_state_hash() == core.state.compute_state_hash()


def test_b_cos_save_load_and_next_tick(tmp_path):
    core = SimulationCore.load_scenario(M1, seed=42, numeric_contract="DETERMINISTIC_B_COS")
    _run(core, 5)
    p = save_simulation(core, tmp_path / "b.sav")
    pl = _payload(p)
    assert pl["__save_format__"] == 7 and pl["__numeric_contract__"] == "DETERMINISTIC_B_COS"
    assert pl["__numeric_contract_history__"] == [] and "numeric_contract" not in pl
    back = load_simulation(p)
    assert back.state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS
    assert back.state.compute_state_hash() == core.state.compute_state_hash()
    _run(core, 3)
    _run(back, 3)
    assert back.state.compute_state_hash() == core.state.compute_state_hash()


def _b_cos_payload(tmp_path) -> dict:
    core = SimulationCore.load_scenario(M1, seed=42, numeric_contract="DETERMINISTIC_B_COS")
    _run(core, 2)
    return _payload(save_simulation(core, tmp_path / "src.sav"))


def _a0_payload(tmp_path) -> dict:
    core = SimulationCore.load_scenario(M1, seed=42)
    _run(core, 2)
    return _payload(save_simulation(core, tmp_path / "a0src.sav"))


@pytest.mark.parametrize("case", [
    "v6_with_header", "v6_with_field", "v7_missing", "v7_unknown", "v7_int", "v7_field_in_body",
    "hist_not_list", "hist_bad_row", "hist_last_mismatch", "hist_same_from_to", "v7_out_of_domain", "v8",
])
def test_damaged_contract_saves_refused(tmp_path, case):
    if case.startswith("v6"):
        pl = _a0_payload(tmp_path)
        if case == "v6_with_header":
            pl["__numeric_contract__"] = "DETERMINISTIC_B_COS"
        else:
            pl["numeric_contract"] = 1
    else:
        pl = _b_cos_payload(tmp_path)
        if case == "v7_missing":
            del pl["__numeric_contract__"]
        elif case == "v7_unknown":
            pl["__numeric_contract__"] = "DETERMINISTIC_C_TABLE"
        elif case == "v7_int":
            pl["__numeric_contract__"] = 1
        elif case == "v7_field_in_body":
            pl["numeric_contract"] = 1
        elif case == "hist_not_list":
            pl["__numeric_contract_history__"] = "x"
        elif case == "hist_bad_row":
            pl["__numeric_contract_history__"] = [{"from": "LEGACY_A0", "to": "DETERMINISTIC_B_COS", "week": -1, "utc": "t"}]
        elif case == "hist_last_mismatch":
            pl["__numeric_contract_history__"] = [{"from": "DETERMINISTIC_B_COS", "to": "LEGACY_A0", "week": 1, "utc": "t"}]
        elif case == "hist_same_from_to":
            pl["__numeric_contract_history__"] = [{"from": "LEGACY_A0", "to": "LEGACY_A0", "week": 1, "utc": "t"}]
        elif case == "v7_out_of_domain":
            pl["current_week"] = OUT_WEEK
        elif case == "v8":
            pl["__save_format__"] = 8
    p = tmp_path / "bad.sav"
    _write(p, pl)
    with pytest.raises(SaveLoadError):
        load_simulation(p)


# --- explicit conversion ---------------------------------------------------------------------------------------
def test_conversion_a0_to_b_cos(tmp_path):
    core = SimulationCore.load_scenario(M1, seed=42)
    _run(core, 4)
    src = save_simulation(core, tmp_path / "a0.sav")
    src_bytes = src.read_bytes()
    rec = convert_save_numeric_contract(src, tmp_path / "b.sav", "DETERMINISTIC_B_COS", utc="2026-12-11T00:00:00+00:00")
    assert src.read_bytes() == src_bytes and rec["source_sha256"] == rec["source_sha256_after"]
    assert rec["state_hash_untagged_before"] == rec["state_hash_untagged_after"] == rec["state_hash_before"]
    out = load_simulation(tmp_path / "b.sav")
    assert out.state.numeric_contract == NUMERIC_CONTRACT_DET_B_COS
    assert out.state.numeric_contract_history == [
        {"from": "LEGACY_A0", "to": "DETERMINISTIC_B_COS", "week": 4, "utc": "2026-12-11T00:00:00+00:00"}]
    assert out.state.compute_state_hash(include_numeric_contract=False) == core.state.compute_state_hash()
    for k, v in _arrays(core.state).items():  # money, cargo, escrow: nothing recomputed
        assert np.array_equal(getattr(out.state, k), v, equal_nan=True), k
    _run(out, 2)  # the converted game continues
    p2 = save_simulation(out, tmp_path / "b2.sav")
    assert load_simulation(p2).state.compute_state_hash() == out.state.compute_state_hash()


def test_conversion_refusals_leave_nothing(tmp_path):
    core = SimulationCore.load_scenario(M1, seed=42)
    src = save_simulation(core, tmp_path / "a0.sav")
    (tmp_path / "exists.sav").write_bytes(b"keep")
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, tmp_path / "exists.sav", "DETERMINISTIC_B_COS")
    assert (tmp_path / "exists.sav").read_bytes() == b"keep"
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, tmp_path / "x.sav", "DETERMINISTIC_D_TABLE")
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(src, src, "DETERMINISTIC_B_COS")
    b = SimulationCore.load_scenario(M1, seed=42, numeric_contract="DETERMINISTIC_B_COS")
    bsrc = save_simulation(b, tmp_path / "b.sav")
    with pytest.raises(ConversionError):  # B_cos -> B_cos and B_cos -> A0 are not supported
        convert_save_numeric_contract(bsrc, tmp_path / "y.sav", "DETERMINISTIC_B_COS")
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(bsrc, tmp_path / "z.sav", "LEGACY_A0")
    # an A0 save whose week is outside the det_cos domain loads (A0 is unrestricted) but cannot be converted
    far = copy.deepcopy(core)
    far.state.current_week = OUT_WEEK
    fsrc = save_simulation(far, tmp_path / "far.sav")
    fbytes = fsrc.read_bytes()
    with pytest.raises(ConversionError):
        convert_save_numeric_contract(fsrc, tmp_path / "far_b.sav", "DETERMINISTIC_B_COS")
    assert fsrc.read_bytes() == fbytes
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a0.sav", "b.sav", "exists.sav", "far.sav"]


def test_b_cos_path_is_compiled_without_fastmath():
    """fastmath would let LLVM reassociate / contract (FMA) and break bit reproducibility (B2-U01)."""
    from game.core import detmath, numeric_contract
    from game.economy import escrow, market

    for d in (detmath._exp_field, detmath._rem_pio2, detmath._k_cos, detmath._k_sin, detmath.det_cos, detmath.det_cos_array,
              numeric_contract.phase_penalty_b_cos, market.compute_phase_penalty_c, escrow._phase_penalty_escrow_c,
              market.stage4_clear_markets_and_trade_kernel, escrow._stage1_advance_multihop_and_mark_c):
        assert d.targetoptions.get("fastmath", False) is False, d.py_func.__name__
