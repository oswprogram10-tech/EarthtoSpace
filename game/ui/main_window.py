"""PySide6 4-Region Fixed HUD MainWindow for M2 2035 Playable Version."""

from __future__ import annotations

import dataclasses
import os

from pathlib import Path

import logging

import numpy as np

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QMessageBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from game.content.scenarios import DEFAULT_FILE
from game.core.state_diff import StateDiff
from game.renderer.picking import VIEW_LAYER_EARTH, VIEW_LAYER_ORBIT, VIEW_LAYER_SOLAR
from game.renderer.viewport import (
    LENS_LAUNCH_EFFICIENCY,
    LENS_LIFE_SUPPORT,
    LENS_POLITICAL,
    LENS_RESOURCES,
    SpaceViewportWidget,
)
from game.ui.elided_label import ElidedLabel
from game.ui.panel_page import PanelPage
from game.ui.panels.market_logistics_panel import MarketLogisticsPanel
from game.ui.panels.politics_panel import PoliticsPanel
from game.ui.panels.region_inspector import RegionInspectorPanel
from game.ui.panels.space_agency_panel import SpaceAgencyPanel
from game.ui.scenario_meta import read_scenario_meta, view_unlocked
from game.ui.theme import AEROSPACE_TELEMETRY_QSS
from game.ui.worker import GAME_ORDER_KO, SimWorker

log = logging.getLogger(__name__)

# M4-1: the 3D province globe is a fourth view next to the three node layers.
VIEW_LAYER_GLOBE = 100  # not a region layer (LAYER_* are 0..3)
EARTH_GEO_DIR = Path(__file__).resolve().parents[2] / "assets" / "maps" / "earth"


OUTLINER_NARROW = 220  # 260 wherever it fits; narrower only below about 1300 px (1920x1080 at 150 %: 1280)


@dataclasses.dataclass(frozen=True)
class MapDetail:
    """SB-05: a map-only detail shown read-only in the region panel (never simulated)."""
    region_uid: int
    kind: str  # "state", "area" or "water"
    title: str
    lines: tuple[str, ...]


class _CenterBox(QWidget):
    """The map column asks for no more than its smallest width, so on a narrow screen only the outliner gives way."""

    def sizeHint(self):  # noqa: N802 (Qt API)
        return self.minimumSizeHint()


class MainWindow(QMainWindow):
    """4-Region Aerospace Telemetry HUD wired via CQRS Commands and StateDiff."""

    def __init__(
        self,
        scenario_path: str | Path = DEFAULT_FILE,
        player_country_id: int = 0,
        start_worker: bool = True,
        enable_m3: bool | None = None,
        parent=None,
        start_variant: str = "",
        modules=None,  # ETS-20-E01: content modules of this window (game.kernel.modules.ModuleSet), None = as shipped
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("SOLARIS — 우주 개척 대전략 시뮬레이션 (M2/M3)")
        self.resize(1460, 900)
        self.setStyleSheet(AEROSPACE_TELEMETRY_QSS)

        self.current_diff: StateDiff | None = None
        self.scenario_meta = read_scenario_meta(scenario_path)
        self.player_country_id = int(player_country_id)
        self.worker = SimWorker(
            scenario_path=scenario_path,
            player_country_id=player_country_id,
            enable_m3=enable_m3,
            parent=self,
            start_variant=start_variant,
            modules=modules,
        )

        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        # 1. Top Bar
        self._top_bar = self._build_top_bar()
        outer.addWidget(self._top_bar)

        # Body: Left Rail + Panel Host + Center Viewport + Right Outliner
        body = QHBoxLayout()
        body.setSpacing(6)

        self._left_rail = self._build_left_rail()
        body.addWidget(self._left_rail)

        self._panel_host = QFrame()
        self._panel_host.setObjectName("PanelHost")
        self._panel_host.setFixedWidth(420)
        ph_layout = QVBoxLayout(self._panel_host)
        ph_layout.setContentsMargins(4, 4, 4, 4)
        self._panel_stack = QStackedWidget()
        self.region_inspector = RegionInspectorPanel()
        self.space_agency_panel = SpaceAgencyPanel()
        self.market_panel = MarketLogisticsPanel()
        self.politics_panel = PoliticsPanel()

        # each panel sits in a scrolled page, so the window's smallest size no longer follows the largest panel
        for _panel in (self.region_inspector, self.space_agency_panel, self.market_panel, self.politics_panel):
            self._panel_stack.addWidget(PanelPage(_panel))
        ph_layout.addWidget(self._panel_stack)
        body.addWidget(self._panel_host)

        # Center Viewport + bottom-right lens overlay bar
        center_box = _CenterBox()
        c_layout = QVBoxLayout(center_box)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.setSpacing(4)
        self.viewport = SpaceViewportWidget()
        # The globe is created on first use (it loads a 4096x2048 map).
        self.globe = None
        self.globe_error = ""
        self.review_overlay_error = ""
        self._base_geo = self._base_uid_map = None
        self._world_layer = None
        self.world_layer_error = ""
        self.readonly_binding = None
        self.readonly_binding_error = ""
        self.holds_overlay = None  # HOLDS-APPLY-01
        self.holds_overlay_error = ""
        self.world_display = None  # CLOSURE-04: the scenario year's display table (map names only)
        self.world_display_error = ""
        self.state_bindings = None  # SB-05: the scenario year's states for the detail panel (never simulated)
        self.state_bindings_error = ""
        self._map_notice = ("", "")  # M4-1-1836-TRIAL
        self._view_stack = QStackedWidget()
        self._view_stack.addWidget(self.viewport)
        c_layout.addWidget(self._view_stack, 1)
        c_layout.addWidget(self._build_lens_bar())
        # M4-1-1836-TRIAL: opt-in display-only review map, shown only in 1836 games (hidden otherwise).
        # It floats over the map's top-left corner, outside every layout, so it never widens the window
        # (M42-011: the bars already use the whole 1364 px).
        self._btn_review_1836 = QPushButton("1836 검토지도(시험)", center_box)  # above the stack: page switches cannot bury it
        self._btn_review_1836.setObjectName("ReviewMapToggle")
        self._btn_review_1836.setCheckable(True)
        # LABELS-01 correction: no source/approximation/history wording anywhere in the game.
        self._btn_review_1836.setToolTip("1836 검토 구획을 겹쳐 봅니다(표시 전용 시험판). 게임 데이터는 바뀌지 않습니다.")
        self._btn_review_1836.toggled.connect(self.set_review_overlay_visible)
        self._btn_review_1836.adjustSize()
        self._btn_review_1836.move(8, 8)
        # M5-D detail map (opt-in trial, default OFF): an explicit button opens a separate detail page for the
        # selected read-only 1836 state; its own "지구본으로 돌아가기" button comes back. The globe's zoom or
        # distance never opens it, and the globe never creates, loads or draws a detail object.
        self._detail_view = None
        self._detail_state_code = ""
        self.detail_map_error = ""
        self._btn_detail_map = QPushButton("상세 지도(시험)", center_box)
        self._btn_detail_map.setObjectName("DetailMapEnter")
        self._btn_detail_map.setToolTip("선택한 주의 상세 지도를 엽니다(표시 전용 시험판). 게임 데이터는 바뀌지 않습니다.")
        self._btn_detail_map.clicked.connect(lambda: self.enter_detail_map())
        self._btn_detail_map.adjustSize()
        self._btn_detail_map.setVisible(False)
        # JOSEON-REVIEW-FIX-01 / FALLBACK-WIDTH-02: the short map warning badge (full text in its tooltip).
        # Like the review button it floats over the map (top-right corner), outside every layout: it is
        # never cut by a narrow status line and never raises the window's minimum width.
        self._center_box = center_box
        self._lbl_map_notice = QLabel("", center_box)
        self._lbl_map_notice.setObjectName("MapNotice")
        self._lbl_map_notice.setStyleSheet("QLabel#MapNotice { color: #F2C14E; font-weight: bold; padding: 3px 8px;"
                                           " background: rgba(16, 20, 28, 215); border: 1px solid #F2C14E; border-radius: 4px; }")
        self._lbl_map_notice.setVisible(False)
        center_box.installEventFilter(self)
        self._hover_status = ""  # last text the hover wrote to the status line (other messages are kept)
        self._refresh_review_button()
        body.addWidget(center_box, 1)

        # Right Outliner
        self._right_outliner = self._build_right_outliner()
        body.addWidget(self._right_outliner)

        outer.addLayout(body, 1)

        # Wire signals
        # ETS-M5B-LOAD-CONSTRUCTION-R4: the load generation of the game this window shows (the worker announces a new
        # one before the loaded game's first diff); construction clicks carry it so a successful load drops them
        self._ui_timeline = int(self.worker.timeline)
        self.region_inspector.set_load_generation(self._ui_timeline)
        self.worker.timeline_changed.connect(self._on_timeline_changed)
        for pnl in (self.region_inspector, self.space_agency_panel, self.market_panel, self.politics_panel):
            pnl.command_emitted.connect(self._enqueue_ui_command)

        self.viewport.region_selected.connect(self._on_region_selected)
        # M4-1-REGION-EDIT-01: the inspector reads uids/provinces from a read-only snapshot and tells us
        # when the split dialog is open so that map clicks toggle provinces in its checklist.
        self.region_inspector.set_edit_context(self._read_snapshot, self._province_name_of_uid)
        self.region_inspector.split_dialog_changed.connect(self._on_split_dialog_changed)
        self.viewport.unexplored_node_clicked.connect(self._on_unexplored_clicked)

        self.worker.state_diff_ready.connect(self._on_state_diff)
        self.worker.status_message.connect(self._on_status_message)
        self.worker.refusal_over.connect(self._clear_refusal_notice)
        self.worker.load_failed.connect(self._on_load_failed)
        self.worker.load_explained.connect(self._on_load_explained)
        self.worker.save_refused.connect(self._on_save_refused)
        self.worker.scenario_meta_changed.connect(self.apply_scenario_meta)
        self.worker.pilot_player_restored.connect(self._on_pilot_player_restored)

        # Apply initial state immediately so UI works even before first tick
        self._on_state_diff(self.worker.request_initial_snapshot())
        # M4-2: a scenario bound to the earth map (1836) opens on the globe at the player's capital.
        if self.scenario_meta.has_geography:
            self.switch_layer(VIEW_LAYER_GLOBE)
            cap = self.scenario_meta.capitals.get(self.player_country_id)
            if self.globe is not None and cap is not None:
                self.globe.look_at(cap[0], cap[1])
            # the inspector starts on the player's capital, not on region 0 (another country's state)
            self._open_player_capital_detail()
        else:
            self.switch_layer(VIEW_LAYER_ORBIT)
        self.switch_panel(0)

        QCoreApplication.instance().aboutToQuit.connect(self._on_about_to_quit)
        if start_worker:
            self.worker.start()

    def _build_top_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(6)  # M42-011: 17 items; 10 px gaps alone cost 170 px on a 1364 px screen

        # M42-011: these three shrink with "…" (full text in the tooltip) so the bar fits small screens
        self._lbl_country = ElidedLabel("[USA]", min_width=90)
        self._lbl_country.setObjectName("TitleAccent")
        lay.addWidget(self._lbl_country)

        self._lbl_metrics = ElidedLabel("국고: - | GDP: - | SoL: - | 위신: -", min_width=120)
        lay.addWidget(self._lbl_metrics)

        self._lbl_caps = ElidedLabel("역량: -", min_width=60)
        lay.addWidget(self._lbl_caps)

        lay.addStretch(1)

        # Layer Switcher Tabs: [지구 / 지구 궤도 / 태양계]
        self._layer_group = QButtonGroup(self)
        self._btn_layer_earth = QPushButton("지구")
        self._btn_layer_orbit = QPushButton("지구 궤도")
        self._btn_layer_solar = QPushButton("태양계")
        self._btn_layer_globe = QPushButton("지구본 3D")
        for btn, l_val in (
            (self._btn_layer_earth, VIEW_LAYER_EARTH),
            (self._btn_layer_orbit, VIEW_LAYER_ORBIT),
            (self._btn_layer_solar, VIEW_LAYER_SOLAR),
            (self._btn_layer_globe, VIEW_LAYER_GLOBE),
        ):
            btn.setCheckable(True)
            self._layer_group.addButton(btn, l_val)
            btn.clicked.connect(lambda _chk, lv=l_val: self.switch_layer(lv))
            lay.addWidget(btn)

        lay.addStretch(1)

        self._lbl_alert_badge = QLabel("생명유지 정상")
        self._lbl_alert_badge.setObjectName("AlertNominal")
        lay.addWidget(self._lbl_alert_badge)

        self._lbl_date = QLabel("2035년 W01")
        self._lbl_date.setObjectName("TitleAccent")
        lay.addWidget(self._lbl_date)

        # 5-speed controls (Pause, 1x, 2x, 3x, 5x)
        self._speed_group = QButtonGroup(self)
        for text, spd in (("⏸", 0), ("1x", 1), ("2x", 2), ("3x", 3), ("5x", 5)):
            sb = QPushButton(text)
            sb.setCheckable(True)
            if spd == 0:
                sb.setChecked(True)
            self._speed_group.addButton(sb, spd)
            sb.clicked.connect(lambda _chk, s=spd: self._set_speed(s))
            lay.addWidget(sb)

        btn_save = QPushButton("저장")
        btn_save.clicked.connect(self._on_save_clicked)
        btn_load = QPushButton("불러오기")
        btn_load.clicked.connect(self._on_load_clicked)
        lay.addWidget(btn_save)
        lay.addWidget(btn_load)
        return bar

    def _build_left_rail(self) -> QFrame:
        rail = QFrame()
        rail.setObjectName("LeftRail")
        rail.setFixedWidth(104)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(6)

        self._rail_group = QButtonGroup(self)
        buttons = (
            ("거점 상세", 0),
            ("우주국·기술", 1),
            ("시장·물류", 2),
            ("정치·법률", 3),
        )
        for text, idx in buttons:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setMinimumHeight(44)
            self._rail_group.addButton(b, idx)
            b.clicked.connect(lambda _chk, i=idx: self.switch_panel(i))
            lay.addWidget(b)
        lay.addStretch(1)
        return rail

    def _build_lens_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("LensOverlay")
        bar.setFixedHeight(36)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(4)  # M42-011: this bar sets the centre's minimum width (1364 px screens)
        lay.addWidget(QLabel("맵 렌즈:"))
        self._lens_group = QButtonGroup(self)
        lenses = (
            ("정치·소유", LENS_POLITICAL),
            ("위도 발사 효율", LENS_LAUNCH_EFFICIENCY),
            ("생명유지 상태", LENS_LIFE_SUPPORT),
            ("우주 자원", LENS_RESOURCES),
        )
        for text, lid in lenses:
            b = QPushButton(text)
            b.setCheckable(True)
            if lid == LENS_POLITICAL:
                b.setChecked(True)
            self._lens_group.addButton(b, lid)
            b.clicked.connect(lambda _chk, l=lid: self.viewport.set_lens(l))
            lay.addWidget(b)
        lay.addStretch(1)
        # M42-011: long messages are cut, not widening; it gives way first, so the lens buttons fit the map's 460 px
        self._lbl_status = ElidedLabel("준비 완료", min_width=0)
        lay.addWidget(self._lbl_status)
        return bar

    def _build_right_outliner(self) -> QFrame:
        out = QFrame()
        out.setObjectName("RightOutliner")
        out.setMinimumWidth(OUTLINER_NARROW)
        out.setMaximumWidth(260)
        lay = QVBoxLayout(out)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        title = QLabel("작전 아웃라이너")
        title.setObjectName("TitleAccent")
        lay.addWidget(title)

        self._out_research = QLabel("연구: -")
        self._out_research.setWordWrap(True)
        self._out_law = QLabel("법률: -")
        self._out_law.setWordWrap(True)
        lay.addWidget(self._out_research)
        lay.addWidget(self._out_law)

        lay.addWidget(QLabel("발사·탐사 카운트다운"))
        self._out_missions = QListWidget()
        self._out_missions.setMaximumHeight(160)
        lay.addWidget(self._out_missions)

        lay.addWidget(QLabel("우주 거점 생명유지 경고"))
        self._out_warnings = QListWidget()
        self._out_warnings.itemClicked.connect(self._on_warning_clicked)
        lay.addWidget(self._out_warnings, 1)
        return out

    def layer_unlocked(self, layer: int) -> bool:
        """A08: the ORBIT/SOLAR views need a known, reachable space layer (game.ui.scenario_meta.view_unlocked)."""
        d = self.current_diff
        if d is None:
            return True
        f = d.render_frame
        return view_unlocked(layer, f.node_layer, f.node_flags, int(d.tick.era))

    def _refresh_layer_locks(self) -> None:
        for btn, lv in ((self._btn_layer_orbit, VIEW_LAYER_ORBIT), (self._btn_layer_solar, VIEW_LAYER_SOLAR)):
            ok = self.layer_unlocked(lv)
            btn.setEnabled(ok)
            btn.setToolTip("" if ok else "아직 열리지 않은 화면입니다 (우주 기술·탐사로 해금)")

    def switch_layer(self, layer: int) -> None:
        try:
            self._switch_layer(layer)
        finally:
            # M5-D R3: the detail button follows the page actually shown (a stale one opened the detail map
            # from the 지구 layer and came back to the globe page with the 지구 tab still checked)
            self._refresh_detail_button()

    def _switch_layer(self, layer: int) -> None:
        if self._detail_view is not None:
            self.exit_detail_map()
        if not self.layer_unlocked(layer):
            self._lbl_status.setText("아직 열리지 않은 화면입니다 (우주 기술·탐사로 해금)")
            layer = VIEW_LAYER_GLOBE if self.scenario_meta.has_geography else VIEW_LAYER_EARTH
        btn = self._layer_group.button(layer)
        if btn is not None:
            btn.setChecked(True)
        if layer == VIEW_LAYER_GLOBE:
            if self._ensure_globe():
                self._view_stack.setCurrentWidget(self.globe)
                return
            self._lbl_status.setText(f"지구본을 열 수 없습니다: {self.globe_error}")
            layer = VIEW_LAYER_EARTH
            b = self._layer_group.button(layer)
            if b is not None:
                b.setChecked(True)
        self._view_stack.setCurrentWidget(self.viewport)
        self.viewport.set_layer(layer)

    # ------------------------------------------------------------------ M4-1-1836-TRIAL review overlay
    def review_overlay_available(self) -> bool:
        """The review map is offered only for 1836 games on the earth map."""
        if not (self.scenario_meta.start_year == 1836 and self.scenario_meta.has_geography):
            return False
        # a developer/review tool: offered only where its local review data exists (never in a public build)
        from game.geo.review_overlay import NPZ_NAME, overlay_dir
        return (overlay_dir() / NPZ_NAME).is_file()

    def _refresh_review_button(self) -> None:
        ok = self.review_overlay_available()
        if not ok and self._btn_review_1836.isChecked():
            self._btn_review_1836.setChecked(False)
        ok = ok and getattr(self, "_detail_view", None) is None  # the detail page has its own back button
        self._btn_review_1836.setVisible(ok)
        if ok:
            self._btn_review_1836.raise_()  # stay above the map pages of the stack

    def set_review_overlay_visible(self, on: bool) -> bool:
        """Show/hide the 1836 review overlay on the globe. Loads it on first use; False (with a status
        message) when it is missing, damaged or not for this map. Never touches the simulation."""
        on = bool(on)
        if not on:
            if self.globe is not None:
                self.globe.set_review_overlay_visible(False)
            self._sync_review_button(False)
            return True
        if not self.review_overlay_available():
            self._sync_review_button(False)
            return False
        if self._view_stack.currentWidget() is not self.globe:
            self.switch_layer(VIEW_LAYER_GLOBE)
        if not self._ensure_globe():
            self._sync_review_button(False)
            return False
        g = self.globe
        if g.review_overlay is None:
            from game.geo.review_overlay import try_load_overlay

            ov, why = try_load_overlay(grid=g.dense_map.shape if g.dense_map is not None else None)
            if ov is None:
                self.review_overlay_error = why
                self._lbl_status.setText(f"1836 검토 지도를 열 수 없습니다: {why}")
                self._lbl_status.setToolTip("만들기: .venv\\Scripts\\python tools/build_1836_review_overlay.py")
                self._sync_review_button(False)
                return False
            g.set_review_overlay(ov)
        g.set_review_overlay_visible(True)
        self._sync_review_button(True)
        self._lbl_status.setText("1836 검토 지도(시험) 표시 중 — 표시 전용, 게임 데이터 변화 없음")
        return True

    def _sync_review_button(self, on: bool) -> None:
        b = self._btn_review_1836
        if b.isChecked() != on:
            b.blockSignals(True)
            b.setChecked(on)
            b.blockSignals(False)

    # ------------------------------------------------------------------ M5-D detail map (opt-in trial)
    @staticmethod
    def detail_map_enabled() -> bool:
        """EARTHTOSPACE_DETAIL_MAP=1 turns the trial on (same switch as game.renderer.detail_map.ENV).
        Read here without importing the detail package, so a game without the switch never imports it."""
        return os.environ.get("EARTHTOSPACE_DETAIL_MAP", "").strip() == "1"

    def _selected_readonly_code(self) -> str:
        g, b = self.globe, self.readonly_binding
        if g is None or b is None:
            return ""
        st = b.state_by_uid(g.selected_readonly_uid())
        return st.code if st is not None else ""

    def _selected_detail_code(self) -> str:
        """The state the detail button is about: a read-only state selected on the globe, else the year's own
        state shown in the detail panel (SB-05; water and play regions have none)."""
        code = self._selected_readonly_code()
        md, sb = self.region_inspector.map_detail, self.state_bindings
        if code or md is None or md.kind == "water" or sb is None:
            return code
        st = sb.by_uid(self.region_inspector.readonly_state_uid)
        return st.code if st is not None and st.link != "game" else ""

    def detail_map_scene_for(self, state_code: str) -> str:
        if not (self.detail_map_enabled() and state_code):
            return ""
        from game.renderer.detail_map import scene_ids_for

        return scene_ids_for(self.scenario_meta.start_year).get(state_code, "")

    def _globe_page_active(self) -> bool:
        """The globe page is the one shown AND the globe layer tab is the active one (both, not either)."""
        return (self._detail_view is None and self.globe is not None
                and self._view_stack.currentWidget() is self.globe
                and self._layer_group.checkedId() == VIEW_LAYER_GLOBE)

    def _refresh_detail_button(self) -> None:
        b = self._btn_detail_map
        ok = self._globe_page_active() and bool(self.detail_map_scene_for(self._selected_detail_code()))
        b.setVisible(ok)
        if ok:
            y = 8 + (self._btn_review_1836.height() + 4 if not self._btn_review_1836.isHidden() else 0)
            b.move(8, y)
            b.raise_()

    def enter_detail_map(self, state_code: str | None = None) -> bool:
        """Open the detail page of a map-only state (default: the one selected on the globe). False
        with a status message when the trial is off, the state has no scene or its models are missing.
        Reads local files only; never touches the simulation, the save or the globe's camera."""
        if self._detail_view is None and not self._globe_page_active():
            # M5-D R3: only from the globe page with the globe layer active (a direct call or a stale button
            # from the 지구/궤도/태양계 layers is refused), so the way back is the page it was opened from
            self._lbl_status.setText("상세 지도는 지구본 화면에서만 열 수 있습니다")
            self._refresh_detail_button()
            return False
        code = state_code or self._selected_detail_code()
        sid = self.detail_map_scene_for(code)
        if not sid:
            self._lbl_status.setText("이 주에는 상세 지도가 없습니다")
            return False
        if self._detail_view is not None:
            self.exit_detail_map()  # back on the globe page with the globe layer active, then the new state
        from game.renderer.detail_map import kit_dir, scenes_dir
        from game.renderer.detail_map.scene import SceneUnavailable, load_scene_for
        from game.renderer.detail_map.view import DetailMapView

        try:
            scene, msg = load_scene_for(scenes_dir(), kit_dir(), sid, self.scenario_meta.start_year, code), ""
        except SceneUnavailable as exc:
            scene, msg = None, f"상세 지도를 열 수 없습니다: {exc}"
        self.detail_map_error = msg
        view = DetailMapView(scene, msg)
        view.exit_requested.connect(self.exit_detail_map)
        view.failed.connect(lambda m, v=view: self._on_detail_view_failed(v, m))
        self._view_stack.addWidget(view)
        self._view_stack.setCurrentWidget(view)
        self._detail_view, self._detail_state_code = view, code
        self._btn_detail_map.setVisible(False)
        self._btn_review_1836.setVisible(False)
        self._lbl_status.setText(msg or f"상세 지도(시험) · {scene.name} — 표시 전용, 게임 데이터 변화 없음")
        return scene is not None

    def _on_detail_view_failed(self, view, message: str) -> None:
        """R4: the open detail page could not start its GL: its Korean message replaces the normal status. A report
        from a page that is no longer the open one (left, or replaced by a newer entry) is ignored."""
        if view is not self._detail_view:
            return
        self.detail_map_error = message
        self._lbl_status.setText(message)

    def exit_detail_map(self) -> None:
        """Back to the globe: the detail page and its GPU objects are released (nothing stays behind)."""
        view = self._detail_view
        if view is None:
            return
        self._detail_view, self._detail_state_code = None, ""
        view.release()
        if self.globe is not None:
            self._view_stack.setCurrentWidget(self.globe)
            gb = self._layer_group.button(VIEW_LAYER_GLOBE)
            if gb is not None and not gb.isChecked():
                gb.setChecked(True)  # the page and the active layer tab never disagree after coming back
        else:
            self._view_stack.setCurrentWidget(self.viewport)
        self._view_stack.removeWidget(view)
        view.deleteLater()
        self._refresh_review_button()
        self._refresh_detail_button()
        self._lbl_status.setText("지구본으로 돌아왔습니다")

    def _ensure_globe(self) -> bool:
        """Create the globe view once: earth map + the player's map theme. False (with a reason) on failure."""
        if self.globe is not None:
            return True
        if self.globe_error:
            return False
        try:
            from game.geo.schema import load_geo
            from game.renderer.globe.widget import GlobeViewport
            from game.themes.loader import ThemeRegistry
            from game.themes.settings import default_settings_path, load_settings

            geo, uid_map = load_geo(EARTH_GEO_DIR)
            self._base_geo, self._base_uid_map = geo, uid_map
            registry = ThemeRegistry()
            settings, warns = load_settings(default_settings_path())
            era = self.current_diff.tick.era if self.current_diff is not None else 1
            style, reason = registry.resolve_for_era(int(era), settings)
            self._theme_registry, self._theme_settings, self._globe_era = registry, settings, int(era)
            g = GlobeViewport()
            g.set_style(style)
            g.set_geo(geo, uid_map)
            g.set_owner_names(self.scenario_meta.short_names or self.scenario_meta.country_names)
            g.set_markers(list(self.scenario_meta.markers))
            g.set_country_homes(self.scenario_meta.capital_province_uids)
            g.region_selected.connect(self._on_region_selected)
            g.province_hovered.connect(self._on_province_hovered)
            g.province_clicked.connect(self._on_province_clicked)
            g.readonly_state_selected.connect(self._on_readonly_state_selected)
            if self.current_diff is not None:
                g.set_frame_data(self.current_diff.render_frame)
            self._view_stack.addWidget(g)
            self.globe = g
            self._btn_review_1836.raise_()
            problems = registry.problems()
            tip = "\n".join(problems)
            msgs = [*warns, *([f"지도 테마 애드온 문제 {len(problems)}건 (마우스를 올리면 목록)"] if problems else []), reason]
            for msg in msgs:
                if msg:  # A04: broken add-ons are listed in the tooltip of their own message, never fatal
                    self._lbl_status.setText(msg, tooltip=tip if "애드온" in msg else "")
            self._apply_geo_variant()
            return True
        except Exception as exc:  # missing/damaged map asset: keep playing on the node views
            self.globe_error = f"{type(exc).__name__}: {exc}"
            log.warning("globe view unavailable: %s", self.globe_error, exc_info=exc)
            return False

    # ------------------------------------------------------------------ WORLD-APPLY-01 1836 world layer
    def wants_world_layer(self) -> bool:
        """The confirmed province layer is used by 1836 games on the earth map and, CLOSURE-04, by 1957 and
        2035 games for their year's display table (the developer switch EARTHTOSPACE_1836_WORLD_LAYER=off
        keeps the base map)."""
        from game.geo.world1836 import layer_disabled
        from game.geo.world_display import display_disabled

        y = self.scenario_meta.start_year
        return (y == 1836 and self.scenario_meta.has_geography
                or y in (1957, 2035) and not display_disabled()) and not layer_disabled()

    def _apply_geo_variant(self) -> None:
        """Show the 1836 layer for 1836 games and the base map otherwise; switch when a loaded save comes
        from another scenario. A missing or damaged layer is reported: the base map is used, never silently."""
        g = self.globe
        if g is None or self._base_geo is None:
            return
        layer = None
        year = self.scenario_meta.start_year
        display, display_why = None, ""
        if self.wants_world_layer():
            if self._world_layer is None and not self.world_layer_error:
                from game.geo.world1836 import try_load_world_layer

                self._world_layer, self.world_layer_error = try_load_world_layer(self._base_geo, self._base_uid_map)
            layer = self._world_layer
            from game.geo.world_display import display_disabled

            if layer is not None and not display_disabled():
                display, display_why = self._year_display(layer, year)
                if display is not None:
                    layer = self._year_layer(layer, display)
                elif year != 1836:
                    layer = None  # 1957/2035 use the layer only for their table: without it, the base map
        self.world_display, self.world_display_error = display, display_why
        want = f"world{year}" if layer is not None else "base"  # world1836 / world1957 / world2035
        if g.geo_variant != want:
            if layer is not None:
                g.set_geo(layer.geo, layer.uid_map, layer.parent_dense, layer.parent_uid, want, layer.dense_map)
            else:
                g.set_geo(self._base_geo, self._base_uid_map)
            g.set_country_homes(self.scenario_meta.capital_province_uids)
            if self.current_diff is not None:
                g.set_frame_data(self.current_diff.render_frame)
        self._hover_status = ""
        self._map_notice = ("", "")
        if self.wants_world_layer() and self._world_layer is None:
            from game.geo.world1836 import BUILD_HINT

            what = "1836 확정 구획" if year == 1836 else f"{year}년 소속 표시에 쓰는 확정 구획"
            self._map_notice = (f"{what}을 쓸 수 없어 기본 지도로 표시합니다: {self.world_layer_error}",
                                f"지도 파일 확인: {BUILD_HINT}")
        elif layer is not None:
            if year == 1836:
                self._apply_readonly_binding(layer)
                self._apply_holds_overlay(layer)
            else:  # nothing of 1836 is carried into another year
                self.readonly_binding, self.holds_overlay = None, None
        if g.world_display is not display:
            g.set_world_display(display if layer is not None else None)
        bindings, bindings_why = None, ""
        if display is not None and layer is not None:
            bindings, bindings_why = self._year_bindings(layer, display, year)
        self.state_bindings, self.state_bindings_error = bindings, bindings_why
        g.set_bindings(bindings)
        if (self.wants_world_layer() and self._world_layer is not None and display is None and not self._map_notice[0]
                and display_why):
            from game.geo.world_display import BUILD_HINT as DISPLAY_HINT

            what = "기본 지도로" if year != 1836 else "소속 표시 없이"
            self._map_notice = (f"{year}년 소속 표시 자료를 쓸 수 없어 {what} 표시합니다: {display_why}",
                                f"지도 파일 확인: {DISPLAY_HINT.format(year=year)}")
        if bindings_why and not self._map_notice[0]:
            from game.geo.state_bindings import BUILD_HINT as SB_HINT

            self._map_notice = (f"{year}년 주 편성 자료를 쓸 수 없어 주 상세 없이 표시합니다: {bindings_why}",
                                f"지도 파일 확인: {SB_HINT.format(year=year)}")
        if self._map_notice[0]:
            self._lbl_status.setText(self._map_notice[0], tooltip=f"{self._map_notice[0]}\n{self._map_notice[1]}")
        self._show_map_notice()

    def _year_display(self, layer, year: int):
        """CLOSURE-04: the year's display table, loaded once per year and layer (never another year's)."""
        from game.geo.world_display import try_load_world_display

        cache = self.__dict__.setdefault("_display_cache", {})
        if year not in cache:
            cache[year] = try_load_world_display(layer, year)
        return cache[year]

    def _year_bindings(self, layer, display, year: int):
        """SB-05: the year's approved state bindings, checked against the running game's play regions."""
        from game.geo.state_bindings import try_load_year_bindings

        from game.history import belgium_pilot

        snap = self._read_snapshot()
        codes = {str(c): int(u) for c, u in zip(snap.region_codes, np.asarray(snap.region_uids).tolist())}
        # M4-6: a pilot play region that is a read-only binding row (same code, same uid) is that row, not a clash
        reserved = set(codes.values()) - belgium_pilot.promoted_uids(codes)
        key = (year, display.meta.get("content_sha256"), tuple(sorted(codes.items())))
        cache = self.__dict__.setdefault("_bindings_cache", {})
        if key not in cache:
            b, why = try_load_year_bindings(layer, display, year, game_codes=codes, reserved_uids=reserved)
            cache[key] = (belgium_pilot.promote_bindings(b, codes), why)
        return cache[key]

    def _year_layer(self, layer, display):
        """The layer as the year shows it (historical water that year has as land), cached per year."""
        from game.geo.world_display import layer_for_year

        cache = self.__dict__.setdefault("_year_layer_cache", {})
        if display.year not in cache:
            cache[display.year] = layer_for_year(layer, display, self._base_geo)
        return cache[display.year]

    def _apply_readonly_binding(self, layer) -> None:
        """JOSEON-BIND-01: read-only countries/states on the 1836 layer (map, names, detail; not simulated).
        Checked against the running game: no shared state uid, never on a province of a game state."""
        from game.geo.readonly_polities import BUILD_HINT, try_load_readonly_binding

        g = self.globe
        kw = {}
        try:
            snap = self.worker.read_snapshot()
            kw["game_region_uids"] = {int(u) for u in np.asarray(snap.region_uids).tolist()}
            pr = np.asarray(snap.province_region_id)
            kw["game_bound_base_uids"] = {int(u) for u in np.asarray(snap.province_uids)[pr >= 0].tolist()}
        except Exception:  # noqa: BLE001 - no game state yet: the map-time rule (game states win) still holds
            pass
        binding, why = try_load_readonly_binding(layer, **kw)
        self.readonly_binding, self.readonly_binding_error = binding, why
        if g.readonly is not binding:
            g.set_readonly_binding(binding)
        if binding is None:
            self._map_notice = (f"읽기 전용 국가 자료를 쓸 수 없어 표시하지 않습니다: {why}", f"지도 파일 확인: {BUILD_HINT}")

    def _apply_holds_overlay(self, layer) -> None:
        """HOLDS-APPLY-01: approved 1836 hold corrections (cell redirects, coast masks; display/selection
        only). Checked against the running game: no redirect touches a province of a game state."""
        from game.geo.holds_overlay import BUILD_HINT, try_load_holds_overlay

        g = self.globe
        kw = {}
        try:
            snap = self.worker.read_snapshot()
            pr = np.asarray(snap.province_region_id)
            kw["game_bound_base_uids"] = {int(u) for u in np.asarray(snap.province_uids)[pr >= 0].tolist()}
        except Exception:  # noqa: BLE001 - no game state yet: the overlay's own build-time checks still hold
            pass
        if self.readonly_binding is not None:
            kw["readonly_state_of_dense"] = self.readonly_binding.state_of_dense
        overlay, why = try_load_holds_overlay(layer, **kw)
        self.holds_overlay, self.holds_overlay_error = overlay, why
        if g.holds is not overlay:
            g.set_holds_overlay(overlay)
        if overlay is None and not self._map_notice[0]:
            self._map_notice = (f"1836 미결 보정 자료를 쓸 수 없어 보정 없이 표시합니다: {why}", f"지도 파일 확인: {BUILD_HINT}")

    def _on_readonly_state_selected(self, region_uid: int) -> None:
        """A read-only state was clicked: found by its permanent uid, shown in the detail panel."""
        if self.region_inspector.split_dialog is not None:
            return
        b = self.readonly_binding
        st = b.state_by_uid(region_uid) if b is not None else None
        if st is None:
            self._lbl_status.setText("주 정보가 없는 지역입니다")
            return
        self.region_inspector.show_readonly_state(st, b.countries[st.country])
        self.switch_panel(0)
        self._refresh_detail_button()

    def _read_snapshot(self):
        """Read-only StateSnapshot for the region edit panel (never the live SimState)."""
        return self.worker.read_snapshot()

    def _province_name_of_uid(self, uid: int) -> str:
        geo = self._base_geo  # names of the game's (base) provinces, whatever layer the globe shows
        if geo is None:
            return f"프로빈스 {uid}"
        d = int(geo.dense_of([uid])[0])
        if d < 0:
            return f"프로빈스 {uid}"
        row = geo.raw.get("provinces", [])[d] if geo.raw else {}
        return str(row.get("name_ko") or row.get("name") or geo.province_codes[d])

    def _on_split_dialog_changed(self, dlg) -> None:
        if dlg is not None:
            self._lbl_status.setText("주 분할: 지도에서 프로빈스를 눌러 선택/해제할 수 있습니다.")

    def pick_province_for_split(self, dense: int) -> bool:
        """Map picking while the split dialog is open: toggle the province in the checklist."""
        dlg = self.region_inspector.split_dialog
        g = self.globe
        if dlg is None or g is None or g.geo is None or dense < 0:
            return False
        uid = g.base_uid_of_dense(dense)  # a 1836 piece toggles its parent (the unit the game splits by)
        if g.parent_dense is not None and g.parent_dense[dense] < 0:
            uid = -1  # restored water and sea are never part of a state
        if uid >= 0 and dlg.toggle_province(uid):
            return True
        self._lbl_status.setText("이 주에 속하지 않은 프로빈스입니다.")
        return True

    def _on_province_clicked(self, dense: int) -> None:
        try:
            self._province_clicked(dense)
        finally:  # M5-D R2: whatever the click picked (water, another country, no state), the detail-map
            self._refresh_detail_button()  # button follows the globe's selection now, never a stale one

    def _province_clicked(self, dense: int) -> None:
        # The globe reports the province under the click point itself, so picking does not depend on
        # where the mouse last moved (a click without moving the mouse picks the right province).
        if self.region_inspector.split_dialog is not None:
            self.pick_province_for_split(int(dense))
            return
        g = self.globe
        if g is not None and g.geo is not None and dense >= 0 and g.bindings is not None \
                and not g.is_game_or_readonly_at(int(dense)):
            self._open_map_detail(int(dense))  # SB-05: the era's own state, status area or water body
            return
        if g is not None and g.geo is not None and dense >= 0 and int(g.geo.province_kind[dense]) == 0:
            pri = g._frame_arrays()[0]
            ent = g.display_entity_at(int(dense))
            if ent is not None:  # CLOSURE-04: a display polity/status: named, nothing to open or play
                self._lbl_status.setText(f"{ent.name}: 이 시나리오에서는 지도 표시만 하는 지역입니다")
            elif pri.shape[0] == g.geo.n_provinces and int(pri[dense]) < 0:
                # no state in this game: the detail panel keeps its state, no name is invented
                self._lbl_status.setText("주 정보가 없는 지역입니다")

    def map_detail_of(self, dense: int):
        """SB-05: what a click on a map-only piece opens: a play region code (str) for a linked state, or a
        MapDetail (historical state, status area, water). None when nothing applies."""
        from game.geo.world_display import STATUSES

        g = self.globe
        if g is None or g.geo is None or not 0 <= dense < g.geo.n_provinces:
            return None
        row = g.geo.raw.get("provinces", [])[dense] if g.geo.raw else {}
        kind = int(g.geo.province_kind[dense])
        if kind != 0:
            name = str(row.get("name_ko") or row.get("name") or "이름 없는 수역")
            what = {"lake": "호수", "sea": "바다"}.get(str(row.get("kind", "")), "수면")
            if row.get("role") == "hist_water":
                what = f"{self.scenario_meta.start_year}년의 수면"
            return MapDetail(int(g.geo.province_uid[dense]), "water", name,
                             (f"<b>{name}</b>", f"수면: {what}", "물 위에는 주가 없습니다."))
        st = g.bound_state_at(dense)
        if st is None:
            return None
        if st.link == "game":
            return st.code
        ents = {e.key: e for e in (g.world_display.entities if g.world_display is not None else ())}
        owner = ents[st.entity_key].name if st.entity_key in ents else ""
        size = f"프로빈스 {st.pieces:,}개 | 면적 {st.area_km2:,.0f} km²"
        if st.kind == "area":
            label = STATUSES.get(st.entity_key, (owner, ""))[0]
            return MapDetail(st.region_uid, "area", st.name,
                             (f"<b>{st.name}</b>", f"상태: {label}", size,
                              "이 시나리오에서 플레이하지 않는 지역입니다. 인구·산업·재정 계산에 들어가지 않습니다."))
        lines = [f"<b>{st.name}</b>", f"소속: {owner}", size]
        note = {"split": "분열주: 같은 옛 행정구역이 국경으로 나뉜 한 부분입니다.",
                "same_admin": "같은 통치국의 한 행정 단위에 속한 떨어진 지역입니다.",
                "outside_game": "같은 이름의 플레이 주에 들어가지 않은 바깥 부분입니다(국경으로 나뉜 분열주가 아닙니다).",
                }.get(st.group_kind, "")
        if note:
            lines.append(note)
        lines.append("역사 주(읽기 전용): 이 시나리오에서 플레이하지 않으며 인구·산업·재정 계산에 들어가지 않습니다.")
        return MapDetail(st.region_uid, "state", f"{st.name} [{owner}]" if owner else st.name, tuple(lines))

    def _open_map_detail(self, dense: int) -> None:
        d = self.map_detail_of(dense)
        g = self.globe
        if isinstance(d, str):  # a play region of this game
            reg = next((r for r in (self.current_diff.regions if self.current_diff else ()) if r.code == d), None)
            if reg is None:
                self._lbl_status.setText("주 정보가 없는 지역입니다")
                return
            rid = reg.region_id
            # SB-REVIEW-FIX-06: the era's own state is named apart from the scenario's play-site name; the
            # play region, its owner and its simulation data are unchanged
            st = g.bound_state_at(dense) if g is not None else None
            note = ""
            if st is not None:
                year = self.scenario_meta.start_year
                note = (f"지도 주: {st.name} ({year}년 행정 구역). 이 플레이 거점은 시나리오에서 "
                        f"'{reg.name}'(으)로 불립니다." if st.name != reg.name else f"지도 주: {st.name} ({year}년 행정 구역)")
            self.region_inspector.set_selected_region(int(rid), map_note=note)
            self.viewport.set_selected_region(int(rid))
            self.switch_panel(0)
            return
        if d is None:
            return
        if g is not None:
            g.select_readonly(-1)
        self.region_inspector.show_map_detail(d)
        self.switch_panel(0)
        self._refresh_detail_button()

    def country_name_at(self, dense: int) -> str | None:
        """LABELS-01: the current owner's name of a province, from the simulation's region owner only.
        None when the land has no owner in this game (or no name): no country is guessed from the map."""
        g = self.globe
        if g is None or g.geo is None or dense < 0:
            return None
        pri, _rgba, owner = g._frame_arrays()
        if pri.shape[0] != g.geo.n_provinces or owner.size == 0:
            return None
        reg = int(pri[dense])
        if reg < 0 or reg >= owner.shape[0]:
            return None
        return g.owner_names.get(int(owner[reg])) or None

    def _on_province_hovered(self, dense: int) -> None:
        """LABELS-01: hover names the owning country only (no state, province or place names)."""
        g = self.globe
        if g is None or g.geo is None:
            return
        if dense < 0 or int(g.geo.province_kind[dense]) != 0:
            text = ""  # water or off the globe: nothing to name
        else:
            name = self.country_name_at(dense)
            ent = g.display_entity_at(dense) if not name else None
            text = name if name else (ent.name if ent is not None else "소속 국가 정보 없음")
        if text or self._lbl_status.text() == self._hover_status:  # leaving land clears only our own text
            self._lbl_status.setText(text)  # no caller tooltip: nothing of the hover outlives its text
        self._hover_status = text

    def switch_panel(self, panel_idx: int) -> None:
        btn = self._rail_group.button(panel_idx)
        if btn is not None:
            btn.setChecked(True)
        self._panel_stack.setCurrentIndex(panel_idx)

    def _set_speed(self, speed: int) -> None:
        self.worker.set_speed(speed)

    def _on_region_selected(self, region_id: int) -> None:
        # While the split dialog is open a globe click only picks a province (_on_province_clicked,
        # emitted just before this); it does not change the selected region.
        if self.region_inspector.split_dialog is not None and self.sender() is self.globe:
            return
        self.region_inspector.set_selected_region(region_id)
        self.switch_panel(0)
        self._refresh_detail_button()

    def _on_unexplored_clicked(self, region_id: int) -> None:
        _ = region_id
        self.space_agency_panel.select_neo_exploration_preset()
        self.switch_panel(1)

    def _on_warning_clicked(self, item: QListWidgetItem) -> None:
        rid = item.data(256)
        if rid is not None and int(rid) >= 0:
            self.region_inspector.set_selected_region(int(rid))
            self.viewport.set_selected_region(int(rid))
            if self.globe is not None:
                self.globe.set_selected_region(int(rid))
            self.switch_panel(0)

    def _on_status_message(self, msg: str) -> None:
        notice, tip = getattr(self, "_map_notice", ("", ""))
        if notice and msg.startswith("불러오기 완료"):
            # JOSEON-REVIEW-FIX-01: the warning comes first (a narrow status line cuts the end) and the
            # tooltip carries the whole of it; the separate badge stays visible at any width
            self._lbl_status.setText(f"{notice} — {msg}", tooltip=f"{notice}\n{msg}\n{tip}")
            return
        self._lbl_status.setText(msg)

    def _clear_refusal_notice(self) -> None:
        """Take an old refusal off the status line (a new order was sent or taken); any other message stays."""
        old = self.worker.last_refusal
        if old and self._lbl_status.text() == old:
            self._lbl_status.setText("준비 완료")

    def _show_map_notice(self) -> None:
        """The map warning badge over the map's top-right corner: shown while a map warning is in force."""
        notice, tip = getattr(self, "_map_notice", ("", ""))
        lbl = getattr(self, "_lbl_map_notice", None)
        if lbl is None:
            return
        if notice:
            lbl.setText("⚠ 기본 지도로 대체" if "기본 지도로" in notice else "⚠ 지도 자료 경고")
            lbl.setToolTip(f"{notice}\n{tip}")
        lbl.setVisible(bool(notice))
        self._place_map_notice()

    def _place_map_notice(self) -> None:
        lbl = getattr(self, "_lbl_map_notice", None)
        if lbl is None or not lbl.isVisible():
            return
        lbl.adjustSize()
        lbl.move(max(0, self._center_box.width() - lbl.width() - 8), 8)
        lbl.raise_()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        if obj is getattr(self, "_center_box", None) and event.type() == QEvent.Type.Resize:
            self._place_map_notice()
        return super().eventFilter(obj, event)

    def apply_scenario_meta(self, meta) -> None:
        """M42-010: the game now running (a loaded save, a new country) brings its own names, markers
        and capitals; the globe is refreshed, and a game without a map leaves the globe view."""
        self.scenario_meta = meta
        self._refresh_review_button()
        self._hover_status = ""
        if self.globe is not None:
            self._apply_geo_variant()
            self.globe.hover_dense = -1
            self.globe.set_owner_names(meta.short_names or meta.country_names)
            self.globe.set_markers(list(meta.markers))
            self.globe.set_country_homes(meta.capital_province_uids)
            if not meta.has_geography and self._view_stack.currentWidget() is self.globe:
                self.switch_layer(VIEW_LAYER_EARTH)
        self._reconcile_readonly_selection()
        self._refresh_detail_button()

    def _open_player_capital_detail(self) -> None:
        """The start detail: the inspector on the player's capital state (when the scenario names one)."""
        codes = self.current_diff.render_frame.node_codes if self.current_diff is not None else ()
        cap_code = self.scenario_meta.capital_regions.get(self.player_country_id)
        if cap_code in codes:
            self._on_region_selected(codes.index(cap_code))

    def _on_pilot_player_restored(self, player_country_id: int) -> None:
        """ETS-M4-6: a loaded Belgium pilot save brought its own player. The detail of the session's previous country
        (e.g. Brandenburg in a Prussia session) or a shown read-only state does not stay; the inspector shows the same
        start detail as a game started directly as the restored country. The camera is not moved."""
        self.player_country_id = int(player_country_id)
        if self.region_inspector.readonly_state_uid >= 0:
            self.region_inspector.clear_readonly()
            if self.globe is not None:
                self.globe.select_readonly(-1)
        if self.scenario_meta.has_geography:
            self._open_player_capital_detail()

    def _reconcile_readonly_selection(self) -> None:
        """JOSEON-REVIEW-FIX-01: after another game is loaded (or the same one again) a read-only state stays
        shown only when the map now shown still has it, by its permanent uid, and then the map highlights it
        too; otherwise the detail and the map selection are both dropped and the current game state shows."""
        insp = self.region_inspector
        uid = insp.readonly_state_uid
        if uid < 0:
            return
        g = self.globe
        md = insp.map_detail
        if md is not None:  # SB-05: a map-only detail stays only if the era now shown has the same state
            sb = self.state_bindings if g is not None and g.bindings is self.state_bindings else None
            st = sb.by_uid(uid) if sb is not None and md.kind != "water" else None
            if st is not None and st.link != "game":
                hit = np.flatnonzero(sb.state_of_dense == sb.states.index(st))
                d = int(hit[0]) if hit.size else -1
                nd = self.map_detail_of(d)
                if nd is not None and not isinstance(nd, str):
                    insp.show_map_detail(nd)
                    return
            insp.clear_readonly()
            return
        b = self.readonly_binding if g is not None and g.readonly is self.readonly_binding else None
        st = b.state_by_uid(uid) if b is not None else None
        if st is not None and g.select_readonly(uid):
            insp.show_readonly_state(st, b.countries[st.country])
            return
        insp.clear_readonly()
        if g is not None:
            g.select_readonly(-1)

    def _on_timeline_changed(self, timeline: int) -> None:
        self._ui_timeline = int(timeline)
        self._close_load_note()  # it was about the game before
        self.region_inspector.set_load_generation(int(timeline))  # R5: cancels an upgrade press held from the old game
        self.politics_panel.expect_load_generation(int(timeline))  # M5C: the old game's regions are not the loaded game's

    def _enqueue_ui_command(self, cmd) -> None:
        """Every panel command goes to the worker; a construction order (ETS-M5B-LOAD-CONSTRUCTION-R4), a region release and
        an independence crisis answer (ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R1) are stamped with the load generation of the
        game on screen when they were clicked, unless the panel already did. E02-SESSION-TAX-R1: so are the orders of
        GAME_ORDER_KO, by the screen itself: a click between the news of a load and the loaded game's first screen was
        made on the old game."""
        from game.core.commands import BuildModuleCommand, ReleaseRegionCommand, ResolveIndependenceCommand

        if isinstance(cmd, (BuildModuleCommand, ReleaseRegionCommand, ResolveIndependenceCommand)) and int(cmd.timeline) < 0:
            cmd = dataclasses.replace(cmd, timeline=int(self._ui_timeline))
        elif type(cmd) in GAME_ORDER_KO and int(cmd.timeline) < 0:
            cmd = dataclasses.replace(cmd, timeline=int(getattr(self.current_diff, "timeline", -1)))
        self._clear_refusal_notice()
        self.worker.enqueue_command(cmd)

    def _on_load_failed(self, reason: str) -> None:
        QMessageBox.warning(
            self,
            "불러오기 실패",
            "저장 파일을 불러오지 못했습니다.\n\n" + reason + "\n\n현재 게임은 그대로 유지됩니다.",
        )

    def _on_load_explained(self, text: str) -> None:
        """ETS-M5C-POST76: which setting is off, or newly on, in the loaded game. Not modal: the game goes on."""
        self._close_load_note()
        box = QMessageBox(QMessageBox.Icon.Information, "불러온 저장의 설정", text, QMessageBox.StandardButton.Ok, self)
        box.setModal(False)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.destroyed.connect(self._forget_load_note)
        self._load_note = box
        box.show()

    def _forget_load_note(self) -> None:
        self._load_note = None

    def _close_load_note(self) -> None:
        box, self._load_note = getattr(self, "_load_note", None), None
        if box is not None:
            box.destroyed.disconnect(self._forget_load_note)
            box.close()

    def _ask_new_save_name(self, reason: str, new_name: str) -> str:
        """ETS-M5C-POST76: the game was not written to the chosen name. "new": write it to ``new_name``, "pick": choose a name in the
        file dialog, "" : do not save."""
        box = QMessageBox(QMessageBox.Icon.Warning, "저장하지 않았습니다", reason + f"\n\n새 파일: {new_name}",
                          QMessageBox.StandardButton.NoButton, self)
        new_btn = box.addButton("새 파일로 저장", QMessageBox.ButtonRole.AcceptRole)
        pick_btn = box.addButton("다른 이름 고르기", QMessageBox.ButtonRole.ActionRole)
        box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        return "new" if clicked is new_btn else ("pick" if clicked is pick_btn else "")

    def _pick_save_path(self) -> str:
        from game.user_paths import default_save_path  # the default is the user's saves folder; a chosen path is used as is

        start, title, kind = default_save_path(self.scenario_meta.start_year), "세이브 파일 저장", self.worker.game_save_kind()
        if kind is not None and kind.flags:  # its own name, so a normal save of the same start is not in the way
            start = str(Path(start).with_name(Path(start).stem + kind.file_suffix + Path(start).suffix))
            title += f" — {kind.name_ko} 형식"
        return QFileDialog.getSaveFileName(self, title, start, "Solaris Save (*.sgs)")[0]

    def _on_save_clicked(self) -> None:
        self._save_to(self._pick_save_path())

    def _on_save_refused(self, path: str, reason: str) -> None:
        """R2: between the choice and the write another save took the name (or the file there cannot be judged any more). A window
        that is closing leaves it to its own question (_on_close_save_settled)."""
        if getattr(self, "_close_pending", False):
            return
        for p, why in self.worker.take_refused_saves():
            self._save_to(p, why)

    def _save_to(self, path: str, reason: str = "") -> None:
        """Ask the worker to write the game to ``path``, with what the player saw there: no file (it may only be created) or a file
        of the same kind. Anything else, and every ``reason`` the worker already gave, is a question first."""
        from game.core import save_kind

        while path:
            kind, found = self.worker.game_save_kind(), None  # asked now: a file dialog or a box can stay open for a long time
            if not reason:
                found = save_kind.look_marks(path)  # quick; the worker has the loader judge the file before it is replaced
                reason = save_kind.refusal_of(found, kind)
            if not reason:
                new_only = found.absent
                break
            new = save_kind.free_name(path, kind)
            choice, reason = self._ask_new_save_name(reason, new.name), ""
            if choice == "new":  # free when it was offered: if a file is there by the time of the write, this comes back
                path, new_only = str(new), True
                break
            path = self._pick_save_path() if choice == "pick" else ""
        if path and self.worker.request_save(path, new_only=new_only) is False:
            QMessageBox.warning(self, "저장하지 못했습니다", "게임을 닫는 중이라 이 저장 요청을 받지 못했습니다. 창이 닫히지 않으면 다시 시도하세요.")

    def _on_load_clicked(self) -> None:
        from game.user_paths import default_load_dir

        path, _ = QFileDialog.getOpenFileName(self, "세이브 파일 열기", default_load_dir(), "Solaris Save (*.sgs)")
        if path:
            self.worker.request_load(path)

    def _on_state_diff(self, diff: StateDiff) -> None:
        self.current_diff = diff
        p = diff.player
        t = diff.tick
        # ETS-M4-6: the window's player follows the worker's (a loaded pilot save restores its own player)
        self.player_country_id = int(t.player_country_id)

        self._lbl_country.setText(f"[{p.tag}] {p.short_name or p.name}", tooltip=f"[{p.tag}] {p.name}")
        sign = "+" if p.net_balance >= 0 else ""
        self._lbl_metrics.setText(
            f"국고 ${p.treasury:,.0f} ({sign}{p.net_balance:,.0f}) | "
            f"GDP ${p.gdp:,.0f} | SoL {p.avg_sol:.2f} | 위신 {p.prestige:.0f}"
        )
        self._lbl_caps.setText(
            f"행정 {p.bureaucracy:.0f} · 권위 {p.authority:.0f} · 영향 {p.influence:.0f}"
        )
        spd_lbl = "일시정지" if t.paused else f"{t.speed}x ({t.tick_ms:.1f}ms)"
        self._lbl_date.setText(f"{t.date_str} | {spd_lbl}")

        ls_crit = [w for w in diff.outliner.life_support_warnings]
        if ls_crit:
            self._lbl_alert_badge.setText(f"생명유지 경보 {len(ls_crit)}건")
            self._lbl_alert_badge.setObjectName("AlertCritical")
        else:
            self._lbl_alert_badge.setText("생명유지 정상")
            self._lbl_alert_badge.setObjectName("AlertNominal")
        self._lbl_alert_badge.style().unpolish(self._lbl_alert_badge)
        self._lbl_alert_badge.style().polish(self._lbl_alert_badge)

        # Outliner
        self._out_research.setText(f"연구: {diff.outliner.active_tech_text}")
        self._out_law.setText(f"법률: {diff.outliner.active_law_text}")

        self._out_missions.clear()
        for m in diff.outliner.active_missions:
            self._out_missions.addItem(f"[{m.country_tag}] {m.mission_name} ({m.remaining_weeks}주)")

        self._out_warnings.clear()
        for w in ls_crit:
            it = QListWidgetItem(w.message)
            it.setData(256, w.region_id)
            self._out_warnings.addItem(it)
        # ETS-M5A civilian journal (isolated 1957 test setting): its alert exists only in the diff of the week the
        # condition was met, so it is shown once (status line + this week's outliner list), never again on reload
        for a in (x for x in diff.alerts if x.category == "JOURNAL"):
            it = QListWidgetItem(a.message)
            it.setData(256, -1)
            self._out_warnings.addItem(it)
            self._lbl_status.setText(a.message)

        # Update 4 panels & ModernGL viewport
        self.region_inspector.update_state(diff)
        self.space_agency_panel.update_state(diff)
        self.market_panel.update_state(diff)
        self.politics_panel.update_state(diff)
        self.viewport.set_frame_data(diff.render_frame)
        self._refresh_layer_locks()
        if self.globe is not None:
            self.globe.set_frame_data(diff.render_frame)
            if int(diff.tick.era) != self._globe_era:  # auto theme mode follows the era
                self._globe_era = int(diff.tick.era)
                style, reason = self._theme_registry.resolve_for_era(self._globe_era, self._theme_settings)
                self.globe.set_style(style)
                if reason:
                    self._lbl_status.setText(reason)

    def closeEvent(self, event) -> None:
        if getattr(self, "_close_confirmed", False):
            self.exit_detail_map()
            self.worker.stop()
            super().closeEvent(event)
            return
        # ETS-QUEUED-SAVE-ON-CLOSE-R3: the whole pending-close lifecycle (the wait, the gap between the worker's last write and the
        # delivery of its result to this thread, the question about a failure, a retry) answers any further close with "not now":
        # the window is only closed by the decision that ends that lifecycle.
        if getattr(self, "_close_pending", False):
            event.ignore()
            return
        if not self._save_outstanding():
            self.exit_detail_map()
            self.worker.stop()
            super().closeEvent(event)
            return
        # an accepted save is queued or being written: the window stays open and answers (no waiting here, however long the save
        # takes) until the thread has finished it; then it closes, or shows the failure.
        event.ignore()
        self._close_pending = True
        self._close_settling = False
        self._on_status_message("저장을 마치는 중입니다 — 끝나면 창을 닫습니다")
        self.worker.finished.connect(self._on_close_save_settled)
        self.worker.request_stop()
        if not self.worker.isRunning():  # never started or already ended: nothing will announce it
            QTimer.singleShot(0, self._on_close_save_settled)

    def _save_outstanding(self) -> bool:
        return bool(getattr(self.worker, "save_outstanding", lambda: False)())

    def _on_close_save_settled(self) -> None:
        if not getattr(self, "_close_pending", False) or getattr(self, "_close_settling", False):
            return
        self._close_settling = True  # one result is handled once; a duplicate announcement or close meanwhile does nothing
        try:
            self.worker.finished.disconnect(self._on_close_save_settled)
        except (RuntimeError, TypeError):
            pass
        errors = self.worker.take_final_save_errors()
        refused = self.worker.take_refused_saves()  # R2: these need another name; the same one would only fail again
        errors += [x for x in refused if x not in errors]  # refused just before the stop was asked: not asked about yet
        if not errors:
            self._close_confirmed = True
            self._close_pending = False
            self.close()
            return
        from game.core import save_kind

        new = {p: str(save_kind.free_name(p, self.worker.game_save_kind())) for p, _ in refused}
        text = "\n".join(f"{p}: {r}" for p, r in errors)
        if new:
            text += "\n\n'다시 저장'을 누르면 새 파일로 저장합니다: " + ", ".join(Path(n).name for n in new.values())
        choice = self._ask_close_after_failed_save(text)
        if choice == "close":
            self._close_confirmed = True
            self._close_pending = False
            self.close()
        elif choice == "retry":
            # only the failed writes are repeated, on the same game: the thread stays stopped for play (no week, no AI step)
            # and ends again by itself when they are done; the pending close goes on
            self._close_settling = False
            self.worker.finished.connect(self._on_close_save_settled)
            self.worker.retry_saves([new.get(p, p) for p, _ in errors], tuple(new.values()))
        else:
            self._close_pending = False
            self._close_settling = False
            self.worker.resume_after_refused_close()

    def _ask_close_after_failed_save(self, reason: str) -> str:
        """'close' (without saving), 'retry' (save again, then close) or 'back' (keep playing)."""
        box = QMessageBox(QMessageBox.Icon.Warning, "저장 실패",
                          "닫기 전에 요청한 저장을 하지 못했습니다. 기존 저장 파일은 그대로입니다.\n\n" + reason
                          + "\n\n어떻게 할까요?", QMessageBox.StandardButton.NoButton, self)
        retry_btn = box.addButton("다시 저장", QMessageBox.ButtonRole.AcceptRole)
        close_btn = box.addButton("저장하지 않고 닫기", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("돌아가기", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        return "retry" if clicked is retry_btn else ("close" if clicked is close_btn else "back")

    def _on_about_to_quit(self) -> None:
        """The last moment inside exec(): the simulation thread has ended when this returns. An application that quits
        with its window hidden, or by exit(code), sends no close event, and a close stops waiting after STOP_WAIT_MS;
        yet once exec() has returned the window is deleted, and its thread object with it. A long save or load is
        therefore waited for, never killed. After a normal close there is nothing left to do here."""
        if not self.worker.stop():
            self.worker.wait()
