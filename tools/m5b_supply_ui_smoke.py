"""ETS-M5B-SHACKLETON-SUPPLY-R1: the read-only Shackleton supply tab in the real window (build/m2_app.py path).

Country select dialog (2035, [USA]) -> MainWindow with the real worker thread (paused, one week at a time) -> 거점 상세
-> 거점 선택 combo: 달 남극 섀클턴 기지 -> the "보급(시험)" tab. Parts:

  A  normal 2035 game (no synthetic change): week 0 (no basis), week 1 (next known arrival, same-week ambiguity),
     week 2 (the real receipt in the ledger and the stock), save with the 저장 button, two more weeks, reopen with the
     불러오기 button: the tab shows the saved week again (stock, receipts, no estimate until a week is played), and
     the reopened game runs on exactly as the uninterrupted one (state hash).
  B  SYNTHETIC late arrival (tools/m5b_supply_synthetic.py late_arrival, opened with 불러오기): caution, zero, actual
     depletion, then the real receipt.
  C  Earth (Kennedy) and other bodies (Tranquillitatis, Mars, LEO hub): no supply tab, the visible tabs are the base ones.
  D  a display error in the worker's diff build (supply_view made to raise for one week): the tab says so, the game
     keeps running.

    set ETS_M5B_SUPPLY_PANEL=1  (PowerShell: $env:ETS_M5B_SUPPLY_PANEL="1")
    .venv\\Scripts\\python tools/m5b_supply_ui_smoke.py --out <folder>
    .venv\\Scripts\\python tools/m5b_supply_ui_smoke.py --out <folder> --off   (switch OFF: no tab anywhere)

Saves go to an isolated temporary folder, never to saves/. Exit code 0 = every check passed.
Results: <out>/m5b_supply_ui_smoke.json, screenshots <out>/*.png.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PySide6.QtGui import QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

import m5b_supply_synthetic as syn  # noqa: E402
from build.numba_cache import configure_numba_cache  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402
from game.space import supply_readiness as sr  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402
from game.ui.theme import AEROSPACE_TELEMETRY_QSS  # noqa: E402
from smoke_1836_prussia_first_play import Run, _button, _click, _rail, _state  # noqa: E402

BASE_TABS = ["개요", "건물·PM", "팝·SoL", "지역재화", "물류"]


def _start(r: Run) -> MainWindow:
    dlg = CountrySelectDialog(scenario_path=str(ROOT / "data" / "scenario_2035.json"))
    dlg.show()
    idx = next(i for i in range(dlg._scen_combo.count())
               if Path(str(dlg._scen_combo.itemData(i))).name == "scenario_2035.json")
    dlg._scen_combo.setCurrentIndex(idx)
    r.pump(0.3)
    rows = [dlg._list.item(i).text() for i in range(dlg._list.count())]
    pick = next(i for i, t in enumerate(rows) if "[USA]" in t)
    dlg._list.setCurrentRow(pick)
    _click(_button(dlg, "캠페인 시작"))
    r.wait(lambda: dlg.result() == CountrySelectDialog.DialogCode.Accepted, 5)
    win = MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=dlg.selected_country_id,
                     start_worker=True, enable_m3=dlg.enable_m3)
    win.worker.set_paused(True)
    win.resize(1460, 900)
    win.show()
    r.wait(lambda: win.current_diff is not None, 120)
    r.check("0 국가 선택(2035 [USA]) → 게임 창", "[USA]" in rows[pick], f"국가 번호 {dlg.selected_country_id}")
    dlg.close()
    return win


def _step(r: Run, win) -> None:
    w0 = int(_state(win).current_week)
    win.worker.request_step_once()
    r.wait(lambda: int(_state(win).current_week) > w0, 120)
    r.wait(lambda: win.current_diff is not None and int(win.current_diff.tick.week) > w0, 10)
    r.pump(0.15)


def _select(r: Run, win, code: str) -> int:
    """Pick the region with the 거점 선택 combo, as a player does."""
    insp = win.region_inspector
    rid = int(_state(win).region_code_to_idx[code])
    combo = insp._region_combo
    combo.setCurrentIndex(next(i for i in range(combo.count()) if int(combo.itemData(i)) == rid))
    r.pump(0.2)
    return rid


def _visible_tabs(insp) -> list[str]:
    t = insp._tabs
    return [t.tabText(i) for i in range(t.count()) if t.isTabVisible(i)]


def _load(r: Run, win, path: Path) -> bool:
    orig = QFileDialog.getOpenFileName
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(path), "Solaris Save (*.sgs)"))
    try:
        win._lbl_status.setText("")
        _click(_button(win, "불러오기"))
        r.wait(lambda: "불러오기" in win._lbl_status.text() or "실패" in win._lbl_status.text(), 120)
        r.pump(0.5)
        return "불러오기 완료" in win._lbl_status.text()
    finally:
        QFileDialog.getOpenFileName = orig


def _save(r: Run, win, path: Path) -> bool:
    orig = QFileDialog.getSaveFileName
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(path), "Solaris Save (*.sgs)"))
    try:
        win._lbl_status.setText("")
        _click(_button(win, "저장"))
        r.wait(lambda: "저장" in win._lbl_status.text(), 60)
        return path.is_file() and "저장 완료" in win._lbl_status.text()
    finally:
        QFileDialog.getSaveFileName = orig


def part_off(r: Run, win) -> None:
    insp = win.region_inspector
    _rail(win, "거점 상세")
    for code in ("luna_shackleton", "earth_usa_ksc"):
        _select(r, win, code)
        r.check(f"OFF {code}: 보급 탭 없음", "보급(시험)" not in [insp._tabs.tabText(i) for i in range(insp._tabs.count())]
                and win.current_diff.supply is None, f"탭 {_visible_tabs(insp)}")
    _step(r, win)
    r.check("OFF 1주 진행 뒤에도 없음", win.current_diff.supply is None and not insp.supply_tab_visible(), "")


def part_a(r: Run, win, tmp: Path) -> dict:
    insp = win.region_inspector
    _rail(win, "거점 상세")
    _select(r, win, "luna_shackleton")
    texts = {}
    insp.show_supply_tab()
    texts[0] = insp.supply_text()
    r.check("A1 섀클턴 선택 → 보급 탭(W0: 근거 없음은 추정 안 함)", insp.supply_tab_visible()
            and "데이터 없음 — 예상 유지 주수를 추정하지 않음" in texts[0] and "근거 시점: 2035년 W01" in texts[0],
            texts[0][:300].replace("<br>", " / "), r.shot(win, "a_w0"))
    _step(r, win)
    texts[1] = insp.supply_text()
    r.check("A2 W1: 다음 알려진 도착 #13·비축 미합산·같은 주 모호", "다음 알려진 도착: 화물 #13" in texts[1]
            and "모호" in texts[1] and "가용 0 — 비상 비축분만 남음" in texts[1] and "출고 중 1건" in texts[1],
            texts[1][:600].replace("<br>", " / "), r.shot(win, "a_w1_arrival"))
    _step(r, win)
    texts[2] = insp.supply_text()
    r.check("A3 W2: 실제 입고로 갱신(원장·비축)", "화물 #13 293.0단위: 실제 입고(원장)" in texts[2]
            and "비축 586.1단위" in texts[2] and "예상 유지 약" in texts[2],
            texts[2][:600].replace("<br>", " / "), r.shot(win, "a_w2_receipt"))
    save_path = tmp / "m5b_supply_w2.sgs"
    r.check("A4 저장(버튼)", _save(r, win, save_path), f"{save_path.name}")
    for _ in range(2):
        _step(r, win)
    with win.worker._core_lock:
        cont_hash = _state(win).compute_state_hash()
    cont_text = insp.supply_text()
    r.check("A5 불러오기(버튼)", _load(r, win, save_path) and int(win.current_diff.tick.week) == 2,
            f"상태줄 '{win._lbl_status.text()}'")
    _select(r, win, "luna_shackleton")
    insp.show_supply_tab()
    t_re = insp.supply_text()
    r.check("A6 재열기: 같은 비축·입고 기록, 순소비는 다시 1주 뒤부터", "비축 586.1단위" in t_re
            and "화물 #13 293.0단위: 실제 입고(원장)" in t_re and "데이터 없음" in t_re,
            t_re[:500].replace("<br>", " / "), r.shot(win, "a_reopened"))
    for _ in range(2):
        _step(r, win)
    with win.worker._core_lock:
        re_hash = _state(win).compute_state_hash()
    t_re2 = insp.supply_text()
    r.check("A7 재열기 뒤 2주 = 끊김 없는 2주(상태 해시·보급 탭)", re_hash == cont_hash and "예상 유지 약" in t_re2
            and t_re2.split("<br><br>")[1].split("<br>")[1] == cont_text.split("<br><br>")[1].split("<br>")[1],
            f"해시 {re_hash[:16]} / {cont_hash[:16]}")
    return {"texts": texts, "reopened": t_re, "reopened_2w": t_re2, "hash": re_hash}


def part_b(r: Run, win, tmp: Path) -> dict:
    insp = win.region_inspector
    p = save_simulation(syn.late_arrival(1000), tmp / "m5b_supply_late_SYNTHETIC.sgs")
    r.check("B0 합성 저장(late_arrival) 불러오기", _load(r, win, p) and int(win.current_diff.tick.week) == 5,
            f"상태줄 '{win._lbl_status.text()}'")
    _rail(win, "거점 상세")
    _select(r, win, "luna_shackleton")
    insp.show_supply_tab()
    seen = {5: insp.supply_text()}
    for _ in range(4):
        _step(r, win)
        seen[int(win.current_diff.tick.week)] = insp.supply_text()
        if int(win.current_diff.tick.week) == 6:
            r.shot(win, "b_w6_caution")
        if int(win.current_diff.tick.week) == 8:
            r.shot(win, "b_w8_depleted")
    r.check("B1 W5 근거 없음: 주의 없음", "주의" not in seen[5] and "데이터 없음" in seen[5], "")
    r.check("B2 W6 주의(소진 1주 뒤 < 도착 3주 뒤)", "주의: 비축은 1주 뒤 처리에서 모자랄 것으로 보이는데" in seen[6], "")
    r.check("B3 W7 가용 0 + 주의", "가용 0 — 비상 비축분만 남음" in seen[7] and "주의" in seen[7], "")
    r.check("B4 W8 실제 고갈", "실제 고갈 — 지난주 처리 시작 때부터" in seen[8], "")
    r.check("B5 W9 실수령(원장) 후 정상 추정", "화물 #47 454.5단위: 실제 입고(원장)" in seen[9]
            and "예상 유지 약" in seen[9], r.shot(win, "b_w9_receipt"))
    return {"texts": seen}


def part_c(r: Run, win) -> dict:
    insp = win.region_inspector
    out = {}
    for code in ("earth_usa_ksc", "luna_tranquillitatis", "mars_arcadia", "earth_leo_hub"):
        if code not in _state(win).region_code_to_idx:
            continue
        _select(r, win, code)
        out[code] = _visible_tabs(insp)
    r.check("C 지구·다른 천체: 보급 탭 없음(보이는 탭은 기본 5개)", all(v == BASE_TABS for v in out.values())
            and not insp.supply_tab_visible(), f"{out}")
    return out


def part_d(r: Run, win) -> None:
    insp = win.region_inspector
    _select(r, win, "luna_shackleton")
    orig = sr.supply_view

    def boom(_st):
        raise RuntimeError("시험용 표시 오류")
    sr.supply_view = boom
    try:
        w0 = int(win.current_diff.tick.week)
        _step(r, win)
        txt = insp.supply_text()
        r.check("D1 표시 오류: 탭에 오류 문구, 게임은 진행", "보급 화면 계산 오류" in txt
                and int(win.current_diff.tick.week) == w0 + 1, txt[:200])
    finally:
        sr.supply_view = orig
    _step(r, win)
    r.check("D2 다음 주 정상 복귀", "보급 현황" in insp.supply_text(), "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--off", action="store_true", help="run with the switch OFF: no tab anywhere")
    args = ap.parse_args()
    if args.off:
        os.environ.pop(sr.ENV_FLAG, None)
    else:
        os.environ[sr.ENV_FLAG] = "1"
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    saves_dir = ROOT / "saves"
    saves_before = sorted(p.name for p in saves_dir.glob("*")) if saves_dir.is_dir() else None
    tmp = Path(tempfile.mkdtemp(prefix="ets_m5b_supply_"))
    configure_numba_cache()  # as build/m2_app.py
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)
    r = Run(app, out, "m5bsup")
    result: dict = {"off": args.off}
    win = None
    t0 = time.time()
    try:
        win = _start(r)
        if args.off:
            part_off(r, win)
        else:
            result["a"] = part_a(r, win, tmp)
            result["c"] = part_c(r, win)
            part_d(r, win)
            result["b"] = part_b(r, win, tmp)
    except Exception:  # noqa: BLE001 - reported as a failed check
        r.check("예외 없음", False, traceback.format_exc()[-1500:])
    finally:
        if win is not None:
            win.close()
            r.pump(0.3)
    saves_after = sorted(p.name for p in saves_dir.glob("*")) if saves_dir.is_dir() else None
    r.check("saves 폴더 무변경", saves_before == saves_after, f"전 {saves_before} / 후 {saves_after}")
    shutil.rmtree(tmp, ignore_errors=True)
    result["checks"] = r.checks
    result["seconds"] = round(time.time() - t0, 1)
    (out / "m5b_supply_ui_smoke.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                                  encoding="utf-8")
    n_ok = sum(c["ok"] for c in r.checks)
    print(f"{n_ok}/{len(r.checks)} checks passed ({result['seconds']} s)")
    return 0 if n_ok == len(r.checks) else 1


if __name__ == "__main__":
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    raise SystemExit(main())
