"""ETS-M44-CIVIL-FIX through the real game entry point (MainWindow + worker, offscreen Qt): the civil tab refuses an
agreement over a pending amendment with the engine's own reason, shows an agreement in force with its expiry week
(kept when its movement declines) and shows interest groups as for / against / no position. Profile SYNTHETIC."""

from __future__ import annotations

import json
import os

import pytest

from game.core.commands import RespondMovementCommand
from game.core.constants import PROF_NAME_BY_ID
from game.politics import civil_transition as CT

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
FRA = 2
LIB, NAT = "ideo.classical_liberalism", "ideo.nationalism"


def _window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    prof = {"pol21_profile": 1, "note": "SYNTHETIC test profile, not historical data", "available": {"FRA": [LIB, NAT]},
            "initial_share": [{"country": "FRA", "profession": p, "shares": {LIB: 0.45, NAT: 0.40}}
                              for p in PROF_NAME_BY_ID]}
    path = tmp_path / "p.json"
    path.write_text(json.dumps(prof), encoding="utf-8")
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    monkeypatch.setenv("ETS_POL21_PROFILE", str(path))
    monkeypatch.setenv("ETS_M44_CIVIL_TRANSITION", "1")
    from game.ui.main_window import MainWindow

    return MainWindow("data/scenario_1836.json", player_country_id=FRA, start_worker=False)


def _latest(core, ideology) -> dict:
    return [m for m in core.state.pol21["civil"]["movements"] if m["ideology"] == ideology][-1]


def test_conflict_reason_agreement_line_and_stance_groups_in_the_window(tmp_path, monkeypatch):
    w = _window(tmp_path, monkeypatch)
    try:
        worker, panel = w.worker, w.politics_panel
        pick = None
        for _ in range(90):
            diff = worker._execute_one_week(True, 1, FRA)
            core = worker._core
            ml, mn = _latest(core, LIB), _latest(core, NAT)
            if ml["status"] == CT.ORGANIZED and mn["status"] == CT.ORGANIZED and ml["awaiting"] and mn["awaiting"]:
                nat = {cl["category"] for cl in mn["package"]}
                v = core.create_snapshot().civil
                pick = next((k for (m, k), code in sorted(v.subset_codes.items())
                             if m == ml["id"] and code == CT.OK and set(k) & nat), None)
                if pick:
                    break
        assert pick, "both movements organised and awaiting, with an amendment touching the nationalist demand"
        worker.enqueue_command(RespondMovementCommand(country_id=FRA, movement_id=ml["id"], response="AMENDMENT",
                                                      categories=pick))
        diff = worker._execute_one_week(True, 1, FRA)
        panel.update_state(diff)
        assert panel._civil_combo.count() == 2
        panel._civil_combo.setCurrentIndex(panel._civil_combo.findData(mn["id"]))
        btn = panel._civil_btns
        assert not btn[CT.AGREE].isEnabled()
        assert CT.REASON_KO["AMENDMENT_CONFLICT"] in panel._civil_reason_lbl.text()
        assert "이해집단 — 찬성:" in panel._civil_detail_lbl.text() and "입장 없음" in panel._civil_detail_lbl.text()
        while worker._core.state.pol21["civil"]["amendments"][0]["stage"] in CT.AMENDMENT_ACTIVE:
            diff = worker._execute_one_week(True, 1, FRA)
        assert worker._core.state.pol21["civil"]["agreements"] == []  # nothing was agreed while it was pending
        for _ in range(30):  # the nationalists' next round: now the agreement is allowed
            panel.update_state(diff)
            mn = _latest(worker._core, NAT)
            if mn["awaiting"] and worker._core.create_snapshot().civil.codes[(mn["id"], CT.AGREE)] == CT.OK:
                break
            diff = worker._execute_one_week(True, 1, FRA)
        panel._civil_combo.setCurrentIndex(panel._civil_combo.findData(mn["id"]))
        assert btn[CT.AGREE].isEnabled()
        sent = []
        panel.command_emitted.connect(sent.append)
        btn[CT.AGREE].click()
        assert sent == [RespondMovementCommand(country_id=FRA, movement_id=mn["id"], response="AGREEMENT")]
        worker.enqueue_command(sent[0])
        diff = worker._execute_one_week(True, 1, FRA)
        panel.update_state(diff)
        g = worker._core.state.pol21["civil"]["agreements"][0]
        txt = panel._civil_amend_lbl.text()
        assert f"한시 합의 #{g['id']}" in txt and f"{g['until']}주 만료" in txt and "만료 주까지 유지" in txt
    finally:
        w.close()


def test_interest_groups_all_against_and_no_position_are_listed_apart():
    pytest.importorskip("PySide6")
    from game.ui.panels.politics_panel import _civil_ig_text

    rows = [{"ig": "ig_a", "w": 0.6, "s": -1.0}, {"ig": "ig_b", "w": 0.2, "s": None}]
    txt = _civil_ig_text({"rows": rows}, {"participating_igs": []})
    assert "찬성: 없음" in txt and "반대: a 60%" in txt and "입장 없음·찬반 상쇄: b 20%" in txt
    txt0 = _civil_ig_text({"rows": [{"ig": "ig_a", "w": 0.6, "s": None}]}, {"participating_igs": []})
    assert "반대: 없음" in txt0 and "입장 없음·찬반 상쇄: a 60%" in txt0
