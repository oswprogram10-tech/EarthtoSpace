"""Shared contract: a new facility of a base opened in play is staffed only by people who really live there.

Everywhere else a new building opens with its 50 template jobs filled until the weekly hiring at the end of the tick. On a
base nobody lives in those 50 were paid once (60 or 50) and, with nobody to receive it, the wage went to the treasury: 260
for the five facilities of a giant planet's station (a776fec, 066528f).

The rule asks for a settlement block, not for an adapter: ``per_base`` is the block of ``game.space.frontier`` (31 solid
worlds), ``one_block`` the game's one ``m5b_settlement`` block, as the giant planets' stations write it. Measured where the
money is paid: just before and just after stage 7."""

from __future__ import annotations

import numpy as np
import pytest

import game.core.engine as engine_mod
from game.core.commands import BuildModuleCommand, FrontierCommand
from game.core.constants import PROF_ENGINEER, PROF_LABORER, PROF_MACHINIST
from game.core.engine import SimulationCore
from game.space import settlement as S
from tools import m5b_solid_worlds_flow as flow

BODY, DOME = "venus", "building.radiation_shield_dome"
SHAPES = pytest.mark.parametrize("shape", ["per_base", "one_block"])
CREW = {PROF_ENGINEER: 10, PROF_MACHINIST: 10, PROF_LABORER: 5}


class Payroll:
    """What each stage 7 finds and pays in one region."""

    def __init__(self, monkeypatch, uid: int):
        self.weeks: list[dict] = []
        real = engine_mod.stage7_accounting_and_dividends

        def spy(st):
            r = int(np.flatnonzero(st.region_uid == uid)[0])
            bs, at = S._site_buildings(st, r), st.pop_region_id == r
            n = st.bldg_employed_by_prof.shape[1]
            week = {"level": {st.bldg_idx_to_key[b]: int(st.bldg_level[b]) for b in bs},
                    "live": np.bincount(st.pop_profession[at], weights=st.pop_size[at], minlength=n),
                    "jobs": {st.bldg_idx_to_key[b]: st.bldg_employed_by_prof[b].copy() for b in bs}}
            real(st)
            week["paid"] = {st.bldg_idx_to_key[b]: float(st.bldg_wages_paid[b]) for b in bs}
            self.weeks.append(week)

        monkeypatch.setattr(engine_mod, "stage7_accounting_and_dividends", spy)

    def check(self):
        for w in self.weeks:
            jobs = sum(w["jobs"].values())
            assert np.all(jobs <= w["live"] + 1e-6)
            if w["live"].sum() == 0:
                assert not jobs.any() and not any(w["paid"].values())


def _base(tmp_path, monkeypatch):
    """Venus really surveyed and founded (unapproved fixture policy, trips shortened like the Mars leg)."""
    core = SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_frontier=str(flow.compressed(8 / 37, tmp_path)))
    core.set_player_country(int(core.state.country_code_to_idx["CHI"]))
    while BODY not in core.state.m5b_frontier["sites"]:
        core.enqueue_commands(flow.orders(core, BODY, 60))
        core.step_week()
        assert core.state.current_week < 200
    r = flow._site(core.state, BODY)
    return core, r, Payroll(monkeypatch, int(core.state.region_uid[r]))


def _as(core, shape):
    if shape == "one_block":  # the same base in the form the other adapter writes
        core.state.m5b_settlement, core.state.m5b_frontier = core.state.m5b_frontier["sites"][BODY], {}


def _build_all(core, r, keys):
    """Order the facilities from stock that really arrived, again if a deposit ran short, until they stand."""
    st, me = core.state, int(core.player_country_id)
    while True:
        plots = {st.bldg_idx_to_key[b]: b for b in S._site_buildings(st, r)}
        missing = [k for k in keys if int(st.bldg_level[plots[k]]) == 0]
        if not missing:
            return
        queued = {int(q["building_id"]) for q in st.construction_queue if q.get("stalled_reason") != "INSUFFICIENT_ESCROW"}
        if not np.any((st.region_stockpile[r] < 0.25 * st.region_stockpile_max[r])[flow.SHIPPED]):
            core.enqueue_commands([BuildModuleCommand(country_id=me, site_id=r, module_type_id=k, priority_slot=0)
                                   for k in missing if plots[k] not in queued])
        core.step_week()
        assert st.current_week < 900


@SHAPES
def test_nobody_is_employed_or_paid_at_an_empty_base(shape, tmp_path, monkeypatch):
    core, r, pay = _base(tmp_path, monkeypatch)
    _as(core, shape)
    assert S.bases_founded_in_play(core.state) == {r}
    keys = [core.state.bldg_idx_to_key[b] for b in S._site_buildings(core.state, r)]
    _build_all(core, r, keys)
    for _ in range(4):
        core.step_week()
    pay.check()
    first = {k: next(w for w in pay.weeks if w["level"][k] == 1) for k in keys}  # each one's first payroll was seen
    assert len(first) == 5 and all(not w["jobs"][k].any() and w["paid"][k] == 0.0 for k, w in first.items())
    assert S.residents(core.state, r) == 0


@SHAPES
def test_a_new_facility_takes_only_the_idle_residents_of_its_professions(shape, tmp_path, monkeypatch):
    """Four facilities, a real crew of 25, then the fifth: it opens with those of the 25 who have no job, not with 50."""
    core, r, pay = _base(tmp_path, monkeypatch)
    st, me = core.state, int(core.player_country_id)
    home = S._owner_earth_regions(st, me)[0]
    _build_all(core, r, [k for k in (st.bldg_idx_to_key[b] for b in S._site_buildings(st, r)) if k != DOME])
    while S.residents(st, r) < 25:
        with flow.F.site_view(st, BODY):
            go = not S._voyages(st) and S.headroom(st) >= 25
        if go:
            core.enqueue_commands([FrontierCommand(country_id=me, action="dispatch", body_id=BODY, region_id=home, profession=q,
                                                   count=n, request_id=f"go{q}") for q, n in CREW.items()])
        core.step_week()
        assert st.current_week < 900
    _as(core, shape)
    dome = next(b for b in S._site_buildings(st, r) if st.bldg_idx_to_key[b] == DOME)
    core.enqueue_commands([BuildModuleCommand(country_id=me, site_id=r, module_type_id=DOME, priority_slot=0)])
    core.step_week()
    item = next(q for q in st.construction_queue if int(q["building_id"]) == dome)
    item["points_done"], item["weeks_elapsed"] = float(item["required_points"]), int(item["min_weeks"])
    others = [b for b in S._site_buildings(st, r) if b != dome]
    st.bldg_employed_by_prof[others] = 0  # everybody idle but two engineers, who keep their job at the reactor
    st.bldg_employed_by_prof[others[0], PROF_ENGINEER] = 2
    core.step_week()
    pay.check()
    week = pay.weeks[-1]
    assert week["level"][DOME] == 1
    want = np.minimum([{PROF_LABORER: 10, PROF_MACHINIST: 20, PROF_ENGINEER: 20}.get(p, 0) for p in range(week["live"].size)],
                      week["live"] - np.eye(week["live"].size)[PROF_ENGINEER] * 2)
    assert week["jobs"][DOME].tolist() == want.tolist() and 0 < week["jobs"][DOME].sum() <= 25
    assert 0.0 < week["paid"][DOME] <= float(week["jobs"][DOME].sum()) * 1.5


def test_the_six_bases_and_every_ordinary_game_keep_their_hiring():
    """test_m5b_lunar_only_r3 pins what a new building does there; here: the new rule never reaches them."""
    assert S.SCENARIO_SITE_CODES == {"luna_shackleton", "mars_arcadia", "luna_tranquillitatis", "neo_bennu"}
    for variant in (None, *(s.variant for s in S.SITES)):
        st = SimulationCore.load_scenario(flow.SCENARIO, seed=1000, m5b_settlement=variant).state
        assert bool(st.m5b_settlement) == (variant is not None) and S.bases_founded_in_play(st) == frozenset()
    for name in ("scenario_1957.json", "m1_scenario.json"):
        st = SimulationCore.load_scenario(flow.SCENARIO.parent / name, seed=1000).state
        assert S.bases_founded_in_play(st) == frozenset()
