"""ModernGL OpenGL 3.3 Core QOpenGLWidget viewport with 3-layer views & click picking."""

from __future__ import annotations

import math

import moderngl
import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QSurfaceFormat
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
from game.renderer.shaders import (
    LINE_FRAGMENT_SHADER,
    LINE_VERTEX_SHADER,
    NODE_FRAGMENT_SHADER,
    NODE_VERTEX_SHADER,
)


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

        self.using_moderngl: bool = False
        self._ctx: moderngl.Context | None = None
        self._node_prog = None
        self._line_prog = None
        self._quad_vbo = None
        self._inst_vbo = None
        self._tbo_buf = None
        self._tbo_tex = None
        self._node_vao = None
        self._line_vbo = None
        self._line_vao = None

    def set_frame_data(self, frame: RendererFrameData) -> None:
        self._frame = frame
        self.update()

    def set_layer(self, layer: int) -> None:
        self._view_layer = int(layer)
        self.update()

    def set_lens(self, lens_mode: int) -> None:
        self._lens_mode = int(lens_mode)
        self.update()

    def set_selected_region(self, region_id: int) -> None:
        self._selected_region_id = int(region_id)
        self.update()

    def initializeGL(self) -> None:
        try:
            self._ctx = moderngl.create_context(require=330)
            self._ctx.enable(moderngl.BLEND)
            self._ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)

            self._line_prog = self._ctx.program(
                vertex_shader=LINE_VERTEX_SHADER,
                fragment_shader=LINE_FRAGMENT_SHADER,
            )
            self._node_prog = self._ctx.program(
                vertex_shader=NODE_VERTEX_SHADER,
                fragment_shader=NODE_FRAGMENT_SHADER,
            )

            quad = np.array(
                [[-1.0, -1.0], [1.0, -1.0], [-1.0, 1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]],
                dtype=np.float32,
            )
            self._quad_vbo = self._ctx.buffer(quad.tobytes())
            self._inst_vbo = self._ctx.buffer(reserve=4096)
            self._tbo_buf = self._ctx.buffer(reserve=4096)
            self._tbo_tex = self._ctx.buffer_texture(self._tbo_buf, 4, dtype="f4")

            self._node_vao = self._ctx.vertex_array(
                self._node_prog,
                [
                    (self._quad_vbo, "2f", "in_quad"),
                    (self._inst_vbo, "2f 1f 1i /i", "in_center_ndc", "in_radius_ndc", "in_region_idx"),
                ],
            )
            self._line_vbo = self._ctx.buffer(reserve=32768)
            self._line_vao = self._ctx.vertex_array(
                self._line_prog,
                [(self._line_vbo, "2f 4f", "in_pos", "in_color")],
            )
            self.using_moderngl = True
        except Exception:
            self.using_moderngl = False
            self._ctx = None

    def _build_line_vertices(self, w: int, h: int, positions: list[ScreenNode]) -> np.ndarray:
        """Build orbital rings & visible logistics edge line segments in NDC + RGBA."""
        verts: list[tuple[float, float, float, float, float, float]] = []

        def _px_to_ndc(px: float, py: float) -> tuple[float, float]:
            return (2.0 * px / w - 1.0, 1.0 - 2.0 * py / h)

        cx, cy = w * 0.5, h * 0.5
        scale = min(w, h) * 0.42

        if self._view_layer == VIEW_LAYER_EARTH:
            # Latitude guide bands + stylized hemisphere ring
            for lat_frac in (-0.30, -0.15, 0.0, 0.15, 0.30):
                y_px = cy + lat_frac * h
                x0, y0 = _px_to_ndc(w * 0.08, y_px)
                x1, y1 = _px_to_ndc(w * 0.92, y_px)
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
            self._screen_nodes = compute_node_screen_positions(self._frame, self._view_layer, w, h)
        else:
            self._screen_nodes = []

        if self.using_moderngl and self._ctx is not None:
            self._ctx.viewport = (0, 0, w * self.devicePixelRatio(), h * self.devicePixelRatio())
            self._ctx.clear(0.031, 0.055, 0.102, 1.0)

            line_arr = self._build_line_vertices(w, h, self._screen_nodes)
            if line_arr.shape[0] > 0:
                needed = line_arr.nbytes
                if needed > self._line_vbo.size:
                    self._line_vbo.orphan(size=needed * 2)
                self._line_vbo.write(line_arr.tobytes())
                self._line_vao.render(moderngl.LINES, vertices=int(line_arr.shape[0]))

            if self._frame is not None and self._screen_nodes:
                n_r = int(self._frame.region_ids.shape[0])
                # 2 texels per region: [rgba, (launch_eff, ls_health, resources, flags)]
                tbo_data = np.zeros((n_r * 2, 4), dtype=np.float32)
                for i in range(n_r):
                    tbo_data[i * 2] = self._frame.node_owner_rgba[i]
                    tbo_data[i * 2 + 1, 0] = self._frame.node_lens_scalars[i, 1]
                    tbo_data[i * 2 + 1, 1] = self._frame.node_lens_scalars[i, 2]
                    tbo_data[i * 2 + 1, 2] = self._frame.node_lens_scalars[i, 3]
                    tbo_data[i * 2 + 1, 3] = float(self._frame.node_flags[i])
                if tbo_data.nbytes > self._tbo_buf.size:
                    self._tbo_buf.orphan(size=tbo_data.nbytes * 2)
                self._tbo_buf.write(tbo_data.tobytes())
                self._tbo_tex.use(location=0)
                self._node_prog["u_state_tbo"] = 0
                self._node_prog["u_lens_mode"] = self._lens_mode
                self._node_prog["u_selected_idx"] = self._selected_region_id
                aspect = w / float(h)
                self._node_prog["u_aspect_scale"] = (1.0, aspect)

                dtype_inst = np.dtype([("cx", "f4"), ("cy", "f4"), ("rad", "f4"), ("idx", "i4")])
                inst = np.zeros(len(self._screen_nodes), dtype=dtype_inst)
                for k, sn in enumerate(self._screen_nodes):
                    inst[k]["cx"] = 2.0 * sn.px / w - 1.0
                    inst[k]["cy"] = 1.0 - 2.0 * sn.py / h
                    inst[k]["rad"] = (sn.radius_px * 2.0) / float(w)
                    inst[k]["idx"] = sn.region_idx
                if inst.nbytes > self._inst_vbo.size:
                    self._inst_vbo.orphan(size=inst.nbytes * 2)
                self._inst_vbo.write(inst.tobytes())
                self._node_vao.render(moderngl.TRIANGLES, instances=len(self._screen_nodes))

        # QPainter 2D telemetry labels & software fallback if GL 3.3 unavailable
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.using_moderngl:
            self._paint_fallback(painter, w, h)
        self._paint_overlay_labels(painter, w, h)
        painter.end()

    def _paint_fallback(self, painter: QPainter, w: int, h: int) -> None:
        painter.fillRect(0, 0, w, h, QColor("#080E1A"))
        cx, cy = w * 0.5, h * 0.5
        scale = min(w, h) * 0.42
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
        cx, cy = w * 0.5, h * 0.5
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
                ex = cx + 0.22 * min(w, h) * 0.42 * math.cos(ang)
                ey = cy + 0.22 * min(w, h) * 0.42 * math.sin(ang)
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
        gl_txt = "OpenGL 3.3 Core (ModernGL)" if self.using_moderngl else "2D Software Overlay"
        painter.setPen(QColor("#64748B"))
        painter.drawText(12, h - 12, f"{layer_names.get(self._view_layer, 'VIEW')}  |  {gl_txt}")

    def mousePressEvent(self, event: QMouseEvent) -> None:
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
