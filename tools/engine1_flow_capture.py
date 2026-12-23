"""Engine 1.0 foundation R1: drive the real game entry point (build/m2_app.py) through the explore flow.

The country dialog is accepted automatically and the Qt event loop runs this script: F9 opens the explore
page, real mouse clicks on the drawn rings go solar system -> Earth -> Moon -> Shackleton detail, the time
slider moves the sun, wheel jitter around a LOD threshold is counted, Esc goes back level by level (camera
restore checked), and the page closes to where it was opened. The game is paused; its state hash and week
must not change. With --extra also Saturn (rings, sun moved) and the Tongyeong coast (sea animation).
Writes PNG captures and engine1_flow_<scenario>_<mode>.json to --out.

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/engine1_flow_capture.py --out OUT
Windows: set EARTHTOSPACE_ENGINE1=1 is done by the script; .venv\\Scripts\\python tools\\engine1_flow_capture.py --out OUT
--mode off: counter-example (switch unset: no menu entry, package never imported).
"""

from __future__ import annotations

import argparse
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
        time.sleep(0.005)


def stats(xs):
    if not xs:
        return None
    s = sorted(xs)
    return {"n": len(s), "median": round(s[len(s) // 2], 2), "p95": round(s[min(len(s) - 1, int(len(s) * 0.95))], 2),
            "max": round(s[-1], 2)}


def run(args) -> dict:
    if args.mode == "off":
        os.environ.pop("EARTHTOSPACE_ENGINE1", None)
    else:
        os.environ["EARTHTOSPACE_ENGINE1"] = "1"
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QAction
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import build.m2_app as m2
    from game.renderer.picking import VIEW_LAYER_SOLAR
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import VIEW_LAYER_GLOBE, MainWindow

    scenario = ROOT / "data" / f"scenario_{args.scenario}.json"
    codes = [c["code"] for c in json.loads(scenario.read_text(encoding="utf-8"))["countries"]]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rep: dict = {"scenario": args.scenario, "mode": args.mode, "country": args.country, "steps": []}

    def fake_exec(dlg):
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
        week0 = int(win.current_diff.render_frame.week)
        rep["engine1_imported"] = "game.engine1" in sys.modules
        act = win.findChild(QAction, "engine1_explore")
        rep["menu_entry"] = act is not None
        rep["solar_unlocked"] = bool(win.layer_unlocked(VIEW_LAYER_SOLAR))
        if act is None:
            QTest.keyClick(win, Qt.Key.Key_F9)
            pump(app, 0.5)
            rep["f9_opened_something"] = type(win._view_stack.currentWidget()).__name__ == "Engine1Page"
            with win.worker._core_lock:
                rep["state_hash_unchanged"] = core.state.compute_state_hash() == h0
            win.close()
            return 0
        ctl = win.engine1
        before_page = win._view_stack.currentWidget()
        QTest.keyClick(win, Qt.Key.Key_F9)
        pump(app, 0.3)
        if ctl.page is None:  # the shortcut may not reach a hidden xvfb window: the menu action is the same entry
            act.trigger()
        end = time.monotonic() + 300
        while getattr(ctl, "load", None) is not None and time.monotonic() < end:  # kernel files are checked first
            pump(app, 0.02)
        page = ctl.page
        gl = page.gl
        ses = ctl.session

        def settle(max_s: float = 20.0, frames: int = 3) -> None:
            t = time.monotonic()
            n0 = len(gl.cpu_ms)
            while time.monotonic() - t < max_s:
                pump(app, 0.05)
                gl.update()
                if not ses.nav.busy() and len(gl.cpu_ms) >= n0 + frames:
                    break

        def shot(name: str, extra: dict | None = None) -> dict:
            settle()
            fr = gl.last_frame
            rec = {"name": name, "view": f"{ses.nav.current.level}:{ses.nav.current.focus}",
                   "breadcrumb": ses.breadcrumb(), "status": win._lbl_status.text(), "info": page.lbl_info.text(),
                   "lod": {b.id: b.lod for b in fr.bodies if b.radius_px > 4},
                   "site": None if fr.site is None else {"id": fr.site.id, "lod": fr.site.lod,
                                                        "sun_enu": [round(float(v), 4) for v in fr.site.sun_enu]},
                   "markers": [(m.label, round(m.x), round(m.y), m.on_screen) for m in fr.markers],
                   "legacy": fr.legacy, "orbit": list(ses.nav.orbit(ses.nav.current, ses.t_s).__dict__.values())}
            if extra:
                rec.update(extra)
            gl.grabFramebuffer().save(str(out / f"{args.scenario}_{name}.png"))
            win.grab().save(str(out / f"{args.scenario}_{name}_window.jpg"), "JPG", 88)
            rep["steps"].append(rec)
            return rec

        def click_marker(focus_label: str, level_focus: str) -> dict:
            settle()
            fr = gl.last_frame
            m = next((m for m in fr.markers if m.view.focus == level_focus), None)
            if m is None:
                return {"clicked": False, "why": f"no marker for {level_focus}"}
            dpr = gl.devicePixelRatioF()
            n0 = len(gl.cpu_ms)
            hop_t0 = time.perf_counter()
            QTest.mouseClick(gl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             QPoint(int(round(m.x / dpr)), int(round(m.y / dpr))))
            started = ses.nav.busy()
            settle()
            hop_ms = gl.cpu_ms[n0:]
            return {"clicked": True, "label": m.label, "on_screen": m.on_screen, "hop_started": started,
                    "hop_wall_s": round(time.perf_counter() - hop_t0, 2), "hop_frames": len(hop_ms),
                    "hop_cpu_ms": stats(hop_ms), "hop_first_frame_ms": round(hop_ms[0], 1) if hop_ms else None,
                    "uploads_ms": {f"{k[0]}:{k[1]}": round(v, 1) for k, v in gl.renderer.uploads_ms.items()},
                    "asset_load_ms": {f"{k[0]}:{k[1]}": round(v, 1) for k, v in ses.assets.load_ms.items()}}

        rep["opened"] = {"page": ctl.page is not None and win._view_stack.currentWidget() is page,
                         "from": type(before_page).__name__}
        shot("1_system")
        r = click_marker("지구", "earth")
        shot("2_earth", {"click": r})
        r = click_marker("달", "moon")
        moon = shot("3_moon", {"click": r})
        # LOD jitter: put the camera where the Moon is just past its level 1 -> 2 threshold, then wheel in and
        # out by small steps (~2% distance) around it; the selector counts level changes
        import math as _m

        from game.engine1.camera import OrbitState
        from game.engine1.frame import BODY_LOD_PX

        sel = ses.lod.body("moon")
        st = ses.nav.orbit(ses.nav.current, ses.t_s)
        R = ses.scene.bodies["moon"].radius_m
        hpx = gl.height() * gl.devicePixelRatioF()
        d_thr = R / _m.sin(_m.atan(BODY_LOD_PX[1] * _m.tan(_m.radians(st.fov_deg) * 0.5) / (hpx * 0.5)))
        ses.nav.set_orbit(OrbitState(st.yaw_deg, st.pitch_deg, d_thr * 0.99, st.fov_deg), ses.t_s)
        settle(frames=2)
        c0, lv0 = sel.changes, sel.level
        levels = []
        for k in range(40):
            gl.zoom_steps(0.15 if k % 2 == 0 else -0.15)
            settle(frames=1)
            levels.append(sel.level)
        rep["lod_jitter"] = {"wheel_steps": 40, "distance_step": "+-2%", "start_level": lv0,
                             "changes_during_jitter": sel.changes - c0, "levels": sorted(set(levels))}
        ses.nav.set_orbit(st, ses.t_s)
        settle(frames=2)
        moon_orbit = list(ses.nav.orbit(ses.nav.current, ses.t_s).__dict__.values())
        r = click_marker("섀클턴", "shackleton")
        shot("4_shackleton", {"click": r})
        def lit_fractions():
            return {f"{k[0]}:{k[1]}": v.get("shadow_lit_fraction") for k, v in gl.renderer.sites.items()}

        lit0 = lit_fractions()
        sun_hour = args.sun_hour
        if sun_hour is None:  # the slider hour (within +-183 days of the game's week) with the highest sun
            best = None
            for hh in range(-183 * 24, 183 * 24 + 1, 12):
                ses.hour = float(hh)
                e = ses.sun_elevation_deg("shackleton")
                best = (hh, e) if best is None or e > best[1] else best
            ses.hour = 0.0
            sun_hour = best[0]
        page.slider.setValue(sun_hour)
        shot("5_shackleton_sunlit", {"slider_h": sun_hour})
        lit1 = lit_fractions()
        rep["sun"] = {"slider_h": sun_hour, "shadow_lit_fraction_start": lit0, "shadow_lit_fraction_sunlit": lit1,
                      "elev_sunlit_deg": round(ses.sun_elevation_deg("shackleton"), 3)}
        page.slider.setValue(0)
        rep["sun"]["elev_start_deg"] = round(ses.sun_elevation_deg("shackleton"), 3)
        # back, level by level, with Esc (the page's own shortcut)
        QTest.mouseClick(page.btn_back, Qt.MouseButton.LeftButton)  # the button once, Esc for the next levels
        b1 = shot("6_back_moon")
        rep["moon_camera_restored"] = b1["orbit"] == moon_orbit
        QTest.keyClick(page, Qt.Key.Key_Escape)
        shot("7_back_earth")
        QTest.keyClick(page, Qt.Key.Key_Escape)
        shot("8_back_system")
        if args.extra:
            r = click_marker("토성", "saturn")
            shot("9_saturn", {"click": r})
            import math as _m

            from game.engine1.camera import OrbitState

            sc = ses.scene
            sv = sc.position(sc.star, ses.t_s) - sc.position("saturn", ses.t_s)
            sy = _m.degrees(_m.atan2(sv[0], sv[2]))
            st0 = ses.nav.orbit(ses.nav.current, ses.t_s)
            ses.nav.set_orbit(OrbitState(sy + 160.0, 16.0, st0.distance, st0.fov_deg), ses.t_s)
            shot("10_saturn_night_side")
            page.slider.setValue(-183 * 24)
            shot("10b_saturn_night_side_minus183d", {"slider_h": -183 * 24})
            page.slider.setValue(183 * 24)
            shot("10c_saturn_night_side_plus183d", {"slider_h": 183 * 24})
            page.slider.setValue(0)
            ses.nav.set_orbit(st0, ses.t_s)
            QTest.keyClick(page, Qt.Key.Key_Escape)
            settle()
            click_marker("지구", "earth")
            r = click_marker("통영", "tongyeong")
            coast_hour = args.coast_hour
            if coast_hour is None:  # the first hour from now with the sun 25-50 deg up (daylight on the water)
                coast_hour = 0
                for hh in range(0, 49):
                    ses.hour = float(hh)
                    if 25.0 <= ses.sun_elevation_deg("tongyeong") <= 50.0:
                        coast_hour = hh
                        break
                ses.hour = 0.0
            page.slider.setValue(coast_hour)
            shot("11_tongyeong_a", {"click": r, "slider_h": coast_hour,
                                    "sun_elev_deg": round(ses.sun_elevation_deg("tongyeong"), 2)})
            pump(app, 1.5)
            shot("12_tongyeong_b")
            page.slider.setValue(0)
            QTest.keyClick(page, Qt.Key.Key_Escape)
            settle()
            QTest.keyClick(page, Qt.Key.Key_Escape)
            settle()
        rep["frame_cpu_ms"] = stats(gl.cpu_ms)
        rep["frame_gpu_ms"] = stats(gl.gpu_ms)
        # leave: the page closes to the page it was opened from and frees its GL objects once
        QTest.mouseClick(page.btn_exit, Qt.MouseButton.LeftButton)
        pump(app, 0.5)
        rep["closed"] = {"page_none": ctl.page is None, "back_to": type(win._view_stack.currentWidget()).__name__,
                         "same_as_before": win._view_stack.currentWidget() is before_page,
                         "gpu_releases": gl.gpu_releases, "status": win._lbl_status.text()}
        # entry from the globe page: the path starts at Earth
        if win.scenario_meta.has_geography:
            win.switch_layer(VIEW_LAYER_GLOBE)
            pump(app, 1.5)
            act.trigger()
            pump(app, 0.5)
            p2 = ctl.page
            g = {"opened": p2 is not None, "path": ses.breadcrumb()}
            if p2 is not None:
                win._view_stack.setCurrentWidget(win.globe)  # a layer button while exploring: page closes
                pump(app, 0.5)
                g["closed_on_page_change"] = ctl.page is None
            rep["from_globe"] = g
        rep["counters"] = dict(ctl.counters)
        with win.worker._core_lock:
            rep["state_hash_unchanged"] = core.state.compute_state_hash() == h0
        rep["week_unchanged"] = int(win.current_diff.render_frame.week) == week0
        rep["gl_renderer"] = None
        win.close()
        return 0

    CountrySelectDialog.exec = fake_exec
    QApplication.exec = scripted_exec
    m2.QApplication.exec = scripted_exec
    rep["exit_code"] = m2.launch_m2_app()
    (out / f"engine1_flow_{args.scenario}_{args.mode}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                                                         encoding="utf-8")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", default="2035", choices=("2035", "1957", "1836"))
    ap.add_argument("--country", default="USA")
    ap.add_argument("--mode", default="1", choices=("1", "off"))
    ap.add_argument("--size", default="1460x900", type=lambda v: tuple(int(x) for x in v.lower().split("x")))
    ap.add_argument("--sun-hour", default=None, type=int, help="slider hours for the sunlit Shackleton shot (default: highest sun)")
    ap.add_argument("--coast-hour", default=None, type=int, help="slider hours for the coast shots (default: daylight)")
    ap.add_argument("--extra", action="store_true", help="also Saturn and the Tongyeong coast")
    r = run(ap.parse_args())
    print(json.dumps({k: v for k, v in r.items() if k != "steps"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
