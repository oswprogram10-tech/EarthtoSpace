"""ETS-M421BC-ENACT-PIN: an APPROVED bill is implemented only on the exact preference input pinned at proposal.

Codex (Windows, independent): propose -> final approval -> save -> resume without the 2E canon, or with another
file in its place -> the next week B06 was implemented. The pin was checked before the support determination
but not before implementation. These cases check, with synthetic profiles and temporary files only:

* approved right before the save; resumed with the 2E file missing, and (separately) with a well-formed ZIP that is
  not the approved one -> several ticks: still APPROVED (no new approval, no failure, no cost), the law and the
  treasury exactly as in the same run without the bill, one PAUSED record per reason, an honest reason in the UI;
* re-saves while paused, reloads, no duplicate records;
* the exact file back -> implemented once, without a new approval; the same law as the run that never lost it.

The 2E file is used through a copy under tmp_path (never the user's data or saves) and replaced at the same path,
without clearing caches, so a change of file in the middle of a session is seen as well.
"""

from __future__ import annotations

import io
import os
import shutil
import zipfile

import numpy as np
import pytest

from game.core import experiment_save as XS
from game.core.commands import ProposeBillCommand
from game.core.constants import LAW_SLOT_TRADE
from game.core.persistence import load_simulation, save_simulation
from game.core.state_diff import _bills_summary
from game.politics import bills as BL

from tests.test_m4_2_1bc_fix import PRU, _bill, _on, _weeks, needs_2e

LAW = "law.trade_free_trade"  # B06: a B-group law, so its support needs the 2E canon


def _events(core, bid=1):
    return [r["event"] for r in core.state.pol21["bills"]["ledger"] if int(r["bill_id"]) == bid]


def _canon_path() -> str:
    return str(BL.r2e_zip_path())


@pytest.fixture
def canon(tmp_path, monkeypatch):
    """A private copy of the approved 2E ZIP; the runner's own setting is put back afterwards."""
    original = os.environ.get(BL.ENV_R2E_ZIP)
    src = _canon_path()
    copy = tmp_path / "canon" / "E2S-R2E-STATIC-01.zip"
    copy.parent.mkdir()
    shutil.copyfile(src, copy)
    monkeypatch.setenv(BL.ENV_R2E_ZIP, str(copy))
    yield copy
    if original is None:
        monkeypatch.delenv(BL.ENV_R2E_ZIP, raising=False)
    else:
        monkeypatch.setenv(BL.ENV_R2E_ZIP, original)
    for fn in ("_pref_source_at", "_found_sha"):
        getattr(getattr(BL, fn, None), "cache_clear", lambda: None)()


def _good_bytes(canon) -> bytes:
    return canon.read_bytes()


def _other_zip_bytes(good: bytes) -> bytes:
    """A well-formed ZIP with the same members, stored uncompressed: normal test data, not the approved bytes."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good)) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zout:
        for n in sorted(zin.namelist()):
            zout.writestr(n, zin.read(n))
    data = out.getvalue()
    assert data != good
    return data


def _approved_save(tmp_path):
    """PRU (synthetic fixture), B06 free trade proposed and finally approved; saved in the approval week."""
    core = _on(tmp_path, fixture=("PRU",))
    assert BL.pref_source().name == "2E"
    _weeks(core, 1, [ProposeBillCommand(country_id=PRU, law_id=LAW)])
    for _ in range(12):
        if _bill(core)["stage"] == BL.APPROVED:
            break
        _weeks(core, 1)
    b = _bill(core)
    assert b["stage"] == BL.APPROVED and b["pref"]["name"] == "2E" and b["paused"] == ""
    assert b["last_support"]["outcome"] == BL.SUPPORTED
    path = save_simulation(core, tmp_path / "approved.sav")
    return core, path


def _load(core, path):
    return load_simulation(path, experiment=XS.context_of(core))


def _frozen(core) -> dict:
    b = _bill(core)
    return {"stage": b["stage"], "stage_week": b["stage_week"], "failures": b["failures"], "cost": b["cost"],
            "round": b["round"], "authority": b["authority"], "last_support": b["last_support"],
            "law": int(core.state.country_laws[PRU, LAW_SLOT_TRADE]),
            "approvals": _events(core).count("FINAL_APPROVAL")}


def _without_bill(core, path, weeks):
    """The same save with the bill taken out of play (test-only, money-neutral): what the world does by itself."""
    ctl = _load(core, path)
    _bill(ctl)["stage"] = BL.WITHDRAWN
    _weeks(ctl, weeks)
    return ctl


def _assert_held(c, before, reason, ctl):
    b = _bill(c)
    assert b["stage"] == BL.APPROVED and b["paused"] == reason
    now = _frozen(c)
    for k in ("stage", "stage_week", "failures", "cost", "round", "authority", "last_support", "law", "approvals"):
        assert now[k] == before[k], k
    assert "IMPLEMENTED" not in _events(c) and "FAILED" not in _events(c)
    assert np.array_equal(c.state.country_laws, ctl.state.country_laws)
    assert np.array_equal(c.state.country_treasury, ctl.state.country_treasury)
    text = _bills_summary(c.state, PRU).active_text
    assert "시행 멈춤(최종 승인은 그대로, 재승인 없음)" in text and BL.REASON_KO[reason] in text


@needs_2e
@pytest.mark.parametrize("kind", ["missing", "other_file"])
def test_approved_bill_waits_for_its_pinned_canon(tmp_path, canon, kind):
    good = _good_bytes(canon)
    core, path = _approved_save(tmp_path)
    ref = _load(core, path)
    _weeks(ref, 1)
    assert _bill(ref)["stage"] == BL.IMPLEMENTED  # the run that never lost the input
    law_ref = int(ref.state.country_laws[PRU, LAW_SLOT_TRADE])
    before = _frozen(_load(core, path))
    assert law_ref != before["law"]

    if kind == "missing":
        canon.unlink()
        reason, found = "PREF_SOURCE_MISSING", "파일 없음"
    else:
        canon.write_bytes(_other_zip_bytes(good))
        reason, found = "PREF_SOURCE_CHANGED", "다른 파일 SHA-256"
    assert BL.pref_source().name == "A_r6"

    c = _load(core, path)
    _weeks(c, 4)
    _assert_held(c, before, reason, _without_bill(core, path, 4))
    paused = [r for r in c.state.pol21["bills"]["ledger"] if r["event"] == "PAUSED"]
    assert len(paused) == 1 and paused[0]["detail"]["stage"] == BL.APPROVED
    assert paused[0]["detail"]["step"] == "implement" and paused[0]["detail"]["found"].startswith(found)
    assert found in _bills_summary(c.state, PRU).active_text

    # re-save while held, reload, more ticks: the same hold, no second record
    p2 = save_simulation(c, tmp_path / "held.sav")
    c2 = _load(c, p2)
    _weeks(c2, 3)
    _assert_held(c2, before, reason, _without_bill(core, path, 7))
    assert _events(c2).count("PAUSED") == 1

    # the exact file back (same path, no cache clearing): implemented once, without a new approval
    canon.write_bytes(good)
    _weeks(c2, 1)
    b = _bill(c2)
    assert b["stage"] == BL.IMPLEMENTED and b["paused"] == "" and b["result"] == "시행"
    assert int(c2.state.country_laws[PRU, LAW_SLOT_TRADE]) == law_ref
    ev = _events(c2)
    assert ev.count("FINAL_APPROVAL") == 1 and ev.count("IMPLEMENTED") == 1 and ev.count("RESUMED") == 1
    assert ev.index("PAUSED") < ev.index("RESUMED") < ev.index("IMPLEMENTED")
    assert _bill(c2)["failures"] == before["failures"] and _bill(c2)["cost"] == before["cost"]
    _weeks(c2, 3)
    assert _events(c2).count("IMPLEMENTED") == 1
    assert int(c2.state.country_laws[PRU, LAW_SLOT_TRADE]) == law_ref


@needs_2e
def test_missing_then_other_file_then_exact_file(tmp_path, canon):
    """Both kinds in one session, with saves in between: one record per change of reason, then one implementation."""
    good = _good_bytes(canon)
    core, path = _approved_save(tmp_path)
    before = _frozen(_load(core, path))

    canon.unlink()
    c = _load(core, path)
    _weeks(c, 2)
    assert _bill(c)["paused"] == "PREF_SOURCE_MISSING"
    c = _load(c, save_simulation(c, tmp_path / "a.sav"))
    _weeks(c, 2)

    canon.write_bytes(_other_zip_bytes(good))
    _weeks(c, 2)
    assert _bill(c)["paused"] == "PREF_SOURCE_CHANGED"
    c = _load(c, save_simulation(c, tmp_path / "b.sav"))
    _weeks(c, 2)
    _assert_held(c, before, "PREF_SOURCE_CHANGED", _without_bill(core, path, 8))
    reasons = [r["detail"]["reason"] for r in c.state.pol21["bills"]["ledger"] if r["event"] == "PAUSED"]
    assert reasons == ["PREF_SOURCE_MISSING", "PREF_SOURCE_CHANGED"]
    assert BL.errors(c.state) == []

    canon.write_bytes(good)
    _weeks(c, 2)
    ev = _events(c)
    assert _bill(c)["stage"] == BL.IMPLEMENTED
    assert ev.count("FINAL_APPROVAL") == 1 and ev.count("IMPLEMENTED") == 1 and ev.count("RESUMED") == 1
    assert ev.count("DELIBERATION_START") == _events(_load(core, path)).count("DELIBERATION_START")


@needs_2e
def test_pin_with_another_hash_holds_an_approved_bill(tmp_path, canon):
    """A pin that names a different 2E hash (the canon is present and correct): held as CHANGED, never implemented."""
    core, path = _approved_save(tmp_path)
    c = _load(core, path)
    before = _frozen(c)
    _bill(c)["pref"] = {"name": "2E", "sha256": "f" * 64}
    _weeks(c, 3)
    b = _bill(c)
    assert b["stage"] == BL.APPROVED and b["paused"] == "PREF_SOURCE_CHANGED"
    assert int(c.state.country_laws[PRU, LAW_SLOT_TRADE]) == before["law"]
    assert _events(c).count("PAUSED") == 1


@needs_2e
def test_uninterrupted_flow_is_unchanged(tmp_path, canon):
    """With the input in place the ledger is exactly the 2.1C flow (no PAUSED/RESUMED), implemented the next week."""
    core, _path = _approved_save(tmp_path)
    wk = int(_bill(core)["stage_week"])
    _weeks(core, 1)
    b = _bill(core)
    assert b["stage"] == BL.IMPLEMENTED and int(b["stage_week"]) == wk + 1
    ev = _events(core)
    assert "PAUSED" not in ev and "RESUMED" not in ev
    assert ev[-4:] == ["IG_SUPPORT", "AWAITING_APPROVAL", "FINAL_APPROVAL", "IMPLEMENTED"]


@needs_2e
def test_main_window_holds_approved_bill_and_shows_why(tmp_path, canon, monkeypatch):
    """Through the window the player uses: propose in the politics panel, save right after the final approval,
    load the save with the canon missing, play weeks, see the reason in the panel; put the file back -> once."""
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from tests.test_m4_2_1bc_fix import _profile

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_POL21_EXPERIMENT", "1")
    monkeypatch.setenv("ETS_POL21_PROFILE", _profile(tmp_path, fixture=("PRU",)))
    from game.ui.main_window import MainWindow

    good = _good_bytes(canon)
    w = MainWindow("data/scenario_1836.json", player_country_id=PRU, start_worker=False)
    try:
        worker, panel = w.worker, w.politics_panel
        panel.update_state(worker._execute_one_week(True, 1, PRU))
        panel._bill_combo.setCurrentIndex(panel._bill_combo.findData(LAW))
        sent = []
        panel.command_emitted.connect(sent.append)
        panel._on_propose_bill()
        worker.enqueue_command(sent[0])
        for _ in range(12):
            panel.update_state(worker._execute_one_week(True, 1, PRU))
            if _bill(worker._core)["stage"] == BL.APPROVED:
                break
        assert _bill(worker._core)["stage"] == BL.APPROVED
        law0 = int(worker._core.state.country_laws[PRU, LAW_SLOT_TRADE])
        with worker._core_lock:  # what the worker's save request does
            worker._core.set_player_country(PRU)
            path = save_simulation(worker._core, tmp_path / "ui_approved.sav")

        canon.unlink()
        assert worker._try_load(str(path), PRU, 1) == PRU
        for _ in range(3):
            panel.update_state(worker._execute_one_week(True, 1, PRU))
        text = panel._bill_status_lbl.text()
        assert "시행 멈춤(최종 승인은 그대로, 재승인 없음)" in text and "파일 없음" in text
        assert int(worker._core.state.country_laws[PRU, LAW_SLOT_TRADE]) == law0
        assert _events(worker._core).count("PAUSED") == 1

        canon.write_bytes(good)
        for _ in range(2):
            panel.update_state(worker._execute_one_week(True, 1, PRU))
        ev = _events(worker._core)
        assert ev.count("FINAL_APPROVAL") == 1 and ev.count("IMPLEMENTED") == 1
        assert int(worker._core.state.country_laws[PRU, LAW_SLOT_TRADE]) != law0
        assert "시행 멈춤" not in panel._bill_status_lbl.text()
    finally:
        w.close()
