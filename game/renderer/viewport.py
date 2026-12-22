"""ModernGL OpenGL 3.3 Core QOpenGLWidget viewport with 3-layer views & click picking."""

from __future__ import annotations

import logging
import math

import moderngl
import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QSurfaceFormat, QWheelEvent
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from game.core.state_diff import RendererFrameData
from game.renderer.picking import (
    VIEW_LAYER_EARTH,
    VIEW_LAYER_ORBIT,
    VIEW_LAYER_SOLAR,
    ScreenNode,
    compute_node_screen_positions,
    pick_node,
)
from game.renderer.gpu import GpuNodeRenderer

log = logging.getLogger(__name__)


LENS_POLITICAL = 0
LENS_LAUNCH_EFFICIENCY = 1
LENS_LIFE_SUPPORT = 2
LENS_RESOURCES = 3


class SpaceViewportWidget(QOpenGLWidget):
    """OpenGL 3.3 Core (ModernGL) 3-layer strategic viewport + QPainter label overlay."""

    region_selected = Signal(int)
    unexplored_node_clicked = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.setMinimumSize(460, 340)

        self._frame: RendererFrameData | None = None
        self._view_layer: int = VIEW_LAYER_ORBIT
        self._lens_mode: int = LENS_POLITICAL
        self._selected_region_id: int = -1
        self._screen_nodes: list[ScreenNode] = []
        # Map zoom/pan (wheel zooms around the cursor, right/middle drag pans, double-click resets).
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._drag_last: tuple[float, float] | None = None

        self.using_moderngl: bool = False
        self._ctx: moderngl.Context | None = None
        self._gpu: GpuNodeRenderer | None = None
        # Why the GPU path is off ("" while it works); shown in the viewport and logged (D04).
        self.gpu_error: str = ""
        self.gl_renderer_name: str = ""
        # I03: what the last paint drew with — serial, logical size and node positions of that very paint.
        self.paint_serial: int = 0
        self.last_paint: tuple[int, tuple[int, int], tuple[ScreenNode, ...]] | None = None

    def set_frame_data(self, frame: RendererFrameData) -> None:
        self._frame = frame
        self.update()

    def set_layer(self, layer: int) -> None:
        self._view_layer = int(layer)
        self.update()

    def set_lens(self, lens_mode: int) -> None:
        self._lens_mode = int(lens_mode)
        self.update()

    ZOOM_MIN = 0.5
    ZOOM_MAX = 6.0

    def view_transform(self) -> tuple[float, float, float]:
        """(zoom, pan_x, pan_y) currently applied to the map."""
        return self._zoom, self._pan_x, self._pan_y

    def zoom_at(self, factor: float, x: float, y: float) -> None:
        """Zoom by factor keeping the map point under (x, y) fixed on screen."""
        new_zoom = min(self.ZOOM_MAX, max(self.ZOOM_MIN, self._zoom * float(factor)))
        applied = new_zoom / self._zoom
        cx = self.width() * 0.5 + self._pan_x
        cy = self.height() * 0.5 + self._pan_y
        # Keep (x, y) fixed: new_centre = p - (p - centre) * applied
        new_cx = x - (x - cx) * applied
        new_cy = y - (y - cy) * applied
        self._pan_x = new_cx - self.width() * 0.5
        self._pan_y = new_cy - self.height() * 0.5
        self._zoom = new_zoom
        self.update()

    def pan_by(self, dx: float, dy: float) -> None:
        self._pan_x += float(dx)
        self._pan_y += float(dy)
        self.update()

    def reset_view(self) -> None:
        self._zoom, self._pan_x, self._pan_y = 1.0, 0.0, 0.0
        self.update()

    def _view_centre_scale(self, w: int, h: int) -> tuple[float, float, float]:
        return w * 0.5 + self._pan_x, h * 0.5 + self._pan_y, min(w, h) * 0.42 * self._zoom

    def set_selected_region(self, region_id: int) -> None:
        self._selected_region_id = int(region_id)
        self.update()

    def initializeGL(self) -> None:
        try:
            self._ctx = moderngl.create_context(require=330)
            self._gpu = GpuNodeRenderer(self._ctx)
            info = self._ctx.info
            self.gl_renderer_name = f"{info.get('GL_RENDERER', '?')} / GL {info.get('GL_VERSION', '?')}"
            self.using_moderngl = True
            self.gpu_error = ""
            log.info("viewport GPU path active: %s", self.gl_renderer_name)
        except Exception as exc:
            self._disable_gpu("초기화", exc)

    def _disable_gpu(self, stage: str, exc: Exception) -> None:
        """Fall back to the QPainter view, keeping and logging the real cause instead of hiding it."""
        self.using_moderngl = False
        self._gpu = None
        self._ctx = None
        self.gpu_error = f"{stage} 실패 — {type(exc).__name__}: {exc}"
        log.warning("viewport GPU path disabled (%s); using 2D software view", self.gpu_error, exc_info=exc)

    def capture_frame(self):
        """(image, (serial, size, nodes)) of one paint: grabFramebuffer paints synchronously, and the record
        is the one that paint wrote, so node positions always match the pixels (I03)."""
        img = self.grabFramebuffer()
        return img, self.last_paint

    def renderer_status(self) -> dict[str, object]:
        """What the viewport is drawing with, for logs, tests and the status stamp."""
        return {
            "gpu": self.using_moderngl,
            "renderer": self.gl_renderer_name,
            "error": self.gpu_error,
            "frames_drawn": self._gpu.frames_drawn if self._gpu is not None else 0,
        }

    def _build_line_vertices(self, w: int, h: int, positions: list[ScreenNode]) -> np.ndarray:
        """Build orbital rings & visible logistics edge line segments in NDC + RGBA."""
        verts: list[tuple[float, float, float, float, float, float]] = []

        def _px_to_ndc(px: float, py: float) -> tuple[float, float]:
            return (2.0 * px / w - 1.0, 1.0 - 2.0 * py / h)

        cx, cy, scale = self._view_centre_scale(w, h)
        z = self._zoom

        if self._view_layer == VIEW_LAYER_EARTH:
            # Latitude guide bands + stylized hemisphere ring
            for lat_frac in (-0.30, -0.15, 0.0, 0.15, 0.30):
                y_px = cy + lat_frac * h * z
                x0, y0 = _px_to_ndc(cx - w * 0.42 * z, y_px)
                x1, y1 = _px_to_ndc(cx + w * 0.42 * z, y_px)
                col = (0.22, 0.74, 0.97, 0.25) if abs(lat_frac) < 0.01 else (0.15, 0.27, 0.42, 0.22)
                verts.append((x0, y0, *col))
                verts.append((x1, y1, *col))
        else:
            radii = (0.28, 0.48, 0.78) if self._view_layer == VIEW_LAYER_ORBIT else (0.22, 0.34, 0.46, 0.72, 0.84)
            segs = 64
            for r_norm in radii:
                r_px = r_norm * scale
                for s in range(segs):
                    a0 = 2.0 * math.pi * s / segs
                    a1 = 2.0 * math.pi * (s + 1) / segs
                    x0, y0 = _px_to_ndc(cx + r_px * math.cos(a0), cy + r_px * math.sin(a0))
                    x1, y1 = _px_to_ndc(cx + r_px * math.cos(a1), cy + r_px * math.sin(a1))
                    verts.append((x0, y0, 0.16, 0.34, 0.52, 0.38))
                    verts.append((x1, y1, 0.16, 0.34, 0.52, 0.38))

        # Visible logistics edges
        if self._frame is not None:
            pos_by_idx = {sn.region_idx: sn for sn in positions}
            for e in range(int(self._frame.edge_endpoints.shape[0])):
                rf = int(self._frame.edge_endpoints[e, 0])
                rt = int(self._frame.edge_endpoints[e, 1])
                if rf in pos_by_idx and rt in pos_by_idx:
                    p0 = pos_by_idx[rf]
                    p1 = pos_by_idx[rt]
                    x0, y0 = _px_to_ndc(p0.px, p0.py)
                    x1, y1 = _px_to_ndc(p1.px, p1.py)
                    phase = float(self._frame.edge_metrics[e, 1])
                    util = float(self._frame.edge_metrics[e, 2])
                    # Cyan when optimal window, amber/red when high phase penalty or congested
                    r_col = min(1.0, 0.22 + 0.72 * max(phase, util))
                    g_col = max(0.35, 0.78 - 0.35 * phase)
                    b_col = max(0.20, 0.96 - 0.65 * phase)
                    verts.append((x0, y0, r_col, g_col, b_col, 0.65))
                    verts.append((x1, y1, r_col, g_col, b_col, 0.65))

        if not verts:
            return np.zeros((0, 6), dtype=np.float32)
        return np.array(verts, dtype=np.float32)

    def paintGL(self) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        if self._frame is not None:
            self._screen_nodes = compute_node_screen_positions(
                self._frame, self._view_layer, w, h, self._zoom, self._pan_x, self._pan_y
            )
        else:
            self._screen_nodes = []

        if self.using_moderngl and self._ctx is not None and self._gpu is not None:
            try:
                # QOpenGLWidget draws into its own framebuffer object, not framebuffer 0.
                fbo = self._ctx.detect_framebuffer(self.defaultFramebufferObject())
                self._gpu.render(
                    fbo,
                    (0, 0, *fbo.size),  # Qt's own size: it rounds width x scaling, int() lost a pixel at 125%
                    self._frame,
                    self._screen_nodes,
                    self._build_line_vertices(w, h, self._screen_nodes),
                    w,
                    h,
                    self._lens_mode,
                    self._selected_region_id,
                )
            except Exception as exc:
                self._disable_gpu("그리기", exc)

        # QPainter 2D telemetry labels & software fallback if GL 3.3 unavailable
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.using_moderngl:
            self._paint_fallback(painter, w, h)
        self._paint_overlay_labels(painter, w, h)
        painter.end()
        self.paint_serial += 1
        self.last_paint = (self.paint_serial, (w, h), tuple(self._screen_nodes))

    def _paint_fallback(self, painter: QPainter, w: int, h: int) -> None:
        painter.fillRect(0, 0, w, h, QColor("#080E1A"))
        cx, cy, scale = self._view_centre_scale(w, h)
        painter.setPen(QPen(QColor(45, 95, 145, 110), 1))
        if self._view_layer != VIEW_LAYER_EARTH:
            radii = (0.28, 0.48, 0.78) if self._view_layer == VIEW_LAYER_ORBIT else (0.22, 0.34, 0.46, 0.72, 0.84)
            for r_norm in radii:
                r = r_norm * scale
                painter.drawEllipse(int(cx - r), int(cy - r), int(2 * r), int(2 * r))
        if self._frame is not None:
            pos_by_idx = {sn.region_idx: sn for sn in self._screen_nodes}
            for e in range(int(self._frame.edge_endpoints.shape[0])):
                rf = int(self._frame.edge_endpoints[e, 0])
                rt = int(self._frame.edge_endpoints[e, 1])
                if rf in pos_by_idx and rt in pos_by_idx:
                    painter.setPen(QPen(QColor("#38BDF8"), 1.5))
                    painter.drawLine(int(pos_by_idx[rf].px), int(pos_by_idx[rf].py), int(pos_by_idx[rt].px), int(pos_by_idx[rt].py))
            for sn in self._screen_nodes:
                rgba = self._frame.node_owner_rgba[sn.region_idx]
                c = QColor.fromRgbF(float(rgba[0]), float(rgba[1]), float(rgba[2]), float(rgba[3]))
                painter.setBrush(c)
                border = QColor("#FDE68A") if sn.region_idx == self._selected_region_id else (QColor("#EF4444") if sn.has_alert else QColor("#BAE6FD"))
                painter.setPen(QPen(border, 2.0))
                painter.drawEllipse(int(sn.px - sn.radius_px), int(sn.py - sn.radius_px), int(2 * sn.radius_px), int(2 * sn.radius_px))

    def _paint_overlay_labels(self, painter: QPainter, w: int, h: int) -> None:
        cx, cy, scale = self._view_centre_scale(w, h)
        # Central body marker (Earth or Sun)
        if self._view_layer == VIEW_LAYER_ORBIT:
            painter.setBrush(QColor("#1D4ED8"))
            painter.setPen(QPen(QColor("#38BDF8"), 2))
            painter.drawEllipse(int(cx - 22), int(cy - 22), 44, 44)
            painter.setPen(QColor("#E2E8F0"))
            painter.drawText(int(cx - 18), int(cy + 4), "지구")
        elif self._view_layer == VIEW_LAYER_SOLAR:
            painter.setBrush(QColor("#F59E0B"))
            painter.setPen(QPen(QColor("#FDE68A"), 2))
            painter.drawEllipse(int(cx - 18), int(cy - 18), 36, 36)
            painter.setPen(QColor("#0F172A"))
            painter.drawText(int(cx - 14), int(cy + 4), "태양")
            # Earth-Moon anchor on Solar view
            if self._frame is not None:
                ang = math.radians(float(self._frame.week) * 1.4)
                ex = cx + 0.22 * scale * math.cos(ang)
                ey = cy + 0.22 * scale * math.sin(ang)
                painter.setBrush(QColor("#2563EB"))
                painter.setPen(QPen(QColor("#93C5FD"), 1.5))
                painter.drawEllipse(int(ex - 9), int(ey - 9), 18, 18)
                painter.setPen(QColor("#93C5FD"))
                painter.drawText(int(ex + 12), int(ey + 4), "지구권")

        font = QFont("Malgun Gothic", 9)
        painter.setFont(font)
        for sn in self._screen_nodes:
            painter.setPen(QColor("#F8FAFC") if sn.explored else QColor("#94A3B8"))
            label = sn.name if sn.explored else f"{sn.name} [미탐사]"
            painter.drawText(int(sn.px + sn.radius_px + 6), int(sn.py + 4), label)
            if sn.has_alert:
                painter.setPen(QColor("#F87171"))
                painter.drawText(int(sn.px - 18), int(sn.py - sn.radius_px - 6), "LS 경고")

        # Edge delta-V midpoint labels (for space views)
        if self._frame is not None and self._view_layer != VIEW_LAYER_EARTH:
            pos_by_idx = {sn.region_idx: sn for sn in self._screen_nodes}
            painter.setFont(QFont("Consolas", 8))
            painter.setPen(QColor("#7DD3FC"))
            for e in range(int(self._frame.edge_endpoints.shape[0])):
                rf = int(self._frame.edge_endpoints[e, 0])
                rt = int(self._frame.edge_endpoints[e, 1])
                if rf in pos_by_idx and rt in pos_by_idx:
                    mx = 0.5 * (pos_by_idx[rf].px + pos_by_idx[rt].px)
                    my = 0.5 * (pos_by_idx[rf].py + pos_by_idx[rt].py)
                    dv = float(self._frame.edge_metrics[e, 0])
                    util = float(self._frame.edge_metrics[e, 2]) * 100.0
                    painter.drawText(int(mx - 22), int(my - 3), f"Δv {dv:.1f} ({util:.0f}%)")

        # Bottom-left telemetry status stamp
        layer_names = {0: "VIEW 1: 지구 발사 거점", 1: "VIEW 2: 지구 궤도 및 달-지구권", 3: "VIEW 3: 태양계 전략 뷰"}
        if self.using_moderngl:
            gl_txt = "OpenGL 3.3 Core (ModernGL)"
        elif self.gpu_error:
            gl_txt = f"2D Software Overlay (GPU {self.gpu_error[:60]})"
        else:
            gl_txt = "2D Software Overlay"
        painter.setPen(QColor("#64748B"))
        painter.drawText(12, h - 12, f"{layer_names.get(self._view_layer, 'VIEW')}  |  {gl_txt}")

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120.0
        if steps:
            pos = event.position()
            self.zoom_at(1.15 ** steps, float(pos.x()), float(pos.y()))
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_last is not None:
            pos = event.position()
            self.pan_by(pos.x() - self._drag_last[0], pos.y() - self._drag_last[1])
            self._drag_last = (float(pos.x()), float(pos.y()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self._drag_last = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self.reset_view()
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            pos = event.position()
            self._drag_last = (float(pos.x()), float(pos.y()))
        if event.button() == Qt.MouseButton.LeftButton and self._screen_nodes:
            pos = event.position()
            picked = pick_node(self._screen_nodes, float(pos.x()), float(pos.y()))
            if picked is not None:
                self._selected_region_id = picked
                self.region_selected.emit(picked)
                for sn in self._screen_nodes:
                    if sn.region_idx == picked and not sn.explored:
                        self.unexplored_node_clicked.emit(picked)
                        break
                self.update()
        super().mousePressEvent(event)
