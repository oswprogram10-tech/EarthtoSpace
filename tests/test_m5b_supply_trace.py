"""The supply diagnosis (tools/m5b_supply_trace.py) only looks: the same game comes out, and every asked week has one answer."""

from __future__ import annotations

import pytest

from tools import m5b_solid_worlds_flow as flow, m5b_supply_trace as trace

SHORT = 8 / 37


@pytest.mark.parametrize("body,owner", [("ryugu", "CHI"), ("neptune_orbit", "BRZ")])
def test_looking_changes_nothing_and_every_waiting_week_is_explained(body, owner):
    weeks = 260 if body == "ryugu" else 420
    seen = trace.play(body, owner, 1000, weeks, True, SHORT, True, "goods.water_ice")
    blind = trace.play(body, owner, 1000, weeks, True, SHORT, False, "goods.water_ice")
    assert seen["hash"] == blind["hash"]
    t = seen["trace"]
    assert t.wait_weeks == sum(t.why["goods.water_ice"].values()) > 0
    assert all(c["other"] == 0 for c in t.why.values()), t.why
    assert {w for w, g, *_ in t.loads if g == "goods.water_ice"} == {w for w, why in t.log.items() if why == "shipped"}
    assert seen["jobs"] == 0


def test_design_shape_leaves_apophis_at_the_survey():
    """Its gravity has no recorded value, so without an answer in the policy the base is refused."""
    core = trace.play("apophis", "EUR", 1000, 40, True, SHORT, True, "goods.water_ice")
    assert core["marks"]["refused"][1] == "M5B_HOLD:gravity_g" and "founded" not in core["marks"]
    assert core["core"].state.m5b_frontier["surveys"]["apophis"]["status"] == flow.F.DONE
