"""ETS-M44 action-wise ideology diplomacy (DIP-07/08, design 8.3.19 / 8.3.29), isolated test setting, OFF by default.

Real 1836 (no IG leader data) and SYNTHETIC test profiles are kept apart: the real scenario is always "unmeasured";
only an explicit synthetic profile declares leaders. The AI and the treaty tab read one preference record."""

from __future__ import annotations

import copy
import dataclasses
import json
import logging

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.ai.treaty_ai import evaluate_treaty_responses
from game.core.commands import ProposeTreatyCommand, TreatyActionCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, ExperimentContext, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.core.state_diff import build_state_diff
from game.diplomacy import ideology_diplomacy as ID
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F
from game.politics import pol21 as P21
from game.politics.ideology_registry import ideology_registry

S1836 = "data/scenario_1836.json"
CL = T.CLAUSE_EXPORT_DUTY_WAIVER
CONS, LIB, MON, NATLIB = ("ideo.traditional_conservatism", "ideo.classical_liberalism", "ideo.monarchism",
                          "ideo.national_liberation")


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, ID.ENV_FLAG, P21.ENV_FLAG, P21.ENV_PROFILE):
        monkeypatch.delenv(k, raising=False)


def _idx(st, code: str) -> int:
    return list(st.country_idx_to_code).index(code)


def _profile(tmp_path, leaders: dict) -> str:
    """SYNTHETIC isolated test profile: declared IG leaders only (never real 1836 data)."""
    p = tmp_path / "synthetic_leaders.json"
    p.write_text(json.dumps({"pol21_profile": 1, "leader": leaders}), encoding="utf-8")
    return str(p)


def _combined(profile: str | None = None, seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, pol21=True, pol21_profile=profile, treaty_pilot=True,
                                        ideology_diplomacy=True)
    core.set_player_country(_idx(core.state, "PRU"))
    return core


def _week(core, cmds=(), ai: bool = True):
    st = core.state
    p = core.player_country_id
    core.enqueue_commands(list(cmds))
    if ai:
        n = int(st.country_id.shape[0])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c != p]))
    m0 = st.total_system_money()
    core.step_week()
    assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned,
                                                    rel=1e-9, abs=1e-3)
    assert T.errors(st) == [] and P21.errors(st) == []
    return [r for c, r in core.last_command_rejections if isinstance(c, (ProposeTreatyCommand, TreatyActionCommand))]


def _old_rule(tv, c: int, q: int) -> str | None:
    pays, collects = tv.law_duty(q, c), tv.law_duty(c, q)
    if pays is None or collects is None:
        return None
    return "sign" if pays >= collects else "decline"


# ------------------------------------------------------------------------------------------------ switching
def test_off_by_default_and_treaty_pilot_alone_has_no_ideology_view():
    off = SimulationCore.load_scenario(S1836, seed=1000)
    assert off.state.pol21 == {} and off.state.m44_treaty == {} and not ID.is_on(off.state)
    assert off.create_snapshot().treaty is None
    tre = SimulationCore.load_scenario(S1836, seed=1000, treaty_pilot=True)
    assert not ID.is_on(tre.state)
    assert tre.create_snapshot().treaty.ideology is None
    assert context_of(tre).kind == T.CONTEXT_KIND


def test_switch_is_the_only_way_to_run_the_treaty_pilot_with_the_political_experiment(monkeypatch, caplog):
    with pytest.raises(T.TreatyPilotError, match="정치 실험과 함께"):
        SimulationCore.load_scenario(S1836, seed=1000, pol21=True, treaty_pilot=True)
    with pytest.raises(ID.IdeologyDiplomacyError, match="함께 켤 때만"):
        SimulationCore.load_scenario(S1836, seed=1000, treaty_pilot=True, ideology_diplomacy=True)
    with pytest.raises(ID.IdeologyDiplomacyError, match="함께 켤 때만"):
        SimulationCore.load_scenario(S1836, seed=1000, pol21=True, ideology_diplomacy=True)
    with pytest.raises(T.TreatyPilotError, match="1836"):
        SimulationCore.load_scenario("data/scenario_1957.json", seed=1000, treaty_pilot=True, ideology_diplomacy=True)
    # the environment flag alone (OFF pilots): a warning, nothing switched on
    monkeypatch.setenv(ID.ENV_FLAG, "1")
    with caplog.at_level(logging.WARNING, logger=ID.__name__):
        core = SimulationCore.load_scenario(S1836, seed=1000)
    assert core.state.pol21 == {} and core.state.m44_treaty == {}
    assert any(ID.ENV_FLAG in r.getMessage() for r in caplog.records)
    # environment flags of the real entry point: all three on -> the combined session
    monkeypatch.setenv(T.ENV_FLAG, "1")
    monkeypatch.setenv(P21.ENV_FLAG, "1")
    core = SimulationCore.load_scenario(S1836, seed=1000)
    assert ID.is_on(core.state) and context_of(core).kind == ID.CONTEXT_KIND


def test_data_file_carries_the_canonical_multipliers_and_refuses_changes():
    cfg = ID.config()
    assert ID.config_errors(cfg) == []
    assert [(a["id"], a["m"], a["connected"]) for a in cfg["actions"]] == [
        ("trade_market", 0.2, True), ("defense_alliance", 1.0, False), ("regime_conflict", 1.5, False),
        ("federation_integration", 1.8, False)]
    bad = copy.deepcopy(cfg)
    bad["actions"][0]["m"] = 0.35
    assert any("정본 0.2" in e for e in ID.config_errors(bad))
    bad = copy.deepcopy(cfg)
    bad["actions"][1]["connected"] = True
    assert any("연결할 수 없습니다" in e for e in ID.config_errors(bad))
    bad = copy.deepcopy(cfg)
    bad["mediation"]["connected"] = True
    assert any("mediation" in e for e in ID.config_errors(bad))
    bad = copy.deepcopy(cfg)
    bad["actions"][0]["security_cooperation"] = True  # H would apply to trade: refused
    assert any("H=0" in e for e in ID.config_errors(bad))


# --------------------------------------------------------------------------------------------- the distance
def test_distance_follows_8_3_29_over_common_axes_and_undefined_is_never_zero():
    reg = ideology_registry()
    raw = {i["id"]: i["vector"] for i in json.loads(open("data/politics/ideologies.json", encoding="utf-8").read())
           ["ideologies"]}

    def by_hand(a: str, b: str):
        common = [(x, y) for x, y in zip(raw[a], raw[b]) if x is not None and y is not None]
        if not common:
            return None, 0
        return sum(abs(x - y) for x, y in common) / (4 * len(common)), len(common)

    checked = 0
    for a in raw:
        for b in raw:
            d, n = ID.distance(reg.index(a), reg.index(b))
            hd, hn = by_hand(a, b)
            assert n == hn
            if hd is None:
                assert d is None
            else:
                assert d == pytest.approx(hd, abs=1e-15) and 0.0 <= d <= 1.0
            checked += 1
    assert checked == 36 * 36
    assert ID.distance(reg.index(CONS), reg.index(CONS))[0] == 0.0
    d, n = ID.distance(reg.index(MON), reg.index(NATLIB))
    assert d is None and n == 0  # no common axis: undefined, not 0


# ------------------------------------------------------------------------------------- real 1836: unmeasured
@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_real_1836_has_no_leader_data_so_every_record_is_unmeasured_and_decides_like_before(seed):
    core = _combined(None, seed)
    st = core.state
    assert (st.pol21["leader"] == -1).all() and st.pol21["initial_source"] == "unknown"
    pru, n = _idx(st, "PRU"), int(st.country_id.shape[0])
    _week(core)
    _week(core, [ProposeTreatyCommand(country_id=pru, partner_country_id=q, clause_id=CL, entry_delay_weeks=1,
                                      duration_weeks=20) for q in range(n) if q != pru])
    tv = core.create_snapshot().treaty
    iv = tv.ideology
    assert all(o.status == ID.UNMEASURED and "지도자" in o.reason_ko for o in iv.countries)
    assert len(iv.proposals) == n * (n - 1)
    for (c, q), rec in iv.proposals.items():
        assert rec.ideology_status == ID.UNMEASURED and rec.cost is None and rec.d is None
        assert rec.decision == _old_rule(tv, c, q)
    proposed = [t for t in tv.treaties if t.status == T.PROPOSED]
    assert len(proposed) == n - 1
    want = {}
    for t in proposed:
        partner = t.party_ids[1]
        rec = iv.treaty(partner, t.treaty_id)
        assert rec.decision == _old_rule(tv, partner, pru) and rec.decision is not None
        assert any("이념 항: 제외" in x for x in rec.lines)
        want[partner] = rec.decision
    # the AI answers exactly the record's decision (= the old measured preference)
    snap = core.create_snapshot()
    for partner, dec in want.items():
        cmds = [c for c in evaluate_treaty_responses(snap, partner) if isinstance(c, TreatyActionCommand)]
        assert [c.action for c in cmds] == [dec]


# --------------------------------------------------------------------------------------- the one evaluation
def _obs(c, k, name="x"):
    return ID.CountryObservation(c, f"C{c}", ID.MEASURED, k, name, "IG", 0.5, 3, "")


def test_same_ideology_is_never_an_automatic_yes_and_different_is_never_an_automatic_no():
    reg, cfg = ideology_registry(), ID.config()
    k_cons, k_lib = reg.index(CONS), reg.index(LIB)
    d_diff = ID.distance(k_cons, k_lib)[0]
    assert d_diff is not None and d_diff > 0
    # same ideology (d = 0) but the waiver costs more than it brings: decline
    same = ID.evaluate(cfg, 0, (1,), 10.0, 30.0, _obs(0, k_cons), _obs(1, k_cons), kind="treaty", oid=1,
                       ideology_connected=True)
    assert same.d == 0.0 and same.cost == 0.0 and same.decision == ID.DECLINE
    # different ideology but a clear measured gain: sign
    diff = ID.evaluate(cfg, 0, (1,), 30.0, 10.0, _obs(0, k_cons), _obs(1, k_lib), kind="treaty", oid=1,
                       ideology_connected=True)
    assert diff.cost == pytest.approx(0.2 * d_diff) and diff.decision == ID.SIGN
    # balanced trade: the small ideological cost is what tips it (support term only, m = .2, H = 0)
    even_same = ID.evaluate(cfg, 0, (1,), 20.0, 20.0, _obs(0, k_cons), _obs(1, k_cons), kind="treaty", oid=1,
                            ideology_connected=True)
    even_diff = ID.evaluate(cfg, 0, (1,), 20.0, 20.0, _obs(0, k_cons), _obs(1, k_lib), kind="treaty", oid=1,
                            ideology_connected=True)
    assert even_same.decision == ID.SIGN and even_diff.decision == ID.DECLINE
    assert even_diff.h == 0.0 and even_diff.m == 0.2
    # the largest possible ideology term (d = 1) is .2: any measured advantage above it still signs
    assert even_diff.cost <= 0.2
    # unmeasured economy: no decision at all, whatever the ideology
    none = ID.evaluate(cfg, 0, (1,), None, 20.0, _obs(0, k_cons), _obs(1, k_cons), kind="treaty", oid=1,
                       ideology_connected=True)
    assert none.decision is None and none.score is None and any("미측정" in x for x in none.lines)


def test_undefined_distance_leaves_the_term_out_exactly_like_unmeasured():
    reg, cfg = ideology_registry(), ID.config()
    rec = ID.evaluate(cfg, 0, (1,), 20.0, 20.0, _obs(0, reg.index(MON)), _obs(1, reg.index(NATLIB)),
                      kind="treaty", oid=1, ideology_connected=True)
    assert rec.d is None and rec.cost is None and rec.ideology_status == ID.UNMEASURED
    assert rec.decision == ID.SIGN and any("공통 축이 없어" in x for x in rec.lines)
    for pays, collects in ((0.0, 0.0), (1.0, 2.0), (2.0, 1.0), (5e-324, 0.0), (0.0, 5e-324), (3.0, 3.0)):
        r = ID.evaluate(cfg, 0, (1,), pays, collects, _obs(0, reg.index(MON)), _obs(1, reg.index(NATLIB)),
                        kind="treaty", oid=1, ideology_connected=True)
        assert r.decision == ("sign" if pays >= collects else "decline")


def test_observation_reads_only_declared_leaders_and_census_power(tmp_path):
    core = _combined(_profile(tmp_path, {"PRU": {"ig_landowners": CONS}, "FRA": {"ig_landowners": LIB}}))
    st = core.state
    _week(core)
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    o = ID.observe(st, pru)
    assert o.status == ID.MEASURED and o.ideology_index == ideology_registry().index(CONS)
    assert o.observed_week == int(st.pol21["last_week"]) and 0.0 < o.ig_power_share <= 1.0
    before = (ID.observe(st, pru), ID.observe(st, fra), core.create_snapshot().treaty.ideology)
    # private political state (ideology distribution, member ideologies, participation, availability) never read
    keep = {k: st.pol21[k].copy() for k in ("share", "ig_ideo", "pi", "available")}
    rng = np.random.default_rng(7)
    for k in ("share", "ig_ideo", "pi"):
        st.pol21[k][...] = rng.random(st.pol21[k].shape)
    st.pol21["available"][...] = True
    after = (ID.observe(st, pru), ID.observe(st, fra), core.create_snapshot().treaty.ideology)
    assert after == before
    for k, v in keep.items():
        st.pol21[k][...] = v
    # tie between different declared ideologies of equally powerful IGs: unmeasured, never an arbitrary pick
    lead, power = st.pol21["leader"], st.pol21["ig_power"]
    g1, g2 = 7, 11
    lead[pru, g2] = ideology_registry().index(LIB)
    power[pru, g2] = power[pru, g1]
    assert ID.observe(st, pru).status == ID.UNMEASURED and "동률" in ID.observe(st, pru).reason_ko
    lead[pru, g2] = lead[pru, g1]  # same declared ideology at the tie: measured
    assert ID.observe(st, pru).status == ID.MEASURED
    power[pru, g2] = power[pru, g1] * 2.0  # the bigger declared IG decides
    lead[pru, g2] = ideology_registry().index(LIB)
    assert ID.observe(st, pru).ideology_index == ideology_registry().index(LIB)
    power[pru, :] = 0.0
    assert ID.observe(st, pru).status == ID.UNMEASURED


def test_view_creates_nothing_and_is_deterministic(tmp_path):
    prof = _profile(tmp_path, {"PRU": {"ig_landowners": CONS}, "FRA": {"ig_landowners": LIB}})
    a, b = _combined(prof), _combined(prof)
    for core in (a, b):
        for _ in range(3):
            _week(core)
    st = a.state
    h, m = st.compute_state_hash(), st.total_system_money()
    treasury, relations = st.country_treasury.copy(), copy.deepcopy(st.m44_treaty)
    for _ in range(3):
        a.create_snapshot()
        build_state_diff(a, player_country_id=a.player_country_id)
    assert st.compute_state_hash() == h and st.total_system_money() == m
    assert np.array_equal(st.country_treasury, treasury) and st.m44_treaty == relations
    assert b.state.compute_state_hash() == h
    assert a.create_snapshot().treaty.ideology == b.create_snapshot().treaty.ideology


# -------------------------------------------------------------------------- synthetic: the AI uses the record
@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_synthetic_leaders_the_ai_answers_with_the_record_and_the_ideology_term_matters(tmp_path, seed):
    # SYNTHETIC: PRU, FRA and GBR leaders declared by the test profile; BRZ/DEI/USA have none (unmeasured)
    prof = _profile(tmp_path, {"PRU": {"ig_landowners": CONS}, "FRA": {"ig_landowners": LIB},
                               "GBR": {"ig_landowners": CONS}})
    core = _combined(prof, seed)
    st = core.state
    pru, n = _idx(st, "PRU"), int(st.country_id.shape[0])
    _week(core)
    _week(core, [ProposeTreatyCommand(country_id=pru, partner_country_id=q, clause_id=CL, entry_delay_weeks=1,
                                      duration_weeks=20) for q in range(n) if q != pru])
    snap = core.create_snapshot()
    tv, iv = snap.treaty, snap.treaty.ideology
    decided = {}
    for t in (x for x in tv.treaties if x.status == T.PROPOSED):
        q = t.party_ids[1]
        rec = iv.treaty(q, t.treaty_id)
        code = st.country_idx_to_code[q]
        if code in ("FRA", "GBR"):
            assert rec.ideology_status == ID.MEASURED and rec.d is not None
        else:
            assert rec.ideology_status == ID.UNMEASURED and rec.decision == _old_rule(tv, q, pru)
        if code == "GBR":
            assert rec.d == 0.0  # same declared ideology as PRU: d = 0, still decided by the measured trade
            assert rec.decision == _old_rule(tv, q, pru)
        cmds = [c for c in evaluate_treaty_responses(snap, q) if isinstance(c, TreatyActionCommand)]
        assert [c.action for c in cmds] == ([rec.decision] if rec.decision else [])
        decided[code] = rec
    fra = decided["FRA"]
    # FRA's record = x_econ - .2 d, inputs from the very measured duties the permission codes come with
    x = fra.x_econ
    pays, collects = tv.law_duty(pru, _idx(st, "FRA")), tv.law_duty(_idx(st, "FRA"), pru)
    assert (fra.pays, fra.collects) == (pays, collects)
    assert fra.d > 0.0 and fra.cost == pytest.approx(0.2 * fra.d) and fra.score == pytest.approx(x - 0.2 * fra.d)
    assert fra.decision == ("sign" if x - 0.2 * fra.d >= 0.0 else "decline")
    # the engine applies the AI's answers by the same codes
    rej = _week(core)
    assert rej == []
    for code, rec in decided.items():
        t = next(x for x in st.m44_treaty["treaties"] if x["codes"][1] == code)
        if rec.decision is None:
            assert t["status"] == T.PROPOSED
        else:
            assert t["status"] == (T.SIGNED if rec.decision == "sign" else T.REJECTED)


def test_ui_diff_and_ai_snapshot_carry_the_identical_records(tmp_path):
    prof = _profile(tmp_path, {"PRU": {"ig_landowners": CONS}, "FRA": {"ig_landowners": LIB}})
    core = _combined(prof)
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    _week(core)
    _week(core, [ProposeTreatyCommand(country_id=pru, partner_country_id=fra, clause_id=CL, entry_delay_weeks=1,
                                      duration_weeks=20)])
    snap = core.create_snapshot()
    diff = build_state_diff(core, player_country_id=pru)
    ui_iv, ai_iv = diff.politics.treaties.ideology, snap.treaty.ideology
    assert ui_iv == ai_iv and ui_iv is not ai_iv
    tid = next(t.treaty_id for t in snap.treaty.treaties if t.status == T.PROPOSED)
    assert ui_iv.treaty(fra, tid).lines == ai_iv.treaty(fra, tid).lines


# ---------------------------------------------------------------------------------------------- save / resume
def _env(path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _rewrite(path, env) -> None:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))


def test_save_resume_in_its_own_envelope_and_every_other_session_refuses(tmp_path):
    prof = _profile(tmp_path, {"PRU": {"ig_landowners": CONS}, "FRA": {"ig_landowners": LIB}})
    core = _combined(prof)
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    _week(core)
    _week(core, [ProposeTreatyCommand(country_id=pru, partner_country_id=fra, clause_id=CL, entry_delay_weeks=1,
                                      duration_weeks=20)])
    path = save_simulation(core, tmp_path / "ideo.sav")
    env = _env(path)
    assert env["__save_format__"] == 2101 and env["__experiment_version__"] == ID.ENVELOPE_VERSION
    assert env[ID.ENVELOPE_KIND_KEY] == ID.CONTEXT_KIND
    assert env["state"]["pol21"] and env["state"]["m44_treaty"] and "m43_farm" not in env["state"]
    ctx = context_of(core)
    assert ctx == ExperimentContext(True, "scenario_1836", str(st.geo_map_id), ID.CONTEXT_KIND)
    c2 = load_simulation(path, experiment=ctx)
    assert c2.state.compute_state_hash() == st.compute_state_hash() and c2.player_country_id == pru
    assert c2.create_snapshot().treaty.ideology == core.create_snapshot().treaty.ideology
    # resumed and uninterrupted runs stay identical
    for _ in range(3):
        _week(core)
        _week(c2)
    assert c2.state.compute_state_hash() == st.compute_state_hash()
    # every other session refuses, unchanged file
    raw = path.read_bytes()
    pol_only = ExperimentContext(True, "scenario_1836", str(st.geo_map_id))
    treaty_only = ExperimentContext(True, "scenario_1836", str(st.geo_map_id), T.CONTEXT_KIND)
    for bad in (None, NO_CONTEXT, pol_only, treaty_only,
                ExperimentContext(True, "scenario_1836", str(st.geo_map_id), F.CONTEXT_KIND)):
        with pytest.raises(SaveLoadError):
            load_simulation(path, experiment=bad)
    assert path.read_bytes() == raw
    # a damaged envelope: wrong version, missing kind, missing treaty block
    for mutate in (lambda e: e.__setitem__("__experiment_version__", 1),
                   lambda e: e.pop(ID.ENVELOPE_KIND_KEY),
                   lambda e: e["state"].pop("m44_treaty"),
                   lambda e: e["state"].__setitem__("m43_farm", {"x": 1})):
        e = _env(path)
        mutate(e)
        p2 = tmp_path / "bad.sav"
        _rewrite(p2, e)
        with pytest.raises(SaveLoadError):
            load_simulation(p2, experiment=ctx)


def test_political_only_envelope_is_written_as_before_and_not_opened_by_the_combined_session(tmp_path):
    pol = SimulationCore.load_scenario(S1836, seed=1000, pol21=True)
    pol.set_player_country(_idx(pol.state, "PRU"))
    pol.step_week()
    path = save_simulation(pol, tmp_path / "pol.sav")
    env = _env(path)
    assert env["__experiment_version__"] == 1 and ID.ENVELOPE_KIND_KEY not in env
    assert set(env) == {"__save_format__", "__experiment__", "__experiment_version__", "base_format",
                        "scenario_id", "geo_map_id", "player", "state"}
    assert "m44_treaty" not in env["state"]
    c2 = load_simulation(path, experiment=context_of(pol))
    assert c2.state.compute_state_hash() == pol.state.compute_state_hash()
    combined = _combined(None)
    with pytest.raises(SaveLoadError):
        load_simulation(path, experiment=context_of(combined))
    # a political-only envelope that smuggles a treaty block is refused in a political-only session
    e = _env(path)
    e["state"]["m44_treaty"] = copy.deepcopy(_env(save_simulation(combined, tmp_path / "c.sav"))["state"]["m44_treaty"])
    _rewrite(tmp_path / "smuggle.sav", e)
    with pytest.raises(SaveLoadError, match="블록 구성"):
        load_simulation(tmp_path / "smuggle.sav", experiment=context_of(pol))


def test_treaty_only_sessions_keep_their_4401_envelope(tmp_path):
    core = SimulationCore.load_scenario(S1836, seed=1000, treaty_pilot=True)
    core.set_player_country(_idx(core.state, "PRU"))
    core.step_week()
    path = save_simulation(core, tmp_path / "t.sav")
    env = _env(path)
    assert env["__save_format__"] == T.EXPERIMENT_SAVE_FORMAT and env["__experiment_version__"] == 1
    assert "pol21" not in env["state"]
    c2 = load_simulation(path, experiment=context_of(core))
    assert c2.state.compute_state_hash() == core.state.compute_state_hash()
    with pytest.raises(SaveLoadError):
        load_simulation(path, experiment=context_of(_combined(None)))


def test_records_are_frozen_dataclasses():
    rec = ID.evaluate(ID.config(), 0, (1,), 1.0, 1.0, None, None, kind="customs_union", oid=1,
                      ideology_connected=False, why_not_connected="x")
    assert rec.ideology_status == ID.NOT_CONNECTED and rec.decision == ID.SIGN
    with pytest.raises(dataclasses.FrozenInstanceError):
        rec.decision = "decline"  # type: ignore[misc]
