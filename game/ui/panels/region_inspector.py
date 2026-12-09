"""Panel 1: Unified RegionNode Inspector (Space Power + 5 LS bars pinned + 5 tabs)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import BuildModuleCommand, ChangePMCommand
from game.core.state_diff import BarTelemetry, RegionSummary, StateDiff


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


class RegionInspectorPanel(QWidget):
    """Unified RegionNode Inspector sharing 5 tabs between Earth & Space nodes."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None
        self._selected_region_id: int = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        header_row = QHBoxLayout()
        header_row.addWidget(QLabel("거점 선택:"))
        self._region_combo = QComboBox()
        self._region_combo.currentIndexChanged.connect(self._on_combo_changed)
        header_row.addWidget(self._region_combo, 1)
        root.addLayout(header_row)

        # Space-only pinned telemetry: Power MW + 5 Life-Support bars
        self._space_strip = QFrame()
        self._space_strip.setObjectName("PanelHost")
        strip_layout = QGridLayout(self._space_strip)
        strip_layout.setContentsMargins(6, 6, 6, 6)

        self._ls_bars: list[tuple[QLabel, QProgressBar, str, str]] = []
        specs = [
            ("전력(MW)", "MW"),
            ("산소(O2)", "kg"),
            ("정제수(H2O)", "L"),
            ("방열(MWth)", "MWth"),
            ("거주 공간", "명"),
            ("방사선 차폐", "명"),
        ]
        for idx, (t, u) in enumerate(specs):
            lbl = QLabel(f"{t}: -")
            bar = QProgressBar()
            bar.setRange(0, 100)
            row = idx // 2
            col = (idx % 2) * 2
            strip_layout.addWidget(lbl, row, col)
            strip_layout.addWidget(bar, row, col + 1)
            self._ls_bars.append((lbl, bar, t, u))
        root.addWidget(self._space_strip)

        self._tabs = QTabWidget()
        # Tab 0: Overview
        ov_w = QWidget()
        ov_l = QVBoxLayout(ov_w)
        self._overview_lbl = QLabel("거점 정보 로딩 중...")
        self._overview_lbl.setWordWrap(True)
        ov_l.addWidget(self._overview_lbl)
        ov_l.addStretch(1)
        self._tabs.addTab(ov_w, "개요")

        # Tab 1: Buildings & PM
        b_w = QWidget()
        b_l = QVBoxLayout(b_w)
        self._bldg_table = QTableWidget(0, 6)
        self._bldg_table.setHorizontalHeaderLabels(["건물", "티어", "레벨", "PM", "효율", "순이익"])
        self._bldg_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        b_l.addWidget(self._bldg_table)

        b_btns = QHBoxLayout()
        btn_up = QPushButton("증설 (+1 레벨)")
        btn_up.setObjectName("PrimaryAction")
        btn_up.clicked.connect(self._on_upgrade_building)
        btn_pm = QPushButton("PM 전환 (기본↔고급)")
        btn_pm.clicked.connect(self._on_toggle_pm)
        b_btns.addWidget(btn_up)
        b_btns.addWidget(btn_pm)
        b_l.addLayout(b_btns)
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

        root.addWidget(self._tabs)

    @property
    def selected_region_id(self) -> int:
        return self._selected_region_id

    @property
    def space_strip_visible(self) -> bool:
        return self._space_strip.isVisible()

    def set_selected_region(self, region_id: int) -> None:
        self._selected_region_id = int(region_id)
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
            self._selected_region_id = int(self._region_combo.itemData(idx))
            if self._diff is not None:
                self._render_region()

    def update_state(self, diff: StateDiff) -> None:
        self._diff = diff
        if self._region_combo.count() != len(diff.regions):
            self._region_combo.blockSignals(True)
            self._region_combo.clear()
            for r in diff.regions:
                tag = f"[{r.owner_tag}] {r.name}"
                self._region_combo.addItem(tag, r.region_id)
            self._region_combo.blockSignals(False)
            self.set_selected_region(self._selected_region_id)
        self._render_region()

    def _get_selected(self) -> RegionSummary | None:
        if self._diff is None:
            return None
        for r in self._diff.regions:
            if r.region_id == self._selected_region_id:
                return r
        return self._diff.regions[0] if self._diff.regions else None

    def _render_region(self) -> None:
        r = self._get_selected()
        if r is None or self._diff is None:
            return

        self._space_strip.setVisible(r.is_space)
        if r.is_space:
            bars = (r.power, r.oxygen, r.water, r.thermal, r.habitation, r.shielding)
            for (lbl, bar, title, unit), data in zip(self._ls_bars, bars):
                _set_bar(bar, lbl, title, data, unit)

        explored_txt = "탐사 완료" if r.explored else "미탐사 (우주국 탐사선 필요)"
        self._overview_lbl.setText(
            f"<b>{r.name}</b> ({r.code})<br>"
            f"소속: {r.owner_tag} | 상태: {explored_txt}<br>"
            f"중력: {r.gravity_g:.2f} G | 방사선: {r.radiation:.2f} mSv/wk | 위도: {r.latitude_deg:+.1f}° (발사 배율 {r.launch_mult:.2f}x)<br>"
            f"인구: {r.total_pop:,}명 | 평균 SoL: {r.avg_sol:.2f} | 주간 사망: {r.weekly_deaths}명<br>"
            f"시장 접근성(marketAccess): {r.market_access*100:.1f}% | 혼란도: {r.turmoil*100:.1f}%"
        )

        # Buildings table
        self._bldg_table.setRowCount(len(r.buildings))
        for row, b in enumerate(r.buildings):
            pm_txt = "고급" if b.active_pm == 1 else "기본"
            items = (
                QTableWidgetItem(b.name),
                QTableWidgetItem(f"T{b.tier}"),
                QTableWidgetItem(str(b.level)),
                QTableWidgetItem(pm_txt),
                QTableWidgetItem(f"{b.efficiency*100:.0f}%"),
                QTableWidgetItem(f"${b.profit:,.0f}"),
            )
            items[0].setData(256, b)
            for col, it in enumerate(items):
                self._bldg_table.setItem(row, col, it)

        # Pops table
        self._pop_table.setRowCount(len(r.pops))
        for row, p in enumerate(r.pops):
            vals = (
                p.profession,
                f"{p.size:,}",
                f"{p.sol:.2f}",
                f"{p.wealth:.2f}",
                f"{p.radical_ratio*100:.1f}%",
            )
            for col, v in enumerate(vals):
                self._pop_table.setItem(row, col, QTableWidgetItem(v))

        # Local goods table
        self._local_table.setRowCount(len(r.local_goods))
        for row, lg in enumerate(r.local_goods):
            vals = (
                lg.name,
                f"{lg.supply:.1f}",
                f"{lg.demand:.1f}",
                f"${lg.price:.1f}",
                f"{lg.deficit_ratio*100:.1f}%",
            )
            for col, v in enumerate(vals):
                self._local_table.setItem(row, col, QTableWidgetItem(v))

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

    def _on_upgrade_building(self) -> None:
        r = self._get_selected()
        if r is None or self._diff is None:
            return
        row = self._bldg_table.currentRow()
        if row < 0 and r.buildings:
            row = 0
        if row < 0:
            return
        b = self._bldg_table.item(row, 0).data(256)
        self.command_emitted.emit(
            BuildModuleCommand(
                country_id=self._diff.tick.player_country_id,
                site_id=r.region_id,
                module_type_id=b.key,
                priority_slot=1,
            )
        )

    def _on_toggle_pm(self) -> None:
        r = self._get_selected()
        if r is None or self._diff is None:
            return
        row = self._bldg_table.currentRow()
        if row < 0 and r.buildings:
            row = 0
        if row < 0:
            return
        b = self._bldg_table.item(row, 0).data(256)
        target_pm = "pm.basic" if b.active_pm == 1 else "pm.advanced"
        self.command_emitted.emit(
            ChangePMCommand(
                country_id=self._diff.tick.player_country_id,
                facility_id=b.bldg_id,
                target_pm_id=target_pm,
            )
        )
