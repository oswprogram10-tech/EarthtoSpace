"""Read-only surface navigation in the campaign. One live, body-local view at a time."""

import hashlib
import json

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from . import BODIES, CATALOG, ROOT, allowed

PLANETS = ("moon", "mercury", "venus", "mars")
CREDITS = {
    "moon": "NASA GSFC · LOLA / SVS + LROC PDS · ASU / IM   |   아폴로 11은 역사 표식입니다.",
    "mars": "NASA GSFC / USGS · MOLA + HiRISE · NASA/JPL/University of Arizona   |   제제로 착륙지",
    "venus": "NASA PDS · MIT / P. G. Ford · Magellan GTDR   |   사선은 고도 결측, 마아트산 표식은 가상 관측점입니다.",
    "mercury": "NASA MESSENGER · USGS MDIS v2   |   칼로리스 64 px/° · 수치 고도는 음영 배율과 무관합니다.",
}


def coords(lat, lon):
    lon = (lon + 180) % 360 - 180
    return f"{abs(lat):.5f}°{'N' if lat >= 0 else 'S'}   {abs(lon):.5f}°{'E' if lon >= 0 else 'W'}"


def build(key, hub):
    if key in hub.regional:
        from .regional import RegionView

        view = RegionView(key, hub.rows[key], ROOT)
        model = view.surface
        view.details.connect(hub.details.setText)
        view.province_selected.connect(hub.publish)
    elif key == "moon":
        from game.moon_runtime import MoonSurface
        from game.moon_runtime.ui import MoonGlobe

        model = MoonSurface()
        view = MoonGlobe(model)
        view.province_clicked.connect(hub.lunar_hit)
    elif key == "mars":
        from game.renderer.mars.surface import MarsSurface
        from game.renderer.mars.widget import MarsViewport

        model = MarsSurface()
        view = MarsViewport(model)
        view.report.connect(hub.details.setText)
        view.province_selected.connect(hub.publish)
    elif key == "mercury":
        from game.surface_mercury.adapter import Globe
        from game.surface_mercury.pack import Surface

        model = Surface()
        view = Globe(model)
        view.failed.connect(hub.details.setText)
        view.picked.connect(hub.grid_hit)
    elif key == "venus":
        from game.surface_venus.adapter import Globe
        from game.surface_venus.runtime import Venus

        model = Venus()
        view = Globe(model)
        view.limit = 720
        view.picked.connect(hub.grid_hit)
    else:
        from game.renderer.asteroids.widget import AsteroidView

        view = AsteroidView()
        view.show_body(key)
        model = view.surface
        view.details.connect(hub.details.setText)
        view.province_selected.connect(hub.publish)
    return model, view


class Atlas(QDialog):
    province_selected = Signal(str)

    def __init__(self, win):
        super().__init__(win)
        self.host = win
        self.setWindowTitle("천체 지표 · EarthtoSpace")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(
            min(1120, win.screen().availableGeometry().width() - 60),
            min(780, win.screen().availableGeometry().height() - 75),
        )
        self.setObjectName("surfaceAtlas")
        self.setStyleSheet("""
          QDialog#surfaceAtlas{background:#091421;color:#eff5fd}
          QLabel {color:#b6c9df;background:transparent;padding:2px;font-size:13px}
          QLabel#stats {color:#8adccc;font-weight:bold}
          QLabel#reading{color:#f0f6fc;background:#112233;padding:8px;border-radius:5px;font-size:14px}
          QPushButton, QComboBox {background:#17293a;color:#e0ecf6;border:1px solid #35516c;border-radius:5px;padding:6px 10px;font-size:13px}
          QPushButton:checked,QPushButton:hover,QPushButton:focus,QComboBox:focus{background:#184249;border-color:#71d9c4;color:white}
          QPushButton:disabled{color:#8597aa} QComboBox QAbstractItemView{background:#192c3e;color:white;selection-background-color:#1c605e}
          QComboBox#bodies{font-size:17px;font-weight:bold;color:#9ceadc}
        """)
        self.view = self.model = None
        self.selected_id = None
        self.key = None
        self.rows = json.loads(CATALOG.read_text(encoding="utf-8"))
        extra = ROOT / "assets/maps/provinces/catalog.json"
        self.regional = json.loads(extra.read_bytes()) if extra.is_file() else {}
        if self.rows.keys() & self.regional.keys():
            raise ValueError("Duplicate surface namespace")
        self.rows.update(self.regional)
        self.names = {**BODIES, **{k: r["title"] for k, r in self.regional.items()}}
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(14, 12, 14, 10)
        top = QHBoxLayout()
        self.outer.addLayout(top)
        self.combo = QComboBox()
        self.combo.setObjectName("bodies")
        self.combo.setMinimumWidth(143)
        top.addWidget(self.combo)
        self.combo.setMaxVisibleItems(12)
        for key, title in self.names.items():
            row = self.rows.get(key)
            if not row:
                continue
            folder = ROOT / row["root"]
            if not all(
                (folder / name).is_file()
                for name in ("surface_runtime_manifest.json", "surface_provinces.npz")
            ):
                continue
            unlocked = allowed(win, key)
            self.combo.addItem(title if unlocked else title + " · 탐사 필요", key)
            self.combo.model().item(self.combo.count() - 1).setEnabled(unlocked)
        self.stats = QLabel()
        self.stats.setObjectName("stats")
        self.stats.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.stats, 1)

        def button(layout, key, label, fn):
            b = QPushButton(label)
            b.setObjectName(key)
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            layout.addWidget(b)
            return b

        button(top, "credits", "출처", self.credits)
        button(top, "back", "게임으로  Esc", self.reject)
        self.stage = QVBoxLayout()
        self.outer.addLayout(self.stage, 1)
        self.notice = QLabel("사용 가능한 지표 팩이 없습니다.")
        self.notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notice.setWordWrap(True)
        self.stage.addWidget(self.notice)
        self.tools = QHBoxLayout()
        self.outer.addLayout(self.tools)
        button(self.tools, "home", "전역", self.reset)
        button(self.tools, "north", "북극", lambda: self.focus(90, 0))
        button(self.tools, "south", "남극", lambda: self.focus(-90, 0))
        button(self.tools, "seam", "180°", lambda: self.focus(0, 180))
        self.sites = QComboBox()
        self.sites.setObjectName("sites")
        self.sites.activated.connect(self.site)
        self.tools.addWidget(self.sites)
        self.tools.addStretch()
        self.quality = QComboBox()
        self.quality.addItems(["낮음", "보통", "높음"])
        self.quality.setCurrentIndex(1)
        self.quality.currentIndexChanged.connect(self.resolution)
        self.tools.addWidget(self.quality)
        self.shade = button(self.tools, "shade", "음영 9×", self.shading)
        self.lines = button(self.tools, "lines", "경계", self.toggle)
        self.lines.setCheckable(True)
        button(self.tools, "minus", "−", lambda: self.zoom(False))
        button(self.tools, "plus", "＋", lambda: self.zoom(True))
        self.details = QLabel()
        self.details.setObjectName("reading")
        self.details.setWordWrap(True)
        self.details.setMinimumHeight(60)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.outer.addWidget(self.details)
        self.foot = QLabel()
        self.foot.setWordWrap(True)
        self.outer.addWidget(self.foot)
        for key, fn in [
            ("Ctrl+Tab", lambda: self.cycle(1)),
            ("Ctrl+Shift+Tab", lambda: self.cycle(-1)),
            ("+", lambda: self.zoom(True)),
            ("=", lambda: self.zoom(True)),
            ("-", lambda: self.zoom(False)),
            ("Home", self.reset),
            ("Space", self.center),
        ]:
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)
        self.combo.currentIndexChanged.connect(self.change)
        self.finished.connect(self.unmount)
        first = next((i for i in range(self.combo.count()) if self.combo.model().item(i).isEnabled()), -1)
        if first == self.combo.currentIndex():
            self.change(first)
        else:
            self.combo.setCurrentIndex(first)

    def cycle(self, direction):
        for n in range(1, self.combo.count() + 1):
            i = (self.combo.currentIndex() + direction * n) % self.combo.count()
            if self.combo.model().item(i).isEnabled():
                self.combo.setCurrentIndex(i)
                break

    def unmount(self, *_):
        v = self.view
        self.model = self.view = None
        self.selected_id = None
        if v is not None:
            v.hide()
            self.stage.removeWidget(v)
            if self.key == "moon":
                v.dispose()
            elif self.key == "mercury":
                v.cleanup()
            elif self.key != "venus":
                v.release()
            v.deleteLater()

    def change(self, index):
        self.unmount()
        self.key = self.combo.itemData(index)
        k = self.key
        self.stats.clear()
        self.foot.clear()
        self.details.clear()
        self.notice.show()
        self.sites.clear()
        self.sites.hide()
        self.shade.hide()
        self.quality.hide()
        for i in range(self.tools.count()):
            b = self.tools.itemAt(i).widget()
            if b:
                b.setEnabled(False)
        if not k or not allowed(self.host, k):
            self.notice.setText("탐사 조건을 확인하세요." if k else "사용 가능한 지표 팩이 없습니다.")
            return
        row = self.rows[k]
        self.notice.setText("지형을 불러오는 중입니다…")
        self.notice.repaint()
        try:
            p = ROOT / row["root"] / "surface_runtime_manifest.json"
            if hashlib.sha256(p.read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError("manifest SHA-256")
            self.model, self.view = build(k, self)
        except Exception as exc:
            self.notice.setText(f"{self.names[k]} 팩을 불러올 수 없습니다. {exc}")
            return
        count = row["count"]
        self.stats.setText(f"프로빈스 {count:,}개    ·    평균 {row['area_km2'] / count:,.4f} km²")
        self.notice.hide()
        for i in range(self.tools.count()):
            b = self.tools.itemAt(i).widget()
            if b:
                b.setEnabled(True)
        self.lines.setChecked(count > 1)
        self.lines.setEnabled(count > 1)
        self.lines.setToolTip("가까이 확대하면 경계가 보입니다." if count > 1 else "단일 프로빈스")
        self.quality.setVisible(k == "venus")
        self.shade.setVisible(k == "mercury")
        self.shade.setText("음영 9×")
        if k in self.regional:
            self.foot.setText(self.model.caption)
        elif k in PLANETS:
            self.foot.setText(CREDITS[k])
            self.sites.addItem("지역 표식")
            if k == "moon":
                self.sites.addItem("아폴로 11 착륙점")
            if k == "mars":
                self.sites.addItem("제제로 · 퍼서비어런스")
            if k == "venus":
                self.resolution(self.quality.currentIndex())
                for m in self.model.markers:
                    self.sites.addItem("마아트산 " + m["tag"] + " · " + m["label"])
            if k == "mercury":
                for m in self.model.markers:
                    self.sites.addItem(m["title"])
            self.sites.show()
        else:
            self.foot.setText(
                self.model.meta["terrain"] + "   ·   DSK 면 중심 좌표 및 체적 등가 반경 대비 높이"
            )
        self.stage.addWidget(self.view, 1)
        self.view.show()
        self.instructions()

    def instructions(self):
        self.details.setText(
            "드래그 회전  ·  휠 확대  ·  클릭 선택  ·  Space 중앙 선택  ·  Ctrl+Tab 천체 전환\n확대하면 경계가 보입니다. 게임용 구획이며 소유·영토를 정하지 않습니다."
        )

    def publish(self, uid):
        if not self.view:
            return
        name, _, num = uid.partition(":")
        if name != self.key or not num.isdecimal() or not 1 <= int(num) <= self.rows[name]["count"]:
            raise ValueError("Invalid surface identifier")
        self.selected_id = uid
        self.province_selected.emit(uid)

    def grid_hit(self, hit):
        if not hit:
            self.selected_id = None
            self.instructions()
            return
        uid = hit["id"]
        z = hit["elevation_m"]
        source = (
            (str(hit["ppd"]) + " px/°")
            if "ppd" in hit
            else ("마아트산" if hit["source_grid"] == "maat" else "Magellan")
        )
        value = "고도 결측" if z is None else f"{z:+,.1f} m"
        self.details.setText(
            f"{uid}    {hit['area_km2']:,.1f} km²    이웃 {len(hit['neighbors'])}곳\n{coords(hit['lat'], hit['lon'])}   ·   {source}   {value}"
        )
        self.publish(uid)

    def lunar_hit(self, dense):
        v = self.view
        v.set_selected_region(dense)
        uid = self.model.uid(dense)
        if not uid:
            self.selected_id = None
            self.instructions()
            return
        lat, lon = v.last_coord or tuple(self.model.geo.province_latlon[dense])
        marker = self.model.marker
        note = ""
        if abs(lat - marker["lat"]) < 0.0002 and abs(lon - marker["lon"]) < 0.0002:
            note = "아폴로 11 · 역사 표식   "
            lat, lon = marker["lat"], marker["lon"]
        z, source = self.model.elevation(lat, lon)
        self.details.setText(
            f"{note}{uid}    {self.model.geo.province_area_km2[dense]:,.1f} km²    이웃 {len(self.model.neighbors(dense))}곳\n{coords(lat, lon)}   ·   {source}   {z:+,.1f} m"
        )
        self.publish(uid)

    def center(self):
        v = self.view
        if not v:
            return
        p = QPointF(v.rect().center())
        if self.key == "moon":
            from game.renderer.globe.camera import latlon_at_ndc, ndc_of_pixel

            rec = v._frame_for_pick()
            pix = v.device_pixel(rec, p.x(), p.y())
            v.last_coord = latlon_at_ndc(rec.snapshot, *ndc_of_pixel(*pix, *rec.device_size), rec.aspect)
            self.lunar_hit(v.pick_at(p.x(), p.y()))
        elif self.key == "mars":
            v.select_at(p)
        elif self.key == "venus":
            v.select(v.at(p))
        elif self.key == "mercury":
            v.select(v.pick(p.x(), p.y()))
        else:
            v.select_pixel(p.x(), p.y())

    def reset(self):
        if not self.view:
            return
        self.view.camera.reset()
        if self.key == "moon":
            self.view.set_selected_region(-1)
        elif self.key == "venus":
            self.view.select(None)
        elif self.key not in PLANETS:
            self.view.reset()
        else:
            self.view.selected = 0
        self.selected_id = None
        self.instructions()
        self.view.update()

    def focus(self, lat, lon, distance=0.28):
        v = self.view
        if not v:
            return
        if self.key == "moon":
            v.look_at(lat, lon, distance)
            v.last_coord = (lat, lon)
            self.lunar_hit(self.model.locate(lat, lon))
        elif self.key == "mars":
            v.goto(lat, lon, distance)
        elif self.key == "mercury":
            v.focus_site(lat, lon, distance)
        elif self.key == "venus":
            v.focus_at(lat, lon, distance)
            v.select(self.model.describe(lat, lon))
        else:
            v.camera.pitch_deg = lat
            v.camera.yaw_deg = lon
            v.camera.distance = 2.9
            v.selected = 0
            v.last_hit = None
            self.selected_id = None
            self.instructions()
            v.update()

    def site(self, index):
        if index <= 0 or not self.view:
            return
        self.sites.setCurrentIndex(0)
        if self.key == "moon":
            p = self.model.marker
            self.focus(p["lat"], p["lon"], 0.00163)
        elif self.key == "mars":
            p = self.model.terrain["markers"][0]
            self.focus(p["lat"], p["lonE"], 0.0026)
        elif self.key in ("mercury", "venus"):
            p = self.model.markers[index - 1]
            self.focus(p["latN"] if self.key == "mercury" else p["lat"], p["lonE"], 0.19)

    def zoom(self, closer):
        if not self.view:
            return
        v = self.view
        c = v.camera
        ratio = 0.56 if closer else 1 / 0.56
        if self.key == "moon":
            c.zoom_at(2.4 if closer else -2.4, 0, 0, 1)
        elif self.key == "mars":
            v.focus_at(c.pitch_deg, c.yaw_deg, c.distance * ratio)
        elif self.key in ("venus", "mercury"):
            v.zoom(ratio)
        else:
            v.zoom(2 if closer else -2)
        v.update()

    def toggle(self, checked):
        v = self.view
        if not v:
            return
        if self.key == "venus":
            v.lines = checked
        elif self.key == "mars":
            if v.renderer:
                v.renderer.borders = checked
        else:
            v.borders = checked
            if self.key == "moon" and v._renderer:
                v._renderer.borders = checked
        v.update()

    def shading(self):
        if self.key == "mercury" and self.view:
            self.view.relief = 1.0 if self.view.relief == 9.0 else 9.0
            self.shade.setText(f"음영 {int(self.view.relief)}×")
            self.view.update()

    def resolution(self, index):
        if self.key == "venus" and self.view:
            self.view.limit = (480, 720, 1536)[index]
            self.view.update()

    def credits(self):
        if not self.view:
            return
        if self.key in self.regional:
            text = self.model.credits()
        elif self.key in PLANETS:
            text = CREDITS[self.key] + "\n\n"
            text += dict(
                moon="LOLA 8 px/° · 아폴로 11 NAC 2 m\nNASA SVS / LROC PDS · 퍼블릭 도메인",
                mercury="전역 4·8 px/° · 칼로리스 64 px/°\nK. J. Becker / USGS Astrogeology · 미국 퍼블릭 도메인",
                venus="전역 약 18.56 km · 마아트산 약 4.64 km\nMagellan Team / Peter G. Ford · 미국 퍼블릭 도메인",
                mars="MOLA 약 7.4 km · 제제로 HiRISE 약 4.07 m\nUSGS / University of Arizona · CC0",
            )[self.key]
        else:
            d = self.model.meta["source"]
            text = "\n".join([d["author_credit"], d["source_page_url"], d["license_url"], d["limitations"]])
        QMessageBox.information(
            self,
            "지형 자료와 사용 조건",
            text
            + "\n\nEarthtoSpace에서 표시용 음영과 게임 경계를 추가했습니다. 원천 자료와 표식은 점유나 권리의 근거가 아닙니다.",
        )
