"""ETS-M44 peace agreement, civil implementation only (DIP-10/11, CON-02/13), isolated test setting, OFF by default.

Every agreement here is SYNTHETIC (test terms on the 1836 map); there is no real 1836 peace agreement data and none
is invented. The engine has no war, occupation or damage model: only the civil, peaceful part is checked."""

from __future__ import annotations

import copy

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.ai import evaluate_all_ai_countries
from game.ai.treaty_ai import evaluate_treaty_responses
from game.core.commands import (ProposePeaceAgreementCommand, ProposeTreatyCommand, ReleaseRegionCommand,
                                TreatyActionCommand)
from game.core.engine import SimulationCore
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.diplomacy import peace_civil as PC
from game.diplomacy import treaties as T
from game.economy import farm_pilot as F

S1836 = "data/scenario_1836.json"


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    for k in (T.ENV_FLAG, F.ENV_FLAG, "ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def _idx(st, code: str) -> int:
    return list(st.country_idx_to_code).index(code)


def _on(seed: int = 1000) -> SimulationCore:
    core = SimulationCore.load_scenario(S1836, seed=seed, treaty_pilot=True)
    core.set_player_country(_idx(core.state, "PRU"))
    return core


def _rejections(core):
    return [r for c, r in core.last_command_rejections
            if isinstance(c, (ProposePeaceAgreementCommand, TreatyActionCommand, ProposeTreatyCommand))]


def _week(core, cmds=(), ai: bool = False):
    st = core.state
    core.enqueue_commands(list(cmds))
    if ai:
        p = core.player_country_id
        n = int(st.country_id.shape[0])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c != p]))
    m0 = st.total_system_money()
    core.step_week()
    # closed money: peace payments only move existing money between treasuries and residents
    assert st.total_system_money() == pytest.approx(m0 + st.tick_money_minted - st.tick_money_burned,
                                                    rel=1e-9, abs=1e-3)
    assert T.errors(st) == []
    return _rejections(core)


def _regions(st, c: int) -> list[int]:
    return [int(r) for r in np.nonzero(np.asarray(st.region_owner_country_id) == c)[0]]


def _populated(st, c: int) -> list[int]:
    pr = np.asarray(st.pop_region_id)
    return [r for r in _regions(st, c) if np.any((pr == r) & (np.asarray(st.pop_size) > 0))]


def _terms(st, *, count=3, amount=1000.0, interval=4, first=0, weeks=6, weekly=50.0, delay=1, duration=20):
    """SYNTHETIC: FRA pays PRU reparations; PRU funds civil reconstruction in one of its own regions and in one FRA
    region it administers under the agreement."""
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    fr, pr = _populated(st, fra)[0], _populated(st, pru)[0]
    return ProposePeaceAgreementCommand(
        country_id=pru, partner_country_id=fra, entry_delay_weeks=delay, duration_weeks=duration,
        reparation_payer_id=fra, reparation_amount=amount, reparation_count=count, reparation_first_offset=first,
        reparation_interval_weeks=interval, grant_funder_id=pru, grant_region_ids=(fr, pr), grant_weekly=weekly,
        grant_weeks=weeks, admin_country_id=pru, admin_region_ids=(fr,))


def _conclude(core, cmd) -> dict:
    """Propose, sign (FRA), ratify (both): the existing treaty life cycle; returns the treaty."""
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    assert _week(core, [cmd]) == []
    t = st.m44_treaty["treaties"][-1]
    assert t["type"] == T.TREATY_TYPE_PEACE and t["status"] == T.PROPOSED
    assert _week(core, [TreatyActionCommand(country_id=fra, treaty_id=t["id"], action="sign")]) == []
    assert _week(core, [TreatyActionCommand(country_id=pru, treaty_id=t["id"], action="ratify"),
                        TreatyActionCommand(country_id=fra, treaty_id=t["id"], action="ratify")]) == []
    assert t["status"] == T.RATIFIED
    return t


def _shift(st, c: int, amount: float) -> None:
    """Move money between a country's treasury and its own investment pool (both counted in the money total), to
    make the treasury short or flush in a test without creating or destroying money."""
    st.country_treasury[c] -= amount
    st.country_investment_pool[c] += amount


def _short_week(core, c: int, keep: float = 10.0):
    """One week with country c's treasury held at ``keep`` before the step (its weekly income is parked again)."""
    st = core.state
    _shift(st, c, float(st.country_treasury[c]) - keep)
    return _week(core)


def _flush(st, c: int) -> None:
    _shift(st, c, -float(st.country_investment_pool[c]))


# --------------------------------------------------------------------------------------------- off and terms
def test_off_and_no_agreement_change_nothing():
    off = SimulationCore.load_scenario(S1836, seed=1000)
    st = off.state
    off.enqueue_commands([ProposePeaceAgreementCommand(country_id=0, partner_country_id=1, reparation_payer_id=1,
                                                       reparation_amount=10.0, reparation_count=1)])
    off.step_week()
    assert [r for _c, r in off.last_command_rejections] == ["M44A_OFF"] and st.m44_treaty == {}
    on = _on()
    for _ in range(3):
        _week(on, ai=True)
    assert PC.KEY not in on.state.m44_treaty and on.create_snapshot().treaty.peace is None


def test_peace_clause_only_with_terms_and_every_bad_term_changes_nothing():
    core = _on()
    st = core.state
    pru, fra, gbr = _idx(st, "PRU"), _idx(st, "FRA"), _idx(st, "GBR")
    _week(core)
    def blk():  # the treaty block without last week's measured duty record (it changes every week by design)
        return {k: v for k, v in st.m44_treaty.items() if k != T.MEASURED}

    before = copy.deepcopy(blk())
    ok = _terms(st)
    fr, pr = ok.admin_region_ids[0], ok.grant_region_ids[1]
    gb = _regions(st, gbr)[0]
    cases = [
        (ProposeTreatyCommand(country_id=pru, partner_country_id=fra, clause_id=T.CLAUSE_PEACE_CIVIL,
                              entry_delay_weeks=1, duration_weeks=20), "M44P_TERMS_REQUIRED"),
        (ProposePeaceAgreementCommand(country_id=pru, partner_country_id=fra), "M44P_EMPTY"),
        (_terms(st, count=6, interval=4, duration=20), "M44P_BAD_REPARATION"),  # last due week 20 >= duration
        (_terms(st, amount=0.0), "M44P_BAD_REPARATION"),
        (_terms(st, amount=float("nan")), "M44P_BAD_REPARATION"),
        (_terms(st, weekly=-1.0), "M44P_BAD_GRANT"),
        (_terms(st, weeks=21), "M44P_BAD_GRANT"),
        (ProposePeaceAgreementCommand(country_id=pru, partner_country_id=fra, grant_funder_id=pru,
                                      grant_region_ids=(gb,), grant_weekly=5.0, grant_weeks=2), "M44P_BAD_GRANT"),
        (ProposePeaceAgreementCommand(country_id=pru, partner_country_id=fra, grant_funder_id=pru,
                                      grant_region_ids=(fr,), grant_weekly=5.0, grant_weeks=2),
         "M44P_NO_ADMIN_FOR_GRANT"),
        (ProposePeaceAgreementCommand(country_id=pru, partner_country_id=fra, admin_country_id=pru,
                                      admin_region_ids=(pr,)), "M44P_BAD_ADMIN"),
        (ProposePeaceAgreementCommand(country_id=pru, partner_country_id=fra, admin_country_id=gbr,
                                      admin_region_ids=(fr,)), "M44P_BAD_ADMIN"),
        (ProposePeaceAgreementCommand(country_id=pru, partner_country_id=pru, reparation_payer_id=pru,
                                      reparation_amount=5.0, reparation_count=1), "M44A_SELF"),
    ]
    for cmd, code in cases:
        assert _week(core, [cmd]) == [code], code
        assert code in T.REASON_KO
    assert blk() == before and PC.KEY not in st.m44_treaty
    # a valid one, then the same pair again: duplicate
    assert _week(core, [ok]) == []
    assert _week(core, [ok]) == ["M44A_DUPLICATE"]
    assert len(st.m44_treaty["treaties"]) == 1


# -------------------------------------------------------------------------------- on time, layers, no taxes
def test_installments_and_grants_paid_once_from_existing_treasuries():
    core = _on()
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    _week(core)
    cmd = _terms(st)
    fr = cmd.admin_region_ids[0]
    owners0 = np.asarray(st.region_owner_country_id).copy()
    laws0 = np.asarray(st.country_laws).copy()
    t = _conclude(core, cmd)
    entry = int(t["entry_week"])
    while int(st.current_week) < entry:
        _week(core)
    a = PC._agreement(st, t["id"])
    in_fr = np.asarray(st.pop_region_id) == fr
    for _ in range(t["duration"] + 1):  # every in-force week, then the expiry week
        tp, tf = float(st.country_treasury[pru]), float(st.country_treasury[fra])
        cash_fr = float(np.asarray(st.pop_cash)[in_fr].sum())
        n_led = len(st.m44_treaty[PC.KEY]["ledger"])
        w = int(st.current_week)
        # the engine's own week-start calls (calendar, then this week's contracts), run here first so the money they
        # move is measured exactly; inside the step that follows they are no-ops (already done this week)
        T.advance_week_start(st)
        PC.advance_week(st)
        rows = st.m44_treaty[PC.KEY]["ledger"][n_led:]
        paid = sum(r["amount"] for r in rows if r["event"] == "PAYMENT")
        granted = sum(r["amount"] for r in rows if r["event"] == "GRANT")
        assert float(st.country_treasury[fra]) == pytest.approx(tf - paid, abs=1e-6)
        assert float(st.country_treasury[pru]) == pytest.approx(tp + paid - granted, abs=1e-6)
        got = float(np.asarray(st.pop_cash)[in_fr].sum()) - cash_fr
        assert got == pytest.approx(50.0 if w < entry + 6 else 0.0, abs=1e-6)
        _week(core)
        assert st.m44_treaty[PC.KEY]["ledger"][n_led:] == rows  # the step itself paid nothing more
        assert all(r["week"] == w for r in rows)
        pays = [r for r in rows if r["event"] == "PAYMENT"]
        grants = [r for r in rows if r["event"] == "GRANT"]
        if pays:
            assert [r["contract"] for r in pays] == [(w - entry) // 4] and (w - entry) % 4 == 0
        if w < entry + 6:
            assert len(grants) == 2
        else:
            assert grants == []
    assert t["status"] == T.EXPIRED and a["closed"]
    assert [c["status"] for c in a["contracts"]] == [PC.PAID] * 3
    assert [c["paid_week"] for c in a["contracts"]] == [entry, entry + 4, entry + 8]
    led = st.m44_treaty[PC.KEY]["ledger"]
    assert sum(r["amount"] for r in led if r["event"] == "PAYMENT") == 3000.0
    assert sum(1 for r in led if r["event"] == "GRANT") == 12
    # civil administration changed no owner and no law; it ended with the agreement
    assert np.array_equal(st.region_owner_country_id, owners0) and np.array_equal(st.country_laws, laws0)
    row = core.create_snapshot().treaty.peace.row(t["id"])
    layer = next(g for g in row.regions if g.region_uid == int(st.region_uid[fr]))
    assert layer.legal_sovereign == "FRA" and "점령 모델 없음" in layer.de_facto_control
    assert "종료" in layer.civil_admin and "승계 없음" in layer.civil_admin
    # nothing after the end
    n_led = len(led)
    _week(core)
    assert len(st.m44_treaty[PC.KEY]["ledger"]) == n_led


def test_three_layers_are_separate_and_admin_is_only_the_grant_authority():
    core = _on()
    st = core.state
    _week(core)
    cmd = _terms(st)
    fr = cmd.admin_region_ids[0]
    t = _conclude(core, cmd)
    while t["status"] != T.IN_FORCE:
        _week(core)
    row = core.create_snapshot().treaty.peace.row(t["id"])
    layer = next(g for g in row.regions if g.region_uid == int(st.region_uid[fr]))
    assert layer.legal_sovereign == "FRA"  # sovereignty unchanged
    assert layer.de_facto_control.startswith("FRA")  # no occupation model: shown as the sovereign, not measured
    assert layer.civil_admin == "PRU 임시 민간 행정 유효"
    assert int(st.region_owner_country_id[fr]) == _idx(st, "FRA")
    # termination notice is refused for the contracts (only expiry ends them)
    tv = core.create_snapshot().treaty
    assert tv.code(_idx(st, "FRA"), t["id"], "terminate") == "M44P_NO_UNILATERAL_END"
    assert _week(core, [TreatyActionCommand(country_id=_idx(st, "FRA"), treaty_id=t["id"],
                                            action="terminate")]) == ["M44P_NO_UNILATERAL_END"]


# ------------------------------------------------------------------------------- non-performance and arrears
def test_default_is_recorded_paid_late_once_and_unpaid_debt_survives_the_end():
    core = _on()
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    _week(core)
    t = _conclude(core, _terms(st, count=3, amount=1000.0, interval=4, duration=12, weeks=1))
    a = PC._agreement(st, t["id"])
    entry = int(t["entry_week"])
    while int(st.current_week) < entry:
        _week(core)
    fra_uid, pru_uid = int(st.country_uid[fra]), int(st.country_uid[pru])

    def rows(event):
        return [r for r in st.m44_treaty[PC.KEY]["ledger"] if r["event"] == event]

    # FRA's treasury cannot pay the first installment: nothing moves, the default is recorded once
    _short_week(core, fra)
    c0 = a["contracts"][0]
    assert c0["status"] == PC.ARREARS and c0["paid_week"] == -1
    assert rows("PAYMENT") == [] and rows("LATE_PAYMENT") == []
    assert [(r["week"], r["contract"], r["reason"], r["from_uid"], r["to_uid"]) for r in rows("DEFAULT")] == [
        (entry, 0, "TREASURY_SHORT", fra_uid, pru_uid)]
    view_lines = core.create_snapshot().treaty.peace.row(t["id"]).lines
    assert any("1회차" in x and "연체(미지급)" in x and "국고 부족" in x for x in view_lines)
    # still short for two more weeks: no new default row, no payment
    for _ in range(2):
        _short_week(core, fra)
    assert len(rows("DEFAULT")) == 1 and rows("LATE_PAYMENT") == []
    # funds come back: the arrears are paid once, late
    _flush(st, fra)
    w = int(st.current_week)
    _week(core)
    assert c0["status"] == PC.PAID_LATE and c0["paid_week"] == w
    assert [(r["week"], r["contract"], r["amount"]) for r in rows("LATE_PAYMENT")] == [(w, 0, 1000.0)]
    # short again until the end: the two remaining installments default and stay debt of FRA's UID
    while t["status"] == T.IN_FORCE:
        _short_week(core, fra)
    assert t["status"] == T.EXPIRED and a["closed"]
    assert [c["status"] for c in a["contracts"]] == [PC.PAID_LATE, PC.UNPAID_AT_END, PC.UNPAID_AT_END]
    assert [(r["week"], r["contract"]) for r in rows("DEFAULT")] == [(entry, 0), (entry + 4, 1), (entry + 8, 2)]
    unpaid = rows("UNPAID_AT_END")
    assert [(r["contract"], r["from_uid"], r["to_uid"], r["amount"], r["week"]) for r in unpaid] == [
        (1, fra_uid, pru_uid, 1000.0, int(t["closed_week"])), (2, fra_uid, pru_uid, 1000.0, int(t["closed_week"]))]
    row = core.create_snapshot().treaty.peace.row(t["id"])
    assert row.arrears_total == 2000.0 and row.paid_total == 1000.0
    # after the end nothing is collected, even with money available again
    _flush(st, fra)
    n = len(st.m44_treaty[PC.KEY]["ledger"])
    _week(core)
    assert len(st.m44_treaty[PC.KEY]["ledger"]) == n
    assert [c["status"] for c in a["contracts"]] == [PC.PAID_LATE, PC.UNPAID_AT_END, PC.UNPAID_AT_END]


def test_withdrawn_before_entry_voids_the_contracts_and_pays_nothing():
    core = _on()
    st = core.state
    pru = _idx(st, "PRU")
    _week(core)
    assert _week(core, [_terms(st)]) == []
    t = st.m44_treaty["treaties"][-1]
    assert _week(core, [TreatyActionCommand(country_id=pru, treaty_id=t["id"], action="withdraw")]) == []
    a = PC._agreement(st, t["id"])
    assert t["status"] == T.WITHDRAWN and a["closed"] and all(c["status"] == PC.VOID for c in a["contracts"])
    assert not any(r["event"] in ("PAYMENT", "GRANT") for r in st.m44_treaty[PC.KEY]["ledger"])
    n = len(st.m44_treaty[PC.KEY]["ledger"])
    for _ in range(3):
        _week(core)
    assert len(st.m44_treaty[PC.KEY]["ledger"]) == n and PC._agreement(st, t["id"])["last_week"] == -1


# ------------------------------------------------------------------------------------- no succession
def test_release_of_an_administered_region_stops_admin_and_grant_and_binds_no_successor():
    core = _on()
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    _week(core)
    cmd = _terms(st, weeks=12, duration=20)
    fr = cmd.admin_region_ids[0]
    fr_uid = int(st.region_uid[fr])
    t = _conclude(core, cmd)
    while t["status"] != T.IN_FORCE:
        _week(core)
    _week(core)
    n_c = int(st.country_id.shape[0])
    # the sovereign (FRA) releases the region as a new country (existing independence path)
    _week(core, [ReleaseRegionCommand(country_id=fra, region_ids=(fr,))])
    assert int(st.country_id.shape[0]) == n_c + 1
    new = n_c
    assert int(st.region_owner_country_id[PC._region_row(st, fr_uid)]) == new
    new_uid = int(st.country_uid[new])
    n_led = len(st.m44_treaty[PC.KEY]["ledger"])
    w = int(st.current_week)
    _week(core)
    rows = st.m44_treaty[PC.KEY]["ledger"][n_led:]
    sus = [r for r in rows if r["region_uid"] == fr_uid]
    assert len(sus) == 1 and sus[0]["event"] == "GRANT_SUSPENDED" and sus[0]["reason"] == "SOVEREIGN_CHANGED"
    assert sus[0]["week"] == w
    # the new country is no party, owes nothing and receives nothing; the parties and the debt are unchanged
    assert new_uid not in t["parties"]
    a = PC._agreement(st, t["id"])
    assert a["reparation"]["payer"] == int(st.country_uid[fra]) and a["reparation"]["payee"] == int(st.country_uid[pru])
    assert all(r["from_uid"] != new_uid and r["to_uid"] != new_uid for r in st.m44_treaty[PC.KEY]["ledger"])
    layer = next(g for g in core.create_snapshot().treaty.peace.row(t["id"]).regions if g.region_uid == fr_uid)
    assert "중지" in layer.civil_admin and "승계 없이" in layer.civil_admin
    assert layer.legal_sovereign == str(st.country_idx_to_code[new])
    # PRU's own region keeps getting its grant
    assert any(r["event"] == "GRANT" and r["region_uid"] != fr_uid for r in rows)


# --------------------------------------------------------------------------------------- double payment
def test_a_second_call_in_the_same_week_never_pays_again():
    core = _on()
    st = core.state
    _week(core)
    t = _conclude(core, _terms(st))
    while t["status"] != T.IN_FORCE:
        _week(core)
    snap = (copy.deepcopy(st.m44_treaty), st.country_treasury.copy(), np.asarray(st.pop_cash).copy())
    st.current_week -= 1  # the week just implemented, as if the step ran again
    assert PC.advance_week(st) == []
    st.current_week += 1
    assert st.m44_treaty == snap[0] and np.array_equal(st.country_treasury, snap[1])
    assert np.array_equal(st.pop_cash, snap[2])
    assert T.errors(st) == []


def test_ai_never_acts_on_peace_agreements():
    core = _on()
    st = core.state
    fra = _idx(st, "FRA")
    _week(core)
    assert _week(core, [_terms(st)]) == []
    t = st.m44_treaty["treaties"][-1]
    snap = core.create_snapshot()
    assert snap.treaty.code(fra, t["id"], "sign") == T.OK
    assert evaluate_treaty_responses(snap, fra) == []
    for _ in range(4):
        _week(core, ai=True)
    assert t["status"] == T.PROPOSED


# ------------------------------------------------------------------------------------------ save / resume
def _env(path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _rewrite(path, env) -> None:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))


@pytest.mark.parametrize("seed", [42, 777, 1000])
def test_save_resume_continues_identically_and_never_pays_twice(tmp_path, seed):
    core = _on(seed)
    st = core.state
    fra = _idx(st, "FRA")
    _week(core)
    t = _conclude(core, _terms(st, count=3, interval=3, duration=16, weeks=8))
    entry = int(t["entry_week"])
    while int(st.current_week) < entry + 1:
        _week(core)
    for _ in range(3):
        _short_week(core, fra)  # installment 2 (due entry + 3) defaults
    a = PC._agreement(st, t["id"])
    assert [c["status"] for c in a["contracts"]] == [PC.PAID, PC.ARREARS, PC.SCHEDULED]
    path = save_simulation(core, tmp_path / "peace.sav")
    env = _env(path)
    assert env["__save_format__"] == T.EXPERIMENT_SAVE_FORMAT and PC.KEY in env["state"]["m44_treaty"]
    ctx = context_of(core)
    c2 = load_simulation(path, experiment=ctx)
    assert c2.state.compute_state_hash() == st.compute_state_hash()
    _flush(st, fra)
    _flush(c2.state, fra)
    for _ in range(14):
        _week(core)
        _week(c2)
    assert c2.state.compute_state_hash() == st.compute_state_hash()
    led = st.m44_treaty[PC.KEY]["ledger"]
    keys = [r["contract"] for r in led if r["event"] in ("PAYMENT", "LATE_PAYMENT")]
    assert sorted(keys) == [0, 1, 2]  # each installment exactly once (1 late), none twice after the reload
    assert [c["status"] for c in a["contracts"]] == [PC.PAID, PC.PAID_LATE, PC.PAID]
    # damaged saves are refused: duplicated payment, status rewound, grant row removed, block removed
    good = _env(path)

    def mutate_dup(e):
        b = e["state"]["m44_treaty"][PC.KEY]
        b["ledger"].append(copy.deepcopy(next(r for r in b["ledger"] if r["event"] == "PAYMENT")))

    def mutate_rewind(e):
        b = e["state"]["m44_treaty"][PC.KEY]
        c = b["agreements"][0]["contracts"][0]
        c["status"], c["paid_week"] = PC.SCHEDULED, -1

    def mutate_grant(e):
        b = e["state"]["m44_treaty"][PC.KEY]
        b["ledger"].remove(next(r for r in b["ledger"] if r["event"] == "GRANT"))

    def mutate_block(e):
        e["state"]["m44_treaty"].pop(PC.KEY)

    def mutate_amount(e):
        b = e["state"]["m44_treaty"][PC.KEY]
        next(r for r in b["ledger"] if r["event"] == "PAYMENT")["amount"] = 1.0

    for mutate in (mutate_dup, mutate_rewind, mutate_grant, mutate_block, mutate_amount):
        e = copy.deepcopy(good)
        mutate(e)
        p2 = tmp_path / "bad.sav"
        _rewrite(p2, e)
        with pytest.raises(SaveLoadError):
            load_simulation(p2, experiment=ctx)


def test_existing_trade_treaty_unchanged_with_a_peace_agreement_open():
    """A trade treaty concluded next to a peace agreement keeps its duty waiver, its weekly rows and its measured
    record exactly (the peace rows carry no duty)."""
    core = _on()
    st = core.state
    pru, gbr = _idx(st, "PRU"), _idx(st, "GBR")
    _week(core)
    t_peace = _conclude(core, _terms(st, duration=30, weeks=10))
    assert _week(core, [ProposeTreatyCommand(country_id=pru, partner_country_id=gbr,
                                             clause_id=T.CLAUSE_EXPORT_DUTY_WAIVER, entry_delay_weeks=1,
                                             duration_weeks=12)]) == []
    t_trade = st.m44_treaty["treaties"][-1]
    assert _week(core, [TreatyActionCommand(country_id=gbr, treaty_id=t_trade["id"], action="sign")]) == []
    assert _week(core, [TreatyActionCommand(country_id=pru, treaty_id=t_trade["id"], action="ratify"),
                        TreatyActionCommand(country_id=gbr, treaty_id=t_trade["id"], action="ratify")]) == []
    for _ in range(6):
        _week(core)
    assert t_peace["status"] == T.IN_FORCE and t_trade["status"] == T.IN_FORCE
    pairs = [x[0]["id"] for x in T.in_force_pairs(st)]
    assert pairs == [t_trade["id"]]  # only the trade treaty waives a duty
    m = T.export_waiver_matrix(st)
    assert m[pru, gbr] == 1 and m[gbr, pru] == 1 and int(m.sum()) == 2
    impl = [r for r in st.m44_treaty["ledger"] if r["event"] == "IMPLEMENTED" and r["treaty_id"] == t_peace["id"]]
    assert impl and all(r["amount_ab"] == 0.0 and r["amount_ba"] == 0.0 for r in impl)
    tail = core.create_snapshot().treaty.ledger_tail
    assert not any(f"조약 {t_peace['id']} 이행" in x and "면제" in x for x in tail)
