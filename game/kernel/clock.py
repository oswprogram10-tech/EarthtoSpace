"""Where the time of a tick goes. Measuring reads the clock only; nothing of the state."""

from __future__ import annotations

import math
import time
from collections.abc import Iterable


class StageClock:
    """Wall time per named stage of one tick. ``close(name)`` books everything since the previous close on ``name``."""

    def __init__(self) -> None:
        self.started = self._last = time.perf_counter()
        self.stage_ms: dict[str, float] = {}

    def close(self, name: str) -> None:
        now = time.perf_counter()
        self.stage_ms[name] = self.stage_ms.get(name, 0.0) + (now - self._last) * 1000.0
        self._last = now

    @property
    def total_ms(self) -> float:
        return (self._last - self.started) * 1000.0


def summary(samples_ms: Iterable[float], budget_ms: float | None = None) -> dict[str, float | int]:
    """Mean, p50, p95, p99 (nearest rank: a value that was really measured), max and, with a budget, the weeks over it."""
    v = sorted(float(x) for x in samples_ms)
    if not v:
        return {"n": 0}

    def rank(p: float) -> float:
        return v[min(len(v) - 1, max(0, math.ceil(p * len(v)) - 1))]

    out: dict[str, float | int] = {"n": len(v), "mean": sum(v) / len(v), "p50": rank(0.50), "p95": rank(0.95),
                                   "p99": rank(0.99), "max": v[-1]}
    if budget_ms is not None:
        out["over_budget"] = sum(1 for x in v if x > budget_ms)
    return out
