"""Deterministic 64-bit hashing and staggering helpers for National AI (P0 Spec 3 §1.3, §2.2)."""

from __future__ import annotations

import zlib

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


def hash_uint64_prefix(world_seed: int, country_id: int) -> int:
    """B2-PERF-02 P03: the first two mixing rounds of hash_uint64 (they depend only on seed and country)."""
    return _mix64(_mix64(int(world_seed) & _MASK64) ^ (int(country_id) & _MASK64))


def hash_uint64_with_prefix(prefix: int, current_week: int, layer_id: int) -> int:
    """hash_uint64(seed, country, week, layer) == hash_uint64_with_prefix(hash_uint64_prefix(seed, country), week,
    layer), bit for bit: the same four rounds in the same order, the first two computed once per country."""
    h = _mix64(int(prefix) ^ (int(current_week) & _MASK64))
    return _mix64(h ^ (int(layer_id) & _MASK64))


def _country_key_uncached(code) -> int:
    return _mix64(zlib.crc32(str(code).encode("utf-8"))) & _MASK64


_COUNTRY_KEY_MEMO: dict[str, int] = {}


def country_key(code: str) -> int:
    """Stable per-country hash input from its tag, never its array index (M42-006: the 1836 AI picked a
    different building when only the order of the country list changed, through the tie-break hash).

    B2-PERF-07 FIX01: computed once per tag string (the value depends on the string only); any other type is
    converted and computed on every call, as before."""
    if type(code) is str:
        v = _COUNTRY_KEY_MEMO.get(code)
        if v is None:
            v = _COUNTRY_KEY_MEMO[code] = _country_key_uncached(code)
        return v
    return _country_key_uncached(code)


def should_run_layer(current_week: int, country_id: int, period: int) -> bool:
    """Return True when country's staggered evaluation falls on current_week."""
    if period <= 1:
        return True
    return ((int(current_week) + int(country_id)) % int(period)) == 0
