"""Engine 1.0 explore page (Qt). Display only: reads the session, never the simulation.

Click a ring (or a button) to fly there; drag orbits the camera, the wheel moves it, Esc or "뒤로" goes one
level back, the breadcrumb jumps back several levels, the time slider moves the sun (hours from the game's
current week; the game clock is untouched). GL objects follow the M5-D R3 lifecycle (glcontext.GpuObjects): made in
initializeGL, released exactly once in the context that made them.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QMouseEvent, QPainter, QPen, QShortcut, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from game.ui.elided_label import ElidedLabel

from .camera import OrbitState
from .glcontext import GpuObjects
from .nav import SITE, SYSTEM

HOUR_RANGE = 183 * 24  # time slider: +-183 days around the game's week (a lunar pole season). TODO(balance)
DRAG_PX = 4.0


class _Labels(QWidget):
    """Marker names over the GL surface (transparent for the mouse)."""

    def __init__(self, gl: "Engine1GL") -> None:
        super().__init__(gl)
        self.gl = gl
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        fr = self.gl.last_frame
        if fr is None:
            return
        dpr = self.gl.devicePixelRatioF()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = QFont(self.font())
        f.setPointSizeF(max(8.0, f.pointSizeF()))
        p.setFont(f)
        for m in fr.markers:
            x, y = m.x / dpr, m.y / dpr
            p.setPen(QPen(QColor(0, 0, 0, 200), 3))
            p.drawText(QPointF(x + 11, y + 5), m.label)
            p.setPen(QColor(226, 236, 248))
            p.drawText(QPointF(x + 11, y + 5), m.label)
        p.end()


class Engine1GL(QOpenGLWidget):
    gl_failed = Signal(str)
    picked = Signal(object)  # nav.View
    frame_drawn = Signal()

    def __init__(self, session, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.ctx = None
        self._gpu = GpuObjects()
        self.error = ""
        self.last_frame = None
        self.cpu_ms: list[float] = []
        self.gpu_ms: list[float] = []
        self._t0 = time.monotonic()
        self.clock = lambda: time.monotonic() - self._t0  # wall seconds (hops, sea animation)
        self._press = None
        self._drag = False
        self.labels = _Labels(self)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(False)

    @property
    def renderer(self):
        return self._gpu.renderer

    @property
    def gpu_releases(self) -> int:
        return self._gpu.releases

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self.labels.setGeometry(self.rect())

    def initializeGL(self) -> None:  # noqa: N802 - Qt API
        if self.error or self._gpu.renderer is not None:
            return
        try:
            import moderngl

            from .render import EngineRenderer

            self._gpu.adopt(self.context())
            self.ctx = moderngl.create_context(require=330)
            ses = self.session
            r = EngineRenderer(self.ctx, ses.assets, site_radius_m=lambda sid: ses.radii[sid])
            r.set_site_sizes(ses.halfs)
            self._gpu.renderer = r
        except Exception as exc:  # noqa: BLE001 - no GL 3.3: report once, draw nothing
            self._fail("초기화", exc)

    def _fail(self, stage: str, exc: Exception) -> None:
        self.error = f"{stage} 실패 — {type(exc).__name__}: {exc}"
        self.release_gpu()
        self.gl_failed.emit(self.error)

    def paintGL(self) -> None:  # noqa: N802 - Qt API
        r = self.renderer
        if r is None:
            return
        try:
            dpr = self.devicePixelRatioF()
            w, h = max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr))
            now = self.clock()
            t0 = time.perf_counter()
            fr = self.session.frame(now, w, h, anim_s=now)
            fbo = self.ctx.detect_framebuffer(self.defaultFramebufferObject())
            r.render(fbo, (0, 0, w, h), fr)
            self.cpu_ms.append((time.perf_counter() - t0) * 1000.0)
            g = r.gpu_ms()
            if g is not None:
                self.gpu_ms.append(g)
            del self.cpu_ms[:-240], self.gpu_ms[:-240]
            self.last_frame = fr
        except Exception as exc:  # noqa: BLE001
            self._fail("그리기", exc)
            return
        self.labels.update()
        self.frame_drawn.emit()

    def release_gpu(self) -> None:
        self.ctx = None
        self._gpu.release()

    # ------------------------------------------------------------------ input (camera of the current view only)
    def orbit_by(self, dx: float, dy: float) -> None:
        nav, t = self.session.nav, self.session.t_s
        if nav.busy():
            return
        st = nav.orbit(nav.current, t)
        nav.set_orbit(OrbitState(st.yaw_deg - dx * 0.3, max(-85.0, min(85.0, st.pitch_deg + dy * 0.25)),
                                 st.distance, st.fov_deg), t)
        self.update()

    def zoom_steps(self, steps: float) -> None:
        nav, t = self.session.nav, self.session.t_s
        if nav.busy():
            return
        st = nav.orbit(nav.current, t)
        nav.set_orbit(OrbitState(st.yaw_deg, st.pitch_deg, st.distance * (0.87 ** steps), st.fov_deg), t)
        self.update()

    def pick_at(self, x: float, y: float):
        fr = self.last_frame
        if fr is None:
            return None
        dpr = self.devicePixelRatioF()
        return fr.pick(x * dpr, y * dpr)

    def mousePressEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton:
            self._press = (ev.position().x(), ev.position().y())
            self._drag = False

    def mouseMoveEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if self._press is None:
            return
        x, y = ev.position().x(), ev.position().y()
        if not self._drag and math.hypot(x - self._press[0], y - self._press[1]) < DRAG_PX:
            return
        self._drag = True
        self.orbit_by(x - self._press[0], y - self._press[1])
        self._press = (x, y)

    def mouseReleaseEvent(self, ev: QMouseEvent) -> None:  # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton and self._press is not None and not self._drag:
            v = self.pick_at(ev.position().x(), ev.position().y())
            if v is not None:
                self.picked.emit(v)
        self._press = None
        self._drag = False

    def wheelEvent(self, ev: QWheelEvent) -> None:  # noqa: N802
        steps = ev.angleDelta().y() / 120.0
        if steps:
            self.zoom_steps(steps)
        ev.accept()


class Engine1Page(QWidget):
    exit_requested = Signal()
    failed = Signal(str)
    legacy_requested = Signal(str)  # body or site id whose asset is missing: show the existing view instead
    view_changed = Signal(str)  # breadcrumb text once a hop has landed

    def __init__(self, session, min_depth: int = 0, week_fn=None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Engine1Page")
        self.session = session
        self.min_depth = int(min_depth)
        self.week_fn = week_fn
        self._released = False
        self.failure = ""
        self._settled = None
        self._legacy_sent = set()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("Engine1Bar")
        bar.setStyleSheet("QWidget#Engine1Bar { background: rgba(12, 16, 26, 235); } QLabel { color: #E2E8F0; }")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(6, 4, 6, 4)
        self.btn_back = QPushButton("◀ 뒤로  Esc")
        self.btn_back.setObjectName("Engine1Back")
        self.btn_back.clicked.connect(self.go_back)
        bl.addWidget(self.btn_back)
        self.crumbs = QHBoxLayout()
        self.crumbs.setSpacing(2)
        bl.addLayout(self.crumbs)
        self.targets = QHBoxLayout()
        self.targets.setSpacing(4)
        bl.addSpacing(10)
        bl.addLayout(self.targets)
        bl.addStretch(1)
        bl.addWidget(QLabel("태양 시각"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName("Engine1Time")
        self.slider.setRange(-HOUR_RANGE, HOUR_RANGE)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(24)
        self.slider.setFixedWidth(180)
        self.slider.setValue(int(round(session.hour)))
        self.slider.valueChanged.connect(self.set_hour)
        bl.addWidget(self.slider)
        self.lbl_time = QLabel()
        self.lbl_time.setMinimumWidth(92)
        bl.addWidget(self.lbl_time)
        self.btn_exit = QPushButton("끝내기")
        self.btn_exit.setObjectName("Engine1Exit")
        self.btn_exit.clicked.connect(self.exit_requested.emit)
        bl.addWidget(self.btn_exit)
        lay.addWidget(bar)
        self.gl = Engine1GL(session)
        self.gl.setObjectName("Engine1Surface")
        self.gl.picked.connect(self.open_view)
        self.gl.frame_drawn.connect(self._after_frame)
        self.gl.gl_failed.connect(self._on_gl_failed, Qt.ConnectionType.QueuedConnection)
        lay.addWidget(self.gl, 1)
        self.lbl_info = ElidedLabel("", min_width=60)
        self.lbl_info.setObjectName("Engine1Info")
        self.lbl_info.setStyleSheet("QLabel { background: rgba(12, 16, 26, 235); color: #B6C9DF; padding: 5px 10px; }")
        lay.addWidget(self.lbl_info)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        sc = QShortcut(QKeySequence("Esc"), self)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(self.go_back)
        self._show_time()
        self._rebuild_bar()

    # ------------------------------------------------------------------ navigation
    def open_view(self, view) -> bool:
        if self._released:
            return False
        ok = self.session.nav.open(view, self.gl.clock(), self.session.t_s)
        if ok:
            self._rebuild_bar(busy=True)
            self.gl.update()
        return ok

    def open_key(self, level: str, focus: str) -> bool:
        from .nav import View

        return self.open_view(View(level, focus))

    def go_back(self) -> bool:
        nav = self.session.nav
        if self._released or nav.busy():
            return False
        if len(nav.stack) - 1 <= self.min_depth:
            self.exit_requested.emit()
            return False
        ok = nav.back(self.gl.clock(), self.session.t_s)
        if ok:
            self._rebuild_bar(busy=True)
            self.gl.update()
        return ok

    def go_to(self, depth: int) -> bool:
        ok = self.session.nav.go_to(max(depth, self.min_depth), self.gl.clock(), self.session.t_s)
        if ok:
            self._rebuild_bar(busy=True)
            self.gl.update()
        return ok

    def set_hour(self, hours: int) -> None:
        self.session.hour = float(hours)
        self._show_time()
        self.gl.update()

    def _show_time(self) -> None:
        h = int(self.session.hour)
        d, r = divmod(abs(h), 24)
        sign = "+" if h >= 0 else "−"
        self.lbl_time.setText(f"{sign}{d}일 {r}시간")

    # ------------------------------------------------------------------ bar
    @staticmethod
    def _clear(layout) -> None:
        while layout.count():
            w = layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()

    def _rebuild_bar(self, busy: bool = False) -> None:
        ses, nav = self.session, self.session.nav
        self._clear(self.crumbs)
        self._clear(self.targets)
        for i, v in enumerate(nav.stack):
            if i < self.min_depth:
                continue
            if i > self.min_depth:
                sep = QLabel("›")
                self.crumbs.addWidget(sep)
            b = QPushButton(ses.label(v))
            b.setObjectName(f"Engine1Crumb_{i}")
            b.setFlat(True)
            b.setEnabled(i < len(nav.stack) - 1 and not busy)
            b.clicked.connect(lambda _=False, d=i: self.go_to(d))
            self.crumbs.addWidget(b)
        if not busy:
            for v in nav.targets():
                b = QPushButton(ses.label(v) + (" 상세" if v.level == SITE else ""))
                b.setObjectName(f"Engine1Target_{v.focus}")
                b.clicked.connect(lambda _=False, vv=v: self.open_view(vv))
                self.targets.addWidget(b)

    # ------------------------------------------------------------------ per frame
    def _tick(self) -> None:
        if self._released:
            return
        if self.week_fn is not None:
            try:
                w = int(self.week_fn())
            except Exception:  # noqa: BLE001 - no diff yet: keep the last week
                w = self.session.week
            if w != self.session.week:
                self.session.week = w
                self.gl.update()
        fr = self.gl.last_frame
        moving = self.session.nav.busy() or (fr is not None and fr.site is not None and fr.site.style == "coast")
        if moving:
            self.gl.update()

    def _after_frame(self) -> None:
        ses, nav, fr = self.session, self.session.nav, self.gl.last_frame
        busy = nav.busy()
        key = (tuple(nav.stack), busy)
        if key != self._settled:
            self._settled = key
            if not busy:
                self._rebuild_bar()
                self.view_changed.emit(" › ".join(ses.breadcrumb()))
        if not busy and fr.legacy and fr.legacy not in self._legacy_sent:
            self._legacy_sent.add(fr.legacy)
            self.legacy_requested.emit(fr.legacy)
        self._describe(fr, busy)

    def _describe(self, fr, busy: bool) -> None:
        ses, view = self.session, self.session.nav.current
        parts = [ses.label(view) + (" (이동 중)" if busy else "")]
        if view.level == SYSTEM:
            parts.append("궤도는 화면용 로그 축척 · 행성을 눌러 들어가기")
        elif fr.site is not None and view.level == SITE:
            el = ses.sun_elevation_deg(view.focus)
            parts.append(f"지형 단계 {fr.site.lod}")
            parts.append(f"태양 고도 {el:+.2f}°" + (" · 지평선 아래(시간 슬라이더로 낮)" if el < 0 else ""))
        else:
            b = next((b for b in fr.bodies if b.id == view.focus), None)
            if b is not None:
                parts.append(f"표면 단계 {b.lod} · {b.radius_px:.0f}px")
                parts.append(f"햇빛 {b.sun_intensity * 1361.0:,.0f} W/m²")
        if self.gl.cpu_ms:
            c = sorted(self.gl.cpu_ms[-60:])[len(self.gl.cpu_ms[-60:]) // 2]
            g = self.gl.gpu_ms[-1] if self.gl.gpu_ms else None
            parts.append(f"CPU {c:.1f} ms" + (f" · GPU {g:.1f} ms" if g is not None else ""))
        parts.append("표시 전용 · 게임 데이터 변화 없음")
        self.lbl_info.setText("  ·  ".join(parts))

    def keyPressEvent(self, ev) -> None:  # noqa: N802 - Esc also when the window-level shortcut is not active
        if ev.key() == Qt.Key.Key_Escape:
            self.go_back()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def _on_gl_failed(self, message: str) -> None:
        if self._released or self.failure:
            return
        self.failure = message
        self.failed.emit(message)

    def release(self) -> None:
        self._released = True
        self.timer.stop()
        self.gl.release_gpu()
