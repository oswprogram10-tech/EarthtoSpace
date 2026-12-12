"""A 5 ms UI heartbeat. Compare switch-to-visible time with longest event gap."""

import argparse, json, time
from pathlib import Path
import psutil
from PySide6.QtCore import Qt, QTimer, QEventLoop, QPoint
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from gfx_lab.viewer import Window
from gfx_lab.evidence import write

clock = time.perf_counter


def run(out, isolated=False, cycles=2):
    out.mkdir(parents=True, exist_ok=True)
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.processEvents()
    rows = []
    raw = []
    proc = psutil.Process()
    started = clock()
    win = Window(responsive=True) if isolated else Window()
    g = win.globe

    def done():
        if isolated:
            frame = g.displayed
            if frame and frame.issues:
                raise RuntimeError(frame.issues)
            return bool(
                frame
                and frame.ready
                and frame.compare == g.compare
                and frame.view == g.v
                and g.goal == g.v.distance
            )
        return bool(
            g.scene
            and g.scene is g.scenes.get(g.compare)
            and g.scene.quality == g.v.quality
            and getattr(g.scene, "ready", True)
            and g.goal == g.v.distance
        )

    def measure(stage, action, begin=None):
        stamps = [begin or clock()]
        loop = QEventLoop()
        timer = QTimer()
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        errors = []

        def tick():
            stamps.append(clock())
            try:
                if stamps[-1] - stamps[0] > 120 or not g.isVisible():
                    raise RuntimeError("timed out or hidden: " + win.status.text())
                if done():
                    loop.quit()
            except Exception as e:
                errors.append(e)
                loop.quit()

        timer.timeout.connect(tick)
        timer.start(5)
        action()
        loop.exec()
        timer.stop()
        if errors:
            raise errors[0]
        stamps.append(clock())
        gaps = [1000 * (b - a) for a, b in zip(stamps, stamps[1:])]
        raw.extend(
            dict(stage=stage, t_ms=round((a - started) * 1000, 3), gap_ms=round(t, 4))
            for a, t in zip(stamps, gaps)
        )
        rows.append(
            dict(
                stage=stage,
                q=g.v.quality,
                body=g.v.body,
                wall_ms=round((stamps[-1] - stamps[0]) * 1000, 3),
                max_gap_ms=round(max(gaps), 3),
                over_50=sum(v > 50 for v in gaps),
                ticks=len(stamps) - 2,
                ui_rss_mib=round(proc.memory_info().rss / 2**20, 2),
                render_rss_mib=round(
                    psutil.Process(g.worker.pid).memory_info().rss / 2**20, 2
                )
                if isolated
                else 0,
            )
        )
        print(rows[-1], flush=True)
        write(out / "switch.csv", rows)
        write(out / "heartbeat.csv", raw)

    try:
        measure("startup", win.show, started)
        for j in range(cycles):
            for q in (0, 1, 2):
                measure(f"quality_{j}_{q}", lambda: win.quality.setCurrentIndex(q))
        measure("Korea", lambda: win.regions.activated.emit(1))
        QTest.mouseClick(
            g, Qt.MouseButton.LeftButton, pos=QPoint(g.width() // 2, g.height() // 2)
        )
        if isolated:
            deadline = clock() + 10
            while "earth" not in g.v.marks and clock() < deadline:
                QTest.qWait(10)
        if "earth" not in g.v.marks:
            raise RuntimeError("pick")
        measure("Saturn", lambda: win.bodies.setCurrentText("Saturn"))
        if isolated:
            measure("J2000", win.axes.click)
            measure("compare", win.baseline.click)
            measure("release", win.baseline.click)
            if not g.displayed.image.save(str(out / "frame.png")):
                raise RuntimeError("save")
        (out / "session.json").write_text(
            json.dumps(
                dict(
                    isolated=isolated,
                    renderer=win.status.text(),
                    size=[g.width(), g.height()],
                    pixel_ratio=g.devicePixelRatioF(),
                    marks=g.v.marks,
                ),
                indent=2,
            )
        )
    finally:
        win.close()
        app.processEvents()
    if isolated and (g.worker.is_alive() or not g.worker.released):
        raise RuntimeError("worker retained")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--isolated", action="store_true")
    p.add_argument("--cycles", type=int, default=2)
    run(**vars(p.parse_args()))
