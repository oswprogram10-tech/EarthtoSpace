"""Observation page: one giant planet up close, then back to the solar view. Display only.

Left drag orbits the observation camera, the wheel moves it nearer or farther, Home resets it, Esc or the
"태양계로 돌아가기" button goes back. There is no picking on the body: no province, landing site, city,
building or orbital settlement. Two drawing paths with the same formulas: GPU (ModernGL, QOpenGLWidget) and
low-spec (NumPy on the CPU at a small size, scaled up). A GPU start or draw failure is reported once through
`failed`; the controller then returns to the solar view.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal
from PySide6.QtGui import (QImage, QKeySequence, QMouseEvent, QOffscreenSurface, QOpenGLContext, QPainter, QShortcut,
                           QWheelEvent)
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from game.ui.elided_label import ElidedLabel

from .shading import ALL_LAYERS, render_cpu, to_rgb8, uniforms
from .spec import Camera

CANDIDATE_NOTE = "자체 제작 후보(절차적 셰이더) · 원본 시안 텍스처 아님"
CPU_MAX_PX = 300  # low-spec render size (long side). TODO(balance): presentation only
QUALITY_ITEMS = (("보통", "normal"), ("높음", "high"), ("낮음 · CPU", "low"))


class _CameraInput:
    """Shared drag/wheel handling for both drawing paths (observation camera only)."""

    def _init_input(self, spec: dict) -> None:
        self.spec = spec
        self.camera = Camera.default(spec)
        self._drag = None

    def reset_camera(self) -> None:
        self.camera = Camera.default(self.spec)
        self.update()

    def orbit(self, dx: float, dy: float) -> None:
        c = self.camera
        self.camera = Camera(c.yaw_deg - dx * 0.4, c.elevation_deg + dy * 0.3, c.distance).clamped(self.spec)
        self.update()

    def zoom_steps(self, steps: float) -> None:
        c = self.camera
        self.camera = Camera(c.yaw_deg, c.elevation_deg, c.distance * (0.89 ** steps)).clamped(self.spec)
        self.update()

    def mousePressEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = (ev.position().x(), ev.position().y())

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if self._drag is None:
            return
        x, y = ev.position().x(), ev.position().y()
        self.orbit(x - self._drag[0], y - self._drag[1])
        self._drag = (x, y)

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        self._drag = None

    def wheelEvent(self, ev: QWheelEvent) -> None:  # noqa: N802
        steps = ev.angleDelta().y() / 120.0
        if steps:
            self.zoom_steps(steps)
        ev.accept()


class _GpuObjects:
    """The renderer's GL objects with the context that made them. A plain object, not the widget: Qt's
    "context about to be destroyed" signal reaches it even while the widget itself is being deleted (a slot on
    the half-destroyed widget is no longer called).

    WINDOWS-CLOSEOUT-R2: at the end of the program PySide deletes the Qt objects Python owns in no fixed order, so
    the surface is a child of its context (Qt deletes it with the context, never before) and the normal release at
    the end runs on QCoreApplication.aboutToQuit, while window, context and surface still exist."""

    def __init__(self) -> None:
        self.renderer = None
        self.context = None  # the QOpenGLContext the objects were made in
        self.surface = None  # a surface of that context's format, to make it current for the release (its child)
        self._context_ptr = self._surface_ptr = 0
        self._quit_connected = False
        self.releases = 0  # times the objects were released (0 or 1)
        self.note = ""  # why a release could not run GL calls ("" when it did or had nothing to do)

    def adopt(self, qctx) -> None:
        surf = QOffscreenSurface(None, qctx)
        surf.setFormat(qctx.format())
        surf.create()
        self.context, self.surface = qctx, surf
        self._context_ptr, self._surface_ptr = _cpp_pointer(qctx), _cpp_pointer(surf)
        qctx.aboutToBeDestroyed.connect(self._on_context_destroyed, Qt.ConnectionType.DirectConnection)
        app = QCoreApplication.instance()
        if app is not None and not self._quit_connected:
            app.aboutToQuit.connect(self.release, Qt.ConnectionType.DirectConnection)
            self._quit_connected = True

    def _on_context_destroyed(self) -> None:
        # Emitted by the context itself from its destroy(): the C++ object is alive, but when the widget is
        # being deleted shiboken has already invalidated our Python wrapper of it; wrap the same object again.
        # The same goes for the surface: it is the context's child, so its C++ object is alive here as well.
        import shiboken6

        if self.context is not None and not shiboken6.isValid(self.context) and self._context_ptr:
            self.context = shiboken6.wrapInstance(self._context_ptr, QOpenGLContext)  # not owned by Python
        if self.surface is not None and not shiboken6.isValid(self.surface) and self._surface_ptr:
            self.surface = shiboken6.wrapInstance(self._surface_ptr, QOffscreenSurface)  # owned by the context
        self.release()
        self.context, self._context_ptr = None, 0  # the context is going away: keep nothing of it
        self._surface_ptr = 0

    def release(self) -> None:
        """Release the GL objects once, in the context that made them. Safe to call again.

        The owning context is made current on its own offscreen surface (never through the widget, which may
        be half destroyed); inside initializeGL/paintGL it is already current. The context that was current
        before is made current again. Nothing is released with another context current."""
        renderer, qctx, surf = self.renderer, self.context, self.surface
        self.renderer = self.surface = None
        self._forget_quit()
        if renderer is None:  # nothing made (start failed: GiantRenderer cleans up after itself) or released
            if surf is not None:
                surf.destroy()
            return
        try:
            if qctx is None or not qctx.isValid():
                self.note = "컨텍스트 없음: GL 호출 생략"
                return
            prev = QOpenGLContext.currentContext()
            switch = not _same_qobject(prev, qctx)
            prev_surface = prev.surface() if (switch and prev is not None) else None
            if switch and (surf is None or not qctx.makeCurrent(surf)):
                self.note = "소유 컨텍스트를 현재로 만들 수 없음: GL 호출 생략"
                return
            try:
                # unbind first: a program still current in its context is only flagged by glDeleteProgram and
                # lives on until the context dies; unbound, it goes at once
                f = qctx.extraFunctions()
                f.glUseProgram(0)
                f.glBindVertexArray(0)
                renderer.release()
                self.releases += 1
            finally:
                if switch:
                    qctx.doneCurrent()
                    if prev is not None and prev_surface is not None:
                        prev.makeCurrent(prev_surface)
        finally:
            if surf is not None:
                surf.destroy()

    def _forget_quit(self) -> None:
        """Released: the application need not call (and keep) this object any more."""
        if not self._quit_connected:
            return
        self._quit_connected = False
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.disconnect(self.release)


def _cpp_pointer(obj) -> int:
    import shiboken6

    return int(shiboken6.getCppPointer(obj)[0])


def _same_qobject(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return a is b or _cpp_pointer(a) == _cpp_pointer(b)


class GiantGL(_CameraInput, QOpenGLWidget):
    """GPU path. The renderer's GL program, buffer and vertex array live in this widget's context, whose share
    group outlives the widget (it is the main window's), so they are released explicitly, exactly once, with
    that context current: on page release, on a start/draw failure, and, as a last resort, when Qt destroys
    the context (widget deleted without a release)."""

    gl_failed = Signal(str)

    def __init__(self, spec: dict, key: str, quality: str = "normal", parent=None) -> None:
        QOpenGLWidget.__init__(self, parent)
        self._init_input(spec)
        self.key, self.quality = key, quality
        self.ctx = None
        self._gpu = _GpuObjects()
        self.error = ""
        self.setMinimumSize(320, 240)

    @property
    def renderer(self):
        return self._gpu.renderer

    @property
    def gpu_releases(self) -> int:
        return self._gpu.releases

    @property
    def release_note(self) -> str:
        return self._gpu.note

    def initializeGL(self) -> None:  # noqa: N802 - Qt API
        if self.error or self._gpu.renderer is not None:
            return  # failed once: stay failed (no second start on a context re-creation)
        try:
            import moderngl

            from .shading import GiantRenderer

            self._gpu.adopt(self.context())
            self.ctx = moderngl.create_context(require=330)
            self._gpu.renderer = GiantRenderer(self.ctx)
        except Exception as exc:  # noqa: BLE001 - no GL 3.3 here: report, draw nothing
            self._fail("초기화", exc)

    def _fail(self, stage: str, exc: Exception) -> None:
        # R3: release while the renderer is still known (dropping it first made release_gpu() a no-op and
        # left the program and buffers in the shared context)
        self.error = f"{stage} 실패 — {type(exc).__name__}: {exc}"
        self.release_gpu()
        self.gl_failed.emit(self.error)

    def paintGL(self) -> None:  # noqa: N802 - Qt API
        if self.renderer is None:
            return
        try:
            fbo = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
            w, h = fbo.size  # Qt's own size: it rounds width x scaling, int() lost a pixel at 125%
            self.renderer.draw(fbo, (0, 0, w, h), uniforms(self.spec, self.key, self.camera, w, h, ALL_LAYERS, self.quality))
        except Exception as exc:  # noqa: BLE001
            self._fail("그리기", exc)

    @property
    def frames_drawn(self) -> int:
        return self.renderer.frames_drawn if self.renderer is not None else 0

    def gl_object_ids(self) -> dict:
        """GL names of the renderer's objects (for checks and captures; empty once released)."""
        r = self.renderer
        return {} if r is None else {"program": r.prog.glo, "buffer": r.vbo.glo, "vertex_array": r.vao.glo}

    def release_gpu(self) -> None:
        """Release the renderer's GL objects once, in the context that made them. Safe to call again."""
        self.ctx = None
        self._gpu.release()


class GiantCPU(_CameraInput, QWidget):
    """Low-spec path: NumPy ray cast at <= CPU_MAX_PX, drawn scaled. Recomputed only when something changed."""

    gl_failed = Signal(str)  # never emitted; same interface as GiantGL

    def __init__(self, spec: dict, key: str, quality: str = "low", parent=None) -> None:
        QWidget.__init__(self, parent)
        self._init_input(spec)
        self.key, self.quality = key, "low"
        self._cache = None
        self.frames_drawn = 0
        self.error = ""
        self.setMinimumSize(320, 240)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    def render_size(self) -> QSize:
        w, h = max(1, self.width()), max(1, self.height())
        k = min(1.0, CPU_MAX_PX / max(w, h))
        return QSize(max(16, int(w * k)), max(16, int(h * k)))

    def image(self) -> QImage:
        size = self.render_size()
        tag = (self.key, self.camera, size.width(), size.height())
        if self._cache is None or self._cache[0] != tag:
            rgb = np.ascontiguousarray(to_rgb8(render_cpu(self.spec, self.key, self.camera, size.width(), size.height())))
            img = QImage(rgb.data, size.width(), size.height(), 3 * size.width(), QImage.Format.Format_RGB888).copy()
            self._cache = (tag, img)
            self.frames_drawn += 1
        return self._cache[1]

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self.rect(), self.image())
        p.end()

    def release_gpu(self) -> None:
        self._cache = None


class GiantObservePage(QWidget):
    exit_requested = Signal()
    failed = Signal(str)
    body_changed = Signal(str)  # the body now shown (after the body box changed it)

    def __init__(self, spec: dict, key: str, mode: str, info="", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("GiantObservePage")
        self.spec, self.key, self.mode = spec, key, mode
        self._released = False
        self.failure = ""
        # info: a function body key -> text (read again for every body shown) or a fixed text
        self.info_for = info if callable(info) else (lambda _key, _t=str(info): _t)
        self.info_extra = self.info_for(key)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("GiantObserveBar")
        bar.setStyleSheet("QWidget#GiantObserveBar { background: rgba(12, 16, 26, 235); }"
                          " QLabel { color: #E2E8F0; padding: 4px 8px; }")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(6, 4, 6, 4)
        self.btn_back = QPushButton("태양계로 돌아가기  Esc")
        self.btn_back.setObjectName("GiantObserveBack")
        self.btn_back.clicked.connect(self.exit_requested.emit)
        bl.addWidget(self.btn_back)
        self.lbl_title = ElidedLabel("", min_width=60)
        bl.addWidget(self.lbl_title, 1)
        self.combo_body = QComboBox()
        self.combo_body.setObjectName("GiantObserveBody")
        for k, b in spec["bodies"].items():
            self.combo_body.addItem(b["name_ko"], k)
        self.combo_body.setCurrentIndex(self.combo_body.findData(key))
        self.combo_body.currentIndexChanged.connect(lambda i: self.show_body(self.combo_body.itemData(i)))
        bl.addWidget(self.combo_body)
        self.combo_quality = QComboBox()
        self.combo_quality.setObjectName("GiantObserveQuality")
        for label, q in QUALITY_ITEMS:
            self.combo_quality.addItem(label, q)
        self.combo_quality.setCurrentIndex(2 if mode == "low" else 0)
        self.combo_quality.currentIndexChanged.connect(lambda i: self.set_quality(self.combo_quality.itemData(i)))
        bl.addWidget(self.combo_quality)
        self.btn_credits = QPushButton("출처")
        self.btn_credits.setObjectName("GiantObserveCredits")
        self.btn_credits.clicked.connect(self.credits)
        bl.addWidget(self.btn_credits)
        lay.addWidget(bar)
        self.stage = QVBoxLayout()
        self.stage.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.stage, 1)
        self.lbl_info = QLabel()
        self.lbl_info.setObjectName("GiantObserveInfo")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setMinimumWidth(1)
        self.lbl_info.setStyleSheet("QLabel { background: rgba(12, 16, 26, 235); color: #B6C9DF; padding: 6px 10px; }")
        lay.addWidget(self.lbl_info)
        self.surface = None
        self._mount("low" if mode == "low" else "normal")
        self._describe()
        for seq, fn in (("Esc", self.exit_requested.emit), ("Home", lambda: self.surface and self.surface.reset_camera())):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    # ------------------------------------------------------------------ drawing surface
    def _mount(self, quality: str) -> None:
        cam = self.surface.camera if self.surface is not None else None
        if self.surface is not None:
            self.surface.release_gpu()
            self.stage.removeWidget(self.surface)
            self.surface.deleteLater()
        cls = GiantCPU if quality == "low" else GiantGL
        self.surface = cls(self.spec, self.key, quality)
        self.surface.setObjectName("GiantObserveSurface")
        if cam is not None:
            self.surface.camera = cam
        # queued: the page reacts after Qt's initializeGL/paintGL call has returned, not inside it
        self.surface.gl_failed.connect(self._on_gl_failed, Qt.ConnectionType.QueuedConnection)
        self.stage.addWidget(self.surface, 1)

    def set_quality(self, quality: str) -> None:
        if self._released:
            return
        if (quality == "low") != isinstance(self.surface, GiantCPU):
            self._mount(quality)
        else:
            self.surface.quality = quality if quality != "low" else "low"
            self.surface.update()
        self._describe()

    def show_body(self, key: str) -> None:
        if self._released or key not in self.spec["bodies"]:
            return
        self.key = key
        self.surface.key = key
        self.surface.reset_camera()
        if self.combo_body.currentData() != key:
            self.combo_body.setCurrentIndex(self.combo_body.findData(key))
        # R2: the previous body's moons/notes never stay: read this body's info now ("" clears the line)
        self.info_extra = self.info_for(key) or ""
        self._describe()
        self.body_changed.emit(key)

    def _on_gl_failed(self, message: str) -> None:
        if self._released or self.failure:
            return
        self.failure = message
        self.failed.emit(message)

    # ------------------------------------------------------------------ words
    def _describe(self) -> None:
        b = self.spec["bodies"][self.key]
        path = "저사양(CPU)" if isinstance(self.surface, GiantCPU) else "GPU"
        self.lbl_title.setText(f"{b['name_ko']} · 확대 관측(시험) — 표시 전용, 게임 데이터 변화 없음 · {path}")
        r = b.get("rings")
        prior = b["rings_in_prior_concept"]
        if r and r["kind"] == "saturn_concept":
            ring = f"고리 {r['inner_eq_radii']}~{r['outer_eq_radii']} 적도반지름(시안 식)"
        elif r:
            ring = f"가는 고리 {len(r['bands'])}개(적도면, 화면용 최소 1 px)"
        else:
            ring = "아주 희미한 고리가 있으나 시안 값이 없어 그리지 않음" if prior.get("present") else "고리 없음"
        lines = [
            f"적도 반지름 {b['radius_km_equatorial']:,} km  ·  편평도 {b['flattening']}  ·  자전축 기울기 {b['obliquity_deg']}°"
            f"  ·  {ring}   (참고값 · 출시 전 재확인)",
        ]
        if self.info_extra:
            lines.append(self.info_extra)
        lines.append(f"{CANDIDATE_NOTE}  ·  드래그 회전 · 휠 확대 · Home 초기화 · Esc 돌아가기")
        self.lbl_info.setText("\n".join(lines))

    def credits(self) -> None:
        pv = self.spec["provenance"]
        QMessageBox.information(
            self, "거대행성 관측 · 자료와 출처",
            "자체 제작 후보입니다. 행성 표면 무늬(줄무늬·반점·구름)는 이 게임의 절차적 셰이더가 그린 것이며 "
            "이미지·텍스처·모델 파일을 쓰지 않습니다. 원본 네 행성 시안과 그 텍스처를 대체하지 않습니다.\n\n"
            f"물리값·고리 값·조명식: {pv['contract_file']} (커밋 {pv['contract_commit'][:10]}, SHA-256 {pv['contract_sha256'][:12]}…)\n"
            "물리값 출처(계약 기록): NASA NSSDCA 행성 자료표, 출시 전 재확인 필요\n"
            "원본 시안(M5D-Giants-Source.zip)과 Solar System Scope 텍스처(CC BY 4.0)는 저장소에 없으며 이 작업에서 열거나 "
            "복사하지 않았습니다.",
        )

    def release(self) -> None:
        self._released = True
        if self.surface is not None:
            self.surface.release_gpu()
