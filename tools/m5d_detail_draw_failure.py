"""What happens when the detail map cannot start or stops drawing? Checked in the real build/m2_app.py (1836).

Faults are injected in this process only; no game code knows about them. Cases (one program run each):

  rounds         a normal visit, then for every stage: enter -> fault -> message -> repaint and resize -> back -> enter
                 again, normal. Stages: half-made renderer, framebuffer lookup, first frame, middle of a later frame
                 (ground drawn, models not), first frame after a resize. Then a new GL context for an open page.
  close_failing  the window is closed while the report of a drawing fault is still on its way
  close_release  the window is closed and freeing the GPU objects itself fails

Per stage: nothing is raised out of Qt's paint call, the page and the status line say so in Korean without raw text or
paths, the GPU objects are gone after exactly one release in the context that made them, going back leaves the globe
(camera, selection, tab, picture) as it was, the next visit draws the same picture as the first normal one, and the
simulation hash and a save are byte for byte the same.

The scene is a SMALL MADE-UP one (the test's). It says nothing about how real terrain looks. --local uses the scenes and
kit under local_data instead.

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1100x24" .venv/bin/python tools/m5d_detail_draw_failure.py
Windows: .venv\\Scripts\\python tools\\m5d_detail_draw_failure.py --runs 5
"""

from __future__ import annotations

import argparse
import atexit
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ("rounds", "close_failing", "close_release")
STAGES = ("half_made_renderer", "framebuffer", "first_frame", "mid_draw", "after_resize")
SECRET = r"injected GL_OUT_OF_MEMORY C:\Users\tester\local_data\m5d_detail_kit"
RAW = ("injected", "GL_OUT", "Users", "local_data", "Error", ":\\")
LAT, LON = 35.3609, 126.4433  # Jeolla


class Fault(RuntimeError):
    pass


def child(case: str, local: bool) -> int:
    rep: dict = {"case": case, "problems": [], "stages": {}, "raised": []}
    atexit.register(lambda: print("EXIT " + json.dumps(rep, ensure_ascii=False), flush=True))  # after PySide's own
    sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
    os.chdir(ROOT)
    os.environ["EARTHTOSPACE_DETAIL_MAP"] = "1"
    tmp = Path(tempfile.mkdtemp(prefix="ets_detail_"))
    if not local:
        platform = os.environ.get("QT_QPA_PLATFORM")
        import test_m5d_detail_map_view as T

        if platform is None:  # the test module asks for "offscreen" when nothing is set; this check needs real windows
            os.environ.pop("QT_QPA_PLATFORM", None)
        T._write_scene(tmp / "scenes")
        T._write_kit(tmp / "kit", {"house_x": ("house", T._box(4, 3, 4, (0.8, 0.2, 0.1))),
                                   "shrub_x": ("nature", T._box(1, 1, 1, (0.1, 0.5, 0.1)))})
        os.environ.update(EARTHTOSPACE_DETAIL_SCENES=str(tmp / "scenes"), EARTHTOSPACE_DETAIL_KIT=str(tmp / "kit"))

    import moderngl
    import shiboken6
    from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
    from PySide6.QtGui import QImage, QOpenGLContext
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import build.m2_app as m2
    from game.core.persistence import save_simulation
    from game.renderer.detail_map import view as V
    from game.renderer.detail_map.renderer import DetailRenderer
    from game.ui.country_select import CountrySelectDialog
    from game.ui.main_window import MainWindow

    sys.excepthook = lambda t, e, tb: rep["raised"].append(f"{t.__name__}: {str(e)[:80]}")  # PySide sends slot/paint errors here

    def need(ok, text: str) -> None:
        if not ok:
            rep["problems"].append(text)

    # ---------------------------------------------------------------- faults
    armed = {"stage": "", "fired": 0}

    def fire(stage: str) -> None:
        if armed["stage"] == stage:
            armed["fired"] += 1
            raise Fault(SECRET)

    def after(cls, name, hook):
        orig = getattr(cls, name)

        def call(self, *a, **k):
            hook(self, *a, **k)
            return orig(self, *a, **k)

        setattr(cls, name, call)
        return orig

    after(DetailRenderer, "_keep", lambda self, obj: len(self._objs) >= 5 and fire("half_made_renderer"))
    after(DetailRenderer, "render", lambda self, *a, **k: fire("first_frame"))
    lookup = moderngl.Context.detect_framebuffer

    def detect(self, *a, **k):
        if isinstance(inspect.currentframe().f_back.f_locals.get("self"), V.DetailGL):
            fire("framebuffer")
            fire("after_resize")
        return lookup(self, *a, **k)

    moderngl.Context.detect_framebuffer = detect

    class Broken:
        def render(self, **k):
            fire("mid_draw")

    # what a release leaves behind, asked of GL itself inside the owning context
    freed: list[dict] = []
    free = DetailRenderer._free_objects if hasattr(DetailRenderer, "_free_objects") else DetailRenderer.release
    kinds = {"Program": "glIsProgram", "Buffer": "glIsBuffer", "Texture": "glIsTexture", "VertexArray": "glIsVertexArray"}

    def spy(self):
        if not self._objs:
            return free(self)
        names = [(type(o).__name__, o.glo) for o in self._objs]
        cur = QOpenGLContext.currentContext()
        fn = cur.extraFunctions() if cur is not None else None

        def alive():
            return sum(bool(getattr(fn, kinds[k])(n)) for k, n in names) if fn is not None else -1

        before = alive()
        free(self)
        freed.append({"objects": len(names), "alive_before": before, "alive_after": alive()})

    setattr(DetailRenderer, free.__name__, spy)

    # ---------------------------------------------------------------- the player
    def accept(dlg):
        c = dlg._scen_combo
        c.setCurrentIndex(next(i for i in range(c.count()) if Path(str(c.itemData(i))).name == "scenario_1836.json"))
        dlg._list.setCurrentRow(0)
        dlg._accept_selected()
        return CountrySelectDialog.DialogCode.Accepted

    CountrySelectDialog.exec = accept

    def pump(n: int = 6) -> None:
        for _ in range(n):
            QApplication.processEvents()
            time.sleep(0.005)

    def pixels(gl) -> bytes:
        im = gl.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
        return bytes(im.constBits())

    def difference(a: bytes, b: bytes, width: int) -> str:
        if len(a) != len(b):
            return f"size {len(a)} -> {len(b)} bytes"
        px = [i // 4 for i in range(0, len(a), 4) if a[i:i + 4] != b[i:i + 4]]
        xs, ys = [p % width for p in px], [p // width for p in px]
        return f"{len(px)} pixels in x {min(xs)}..{max(xs)}, y {min(ys)}..{max(ys)}" if px else "none"

    def picture(g) -> bytes:
        """The globe without the mark on the state under the mouse (the mouse may be anywhere, also in another program)."""
        QApplication.sendEvent(g, QEvent(QEvent.Type.Leave))
        need(g.hover_dense < 0, "the mouse mark is still on the globe")
        return pixels(g)

    def settle(g) -> None:
        """Wait until the globe has loaded its relief and its picture stands still: it is compared below."""
        stop, last, still = time.monotonic() + 60, None, 0
        while still < 5 and time.monotonic() < stop:
            pump(20)
            now, r = pixels(g), g._renderer
            loading = r.mesh.heights.pending is not None or r.relief.pending is not None
            still, last = still + 1 if now == last and not loading else 0, now
        need(still >= 5, "the globe did not finish loading within 60 s")

    def play(win) -> None:
        g = win.globe
        g.look_at(LAT, LON, 0.35)
        settle(g)
        QTest.mouseClick(g, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(g.width() // 2, g.height() // 2))
        pump(20)

        def click(b) -> None:
            QTest.mouseClick(b, Qt.MouseButton.LeftButton)
            pump()

        def globe():
            return ([g.camera.yaw_deg, g.camera.pitch_deg, g.camera.distance], win._selected_readonly_code(),
                    win._layer_group.checkedId(), win._view_stack.currentWidget() is g, win._btn_detail_map.isVisible(),
                    (win.width(), win.height()))

        def sim(name):
            core = win.worker._core
            with win.worker._core_lock:
                return core.state.compute_state_hash(), Path(save_simulation(core, tmp / name)).read_bytes()

        def enter():
            click(win._btn_detail_map)
            pump()
            return win._detail_view

        size, globe0, sim0 = (win.width(), win.height()), globe(), sim("before.sav")
        need(globe0[1] and globe0[3] and globe0[4], f"start: {globe0}")
        QTest.mouseMove(win._btn_detail_map)
        settle(g)
        picture0 = picture(g)

        v = enter()
        need(v is not None and v.gl.renderer is not None and not v.failure and v.gl.last_stats, "normal visit does not draw")
        if case == "close_failing":
            break_models(v)
            v.gl.repaint()  # fails; the page's report is queued
            need(armed["fired"] == 1 and v.failure == "", "the report is not on its way")
            finish(win, v)
            return
        if case == "close_release":
            DetailRenderer.release = lambda self: (_ for _ in ()).throw(Fault(SECRET))
            finish(win, v)
            need("해제 실패" in getattr(v.gl, "release_note", ""), "the failed release is not noted")
            return
        normal = pixels(v.gl)
        need(len({normal[i:i + 4] for i in range(0, len(normal), 4 * 997)}) > 5, "the normal picture is one flat colour")
        click(v.btn_back)
        need(globe() == globe0, "normal visit: the globe is not as it was")
        for stage in STAGES:
            one(stage, win, enter, click, globe, globe0, normal, size)
            now = picture(g)
            need(now == picture0,
                 f"{stage}: the globe's picture changed: {difference(picture0, now, g.grabFramebuffer().width())}")
        # an open page whose GL context goes away and comes back (Qt does this when a window moves to another parent)
        v = enter()
        gl, n = v.gl, len(freed)
        gl.camera.orbit(40, 10)
        cam, old = (gl.camera.yaw_deg, gl.camera.pitch_deg), int(shiboken6.getCppPointer(gl.context())[0])
        gone = []
        gl.context().aboutToBeDestroyed.connect(lambda: gone.append(1))
        lay = v.layout()
        lay.removeWidget(gl)
        gl.setParent(None)
        gl.show()
        pump(20)
        lay.addWidget(gl, 1)
        gl.show()
        pump(20)
        rep["new_context"] = {"destroyed": len(gone), "old": old, "releases": getattr(gl, "gpu_releases", None), "freed": freed[n:]}
        need(gone and gl.renderer is not None and not v.failure and not gl.error, "new context: the map does not draw again")
        need((gl.camera.yaw_deg, gl.camera.pitch_deg) == cam, "new context: the camera moved")
        need(len(freed) - n == getattr(gl, "gpu_releases", -1) and all(f["alive_after"] == 0 for f in freed[n:]),
             f"new context: {rep['new_context']}")
        click(v.btn_back)
        need(globe() == globe0, "new context: the globe is not as it was")
        other = sorted(m for m in sys.modules if m.startswith(("game.engine1", "game.giants_view")))
        need(not other, f"views that are switched off were imported: {other[:3]}")
        need(sim("after.sav") == sim0, "the simulation or the save changed")
        finish(win, None)

    def break_models(v) -> None:
        armed.update(stage="mid_draw", fired=0)
        for s in v.gl.renderer.sets:
            for lod in s["lods"].values():
                lod["vao"] = Broken()

    def one(stage, win, enter, click, globe, globe0, normal, size) -> None:
        n, raised = len(freed), len(rep["raised"])
        starting = stage == "half_made_renderer"
        armed.update(stage=stage if stage in ("half_made_renderer", "framebuffer", "first_frame") else "", fired=0)
        v = enter()
        if stage == "mid_draw":
            for _ in range(3):
                v.gl.repaint()
            need(v.gl.renderer is not None, "mid_draw: failed too early")
            break_models(v)
            v.gl.repaint()
        elif stage == "after_resize":
            armed["stage"] = stage
            win.resize(size[0] - 40, size[1] - 30)
        pump()
        gl = v.gl
        want = V.GL_FAILED_MESSAGE if starting else getattr(V, "DRAW_FAILED_MESSAGE", "?")
        texts = [v.lbl_title.text(), v.lbl_message.text(), win._lbl_status.text(), win._lbl_status.toolTip()]
        out = {"fired": armed["fired"], "message": v.failure == want == win._lbl_status.text() == v.lbl_message.text(),
               "gl_hidden": gl.isHidden(), "back_visible": v.btn_back.isVisible(), "freed": freed[n:],
               "releases": getattr(gl, "gpu_releases", None), "note": getattr(gl, "release_note", None)}
        rep["stages"][stage] = out
        if v.failure and os.environ.get("ETS_SHOT"):
            win.grab().save(str(Path(os.environ["ETS_SHOT"]) / f"{stage}.png"))
        for k in range(5):  # the fault is still there: painting, resizing and starting again must not reach it
            gl.show()
            gl.repaint()
            win.resize(size[0] - 10 * k, size[1] - 10 * k)
            pump(2)
        gl.hide()
        out["fired_after_more_paints"] = armed["fired"]
        win.resize(*size)
        pump()
        need(armed["fired"] == 1, f"{stage}: the fault was reached {armed['fired']} times")
        need(rep["raised"][raised:] == [], f"{stage}: raised out of Qt's call: {rep['raised'][raised:][:2]}")
        need(out["message"] and out["gl_hidden"] and out["back_visible"], f"{stage}: message {out}")
        need("표시 전용" not in texts[0] and not any(r in t for r in RAW for t in texts), f"{stage}: texts {texts}")
        got = freed[n:]
        need(len(got) == 1 and got[0]["alive_after"] == 0 and got[0]["alive_before"] == got[0]["objects"],
             f"{stage}: GPU objects {got}")
        need(out["releases"] == (0 if starting else 1) and out["note"] == "", f"{stage}: releases {out['releases']} {out['note']}")
        armed["stage"] = ""
        click(v.btn_back)
        need(win._detail_view is None and globe() == globe0, f"{stage}: back on the globe {globe()}")
        need(len(freed) == n + 1, f"{stage}: released again on the way back")
        v2 = enter()
        need(v2 is not None and v2 is not v and not v2.failure and not win.detail_map_error
             and "표시 전용" in win._lbl_status.text(), f"{stage}: the next visit is not normal")
        out["same_picture_next_visit"] = v2 is not None and v2.gl.renderer is not None and pixels(v2.gl) == normal
        need(out["same_picture_next_visit"], f"{stage}: the next visit draws another picture")
        click(v2.btn_back)
        need(globe() == globe0, f"{stage}: the globe after the next visit")

    def finish(win, v) -> None:
        win.close()
        need(not win.isVisible() and win._detail_view is None, "the window did not close")
        need(not win.worker.isRunning(), "the simulation thread still runs")
        if v is not None:
            need(v.gl.renderer is None, "the page kept its renderer")

    run, t_end = QApplication.exec, time.monotonic() + 120

    def look() -> None:
        win = next((x for x in QApplication.topLevelWidgets() if isinstance(x, MainWindow)), None)
        if time.monotonic() > t_end:
            timer.stop()
            need(False, f"the window was not ready in 120 s: window={win is not None}, globe={getattr(win, 'globe', None) is not None}, "
                        f"first week={getattr(win, 'current_diff', None) is not None}, "
                        f"globe status={win.globe.renderer_status() if win is not None and win.globe is not None else None}")
            if win is not None:
                win.close()
            QApplication.exit(3)
            return
        if win is None or win.globe is None or win.current_diff is None or not win.globe.using_gpu:
            return
        timer.stop()
        try:
            play(win)
        except Exception:  # noqa: BLE001 - recorded; the window still has to close
            rep["problems"].append("check stopped: " + traceback.format_exc()[-900:])
            win.close()
        QApplication.quit()

    timer = QTimer()
    timer.timeout.connect(look)

    def exec_(*_a) -> int:
        timer.start(100)
        return run()

    m2.QApplication.exec = exec_
    rc = m2.main()
    rep["ended"] = True
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", choices=(*CASES, "all"), default="all")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=1, help="programs at the same time")
    ap.add_argument("--local", action="store_true", help="real scenes and kit under local_data")
    ap.add_argument("--json", default="")
    ap.add_argument("--shots", default="", help="folder for a picture of every failure page")
    ap.add_argument("--child", choices=CASES, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.child:
        return child(a.child, a.local)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    if a.shots:
        Path(a.shots).mkdir(parents=True, exist_ok=True)
        env["ETS_SHOT"] = str(Path(a.shots).resolve())
    rows, failed = [], 0

    def one_run(case):
        cmd = [sys.executable, str(Path(__file__).resolve()), "--child", case, *(["--local"] if a.local else [])]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, env=env,
                               cwd=str(ROOT))
            line = next((x for x in reversed(r.stdout.splitlines()) if x.startswith("EXIT ")), None)
            rep = json.loads(line[5:]) if line else {"case": case, "problems": ["ended before its last word"], "raised": []}
            bad = list(rep["problems"])
            if r.returncode != 0:
                bad.append(f"exit code {r.returncode} (0x{r.returncode & 0xFFFFFFFF:08X})")
            if rep["raised"]:
                bad.append(f"raised out of Qt calls: {len(rep['raised'])}, first {rep['raised'][0]}")
            bad += [f"stderr: {x.strip()[:200]}" for x in r.stderr.splitlines()
                    if any(b in x for b in ("Traceback", "already deleted", "Must construct", "Destroyed while", "Fatal"))]
        except subprocess.TimeoutExpired:
            rep, bad = {"case": case}, ["no end within 300 s"]
        return case, rep, bad

    with ThreadPoolExecutor(max(1, a.jobs)) as pool:
        done = list(pool.map(one_run, [c for c in CASES if a.case in (c, "all")] * a.runs))
    for case, rep, bad in done:
        failed += bool(bad)
        rows.append({"case": case, "report": rep, "problems": bad})
        print("FAIL" if bad else "OK  ", case, *(f"\n     - {b}" for b in bad), flush=True)
        for s, o in rep.get("stages", {}).items():
            print(f"       {s}: fault reached {o['fired_after_more_paints'] if 'fired_after_more_paints' in o else o['fired']}x, "
                  f"message {o['message']}, freed {o['freed']}, same picture next visit {o.get('same_picture_next_visit')}")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows) - failed} of {len(rows)} runs fine")
    return 1 if failed or not rows else 0


if __name__ == "__main__":
    raise SystemExit(main())
