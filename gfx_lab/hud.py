"""Shared QPainter annotations for the widget and scripted captures."""

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen

from game.renderer.globe.camera import project_latlon
from game.renderer.globe.lod import LodTracker
from game.renderer.globe.picking import dense_at_latlon

from .orbits import BODIES
from .scene import QUALITY
from .celestial import POLES, rotation
from game.renderer.globe.camera import basis
from .themes import LENSES, get_theme, legend


def font(family, size, bold=False, spacing=0):
    f = QFont(family)
    f.setPixelSize(size)
    f.setBold(bold)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


class Overlay:
    def __init__(self, scene):
        self.s = scene
        geo = scene.geo
        # An anchor is eligible only when its own pixel resolves to its UID.
        valid = []
        countries, states = set(), set()
        for i in np.argsort(-geo.province_area_km2):
            if geo.province_kind[i] != 0:
                continue
            lat, lon = geo.province_latlon[i]
            if dense_at_latlon(lat, lon, scene.dense) != i:
                continue
            row = geo.raw["provinces"][i]
            code = row.get("adm0", "")
            st = geo.province_state_idx[i]
            valid.append(
                (
                    i,
                    code if code not in countries else "",
                    geo.state_names[st] if st not in states else "",
                    row["name"],
                )
            )
            countries.add(code)
            states.add(st)
        self.names = valid
        self.labels = geo.province_latlon[[x[0] for x in valid]]
        self.lod = LodTracker(get_theme(1)["lod"])
        self.count = 0

    def draw(self, painter, v, ms=0, rss=0):
        p, s = painter, self.s
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = s.target.size
        theme = get_theme(v.era, v.pin)
        accent = QColor.fromRgbF(*theme["accent"])
        muted, white = QColor("#b8cbd9"), QColor("#f3f6fa")
        mono = (
            "DejaVu Sans Mono" if __import__("sys").platform != "win32" else "Consolas"
        )
        display = theme["font"]
        if theme["key"] == "A" and __import__("sys").platform != "win32":
            display = "DejaVu Serif"

        def text(x, y, t, f, pen=white, right=False):
            p.setPen(pen)
            p.setFont(f)
            if right:
                x -= p.fontMetrics().horizontalAdvance(t)
            p.drawText(QPointF(x, y), t)

        def shade(x, y, dx, dy, box):
            gradient = QLinearGradient(x, y, x + dx, y + dy)
            gradient.setColorAt(0, QColor(5, 13, 25, 234))
            gradient.setColorAt(1, QColor(5, 13, 25, 0))
            p.fillRect(box, gradient)

        space = v.distance > 9
        earth = v.body == "earth"
        taken = [
            QRectF(0, 0, 292, 159),
            QRectF(w - 390, 0, 390, 143),
            QRectF(0, h - 92, w, 92),
        ]
        self.count = 0

        def mark(x, y, label, geo=False):
            f = font(display if geo else mono, 12, True, 0.7)
            p.setFont(f)
            width = p.fontMetrics().horizontalAdvance(label)
            rect = QRectF(x - 6, y - 15, width + 13, 22)
            if (
                rect.left() < 6
                or rect.right() > w - 6
                or any(rect.intersects(r) for r in taken)
            ):
                return False
            taken.append(rect.adjusted(-9, -4, 9, 4))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(6, 15, 24, 150 if geo else 175))
            p.drawRoundedRect(rect, 3, 3)
            text(x, y, label, f)
            if geo:
                p.setBrush(accent)
                p.drawEllipse(QPointF(x - 10, y - 4), 3.0, 3.0)
            self.count += 1
            return True

        if space:
            for d in s.disks:
                taken.append(QRectF(d.x - d.r, d.y - d.r, d.r * 2, d.r * 2))
            for d in reversed(s.disks):
                label = d.name.title()
                width = len(label) * 4
                for x, y in (
                    (d.x - width, d.y + d.r + 19),
                    (d.x - width, d.y - d.r - 11),
                    (d.x + d.r + 10, d.y + 4),
                    (d.x - 2 * width - d.r - 9, d.y + 4),
                ):
                    if mark(x, y, label):
                        break
        elif earth and v.labels and v.distance < 1.6:
            self.lod.set_rules(theme["lod"])
            n = min(3, self.lod.update(v.distance) + 1)
            a, b, visible = project_latlon(
                v.snap(), self.labels[:, 0], self.labels[:, 1], w / h
            )
            for j in np.flatnonzero(visible & (abs(a) < 0.94) & (abs(b) < 0.85)):
                name = self.names[j][n]
                if name:
                    mark((a[j] + 1) * w / 2 + 10, (1 - b[j]) * h / 2 + 4, name, True)
                if self.count >= 26:
                    break
        shade(0, 0, 245, 105, QRectF(0, 0, 380, 220))
        shade(w, 0, -193, 89, QRectF(w - 320, 0, 320, 196))
        shade(0, h, 0, -106, QRectF(0, h - 106, w, 106))
        small = font(mono, 12, False, 0.4)
        strong = font(mono, 12, True, 1.7)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(accent, 1.6))
        p.drawEllipse(QPointF(40, 38), 10, 10)
        p.drawLine(28, 45, 52, 31)
        text(63, 42, "EARTH TO SPACE", strong, accent)
        title = (
            ("Solar system" if v.distance > 900 else "Orbital view")
            if space
            else v.body.title()
        )
        text(27, 91, title, font(display, 36, True))
        subtitle = (
            f"{theme['key']}   /   {theme['name'].upper()}"
            if earth and not space
            else "SCHEMATIC   /   STATIC"
            if space
            else "ATMOSPHERE"
            if BODIES[v.body].gas
            else "PHOTOSPHERE"
            if v.body == "sun"
            else "RESEARCH SHAPE  /  MODEL UV"
            if s.shape.startswith("research_")
            else "TRIAXIAL MODEL"
            if v.body == "haumea" and s.shape == "haumea"
            else "SPHERE PROXY"
            if v.body in ("ryugu", "haumea")
            else "GENERATED PROXY"
            if v.body in ("phobos", "bennu", "ceres", "pluto")
            else "TEXTURED GLOBE"
        )
        text(30, 119, subtitle, strong, accent)
        if (
            not earth
            and not space
            and getattr(v, "j2000", False)
            and hasattr(s, "stream")
        ):
            pole = POLES[v.body]
            if pole:
                ra = pole["pole_ra_deg"]
                text(
                    30,
                    145,
                    f"J2000   RA {ra:.2f}°   DEC {pole['pole_dec_deg']:+.2f}°",
                    small,
                    muted,
                )
                right, up, _ = basis(v.snap())
                # Direction key. Foreshortening reflects the current camera.
                centre = QPointF(84, 221)
                p.setPen(QPen(QColor("#849aad"), 1))
                p.drawEllipse(centre, 38, 38)
                for col, tag, pen in (
                    (1, "N", accent),
                    (2, "0°", white),
                    (0, "E", muted),
                ):
                    direction = rotation(v.body, True)[:, col]
                    x, y = right @ direction, -up @ direction
                    p.setPen(QPen(pen, 2.0))
                    p.drawLine(centre, centre + QPointF(x * 36, y * 36))
                    text(80 + 50 * x, 225 + 50 * y, tag, small, pen)
            else:
                text(30, 145, "LOCAL FRAME   /   NO PCK", small, muted)
        if earth and not space:
            text(
                30,
                143,
                f"ERA {v.era}   ·   {v.pin.upper() if v.pin == 'auto' else 'PINNED'}   ·   DEM ×{v.exaggeration:g}",
                small,
                muted,
            )
        text(
            w - 29,
            40,
            f"LOD {s.lod}    {QUALITY[v.quality] // 1024}K EARTH    {s.triangles:,} TRI",
            small,
            muted,
            True,
        )
        if ms:
            text(
                w - 29,
                62,
                f"{1000 / ms:.1f} FPS    {ms:.1f} ms    RSS {rss:.0f} MiB",
                small,
                muted,
                True,
            )
        if hasattr(s, "stream"):
            cache = s.stream
            pct = 100 * cache.gpu.hits / max(1, cache.gpu.hits + cache.gpu.misses)
            text(
                w - 29,
                85,
                f"CPU {cache.cpu.used / 2**20:.0f}   GL est. {(cache.gpu.used + 24 * cache.slot_bytes) / 2**20:.0f} MiB   HIT {pct:.0f}%   EVICT {cache.gpu.evictions}",
                small,
                muted,
                True,
            )
            status = "READY" if s.ready else "LOADING"
            text(
                w - 29,
                106,
                f"{status}   {s.region or 'GLOBAL'}   {s.tile_count} TILES   UP {cache.upload_ms:.1f} ms",
                small,
                accent,
                True,
            )
        else:
            text(w - 29, 85, "REFERENCE  /  01–06", strong, accent, True)
        if s.issues or theme["fallback"]:
            text(
                w - 29,
                130,
                "FALLBACK  " + (", ".join(sorted(s.issues))[:44] or "theme"),
                small,
                accent,
                True,
            )
        if earth and not space:
            text(
                30, h - 50, f"{LENSES[v.lens].upper()}   /   TEST DATA", strong, accent
            )
            text(30, h - 27, legend(v.lens), small)
        else:
            ref = BODIES[v.body]
            text(30, h - 50, v.body.upper() + "   /   REFERENCE", strong, accent)
            text(
                30,
                h - 27,
                f"Radius {ref.radius_km:,g} km   ·   Orbit {ref.orbit_km:,.0f} km",
                small,
            )
        if v.body in v.marks and not space:
            i, lat, lon, alt = v.marks[v.body]
            line = f"{lat:+.2f}°   {lon:+.2f}°"
            if alt is not None:
                line += f"   {alt:+,} m (4K)"
            text(w - 30, h - 27, line, small, white, True)
            name = (
                f"{s.geo.province_names[i]}   /   UID {s.geo.province_uid[i]}"
                if i >= 0
                else "MODEL UV"
            )
            text(w - 30, h - 50, name, strong, accent, True)
        else:
            text(
                w - 30,
                h - 50,
                "DISTANCE & SIZE ADJUSTED" if space else "CAMERA ALTITUDE",
                strong,
                accent,
                True,
            )
            text(
                w - 30,
                h - 27,
                f"{v.distance:,.2f} R   ·   {v.distance * BODIES[v.body].radius_km:,.0f} km",
                small,
                white,
                True,
            )
