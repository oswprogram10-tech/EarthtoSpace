"""Drive the real game window on a Windows desktop and record what happened (Alpha Test 1 GUI check).

Flow per scenario: country select dialog -> main window -> run time -> map layers and a click on a
node -> research order (locked and allowed) -> build order -> save -> play on -> load -> load a broken
file (must be refused and keep the game). Screenshots of the real screen are written per step.

Run from the repository root (not offscreen):
    .venv/Scripts/python tools/gui_smoke_windows.py --out <folder>
Exit code 0 = every check passed; 1 = at least one failed (see the printed table / result.json).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QSurfaceFormat, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton, QTabWidget  # noqa: E402

from game.renderer.picking import VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR  # noqa: E402
from game.ui.country_select import CountrySelectDialog  # noqa: E402
from game.ui.main_window import MainWindow  # noqa: E402
from game.ui.theme import AEROSPACE_TELEMETRY_QSS  # noqa: E402


class Run:
    def __init__(self, app: QApplication, out: Path, tag: str) -> None:
        self.app, self.out, self.tag = app, out, tag
        self.checks: list[dict] = []
        self.shot_no = 0

    def pump(self, seconds: float = 0.2) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def wait(self, cond, timeout: float = 20.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return bool(cond())

    def shot(self, widget, name: str) -> str:
        self.pump(0.3)
        self.shot_no += 1
        path = self.out / f"{self.tag}_{self.shot_no:02d}_{name}.png"
        # widget.grab() renders the window itself (the GL viewport included), never other apps on screen.
        widget.grab().save(str(path))
        return path.name

    def check(self, step: str, ok: bool, detail: str = "", shot: str = "") -> None:
        self.checks.append({"scenario": self.tag, "step": step, "ok": bool(ok), "detail": detail, "screenshot": shot})
        print(f"[{'OK ' if ok else 'FAIL'}] {self.tag:5s} {step}: {detail}", flush=True)


def _button(parent, text: str) -> QPushButton:
    return next(b for b in parent.findChildren(QPushButton) if b.text() == text)


def run_scenario(app: QApplication, out: Path, scenario: str, tag: str) -> list[dict]:
    r = Run(app, out, tag)
    core_week = lambda: int(win.worker._core.state.current_week)  # noqa: E731

    # 1. Scenario / country selection
    dlg = CountrySelectDialog(scenario_path=scenario)
    dlg.show()
    idx = next(i for i in range(dlg._scen_combo.count()) if Path(str(dlg._scen_combo.itemData(i))).name == Path(scenario).name)
    dlg._scen_combo.setCurrentIndex(idx)
    r.pump(0.3)
    dlg._list.setCurrentRow(0)
    shot = r.shot(dlg, "country_select")
    pick_name = dlg._list.currentItem().text() if dlg._list.currentItem() else "?"
    QTest.mouseClick(_button(dlg, next(b.text() for b in dlg.findChildren(QPushButton) if b.text())), Qt.MouseButton.LeftButton)
    r.wait(lambda: dlg.result() == CountrySelectDialog.DialogCode.Accepted, 5)
    r.check("시나리오·국가 선택", dlg.result() == CountrySelectDialog.DialogCode.Accepted,
            f"{Path(str(dlg.selected_scenario_path)).name}, {pick_name} (id {dlg.selected_country_id}), M3={dlg.enable_m3}", shot)

    # 2. Main window
    win = MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=dlg.selected_country_id,
                     start_worker=True, enable_m3=dlg.enable_m3)
    win.show()
    win.raise_()
    win.activateWindow()
    r.wait(lambda: win.current_diff is not None and win.viewport.renderer_status()["frames_drawn"] > 0
           or bool(win.viewport.gpu_error), 15)
    status = win.viewport.renderer_status()
    shot = r.shot(win, "main_window")
    r.check("게임 화면 표시", win.current_diff is not None, f"날짜 {win._lbl_date.text()}", shot)
    r.check("GPU 지도 그리기", bool(status["gpu"]) and int(status["frames_drawn"]) > 0,
            f"{status['renderer'] or status['error']} / 그린 프레임 {status['frames_drawn']}")

    # 3. Time runs
    w0 = core_week()
    QTest.mouseClick(win._speed_group.button(5), Qt.MouseButton.LeftButton)
    ran = r.wait(lambda: core_week() >= w0 + 6, 60)
    QTest.mouseClick(win._speed_group.button(0), Qt.MouseButton.LeftButton)
    r.pump(1.0)
    w_paused = core_week()
    r.pump(1.5)
    shot = r.shot(win, "time_running")
    r.check("시간 진행", ran, f"{w0}주 → {w_paused}주, 화면 날짜 {win._lbl_date.text()}", shot)
    r.check("일시정지", core_week() == w_paused, f"정지 후 1.5초 동안 {w_paused}주 유지")

    # 4. Map: layers and a click on a node
    frames_before = int(win.viewport.renderer_status()["frames_drawn"])
    for btn, layer in ((win._btn_layer_earth, VIEW_LAYER_EARTH), (win._btn_layer_solar, VIEW_LAYER_SOLAR),
                       (win._btn_layer_orbit, VIEW_LAYER_ORBIT)):
        QTest.mouseClick(btn, Qt.MouseButton.LeftButton)
        r.pump(0.3)
        assert win.viewport._view_layer == layer
    r.check("지도 시점 전환", int(win.viewport.renderer_status()["frames_drawn"]) > frames_before,
            f"지구·태양계·지구 궤도 전환, 프레임 {frames_before} → {win.viewport.renderer_status()['frames_drawn']}")
    # Zoom with the mouse wheel around the centre, then pan with a right-button drag.
    vp = win.viewport
    pos0 = {sn.region_idx: (sn.px, sn.py) for sn in vp._screen_nodes}
    centre = QPointF(vp.width() / 2.0, vp.height() / 2.0)
    for _ in range(3):
        ev = QWheelEvent(centre, vp.mapToGlobal(centre), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(vp, ev)
    r.pump(0.4)
    zoom_after = vp.view_transform()[0]
    start = QPoint(int(vp.width() / 2), int(vp.height() / 2))
    QTest.mousePress(vp, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, start)
    for k in range(1, 7):
        QTest.mouseMove(vp, start + QPoint(10 * k, 6 * k))
        r.pump(0.03)
    QTest.mouseRelease(vp, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, start + QPoint(60, 36))
    r.pump(0.4)
    z, pan_x, pan_y = vp.view_transform()
    pos1 = {sn.region_idx: (sn.px, sn.py) for sn in vp._screen_nodes}
    moved = sum(1 for k, v in pos1.items() if k in pos0 and (abs(v[0] - pos0[k][0]) > 5 or abs(v[1] - pos0[k][1]) > 5))
    shot = r.shot(win, "map_zoom_pan")
    r.check("지도 확대·이동", zoom_after > 1.4 and abs(pan_x) > 30 and abs(pan_y) > 15 and moved == len(pos1) > 0,
            f"휠 3칸 → 배율 {zoom_after:.2f}, 오른쪽 드래그 → 이동 ({pan_x:.0f}, {pan_y:.0f})px, 노드 {moved}/{len(pos1)}개 위치 변경", shot)
    owned = {rg.region_id for rg in win.current_diff.regions if rg.owner_country_id == win.worker.player_country_id} \
        if hasattr(win.current_diff, "regions") else set()
    nodes = [sn for sn in win.viewport._screen_nodes if sn.explored]
    target = next((sn for sn in nodes if sn.region_idx in owned), nodes[0] if nodes else None)
    picked = []
    win.viewport.region_selected.connect(picked.append)
    if target is not None:
        QTest.mouseClick(win.viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(target.px), int(target.py)))
        r.pump(0.5)
    shot = r.shot(win, "map_click")
    r.check("지도 클릭 선택(확대·이동 상태)", bool(picked) and picked[-1] == (target.region_idx if target else -2),
            f"{target.name if target else '-'} 클릭 → 선택 {picked[-1] if picked else '없음'}", shot)

    # 4b. M4-1 3D globe: open, cursor zoom, drag rotate, hover pick, frame times, back to the node view
    QTest.mouseClick(win._btn_layer_globe, Qt.MouseButton.LeftButton)
    r.wait(lambda: win.globe is not None and (win.globe.frames_drawn > 0 or bool(win.globe.gpu_error)), 20)
    g = win.globe
    r.pump(0.3)
    gst = g.renderer_status() if g is not None else {"gpu": False, "frames_drawn": 0, "error": win.globe_error}
    shot = r.shot(win, "globe_open")
    r.check("3D 지구본 열기", g is not None and win._view_stack.currentWidget() is g and bool(gst["gpu"])
            and int(gst["frames_drawn"]) > 0, f"{gst}", shot)
    if g is not None and g.using_gpu:
        from game.renderer.globe.camera import latlon_at_ndc, ndc_of_pixel, wrap_deg

        gw, gh = g.width(), g.height()
        cur = QPointF(gw * 0.58, gh * 0.45)
        ndc = ndc_of_pixel(cur.x(), cur.y(), gw, gh)
        d0 = g.camera.distance
        before = latlon_at_ndc(g.camera.snapshot(), *ndc, gw / gh)
        for _ in range(4):
            ev = QWheelEvent(cur, g.mapToGlobal(cur), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                             Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(g, ev)
        r.pump(0.3)
        after = latlon_at_ndc(g.camera.snapshot(), *ndc, gw / gh)
        err = max(abs(after[0] - before[0]), abs(wrap_deg(after[1] - before[1]))) if before and after else 99.0
        shot = r.shot(win, "globe_zoom")
        r.check("지구본 휠 확대(커서 고정)", g.camera.distance < d0 * 0.7 and err < 0.1,
                f"거리 {d0:.2f} → {g.camera.distance:.2f}, 커서 아래 위경도 오차 {err:.4f}°, LOD {g.lod.level}", shot)
        yaw0 = g.camera.yaw_deg
        start = QPoint(int(gw / 2), int(gh / 2))
        QTest.mousePress(g, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        for k in range(1, 9):
            QTest.mouseMove(g, start + QPoint(12 * k, 0))
            r.pump(0.02)
        QTest.mouseRelease(g, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(96, 0))
        r.pump(0.3)
        r.check("지구본 드래그 회전", abs(wrap_deg(g.camera.yaw_deg - yaw0)) > 1.0, f"경도 {yaw0:.1f} → {g.camera.yaw_deg:.1f}")
        # Send the move straight to the widget: moving the real cursor depends on the OS (no event when the
        # cursor already sits there or another window is on top).
        hp = QPointF(start.x() - 40, start.y() + 20)
        QApplication.sendEvent(g, QMouseEvent(QEvent.Type.MouseMove, hp, g.mapToGlobal(hp), Qt.MouseButton.NoButton,
                                              Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        r.pump(0.3)
        expect = g.pick_at(start.x() - 40, start.y() + 20)
        r.check("지구본 마우스 위치 프로빈스", expect >= 0 and g.hover_dense == expect,
                f"프로빈스 {g.geo.province_codes[expect] if expect >= 0 else '-'}, 상태줄 '{win._lbl_status.text()}'")
        def _frames(n: int) -> tuple[list[float], list[float]]:
            times, paints = [], []
            for _k in range(n):
                g.camera.rotate_by(4, 0, gh)
                t0 = time.perf_counter()
                g.repaint()
                app.processEvents()
                times.append((time.perf_counter() - t0) * 1000.0)
                paints.append(g.last_frame_ms)
            return sorted(times), sorted(paints)

        def _stats(v: list[float]) -> str:
            return f"평균 {sum(v) / len(v):.1f}·P95 {v[int(len(v) * 0.95) - 1]:.1f}·최대 {v[-1]:.1f}ms"

        first_t, first_p = _frames(90)   # new area: label glyphs reach the GPU glyph cache for the first time
        times, paints = _frames(90)      # same rotation continued
        mean, p95 = sum(times) / len(times), times[int(len(times) * 0.95) - 1]
        pmean, pp95 = sum(paints) / len(paints), paints[int(len(paints) * 0.95) - 1]
        r.check("지구본 프레임 시간(실제 창, 라벨 포함)", p95 < 33.4 and pp95 < 16.7,
                f"처음 90프레임: 화면 갱신 {_stats(first_t)}, 그리기 {_stats(first_p)} / 다음 90프레임: 화면 갱신 {_stats(times)}"
                f"(모니터 60Hz 대기 포함), 그리기 {_stats(paints)} (LOD {g.lod.level}, {gw}x{gh})")
    QTest.mouseClick(win._btn_layer_orbit, Qt.MouseButton.LeftButton)
    r.pump(0.3)
    r.check("지구본 → 노드 화면 복귀", win._view_stack.currentWidget() is win.viewport and win.viewport._view_layer == VIEW_LAYER_ORBIT)

    # 5. Research: a locked tech cannot be ordered, an allowed one can
    win.switch_panel(1)
    sp = win.space_agency_panel
    tabs = sp.findChildren(QTabWidget)[0]
    tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.tabText(i).startswith("기술 트리")))
    r.pump(0.3)
    table = sp._tech_table
    locked_row = next((i for i in range(table.rowCount()) if table.item(i, 2).text() == "잠김"), -1)
    ok_row = next((i for i in range(table.rowCount()) if table.item(i, 2).text() == "가능"), -1)
    if locked_row >= 0:
        table.selectRow(locked_row)
        r.pump(0.3)
        locked_ok = not sp._tech_btn.isEnabled() and sp._tech_lock_lbl.text().startswith("연구 불가")
        shot = r.shot(win, "tech_locked")
        r.check("잠긴 기술 착수 막힘", locked_ok, f"{table.item(locked_row, 0).text()}: 버튼 비활성, '{sp._tech_lock_lbl.text()}'", shot)
    if ok_row >= 0:
        name = table.item(ok_row, 0).text()
        table.selectRow(ok_row)
        r.pump(0.2)
        QTest.mouseClick(sp._tech_btn, Qt.MouseButton.LeftButton)
        QTest.mouseClick(win._speed_group.button(1), Qt.MouseButton.LeftButton)
        started = r.wait(lambda: name in sp._tech_status_lbl.text(), 20)
        QTest.mouseClick(win._speed_group.button(0), Qt.MouseButton.LeftButton)
        r.pump(1.0)
        shot = r.shot(win, "tech_started")
        r.check("기술 연구 착수", started, f"{name} → '{sp._tech_status_lbl.text()}'", shot)
    else:
        r.check("기술 연구 착수", False, "착수 가능한 기술 없음")

    # 6. Build: +1 level on a building in a region the player owns
    win.switch_panel(0)
    ri = win.region_inspector
    r.pump(0.3)
    st = win.worker._core.state
    p_cid = win.worker.player_country_id
    own_regions = [i for i in range(ri._region_combo.count())
                   if int(st.region_owner_country_id[int(ri._region_combo.itemData(i))]) == p_cid] \
        if ri._region_combo.count() and isinstance(ri._region_combo.itemData(0), int) else []
    if own_regions:
        ri._region_combo.setCurrentIndex(own_regions[0])
    ri._tabs.setCurrentIndex(1)
    r.pump(0.3)
    if ri._bldg_table.rowCount():
        ri._bldg_table.selectRow(0)
    def _player_builds() -> int:
        return sum(1 for _w, cmds in win.worker._core.executed_commands_history for c in cmds
                   if type(c).__name__ == "BuildModuleCommand" and int(c.country_id) == p_cid)

    b_before = _player_builds()
    q_before = len([q for q in st.construction_queue if not q.get("completed")])
    rej_seen: list[str] = []
    win.worker.status_message.connect(rej_seen.append)
    QTest.mouseClick(_button(ri, "증설 (+1 레벨)"), Qt.MouseButton.LeftButton)
    QTest.mouseClick(win._speed_group.button(1), Qt.MouseButton.LeftButton)
    queued = r.wait(lambda: _player_builds() > b_before or any("거부" in m for m in rej_seen), 20)
    QTest.mouseClick(win._speed_group.button(0), Qt.MouseButton.LeftButton)
    r.pump(1.0)
    q_after = len([q for q in win.worker._core.state.construction_queue if not q.get("completed")])
    shot = r.shot(win, "build_order")
    r.check("건설 명령", queued and _player_builds() > b_before,
            f"{ri._region_combo.currentText()} 첫 건물 증설: 플레이어 건설 명령 적용 {b_before} → {_player_builds()}건,"
            f" 전체 건설 대기열 {q_before} → {q_after}"
            + (f", 거부: {[m for m in rej_seen if '거부' in m]}" if any("거부" in m for m in rej_seen) else ""), shot)

    # 7. Save
    save_path = out / f"{tag}_save.sgs"
    saved: list[str] = []
    win.worker.save_finished.connect(saved.append)
    orig_save, orig_open, orig_warn = QFileDialog.getSaveFileName, QFileDialog.getOpenFileName, QMessageBox.warning
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(save_path), ""))
    try:
        QTest.mouseClick(_button(win, "저장"), Qt.MouseButton.LeftButton)
        ok = r.wait(lambda: bool(saved), 20)
    finally:
        QFileDialog.getSaveFileName = orig_save
    saved_week = core_week()
    saved_hash = win.worker._core.state.compute_state_hash()
    r.check("저장", ok and save_path.is_file(), f"{save_path.name} {save_path.stat().st_size if save_path.is_file() else 0} B, {saved_week}주")

    # 8. Play on, then load
    QTest.mouseClick(win._speed_group.button(5), Qt.MouseButton.LeftButton)
    r.wait(lambda: core_week() >= saved_week + 4, 60)
    QTest.mouseClick(win._speed_group.button(0), Qt.MouseButton.LeftButton)
    r.pump(1.0)
    played_week = core_week()
    loaded: list[object] = []
    win.worker.load_finished.connect(loaded.append)
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(save_path), ""))
    try:
        QTest.mouseClick(_button(win, "불러오기"), Qt.MouseButton.LeftButton)
        ok = r.wait(lambda: bool(loaded), 30)
    finally:
        QFileDialog.getOpenFileName = orig_open
    r.pump(0.8)
    shot = r.shot(win, "loaded")
    same = win.worker._core.state.compute_state_hash() == saved_hash
    r.check("불러오기", ok and core_week() == saved_week and same,
            f"{played_week}주에서 불러오기 → {core_week()}주, 상태 해시 일치 {same}, 화면 날짜 {win._lbl_date.text()}", shot)

    # 9. Broken save: refused, game kept, reason shown
    bad = out / f"{tag}_broken.sgs"
    bad.write_bytes(save_path.read_bytes()[: max(16, save_path.stat().st_size // 3)])
    warned: list[str] = []
    QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(str(a[2]) if len(a) > 2 else "") or QMessageBox.StandardButton.Ok)
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(bad), ""))
    core_before = win.worker._core
    try:
        QTest.mouseClick(_button(win, "불러오기"), Qt.MouseButton.LeftButton)
        r.wait(lambda: bool(warned), 20)
    finally:
        QFileDialog.getOpenFileName = orig_open
        QMessageBox.warning = orig_warn
    r.pump(0.5)
    shot = r.shot(win, "broken_load")
    kept = win.worker._core is core_before and core_week() == saved_week
    r.check("손상 파일 불러오기 거부", bool(warned) and kept,
            f"게임 유지 {kept}, 안내: {warned[0].splitlines()[2] if warned and len(warned[0].splitlines()) > 2 else warned}; 상태줄 '{win._lbl_status.text()[:80]}'", shot)

    win.close()
    r.pump(0.5)
    return r.checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenarios", nargs="*", default=["data/scenario_1957.json", "data/scenario_2035.json"])
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyleSheet(AEROSPACE_TELEMETRY_QSS)
    print(f"platform={app.platformName()}")

    checks: list[dict] = []
    for sc in args.scenarios:
        checks += run_scenario(app, out, sc, Path(sc).stem.replace("scenario_", ""))
    (out / "result.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [c for c in checks if not c["ok"]]
    print(f"RESULT: {len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
