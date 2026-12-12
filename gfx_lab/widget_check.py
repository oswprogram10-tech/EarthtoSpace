"""Drive a real Qt event loop. Timer gaps measure whole event-loop stalls."""

from pathlib import Path
import argparse, time, json
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtTest import QTest
from .viewer import Window
from .evidence import write


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    win = Window()
    win.show()
    g = win.globe
    rows = []
    stamps = []
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(lambda: stamps.append(time.perf_counter()))
    timer.start(5)

    def wait(check):
        end = time.perf_counter() + 75
        while not check():
            QTest.qWait(12)
            if time.perf_counter() > end or not g.isVisible():
                raise RuntimeError(win.status.text())

    def capture(name):
        QTest.qWait(80)
        assert (
            app.primaryScreen().grabWindow(win.winId()).save(str(out / (name + ".png")))
        )

    wait(lambda: g.scene and g.scene.ready)
    print(win.status.text(), flush=True)
    QTest.mouseClick(
        g, Qt.MouseButton.LeftButton, pos=QPoint(g.width() // 2, g.height() // 2)
    )
    assert "earth" in g.v.marks
    for ref in [True, False]:
        win.baseline.setChecked(ref)
        wait(lambda: g.scene is g.scenes.get(ref))
        for j, q in enumerate([0, 1, 2] * 2):
            start = time.perf_counter()
            stamps[:] = [start]
            win.quality.setCurrentIndex(q)
            wait(lambda: g.scene.quality == q and getattr(g.scene, "ready", True))
            stamps.append(time.perf_counter())
            rows.append(
                dict(
                    reference=ref,
                    cycle=j // 3,
                    q=q,
                    wall_ms=round((stamps[-1] - start) * 1000, 3),
                    max_timer_gap_ms=round(
                        max(b - a for a, b in zip(stamps, stamps[1:])) * 1000, 3
                    ),
                    timer_samples=len(stamps) - 2,
                )
            )
            write(out / "qt_switch.csv", rows)
        capture("reference" if ref else "viewer")
    win.regions.setCurrentIndex(1)
    win.regions.activated.emit(1)
    win.debug.click()
    wait(lambda: g.v.distance == g.goal and g.scene.ready and g.scene.tile_count > 0)
    capture("korea")
    win.bodies.setCurrentText("Saturn")
    wait(
        lambda: (
            g.v.distance == g.goal
            and g.scene.ready
            and g.scene.disks[-1].name == "saturn"
        )
    )
    capture("saturn")
    assert not g.scene.issues
    (out / "session.json").write_text(
        json.dumps(
            dict(
                renderer=win.status.text(),
                size=[g.width(), g.height()],
                marks=g.v.marks,
                errors=sorted(g.scene.issues),
            )
        )
    )
    win.close()
    assert not g.scenes
    flat = Window(True)
    flat.show()
    QTest.qWait(100)
    assert flat.grab().save(str(out / "flat.png"))
    flat.close()


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--out", type=Path, required=True)
    run(**vars(args.parse_args()))
