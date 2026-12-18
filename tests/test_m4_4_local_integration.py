"""ETS-M44 local integration candidate (not an adoption): the civil transition series (6c761b2 -> ebf4da7 -> 5ae1b14),
ideology diplomacy (66e4eb9) and the peace agreement civil implementation (115063a), combined on their common base
88ec978 as patches (branch m44/local-integration).

What is checked here: every switch stays OFF by default; each pilot alone keeps its own session kind and save
envelope; the combined session (political experiment + civil block + treaty pilot + ideology switch) is its own kind
(envelope version 4) and every session opens only saves of its own kind, refusing the rest without touching the file
or the running game; peace agreements get no ideology record (only the trade clause is connected); AI and UI read the
same records; resume equals an uninterrupted run with money closed every week.

Every political profile here is SYNTHETIC (fixed shares and declared leaders, ideology spread off where a movement is
needed). The real 1836 ideology data is unmeasured; nothing here fills it in or claims a real 1836 pass.
"""

from __future__ import annotations

import json

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.ai.treaty_ai import evaluate_treaty_responses
from game.core import experiment_save as XS
from game.core.commands import ProposePeaceAgreementCommand, ProposeTreatyCommand, TreatyActionCommand
from game.core.engine import SimulationCore
from game.core.experiment_save import NO_CONTEXT, ExperimentContext, context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.diplomacy import ideology_diplomacy as ID
from game.diplomacy import peace_civil as PC
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F
from game.politics import civil_transition as CT
from game.politics import pol21 as P21

S1836 = "data/scenario_1836.json"
CL = T.CLAUSE_EXPORT_DUTY_WAIVER
LIB, NAT, CONS = "ideo.classical_liberalism", "ideo.nationalism", "ideo.traditional_conservatism"
FLAGS = (T.ENV_FLAG, F.ENV_FLAG, ID.ENV_FLAG, P21.ENV_FLAG, P21.ENV_PROFILE, CT.ENV_FLAG, CT.ENV_EXPIRY_AUDIT)


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)


def _idx(st, code: str) -> int:
    return list(st.country_idx_to_code).index(code)


def _env(path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _profile(tmp_path) -> str:
    """SYNTHETIC: FRA liberal/nationalist shares (civil movements) and declared IG leaders for PRU and FRA
    (ideology diplomacy). Not historical data."""
    from game.core.constants import PROF_NAME_BY_ID

    prof = {"pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data",
            "available": {"FRA": [LIB, NAT]},
            "initial_share": [{"country": "FRA", "profession": pn, "shares": {LIB: 0.45, NAT: 0.40}}
                              for pn in PROF_NAME_BY_ID],
            "leader": {"PRU": {"ig_landowners": CONS}, "FRA": {"ig_landowners": LIB}}}
    p = tmp_path / "synthetic_combined.json"
    p.write_text(json.dumps(prof), encoding="utf-8")
    return str(p)


def _load(kind: str, profile: str | None = None, seed: int = 1000) -> SimulationCore:
    kw = {"pol21": dict(pol21=True),
          "civil": dict(pol21=True, civil=True),
          "ideo": dict(pol21=True, treaty_pilot=True, ideology_diplomacy=True),
          "combined": dict(pol21=True, civil=True, treaty_pilot=True, ideology_diplomacy=True),
          "treaty": dict(treaty_pilot=True),
          "off": {}}[kind]
    if profile is not None and kw.get("pol21"):
        kw["pol21_profile"] = profile
    core = SimulationCore.load_scenario(S1836, seed=seed, **kw)
    core.set_player_country(_idx(core.state, "PRU"))
    return core


def _week(core, cmds=(), ai: bool = True) -> list:
    st = core.state
    p = core.player_country_id
    core.enqueue_commands(list(cmds))
    if ai:
        n = int(st.country_id.shape[0])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c != p]))
    m0 = st.total_system_money()
    core.step_week()
    # closed money: treaties, peace payments and the civil path only move existing money
    assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned,
                                                    rel=1e-9, abs=1e-3)
    assert T.errors(st) == [] and P21.errors(st) == [] and CT.errors(st) == []
    return [r for _c, r in core.last_command_rejections]


def _peace_cmd(st, delay: int = 1, duration: int = 20) -> ProposePeaceAgreementCommand:
    """SYNTHETIC terms: FRA pays PRU three installments; PRU funds civil reconstruction in one FRA region it
    administers under the agreement."""
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    own = np.asarray(st.region_owner_country_id)
    pr = np.asarray(st.pop_region_id)
    fr = next(int(r) for r in np.nonzero(own == fra)[0] if np.any((pr == r) & (np.asarray(st.pop_size) > 0)))
    return ProposePeaceAgreementCommand(
        country_id=pru, partner_country_id=fra, entry_delay_weeks=delay, duration_weeks=duration,
        reparation_payer_id=fra, reparation_amount=500.0, reparation_count=3, reparation_first_offset=0,
        reparation_interval_weeks=2, grant_funder_id=pru, grant_region_ids=(fr,), grant_weekly=20.0, grant_weeks=4,
        admin_country_id=pru, admin_region_ids=(fr,))


# ------------------------------------------------------------------------------------------------ switches
def test_everything_is_off_by_default_and_a_normal_save_stays_format_6(tmp_path):
    off = _load("off")
    st = off.state
    assert st.pol21 == {} and st.m44_treaty == {} and not CT.is_on(st) and not ID.is_on(st)
    snap = off.create_snapshot()
    assert snap.treaty is None and snap.civil is None
    assert context_of(off) == NO_CONTEXT
    env = _env(save_simulation(off, tmp_path / "off.sav"))
    assert env["__save_format__"] == 6 and "__experiment__" not in env and "pol21" not in env


def test_switch_matrix_and_session_kinds(monkeypatch):
    with pytest.raises(CT.CivilError):
        SimulationCore.load_scenario(S1836, seed=1000, civil=True)
    with pytest.raises(T.TreatyPilotError):
        SimulationCore.load_scenario(S1836, seed=1000, pol21=True, treaty_pilot=True)
    with pytest.raises(T.TreatyPilotError):
        SimulationCore.load_scenario(S1836, seed=1000, pol21=True, civil=True, treaty_pilot=True)
    with pytest.raises(ID.IdeologyDiplomacyError):
        SimulationCore.load_scenario(S1836, seed=1000, pol21=True, civil=True, ideology_diplomacy=True)
    kinds = {k: context_of(_load(k)).kind for k in ("pol21", "civil", "ideo", "combined", "treaty")}
    assert kinds == {"pol21": XS.KIND_POL21, "civil": XS.KIND_CIVIL, "ideo": XS.KIND_TREATY,
                     "combined": XS.KIND_CIVIL_TREATY, "treaty": T.CONTEXT_KIND}
    c = _load("combined").state
    assert CT.is_on(c) and ID.is_on(c) and bool(c.m44_treaty) and "bills" in c.pol21
    # the isolated-run environment switches give the same combined session
    for k in (P21.ENV_FLAG, CT.ENV_FLAG, T.ENV_FLAG, ID.ENV_FLAG):
        monkeypatch.setenv(k, "1")
    env_core = SimulationCore.load_scenario(S1836, seed=1000)
    assert context_of(env_core).kind == XS.KIND_CIVIL_TREATY
    assert env_core.state.compute_state_hash() == _load("combined").state.compute_state_hash()


def test_envelope_table_matches_the_modules():
    assert XS.KIND_TREATY == ID.CONTEXT_KIND and XS.EXPERIMENT_VERSION_TREATY == ID.ENVELOPE_VERSION
    assert XS.ENVELOPES[XS.KIND_POL21] == (XS.EXPERIMENT_VERSION, None, False, False) == (1, None, False, False)
    assert XS.ENVELOPES[XS.KIND_CIVIL] == (XS.EXPERIMENT_VERSION_CIVIL, None, True, False) == (2, None, True, False)
    assert XS.ENVELOPES[XS.KIND_TREATY] == (3, XS.KIND_TREATY, False, True)
    assert XS.ENVELOPES[XS.KIND_CIVIL_TREATY] == (4, XS.KIND_CIVIL_TREATY, True, True)
    assert sorted(v[0] for v in XS.ENVELOPES.values()) == [1, 2, 3, 4]
    assert T.CONTEXT_KIND not in XS.ENVELOPES and F.CONTEXT_KIND not in XS.ENVELOPES


# ------------------------------------------------------------------------------------------- save envelopes
@pytest.fixture(scope="module")
def saves(tmp_path_factory):
    """One save per session kind after two weeks: (path, saving core, its context)."""
    d = tmp_path_factory.mktemp("li_saves")
    mp = pytest.MonkeyPatch()
    for k in FLAGS:
        mp.delenv(k, raising=False)
    try:
        out = {}
        for kind in ("pol21", "civil", "ideo", "combined", "treaty"):
            core = _load(kind)
            core.step_week()
            core.step_week()
            out[kind] = (save_simulation(core, d / f"{kind}.sav"), core, context_of(core))
        yield out
    finally:
        mp.undo()


def test_each_kind_writes_its_own_envelope(saves):
    want = {"pol21": (1, None), "civil": (2, None), "ideo": (3, XS.KIND_TREATY), "combined": (4, XS.KIND_CIVIL_TREATY)}
    for kind, (ver, key) in want.items():
        env = _env(saves[kind][0])
        assert env["__save_format__"] == XS.EXPERIMENT_SAVE_FORMAT and env["__experiment_version__"] == ver
        assert env.get(ID.ENVELOPE_KIND_KEY) == key and (ID.ENVELOPE_KIND_KEY in env) == (key is not None)
        assert ("civil" in env["state"]["pol21"]) == (kind in ("civil", "combined"))
        assert ("m44_treaty" in env["state"]) == (kind in ("ideo", "combined"))
        assert "m43_farm" not in env["state"]
    tenv = _env(saves["treaty"][0])
    assert tenv["__save_format__"] == T.EXPERIMENT_SAVE_FORMAT and "pol21" not in tenv["state"]


@pytest.mark.parametrize("file_kind", ["pol21", "civil", "ideo", "combined", "treaty"])
def test_every_session_opens_only_its_own_kind(saves, file_kind):
    path, saver, _ctx = saves[file_kind]
    raw = path.read_bytes()
    for session_kind, (_p, running, ctx) in saves.items():
        before = running.state.compute_state_hash()
        if session_kind == file_kind:
            c2 = load_simulation(path, experiment=ctx)
            assert c2.state.compute_state_hash() == saver.state.compute_state_hash()
            assert c2.player_country_id == saver.player_country_id
        else:
            with pytest.raises(SaveLoadError):
                load_simulation(path, experiment=ctx)
        assert running.state.compute_state_hash() == before
    for bad in (None, NO_CONTEXT, ExperimentContext(True, "scenario_1836", "x", F.CONTEXT_KIND)):
        with pytest.raises(SaveLoadError):
            load_simulation(path, experiment=bad)
    assert path.read_bytes() == raw


def test_civil_messages_for_the_version_1_2_mismatch_are_kept(saves):
    with pytest.raises(SaveLoadError) as e:
        load_simulation(saves["civil"][0], experiment=saves["pol21"][2])
    assert str(e.value) == XS.MSG_CIVIL_MISMATCH
    with pytest.raises(SaveLoadError) as e:
        load_simulation(saves["pol21"][0], experiment=saves["civil"][2])
    assert str(e.value) == XS.MSG_PLAIN_IN_CIVIL
    with pytest.raises(SaveLoadError, match="정치 실험 \\+ 정치운동·헌정 \\+ 조약 시험"):
        load_simulation(saves["combined"][0], experiment=saves["ideo"][2])


@pytest.mark.parametrize("mutate", ["version3", "version2", "no_key", "ideo_key", "no_civil", "no_treaty", "farm",
                                    "bool_version"])
def test_damaged_combined_envelope_is_refused(saves, tmp_path, mutate):
    env = _env(saves["combined"][0])
    if mutate == "version3":
        env["__experiment_version__"] = 3
    elif mutate == "version2":
        env["__experiment_version__"] = 2
    elif mutate == "no_key":
        env.pop(ID.ENVELOPE_KIND_KEY)
    elif mutate == "ideo_key":
        env[ID.ENVELOPE_KIND_KEY] = XS.KIND_TREATY
    elif mutate == "no_civil":
        env["state"]["pol21"].pop("civil")
    elif mutate == "no_treaty":
        env["state"].pop("m44_treaty")
    elif mutate == "farm":
        env["state"]["m43_farm"] = {"x": 1}
    elif mutate == "bool_version":
        env["__experiment_version__"] = True
    p = tmp_path / "bad.sav"
    p.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))
    raw = p.read_bytes()
    with pytest.raises(SaveLoadError):
        load_simulation(p, experiment=saves["combined"][2])
    assert p.read_bytes() == raw


# ------------------------------------------------------------------------------------ combined behaviour
def test_peace_agreements_get_no_ideology_record_trade_treaties_do(tmp_path):
    core = _load("combined", _profile(tmp_path))
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    trade_cmd = ProposeTreatyCommand(country_id=pru, partner_country_id=fra, clause_id=CL, entry_delay_weeks=4,
                                     duration_weeks=52)
    assert _week(core, [_peace_cmd(st), trade_cmd], ai=False) == []
    peace = next(t for t in st.m44_treaty["treaties"] if t["type"] == T.TREATY_TYPE_PEACE)
    trade = next(t for t in st.m44_treaty["treaties"] if CL in t["clauses"])
    tv = core.create_snapshot().treaty
    iv = tv.ideology
    assert iv is not None and tv.peace is not None and tv.peace.row(peace["id"]) is not None
    for c in (pru, fra):
        assert iv.treaty(c, peace["id"]) is None
        rec = iv.treaty(c, trade["id"])
        assert rec is not None and rec.object_kind == "treaty" and rec.object_id == int(trade["id"])
    assert ID.PEACE_NOT_CONNECTED_KO in iv.unconnected
    # the AI answers the trade proposal from its record (or waits when unmeasured) and never the peace agreement
    cmds = evaluate_treaty_responses(core.create_snapshot(), fra)
    assert all(int(c.treaty_id) != int(peace["id"]) for c in cmds)
    rec = iv.treaty(fra, trade["id"])
    assert [c.action for c in cmds if int(c.treaty_id) == int(trade["id"])] == ([] if rec.decision is None
                                                                               else [rec.decision])


def test_combined_run_resume_equals_uninterrupted_and_pays_once(tmp_path):
    prof = _profile(tmp_path)
    core = _load("combined", prof)
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    for _ in range(3):
        _week(core)
    assert _week(core, [_peace_cmd(st)]) == []
    t = next(x for x in st.m44_treaty["treaties"] if x["type"] == T.TREATY_TYPE_PEACE)
    assert _week(core, [TreatyActionCommand(country_id=fra, treaty_id=t["id"], action="sign")]) == []
    assert _week(core, [TreatyActionCommand(country_id=pru, treaty_id=t["id"], action="ratify"),
                        TreatyActionCommand(country_id=fra, treaty_id=t["id"], action="ratify")]) == []
    for _ in range(3):
        _week(core)
    assert t["status"] == T.IN_FORCE
    path = save_simulation(core, tmp_path / "mid.sav")
    assert _env(path)["__experiment_version__"] == XS.EXPERIMENT_VERSION_CIVIL_TREATY
    c2 = load_simulation(path, experiment=context_of(core))
    assert c2.state.compute_state_hash() == st.compute_state_hash()
    assert c2.create_snapshot().treaty.ideology == core.create_snapshot().treaty.ideology
    assert c2.create_snapshot().civil.agreements == core.create_snapshot().civil.agreements
    for _ in range(8):
        _week(core)
        _week(c2)
        assert c2.state.compute_state_hash() == st.compute_state_hash()
    # each installment is settled at most once, on both sides of the resume
    blk = st.m44_treaty[PC.KEY]
    text = json.dumps(blk, sort_keys=True)
    assert text == json.dumps(c2.state.m44_treaty[PC.KEY], sort_keys=True)
    assert st.pol21["civil"]["processed_week"] == int(st.current_week) - 1
    assert PC.errors(st, blk) == [] and CT.errors(st) == []


def test_civil_and_treaty_views_are_the_ones_the_ui_reads(tmp_path):
    from game.core.state_diff import build_state_diff

    core = _load("combined", _profile(tmp_path))
    st = core.state
    assert _week(core, [_peace_cmd(st)], ai=False) == []
    snap = core.create_snapshot()
    diff = build_state_diff(core, player_country_id=core.player_country_id)
    pol = diff.politics
    assert pol.civil == snap.civil
    assert pol.treaties.ideology == snap.treaty.ideology and pol.treaties.peace == snap.treaty.peace
