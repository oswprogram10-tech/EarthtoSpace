"""ETS-M421BC-FIX: the cases the independent integration review reported, kept as regressions.

P0 save separation
- an OFF session (1957 USA, 2035, an OFF 1836) refuses an experimental 1836 save: the running core, its week, its
  hash and the player are untouched (review case: PRU save opened in 1957 USA became BRZ and a PRU law was enacted)
- an experimental save is an envelope no existing loader reads (format number above every normal one, no normal
  top-level field), so an older version cannot drop the political block and rewrite the file
- a normal format-6 file that carries a political block (first candidate) is refused unchanged, opt-in or not
- the player is restored by permanent country UID and code (never the session's row index); a wrong UID, code,
  scenario or map is refused
- OFF saves have exactly the old layout
Final approval
- no real regime approves on interest-group support alone: DEI (no legislature), PRU (estates), GBR (bicameral)
  wait at AWAITING_APPROVAL with the reason, no failure counted, no cost, the law unchanged (review case: DEI
  approved and enacted A11, B01, B06 by IGs alone)
P1 pinned preference source
- the source and hash pinned at proposal are the only input; a resume without the 2E file pauses with the reason
  instead of failing (review case: the same deliberation save was approved with 2E and quorum-failed without it)
  and never falls back to the A group; a different hash pauses too

Every profile and fixture is SYNTHETIC and written to tmp_path; no real player save is read or written.
"""

from __future__ import annotations

import hashlib
import json
import os

import msgpack
import numpy as np
import pytest
import zstandard as zstd

from game.core.commands import ProposeBillCommand
from game.core.constants import LAW_SLOT_ECONOMIC_SYSTEM, LAW_SLOT_RELIGION, LAW_SLOT_TRADE
from game.core.engine import SimulationCore
from game.core import experiment_save as XS
from game.core.persistence import SAVE_FORMAT_VERSION, SaveLoadError, load_simulation, save_simulation
from game.politics import bills as BL

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

S1836, S1957, S2035 = "data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json"
BRZ, DEI, FRA, GBR, PRU, USA = range(6)


def _has_2e() -> bool:
    return BL.pref_source().name == "2E"


needs_2e = pytest.mark.skipif(not _has_2e(), reason="approved 2E ZIP not available here")


def _profile(tmp_path, tags=("PRU",), fixture=()) -> str:
    from game.core.constants import PROF_NAME_BY_ID

    prof = {"pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data",
            "available": {t: ["ideo.classical_liberalism", "ideo.nationalism"] for t in tags},
            "initial_share": [{"country": t, "profession": p,
                               "shares": {"ideo.classical_liberalism": 0.45, "ideo.nationalism": 0.15}}
                              for t in tags for p in PROF_NAME_BY_ID],
            "leader": {t: {"ig_landowners": "ideo.nationalism"} for t in tags}}
    if fixture:
        prof["institution_fixture"] = {"synthetic": True, "countries": {
            t: {"authority": "test_assembly", "rule": "approve_if_supported"} for t in fixture}}
    p = tmp_path / f"fix_{'_'.join(tags)}_{'_'.join(fixture) or 'nofx'}.json"
    p.write_text(json.dumps(prof), encoding="utf-8")
    return str(p)


def _on(tmp_path, player=PRU, tags=("PRU",), fixture=(), seed=1000):
    core = SimulationCore.load_scenario(S1836, seed=seed, pol21=True, pol21_profile=_profile(tmp_path, tags, fixture))
    core.set_player_country(player)
    return core


def _weeks(core, n, cmds=()):
    if cmds:
        core.enqueue_commands(list(cmds))
    for _ in range(n):
        m0 = core.state.total_system_money()
        core.step_week()
        assert abs(core.state.total_system_money() - m0) <= 1e-6 * max(1.0, m0)


def _bill(core, bid=1):
    return next(b for b in core.state.pol21["bills"]["bills"] if b["bill_id"] == bid)


def _raw(path):
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path, payload):
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(payload, use_bin_type=True)))
    return path


def _approved_pru_save(tmp_path):
    """A PRU experimental save with an A11 bill approved (synthetic fixture) and not yet implemented."""
    core = _on(tmp_path, fixture=("PRU",))
    _weeks(core, 1, [ProposeBillCommand(country_id=PRU, law_id="law.a11_freedom")])
    _weeks(core, 4)
    assert _bill(core)["stage"] == BL.APPROVED
    return core, save_simulation(core, tmp_path / "pru_approved.sav")


# ----------------------------------------------------------------------------------------- P0: OFF refuses
@pytest.mark.parametrize("scenario,player", [(S1957, 0), (S2035, 0), (S1836, USA)])
def test_off_session_refuses_experimental_save_and_stays_unchanged(tmp_path, scenario, player, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.ui.worker import SimWorker

    _core, path = _approved_pru_save(tmp_path)
    monkeypatch.delenv("ETS_POL21_EXPERIMENT", raising=False)
    QApplication.instance() or QApplication([])
    worker = SimWorker(scenario_path=scenario, player_country_id=player)
    worker._execute_one_week(True, 1, player)
    before_core, h, week = worker._core, worker._core.state.compute_state_hash(), worker._core.state.current_week
    laws = worker._core.state.country_laws.copy()
    failed = []
    worker.load_failed.connect(failed.append)
    assert worker._try_load(str(path), player, 1) is None
    assert worker._core is before_core and worker.player_country_id == player
    assert worker._core.state.compute_state_hash() == h and worker._core.state.current_week == week
    assert np.array_equal(worker._core.state.country_laws, laws) and not worker._core.state.pol21
    assert failed and "1836 격리 실행" in failed[0]
    # the next week runs the session's own game, not the save's
    worker._execute_one_week(True, 1, player)
    assert worker._core is before_core and not worker._core.state.pol21


def test_default_loader_refuses_experimental_save(tmp_path):
    _core, path = _approved_pru_save(tmp_path)
    with pytest.raises(SaveLoadError, match="1836 격리 실행"):
        load_simulation(path)
    with pytest.raises(SaveLoadError, match="1836 격리 실행"):
        load_simulation(path, experiment=XS.NO_CONTEXT)


def test_experimental_envelope_is_unreadable_for_existing_loaders(tmp_path):
    """Every existing loader checks the format number first (newer -> refused) and needs these top-level fields."""
    from game.core.persistence import REQUIRED_FIELDS

    _core, path = _approved_pru_save(tmp_path)
    env = _raw(path)
    assert env["__save_format__"] == XS.EXPERIMENT_SAVE_FORMAT > SAVE_FORMAT_VERSION
    assert not any(k in env for k in REQUIRED_FIELDS) and "pol21" not in env
    assert env["state"]["__save_format__"] == SAVE_FORMAT_VERSION and env["state"]["pol21"]


def test_first_candidate_v6_experimental_save_is_refused_unchanged(tmp_path):
    core, path = _approved_pru_save(tmp_path)
    legacy = _write(tmp_path / "legacy_v6_pol21.sav", _raw(path)["state"])  # what the first candidate wrote
    digest = hashlib.sha256(legacy.read_bytes()).hexdigest()
    for ctx in (None, XS.context_of(core)):
        with pytest.raises(SaveLoadError, match="일반 형식 6"):
            load_simulation(legacy, experiment=ctx)
    assert hashlib.sha256(legacy.read_bytes()).hexdigest() == digest


def test_off_saves_keep_the_old_layout(tmp_path):
    for scen in (S1836, S1957, S2035):
        core = SimulationCore.load_scenario(scen)
        core.step_week()
        p = save_simulation(core, tmp_path / "off.sav")
        raw = _raw(p)
        assert raw["__save_format__"] == SAVE_FORMAT_VERSION and "pol21" not in raw and "__experiment__" not in raw
        assert load_simulation(p).state.compute_state_hash() == core.state.compute_state_hash()


# ----------------------------------------------------------------------------------------- P0: identity checks
def test_player_is_restored_by_uid_not_by_row(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from game.politics.registry import registry
    from game.ui.worker import SimWorker

    _core, path = _approved_pru_save(tmp_path)
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    worker = SimWorker(scenario_path=S1836, player_country_id=GBR)  # an opted-in session playing GBR
    assert worker._core.state.pol21
    assert worker._try_load(str(path), GBR, 1) == PRU
    assert worker.player_country_id == PRU and worker._core.player_country_id == PRU
    laws = worker._core.state.country_laws.copy()
    diff = worker._execute_one_week(True, 1, worker.player_country_id)
    assert diff.tick.player_country_id == PRU
    assert _bill(worker._core)["stage"] == BL.IMPLEMENTED
    freedom = registry().option("law.a11_freedom").value
    changed = np.argwhere(worker._core.state.country_laws != laws).tolist()
    assert [PRU, LAW_SLOT_RELIGION] in changed and all(r == PRU or c != LAW_SLOT_RELIGION for r, c in changed)
    assert int(worker._core.state.country_laws[PRU, LAW_SLOT_RELIGION]) == int(freedom)


@pytest.mark.parametrize("field,value,match", [
    ("player", {"uid": -5, "code": "PRU"}, "UID"),
    ("player", "GBR_AS_PRU", "코드"),
    ("scenario_id", "scenario_1957", "다른 시나리오"),
    ("geo_map_id", "other_map", "다른 지도"),
])
def test_tampered_identity_is_refused(tmp_path, field, value, match):
    core, path = _approved_pru_save(tmp_path)
    env = _raw(path)
    if value == "GBR_AS_PRU":
        value = {"uid": int(core.state.country_uid[GBR]), "code": "PRU"}
    env[field] = value
    bad = _write(tmp_path / "bad.sav", env)
    h = core.state.compute_state_hash()
    with pytest.raises(SaveLoadError, match=match):
        load_simulation(bad, experiment=XS.context_of(core))
    assert core.state.compute_state_hash() == h


def test_bill_country_uid_must_match_its_row(tmp_path):
    core, path = _approved_pru_save(tmp_path)
    env = _raw(path)
    env["state"]["pol21"]["bills"]["bills"][0]["country"] = GBR  # same bill, another row
    with pytest.raises(SaveLoadError, match="영구 UID"):
        load_simulation(_write(tmp_path / "row.sav", env), experiment=XS.context_of(core))


# ----------------------------------------------------------------------------------------- final approval
def _awaiting(core, c, law_id, slot, weeks=20):
    before = int(core.state.country_laws[c, slot])
    treasury = float(core.state.country_treasury[c])
    _weeks(core, 1, [ProposeBillCommand(country_id=c, law_id=law_id)])
    assert core.last_command_rejections == [], core.last_command_rejections
    _weeks(core, weeks)
    b = _bill(core)
    assert b["stage"] == BL.AWAITING, (law_id, b["stage"], b.get("last_support"))
    assert b["last_support"]["outcome"] == BL.SUPPORTED and b["failures"] == 0 and b["cost"] == 0.0
    assert b["authority"]["executable"] is False and b["authority"]["source"] == "undefined"
    assert int(core.state.country_laws[c, slot]) == before
    ev = [e["event"] for e in core.state.pol21["bills"]["ledger"]]
    assert ev.count("AUTHORITY_PENDING") == 1 and "FINAL_APPROVAL" not in ev and "IMPLEMENTED" not in ev
    assert BL.eligibility(core.state, c, law_id, True)[0] == "BILL_ACTIVE"
    return treasury


@pytest.mark.parametrize("tag,c", [("DEI", DEI), ("PRU", PRU), ("GBR", GBR)])
def test_ig_support_never_approves_a_real_regime_a11(tmp_path, tag, c):
    core = _on(tmp_path, player=c, tags=(tag,))
    _awaiting(core, c, "law.a11_freedom", LAW_SLOT_RELIGION)


@needs_2e
@pytest.mark.parametrize("law_id,slot", [("law.b01_laissez_faire", LAW_SLOT_ECONOMIC_SYSTEM),
                                         ("law.trade_free_trade", LAW_SLOT_TRADE)])
def test_ig_support_never_approves_dei_b01_b06(tmp_path, law_id, slot):
    core = _on(tmp_path, player=DEI, tags=("DEI",))
    _awaiting(core, DEI, law_id, slot)


def test_a_fixture_for_one_country_does_not_approve_another(tmp_path):
    core = _on(tmp_path, player=DEI, tags=("DEI", "PRU"), fixture=("PRU",))
    _awaiting(core, DEI, "law.a11_freedom", LAW_SLOT_RELIGION)


def test_withdraw_from_awaiting_frees_the_slot(tmp_path):
    from game.core.commands import WithdrawBillCommand

    core = _on(tmp_path, player=DEI, tags=("DEI",))
    _awaiting(core, DEI, "law.a11_freedom", LAW_SLOT_RELIGION, weeks=5)
    _weeks(core, 1, [WithdrawBillCommand(country_id=DEI, bill_id=1)])
    assert _bill(core)["stage"] == BL.WITHDRAWN
    assert BL.eligibility(core.state, DEI, "law.a11_freedom", True)[0] == "OK"


# ----------------------------------------------------------------------------------------- P1 pinned source
def _clear_sources():
    BL._pref_source_at.cache_clear()


def _restore_2e(monkeypatch, original):
    """Put the 2E location back exactly as it was (an ETS_R2E_ZIP given by the runner, or the default)."""
    if original is None:
        monkeypatch.delenv(BL.ENV_R2E_ZIP, raising=False)
    else:
        monkeypatch.setenv(BL.ENV_R2E_ZIP, original)
    _clear_sources()


@needs_2e
def test_resume_without_2e_pauses_instead_of_failing(tmp_path, monkeypatch):
    core = _on(tmp_path, fixture=("PRU",))
    _weeks(core, 1, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    _weeks(core, 2)
    b = _bill(core)
    assert b["stage"] == BL.DELIBERATION and b["pref"]["name"] == "2E"
    path = save_simulation(core, tmp_path / "delib.sav")
    ref = load_simulation(path, experiment=XS.context_of(core))
    _weeks(ref, 6)
    assert _bill(ref)["stage"] == BL.IMPLEMENTED and _bill(ref)["last_support"]["source"] == "2E"

    original = os.environ.get(BL.ENV_R2E_ZIP)
    monkeypatch.setenv(BL.ENV_R2E_ZIP, str(tmp_path / "no_such_2e.zip"))
    _clear_sources()
    try:
        c2 = load_simulation(path, experiment=XS.context_of(core))
        law = int(c2.state.country_laws[PRU, LAW_SLOT_TRADE])
        _weeks(c2, 6)
        b = _bill(c2)
        assert b["stage"] == BL.DELIBERATION and b["paused"] == "PREF_SOURCE_MISSING"
        assert b["failures"] == 0 and b["round"] == 1 and b["cost"] == 0.0 and b["last_support"] is None
        assert int(c2.state.country_laws[PRU, LAW_SLOT_TRADE]) == law
        ev = [e["event"] for e in c2.state.pol21["bills"]["ledger"]]
        assert ev.count("PAUSED") == 1 and "IG_SUPPORT" not in ev and "NEGOTIATION_FAILED" not in ev
        view = c2.create_snapshot().bills
        assert view.pref_source == "A_r6"  # what is available now is shown, but the bill does not use it
    finally:
        _restore_2e(monkeypatch, original)
    # the file is back: the same pinned input, the same decision as the run that never lost it
    _weeks(c2, 2)
    b = _bill(c2)
    assert b["paused"] == "" and b["last_support"]["source"] == "2E"
    assert b["last_support"]["outcome"] == _bill(ref)["last_support"]["outcome"]
    assert b["stage"] in (BL.APPROVED, BL.IMPLEMENTED)


def test_changed_source_hash_pauses(tmp_path):
    core = _on(tmp_path, fixture=("PRU",))
    _weeks(core, 1, [ProposeBillCommand(country_id=PRU, law_id="law.a11_freedom")])
    _bill(core)["pref"] = {"name": _bill(core)["pref"]["name"], "sha256": "0" * 64}
    _weeks(core, 6)
    b = _bill(core)
    assert b["paused"] == "PREF_SOURCE_CHANGED" and b["failures"] == 0 and b["stage"] == BL.DELIBERATION


@needs_2e
def test_a_group_bill_pinned_to_a_r6_keeps_it_when_2e_appears(tmp_path, monkeypatch):
    original = os.environ.get(BL.ENV_R2E_ZIP)
    monkeypatch.setenv(BL.ENV_R2E_ZIP, str(tmp_path / "absent.zip"))
    _clear_sources()
    try:
        core = _on(tmp_path, fixture=("PRU",))
        _weeks(core, 1, [ProposeBillCommand(country_id=PRU, law_id="law.a11_freedom")])
        assert _bill(core)["pref"]["name"] == "A_r6"
    finally:
        _restore_2e(monkeypatch, original)
    assert BL.pref_source().name == "2E"
    _weeks(core, 4)
    assert _bill(core)["last_support"]["source"] == "A_r6" and _bill(core)["paused"] == ""
