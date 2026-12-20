"""M5-D detail map R1: drive the real game window (MainWindow, 1836) and record what the detail map does.

Runs the path a player uses: start the 1836 game, (1) with the switch OFF zoom the globe all the way in and
check that no detail module is imported and no button is shown; (2) with EARTHTOSPACE_DETAIL_MAP=1 click a
Joseon state on the globe, zoom the globe in (counter-example: nothing is created, loaded or drawn), press
"상세 지도(시험)", capture the detail page, press "지구본으로 돌아가기", zoom the globe in again and check
the counters did not move while the globe was shown. Writes captures (JPG) and detail_capture.json.

Needs a GL 3.3 window: on Linux run under a virtual display, for example
    QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5d_detail_capture.py --out OUT
On Windows run it directly: .venv\\Scripts\\python tools/m5d_detail_capture.py --out OUT
Reads only local files; changes no game data, save or setting.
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
S1836 = ROOT / "data" / "scenario_1836.json"

# camera presets per scene: wide = terrain context, mid = settlement overview, near = within the near-model radius
# of the house nearest the settlement centre
PRESETS = {"wide": {"distance": 950.0, "pitch_deg": 20.0}, "mid": {"distance": 430.0, "pitch_deg": 36.0},
           "near": {"distance": 95.0, "pitch_deg": 26.0}}
YAW = {"jeolla_beopseongpo": 215.0, "gangwon_jeongseon": 150.0, "gyeonggi_anseong": 200.0}


def detail_modules() -> list[str]:
    return sorted(m for m in sys.modules if m.startswith("game.renderer.detail_map"))


def pump(app, n: int = 3) -> None:
    for _ in range(n):
        app.processEvents()


def wheel(widget, notches: int) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    c = QPointF(widget.width() / 2.0, widget.height() / 2.0)
    for _ in range(abs(notches)):
        ev = QWheelEvent(c, widget.mapToGlobal(c), QPoint(0, 0), QPoint(0, 120 if notches > 0 else -120),
                         Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, ev)


def click(widget, x: float | None = None, y: float | None = None) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    pos = QPoint(int(widget.width() / 2 if x is None else x), int(widget.height() / 2 if y is None else y))
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)


def save(img, path: Path) -> str:
    img.save(str(path), "JPG", 88)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def globe_zoom_frames(app, w, lat: float, lon: float, frames: int = 4) -> dict:
    g = w.globe
    g.look_at(lat, lon, 0.6)
    pump(app)
    wheel(g, 40)  # well past the closest zoom the globe allows
    pump(app)
    for _ in range(frames):
        g.grabFramebuffer()
    st = g.renderer_status()
    return {"distance": round(float(g.camera.distance), 4), "frames_drawn": st["frames_drawn"], "gpu": st["gpu"],
            "lod_level": st["lod_level"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--frames", type=int, default=6)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    os.environ.pop("EARTHTOSPACE_DETAIL_MAP", None)

    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from game.ui.main_window import MainWindow

    codes = [c["code"] for c in json.loads(S1836.read_text(encoding="utf-8"))["countries"]]
    t0 = time.perf_counter()
    w = MainWindow(str(S1836), player_country_id=codes.index("GBR"), start_worker=False)
    w.resize(1460, 900)
    w.show()
    pump(app, 5)
    rep: dict = {"window_open_s": round(time.perf_counter() - t0, 2), "renderer": w.globe.renderer_status()["renderer"]}
    sim_hash0 = w.worker._core.state.compute_state_hash()  # the worker is not started: the state cannot move by itself

    # (1) switch OFF: zoom the globe in on Tongyeong; no detail module, no button
    off = globe_zoom_frames(app, w, 34.838, 128.433)
    off.update({"detail_modules": detail_modules(), "button_shown": not w._btn_detail_map.isHidden()})
    rep["switch_off"] = off
    save(w.globe.grabFramebuffer(), a.out / "globe_switch_off_max_zoom_tongyeong.jpg")

    # (2) switch ON
    os.environ["EARTHTOSPACE_DETAIL_MAP"] = "1"
    from game.renderer.detail_map import scene_ids_by_state

    scenes = scene_ids_by_state()
    rep["scenes"] = scenes
    rep["states"] = {}
    for code, sid in sorted(scenes.items(), key=lambda kv: kv[1]):
        raw = json.loads((ROOT / "local_data" / "m5d_detail_scenes" / f"{sid}.json").read_text(encoding="utf-8"))
        lat, lon = raw["centre_latlon"]
        r: dict = {"scene": sid, "name": raw["name"]}
        g = w.globe
        g.look_at(lat, lon, 0.35)
        pump(app)
        g.grabFramebuffer()
        click(g)  # the player's click on the state
        pump(app)
        r["selected_uid"] = int(g.selected_readonly_uid())
        r["selected_code"] = w._selected_readonly_code()
        r["button_shown_after_click"] = not w._btn_detail_map.isHidden()
        before = globe_zoom_frames(app, w, lat, lon)
        sc_mod = sys.modules.get("game.renderer.detail_map.scene")
        counters_before = dict(sc_mod.COUNTERS) if sc_mod else None
        before.update({"detail_modules": detail_modules(), "counters": counters_before})
        r["globe_before"] = before
        save(g.grabFramebuffer(), a.out / f"globe_{sid}_max_zoom_before.jpg")
        cam_before = (g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance)
        size_before = (g.width(), g.height())
        sel_before = g.selected_readonly_uid()

        # enter through the button the player presses
        t1 = time.perf_counter()
        click(w._btn_detail_map)
        pump(app, 3)
        view = w._detail_view
        r["entered"] = view is not None and view.gl is not None
        r["status"] = w._lbl_status.text() if hasattr(w._lbl_status, "text") else ""
        if not r["entered"]:
            r["error"] = w.detail_map_error
            rep["states"][code] = r
            continue
        gl = view.gl
        gl.grabFramebuffer()
        r["enter_s"] = round(time.perf_counter() - t1, 3)
        r["gl_error"] = gl.error
        sc = view.scene
        hs = raw["houses"]
        cx = sum(h["x"] for h in hs) / len(hs)
        cy = sum(h["y"] for h in hs) / len(hs)
        hc = min(hs, key=lambda h: (h["x"] - cx) ** 2 + (h["y"] - cy) ** 2)  # the house nearest the settlement centre
        hx, hy = hc["x"], hc["y"]
        caps = {}
        views = dict(PRESETS)
        if raw.get("crossings"):  # R2: a close look at a declared ford (drawn stream, wetland plants, road)
            views["ford"] = {"distance": 55.0, "pitch_deg": 30.0}
        for name, p in views.items():
            cam = gl.camera
            if name == "near":
                cam.tx, cam.tz = hx, hy
            elif name == "ford":
                cam.tx, cam.tz = raw["crossings"][0]["x"], raw["crossings"][0]["y"]
            else:
                cam.tx, cam.tz = sc.anchor
            cam.ty = sc.height_at(cam.tx, cam.tz)
            cam.distance, cam.pitch_deg, cam.yaw_deg = p["distance"], p["pitch_deg"], YAW.get(sid, 200.0)
            ms = []
            img = None
            for _ in range(a.frames):
                img = gl.grabFramebuffer()
                ms.append(gl.last_stats["frame_ms"])
            stats = dict(gl.last_stats)
            stats["frame_ms_median"] = sorted(ms)[len(ms) // 2]
            stats["frame_ms_all"] = ms
            stats["sha256_jpg"] = save(img, a.out / f"detail_{sid}_{name}.jpg")
            caps[name] = stats
        r["captures"] = caps
        r["counters_in_detail"] = dict(sys.modules["game.renderer.detail_map.scene"].COUNTERS)

        # back through the page's own button
        click(view.btn_back)
        pump(app, 3)
        r["back_on_globe"] = w._view_stack.currentWidget() is w.globe and w._detail_view is None
        r["globe_camera_unchanged"] = (g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance) == cam_before
        r["globe_selection_unchanged"] = g.selected_readonly_uid() == sel_before
        r["globe_size_unchanged"] = (g.width(), g.height()) == size_before
        c_after_exit = dict(sys.modules["game.renderer.detail_map.scene"].COUNTERS)
        after = globe_zoom_frames(app, w, lat, lon)
        c_after_zoom = dict(sys.modules["game.renderer.detail_map.scene"].COUNTERS)
        after.update({"counters_after_exit": c_after_exit, "counters_after_globe_zoom": c_after_zoom,
                      "unchanged_on_globe": c_after_exit == c_after_zoom,
                      "gpu_released": c_after_zoom["renderers_released"] == c_after_zoom["renderers_created"]})
        r["globe_after"] = after
        save(g.grabFramebuffer(), a.out / f"globe_{sid}_max_zoom_after.jpg")
        rep["states"][code] = r

    # (3) R2: the button follows the globe's selection (water, another country, a game region)
    def click_at(lat, lon):
        g = w.globe
        g.look_at(lat, lon, 0.35)
        pump(app)
        g.grabFramebuffer()
        click(g)
        pump(app)
        return {"selected": w._selected_readonly_code(), "button_shown": not w._btn_detail_map.isHidden()}

    stale = {}
    for name, (la, lo) in (("water_35N_125E", (35.0, 125.0)), ("tokyo", (35.68, 139.69)), ("london", (51.5, -0.12))):
        before = click_at(35.3609, 126.4433)
        stale[name] = {"after_jeolla": before, "after_click": click_at(la, lo)}
    rep["stale_button"] = stale
    # (4) R2: every globe zoom step from the farthest to the closest, with a scene state selected
    from game.renderer.globe.camera import DIST_MAX, DIST_MIN

    click_at(35.3609, 126.4433)
    sc_mod = sys.modules.get("game.renderer.detail_map.scene")
    c0 = dict(sc_mod.COUNTERS) if sc_mod else {}
    g = w.globe
    g.look_at(35.3609, 126.4433, DIST_MAX)
    steps = []
    while True:
        g.grabFramebuffer()
        steps.append(round(float(g.camera.distance), 4))
        if g.camera.distance <= DIST_MIN + 1e-9:
            break
        wheel(g, 1)
        pump(app, 1)
    c1 = dict(sc_mod.COUNTERS) if sc_mod else {}
    rep["zoom_sweep"] = {"steps": len(steps), "first": steps[0], "last": steps[-1], "counters_unchanged": c0 == c1,
                         "frames_drawn_globe": g.renderer_status()["frames_drawn"]}

    # (5) R3: the layer tabs. Entry needs the globe page AND the globe tab; the way back matches both.
    def page():
        cw = w._view_stack.currentWidget()
        name = ("globe" if cw is w.globe else "viewport" if cw is w.viewport else
                "detail" if w._detail_view is not None and cw is w._detail_view else "?")
        tab = {b: n for n, b in (("지구", w._btn_layer_earth), ("지구 궤도", w._btn_layer_orbit),
                                 ("태양계", w._btn_layer_solar), ("지구본 3D", w._btn_layer_globe))}
        return {"page": name, "tab": tab.get(w._layer_group.checkedButton(), "?"),
                "button_shown": not w._btn_detail_map.isHidden()}

    lay: dict = {}
    sc_mod = sys.modules["game.renderer.detail_map.scene"]
    c0 = dict(sc_mod.COUNTERS)
    click_at(35.3609, 126.4433)
    lay["jeolla_on_globe"] = page()
    click(w._btn_layer_earth); pump(app, 3)
    lay["after_earth_tab"] = page()
    w._btn_detail_map.click(); pump(app, 2)  # a stale press, even on a hidden button
    lay["stale_press_opened"] = w._detail_view is not None
    lay["direct_call_opened"] = bool(w.enter_detail_map("hist1836.JOS_JEOLLA"))
    lay["refused_counters_unchanged"] = dict(sc_mod.COUNTERS) == c0
    lay["after_refusals"] = page()
    click(w._btn_layer_globe); pump(app, 3)
    lay["after_globe_tab"] = page()
    click(w._btn_detail_map); pump(app, 3)
    lay["entered"] = page()
    click(w._btn_layer_earth); pump(app, 3)
    lay["earth_tab_from_detail"] = page()
    click(w._btn_layer_globe); pump(app, 3)
    click(w._btn_detail_map); pump(app, 3)
    view = w._detail_view
    if view is not None:
        view.gl.grabFramebuffer()
        click(view.btn_back); pump(app, 3)
    lay["back_button"] = page()
    click(w._btn_layer_orbit); pump(app, 3)  # locked in 1836: falls back to the globe
    lay["orbit_tab"] = page()
    c1 = dict(sc_mod.COUNTERS)
    lay["renderers_released_all"] = c1["renderers_released"] == c1["renderers_created"]
    lay["selection_kept"] = w._selected_readonly_code()
    lay["ok"] = (lay["after_earth_tab"] == {"page": "viewport", "tab": "지구", "button_shown": False}
                 and not lay["stale_press_opened"] and not lay["direct_call_opened"] and lay["refused_counters_unchanged"]
                 and lay["after_globe_tab"]["button_shown"] and lay["entered"]["page"] == "detail"
                 and lay["earth_tab_from_detail"] == {"page": "viewport", "tab": "지구", "button_shown": False}
                 and lay["back_button"] == {"page": "globe", "tab": "지구본 3D", "button_shown": True}
                 and lay["orbit_tab"] in ({"page": "globe", "tab": "지구본 3D", "button_shown": True},
                                          {"page": "viewport", "tab": "지구 궤도", "button_shown": False})
                 and lay["renderers_released_all"])
    rep["layer_switch"] = lay

    sim_hash1 = w.worker._core.state.compute_state_hash()
    rep["sim_hash"] = [str(sim_hash0), str(sim_hash1)]
    rep["sim_hash_unchanged"] = sim_hash0 == sim_hash1
    w.close()
    (a.out / "detail_capture.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(rep, indent=1, ensure_ascii=False)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
