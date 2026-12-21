"""ETS-M46-R2-23: fixes #1-#3 of the M4-6 closeout candidate (review only; nothing here is a default).

#2 A resource-pilot save of other resource data is refused by the unchanged hash check with one guidance text for
   the player; the running game and the file stay as they were; normal and new-data saves load and resume; other
   refusals keep their own text.
#3 The resource tab shows no evidence, source or research note (name, resource, status and amount stay); the
   Goodna-Ipswich evidence is corrected in the data only (status and amount unchanged).
#1 The resource tab's label takes its full height at once on every text change (1 -> 2 -> 1 deposits, long and
   multi-line labels) and a small tab scrolls to its last line.
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import m46_1836_closeout as co  # noqa: E402
import m46_1836_closeout_r2_23 as r2  # noqa: E402

from game.history import resource_discovery as rd  # noqa: E402

GUIDANCE = "현재 버전의 자원 데이터와 맞지 않는 저장입니다. 저장할 때 사용한 이전 빌드에서 열거나 새 게임을 시작하세요"
MORETON, VDL = "hist1836.GBR_MORETON_BAY", "hist1836.GBR_VAN_DIEMENS_LAND"


def _data() -> dict:
    return json.loads((ROOT / co.RESOURCE_OUT).read_text(encoding="utf-8"))


def _goodna(data: dict) -> dict:
    (row,) = [r for r in data["deposits"] if r["deposit_id"] == r2.GOODNA]
    return row


# ------------------------------------------------------------------ #2 the guidance, only for the data mismatch

def test_guidance_text_is_the_producers_text_exactly():
    assert rd.MSG_DATA_MISMATCH == GUIDANCE


def _env(sha: str, ctx_sha: str):
    from types import SimpleNamespace

    ctx = SimpleNamespace(opt_in=True, kind=rd.CONTEXT_KIND, scenario_id="scenario_1836", geo_map_id="g",
                          data_sha256=ctx_sha)
    env = {"__save_format__": rd.EXPERIMENT_SAVE_FORMAT, "__experiment__": rd.EXPERIMENT_TAG,
           "__experiment_version__": rd.EXPERIMENT_VERSION, "base_format": rd.BASE_FORMAT,
           "scenario_id": "scenario_1836", "geo_map_id": "g", "data_sha256": sha,
           "player": {"uid": 1, "code": "GBR"}, "state": {}}
    return env, ctx


def test_unwrap_keeps_the_hash_check_and_only_the_mismatch_gets_the_guidance():
    from game.core.persistence import SaveLoadError

    a, b = "a" * 64, "b" * 64
    env, ctx = _env(a, b)
    with pytest.raises(SaveLoadError) as ei:
        rd.unwrap(env, ctx)
    assert str(ei.value) == GUIDANCE and ei.value.kind == rd.DATA_MISMATCH_KIND
    assert (ei.value.saved_data_sha256, ei.value.current_data_sha256) == (a, b)
    # equal hashes pass the hash check (and stop at the next, unrelated check with its own text)
    env, ctx = _env(b, b)
    with pytest.raises(SaveLoadError) as ei:
        rd.unwrap(env, ctx)
    assert str(ei.value) != GUIDANCE and getattr(ei.value, "kind", None) is None
    # a broken hash record, another scenario, no opt-in: each keeps its own text
    for change, ctx_change in ((("data_sha256", "x"), None), (("data_sha256", 5), None),
                               (("scenario_id", "scenario_2035"), None), (None, ("opt_in", False))):
        env, ctx = _env(a, b)
        if change:
            env[change[0]] = change[1]
        if ctx_change:
            setattr(ctx, *ctx_change)
        with pytest.raises(SaveLoadError) as ei:
            rd.unwrap(env, ctx)
        assert str(ei.value) != GUIDANCE and getattr(ei.value, "kind", None) is None


def test_r1_data_is_rebuilt_exactly_and_differs_only_in_goodnas_evidence_and_the_note():
    old, new = r2.r1_data(), _data()
    assert rd.data_sha256(old) == r2.R1_DATA_SHA256 != rd.data_sha256(new)
    a, b = copy.deepcopy(old), copy.deepcopy(new)
    for d in (a, b):
        d.pop("note")
        _goodna(d)["evidence"].pop("source")
    assert a == b  # every other row and field (status, amount, parts) is the same


def test_save_guidance_end_to_end_through_the_games_load(tmp_path):
    """Short resume (8 weeks) of the tool's check; the report runs it to 52 weeks for 3 seeds with and without AI."""
    pytest.importorskip("PySide6")
    r = r2.save_guidance(seed=1000, resume_to=8, workdir=tmp_path)
    o = r["old_data_save"]
    assert o["message"] == GUIDANCE and not o["loaded"] and o["error_kind"] == rd.DATA_MISMATCH_KIND
    assert o["same_core"] and o["state_unchanged"] and o["file_unchanged"]
    assert o["saved_data_sha256"] == r2.R1_DATA_SHA256 != o["current_data_sha256"]
    for k in ("new_data_save", "normal_save"):
        assert r[k]["loaded"] and r[k]["resumed_equal"] and r[k]["message"] is None and r[k]["file_unchanged"]
    assert r["new_data_save"]["player_restored"]
    assert set(r["other_refusals"]) == {"no_opt_in_session", "damaged_bytes", "other_scenario", "bad_hash_record",
                                        "defs_differ_same_hash", "old_hash_trailing_newline",
                                        "new_hash_trailing_newline", "scenario_id_trailing_newline"}
    for k in ("old_hash_trailing_newline", "new_hash_trailing_newline", "scenario_id_trailing_newline"):
        assert "(손상)" in r["other_refusals"][k]["message"]  # damage, never the older-version guidance
    for v in r["other_refusals"].values():
        assert not v["loaded"] and v["message"] and v["message"] != GUIDANCE
        assert v["same_core"] and v["state_unchanged"] and v["file_unchanged"]
    assert r["ok"]


def _window(monkeypatch, data: Path | None = None):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    monkeypatch.setenv("ETS_M46_RESOURCE_DISCOVERY", "1")
    monkeypatch.setenv("ETS_M46_RESOURCE_DATA", str(data or (ROOT / co.RESOURCE_OUT)))
    from game.ui.main_window import MainWindow

    scen, _ = co.variant_files(r2.VARIANT)
    return MainWindow(str(scen), player_country_id=3, start_worker=False)


def test_game_window_shows_the_guidance_and_keeps_the_game(monkeypatch, tmp_path):
    from game.core import persistence
    from game.ui import main_window as mw

    old = r2.write_r1_data(tmp_path / "r1.json")
    a = r2._core(old, 1000)
    a.set_player_country(3)
    a.step_week()
    save = Path(persistence.save_simulation(a, tmp_path / "r1_data.sgs"))
    raw = save.read_bytes()
    win = _window(monkeypatch)
    shown, status = [], []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *args: shown.append(args[1:3]))
    win.worker.status_message.connect(status.append)
    core = win.worker._core
    h = core.state.compute_state_hash()
    assert win.worker._try_load(str(save), 3, 1) is None
    assert len(shown) == 1 and shown[0][0] == "불러오기 실패"
    assert GUIDANCE in shown[0][1] and "현재 게임은 그대로 유지됩니다" in shown[0][1] and "해시" not in shown[0][1]
    assert any(GUIDANCE in s for s in status)
    assert win.worker._core is core and core.state.compute_state_hash() == h and save.read_bytes() == raw
    # another refusal (a cut file) is shown with its own text, not the guidance
    cut = tmp_path / "cut.sgs"
    cut.write_bytes(raw[: len(raw) // 2])
    assert win.worker._try_load(str(cut), 3, 1) is None
    assert len(shown) == 2 and GUIDANCE not in shown[1][1] and win.worker._core is core
    win.close()


@pytest.mark.parametrize("pad", ["\n", "\r\n", "\r", " ", "\t", "\x00"])
@pytest.mark.parametrize("where", ["end", "start"])
def test_a_padded_data_hash_is_damage_not_an_older_version(pad, where):
    """R2-23 follow-up: ``re`` "$" also matches before a trailing newline, so "<64 hex>\\n" used to pass the format
    check and get the older-version guidance. Now only exactly 64 lowercase hex digits are a data version."""
    from game.core.persistence import SaveLoadError

    old, cur = "a" * 64, "b" * 64
    for saved in (old, cur):  # another version's hash, and even this run's own hash, padded
        env, ctx = _env(saved + pad if where == "end" else pad + saved, cur)
        with pytest.raises(SaveLoadError) as ei:
            rd.unwrap(env, ctx)
        assert str(ei.value) == "자원 발견 시험판 저장의 자료 해시 기록이 올바르지 않습니다(손상)"
        assert getattr(ei.value, "kind", None) is None and GUIDANCE not in str(ei.value)
    for bad in ("A" * 64, "a" * 63, "a" * 65, "g" * 64, "", None, 7, ["a" * 64]):
        env, ctx = _env(bad, cur)
        with pytest.raises(SaveLoadError) as ei:
            rd.unwrap(env, ctx)
        assert "(손상)" in str(ei.value) and getattr(ei.value, "kind", None) is None
    env, ctx = _env(old, cur)  # the well-formed older version keeps the guidance
    with pytest.raises(SaveLoadError) as ei:
        rd.unwrap(env, ctx)
    assert str(ei.value) == GUIDANCE and ei.value.kind == rd.DATA_MISMATCH_KIND


@pytest.mark.parametrize("key", ["scenario_id", "geo_map_id"])
def test_a_padded_scenario_or_map_identifier_is_damage(key):
    from game.core.persistence import SaveLoadError

    for pad in ("\n", " ", "\r\n"):
        env, ctx = _env("a" * 64, "b" * 64)
        env[key] = env[key] + pad
        with pytest.raises(SaveLoadError) as ei:
            rd.unwrap(env, ctx)
        assert str(ei.value) == f"자원 발견 시험판 저장의 식별값 기록({key})이 올바르지 않습니다(손상)"
        assert getattr(ei.value, "kind", None) is None


def test_game_window_padded_hash_shows_damage_and_keeps_game_and_file(monkeypatch, tmp_path):
    from game.core import persistence
    from game.ui import main_window as mw

    old = r2.write_r1_data(tmp_path / "r1.json")
    a = r2._core(old, 1000)
    a.set_player_country(3)
    a.step_week()
    src = Path(persistence.save_simulation(a, tmp_path / "r1_data.sgs"))
    save = r2._rewrite(src, tmp_path / "padded.sgs", lambda e: e.__setitem__("data_sha256", e["data_sha256"] + "\n"))
    raw = save.read_bytes()
    win = _window(monkeypatch)
    shown = []
    monkeypatch.setattr(mw.QMessageBox, "warning", lambda *args: shown.append(args[1:3]))
    core = win.worker._core
    h, week = core.state.compute_state_hash(), int(core.state.current_week)
    assert win.worker._try_load(str(save), 3, 1) is None
    assert len(shown) == 1 and "자료 해시 기록이 올바르지 않습니다(손상)" in shown[0][1] and GUIDANCE not in shown[0][1]
    assert win.worker._core is core and core.state.compute_state_hash() == h and int(core.state.current_week) == week
    assert save.read_bytes() == raw
    assert win.worker._try_load(str(src), 3, 1) is None and GUIDANCE in shown[1][1]  # unpadded: the guidance
    win.close()


# ------------------------------------------------------------------ #3 the tab shows no evidence; Goodna corrected

def test_goodna_evidence_is_corrected_in_the_records_only():
    row = _goodna(_data())
    src = row["evidence"]["source"]
    assert "1825년 노두 관찰" in src and "1843년 구드나" in src and "1850년대 초" in src and "입스위치 탄전" in src
    assert "1824~25" not in src and "1824년이라는 연도는 확인되지 않아" in src
    assert row["status"] == rd.KNOWN and row["amount"] is None and row["amount_unit"] is None
    assert row["parts"] == [{"state_uid": 37335339, "state_code": MORETON, "share": 1.0}]
    ev = json.loads((ROOT / co.EVIDENCE["resources"]).read_text(encoding="utf-8"))
    (e,) = [x for x in ev["add"] if x["deposit_id"] == r2.GOODNA]
    assert e["source_summary"] == src and "1824" in e["correction_r2_23"] and e["status"] == rd.KNOWN
    assert not co.check(ROOT)  # the candidate files are a fresh build of the corrected evidence


def _all_shown(win):
    """(text, lines) of every state the view has deposits for: play states by row, read-only states by UID."""
    from game.ui.main_window import MapDetail

    insp = win.region_inspector
    v = insp._diff.resources
    for r, lines in sorted(v.by_region.items()):
        insp.set_selected_region(r)
        yield insp.resources_text(), lines
    for uid, lines in sorted(v.by_state_uid.items()):
        insp.show_map_detail(MapDetail(uid, "state", "주", ("<b>주</b>",)))
        yield insp.resources_text(), lines


@pytest.mark.parametrize("data", ["closeout", "official"])
def test_tab_shows_name_resource_status_amount_and_no_evidence(monkeypatch, data):
    win = _window(monkeypatch, None if data == "closeout" else ROOT / co.RESOURCE_REL)
    n = 0
    for text, lines in _all_shown(win):
        assert lines
        for ln in lines:
            n += 1
            assert ln.source  # the evidence is still in the data the view carries
            assert ln.name in text and ln.resource in text and ln.status_text in text
            assert ("매장량 미상" in text) if ln.amount is None else (f"{ln.amount:,}" in text)
            assert ln.source not in text
            for ref_part in ln.source.split("·")[:1] + ln.source.split(":")[:1]:
                if len(ref_part) > 12:
                    assert ref_part not in text
        for word in ("근거", "출처", "http", "조사", "1824", "1843"):
            assert word not in text
    assert n >= (14 if data == "closeout" else 12) - 1  # every shown deposit (Oignies starts hidden)
    win.close()


# ------------------------------------------------------------------ #1 the tab keeps every deposit readable

def _bare(width: int, height: int):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

    from game.ui.wrap_fit import WrappedLabelFit

    QApplication.instance() or QApplication([])
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lbl = QLabel("")
    lbl.setWordWrap(True)
    lay.addWidget(lbl)
    lay.addStretch(1)
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.Shape.NoFrame)
    sc.setWidget(inner)
    sc.resize(width, height)
    sc.show()
    QApplication.processEvents()
    return sc, lbl, WrappedLabelFit(sc, lbl)


def _ok(sc, lbl, fit) -> bool:
    bottom = lbl.geometry().bottom() + 1 + sc.widget().layout().contentsMargins().bottom()
    return lbl.height() >= fit.needed_height_now() > 0 and \
        sc.verticalScrollBar().maximum() + sc.viewport().height() >= bottom


def test_wrapped_label_takes_its_height_at_once_on_every_text_change():
    """No queued event is processed between the change and the check: the fit is synchronous."""
    one = "<b>구드나–입스위치 노두 석탄</b> — 석탄 · 알려짐·미개발 · 매장량 미상"
    two = one + "<br>" + "<b>사우스케이프·사우스이스트케이프 석탄</b> — 석탄 · 알려짐·미개발 · 매장량 미상"
    long = "<br>".join(f"<b>{'아주 긴 광상 이름 ' * 8}{i}</b> — 석탄 · 생산 중(추정 지속 · 현재 산출량 보장 없음) · 매장량 미상"
                       for i in range(8))
    for w, h in ((400, 600), (300, 120), (220, 90)):
        sc, lbl, fit = _bare(w, h)
        heights = []
        for text in (one, two, one, long, one, long, two):
            lbl.setText(text)
            fit.fit()
            assert _ok(sc, lbl, fit), (w, h, text[:20], lbl.height(), fit.needed_height_now())
            heights.append(lbl.height())
        assert heights[0] == heights[2] == heights[4] < heights[1] < heights[3] == heights[5]  # shrinks back too
        sc.close()


def test_wrapped_label_follows_a_narrower_tab():
    from PySide6.QtWidgets import QApplication

    sc, lbl, fit = _bare(500, 150)
    lbl.setText("<br>".join(f"<b>광상 {i}</b> — 석탄 · 알려짐·미개발 · 매장량 미상 " * 3 for i in range(4)))
    fit.fit()
    wide = lbl.height()
    sc.resize(200, 150)  # the window or splitter narrows the tab: more wrapped lines
    QApplication.processEvents()
    assert lbl.height() > wide and _ok(sc, lbl, fit)
    sc.close()


@pytest.mark.parametrize("long_lines", [False, True])
def test_resource_tab_round_trip_1_2_1_is_readable_in_the_game_window(monkeypatch, long_lines):
    monkeypatch.setenv("ETS_M46_RESOURCE_DISCOVERY", "1")  # the check sets both; restored after the test
    monkeypatch.setenv("ETS_M46_RESOURCE_DATA", str(ROOT / co.RESOURCE_OUT))
    rows = r2.tab_check((0, 200, 150), long_lines=long_lines, process_events=0)
    assert [r["state"] for r in rows] == [MORETON, VDL, MORETON] * 3
    for r in rows:
        assert r["full_height"] and r["last_line_reachable"], r
        assert r["label_height"] == r["needed"]
    for i in range(0, 9, 3):  # 1 -> 2 -> 1: grows, then shrinks back to the same height
        assert rows[i]["label_height"] < rows[i + 1]["label_height"]
        assert rows[i + 2]["label_height"] == rows[i]["label_height"] or rows[i]["label_width"] != rows[i + 2][
            "label_width"]
    if long_lines:
        assert any(r["scroll_max"] > 0 for r in rows if r["tab_height"] == 150)  # the small tab scrolls
