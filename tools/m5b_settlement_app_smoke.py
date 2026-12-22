"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: the player's own entry point, build/m2_app.py, through the whole flow.

launch_m2_app() runs unchanged (OpenGL 3.3 core format, Numba warm-up, the country dialog, MainWindow with its
simulation worker thread). Timers act like the player, one week at a time through the worker (paused game):

  --mode on  (ETS_M5B_SETTLEMENT=1 set here): pick "2035년 섀클턴 첫 정착 시험 (M5-B, 무인 시작)" ([USA] is the only
             country) -> 우주국 panel, tab "섀클턴 정착 (시험)": habitation gate refused with its reason and the send
             button off -> "거주 모듈 건설 주문" -> weeks until built (materials by real cargo) -> "정착민 보내기"
             (machinists, 200) -> save mid-trip with the window's 저장 (file dialog answered with a temp file) and
             open it again with 불러오기 -> weeks until landed -> jobs and wages of real people only -> "귀환시키기" 20
             -> weeks until home -> close.
  --mode arcadia (ETS_M5B_SETTLEMENT=1 set here): pick "2035년 아르카디아 여객 시험 (M5-B, 정상 시작)" ([EUR] only) ->
             tab "아르카디아 여객 (시험)": 1,950 residents, sending refused with its reason -> residents without a job go
             home (four orders) -> a crew of 20 -> save mid-trip and open it again -> landed once -> one group sent home.
  --mode off (flag removed here): the dialog has no test start; the normal 2035 start keeps Shackleton's 1,950
             residents and never shows the tab.

Writes <out>/m5b_settlement_app_<mode>.json; exit code 0 = every check passed.
    Linux/cloud: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5b_settlement_app_smoke.py --out OUT --mode on
    Windows:     .venv\\Scripts\\python tools/m5b_settlement_app_smoke.py --out OUT --mode on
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
    ap.add_argument("--mode", choices=("on", "arcadia", "off"), default="on")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.mode != "off":
        os.environ["ETS_M5B_SETTLEMENT"] = "1"
    else:
        os.environ.pop("ETS_M5B_SETTLEMENT", None)
    os.chdir(ROOT)
    import game.core.engine  # noqa: F401  (engine before game.space)
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

    from game.space import settlement as S

    app = QApplication.instance() or QApplication(sys.argv)
    rep: dict = {"mode": a.mode, "checks": [], "steps": []}
    tmp = Path(tempfile.mkdtemp(prefix="m5b_settle_app_"))
    save_path = tmp / "m5b_settlement_midtrip.sgs"
    QFileDialog.getSaveFileName = staticmethod(lambda *x, **k: (str(save_path), ""))
    QFileDialog.getOpenFileName = staticmethod(lambda *x, **k: (str(save_path), ""))
    QMessageBox.warning = staticmethod(lambda *x, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.critical = staticmethod(lambda *x, **k: QMessageBox.StandardButton.Ok)

    def check(name: str, ok: bool, detail="") -> None:
        rep["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    def log(msg: str, **kw) -> None:
        rep["steps"].append(dict(step=msg, **kw))

    def find(cls_name):
        return next((w for w in app.topLevelWidgets() if type(w).__name__ == cls_name and w.isVisible()), None)

    def dialog_step():
        dlg = find("CountrySelectDialog")
        if dlg is None:
            QTimer.singleShot(200, dialog_step)
            return
        labels = [dlg._scen_combo.itemText(i) for i in range(dlg._scen_combo.count())]
        if a.mode != "off":
            site, tag = (S.SHACKLETON, "[USA]") if a.mode == "on" else (S.ARCADIA, "[EUR]")
            check("시작 화면에 시험 시작 항목", site.label in labels, labels)
            dlg._scen_combo.setCurrentIndex(labels.index(site.label))
            app.processEvents()
            rows = [dlg._list.item(i).text() for i in range(dlg._list.count())]
            check(f"시험 시작은 {site.name_ko} 소유국 {tag}만", len(rows) == 1 and rows[0].startswith(tag), rows[:1])
        else:
            check("플래그 없으면 시험 시작 항목 없음", not any(s.label in labels for s in S.SITES), labels)
            idx = next(i for i in range(dlg._scen_combo.count())
                       if Path(str(dlg._scen_combo.itemData(i))).name == "scenario_2035.json")
            dlg._scen_combo.setCurrentIndex(idx)
            app.processEvents()
            dlg._list.setCurrentRow(0)
        log("dialog", variant=dlg.selected_start_variant, scenario=dlg.selected_scenario_path.name)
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
        state["gen"] = {"on": flow_on, "arcadia": flow_arcadia, "off": flow_off}[a.mode](w)
        drive()

    def step(w):
        w0 = int(w.worker._core.current_week)
        w.worker.request_step_once()
        return (lambda: int(w.worker._core.current_week) > w0 and w.current_diff is not None
                and w.current_diff.settlement is not None and int(w.current_diff.settlement.week) > w0), 120

    def flow_off(w):
        w.worker.set_paused(True)
        st = w.worker._core.state
        r = int(st.region_code_to_idx[S.SITE_CODE])
        check("정상 2035 시작: 섀클턴 주민 1,950명", S.residents(st, r) == 1950, S.residents(st, r))
        check("정상 2035 시작: 시험 블록 없음", st.m5b_settlement == {})
        pnl = w.space_agency_panel
        w.switch_panel(1)
        yield (lambda: True), 1
        check("정상 2035 시작: 정착 탭 숨김", not pnl._tabs.isTabVisible(pnl._settlement_tab_index))
        w0 = int(w.worker._core.current_week)
        w.worker.request_step_once()
        yield (lambda: int(w.worker._core.current_week) > w0), 120
        yield (lambda: w.current_diff is not None and w.current_diff.settlement is None), 30
        check("1주 진행 후에도 정착 탭 숨김", not pnl._tabs.isTabVisible(pnl._settlement_tab_index))

    def flow_on(w):
        w.worker.set_paused(True)
        pnl = w.space_agency_panel
        tab = pnl.settlement_tab
        w.switch_panel(1)
        pnl._tabs.setCurrentIndex(pnl._settlement_tab_index)
        yield (lambda: w.current_diff.settlement is not None), 30
        sv = w.current_diff.settlement
        check("정착 탭 보임", pnl._tabs.isTabVisible(pnl._settlement_tab_index))
        check("무인 시작: 주민 0명", sv.residents == 0, sv.residents)
        check("거주 조건 부족 이유 표시", tab.gate_lbls["HAB"].text().startswith("부족 ✗ [거주 공간]")
              and "거주 모듈이 없습니다" in tab.gate_lbls["HAB"].text(), tab.gate_lbls["HAB"].text())
        check("보내기 버튼 꺼짐 + 이유", not tab.send_btn.isEnabled() and "거주" in tab.preview_lbl.text(),
              tab.preview_lbl.text())
        img = w.grab()
        img.save(str(a.out / "m5b_settlement_app_start.png"))
        QTest.mouseClick(tab.hab_btn, Qt.MouseButton.LeftButton)
        log("거주 모듈 건설 주문", week=int(w.worker._core.current_week))
        built_week = None
        for _ in range(30):
            yield step(w)
            sv = w.current_diff.settlement
            if sv.hab_text.startswith("거주 모듈 1단계"):
                built_week = int(sv.week)
                break
        check("거주 모듈 완공(실제 화물)", built_week is not None, {"week": built_week, "text": sv.hab_text})
        check("완공 후 지원 조건 모두 충족", all(t.text().startswith("충족") for t in tab.gate_lbls.values()),
              [t.text() for t in tab.gate_lbls.values()])
        tab.prof_combo.setCurrentIndex(tab.prof_combo.findData(4))
        tab.count_spin.setValue(200)
        app.processEvents()
        check("보내기 가능 표시", tab.send_btn.isEnabled(), tab.preview_lbl.text())
        log("경로", route=list(sv.route_lines))
        QTest.mouseClick(tab.send_btn, Qt.MouseButton.LeftButton)
        check("클릭 후 다음 주까지 버튼 잠김", not tab.send_btn.isEnabled())
        yield step(w)
        sv = w.current_diff.settlement
        check("출발: 이동 중 200명, 주민 0", sv.in_transit == 200 and sv.residents == 0,
              {"in_transit": sv.in_transit, "where": sv.voyages[0].where_text if sv.voyages else ""})
        h_before = w.worker._core.get_state_hash()
        wk = int(w.worker._core.current_week)
        w._on_save_clicked()
        yield (lambda: save_path.exists() and save_path.stat().st_size > 0), 60
        w._on_load_clicked()
        yield (lambda: w.worker._timeline >= 1), 60
        yield (lambda: w.current_diff is not None and w.current_diff.settlement is not None), 30
        check("이동 중 저장 → 다시 열기: 같은 주·같은 해시·조작국 USA",
              int(w.worker._core.current_week) == wk and w.worker._core.get_state_hash() == h_before
              and int(w.worker.player_country_id) == 0, {"week": wk})
        arrived = None
        for _ in range(12):
            yield step(w)
            sv = w.current_diff.settlement
            log("주", week=int(sv.week), where=[v.where_text for v in sv.voyages], residents=sv.residents)
            if sv.arrived_total == 200:
                arrived = int(sv.week)
                break
        check("섀클턴 도착 200명(한 번만)", arrived is not None and sv.arrived_total == 200, arrived)
        for _ in range(3):
            yield step(w)
        st = w.worker._core.state
        r = S.site_region(st)
        import numpy as np

        bs = np.flatnonzero(st.bldg_region_id == r)
        emp = int(st.bldg_employed_by_prof[bs].sum())
        wages = float(st.bldg_wages_paid[bs].sum())
        rate = float(st.bldg_wage_rate[bs].max())
        res = S.residents(st, r)
        check("고용 ≤ 실제 주민, 임금 ≤ 고용 × 최고 임금률", 0 < emp <= res and 0.0 < wages <= emp * rate + 1e-6,
              {"residents": res, "employed": emp, "wages": round(wages, 2), "max_rate": round(rate, 3)})
        sv = w.current_diff.settlement
        tab.back_prof_combo.setCurrentIndex(tab.back_prof_combo.findData(4))
        tab.back_spin.setValue(20)
        QTest.mouseClick(tab.back_btn, Qt.MouseButton.LeftButton)
        back = None
        over = []  # R2: jobs held beyond the qualified residents left, every week of the withdrawal
        for _ in range(12):
            yield step(w)
            sv = w.current_diff.settlement
            st = w.worker._core.state
            emp_p = st.bldg_employed_by_prof[bs].sum(axis=0)
            have = np.zeros_like(emp_p)
            for p in np.flatnonzero(st.pop_region_id == r):
                have[int(st.pop_profession[p])] += int(st.pop_size[p])
            over.append(int(np.maximum(0, emp_p - have).sum()))
            if sv.returned_total == 20:
                back = int(sv.week)
                break
        check("귀환 20명 도착", back is not None, {"week": back, "residents": sv.residents})
        check("R2: 귀환 중 매주 직업별 고용 ≤ 남은 주민", max(over or [0]) == 0, over)
        w.grab().save(str(a.out / "m5b_settlement_app_end.png"))
        # R2: cut every edge of the base (a test lever on the paused game), refresh the screen from the worker
        st = w.worker._core.state
        cut = [e for e in range(st.edge_id.shape[0]) if r in (int(st.edge_from_region[e]), int(st.edge_to_region[e]))]
        keep = st.edge_capacity_max[cut].copy()
        st.edge_capacity_max[cut] = 0.0
        w._on_state_diff(w.worker.request_initial_snapshot())
        app.processEvents()
        tab.origin_combo.setCurrentIndex(tab.origin_combo.findData(0))
        tab.home_combo.setCurrentIndex(tab.home_combo.findData(0))
        app.processEvents()
        eng = S.dispatch_check(st, 0, 0, 0, int(tab.prof_combo.currentData()), int(tab.count_spin.value()))[0]
        check("R2: 경로 끊김 — 엔진 M5B_NO_ROUTE, 화면은 '경로 없음' 하나, 보내기·귀환 버튼 꺼짐",
              eng == "M5B_NO_ROUTE" and not tab.send_btn.isEnabled() and not tab.back_btn.isEnabled()
              and "경로 없음" in tab.preview_lbl.text() and "보낼 수 있음" not in tab.preview_lbl.text()
              and "경로 없음" in tab.back_lbl.text(),
              {"engine": eng, "preview": tab.preview_lbl.text(), "route": tab.route_lbl.text(),
               "withdraw": tab.back_lbl.text()})
        w.grab().save(str(a.out / "m5b_settlement_app_no_route.png"))
        st.edge_capacity_max[cut] = keep
        w._on_state_diff(w.worker.request_initial_snapshot())
        app.processEvents()
        # R3: the hiring rule's 1,000-week drain of the habitation module (a test lever on the paused game: its
        # workers moved to the reactor, nobody added), then one real week in the window's worker
        st = w.worker._core.state
        hab = next(int(b) for b in bs if st.bldg_idx_to_key[b] == S.HAB_KEY)
        rx = next(int(b) for b in bs if st.bldg_idx_to_key[b] == "building.space_reactor")
        for q in range(1, st.bldg_employed_by_prof.shape[1]):
            k = int(st.bldg_employed_by_prof[hab, q])
            m = min(k, max(0, int(st.bldg_job_slots[rx, q]) - int(st.bldg_employed_by_prof[rx, q])))
            st.bldg_employed_by_prof[hab, q] -= m
            st.bldg_employed_by_prof[rx, q] += m
        S._set_ratio(st, hab)
        S._set_ratio(st, rx)
        drained = int(st.bldg_employed_by_prof[hab].sum())
        people0 = S.residents(st, r) + S.people_in_transit(st)
        yield step(w)
        st = w.worker._core.state
        staffed = [e for e in w.worker._core.last_week_events if e.get("type") == "M5B_HABITATION_STAFFED"]
        hplan = S.habitation_plan(st)
        yield step(w)
        st = w.worker._core.state
        from game.core.constants import LOCAL_HABITATION

        hdef = float(st.region_local_goods[r, LOCAL_HABITATION, 3])
        warn = [x for x in w.current_diff.settlement.warnings if "거주" in x] if hasattr(
            w.current_diff.settlement, "warnings") else []
        check("R3: 비운 거주 모듈이 다음 주에 실제 주민으로 채워지고 그다음 주 거주 부족 0",
              drained == 0 and bool(staffed) and staffed[0]["ok"] and hplan is not None and hplan.ok
              and int(st.bldg_employed_by_prof[hab].sum()) > 0 and hdef == 0.0
              and not any("거주 우선 배정 후에도 부족" in x for x in warn),
              {"drained_staff": drained, "event": staffed[:1], "hab_staff": int(st.bldg_employed_by_prof[hab].sum()),
               "hab_deficit": hdef, "warnings": warn})
        check("R3: 거주 배정으로 사람이 생기지 않음(주민+이동 중 그대로 또는 출생·사망만)",
              abs((S.residents(st, r) + S.people_in_transit(st)) - people0) <= 3,
              {"before": people0, "after": S.residents(st, r) + S.people_in_transit(st)})
        sv = w.current_diff.settlement
        rep["final"] = {"residents": sv.residents, "arrived_total": sv.arrived_total,
                        "returned_total": sv.returned_total, "gates": [t.text() for t in tab.gate_lbls.values()]}

    def flow_arcadia(w):
        w.worker.set_paused(True)
        pnl = w.space_agency_panel
        tab = pnl.settlement_tab
        w.switch_panel(1)
        pnl._tabs.setCurrentIndex(pnl._settlement_tab_index)
        yield (lambda: w.current_diff.settlement is not None), 30
        sv = w.current_diff.settlement
        eur = int(w.worker.player_country_id)
        check("탭 이름과 소유국", pnl._tabs.isTabVisible(pnl._settlement_tab_index) and sv.is_owner
              and pnl._tabs.tabText(pnl._settlement_tab_index) == "아르카디아 여객 (시험)", tab.title_lbl.text())
        check("공식 2035 시작 주민 1,950명", sv.residents == 1950, sv.residents)
        check("만원: 보내기 꺼짐 + 산소·물 이유와 상한 안내", not tab.send_btn.isEnabled()
              and "생명유지 부족" in tab.preview_lbl.text() and "1,538명까지만" in tab.warn_lbl.text(),
              [tab.preview_lbl.text(), tab.warn_lbl.text()])
        shown = " ".join(x.text() for x in (tab.title_lbl, tab.start_lbl, tab.status_lbl, tab.hab_lbl, tab.preview_lbl,
                                            tab.route_lbl, tab.back_lbl, tab.warn_lbl, tab.rule_lbl))
        shown += tab.gate_box.title() + tab.back_box.title()
        check("화면에 섀클턴 문구가 섞이지 않음", "섀클턴" not in shown)
        w.grab().save(str(a.out / "m5b_arcadia_app_start.png"))
        for q, n in ((2, 170), (3, 200), (4, 120), (6, 60)):
            tab.back_prof_combo.setCurrentIndex(tab.back_prof_combo.findData(q))
            tab.back_spin.setValue(n)
            app.processEvents()
            log("귀환", ok=tab.back_btn.isEnabled(), text=tab.back_lbl.text())
            QTest.mouseClick(tab.back_btn, Qt.MouseButton.LeftButton)
            yield step(w)
        sv = w.current_diff.settlement
        check("귀환 4건 접수, 첫 창에서 출발", len(sv.voyages) == 4 and sv.in_transit > 0,
              [v.where_text for v in sv.voyages])
        tab.prof_combo.setCurrentIndex(tab.prof_combo.findData(2))
        tab.count_spin.setValue(20)
        for _ in range(16):
            if tab.send_btn.isEnabled():
                break
            yield step(w)
        check("빈자리와 비축이 생기면 보내기 켜짐", tab.send_btn.isEnabled(), tab.preview_lbl.text())
        sent = int(w.worker._core.current_week)
        log("경로", text=tab.route_lbl.text())
        QTest.mouseClick(tab.send_btn, Qt.MouseButton.LeftButton)
        yield step(w)
        yield step(w)
        h_before, wk = w.worker._core.get_state_hash(), int(w.worker._core.current_week)
        w.grab().save(str(a.out / "m5b_arcadia_app_trip.png"))
        w._on_save_clicked()
        yield (lambda: save_path.exists() and save_path.stat().st_size > 0), 60
        w._on_load_clicked()
        yield (lambda: w.worker._timeline >= 1), 60
        yield (lambda: w.current_diff is not None and w.current_diff.settlement is not None), 30
        check("이동 중 저장 → 다시 열기: 같은 주·같은 해시·조작국 EUR",
              int(w.worker._core.current_week) == wk and w.worker._core.get_state_hash() == h_before
              and int(w.worker.player_country_id) == eur, {"week": wk})
        landed = None
        for _ in range(30):
            yield step(w)
            sv = w.current_diff.settlement
            if landed is None and sv.arrived_total:
                landed = int(sv.week)
            if landed is not None and int(sv.week) >= landed + 3:
                break
        check("아르카디아 도착 20명(한 번만), 9주 이상", landed is not None and sv.arrived_total == 20
              and landed - sent >= 9, {"sent": sent, "landed": landed})
        check("귀환 550명 모두 지구 도착", sv.returned_total == 550, sv.returned_total)
        st = w.worker._core.state
        r = S.site_region(st)
        check("일자리 ≤ 직업별 주민", all(S._job_excess(st, r, q) <= 0 for q in S.SETTLER_PROFESSIONS))
        w.grab().save(str(a.out / "m5b_arcadia_app_end.png"))
        rep["final"] = {"residents": sv.residents, "arrived_total": sv.arrived_total,
                        "returned_total": sv.returned_total, "voyages": [v.where_text for v in sv.voyages]}

    QTimer.singleShot(200, dialog_step)
    from build.m2_app import launch_m2_app

    rep["exit_code"] = launch_m2_app()
    rep["passed"] = "error" not in rep and all(c["ok"] for c in rep["checks"]) and len(rep["checks"]) > 0
    (a.out / f"m5b_settlement_app_{a.mode}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False),
                                                             encoding="utf-8")
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
