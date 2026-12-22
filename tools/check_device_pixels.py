"""Does every OpenGL view draw the last pixel row and column at fractional display scaling (125%, 150%, 175%)?

Opens the strategic viewport, the globe, the detail map, the giant-planet view and the engine 1.0 surface as real
windows and compares the size each one draws with the size of the framebuffer Qt made. Each framebuffer is also
painted magenta before every draw, so an undrawn row or column shows (a view that first clears everything to its
background hides it: there only the sizes tell). Exit code 1 when a view falls short or drew nothing.

The end of the program is checked apart from the pixels (WINDOWS-CLOSEOUT-R2: 0xC0000409 on Windows after five good
measurements). deleteLater() alone left all five windows alive, because no event loop runs here; they then outlived
QApplication and Qt aborted ("QPixmap: Must construct a QGuiApplication before a QPixmap"). Every view now goes through
measure -> release GPU objects -> delete the widget and its context, then the application is shut down with no window
left. Each step says so on stderr before it starts, so a crash names its step; a step that did not happen is exit code 1.

Linux:   QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1700x1200x24" .venv/bin/python tools/check_device_pixels.py --scale 1.25
Windows: .venv\\Scripts\\python tools\\check_device_pixels.py             (the display's own scaling)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
SIZES = [(800 + k, 600 + (3 * k) % 8) for k in range(8)]  # every remainder of width and height by 8


def drawn_size(cls, method: str, pick):
    """Notes the size every ``cls.method`` call draws; returns a function that gives the last one."""
    last, orig = [None], getattr(cls, method)

    def spy(self, *a, **k):
        last[0] = tuple(pick(a))
        return orig(self, *a, **k)

    setattr(cls, method, spy)
    return lambda: last[0]


def views():
    """name -> function that makes (widget, drew(), size()): did it draw with the GPU, and how many pixels."""
    def viewport():
        from game.core.engine import SimulationCore
        from game.core.state_diff import build_state_diff
        from game.renderer.gpu import GpuNodeRenderer
        from game.renderer.viewport import SpaceViewportWidget

        w = SpaceViewportWidget()
        w.set_frame_data(build_state_diff(SimulationCore.load_scenario("data/scenario_2035.json"), player_country_id=0).render_frame)
        return w, lambda: w.using_moderngl and not w.gpu_error, drawn_size(GpuNodeRenderer, "render", lambda a: a[1][2:])

    def globe():
        from game.geo.schema import load_geo
        from game.renderer.globe.widget import GlobeViewport
        from game.themes.loader import ThemeRegistry

        w = GlobeViewport()
        w.set_style(ThemeRegistry().default_style())
        w.set_geo(*load_geo(ROOT / "assets" / "maps" / "earth"))
        return w, lambda: w.using_gpu and w.frames_drawn > 0, lambda: tuple(w.last_record.device_size)

    def detail():
        import test_m5d_detail_map_view as T
        from game.renderer.detail_map.renderer import DetailRenderer
        from game.renderer.detail_map.scene import load_scene
        from game.renderer.detail_map.view import DetailGL

        d = Path(tempfile.mkdtemp())
        T._write_scene(d / "scenes")  # the test's small made-up scene: real ones are not in the repository
        T._write_kit(d / "kit", {"house_x": ("house", T._box(4, 3, 4, (0.8, 0.2, 0.1))),
                                 "shrub_x": ("nature", T._box(1, 1, 1, (0.1, 0.5, 0.1)))})
        w = DetailGL(load_scene(d / "scenes", d / "kit", "test_scene"))
        return w, lambda: w.renderer is not None and bool(w.last_stats), drawn_size(DetailRenderer, "render", lambda a: a[1:3])

    def giants():
        from game.giants_view.shading import GiantRenderer
        from game.giants_view.spec import load_spec
        from game.giants_view.view import GiantGL

        w = GiantGL(load_spec(), "jupiter")
        return w, lambda: w.frames_drawn > 0, drawn_size(GiantRenderer, "draw", lambda a: a[1][2:])

    def engine1():
        from game.engine1.render import EngineRenderer
        from game.engine1.session import ExploreSession
        from game.engine1.widget import Engine1GL

        w = Engine1GL(ExploreSession())
        return w, lambda: w.renderer is not None and w.last_frame is not None, drawn_size(EngineRenderer, "render", lambda a: a[1][2:])

    return {"viewport": viewport, "globe": globe, "detail_map": detail, "giants": giants, "engine1": engine1}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", default="", help="Qt scale factor (leave out on a display that is already scaled)")
    ap.add_argument("--json", default="", help="also write the result here")
    args = ap.parse_args()
    if args.scale:
        os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
        os.environ["QT_SCALE_FACTOR"] = args.scale
    os.chdir(ROOT)
    import numpy as np
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QImage, QOpenGLContext
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    rep: dict = {}

    def step(text: str) -> None:
        print(f"step: {text}", file=sys.stderr, flush=True)

    for name, make in views().items():
        step(f"{name}: measure")
        ended: list[int] = []  # one entry per GL context of this view that Qt destroyed
        w, drew, size_drawn = make()
        cls = type(w)
        paint = cls.paintGL

        def painted(self, paint=paint):
            f = QOpenGLContext.currentContext().functions()
            f.glDisable(0x0C11)  # GL_SCISSOR_TEST
            f.glClearColor(1.0, 0.0, 1.0, 1.0)
            f.glClear(0x4000)  # GL_COLOR_BUFFER_BIT
            paint(self)

        cls.paintGL = painted
        try:
            w.resize(*SIZES[0])
            w.show()
            end = time.monotonic() + 20.0
            while not drew() and time.monotonic() < end:
                app.processEvents()
                w.update()
                time.sleep(0.01)
            short = []
            for size in SIZES:
                w.resize(*size)
                for _ in range(3):
                    app.processEvents()
                im = w.grabFramebuffer().convertToFormat(QImage.Format.Format_RGB888)
                a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())
                a = a[:, :im.width() * 3].reshape(im.height(), im.width(), 3)
                left = (a[..., 0] > 250) & (a[..., 1] < 5) & (a[..., 2] > 250)
                fb = im.width(), im.height()
                if (w.width(), w.height()) != tuple(size):
                    raise RuntimeError(f"{name}: the window did not take the size {size}")
                if size_drawn() != fb or left[-1].mean() > 0.5 or left[0].mean() > 0.5 or left[:, -1].mean() > 0.5:
                    short.append({"size": size, "framebuffer": fb, "drawn": size_drawn(),
                                  "undrawn_row": bool(left[-1].mean() > 0.5 or left[0].mean() > 0.5),
                                  "undrawn_column": bool(left[:, -1].mean() > 0.5)})
            w.context().aboutToBeDestroyed.connect(lambda: ended.append(1))
            rep[name] = {"drew": bool(drew()), "dpr": w.devicePixelRatioF(), "short": short, "ok": bool(drew()) and not short}
        finally:
            cls.paintGL = paint
            step(f"{name}: release GPU objects")
            gpu = "with the context"  # the viewport and the globe have no release of their own
            if hasattr(w, "release_gpu"):
                w.release_gpu()
                gpu = "released" if w.renderer is None and getattr(w, "gpu_releases", 1) == 1 else "NOT released"
            w.close()
            step(f"{name}: delete widget and GL context")
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)  # no event loop here to do it
            app.processEvents()
        rep[name].update(widget_deleted=not shiboken6.isValid(w), context_destroyed=len(ended) == 1)
        rep[name]["gpu_objects"] = gpu
        del w, drew, size_drawn
    left = [type(x).__name__ for x in QApplication.topLevelWidgets()]
    for name, r in rep.items():
        print("OK  " if r["ok"] else "FAIL", name, f"dpr={r['dpr']:g} drew={r['drew']} short {len(r['short'])}/{len(SIZES)}",
              json.dumps(r["short"][:2]), flush=True)
    for name, r in rep.items():
        good = r["gpu_objects"] != "NOT released" and r["widget_deleted"] and r["context_destroyed"]
        r["ended_ok"] = good
        print("OK  " if good else "FAIL", f"{name} end: gpu_objects={r['gpu_objects']} widget_deleted={r['widget_deleted']} "
              f"context_destroyed={r['context_destroyed']}", flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(rep), encoding="utf-8")
    step("shut down QApplication")
    app.shutdown()
    print("OK  " if not left else "FAIL", f"application end: windows left {left}", flush=True)
    step("leave the interpreter")
    return 0 if not left and all(r["ok"] and r["ended_ok"] for r in rep.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
