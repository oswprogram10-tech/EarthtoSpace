"""Wall-clock Qt soak. Recreate the complete top level window and GL context."""

import argparse, csv, gc, json, math, time, weakref
from datetime import datetime, timezone
from pathlib import Path
import psutil
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from .viewer import Window
from .orbits import OVERVIEW
from .tiles import REGIONS, SLOTS

clock = time.monotonic


def utc():
    return datetime.now(timezone.utc).isoformat()


def path(v, t):
    sites = list(REGIONS.values())
    n = int(t // 24)
    f = (t % 24) / 24.0
    west, north = sites[n % 5][:2]
    d = (0.05, 0.05, 0.063, 2.08, 45.0, OVERVIEW, 45.0, 2.08, 0.05)
    x = f * (len(d) - 1)
    i = min(len(d) - 2, int(x))
    v.focus("earth")
    v.yaw = west + 3 + 1.35 * math.sin(f * math.tau)
    v.pitch = north - 3 + 0.55 * math.cos(f * math.tau)
    if n % 5 == 4 and 0.61 < f < 0.78:
        v.focus("saturn")
    v.distance = math.exp(math.log(d[i]) * (1 - x + i) + math.log(d[i + 1]) * (x - i))
    v.quality = (2, 2, 1, 0, 2)[n % 5]
    v.pin = "ABCD"[n % 4]
    v.light = west - 22


def run(out, seconds=1800.0, period=90.0, interval=100):
    if not all(math.isfinite(t) and t > 0 for t in (period, seconds, interval)):
        raise ValueError("positive durations required")
    out.mkdir(exist_ok=True, parents=True)
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setDepthBufferSize(24)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    p = psutil.Process()
    start = clock()
    active = 0.0
    stats = dict(
        start=utc(),
        pid=p.pid,
        requested_s=seconds,
        period_s=period,
        interval_ms=interval,
        frames=0,
        ready=0,
        full_tiles=0,
        comparison_frames=0,
        cycles=0,
        errors=[],
    )

    def rss():
        return round(p.memory_info().rss / 2**20, 3)

    with (
        (out / "lifecycle.csv").open("x", newline="", buffering=1) as events,
        (out / "motion.csv").open("x", newline="") as raw,
    ):
        log = csv.writer(events)
        log.writerow(
            (
                "utc",
                "elapsed_s",
                "motion_s",
                "window",
                "event",
                "rss_mib",
                "threads",
                "scene_collected",
                "widget_collected",
            )
        )
        writer = csv.writer(raw)
        writer.writerow(
            (
                "elapsed_s",
                "motion_s",
                "window",
                "frame",
                "body",
                "yaw",
                "lat",
                "distance",
                "q",
                "reference",
                "render_event_ms",
                "rss_mib",
                "cpu_mib",
                "gpu_est_mib",
                "tiles",
                "ready",
                "gl_error",
            )
        )
        count = math.ceil(seconds / period)
        for cycle in range(count):

            def event(tag, scene_free="", window_free=""):
                log.writerow(
                    (
                        utc(),
                        round(clock() - start, 3),
                        round(active, 3),
                        cycle,
                        tag,
                        rss(),
                        p.num_threads(),
                        scene_free,
                        window_free,
                    )
                )

            event("create")
            win = Window()
            g = win.globe
            g.timer.stop()
            win.show()
            QTest.qWait(60)
            if not g.isVisible() or not g.scene:
                raise RuntimeError(win.status.text())
            stats["renderer"] = win.status.text()
            stats["size"] = [g.width(), g.height()]
            event("opened")
            begin = clock()
            # Equal periods avoid a tiny final cycle when a frame overruns.
            while (delta := clock() - begin) < seconds / count:
                tick = clock()
                path(g.v, active + delta)
                # Exercise the real toggle and release path, at fixed quality.
                old = (
                    seconds / count * 0.61
                    < delta
                    < seconds / count * 0.61 + min(2.0, seconds / count * 0.20)
                )
                if old:
                    g.v.quality = 2
                win.baseline.setChecked(old)
                previous = g.last
                g.repaint()
                app.processEvents()
                if g.last == previous or g.scene is None or not g.isVisible():
                    raise RuntimeError("paint failed " + win.status.text())
                ms = 1000 * (clock() - tick)
                s = g.scenes[False]
                c = s.stream
                g.makeCurrent()
                error = g.c.error
                g.doneCurrent()
                if (
                    error != "GL_NO_ERROR"
                    or s.issues
                    or (not old and len(g.scenes) != 1)
                ):
                    raise RuntimeError((error, s.issues, len(g.scenes)))
                stats["frames"] += 1
                stats["ready"] += int(not old and s.ready)
                stats["comparison_frames"] += int(old)
                stats["full_tiles"] += int(not old and s.full_depth == 2)
                writer.writerow(
                    (
                        round(clock() - start, 4),
                        round(active + delta, 4),
                        cycle,
                        stats["frames"],
                        g.v.body,
                        round(g.v.yaw, 5),
                        round(g.v.pitch, 5),
                        round(g.v.distance, 7),
                        g.v.quality,
                        int(old),
                        round(ms, 3),
                        rss(),
                        round(c.cpu.used / 2**20, 3),
                        round((c.gpu.used + SLOTS * c.slot_bytes) / 2**20, 3),
                        s.tile_count,
                        int(not old and s.ready),
                        error,
                    )
                )
                if stats["frames"] % 50 == 0:
                    raw.flush()
                QTest.qWait(max(1, int(interval - (clock() - tick) * 1000)))
            active += clock() - begin
            event("closing")
            sr, wr = weakref.ref(s), weakref.ref(win)
            win.close()
            if (
                g.scenes
                or c.gpu.data
                or c.cpu.data
                or not c.disposed
                or len(c.slots) != SLOTS
            ):
                raise RuntimeError("live resources")
            win.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            del s, c, g, win
            gc.collect()
            event("destroyed", sr() is None, wr() is None)
            if sr() is not None or wr() is not None:
                stats["errors"].append(["retained", cycle])
            raw.flush()
            stats.update(
                cycles=cycle + 1, end=utc(), elapsed_s=clock() - start, motion_s=active
            )
            (out / "endurance.json").write_text(json.dumps(stats, indent=2))
            print(
                cycle + 1,
                round(active, 1),
                stats["frames"],
                rss(),
                stats["errors"][-1:],
                flush=True,
            )
    if stats["errors"] or active < seconds:
        raise RuntimeError(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seconds", type=float, default=1800)
    p.add_argument("--period", type=float, default=90)
    p.add_argument("--interval", type=int, default=100)
    run(**vars(p.parse_args()))
