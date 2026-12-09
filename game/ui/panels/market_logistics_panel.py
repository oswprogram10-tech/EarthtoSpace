"""Panel 3: Global 15 Goods Market & Orbital Logistics (TradeRoutes + Delta-V) Panel."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import CloseTradeRouteCommand, OpenTradeRouteCommand
from game.core.state_diff import StateDiff


class MarketLogisticsPanel(QWidget):
    """Market prices/orders across 15 core goods and orbital logistics/trade route controls."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        tabs = QTabWidget()

        # Tab 0: Market 15 goods
        m_w = QWidget()
        m_l = QVBoxLayout(m_w)
        self._goods_table = QTableWidget(0, 6)
        self._goods_table.setHorizontalHeaderLabels(["재화", "기준가", "현재가", "등락(%)", "매수 주문", "매도 주문"])
        m_l.addWidget(self._goods_table)
        tabs.addTab(m_w, "시장 가격 (15종)")

        # Tab 1: Trade Routes & Orbital Logistics
        l_w = QWidget()
        l_l = QVBoxLayout(l_w)

        new_box = QGroupBox("신규 궤도·국제 무역로 개설")
        new_l = QHBoxLayout(new_box)
        self._export_combo = QComboBox()
        self._import_combo = QComboBox()
        self._good_combo = QComboBox()
        open_btn = QPushButton("개설")
        open_btn.setObjectName("PrimaryAction")
        open_btn.clicked.connect(self._on_open_route)
        new_l.addWidget(QLabel("수출:"))
        new_l.addWidget(self._export_combo)
        new_l.addWidget(QLabel("수입:"))
        new_l.addWidget(self._import_combo)
        new_l.addWidget(QLabel("품목:"))
        new_l.addWidget(self._good_combo, 1)
        new_l.addWidget(open_btn)
        l_l.addWidget(new_box)

        l_l.addWidget(QLabel("활성 무역로"))
        self._route_table = QTableWidget(0, 5)
        self._route_table.setHorizontalHeaderLabels(["품목", "수출국", "수입국", "물량", "운송비"])
        self._route_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        l_l.addWidget(self._route_table)

        close_btn = QPushButton("선택 무역로 폐쇄")
        close_btn.clicked.connect(self._on_close_route)
        l_l.addWidget(close_btn)

        l_l.addWidget(QLabel("거점 시장 접근성 및 궤도 델타-V 할증"))
        self._edge_table = QTableWidget(0, 5)
        self._edge_table.setHorizontalHeaderLabels(["노선", "Δv", "회합 위상", "실효 할증", "점유율"])
        l_l.addWidget(self._edge_table)

        tabs.addTab(l_w, "궤도 물류 · 무역로")
        root.addWidget(tabs)

    def update_state(self, diff: StateDiff) -> None:
        self._diff = diff

        if self._export_combo.count() != len(diff.markets.market_options):
            self._export_combo.clear()
            self._import_combo.clear()
            for mid, label in diff.markets.market_options:
                self._export_combo.addItem(label, mid)
                self._import_combo.addItem(label, mid)
            if self._export_combo.count() > 1:
                self._export_combo.setCurrentIndex(1)
                self._import_combo.setCurrentIndex(0)

        if self._good_combo.count() != len(diff.markets.goods):
            self._good_combo.clear()
            for g in diff.markets.goods:
                self._good_combo.addItem(g.name, g.good_id)

        goods = diff.markets.goods
        self._goods_table.setRowCount(len(goods))
        for row, g in enumerate(goods):
            self._goods_table.setItem(row, 0, QTableWidgetItem(g.name))
            self._goods_table.setItem(row, 1, QTableWidgetItem(f"${g.base_price:.0f}"))
            self._goods_table.setItem(row, 2, QTableWidgetItem(f"${g.current_price:.1f}"))
            d_item = QTableWidgetItem(f"{g.delta_pct:+.1f}%")
            if g.delta_pct > 15.0:
                d_item.setForeground(QColor("#F87171"))
            elif g.delta_pct < -15.0:
                d_item.setForeground(QColor("#34D399"))
            self._goods_table.setItem(row, 3, d_item)
            self._goods_table.setItem(row, 4, QTableWidgetItem(f"{g.buy_orders:.0f}"))
            self._goods_table.setItem(row, 5, QTableWidgetItem(f"{g.sell_orders:.0f}"))

        routes = diff.markets.routes
        self._route_table.setRowCount(len(routes))
        for row, tr in enumerate(routes):
            it0 = QTableWidgetItem(tr.good_name)
            it0.setData(256, tr.route_id)
            self._route_table.setItem(row, 0, it0)
            self._route_table.setItem(row, 1, QTableWidgetItem(tr.exporter_tag))
            self._route_table.setItem(row, 2, QTableWidgetItem(tr.importer_tag))
            self._route_table.setItem(row, 3, QTableWidgetItem(f"{tr.volume:.1f}"))
            self._route_table.setItem(row, 4, QTableWidgetItem(f"${tr.transport_cost:.1f}"))

        edges = diff.markets.edges
        self._edge_table.setRowCount(len(edges))
        for row, e in enumerate(edges):
            self._edge_table.setItem(row, 0, QTableWidgetItem(f"{e.from_name} ↔ {e.to_name}"))
            self._edge_table.setItem(row, 1, QTableWidgetItem(f"{e.delta_v:.1f}"))
            self._edge_table.setItem(row, 2, QTableWidgetItem(f"{e.phase_penalty*100:.0f}%"))
            self._edge_table.setItem(row, 3, QTableWidgetItem(f"{e.effective_surcharge:.1f}"))
            self._edge_table.setItem(row, 4, QTableWidgetItem(f"{e.utilization*100:.0f}%"))

    def _on_open_route(self) -> None:
        if self._diff is None:
            return
        src = int(self._export_combo.currentData())
        dst = int(self._import_combo.currentData())
        gid = int(self._good_combo.currentData())
        if src == dst:
            return
        self.command_emitted.emit(
            OpenTradeRouteCommand(
                country_id=self._diff.tick.player_country_id,
                source_market=src,
                target_market=dst,
                good_id=gid,
                is_import=True,
                is_emergency=False,
            )
        )

    def _on_close_route(self) -> None:
        if self._diff is None:
            return
        row = self._route_table.currentRow()
        if row < 0:
            return
        rid = int(self._route_table.item(row, 0).data(256))
        self.command_emitted.emit(
            CloseTradeRouteCommand(
                country_id=self._diff.tick.player_country_id,
                route_id=rid,
            )
        )
