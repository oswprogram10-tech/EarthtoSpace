"""Schematic giant-planet marks on the existing solar view, drawn by a transparent child widget.

The viewport's own GL picture, node positions, labels and picking are untouched: this widget sits on top,
lets every mouse event through (the controller's event filter decides about clicks) and paints only while the
solar layer is the one shown. Marks follow the contract's non-play vocabulary: dashed, desaturated lines and
open bracket corners. No filled disc, owner colour, selection/alert border, logistics line, delta-v label or
facility marker.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

BRACKET_PX = 9.0
WATERMARK = "거대행성 관측(시험) · 표식을 클릭 · 비플레이 도식"


def solar_centre_scale(width: int, height: int, zoom: float, pan_x: float, pan_y: float) -> tuple[float, float, float]:
    """Same centre/scale as SpaceViewportWidget._view_centre_scale (game/renderer/picking.py layout)."""
    return width * 0.5 + pan_x, height * 0.5 + pan_y, min(width, height) * 0.42 * zoom


class SolarMarksOverlay(QWidget):
    def __init__(self, viewport, controller) -> None:
        super().__init__(viewport)
        self.setObjectName("GiantsSolarMarks")
        self.controller = controller
        for attr in (Qt.WidgetAttribute.WA_TransparentForMouseEvents, Qt.WidgetAttribute.WA_NoSystemBackground,
                     Qt.WidgetAttribute.WA_TranslucentBackground):
            self.setAttribute(attr, True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.paint_count = 0
        self.last_marks: list[tuple[str, float, float]] = []
        self.setGeometry(viewport.rect())

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        ctl = self.controller
        if not ctl.solar_active():
            self.last_marks = []
            return
        marks = ctl.marks()
        self.last_marks = marks
        spec = ctl.spec
        col = QColor(*spec["solar_markers"]["colour_rgb"])
        lab = QColor(*spec["solar_markers"]["label_colour_rgb"])
        cx, cy, scale = ctl.centre_scale()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        orbit = QPen(QColor(col.red(), col.green(), col.blue(), 70), 1.0)
        orbit.setStyle(Qt.PenStyle.CustomDashLine)
        orbit.setDashPattern([7.0, 6.0])
        p.setPen(orbit)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for key in spec["bodies"]:
            r = float(spec["bodies"][key]["solar_marker"]["diagram_radius"]) * scale
            p.drawEllipse(QPointF(cx, cy), r, r)
        pen = QPen(col, 1.5)
        p.setFont(QFont("Malgun Gothic", 9))
        b, k = BRACKET_PX, BRACKET_PX * 0.45
        for key, x, y in marks:
            p.setPen(pen)
            for sx in (-1, 1):
                for sy in (-1, 1):
                    corner = QPointF(x + sx * b, y + sy * b)
                    p.drawLine(corner, QPointF(corner.x() - sx * k, corner.y()))
                    p.drawLine(corner, QPointF(corner.x(), corner.y() - sy * k))
            p.setPen(lab)
            name = spec["bodies"][key]["name_ko"]
            p.drawText(QPointF(x + b + 5, y + 4), f"{name} · 관측")
        p.setPen(QColor(lab.red(), lab.green(), lab.blue(), 150))
        p.setFont(QFont("Malgun Gothic", 8))
        p.drawText(QRectF(0, 0, self.width() - 12, self.height() - 10),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom), WATERMARK)
        p.end()
        self.paint_count += 1


def mark_positions(spec: dict, week: int, cx: float, cy: float, scale: float) -> list[tuple[str, float, float]]:
    from .spec import marker_angle_deg

    out = []
    for key, body in spec["bodies"].items():
        r = float(body["solar_marker"]["diagram_radius"]) * scale
        a = math.radians(marker_angle_deg(spec, key, week))
        out.append((key, cx + r * math.cos(a), cy + r * math.sin(a)))
    return out


class FailureNotice(QFrame):
    """R2: why the observation could not open and how to recover, on the solar view. Short Korean lines that wrap
    and scroll inside a box sized to the viewport, so the low-spec way back stays readable at 125 % (the one-line
    status bar cut it off). Closed by its button, by the next observation or when the solar layer is left."""

    MAX_W = 460  # logical px. TODO(balance): presentation only

    def __init__(self, viewport) -> None:
        super().__init__(viewport)
        self.setObjectName("GiantsFailureNotice")
        self.setStyleSheet(
            "QFrame#GiantsFailureNotice { background: rgba(20, 24, 34, 240); border: 1px solid #F59E0B; border-radius: 6px; }"
            " QLabel { color: #F1F5F9; background: transparent; }"
            " QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        self.label = QLabel()
        self.label.setObjectName("GiantsFailureText")
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.label)
        lay.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_close = QPushButton("닫기")
        self.btn_close.setObjectName("GiantsFailureClose")
        self.btn_close.clicked.connect(self.hide)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.hide()

    def show_message(self, text: str) -> None:
        self.label.setText(text)
        self.place()
        self.show()
        self.raise_()
        self.scroll.verticalScrollBar().setValue(0)  # the first lines (what to do) are the ones in view

    def place(self) -> None:
        vp = self.parentWidget()
        w = max(160, min(self.MAX_W, vp.width() - 24))
        inner = w - 20 - 4
        text_h = self.label.heightForWidth(inner) if self.label.hasHeightForWidth() else self.label.sizeHint().height()
        chrome = 8 + 8 + 6 + self.btn_close.sizeHint().height() + 6
        h = max(90, min(text_h + chrome, int(vp.height() * 0.45)))
        self.setGeometry(12, 12, w, min(h, max(90, vp.height() - 24)))
