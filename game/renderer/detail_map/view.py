"""M5-D detail map view: its own page in the main window's map stack, entered and left only by buttons.

Left drag orbits, right/middle drag pans, the wheel moves the detail camera (never the globe's). The top bar
holds the "지구본으로 돌아가기" button. When the scene or a model is missing the page says so in words and
draws nothing (no stand-in shapes, no success message).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from game.ui.elided_label import ElidedLabel

from .scene import DetailScene


class DetailGL(QOpenGLWidget):
    def __init__(self, scene: DetailScene, parent=None) -> None:
        super().__init__(parent)
        self.scene = scene
        self.ctx = None
        self.renderer = None
        self.camera = None
        self.error = ""
        self.last_stats: dict = {}
        self._drag = None
        self.setMinimumSize(320, 240)

    def initializeGL(self) -> None:  # noqa: N802 - Qt API
        try:
            import moderngl

            from .renderer import DetailRenderer

            self.ctx = moderngl.create_context(require=330)
            self.renderer = DetailRenderer(self.ctx, self.scene)
            if self.camera is None:
                self.camera = self.renderer.default_camera()
        except Exception as exc:  # no GL 3.3: say so, draw nothing
            self.error = f"{type(exc).__name__}: {exc}"
            self.renderer = None

    def paintGL(self) -> None:  # noqa: N802 - Qt API
        if self.renderer is None or self.camera is None:
            return
        dpr = self.devicePixelRatioF()
        w, h = max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr))
        fbo = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
        self.last_stats = self.renderer.render(fbo, w, h, self.camera)

    def release_gpu(self) -> None:
        if self.renderer is None:
            return
        self.makeCurrent()
        try:
            self.renderer.release()
        finally:
            self.doneCurrent()
        self.renderer = None

    # ------------------------------------------------------------------ input (detail camera only)
    def mousePressEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        self._drag = (ev.button(), ev.position().x(), ev.position().y())

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if self._drag is None or self.camera is None:
            return
        b, x0, y0 = self._drag
        x, y = ev.position().x(), ev.position().y()
        if b == Qt.MouseButton.LeftButton:
            self.camera.orbit(x - x0, y - y0)
        else:
            self.camera.pan(x - x0, y - y0, self.height(), self.scene.window_m, self.scene.height_at)
        self._drag = (b, x, y)
        self.update()

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        self._drag = None

    def wheelEvent(self, ev: QWheelEvent) -> None:  # noqa: N802
        if self.camera is not None:
            self.camera.zoom(ev.angleDelta().y() / 120.0)
            self.update()


class DetailMapView(QWidget):
    exit_requested = Signal()

    def __init__(self, scene: DetailScene | None, message: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("DetailMapView")
        self.scene = scene
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("DetailMapBar")
        bar.setStyleSheet("QWidget#DetailMapBar { background: rgba(16, 20, 28, 230); }"
                          " QLabel { color: #E8E2D0; padding: 4px 8px; }")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(6, 4, 6, 4)
        self.btn_back = QPushButton("지구본으로 돌아가기")
        self.btn_back.setObjectName("DetailMapBack")
        self.btn_back.clicked.connect(self.exit_requested.emit)
        bl.addWidget(self.btn_back)
        title = scene.name if scene is not None else "상세 지도"
        # elided: a long state name must not widen the map area (the globe keeps its size after a round trip)
        self.lbl_title = ElidedLabel(f"상세 지도(시험) · {title} — 표시 전용, 게임 데이터 변화 없음", min_width=60)
        bl.addWidget(self.lbl_title, 1)
        lay.addWidget(bar)
        self.gl: DetailGL | None = None
        self.lbl_message = QLabel(message)
        self.lbl_message.setObjectName("DetailMapMessage")
        self.lbl_message.setWordWrap(True)
        self.lbl_message.setMinimumWidth(1)
        self.lbl_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if scene is not None:
            self.gl = DetailGL(scene)
            lay.addWidget(self.gl, 1)
            self.lbl_message.setVisible(False)
        else:
            lay.addWidget(self.lbl_message, 1)

    def release(self) -> None:
        if self.gl is not None:
            self.gl.release_gpu()
