"""Run the independent cartography laboratory with python -m gfx_lab.viewer."""

import math
import sys
import time

import moderngl as gl
import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QOpenGLContext,
    QPainter,
    QPixmap,
    QSurfaceFormat,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .hud import Overlay
from . import reference, tiles
from .orbits import BODIES, OVERVIEW, pick
from .scene import ASSETS, SCREEN, Scene, View, wrap_deg
from .themes import LENSES


class Globe(QOpenGLWidget):
    def __init__(self, view, owner):
        super().__init__()
        self.v, self.owner = view, owner
        self.goal = view.distance
        self.cursor = (0.0, 0.0)
        self.down = None
        self.scene = None
        self.compare = False
        self.scenes = {}
        self.last = None
        self.ms = 0.0
        self.process = psutil.Process()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(16)

    def initializeGL(self):
        try:
            self.c = gl.create_context(require=330)
            self.scene = Scene(self.c)
            self.hud = Overlay(self.scene)
            self.scenes[False] = self.scene
            self.blit = self.c.program(
                vertex_shader=SCREEN,
                fragment_shader="""#version 330
                in vec2 st; uniform sampler2D img;out vec4 color;
                void main(){color=texture(img,st);}""",
            )
            self.quad = self.c.vertex_array(self.blit, [])
            self.context().aboutToBeDestroyed.connect(self.cleanup)
            self.owner.status.setText(
                self.c.info["GL_RENDERER"] + "   /   " + self.c.info["GL_VERSION"]
            )
        except Exception as exc:
            self.fail(str(exc))

    def fail(self, message):
        self.timer.stop()
        QTimer.singleShot(0, lambda: self.owner.fallback(message))

    def cleanup(self):
        if self.scene:
            self.makeCurrent()
            for scene in reversed(self.scenes.values()):
                scene.release()
            self.scenes.clear()
            if hasattr(self, "quad"):
                self.quad.release()
                self.blit.release()
            self.scene = None
            self.hud = None
            self.c.release()
            self.doneCurrent()

    def advance(self):
        if self.goal != self.v.distance:
            delta = math.log(self.goal / self.v.distance)
            d = (
                self.goal
                if abs(delta) < 0.003
                else self.v.distance * math.exp(max(-0.28, min(0.28, delta * 0.20)))
            )
            self.v.zoom(d, self.cursor, self.width() / max(1, self.height()))
        self.update()

    def paintGL(self):
        if not self.scene:
            return
        stamp = time.perf_counter()
        if self.last:
            self.ms = (
                self.ms * 0.85 + (stamp - self.last) * 150
                if self.ms
                else (stamp - self.last) * 1000
            )
        self.last = stamp
        try:
            scale = self.devicePixelRatioF()
            size = round(self.width() * scale), round(self.height() * scale)
            painter = QPainter(self)
            painter.beginNativePainting()
            screen = self.c.detect_framebuffer(self.defaultFramebufferObject())
            if not self.compare and True in self.scenes:
                self.scenes.pop(True).release()
            if self.compare not in self.scenes:
                self.scenes[True] = reference.Scene(self.c, shared=self.scenes[False])
            self.scene = self.scenes[self.compare]
            self.hud.s = self.scene
            self.scene.render(self.v, size)
            screen.use()
            self.c.viewport = (0, 0, *size)
            self.c.enable_only(0)
            self.scene.buffers[0].use(0)
            self.quad.render(vertices=3)
            self.context().functions().glPixelStorei(
                0x0CF5, 4
            )  # restore Qt glyph atlas row alignment
            painter.endNativePainting()
            painter.scale(1 / scale, 1 / scale)
            self.hud.draw(
                painter, self.v, self.ms, self.process.memory_info().rss / 2**20
            )
            painter.end()
        except Exception as exc:
            if "painter" in locals() and painter.isActive():
                painter.end()
            self.fail(str(exc))

    def go(self, distance):
        self.cursor = (0.0, 0.0)
        self.goal = distance

    def wheelEvent(self, e):
        self.cursor = (
            2 * e.position().x() / self.width() - 1,
            1 - 2 * e.position().y() / self.height(),
        )
        step = e.angleDelta().y() / 120 or e.pixelDelta().y() / 50
        self.goal = max(
            0.04,
            min(
                OVERVIEW,
                self.goal
                * math.exp(
                    -max(-8, min(8, step)) * (0.18 + 0.31 * self.goal / (self.goal + 8))
                ),
            ),
        )
        e.accept()

    def mousePressEvent(self, e):
        self.down = self.prev = e.position()

    def mouseMoveEvent(self, e):
        if self.down is not None and (e.position() - self.down).manhattanLength() > 4:
            delta = e.position() - self.prev
            self.prev = e.position()
            k = min(2, self.v.distance) * 56 / max(self.height(), 1)
            self.v.yaw = wrap_deg(self.v.yaw - delta.x() * k)
            self.v.pitch = max(-89.9, min(89.9, self.v.pitch + delta.y() * k))

    def mouseReleaseEvent(self, e):
        start, self.down = self.down, None
        if (
            start is None
            or (e.position() - start).manhattanLength() > 4
            or not self.scene
        ):
            return
        x, y = (e.position() * self.devicePixelRatioF()).toTuple()
        body = pick(self.scene.disks, x, y)
        if body and (body != self.v.body or self.v.distance > 9):
            self.owner.bodies.setCurrentText(body.title())
            self.go(3.9 if body == "saturn" else 2.08)
        elif body:
            self.makeCurrent()
            try:
                sample = self.scene.sample(x, y)
                if sample is not None:
                    self.v.marks[body] = sample
            finally:
                self.doneCurrent()


class Window(QWidget):
    def __init__(self, software=False, responsive=False):
        super().__init__()
        self.setWindowTitle("EarthtoSpace    /    Graphics Lab")
        self.resize(1340, 870)
        self.setMinimumSize(1000, 620)
        self.setStyleSheet("""
          QWidget { background:#0a121f; color:#ceddea; font:13px 'Segoe UI'; }
          QComboBox,QPushButton {border:1px solid #314458; border-radius:5px;
             padding:6px 9px; background:#132234;}
          QPushButton:hover, QComboBox:hover {background:#233951; border-color:#6195af}
          QComboBox::drop-down {border:0px; width:14px;}
          QLabel {color:#9fb7cd; padding:5px;}""")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(0)
        self.v = v = View()
        self.status = QLabel()
        if software:
            self.fallback("OpenGL 3.3 unavailable or --flat selected")
            return
        if responsive:
            from .responsive import ResponsiveGlobe

            g = ResponsiveGlobe(v, self)
        else:
            g = Globe(v, self)
        self.globe = g
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 10, 12, 10)
        self.box.addLayout(bar)
        self.box.addWidget(g, 1)
        tools = QHBoxLayout()
        tools.setContentsMargins(12, 8, 12, 8)
        self.box.addLayout(tools)

        def combo(items, initial, change, hint):
            c = QComboBox()
            c.addItems(items)
            c.setCurrentIndex(initial)
            c.currentIndexChanged.connect(change)
            c.setToolTip(hint)
            bar.addWidget(c)
            return c

        def button(row, title, fn):
            b = QPushButton(title)
            b.clicked.connect(lambda: fn())
            row.addWidget(b)

        def switch(i):
            v.focus(list(BODIES)[i])
            g.go(3.9 if v.body == "saturn" else 2.08)

        bar.addWidget(QLabel("FOCUS"))
        self.bodies = combo([x.title() for x in BODIES], 0, switch, "Select a body")
        combo(
            [f"Era {i}" for i in range(1, 7)],
            3,
            lambda i: setattr(v, "era", i + 1),
            "Era for automatic styling",
        )
        combo(
            ["Auto theme", "A  Copperplate", "B  Meridian", "C  Downlink", "D  Vector"],
            0,
            lambda i: setattr(v, "pin", ("auto", "A", "B", "C", "D")[i]),
            "Pin a style",
        )
        combo(LENSES, 0, lambda i: setattr(v, "lens", i), "Earth test lens")
        bar.addStretch()
        self.quality = combo(
            ["Low 1K", "Mid 2K", "High 4K"],
            1,
            lambda i: setattr(v, "quality", i),
            "Earth texture resolution",
        )
        combo(
            ["Auto LOD", "LOD 0", "LOD 1", "LOD 2"],
            0,
            lambda i: setattr(v, "lod", i - 1),
            "Geometry",
        )
        combo(
            ["DEM ×1", "DEM ×7", "DEM ×15"],
            1,
            lambda i: setattr(v, "exaggeration", (1.0, 7.0, 15.0)[i]),
            "Vertical display scale",
        )
        button(bar, "Light +", lambda: setattr(v, "light", wrap_deg(v.light + 30)))
        button(bar, "Clouds", lambda: setattr(v, "clouds", not v.clouds))
        for title, distance in [
            ("Near", 0.09),
            ("Globe", 2.08),
            ("Orbit", 6.0),
            ("Lunar scale", 45.0),
            ("Solar system", OVERVIEW),
        ]:
            button(tools, title, lambda d=distance: g.go(d))

        inspector = QHBoxLayout()
        inspector.setContentsMargins(12, 0, 12, 8)
        self.box.addLayout(inspector)

        def toggle(label, attr, obj=v):
            control = QPushButton(label)
            control.setCheckable(True)
            control.setChecked(getattr(obj, attr))
            control.setStyleSheet(
                "QPushButton:checked {background:#184a51; color:#9df8d8; border-color:#378e89}"
            )
            control.toggled.connect(lambda flag: setattr(obj, attr, flag))
            inspector.addWidget(control)
            return control

        self.baseline = toggle("Compare 01–06", "compare", g)
        self.debug = toggle("Tile edges", "debug")
        for label, attr in [
            ("Prefetch", "prefetch"),
            ("Atmosphere", "atmosphere"),
            ("Reflection", "reflect"),
            ("Rings", "rings"),
            ("Shadows", "shadow"),
        ]:
            toggle(label, attr)
        self.axes = toggle("J2000", "j2000")
        self.axes.setToolTip(
            "Inspect non-Earth IAU axes at ET 0. Earth stays geographic. Missing frames stay local."
        )
        inspector.addStretch()
        self.regions = QComboBox()
        self.regions.addItems(["Terrain sites", *tiles.REGIONS])
        inspector.addWidget(self.regions)

        def jump(i):
            if not i:
                return
            region = list(tiles.REGIONS)[i - 1]
            west, north = tiles.REGIONS[region][:2]
            self.bodies.setCurrentText("Earth")
            v.yaw, v.pitch = west + 3, north - 3
            if region == "Himalaya":
                v.pitch = 28.0
            v.light = v.yaw - 28.0
            v.clouds = False
            g.go(0.056)

        self.regions.activated.connect(jump)

        def himalaya():
            self.bodies.setCurrentText("Earth")
            v.yaw, v.pitch, v.light = 85.6, 27.6, 64.0
            g.go(0.068)

        button(tools, "Himalaya", himalaya)
        button(tools, "Labels", lambda: setattr(v, "labels", not v.labels))
        tools.addStretch()
        tools.addWidget(
            QLabel("Drag to rotate   ·   Scroll to zoom   ·   Click to inspect")
        )
        self.box.addWidget(self.status)

    def closeEvent(self, event):
        if hasattr(self, "globe"):
            self.globe.timer.stop()
            self.globe.cleanup()
        super().closeEvent(event)

    def fallback(self, message):
        if hasattr(self, "globe"):
            self.globe.hide()
            self.globe.timer.stop()
        self.status.setText("2D fallback   /   " + message)
        self.status.setWordWrap(True)
        self.box.addWidget(self.status)
        flat = QLabel()
        flat.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img = QPixmap(str(ASSETS / "earth/surface.png"))
        if img.isNull():
            flat.setText(
                "Extract the assets ZIP beside the viewer. Expected "
                + str(ASSETS / "earth/surface.png")
            )
        else:
            flat.setPixmap(
                img.scaledToWidth(980, Qt.TransformationMode.SmoothTransformation)
            )
        self.box.addWidget(flat, 1)


def main():
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(sys.argv)
    probe = QOpenGLContext()
    probe.setFormat(fmt)
    software = (
        "--flat" in sys.argv or not probe.create() or probe.format().version() < (3, 3)
    )
    window = Window(software, responsive="--responsive" in sys.argv)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
