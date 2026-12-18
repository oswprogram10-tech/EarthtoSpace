"""M4-2.1C bills (game.politics.bills): support table of the 23 priority categories, four stages, player-only
proposal, interest-group support determination kept apart from final approval (ETS-M421BC-FIX: real data never
approves; only an explicit synthetic institution fixture stands in for the authority), R01 (legacy path closed,
no progress carry-over), the 010 gate, atomic implementation, cost 0 and no charge on failure, permanent bill ids,
save/resume without double implementation, the same reasons for the UI and the AI, and the real game entry point
(MainWindow + worker) through propose -> implement -> save -> load. Profiles and fixtures are synthetic and written
to tmp_path; no real player save is touched.

2E-dependent cases need the approved E2S-R2E-STATIC-01 ZIP (at .m421a-inputs/ or ETS_R2E_ZIP); without it they are
skipped and the lock path is tested instead.
"""

from __future__ import annotations

import copy
import json
import os

import numpy as np
import pytest

from game.ai import evaluate_all_ai_countries
from game.core.commands import ProposeBillCommand, StartLawCommand, WithdrawBillCommand
from game.core.constants import LAW_SLOT_TRADE
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.politics import bills as BL
from game.politics.registry import registry

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

S1836 = "data/scenario_1836.json"
PRU, DEI = 4, 1
MERC, FREE = 1, 3


def _has_2e() -> bool:
    return BL.pref_source().name == "2E"


needs_2e = pytest.mark.skipif(not _has_2e(), reason="approved 2E ZIP not available here (lock path tested instead)")


def _profile(tmp_path, tag="PRU", fixture=False) -> str:
    """SYNTHETIC profile. ``fixture`` adds an explicit synthetic institution fixture that stands in for the final-
    approval authority of ``tag`` (the canon has no executable rule; real data never approves)."""
    from game.core.constants import PROF_NAME_BY_ID

    tags = [tag] if isinstance(tag, str) else list(tag)
    prof = {"pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data",
            "available": {t: ["ideo.classical_liberalism", "ideo.nationalism"] for t in tags},
            "initial_share": [{"country": t, "profession": p,
                               "shares": {"ideo.classical_liberalism": 0.45, "ideo.nationalism": 0.15}}
                              for t in tags for p in PROF_NAME_BY_ID],
            "leader": {t: {"ig_landowners": "ideo.nationalism"} for t in tags}}
    if fixture:
        prof["institution_fixture"] = {"synthetic": True, "note": "test fixture, not a historical institution",
                                       "countries": {t: {"authority": "test_assembly", "rule": "approve_if_supported"}
                                                     for t in tags}}
    p = tmp_path / f"bills_{'_'.join(tags)}{'_fx' if fixture else ''}.json"
    p.write_text(json.dumps(prof), encoding="utf-8")
    return str(p)


def _core(tmp_path=None, player=PRU, profile=True, seed=1000, fixture=False, tag="PRU"):
    core = SimulationCore.load_scenario(S1836, seed=seed, pol21=True,
                                        pol21_profile=_profile(tmp_path, tag, fixture) if profile else None)
    core.set_player_country(player)
    return core


def _week(core, cmds=(), ai=True):
    if cmds:
        core.enqueue_commands(list(cmds))
    n = int(core.state.country_id.shape[0])
    if ai:
        others = [c for c in range(n) if c != core.player_country_id]
        a = evaluate_all_ai_countries(core.create_snapshot(), others)
        assert not [c for c in a if isinstance(c, (ProposeBillCommand, WithdrawBillCommand))]
        if a:
            core.enqueue_commands(a)
    m0 = core.state.total_system_money()
    core.step_week()
    assert abs(core.state.total_system_money() - m0) <= 1e-6 * max(1.0, m0)


def _bill(core, bid=1):
    return next(b for b in core.state.pol21["bills"]["bills"] if b["bill_id"] == bid)


# ----------------------------------------------------------------------------- support table
def test_support_table_covers_the_23_priority_categories_with_existing_ids():
    rows = BL.support_table()
    reg = registry()
    prio = sorted(c.id for c in reg.categories if c.stage == "M4-2")
    assert sorted(r["category"] for r in rows) == prio and len(rows) == 23
    for r in rows:
        assert reg.category(r["category"]).slot == r["slot"]
        assert r["authority"] and r["failure"]
        assert (r["status"] == "SUPPORTED") == bool(r["effect"]) and (r["status"] == "LOCKED") == bool(r["reason"])
    assert sorted(r["category"] for r in rows if r["status"] == "SUPPORTED") == ["A11", "B01", "B06"]


def test_supported_effects_are_read_by_existing_handlers():
    """Each SUPPORTED slot is actually read by engine code (no invented effect)."""
    import inspect

    from game.economy import income_v2, market
    from game.politics import permissions

    assert "LAW_SLOT_RELIGION" in inspect.getsource(income_v2)
    assert "LAW_SLOT_ECONOMIC_SYSTEM" in inspect.getsource(permissions)
    assert "LAW_SLOT_TRADE" in inspect.getsource(market)


def test_off_has_no_bills_and_commands_are_refused():
    core = SimulationCore.load_scenario(S1836)
    core.set_player_country(PRU)
    h0 = SimulationCore.load_scenario(S1836)
    core.enqueue_commands([ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    core.step_week()
    h0.step_week()
    assert ("RUNTIME_OFF" in [r for _c, r in core.last_command_rejections])
    assert core.state.compute_state_hash() == h0.state.compute_state_hash()
    assert core.create_snapshot().bills is None


# ----------------------------------------------------------------------------- who may propose
def test_only_the_player_country_may_propose(tmp_path):
    core = _core(tmp_path)
    ref = _core(tmp_path)
    core.enqueue_commands([ProposeBillCommand(country_id=DEI, law_id="law.trade_free_trade")])
    core.step_week()
    ref.step_week()
    assert (core.last_command_rejections[0][1]) == "NOT_PLAYER"
    assert core.state.compute_state_hash() == ref.state.compute_state_hash()


def test_ui_and_ai_get_the_same_reasons(tmp_path):
    core = _core(tmp_path)
    v = core.create_snapshot().bills
    for c in range(6):
        for lid in ("law.trade_free_trade", "law.a03_bicameral", "law.b02_state"):
            assert v.eligibility(c, lid, False) == BL.eligibility(core.state, c, lid, False)
            assert v.eligibility(c, lid, True) == BL.eligibility(core.state, c, lid, True)
    assert v.eligibility(PRU, "law.a03_bicameral", True)[0] == "CATEGORY_LOCKED"
    # B06 needs the 2E canon; without it the lock reason comes first. A11 (A group) is judged from A r6 either way.
    assert v.eligibility(PRU, "law.trade_mercantilism", True)[0] == ("SAME_AS_CURRENT" if _has_2e()
                                                                      else "PREF_SOURCE_MISSING")
    assert v.eligibility(PRU, "law.a11_freedom", True)[0] == "OK"
    if not _has_2e():
        assert "2E" in v.eligibility(PRU, "law.trade_free_trade", True)[1]


def test_final_approval_authority_is_undefined_for_every_real_regime(tmp_path):
    """ETS-M421BC-FIX: the canon names the approval body by regime but has no executable rule. No country's real
    institutions may approve; only the explicit synthetic fixture does, and only for its own country (by UID)."""
    core = _core(tmp_path)
    v = core.create_snapshot().bills
    for c in range(6):
        assert v.authority[c]["executable"] is False and v.authority[c]["source"] == "undefined"
    inst = {code: BL.institution_of(core.state, c)["a03"] for c, code in enumerate(core.state.country_idx_to_code)}
    assert inst["PRU"] == "law.a03_estates" and inst["DEI"] == "law.a03_none" and inst["GBR"] == "law.a03_bicameral"
    assert "신분제" in v.body[PRU] and "없음" in v.body[DEI]
    fx = _core(tmp_path, fixture=True)
    a = [BL.approval_authority(fx.state, c) for c in range(6)]
    assert [x["executable"] for x in a] == [c == PRU for c in range(6)]
    assert a[PRU]["source"].startswith("test_fixture:") and a[PRU]["authority"] == "synthetic:test_assembly"


def test_fixture_must_be_explicitly_synthetic(tmp_path):
    from game.politics import pol21 as P

    for bad in ({"countries": {"PRU": {"authority": "x", "rule": "approve_if_supported"}}},
                {"synthetic": True, "countries": {"PRU": {"authority": "x", "rule": "approve_always"}}},
                {"synthetic": True, "countries": {"XXX": {"authority": "x", "rule": "approve_if_supported"}}}):
        prof = json.loads(open(_profile(tmp_path), encoding="utf-8").read())
        prof["institution_fixture"] = bad
        path = tmp_path / "badfx.json"
        path.write_text(json.dumps(prof), encoding="utf-8")
        with pytest.raises(P.Pol21Error):
            SimulationCore.load_scenario(S1836, pol21=True, pol21_profile=str(path))


# ----------------------------------------------------------------------------- the four stages
@needs_2e
def test_pass_flow_proposal_deliberation_approval_implementation(tmp_path):
    core = _core(tmp_path, fixture=True)  # the explicit synthetic authority stands in for final approval
    st = core.state
    assert int(st.country_laws[PRU, LAW_SLOT_TRADE]) == MERC
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    b = _bill(core)
    assert b["stage"] == BL.PROPOSED and b["cost"] == 0.0
    stages = [b["stage"]]
    for _ in range(5):
        _week(core)
        stages.append(_bill(core)["stage"])
    assert stages == [BL.PROPOSED, BL.DELIBERATION, BL.DELIBERATION, BL.DELIBERATION, BL.APPROVED, BL.IMPLEMENTED]
    assert int(st.country_laws[PRU, LAW_SLOT_TRADE]) == FREE
    sup = _bill(core)["last_support"]
    assert sup["kind"] == "ig_support" and sup["outcome"] == BL.SUPPORTED and sup["source"] == "2E"
    assert "quorum" not in sup and "seats" not in sup
    assert _bill(core)["authority"]["source"].startswith("test_fixture:")
    events = [e["event"] for e in st.pol21["bills"]["ledger"]]
    assert events == ["PROPOSED", "DELIBERATION_START", "IG_SUPPORT", "AWAITING_APPROVAL", "FINAL_APPROVAL",
                      "IMPLEMENTED"]
    # the existing trade handler now reads free trade; nothing is implemented twice
    for _ in range(3):
        _week(core)
    assert [e["event"] for e in st.pol21["bills"]["ledger"]].count("IMPLEMENTED") == 1


def test_real_1836_without_ideology_data_is_undetermined_then_deadlocked(tmp_path):
    """No historical ideology data: no IG takes a position, support is undetermined, 3 failures -> deadlock,
    the law and the treasury are unchanged by the failure (cost 0)."""
    core = _core(tmp_path, profile=False)
    st = core.state
    if not _has_2e():
        assert BL.eligibility(st, PRU, "law.trade_free_trade", True)[0] == "PREF_SOURCE_MISSING"
        pytest.skip("B group needs the 2E canon")
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")], ai=False)
    for _ in range(12):
        _week(core, ai=False)
    b = _bill(core)
    assert b["stage"] == BL.DEADLOCKED and b["failures"] == 3
    assert b["last_support"]["outcome"] == BL.UNDETERMINED
    assert int(st.country_laws[PRU, LAW_SLOT_TRADE]) == MERC
    code, why = BL.eligibility(st, PRU, "law.trade_free_trade", True)
    assert code == "COOLDOWN" and "주까지" in why
    # a different category is not under the cooldown
    assert BL.eligibility(st, PRU, "law.a11_freedom", True)[0] == "OK"


def test_ig_support_without_positions_is_undetermined(tmp_path):
    core = _core(tmp_path, player=DEI, profile=False)
    t = BL.ig_support(core.state, DEI, "law.a11_freedom", "law.a11_tolerance")
    assert t["outcome"] == BL.UNDETERMINED and t["support"] == 0.0 and t["oppose"] == 0.0


@needs_2e
def test_withdraw_and_new_bill_starts_from_zero(tmp_path):
    core = _core(tmp_path)
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    _week(core)
    _week(core)
    assert _bill(core)["progress"] == 2
    _week(core, [WithdrawBillCommand(country_id=PRU, bill_id=1)])
    assert _bill(core)["stage"] == BL.WITHDRAWN
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_protectionism")])
    b2 = _bill(core, 2)
    assert b2["stage"] == BL.PROPOSED and b2["progress"] == 0 and b2["round"] == 1  # no carry-over (R01)
    assert core.state.pol21["bills"]["next_bill_id"] == 3


def test_one_bill_at_a_time_and_bad_withdraw(tmp_path):
    core = _core(tmp_path)
    if not _has_2e():
        pytest.skip("needs a proposable bill")
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    h = core.state.compute_state_hash()
    snap_bills = copy.deepcopy(core.state.pol21["bills"])
    core.enqueue_commands([ProposeBillCommand(country_id=PRU, law_id="law.a11_freedom"),
                           WithdrawBillCommand(country_id=PRU, bill_id=77)])
    core.apply_pending_commands()
    reasons = sorted(r for _c, r in core.last_command_rejections)
    assert reasons == ["BILL_ACTIVE", "NO_SUCH_BILL"]
    assert core.state.pol21["bills"] == snap_bills and core.state.compute_state_hash() == h


# ----------------------------------------------------------------------------- R01 and the 010 gate
def test_r01_legacy_trade_command_is_closed_for_everyone(tmp_path):
    core = _core(tmp_path)
    st = core.state
    core.enqueue_commands([StartLawCommand(country_id=PRU, law_id="law.trade_free_trade"),
                           StartLawCommand(country_id=DEI, law_id="law.trade_free_trade")])
    core.step_week()
    assert sorted(r for _c, r in core.last_command_rejections) == ["R01_USE_BILL", "R01_USE_BILL"]
    assert int(st.country_enacting_law_option[PRU]) == -1 and float(st.country_law_progress[PRU]) == 0.0


def test_r01_off_keeps_the_legacy_path():
    core = SimulationCore.load_scenario(S1836)
    core.enqueue_commands([StartLawCommand(country_id=PRU, law_id="law.trade_free_trade")])
    core.step_week()
    assert int(core.state.country_enacting_law_option[PRU]) >= 0


def test_gate_010_blocks_when_markers_are_missing(tmp_path):
    core = _core(tmp_path)
    st = core.state
    assert BL.gate_010(st) == []
    st.map_markers = []
    code, why = BL.eligibility(st, PRU, "law.a11_freedom", True)
    assert code == "GATE_010" and "지도 표식" in why


# ----------------------------------------------------------------------------- atomic implementation
@needs_2e
def test_implementation_fails_atomically_when_the_law_changed_meanwhile(tmp_path):
    core = _core(tmp_path, fixture=True)
    st = core.state
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    for _ in range(4):
        _week(core)
    assert _bill(core)["stage"] == BL.APPROVED
    st.country_laws[PRU, LAW_SLOT_TRADE] = 2  # something else changed the law before implementation
    laws = st.country_laws.copy()
    _week(core, ai=False)
    b = _bill(core)
    assert b["stage"] == BL.FAILED and "현행법" in b["result"]
    assert np.array_equal(st.country_laws, laws)  # nothing written
    assert [e["event"] for e in st.pol21["bills"]["ledger"]][-1] == "FAILED"


# ----------------------------------------------------------------------------- save / load / determinism
@needs_2e
def test_save_resume_never_implements_twice(tmp_path):
    core = _core(tmp_path, fixture=True)
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")])
    for _ in range(4):
        _week(core, ai=False)
    assert _bill(core)["stage"] == BL.APPROVED
    path = save_simulation(core, tmp_path / "approved.sav")
    c2 = load_simulation(path, experiment=context_of(core))
    assert c2.player_country_id == PRU  # restored by permanent UID
    assert c2.state.compute_state_hash() == core.state.compute_state_hash()
    for c in (core, c2):
        for _ in range(3):
            _week(c, ai=False)
    assert c2.state.compute_state_hash() == core.state.compute_state_hash()
    led = [e["event"] for e in c2.state.pol21["bills"]["ledger"]]
    assert led.count("IMPLEMENTED") == 1 and led.count("FINAL_APPROVAL") == 1
    # loading the same save again and resuming gives the same result (no re-roll by reload)
    c3 = load_simulation(path, experiment=context_of(core))
    for _ in range(3):
        _week(c3, ai=False)
    assert c3.state.compute_state_hash() == c2.state.compute_state_hash()


def test_corrupt_bill_block_is_refused(tmp_path):
    import msgpack
    import zstandard as zstd

    core = _core(tmp_path)
    core.step_week()
    path = save_simulation(core, tmp_path / "x.sav")
    payload = msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)
    payload["state"]["pol21"]["bills"]["bills"] = [{"bill_id": 5, "stage": "WHATEVER", "country": 0,
                                                    "law_id": "law.x", "slot": 3, "value": 1}]
    bad = tmp_path / "bad.sav"
    bad.write_bytes(zstd.ZstdCompressor().compress(msgpack.packb(payload, use_bin_type=True)))
    with pytest.raises(SaveLoadError):
        load_simulation(bad, experiment=context_of(core))


def test_bills_are_deterministic(tmp_path):
    hs = []
    for _ in range(2):
        core = _core(tmp_path)
        _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.a11_freedom")])
        for _ in range(5):
            _week(core)
        hs.append(core.state.compute_state_hash())
    assert hs[0] == hs[1]


def test_bill_flow_keeps_people_and_money_exact(tmp_path):
    from game.population import income_ledger as IL
    from game.population import movement_ledger as ML
    from game.politics import pol21 as P

    core = _core(tmp_path)
    _week(core, [ProposeBillCommand(country_id=PRU, law_id="law.a11_freedom")])
    for _ in range(6):
        _week(core)
        assert IL.check(core.state) == [] and ML.check(core.state) == []
        assert P.diagnostics(core.state)["errors"] == []


# ----------------------------------------------------------------------------- real game entry point
def _window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    monkeypatch.setenv("ETS_POL21_PROFILE", _profile(tmp_path, fixture=True))
    from game.ui.main_window import MainWindow

    return MainWindow("data/scenario_1836.json", player_country_id=PRU, start_worker=False)


@needs_2e
def test_main_window_flow_propose_implement_save_load(tmp_path, monkeypatch):
    w = _window(tmp_path, monkeypatch)
    try:
        worker = w.worker
        diff = worker._execute_one_week(True, 1, PRU)
        w.politics_panel.update_state(diff)
        panel = w.politics_panel
        assert panel._bill_box.isVisibleTo(panel)
        i = panel._bill_combo.findData("law.trade_free_trade")
        assert i >= 0
        panel._bill_combo.setCurrentIndex(i)
        assert panel._bill_propose_btn.isEnabled()
        sent = []
        panel.command_emitted.connect(sent.append)
        panel._on_propose_bill()
        assert sent == [ProposeBillCommand(country_id=PRU, law_id="law.trade_free_trade")]
        worker.enqueue_command(sent[0])
        for _ in range(6):
            diff = worker._execute_one_week(True, 1, PRU)
            panel.update_state(diff)
        core = worker._core
        assert int(core.state.country_laws[PRU, LAW_SLOT_TRADE]) == FREE
        assert any("시행" in h for h in diff.politics.bills.history)
        # a locked option shows its reason and cannot be proposed
        j = panel._bill_combo.findData("law.a03_unicameral")
        panel._bill_combo.setCurrentIndex(j)
        assert not panel._bill_propose_btn.isEnabled() and "CATEGORY_LOCKED" in panel._bill_reason_lbl.text()
        path = save_simulation(core, tmp_path / "ui.sav")
        h = core.state.compute_state_hash()
        assert worker._try_load(str(path), 0, 1) == PRU  # the session's row index is ignored: UID restores PRU
        assert worker._core.state.compute_state_hash() == h
        diff = worker._execute_one_week(True, 1, PRU)
        led = [e["event"] for e in worker._core.state.pol21["bills"]["ledger"]]
        assert led.count("IMPLEMENTED") == 1
    finally:
        w.close()


def test_main_window_without_switch_has_no_bill_box(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.delenv("ETS_POL21_EXPERIMENT", raising=False)
    from game.ui.main_window import MainWindow

    w = MainWindow("data/scenario_1836.json", player_country_id=PRU, start_worker=False)
    try:
        diff = w.worker._execute_one_week(True, 1, PRU)
        w.politics_panel.update_state(diff)
        assert diff.politics.bills is None and not w.politics_panel._bill_box.isVisibleTo(w.politics_panel)
    finally:
        w.close()
