"""M5-D giants view: drive the real game entry point (build/m2_app.py) and record the observation flow.

The country-select dialog is accepted automatically (scenario and country from the arguments) and the Qt event
loop runs a script instead of waiting for a player: open the solar view, click each giant's mark with a real
mouse click, capture the observation page, press "태양계로 돌아가기", and check that the game state hash, the
viewport's own GL picture and the existing node positions are what they were. Writes JPG captures and
giants_capture.json to --out. Reads only local files; changes no game data, save or setting.

Needs a GL 3.3 window. Linux:
    QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5d_giants_capture.py --out OUT
Windows: .venv\\Scripts\\python tools/m5d_giants_capture.py --out OUT
Switch: --mode 1 (GPU, default) | low | off (counter-example: nothing installed, nothing drawn).
R2 steps (when the view is on): Jupiter -> Neptune through the page's body combo (moons/status must follow), and
with --inject-shader-error a broken fragment shader for one more open (the real compile-failure path: the page
must close, the solar view return, and the wrapped notice show the low-spec way). --size WxH sets the window;
run with QT_SCALE_FACTOR=1.25 for a 125% window.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def pump(app, seconds: float = 0.3) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def img_sha(img) -> str:
    img = img.convertToFormat(img.Format.Format_RGBA8888)
    ptr = img.constBits()
    return hashlib.sha256(bytes(ptr)[: img.sizeInBytes()]).hexdigest()


def run(args) -> dict:
    if args.mode == "off":
        os.environ.pop("EARTHTOSPACE_GIANTS_VIEW", None)
    else:
        os.environ["EARTHTOSPACE_GIANTS_VIEW"] = args.mode
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel

    import build.m2_app as m2
    from game.renderer.picking import VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import VIEW_LAYER_GLOBE, MainWindow

    scenario = ROOT / "data" / f"scenario_{args.scenario}.json"
    codes = [c["code"] for c in json.loads(scenario.read_text(encoding="utf-8"))["countries"]]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"scenario": args.scenario, "mode": args.mode, "country": args.country, "bodies": {}}

    def fake_exec(dlg):
        # the dialog's own controls: scenario combo, country row, "캠페인 시작" (M3 default follows the scenario)
        combo = dlg._scen_combo
        combo.setCurrentIndex(next(i for i in range(combo.count()) if Path(combo.itemData(i)).name == scenario.name))
        dlg._list.setCurrentRow(codes.index(args.country))
        dlg._accept_selected()
        return CountrySelectDialog.DialogCode.Accepted

    def scripted_exec(app):
        win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
        win.resize(*args.size)
        t0 = time.monotonic()
        while win.current_diff is None and time.monotonic() - t0 < 60:
            pump(app, 0.1)
        win.worker.set_paused(True)
        pump(app, 1.0)
        core = win.worker._core
        with win.worker._core_lock:
            h0 = core.state.compute_state_hash()
        report["giants_module_imported"] = "game.giants_view" in sys.modules
        report["controller"] = getattr(win, "giants_view", None) is not None
        report["solar_unlocked"] = bool(win.layer_unlocked(VIEW_LAYER_SOLAR))
        # the other existing pictures, to compare ON against OFF: earth / orbit node views and the globe
        fbs = {}
        for name, layer in (("earth", VIEW_LAYER_EARTH), ("orbit", VIEW_LAYER_ORBIT)):
            if win.layer_unlocked(layer):
                win.switch_layer(layer)
                pump(app, 0.6)
                fbs[name] = img_sha(win.viewport.grabFramebuffer())
        if win.scenario_meta.has_geography:
            win.switch_layer(VIEW_LAYER_GLOBE)
            pump(app, 2.0)
            if win.globe is not None:
                fbs["globe"] = img_sha(win.globe.grabFramebuffer())
                win.grab().save(str(out / f"{args.scenario}_{args.mode}_globe.jpg"), "JPG", 85)
        report["other_views_fb_sha"] = fbs
        if not report["solar_unlocked"]:
            ctl = getattr(win, "giants_view", None)
            report["solar_active"] = bool(ctl.solar_active()) if ctl is not None else None
            if ctl is not None:
                report["open_refused"] = ctl.open("jupiter") is False and ctl.page is None
            with win.worker._core_lock:
                report["state_hash_unchanged"] = core.state.compute_state_hash() == h0
            win.close()
            return 0
        win.switch_layer(VIEW_LAYER_SOLAR)
        pump(app, 0.8)
        vp = win.viewport
        week0 = int(win.current_diff.tick.week) if hasattr(win.current_diff.tick, "week") else None
        fb0, lp0 = vp.capture_frame()
        report["viewport_fb_sha_before"] = img_sha(fb0)
        report["nodes_before"] = [(n.region_idx, round(n.px, 3), round(n.py, 3)) for n in lp0[2]]
        win.grab().save(str(out / f"{args.scenario}_{args.mode}_solar.jpg"), "JPG", 90)
        ctl = getattr(win, "giants_view", None)
        if ctl is not None:
            report["marks"] = [(k, round(x, 1), round(y, 1)) for k, x, y in ctl.marks()]
            report["overlay_paints"] = ctl.overlay.paint_count
            for key, x, y in ctl.marks():
                QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(round(x)), int(round(y))))
                pump(app, 1.2)
                page = ctl.page
                rec = {"opened": page is not None and win._view_stack.currentWidget() is page}
                if page is not None:
                    surf = page.surface
                    rec["path"] = type(surf).__name__
                    rec["frames_drawn"] = int(surf.frames_drawn)
                    rec["error"] = surf.error
                    win.grab().save(str(out / f"{args.scenario}_{args.mode}_{key}.jpg"), "JPG", 92)
                    QTest.mouseClick(page.btn_back, Qt.MouseButton.LeftButton)
                    pump(app, 0.6)
                rec["back_on_solar"] = ctl.page is None and win._view_stack.currentWidget() is vp
                rec["status"] = win._lbl_status.text()
                report["bodies"][key] = rec
            # R2: switch bodies inside the page and check that moons and status follow the body shown now
            jx, jy = next((x, y) for k, x, y in ctl.marks() if k == "jupiter")
            QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(round(jx)), int(round(jy))))
            pump(app, 1.0)
            page = ctl.page
            sw = {"jupiter_info_has_io": "이오" in page.lbl_info.text()}
            page.combo_body.setCurrentIndex(page.combo_body.findData("neptune"))
            pump(app, 1.0)
            info = page.lbl_info.text()
            sw.update({"key": page.key, "neptune_info_has_triton": "트리톤" in info,
                       "old_moons_left": [m for m in ("이오", "유로파", "가니메데", "칼리스토") if m in info],
                       "status": win._lbl_status.text(), "frames_drawn": int(page.surface.frames_drawn)})
            win.grab().save(str(out / f"{args.scenario}_{args.mode}_switch_neptune.jpg"), "JPG", 92)
            QTest.mouseClick(page.btn_back, Qt.MouseButton.LeftButton)
            pump(app, 0.6)
            sw["back_on_solar"] = ctl.page is None and win._view_stack.currentWidget() is vp
            report["switch_jupiter_to_neptune"] = sw
            if args.inject_shader_error:
                import game.giants_view.shading as shading

                good = shading.FRAG
                shading.FRAG = good.replace("void main(){", "void main(){ injected_r2_capture_error;", 1)
                QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(round(jx)), int(round(jy))))
                pump(app, 1.5)
                shading.FRAG = good
                n = ctl.notice
                fail = {"page_closed": ctl.page is None, "back_on_solar": win._view_stack.currentWidget() is vp,
                        "notice_visible": n.isVisible(), "notice_rect": n.geometry().getRect(),
                        "viewport_rect": vp.rect().getRect(), "notice_text": n.label.text(),
                        "label_w": n.label.width(), "scroll_view_w": n.scroll.viewport().width(),
                        "scroll_view_h": n.scroll.viewport().height(), "label_h": n.label.height(),
                        "vbar_max": n.scroll.verticalScrollBar().maximum(), "status_full": win._lbl_status.text(),
                        "status_shown": QLabel.text(win._lbl_status), "dpr": win.devicePixelRatioF()}
                win.grab().save(str(out / f"{args.scenario}_{args.mode}_failure_notice.jpg"), "JPG", 92)
                QTest.mouseClick(n.btn_close, Qt.MouseButton.LeftButton)
                pump(app, 0.3)
                fail["closed_by_button"] = not n.isVisible()
                report["injected_failure"] = fail
            report["counters"] = dict(ctl.counters)
            report["last_error"] = ctl.last_error
        else:
            # counter-example: click where the marks would be; nothing must open
            from game.giants_view.overlay import mark_positions, solar_centre_scale
            from game.giants_view.spec import load_spec

            z, px, py = vp.view_transform()
            for key, x, y in mark_positions(load_spec(), 0, *solar_centre_scale(vp.width(), vp.height(), z, px, py)):
                QTest.mouseClick(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x), int(y)))
                pump(app, 0.3)
                report["bodies"][key] = {"opened": win._view_stack.currentWidget() is not vp}
        pump(app, 0.5)
        fb1, lp1 = vp.capture_frame()
        report["viewport_fb_sha_after"] = img_sha(fb1)
        report["nodes_after"] = [(n.region_idx, round(n.px, 3), round(n.py, 3)) for n in lp1[2]]
        with win.worker._core_lock:
            report["state_hash_unchanged"] = core.state.compute_state_hash() == h0
        report["week0"] = week0
        report["gl"] = vp.renderer_status()
        win.close()
        return 0

    CountrySelectDialog.exec = fake_exec
    QApplication.exec = scripted_exec
    m2.QApplication.exec = scripted_exec
    rc = m2.launch_m2_app()
    report["exit_code"] = rc
    report["viewport_fb_unchanged"] = report.get("viewport_fb_sha_before") == report.get("viewport_fb_sha_after")
    report["nodes_unchanged"] = report.get("nodes_before") == report.get("nodes_after")
    (out / f"giants_capture_{args.scenario}_{args.mode}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", default="2035", choices=("2035", "1957", "1836"))
    ap.add_argument("--country", default="USA")
    ap.add_argument("--mode", default="1", choices=("1", "low", "off"))
    ap.add_argument("--size", default="1460x900", type=lambda v: tuple(int(x) for x in v.lower().split("x")))
    ap.add_argument("--inject-shader-error", action="store_true")
    r = run(ap.parse_args())
    print(json.dumps({k: v for k, v in r.items() if k not in ("nodes_before", "nodes_after")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
