"""Panel 1: Unified RegionNode Inspector (Space Power + 5 LS bars pinned + 5 tabs)."""

from __future__ import annotations

import html
from collections.abc import Callable

import numpy as np
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.ui.column_fit import keep_columns_fitted
from game.core.commands import BuildModuleCommand, CancelReliefOrderCommand, ChangePMCommand, PlaceReliefOrderCommand
from game.core.state_diff import BarTelemetry, RegionSummary, StateDiff
from game.economy.delivery_settlement import panel_text as _delivery_text
from game.economy.life_support_account import panel_text as _ls_text
from game.geo import region_edit
from game.space import supply_readiness as _supply
from game.ui.construction_press import ConstructionPressGuard
from game.ui.stale_input import ReplacedViewGate
from game.ui.panels import arcadia_tab as _arcadia_tab
from game.ui.panels.delivery_contract_dialog import DeliveryContractDialog
from game.ui.panels.life_support_strip import LifeSupportStrip
from game.ui.panels.region_edit_dialog import RenameRegionDialog, SplitRegionDialog, reason_text
from game.ui.wrap_fit import WrappedLabelFit


def _set_bar(bar: QProgressBar, label: QLabel, title: str, data: BarTelemetry, unit: str = "") -> None:
    sup, dem, d_r = data.supply, data.demand, data.deficit_ratio
    pct = 100 if dem <= 1e-6 else int(min(100.0, max(0.0, (sup / dem) * 100.0)))
    bar.setValue(pct)
    if d_r > 0.25:
        bar.setObjectName("AlertDanger")
    elif d_r > 0.05:
        bar.setObjectName("AlertWarn")
    else:
        bar.setObjectName("")
    bar.style().unpolish(bar)
    bar.style().polish(bar)
    stk_txt = f" | 비축 {data.stockpile:.0f}" if data.stockpile_max > 0.0 else ""
    label.setText(f"{title}: {sup:.0f}/{dem:.0f}{unit} (적자 {d_r*100:.0f}%{stk_txt})")


def foreign_site_reason(r: RegionSummary | None, player_country_id: int) -> str:
    """UI-ACC-R1 (A): why the building orders (expand +1, PM switch) cannot be given for this place, or "".
    The same rule as the engine's own check (game/core/engine.py: BuildModuleCommand -> UNAUTHORIZED_REGION,
    ChangePMCommand -> UNAUTHORIZED_FACILITY): only the country that governs the region. A place not yet explored is
    left as it was (its owner and buildings are not shown, so nothing is said about it)."""
    if r is None or r.hidden or int(r.owner_country_id) == int(player_country_id):
        return ""
    if int(r.owner_country_id) < 0:
        return "다스리는 나라가 없는 곳이라 증설·생산 방식 전환을 할 수 없습니다."
    who = f"{r.owner_tag}의" if r.owner_tag else "다른 나라의"
    return f"{who} 거점입니다: 증설·생산 방식 전환은 이곳을 다스리는 나라만 할 수 있습니다."


EFFICIENCY_COL_FLOOR = 100  # logical px: the least width Windows needed to show the two key figures of the cell


def building_efficiency_text(b) -> str:
    """UI-ACC-R1 (C): the "효율" cell. The facility's own efficiency (power, heat, throttle: the engine's
    bldg_efficiency) is not what it ran at when its market inputs were short: then both are shown. Nothing is
    recomputed by the engine; the actual rate is employment x efficiency x input fill, as stage 5 produces."""
    eff = f"{b.efficiency * 100:.0f}%"
    if (b.is_bankrupt or int(b.level) <= 0 or float(b.efficiency) <= 0.0  # not running at all: nothing to split
            or int(getattr(b, "inputs_needed", 0)) <= 0 or float(getattr(b, "input_ratio", 1.0)) >= 0.995):
        return eff
    # three short lines (R2): the default 99 px column cut "설비 100% · 실가동 0% (투입 부족)" after the first figure; each key
    # figure now has its own line, and the column grows to the longest line (see the table setup)
    return f"설비 {eff}\n실가동 {_actual_rate(b) * 100:.0f}%\n투입 부족"


def _actual_rate(b) -> float:
    return max(0.0, float(b.employment_ratio) * float(b.efficiency) * float(getattr(b, "input_ratio", 1.0)))


def building_efficiency_tip(b) -> str:
    lines = [f"설비 효율(전력·방열·가동 조절): {b.efficiency * 100:.0f}%", f"고용률: {b.employment_ratio * 100:.0f}%"]
    need = int(getattr(b, "inputs_needed", 0))
    if need > 0:
        lines.append(f"투입재 충족: {float(b.input_ratio) * 100:.0f}% (필요 {need}종 중 {int(b.inputs_received)}종 받음)")
    else:
        lines.append("시장 투입재: 없음")
    lines.append(f"이번 주 실가동(고용 × 설비 × 투입재): {_actual_rate(b) * 100:.0f}%")
    return "\n".join(lines)


def _region_label(r: RegionSummary) -> str:
    return f"[미탐사] {r.name}" if r.hidden else f"[{r.owner_tag}] {r.name}"


class _RegionTabs(QTabWidget):
    """Takes the height that is left. A wrapped text in a tab otherwise counts as the least height of all the tabs, and
    in a low window that was taken from the life-support strip above them."""

    def hasHeightForWidth(self) -> bool:
        return False


# ETS-M5B-1957-PROCUREMENT-GUARD-R2: a long note never gets less than this (logical px; a shorter one, what it needs)
BUILD_NOTE_MIN_H = 64


class _BuildNoteBox(QScrollArea):
    """The selected building's waiting expansions or procurement notice, as tall as the lines need while there is room;
    in a lower window it scrolls by itself, so that a long queue leaves the building table its rows."""

    def __init__(self, label: QLabel) -> None:
        super().__init__()
        self.setObjectName("BuildNoteScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(label)
        lay.addStretch(1)
        self.setWidget(inner)
        self._label = label
        self._fit = WrappedLabelFit(self, label)

    def fit(self) -> None:
        # The room asked for is measured without a scroll bar: a bar coming or going never changes it.
        self._label.setMinimumHeight(0)
        need = max(0, self._label.heightForWidth(max(1, self.contentsRect().width())))
        self.setMinimumHeight(min(need, max(BUILD_NOTE_MIN_H, 2 * self._label.fontMetrics().lineSpacing())))
        self.setMaximumHeight(need)
        self._fit.fit()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit()


class RegionInspectorPanel(QWidget):
    """Unified RegionNode Inspector sharing 5 tabs between Earth & Space nodes."""

    command_emitted = Signal(object)
    # The split dialog opened (dialog) or closed (None): the main window routes map clicks to it.
    split_dialog_changed = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None
        self._selected_region_id: int = 0
        # ETS-M5B-LOAD-CONSTRUCTION-R5: load generation of the game on screen (the window sets it) and the one the
        # upgrade button's press began on: a press begun on a game a successful load has since replaced never orders
        self._load_generation = 0
        # The inspector sees a StateDiff; the permanent uids and province lists come from a read-only
        # StateSnapshot that the main window supplies (never a SimState, never mutated here).
        self._snapshot_provider: Callable[[], object] | None = None
        self._province_namer: Callable[[int], str] | None = None
        self._edit_key: tuple | None = None
        self.split_dialog: SplitRegionDialog | None = None
        # JOSEON-BIND-01: a read-only state (1836 map only) shown instead of a game state: (state, country)
        self._readonly: tuple | None = None
        self.rename_dialog: RenameRegionDialog | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        # LABELS-01: the map shows country names only; the selected state's name is the title here. It is
        # the game's current name of that state (renames and splits included); no state, no title name.
        self._title_lbl = QLabel("")
        self._title_lbl.setObjectName("RegionTitle")
        self._title_lbl.setWordWrap(True)
        self._title_lbl.setStyleSheet("font-size: 15px; font-weight: bold;")
        root.addWidget(self._title_lbl)
        # SB-REVIEW-FIX-06: a play region opened from the era map names the era's own state separately
        # (e.g. 1957 Inner Mongolia for the play site the scenario calls Gansu); hidden otherwise.
        self._map_note_lbl = QLabel("")
        self._map_note_lbl.setObjectName("RegionMapNote")
        self._map_note_lbl.setWordWrap(True)
        self._map_note_lbl.setVisible(False)
        root.addWidget(self._map_note_lbl)
        self._map_note: tuple[int, str] | None = None

        header_row = QHBoxLayout()
        header_row.addWidget(QLabel("거점 선택:"))
        self._region_combo = QComboBox()
        self._region_combo.currentIndexChanged.connect(self._on_combo_changed)
        header_row.addWidget(self._region_combo, 1)
        root.addLayout(header_row)

        edit_row = QHBoxLayout()
        self._btn_split = QPushButton("주 분할")
        self._btn_split.clicked.connect(self.open_split_dialog)
        self._btn_rename = QPushButton("이름 변경")
        self._btn_rename.clicked.connect(self.open_rename_dialog)
        edit_row.addWidget(self._btn_split)
        edit_row.addWidget(self._btn_rename)
        root.addLayout(edit_row)
        self._edit_reason = QLabel("")
        self._edit_reason.setWordWrap(True)
        root.addWidget(self._edit_reason)

        # Space-only pinned telemetry: Power MW + 5 Life-Support bars
        self._space_strip = LifeSupportStrip([
            ("전력(MW)", "MW"),
            ("산소(O2)", "kg"),
            ("정제수(H2O)", "L"),
            ("방열(MWth)", "MWth"),
            ("거주 공간", "명"),
            ("방사선 차폐", "명"),
        ])
        self._ls_bars = self._space_strip.bars
        root.addWidget(self._space_strip)

        self._tabs = _RegionTabs()
        # Tab 0: Overview. ETS-M46-R2-23: only its body scrolls, and only vertically: a small window or 125 % scaling
        # reaches the last line; when everything fits, no scroll bar is shown. The label is sized again at once on
        # every text change (game/ui/wrap_fit.py). Title, tab buttons and the other tabs are not affected.
        ov_inner = QWidget()
        ov_l = QVBoxLayout(ov_inner)
        self._overview_lbl = QLabel("거점 정보 로딩 중...")
        self._overview_lbl.setObjectName("OverviewText")
        self._overview_lbl.setWordWrap(True)
        ov_l.addWidget(self._overview_lbl)
        # ETS-M5C-D04-SETTLEMENT-A: shown only while that opt-in setting is on and the player's own space base is selected
        self._btn_delivery = QPushButton("공급 계약 (시험)")
        self._btn_delivery.setObjectName("DeliveryContract")
        self._btn_delivery.clicked.connect(self.open_delivery_dialog)
        self._btn_delivery.setVisible(False)
        self.delivery_dialog: DeliveryContractDialog | None = None
        ov_l.addWidget(self._btn_delivery)
        ov_l.addStretch(1)
        ov_w = QScrollArea()
        ov_w.setObjectName("OverviewScroll")
        ov_w.setWidgetResizable(True)
        ov_w.setFrameShape(QFrame.Shape.NoFrame)
        ov_w.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        ov_w.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        ov_w.setWidget(ov_inner)
        self._overview_scroll = ov_w
        self._overview_fit = WrappedLabelFit(ov_w, self._overview_lbl)
        self._tabs.addTab(ov_w, "개요")

        # Tab 1: Buildings & PM
        b_w = QWidget()
        b_l = QVBoxLayout(b_w)
        self._bldg_table = QTableWidget(0, 6)
        self._bldg_table.setHorizontalHeaderLabels(["건물", "티어", "레벨", "PM", "효율", "순이익"])
        self._bldg_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # Whole rows are chosen with the arrow keys; the Tab key goes on to the note and the buttons below. Qt's default moves
        # it from cell to cell inside the table and never out of it.
        self._bldg_table.setTabKeyNavigation(False)
        # "효율": never cut (UI-ACC R3): width from the font metrics of its widest line, at least 100 logical px; narrow window: scroll
        self._bldg_fit = keep_columns_fitted(self._bldg_table, {4: EFFICIENCY_COL_FLOOR})
        b_l.addWidget(self._bldg_table, 3)

        self._build_note_lbl = QLabel("")  # the selected building's waiting expansion and what stops it
        self._build_note_lbl.setObjectName("BuildNote")
        self._build_note_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self._build_note_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._build_note_lbl.setWordWrap(True)
        self._build_note_box = _BuildNoteBox(self._build_note_lbl)
        self._build_note_box.setVisible(False)
        self._build_note, self._build_note_of = "", -1  # the note and the building the box shows
        b_l.addWidget(self._build_note_box, 2)
        self._bldg_table.verticalHeader().sectionResized.connect(self._keep_table_rows)
        self._bldg_table.horizontalHeader().geometriesChanged.connect(self._keep_table_rows)

        b_btns = QHBoxLayout()
        btn_up = QPushButton("증설 (+1 레벨)")
        btn_up.setObjectName("PrimaryAction")
        # R6: the load generation of the button's physical press, kept until release (moves never replace it)
        self._upgrade_guard = ConstructionPressGuard(btn_up, lambda: self._load_generation)
        btn_up.pressed.connect(self._on_upgrade_pressed)
        btn_up.clicked.connect(self._on_upgrade_building)
        btn_pm = QPushButton("PM 전환 (기본↔고급)")
        btn_pm.clicked.connect(self._on_toggle_pm)
        self._btn_upgrade, self._btn_pm = btn_up, btn_pm  # JOSEON-REVIEW-FIX-01: off for read-only states
        b_btns.addWidget(btn_up)
        b_btns.addWidget(btn_pm)
        # ETS-M43-C: shown only in the isolated 1836 farm pilot; the player switches one farm at a time
        self._btn_farm_pilot = QPushButton("집약 농법 전환/복귀 (시험)")
        self._btn_farm_pilot.setObjectName("FarmPilotPM")
        self._btn_farm_pilot.clicked.connect(self._on_farm_pilot_pm)
        self._btn_farm_pilot.setVisible(False)
        b_btns.addWidget(self._btn_farm_pilot)
        # ETS-M5C-CONSTRUCTION-VIEW-SAFETY-R1: input made on the building screen of a game that a load replaced
        self._gate = ReplacedViewGate(
            self, (self._bldg_table.viewport(), self._bldg_table, btn_up, btn_pm, self._btn_farm_pilot),
            lambda: None if self._diff is None else int(self._diff.timeline))
        self._bldg_table.itemSelectionChanged.connect(self._update_farm_pilot_btn)
        self._bldg_table.itemSelectionChanged.connect(self._update_build_note)
        b_l.addLayout(b_btns)
        # UI-ACC-R1 (A): why the expand / PM buttons are off on another country's site (shown only then)
        self._owner_reason = ""
        self._bldg_reason_lbl = QLabel("")
        self._bldg_reason_lbl.setObjectName("BuildingActionReason")
        self._bldg_reason_lbl.setWordWrap(True)
        self._bldg_reason_lbl.setVisible(False)
        b_l.addWidget(self._bldg_reason_lbl)
        self._tabs.addTab(b_w, "건물·PM")

        # Tab 2: Pops & SoL
        p_w = QWidget()
        p_l = QVBoxLayout(p_w)
        self._pop_table = QTableWidget(0, 5)
        self._pop_table.setHorizontalHeaderLabels(["직업", "인구", "SoL", "자산", "급진 비율"])
        p_l.addWidget(self._pop_table)
        self._tabs.addTab(p_w, "팝·SoL")

        # Tab 3: Local Goods
        lg_w = QWidget()
        lg_l = QVBoxLayout(lg_w)
        self._local_table = QTableWidget(0, 5)
        self._local_table.setHorizontalHeaderLabels(["지역 자원", "공급", "수요", "가격", "적자(%)"])
        lg_l.addWidget(self._local_table)
        self._tabs.addTab(lg_w, "지역재화")

        # Tab 4: Logistics
        log_w = QWidget()
        log_l = QVBoxLayout(log_w)
        self._log_table = QTableWidget(0, 5)
        self._log_table.setHorizontalHeaderLabels(["연결 구간", "Δv(km/s)", "회합(주)", "위상 할증", "점유율"])
        log_l.addWidget(self._log_table)
        self._tabs.addTab(log_w, "물류")

        # Tab 5 (ETS-M45-CIVIL-SLICE): relief procurement, shown only in the isolated 1836 relief pilot. The player
        # orders relief grain for the stricken region; refusals come back from the engine with the same reasons.
        # ETS-M45-CIVIL-SLICE-FIX P2: the current order and its reasons come first, above the order controls; past
        # orders are a separate history below them, and the whole tab scrolls vertically, so nothing is cut off.
        rel_inner = QWidget()
        rel_l = QVBoxLayout(rel_inner)
        self._relief_lbl = QLabel("")
        self._relief_lbl.setObjectName("ReliefStatus")
        self._relief_lbl.setWordWrap(True)
        rel_l.addWidget(self._relief_lbl)
        rel_form = QGridLayout()
        rel_form.addWidget(QLabel("발주량(곡물):"), 0, 0)
        self._relief_qty = QDoubleSpinBox()
        self._relief_qty.setObjectName("ReliefQty")
        self._relief_qty.setDecimals(0)
        self._relief_qty.setRange(1.0, 100000.0)
        self._relief_qty.setValue(3000.0)
        rel_form.addWidget(self._relief_qty, 0, 1)
        rel_form.addWidget(QLabel("주간 배급 용량 예약:"), 1, 0)
        self._relief_cap = QDoubleSpinBox()
        self._relief_cap.setObjectName("ReliefCapacity")
        self._relief_cap.setDecimals(0)
        self._relief_cap.setRange(1.0, 2000.0)
        self._relief_cap.setValue(1000.0)
        rel_form.addWidget(self._relief_cap, 1, 1)
        rel_l.addLayout(rel_form)
        rel_btns = QHBoxLayout()
        self._btn_relief_order = QPushButton("구호 곡물 발주 (시험)")
        self._btn_relief_order.setObjectName("ReliefOrder")
        self._btn_relief_order.clicked.connect(self._on_relief_order)
        self._btn_relief_cancel = QPushButton("진행 중 발주 취소")
        self._btn_relief_cancel.setObjectName("ReliefCancel")
        self._btn_relief_cancel.clicked.connect(self._on_relief_cancel)
        # ETS-M45-CIVIL-CLOSEOUT-R4: an input on a relief button (mouse press, Space key, click()/accessibility press)
        # records the screen it started on; the click that ends it acts only on that screen. A screen change while
        # it is held (another save loaded, a read-only view, another region, the open order gone) cancels it: the
        # button is let go and its release (also after leaving and re-entering the button) sends nothing.
        self._relief_press: dict[str, object] = {}
        self._relief_key_held: dict[str, bool] = {}
        self._relief_press_seq: dict[str, int] = {}
        self._relief_btn_kind = {self._btn_relief_order: "order", self._btn_relief_cancel: "cancel"}
        for btn, kind in self._relief_btn_kind.items():
            btn.installEventFilter(self)
            btn.pressed.connect(lambda k=kind: self._on_relief_pressed(k))
        rel_btns.addWidget(self._btn_relief_order)
        rel_btns.addWidget(self._btn_relief_cancel)
        rel_l.addLayout(rel_btns)
        self._relief_hist_lbl = QLabel("")
        self._relief_hist_lbl.setObjectName("ReliefHistory")
        self._relief_hist_lbl.setWordWrap(True)
        rel_l.addWidget(self._relief_hist_lbl)
        rel_l.addStretch(1)
        rel_w = QScrollArea()
        rel_w.setObjectName("ReliefScroll")
        rel_w.setWidgetResizable(True)
        rel_w.setFrameShape(QFrame.Shape.NoFrame)
        rel_w.setWidget(rel_inner)
        self._relief_scroll = rel_w
        # ETS-M46-R2-23: both wrapped texts (current order, history) are sized again at once on every change
        self._relief_fit = WrappedLabelFit(rel_w, self._relief_lbl, self._relief_hist_lbl)
        self._relief_tab_index = self._tabs.addTab(rel_w, "구호 조달(시험)")
        self._tabs.setTabVisible(self._relief_tab_index, False)

        # Tab 6 (ETS-M46-RESOURCE-DISCOVERY-R1): the deposits shown for the selected state (known at the start or found
        # by the yearly check), shown only in the isolated resource discovery pilot. Display only: nothing to order.
        res_inner = QWidget()
        res_l = QVBoxLayout(res_inner)
        self._resources_lbl = QLabel("")
        self._resources_lbl.setObjectName("ResourceDeposits")
        self._resources_lbl.setWordWrap(True)
        res_l.addWidget(self._resources_lbl)
        res_l.addStretch(1)
        res_w = QScrollArea()
        res_w.setObjectName("ResourceScroll")
        res_w.setWidgetResizable(True)
        res_w.setFrameShape(QFrame.Shape.NoFrame)
        res_w.setWidget(res_inner)
        self._resources_scroll = res_w
        # ETS-M46-R2-23 (#1): the label is sized again at once whenever its text or the tab's width changes
        self._resources_fit = WrappedLabelFit(res_w, self._resources_lbl)
        self._resources_tab_index = self._tabs.addTab(res_w, "자원(시험)")
        self._tabs.setTabVisible(self._resources_tab_index, False)

        # ETS-M5B-SHACKLETON-SUPPLY-R1 (opt-in, ETS_M5B_SUPPLY_PANEL=1): read-only supply readiness of the 2035
        # Shackleton base, shown only while that base is selected. OFF: the tab is never created.
        self._supply_tracker = _supply.SupplyTracker()
        self._supply_lbl: QLabel | None = None
        self._supply_fit: WrappedLabelFit | None = None
        self._supply_tab_index = -1
        if _supply.enabled():
            sup_inner = QWidget()
            sup_l = QVBoxLayout(sup_inner)
            self._supply_lbl = QLabel("")
            self._supply_lbl.setObjectName("SupplyStatus")
            self._supply_lbl.setWordWrap(True)
            sup_l.addWidget(self._supply_lbl)
            sup_l.addStretch(1)
            sup_w = QScrollArea()
            sup_w.setObjectName("SupplyScroll")
            sup_w.setWidgetResizable(True)
            sup_w.setFrameShape(QFrame.Shape.NoFrame)
            sup_w.setWidget(sup_inner)
            self._supply_fit = WrappedLabelFit(sup_w, self._supply_lbl)  # ETS-M46-R2-23: sized at once on change
            self._supply_tab_index = self._tabs.addTab(sup_w, _supply.TAB_TITLE)
            self._tabs.setTabVisible(self._supply_tab_index, False)

        self.arcadia_tab = _arcadia_tab.attach(self._tabs)  # ETS-M5B-ARCADIA-R1 (None = OFF: no tab)

        root.addWidget(self._tabs)

    def set_edit_context(
        self,
        snapshot_provider: Callable[[], object] | None,
        province_namer: Callable[[int], str] | None = None,
    ) -> None:
        """Where to read a StateSnapshot (uids, provinces) and how to name a province uid."""
        self._snapshot_provider = snapshot_provider
        self._province_namer = province_namer
        self._edit_key = None
        if self._diff is not None:
            self._refresh_edit_buttons()

    @property
    def split_enabled(self) -> bool:
        return self._btn_split.isEnabled()

    @property
    def rename_enabled(self) -> bool:
        return self._btn_rename.isEnabled()

    @property
    def edit_reason_text(self) -> str:
        return self._edit_reason.text()

    @property
    def split_tooltip(self) -> str:
        return self._btn_split.toolTip()

    def _snapshot(self):
        if self._snapshot_provider is None:
            return None
        try:
            return self._snapshot_provider()
        except Exception:
            return None

    def _edit_view(self):
        """ETS-M45-R6-UI: what the region edit checks read, from the completed screen (StateDiff.edit_facts: the same
        state as the shown regions), so selecting a region or opening an edit window never waits for a running week.
        A screen without them falls back to reading a StateSnapshot."""
        facts = getattr(self._diff, "edit_facts", None) if self._diff is not None else None
        return facts if facts is not None else self._snapshot()

    def _edit_timeline(self) -> int:
        """ETS-M45-R7-LOAD-BOUNDARY: the load generation of the shown screen (-1 when the screen has none): the edit
        windows put it into their commands, and the worker drops them after a successful load of another save."""
        facts = getattr(self._diff, "edit_facts", None) if self._diff is not None else None
        return int(getattr(facts, "timeline", -1)) if facts is not None else -1

    def _uid_of(self, r: RegionSummary) -> int | None:
        """The selected region's permanent uid from the completed screen (or, without it, from a snapshot)."""
        if int(r.region_uid) >= 0:
            return int(r.region_uid)
        snap = self._snapshot()
        return self._region_uid(snap, r.region_id) if snap is not None else None

    def _region_uid(self, snap, region_id: int) -> int | None:
        uids = getattr(snap, "region_uids", None)
        if uids is None or not (0 <= region_id < len(uids)):
            return None
        return int(uids[region_id])

    def _set_edit_state(self, split: tuple[bool, str], rename: tuple[bool, str]) -> None:
        self._btn_split.setEnabled(split[0])
        self._btn_split.setToolTip("" if split[0] else split[1])
        self._btn_rename.setEnabled(rename[0])
        self._btn_rename.setToolTip("" if rename[0] else rename[1])
        shown = []
        for ok, why in (split, rename):
            if not ok and why and why not in shown:
                shown.append(why)
        self._edit_reason.setText(" / ".join(shown))

    def _refresh_edit_buttons(self) -> None:
        if self._readonly is not None:
            why = "읽기 전용 지역은 편집할 수 없습니다."
            self._set_edit_state((False, why), (False, why))
            return
        r = self._get_selected()
        if r is None or self._diff is None:
            self._set_edit_state((False, ""), (False, ""))
            return
        player = int(self._diff.tick.player_country_id)
        key = (r.region_id, r.region_uid, r.owner_country_id, player, r.is_space, r.name, r.province_uids)
        if key == self._edit_key:
            return
        self._edit_key = key
        text = region_edit.REASON_TEXT_KO
        if r.is_space or r.node_type != 0:
            why = text[region_edit.NOT_LAND]
            self._set_edit_state((False, why), (False, why))
            return
        if r.owner_country_id != player:
            why = text[region_edit.NOT_OWNER]
            self._set_edit_state((False, why), (False, why))
            return
        snap = self._edit_view()
        uid = self._region_uid(snap, r.region_id) if snap is not None else None
        if uid is None:
            why = "주 편집에 필요한 상태를 읽을 수 없습니다."
            self._set_edit_state((False, why), (False, why))
            return
        results = []
        for fn in (region_edit.split_support, region_edit.rename_support):
            try:
                v = fn(snap, player, uid)
                results.append((bool(v.ok), "" if v.ok else reason_text(v.code, v.detail)))
            except NotImplementedError:
                results.append((False, "주 편집 기능이 아직 연결되지 않았습니다."))
        self._set_edit_state(results[0], results[1])

    def open_split_dialog(self) -> SplitRegionDialog | None:
        # ETS-M45-R6-UI: region uid and provinces come from the completed screen (the engine checks them again,
        # stale-selection included, when it applies the split); no read of the simulation state
        r = self._get_selected()
        if r is None or self._diff is None or not self._btn_split.isEnabled():
            return None
        uid = self._uid_of(r)
        if uid is None:
            return None
        if int(r.region_uid) >= 0:
            uids = [int(u) for u in r.province_uids]
        else:  # a screen without the region's provinces: read them from a snapshot
            snap = self._snapshot()
            if snap is None:
                return None
            pidx = np.flatnonzero(np.asarray(snap.province_region_id) == r.region_id)
            uids = [int(snap.province_uids[i]) for i in pidx]
        namer = self._province_namer or (lambda u: f"프로빈스 {u}")
        provinces = [(u, namer(u)) for u in uids]
        if self.split_dialog is not None:
            self.split_dialog.close()
        dlg = SplitRegionDialog(int(self._diff.tick.player_country_id), uid, r.name, provinces, self,
                                timeline=self._edit_timeline())
        dlg.command_ready.connect(self.command_emitted)
        dlg.finished.connect(self._on_split_dialog_finished)
        self.split_dialog = dlg
        self.split_dialog_changed.emit(dlg)
        dlg.show()
        return dlg

    def _delivery_view(self, r: RegionSummary | None):
        views = getattr(self._diff, "delivery", None) if self._diff is not None else None
        return views.get(r.region_id) if views and r is not None else None

    def open_delivery_dialog(self) -> DeliveryContractDialog | None:
        """ETS-M5C-D04-SETTLEMENT-A: sign or end a supply contract of the shown base; the engine checks everything again."""
        r = self._get_selected()
        v = self._delivery_view(r)
        if v is None or self._readonly is not None:
            return None
        if self.delivery_dialog is not None:
            self.delivery_dialog.close()
        dlg = DeliveryContractDialog(int(self._diff.tick.player_country_id), r.name, v, self,
                                     timeline=self._edit_timeline())
        dlg.command_ready.connect(self.command_emitted)
        dlg.finished.connect(lambda _res, d=dlg: self._on_delivery_dialog_finished(d))
        self.delivery_dialog = dlg
        dlg.show()
        return dlg

    def _on_delivery_dialog_finished(self, dlg) -> None:
        if self.delivery_dialog is dlg:
            self.delivery_dialog = None

    def _refresh_delivery_dialog(self) -> None:
        """Each new screen: give the open window its base's new facts, or close it when the base is gone or a save was loaded."""
        dlg = self.delivery_dialog
        if dlg is None:
            return
        views = getattr(self._diff, "delivery", None) or {}
        v = next((v for v in views.values() if v.region_uid == dlg.region_uid), None)
        if v is None or dlg._timeline != self._edit_timeline():
            dlg.cancel_for_load()
        else:
            dlg.update_view(v)

    def _on_split_dialog_finished(self, _result: int) -> None:
        self.split_dialog = None
        self._edit_key = None
        self.split_dialog_changed.emit(None)

    def open_rename_dialog(self) -> RenameRegionDialog | None:
        # ETS-M45-R6-UI: region uid and the name the player sees come from the completed screen (the engine checks
        # player, region, owner and that name again when it applies the rename); no read of the simulation state
        r = self._get_selected()
        if r is None or self._diff is None or not self._btn_rename.isEnabled():
            return None
        uid = self._uid_of(r)
        if uid is None:
            return None
        dlg = RenameRegionDialog(int(self._diff.tick.player_country_id), uid, r.name, self,
                                 timeline=self._edit_timeline())
        dlg.command_ready.connect(self.command_emitted)
        dlg.finished.connect(lambda _res: setattr(self, "rename_dialog", None))
        self.rename_dialog = dlg
        dlg.show()
        return dlg

    @property
    def selected_region_id(self) -> int:
        return self._selected_region_id

    @property
    def space_strip_visible(self) -> bool:
        return self._space_strip.isVisible()

    # ------------------------------------------------------------------ JOSEON-BIND-01 read-only states
    def show_readonly_state(self, state, country) -> None:
        """Show a read-only state (game.geo.readonly_polities.ReadonlyState + ReadonlyCountry): its name,
        country and size only. It has no population, buildings, goods or logistics in this game."""
        self._readonly = (state, country)
        self._region_combo.blockSignals(True)
        self._region_combo.setCurrentIndex(-1)
        self._region_combo.blockSignals(False)
        self._render_readonly()

    def show_map_detail(self, detail) -> None:
        """SB-05: a map-only detail (a historical state, a status area or a water body of the shown era):
        detail has region_uid, kind ("state" | "area" | "water"), title and lines; nothing can be edited."""
        self._readonly = (detail, None)
        self._region_combo.blockSignals(True)
        self._region_combo.setCurrentIndex(-1)
        self._region_combo.blockSignals(False)
        self._render_readonly()

    @property
    def map_detail(self):
        """The shown map-only detail (None when a game or read-only state is shown)."""
        return self._readonly[0] if self._readonly is not None and self._readonly[1] is None else None

    @property
    def readonly_state_uid(self) -> int:
        return -1 if self._readonly is None else int(self._readonly[0].region_uid)

    def map_note_text(self) -> str:
        """SB-REVIEW-FIX-06: the era-state line shown under a play region's title ("" when none)."""
        return self._map_note_lbl.text()

    def _render_readonly(self) -> None:
        self._map_note_lbl.setText("")
        self._map_note_lbl.setVisible(False)
        self._btn_delivery.setVisible(False)
        state, country = self._readonly
        why = "읽기 전용 지역은 편집할 수 없습니다."
        self._edit_key = None
        self._set_edit_state((False, why), (False, why))
        # ETS-M46 R2: a read-only historical state shows its shown deposits by its permanent UID (no water body)
        ro_uid = -1 if getattr(state, "kind", "state") == "water" else int(state.region_uid)
        self._render_resources(-1, state_uid=ro_uid)
        self._set_building_actions(False, why)
        self._owner_reason = ""
        self._bldg_reason_lbl.setVisible(False)
        self._set_relief_actions(False, why)  # ETS-M45-CIVIL-CLOSEOUT-R2: neither order nor cancel from a read-only view
        self._release_stale_relief_press()
        self._space_strip.setVisible(False)
        if self._supply_tab_index >= 0:
            self._tabs.setTabVisible(self._supply_tab_index, False)
        if self.arcadia_tab is not None:
            self.arcadia_tab.hide_tab()
        if country is None:  # SB-05 map-only detail
            self._title_lbl.setText(state.title)
            self._set_overview_text("<br>".join(state.lines))
            for table in (self._bldg_table, self._pop_table, self._local_table, self._log_table):
                table.setRowCount(0)
            self._update_build_note()
            self._tabs.setCurrentIndex(0)
            return
        self._title_lbl.setText(f"{state.name} [{country.tag}]")
        self._set_overview_text(
            f"<b>{state.name}</b><br>"
            f"소속: {country.name} ({country.tag})<br>"
            f"프로빈스 {state.pieces:,}개 | 면적 {state.area_km2:,.0f} km²<br>"
            "읽기 전용 지역: 인구·산업·재정 자료가 아직 없어 경제 계산에 들어가지 않습니다."
        )
        for table in (self._bldg_table, self._pop_table, self._local_table, self._log_table):
            table.setRowCount(0)
        self._update_build_note()
        self._tabs.setCurrentIndex(0)

    def _set_building_actions(self, enabled: bool, why: str = "") -> None:
        for b in (self._btn_upgrade, self._btn_pm):
            b.setEnabled(enabled)
            b.setToolTip("" if enabled else why)
        self._btn_farm_pilot.setEnabled(enabled)
        if not enabled:
            self._btn_farm_pilot.setToolTip(why)

    def _apply_owner_rule(self, r: RegionSummary) -> None:
        """UI-ACC-R1 (A): another country's (or nobody's) explored site: the expand and PM buttons are off with the
        reason, as the engine would refuse both orders next week. The isolated 1836 farm pilot button keeps its own
        rule (the engine answers there with a reason)."""
        why = foreign_site_reason(r, int(self._diff.tick.player_country_id)) if self._diff is not None else ""
        if why:
            for b in (self._btn_upgrade, self._btn_pm):
                b.setEnabled(False)
                b.setToolTip(why)
        self._owner_reason = why
        self._bldg_reason_lbl.setText(why)
        self._bldg_reason_lbl.setVisible(bool(why))

    def building_actions_reason(self) -> str:
        """Why the expand and PM buttons are off on the shown site ("" when they are on), for checks."""
        return self._owner_reason

    def _player_may_build(self, r: RegionSummary | None) -> bool:
        """Also checked when the handler is reached directly (not through the button): no order the engine is
        certain to refuse as unauthorised is sent."""
        return self._diff is not None and not foreign_site_reason(r, int(self._diff.tick.player_country_id))

    def _set_relief_actions(self, enabled: bool, why: str = "") -> None:
        """ETS-M45-CIVIL-CLOSEOUT-R2: the relief order and cancel buttons follow the same read-only rule as the other
        region actions (a read-only state or map detail is not the player's playing screen). On the playing screen
        the order button is enabled (the engine judges and explains a refusal) and cancel is enabled only while an
        order can be cancelled (_render_relief)."""
        self._btn_relief_order.setEnabled(enabled)
        self._btn_relief_order.setToolTip("" if enabled else why)
        if not enabled:
            self._btn_relief_cancel.setEnabled(False)
            self._btn_relief_cancel.setToolTip(why)

    @property
    def relief_actions_enabled(self) -> tuple[bool, bool]:
        """(order, cancel) button states, for checks."""
        return self._btn_relief_order.isEnabled(), self._btn_relief_cancel.isEnabled()

    @property
    def building_actions_enabled(self) -> bool:
        return self._btn_upgrade.isEnabled() and self._btn_pm.isEnabled()

    def clear_readonly(self) -> None:
        """JOSEON-REVIEW-FIX-01: drop a shown read-only state (e.g. after a save of another game was loaded)
        and show the current game's selected state again."""
        if self._readonly is None:
            return
        self._readonly = None
        self.set_selected_region(self._selected_region_id)
        if self._diff is None:
            self._title_lbl.setText("")
            self._set_overview_text("")
            self._set_building_actions(True)

    def set_selected_region(self, region_id: int, map_note: str = "") -> None:
        self._readonly = None
        self._selected_region_id = int(region_id)
        self._map_note = (int(region_id), map_note) if map_note else None
        for i in range(self._region_combo.count()):
            if int(self._region_combo.itemData(i)) == self._selected_region_id:
                self._region_combo.blockSignals(True)
                self._region_combo.setCurrentIndex(i)
                self._region_combo.blockSignals(False)
                break
        if self._diff is not None:
            self._render_region()

    def _on_combo_changed(self, idx: int) -> None:
        if idx >= 0:
            self._readonly = None
            self._map_note = None
            self._selected_region_id = int(self._region_combo.itemData(idx))
            if self._diff is not None:
                self._render_region()

    def update_state(self, diff: StateDiff) -> None:
        if self._gate.refuses(diff.timeline):
            return  # M5C: a screen of a game that a load has since replaced
        self._diff = diff
        self._refresh_delivery_dialog()
        if self._supply_tab_index >= 0:  # every week, whichever region is shown: the readings need consecutive weeks
            self._supply_tracker.ingest(getattr(diff, "supply", None))
        if self._region_combo.count() != len(diff.regions):
            self._region_combo.blockSignals(True)
            self._region_combo.clear()
            for r in diff.regions:
                tag = _region_label(r)
                self._region_combo.addItem(tag, r.region_id)
            self._region_combo.blockSignals(False)
            if self._readonly is None:
                self.set_selected_region(self._selected_region_id)
        else:  # a rename or an ownership change keeps the count: refresh the labels
            for i, r in enumerate(diff.regions):
                tag = _region_label(r)
                if self._region_combo.itemText(i) != tag:
                    self._region_combo.setItemText(i, tag)
        self._render_region()
        self._gate.arrived()

    def _get_selected(self) -> RegionSummary | None:
        if self._diff is None:
            return None
        for r in self._diff.regions:
            if r.region_id == self._selected_region_id:
                return r
        return self._diff.regions[0] if self._diff.regions else None

    def title_text(self) -> str:
        return self._title_lbl.text()

    def _render_region(self) -> None:
        if self._readonly is not None:  # weekly updates keep a shown read-only state
            self._render_readonly()
            return
        r = self._get_selected()
        note = self._map_note[1] if self._map_note is not None and r is not None and self._map_note[0] == r.region_id else ""
        self._map_note_lbl.setText(note)
        self._map_note_lbl.setVisible(bool(note))
        delivery = self._delivery_view(r)
        self._btn_delivery.setVisible(delivery is not None)
        if r is None or self._diff is None:
            self._title_lbl.setText("")
            self._owner_reason = ""
            self._bldg_reason_lbl.setVisible(False)
            return
        self._title_lbl.setText(f"{r.name} [{'미탐사' if r.hidden else r.owner_tag}]" if r.name else "")
        self._refresh_edit_buttons()
        self._set_building_actions(True)
        self._apply_owner_rule(r)

        known_site = r.is_space and not r.hidden
        self._space_strip.setVisible(known_site)
        if known_site:
            bars = (r.power, r.oxygen, r.water, r.thermal, r.habitation, r.shielding)
            for (lbl, bar, title, unit), data in zip(self._ls_bars, bars):
                _set_bar(bar, lbl, title, data, unit)

        explored_txt = "탐사 완료" if r.explored else "미탐사 (우주국 탐사선 필요)"
        # ETS-M5B-POWER-RULES-R1: one short line while the opt-in power rules are on; nothing at all when they are off
        rules = f"<b>{self._diff.power_rules}</b><br>" if self._diff.power_rules else ""
        # ETS-M4-POWER-OUTAGE-CAUSE-R1: which support plant ran short last week and why; nothing when all of them ran
        causes = "".join(f"<br>⚠ {html.escape(line)}" for line in r.support_causes)
        if r.hidden:  # nothing but the place itself is known
            # through the same helper as every other overview text, so the label is sized for this shorter text
            # (game/ui/wrap_fit.py); the full text below is never set for such a site, not even for a moment
            self._set_overview_text(
                f"<b>{r.name}</b> ({r.code})<br>{rules}상태: {explored_txt}<br>"
                f"중력: {r.gravity_g:.2f} G | 방사선: {r.radiation:.2f} mSv/wk | 위도: {r.latitude_deg:+.1f}°<br>"
                "소속, 인구, 시설, 생명유지, 재고: 탐사 전에는 알 수 없음"
            )
        else:
            self._set_overview_text(
                f"<b>{r.name}</b> ({r.code})<br>{rules}"
                f"소속: {r.owner_tag} | 상태: {explored_txt}<br>"
                f"중력: {r.gravity_g:.2f} G | 방사선: {r.radiation:.2f} mSv/wk | 위도: {r.latitude_deg:+.1f}° (발사 배율 {r.launch_mult:.2f}x)<br>"
                f"인구: {r.total_pop:,}명 | 평균 SoL: {r.avg_sol:.2f} | 주간 사망: {r.weekly_deaths}명<br>"
                f"시장 접근성(marketAccess): {r.market_access*100:.1f}% | 혼란도: {r.turmoil*100:.1f}%{causes}"
                + (f"<br><br>{_ls_text(ls)}" if (ls := self._diff.life_support.get(r.region_id)) is not None else "")
                + (f"<br><br>{_delivery_text(delivery)}" if delivery is not None else "")
            )

        # Buildings table
        self._bldg_table.setRowCount(len(r.buildings))
        for row, b in enumerate(r.buildings):
            pm_txt = "고급" if b.active_pm == 1 else ("집약(시험)" if b.pilot_pm == "intensive" else "기본")
            items = (
                QTableWidgetItem(b.name),
                QTableWidgetItem(f"T{b.tier}"),
                QTableWidgetItem(str(b.level)),
                QTableWidgetItem(pm_txt),
                QTableWidgetItem(building_efficiency_text(b)),
                QTableWidgetItem(f"${b.profit:,.0f}"),
            )
            items[4].setToolTip(building_efficiency_tip(b))
            items[0].setData(256, b)
            for col, it in enumerate(items):
                self._bldg_table.setItem(row, col, it)
        self._bldg_fit.refit()  # widths and row heights from the font metrics, after the cells are filled
        self._update_farm_pilot_btn()
        self._update_build_note()

        # Pops table
        self._pop_table.setRowCount(len(r.pops))
        for row, p in enumerate(r.pops):
            vals = (
                p.profession if p.group is None else f"{p.group[0]} {p.profession}",
                f"{p.size:,}",
                f"{p.sol:.2f}",
                f"{p.wealth:.2f}",
                f"{p.radical_ratio*100:.1f}%",
            )
            for col, v in enumerate(vals):
                self._pop_table.setItem(row, col, QTableWidgetItem(v))
            if p.group is not None:
                self._pop_table.item(row, 0).setToolTip(p.group[1])

        # Local goods table
        self._local_table.setRowCount(len(r.local_goods))
        for row, lg in enumerate(r.local_goods):
            # UI-ACC-R1 (B): nobody orders it this week: the row's demand and shortage are an earlier week's
            idle = getattr(lg, "no_current_demand", False)
            vals = (
                lg.name,
                f"{lg.supply:.1f}",
                "수요 없음" if idle else f"{lg.demand:.1f}",
                f"${lg.price:.1f}",
                "—" if idle else f"{lg.deficit_ratio*100:.1f}%",
            )
            for col, v in enumerate(vals):
                self._local_table.setItem(row, col, QTableWidgetItem(v))

        self._render_relief(r)
        self._render_resources(r.region_id)
        self._render_supply(r)
        if self.arcadia_tab is not None:
            self.arcadia_tab.render(None if r.hidden else self._diff, r.code)

        # Connected logistics edges
        rel_edges = [
            e for e in self._diff.markets.edges
            if e.from_region == r.region_id or e.to_region == r.region_id
        ]
        self._log_table.setRowCount(len(rel_edges))
        for row, e in enumerate(rel_edges):
            vals = (
                f"{e.from_name} ↔ {e.to_name}",
                f"{e.delta_v:.1f}",
                str(e.synodic_weeks),
                f"{e.phase_penalty*100:.0f}%",
                f"{e.utilization*100:.0f}%",
            )
            for col, v in enumerate(vals):
                self._log_table.setItem(row, col, QTableWidgetItem(v))

    def _selected_building(self):
        """The building the actions apply to, or None: never for a read-only state, an empty table or the screen of a game
        that a load has since replaced (M5C)."""
        if self._readonly is not None or not self._gate.shows_the_running_game():
            return None, None
        r = self._get_selected()
        if r is None:
            return None, None
        row = self._bldg_table.currentRow()
        if row < 0 and r.buildings:
            row = 0
        item = self._bldg_table.item(row, 0) if row >= 0 else None
        b = item.data(256) if item is not None else None
        return (r, b) if b is not None else (None, None)

    def set_load_generation(self, generation: int) -> None:
        """R5: a successful load replaced the game on screen: a press of the upgrade button still held from the old
        game is cancelled (its release clicks nothing), and the generation is checked again on click.
        R6: it stays cancelled until released, even if the mouse moves off and back onto the button.
        M5C: until the loaded game's own screen arrives and is drawn, the building screen still shown orders nothing."""
        if int(generation) != self._load_generation:
            self._gate.expect(generation)
        self._load_generation = int(generation)
        self._upgrade_guard.cancel_held_press()
        if self.delivery_dialog is not None and self.delivery_dialog._timeline != int(generation):
            self.delivery_dialog.cancel_for_load()  # the contract window of the replaced game, before the new screen comes

    def _on_upgrade_pressed(self) -> None:
        # Space key or click(): the generation shown now. A mouse press keeps its press event's generation (R6)
        self._upgrade_guard.on_pressed()

    def _on_upgrade_building(self) -> None:
        press_gen = self._upgrade_guard.take()
        gen = self._load_generation if press_gen is None else int(press_gen)
        if gen != self._load_generation:
            return  # R5: pressed on the game before a successful load, released on the loaded one: no order
        r, b = self._selected_building()
        if b is None or not self._player_may_build(r):
            return
        self.command_emitted.emit(
            BuildModuleCommand(
                country_id=self._diff.tick.player_country_id,
                site_id=r.region_id,
                module_type_id=b.key,
                priority_slot=1,
                timeline=gen,  # (R4: the worker also drops it if a load lands before the next week)
            )
        )

    # ------------------------------------------------------------------ ETS-M5B supply readiness (opt-in, read-only)
    def supply_tab_visible(self) -> bool:
        return self._supply_tab_index >= 0 and self._tabs.isTabVisible(self._supply_tab_index)

    def supply_text(self) -> str:
        return self._supply_lbl.text() if self._supply_lbl is not None else ""

    def show_supply_tab(self) -> bool:
        """Bring the supply tab to the front (False when it is not shown)."""
        if not self.supply_tab_visible():
            return False
        self._tabs.setCurrentIndex(self._supply_tab_index)
        return True

    def _render_supply(self, r: RegionSummary) -> None:
        if self._supply_tab_index < 0:
            return
        v = getattr(self._diff, "supply", None) if self._diff is not None else None
        # only on the base itself (internal code + the game's start year), an error view included; never elsewhere
        show = (v is not None and not r.hidden and _supply.is_base_summary(r.code, v.start_year)
                and (bool(v.error) or r.region_id == v.region_id))
        self._tabs.setTabVisible(self._supply_tab_index, show)
        if not show:
            self._supply_lbl.setText("")
            self._supply_fit.fit()
            return
        statuses = () if v.error else _supply.readiness(v, self._supply_tracker)
        self._supply_lbl.setText(_supply.panel_html(v, statuses))
        self._supply_fit.fit()

    # ------------------------------------------------------------------ ETS-M45 relief procurement (pilot only)
    def relief_tab_visible(self) -> bool:
        return self._tabs.isTabVisible(self._relief_tab_index)

    def relief_text(self) -> str:
        """The relief tab's whole text: current status and order first, then the past-order history."""
        return self._relief_lbl.text() + "<br>" + self._relief_hist_lbl.text()

    def relief_current_text(self) -> str:
        return self._relief_lbl.text()

    def relief_history_text(self) -> str:
        return self._relief_hist_lbl.text()

    # ------------------------------------------------------------------ overview text (ETS-M46-R2-23: scrolls)
    def overview_text(self) -> str:
        return self._overview_lbl.text()

    def _set_overview_text(self, text: str) -> None:
        self._overview_lbl.setText(text)
        self._overview_fit.fit()

    # ------------------------------------------------------------------ ETS-M46 resource discovery (pilot only)
    def resources_tab_visible(self) -> bool:
        return self._tabs.isTabVisible(self._resources_tab_index)

    def resources_text(self) -> str:
        return self._resources_lbl.text()

    def _render_resources(self, region_id: int, state_uid: int = -1) -> None:
        from game.history.resource_discovery import line_text

        v = getattr(self._diff, "resources", None) if self._diff is not None else None
        self._tabs.setTabVisible(self._resources_tab_index, v is not None)
        if v is None:
            return
        head = (f"{v.data_label}<br>연 1회 발견 판정: {v.judged_through_year}년까지 끝남 (게임 고정 52주 연도)<br>"
                "표시만 합니다: 알려졌거나 발견된 자원에 새 시설·재고·생산은 생기지 않습니다.")
        lines = v.lines(region_id) if region_id >= 0 else v.state_lines(state_uid) if state_uid > 0 else ()
        if region_id < 0 and state_uid > 0:
            head += "<br>읽기 전용 역사 주: 시장·소유·인력·시설 계산에 들어가지 않습니다."
        body = "<br>".join(line_text(ln) for ln in lines) if lines else "이 주에 표시할 자원이 없습니다."
        self._resources_lbl.setText(head + "<br><br>" + body)
        self._resources_fit.fit()

    def _render_relief(self, r: RegionSummary) -> None:
        v = getattr(self._diff, "relief", None) if self._diff is not None else None
        self._tabs.setTabVisible(self._relief_tab_index, v is not None)
        if v is None:
            self._release_stale_relief_press()
            return
        self._relief_qty.setMaximum(max(1.0, float(v.max_order_qty)))
        self._relief_cap.setMaximum(max(1.0, float(v.max_service_capacity)))
        self._relief_lbl.setText(relief_status_text(v, r.region_id, self._diff.tick.week))
        self._relief_hist_lbl.setText(relief_history_text(v))
        self._relief_fit.fit()
        self._set_relief_actions(True)  # the playing screen (a read-only view never reaches here)
        open_o = next((o for o in v.orders if o.status == "open" and o.dispatch_open), None)
        self._btn_relief_cancel.setEnabled(open_o is not None)
        self._btn_relief_cancel.setToolTip("" if open_o is not None else "취소할 수 있는 진행 중 발주가 없습니다")
        self._release_stale_relief_press()

    _NO_PRESS = object()

    def _relief_context(self, kind: str):
        """ETS-M45-CIVIL-CLOSEOUT-R4: what a relief button acts on in the screen shown now: the game's load generation,
        the selected region and, for cancel, the open order. None = nothing can be sent (no relief view, read-only)."""
        v = getattr(self._diff, "relief", None) if self._diff is not None else None
        if v is None or self._readonly is not None:
            return None
        r = self._get_selected()
        if r is None:
            return None
        if kind == "order":
            return int(v.timeline), int(r.region_id)
        open_o = next((o for o in v.orders if o.status == "open" and o.dispatch_open), None)
        return int(v.timeline), int(r.region_id), (int(open_o.order_id) if open_o is not None else None)

    _PRESS_KEYS = (Qt.Key.Key_Space, Qt.Key.Key_Select)

    def eventFilter(self, obj, event):  # noqa: N802 (Qt API)
        """ETS-M45-CIVIL-CLOSEOUT-R4: the real start and end of a mouse or key input on a relief button. Seen before
        the button handles the event, so a new press always records the screen shown now; the end is forgotten
        right after the button's own handling (its click, if any, has used it by then)."""
        kind = self._relief_btn_kind.get(obj) if hasattr(self, "_relief_btn_kind") else None
        if kind is not None:
            t = event.type()
            if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) \
                    and event.button() == Qt.MouseButton.LeftButton:
                self._record_relief_press(kind)
            elif t == QEvent.Type.KeyPress and event.key() in self._PRESS_KEYS and not event.isAutoRepeat():
                self._record_relief_press(kind)
                self._relief_key_held[kind] = True
            elif (t == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton) or (
                    t == QEvent.Type.KeyRelease and event.key() in self._PRESS_KEYS and not event.isAutoRepeat()):
                if t == QEvent.Type.KeyRelease:
                    self._relief_key_held[kind] = False
                seq = self._relief_press_seq.get(kind, 0)
                QTimer.singleShot(0, lambda k=kind, n=seq: self._forget_relief_press(k, n))
            elif t == QEvent.Type.FocusOut:
                self._relief_key_held[kind] = False
        return super().eventFilter(obj, event)

    def _record_relief_press(self, kind: str) -> None:
        self._relief_press_seq[kind] = self._relief_press_seq.get(kind, 0) + 1
        self._relief_press[kind] = self._relief_context(kind)

    def _forget_relief_press(self, kind: str, seq: int) -> None:
        if self._relief_press_seq.get(kind, 0) == seq:  # not a newer press made in the meantime
            self._relief_press.pop(kind, None)

    def _on_relief_pressed(self, kind: str) -> None:
        """The button's pressed signal. During a held mouse or key input it only repeats (the pointer re-entered the
        button): the record made at the real press stays. Otherwise (click(), the accessibility "Press" action) it
        starts a new input on the screen shown now."""
        held = bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton) or self._relief_key_held.get(kind, False)
        if held:
            self._relief_press.setdefault(kind, None)  # no record of its start: never acts
            return
        self._record_relief_press(kind)

    def _press_still_valid(self, kind: str) -> bool:
        """The click acts only on the screen its press was made on (consumed here). A click with no recorded press
        (a direct call) is judged on the screen shown now, as before."""
        pressed = self._relief_press.pop(kind, self._NO_PRESS)
        if pressed is self._NO_PRESS:
            return True
        return pressed is not None and pressed == self._relief_context(kind)

    def _release_stale_relief_press(self) -> None:
        """An input whose screen changed is cancelled for good (even if the same screen comes back before the
        release): the button is let go and the record can never match, so only a new press acts."""
        for kind, btn in (("order", self._btn_relief_order), ("cancel", self._btn_relief_cancel)):
            pressed = self._relief_press.get(kind, self._NO_PRESS)
            if pressed is self._NO_PRESS or pressed is None or pressed == self._relief_context(kind):
                continue
            self._relief_press[kind] = None
            if btn.isDown():
                btn.setDown(False)

    def _on_relief_order(self) -> None:
        if not self._press_still_valid("order"):
            return  # ETS-M45-CIVIL-CLOSEOUT-R4: pressed on another screen (e.g. before a load): nothing is sent
        r = self._get_selected()
        if r is None or self._diff is None or getattr(self._diff, "relief", None) is None or self._readonly is not None:
            return
        # Every check (authority, jurisdiction, disaster, open order, budget) is the engine's; a refusal comes back
        # with its reason in the status bar.
        # ETS-M45-CIVIL-CLOSEOUT-R3: the click carries the load generation of the game this screen shows; the worker
        # drops it if another save was loaded before the next tick
        self.command_emitted.emit(PlaceReliefOrderCommand(
            country_id=self._diff.tick.player_country_id, region_id=r.region_id,
            qty=float(self._relief_qty.value()), capacity=float(self._relief_cap.value()),
            timeline=int(self._diff.relief.timeline)))

    def _on_relief_cancel(self) -> None:
        if not self._press_still_valid("cancel"):
            return  # ETS-M45-CIVIL-CLOSEOUT-R4: pressed on another screen (e.g. before a load): nothing is sent
        v = getattr(self._diff, "relief", None) if self._diff is not None else None
        if v is None or self._readonly is not None:
            # ETS-M45-CIVIL-CLOSEOUT-R2: the same read-only rule as a new order — a click that arrives after the view
            # turned read-only (a queued or late click) sends nothing
            return
        open_o = next((o for o in v.orders if o.status == "open" and o.dispatch_open), None)
        if open_o is None:
            return
        self.command_emitted.emit(CancelReliefOrderCommand(country_id=self._diff.tick.player_country_id,
                                                           order_id=open_o.order_id, timeline=int(v.timeline)))

    def build_note_text(self) -> str:
        """The note without the building's name that the box puts before it."""
        return self._build_note

    def build_note_shown(self) -> bool:
        return not self._build_note_box.isHidden()

    def build_note_scroll(self) -> QScrollArea:
        return self._build_note_box

    def build_note_fit(self) -> WrappedLabelFit:
        return self._build_note_box._fit

    def _update_build_note(self) -> None:
        _r, b = self._selected_building()
        text = self._build_note = b.build_note if b is not None else ""
        self._build_note_lbl.setText(f"{b.name}: {text}" if text else "")
        box = self._build_note_box
        box.setVisible(bool(text))
        self._keep_table_rows()
        box.fit()
        shown = b.bldg_id if text else -1
        if shown != self._build_note_of:  # another building starts at its first line; a weekly update stays where it is
            self._build_note_of = shown
            box.verticalScrollBar().setValue(0)

    def _keep_table_rows(self, *_section) -> None:
        """Beside the box the table keeps its header, three rows (its tallest: a cell may have three lines) and its
        horizontal scroll bar. Again whenever the rows or the header change height (column_fit, font, style)."""
        table = self._bldg_table
        if self._build_note_box.isHidden():
            table.setMinimumHeight(0)
            return
        rows = sorted((table.rowHeight(r) for r in range(table.rowCount())), reverse=True)[:3]
        rows += [table.verticalHeader().defaultSectionSize()] * (3 - len(rows))
        table.setMinimumHeight(sum(rows) + table.horizontalHeader().sizeHint().height()
                               + table.horizontalScrollBar().sizeHint().height() + 2 * table.frameWidth())

    def _update_farm_pilot_btn(self) -> None:
        """ETS-M43-C: visible only in the pilot; the tooltip says what the click does or why it is refused."""
        on = self._diff is not None and getattr(self._diff, "farm_pilot", None) is not None
        self._btn_farm_pilot.setVisible(on)
        if not on or not self._btn_farm_pilot.isEnabled():
            return
        _r, b = self._selected_building()
        if b is None or not b.pilot_pm:
            self._btn_farm_pilot.setToolTip("프로이센의 기존 농장을 고르세요")
        elif b.pilot_lock:
            self._btn_farm_pilot.setToolTip(f"바꿀 수 없음: {b.pilot_lock}")
        else:
            self._btn_farm_pilot.setToolTip("전통 농법으로 되돌립니다" if b.pilot_pm == "intensive"
                                            else "집약 농법: 농기구를 사서 쓰고 곡물을 더 거둡니다(임시 시험 계수)")

    def _on_farm_pilot_pm(self) -> None:
        _r, b = self._selected_building()
        if b is None or self._diff is None or getattr(self._diff, "farm_pilot", None) is None:
            return
        from game.economy.farm_pilot import PM_INTENSIVE, PM_TRADITIONAL

        # Refusals (not researched, another country's farm, ...) come back from the engine with a reason.
        self.command_emitted.emit(
            ChangePMCommand(
                country_id=self._diff.tick.player_country_id,
                facility_id=b.bldg_id,
                target_pm_id=PM_TRADITIONAL if b.pilot_pm == "intensive" else PM_INTENSIVE,
            )
        )

    def _on_toggle_pm(self) -> None:
        r, b = self._selected_building()
        if b is None or not self._player_may_build(r):
            return
        target_pm = "pm.basic" if b.active_pm == 1 else "pm.advanced"
        self.command_emitted.emit(
            ChangePMCommand(
                country_id=self._diff.tick.player_country_id,
                facility_id=b.bldg_id,
                target_pm_id=target_pm,
            )
        )


def _relief_tolerance() -> float:
    from game.economy.relief_pilot import PROTECT_TOLERANCE

    return float(PROTECT_TOLERANCE)


def _relief_order_lines(o) -> list[str]:
    """ETS-M45: one order's ledger lines (the engine's own records)."""
    from game.economy.relief_pilot import why_text

    state = "진행 중" if o.status == "open" else "종료"
    ship = "출고 중" if o.dispatch_open else f"출고 종료({why_text(o.close_reason)})"
    lines = [
        f"<b>발주 {o.order_id}</b> [{state}, {ship}] 발주 {o.qty:,.0f} · 출고 {o.dispatched:,.0f} · "
        f"운송 중 {o.in_transit:,.0f} · 도착 {o.delivered:,.0f} · 미인도(손실) {o.lost:,.0f}",
        f"구호 재고 {o.stock:,.0f} · 급식 제공 {o.served:,.0f} · 지역 반환 {o.returned:,.0f} · "
        f"창고 한도 초과 소실 {o.overflow:,.2f} · 배급 용량 예약 주 {o.capacity:,.0f}",
        f"약정 {o.budget:,.0f} · 지출(운송 중 대금 포함) {o.spent:,.0f} · 판매자 정산 {o.settled:,.0f} · "
        f"반환 {o.refunded:,.0f} · 약정 해제 {o.released:,.0f}",
    ]
    if o.last_dispatch_week >= 0 and o.dispatch_open is not None:
        why = why_text(o.last_dispatch_why)
        lines.append(f"최근 출고({o.last_dispatch_week}주): {o.last_shipped:,.0f}" + (f" — 모자란 이유: {why}" if why else ""))
        if o.protect_horizon > 0:
            # ETS-M45-CIVIL-SUPPLY-PROTECT: the purchase decision, in the engine's own numbers
            # ETS-M45-CIVIL-FINALFIX: numbers kept from an earlier full check are labelled with its week, never shown
            # as this week's
            kept = o.protect_reused_weeks > 0 and 0 <= o.protect_checked_week != o.last_dispatch_week
            when = f", {o.protect_checked_week}주 계산값" if kept else ""
            txt = (f"공급 보호 판정({o.protect_horizon}주 앞 계산{when}): 이번 주 살 수 있던 {o.last_possible:,.0f} 중 "
                   f"실제 잉여 {o.protect_surplus:,.0f}")
            if o.protect_need >= 0.0:
                txt += (f" · 구호로 채울 주민 부족분 {o.protect_need:,.0f}" if o.protect_need >= 1.0
                        else " · 구호로 채울 주민 부족분 없음")
            txt += f" · {o.last_allowed:,.0f} 허용"
            # ETS-M45-CIVIL-CLOSEOUT: the engine refuses a share only for one of four recorded causes (reorder brought
            # forward, loss over the store's limit, grain not reaching the people — each shown below — or a fill fall
            # beyond what is left of the order's one tolerance). With none of the first three recorded, the fall is
            # the cause, however small: it is shown with what earlier purchases of the order already used, instead of
            # a fall below the tolerance that seemed to explain nothing (or no number at all under 0.01 %p).
            other_cause = o.protect_reorder_run >= 0.0 or o.protect_overflow_run > 0.0 or o.protect_unused_run > 0.0
            fall_cause = o.protect_blocked_qty > 0.0 and o.protect_region_id >= 0 and not other_cause
            if o.protect_blocked_qty > 0.0 and o.protect_region_id >= 0 and (o.protect_fall >= 0.5e-4 or fall_cause):
                pct = o.protect_fall * 100.0
                txt += (f" · {o.protect_blocked_qty:,.0f}을 사면 {o.protect_region_name} "
                        f"{o.protect_week}주 주민 곡물 충족률 −{pct:.2f}%p" if pct >= 0.005 else
                        f" · {o.protect_blocked_qty:,.0f}을 사면 {o.protect_region_name} "
                        f"{o.protect_week}주 주민 곡물 충족률 −{pct:.4f}%p")
                if fall_cause and o.protect_fall_used >= 0.0:
                    tol = _relief_tolerance()
                    if o.last_allowed > 0.0:
                        # a partial purchase: the recorded use already includes the share bought in this check
                        txt += (f"(발주당 충족률 하락 허용 {tol * 100:.2f}%p를 넘음 — 이번에 허용한 양까지 "
                                f"{o.protect_fall_used * 100:.3f}%p 사용)")
                    else:
                        left = max(0.0, tol - o.protect_fall_used)
                        txt += (f"(발주당 충족률 하락 허용 {tol * 100:.2f}%p 중 이 발주가 앞서 산 구호가 "
                                f"{o.protect_fall_used * 100:.3f}%p 사용, 남은 {left * 100:.3f}%p를 넘음)")
            if o.protect_blocked_qty > 0.0 and o.protect_reorder_run >= 0.0:
                ref = f"{o.protect_reorder_ref:,.1f}주" if o.protect_reorder_ref >= 0.0 else "계산 기간 뒤"
                txt += (f" · {o.protect_blocked_qty:,.0f}을 사면 다음 일반 재주문 {ref} → "
                        f"{o.protect_reorder_run:,.1f}주({o.protect_reorder_run_region_name})로 앞당겨짐")
            if o.protect_blocked_qty > 0.0 and o.protect_overflow_run > 0.0:
                txt += (f" · {o.protect_blocked_qty:,.0f}을 사면 창고 한도 초과로 "
                        f"{o.protect_overflow_run:,.0f} 소실")
            if o.protect_blocked_qty > 0.0 and o.protect_unused_run > 0.0:
                txt += (f" · {o.protect_blocked_qty:,.0f}을 사면 {o.protect_unused_run:,.0f}이 이 지역 주민에게 "
                        f"나눠지지 않고 남음")
            if o.protect_reused_weeks > 0:
                # ETS-M45-CIVIL-LONGWAIT: waiting weeks decided without a new projection
                txt += (f" · 재고·수요·운송·경로·운송 용량·예산 변화 없어 재계산 생략 {o.protect_reused_weeks}주"
                        + (f"(실제 잉여·부족분은 {o.protect_checked_week}주 계산값)" if kept else ""))
            lines.append(txt)
    if o.last_service_week >= 0:
        why = why_text(o.last_service_why)
        lines.append(f"최근 급식({o.last_service_week}주): 부족분 {o.last_need:,.0f} 중 {o.last_served:,.0f} 제공"
                     + (f" — {why}" if why else ""))
    return lines


def relief_status_text(v, region_id: int, week: int) -> str:
    """ETS-M45: the relief tab's top text for the selected region: the disaster, the budget, then the current
    (open) order with its reasons. Past orders are in relief_history_text, below the order controls."""
    lines: list[str] = ["<b>구호 곡물 조달 (시험판 · 합성 후보값)</b>"]
    if region_id == v.disaster_region_id:
        if v.disaster_struck:
            lines.append(f"홍수 발생 ({v.disaster_week}주): 곡물 비축 {v.disaster_destroyed:,.0f} 손실")
        else:
            lines.append(f"홍수 예보: {v.disaster_week}주 발생 예정 — 구호 곡물을 미리 비축할 수 있습니다")
    else:
        lines.append("이 지역은 재해 예보·발생 지역이 아닙니다(발주하면 거부 사유가 표시됩니다)")
    est = "경로 없음" if v.unit_estimate < 0 else f"{v.unit_estimate:,.2f}"
    lines.append(f"가용 예산(국고 - 진행 중 약정): {v.available_budget:,.0f} · 예상 단가(가격+운송): {est}")
    current = [o for o in v.orders if o.status == "open"]
    if current:
        for o in current:
            lines.append("<br><b>현재 발주</b>")
            lines.extend(_relief_order_lines(o))
    else:
        lines.append("<br><b>현재 발주</b>: 진행 중 발주 없음")
    return "<br>".join(lines)


def relief_history_text(v) -> str:
    """ETS-M45: past (closed) orders, newest first, kept apart from the current order."""
    past = [o for o in v.orders if o.status != "open"]
    if not past:
        return ""
    lines: list[str] = [f"<b>지난 발주 기록</b> ({len(past)}건, 최근 것부터)"]
    for o in sorted(past, key=lambda o: -o.order_id):
        lines.append("")
        lines.extend(_relief_order_lines(o))
    return "<br>".join(lines)
