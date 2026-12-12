"""Shared pytest configuration.

B2-PERF-07 P07-01 (ORIGINAL vs CONTRACT_ADJUSTED): the cache-contract test modules of B2-PERF-02..06 check the
per-snapshot tolist cache through ``_snap_list`` on the small test scenarios. Since P07-01 the product converts an
array smaller than ``game.ai.layers.SNAP_LIST_CACHE_MIN_SIZE`` with a fresh ``tolist()`` instead of the cache, so
those modules would no longer reach the code path they were written for. They therefore run with the threshold set
to 0 (every array through the cache, as in B2-PERF-06): this is the ORIGINAL run, with their code and expected
values unchanged. Every other test runs with the product threshold.

``pytest --snap-list-threshold=product`` runs those modules at the product threshold as well (the CONTRACT_ADJUSTED
evidence run). The expected differences, test by test, and the tests that cover the product threshold are listed in
docs/b2_perf07/ORIGINAL_VS_ADJUSTED_TESTS.csv.
"""

from __future__ import annotations

import pytest

# The B2-PERF-02..06 cache-contract modules (ORIGINAL expectations, written for "every array is cached").
ORIGINAL_CACHE_CONTRACT_MODULES = frozenset({
    "test_b2_perf02_ai_cache",
    "test_b2_perf03_cache_safety",
    "test_b2_perf04_cache_contract",
    "test_b2_perf05_small_scenario",
    "test_b2_perf06_snapshot_extension",
})


def pytest_addoption(parser):
    parser.addoption(
        "--snap-list-threshold",
        choices=("original", "product"),
        default="original",
        help="B2-PERF-07: threshold used by the B2-PERF-02..06 cache-contract modules "
        "(original = 0, every array cached; product = the product value).",
    )


@pytest.fixture(autouse=True, scope="module")
def _original_cache_contract_threshold(request):
    """Module-scoped so it is in place before any module fixture of those modules computes anything."""
    name = request.module.__name__.rsplit(".", 1)[-1]
    if name not in ORIGINAL_CACHE_CONTRACT_MODULES or request.config.getoption("--snap-list-threshold") != "original":
        yield
        return
    import game.ai.layers as layers

    saved = layers.SNAP_LIST_CACHE_MIN_SIZE
    layers.SNAP_LIST_CACHE_MIN_SIZE = 0
    try:
        yield
    finally:
        layers.SNAP_LIST_CACHE_MIN_SIZE = saved
