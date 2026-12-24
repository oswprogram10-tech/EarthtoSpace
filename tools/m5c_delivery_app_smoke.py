"""ETS-M5C-D04-SETTLEMENT-A: the player's own entry point, build/m2_app.py, through the whole contract flow.

launch_m2_app() runs unchanged. Timers act like the player, one week at a time through the worker (paused game):

  --mode on   (ETS_M5C_DELIVERY_SETTLEMENT=1 set here): 2035, [EUR] -> a mouse click on Arcadia in the solar system view ->
              "공급 계약 (시험)" -> typed values (test input, not approved numbers) -> "계약 맺기" -> weeks until paid -> save with
              the window's 저장 and open it again with 불러오기 -> one more week pays once -> "계약 끝내기" -> no more payment.
  --mode expiry (flag set here; R2): oxygen contract 1 for 3 weeks and water contract 2 for 51; "계약 끝내기" of contract 1 is
              pressed, the week in which it expires passes, the button is released: no order. Contract 2 goes on and is paid
              for until it is chosen and ended (mouse, then nothing more). A contract held over a load is not ended either.
  --mode off  (flag removed here): the same base, no button, no text, the state holds nothing.

Writes <out>/m5c_delivery_app_<mode>.json and screenshots; exit code 0 = every check passed.
    Linux/cloud: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5c_delivery_app_smoke.py --out OUT
    Windows:     .venv\\Scripts\\python tools/m5c_delivery_app_smoke.py --out OUT --mode on
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PRICE, QTY, BUDGET, WEEKS = 11.0, 1_000_000.0, 60_000.0, 40


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--mode", choices=("on", "expiry", "off"), default="on")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.mode != "off":
        os.environ["ETS_M5C_DELIVERY_SETTLEMENT"] = "1"
    else:
        os.environ.pop("ETS_M5C_DELIVERY_SETTLEMENT", None)
    os.chdir(ROOT)
    import game.core.engine  # noqa: F401  (engine before game.space)
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from game.economy import delivery_settlement as D

    app = QApplication.instance() or QApplication(sys.argv)
    rep: dict = {"mode": a.mode, "checks": [], "weeks": []}
    save = Path(tempfile.mkdtemp(prefix="m5c_delivery_app_")) / "contract.sgs"
    QFileDialog.getSaveFileName = staticmethod(lambda *x, **k: (str(save), ""))
    QFileDialog.getOpenFileName = staticmethod(lambda *x, **k: (str(save), ""))
    QMessageBox.warning = staticmethod(lambda *x, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.critical = staticmethod(lambda *x, **k: QMessageBox.StandardButton.Ok)
    state = {"gen": None, "deadline": 0.0, "pred": None}

    def check(name, ok, detail="") -> None:
        rep["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    def find(cls_name):
        return next((w for w in app.topLevelWidgets() if type(w).__name__ == cls_name and w.isVisible()), None)

    def click(w) -> None:
        QTest.mouseClick(w, Qt.MouseButton.LeftButton)

    def dialog_step():
        dlg = find("CountrySelectDialog")
        if dlg is None:
            QTimer.singleShot(200, dialog_step)
            return
        dlg._scen_combo.setCurrentIndex(next(i for i in range(dlg._scen_combo.count()) if Path(
            str(dlg._scen_combo.itemData(i))).name == "scenario_2035.json"))
        app.processEvents()
        dlg._list.setCurrentRow(next(i for i in range(dlg._list.count()) if dlg._list.item(i).text().startswith("[EUR]")))
        dlg._accept_selected()
        QTimer.singleShot(1000, window_step)

    def finish():
        w = find("MainWindow")
        if w is not None:
            w.close()
        app.quit()

    def drive():
        try:
            if state["pred"] is not None and not state["pred"]():
                if time.time() > state["deadline"]:
                    raise TimeoutError("기다리던 조건이 시간 안에 오지 않음")
                QTimer.singleShot(40, drive)
                return
            state["pred"] = next(state["gen"])
            state["deadline"] = time.time() + 120
            QTimer.singleShot(10, drive)
        except StopIteration:
            finish()
        except Exception:
            rep["error"] = traceback.format_exc()
            finish()

    def window_step():
        w = find("MainWindow")
        if w is None or w.current_diff is None:
            QTimer.singleShot(300, window_step)
            return
        w.worker.set_paused(True)
        state["gen"] = flow(w)
        drive()

    def step(w):
        n = int(w.worker._core.current_week)
        w.worker.request_step_once()
        return lambda: int(w.worker._core.current_week) == n + 1 and int(w.current_diff.tick.week) == n + 1

    def expiry(w, insp, r):
        def contracts():
            return w.worker._core.state.m5c_delivery["contracts"]

        sent = []
        insp.command_emitted.connect(sent.append)
        click(insp._btn_delivery)
        dlg = insp.delivery_dialog
        yield lambda: dlg.isVisible()
        for i, (good, weeks) in enumerate(((D.GOODS[0], 3), (D.GOODS[1], 51))):
            dlg.plant.setCurrentIndex(next(k for k in range(dlg.plant.count()) if dlg.plant.itemData(k)[1] == good))
            for box, v in ((dlg.price, "11"), (dlg.qty, "1000000"), (dlg.budget, "60000"), (dlg.weeks, str(weeks))):
                box.clear()
                QTest.keyClicks(box, v)
            click(dlg.sign_button)
        yield step(w)
        check("산소 3주·정제수 51주 계약", [(c["good"], c["end"]) for c in contracts()] == [(D.GOODS[0], 3), (D.GOODS[1], 51)])
        yield step(w)
        check("W2: 계약 1이 골라져 있음", dlg.contract.currentData() == 1 and int(w.worker._core.current_week) == 2)
        sent.clear()
        QTest.mousePress(dlg.end_button, Qt.MouseButton.LeftButton)
        yield step(w)
        dlg.grab().save(str(a.out / "m5c_delivery_expired.png"))
        QTest.mouseRelease(dlg.end_button, Qt.MouseButton.LeftButton)
        check("누르는 동안 계약 1 만료: 종료 명령 없음, 다른 계약을 고르지 않음, 이유 표시", sent == []
              and dlg.contract.currentIndex() == -1 and not dlg.end_button.isEnabled() and "계약 1" in dlg.message.text(),
              [dlg.message.text(), [c.contract_id for c in sent]])
        yield step(w)
        check("정제수 계약 2는 계속됨", contracts()[1]["end"] == 51 and contracts()[1]["settled_week"] == 3, contracts()[1])
        w._on_save_clicked()
        yield lambda: save.exists() and save.stat().st_size > 0
        dlg.contract.setCurrentIndex(dlg.contract.findData(2))
        QTest.mousePress(dlg.end_button, Qt.MouseButton.LeftButton)
        w._on_load_clicked()
        yield lambda: w.worker._timeline >= 1 and w.current_diff is not None and insp.delivery_dialog is None
        QTest.mouseRelease(dlg.end_button, Qt.MouseButton.LeftButton)
        yield step(w)
        check("누른 채 불러오기: 명령 없음, 불러온 게임의 계약 2 계속", sent == [] and contracts()[1]["end"] == 51)
        insp.set_selected_region(r)
        app.processEvents()
        click(insp._btn_delivery)
        dlg = insp.delivery_dialog
        yield lambda: dlg.isVisible()
        dlg.contract.setCurrentIndex(dlg.contract.findData(2))
        click(dlg.end_button)
        yield step(w)
        check("다시 골라 누르면 계약 2가 끝남", [c.contract_id for c in sent] == [2] and contracts()[1]["end"] == 5
              and not D.errors(w.worker._core.state), contracts()[1])

    def flow(w):
        def st():
            return w.worker._core.state

        r = int(st().region_code_to_idx["mars_arcadia"])
        insp, vp = w.region_inspector, w.viewport
        click(w._btn_layer_solar)
        yield lambda: any(n.region_idx == r for n in vp._screen_nodes)
        node = next(n for n in vp._screen_nodes if n.region_idx == r)
        QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=QPoint(round(node.px), round(node.py)))
        yield lambda: insp._get_selected() is not None and insp._get_selected().region_id == r
        text = insp._overview_lbl.text()
        if a.mode == "off":
            yield step(w)
            check("설정이 없으면 단추·문구·상태 모두 없음", insp._btn_delivery.isHidden() and "실인도 정산" not in text
                  and st().m5c_delivery == {} and w.current_diff.delivery is None)
            w.grab().save(str(a.out / "m5c_delivery_app_off.png"))
            return
        if a.mode == "expiry":
            yield from expiry(w, insp, r)
            return
        check("거점 창에 계약 단추와 실인도 정산 설명", insp._btn_delivery.isVisible() and "실인도 정산" in text)
        click(insp._btn_delivery)
        dlg = insp.delivery_dialog
        yield lambda: dlg.isVisible()
        check("값은 모두 비어 있고 맺기 꺼짐", not any(x.text() for x in (dlg.price, dlg.qty, dlg.budget, dlg.weeks))
              and not dlg.sign_button.isEnabled(), dlg.message.text())
        for box, v in ((dlg.price, "11"), (dlg.qty, "1,000,000"), (dlg.budget, "60,000"), (dlg.weeks, "40")):
            QTest.mouseClick(box, Qt.MouseButton.LeftButton)
            QTest.keyClicks(box, v)
        cut = [x.text() for x in dlg.findChildren(type(dlg.sign_button)) if x.width() < x.sizeHint().width()]
        check("맺기 켜짐, 최대 지급액 표시, 잘린 단추 없음", dlg.sign_button.isEnabled() and "60,000.00" in dlg.message.text()
              and not cut, [dlg.message.text(), cut])
        dlg.grab().save(str(a.out / "m5c_delivery_dialog.png"))
        cash = float(st().country_treasury[int(w.worker.player_country_id)])
        click(dlg.sign_button)
        check("누른 뒤 다시 누를 수 없음, 돈은 움직이지 않음", not dlg.sign_button.isEnabled()
              and float(st().country_treasury[int(w.worker.player_country_id)]) == cash, dlg.message.text())
        yield step(w)
        c = st().m5c_delivery["contracts"][0]
        check("다음 주에 계약 1건, 입력한 값 그대로", len(st().m5c_delivery["contracts"]) == 1 and (
            c["unit_price"], c["qty_limit"], c["budget"], c["end"] - c["start"]) == (PRICE, QTY, BUDGET, WEEKS), c)

        def note():
            c = st().m5c_delivery["contracts"][0]
            rep["weeks"].append({k: c["last"].get(k) for k in ("week", "delivered", "accepted", "prepaid", "paid", "code")})
            return c

        note()
        for _ in range(20):
            yield step(w)
            c = note()
            if c["paid"] > 0:
                break
        check("옛 재고 동안 보류, 새 물량부터 단가 × 수량 - 운영 계약금이 이미 낸 몫만 지급", rep["weeks"][0]["paid"] == 0 and c["paid"] > 0 and
              c["last"]["prepaid"] > 0 and not D.errors(st()) and
              abs(c["last"]["paid"] - (c["last"]["accepted"] * PRICE - c["last"]["prepaid"])) < 1e-6, c)
        check("화면의 거점 창에 지급 내역", "실인도 정산" in insp._overview_lbl.text())
        rep["panel_text"] = insp._overview_lbl.text()
        w.grab().save(str(a.out / "m5c_delivery_app_paid.png"))
        h, n, paid = w.worker._core.get_state_hash(), int(w.worker._core.current_week), c["paid"]
        w._on_save_clicked()
        yield lambda: save.exists() and save.stat().st_size > 0
        yield step(w)
        want = (w.worker._core.get_state_hash(), note()["paid"])
        w._on_load_clicked()
        yield lambda: w.worker._timeline >= 1 and w.current_diff is not None and int(w.current_diff.tick.week) == n
        c = st().m5c_delivery["contracts"][0]
        check("저장 → 한 주 진행 → 다시 열기: 같은 주·해시·지급 누계, 계약 창은 닫힘", w.worker._core.get_state_hash() == h
              and c["paid"] == paid and insp.delivery_dialog is None, {"week": n, "paid": paid})
        yield step(w)
        c = note()
        check("다시 연 게임의 다음 주 = 저장 전에 이어 한 주와 같은 해시·지급(두 번 지급 없음)",
              (w.worker._core.get_state_hash(), c["paid"]) == want, {"paid": c["paid"]})
        insp.set_selected_region(r)
        app.processEvents()
        click(insp._btn_delivery)
        dlg = insp.delivery_dialog
        yield lambda: dlg.isVisible() and dlg.end_button.isEnabled()
        click(dlg.end_button)
        yield step(w)
        paid = st().m5c_delivery["contracts"][0]["paid"]
        for _ in range(3):
            yield step(w)
        c = st().m5c_delivery["contracts"][0]
        check("계약 끝내기 뒤에는 지급 없음", c["paid"] == paid and c["paid"] <= BUDGET and not D.errors(st()), c)
        w.grab().save(str(a.out / "m5c_delivery_app_end.png"))

    QTimer.singleShot(200, dialog_step)
    from build.m2_app import launch_m2_app

    rep["exit_code"] = launch_m2_app()
    rep["passed"] = "error" not in rep and bool(rep["checks"]) and all(c["ok"] for c in rep["checks"])
    (a.out / f"m5c_delivery_app_{a.mode}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str),
                                                           encoding="utf-8")
    print(json.dumps(rep, indent=1, ensure_ascii=False, default=str))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
