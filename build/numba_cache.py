"""Numba JIT cache directory configuration and kernel warmup utilities for packaged Windows builds."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def resolve_app_root() -> Path:
    """Resolve base directory for source runs and frozen Nuitka/PyInstaller executables."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def configure_numba_cache(cache_dir: str | Path | None = None) -> Path:
    """Set NUMBA_CACHE_DIR to a writable location before importing Numba-compiled kernels."""
    if cache_dir is not None:
        target = Path(cache_dir)
    elif getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
        target = Path(local_app) / "SolarisGrandStrategyM1" / "numba_cache"
    else:
        target = resolve_app_root() / ".numba_cache"

    target.mkdir(parents=True, exist_ok=True)
    os.environ["NUMBA_CACHE_DIR"] = str(target)
    return target


def warmup_numba_kernels(scenario_path: str | Path | None = None) -> Path:
    """Configure Numba cache and compile all M1 kernels by executing 5 warmup ticks."""
    cache_path = configure_numba_cache()
    from game.core.engine import SimulationCore

    scen = Path(scenario_path) if scenario_path is not None else resolve_app_root() / "data" / "m1_scenario.json"
    core = SimulationCore.load_scenario(scen, seed=42)
    for _ in range(5):
        core.step_week()
    return cache_path
