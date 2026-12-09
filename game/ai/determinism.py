"""Deterministic 64-bit hashing and staggering helpers for National AI (P0 Spec 3 §1.3, §2.2)."""

from __future__ import annotations

_MASK64 = 0xFFFFFFFFFFFFFFFF
_C1 = 0x9E3779B97F4A7C15
_M1 = 0xBF58476D1CE4E5B9
_M2 = 0x94D049BB133111EB


def _mix64(z: int) -> int:
    z = (z + _C1) & _MASK64
    z = ((z ^ (z >> 30)) * _M1) & _MASK64
    z = ((z ^ (z >> 27)) * _M2) & _MASK64
    return (z ^ (z >> 31)) & _MASK64


def hash_uint64(world_seed: int, country_id: int, current_week: int, layer_id: int) -> int:
    """Deterministic cross-process 64-bit hash combining seed, country, week, and AI layer."""
    h = _mix64(int(world_seed) & _MASK64)
    h = _mix64(h ^ (int(country_id) & _MASK64))
    h = _mix64(h ^ (int(current_week) & _MASK64))
    h = _mix64(h ^ (int(layer_id) & _MASK64))
    return h


def should_run_layer(current_week: int, country_id: int, period: int) -> bool:
    """Return True when country's staggered evaluation falls on current_week."""
    if period <= 1:
        return True
    return ((int(current_week) + int(country_id)) % int(period)) == 0
