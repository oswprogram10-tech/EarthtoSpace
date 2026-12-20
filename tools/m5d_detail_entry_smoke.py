"""M5-D detail map R2: drive the player's own entry point, build/m2_app.py, to the detail map and back.

launch_m2_app() runs unchanged (OpenGL 3.3 core format, Numba warm-up, the country dialog, MainWindow with its
simulation worker). Timers act like the player: pick "1836년 지구 지도 시작" and the first country in the
dialog, click Jeolla on the globe, press "상세 지도(시험)", grab a frame, press "지구본으로 돌아가기", click
the 지구 tab (R3: the button must go and a direct call must be refused), the 지구본 3D tab, then the
water at 35N 125E (the button must go), then close the window. Writes entry_smoke.json (+ a JPG).

    --inject-gl-failure (R4, test only): the first detail entry's GL context creation fails (in this process
    only, no game code involved); the page must say so in Korean, go back, and the next entry must be normal.

    --qa-views FILE (R2-QA): after the first round trip, for every state of the file (tools/m5d_detail_compare.py
    --views format) click that state on the globe at its scene's centre, press the detail button, set each fixed
    camera on the page's own GL widget, grab real_<state>_<view>.jpg, and go back to the globe.

    EARTHTOSPACE_DETAIL_MAP=1 is set by this script (EARTHTOSPACE_DETAIL_SCENES picks the scene folder).
    Linux/cloud: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5d_detail_entry_smoke.py --out OUT
    Windows:     .venv\\Scripts\\python tools/m5d_detail_entry_smoke.py --out OUT
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--inject-gl-failure", action="store_true")
    ap.add_argument("--qa-views", type=Path)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    os.environ["EARTHTOSPACE_DETAIL_MAP"] = "1"
    os.chdir(ROOT)
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)
    rep: dict = {"steps": []}

    def log(msg, **kw):
        rep["steps"].append(dict(step=msg, **kw))

    def find(cls_name):
        return next((w for w in app.topLevelWidgets() if type(w).__name__ == cls_name and w.isVisible()), None)

    def pump(n=3):
        for _ in range(n):
            app.processEvents()

    def dialog_step():
        dlg = find("CountrySelectDialog")
        if dlg is None:
            QTimer.singleShot(200, dialog_step)
            return
        combo = dlg._scen_combo
        idx = next(i for i in range(combo.count()) if Path(str(combo.itemData(i))).name == "scenario_1836.json")
        combo.setCurrentIndex(idx)
        pump()
        dlg._list.setCurrentRow(0)
        log("dialog", scenario=str(dlg.selected_scenario_path.name), country=dlg._list.currentItem().text())
        dlg._accept_selected()
        QTimer.singleShot(1500, window_step)

    def click_globe(w, lat, lon):
        g = w.globe
        g.look_at(lat, lon, 0.35)
        pump()
        g.grabFramebuffer()
        QTest.mouseClick(g, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(g.width() // 2, g.height() // 2))
        pump()

    armed = {"on": False, "fired": 0}

    def inject():
        """One-shot: the next moderngl.create_context called from the detail GL widget raises (test only)."""
        import inspect

        import moderngl

        from game.renderer.detail_map.view import DetailGL

        real = moderngl.create_context

        def create_context(*args, **kw):
            caller = inspect.currentframe().f_back
            if armed["on"] and isinstance(caller.f_locals.get("self"), DetailGL):
                armed["on"] = False
                armed["fired"] += 1
                raise RuntimeError(r"injected: GLXBadFBConfig C:\Users\tester\local_data\m5d_detail_kit")
            return real(*args, **kw)

        moderngl.create_context = create_context

    def globe_state(w):
        g = w.globe
        b = w._layer_group.checkedButton()
        return {"camera": [g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance],
                "selected": w._selected_readonly_code(), "tab": b.text() if b is not None else "",
                "page_globe": w._view_stack.currentWidget() is g, "button": not w._btn_detail_map.isHidden()}

    def gl_failure_round(w):
        from game.renderer.detail_map.view import GL_FAILED_MESSAGE

        before = globe_state(w)
        armed["on"] = True
        QTest.mouseClick(w._btn_detail_map, Qt.MouseButton.LeftButton)
        pump(8)
        v = w._detail_view
        shown = [v.lbl_title.text(), v.lbl_message.text(), w._lbl_status.text()] if v is not None else []
        w.grab().save(str(a.out / "entry_smoke_gl_failure.jpg"), "JPG", 88)
        log("enter with injected GL failure", injected=armed["fired"], on_detail_page=v is not None,
            page_failure_message=(v.failure == GL_FAILED_MESSAGE) if v is not None else False,
            status_is_failure_message=w._lbl_status.text() == GL_FAILED_MESSAGE,
            normal_title_gone=all("표시 전용" not in t for t in shown[:1]),
            message_visible=(v is not None and not v.lbl_message.isHidden()),
            gl_area_hidden=(v is not None and v.gl.isHidden()),
            raw_text_shown=any(k in t for t in shown for k in ("injected", "GLX", "Users", "local_data", "Error")),
            back_button=(v is not None and v.btn_back.isVisible()), title=shown[:1], status=w._lbl_status.text())
        if v is not None:
            QTest.mouseClick(v.btn_back, Qt.MouseButton.LeftButton)
            pump(4)
        after = globe_state(w)
        log("back after GL failure", same_camera=after["camera"] == before["camera"],
            same_selection=after["selected"] == before["selected"], same_tab=after["tab"] == before["tab"],
            **{k: after[k] for k in ("page_globe", "tab", "button")}, status=w._lbl_status.text())
        QTest.mouseClick(w._btn_detail_map, Qt.MouseButton.LeftButton)
        pump(6)
        v = w._detail_view
        ok = v is not None and v.gl is not None and v.gl.renderer is not None
        img = v.gl.grabFramebuffer() if ok else None
        varied = False
        if img is not None:
            img.save(str(a.out / "entry_smoke_reentry_detail.jpg"), "JPG", 88)
            px = {img.pixel(x, y) for x in range(0, img.width(), 37) for y in range(0, img.height(), 37)}
            varied = len(px) > 20  # a drawn scene, not one flat colour
        log("re-enter after GL failure", renderer=ok, gl_error=(v.gl.error if v is not None else ""),
            failure=(v.failure if v is not None else ""), first_frame_drawn=varied,
            normal_title=(v is not None and "표시 전용" in v.lbl_title.text()), status=w._lbl_status.text())
        if v is not None:
            QTest.mouseClick(v.btn_back, Qt.MouseButton.LeftButton)
            pump(3)
        log("back after re-entry", **globe_state(w))

    def qa_round(w):
        from game.renderer.detail_map import scenes_dir

        views = json.loads(a.qa_views.read_text(encoding="utf-8"))
        for sid, vs in views.items():
            raw = json.loads((scenes_dir() / f"{sid}.json").read_text(encoding="utf-8"))
            lat, lon = raw["centre_latlon"]
            click_globe(w, lat, lon)
            sel = w._selected_readonly_code()
            QTest.mouseClick(w._btn_detail_map, Qt.MouseButton.LeftButton)
            pump(5)
            v = w._detail_view
            ok = v is not None and v.gl is not None and v.gl.camera is not None
            shots = {}
            for name, c in vs.items():
                if not ok:
                    break
                cam = v.gl.camera
                cam.tx, cam.tz = c["target"]
                cam.ty, cam.distance, cam.pitch_deg, cam.yaw_deg = c["ty"], c["distance"], c["pitch_deg"], c["yaw_deg"]
                img = v.gl.grabFramebuffer()
                img.save(str(a.out / f"real_{sid}_{name}.jpg"), "JPG", 90)
                shots[name] = {k: v.gl.last_stats.get(k) for k in ("triangles", "draw_calls", "instances")}
            log("qa views", state=sid, selected=sel, entered=ok, title=(v.lbl_title.text() if v is not None else ""),
                assets=(v.lbl_assets.toolTip() if v is not None else ""), shots=shots)
            if v is not None:
                QTest.mouseClick(v.btn_back, Qt.MouseButton.LeftButton)
                pump(3)
        log("after qa views", **globe_state(w))

    def window_step():
        w = find("MainWindow")
        if w is None or w.globe is None:
            QTimer.singleShot(300, window_step)
            return
        try:
            g = w.globe
            log("window", gpu=g.renderer_status()["gpu"], renderer=g.renderer_status()["renderer"],
                year=w.scenario_meta.start_year)
            click_globe(w, 35.3609, 126.4433)
            log("click Jeolla", selected=w._selected_readonly_code(), button=not w._btn_detail_map.isHidden())
            if a.inject_gl_failure:
                gl_failure_round(w)
            QTest.mouseClick(w._btn_detail_map, Qt.MouseButton.LeftButton)
            pump(5)
            v = w._detail_view
            ok = v is not None and v.gl is not None
            img = v.gl.grabFramebuffer() if ok else None
            if img is not None:
                img.save(str(a.out / "entry_smoke_detail.jpg"), "JPG", 88)
            log("enter", entered=ok, gl_error=(v.gl.error if ok else w.detail_map_error),
                stats=(v.gl.last_stats if ok else {}), title=(v.lbl_title.text() if v is not None else ""))
            if v is not None:
                QTest.mouseClick(v.btn_back, Qt.MouseButton.LeftButton)
                pump(3)
            log("back", on_globe=w._view_stack.currentWidget() is g and w._detail_view is None,
                selected=w._selected_readonly_code(), button=not w._btn_detail_map.isHidden())
            if a.qa_views:
                qa_round(w)
                click_globe(w, 35.3609, 126.4433)  # Jeolla again for the R3 tab checks below
            # R3: Beopseongpo selected, then the 지구 tab: the button goes; neither it nor a direct call opens
            QTest.mouseClick(w._btn_layer_earth, Qt.MouseButton.LeftButton)
            pump(3)
            w._btn_detail_map.click()
            pump(3)
            log("지구 tab", on_viewport=w._view_stack.currentWidget() is w.viewport,
                earth_tab=w._btn_layer_earth.isChecked(), button=not w._btn_detail_map.isHidden(),
                stale_press_opened=w._detail_view is not None,
                direct_call_opened=bool(w.enter_detail_map("hist1836.JOS_JEOLLA")))
            QTest.mouseClick(w._btn_layer_globe, Qt.MouseButton.LeftButton)
            pump(3)
            log("지구본 3D tab", on_globe=w._view_stack.currentWidget() is g, globe_tab=w._btn_layer_globe.isChecked(),
                selected=w._selected_readonly_code(), button=not w._btn_detail_map.isHidden())
            click_globe(w, 35.0, 125.0)
            log("click water 35N 125E", selected=w._selected_readonly_code(), button=not w._btn_detail_map.isHidden())
        except Exception:  # record and still close the window
            rep["error"] = traceback.format_exc()
        w.close()
        app.quit()

    QTimer.singleShot(200, dialog_step)
    if a.inject_gl_failure:
        inject()
    from build.m2_app import launch_m2_app

    rep["exit_code"] = launch_m2_app()
    (a.out / "entry_smoke.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0 if "error" not in rep else 1


if __name__ == "__main__":
    raise SystemExit(main())
