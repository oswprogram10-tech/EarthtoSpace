"""Deterministic SplitMix64: the state stream of the game, and keyed draws that never move that stream."""

from __future__ import annotations

import hashlib
import zlib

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


_MASK64 = 0xFFFFFFFFFFFFFFFF


def mix64(z: int) -> int:
    """One SplitMix64 step on a plain int: spreads a small number over 64 bits."""
    z = (z + 0x9E3779B97F4A7C15) & _MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return (z ^ (z >> 31)) & _MASK64


def code_key(code: str) -> int:
    """A stable number for a permanent code: an order that follows neither the row of the code nor the alphabet."""
    return mix64(zlib.crc32(str(code).encode("utf-8")))


def keyed_uint64(seed: int, *key: int | str) -> int:
    """A draw that depends only on the seed and the key, e.g. ``(week, "my.module", region_uid)``.

    It reads and moves no stream, so a module that draws more, less or not at all changes nobody else's numbers, and the order
    in which modules draw does not matter. Keys are compared by value and type: 1 and "1" are different keys."""
    text = "\x1f".join(f"{type(k).__name__}:{k}" for k in (int(seed), *key))
    start = np.uint64(int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little"))
    return int(splitmix64_next(start)[1])


def keyed_float64(seed: int, *key: int | str) -> float:
    """``keyed_uint64`` as a number in [0.0, 1.0)."""
    return (keyed_uint64(seed, *key) >> 11) * (1.0 / 9007199254740992.0)
