"""Permanent numbers. An array index is a position, never an identity: only these numbers may be stored as references."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def uids_from_ids(ids: Sequence[int | None]) -> np.ndarray:
    """Numbers for rows that come with ids: the ids themselves when all are given, positive and unique, else row + 1."""
    n = len(ids)
    if n and all(i is not None and int(i) > 0 for i in ids) and len(set(int(i) for i in ids)) == n:
        return np.asarray([int(i) for i in ids], dtype=np.int64)
    return np.arange(1, n + 1, dtype=np.int64)


def next_after(uids: np.ndarray, current: int = 0) -> int:
    """The first number never used: beyond every number in use and never below the counter ``current``."""
    return max(int(current), int(uids.max()) + 1 if uids.size else 1)


def row_of(uids: np.ndarray, uid: int) -> int:
    """The row that carries ``uid`` now, or -1. A number found twice is a damaged state and is reported as -1."""
    hit = np.flatnonzero(uids == int(uid))
    return int(hit[0]) if hit.size == 1 else -1
