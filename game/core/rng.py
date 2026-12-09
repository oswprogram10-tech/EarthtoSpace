"""Deterministic SplitMix64 Numba-compatible PRNG."""

from __future__ import annotations

import numpy as np
from numba import float64, njit, types, uint64

_STEP_CONST = np.uint64(0x9E3779B97F4A7C15)
_MIX_MUL1 = np.uint64(0xBF58476D1CE4E5B9)
_MIX_MUL2 = np.uint64(0x94D049BB133111EB)
_SHIFT_30 = np.uint64(30)
_SHIFT_27 = np.uint64(27)
_SHIFT_31 = np.uint64(31)
_SHIFT_11 = np.uint64(11)


@njit(types.Tuple((uint64, uint64))(uint64), fastmath=False, nogil=True, cache=True)
def splitmix64_next(state: np.uint64) -> tuple[np.uint64, np.uint64]:
    """Advance SplitMix64 state and return (new_state, random_uint64)."""
    z = uint64(state) + _STEP_CONST
    new_state = z
    z = (z ^ (z >> _SHIFT_30)) * _MIX_MUL1
    z = (z ^ (z >> _SHIFT_27)) * _MIX_MUL2
    z = z ^ (z >> _SHIFT_31)
    return new_state, z


@njit(types.Tuple((uint64, float64))(uint64), fastmath=False, nogil=True, cache=True)
def rng_float64(state: np.uint64) -> tuple[np.uint64, float]:
    """Return (new_state, float64 in [0.0, 1.0))."""
    new_state, raw = splitmix64_next(state)
    val = float(raw >> _SHIFT_11) * (1.0 / 9007199254740992.0)
    return new_state, val
