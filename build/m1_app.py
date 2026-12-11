"""Minimal M1 PySide6 entry point: single empty window + M1 headless verification button."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path

from build.numba_cache import configure_numba_cache, resolve_app_root
from build.sol_drift import capture_sol, sol_drift

# Ensure Numba cache directory is configured prior to importing engine kernels
configure_numba_cache()

from game.core.engine import SimulationCore  # noqa: E402
from game.economy.accounting import verify_invariants  # noqa: E402


@dataclass(frozen=True)
class M1VerificationResult:
    passed: bool
    weeks: int
    bankrupt_count: int
    max_sol_drift: float
    avg_tick_ms: float
    state_hash: str
    deterministic_match: bool
    summary: str
    # B2-FIX-04 B203-ID02: SoL is matched per permanent pop UID (build/sol_drift.py); pops that appeared or
    # disappeared are listed for the lifecycle / survival checks instead of being compared or skipped
    sol_compared: int = 0
    new_pop_uids: tuple[int, ...] = ()
    retired_pop_uids: tuple[int, ...] = ()


def run_m1_headless_verification(scenario_path: str | Path | None = None) -> M1VerificationResult:
    """Execute 100-week M1 headless verification, invariant checks, determinism, and timing."""
    scen = Path(scenario_path) if scenario_path is not None else resolve_app_root() / "data" / "m1_scenario.json"

    # Warmup 5 ticks
    warm = SimulationCore.load_scenario(scen, seed=42)
    for _ in range(5):
        warm.step_week()

    # Run 1 (100 weeks + invariant checks + timing)
    core1 = SimulationCore.load_scenario(scen, seed=42)
    init_sol = capture_sol(core1.state)  # per permanent pop UID, not the external scenario id

    t0 = time.perf_counter()
    for _ in range(100):
        g0 = core1.state.snapshot_all_goods()
        m0 = core1.get_total_system_money()
        core1.step_week()
        verify_invariants(core1.state, g0, m0)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    avg_tick_ms = elapsed_ms / 100.0

    bankrupt_count = sum(1 for b in core1.buildings if b.is_bankrupt or b.cash_reserve <= 0.0)
    drift = sol_drift(init_sol, core1.state)
    max_sol_drift = drift.max_drift
    hash1 = core1.get_state_hash()

    # Run 2 (determinism check)
    core2 = SimulationCore.load_scenario(scen, seed=42)
    for _ in range(100):
        core2.step_week()
    hash2 = core2.get_state_hash()
    deterministic_match = hash1 == hash2

    passed = (
        bankrupt_count == 0
        and max_sol_drift <= 0.15
        and drift.complete  # a retired pop's SoL cannot be checked: fail instead of skipping it
        and deterministic_match
        and avg_tick_ms < 10.0
    )

    summary = (
        f"M1 Headless Verification: {'PASS' if passed else 'FAIL'}\n"
        f"- Weeks Simulated: 100\n"
        f"- Bankrupt Buildings: {bankrupt_count}\n"
        f"- Max SoL Drift: {max_sol_drift * 100:.2f}% (limit <= 15.00%)\n"
        f"- SoL Compared Per Pop UID: {drift.compared} (new {len(drift.new_uids)}, retired {len(drift.retired_uids)})\n"
        f"- Avg Tick Time: {avg_tick_ms:.3f} ms (limit < 10.000 ms)\n"
        f"- Deterministic Hash Match: {deterministic_match}\n"
        f"- SHA-256: {hash1}"
    )
    return M1VerificationResult(
        passed=passed,
        weeks=100,
        bankrupt_count=bankrupt_count,
        max_sol_drift=max_sol_drift,
        avg_tick_ms=avg_tick_ms,
        state_hash=hash1,
        deterministic_match=deterministic_match,
        summary=summary,
        sol_compared=drift.compared,
        new_pop_uids=drift.new_uids,
        retired_pop_uids=drift.retired_uids,
    )


def main() -> int:
    """Launch minimal M1 PySide6 window with headless test runner button."""
    from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton, QTextEdit, QVBoxLayout, QWidget

    app = QApplication(sys.argv)
    window = QMainWindow()
    window.setWindowTitle("Solaris Grand Strategy — M1 Packaging Verification")
    window.resize(560, 320)

    central = QWidget()
    layout = QVBoxLayout(central)

    run_btn = QPushButton("M1 헤드리스 테스트 실행")
    output_box = QTextEdit()
    output_box.setReadOnly(True)
    output_box.setPlaceholderText("버튼을 눌러 100주 헤드리스 M1 검증을 실행하세요.")

    def on_run_clicked() -> None:
        run_btn.setEnabled(False)
        output_box.setPlainText("M1 100주 헤드리스 시뮬레이션 실행 중...")
        app.processEvents()
        try:
            result = run_m1_headless_verification()
            output_box.setPlainText(result.summary)
        except Exception as exc:  # noqa: BLE001
            output_box.setPlainText(f"FAIL: {exc!r}")
        finally:
            run_btn.setEnabled(True)

    run_btn.clicked.connect(on_run_clicked)
    layout.addWidget(run_btn)
    layout.addWidget(output_box)
    window.setCentralWidget(central)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
