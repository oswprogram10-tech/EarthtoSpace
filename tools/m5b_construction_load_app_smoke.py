"""ETS-M5B-LOAD-CONSTRUCTION-R4/R5/R6: construction orders and loading, through the player's entry point build/m2_app.py.

launch_m2_app() runs unchanged (country dialog, MainWindow, its simulation worker thread). Timers act like the player
with the window's own buttons; the file dialogs are answered with temp files and weeks are played one at a time.

  R5 (both modes, first): press a construction button while A is on screen right after asking for B, release at the
      same spot once B is shown, 4 times each (settlement build button ON, region inspector upgrade both): no order.
  R6: the same with the held mouse moved 2 px and back, and off the button and back, before the release (4 times each).
  --mode on  (ETS_M5B_SETTLEMENT=1 set here, test start "2035년 섀클턴 첫 정착 시험"):
      1 저장 B (week 0, module unbuilt) -> "거주 모듈 건설 주문" on A -> 불러오기 B -> to week 10: no module, no
        construction, the treasury and state hash of B played alone (the Windows review case: 1 module before R4)
      2 저장 A2 (week 10) -> 건설 주문 -> 불러오기 A2 (the same save) -> week 12: still none
      3 B's own new order -> exactly one construction -> built once
      4 불러오기 B again -> 건설 주문 -> 불러오기 of a broken file (fails) -> the game and the order go ahead -> built
  --mode off (flag removed): the normal 2035 start; 지역 정보 "upgrade" on Kennedy's first building, then 불러오기 of
      the save made before the click: the order is not applied; the same click afterwards gives one construction.

Writes <out>/m5b_construction_load_app_<mode>.json; exit code 0 = every check passed.
    Linux/cloud: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5b_construction_load_app_smoke.py --out OUT --mode on
    Windows:     .venv\\Scripts\\python tools/m5b_construction_load_app_smoke.py --out OUT --mode on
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--mode", choices=("on", "off"), default="on")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.mode == "on":
        os.environ["ETS_M5B_SETTLEMENT"] = "1"
    else:
        os.environ.pop("ETS_M5B_SETTLEMENT", None)
    os.chdir(ROOT)
    import game.core.engine  # noqa: F401  (engine before game.space)
    import numpy as np
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from game.ai import evaluate_all_ai_countries
    from game.core.commands import BuildModuleCommand
    from game.core.experiment_save import context_of
    from game.core.persistence import load_simulation
    from game.space import settlement as S

    app = QApplication.instance() or QApplication(sys.argv)
    rep: dict = {"mode": a.mode, "checks": [], "steps": []}
    tmp = Path(tempfile.mkdtemp(prefix="m5b_build_load_"))
    target = {"save": tmp / "b.sgs", "open": tmp / "b.sgs"}
    QFileDialog.getSaveFileName = staticmethod(lambda *x, **k: (str(target["save"]), ""))
    QFileDialog.getOpenFileName = staticmethod(lambda *x, **k: (str(target["open"]), ""))
    QMessageBox.warning = staticmethod(lambda *x, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.critical = staticmethod(lambda *x, **k: QMessageBox.StandardButton.Ok)
    msgs: list[str] = []

    def check(name: str, ok: bool, detail="") -> None:
        rep["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    def find(cls_name):
        return next((w for w in app.topLevelWidgets() if type(w).__name__ == cls_name and w.isVisible()), None)

    def dialog_step():
        dlg = find("CountrySelectDialog")
        if dlg is None:
            QTimer.singleShot(200, dialog_step)
            return
        labels = [dlg._scen_combo.itemText(i) for i in range(dlg._scen_combo.count())]
        if a.mode == "on":
            dlg._scen_combo.setCurrentIndex(labels.index(S.START_LABEL))
        else:
            check("플래그 없으면 시험 시작 항목 없음", S.START_LABEL not in labels, labels)
            idx = next(i for i in range(dlg._scen_combo.count())
                       if Path(str(dlg._scen_combo.itemData(i))).name == "scenario_2035.json")
            dlg._scen_combo.setCurrentIndex(idx)
        app.processEvents()
        dlg._list.setCurrentRow(0)
        dlg._accept_selected()
        QTimer.singleShot(1000, window_step)

    state = {"gen": None, "deadline": 0.0, "pred": None}

    def drive():
        try:
            if state["pred"] is not None:
                if not state["pred"]():
                    if time.time() > state["deadline"]:
                        raise TimeoutError("기다리던 조건이 시간 안에 오지 않음")
                    QTimer.singleShot(40, drive)
                    return
                state["pred"] = None
            pred, timeout = next(state["gen"])
            state["pred"], state["deadline"] = pred, time.time() + timeout
            QTimer.singleShot(10, drive)
        except StopIteration:
            finish()
        except Exception:
            rep["error"] = traceback.format_exc()
            finish()

    def finish():
        w = find("MainWindow")
        if w is not None:
            w.close()
        app.quit()

    def window_step():
        w = find("MainWindow")
        if w is None or w.current_diff is None:
            QTimer.singleShot(300, window_step)
            return
        w.worker.status_message.connect(msgs.append)
        state["gen"] = flow_on(w) if a.mode == "on" else flow_off(w)
        drive()

    def week_of(w):
        return int(w.worker._core.current_week)

    def step(w):
        w0 = week_of(w)
        w.worker.request_step_once()
        return (lambda: week_of(w) > w0 and w.current_diff is not None and int(w.current_diff.tick.week) > w0), 120

    def save(w, p):
        target["save"] = p
        w._on_save_clicked()
        return (lambda: p.exists() and p.stat().st_size > 0), 60

    def load(w, p):
        t0 = w.worker.timeline
        target["open"] = p
        w._on_load_clicked()
        return (lambda: w.worker.timeline == t0 + 1 and w._ui_timeline == t0 + 1 and w.current_diff is not None), 60

    def control(w, p, week):
        core = load_simulation(p, experiment=context_of(w.worker._core))
        core.set_player_country(0)
        while int(core.current_week) < week:
            n_c = int(core.state.country_id.shape[0])
            cmds = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n_c) if c != 0])
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
        return core

    def gesture(w, btn, path, out, n=4, motion="still"):
        """R5 (Windows review of R4): press the button while A is on screen right after asking for ``path``, release
        at the same spot once the loaded game is shown; ``out`` gets one row per try.
        R6 (Windows review of R5): ``motion`` "2px" moves the held mouse 2 px and back before the release, "out" off
        the button and back. The mouse events go to the window, so Qt's own grab routes them as for a real mouse."""
        win = btn.window().windowHandle()
        at = lambda dx=0: btn.mapTo(btn.window(), btn.rect().center()) + QPoint(dx, 0)  # noqa: E731
        for _ in range(n):
            QTest.mousePress(win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at())
            app.processEvents()
            down = btn.isDown()
            yield load(w, path)
            app.processEvents()
            held = btn.isDown()
            if motion == "2px":
                QTest.mouseMove(win, at(2))
                app.processEvents()
                QTest.mouseMove(win, at())
            elif motion == "out":
                QTest.mouseMove(win, btn.mapTo(btn.window(), QPoint(btn.width() + 40, btn.height() // 2)))
                app.processEvents()
                QTest.mouseMove(win, at())
            app.processEvents()
            back = btn.isDown()
            QTest.mouseRelease(win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at())
            app.processEvents()
            q = [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, BuildModuleCommand)]
            out.append({"motion": motion, "pressed_on_a": down, "still_down_after_load": held,
                        "down_after_moving_back": back, "queued_orders": len(q), "timeline": w.worker.timeline})

    def none_ordered(rows, n=4):
        return len(rows) == n and all(x["pressed_on_a"] and not x["still_down_after_load"]
                                      and not x["down_after_moving_back"] and x["queued_orders"] == 0 for x in rows)

    def same_goods(w, ctl):
        st, cs = w.worker._core.state, ctl.state
        return ((st.region_stockpile == cs.region_stockpile).all() and st.escrow_cargo_id.tolist() == cs.escrow_cargo_id.tolist()
                and (st.bldg_level == cs.bldg_level).all() and len(st.construction_queue) == len(cs.construction_queue))

    def farm(w):
        w.switch_panel(0)
        w._on_region_selected(0)  # Kennedy (USA)
        app.processEvents()
        ri = w.region_inspector
        ri._tabs.setCurrentIndex(1)
        ri._bldg_table.setCurrentCell(0, 0)
        app.processEvents()
        return ri._btn_upgrade, int(ri._bldg_table.item(0, 0).data(256).bldg_id)

    def jobs(w, b):
        return [x for x in w.worker._core.state.construction_queue if int(x.get("building_id", -1)) == b]

    def flow_on(w):
        w.worker.set_paused(True)
        pnl = w.space_agency_panel
        tab = pnl.settlement_tab
        w.switch_panel(1)
        pnl._tabs.setCurrentIndex(pnl._settlement_tab_index)
        yield (lambda: w.current_diff.settlement is not None), 30
        st = w.worker._core.state
        site = S.site_region(st)
        hab = next(int(b) for b in np.flatnonzero(st.bldg_region_id == site) if st.bldg_idx_to_key[b] == S.HAB_KEY)
        lvl = lambda: int(w.worker._core.state.bldg_level[hab])  # noqa: E731
        # 1 A -> B
        b_path = tmp / "b_week0.sgs"
        yield save(w, b_path)
        # R5: press on A, load B, release on B -- the settlement build button, then the general upgrade, 4 times each
        motions = (("still", "R5: {} A에서 누름 → B 표시 후 같은 자리 해제 4/4 주문 없음(누름 취소)"),
                   ("2px", "R6: {} A에서 누름 → B 표시 → 누른 채 2px 이동·원위치 → 해제 4/4 주문 없음"),
                   ("out", "R6: {} A에서 누름 → B 표시 → 누른 채 버튼 밖·안 왕복 → 해제 4/4 주문 없음"))
        for motion, label in motions:
            rows: list = []
            yield from gesture(w, tab.hab_btn, b_path, rows, motion=motion)
            check(label.format("정착 건설 버튼"), none_ordered(rows) and tab.hab_btn.isEnabled() and tab._pending is None,
                  rows)
        ubtn, fb = farm(w)
        f_lvl0 = int(w.worker._core.state.bldg_level[fb])
        for motion, label in motions:
            rows = []
            yield from gesture(w, ubtn, b_path, rows, motion=motion)
            check(label.format("일반 증설 버튼"), none_ordered(rows), rows)
        w.switch_panel(1)
        pnl._tabs.setCurrentIndex(pnl._settlement_tab_index)
        app.processEvents()
        QTest.mouseClick(tab.hab_btn, Qt.MouseButton.LeftButton)
        q = [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, BuildModuleCommand)]
        check("A: 건설 주문 클릭 → 대기열 1건(지금 게임의 세대 표시), 버튼 잠김",
              len(q) == 1 and q[0].timeline == w.worker.timeline and not tab.hab_btn.isEnabled(), [c.timeline for c in q])
        yield load(w, b_path)
        app.processEvents()
        check("B 열기 성공 직후: 탭 대기 없음, B의 건설 버튼 사용 가능",
              tab._pending is None and tab.hab_btn.isEnabled(), w.current_diff.settlement.hab_text)
        while week_of(w) < 10:
            yield step(w)
        ctl = control(w, b_path, 10)
        st = w.worker._core.state
        check("B W10: 거주 모듈 0개·건설 없음·자재/비용 없음(B만 진행한 대조와 해시·국고 같음)",
              lvl() == 0 and jobs(w, hab) == [] and w.worker._core.get_state_hash() == ctl.get_state_hash()
              and float(st.country_treasury[0]) == float(ctl.state.country_treasury[0]),
              {"week": week_of(w), "hab_level": lvl(), "treasury": round(float(st.country_treasury[0]), 2),
               "control_treasury": round(float(ctl.state.country_treasury[0]), 2)})
        check("R5: B W10 일반 증설 건물 레벨·건설 = B 무주문 대조(시험 모듈 미완공)",
              int(st.bldg_level[fb]) == int(ctl.state.bldg_level[fb]) == f_lvl0
              and len(jobs(w, fb)) == len([x for x in ctl.state.construction_queue if int(x.get("building_id", -1)) == fb])
              and lvl() == 0, {"farm_level": int(st.bldg_level[fb]), "control": int(ctl.state.bldg_level[fb])})
        check("R6: B W10 국고·자재(재고·운송 중)·시설 레벨·건설 수 = B 무주문 대조", same_goods(w, ctl)
              and float(st.country_treasury[0]) == float(ctl.state.country_treasury[0]), {"week": week_of(w)})
        check("A 주문을 버렸다는 안내", any("건설 주문 1건은 불러온 게임에 적용하지 않았습니다" in m for m in msgs),
              [m for m in msgs if "건설" in m])
        w.grab().save(str(a.out / "m5b_construction_load_app_b_w10.png"))
        # 2 the same save reloaded
        a2 = tmp / "a2_week10.sgs"
        yield save(w, a2)
        QTest.mouseClick(tab.hab_btn, Qt.MouseButton.LeftButton)
        yield load(w, a2)
        yield step(w)
        yield step(w)
        check("같은 저장 다시 열기: 그 전 건설 주문 적용 안 됨(W12 거주 모듈 0, 건설 없음)",
              lvl() == 0 and jobs(w, hab) == [] and w.worker._core.get_state_hash() == control(w, a2, 12).get_state_hash(),
              {"week": week_of(w), "hab_level": lvl()})
        # 3 B's own order, exactly once
        n_drop = sum("적용하지 않았습니다" in m for m in msgs)
        tr0 = float(w.worker._core.state.country_treasury[0])
        QTest.mouseClick(tab.hab_btn, Qt.MouseButton.LeftButton)
        yield step(w)
        j = jobs(w, hab)
        check("B 새 건설 주문: 정확히 1건 접수, 안내 없음",
              len(j) == 1 and sum("적용하지 않았습니다" in m for m in msgs) == n_drop,
              {"items": len(j), "treasury_change": round(float(w.worker._core.state.country_treasury[0]) - tr0, 2)})
        built = None
        for _ in range(40):
            if lvl() > 0:
                built = week_of(w)
                break
            assert len(jobs(w, hab)) <= 1
            yield step(w)
        yield step(w)
        check("B 새 주문 완공 1회(1단계)", built is not None and lvl() == 1 and jobs(w, hab) == [],
              {"built_week": built, "level": lvl()})
        # 4 failed load keeps the game and its order
        yield load(w, b_path)
        core0 = w.worker._core
        QTest.mouseClick(tab.hab_btn, Qt.MouseButton.LeftButton)
        bad = tmp / "broken.sgs"
        bad.write_bytes(b"not a save")
        target["open"] = bad
        n_fail = sum("불러오기 실패" in m for m in msgs)
        w._on_load_clicked()
        yield (lambda: sum("불러오기 실패" in m for m in msgs) > n_fail), 60
        app.processEvents()
        q = [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, BuildModuleCommand)]
        check("깨진 파일 불러오기 실패: 같은 게임·같은 세대, A 주문 대기 유지",
              w.worker._core is core0 and len(q) == 1 and q[0].timeline == w.worker.timeline
              and not tab.hab_btn.isEnabled(), {"timeline": w.worker.timeline, "queued": [c.timeline for c in q]})
        yield step(w)
        check("실패 뒤 A 주문 정상 접수(건설 1건)", len(jobs(w, hab)) == 1, len(jobs(w, hab)))
        built = None
        for _ in range(40):
            if lvl() > 0:
                built = week_of(w)
                break
            yield step(w)
        check("실패 뒤 A 정상 완공", built is not None and lvl() == 1, {"built_week": built})
        w.grab().save(str(a.out / "m5b_construction_load_app_end.png"))
        rep["final"] = {"week": week_of(w), "timeline": w.worker.timeline, "messages": msgs[-6:]}

    def flow_off(w):
        w.worker.set_paused(True)
        st = w.worker._core.state
        check("정상 2035 시작: 시험 블록 없음·섀클턴 1,950명",
              st.m5b_settlement == {} and int(st.pop_size[st.pop_region_id == int(
                  st.region_code_to_idx["luna_shackleton"])].sum()) == 1950)
        s0 = tmp / "normal_w0.sgs"
        yield save(w, s0)
        ubtn, fb = farm(w)
        f_lvl0 = int(w.worker._core.state.bldg_level[fb])
        for motion, label in (("still", "R5: 일반 증설 버튼 A에서 누름 → B 표시 후 같은 자리 해제 4/4 주문 없음(누름 취소)"),
                              ("2px", "R6: 일반 증설 버튼 누른 채 2px 이동·원위치 → 해제 4/4 주문 없음"),
                              ("out", "R6: 일반 증설 버튼 누른 채 버튼 밖·안 왕복 → 해제 4/4 주문 없음")):
            rows: list = []
            yield from gesture(w, ubtn, s0, rows, motion=motion)
            check(label, none_ordered(rows), rows)
        while week_of(w) < 10:
            yield step(w)
        ctl = control(w, s0, 10)
        check("R5: W10 증설 건물 레벨·건설·해시 = 무주문 대조",
              int(w.worker._core.state.bldg_level[fb]) == int(ctl.state.bldg_level[fb]) == f_lvl0
              and w.worker._core.get_state_hash() == ctl.get_state_hash() and same_goods(w, ctl)
              and float(w.worker._core.state.country_treasury[0]) == float(ctl.state.country_treasury[0]),
              {"level": int(w.worker._core.state.bldg_level[fb]), "control": int(ctl.state.bldg_level[fb])})
        yield load(w, s0)
        w._on_region_selected(0)  # Kennedy (USA)
        app.processEvents()
        ri = w.region_inspector
        ri._bldg_table.setCurrentCell(0, 0)
        bid = int(ri._bldg_table.item(0, 0).data(256).bldg_id)
        b = bid  # (the row index, as state_diff builds it)
        n0 = len(jobs(w, b))
        QTest.mouseClick(ri._btn_upgrade, Qt.MouseButton.LeftButton)
        q = [c for c in list(w.worker._cmd_queue.queue) if isinstance(c, BuildModuleCommand)]
        check("지역 정보 증설 클릭 → 대기열 1건(지금 게임의 세대)", len(q) == 1 and q[0].timeline == w.worker.timeline,
              [c.module_type_id for c in q])
        yield load(w, s0)
        yield step(w)
        check("불러오기 전 증설 주문은 적용 안 됨(건설 없음, 안내)",
              len(jobs(w, b)) == n0 and any("건설 주문 1건은 불러온 게임에 적용하지 않았습니다" in m for m in msgs)
              and w.worker._core.get_state_hash() == control(w, s0, 1).get_state_hash(), len(jobs(w, b)))
        w._on_region_selected(0)
        app.processEvents()
        ri._bldg_table.setCurrentCell(0, 0)
        QTest.mouseClick(ri._btn_upgrade, Qt.MouseButton.LeftButton)
        yield step(w)
        check("불러온 게임에서 같은 클릭 → 건설 1건", len(jobs(w, b)) == n0 + 1, len(jobs(w, b)))

    QTimer.singleShot(200, dialog_step)
    from build.m2_app import launch_m2_app

    rep["exit_code"] = launch_m2_app()
    rep["passed"] = "error" not in rep and all(c["ok"] for c in rep["checks"]) and len(rep["checks"]) > 0
    (a.out / f"m5b_construction_load_app_{a.mode}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False),
                                                                    encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "steps"}, indent=1, ensure_ascii=False))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
