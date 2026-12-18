"""ETS-M44-A peacetime trade treaty (isolated test setting, OFF by default): one life cycle propose -> sign ->
ratify -> scheduled entry -> implementation -> expiry/termination, one shared permission rule for the engine, the
UI and the AI, the one export-duty clause on real routes and real treasuries, save/resume, and the real window."""

from __future__ import annotations

import copy
import dataclasses
import json
import time

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401  (import order: game.core before game.space)
import game.core.engine as engine_mod
from game.ai import evaluate_all_ai_countries
from game.ai.treaty_ai import evaluate_treaty_responses
from game.core.commands import ProposeTreatyCommand, TreatyActionCommand
from game.core.constants import LAW_SLOT_TRADE, TRADE_LAW_ISOLATIONISM
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, ExperimentContext, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F
from game.economy.market import _trade_law_tariffs

S1836, S1957, S2035, SM1 = ("data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json",
                            "data/m1_scenario.json")
SEED = 1000
CL = T.CLAUSE_EXPORT_DUTY_WAIVER


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def _idx(st, code: str) -> int:
    return list(st.country_idx_to_code).index(code)


def _on(seed: int = SEED) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, treaty_pilot=True)
    core.set_player_country(_idx(core.state, "PRU"))
    return core


def _treaty_rejections(core) -> list[str]:
    return [r for c, r in core.last_command_rejections if isinstance(c, (ProposeTreatyCommand, TreatyActionCommand))]


def _week(core, cmds=(), ai: bool = True) -> list[str]:
    """One week: the player's commands, then every other country's AI (the real per-week order of the worker)."""
    st = core.state
    p = core.player_country_id
    core.enqueue_commands(list(cmds))
    if ai:
        n = int(st.country_id.shape[0])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c != p]))
    m0 = st.total_system_money()
    core.step_week()
    # closed money: only the declared sources and sinks change the total (same tolerance as the B2 money test)
    assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned,
                                                    rel=1e-9, abs=1e-3)
    return _treaty_rejections(core)


def _hash_without_block(st) -> str:
    keep = st.m44_treaty
    st.m44_treaty = {}
    try:
        return st.compute_state_hash()
    finally:
        st.m44_treaty = keep


def _block(st) -> str:
    return json.dumps(st.m44_treaty, sort_keys=True)


def _routes(st, a: int, b: int, party: bool = True) -> list[tuple[int, int, int]]:
    """(route, exporter row, importer row) of the active cross-country routes between a and b (or not between)."""
    mo = st.market_owner_country_id
    out = []
    for tr in np.nonzero(st.route_active == 1)[0].tolist():
        e, i = int(mo[st.route_exporter_market[tr]]), int(mo[st.route_importer_market[tr]])
        if e != i and ({e, i} == {a, b}) == party:
            out.append((tr, e, i))
    return out


def _charged(st, tr: int, e: int) -> float:
    """The export duty per unit the trade law charges on this route (the rule without any treaty)."""
    _ok, rate, _ = _trade_law_tariffs(int(st.country_laws[e, LAW_SLOT_TRADE]))
    return float(st.market_current_price[int(st.route_exporter_market[tr]), int(st.route_good_id[tr])]) * rate


def _ratified(seed: int = SEED, delay: int = 1, duration: int = 12) -> SimulationCore:
    """PRU (player) proposes to GBR in week 0, GBR's AI signs in week 1, both ratify in week 2: entry week 2+delay."""
    core = _on(seed)
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    assert _week(core, [ProposeTreatyCommand(pru, gbr, CL, delay, duration)]) == []
    assert _week(core) == []
    assert st.m44_treaty["treaties"][0]["status"] == T.SIGNED
    assert _week(core, [TreatyActionCommand(pru, 1, "ratify")]) == []
    t = st.m44_treaty["treaties"][0]
    assert t["status"] == T.RATIFIED and t["entry_week"] == 2 + delay and t["end_week"] == 2 + delay + duration
    return core


# ----------------------------------------------------------------------------------------------- OFF default
@pytest.mark.parametrize("path", [S1836, S1957, S2035, SM1])
def test_off_by_default_commands_refused_and_nothing_changes(path):
    core = SimulationCore.load_scenario(path, seed=SEED)
    st = core.state
    assert st.m44_treaty == {} and core.create_snapshot().treaty is None and T.view(st) is None
    twin = copy.deepcopy(core)
    core.enqueue_commands([ProposeTreatyCommand(0, 1, CL, 4, 52), TreatyActionCommand(0, 1, "sign"),
                           TreatyActionCommand(0, 1, "terminate")])
    core.step_week()
    twin.step_week()
    assert _treaty_rejections(core) == ["M44A_OFF"] * 3
    assert st.m44_treaty == {} and st.compute_state_hash() == twin.state.compute_state_hash()
    assert not any(str(e.get("type", "")).startswith("TREATY_") for e in core.last_week_events)
    assert not T.export_waiver_matrix(st).any()


def test_off_save_has_no_block_and_plain_save_with_block_is_refused(tmp_path):
    core = SimulationCore.load_scenario(S1836, seed=SEED)
    core.step_week()
    p = save_simulation(core, tmp_path / "off.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert "m44_treaty" not in payload and payload["__save_format__"] == 6
    assert load_simulation(p).state.compute_state_hash() == core.state.compute_state_hash()
    payload["m44_treaty"] = {"version": 1}
    bad = tmp_path / "plain_with_block.sav"
    bad.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    raw = bad.read_bytes()
    ctx = ExperimentContext(True, "scenario_1836", str(core.state.geo_map_id), T.CONTEXT_KIND)
    for c in (None, ctx):
        with pytest.raises(SaveLoadError, match="조약 시험판 블록"):
            load_simulation(bad, experiment=c)
    assert bad.read_bytes() == raw  # refused unchanged


def test_switch_only_for_1836_and_never_with_other_pilots(monkeypatch):
    for path in (S1957, S2035, SM1):
        with pytest.raises(T.TreatyPilotError, match="1836"):
            SimulationCore.load_scenario(path, seed=SEED, treaty_pilot=True)
    with pytest.raises(T.TreatyPilotError, match="정치 실험"):
        SimulationCore.load_scenario(S1836, seed=SEED, pol21=True, treaty_pilot=True)
    with pytest.raises(T.TreatyPilotError, match="농업 시험판"):
        SimulationCore.load_scenario(S1836, seed=SEED, farm_pilot=True, treaty_pilot=True)
    monkeypatch.setenv(T.ENV_FLAG, "1")
    assert SimulationCore.load_scenario(S2035, seed=SEED).state.m44_treaty == {}  # env ignored outside 1836
    st = SimulationCore.load_scenario(S1836, seed=SEED).state
    assert st.m44_treaty == {"version": 1, "scenario_id": "scenario_1836", "next_treaty_id": 1, "treaties": [],
                             "ledger": []}
    monkeypatch.setenv(F.ENV_FLAG, "1")
    st = SimulationCore.load_scenario(S1836, seed=SEED).state
    assert st.m43_farm and st.m44_treaty == {}  # both asked by environment: the older pilot wins, treaty stays OFF


def test_pilot_on_without_any_proposal_changes_nothing_else():
    """Pilot mode alone (all AI running; the AI never proposes) leaves every simulated array as in the OFF run."""
    off = SimulationCore.load_scenario(S1836, seed=SEED)
    on = SimulationCore.load_scenario(S1836, seed=SEED, treaty_pilot=True)
    for _ in range(16):
        for core in (off, on):
            n = int(core.state.country_id.shape[0])
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n)))
            assert not any(isinstance(c, (ProposeTreatyCommand, TreatyActionCommand)) for c in cmds)
            core.enqueue_commands(cmds)
            core.step_week()
    assert _hash_without_block(on.state) == off.state.compute_state_hash()
    assert on.state.compute_state_hash() != off.state.compute_state_hash()  # the block itself is hashed when ON
    assert on.state.m44_treaty["treaties"] == [] and on.state.m44_treaty["ledger"] == []


# ----------------------------------------------------------------------------------------------- life cycle
def test_full_life_cycle_duty_only_while_in_force_and_once_per_week(monkeypatch):
    """Real routes: export duty charged before entry, zero on the parties' routes while in force, other routes
    untouched; the market kernel receives no waiver before entry or after expiry; one implementation row a week."""
    seen: dict[int, np.ndarray] = {}
    real = engine_mod.stage4_clear_markets_and_trade

    def spy(st, *a, export_waiver=None, waived_duty_out=None, **k):
        seen[int(st.current_week)] = None if export_waiver is None else export_waiver.copy()
        return real(st, *a, export_waiver=export_waiver, waived_duty_out=waived_duty_out, **k)

    monkeypatch.setattr(engine_mod, "stage4_clear_markets_and_trade", spy)
    core = _on()
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    status, party_rows, other_rows = {}, {}, {}
    script = {0: [ProposeTreatyCommand(pru, gbr, CL, 1, 12)], 2: [TreatyActionCommand(pru, 1, "ratify")]}
    for _ in range(22):
        w = int(st.current_week)
        assert _week(core, script.get(w, [])) == []
        status[w] = st.m44_treaty["treaties"][0]["status"]
        party_rows[w] = [(tr, float(st.route_export_tariff[tr]), _charged(st, tr, e)) for tr, e, _i in
                         _routes(st, pru, gbr)]
        other_rows[w] = [(tr, float(st.route_export_tariff[tr]), _charged(st, tr, e)) for tr, e, _i in
                         _routes(st, pru, gbr, party=False)]
    assert [status[w] for w in range(4)] == [T.PROPOSED, T.SIGNED, T.RATIFIED, T.IN_FORCE]
    assert {status[w] for w in range(3, 15)} == {T.IN_FORCE} and {status[w] for w in range(15, 22)} == {T.EXPIRED}
    for w in range(22):
        in_force = 3 <= w < 15
        assert seen[w].dtype == np.int8 and bool(seen[w][pru, gbr]) == in_force == bool(seen[w][gbr, pru])
        assert int(seen[w].sum()) == (2 if in_force else 0)  # no other pair, never before entry or after the end
        for tr, duty, rule in party_rows[w]:
            assert rule > 0.0 and duty == (0.0 if in_force else rule), (w, tr)
        for tr, duty, rule in other_rows[w]:
            assert duty == rule, (w, tr)  # every other route keeps the trade-law duty
    assert sum(bool(party_rows[w]) for w in range(3)) == 3  # the parties really traded before entry ...
    assert sum(bool(party_rows[w]) for w in range(3, 15)) >= 10  # ... and while in force
    t = st.m44_treaty["treaties"][0]
    impl = [r for r in st.m44_treaty["ledger"] if r["event"] == "IMPLEMENTED"]
    assert [r["week"] for r in impl] == list(range(3, 15)) and t["weeks_applied"] == 12
    total = 0.0
    for r in impl:  # in booking order (Python's sum() of floats is compensated and would differ in the last bit)
        total += r["amount_ab"]
    assert t["waived_ab"] == total and t["waived_ab"] > 0.0 and t["waived_ba"] == 0.0
    assert t["end_reason"] == "EXPIRY" and t["closed_week"] == 15 and T.errors(st) == []
    events = [r["event"] for r in st.m44_treaty["ledger"] if r["event"] != "IMPLEMENTED"]
    assert events == ["PROPOSED", "SIGNED", "RATIFIED", "RATIFIED", "SCHEDULED", "IN_FORCE", "EXPIRED"]


def test_real_ledger_difference_against_the_same_seed_without_the_treaty():
    """A/B from the same state: the treaty in force (A) against the same treaty withdrawn before entry (B).
    The only difference is the duty the exporter's treasury did not receive and the importer's did not pay,
    equal to the implementation ledger, week by week; every other treasury and every route volume is equal."""
    a = _ratified(delay=1)
    b = copy.deepcopy(a)
    pru, gbr = a.player_country_id, _idx(a.state, "GBR")
    assert _week(b, [TreatyActionCommand(pru, 1, "withdraw")]) == []
    assert _week(a) == []
    assert b.state.m44_treaty["treaties"][0]["status"] == T.WITHDRAWN
    assert a.state.m44_treaty["treaties"][0]["status"] == T.IN_FORCE
    others = [c for c in range(6) if c not in (pru, gbr)]
    for k in range(6):
        if k:
            _week(a)
            _week(b)
        ta, tb = a.state.country_treasury, b.state.country_treasury
        t = a.state.m44_treaty["treaties"][0]
        assert t["waived_ab"] > 0.0 and t["waived_ba"] == 0.0  # PRU exports to GBR, nothing back
        assert ta[pru] - tb[pru] == pytest.approx(-t["waived_ab"], rel=1e-9)  # exporter collected no duty
        assert ta[gbr] - tb[gbr] == pytest.approx(t["waived_ab"], rel=1e-9)  # importer paid no duty
        assert ta[others].tobytes() == tb[others].tobytes()
        assert a.state.route_volume.tobytes() == b.state.route_volume.tobytes()
        assert not any(r["event"] == "IMPLEMENTED" for r in b.state.m44_treaty["ledger"])
        rows = [r for r in a.state.m44_treaty["ledger"] if r["event"] == "IMPLEMENTED"]
        assert rows[-1]["week"] == a.state.current_week - 1 and len(rows) == k + 1


def test_waived_amount_equals_the_dispatched_cargo_times_the_law_rate():
    core = _ratified(delay=1)
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    seller = (np.int64(0x01) << np.int64(56)) | np.int64(pru)
    buyer = (np.int64(0x01) << np.int64(56)) | np.int64(gbr)
    pru_m = int(np.nonzero(st.market_owner_country_id == pru)[0][0])
    _ok, rate, _ = _trade_law_tariffs(int(st.country_laws[pru, LAW_SLOT_TRADE]))
    for _ in range(4):
        first = int(st.escrow_next_cargo_id)
        _week(core)
        new = np.nonzero((st.escrow_cargo_id >= first) & (st.escrow_seller_entity_id == seller)
                         & (st.escrow_buyer_entity_id == buyer))[0]
        want = sum(float(st.escrow_qty[i]) * float(st.market_current_price[pru_m, int(st.escrow_good_id[i])]) * rate
                   for i in new.tolist())
        got = st.m44_treaty["ledger"][-1]
        assert got["event"] == "IMPLEMENTED" and got["week"] == st.current_week - 1
        assert want > 0.0 and got["amount_ab"] == pytest.approx(want, rel=1e-12)


def test_termination_notice_withdraw_and_decline():
    # termination: four weeks' notice, then the real routes are charged the trade-law duty again
    core = _ratified(delay=1)
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    assert _week(core) == [] and _week(core) == []  # weeks 3, 4 in force
    assert _week(core, [TreatyActionCommand(pru, 1, "terminate")]) == []  # notice in week 5
    t = st.m44_treaty["treaties"][0]
    assert t["status"] == T.IN_FORCE and t["end_week"] == 9 and t["end_reason"] == "TERMINATION"
    assert _week(core, [TreatyActionCommand(pru, 1, "terminate"), TreatyActionCommand(gbr, 1, "terminate")]) == \
        ["M44A_NOTICE_GIVEN", "M44A_NOTICE_GIVEN"]
    for _ in range(2):
        _week(core)  # weeks 7, 8 still in force
        assert t["status"] == T.IN_FORCE
    after = []
    for _ in range(6):  # week 9 the end, then 10..14
        _week(core)
        assert t["status"] == T.TERMINATED and t["closed_week"] == 9
        after += [(float(st.route_export_tariff[tr]), _charged(st, tr, e)) for tr, e, _ in _routes(st, pru, gbr)]
    assert after and all(d == r > 0.0 for d, r in after)
    assert t["weeks_applied"] == 6 and [r["week"] for r in st.m44_treaty["ledger"] if r["event"] == "IMPLEMENTED"] \
        == list(range(3, 9))
    assert T.errors(st) == []
    # a new treaty between the same two may be proposed once the old one is closed
    assert T.action_block(st, pru, "propose", partner=gbr) is None

    # withdrawal in the entry week: commands come before the calendar, so it never enters into force
    core = _ratified(delay=2)
    st = core.state
    assert _week(core) == []  # week 3, still scheduled for 4
    assert _week(core, [TreatyActionCommand(_idx(st, "GBR"), 1, "withdraw")]) == []  # by the partner, in week 4
    t = st.m44_treaty["treaties"][0]
    assert t["status"] == T.WITHDRAWN and t["weeks_applied"] == 0 and t["closed_week"] == 4
    assert not any(r["event"] in ("IN_FORCE", "IMPLEMENTED") for r in st.m44_treaty["ledger"])
    assert T.errors(st) == []

    # the addressee may decline; the AI declines when it would collect more duty than it pays
    core = _on()
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    assert _week(core, [ProposeTreatyCommand(gbr, pru, CL, 4, 52)]) == []  # GBR proposes to PRU
    v = core.create_snapshot().treaty
    assert v.law_duty(pru, gbr) > v.law_duty(gbr, pru) == 0.0  # measured: PRU collects, pays nothing back
    assert _week(core, [TreatyActionCommand(pru, 1, "decline")]) == []
    t = st.m44_treaty["treaties"][0]
    assert t["status"] == T.REJECTED and t["closed_by"] == int(st.country_uid[pru]) and T.errors(st) == []


# ----------------------------------------------------------------------------------- one rule, engine/UI/AI
def test_refusals_change_nothing_and_codes_are_the_shared_rule():
    core = _ratified(delay=4)
    st = core.state
    pru, gbr, fra = core.player_country_id, _idx(st, "GBR"), _idx(st, "FRA")
    cases = [
        (ProposeTreatyCommand(pru, 99, CL, 4, 52), "M44A_BAD_COUNTRY"),
        (ProposeTreatyCommand(pru, pru, CL, 4, 52), "M44A_SELF"),
        (ProposeTreatyCommand(pru, fra, "clause.trade.free_trade", 4, 52), "M44A_UNKNOWN_CLAUSE"),
        (ProposeTreatyCommand(pru, fra, CL, 0, 52), "M44A_BAD_TERMS"),
        (ProposeTreatyCommand(pru, fra, CL, 4, 261), "M44A_BAD_TERMS"),
        (ProposeTreatyCommand(gbr, pru, CL, 4, 52), "M44A_DUPLICATE"),
        (TreatyActionCommand(pru, 7, "ratify"), "M44A_UNKNOWN_TREATY"),
        (TreatyActionCommand(fra, 1, "withdraw"), "M44A_NOT_PARTY"),
        (TreatyActionCommand(pru, 1, "sign"), "M44A_WRONG_STAGE"),
        (TreatyActionCommand(pru, 1, "ratify"), "M44A_WRONG_STAGE"),
        (TreatyActionCommand(pru, 1, "terminate"), "M44A_WRONG_STAGE"),
        (TreatyActionCommand(pru, 1, "annex"), "M44A_BAD_COUNTRY"),
    ]
    twin = copy.deepcopy(core)
    before = _block(st)
    core.enqueue_commands([c for c, _ in cases])
    core.step_week()
    twin.step_week()
    got = {id(c): r for c, r in core.last_command_rejections}  # the engine orders commands by its own key
    assert [got[id(c)] for c, _ in cases] == [why for _, why in cases] and len(got) == len(cases)
    assert st.compute_state_hash() == twin.state.compute_state_hash()
    assert json.loads(before)["treaties"] == st.m44_treaty["treaties"]
    # engine refusal == action_block == what the view gives the UI and the AI
    for cmd, why in cases:
        if isinstance(cmd, TreatyActionCommand):
            assert T.action_block(st, cmd.country_id, cmd.action, cmd.treaty_id) == why
    # earlier stages: proposer cannot sign or decline its own offer; ratify twice; isolationism closes trade
    c2 = _on()
    s2 = c2.state
    _week(c2, [ProposeTreatyCommand(pru, fra, CL, 4, 52)], ai=False)
    assert _week(c2, [TreatyActionCommand(pru, 1, "sign"), TreatyActionCommand(pru, 1, "decline")], ai=False) == \
        ["M44A_ALREADY_SIGNED", "M44A_PARTNER_ONLY"]
    _week(c2, [TreatyActionCommand(fra, 1, "sign"), TreatyActionCommand(pru, 1, "ratify")], ai=False)
    assert _week(c2, [TreatyActionCommand(pru, 1, "ratify")], ai=False) == ["M44A_ALREADY_RATIFIED"]
    trial = copy.deepcopy(c2)
    trial.state.country_laws[fra, LAW_SLOT_TRADE] = TRADE_LAW_ISOLATIONISM
    assert T.action_block(trial.state, fra, "ratify", 1) == "M44A_TRADE_CLOSED"
    assert T.action_block(trial.state, pru, "propose", partner=fra) == "M44A_TRADE_CLOSED"
    assert T.action_block(trial.state, pru, "sign", 1) == "M44A_WRONG_STAGE"
    trial.state.market_owner_country_id[trial.state.market_owner_country_id == gbr] = pru
    assert T.action_block(trial.state, pru, "propose", partner=gbr) == "M44A_NO_MARKET"
    v = T.view(s2)
    for (c, tid, action), code in v.actions.items():
        assert code == (T.action_block(s2, c, action, tid) or T.OK)
    for (c, q), code in v.propose.items():
        assert code == (T.action_block(s2, c, "propose", partner=q) or T.OK)


def test_ai_answers_only_with_allowed_actions_and_its_preference():
    core = _on()
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    _week(core, [ProposeTreatyCommand(pru, gbr, CL, 4, 52)])
    snap = core.create_snapshot()
    v = snap.treaty
    # measured last week: GBR's imports from PRU carried export duty, its exports to PRU none: it signs
    assert v.measured_week == 0 and v.law_duty(pru, gbr) > 0.0 and v.law_duty(gbr, pru) == 0.0
    assert [(c.country_id, c.treaty_id, c.action) for c in evaluate_treaty_responses(snap, gbr)] == [(gbr, 1, "sign")]
    assert evaluate_treaty_responses(snap, pru) == []  # the proposer has nothing to answer; the AI never proposes
    flipped = dataclasses.replace(snap, treaty=dataclasses.replace(
        v, measured_duty={(gbr, pru): (5.0, 0.0), (pru, gbr): (1.0, 0.0)}))
    assert [c.action for c in evaluate_treaty_responses(flipped, gbr)] == ["decline"]
    unmeasured = dataclasses.replace(snap, treaty=dataclasses.replace(v, measured_week=-1, measured_duty={}))
    assert evaluate_treaty_responses(unmeasured, gbr) == []  # no measured week: neither sign nor decline
    _week(core)
    snap = core.create_snapshot()
    assert [c.action for c in evaluate_treaty_responses(snap, gbr)] == ["ratify"]
    for c in (0, 1, 2, 5):
        assert evaluate_treaty_responses(snap, c) == []  # not a party
    _week(core)  # GBR ratifies, PRU (player) has not
    snap = core.create_snapshot()
    assert evaluate_treaty_responses(snap, gbr) == [] and snap.treaty.code(gbr, 1, "ratify") == "M44A_ALREADY_RATIFIED"
    assert st.m44_treaty["treaties"][0]["status"] == T.SIGNED  # one ratification alone never schedules entry


# ----------------------------------------------------------------------------------------- save / resume
def _scripted(core, weeks: int, script: dict) -> list[str]:
    hashes = []
    for _ in range(weeks):
        _week(core, script.get(int(core.state.current_week), []))
        hashes.append(core.state.compute_state_hash())
    return hashes


@pytest.mark.parametrize("stop", [1, 2, 3, 4, 9, 13, 16])
def test_save_resume_at_every_stage_matches_an_uninterrupted_run(tmp_path, stop):
    """Stops while PROPOSED (1), SIGNED (2), RATIFIED (3), on the entry week (4), in force (9), after notice (13),
    terminated (16): the resumed run equals the uninterrupted one, never books a week twice or revives the treaty."""
    pru, gbr = 4, 3
    script = {0: [ProposeTreatyCommand(pru, gbr, CL, 2, 12)], 2: [TreatyActionCommand(pru, 1, "ratify")],
              10: [TreatyActionCommand(pru, 1, "terminate")]}
    a = _on()
    assert (a.player_country_id, _idx(a.state, "GBR")) == (pru, gbr)
    full = _scripted(copy.deepcopy(a), 20, script)
    _scripted(a, stop, script)
    p = save_simulation(a, tmp_path / f"stop{stop}.sav")
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
    assert env["__save_format__"] == T.EXPERIMENT_SAVE_FORMAT and env["__experiment__"] == T.EXPERIMENT_TAG
    assert env["player"] == {"uid": int(a.state.country_uid[pru]), "code": "PRU"}
    assert env["state"]["__save_format__"] == 6 and env["state"]["m44_treaty"] == a.state.m44_treaty
    b = load_simulation(p, experiment=context_of(a))
    assert b.player_country_id == pru and b.state.compute_state_hash() == a.state.compute_state_hash()
    rest = _scripted(b, 20 - stop, script)
    assert rest == full[stop:]
    t = b.state.m44_treaty["treaties"][0]
    assert t["status"] == T.TERMINATED and t["entry_week"] == 4 and t["end_week"] == 14 and T.errors(b.state) == []
    assert [r["week"] for r in b.state.m44_treaty["ledger"] if r["event"] == "IMPLEMENTED"] == list(range(4, 14))


def test_treaty_save_refused_outside_its_own_session(tmp_path):
    core = _ratified()
    p = save_simulation(core, tmp_path / "t.sav")
    raw = p.read_bytes()
    pol = SimulationCore.load_scenario(S1836, seed=SEED, pol21=True)
    farm = SimulationCore.load_scenario(S1836, seed=SEED, farm_pilot=True)
    off = SimulationCore.load_scenario(S1836, seed=SEED)
    for ctx in (None, NO_CONTEXT, context_of(off), context_of(pol), context_of(farm)):
        with pytest.raises(SaveLoadError, match="조약 시험판"):
            load_simulation(p, experiment=ctx)
    assert p.read_bytes() == raw
    # and a treaty session never opens a farm or pol21 save
    pol.set_player_country(4)
    farm.set_player_country(4)
    for other in (pol, farm):
        q = save_simulation(other, tmp_path / f"{id(other)}.sav")
        with pytest.raises(SaveLoadError):
            load_simulation(q, experiment=context_of(core))


def _tamper(path, out, fn):
    env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    fn(env["state"]["m44_treaty"])
    out.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    return out


def _t(key, v):
    return lambda d: d["treaties"][0].__setitem__(key, v)


def _fresh_proposal(t: dict, tid: int) -> dict:
    """A sound PROPOSED record between the same two parties (alone it would load; beside an open one it must not)."""
    return dict(t, id=tid, status=T.PROPOSED, signatures={str(t["parties"][0]): 2}, ratifications={}, proposed_week=2,
                entry_week=-1, end_week=-1, end_reason="", weeks_applied=0, last_applied_week=-1, waived_ab=0.0,
                waived_ba=0.0)


TAMPER = {
    "weeks_applied_reset": _t("weeks_applied", 0),  # would apply the in-force weeks again
    "last_applied_rewound": _t("last_applied_week", 3),
    "waived_total_edited": _t("waived_ab", 1.0),
    "status_revived": _t("status", T.RATIFIED),
    "entry_moved": _t("entry_week", 5),
    "end_extended": _t("end_week", 99),
    "party_swapped_uid": _t("parties", [999, 3]),
    "duration_out_of_range": _t("duration", 5),
    "unknown_clause": _t("clauses", ["clause.trade.free_trade"]),
    "double_implementation_row": lambda d: d["ledger"].append(dict(d["ledger"][-1])),
    "ledger_row_dropped": lambda d: d["ledger"].pop(-1),
    "negative_amount": lambda d: d["ledger"][-1].__setitem__("amount_ab", -1.0),
    "nan_amount": lambda d: d["ledger"][-1].__setitem__("amount_ab", float("nan")),
    "future_row": lambda d: d["ledger"][-1].__setitem__("week", 99),
    "next_id_behind": lambda d: d.__setitem__("next_treaty_id", 1),
    "duplicate_open_pair": lambda d: (d["treaties"].append(_fresh_proposal(d["treaties"][0], 2)),
                                      d.__setitem__("next_treaty_id", 3)),
    "extra_key": lambda d: d.__setitem__("market_union", True),
    "wrong_scenario": lambda d: d.__setitem__("scenario_id", "scenario_2035"),
}

WHY = {"duplicate_open_pair": "둘 이상 진행 중", "double_implementation_row": "중복 또는 누락",
       "ledger_row_dropped": "중복 또는 누락", "waived_total_edited": "합계가 원장과", "next_id_behind": "다음 조약 번호",
       "weeks_applied_reset": "상태 IN_FORCE", "status_revived": "상태 RATIFIED", "party_swapped_uid": "UID"}


def _m(fn):
    return lambda d: fn(d[T.MEASURED])


def _wr(m) -> list:
    """The measured row of the pair the treaty waived (the only row with a waived amount)."""
    return next(r for r in m["rows"] if r[3] > 0.0)


TAMPER.update({
    "measured_week_stale": _m(lambda m: m.__setitem__("week", m["week"] - 1)),
    "measured_waived_edited": _m(lambda m: _wr(m).__setitem__(3, _wr(m)[3] + 1.0)),
    "measured_charged_on_waived_pair": _m(lambda m: _wr(m).__setitem__(2, 1.0)),
    "measured_negative": _m(lambda m: m["rows"][0].__setitem__(2, -1.0)),
    "measured_waived_dropped": _m(lambda m: m["rows"].remove(_wr(m))),
    "measured_duplicate_pair": _m(lambda m: m["rows"].append(list(m["rows"][-1]))),
    "measured_unknown_uid": _m(lambda m: m["rows"][0].__setitem__(0, 999)),
    "measured_extra_key": _m(lambda m: m.__setitem__("planned", [])),
})
WHY.update({k: "실측 수출세" for k in TAMPER if k.startswith("measured_")})

@pytest.mark.parametrize("name", sorted(TAMPER))
def test_damaged_treaty_block_is_refused_and_the_file_unchanged(tmp_path, name):
    core = _ratified(delay=1)
    for _ in range(4):
        _week(core)  # in force weeks 3..6
    p = save_simulation(core, tmp_path / "ok.sav")
    assert load_simulation(p, experiment=context_of(core)).state.compute_state_hash() == \
        core.state.compute_state_hash()
    bad = _tamper(p, tmp_path / f"{name}.sav", TAMPER[name])
    raw = bad.read_bytes()
    with pytest.raises(SaveLoadError, match=WHY.get(name, "조약")):
        load_simulation(bad, experiment=context_of(core))
    assert bad.read_bytes() == raw


def test_a_new_country_during_the_treaty_keeps_parties_by_uid(tmp_path):
    """A Prussian region released as a new country while the treaty is in force: the treaty keeps its two parties
    by UID, the waiver matrix grows with the country list, the new country is no party, save/resume stays exact."""
    from game.core.commands import ReleaseRegionCommand

    core = _ratified(delay=1)
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    _week(core)
    regions = [r for r in range(st.region_owner_country_id.shape[0]) if int(st.region_owner_country_id[r]) == pru]
    n0 = int(st.country_id.shape[0])
    for r in reversed(regions):  # the first region the engine accepts to release
        core.enqueue_commands([ReleaseRegionCommand(country_id=pru, region_ids=(r,), release_type="INDEPENDENT")])
        _week(core)
        if int(st.country_id.shape[0]) == n0 + 1:
            break
    assert int(st.country_id.shape[0]) == n0 + 1
    new = n0
    t = st.m44_treaty["treaties"][0]
    assert t["status"] == T.IN_FORCE and t["parties"] == [int(st.country_uid[pru]), int(st.country_uid[gbr])]
    m = T.export_waiver_matrix(st)
    assert m.shape == (n0 + 1, n0 + 1) and int(m.sum()) == 2 and m[pru, gbr] == 1 and not m[new].any()
    v = T.view(st)
    assert int((st.market_owner_country_id == new).sum()) == 1 and v.propose[(new, gbr)] == T.OK  # may join later
    assert (new, 1, "ratify") not in v.actions
    assert T.action_block(st, new, "terminate", 1) == "M44A_NOT_PARTY"
    p = save_simulation(core, tmp_path / "after_release.sav")
    b = load_simulation(p, experiment=context_of(core))
    assert b.state.compute_state_hash() == st.compute_state_hash()
    for _ in range(3):
        _week(core)
        _week(b)
    assert b.state.compute_state_hash() == st.compute_state_hash() and T.errors(st) == []
    assert t["weeks_applied"] == int(st.current_week) - t["entry_week"]


# ----------------------------------------------------------------------------------------------- entry point
def _window(monkeypatch, on: bool):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    if on:
        monkeypatch.setenv(T.ENV_FLAG, "1")
    from game.ui.main_window import MainWindow

    return MainWindow("data/scenario_1836.json", player_country_id=4, start_worker=False)


def _wait(app, cond, secs=60.0):
    t = time.monotonic()
    while not cond():
        app.processEvents()
        if time.monotonic() - t > secs:
            raise AssertionError("timed out waiting for the worker")
        time.sleep(0.02)


def _select_treaty(pp, tid: int) -> None:
    for r in range(pp._treaty_table.rowCount()):
        if pp._treaty_table.item(r, 0).data(256) == tid:
            pp._treaty_table.selectRow(r)
            pp._treaty_table.setCurrentCell(r, 0)
            return
    raise AssertionError(f"treaty {tid} not in the table")


def test_real_window_propose_sign_ratify_in_force_save_resume_terminate(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    w = _window(monkeypatch, on=True)
    app = QApplication.instance()
    try:
        worker, pp = w.worker, w.politics_panel
        pru, gbr = 4, 3
        st = worker._core.state
        assert st.m44_treaty and st.country_idx_to_code[pru] == "PRU" and st.country_idx_to_code[gbr] == "GBR"

        def week():
            diff = worker._execute_one_week(True, 1, pru)
            w._on_state_diff(diff)
            return diff

        diff = week()
        assert diff.politics.treaties is not None and pp._tabs.isTabVisible(pp._treaty_tab_index)
        pp._tabs.setCurrentIndex(pp._treaty_tab_index)  # the player opens the treaty tab of the politics screen
        assert pp._treaty_table.rowCount() == 0
        combo = pp._treaty_partner_combo
        combo.setCurrentIndex(combo.findData(gbr))
        assert "GBR" in combo.currentText() and pp._treaty_propose_btn.isEnabled()
        pp._treaty_delay_spin.setValue(1)
        pp._treaty_duration_spin.setValue(12)
        pp._treaty_propose_btn.click()
        diff = week()  # week 1: proposed
        t = st.m44_treaty["treaties"][0]
        assert t["status"] == T.PROPOSED and t["entry_delay"] == 1 and t["duration"] == 12
        assert any("조약 1 (PRU ↔ GBR): 제안" in a.message for a in diff.alerts)
        combo.setCurrentIndex(combo.findData(gbr))
        assert not pp._treaty_propose_btn.isEnabled() and "이미 진행 중" in pp._treaty_propose_lbl.text()
        _select_treaty(pp, 1)
        assert not pp._treaty_buttons["ratify"].isEnabled() and pp._treaty_buttons["withdraw"].isEnabled()
        assert "제안을 받은 나라만" in pp._treaty_reason_lbl.text()
        diff = week()  # week 2: GBR's AI signs through the same rule
        assert t["status"] == T.SIGNED and any("서명" in a.message for a in diff.alerts)
        _select_treaty(pp, 1)
        assert pp._treaty_buttons["ratify"].isEnabled() and not pp._treaty_buttons["sign"].isEnabled()
        pp._treaty_buttons["ratify"].click()
        diff = week()  # week 3: both ratify, entry scheduled for week 4
        assert t["status"] == T.RATIFIED and t["entry_week"] == 4
        assert any("4주 발효 예약" in a.message for a in diff.alerts)
        diff = week()  # week 4: in force
        assert t["status"] == T.IN_FORCE and any("발효" in a.message for a in diff.alerts)
        for _ in range(2):
            diff = week()
        _select_treaty(pp, 1)
        row = next(r for r in range(pp._treaty_table.rowCount()) if pp._treaty_table.item(r, 0).data(256) == 1)
        assert pp._treaty_table.item(row, 3).text() == "발효 중" and "(3주)" in pp._treaty_table.item(row, 6).text()
        assert "이행" in pp._treaty_ledger_lbl.text()
        # save and load through the worker's own thread loop
        path = tmp_path / "treaty_in_force.sav"
        saved, loaded, msgs = [], [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.status_message.connect(msgs.append)
        worker.start()
        worker.request_save(path)
        _wait(app, lambda: bool(saved))
        h = worker._core.state.compute_state_hash()
        worker.request_load(path)
        _wait(app, lambda: bool(loaded))
        worker.stop()
        st = worker._core.state
        assert st.compute_state_hash() == h and worker.player_country_id == pru and T.errors(st) == []
        t = st.m44_treaty["treaties"][0]
        assert t["weeks_applied"] == 3
        week()
        assert t["weeks_applied"] == 4 and t["last_applied_week"] == 7  # continued, not booked twice
        # a refused command reaches the player as the same Korean reason the tab shows
        worker.enqueue_command(ProposeTreatyCommand(pru, gbr, CL, 4, 52))
        week()
        assert any("조약 명령 거부" in m and T.REASON_KO["M44A_DUPLICATE"] in m for m in msgs)
        _select_treaty(pp, 1)
        assert pp._treaty_buttons["terminate"].isEnabled()
        pp._treaty_buttons["terminate"].click()
        diff = week()  # notice in week 9, end at 13
        assert t["end_week"] == 13 and any("종료 통보, 13주 종료" in a.message for a in diff.alerts)
        _select_treaty(pp, 1)
        assert not pp._treaty_buttons["terminate"].isEnabled() and "이미 종료를 통보" in pp._treaty_reason_lbl.text()
        for _ in range(4):
            diff = week()
        assert t["status"] == T.TERMINATED and any("종료" in a.message for a in diff.alerts)
        assert [r["week"] for r in st.m44_treaty["ledger"] if r["event"] == "IMPLEMENTED"] == list(range(4, 13))
        combo.setCurrentIndex(combo.findData(gbr))
        assert pp._treaty_propose_btn.isEnabled()  # closed: a new treaty with GBR may be proposed again
    finally:
        w.close()


def test_real_window_without_switch_has_no_treaty_tab(monkeypatch):
    w = _window(monkeypatch, on=False)
    try:
        diff = w.worker._execute_one_week(True, 1, 4)
        w._on_state_diff(diff)
        pp = w.politics_panel
        assert diff.politics.treaties is None and w.worker._core.state.m44_treaty == {}
        assert not pp._tabs.isTabVisible(pp._treaty_tab_index)
    finally:
        w.close()


# ------------------------------------------------------------------- FIX: measured duty, never the planned volume
def _planned(st, e: int, i: int) -> float:
    """What the old screen showed: route duty x planned route volume (kept here only to show the difference)."""
    return sum(float(st.route_export_tariff[tr]) * float(st.route_volume[tr]) for tr, _e, _i in _routes(st, e, i)
               if _e == e)


def _departed(st, first: int, e: int, i: int) -> list[int]:
    seller = (np.int64(0x01) << np.int64(56)) | np.int64(e)
    buyer = (np.int64(0x01) << np.int64(56)) | np.int64(i)
    return np.nonzero((st.escrow_cargo_id >= first) & (st.escrow_seller_entity_id == seller)
                      & (st.escrow_buyer_entity_id == buyer))[0].tolist()


def test_measured_duty_zero_unmeasured_and_nonzero_departures():
    core = _on()
    st = core.state
    pru, gbr = core.player_country_id, _idx(st, "GBR")
    # not measured before the first week: no number at all, not a zero
    v = T.view(st)
    assert not v.measured and v.law_duty(pru, gbr) is None and T.MEASURED not in st.m44_treaty
    # a week with departures: the measured duty is the cargo that left x price x trade-law rate
    pru_m = int(np.nonzero(st.market_owner_country_id == pru)[0][0])
    _ok, rate, _ = _trade_law_tariffs(int(st.country_laws[pru, LAW_SLOT_TRADE]))
    first = int(st.escrow_next_cargo_id)
    t0 = (float(st.country_treasury[pru]), float(st.country_treasury[gbr]))
    _week(core)
    sent = _departed(st, first, pru, gbr)
    want = 0.0
    for k in sent:
        want += float(st.escrow_qty[k]) * float(st.market_current_price[pru_m, int(st.escrow_good_id[k])]) * rate
    v = T.view(st)
    assert v.measured_week == 0 and sent and want > 0.0
    assert v.measured_duty[(pru, gbr)][0] == pytest.approx(want, rel=1e-12) and v.measured_duty[(pru, gbr)][1] == 0.0
    assert v.law_duty(gbr, pru) == 0.0  # measured zero: nothing departed GBR -> PRU
    assert t0 != (float(st.country_treasury[pru]), float(st.country_treasury[gbr]))
    # a week where the route is still planned but nothing departs (the importer cannot pay): measured zero
    for _ in range(2):
        _week(core)
    st.country_treasury[gbr] = -1.0e15  # existing affordability rule: no cargo is dispatched to GBR this week
    first = int(st.escrow_next_cargo_id)
    _week(core)
    assert _departed(st, first, pru, gbr) == [] and _planned(st, pru, gbr) > 0.0  # the plan says duty, none left
    v = T.view(st)
    assert v.measured_week == 3 and (pru, gbr) not in v.measured_duty and v.law_duty(pru, gbr) == 0.0
    assert T.errors(st) == []


def test_ai_answers_on_actual_departures_not_on_the_planned_volume():
    """The reviewer's case: a planned route whose cargo never leaves. GBR proposes to PRU (AI, player BRZ) in a week
    where no PRU cargo can depart for GBR: the planned duty PRU would 'collect' is > 0, the actual one is 0, so PRU
    pays (0) >= collects (0) and signs instead of declining on a number that was never settled."""
    core = SimulationCore.load_scenario(S1836, seed=SEED, treaty_pilot=True)
    st = core.state
    brz, pru, gbr = _idx(st, "BRZ"), _idx(st, "PRU"), _idx(st, "GBR")
    core.set_player_country(brz)
    _week(core)
    st.country_treasury[gbr] = -1.0e15
    first = int(st.escrow_next_cargo_id)
    assert _week(core, [ProposeTreatyCommand(gbr, pru, CL, 4, 52)]) == []
    assert _departed(st, first, pru, gbr) == [] and _planned(st, pru, gbr) > 0.0
    snap = core.create_snapshot()
    assert snap.treaty.law_duty(pru, gbr) == 0.0 and snap.treaty.law_duty(gbr, pru) == 0.0
    assert [(c.country_id, c.action) for c in evaluate_treaty_responses(snap, pru)] == [(pru, "sign")]
    _week(core)
    assert st.m44_treaty["treaties"][0]["status"] == T.SIGNED


def test_save_from_before_the_measured_record_loads_and_waits_one_week(tmp_path):
    """A 4401 save written by the first M4-4A build has no measured record: it still loads, the screen says
    'not measured', the AI neither signs nor declines until one week is settled, and nothing is booked twice."""
    core = _on()
    pru, gbr = core.player_country_id, _idx(core.state, "GBR")
    _week(core, [ProposeTreatyCommand(pru, gbr, CL, 1, 12)])
    p = save_simulation(core, tmp_path / "new.sav")
    old = _tamper(p, tmp_path / "old_format.sav", lambda d: d.pop(T.MEASURED))
    raw = old.read_bytes()
    b = load_simulation(old, experiment=context_of(core))
    assert old.read_bytes() == raw and T.MEASURED not in b.state.m44_treaty
    snap = b.create_snapshot()
    assert not snap.treaty.measured and evaluate_treaty_responses(snap, gbr) == []
    _week(b)  # GBR waits; the week is measured
    assert b.state.m44_treaty["treaties"][0]["status"] == T.PROPOSED and b.state.m44_treaty[T.MEASURED]["week"] == 1
    _week(b)  # now it answers on the measured week
    assert b.state.m44_treaty["treaties"][0]["status"] == T.SIGNED and T.errors(b.state) == []


def test_measured_record_survives_resume_without_double_booking(tmp_path):
    a = _ratified(delay=1)
    for _ in range(3):
        _week(a)  # in force weeks 3..5
    p = save_simulation(a, tmp_path / "in_force.sav")
    b = load_simulation(p, experiment=context_of(a))
    assert b.state.m44_treaty[T.MEASURED] == a.state.m44_treaty[T.MEASURED]
    for _ in range(3):
        _week(a)
        _week(b)
    for core in (a, b):
        d = core.state.m44_treaty
        impl = [r for r in d["ledger"] if r["event"] == "IMPLEMENTED"]
        assert [r["week"] for r in impl] == list(range(3, 9))  # once a week, no week twice after the reload
        m = d[T.MEASURED]
        pru_u, gbr_u = (int(u) for u in d["treaties"][0]["parties"])
        row = next(r for r in m["rows"] if r[:2] == [pru_u, gbr_u])
        assert m["week"] == 8 and row[2] == 0.0 and row[3] == impl[-1]["amount_ab"] > 0.0  # one source, same number
    assert b.state.compute_state_hash() == a.state.compute_state_hash()




def test_tamper_base_has_one_waived_pair_and_other_pairs():
    """The measured tamper cases need the base save's record: the PRU -> GBR row under the treaty, and others."""
    core = _ratified(delay=1)
    for _ in range(4):
        _week(core)
    d = core.state.m44_treaty
    rows = d[T.MEASURED]["rows"]
    assert [r[:2] for r in rows if r[3] > 0.0] == [d["treaties"][0]["parties"]] and _wr(d[T.MEASURED])[2] == 0.0
    assert len(rows) > 1 and all(r[3] == 0.0 and r[2] > 0.0 for r in rows if r[3] == 0.0)


# ------------------------------------------------------------------------- FIX: the proposal box at any width
_LAYOUT_CHECK = r'''
import os, sys
os.environ["ETS_M44A_TREATY_PILOT"] = "1"
import game.core  # noqa: F401
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QLabel, QPushButton
app = QApplication.instance() or QApplication([])
from game.ui.main_window import MainWindow
w = MainWindow("data/scenario_1836.json", player_country_id=4, start_worker=False)
w.showMaximized() if sys.argv[1] == "max" else w.show()
w._on_state_diff(w.worker._execute_one_week(True, 1, 4))
w.switch_panel(3)
pp = w.politics_panel
pp._tabs.setCurrentIndex(pp._treaty_tab_index)
pp._treaty_duration_spin.setValue(pp._treaty_duration_spin.maximum())
pp._treaty_delay_spin.setValue(pp._treaty_delay_spin.maximum())
out = []
for scale in (1.0, 1.25, 1.5):  # larger text than the default, as Windows fonts and DPI may give
    f = app.font()
    f.setPointSizeF(app.font().pointSizeF() * scale)
    pp.setFont(f)
    # The app theme fixes text at 12px for every widget, so a font alone does not grow it: set the size the theme
    # way too (12/15/18px), wider than the default text the way Windows fonts and settings can make it.
    pp.setStyleSheet("QWidget { font-size: %dpx; }" % round(12 * scale))
    for _ in range(3):
        app.processEvents()
    area = pp._treaty_scroll
    inner = area.widget()
    view = area.viewport().rect()
    with_cu = inner.minimumSizeHint().width()
    pp._cu_box.hide()
    app.processEvents()
    without_cu = inner.minimumSizeHint().width()
    pp._cu_box.show()
    for _ in range(3):
        app.processEvents()
    out.append((scale, "@customs_box_adds_width", with_cu - without_cu, 0, True))
    for kind in (QAbstractSpinBox, QComboBox, QPushButton, QLabel, QCheckBox):
        for x in inner.findChildren(kind):
            if not x.isVisibleTo(inner):
                continue
            need = x.sizeHint().width() if isinstance(x, (QAbstractSpinBox, QPushButton, QCheckBox)) or (
                isinstance(x, QLabel) and not x.wordWrap()) else x.minimumSizeHint().width()
            g = QRect(x.mapTo(area.viewport(), QPoint(0, 0)), x.size())
            name = x.text() if isinstance(x, (QLabel, QPushButton, QCheckBox)) else f"{type(x).__name__}:{getattr(x, 'value', lambda: '')()}"
            out.append((scale, name[:30], x.width(), need, g.left() >= 0 and g.right() <= view.right()))
    out.append((scale, "@inner_min_width", inner.minimumSizeHint().width(), view.width(), True))
    out.append((scale, "@spin_260_text", pp._treaty_duration_spin.text(), "", True))
print(repr((w.devicePixelRatioF(), w._panel_host.width(), out)))
w.close()
'''


@pytest.mark.parametrize("scale_factor,mode", [("1", "normal"), ("1.25", "normal"), ("1.25", "max")])
def test_proposal_box_fits_the_panel_at_every_text_size(scale_factor, mode):
    """Real window (offscreen Qt), politics screen, treaty tab, longest values (26 and 260 weeks): every spin box,
    list, button and label is at least as wide as its own text needs and lies inside the visible width, at 100% and
    125% display scale (normal and maximized window) and with text 1.0x / 1.25x / 1.5x the default size."""
    pytest.importorskip("PySide6")
    import ast
    import os
    import subprocess
    import sys

    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale_factor)
    r = subprocess.run([sys.executable, "-c", _LAYOUT_CHECK, mode], capture_output=True, text=True, env=env,
                       timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    dpr, host, rows = ast.literal_eval(r.stdout.strip().splitlines()[-1])
    assert dpr == float(scale_factor) and host == 420
    for scale, name, width, need, inside in rows:
        if name == "@inner_min_width":
            assert width <= need, (scale, width, need)  # no horizontal scrolling needed even at 1.5x text
        elif name == "@customs_box_adds_width":
            assert width == need, (scale, width)  # ETS-M44-CUSTOMS-FIX P2: the customs box never widens the tab
        elif name == "@spin_260_text":
            assert width == "260 주"
        else:
            assert width >= need and inside, (scale, name, width, need)
    assert {n for _s, n, *_ in rows} >= {"QSpinBox:26", "QSpinBox:260", "조약 제안", "종료 통보", "기간 (12~260주):"}
