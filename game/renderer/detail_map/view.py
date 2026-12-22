"""M5-D detail map view: its own page in the main window's map stack, entered and left only by buttons.

Left drag orbits, right/middle drag pans, the wheel moves the detail camera (never the globe's). The top bar
holds the "지구본으로 돌아가기" button. When the scene or a model is missing the page says so in words and
draws nothing (no stand-in shapes, no success message). R4: when the GL context or renderer cannot start
(initializeGL), the page also says so in Korean in place of its normal title, instead of an empty single-colour
area; the raw exception stays in DetailGL.error (never shown, it can hold local paths). A failure while drawing (the
first frame, any later one, after a resize) is handled the same way: the GPU objects are released once, the page says
that drawing stopped, and going back and opening the map again work as usual.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from game.ui.elided_label import ElidedLabel

from .glcontext import GpuObjects
from .scene import DetailScene


GL_FAILED_MESSAGE = ("이 화면에서 상세 지도 그래픽(OpenGL 3.3)을 시작하지 못해 상세 지도를 표시할 수 없습니다. "
                     "위의 '지구본으로 돌아가기'로 돌아갈 수 있습니다. 게임 데이터는 바뀌지 않았습니다.")
DRAW_FAILED_MESSAGE = ("상세 지도를 그리는 도중 그래픽 오류가 나서 표시를 멈췄습니다. 위의 '지구본으로 돌아가기'로 돌아간 뒤 "
                       "다시 열 수 있습니다. 게임 데이터는 바뀌지 않았습니다.")


def asset_note(scene: DetailScene | None) -> str:
    """One line from the scene's regional_assets record ("" for a scene built before P1)."""
    ra = (scene.raw.get("regional_assets") if scene is not None else None) or {}
    if not ra:
        return ""
    short = [x.split(" (")[0].split(" —")[0] for x in ra.get("not_placed", [])]
    return f"모델: {ra.get('houses', '')} · 미배치(모델 없음): {', '.join(short)}"


class DetailGL(QOpenGLWidget):
    gl_failed = Signal()  # starting or drawing failed; sent once (which: self.draw_failed, details: self.error)

    def __init__(self, scene: DetailScene, parent=None) -> None:
        super().__init__(parent)
        self.scene = scene
        self.ctx = None
        self._gpu = GpuObjects()
        self._closed = False  # the page was left: nothing is started or drawn any more
        self.camera = None
        self.error = ""
        self.draw_failed = False  # the failure in self.error came from drawing, not from starting
        self.last_stats: dict = {}
        self._drag = None
        self.setMinimumSize(320, 240)

    @property
    def renderer(self):
        return self._gpu.renderer

    @property
    def gpu_releases(self) -> int:
        return self._gpu.releases

    @property
    def release_note(self) -> str:
        """Why GPU objects could not be released with GL calls ("" when they were, or there were none)."""
        return self._gpu.note

    def initializeGL(self) -> None:  # noqa: N802 - Qt API
        if self._closed or self.error or self.renderer is not None:
            return  # failed once: stay failed (Qt may call again for a new context); the next entry is a new widget
        try:
            import moderngl

            from .renderer import DetailRenderer

            self.ctx = moderngl.create_context(require=330)
            self._gpu.adopt(self.context())
            self._gpu.renderer = DetailRenderer(self.ctx, self.scene)
            if self.camera is None:
                self.camera = self.renderer.default_camera()
        except Exception as exc:  # no GL 3.3: say so, draw nothing
            self._fail(exc, drawing=False)

    def _fail(self, exc: Exception, drawing: bool) -> None:
        """Stop for good: free the GPU objects now (Qt's call left this widget's context current), then tell the page
        (R4: it replaces its normal title). The raw text is kept for diagnosis only."""
        self.error, self.draw_failed = f"{type(exc).__name__}: {exc}", drawing
        self._release()
        self.gl_failed.emit()

    def paintGL(self) -> None:  # noqa: N802 - Qt API
        if self.renderer is None or self.camera is None:
            return
        try:
            fbo = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
            w, h = fbo.size  # Qt's own size: it rounds width x scaling, int() lost a pixel at 125%
            self.last_stats = self.renderer.render(fbo, w, h, self.camera)
        except Exception as exc:  # noqa: BLE001 - never out of Qt's paint call
            self._fail(exc, drawing=True)

    def _release(self) -> None:
        self.ctx = None
        try:
            self._gpu.release()
        except Exception as exc:  # noqa: BLE001 - noted: it must stop neither the failure message nor closing the window
            self._gpu.note = f"해제 실패 — {type(exc).__name__}: {exc}"

    def release_gpu(self) -> None:
        """The page is being left. Releases once, in the context that made the objects; safe to call again."""
        self._closed = True
        self._release()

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

    failed = Signal(str)  # R4: the Korean message shown on this page when its GL could not start or stopped drawing

    def __init__(self, scene: DetailScene | None, message: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("DetailMapView")
        self.scene = scene
        self.failure = ""  # the message this page shows after a GL start/draw failure ("" while it works)
        self._released = False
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
        # P1: what the scene really shows (reused approved models, ground-only features, unplaced regional assets),
        # one elided line with the full list in its tooltip, so nothing is passed off as a regional model
        self.lbl_assets = ElidedLabel(asset_note(scene), min_width=60)
        self.lbl_assets.setObjectName("DetailMapAssets")
        self.lbl_assets.setStyleSheet("QLabel#DetailMapAssets { background: rgba(16, 20, 28, 200); color: #C9C2AE;"
                                      " padding: 2px 10px; font-size: 11px; }")
        if self.lbl_assets.full_text():
            ra = scene.raw["regional_assets"]
            self.lbl_assets.setToolTip("\n".join([f"모델: {ra.get('houses', '')}", f"자연물: {ra.get('nature', '')}",
                                                   "지면 표현만: " + ", ".join(ra.get("ground_only", [])),
                                                   "미배치(승인 모델 없음):"] + [f" · {x}" for x in ra.get("not_placed", [])]))
        self.lbl_assets.setVisible(bool(self.lbl_assets.full_text()))
        lay.addWidget(self.lbl_assets)
        self.gl: DetailGL | None = None
        self.lbl_message = QLabel(message)
        self.lbl_message.setObjectName("DetailMapMessage")
        self.lbl_message.setWordWrap(True)
        self.lbl_message.setMinimumWidth(1)
        self.lbl_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if scene is not None:
            self.gl = DetailGL(scene)
            # queued: the page changes after Qt's initializeGL/paintGL call has returned, not inside it
            self.gl.gl_failed.connect(self._on_gl_failed, Qt.ConnectionType.QueuedConnection)
            lay.addWidget(self.gl, 1)
            self.lbl_message.setVisible(False)
        lay.addWidget(self.lbl_message, 1)

    def _on_gl_failed(self) -> None:
        """The GL area could not start or draw: show it in words instead of an empty area and the normal title.
        A page already left (released) ignores a late report, so it can never reach a newer page."""
        if self._released or self.failure:
            return
        drawing = self.gl is not None and self.gl.draw_failed
        self.failure = DRAW_FAILED_MESSAGE if drawing else GL_FAILED_MESSAGE
        name = self.scene.name if self.scene is not None else "상세 지도"
        self.lbl_title.setText(f"상세 지도(시험) · {name} — "
                               + ("그리는 도중 멈췄습니다" if drawing else "그래픽을 시작하지 못했습니다"))
        self.lbl_message.setText(self.failure)
        self.lbl_message.setVisible(True)
        if self.gl is not None:
            self.gl.setVisible(False)
        self.failed.emit(self.failure)

    def release(self) -> None:
        self._released = True
        if self.gl is not None:
            self.gl.release_gpu()
