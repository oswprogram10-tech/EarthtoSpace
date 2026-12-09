"""Headless smoke, determinism, parallel AI, save/load, and 1,000-week endurance suites."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import hashlib
import os
import time
from pathlib import Path

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.commands import (
    BuildModuleCommand,
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    OpenTradeRouteCommand,
    ReleaseRegionCommand,
    SafetyMode,
    hash_command_log,
)
from game.core.constants import GOOD_ID_BY_CODE, LAW_SLOT_COLONY
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.economy.accounting import verify_invariants
from tools.run_headless import _check_smoke_assertions, run_headless


def _get_rss_mb() -> float:
    """Return current process resident set size (MiB) on Windows/POSIX using stdlib."""
    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
        handle = k32.GetCurrentProcess()
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), ctypes.wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return float(pmc.WorkingSetSize) / (1024.0 * 1024.0)
    try:
        import resource  # type: ignore

        return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 1024.0
    except Exception:
        return 0.0


def test_smoke_1957_260w_all_ai_and_determinism():
    """1957 Space Race 260w AI-only gate + identical-seed double-run determinism."""
    r1 = run_headless("data/scenario_1957.json", weeks=260, seed=42, all_ai=True)
    failures = _check_smoke_assertions(r1)
    assert not failures, f"1957 smoke criteria failed: {failures}"

    r2 = run_headless("data/scenario_1957.json", weeks=260, seed=42, all_ai=True)
    assert r1["state_hash"] == r2["state_hash"], "1957 260w identical-seed state hash diverged"


def test_smoke_2035_156w_all_ai_and_determinism():
    """2035 Solar System 156w AI-only gate + identical-seed double-run determinism + <10ms tick."""
    r1 = run_headless("data/scenario_2035.json", weeks=156, seed=42, all_ai=True)
    failures = _check_smoke_assertions(r1)
    assert not failures, f"2035 smoke criteria failed: {failures}"
    assert float(r1["mean_tick_ms"]) < 10.0, f"2035 156w mean tick exceeded 10ms: {r1['mean_tick_ms']:.3f}ms"

    r2 = run_headless("data/scenario_2035.json", weeks=156, seed=42, all_ai=True)
    assert r1["state_hash"] == r2["state_hash"], "2035 156w identical-seed state hash diverged"


def test_parallel_ai_and_mid_campaign_saveload_determinism(tmp_path: Path):
    """Parallel AI workers match sequential evaluation; save/load preserves queue, cargo, leases & subjects."""
    # 1) Compare max_workers=1 vs max_workers=2 on 12 weeks of 2035
    def run_seq_or_par(max_workers: int) -> tuple[str, str]:
        core = SimulationCore.load_scenario("data/scenario_2035.json", seed=2035)
        cids = list(range(6))
        cmd_hashes: list[str] = []
        for _ in range(12):
            snap = core.create_snapshot()
            cmds = evaluate_all_ai_countries(snap, cids, max_workers=max_workers)
            cmd_hashes.append(hash_command_log(cmds))
            core.enqueue_commands(cmds)
            core.step_week()
        return hashlib.sha256("\n".join(cmd_hashes).encode("utf-8")).hexdigest(), core.get_state_hash()

    ch_seq, sh_seq = run_seq_or_par(1)
    ch_par, sh_par = run_seq_or_par(2)
    assert ch_seq == ch_par, "Parallel AI command stream diverged from sequential"
    assert sh_seq == sh_par, "Parallel AI final state hash diverged from sequential"

    # 2) Mid-campaign save/load with construction queue, multi-hop trade, lease, and released subject
    core = SimulationCore.load_scenario("data/scenario_2035.json", seed=777)
    st = core.state
    ceres_idx = st.region_code_to_idx["asteroid_ceres"]
    luna_idx = st.region_code_to_idx["luna_shackleton"]
    ksc_idx = st.region_code_to_idx["earth_usa_ksc"]
    alcantara_idx = st.region_code_to_idx["earth_brz_alcantara"]

    core.enqueue_commands([
        BuildModuleCommand(country_id=0, site_id=ksc_idx, module_type_id="building.earth_steel_mill"),
        OpenTradeRouteCommand(
            country_id=0, source_market=3, target_market=0,
            good_id=GOOD_ID_BY_CODE["goods.water_ice"], is_import=True,
        ),
        NegotiateLeaseCommand(
            country_id=0, host_country_id=4, host_region_id=alcantara_idx,
            action="SIGN", weekly_fee=1500.0,
        ),
        ReleaseRegionCommand(
            country_id=0, region_ids=(luna_idx,), release_type="DOMINION",
            custom_name="Luna Dominion", play_as=False,
        ),
    ])
    for _ in range(4):
        snap = core.create_snapshot()
        core.enqueue_commands(evaluate_all_ai_countries(snap, [1, 2, 3, 4, 5]))
        core.step_week()

    assert len(st.lease_treaties) >= 1
    assert int(st.country_id.shape[0]) == 7

    saved = save_simulation(core, tmp_path / "mid_complex.sgs")
    restored = load_simulation(saved)
    assert restored.get_state_hash() == core.get_state_hash()

    for _ in range(16):
        c_list = list(range(1, int(core.state.country_id.shape[0])))
        cmds_a = evaluate_all_ai_countries(core.create_snapshot(), c_list)
        cmds_b = evaluate_all_ai_countries(restored.create_snapshot(), c_list)
        assert hash_command_log(cmds_a) == hash_command_log(cmds_b)
        core.enqueue_commands(cmds_a)
        restored.enqueue_commands(cmds_b)
        core.step_week()
        restored.step_week()
        assert core.get_state_hash() == restored.get_state_hash()


def _run_1000w_endurance(scenario_path: str, with_all_ai: bool, tag: str) -> None:
    core = SimulationCore.load_scenario(scenario_path, seed=1000)
    st = core.state
    rss_start = _get_rss_mb()

    tick_ms: list[float] = []
    max_goods_err = 0.0
    max_money_err = 0.0

    for w in range(1000):
        if with_all_ai:
            cids = list(range(int(st.country_id.shape[0])))
            snap = core.create_snapshot()
            core.enqueue_commands(evaluate_all_ai_countries(snap, cids))

        prev_goods = st.snapshot_all_goods()
        prev_money = st.total_system_money()
        core.step_week_with_metrics()
        tick_ms.append(float(core.last_tick_ms))

        # 1) NaN / Inf checks
        assert np.all(np.isfinite(st.market_current_price)), f"{tag} w={w}: NaN/Inf in market_current_price"
        assert np.all(np.isfinite(st.country_treasury)), f"{tag} w={w}: NaN/Inf in country_treasury"
        assert np.all(np.isfinite(st.region_stockpile)), f"{tag} w={w}: NaN/Inf in region_stockpile"
        assert np.all(np.isfinite(st.bldg_cash_reserve)), f"{tag} w={w}: NaN/Inf in bldg_cash_reserve"
        assert np.all(np.isfinite(st.pop_cash)), f"{tag} w={w}: NaN/Inf in pop_cash"
        assert np.all(np.isfinite(st.pop_sol)), f"{tag} w={w}: NaN/Inf in pop_sol"

        # 2) Non-negative stockpiles, pops & building levels
        assert np.all(st.region_stockpile >= -1e-9), f"{tag} w={w}: Negative stockpile"
        assert np.all(st.pop_size >= 0), f"{tag} w={w}: Negative pop_size"
        assert np.all(st.bldg_level >= 0), f"{tag} w={w}: Negative bldg_level"

        # 3) Goods & money conservation invariants
        verify_invariants(st, prev_goods, prev_money)
        g_err = float(
            np.max(
                np.abs(
                    st.snapshot_all_goods()
                    - (prev_goods + st.tick_goods_produced - st.tick_goods_consumed - st.tick_goods_lost)
                )
            )
        )
        m_err = abs(st.total_system_money() - (prev_money + st.tick_money_minted - st.tick_money_burned))
        max_goods_err = max(max_goods_err, g_err)
        max_money_err = max(max_money_err, m_err)

        # 4) Regional employment <= regional population strictly across every tick
        n_r = int(st.region_id.shape[0])
        for r in range(n_r):
            reg_pop = int(np.sum(st.pop_size[st.pop_region_id == r]))
            reg_emp = int(np.sum(st.bldg_employed_by_prof[st.bldg_region_id == r]))
            assert reg_emp <= reg_pop, f"{tag} w={w} r={r}: employed {reg_emp} > pop {reg_pop}"

        # 5) Edge capacity usage <= capacity_max
        if st.edge_capacity_max.shape[0] > 0:
            over = st.edge_capacity_used - st.edge_capacity_max
            assert float(np.max(over)) <= 1e-3, f"{tag} w={w}: edge over-capacity {float(np.max(over))}"

        # 6) Pop group explosion guard
        assert int(st.pop_id.shape[0]) <= 48 * n_r, f"{tag} w={w}: pop groups {st.pop_id.shape[0]} > {48 * n_r}"

    rss_end = _get_rss_mb()
    warm = tick_ms[5:] if len(tick_ms) > 5 else tick_ms
    mean_ms = float(np.mean(warm))
    p95_ms = float(np.percentile(warm, 95))
    bldg_sum = int(np.sum(st.bldg_level))
    bankrupt_cnt = int(np.sum(st.bldg_is_bankrupt))
    total_pop = int(np.sum(st.pop_size))
    print(
        f"\n[1000W ENDURANCE {tag}] mean={mean_ms:.3f}ms p95={p95_ms:.3f}ms "
        f"bldg_sum={bldg_sum} bankrupt={bankrupt_cnt} pop={total_pop} "
        f"pop_groups={st.pop_id.shape[0]} max_g_err={max_goods_err:.2e} max_m_err={max_money_err:.2e} "
        f"rss={rss_start:.1f}->{rss_end:.1f}MB"
    )
    if tag == "M1":
        assert mean_ms < 10.0, f"{tag} mean tick exceeded 10ms budget: {mean_ms:.3f}ms"
    else:
        assert mean_ms < 15.0, f"{tag} 1000w mean tick exceeded 15ms stability guard: {mean_ms:.3f}ms"


@pytest.mark.slow
def test_endurance_1000w_m1():
    """§6.3: 1,000-week endurance run on M1 headless 3-node scenario."""
    _run_1000w_endurance("data/m1_scenario.json", with_all_ai=False, tag="M1")


@pytest.mark.slow
def test_endurance_1000w_2035():
    """§6.3: 1,000-week endurance run on 2035 scenario with all 6 AI powers."""
    _run_1000w_endurance("data/scenario_2035.json", with_all_ai=True, tag="2035")


@pytest.mark.slow
def test_endurance_1000w_1957():
    """§6.3: 1,000-week endurance run on 1957 scenario with all 6 AI powers."""
    _run_1000w_endurance("data/scenario_1957.json", with_all_ai=True, tag="1957")
