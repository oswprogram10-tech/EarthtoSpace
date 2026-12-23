"""S32 runtime R2: what the explore page leaves behind when the Qt event loop of a real application returns.

Run as its own process (tests/test_engine1_exit.py): ``python tests/engine1_exit_probe.py <scenario> <folder>``.
One QApplication, one window with the hooks the engine 1.0 controller uses, the controller installed as the game
installs it, the page opened through its menu action, then ``app.exec()`` ends the way the scenario says. The five
satellite "kernels" are synthetic SPK files (tests/sky_ext_synth.py, never real data) opened with the game's own
SpkFile, so each one is a real memory mapping of a file in <folder>. Prints one JSON line:

* maps_at_quit: mappings still there when aboutToQuit has been delivered to every slot (the last thing inside exec)
* maps_after_return: mappings after exec() returned; files_renamed: the five files could be renamed then
* gpu_releases: per page, times its GL objects were released (GpuObjects.releases, 0 or 1); gpu_made: GL started
* disposed, dispose_errors, exit_code, the controller's counters

Mappings are counted three ways: the SpkFile objects still open, /proc/self/maps lines of the folder (Linux) and,
on Windows, files of the folder that cannot be renamed (an open mapping forbids it).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

SCENARIOS = ("close", "quit", "error_exit", "ignored_close", "reentry", "page_error", "reopen", "never_opened",
             "satellites_off", "disabled")


def maps_of(folder: Path) -> int:
    p = Path("/proc/self/maps")
    if not p.exists():
        return -1  # not Linux: see the rename check
    key = str(folder.resolve())
    return sum(1 for line in p.read_text().splitlines() if key in line)


def renamable(folder: Path) -> bool:
    ok = True
    for f in sorted(folder.glob("*.bsp")):
        moved = f.with_suffix(".moved")
        try:
            os.replace(f, moved)
            os.replace(moved, f)
        except OSError:
            ok = False
    return ok


def main(scenario: str, folder: Path) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if scenario != "disabled":
        os.environ["EARTHTOSPACE_ENGINE1"] = "1"
    else:
        os.environ.pop("EARTHTOSPACE_ENGINE1", None)
    from engine1_sky_stub import StubProvider
    from PySide6.QtCore import QObject, QTimer, Signal
    from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QStackedWidget, QWidget
    from sky_ext_synth import line_segment, spk_bytes
    from test_engine1_satellites import FakeExt

    import game.engine1 as E
    from game.engine1.adapters import dated_sky as D
    from game.sky.spk_ext import SpkFile

    folder.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(D.SATELLITE_FILES):
        (folder / name).write_bytes(spk_bytes([line_segment(401 + i, 4, 0.0, [1e4, 0, 0], [0, 1, 0])]))

    class MappedExt(FakeExt):
        """FakeExt answers, plus a real mapping of each of the five files, dropped by close()."""

        def __init__(self, base):
            super().__init__(base)
            self.spk = [SpkFile(folder / n) for n in D.SATELLITE_FILES]

        def close(self) -> None:
            super().close()
            for s in self.spk:
                s.daf.close()

        def open_count(self) -> int:
            return sum(not s.daf.closed for s in self.spk)

    made: list = []

    def load_source(*_a, **_k):
        base = StubProvider()
        if scenario == "satellites_off":
            src = D.SkySource(base)
        else:
            src = D.SkySource(base, satellites=D.SatelliteSource(MappedExt(base), D.SAT_OPEN))
        made.append(src)
        return src

    D.load_source = load_source
    app = QApplication.instance() or QApplication([])

    class Worker(QObject):
        load_finished = Signal(object)

        def read_snapshot(self):
            return None

    class Box:
        pass

    class Win(QMainWindow):
        ignore_close = 0

        def __init__(self):
            super().__init__()
            self._view_stack = QStackedWidget()
            self._view_stack.addWidget(QWidget())
            self.setCentralWidget(self._view_stack)
            self._lbl_status = QLabel()
            self.worker = Worker()
            self.scenario_meta = Box()
            self.scenario_meta.start_year = 2035
            self.current_diff = Box()
            self.current_diff.render_frame = Box()
            self.current_diff.render_frame.week = 0
            self.resize(640, 400)

        def layer_unlocked(self, _layer):
            return True

        def closeEvent(self, event):  # noqa: N802 - like the game window: an ignored close keeps the game
            if self.ignore_close:
                self.ignore_close -= 1
                event.ignore()
                return
            super().closeEvent(event)

    win = Win()
    ctl = E.install(win)
    pages: list = []
    rep: dict = {"scenario": scenario, "installed": ctl is not None, "notes": []}

    def sky():
        return made[0].satellites.sky if made and made[0].satellites.sky is not None else None

    def open_count() -> int:
        s = sky()
        return s.open_count() if s is not None else 0

    def counts() -> dict:
        return {"spk_open": open_count(), "proc_maps": maps_of(folder)}

    def at_quit():  # connected after the controller: runs once its dispose has run
        rep["maps_at_quit"] = counts()

    app.aboutToQuit.connect(at_quit)

    def open_page():
        if ctl is None:
            return
        ctl.action.trigger()  # the menu entry, as the player opens it
        pages.append(ctl.page)

    def step1():
        open_page()
        rep["maps_open"] = counts()
        QTimer.singleShot(50, step2)

    def step2():
        if scenario in ("close", "page_error"):
            if scenario == "page_error":
                def broken():
                    raise RuntimeError("release failed")
                ctl.page.release = broken
            win.close()
        elif scenario in ("quit", "never_opened", "satellites_off", "disabled"):
            app.quit()
        elif scenario == "error_exit":
            def fatal(kind, exc, tb):
                rep["notes"].append(f"unhandled {kind.__name__}: {exc}")
                QApplication.exit(3)  # the error handler of a real program ends it with a code
            sys.excepthook = fatal
            QTimer.singleShot(0, lambda: (_ for _ in ()).throw(RuntimeError("slot failed")))
        elif scenario == "ignored_close":
            win.ignore_close = 1
            win.close()
            QTimer.singleShot(50, lambda: (rep.__setitem__("after_ignored_close", {
                "disposed": ctl.disposed, "visible": win.isVisible(), **counts()}), win.close()))
        elif scenario == "reentry":
            page = ctl.page
            inner = page.release

            def release_and_reenter():
                ctl.dispose()  # from inside dispose: must do nothing
                inner()
            page.release = release_and_reenter
            ctl.dispose()
            ctl.dispose()
            rep["open_after_dispose"] = ctl.open()
            rep["after_explicit_dispose"] = counts()
            win.close()
        elif scenario == "reopen":
            ctl.close()
            open_page()
            QTimer.singleShot(50, win.close)

    win.show()
    if scenario == "never_opened":
        QTimer.singleShot(0, step2)
    else:
        QTimer.singleShot(0, step1)
    code = app.exec()
    rep["exit_code"] = int(code)
    rep["maps_after_return"] = counts()
    rep["files_renamed"] = renamable(folder)
    if ctl is not None:
        rep["disposed"] = getattr(ctl, "disposed", None)  # None: a controller without this lifetime (before R2)
        rep["dispose_errors"] = getattr(ctl, "dispose_errors", None)
        rep["counters"] = ctl.counters
        rep["menu_action_left"] = ctl.action in win.menuBar().actions()
    s = sky()
    rep["sky_close_calls"] = s.closed if s is not None else 0
    rep["gpu_made"] = [p.gl._gpu.context is not None or p.gl._gpu.releases > 0 for p in pages if p is not None]
    rep["gpu_releases"] = [p.gl._gpu.releases for p in pages if p is not None]
    rep["engine1_imported_adapter"] = "game.engine1.controller" in sys.modules
    print(json.dumps(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], Path(sys.argv[2])))
