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


class MissingResourceError(FileNotFoundError):
    """A bundled data file required at startup was not found in any application root."""


def resource_search_roots() -> list[Path]:
    """Application roots searched for bundled data, independent of the working directory.

    Order: resolve_app_root() (source tree, PyInstaller _MEIPASS / _internal, Nuitka exe dir),
    then the frozen executable's own directory (installer layout that places data next to the exe).
    """
    roots = [resolve_app_root()]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir not in roots:
            roots.append(exe_dir)
    return roots


def resolve_resource(rel_path: str | Path) -> Path:
    """Return the absolute path of a bundled resource, or raise MissingResourceError listing every path tried.

    Absolute paths are returned unchanged if they exist. Relative paths are never resolved against the
    current working directory, so launching from a shortcut, another folder or a console behaves the same.
    """
    rel = Path(rel_path)
    if rel.is_absolute():
        if rel.exists():
            return rel
        raise MissingResourceError(f"Required resource not found: {rel}")
    tried = [root / rel for root in resource_search_roots()]
    for cand in tried:
        if cand.exists():
            return cand
    listing = "\n".join(f"  - {p}" for p in tried)
    raise MissingResourceError(f"Required resource '{rel.as_posix()}' not found. Searched:\n{listing}")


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


FORECAST_PAIR_ENV = "ETS_M45_FORECAST_PAIR"


def apply_forecast_pair_thread_budget(environ=None, cpu_count: int | None = None) -> int | None:
    """ETS-M45-R9-FORECAST-PAIR (default OFF): when the relief forecast pair is requested (``ETS_M45_FORECAST_PAIR=1``)
    and ``NUMBA_NUM_THREADS`` is not set, size this process's Numba thread pool so that the pair's second process
    keeps a core of its own: cores - 1 (worker) - 1 (window and system), at least 1. Must run before Numba loads,
    which is why it lives here and not in ``game.economy.forecast_pair`` (importing ``game.economy`` loads Numba);
    the formula is ``forecast_pair.main_thread_budget`` and a test keeps the two equal. Returns the value set, or
    None when nothing was changed (pair not requested, or the thread count chosen by the user). OFF: no effect."""
    env = os.environ if environ is None else environ
    if env.get(FORECAST_PAIR_ENV, "") != "1" or env.get("NUMBA_NUM_THREADS"):
        return None
    worker = max(1, int(env.get("ETS_M45_FORECAST_PAIR_THREADS", "1") or 1))
    n = int(cpu_count if cpu_count is not None else (os.cpu_count() or 1))
    budget = max(1, n - worker - 1)
    env["NUMBA_NUM_THREADS"] = str(budget)
    return budget
