"""ETS-M5B-COMBINED-SETTLEMENT-ENVELOPE-R1: a 2035 settlement / passenger test and the power rules in one game, only by a
third explicit switch, saved only in an envelope of its own. Each test alone, and a normal game, stay as they were."""

from __future__ import annotations

import copy
import os

import msgpack
import pytest
import zstandard as zstd

import game.core.engine  # noqa: F401  (engine before game.space)
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation, validate_loaded_state
from game.economy import power_rules as P
from game.space import settlement as S
from game.space import settlement_power as SP

SCEN = "data/scenario_2035.json"
VARIANTS = (S.START_VARIANT, S.ARCADIA_VARIANT)


@pytest.fixture(autouse=True)
def _no_flags(monkeypatch):
    for n in (S.ENV_FLAG, P.ENV_FLAG, SP.ENV_FLAG):
        monkeypatch.delenv(n, raising=False)


def _core(settle=S.ARCADIA_VARIANT, power=True, combined=True, seed=1000, player="EUR", **kw) -> SimulationCore:
    core = SimulationCore.load_scenario(SCEN, seed=seed, m5b_settlement=settle, m5b_power=power, m5b_combined=combined, **kw)
    core.set_player_country(int(core.state.country_code_to_idx[player]))
    return core


def _unpack(path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _pack(path, env, raw=None):
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(raw if raw is not None else msgpack.packb(env, use_bin_type=True)))
    return path


# ------------------------------------------------------------------------------------------------ switching on
def test_the_switch_alone_turns_nothing_on(monkeypatch):
    ref = _core(None, False, None)
    monkeypatch.setenv(SP.ENV_FLAG, "1")
    off = _core(None, False, None)
    assert off.state.m5b_settlement == {} == off.state.m5b_power and off.get_state_hash() == ref.get_state_hash()
    for settle, power in ((None, False), (S.ARCADIA_VARIANT, False), (None, True), (None, None)):
        with pytest.raises(SP.CombinedError, match="함께 켤 때만"):
            _core(settle, power, True)
    # the flag in the environment with only one test on: that test alone, as before
    assert context_of(_core(S.ARCADIA_VARIANT, None, None)).kind == S.ARCADIA_CONTEXT_KIND
    assert context_of(_core(None, True, None)).kind == P.CONTEXT_KIND


def test_both_tests_without_the_switch_are_still_refused(monkeypatch):
    for v in VARIANTS:
        for combined in (None, False):
            with pytest.raises(P.PowerRulesError, match="다른 시험 설정"):
                _core(v, True, combined)
    monkeypatch.setenv(P.ENV_FLAG, "1")
    assert not P.is_on(_core(S.ARCADIA_VARIANT, None, None).state)  # the power flag alone is ignored, as before
    monkeypatch.setenv(SP.ENV_FLAG, "1")
    assert SP.is_on(_core(S.ARCADIA_VARIANT, None, None).state)
    assert not SP.is_on(_core(S.ARCADIA_VARIANT, None, False).state)  # an explicit no wins over the environment


def test_only_the_two_tests_and_only_2035():
    with pytest.raises(ValueError):
        SimulationCore.load_scenario("data/scenario_1836.json", m5b_settlement=S.START_VARIANT, m5b_power=True, m5b_combined=True)
    with pytest.raises(ValueError):
        SimulationCore.load_scenario("data/scenario_1836.json", m5b_power=True, m5b_combined=True, farm_pilot=True)
    core = _core()
    core.state.m5a_journal = {"version": 1}
    assert P.errors(core.state)  # any third test setting is still a fault


@pytest.mark.parametrize("variant", VARIANTS)
def test_the_start_is_the_settlement_start_plus_the_rules_record(variant):
    both, settle = _core(variant), _core(variant, False, None)
    assert both.state.m5b_settlement == settle.state.m5b_settlement and both.state.m5b_power == _core(None, True, None).state.m5b_power
    both.state.m5b_power = {}
    assert both.get_state_hash() == settle.get_state_hash()


# ------------------------------------------------------------------------------------------------ saves
@pytest.mark.parametrize("variant", VARIANTS)
def test_the_envelope_is_used_only_when_both_are_on(variant, tmp_path):
    fmt = {}
    for name, args in {"off": (None, False, None), "settle": (variant, False, None), "power": (None, True, None),
                       "both": (variant, True, True)}.items():
        core = _core(*args)
        p = save_simulation(core, tmp_path / f"{name}.sav")
        env = _unpack(p)
        fmt[name] = env["__save_format__"]
        again = load_simulation(p, experiment=context_of(core))
        assert again.get_state_hash() == core.get_state_hash()
        if name != "off":
            assert again.player_country_id == core.player_country_id
        assert save_simulation(again, tmp_path / "again.sav").read_bytes() == p.read_bytes()
    single = 5201 if variant == S.START_VARIANT else 5203
    assert fmt == {"off": 6, "settle": single, "power": 5202, "both": 5204}


def test_each_kind_of_game_opens_only_its_own_kind(tmp_path):
    cores = {"arc": _core(S.ARCADIA_VARIANT, False, None), "luna": _core(S.START_VARIANT, False, None, player="USA"),
             "power": _core(None, True, None), "arc+": _core(), "luna+": _core(S.START_VARIANT, player="USA")}
    saves = {k: save_simulation(c, tmp_path / f"{k}.sav") for k, c in cores.items()}
    assert len({context_of(c).kind for c in cores.values()}) == 5
    for name, p in saves.items():
        before = p.read_bytes()
        for other, c in cores.items():
            state = c.get_state_hash()
            if other == name:
                assert load_simulation(p, experiment=context_of(c)).get_state_hash() == state
                continue
            want = "따로 켠 게임의 저장" if other.endswith("+") and not name.endswith("+") else "시험"
            with pytest.raises(SaveLoadError, match=want):
                load_simulation(p, experiment=context_of(c))
            assert c.get_state_hash() == state
        for ctx in (None, NO_CONTEXT):
            with pytest.raises(SaveLoadError):
                load_simulation(p, experiment=ctx)
        assert p.read_bytes() == before
    # a normal save opens from every one of them, and stays a normal game without the tests
    off = _core(None, False, None)
    p = save_simulation(off, tmp_path / "off.sav")
    got = load_simulation(p, experiment=context_of(cores["arc+"]))
    assert got.get_state_hash() == off.get_state_hash() and not S.is_on(got.state) and not P.is_on(got.state)


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    for n in (S.ENV_FLAG, P.ENV_FLAG, SP.ENV_FLAG):
        assert n not in os.environ
    core = _core()
    core.step_week()
    p = save_simulation(core, tmp_path_factory.mktemp("pair") / "both.sav")
    return core, p


DAMAGE = {
    "no_power": lambda e, i: i.pop("m5b_power"),
    "no_settlement": lambda e, i: i.pop("m5b_settlement"),
    "empty_power": lambda e, i: i.update(m5b_power={}),
    "power_version": lambda e, i: i["m5b_power"].update(version=2),
    "power_extra": lambda e, i: i["m5b_power"].update(x=1),
    "settlement_version": lambda e, i: i["m5b_settlement"].update(version=2),
    "settlement_totals": lambda e, i: i["m5b_settlement"]["totals"].update(arrived=9),
    "third_block": lambda e, i: i.update(m45_relief={"version": 1}),
    "resource_block": lambda e, i: i.update(m46_resources={"version": 1}),
    "other_start_outside": lambda e, i: e.update(start_variant=S.START_VARIANT),
    "other_start_inside": lambda e, i: i["m5b_settlement"].update(start_variant=S.START_VARIANT),
    "unknown_start": lambda e, i: e.update(start_variant=["x"]),
    "no_start": lambda e, i: e.pop("start_variant"),
    "version": lambda e, i: e.update(__experiment_version__=2),
    "version_true": lambda e, i: e.update(__experiment_version__=True),
    "base_format": lambda e, i: e.update(base_format=5),
    "inner_format": lambda e, i: i.update(__save_format__=5),
    "scenario": lambda e, i: e.update(scenario_id="scenario_1957"),
    "map": lambda e, i: e.update(geo_map_id="other"),
    "player": lambda e, i: e["player"].update(code="USA"),
    "no_player": lambda e, i: e.pop("player"),
    "mark_as_settlement": lambda e, i: e.update(__save_format__=5203),
    "mark_as_power": lambda e, i: e.update(__save_format__=5202, __experiment__=P.EXPERIMENT_TAG),
    "mark_as_arcadia": lambda e, i: e.update(__save_format__=5203, __experiment__=S.ARCADIA_TAG),
    "mark_as_normal": lambda e, i: e.update(__save_format__=6),
    "tag_gone": lambda e, i: e.pop("__experiment__"),
}


@pytest.mark.parametrize("damage", [*DAMAGE, "plain", "repeated_key", "repeated_inner_key"])
def test_a_damaged_save_is_refused_and_the_running_game_stays(saved, damage, tmp_path):
    core, good = saved
    env, raw = _unpack(good), None
    if damage in DAMAGE:
        DAMAGE[damage](env, env["state"])
    elif damage == "plain":  # both blocks in a normal format-6 save
        env = env["state"]
    elif damage == "repeated_key":  # one more top-level pair: the marker again, as a normal format number
        raw = msgpack.packb(env, use_bin_type=True)
        assert raw[0] == 0x80 | len(env)
        raw = bytes([raw[0] + 1]) + raw[1:] + msgpack.packb("__save_format__") + msgpack.packb(6)
    else:  # the power block's version twice
        block = msgpack.packb(env["state"]["m5b_power"])
        raw = msgpack.packb(env, use_bin_type=True)
        assert raw.count(block) == 1 and block[0] == 0x82
        raw = raw.replace(block, b"\x83" + block[1:] + msgpack.packb("version") + msgpack.packb(1))
    p = _pack(tmp_path / "bad.sav", env, raw)
    before, state = p.read_bytes(), core.get_state_hash()
    # nor in a single-test game or a normal one
    for ctx in (context_of(core), context_of(_core(None, True, None)), context_of(_core(S.ARCADIA_VARIANT, False, None)), None):
        with pytest.raises(SaveLoadError):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == before and core.get_state_hash() == state


def test_a_sound_game_of_the_other_start_or_a_third_test_is_refused_by_the_envelope(saved, tmp_path):
    """Each inner state is sound by itself; only the envelope can tell that it does not belong in this file."""
    core, good = saved
    env = _unpack(good)
    luna = _unpack(save_simulation(_core(S.START_VARIANT), tmp_path / "luna.sav"))
    p = _pack(tmp_path / "swap.sav", dict(env, state=luna["state"]))
    with pytest.raises(SaveLoadError, match="다른 시작 방식의 블록"):
        load_simulation(p, experiment=context_of(core))
    for block in SP.OTHER_BLOCKS:
        p = _pack(tmp_path / "third.sav", dict(env, state=dict(env["state"], **{block: {"version": 1}})))
        with pytest.raises(SaveLoadError, match="두 시험 블록이 아닙니다"):
            load_simulation(p, experiment=context_of(core))


def test_the_single_envelopes_never_carry_both(saved):
    core, good = saved
    inner = _unpack(good)["state"]
    with pytest.raises(SaveLoadError, match="다른 시험 설정과 함께"):
        P.wrap(core, inner)
    one = _core(None, True, None)
    with pytest.raises(SaveLoadError, match="함께 켤 때만"):
        SP.wrap(one, inner)
    assert validate_loaded_state(core.state) == []


def test_a_failed_save_keeps_the_game_and_writes_no_file(saved, tmp_path):
    core = SimulationCore(copy.deepcopy(saved[0].state))
    core.player_country_id = -1
    before = core.get_state_hash()
    with pytest.raises(SaveLoadError, match="조작국"):
        save_simulation(core, tmp_path / "x.sav")
    assert core.get_state_hash() == before and not (tmp_path / "x.sav").exists()


# ------------------------------------------------------------------------------------------------ the two rule sets at work
def _moving(r, week: int) -> int:
    """People between two bases when week ``week`` was saved (the row of the week before)."""
    return next(x["in_transit"] for x in r["rows"] if x["week"] == week - 1)


def test_arcadia_flow_resumed_under_way(tmp_path):
    """Money, cargo and people are checked every week by the tool; saved with returners, a crew in low orbit and a crew
    on the last leg under way, each file opened twice."""
    from tools.m5b_combined_flow import run

    r = run("arcadia", "both", 125, 777, "others", (5, 59, 106), None, tmp_path)
    assert r["errors"] == [] and r["refused"] == [] and len(r["resumed"]) == 6 and r["ok"]
    assert all(_moving(r, w) > 0 for w in (5, 59, 106))
    assert r["totals"]["arrived"] > 0 and r["totals"]["returned"] >= 550 and r["landed_cargo"] > 100
    assert all(b["power_short"] == 0 for b in r["bases"].values())
    for code, b in r["bases"].items():
        assert code == "mars_arcadia" or b["min"] >= b["start"], code


def test_arcadia_flow_resumed_under_way_in_a_real_power_shortage(tmp_path):
    """The base's fuel store is emptied (test lever): the reactor stops while one crew is on its way, lands and another
    group leaves. Saved twice in the blackout with people under way; the next cargo brings the power back."""
    from tools.m5b_combined_flow import run

    r = run("arcadia", "both", 60, 777, "off", (22, 30), (20, 2, 0.3), tmp_path)
    assert r["errors"] == [] and len(r["resumed"]) == 4 and r["ok"]
    short = {x["week"]: x["power"]["mars_arcadia"] for x in r["rows"]}
    assert _moving(r, 22) > 0 and _moving(r, 30) > 0 and short[21] > 0.2 and short[29] > 0.99 and short[59] == 0.0
    assert r["base"]["power_hidden"] == 0  # the power rules show every one of these weeks
    landed = [x["week"] for x in r["rows"] for e in x["events"] if e["type"] == "M5B_SETTLE_ARRIVED"]
    assert any(short[w] > 0.99 for w in landed)
    assert r["base"]["o2"] == 0 and r["bases"]["mars_arcadia"]["min"] >= 1300


def test_shackleton_first_settlement_with_the_power_rules(tmp_path):
    from tools.m5b_combined_flow import run

    r = run("shackleton", "both", 75, 1000, "off", (12, 62), None, tmp_path)
    assert r["errors"] == [] and r["ok"] and len(r["resumed"]) == 4 and r["refused"] == []
    assert r["totals"] == {"arrived": 220, "returned": 20}
    assert r["rows"][11]["in_transit"] == 220 and r["rows"][61]["in_transit"] == 20
    assert r["base"]["o2"] == r["base"]["h2o"] == 0 and r["bases"]["luna_shackleton"]["end"] >= 195


# ------------------------------------------------------------------------------------------------ window
def test_the_window_starts_both_by_the_flags_and_a_refused_load_keeps_the_game(saved, monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    app = QApplication.instance() or QApplication([])
    core, good = saved
    monkeypatch.setenv(P.ENV_FLAG, "1")
    alone = SimWorker(SCEN, 0, start_variant=S.ARCADIA_VARIANT)
    monkeypatch.setenv(SP.ENV_FLAG, "1")
    both = SimWorker(SCEN, 0, start_variant=S.ARCADIA_VARIANT)
    normal = SimWorker(SCEN, 0)
    assert S.is_on(alone._core.state) and not P.is_on(alone._core.state) and SP.is_on(both._core.state)
    assert not S.is_on(normal._core.state) and P.is_on(normal._core.state) and app is not None
    for w in (alone, normal):
        said: list[str] = []
        w.load_failed.connect(said.append)
        running, state, week = w._core, w._core.get_state_hash(), w._timeline
        assert w._try_load(str(good), 0, 1) is None and "함께 켠 게임의 저장" in said[0]
        assert w._core is running and running.get_state_hash() == state and w._timeline == week
    bad = _unpack(good)
    bad["state"]["m5b_settlement"]["totals"]["arrived"] = 9
    said = []
    both.load_failed.connect(said.append)
    running = both._core
    assert both._try_load(str(_pack(tmp_path / "bad.sav", bad)), 0, 1) is None and both._core is running and said
    eur = int(core.state.country_code_to_idx["EUR"])
    assert both._try_load(str(good), 0, 1) == eur == both._player_country_id
    assert both._core.get_state_hash() == core.get_state_hash() and SP.is_on(both._core.state)
    diff = both.request_initial_snapshot()
    assert diff.power_rules and diff.settlement is not None and diff.settlement.tab_title == "아르카디아 여객 (시험)"
