"""Economy package: Numba-accelerated 8-stage economic kernels."""

from game.economy.accounting import stage7_accounting_and_dividends, verify_invariants
from game.economy.escrow import dispatch_escrow_cargo, stage1_clear_escrows, stage6_release_reserved_cash
from game.economy.infrastructure import stage2_tiered_infrastructure
from game.economy.market import (
    compute_clearing_price,
    compute_effective_surcharge,
    compute_latitude_multiplier,
    compute_phase_penalty,
    stage4_clear_markets_and_trade,
)
from game.economy.orders import stage3_aggregate_orders
from game.economy.production import stage5_finalize_production

__all__ = [
    "compute_clearing_price",
    "compute_effective_surcharge",
    "compute_latitude_multiplier",
    "compute_phase_penalty",
    "dispatch_escrow_cargo",
    "stage1_clear_escrows",
    "stage2_tiered_infrastructure",
    "stage3_aggregate_orders",
    "stage4_clear_markets_and_trade",
    "stage5_finalize_production",
    "stage6_release_reserved_cash",
    "stage7_accounting_and_dividends",
    "verify_invariants",
]
