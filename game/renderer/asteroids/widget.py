"""Opt-in Qt panel. No simulation ticks, commands, save hooks or owner data."""

import moderngl
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from game.renderer.globe.camera import OrbitCamera

from .render import Renderer
from .surface import load


class AsteroidView(QOpenGLWidget):
    renderer_type = Renderer
    province_selected = Signal(str)
    details = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(0)
        self.setFormat(fmt)
        self.setMinimumSize(360, 300)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.renderer = None
        self.surface = None
        self.selected = 0
        self.moving = False
        self.borders = True
        self.press = None
        self.last_hit = None
        self.error = ""
        self.frames = 0

    def show_body(self, key):
        data = load(key)
        lon, lat = data.meta["source"]["initial_view_deg"]
        self.surface = data
        self.camera = OrbitCamera(lon, lat, 2.9)
        self.reset()

    def reset(self):
        self.selected = 0
        self.last_hit = None
        self.moving = False
        self.press = None
        self.camera.reset()
        self.details.emit("끌어서 회전   ·   휠로 확대   ·   표면을 클릭해 프로빈스 선택")
        self.update()

    def initializeGL(self):
        try:
            self.ctx = moderngl.create_context(require=330)
            self.renderer = self.renderer_type(self.ctx)
            self.context().aboutToBeDestroyed.connect(self.release)
        except Exception as exc:
            self.error = str(exc)
            self.details.emit("OpenGL 초기화 실패  " + self.error)

    def release(self):
        if self.renderer is not None:
            self.makeCurrent()
            self.renderer.close()
            self.renderer = None
            self.doneCurrent()

    def paintGL(self):
        if self.renderer is None or self.surface is None:
            return
        try:
            if self.renderer.surface is not self.surface:
                self.renderer.bind(self.surface)
            target = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
            # Fit the complete bounding sphere in a narrow view as well.
            from dataclasses import replace
            from math import atan, degrees, radians, tan

            snap = self.camera.snapshot()
            aspect = target.size[0] / max(target.size[1], 1)
            if 0 < aspect < 1:
                snap = replace(snap, fov_deg=2 * degrees(atan(tan(radians(snap.fov_deg / 2)) / aspect)))
            self.renderer.render(target, snap, self.selected, self.borders, self.moving)
            self.frames += 1
        except Exception as exc:
            self.error = str(exc)
            self.details.emit("렌더링 실패  " + self.error)

    def select_pixel(self, x, y):
        if not self.renderer or not self.surface:
            return
        self.makeCurrent()
        try:
            if self.renderer.surface is not self.surface or not self.renderer.valid:
                return
            w, h = self.renderer.size
            hit = self.renderer.pick(x * w / self.width(), y * h / self.height())
        finally:
            self.doneCurrent()
        if hit is None:
            return
        self.last_hit = hit
        self.selected = hit["index"]
        self.details.emit(self.describe(hit))
        self.province_selected.emit(hit["province_id"])
        self.update()

    def describe(self, hit):
        return (
            f"{hit['province_id']}    ·    {hit['area_km2']:,.4f} km²    ·    "
            f"이웃 {len(self.surface.neighbors(self.selected))}개    ·    "
            f"DSK #{hit['plate_id']}    ·    λ {hit['longitude']:.2f}°  φ {hit['latitude']:.2f}°    ·    "
            f"Δh {hit['delta_km']:+.5f} km"
        )

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.press = e.position()
            self.last = self.press

    def mouseMoveEvent(self, e):
        if self.press is None:
            return
        if (e.position() - self.press).manhattanLength() > 4:
            self.moving = True
        if self.moving:
            d = e.position() - self.last
            self.camera.rotate_by(d.x(), d.y(), self.height())
            self.last = e.position()
            self.update()

    def mouseReleaseEvent(self, e):
        if self.press is None:
            return
        if not self.moving:
            self.select_pixel(e.position().x(), e.position().y())
        self.press = None
        self.moving = False
        self.update()

    def wheelEvent(self, e):
        self.zoom(e.angleDelta().y() / 120)
        e.accept()

    def zoom(self, steps):
        self.camera.look_at(
            self.camera.pitch_deg, self.camera.yaw_deg, max(0.24, self.camera.distance * (0.85**steps))
        )
        self.update()
