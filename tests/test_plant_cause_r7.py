"""ETS-M4-POWER-OUTAGE-CAUSE-R7: a received amount is never rounded onto or across the 1 % or 95 % line it is judged by."""

from __future__ import annotations

import math
import re
from fractions import Fraction

import numpy as np
import pytest

from game.core import plant_cause as pc


@pytest.mark.parametrize("got,text", [
    (0.0, "0"), (0.000018, "0.001 미만"), (0.044999982, "0.044999982"), (0.045, "0.045"), (0.0450001, "0.0450001"),
    (4.2749, "4.2749"), (4.274999982, "4.274999982"), (math.nextafter(4.275, 0.0), "4.274999999999999"), (4.275, "4.275"),
    (4.2751, "4.2751"), (1.305, "1.305"), (3.2712088306434723, "3.271"), (4.5, "4.5"),
])
def test_received_of_an_order_of_four_and_a_half(got, text):
    assert pc._of(4.5, got, 4.5) == f"주문 4.5 중 {text}"


def test_the_need_counts_as_well_as_the_order():
    assert pc._of(4.4, 4.27496, 4.5) == "주문 4.4 중 4.27496"  # 95 % of the need is 4.275
    assert pc._of(4.4, 4.27496) == "주문 4.4 중 4.275"  # not known: only the order's own lines
    assert pc._of(1000.0, 949.7) == "주문 1,000 중 949.7"
    assert pc._of(1000.0, 940.4) == "주문 1,000 중 940"


def test_the_amount_shown_is_on_the_side_it_really_is_on():
    rng = np.random.default_rng(5)
    for whole in (4.5, 0.37, 1250.0, 98765.4):
        for limit in ("0.01", "0.95"):
            line = Fraction(limit) * Fraction(repr(whole))
            for _ in range(400):
                got = float(line) * (1.0 + float(rng.choice([-1.0, 1.0])) * 10.0 ** -float(rng.uniform(1.5, 15.5)))
                shown = re.search(r"중 ([\d,.]+)$", pc._of(whole, got, whole))
                assert shown, (whole, got)
                x, real = Fraction(shown[1].replace(",", "")), Fraction(repr(got))
                assert (x > line, x < line) == (real > line, real < line), (whole, got, shown[1])


@pytest.mark.parametrize("bad", [math.nan, math.inf, -1.0])
def test_meaningless_amounts_are_left_as_they_were(bad):
    assert pc._amount(bad, "x", (4.5, 4.5)) == "x"
    assert pc._amount(1.0, "1", (bad, 4.5)) == "1"
