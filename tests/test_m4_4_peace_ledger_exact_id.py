"""ETS-M44-INTEGRATION-REVIEW-FIX (B): Windows Codex P2 on the local integration candidate.

The peace agreement detail (politics panel) picked its "recent ledger" lines by text: every line containing
"평화협정 {id}". The withdrawn agreement 1 therefore showed the payment lines of agreement 10 (and would show 11,
100, ...). Payments were never duplicated: only the display was wrong. The read-only view now carries the integer
treaty id of each line and the panel keeps exactly the lines whose id equals the agreement's.

The agreement terms are SYNTHETIC (the 1836 scenario has no historical peace agreement data).
"""

from __future__ import annotations

import copy

import pytest

import game.core  # noqa: F401
from game.core.commands import TreatyActionCommand
from game.core.experiment_save import context_of
from game.core.persistence import load_simulation, save_simulation
from game.diplomacy import peace_civil as PC
from game.diplomacy import treaties as T
from tests.test_m4_4_peace_civil import _conclude, _idx, _no_env, _on, _short_week, _terms, _week  # noqa: F401

ui = pytest.importorskip("game.ui.panels.politics_panel")


def _row(tid: int) -> PC.PeaceRow:
    return PC.PeaceRow(tid, ("PRU", "FRA"), "발효", (), (), 0.0, 0.0, 0.0)


def _ledger_part(text: str) -> list[str]:
    part = text.split("<b>최근 이행 장부</b><br>", 1)[1]
    return [] if part == "없음" else part.split("<br>")


def test_lines_are_kept_by_exact_integer_id():
    ids = (1, 2, 10, 11, 100, 101, 21)
    lines = tuple(f"5주 평화협정 {t} 1회차: 배상 지급 {t},000.0" for t in ids)
    pv = PC.PeaceView(tuple(_row(t) for t in ids), lines, ids)
    for t in ids:
        assert _ledger_part(ui._peace_text(_row(t), pv)) == [f"5주 평화협정 {t} 1회차: 배상 지급 {t},000.0"]
    # an agreement without a line of its own shows none (the old text match gave agreement 1 the lines of 10, 11,
    # 100 and 101)
    assert _ledger_part(ui._peace_text(_row(3), pv)) == []
    assert [x for x in lines if "평화협정 1" in x] == [lines[0], lines[2], lines[3], lines[4], lines[5]]


def _texts(core) -> dict:
    pv = T.view(core.state).peace
    return {r.treaty_id: ui._peace_text(r, pv) for r in pv.agreements}, pv


def test_withdrawn_agreement_1_never_shows_agreement_10(tmp_path):
    core = _on(1000)
    st = core.state
    pru, fra = _idx(st, "PRU"), _idx(st, "FRA")
    _week(core)
    for _ in range(9):  # agreements 1..9 proposed and withdrawn before entry: nothing paid, contracts void
        assert _week(core, [_terms(st)]) == []
        t = st.m44_treaty["treaties"][-1]
        assert _week(core, [TreatyActionCommand(country_id=pru, treaty_id=t["id"], action="withdraw")]) == []
        assert t["status"] == T.WITHDRAWN
    t10 = _conclude(core, _terms(st, count=3, interval=3, duration=16, weeks=4))
    assert [x["id"] for x in st.m44_treaty["treaties"]] == list(range(1, 11)) and t10["id"] == 10
    while int(st.current_week) < int(t10["entry_week"]) + 1:
        _week(core)
    for _ in range(3):
        _short_week(core, fra)  # one installment of agreement 10 in arrears
    blk = st.m44_treaty[PC.KEY]
    a10 = PC._agreement(st, 10)
    assert [c["status"] for c in a10["contracts"]] == [PC.PAID, PC.ARREARS, PC.SCHEDULED]
    paid_rows = [r for r in blk["ledger"] if r["event"] in ("PAYMENT", "LATE_PAYMENT", "GRANT")]
    assert paid_rows and {r["treaty_id"] for r in paid_rows} == {10}  # only agreement 10 ever paid
    before = (st.compute_state_hash(), copy.deepcopy(blk))

    texts, pv = _texts(core)
    assert set(texts) == set(range(1, 11))
    assert len(pv.ledger_tail) == len(pv.ledger_tail_treaty)
    for tid, text in texts.items():
        want = [x for x, t in zip(pv.ledger_tail, pv.ledger_tail_treaty) if t == tid]
        assert _ledger_part(text) == want
        assert all(f"평화협정 {tid}" in x for x in want)
    assert _ledger_part(texts[1]) == [] and _ledger_part(texts[10])  # 1: none of 10's rows; 10: its own rows
    assert [x for x in pv.ledger_tail if "평화협정 1" in x] == _ledger_part(texts[10])  # what the text match showed
    row10 = pv.row(10)
    assert (row10.paid_total, row10.arrears_total) == (1000.0, 1000.0)
    assert "미지급 채무 1,000.0" in texts[10] and "미지급 채무 0.0" in texts[1]
    # the display never touched the payments or the ledger
    assert (st.compute_state_hash(), blk) == before

    # saved and resumed: the same texts, the same unpaid debt and payment ledger
    path = save_simulation(core, tmp_path / "peace10.sav")
    raw = path.read_bytes()
    c2 = load_simulation(path, experiment=context_of(core))
    assert c2.state.compute_state_hash() == before[0]
    assert c2.state.m44_treaty[PC.KEY] == before[1]
    texts2, pv2 = _texts(c2)
    assert texts2 == texts and pv2 == pv
    for _ in range(2):  # both run on identically; agreement 1 still shows nothing of 10
        _week(core)
        _week(c2)
    assert c2.state.compute_state_hash() == st.compute_state_hash()
    texts3, _pv3 = _texts(c2)
    assert _ledger_part(texts3[1]) == [] and texts3 == _texts(core)[0]
    assert path.read_bytes() == raw
