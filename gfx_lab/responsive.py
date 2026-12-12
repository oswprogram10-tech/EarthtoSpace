"""Optional single GL owner process. The UI never waits for a frame on input.

Use a latest-view mailbox, not an unbounded signal queue. Keep pick bytes,
camera and disk locations paired with the image that actually reached paint.
"""

import copy, sys, threading, time, os, multiprocessing
from dataclasses import dataclass
import moderngl, psutil
import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget, QApplication
from game.geo.schema import latlon_of_pixel
from . import reference
from .hud import Overlay
from .orbits import pick
from .scene import Scene
from .viewer import Globe


@dataclass(frozen=True)
class Frame:
    image: QImage
    hits: bytes
    view: object
    compare: bool
    ready: bool
    disks: tuple
    tiles: int
    ms: float
    number: int
    issues: tuple
    renderer: str


class Renderer(threading.Thread):
    def __init__(self):
        super().__init__(name="GFX frame owner")
        self.condition = threading.Condition()
        self.stopped = False
        self.request = None
        self.output = None
        self.error = None
        self.hit = self.mark = self.pid = None
        self.released = False

    def submit(self, view, size, compare):
        with self.condition:
            if self.request is None or self.request != (view, size, compare):
                self.request = (copy.deepcopy(view), size, compare)
                self.condition.notify()

    def close(self):
        with self.condition:
            self.stopped = True
            self.condition.notify()
        self.join()
        self.output = self.hit = self.mark = self.pid = None

    def run(self):
        # One command in flight. Only this relay touches the pipe.
        mp = multiprocessing.get_context("spawn")
        channel, child = mp.Pipe()
        proc = mp.Process(target=render_main, args=(child,), name="GFX offscreen")
        try:
            proc.start()
            self.pid = proc.pid
            child.close()
            prev = None
            ready = False
            while True:
                with self.condition:
                    self.condition.wait_for(
                        lambda: (
                            self.stopped
                            or self.hit is not None
                            or self.request is not None
                            and (self.request is not prev or not ready)
                        )
                    )
                    if self.stopped:
                        break
                    hit, self.hit = self.hit, None
                    if not hit:
                        prev = self.request
                if hit:
                    channel.send(hit)
                    result = channel.recv()
                    if isinstance(result, str):
                        raise RuntimeError(result)
                    self.mark = result
                    continue
                channel.send(prev)
                result = channel.recv()
                if isinstance(result, str):
                    raise RuntimeError(result)
                v, size, compare = prev
                pixels = channel.recv_bytes()
                im = QImage(pixels, *size, QImage.Format.Format_RGBA8888).copy()
                del pixels
                ready = result[0]
                self.output = Frame(im, channel.recv_bytes(), v, compare, *result)
            channel.send(None)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
        finally:
            child.close()
            channel.close()
            if proc.pid is not None:
                proc.join()
                self.released = proc.exitcode == 0
                proc.close()

    def sample(self, frame, x, y, body):
        w, h = frame.image.width(), frame.image.height()
        if not (0 <= x < w and 0 <= y < h):
            return
        k = 4 * ((h - 1 - int(y)) * w + int(x))
        texel = frame.hits[k : k + 4]
        if texel[3]:
            with self.condition:
                self.hit = ("pick", body, texel)
                self.condition.notify()


def render_main(channel):
    # Qt font rasterisation into QImage only, no desktop window in the child.
    if sys.platform == "linux":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        os.environ.setdefault("LP_NUM_THREADS", "1")
    _app = QApplication([])
    ctx = scene = old = None
    try:
        ctx = moderngl.create_standalone_context(
            require=330, **({"backend": "egl"} if sys.platform == "linux" else {})
        )
        renderer = ctx.info["GL_RENDERER"] + " / " + ctx.info["GL_VERSION"]
        scene = Scene(ctx)

        hud = Overlay(scene)
        ms = 0.0
        proc = psutil.Process()
        number = 0
        while True:
            command = channel.recv()
            if command is None:
                break
            if command[0] == "pick":
                _, body, texel = command
                a, b, c, tag = texel
                row, col = divmod((a | b << 8 | c << 16) - 1, 4096)
                lat, lon = latlon_of_pixel(np.array([col]), np.array([row]), 4096, 2048)
                channel.send(
                    (
                        body,
                        (
                            int(scene.dense[row, col]) if tag == 255 else -1,
                            float(lat[0]),
                            float(lon[0]),
                            int(scene.heights[row, col]) if tag == 255 else None,
                        ),
                    )
                )
                continue
            v, size, compare = command
            t = time.perf_counter()
            if compare and not old:
                old = reference.Scene(ctx, shared=scene)
            if not compare and old:
                old.release()
                old = None
            current = old or scene
            hud.s = current
            f = current.render(v, size)
            pixels = f.read(components=4)
            hits = f.read(attachment=1, components=4)
            im = QImage(pixels, *size, QImage.Format.Format_RGBA8888).mirrored(
                False, True
            )
            del pixels
            with QPainter(im) as p:
                hud.draw(p, v, ms, proc.memory_info().rss / 2**20)
            err = ctx.error
            if err != "GL_NO_ERROR":
                raise RuntimeError(err)
            ms = 1000 * (time.perf_counter() - t)
            ready = bool(compare or scene.ready)
            number += 1
            channel.send(
                (
                    ready,
                    tuple(current.disks),
                    0 if compare else scene.tile_count,
                    ms,
                    number,
                    tuple(current.issues),
                    renderer,
                )
            )
            channel.send_bytes(im.constBits())
            channel.send_bytes(hits)
    except Exception as exc:
        channel.send(str(exc) or type(exc).__name__)
    finally:
        if old:
            old.release()
        if scene:
            scene.release()
        if ctx:
            ctx.release()
        channel.close()


class ResponsiveGlobe(QWidget):
    go = Globe.go
    wheelEvent = Globe.wheelEvent
    mouseMoveEvent = Globe.mouseMoveEvent
    mousePressEvent = Globe.mousePressEvent

    def __init__(self, view, owner):
        super().__init__()
        self.v, self.owner = view, owner
        self.goal = view.distance
        self.down = None
        self.cursor = (0.0, 0.0)
        self.compare = False
        self.displayed = None
        self.worker = Renderer()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(16)
        self.worker.start()

    def advance(self):
        if self.worker.error:
            self.timer.stop()
            self.owner.fallback(self.worker.error)
            return
        if self.worker.mark:
            body, sample = self.worker.mark
            self.worker.mark = None
            self.v.marks[body] = sample
        if self.goal != self.v.distance:
            Globe.advance(self)
        scale = self.devicePixelRatioF()
        size = round(self.width() * scale), round(self.height() * scale)
        if min(size) > 0:
            self.worker.submit(self.v, size, self.compare)
        if self.worker.output is not self.displayed:
            self.update()

    def paintEvent(self, event):
        frame = self.worker.output
        if frame is not None:
            with QPainter(self) as p:
                p.drawImage(self.rect(), frame.image)
            if self.displayed is None:
                self.owner.status.setText("Isolated   /   " + frame.renderer)
            self.displayed = frame

    def mouseReleaseEvent(self, e):
        start, self.down = self.down, None
        frame = self.displayed
        if start is None or (e.position() - start).manhattanLength() > 4 or not frame:
            return
        x = e.position().x() * frame.image.width() / self.width()
        y = e.position().y() * frame.image.height() / self.height()
        body = pick(frame.disks, x, y)
        if body and (body != frame.view.body or frame.view.distance > 9):
            self.owner.bodies.setCurrentText(body.title())
            self.go(3.9 if body == "saturn" else 2.08)
        elif body:
            self.worker.sample(frame, x, y, body)

    def cleanup(self):
        self.timer.stop()
        self.worker.close()
        self.displayed = None
