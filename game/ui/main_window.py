"""PySide6 4-Region Fixed HUD MainWindow for M2 2035 Playable Version."""

from __future__ import annotations

from pathlib import Path

import logging

from PySide6.QtCore import Qt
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
from game.ui.panels.market_logistics_panel import MarketLogisticsPanel
from game.ui.panels.politics_panel import PoliticsPanel
from game.ui.panels.region_inspector import RegionInspectorPanel
from game.ui.panels.space_agency_panel import SpaceAgencyPanel
from game.ui.scenario_meta import read_scenario_meta, view_unlocked
from game.ui.theme import AEROSPACE_TELEMETRY_QSS
from game.ui.worker import SimWorker

log = logging.getLogger(__name__)

# M4-1: the 3D province globe is a fourth view next to the three node layers.
VIEW_LAYER_GLOBE = 100  # not a region layer (LAYER_* are 0..3)
EARTH_GEO_DIR = Path(__file__).resolve().parents[2] / "assets" / "maps" / "earth"


class MainWindow(QMainWindow):
    """4-Region Aerospace Telemetry HUD wired via CQRS Commands and StateDiff."""

    def __init__(
        self,
        scenario_path: str | Path = "data/scenario_2035.json",
        player_country_id: int = 0,
        start_worker: bool = True,
        enable_m3: bool | None = None,
        parent=None,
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

        self._panel_stack.addWidget(self.region_inspector)
        self._panel_stack.addWidget(self.space_agency_panel)
        self._panel_stack.addWidget(self.market_panel)
        self._panel_stack.addWidget(self.politics_panel)
        ph_layout.addWidget(self._panel_stack)
        body.addWidget(self._panel_host)

        # Center Viewport + bottom-right lens overlay bar
        center_box = QWidget()
        c_layout = QVBoxLayout(center_box)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.setSpacing(4)
        self.viewport = SpaceViewportWidget()
        # The globe is created on first use (it loads a 4096x2048 map).
        self.globe = None
        self.globe_error = ""
        self._view_stack = QStackedWidget()
        self._view_stack.addWidget(self.viewport)
        c_layout.addWidget(self._view_stack, 1)
        c_layout.addWidget(self._build_lens_bar())
        body.addWidget(center_box, 1)

        # Right Outliner
        self._right_outliner = self._build_right_outliner()
        body.addWidget(self._right_outliner)

        outer.addLayout(body, 1)

        # Wire signals
        for pnl in (self.region_inspector, self.space_agency_panel, self.market_panel, self.politics_panel):
            pnl.command_emitted.connect(self.worker.enqueue_command)

        self.viewport.region_selected.connect(self._on_region_selected)
        # M4-1-REGION-EDIT-01: the inspector reads uids/provinces from a read-only snapshot and tells us
        # when the split dialog is open so that map clicks toggle provinces in its checklist.
        self.region_inspector.set_edit_context(self._read_snapshot, self._province_name_of_uid)
        self.region_inspector.split_dialog_changed.connect(self._on_split_dialog_changed)
        # ETS-M4-SPLIT-STATE-01: read-only StateRegion view, only with ETS_SPLIT_STATE_CANDIDATE=1
        from game.ui import split_state_candidate as _ssc

        # FIX-01: the globe, picking and the inspector layer follow the identified map of the running game
        # (game.ui.map_identity), never a scenario or save path.
        self._map_identity, self._map_identity_error = self.worker.current_map_identity()
        self.split_state_layer, self._split_state_msg = _ssc.load_layer_for_identity(self._map_identity)
        if _ssc.enabled():
            self.region_inspector.set_state_region_layer(self.split_state_layer)
            if self._split_state_msg:
                self._lbl_status.setText(self._split_state_msg)
        self.viewport.unexplored_node_clicked.connect(self._on_unexplored_clicked)

        self.worker.state_diff_ready.connect(self._on_state_diff)
        self.worker.status_message.connect(self._on_status_message)
        self.worker.load_failed.connect(self._on_load_failed)
        self.worker.map_identity_changed.connect(self._on_map_identity_changed)  # before the meta
        self.worker.scenario_meta_changed.connect(self.apply_scenario_meta)

        # Apply initial state immediately so UI works even before first tick
        self._on_state_diff(self.worker.request_initial_snapshot())
        # M4-2: a scenario bound to the earth map (1836) opens on the globe at the player's capital.
        if self.scenario_meta.has_geography:
            self.switch_layer(VIEW_LAYER_GLOBE)
            cap = self.scenario_meta.capitals.get(self.player_country_id)
            if self.globe is not None and cap is not None:
                self.globe.look_at(cap[0], cap[1])
            # the inspector starts on the player's capital, not on region 0 (another country's state)
            codes = self.current_diff.render_frame.node_codes if self.current_diff is not None else ()
            cap_code = self.scenario_meta.capital_regions.get(self.player_country_id)
            if cap_code in codes:
                self._on_region_selected(codes.index(cap_code))
        else:
            self.switch_layer(VIEW_LAYER_ORBIT)
        self.switch_panel(0)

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
        self._lbl_status = ElidedLabel("준비 완료", min_width=60)  # M42-011: long messages are cut, not widening
        lay.addWidget(self._lbl_status)
        return bar

    def _build_right_outliner(self) -> QFrame:
        out = QFrame()
        out.setObjectName("RightOutliner")
        out.setFixedWidth(260)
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

            from game.ui.map_identity import KIND_NONE, MapIdentityError

            # FIX-01: draw the registered map the game runs on (a map-less game shows the plain earth map)
            ident = self._map_identity
            if ident is None:
                raise MapIdentityError(self._map_identity_error or "지도를 확인하지 못했습니다")
            geo, uid_map = load_geo(EARTH_GEO_DIR if ident.kind == KIND_NONE else ident.geo_dir)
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
            if self.current_diff is not None:
                g.set_frame_data(self.current_diff.render_frame)
            self._view_stack.addWidget(g)
            self.globe = g
            problems = registry.problems()
            if problems:  # A04: broken add-ons are listed, never fatal
                self._lbl_status.setToolTip("\n".join(problems))
            msgs = [*warns, *([f"지도 테마 애드온 문제 {len(problems)}건 (마우스를 올리면 목록)"] if problems else []), reason]
            for msg in msgs:
                if msg:
                    self._lbl_status.setText(msg)
            return True
        except Exception as exc:  # missing/damaged map asset: keep playing on the node views
            self.globe_error = f"{type(exc).__name__}: {exc}"
            log.warning("globe view unavailable: %s", self.globe_error, exc_info=exc)
            return False

    def _dispose_globe(self) -> None:
        """Drop the globe of the previous game: leave its view, free its GL objects, delete the widget."""
        g = self.globe
        if g is None:
            return
        if self._view_stack.currentWidget() is g:
            self._view_stack.setCurrentWidget(self.viewport)
        self._view_stack.removeWidget(g)
        g.release_gpu()
        g.deleteLater()
        self.globe = None

    def _on_map_identity_changed(self, ident, old_region_uids=()) -> None:
        """FIX-01: a loaded game replaced the running one.

        Map and layer are decided separately. A different drawn map (shapes / uids / picking) rebuilds the
        globe and frees the old one's GL objects in this same switch. A different layer on the same map
        only swaps the inspector layer. The same map keeps the globe and its camera, and the selection is
        kept when the selected region's permanent uid still exists. Edit dialogs of the old game close.
        Independence and other same-game updates never come here (they only send scenario_meta_changed)."""
        from game.ui import split_state_candidate as _ssc
        from game.ui.map_identity import KIND_NONE, drawn_map_key

        for dlg in (self.region_inspector.split_dialog, self.region_inspector.rename_dialog):
            if dlg is not None:
                dlg.reject()
        old = self._map_identity
        same_map = ident is not None and old is not None and ident.map_key == old.map_key
        same_layer = _ssc.layer_key_for_identity(ident) == _ssc.layer_key_for_identity(old)
        self._map_identity, self._map_identity_error = ident, ""
        # the globe follows the map it draws (a map-less game draws the official earth: same globe, the
        # names / markers / view follow through apply_scenario_meta)
        same_globe = ident is not None and old is not None and drawn_map_key(ident) == drawn_map_key(old)
        self._restore_selection(same_map, old_region_uids)
        if not same_globe:
            was_globe = self.globe is not None and self._view_stack.currentWidget() is self.globe
            self._dispose_globe()
            self.globe_error = None
            if was_globe and ident is not None and ident.kind != KIND_NONE and self._ensure_globe():
                self._view_stack.setCurrentWidget(self.globe)
        if not same_layer or not same_map:
            self.split_state_layer, self._split_state_msg = _ssc.load_layer_for_identity(ident)
            if _ssc.enabled():
                self.region_inspector.set_state_region_layer(self.split_state_layer)
                if self._split_state_msg:
                    self._lbl_status.setText(self._split_state_msg)

    def _restore_selection(self, same_map: bool, old_region_uids) -> None:
        """Keep the selected region across a load when the same map still holds its permanent region uid
        (its index may differ); otherwise fall back to the first region and clear the globe highlight."""
        insp = self.region_inspector
        old_idx = int(insp.selected_region_id)
        old_uid = int(old_region_uids[old_idx]) if 0 <= old_idx < len(old_region_uids) else None
        uids = [int(u) for u in self.worker.read_snapshot().region_uids]
        keep = same_map and old_uid is not None and old_uid in uids
        new_idx = uids.index(old_uid) if keep else 0
        insp.set_selected_region(new_idx)
        self.viewport.set_selected_region(new_idx if keep else -1)
        if self.globe is not None:
            self.globe.set_selected_region(new_idx if keep else -1)

    def _read_snapshot(self):
        """Read-only StateSnapshot for the region edit panel (never the live SimState)."""
        return self.worker.read_snapshot()

    def _province_name_of_uid(self, uid: int) -> str:
        g = self.globe
        if g is None or g.geo is None:
            return f"프로빈스 {uid}"
        d = int(g.geo.dense_of([uid])[0])
        if d < 0:
            return f"프로빈스 {uid}"
        row = g.geo.raw.get("provinces", [])[d] if g.geo.raw else {}
        return str(row.get("name_ko") or row.get("name") or g.geo.province_codes[d])

    def _on_split_dialog_changed(self, dlg) -> None:
        if dlg is not None:
            self._lbl_status.setText("주 분할: 지도에서 프로빈스를 눌러 선택/해제할 수 있습니다.")

    def pick_province_for_split(self, dense: int) -> bool:
        """Map picking while the split dialog is open: toggle the province in the checklist."""
        dlg = self.region_inspector.split_dialog
        g = self.globe
        if dlg is None or g is None or g.geo is None or dense < 0:
            return False
        uid = int(g.geo.province_uid[dense])
        if dlg.toggle_province(uid):
            return True
        self._lbl_status.setText("이 주에 속하지 않은 프로빈스입니다.")
        return True

    def _on_province_clicked(self, dense: int) -> None:
        # The globe reports the province under the click point itself, so picking does not depend on
        # where the mouse last moved (a click without moving the mouse picks the right province).
        if self.region_inspector.split_dialog is not None:
            self.pick_province_for_split(int(dense))

    def _on_province_hovered(self, dense: int) -> None:
        if self.globe is None or self.globe.geo is None or dense < 0:
            return
        geo = self.globe.geo
        row = geo.raw.get("provinces", [])[dense] if geo.raw else {}
        name = row.get("name_ko") or row.get("name") or geo.province_codes[dense]
        self._lbl_status.setText(f"{name} ({row.get('adm0', '') or geo.province_codes[dense]})")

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
        self._lbl_status.setText(msg)

    def apply_scenario_meta(self, meta) -> None:
        """M42-010: the game now running (a loaded save, a new country) brings its own names, markers
        and capitals; the globe is refreshed, and a game without a map leaves the globe view."""
        self.scenario_meta = meta
        if self.globe is not None:
            self.globe.set_owner_names(meta.short_names or meta.country_names)
            self.globe.set_markers(list(meta.markers))
            self.globe.set_country_homes(meta.capital_province_uids)
            if not meta.has_geography and self._view_stack.currentWidget() is self.globe:
                self.switch_layer(VIEW_LAYER_EARTH)

    def _on_load_failed(self, reason: str) -> None:
        QMessageBox.warning(
            self,
            "불러오기 실패",
            "저장 파일을 불러오지 못했습니다.\n\n" + reason + "\n\n현재 게임은 그대로 유지됩니다.",
        )

    def _on_save_clicked(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "세이브 파일 저장", f"saves/solaris_{self.scenario_meta.start_year or 2035}.sgs", "Solaris Save (*.sgs)")
        if path:
            self.worker.request_save(path)

    def _on_load_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "세이브 파일 열기", "saves", "Solaris Save (*.sgs)")
        if path:
            self.worker.request_load(path)

    def _on_state_diff(self, diff: StateDiff) -> None:
        self.current_diff = diff
        p = diff.player
        t = diff.tick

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
        self.worker.stop()
        super().closeEvent(event)
