"""ETS-M44-CIVIL-EXPIRY: Windows review P2 of the civil fix candidate ebf4da7.

A block-1 save (candidate 6c761b2) whose temporary agreement had already expired (Windows: expiry week 88, saved at
week 102) was migrated with every agreement ACTIVE and no processed week, so the first week after the load wrote
AGREEMENT_EXPIRED at week 102 and the window reported a new expiry. The migration now knows the saved week: an
agreement whose expiry week the saved session already processed is restored EXPIRED with its real expiry week and
the old ledger entry that recorded the end (or none), and nothing new is written. An agreement expiring in the saved
week or later still expires normally in its own week.

The block-1 saves here are made the way 6c761b2 wrote them: a save of this code whose civil block is turned back
into block 1 (agreement records, processed week and the block-2-only AGREEMENT_EXPIRED rows removed). Outside the
tests this conversion was compared with real 6c761b2 saves of the same run (weeks until-1, until, until+1,
until+14; movement kept or declined): civil block and the rest of the save are identical (report).

Every profile is SYNTHETIC (fixed shares, ideology spread off). The real 1836 ideology distribution is unmeasured
and is not filled in here.
"""

from __future__ import annotations

import copy

import msgpack
import numpy as np
import pytest
import zstandard as zstd

import game.core  # noqa: F401
from game.core.commands import RespondMovementCommand
from game.core.experiment_save import context_of
from game.core.persistence import SaveLoadError, load_simulation, save_simulation
from game.politics import civil_transition as CT
from game.politics import pol21 as P21
from tests import test_m4_4_civil_transition as H

OFFSETS = (-1, 0, 1, 14)  # saved at current_week = until + k: just before, the expiry week, after, long after
VARIANTS = ("keep", "decline")  # the movement stays in the agreement (block 1 recorded the end) / declined first


def _env(path) -> dict:
    return msgpack.unpackb(zstd.ZstdDecompressor().decompress(path.read_bytes()), raw=False)


def _write(path, env) -> None:
    path.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env, use_bin_type=True)))


def _to_v1(block: dict) -> dict:
    """What 6c761b2 held for the same run: no agreement records, no processed week, no AGREEMENT_EXPIRED rows."""
    b = copy.deepcopy(block)
    for k in ("agreements", "next_agreement_id", "processed_week"):
        b.pop(k)
    for m in b["movements"]:
        m.pop("agreement_id", None)
    led = [e for e in b["ledger"] if e["event"] != "AGREEMENT_EXPIRED"]
    for i, e in enumerate(led, 1):
        e["seq"] = i
        e["detail"].pop("agreement_id", None)
    b["ledger"], b["version"] = led, 1
    return b


def _norm(ledger: list) -> list:
    """Ledgers compared without the block-2-only AGREEMENT_EXPIRED rows and agreement ids."""
    out = []
    for e in ledger:
        if e["event"] == "AGREEMENT_EXPIRED":
            continue
        e = copy.deepcopy(e)
        e.pop("seq")
        e["detail"].pop("agreement_id", None)
        out.append(e)
    return out


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """One SYNTHETIC run per variant: FRA liberal + nationalist movements, an agreement with the nationalists, saves
    (this code, block 2) at until + k. The ideology spread stays off for the whole module."""
    mp = pytest.MonkeyPatch()
    bal = copy.deepcopy(P21.balance())
    bal["spread"]["lambda_base"] = 0.0
    bal["spread"]["lambda_crisis"] = 0.0
    mp.setattr(P21, "balance", lambda: bal)
    try:
        out = {}
        d = tmp_path_factory.mktemp("civil_expiry")
        prof = H._profile(d, {"FRA": ([H.LIB, H.NAT], {"*": {H.LIB: 0.45, H.NAT: 0.40}})}, "fra2")
        for variant in VARIANTS:
            core = H._core(prof, player=H.FRA)
            H._until_organized(core, (H.FRA,), ai=False)
            H._until_organized(core, (H.FRA,), ai=False, ideology=H.NAT)
            mn = H._mov(core, H.FRA, H.NAT)
            H._week(core, [RespondMovementCommand(country_id=H.FRA, movement_id=mn["id"], response="AGREEMENT")],
                    ai=False)
            assert H._rejected(core) == []
            g = core.state.pol21["civil"]["agreements"][0]
            until = int(g["until"])
            if variant == "decline":  # SYNTHETIC: the nationalists lose every supporter; the movement declines
                st, p = core.state, core.state.pol21
                pos = np.searchsorted(p["region_uid"], np.asarray(st.region_uid, dtype=np.int64))
                rows = pos[st.region_owner_country_id == H.FRA]
                i = P21.ideology_ids().index(H.NAT)
                p["share"][rows, :, P21.NEUTRAL] += p["share"][rows, :, i]
                p["share"][rows, :, i] = 0.0
            saves = {}
            for k in OFFSETS:
                while int(core.state.current_week) < until + k:
                    H._week(core, ai=False)
                saves[k] = save_simulation(core, d / f"v2_{variant}_{k}.sav")
            nat = [m for m in core.state.pol21["civil"]["movements"] if m["ideology"] == H.NAT]
            assert (nat[0]["status"] == CT.DECLINED) == (variant == "decline")
            out[variant] = {"until": until, "agreement": copy.deepcopy(g), "v2": saves, "ctx": context_of(core),
                            "prof": prof, "dir": d}
        yield out
    finally:
        mp.undo()


def _v1_save(b, variant: str, k: int):
    """The 6c761b2 save of the same week (written once per test into its own file)."""
    src = b[variant]["v2"][k]
    env = _env(src)
    env["state"]["pol21"]["civil"] = _to_v1(env["state"]["pol21"]["civil"])
    p = b[variant]["dir"] / f"v1_{variant}_{k}_{id(env)}.sav"
    _write(p, env)
    return p


def _step(core, n: int = 1) -> list:
    evs = []
    for _ in range(n):
        H._week(core, ai=False)
        assert H._rejected(core) == []
        evs += [e for e in core.last_week_events if "AGREEMENT" in str(e.get("type"))]
    return evs


def _review_seq(block: dict, until: int) -> int:
    rows = [e for e in block["ledger"] if e["event"] == "AGREEMENT_EXPIRED_REVIEW" and int(e["week"]) == until]
    assert len(rows) == 1
    return int(rows[0]["seq"])


def _nat_slots(b, variant) -> list:
    return [int(x) for x in b[variant]["agreement"]["slots"]]


# ------------------------------------------------------------------------------------------- already expired
@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("k", [1, 14])
def test_expired_before_the_save_is_restored_and_never_reported_again(base, variant, k):
    b = base[variant]
    until = b["until"]
    path = _v1_save(base, variant, k)
    raw = path.read_bytes()
    v1_block = _env(path)["state"]["pol21"]["civil"]
    assert v1_block["version"] == 1
    c = load_simulation(path, b["ctx"])
    st = c.state
    blk = st.pol21["civil"]
    assert int(st.current_week) == until + k and blk["processed_week"] == until + k - 1
    g = blk["agreements"][0]
    seq = _review_seq(v1_block, until) if variant == "keep" else -1
    if variant == "decline":
        assert not [e for e in v1_block["ledger"] if e["event"] == "AGREEMENT_EXPIRED_REVIEW"]  # no record existed
    assert g["status"] == CT.AGREEMENT_EXPIRED and g["restored_expiry"] == {"week": until, "record_seq": seq}
    assert (g["week"], g["until"], g["slots"]) == (b["agreement"]["week"], until, b["agreement"]["slots"])
    assert CT.errors(st) == []
    assert blk["ledger"] == v1_block["ledger"]  # nothing written on load
    # the window: the agreement is shown as ended in its own week, not in force, and no new expiry appears
    cv = c.create_snapshot().civil
    assert [(a["id"], a["in_force"]) for a in cv.agreements] == [(1, False)]
    ui = pytest.importorskip("game.ui.panels.politics_panel")
    lines = ui._civil_agreement_lines(cv.agreements, H.FRA)
    assert len(lines) == 1 and f"{until}주에 이미 만료" in lines[0] and "새 만료 기록 없음" in lines[0]
    assert (f"구형 원장 #{seq}" in lines[0]) if variant == "keep" else ("구형 저장에 만료 기록 없음" in lines[0])
    # the reference: the uninterrupted session from the same week (block 2 save of this code)
    ref = load_simulation(b["v2"][k], b["ctx"])
    evs = _step(c, 3)
    ref_evs = _step(ref, 3)
    assert evs == [] and ref_evs == []
    new = blk["ledger"][len(v1_block["ledger"]):]
    assert not [e for e in new if "AGREEMENT" in e["event"]]
    assert not [e for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
    assert _norm(blk["ledger"]) == _norm(ref.state.pol21["civil"]["ledger"])
    # the freeze and every balance and law are those of the uninterrupted session
    assert np.array_equal(st.country_treasury, ref.state.country_treasury)
    assert np.array_equal(st.country_laws, ref.state.country_laws)
    for wk in (until - 1, until, until + k + 2):
        for blk_ in (blk, ref.state.pol21["civil"]):
            got = CT.freezing_agreement(blk_, H.FRA, _nat_slots(base, variant), wk, -1)
            assert (got is not None) == (wk < until)
    strip = ("agreement_id",)
    assert [{x: v for x, v in m.items() if x not in strip} for m in blk["movements"]] == \
        [{x: v for x, v in m.items() if x not in strip} for m in ref.state.pol21["civil"]["movements"]]
    assert CT.errors(st) == [] and path.read_bytes() == raw  # the old file is never rewritten


# ------------------------------------------------------------------------------------- expiring after the save
@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("k", [-1, 0])
def test_expiry_week_at_or_after_the_save_expires_normally_once(base, variant, k):
    b = base[variant]
    until = b["until"]
    path = _v1_save(base, variant, k)
    c = load_simulation(path, b["ctx"])
    blk = c.state.pol21["civil"]
    g = blk["agreements"][0]
    assert g["status"] == CT.AGREEMENT_ACTIVE and "restored_expiry" not in g
    assert blk["processed_week"] == until + k - 1 and CT.errors(c.state) == []
    assert CT.freezing_agreement(blk, H.FRA, _nat_slots(base, variant), until - 1, -1) is not None
    ref = load_simulation(b["v2"][k], b["ctx"])
    seen = []
    while int(c.state.current_week) <= until + 1:
        wk = int(c.state.current_week)
        evs = _step(c)
        _step(ref)
        kinds = [e["type"] for e in evs]
        if wk == until:
            assert "CIVIL_AGREEMENT_EXPIRED" in kinds
            assert ("CIVIL_AGREEMENT_REVIEW" in kinds) == (variant == "keep")
        else:
            assert "CIVIL_AGREEMENT_EXPIRED" not in kinds
        seen.append(wk)
    assert until in seen
    exp = [e for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
    assert [(e["week"], e["detail"]["agreement_id"]) for e in exp] == [(until, 1)]
    assert g["status"] == CT.AGREEMENT_EXPIRED and "restored_expiry" not in g
    # identical to the uninterrupted session, row for row (ids aside: block 1 had none)
    assert _norm(blk["ledger"]) == _norm(ref.state.pol21["civil"]["ledger"])
    assert [(e["week"], e["event"]) for e in blk["ledger"] if "AGREEMENT" in e["event"]] == \
        [(e["week"], e["event"]) for e in ref.state.pol21["civil"]["ledger"] if "AGREEMENT" in e["event"]]
    assert np.array_equal(c.state.country_treasury, ref.state.country_treasury)
    assert np.array_equal(c.state.country_laws, ref.state.country_laws)
    assert CT.errors(c.state) == []


# ------------------------------------------------------------------------------------- resave / repeat / new
def test_resave_and_repeated_loads_keep_the_restored_expiry(base, tmp_path):
    b = base["keep"]
    until = b["until"]
    c = load_simulation(_v1_save(base, "keep", 14), b["ctx"])
    a_path = save_simulation(c, tmp_path / "a.sav")
    blk_a = _env(a_path)["state"]["pol21"]["civil"]
    assert blk_a["version"] == CT.BLOCK_VERSION and blk_a["agreements"][0]["restored_expiry"]["week"] == until
    c2 = load_simulation(a_path, b["ctx"])
    assert c2.state.compute_state_hash() == c.state.compute_state_hash()
    assert c2.state.pol21["civil"] == c.state.pol21["civil"]
    b_path = save_simulation(c2, tmp_path / "b.sav")
    assert b_path.read_bytes() == a_path.read_bytes()  # a block-2 save is never migrated again
    for core in (c, c2):
        _step(core, 4)
    assert c2.state.compute_state_hash() == c.state.compute_state_hash()
    for core in (c, c2, load_simulation(b_path, b["ctx"])):
        led = core.state.pol21["civil"]["ledger"]
        assert not [e for e in led if e["event"] == "AGREEMENT_EXPIRED"]
        assert [e["week"] for e in led if e["event"] == "AGREEMENT_EXPIRED_REVIEW"] == [until]
        assert CT.errors(core.state) == []


def test_a_new_agreement_after_the_load_expires_normally_and_the_restored_one_stays(base):
    b = base["keep"]
    until = b["until"]
    c = load_simulation(_v1_save(base, "keep", 1), b["ctx"])
    mn = next(m for m in c.state.pol21["civil"]["movements"] if m["ideology"] == H.NAT)
    for _ in range(20):
        if c.create_snapshot().civil.codes[(mn["id"], CT.AGREE)] == CT.OK:
            break
        _step(c)
    assert c.create_snapshot().civil.codes[(mn["id"], CT.AGREE)] == CT.OK
    H._week(c, [RespondMovementCommand(country_id=H.FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    assert H._rejected(c) == []
    blk = c.state.pol21["civil"]
    g2 = blk["agreements"][1]
    assert g2["id"] == 2 and g2["status"] == CT.AGREEMENT_ACTIVE and "restored_expiry" not in g2
    until2 = int(g2["until"])
    while int(c.state.current_week) <= until2:
        _step(c)
    exp = [e for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
    assert [(e["week"], e["detail"]["agreement_id"]) for e in exp] == [(until2, 2)]
    assert [e["week"] for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED_REVIEW"] == [until, until2]
    assert blk["agreements"][0]["status"] == CT.AGREEMENT_EXPIRED
    assert blk["agreements"][0]["restored_expiry"]["week"] == until
    assert g2["status"] == CT.AGREEMENT_EXPIRED and CT.errors(c.state) == []


def test_windows_shape_one_expired_and_a_second_agreement_in_force_for_the_same_movement(base, tmp_path):
    """The Windows case: block 1 at week 102 held agreement 1 (expired 88, reviewed) and agreement 2 of the same
    movement still in force. Here: agreement 1 expires at `until`, agreement 2 is made after it, block-1 save 13
    weeks later. Agreement 1 is restored expired with no new row; agreement 2 stays in force, keeps the movement's
    link and expires normally once, exactly as in the uninterrupted session."""
    b = base["keep"]
    until = b["until"]
    c = load_simulation(b["v2"][1], b["ctx"])
    mn = next(m for m in c.state.pol21["civil"]["movements"] if m["ideology"] == H.NAT)
    for _ in range(20):
        if c.create_snapshot().civil.codes[(mn["id"], CT.AGREE)] == CT.OK:
            break
        _step(c)
    H._week(c, [RespondMovementCommand(country_id=H.FRA, movement_id=mn["id"], response="AGREEMENT")], ai=False)
    assert H._rejected(c) == []
    _step(c, 13)
    v2 = save_simulation(c, tmp_path / "v2_two.sav")
    env = _env(v2)
    env["state"]["pol21"]["civil"] = _to_v1(env["state"]["pol21"]["civil"])
    v1 = tmp_path / "v1_two.sav"
    _write(v1, env)
    old = load_simulation(v1, b["ctx"])
    ref = load_simulation(v2, b["ctx"])
    blk = old.state.pol21["civil"]
    g1, g2 = blk["agreements"]
    until2 = int(g2["until"])
    assert g1["status"] == CT.AGREEMENT_EXPIRED and g1["restored_expiry"] == {
        "week": until, "record_seq": _review_seq(env["state"]["pol21"]["civil"], until)}
    assert g2["status"] == CT.AGREEMENT_ACTIVE and "restored_expiry" not in g2 and until2 > int(old.state.current_week)
    assert next(m for m in blk["movements"] if m["id"] == mn["id"])["agreement_id"] == 2
    assert CT.errors(old.state) == []
    while int(old.state.current_week) <= until2:
        _step(old)
        _step(ref)
    exp = [(e["week"], e["detail"]["agreement_id"]) for e in blk["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
    assert exp == [(until2, 2)]
    assert [(e["week"], e["detail"]["agreement_id"]) for e in ref.state.pol21["civil"]["ledger"]
            if e["event"] == "AGREEMENT_EXPIRED"] == [(until, 1), (until2, 2)]
    assert _norm(blk["ledger"]) == _norm(ref.state.pol21["civil"]["ledger"])
    assert np.array_equal(old.state.country_treasury, ref.state.country_treasury)
    assert np.array_equal(old.state.country_laws, ref.state.country_laws)
    assert CT.errors(old.state) == []


# ------------------------------------------------------------------------------------------- refusals
@pytest.mark.parametrize("tamper", ["week", "active", "seq_other_event", "seq_missing", "new_expiry_row", "extra_key"])
def test_a_damaged_restored_expiry_is_refused_and_the_file_is_unchanged(base, tmp_path, tamper):
    b = base["keep"]
    c = load_simulation(_v1_save(base, "keep", 14), b["ctx"])
    good = _env(save_simulation(c, tmp_path / "good.sav"))
    env = copy.deepcopy(good)
    blk = env["state"]["pol21"]["civil"]
    g = blk["agreements"][0]
    if tamper == "week":
        g["restored_expiry"]["week"] = g["until"] + 1
    elif tamper == "active":
        g["status"] = CT.AGREEMENT_ACTIVE
    elif tamper == "seq_other_event":
        g["restored_expiry"]["record_seq"] = next(e["seq"] for e in blk["ledger"]
                                                  if e["event"] == "RESPONSE_AGREEMENT")
    elif tamper == "seq_missing":
        g["restored_expiry"]["record_seq"] = len(blk["ledger"]) + 5
    elif tamper == "new_expiry_row":
        blk["ledger"].append({"seq": len(blk["ledger"]) + 1, "week": int(env["state"]["current_week"]) - 1,
                              "movement_id": g["movement_id"], "amendment_id": 0, "event": "AGREEMENT_EXPIRED",
                              "detail": {"agreement_id": g["id"], "unfrozen": g["categories"]}})
    elif tamper == "extra_key":
        g["restored_expiry"]["note"] = "x"
    p = tmp_path / "bad.sav"
    _write(p, env)
    raw = p.read_bytes()
    with pytest.raises(SaveLoadError):
        load_simulation(p, b["ctx"])
    assert p.read_bytes() == raw


def test_block_2_is_decoded_as_saved_whatever_the_week(base):
    for variant in VARIANTS:
        for k in OFFSETS:
            raw = _env(base[variant]["v2"][k])["state"]["pol21"]["civil"]
            assert raw["version"] == CT.BLOCK_VERSION
            for wk in (0, base[variant]["until"] + k, 10 ** 6):
                assert CT.decode(copy.deepcopy(raw), wk) == raw
    v1 = _to_v1(_env(base["keep"]["v2"][1])["state"]["pol21"]["civil"])
    with pytest.raises(CT.CivilError):
        CT.decode(v1, -1)


# ------------------------------------------------------------------------------------------- the window
def test_window_loads_the_old_save_and_shows_no_new_expiry(base, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    b = base["keep"]
    until = b["until"]
    path = _v1_save(base, "keep", 14)
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    monkeypatch.setenv("ETS_POL21_PROFILE", b["prof"])
    monkeypatch.setenv("ETS_M44_CIVIL_TRANSITION", "1")
    from game.ui.main_window import MainWindow

    w = MainWindow("data/scenario_1836.json", player_country_id=H.FRA, start_worker=False)
    try:
        worker, panel = w.worker, w.politics_panel
        assert worker._try_load(str(path), 0, 1) == H.FRA
        diff = worker._execute_one_week(True, 1, H.FRA)
        panel.update_state(diff)
        txt = panel._civil_amend_lbl.text()
        assert "한시 합의 #1(운동 #" in txt and f"{until}주에 이미 만료" in txt and "새 만료 기록 없음" in txt
        rows = panel._civil_ledger_lbl.text().split("<br>")
        assert not [r for r in rows if r.endswith(" AGREEMENT_EXPIRED")]  # no new expiry row in the window
        assert [r for r in rows if r.endswith(" AGREEMENT_EXPIRED_REVIEW")] == [
            r for r in rows if r.startswith(f"{until}주 ") and r.endswith("AGREEMENT_EXPIRED_REVIEW")]
        assert not [e for e in worker._core.state.pol21["civil"]["ledger"] if e["event"] == "AGREEMENT_EXPIRED"]
    finally:
        w.close()
