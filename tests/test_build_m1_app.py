"""Smoke tests for M1 packaging entry point, Numba cache warmup, and build artifacts."""

from __future__ import annotations

from pathlib import Path

from build.m1_app import run_m1_headless_verification
from build.numba_cache import configure_numba_cache, warmup_numba_kernels


def test_numba_cache_and_m1_app_headless(tmp_path):
    cache_dir = configure_numba_cache(tmp_path / "numba_cache")
    assert cache_dir.exists()

    warmed = warmup_numba_kernels("data/m1_scenario.json")
    assert warmed.exists()

    result = run_m1_headless_verification("data/m1_scenario.json")
    assert result.passed
    assert result.weeks == 100
    assert result.bankrupt_count == 0
    assert result.max_sol_drift <= 0.15
    assert result.deterministic_match
    assert result.avg_tick_ms < 10.0


def test_build_packaging_scripts_exist():
    build_dir = Path("build")
    ps1 = build_dir / "build_windows.ps1"
    iss = build_dir / "installer.iss"
    assert ps1.is_file()
    assert iss.is_file()
    ps1_text = ps1.read_text(encoding="utf-8")
    iss_text = iss.read_text(encoding="utf-8")
    assert "nuitka" in ps1_text and "PyInstaller" in ps1_text
    assert "NUMBA" in ps1_text or "numba_cache" in ps1_text
    assert "SolarisM1_Setup" in iss_text
    assert "m1_scenario.json" in iss_text
