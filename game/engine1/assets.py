"""Asset store: named assets with LOD levels, each produced on demand by a provider and cached.

A provider is registered by the adapter with ``available()`` (cheap: files present and checked) and
``load(level)`` returning a NumPy array. A provider whose files are missing or fail their checksum reports no
levels; the LOD resolver then answers LEGACY and the page shows the existing renderer.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .lod import AssetLevels


@dataclass
class Provider:
    levels: int
    available: Callable[[], tuple[bool, ...]]
    load: Callable[[int], np.ndarray]
    note: str = ""


@dataclass
class AssetStore:
    providers: dict[str, Provider] = field(default_factory=dict)
    _cache: dict = field(default_factory=dict)
    _avail: dict = field(default_factory=dict)
    load_ms: dict = field(default_factory=dict)  # (key, level) -> first load time (transition spikes)

    def register(self, key: str, provider: Provider) -> None:
        self.providers[key] = provider
        self._avail.pop(key, None)

    def levels(self, key: str) -> AssetLevels:
        if key not in self._avail:
            p = self.providers.get(key)
            if p is None:
                self._avail[key] = AssetLevels((False,))
            else:
                try:
                    self._avail[key] = AssetLevels(tuple(bool(x) for x in p.available()))
                except Exception as exc:  # noqa: BLE001 - a broken asset only means "use the legacy view"
                    self._avail[key] = AssetLevels((False,) * max(1, p.levels), {"error": f"{type(exc).__name__}: {exc}"})
        return self._avail[key]

    def get(self, key: str, level: int) -> np.ndarray:
        k = (key, level)
        if k not in self._cache:
            t0 = time.perf_counter()
            self._cache[k] = self.providers[key].load(level)
            self.load_ms[k] = (time.perf_counter() - t0) * 1000.0
        return self._cache[k]

    def drop(self) -> None:
        self._cache.clear()
