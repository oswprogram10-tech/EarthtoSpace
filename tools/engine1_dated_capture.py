"""Dated renderer R1: check the explore page inside the real game (build/m2_app.py) and capture it. About a minute.

Covers: solar system -> Earth -> Moon -> Shackleton -> back (mouse clicks, Esc), no buildings outside a site detail,
Venus turning backwards, Moon phase, ring shadow on Saturn, waves at Tongyeong, preview time, game weeks (+7 real
days each), save / load, the display's last pixel row and column at fractional scaling, and that all of this leaves
the simulation exactly where a game without the page ends up (state hash).
Every check is written to engine1_dated.json as {ok, detail}; exit code 1 when one fails.

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/engine1_dated_capture.py --out OUT --kernels DIR
Windows: .venv\\Scripts\\python tools\\engine1_dated_capture.py --out OUT --kernels DIR
--kernels: folder with the 4 verified JPL/NAIF files (default: EARTHTOSPACE_SKY_KERNEL_DIR). --no-kernels: the
labelled schematic. --scale 1.25: Qt scale factor where the display itself is at 100% (on a display already set to
125% leave it out). Give --out a folder outside the repository.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run(args) -> dict:
    os.environ["EARTHTOSPACE_ENGINE1"] = "1"
    if args.no_kernels:
        os.environ.pop("EARTHTOSPACE_SKY_KERNEL_DIR", None)
    elif args.kernels:
        os.environ["EARTHTOSPACE_SKY_KERNEL_DIR"] = str(Path(args.kernels).resolve())
    if args.scale:
        os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    import numpy as np
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton

    import build.m2_app as m2
    from game.engine1 import widget as W
    from game.engine1.adapters import dated_sky as D
    from game.engine1.camera import OrbitState
    from game.engine1.nav import SITE
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    scenario = ROOT / "data" / "scenario_2035.json"
    codes = [c["code"] for c in json.loads(scenario.read_text(encoding="utf-8"))["countries"]]
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    checks: dict = {}
    rep: dict = {"checks": checks, "views": []}

    def check(name: str, ok, **detail) -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}

    def fake_exec(dlg):
        combo = dlg._scen_combo
        combo.setCurrentIndex(next(i for i in range(combo.count()) if Path(combo.itemData(i)).name == scenario.name))
        dlg._list.setCurrentRow(codes.index("USA"))
        dlg._accept_selected()
        return CountrySelectDialog.DialogCode.Accepted

    def body(app, win) -> None:
        def pump(seconds: float) -> None:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                app.processEvents()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # no exec() here: do its clean-up
                time.sleep(0.003)

        def until(cond, max_s: float = 30.0) -> bool:
            end = time.monotonic() + max_s
            while not cond() and time.monotonic() < end:
                pump(0.02)
            return bool(cond())

        until(lambda: win.current_diff is not None, 60)
        worker = win.worker
        worker.set_paused(True)
        pump(0.5)

        def state_hash():
            with worker._core_lock:
                return worker._core.state.compute_state_hash()

        week = lambda: int(win.current_diff.render_frame.week)  # noqa: E731
        h0, week0 = state_hash(), week()
        ctl = win.engine1
        entry = win._view_stack.currentWidget()
        width0 = win.width(), win.minimumSizeHint().width()
        ctl.action.trigger()
        until(lambda: getattr(ctl, "load", None) is None, 300)  # kernel files are checked in the background first
        pump(0.3)
        page, gl, ses = ctl.page, ctl.page.gl, ctl.session
        rep["dpr"], rep["dated"] = gl.devicePixelRatioF(), ses.dated
        bars: list = []  # views whose path buttons are not all on screen
        widths = {}  # view -> (window width, its minimum) while the page is open
        leaks: list = []  # frames that carry a site patch (its buildings) while no site detail is involved
        sites_drawn = [0]

        def watch() -> None:
            fr, stack = gl.last_frame, ses.nav.stack
            if fr.site is None:
                return
            sites_drawn[0] += 1
            if not ses.nav.busy() and stack[-1].level != SITE:
                leaks.append(f"{fr.view.level}:{fr.view.focus}")

        gl.frame_drawn.connect(watch)

        def settle(frames: int = 2, max_s: float = 25.0) -> None:
            n = [0]
            tick = lambda: n.__setitem__(0, n[0] + 1)  # noqa: E731
            gl.frame_drawn.connect(tick)
            end = time.monotonic() + max_s
            while time.monotonic() < end and (ses.nav.busy() or n[0] < frames):
                gl.update()
                pump(0.01)
            gl.frame_drawn.disconnect(tick)

        def grab():
            im = gl.grabFramebuffer().convertToFormat(QImage.Format.Format_RGB888)
            a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())
            return a[:, :im.width() * 3].reshape(im.height(), im.width(), 3).astype(np.int16)

        def shot(name: str):
            settle()
            pump(0.05)  # the buttons follow the frame (queued)
            crumbs = [b for b in page.findChildren(QPushButton) if b.objectName().startswith("Engine1Crumb_")]
            if [b.text() for b in crumbs if b.isVisible() and b.width() > 10] != ses.breadcrumb():
                bars.append(name)
            win.grab().save(str(out / f"{name}.jpg"), "JPG", 90)
            v = ses.nav.current
            widths[name] = win.width(), win.minimumSizeHint().width(), page.minimumSizeHint().width()
            rep["views"].append({"name": name, "view": f"{v.level}:{v.focus}", "date": page.lbl_date.full_text(),
                                 "info": page.lbl_info.full_text()})
            return gl.last_frame

        def click(focus: str) -> bool:
            settle()
            m = next((m for m in gl.last_frame.markers if m.view.focus == focus), None)
            if m is None:
                return False
            r = gl.devicePixelRatioF()
            QTest.mouseClick(gl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             QPoint(round(m.x / r), round(m.y / r)))
            hop = ses.nav.busy()
            settle()
            return hop and ses.nav.current.focus == focus

        def go(level: str, focus: str) -> bool:
            ok = page.open_key(level, focus)
            settle()
            return ok

        def home() -> None:
            page.go_to(0)
            settle()

        def shown_day() -> date:
            return date.fromisoformat(page.lbl_date.full_text().split()[1])

        # -- 1. round trip
        fr = shot("01_system")
        nine = {"sun", "mercury", "venus", "earth", "mars", "jupiter", "saturn", "uranus", "neptune"}
        check("system_bodies", nine <= {b.id for b in fr.bodies} and fr.dated == ses.dated, drawn=[b.id for b in fr.bodies])
        line = page.lbl_date.full_text()
        check("date_or_schematic_label", line.startswith("하늘 ") if ses.dated else line.startswith("도식"), text=line)
        cams, hops = {}, {}
        for key, name in (("earth", "02_earth"), ("moon", "03_moon"), ("shackleton", "04_shackleton")):
            hops[key] = click(key)
            fr = shot(name)
            cams[key] = ses.nav.orbit(ses.nav.current, ses.t_s)
        detail_site = fr.site
        restored = {}
        for key in ("moon", "earth", None):
            QTest.keyClick(page, Qt.Key.Key_Escape)
            settle()
            if key:
                restored[key] = ses.nav.current.focus == key and ses.nav.orbit(ses.nav.current, ses.t_s) == cams[key]
        shot("05_back_system")
        check("round_trip", all(hops.values()) and all(restored.values()) and ses.breadcrumb() == ["태양계"], hops=hops,
              cameras_restored=restored)
        check("shackleton_detail_drawn", detail_site is not None and sites_drawn[0] > 0, site_frames=sites_drawn[0])

        # -- 2. dated facts: Venus, Moon phase, Saturn
        if ses.dated:
            go("body", "venus")
            page.btn_spin.setChecked(True)
            lon = []
            for k in range(4):
                page.set_hour(24.0 * 15 * k)
                fr = shot(f"06_venus_day{15 * k:02d}")
                m = next(b for b in fr.bodies if b.id == "venus").rot[:, 2]  # drawn direction of longitude 0
                lon.append(math.degrees(math.atan2(m[0], m[2])))
            step = [(b - a + 180.0) % 360.0 - 180.0 for a, b in zip(lon, lon[1:])]
            check("venus_turns_backwards", all(-24.0 < s < -20.0 for s in step) and "역방향" in page.lbl_info.full_text(),
                  drawn_degrees_per_15_days=[round(s, 2) for s in step], expected=round(-1.4813688 * 15, 2))
            page.btn_spin.setChecked(False)
            page.reset_preview()
            home()

            go("body", "earth")
            go("body", "moon")
            texts = []
            for k, day in enumerate((0, 7, 15, 22)):
                page.set_hour(24.0 * day)
                page.btn_phase.click()  # look from where Earth is on that day
                shot(f"07_moon_from_earth_{k}")
                p = D.moon_phase(ses.scene.sky(ses.t_s))
                texts.append((p["name"], round(p["lit_fraction"], 3), p["name"] in page.lbl_info.full_text()))
            check("moon_phase_changes", len({t[0] for t in texts}) == 4 and all(t[2] for t in texts), phases=texts)
            page.reset_preview()
            home()

        go("body", "saturn")
        sc, t = ses.scene, ses.t_s
        s = sc.position(sc.star, t) - sc.position("saturn", t)
        north = sc.body_rotation("saturn", t)[:, 1]
        lit = math.copysign(1.0, float(north @ s))
        st = ses.nav.orbit(ses.nav.current, t)
        ses.nav.set_orbit(OrbitState(math.degrees(math.atan2(s[0], s[2])) + 40.0, -lit * 30.0, st.distance, st.fov_deg), t)
        shot("08_saturn_ring_shadow")
        with_shadow = grab().sum(-1)
        real_frame = ses.frame

        def no_ring_shadow(*a, **k):
            f = real_frame(*a, **k)
            f.bodies = [dataclasses.replace(b, rings=dataclasses.replace(b.rings, shadow_on_planet=0.0)) if b.rings else b
                        for b in f.bodies]
            return f

        ses.frame = no_ring_shadow
        settle()
        without = grab().sum(-1)
        del ses.frame
        dark = without - with_shadow
        n_disc = math.pi * next(b for b in gl.last_frame.bodies if b.id == "saturn").radius_px ** 2
        frac = float((dark > 24).sum()) / n_disc
        check("saturn_ring_shadow", 0.02 < frac < 0.6 and (dark < -12).sum() < 0.002 * n_disc, darkened_disc_fraction=round(frac, 3),
              sun_over_ring_plane_deg=round(math.degrees(math.asin(float(north @ s) / np.linalg.norm(s))), 2))
        home()

        # -- 3. Tongyeong waves and light
        hour = next((h for h in range(0, 48) if (setattr(ses, "hour", float(h)) or
                                                 25.0 <= ses.sun_elevation_deg("tongyeong") <= 50.0)), 0)
        page.set_hour(hour)
        hops = [click("earth"), click("tongyeong")]
        shot("09_tongyeong_a")
        info_a = page.lbl_info.full_text()
        view0 = ses.nav.orbit(ses.nav.current, ses.t_s)
        ses.nav.set_orbit(OrbitState(0.0, 82.0, 52000.0, 45.0), ses.t_s)  # looking down: about half water
        settle()
        real_frame, anim = ses.frame, [0.0]
        ses.frame = lambda now, w, h, anim_s=0.0: real_frame(now, w, h, anim_s=anim[0])
        still = []
        for anim[0] in (0.0, 0.0, 1.7):  # the same instant twice, then 1.7 s later
            settle()
            still.append(grab())
        del ses.frame
        frozen, moved = (float((np.abs(still[0] - x).max(-1) > 0).mean()) for x in still[1:])
        gl.grabFramebuffer().save(str(out / "10_tongyeong_from_above.png"))
        t_a = gl.last_frame.anim_s
        pump(0.5)
        settle()
        runs = gl.last_frame.anim_s > t_a
        ses.nav.set_orbit(view0, ses.t_s)
        page.set_hour(hour + 2)
        shot("11_tongyeong_2h_later")
        check("tongyeong_waves", frozen == 0.0 and 0.05 < moved < 0.9 and runs and all(hops), pixels_changed_in_1_7_s=round(moved, 3),
              pixels_changed_with_time_stopped=frozen, animation_runs=runs, hops=hops)
        if ses.dated:
            solar = lambda x: x.split("현지 태양시 ")[1][:5]  # noqa: E731
            sa, sb = solar(info_a), solar(page.lbl_info.full_text())
            minutes = (int(sb[:2]) - int(sa[:2])) * 60 + int(sb[3:]) - int(sa[3:])
            check("local_solar_time", 118 <= minutes % 1440 <= 122, before=sa, after_2h=sb)
        page.reset_preview()
        home()
        go("body", "earth")
        shot("12_globe_after_details")
        check("no_buildings_on_a_globe", not leaks and gl.last_frame.site is None, leaked_frames=leaks[:5])
        home()
        check("exploring_changes_nothing", state_hash() == h0 and week() == week0)

        # -- 4. game weeks, save, load
        save = out / "engine1_dated_check.sgs"
        saved, loaded = [], []
        worker.save_finished.connect(saved.append)
        worker.load_finished.connect(loaded.append)
        worker.request_save(save)
        until(lambda: saved)

        def step(n: int, seen=None) -> None:
            for _ in range(n):
                w = week()
                worker.request_step_once()
                until(lambda: week() == w + 1)
                pump(0.1)
                if seen is not None:
                    seen.append(shown_day() if ses.dated else page.lbl_date.full_text())

        days = [shown_day()] if ses.dated else [page.lbl_date.full_text()]
        step(3, days)
        if ses.dated:
            gaps = [(y - x).days for x, y in zip(days, days[1:])]
            check("one_week_is_seven_real_days", gaps == [7, 7, 7], dates=[str(d) for d in days])
        page.set_hour(500)
        page.set_play(2)
        pump(0.4)
        page.set_play(0)
        shot("13_preview_ahead")
        h_with = state_hash()
        worker.request_load(save)
        until(lambda: loaded)
        settle()
        fr = shot("14_after_load")
        check("load_returns_to_the_saved_date", week() == week0 and ses.hour == 0 and ses.week == week0 and state_hash() == h0
              and (not ses.dated or shown_day() == days[0]), week=week(), text=page.lbl_date.full_text())

        # -- 5. the last pixel row / column (paint the framebuffer magenta before every draw)
        r = gl.renderer
        draw = r.render

        def probe(size_fn) -> dict:
            W.device_size = size_fn
            bad, sizes = [], []
            for k in range(8):
                win.resize(1200 + k, 820 + k)
                pump(0.05)
                settle(1)
                im = grab()
                px = (im[..., 0] > 250) & (im[..., 1] < 5) & (im[..., 2] > 250)
                sizes.append([im.shape[1], im.shape[0]])
                if px.any() or [im.shape[1], im.shape[0]] != list(size_fn(gl)):
                    bad.append([im.shape[1], im.shape[0], int(px[-1].sum()), int(px[:, -1].sum())])
            return {"sizes": sizes, "short": bad}

        def painted(fbo, rect, fr):
            fbo.use()
            fbo.clear(1.0, 0.0, 1.0, 1.0)
            draw(fbo, rect, fr)

        r.render = painted
        right = W.device_size
        new = probe(right)
        old = probe(lambda w: (int(w.width() * w.devicePixelRatioF()), int(w.height() * w.devicePixelRatioF())))
        W.device_size = right
        del r.render
        fractional = abs(rep["dpr"] - round(rep["dpr"])) > 1e-6
        check("every_pixel_drawn", not new["short"] and (bool(old["short"]) or not fractional), dpr=rep["dpr"],
              undrawn=new["short"], old_truncation_would_leave=old["short"][:3], sizes=new["sizes"][:3])

        # 1536 = a 1920-px screen at 125%; the window's own minimum also carries its status text
        check("window_not_widened_by_the_page", all(w[0] == width0[0] and w[1] <= 1536 for w in widths.values()),
              width=width0[0], window_minimum_before=width0[1], window_minimum=max(w[1] for w in widths.values()),
              page_minimum=max(w[2] for w in widths.values()))

        check("path_buttons_visible", not bars, missing_in=bars)

        # -- 6. leave; the same weeks without the page
        win.resize(1460, 900)
        page.btn_exit.click()
        pump(0.3)
        check("closed_to_the_entry_page", ctl.page is None and win._view_stack.currentWidget() is entry
              and gl.gpu_releases == 1 and ctl.counters["failed"] == 0, counters=dict(ctl.counters), error=ctl.last_error)
        step(3)
        check("same_simulation_with_and_without_the_page", state_hash() == h_with, weeks=3)

    def scripted_exec(app):
        win = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
        win.resize(1460, 900)
        try:
            body(app, win)
            rep["finished"] = True
        except Exception:  # noqa: BLE001 - keep the checks made so far
            import traceback

            rep["finished"], rep["error"] = False, traceback.format_exc()
        win.close()
        return 0

    CountrySelectDialog.exec = fake_exec
    QApplication.exec = scripted_exec
    m2.QApplication.exec = scripted_exec
    t0 = time.monotonic()
    m2.launch_m2_app()
    rep["seconds"] = round(time.monotonic() - t0, 1)
    rep["ok"] = bool(rep.get("finished")) and all(c["ok"] for c in checks.values())
    (out / "engine1_dated.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--kernels", default="")
    ap.add_argument("--no-kernels", action="store_true")
    ap.add_argument("--scale", type=float, default=0.0)
    r = run(ap.parse_args())
    for k, c in r["checks"].items():
        print("OK  " if c["ok"] else "FAIL", k, json.dumps(c["detail"], ensure_ascii=False))
    print("dated" if r.get("dated") else "schematic", "dpr", r.get("dpr"), "seconds", r["seconds"], r.get("error", ""))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
