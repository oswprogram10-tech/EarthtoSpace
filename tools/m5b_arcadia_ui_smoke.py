"""ETS-M5B-ARCADIA-R1: the "화성 보급(시험)" tab in the real window (build/m2_app.py path, real worker thread).

Country select dialog (2035, [EUR]) -> game window, paused, one week at a time -> 거점 상세 -> 거점 선택: 화성 아카디아.

  1  week 0 (route and window calendar), week 3 (cargo waiting for room, not counted as stock)
  2  save with the 저장 button at week 3 (cargo before departure AND on its last leg), play to week 14, reopen with the
     불러오기 button, play to week 14 again: same state hash, each cargo delivered once
  3  a cut-off save file: the refusal box appears and the running game and tab stay as they were
  4  week 112: on time / window closed / capacity short side by side, 8 weeks of transit apart from the waits
  5  no other region of the game shows the tab

    PowerShell: $env:ETS_M5B_ARCADIA_FLOW="1"   (the tool sets it by itself; needed only when playing by hand)
    .venv\\Scripts\\python tools/m5b_arcadia_ui_smoke.py --out <folder>
    .venv\\Scripts\\python tools/m5b_arcadia_ui_smoke.py --out <folder> --off   (switch OFF: no tab anywhere)

Saves go to a temporary folder, never to saves/. Exit code 0 = every check passed.
Results: <out>/m5b_arcadia_ui_smoke.json, screenshots <out>/*.png.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PySide6.QtGui import QFontInfo, QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import m5b_supply_ui_smoke as kit  # noqa: E402  (its window helpers: step, select, save, load)
from build.numba_cache import configure_numba_cache  # noqa: E402
from game.space import arcadia_flow as af  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402
from game.ui.theme import AEROSPACE_TELEMETRY_QSS  # noqa: E402
from smoke_1836_prussia_first_play import Run, _button, _click, _rail, _state  # noqa: E402


def _start(r: Run) -> MainWindow:
    dlg = CountrySelectDialog(scenario_path=str(ROOT / "data" / "scenario_2035.json"))
    dlg.show()
    dlg._scen_combo.setCurrentIndex(next(i for i in range(dlg._scen_combo.count())
                                         if Path(str(dlg._scen_combo.itemData(i))).name == "scenario_2035.json"))
    r.pump(0.3)
    rows = [dlg._list.item(i).text() for i in range(dlg._list.count())]
    dlg._list.setCurrentRow(next(i for i, t in enumerate(rows) if "[EUR]" in t))
    _click(_button(dlg, "캠페인 시작"))
    r.wait(lambda: dlg.result() == CountrySelectDialog.DialogCode.Accepted, 5)
    win = MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=dlg.selected_country_id,
                     start_worker=True, enable_m3=dlg.enable_m3)
    win.worker.set_paused(True)
    win.resize(1460, 900)
    win.show()
    r.wait(lambda: win.current_diff is not None, 120)
    dlg.close()
    return win


def _to(r: Run, win, week: int) -> None:
    while int(_state(win).current_week) < week:
        kit._step(r, win)


def _hash(win) -> str:
    with win.worker._core_lock:
        return win.worker._core.get_state_hash()


def _open_tab(r: Run, win) -> str:
    kit._select(r, win, af.BASE_CODE)
    win.region_inspector.arcadia_tab.bring_to_front()
    r.pump(0.2)
    return win.region_inspector.arcadia_tab.text()


def run_off(r: Run, win) -> None:
    kit._step(r, win)
    _rail(win, "거점 상세")
    kit._select(r, win, af.BASE_CODE)
    insp = win.region_inspector
    r.check("OFF: 탭 없음", insp.arcadia_tab is None and win.current_diff.arcadia is None
            and af.TAB_TITLE not in [insp._tabs.tabText(i) for i in range(insp._tabs.count())],
            f"탭 {kit._visible_tabs(insp)}", r.shot(win, "off"))


def run_on(r: Run, win, tmp: Path) -> None:
    _rail(win, "거점 상세")
    t = _open_tab(r, win)
    r.check("1a W0: 경로 1주 + 8주, 창 112주 반복", all(x in t for x in ("운송 1주", "운송 8주", "창 112주마다 반복")),
            "", r.shot(win, "w0"))
    _to(r, win, 3)
    t = _open_tab(r, win)
    waiting = {s.stage: s.count for s in win.current_diff.arcadia.stages}
    r.check("1b W3: 용량 부족으로 기다리는 화물과 운송 중 화물이 따로 보임",
            waiting[af.WAIT_CAPACITY] > 0 and waiting[af.LAST_LEG] > 0 and "아직 비축이 아님" in t, f"{waiting}",
            r.shot(win, "w3_waiting"))

    path = tmp / "arcadia_w3.sgs"
    r.check("2a 저장(버튼)", kit._save(r, win, path), path.name)
    _to(r, win, 14)
    whole, n_whole = _hash(win), win.current_diff.arcadia.totals.landed
    r.check("2b 불러오기(버튼)", kit._load(r, win, path) and int(win.current_diff.tick.week) == 3, win._lbl_status.text())
    _to(r, win, 14)
    v = win.current_diff.arcadia
    ids = [c.cargo_id for c in v.landed]
    r.check("2c 이어서 W14 = 끊김 없는 W14, 화물마다 한 번만 도착", _hash(win) == whole and len(ids) == len(set(ids))
            and v.totals.landed == n_whole, f"해시 {whole[:16]}, 도착 {v.totals.landed}건 / {n_whole}건")
    _open_tab(r, win)
    r.shot(win, "w14_reopened")

    bad = tmp / "cut.sgs"
    bad.write_bytes(path.read_bytes()[:300])
    before, core, text = _hash(win), win.worker._core, win.region_inspector.arcadia_tab.text()
    boxes: list[str] = []
    orig = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: boxes.append(str(a[2])))
    try:
        loaded = kit._load(r, win, bad)
    finally:
        QMessageBox.warning = orig
    r.check("3 잘린 저장 파일: 거절 안내, 게임과 탭 그대로", not loaded and len(boxes) == 1 and win.worker._core is core
            and _hash(win) == before and win.region_inspector.arcadia_tab.text() == text, boxes[0][:80] if boxes else "")

    _to(r, win, 112)
    t = _open_tab(r, win)
    r.check("4 W112: 제때 출발·창 닫힘·용량 부족 대조", all(af.CLASS_KO[c] in t for c in (af.ON_TIME, af.WINDOW, af.CAPACITY)),
            "", r.shot(win, "w112_contrast"))
    r.check("4a 대조표: 도착이 출발보다 많지 않음", all(t.landed <= t.count for w in win.current_diff.arcadia.windows
                                                       for _, t in w.classes), "")
    bar = win.region_inspector.arcadia_tab.verticalScrollBar()
    for k in (1, 2, 3):
        bar.setValue(bar.maximum() * k // 3)
        r.shot(win, f"w112_scroll{k}")
    tab = win.region_inspector.arcadia_tab
    font = QFontInfo(tab.widget().font())
    r.check("4b 가로로 잘리지 않음", tab.horizontalScrollBar().maximum() == 0,
            f"최소 너비 {tab.widget().minimumSizeHint().width()} / 표시 폭 {tab.viewport().width()}, "
            f"글꼴 {font.family()} {font.pixelSize()}px")

    shown = []
    for code in sorted(_state(win).region_code_to_idx):
        kit._select(r, win, code)
        if win.region_inspector.arcadia_tab.shown:
            shown.append(code)
    r.check("5 화성 아카디아에서만 탭", shown == [af.BASE_CODE], f"{shown}")
    r.check("6 기록 오류 없음", win.current_diff.arcadia.error == "", "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--off", action="store_true")
    a = ap.parse_args()
    if a.off:
        os.environ.pop(af.ENV_FLAG, None)
    else:
        os.environ[af.ENV_FLAG] = "1"
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    configure_numba_cache()  # as build/m2_app.py
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(sys.argv[:1])
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)
    r = Run(app, out, "off" if a.off else "on")
    tmp = Path(tempfile.mkdtemp(prefix="ets_m5b_arcadia_"))
    win = None
    try:
        win = _start(r)
        if a.off:
            run_off(r, win)
        else:
            run_on(r, win, tmp)
    except Exception:  # noqa: BLE001 - reported as a failed check
        r.check("예외 없음", False, traceback.format_exc()[-1500:])
    finally:
        if win is not None:
            win.close()
            r.pump(0.3)
        shutil.rmtree(tmp, ignore_errors=True)
    ok = bool(r.checks) and all(c["ok"] for c in r.checks)
    (out / "m5b_arcadia_ui_smoke.json").write_text(
        json.dumps({"ok": ok, "checks": r.checks}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
