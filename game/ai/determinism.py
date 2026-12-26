"""Deterministic 64-bit hashing and staggering helpers for National AI (P0 Spec 3 §1.3, §2.2)."""

from __future__ import annotations

from game.kernel.rng import code_key, mix64 as _mix64

_MASK64 = 0xFFFFFFFFFFFFFFFF


def hash_uint64(world_seed: int, country_id: int, current_week: int, layer_id: int) -> int:
    """Deterministic cross-process 64-bit hash combining seed, country, week, and AI layer."""
    h = _mix64(int(world_seed) & _MASK64)
    h = _mix64(h ^ (int(country_id) & _MASK64))
    h = _mix64(h ^ (int(current_week) & _MASK64))
    h = _mix64(h ^ (int(layer_id) & _MASK64))
    return h


def country_key(code: str) -> int:
    """Stable per-country hash input from its tag, never its array index (M42-006: the 1836 AI picked a
    different building when only the order of the country list changed, through the tie-break hash)."""
    return code_key(code)


def should_run_layer(current_week: int, country_id: int, period: int) -> bool:
    """Return True when country's staggered evaluation falls on current_week."""
    if period <= 1:
        return True
    return ((int(current_week) + int(country_id)) % int(period)) == 0
