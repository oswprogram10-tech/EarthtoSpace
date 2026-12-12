"""C01 fiscal guard, after route capacity and ordinary affordability."""
import pytest

from game.core.constants import GOOD_ID_BY_CODE
from game.economy.market import _NUCLEAR_FUEL, _earth_fuel_quantity


@pytest.mark.parametrize("qty,refill,cash,reserve,price,expected", [
    (10, 0, 100, 100, 10, 0),
    (10, 0, 100, 60, 10, 4),
    (10, 6, 100, 60, 10, 6),
    (10, 3, 100, 60, 10, 4),
    (2, 9, 20, 60, 10, 2),
    (10, 0, 100, 0, 10, 10),
    (10, 0, 0, 100, 0, 10),
    (0, 5, 0, 100, 10, 0),
])
def test_refill_priority(qty, refill, cash, reserve, price, expected):
    assert _earth_fuel_quantity(qty, refill, cash, reserve, price) == expected


def test_guard_good():
    assert _NUCLEAR_FUEL == GOOD_ID_BY_CODE["goods.nuclear_fuel"]


def test_successive_routes_do_not_reuse_priority():
    cash, remaining, protected = 100., 7., 80.
    for wanted, expected in [(5., 5.), (5., 2.), (3., 0.)]:
        accepted = _earth_fuel_quantity(wanted, remaining, cash, protected, 10.)
        assert accepted == expected
        cash -= accepted * 10.
        remaining = max(0., remaining - accepted)
    assert cash == 30.
