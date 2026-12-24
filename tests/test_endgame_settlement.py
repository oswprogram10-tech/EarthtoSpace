"""ETS-M5C-ENDGAME-2100-A: the 2100 settlement (approved score "A"), recorded once, default OFF.

Checked here without a window: the exact score rule, the week it is made in the three stock starts, that it never changes the
game, new / extinct / subject countries, exact ties, all-zero components, unknown values (HOLD, never 0), milestones counted
once, the save envelope with rollback and reopening, and that the switch OFF leaves everything as it was.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import os
import subprocess
import sys
from fractions import Fraction as F
from pathlib import Path

import msgpack
import numpy as np
import pytest
import zstandard

from endgame import settlement as S
from endgame.raw_metrics import MILESTONE_IDS, collect_raw_metrics, gdp_by_country
from endgame.save import VERSION, pair_sha256
from endgame.score import COMPONENTS, NormalizedInput, weighted_total
from endgame.score_a import distinct_labels, exact_total, milestone_points, relative_to_largest, shared_ranks
from endgame.settlement_text import LANGS, NAMES_EN, T, build_view, view_html
from game.core.commands import ReleaseRegionCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import ENDGAME_SAVE_FORMAT, NO_CONTEXT, context_of
from game.core.persistence import SAVE_FORMAT_VERSION, SaveLoadError, load_simulation, save_simulation

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {"1836": "data/scenario_1836.json", "1957": "data/scenario_1957.json", "2035": "data/scenario_2035.json"}
W01 = {"1836": 13728, "1957": 7436, "2035": 3380}


def _near(key: str = "2035", week: int | None = None, on: bool = True, **kw) -> SimulationCore:
    """Separate test fixture: a stock game played 2 weeks, then its in-memory week counter moved (default 2099 W52)."""
    core = SimulationCore.load_scenario(ROOT / SCENARIOS[key], seed=42, endgame_settlement=on, **kw)
    core.step_week()
    core.step_week()
    core.state.current_week = W01[key] - 1 if week is None else week
    if on:
        core.endgame = S.attach(core.state)
    return core


def _to(core, week: int) -> SimulationCore:
    while core.current_week < week:
        core.step_week()
    return core


@pytest.fixture(scope="module")
def settled() -> SimulationCore:
    """2035 at 2101 W01. Tests read it, or change a deep copy of its state."""
    return _to(_near(), W01["2035"] + 52)


def _again(core, change=None, led=None):
    """The settlement of a changed copy of the state at the same moment (the record of the weeks stays, unless given)."""
    import copy

    st = copy.deepcopy(core.state)
    if change is not None:
        change(st)
    return S.observe(dataclasses.replace(led or core.endgame, settlement=None), st).settlement


def _row(s, tag):
    return next(r for r in s.rows if r.tag == tag)


def _reasons(s) -> set:
    return {(code, uid) for code, uid, _d in s.reasons}


# ------------------------------------------------------------------------------------------------ the rule
def test_points_are_in_proportion_to_the_largest_and_all_zero_is_zero():
    assert relative_to_largest([F(50), F(200), F(0)]) == [250, 1000, 0]
    assert relative_to_largest([F(0), F(0)]) == [0, 0] and relative_to_largest([F(-3), F(0)]) == [0, 0]
    assert relative_to_largest([F(-3), F(6)]) == [0, 1000] and relative_to_largest([]) == []
    assert [milestone_points(n) for n in (0, 5, 11)] == [0, F(5000, 11), 1000]
    for bad in (-1, 12):
        with pytest.raises(ValueError):
            milestone_points(bad)


def test_the_exact_total_is_the_canonical_weighted_sum():
    rng = np.random.default_rng(1)  # test data only
    for _ in range(200):
        pts = {k: F(float(v)) for k, v in zip(COMPONENTS, rng.uniform(0, 1000, 4))}
        assert float(exact_total(pts)) == pytest.approx(
            weighted_total({k: NormalizedInput(float(v), "test") for k, v in pts.items()}), abs=1e-9)
    assert exact_total(dict.fromkeys(COMPONENTS, F(1000))) == 1000
    with pytest.raises(ValueError):
        exact_total({"prestige": F(1)})


def test_only_exactly_equal_totals_share_a_rank_and_labels_never_hide_a_difference():
    a, tiny = F(700), F(1, 10**30)
    assert shared_ranks([a, a, a - tiny, F(1)]) == [1, 1, 3, 4]
    assert shared_ranks([F(1, 10) + F(2, 10), F(3, 10)]) == [1, 1]  # 0.1 + 0.2 != 0.3 as floats
    labels = distinct_labels([a, a, a - tiny, F(1)])
    assert labels[0] == labels[1] == "700." + "0" * 30 and labels[2] != labels[0] and labels[3] == "1.0"
    assert distinct_labels([F("12.34"), F("12.36")]) == ["12.3", "12.4"]
    assert distinct_labels([F("12.341"), F("12.342")]) == ["12.341", "12.342"]


# ------------------------------------------------------------------------------------------------ the moment
@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_it_is_made_once_when_week_52_ends_and_play_goes_on(key):
    core = _near(key)
    weekly, w01 = [], W01[key]
    assert core.endgame.weeks == () and core.endgame.settlement is None
    core.step_week()  # 2099 W52: not part of the year
    assert core.current_week == w01 and core.endgame.weeks == ()
    for n in range(1, 53):
        core.step_week()
        weekly.append(gdp_by_country(core.state))
        assert len(core.endgame.weeks) == n and (core.endgame.settlement is not None) == (n == 52)
    s, raw = core.endgame.settlement, collect_raw_metrics(core.state)
    assert core.current_week == s.week == w01 + 52 and s.status == S.CONFIRMED and s.reasons == ()
    for c in raw.countries:
        r = _row(s, c.tag)
        assert r.gdp_weeks == tuple(w[c.index] for w in weekly) and r.prestige == c.prestige and r.uid == c.uid
        assert S.gdp_mean(r.gdp_weeks) == sum(F(w[c.index]) for w in weekly) / 52
        assert {(x.code, x.pop) for x in r.sites} == {(x.code, x.pop) for x in raw.space_regions if x.owner == c.tag}
    assert [r.uid for r in s.rows] == sorted(c.uid for c in raw.countries)
    kept = core.endgame
    _to(core, w01 + 56)
    assert core.endgame is kept  # nothing is added or computed again
    assert s.sol_status == S.HOLD and len(s.sol_missing) == 4


@pytest.mark.parametrize("ai", [False, True], ids=["ai_off", "ai_on"])
@pytest.mark.parametrize("key", sorted(SCENARIOS))
def test_the_game_is_the_same_game_and_an_independent_count_agrees(key, ai):
    """tools/endgame_2100_settlement.py from just before 2100: hashes and inner save bytes equal an OFF twin, reopening,
    rollback, the sandbox, and a second calculation from the HUD's GDP without endgame code."""
    spec = importlib.util.spec_from_file_location("endgame_2100_settlement", ROOT / "tools" / "endgame_2100_settlement.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    res = mod.run(str(ROOT / SCENARIOS[key]), 42, ai, extra_weeks=4, start_week=W01[key] - 3)
    assert res["status"] == S.CONFIRMED and [k for k, ok in res["checks"].items() if not ok] == [] and len(res["checks"]) == 12


# ------------------------------------------------------------------------------------------------ who takes part
def _release(core, code: str, kind: str) -> str:
    st = core.state
    r = st.region_code_to_idx[code]
    core.enqueue_commands([ReleaseRegionCommand(int(st.region_owner_country_id[r]), (r,), kind)])
    core.step_week()
    assert int(st.region_owner_country_id[r]) == int(st.country_id.shape[0]) - 1
    return st.country_idx_to_code[-1]


@pytest.mark.parametrize("kind", ["DOMINION", "INDEPENDENT"])
def test_a_country_founded_during_2100_has_proven_zero_weeks_and_its_own_values(kind, tmp_path):
    core = _to(_near(), W01["2035"] + 20)
    tag = _release(core, "mars_arcadia", kind)
    core = load_simulation(save_simulation(core, tmp_path / "x.sgs"), experiment=context_of(core))
    _to(core, W01["2035"] + 52)
    s = core.endgame.settlement
    r = _row(s, tag)
    assert s.status == S.CONFIRMED and len(s.rows) == 7 and r.gdp_weeks_before_creation == 20
    assert r.gdp_weeks[:20] == (0.0,) * 20 and len(r.gdp_weeks) == 52
    assert (r.subject_type != 0) == (kind == "DOMINION") == (r.subject_of_uid > 0)
    assert [x.code for x in r.sites] == ["mars_arcadia"]
    assert sum(x.code == "mars_arcadia" for c in s.rows for x in c.sites) == 1  # counted for one country only


def test_an_appearance_without_proof_is_not_filled_with_zero(settled):
    led = settled.endgame
    x = led.series[-1]
    late = dataclasses.replace(x, start=5, proven_new=False, gdp=x.gdp[5:])
    s = _again(settled, led=dataclasses.replace(led, series=(*led.series[:-1], late)))
    assert s.status == S.HOLD and _reasons(s) == {("creation_unproven", x.uid)}
    # a uid that had already been issued is no proof of a new country
    core = _to(_near(), W01["2035"] + 3)
    core.endgame = dataclasses.replace(core.endgame, next_country_uid=10**9)
    _release(core, "mars_arcadia", "DOMINION")
    assert core.endgame.series[-1].proven_new is False


def test_a_country_without_a_region_is_left_out_and_cannot_set_the_scale(settled):
    top = settled.endgame.settlement.winners[0]

    def lose_everything(st):
        c = st.country_code_to_idx[top.tag]
        st.region_owner_country_id[st.region_owner_country_id == c] = (c + 1) % 6

    s = _again(settled, lose_everything)
    assert s.status == S.CONFIRMED and [x[1] for x in s.excluded] == [top.tag] and len(s.rows) == 5
    assert max(r.points[0] for r in s.rows) == 1000.0 and min(r.rank for r in s.rows) == 1


def test_people_of_a_place_without_a_country_are_kept_apart(settled):
    def no_owner(st):
        st.region_owner_country_id[st.region_code_to_idx["mars_arcadia"]] = -1

    before, s = settled.endgame.settlement, _again(settled, no_owner)
    assert s.status == S.CONFIRMED and [u[1] for u in s.unattributed] == ["mars_arcadia"] and s.unattributed[0][2] > 0
    assert sum(len(r.sites) for r in s.rows) == sum(len(r.sites) for r in before.rows) - 1


# ------------------------------------------------------------------------------------------------ ties and zeros
def _twins(st, led, tags=("USA", "CHI")):
    """Make two countries exactly equal in everything that is scored (test data)."""
    a, b = (st.country_code_to_idx[t] for t in tags)
    st.country_prestige[b] = st.country_prestige[a]
    st.pop_size[st.region_layer[st.pop_region_id] != 0] = 0
    ua, ub = int(st.country_uid[a]), int(st.country_uid[b])
    gdp = next(x.gdp for x in led.series if x.uid == ua)
    return dataclasses.replace(led, series=tuple(dataclasses.replace(x, gdp=gdp) if x.uid == ub else x for x in led.series))


def test_exactly_equal_countries_share_the_rank_and_a_hair_apart_do_not(settled):
    import copy

    st = copy.deepcopy(settled.state)
    st.country_prestige[:] = [900.0, 1.0, 10.0, 20.0, 30.0, 40.0]
    led = _twins(st, dataclasses.replace(settled.endgame, settlement=None))
    tie = S.observe(led, st)
    s = tie.settlement
    us, cn = _row(s, "USA"), _row(s, "CHI")
    assert us.total_exact == cn.total_exact and us.rank == cn.rank and sorted(r.rank for r in s.rows).count(us.rank) == 2
    st.country_prestige[st.country_code_to_idx["CHI"]] = np.nextafter(900.0, 0.0)  # the smallest possible difference
    apart = S.observe(led, st)
    us, cn = _row(apart.settlement, "USA"), _row(apart.settlement, "CHI")
    assert cn.rank == us.rank + 1 and us.total_exact != cn.total_exact
    for lang in LANGS:
        heads = [r.head for r in build_view(tie, tie.settlement.week, 0, lang).rows]
        assert sum(h.startswith(T[lang]["shared"].format(r=us.rank)) for h in heads) == 2
        heads = [r.head for r in build_view(apart, apart.settlement.week, 0, lang).rows]
        assert not any(h.startswith(T[lang]["shared"].split("{")[0]) for h in heads)
        assert len({h.rsplit(": ", 1)[1] for h in heads}) == 6  # different totals are different texts


def test_a_component_that_is_zero_for_everyone_is_zero_points(settled):
    def nobody(st):
        st.pop_size[st.region_layer[st.pop_region_id] != 0] = 0
        st.country_prestige[:] = 0.0

    s = _again(settled, nobody)
    assert s.status == S.CONFIRMED and all(r.points[0] == r.points[2] == r.points[3] == 0.0 for r in s.rows)
    assert max(r.total for r in s.rows) == 300.0


# ------------------------------------------------------------------------------------------------ unknown is not zero
def test_recording_that_starts_in_2100_or_after_it_is_a_hold_without_scores():
    core = _to(_near(week=W01["2035"] + 10), W01["2035"] + 52)
    s = core.endgame.settlement
    assert s.status == S.HOLD and s.reasons == (("weeks_missing", -1, "42"),) and s.winners == ()
    assert all(r.total is None and r.rank is None and r.points[1] is None and r.points[0] is not None for r in s.rows)
    late = _near(week=W01["2035"] + 300)
    s = late.endgame.settlement
    assert s.status == S.HOLD and s.reasons == (("year_passed", -1, ""),) and s.rows == ()
    kept = late.endgame
    late.step_week()
    assert late.endgame is kept


def test_every_unknown_value_holds_the_whole_settlement(settled):
    st = settled.state
    usa = int(st.country_uid[st.country_code_to_idx["USA"]])
    base = st.region_code_to_idx["mars_arcadia"]
    owner = int(st.country_uid[st.region_owner_country_id[base]])

    def prestige(s):
        s.country_prestige[s.country_code_to_idx["USA"]] = np.nan

    def unmeasured(s):
        s.region_self_sufficiency_ema[base] = -1.0

    def twice(s):
        rows = np.nonzero(s.pop_size > 0)[0][:2]
        s.pop_uid[rows[0]] = s.pop_uid[rows[1]]

    led = settled.endgame
    gap = dataclasses.replace(led, series=tuple(
        dataclasses.replace(x, gdp=(*x.gdp[:9], None, *x.gdp[10:])) if x.uid == usa else x for x in led.series))
    cases = [(prestige, None, ("prestige_unknown", usa), 0), (unmeasured, None, ("self_sufficiency_unknown", owner), 2),
             (twice, None, ("population_duplicate", -1), 2), (None, gap, ("gdp_unknown", usa), 1)]
    for change, record, why, component in cases:
        s = _again(settled, change, record)
        assert s.status == S.HOLD and _reasons(s) == {why} and s.winners == ()
        assert all(r.total is None and r.rank is None and r.points[component] is None for r in s.rows)
        for lang in LANGS:
            v = build_view(dataclasses.replace(led, settlement=s), s.week, usa, lang)
            assert v.phase == "hold" and len(v.reasons) == 1 and T[lang]["points"].split("}")[1].strip() not in v.rows[0].head


def test_an_empty_base_without_a_measurement_is_not_unknown(settled):
    def empty(st):
        r = st.region_code_to_idx["mars_arcadia"]
        st.region_self_sufficiency_ema[r] = -1.0
        st.pop_size[st.pop_region_id == r] = 0

    assert _again(settled, empty).status == S.CONFIRMED


def test_a_gdp_that_is_not_a_number_is_recorded_as_unknown(monkeypatch):
    core = _to(_near(), W01["2035"] + 1)
    monkeypatch.setattr(S, "gdp_by_country", lambda st: [float("nan"), *gdp_by_country(st)[1:]])
    core.step_week()
    assert [x.gdp[1] is None for x in core.endgame.series].count(True) == 1


# ------------------------------------------------------------------------------------------------ milestones
def test_milestones_count_once_from_the_countrys_own_record(settled):
    start = _row(settled.endgame.settlement, "USA")  # official 2035 start: a reward entry without an own achievement
    assert start.milestones == () and start.records_not_counted == ("no_own_record:milestone.leo_expansion",)

    def records(st):
        st.country_milestones = {"CHI": [MILESTONE_IDS[0], MILESTONE_IDS[0], "milestone.alias", MILESTONE_IDS[3]],
                                 "EUR": list(MILESTONE_IDS)}

    s = _again(settled, records)
    cn, eu = _row(s, "CHI"), _row(s, "EUR")
    assert cn.milestones == (MILESTONE_IDS[0], MILESTONE_IDS[3]) and cn.points[3] == float(F(2000, 11))
    assert cn.records_not_counted == (f"repeated:{MILESTONE_IDS[0]}", "unknown_id:milestone.alias")
    assert eu.points[3] == 1000.0 and len(set(eu.milestones)) == 11 and s.status == S.CONFIRMED


# ------------------------------------------------------------------------------------------------ saves
def _open(path: Path) -> dict:
    return msgpack.unpackb(zstandard.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path: Path, env: dict) -> Path:
    path.write_bytes(zstandard.ZstdCompressor().compress(msgpack.packb(env, use_bin_type=True)))
    return path


def test_reopening_keeps_the_settlement_and_a_rollback_settles_once_on_its_own(tmp_path):
    core = _near()
    ctx = context_of(core)
    p0 = save_simulation(core, tmp_path / "2099.sgs")
    _to(core, W01["2035"] + 53)
    p1 = save_simulation(core, tmp_path / "2101.sgs")
    after = load_simulation(p1, experiment=ctx)
    assert after.endgame == core.endgame and after.endgame.digest == core.endgame.digest
    kept = after.endgame
    _to(after, W01["2035"] + 56)
    assert after.endgame is kept
    back = load_simulation(p0, experiment=ctx)
    assert back.endgame.settlement is None and back.endgame.weeks == ()
    assert _to(back, W01["2035"] + 53).endgame == core.endgame
    assert save_simulation(back, tmp_path / "again.sgs").read_bytes() == p1.read_bytes()


def test_the_file_is_refused_without_the_switch_and_when_it_is_damaged(settled, tmp_path):
    p = save_simulation(settled, tmp_path / "on.sgs")
    env, ctx = _open(p), context_of(settled)
    assert env["__save_format__"] == ENDGAME_SAVE_FORMAT > SAVE_FORMAT_VERSION  # older versions: "newer game version"
    assert msgpack.unpackb(env["inner"], raw=False)["__save_format__"] == SAVE_FORMAT_VERSION
    for off in (None, NO_CONTEXT):
        with pytest.raises(SaveLoadError, match="EARTHTOSPACE_ENDGAME_SETTLEMENT"):
            load_simulation(p, experiment=off)

    def signed(record):
        return _signed(env, record=record)  # every fingerprint is right, so the checks behind them are reached

    def edit(*path_and_value):
        record = msgpack.unpackb(msgpack.packb(env["record"]))
        *path, last, value = path_and_value
        at = record
        for k in path:
            at = at[k]
        assert at[last] != value
        at[last] = value
        return signed(record)

    fields = list(S.EndgameLedger.__dataclass_fields__)
    sett, rows = fields.index("settlement"), list(S.Settlement.__dataclass_fields__).index("rows")
    col = list(S.CountryResult.__dataclass_fields__).index
    other = _near("1957")
    bad = [
        {**env, "record_sha256": "0" * 64}, {**env, "inner": env["inner"] + b"\0"}, {**env, "extra": 1},
        {k: v for k, v in env.items() if k != "record"},
        edit(sett, rows, 0, col("rank"), 9), edit(sett, rows, 0, col("total"), 999.0),
        edit(sett, rows, 0, col("prestige"), 5000.0), edit(sett, rows, 0, col("milestones"), ["milestone.alias"]),
        edit(sett, None), edit(fields.index("start_year"), 1957), edit(sett, 1, "HOLD"), signed(S.to_payload(other.endgame)),
        signed([1, 2]), signed(None),
    ]
    for i, e in enumerate(bad):
        f = _write(tmp_path / f"bad{i}.sgs", e)
        data = f.read_bytes()
        try:
            load_simulation(f, experiment=ctx)
        except SaveLoadError:
            assert f.read_bytes() == data, i
        else:
            pytest.fail(f"damaged file {i} was opened")
    assert load_simulation(_write(tmp_path / "same.sgs", env), experiment=ctx).endgame == settled.endgame


def _signed(env, **change):
    """The envelope with changed parts and every fingerprint computed anew, as only somebody editing on purpose would."""
    e = {**env, **change}
    e["inner_sha256"] = hashlib.sha256(e["inner"]).hexdigest()
    e["record_sha256"] = hashlib.sha256(msgpack.packb(e["record"], use_bin_type=True)).hexdigest()
    e["pair_sha256"] = pair_sha256(e["inner_sha256"], e["record_sha256"])
    return e


def _refused(path, ctx, match) -> None:
    data = path.read_bytes()
    with pytest.raises(SaveLoadError, match=match):
        load_simulation(path, experiment=ctx)
    assert path.read_bytes() == data


def test_the_numbers_of_the_format_and_the_version_must_be_that_very_integer(settled, tmp_path):
    env, ctx = _open(save_simulation(settled, tmp_path / "on.sgs")), context_of(settled)
    assert type(env["__experiment_version__"]) is int and env["__experiment_version__"] == VERSION == 2
    for i, v in enumerate((True, False, 1.0, 2.0, "2", None, 0, -2, 3, [2])):
        _refused(_write(tmp_path / f"v{i}.sgs", {**env, "__experiment_version__": v}), ctx, "지원하지 않는 2100 결산 기록 판")
    for i, v in enumerate((float(ENDGAME_SAVE_FORMAT), True, "5302", None, SAVE_FORMAT_VERSION)):
        _refused(_write(tmp_path / f"f{i}.sgs", {**env, "__save_format__": v}), ctx, "봉투 항목")
    # the R1 candidate's file (version 1, no pair proof) is named as such; with a pair added it is still version 1
    r1 = {k: v for k, v in env.items() if k != "pair_sha256"} | {"__experiment_version__": 1}
    _refused(_write(tmp_path / "r1.sgs", r1), ctx, "R1 검수 후보")
    _refused(_write(tmp_path / "r1p.sgs", {**env, "__experiment_version__": 1}), ctx, "R1 검수 후보")
    _refused(_write(tmp_path / "nopair.sgs", {**r1, "__experiment_version__": VERSION}), ctx, "봉투 항목")
    # the same for the numbers inside the record: True is not rank 1, 850 is not 850.0
    at = [list(c.__dataclass_fields__).index for c in (S.EndgameLedger, S.Settlement, S.CountryResult)]
    first = next(i for i, r in enumerate(settled.endgame.settlement.rows) if r.rank == 1)
    for i, (field, change) in enumerate((("rank", bool), ("total", int), ("subject_of_uid", float), ("prestige", int))):
        record = msgpack.unpackb(msgpack.packb(env["record"]))
        row = record[at[0]("settlement")][at[1]("rows")][first]
        row[at[2](field)], old = change(row[at[2](field)]), row[at[2](field)]
        assert row[at[2](field)] == old and type(row[at[2](field)]) is not type(old)
        _refused(_write(tmp_path / f"k{i}.sgs", _signed(env, record=record)), ctx, "종류")


def _played(seed: int, extra: int) -> SimulationCore:
    """A normal game of its own: this seed, every country run by the AI every week."""
    from game.ai import evaluate_all_ai_countries

    core = SimulationCore.load_scenario(ROOT / SCENARIOS["2035"], seed=seed, endgame_settlement=True)

    def week():
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(6))))
        core.step_week()

    for _ in range(12):
        week()
    core.state.current_week = W01["2035"] - 1  # test fixture: this copy only
    core.endgame = S.attach(core.state)
    while core.current_week < W01["2035"] + 52 + extra:
        week()
    return core


# weeks after 2101 W01: in the middle of 2100, one week before the settlement, right after it, in the sandbox
@pytest.fixture(scope="module", params=[-26, -1, 0, 6], ids=["mid_2100", "last_week", "settled", "sandbox"])
def two_games(request):
    return request.param, _played(42, request.param), _played(777, request.param)


def test_two_normal_games_keep_their_own_records(two_games, tmp_path):
    extra, a, b = two_games
    assert a.get_state_hash() != b.get_state_hash() and a.endgame != b.endgame
    files = [save_simulation(c, tmp_path / f"{n}.sgs") for n, c in (("a", a), ("b", b))]
    for core, p in zip((a, b), files):
        again = load_simulation(p, experiment=context_of(core))
        assert again.endgame == core.endgame and again.get_state_hash() == core.get_state_hash()
        assert save_simulation(again, tmp_path / "again.sgs").read_bytes() == p.read_bytes()
        led = again.endgame
        again.step_week()
        assert (again.endgame is led) is (extra >= 0)  # the sandbox adds and changes nothing
        assert load_simulation(save_simulation(again, tmp_path / "on.sgs"), experiment=context_of(core)).endgame == again.endgame


def test_a_record_of_another_game_is_not_opened(two_games, tmp_path):
    extra, a, b = two_games
    ctx = context_of(a)
    ea, eb = _open(save_simulation(a, tmp_path / "a.sgs")), _open(save_simulation(b, tmp_path / "b.sgs"))
    record = {k: eb[k] for k in ("record", "record_sha256")}
    inner = {k: eb[k] for k in ("inner", "inner_sha256")}
    for i, mixed in enumerate(({**ea, **record}, {**ea, **inner}, {**ea, "pair_sha256": eb["pair_sha256"]},
                               {**ea, "pair_sha256": True})):
        _refused(_write(tmp_path / f"m{i}.sgs", mixed), ctx, "한 쌍")
    if extra <= 0:  # even with all fingerprints computed anew, as long as the state still holds the evidence
        _refused(_write(tmp_path / "f.sgs", _signed(ea, record=eb["record"])), ctx, "GDP가 게임과 다름")


def test_a_foreign_record_in_memory_is_not_written(two_games, tmp_path):
    import copy

    _extra, a, b = two_games
    p = save_simulation(a, tmp_path / "a.sgs")
    data = p.read_bytes()
    mixed = SimulationCore(copy.deepcopy(a.state))
    mixed.endgame = a.endgame  # a copy of the same game with its own record is the same pair
    assert save_simulation(mixed, tmp_path / "copy.sgs").read_bytes() == data
    mixed.endgame = b.endgame
    for _ in range(2):  # at once, and after a tick: recording on does not make the foreign record its own
        with pytest.raises(SaveLoadError, match="저장하지 않았습니다"):
            save_simulation(mixed, p)
        assert p.read_bytes() == data and [f.name for f in tmp_path.iterdir() if "tmp" in f.name] == []
        mixed.step_week()
    a_led = dataclasses.replace(a.endgame, attached_week=a.endgame.attached_week - 1)  # its own record, edited
    mixed = SimulationCore(copy.deepcopy(a.state))
    mixed.endgame = a_led
    with pytest.raises(SaveLoadError, match="저장하지 않았습니다"):
        save_simulation(mixed, p)


def test_records_of_other_moments_of_the_same_game_do_not_fit(tmp_path):
    core = _near()
    ctx, envs = context_of(core), {}
    for week in (-1, 0, 1, 30, 51, 52, 53, 60):
        envs[week] = _open(save_simulation(_to(core, W01["2035"] + week), tmp_path / f"{week}.sgs"))
    records = [msgpack.packb(e["record"]) for e in envs.values()]
    assert records[0] == records[1] and records[5] == records[6] == records[7]  # empty before week 1, final after week 52
    n = 0
    for game, e in envs.items():
        for other, o in envs.items():
            if msgpack.packb(o["record"]) == msgpack.packb(e["record"]):
                continue  # the very same record: nothing is mixed up
            n += 1
            _refused(_write(tmp_path / "x.sgs", _signed(e, record=o["record"])), ctx, "기록한 주|결산 시점|결산이 없음")
    assert n == 48


def test_the_settled_numbers_stay_while_the_sandbox_moves_on(tmp_path):
    core = _to(_near(), W01["2035"] + 52)
    ctx, led, record = context_of(core), core.endgame, _open(save_simulation(core, tmp_path / "0.sgs"))["record"]
    prestige = core.state.country_prestige.copy()
    core.state.country_prestige[0] += 500.0  # what a sandbox does in time, at once
    core.state.pop_size[core.state.region_layer[core.state.pop_region_id] != 0] = 1
    for n in (1, 20):
        for _ in range(n):
            core.step_week()
        p = save_simulation(core, tmp_path / f"{n}.sgs")
        assert core.endgame is led and _open(p)["record"] == record
        core = load_simulation(p, experiment=ctx)
        assert core.endgame == led and core.endgame.settlement.rows[0].prestige == prestige[0] != core.state.country_prestige[0]
        led = core.endgame


def test_the_pair_mark_is_no_part_of_the_game(tmp_path):
    on, off = _to(_near(), W01["2035"] + 3), _to(_near(on=False), W01["2035"] + 3)
    names = {f.name for f in dataclasses.fields(on.state)}
    assert S.is_pair(on.endgame, on.state) and S._PAIR not in names and not hasattr(off.state, S._PAIR)
    assert on.get_state_hash() == off.get_state_hash()
    inner = _open(save_simulation(on, tmp_path / "on.sgs"))["inner"]
    assert inner == zstandard.ZstdDecompressor().decompress(save_simulation(off, tmp_path / "off.sgs").read_bytes())
    assert S._PAIR.encode() not in inner


def test_a_save_without_a_record_starts_one_in_a_session_that_keeps_it(tmp_path):
    off = _near(on=False)
    ctx = context_of(_near())
    p = save_simulation(off, tmp_path / "off.sgs")
    core = load_simulation(p, experiment=ctx)
    assert core.endgame.weeks == () and core.endgame.attached_week == W01["2035"] - 1
    assert load_simulation(p).endgame is None
    _to(off, W01["2035"] + 5)
    core = load_simulation(save_simulation(off, tmp_path / "mid.sgs"), experiment=ctx)
    assert _to(core, W01["2035"] + 52).endgame.settlement.reasons == (("weeks_missing", -1, "47"),)


def test_another_tests_envelope_stays_itself_inside(tmp_path):
    core = _near(m5b_power=True)
    core.set_player_country(3)
    twin = _near(m5b_power=True, on=False)
    twin.set_player_country(3)
    p, q = save_simulation(core, tmp_path / "on.sgs"), save_simulation(twin, tmp_path / "off.sgs")
    assert _open(p)["inner"] == zstandard.ZstdDecompressor().decompress(q.read_bytes())
    again = load_simulation(p, experiment=context_of(core))
    assert again.player_country_id == 3 and again.state.m5b_power and again.endgame == core.endgame
    with pytest.raises(SaveLoadError):  # the inner file keeps its own rule: only a power rules session opens it
        load_simulation(p, experiment=context_of(_near()))


# ------------------------------------------------------------------------------------------------ OFF
def test_the_engine_imports_it_only_where_the_record_is_kept():
    hits = subprocess.run(["git", "grep", "-l", "-E", r"(from|import) endgame", "--", "game"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    assert hits == ["game/core/engine.py", "game/core/persistence.py"]
    for f in hits:
        tree = ast.parse((ROOT / f).read_text(encoding="utf-8"))
        every = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("endgame")]
        guarded = [n for i in ast.walk(tree) if isinstance(i, ast.If) and "endgame" in ast.unparse(i.test)
                   for n in ast.walk(i) if n in every]
        assert every and all(n in guarded for n in every), f


def test_off_plays_saves_and_loads_without_the_package(tmp_path):
    code = ("import sys\nfrom game.core.engine import SimulationCore\nfrom game.core.persistence import *\n"
            "c = SimulationCore.load_scenario('data/scenario_2035.json', seed=42)\nc.state.current_week = 3380 + 50\n"
            "[c.step_week() for _ in range(4)]\np = save_simulation(c, sys.argv[1])\nd = load_simulation(p)\n"
            "print(c.endgame, d.endgame, c.create_snapshot().endgame, [m for m in sys.modules if m.startswith('endgame')])")
    env = {k: v for k, v in os.environ.items() if k != "EARTHTOSPACE_ENDGAME_SETTLEMENT"}
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "x.sgs")], cwd=ROOT, env=env, capture_output=True,
                         text=True, timeout=300)
    assert out.stdout.strip().splitlines()[-1:] == ["None None None []"], out.stderr[-2000:]


def test_the_switch_is_read_when_a_game_starts(monkeypatch):
    for value, on in (("1", True), (" TRUE ", True), ("0", False), ("", False)):
        monkeypatch.setenv("EARTHTOSPACE_ENDGAME_SETTLEMENT", value)
        core = SimulationCore.load_scenario(ROOT / SCENARIOS["2035"])
        assert (core.endgame is not None) is on and (core.create_snapshot().endgame is core.endgame)


# ------------------------------------------------------------------------------------------------ texts
def test_both_languages_say_the_same_things(settled):
    assert set(T["ko"]) - set(T["en"]) == {"preview"} and set(T["en"]) <= set(T["ko"])
    assert set(T["ko"]["reasons"]) == set(T["en"]["reasons"]) == set(S.REASONS)
    import json
    import re

    for k, v in T["en"].items():  # the same blanks in both languages
        if isinstance(v, str):
            assert set(re.findall(r"{\w*}", v)) == set(re.findall(r"{\w*}", T["ko"][k])), k
    for key, path in SCENARIOS.items():
        for c in json.loads((ROOT / path).read_text(encoding="utf-8"))["countries"]:
            assert (int(key), c["code"]) in NAMES_EN, (key, c["code"])
    led = settled.endgame
    ko, en = (build_view(led, led.settlement.week, 0, lang) for lang in LANGS)
    assert (len(ko.rows), len(ko.sites), ko.phase) == (len(en.rows), len(en.sites), en.phase)
    assert not re.search("[가-힣]", view_html(en)) and "SOL" not in view_html(ko)


def test_the_window_names_no_base_of_another_country(settled):
    led = settled.endgame
    for r in led.settlement.rows:
        text = view_html(build_view(led, led.settlement.week, r.uid, "ko"))
        for other in led.settlement.rows:
            for x in other.sites:
                assert (x.name in text) == (other.uid == r.uid), (r.tag, x.name)
