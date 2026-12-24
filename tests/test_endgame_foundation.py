"""ETS-ENDGAME-FOUNDATION-R1: 2100 boundary, pure raw collector, validated weighted sum, truthful preview, sandbox.

Canon: master design v4.4 §8.5.7 (Score = 0.30 P + 0.30 G + 0.25 S + 0.15 M, each 0..1000; SOL early victory and
sandbox afterwards), SF-U11 and DIP-30 (formula and SOL contract unchanged; the rest goes to CONTENT-INTEGRATION-01).
The only modified state in this file is the explicitly separate boundary fixture (``_fixture_near_2100``), which moves
``current_week`` of a loaded test copy; stock scenarios, saves and game code are not changed.
"""

from __future__ import annotations

import copy
import dataclasses
import importlib.util
import json
import math
import subprocess
from pathlib import Path

import numpy as np
import pytest

from endgame import calendar as cal
from endgame.preview import UNDECIDED, build_preview, format_diagnostic_lines, format_preview_lines, sol_status
from endgame.raw_metrics import MILESTONE_IDS, NOT_STORED, collect_raw_metrics, gdp_by_country
from endgame.score import COMPONENTS, WEIGHTS, NormalizedInput, ScoreInputError, validate_inputs, weighted_total
from game.core.constants import LAYER_EARTH
from game.core.engine import SimulationCore
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.politics.independence import compute_region_independence_metrics
from game.space.missions import M3_MISSION_SPECS, MILESTONE_NAME_BY_ID, advance_missions_week

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {"1836": "data/scenario_1836.json", "1957": "data/scenario_1957.json", "2035": "data/scenario_2035.json"}
W01 = {"1836": 13728, "1957": 7436, "2035": 3380}


def _core(key: str, weeks: int = 0, seed: int = 42) -> SimulationCore:
    core = SimulationCore.load_scenario(SCENARIOS[key] if key in SCENARIOS else key, seed=seed)
    for _ in range(weeks):
        core.step_week()
    return core


def _raw(core) -> dict:
    return json.loads(json.dumps(dataclasses.asdict(collect_raw_metrics(core.state)), default=str))


def _records(st) -> tuple:
    return copy.deepcopy((st.global_milestones, st.country_milestones, st.country_completed_missions, st.active_missions,
                          int(st.rng_state), int(st.current_week)))


# ------------------------------------------------------------------------------------------------ 2100 boundary
@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_2100_boundary_week_of_each_stock_scenario(key):
    st = _core(key).state
    b = cal.boundary(int(st.start_year), 0)
    assert b.w01_week == W01[key] == (2100 - int(st.start_year)) * 52
    assert b.w52_week == W01[key] + 51
    assert cal.year_and_week(st.start_year, W01[key]) == (2100, 1)
    assert cal.year_and_week(st.start_year, W01[key] - 1) == (2099, 52)
    assert cal.year_and_week(st.start_year, W01[key] + 51) == (2100, 52)
    assert cal.year_and_week(st.start_year, W01[key] + 52) == (2101, 1)
    assert not cal.boundary(st.start_year, W01[key] - 1).reached_2100 and cal.boundary(st.start_year, W01[key]).reached_2100


def test_calendar_matches_the_hud_date_and_refuses_bad_input():
    from game.core.state_diff import _format_week_date

    for start, w in ((1836, 13728), (1957, 7436), (2035, 3380), (2035, 3431), (2035, 0)):
        y, wk = cal.year_and_week(start, w)
        assert _format_week_date(w, start) == f"{y}년 W{wk:02d}"
    with pytest.raises(ValueError):
        cal.year_and_week(2035, -1)
    with pytest.raises(ValueError):
        cal.first_week_of_year(2035, 2034)


# ------------------------------------------------------------------------------------------------ weighted sum
def _inp(p=0.0, g=0.0, s=0.0, m=0.0):
    return {k: NormalizedInput(v, "test-only fixture value") for k, v in zip(COMPONENTS, (p, g, s, m))}


def test_weights_are_the_canonical_ones():
    assert COMPONENTS == ("prestige", "gdp", "space", "milestone")
    assert WEIGHTS == {"prestige": 0.30, "gdp": 0.30, "space": 0.25, "milestone": 0.15}
    assert math.isclose(sum(WEIGHTS.values()), 1.0)
    canon = (ROOT / "endgame" / "score.py").read_text(encoding="utf-8")
    assert "0.30 x prestige + 0.30 x GDP + 0.25 x space population / self-sufficiency + 0.15 x milestones" in canon


def test_weighted_total_of_validated_inputs():
    assert weighted_total(_inp()) == 0.0
    assert math.isclose(weighted_total(_inp(1000, 1000, 1000, 1000)), 1000.0)
    assert 0.0 <= weighted_total(_inp(1000, 1000, 1000, 1000)) <= 1000.0 + 1e-9
    assert math.isclose(weighted_total(_inp(1000, 0, 0, 0)), 300.0)
    assert math.isclose(weighted_total(_inp(0, 1000, 0, 0)), 300.0)
    assert math.isclose(weighted_total(_inp(0, 0, 1000, 0)), 250.0)
    assert math.isclose(weighted_total(_inp(0, 0, 0, 1000)), 150.0)
    assert math.isclose(weighted_total(_inp(500, 250, 800, 100)), 0.3 * 500 + 0.3 * 250 + 0.25 * 800 + 0.15 * 100)


@pytest.mark.parametrize("bad", [
    lambda d: d.pop("milestone"),
    lambda d: d.update(extra=NormalizedInput(1.0, "x")),
    lambda d: d.update(gdp=NormalizedInput(float("nan"), "x")),
    lambda d: d.update(gdp=NormalizedInput(float("inf"), "x")),
    lambda d: d.update(space=NormalizedInput(-0.001, "x")),
    lambda d: d.update(space=NormalizedInput(1000.001, "x")),
    lambda d: d.update(prestige=NormalizedInput(True, "x")),
    lambda d: d.update(prestige=NormalizedInput("500", "x")),
    lambda d: d.update(prestige=NormalizedInput(500.0, "  ")),
    lambda d: d.update(prestige=500.0),
])
def test_weighted_total_refuses_invalid_inputs(bad):
    d = _inp(1, 2, 3, 4)
    bad(d)
    with pytest.raises(ScoreInputError):
        validate_inputs(d)
    with pytest.raises(ScoreInputError):
        weighted_total(d)


# ------------------------------------------------------------------------------------------------ pure collector
@pytest.mark.parametrize("key", ["1836", "1957", "2035", "data/m1_scenario.json"])
def test_collector_and_preview_change_nothing(key, tmp_path):
    core = _core(key, weeks=3)
    st = core.state
    h0, rec0 = core.get_state_hash(), _records(st)
    b0 = save_simulation(core, tmp_path / "a.sgs").read_bytes()
    arrays0 = {f.name: getattr(st, f.name).copy() for f in dataclasses.fields(st) if isinstance(getattr(st, f.name), np.ndarray)}
    raw1, pv = collect_raw_metrics(st), build_preview(st)
    format_preview_lines(pv)
    assert core.get_state_hash() == h0 and _records(st) == rec0
    assert save_simulation(core, tmp_path / "b.sgs").read_bytes() == b0
    for name, arr in arrays0.items():
        assert np.array_equal(getattr(st, name), arr, equal_nan=True), name
    assert collect_raw_metrics(st) == raw1  # same state, same record


@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_gdp_is_the_hud_gdp_of_every_country(key):
    core = _core(key, weeks=3)
    gdp = gdp_by_country(core.state)
    raw = collect_raw_metrics(core.state)
    for c in range(int(core.state.country_id.shape[0])):
        assert build_state_diff(core, player_country_id=c).player.gdp == gdp[c] == raw.countries[c].gdp_weekly_value_added
    assert any(g > 0 for g in gdp)


@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_population_split_by_region_layer_and_owner(key):
    st = _core(key, weeks=2).state
    raw = collect_raw_metrics(st)
    n_c = int(st.country_id.shape[0])
    owner = st.region_owner_country_id[st.pop_region_id]
    earth = st.region_layer[st.pop_region_id] == LAYER_EARTH
    for c in raw.countries:
        mine = owner == c.index
        assert c.earth_pop == int(st.pop_size[mine & earth].sum())
        assert c.non_earth_pop == int(st.pop_size[mine & ~earth].sum())
    space_codes = {st.region_idx_to_code[r] for r in range(st.region_id.shape[0]) if int(st.region_layer[r]) != LAYER_EARTH}
    assert {r.code for r in raw.space_regions} == space_codes
    assert sum(c.non_earth_pop for c in raw.countries) == sum(r.pop for r in raw.space_regions if r.owner is not None)
    assert len(raw.countries) == n_c


def test_self_sufficiency_is_the_independence_models():
    core = _core("2035")  # week 0: nothing evaluated yet, so the model's S is the instantaneous value
    st = core.state
    raw = collect_raw_metrics(st)
    assert raw.space_regions and all(r.self_sufficiency_stored is None for r in raw.space_regions)
    for r in raw.space_regions:
        m = compute_region_independence_metrics(st, r.index, advance_residency=False)
        assert m.self_sufficiency_s == pytest.approx(r.self_sufficiency_instant, abs=1e-9)
        assert 0.0 <= r.self_sufficiency_instant <= 100.0
    core.step_week()
    raw2 = collect_raw_metrics(st)
    for r in raw2.space_regions:
        assert r.self_sufficiency_stored == pytest.approx(float(st.region_self_sufficiency_ema[r.index]))


def test_the_eleven_milestones_and_their_stored_records():
    assert len(MILESTONE_IDS) == len(set(MILESTONE_IDS)) == 11
    assert set(MILESTONE_IDS) == set(MILESTONE_NAME_BY_ID)
    raw = collect_raw_metrics(_core("2035").state)
    assert [m.scenario_set for m in raw.milestones].count("2035") == 6
    assert [m.scenario_set for m in raw.milestones].count("1957") == 5
    leo = next(m for m in raw.milestones if m.milestone_id == "milestone.leo_expansion")
    # The stock 2035 start lists USA as first holder but gives no country record: reported, not repaired.
    assert leo.recorded_order == ("USA",) and leo.achievers == ()
    assert leo.reward_record_status == "order_only_rank_unknown" and leo.verified_shared_award == () and leo.rank is None
    assert raw.record_issues == ("milestone.leo_expansion: USA is in global_milestones but not in country_milestones",)
    assert all(m.rank is None for m in raw.milestones)
    assert all("not stored" in n or "cannot be separated" in n or "keeps only" in n or "not a rank" in n
               for n in NOT_STORED)
    assert not any("first three" in n for n in NOT_STORED)
    # The player view counts only the country's own record (0/11) and says the records disagree.
    pv = build_preview(_core("2035").state)
    usa = next(c for c in pv.countries if c.tag == "USA")
    ms = dict((k.name, k.raw) for k in usa.components)["milestone"]
    assert ms["achieved"] == [] and ms["record_mismatch"] == ["milestone.leo_expansion"]
    assert ms["reward_record"]["milestone.leo_expansion"]["rank"] is None
    line = next(x for x in format_preview_lines(pv) if x.startswith("- 미합중국"))
    assert "마일스톤 0/11" in line and "기록이 서로 맞지 않는 마일스톤 1개" in line


def _arrive_same_week(st, tags, mission_id="mission.first_satellite"):
    """Separate fixture (test copy only): the given countries' missions arrive in the same weekly tick, resolved by the
    game's own ``advance_missions_week`` (reliability 1.0 so the roll always succeeds)."""
    spec = M3_MISSION_SPECS[mission_id]
    for t in tags:
        st.active_missions.append({
            "country_id": st.country_code_to_idx[t], "country_tag": t, "mission_id": mission_id, "mission_name": spec.name,
            "safety_mode": 0, "launch_site_id": -1, "target_region_id": -1, "reliability": 1.0, "remaining_weeks": 1,
            "total_weeks": spec.duration_weeks, "prestige_reward": float(spec.prestige_reward),
            "started_week": int(st.current_week),
        })
    advance_missions_week(st)


def test_four_same_week_achievers_share_one_award_and_get_no_invented_rank():
    st = _core("1957").state
    tags = list(st.country_idx_to_code)
    before = [float(x) for x in st.country_prestige]
    _arrive_same_week(st, tags[:4])
    ms = "milestone.first_satellite"
    # The game's award rule: all four get the first award (150) + the mission reward (40), the list holds four.
    assert [float(st.country_prestige[c]) - before[c] for c in range(6)] == [190.0] * 4 + [0.0, 0.0]
    assert len(st.global_milestones[ms]) == 4
    raw = collect_raw_metrics(st)
    rec = next(m for m in raw.milestones if m.milestone_id == ms)
    assert rec.recorded_order == tuple(st.global_milestones[ms])  # stored order kept as it is
    assert rec.reward_record_status == "shared_award_verified" and rec.rank is None
    assert rec.verified_shared_award == rec.recorded_order[2:]
    assert raw.record_issues == ()
    pv = build_preview(st)
    for c in pv.countries[:4]:
        rr = dict((k.name, k.raw) for k in c.components)["milestone"]["reward_record"][ms]
        assert rr["rank"] is None and rr["stored_position_not_rank"] in (1, 2, 3, 4)
        assert rr["shared_award_verified"] == (c.tag in rec.recorded_order[2:])
    fourth = next(c for c in pv.countries if c.tag == rec.recorded_order[3])
    assert dict((k.name, k.raw) for k in fourth.components)["milestone"]["reward_record"][ms]["shared_award_verified"]
    assert not any("recorded_first_three" in str(k.raw) for c in pv.countries for k in c.components)


def test_three_or_fewer_entries_keep_order_and_leave_the_rank_unknown():
    """Two weeks: two countries together, then two more (list reaches four only across ticks with 2 before)."""
    st = _core("1957").state
    tags = list(st.country_idx_to_code)
    _arrive_same_week(st, tags[:2])
    ms = "milestone.first_satellite"
    rec = next(m for m in collect_raw_metrics(st).milestones if m.milestone_id == ms)
    # Two tied first-place recipients: the record cannot show the tie, so the rank stays unknown, not 1st and 2nd.
    assert rec.reward_record_status == "order_only_rank_unknown" and rec.verified_shared_award == () and rec.rank is None
    st.current_week += 1
    before = [float(x) for x in st.country_prestige]
    _arrive_same_week(st, tags[2:4])
    assert [float(st.country_prestige[c]) - before[c] for c in range(2, 4)] == [37.5 + 40.0] * 2  # game rule: 2 entries before the tick -> rewards[2], the 3rd award
    rec = next(m for m in collect_raw_metrics(st).milestones if m.milestone_id == ms)
    assert rec.reward_record_status == "shared_award_verified" and rec.verified_shared_award == rec.recorded_order[2:]
    # A fifth achiever after the list is full gets the milestone without a reward entry.
    st.current_week += 1
    _arrive_same_week(st, [tags[4]])
    raw = collect_raw_metrics(st)
    rec = next(m for m in raw.milestones if m.milestone_id == ms)
    assert tags[4] in rec.achievers and tags[4] not in rec.recorded_order and len(rec.recorded_order) == 4
    assert [len(c.milestones) for c in raw.countries] == [1, 1, 1, 1, 1, 0]


def test_unknown_record_ids_are_reported_not_repaired():
    st = _core("1957").state
    st.global_milestones["milestone.unknown_test_id"] = [st.country_idx_to_code[0]]
    raw = collect_raw_metrics(st)
    assert raw.record_issues == ("global_milestones has an id outside the 11-milestone catalogue: milestone.unknown_test_id",)
    assert all(len(c.milestones) == 0 for c in raw.countries)


def test_equal_prestige_is_named_as_such_and_never_ranked():
    """Separate fixture (test copy only): four countries start at the same prestige and complete the first satellite in
    one tick through the game's own arrival code, so each gets +190 and all four hold 310."""
    st = _core("1957").state
    tags = list(st.country_idx_to_code)
    for c in range(4):
        st.country_prestige[c] = 120.0
    _arrive_same_week(st, tags[:4])
    assert [float(st.country_prestige[c]) for c in range(4)] == [310.0] * 4
    others = {c: float(st.country_prestige[c]) for c in (4, 5)}
    assert all(v != 310.0 for v in others.values()) and others[4] != others[5]
    pv = build_preview(st)
    assert pv.winner is None and all(c.total is None and c.status == "INCOMPLETE" for c in pv.countries)
    lines = format_preview_lines(pv)
    names = [c.name for c in pv.countries]
    for i in range(4):
        line = next(x for x in lines if x.startswith(f"- {names[i]}:"))
        assert line.startswith(f"- {names[i]}: 위신 310 (동일 위신: {', '.join(n for j, n in enumerate(names[:4]) if j != i)}),")
    for i in (4, 5):
        assert "동일 위신" not in next(x for x in lines if x.startswith(f"- {names[i]}:"))
    assert (f"동일 위신 310: {', '.join(names[:4])}. 위신이 같아도 합성 점수, 공동 순위, 승자는 아직 정하지 않습니다."
            in lines)
    assert not any("1위" in x or "공동 1" in x or "승자:" in x for x in lines)
    assert f"equal_prestige_groups={[tags[:4]]} (sameness only; rank=None)" in format_diagnostic_lines(pv)


def test_different_prestige_gets_no_sameness_label():
    for key in sorted(SCENARIOS):
        pv = build_preview(_core(key).state)
        values = [dict((k.name, k.raw) for k in c.components)["prestige"]["prestige"] for c in pv.countries]
        assert len(set(values)) == len(values)  # the three stock starts: all different
        text = "\n".join(format_preview_lines(pv))
        assert "동일 위신" not in text and "표시는 같아 보이지만" not in text
        assert "equal_prestige_groups=[] (sameness only; rank=None)" in format_diagnostic_lines(pv)
    st = _core("2035").state
    st.country_prestige[1] = float(st.country_prestige[0]) + 0.001  # stored differently: not "equal", and shown apart
    lines = format_preview_lines(build_preview(st))
    first, second = (next(x for x in lines if x.startswith(f"- {st.country_display_names[c]}:")) for c in (0, 1))
    assert "동일 위신" not in first + second
    assert ": 위신 140," in first and ": 위신 140.001," in second  # more decimals only where two values would meet


def test_four_equal_and_one_a_thousandth_apart_are_shown_as_four_and_one():
    st = _core("2035").state
    st.country_prestige[[0, 1, 3, 5]] = 310.0  # separate test fixture: this in-memory copy only
    st.country_prestige[2] = 310.001
    lines = format_preview_lines(build_preview(st))
    names = list(st.country_display_names)
    eu = next(x for x in lines if x.startswith(f"- {names[2]}:"))
    assert ": 위신 310.001," in eu and "동일 위신" not in eu
    assert sum(1 for x in lines if ": 위신 310 (동일 위신:" in x) == 4
    group = [x for x in lines if x.startswith("동일 위신 ")]
    assert group == [f"동일 위신 310: {names[0]}, {names[1]}, {names[3]}, {names[5]}. "
                     "위신이 같아도 합성 점수, 공동 순위, 승자는 아직 정하지 않습니다."]


# ------------------------------------------------------------------------------------------------ preview
@pytest.mark.parametrize("key", ["1836", "1957", "2035", "data/m1_scenario.json"])
def test_preview_is_incomplete_and_never_judges(key):
    pv = build_preview(_core(key, weeks=1).state)
    assert pv.winner is None
    for c in pv.countries:
        assert c.total is None and c.status == "INCOMPLETE"
        assert [k.name for k in c.components] == list(COMPONENTS)
        for k in c.components:
            assert k.normalized is None and k.reason == UNDECIDED[k.name] and k.weight == WEIGHTS[k.name]
    assert pv.sol.status == "NOT_JUDGED"
    text = "\n".join(format_preview_lines(pv))
    assert "점수와 순위는 계산하지 않습니다" in text and "승자를 정하지 않습니다" in text and "판정하지 않습니다" in text
    # Player view: natural language, calendar weeks 1..52, names; no canon reference, codes, tags or internal index.
    b = pv.raw.boundary
    assert f"{b.current_year}년 {b.current_week_of_year}주차" in text
    for internal in ("§", "v4.4", "SF-U11", "DIP", "INCOMPLETE", "NOT_JUDGED", "m5c.", "review.", "milestone.",
                     f"주 {b.current_week}", f"(주 {b.current_week})", "W01", "W52"):
        assert internal not in text, internal
    for c in pv.countries:
        assert c.name in text
        if c.name != c.tag:
            assert f"- {c.tag}" not in text
    diag = "\n".join(format_diagnostic_lines(pv))
    assert "§8.5.7" in diag and f"current_week={b.current_week} (0-based)" in diag and "NOT_JUDGED" in diag


def test_sol_is_read_from_the_existing_definition_and_not_judged():
    s = sol_status()
    assert s.definition_id == "m5c.formable.sol" and s.engine_ref is None
    assert s.requires_tech_key == "review.e6.soc.06" and s.requires_tech_permanent_id is None
    # The M1 test country is coded "SOL"; it is not the Solar federation and changes nothing.
    pv = build_preview(_core("data/m1_scenario.json").state)
    assert [c.tag for c in pv.countries] == ["SOL"] and pv.sol == s and pv.winner is None


# ------------------------------------------------------------------------------------------------ sandbox after 2100
def _when(core) -> list[str]:
    """The two date lines of the player view (read-only)."""
    return format_preview_lines(build_preview(core.state))[1:3]


def _fixture_near_2100(key: str, before: int = 2) -> SimulationCore:
    """Separate test fixture: a loaded stock game played 4 weeks, then its week counter moved to 2 weeks before
    2100 W01. Only this in-memory copy changes; no data, save or game file does."""
    core = _core(key, weeks=4)
    core.state.current_week = W01[key] - before
    return core


@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_play_continues_through_2100_and_save_reopen_is_identical(key, tmp_path):
    core = _fixture_near_2100(key)
    st = core.state
    assert not build_preview(st).raw.boundary.reached_2100
    assert _when(core) == ["지금은 2099년 51주차입니다. 결산 해: 2100년 1주차 ~ 2100년 52주차.",
                           "2100년 1주차까지 2주 남았습니다. 그때도 게임은 계속되며, 자동으로 승자를 정하지 않습니다."]
    for _ in range(2):
        core.step_week()
    assert int(st.current_week) == W01[key]
    pv = build_preview(st)
    assert pv.raw.boundary.reached_2100 and pv.winner is None and all(c.total is None for c in pv.countries)
    assert _when(core) == ["지금은 2100년 1주차로, 결산 해 안에 있습니다. 결산 해: 2100년 1주차 ~ 2100년 52주차.",
                           "게임은 그대로 계속되며, 자동으로 끝나거나 승자를 정하지 않습니다."]
    assert "reached_2100=True" in "\n".join(format_diagnostic_lines(pv))
    p = save_simulation(core, tmp_path / "w01.sgs")
    again = load_simulation(p)
    assert again.get_state_hash() == core.get_state_hash() and _raw(again) == _raw(core)
    for week in range(53):  # 2100 W01 -> 2101 W02: both keep playing, nothing stops at the boundary
        core.step_week()
        again.step_week()
        if week == 50:  # now 2100 W52: still inside the settlement year
            assert _when(core)[0] == "지금은 2100년 52주차로, 결산 해 안에 있습니다. 결산 해: 2100년 1주차 ~ 2100년 52주차."
        if week == 51:  # now 2101 W01: the year has passed, the game is running now
            assert _when(again) == [
                "지금은 2101년 1주차이고 게임은 계속 진행 중입니다. 결산 해: 2100년 1주차 ~ 2100년 52주차. 이 기간은 이미 지났습니다.",
                "아래 값은 2100년 당시의 값이 아니라 지금의 값입니다. 자동으로 끝나거나 승자를 정하지 않습니다."]
    assert _when(core)[0].startswith("지금은 2101년 2주차이고 게임은 계속 진행 중입니다.")
    assert "2100년이 되었습니다" not in "\n".join(format_preview_lines(build_preview(st)))
    assert int(st.current_week) == W01[key] + 53 and cal.year_and_week(st.start_year, W01[key] + 53) == (2101, 2)
    assert again.get_state_hash() == core.get_state_hash() and _raw(again) == _raw(core)
    p2 = save_simulation(again, tmp_path / "2101.sgs")
    assert load_simulation(p2).get_state_hash() == core.get_state_hash()


# ------------------------------------------------------------------------------------------------ isolation
def test_game_package_does_not_import_the_foundation():
    """The game package never imports the foundation by itself. Since ETS-M5C-ENDGAME-2100-A two files import the opt-in
    settlement record, only where a game keeps one (checked in tests/test_endgame_settlement.py). Since
    ETS-ENDGAME-UI-RAW-R1 the app entry imports its opt-in windows, each behind its own switch (checked in
    tests/test_endgame_ui_raw.py)."""
    hits = subprocess.run(["git", "grep", "-l", "-E", r"(from|import) endgame", "--", "game"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    assert hits == ["game/core/engine.py", "game/core/persistence.py"]
    hits = subprocess.run(["git", "grep", "-l", "-E", r"(from|import) endgame", "--", "build"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    assert hits == ["build/m2_app.py"]


def test_reference_tool_loads():
    spec = importlib.util.spec_from_file_location("endgame_2100_reference", ROOT / "tools" / "endgame_2100_reference.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert callable(mod.run)


# ------------------------------------------------------------------------------------------------ real runs (slow)
@pytest.mark.slow
@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_real_run_from_week_zero_through_2100_ai_off(key):
    spec = importlib.util.spec_from_file_location("endgame_2100_reference", ROOT / "tools" / "endgame_2100_reference.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    res = mod.run(SCENARIOS[key], 42, False, extra_weeks=4)
    assert res["w01_week"] == W01[key] and res["read_is_pure"] and res["reopen_equal"]
    assert all(c["hash_equal"] and c["raw_equal"] for c in res["continued_after_reopen"])
    assert all(len(v) == 52 for v in res["gdp_each_week_of_2100"].values())
    assert res["final_week"] == W01[key] + 51 + 1 + 4
