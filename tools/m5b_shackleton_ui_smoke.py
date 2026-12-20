"""ETS-M5-B: the uncrewed Shackleton plant in the real window (build/m2_app.py path).

Country select dialog (2035, [USA]) -> MainWindow with the real worker thread -> 불러오기 button opens the fresh
synthetic save of tools/m5b_shackleton_uncrewed_repro.py (written to an isolated temporary folder, never to saves/)
-> 거점 상세: 달 남극 섀클턴 기지, the unbuilt ISRU plant row -> 증설 (+1 레벨) button -> one week at a time through
the worker until two weeks after completion. Each week the plant's row in the window (level, net profit) and the
region's population line are read together with the plant's workers and wages in the running core.

    .venv\\Scripts\\python tools/m5b_shackleton_ui_smoke.py --out <folder> [--expect-phantom]

--expect-phantom checks the old (pre-fix) result instead: 50 workers and a 60 payroll in the completion week.
--resident-machinist (r2) places one real machinist resident in the running game just before the completion tick
(a synthetic injection under the worker lock, not a player action): the plant hires that one person, pays 1.2.
Exit code 0 = every check passed. Results: <out>/m5b_ui_smoke.json, screenshots <out>/*.png.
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

import numpy as np  # noqa: E402
from PySide6.QtGui import QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

import m5b_shackleton_uncrewed_repro as repro  # noqa: E402
from build.numba_cache import configure_numba_cache  # noqa: E402
from game.core.persistence import save_simulation  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402
from game.ui.theme import AEROSPACE_TELEMETRY_QSS  # noqa: E402
from game.core.constants import PROF_MACHINIST  # noqa: E402
from smoke_1836_prussia_first_play import Run, _button, _click, _rail, _state  # noqa: E402

repro_week = 8  # residents are placed when the counter reads 8, i.e. in the tick that completes the plant (week 9)


def pytest_approx(x: float, tol: float = 1e-6):
    class _A:
        def __eq__(self, y):
            return abs(float(y) - x) <= tol * max(1.0, abs(x))
    return _A()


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
    r.check("A 국가 선택(2035 [USA])", "[USA]" in rows[pick] and Path(dlg.selected_scenario_path).name
            == "scenario_2035.json", f"국가 번호 {dlg.selected_country_id}")
    dlg.close()
    return win


def _step(r: Run, win) -> None:
    w0 = int(_state(win).current_week)
    win.worker.request_step_once()
    r.wait(lambda: int(_state(win).current_week) > w0, 120)
    r.wait(lambda: win.current_diff is not None and int(win.current_diff.tick.week) > w0, 10)
    r.pump(0.15)


def _row(win, site: int, b: int) -> dict:
    """The plant as the window shows it (region summary of the current diff) and as the core holds it."""
    reg = next(x for x in win.current_diff.regions if x.region_id == site)
    bs = next(x for x in reg.buildings if x.bldg_id == b)
    with win.worker._core_lock:
        st = _state(win)
        core_row = {"employed": int(st.bldg_employed_by_prof[b].sum()), "wages_paid": float(st.bldg_wages_paid[b]),
                    "slots": int(st.bldg_job_slots[b].sum()), "cash": round(float(st.bldg_cash_reserve[b]), 4),
                    "settled_here": int(st.escrow_settled_count_by_region[site]),
                    "queue": [q.get("stalled_reason") for q in st.construction_queue if int(q["building_id"]) == b]}
    return {"week": int(win.current_diff.tick.week), "ui_pop": int(reg.total_pop), "ui_level": int(bs.level),
            "ui_profit": round(float(bs.profit), 4), "ui_employment_ratio": float(bs.employment_ratio), **core_row}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--expect-phantom", action="store_true")
    ap.add_argument("--resident-machinist", action="store_true",
                    help="r2: one real machinist resident placed in the running game before the completion tick")
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    saves_dir = ROOT / "saves"
    saves_before = sorted(p.name for p in saves_dir.glob("*")) if saves_dir.is_dir() else None
    tmp = Path(tempfile.mkdtemp(prefix="ets_m5b_saves_"))
    configure_numba_cache()  # as build/m2_app.py
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)
    r = Run(app, out, "m5b")
    result: dict = {"weeks": []}
    win = None
    orig_open = QFileDialog.getOpenFileName
    t0 = time.time()
    try:
        win = _start(r)
        save_path = save_simulation(repro.build_synthetic(1000), tmp / "m5b_shackleton_uncrewed.sgs")
        QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(save_path), "Solaris Save (*.sgs)"))
        win._lbl_status.setText("")
        _click(_button(win, "불러오기"))
        r.wait(lambda: "불러오기" in win._lbl_status.text() or "실패" in win._lbl_status.text(), 120)
        r.pump(0.5)
        r.check("B 합성 저장 불러오기(버튼)", "불러오기 완료" in win._lbl_status.text()
                and win.current_diff.player.tag == "USA" and int(win.current_diff.tick.week) == 0,
                f"상태줄 '{win._lbl_status.text()}', 플레이어 [{win.current_diff.player.tag}]")

        st = _state(win)
        site = int(st.region_code_to_idx[repro.SITE])
        b = next(int(x) for x in np.flatnonzero(st.bldg_region_id == site) if st.bldg_idx_to_key[int(x)] == repro.FACILITY)
        _rail(win, "거점 상세")
        insp = win.region_inspector
        insp.set_selected_region(site)
        r.pump(0.3)
        table = insp._bldg_table
        row = next(i for i in range(table.rowCount()) if table.item(i, 0).data(256).bldg_id == b)
        table.selectRow(row)
        start = _row(win, site, b)
        r.check("C 지역 창: 섀클턴 인구 0, ISRU 미건설", start["ui_pop"] == 0 and start["ui_level"] == 0
                and table.item(row, 2).text() == "0", f"{start}", r.shot(win, "before_order"))
        _click(_button(insp, "증설 (+1 레벨)"))
        r.pump(0.3)

        done = None
        placed = []
        for _ in range(16):
            if args.resident_machinist and int(_state(win).current_week) == repro_week and not placed:
                with win.worker._core_lock:  # synthetic injection into the running game, not a player action
                    placed = repro.place_residents(win.worker._core, {PROF_MACHINIST: 1})
            _step(r, win)
            row_w = _row(win, site, b)
            result["weeks"].append(row_w)
            if done is None and row_w["ui_level"] == 1:
                done = row_w["week"]
                result["completion_screenshot"] = r.shot(win, "completion_week")
            if done is not None and row_w["week"] >= done + 2:
                break
        weeks = result["weeks"]
        first_cargo = next((w["week"] for w in weeks if w["queue"] and w["queue"][0] == ""), None)
        r.check("D 주문 → 화물 도착 → 완공", done is not None and first_cargo is not None and first_cargo < done
                and all(w["queue"] and w["queue"][0].startswith("MISSING_") for w in weeks if w["week"] < first_cargo),
                f"자재 대기 해제 W{first_cargo}, 완공 W{done}")
        at = next(w for w in weeks if w["week"] == done)
        n_res = 1 if args.resident_machinist else 0
        r.check(f"E 인구 {n_res} (창의 인구 줄, 완공 주부터)", all(w["ui_pop"] == (n_res if w["week"] >= done else 0)
                for w in weeks), f"{[(w['week'], w['ui_pop']) for w in weeks]}")
        if args.resident_machinist:
            pay = 1.2  # one machinist at the plant's wage rate 1.2
            if args.expect_phantom:
                r.check("F (수정 전 기대) 주민 1명에 50명분 급여", at["wages_paid"] == 60.0, f"{at}")
            else:
                r.check("F 완공 주 실제 1명 고용·임금 1.2(창의 건물 표 순이익 −1.2)", at["employed"] == 1
                        and at["wages_paid"] == pytest_approx(pay) and at["ui_profit"] == pytest_approx(-pay)
                        and at["slots"] == 50 and at["cash"] == pytest_approx(420.0 - pay), f"{at}")
                r.check("G 완공 뒤 1명 유지", all(w["employed"] == 1 for w in weeks if w["week"] >= done),
                        f"{[(w['week'], w['employed'], w['wages_paid']) for w in weeks]}")
        elif args.expect_phantom:
            r.check("F (수정 전 기대) 완공 주 유령 인력·임금", at["wages_paid"] == 60.0 and at["ui_profit"] < 0,
                    f"{at}")
        else:
            r.check("F 완공 주 임금 0·순이익 0(창의 건물 표)", at["wages_paid"] == 0.0 and at["ui_profit"] == 0.0
                    and at["employed"] == 0 and at["slots"] == 50, f"{at}")
            r.check("G 완공 뒤 인력·임금 계속 0", all(w["employed"] == 0 and w["wages_paid"] == 0.0 for w in weeks),
                    f"{[(w['week'], w['employed'], w['wages_paid']) for w in weeks]}")
    except Exception:  # noqa: BLE001 - reported as a failed check
        r.check("예외 없음", False, traceback.format_exc()[-1500:])
    finally:
        QFileDialog.getOpenFileName = orig_open
        if win is not None:
            win.close()
            r.pump(0.3)
    saves_after = sorted(p.name for p in saves_dir.glob("*")) if saves_dir.is_dir() else None
    r.check("H saves 폴더 무변경", saves_before == saves_after, f"전 {saves_before} / 후 {saves_after}")
    shutil.rmtree(tmp, ignore_errors=True)
    result["checks"] = r.checks
    result["seconds"] = round(time.time() - t0, 1)
    (out / "m5b_ui_smoke.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                           encoding="utf-8")
    n_ok = sum(c["ok"] for c in r.checks)
    print(f"{n_ok}/{len(r.checks)} checks passed ({result['seconds']} s)")
    return 0 if n_ok == len(r.checks) else 1


if __name__ == "__main__":
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    raise SystemExit(main())
